"""Where the API gets the assessor release from (docs/assessor/CONTRACT.md "Release").

Source, from the settings: EARTHGREP_ASSESSOR_DIR (a local folder with manifest.json, assessor.sqlite and the
photos-*.pack files) or EARTHGREP_ASSESSOR_S3 (s3://bucket/prefix/ with the same files). Neither: assessor mode is
off and every endpoint answers 503 assessor_unavailable.

Loading runs in a background thread that the API's start does not wait for: read manifest.json, get assessor.sqlite
(local: used in place; S3: downloaded once into a writable cache folder, kept across restarts, and shared by all
worker processes through a file lock), check its size and SHA-256 against the manifest, open it read-only. Failures
are retried with exponential backoff (2 s doubling up to 5 min), for as long as the API runs. Until then the
endpoints answer 503 with Retry-After.

The pack files are in the release itself, or in one folder next to it that all releases share (manifest
"photos_folder": a plain folder name), so that a new release does not need its own copy of all pictures.

Photos are byte ranges of the pack files (the photo table gives pack, offset, length), read off the event loop and
kept in a small in-process LRU cache limited by bytes."""

import contextlib
import fcntl
import hashlib
import json
import re
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, Protocol

from earthgrep.assessor.store import ReleaseStore
from earthgrep.runlog import get_logger

log = get_logger("api.assessor")
SQLITE = "assessor.sqlite"
_NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_RELEASE_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
State = Literal["off", "loading", "ready", "error"]


class ReleaseError(Exception):
    pass


class Source(Protocol):
    label: str

    def sibling(self, folder: str) -> Source:
        """The same kind of source for a folder next to this one."""
        ...

    def read(self, name: str) -> bytes: ...
    def read_range(self, name: str, offset: int, length: int) -> bytes: ...
    def local_path(self, name: str) -> Path | None:
        """The file itself when the source is a local folder, else None (download it)."""
        ...

    def download(self, name: str, dest: Path) -> str:
        """Write the file to dest; returns its SHA-256 (hex)."""
        ...


def _check_name(name: str) -> str:
    if not _NAME_RX.match(name) or ".." in name:
        raise ReleaseError(f"bad file name in release: {name!r}")
    return name


def _check_folder(name: str) -> str:
    """One plain folder name: no slash, no dot, so it cannot leave the folder the releases are in."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise ReleaseError(f"bad photos_folder in manifest.json: {name!r}")
    return name


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class LocalSource:
    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.label = str(self.folder)

    def sibling(self, folder: str) -> LocalSource:
        return LocalSource(self.folder.resolve().parent / _check_folder(folder))

    def read(self, name: str) -> bytes:
        return (self.folder / _check_name(name)).read_bytes()

    def read_range(self, name: str, offset: int, length: int) -> bytes:
        with (self.folder / _check_name(name)).open("rb") as f:
            f.seek(offset)
            return f.read(length)

    def local_path(self, name: str) -> Path | None:
        return self.folder / _check_name(name)

    def download(self, name: str, dest: Path) -> str:  # pragma: no cover (local files are used in place)
        raise NotImplementedError


class S3Source:
    """Reads with the instance role (boto3's default credentials); the client is made on first use."""

    def __init__(self, url: str, region: str, client: Any = None) -> None:
        m = re.match(r"^s3://([a-z0-9.-]{3,63})/?(.*)$", url)
        if not m:
            raise ReleaseError(f"EARTHGREP_ASSESSOR_S3 must look like s3://bucket/prefix/, got {url!r}")
        self.bucket, prefix = m.group(1), m.group(2)
        self.prefix = prefix if not prefix or prefix.endswith("/") else prefix + "/"
        self.region, self._client = region, client
        self.label = f"s3://{self.bucket}/{self.prefix}"

    def client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            cfg = Config(connect_timeout=5, read_timeout=60, retries={"max_attempts": 3, "mode": "standard"})
            self._client = boto3.client("s3", region_name=self.region, config=cfg)
        return self._client

    def sibling(self, folder: str) -> S3Source:
        parent = self.prefix.rstrip("/").rpartition("/")[0]
        url = f"s3://{self.bucket}/{parent + '/' if parent else ''}{_check_folder(folder)}/"
        return S3Source(url, self.region, self._client)

    def _key(self, name: str) -> str:
        return self.prefix + _check_name(name)

    def read(self, name: str) -> bytes:
        return self.client().get_object(Bucket=self.bucket, Key=self._key(name))["Body"].read()

    def read_range(self, name: str, offset: int, length: int) -> bytes:
        rng = f"bytes={offset}-{offset + length - 1}"
        return self.client().get_object(Bucket=self.bucket, Key=self._key(name), Range=rng)["Body"].read()

    def local_path(self, name: str) -> Path | None:
        return None

    def download(self, name: str, dest: Path) -> str:
        h = hashlib.sha256()
        body = self.client().get_object(Bucket=self.bucket, Key=self._key(name))["Body"]
        with dest.open("wb") as f:
            for chunk in iter(lambda: body.read(1 << 20), b""):
                h.update(chunk)
                f.write(chunk)
        return h.hexdigest()


class ByteLRU:
    """Least recently used cache of byte strings, limited by their total size. Thread safe."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        self.size = 0
        self._d: OrderedDict[Any, bytes] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Any) -> bytes | None:
        with self._lock:
            v = self._d.get(key)
            if v is not None:
                self._d.move_to_end(key)
            return v

    def put(self, key: Any, value: bytes) -> None:
        if len(value) > self.max_bytes:
            return
        with self._lock:
            old = self._d.pop(key, None)
            if old is not None:
                self.size -= len(old)
            self._d[key] = value
            self.size += len(value)
            while self.size > self.max_bytes:
                _, v = self._d.popitem(last=False)
                self.size -= len(v)


def parse_manifest(raw: bytes) -> dict[str, Any]:
    try:
        m = json.loads(raw)
    except ValueError as e:
        raise ReleaseError(f"manifest.json is not JSON: {e}") from None
    if not isinstance(m, dict) or not isinstance(m.get("release"), str) or not _RELEASE_RX.match(m["release"]):
        raise ReleaseError("manifest.json has no valid release name")
    files = m.get("files")
    if not isinstance(files, list):
        raise ReleaseError("manifest.json has no file list")
    for f in files:
        ok = isinstance(f, dict) and isinstance(f.get("name"), str) and isinstance(f.get("size"), int)
        if not ok or not re.fullmatch(r"[0-9a-f]{64}", str(f.get("sha256", ""))):
            raise ReleaseError(f"manifest.json has a bad file entry: {f!r}")
        _check_name(f["name"])
    if "photos_folder" in m:
        _check_folder(str(m["photos_folder"]))
    if not any(f["name"] == SQLITE for f in files):
        raise ReleaseError("manifest.json does not list assessor.sqlite")
    return m


class AssessorRelease:
    """The current release: loads in the background, then serves the store and photo bytes."""

    def __init__(
        self,
        source: Source | None,
        cache_dir: Path | None = None,
        photo_cache_bytes: int = 64 << 20,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.source = source
        self.cache_dir = Path(cache_dir or Path(tempfile.gettempdir()) / "earthgrep-assessor")
        self.photo_source: Source | None = source  # load() points it to the shared folder if the manifest names one
        self.state: State = "off" if source is None else "loading"
        self.error: str | None = None
        self.store: ReleaseStore | None = None
        self.manifest: dict[str, Any] = {}
        self.packs: dict[str, int] = {}
        self.attempts = 0
        self.photos = ByteLRU(photo_cache_bytes)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._sleep = sleep

    @property
    def release(self) -> str:
        return self.store.release if self.store else ""

    def start(self) -> None:
        """Start loading in a daemon thread (returns at once; twice is harmless)."""
        with self._lock:
            if self.source is None or self._thread is not None:
                return
            self._thread = threading.Thread(target=self._run, name="assessor-release", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the load thread ends (tests); True if ready."""
        if self._thread is not None:
            self._thread.join(timeout)
        return self.state == "ready"

    def _run(self) -> None:
        delay = 2.0
        while not self._stop.is_set():
            self.attempts += 1
            try:
                self.load()
                return
            except Exception as e:  # any failure: say why, try again later; the API keeps serving everything else
                self.state, self.error = "error", f"{type(e).__name__}: {e}"[:300]
                log.error(
                    "assessor release not loaded",
                    extra={
                        "source": self.source.label if self.source else None,
                        "attempt": self.attempts,
                        "error": self.error,
                    },
                )
            if self._sleep is not None:
                self._sleep(delay)
            elif self._stop.wait(delay):
                return
            delay = min(delay * 2, 300.0)

    def load(self) -> None:
        """Load once (raises on failure)."""
        assert self.source is not None
        t0 = time.monotonic()
        manifest = parse_manifest(self.source.read("manifest.json"))
        entry = next(f for f in manifest["files"] if f["name"] == SQLITE)
        local = self.source.local_path(SQLITE)
        if local is not None:
            path = local
            if path.stat().st_size != entry["size"] or sha256_file(path) != entry["sha256"]:
                raise ReleaseError(f"{path} does not match the manifest's size and SHA-256")
        else:
            path = self._fetch(manifest["release"], entry)
        store = ReleaseStore(path)
        if store.release != manifest["release"]:
            raise ReleaseError(f"assessor.sqlite says release {store.release!r}, manifest says {manifest['release']!r}")
        folder = manifest.get("photos_folder")
        self.photo_source = self.source.sibling(folder) if folder else self.source
        self.manifest, self.store = manifest, store
        self.packs = {f["name"]: f["size"] for f in manifest["files"] if f["name"].endswith(".pack")}
        self.state, self.error = "ready", None
        log.info(
            "assessor release ready",
            extra={"release": store.release, "source": self.source.label, "seconds": round(time.monotonic() - t0, 1)},
        )

    def _fetch(self, release: str, entry: dict[str, Any]) -> Path:
        """The verified local copy of assessor.sqlite, downloading it once (one process at a time)."""
        assert self.source is not None
        folder = self.cache_dir / release
        folder.mkdir(parents=True, exist_ok=True)
        dest, ok = folder / SQLITE, folder / f"{SQLITE}.sha256"
        with (folder / ".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # another worker may be downloading the same file: wait for it
            try:
                fresh = dest.exists() and ok.exists() and ok.read_text().strip() == entry["sha256"]
                if fresh and dest.stat().st_size == entry["size"]:
                    return dest
                part = folder / f"{SQLITE}.part"
                log.info("downloading assessor release", extra={"release": release, "bytes": entry["size"]})
                digest = self.source.download(SQLITE, part)
                if digest != entry["sha256"] or part.stat().st_size != entry["size"]:
                    part.unlink(missing_ok=True)
                    raise ReleaseError("downloaded assessor.sqlite does not match the manifest's SHA-256")
                part.replace(dest)
                ok.write_text(entry["sha256"])
                return dest
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def photo(self, pack: str, offset: int, length: int) -> bytes:
        """The bytes of one picture (blocking: call it off the event loop)."""
        assert self.photo_source is not None
        size = self.packs.get(pack)
        if size is None or offset < 0 or length <= 0 or offset + length > size:
            raise ReleaseError(f"photo bytes {pack}:{offset}+{length} are not in the release")
        key = (self.release, pack, offset, length)
        hit = self.photos.get(key)
        if hit is not None:
            return hit
        data = self.photo_source.read_range(pack, offset, length)
        if len(data) != length or not data.startswith(b"\xff\xd8"):
            raise ReleaseError(f"photo bytes {pack}:{offset}+{length} are not a JPEG")
        self.photos.put(key, data)
        return data


def from_settings(
    assessor_dir: Path | None, assessor_s3: str | None, region: str, cache_dir: Path | None, photo_cache_mb: int
) -> AssessorRelease:
    source: Source | None = None
    if assessor_dir is not None:
        source = LocalSource(assessor_dir)
    elif assessor_s3:
        with contextlib.suppress(ReleaseError):
            source = S3Source(assessor_s3, region)
        if source is None:
            rel = AssessorRelease(None)
            rel.state, rel.error = "error", "EARTHGREP_ASSESSOR_S3 is not an s3://bucket/prefix/ URL"
            return rel
    return AssessorRelease(source, cache_dir, photo_cache_mb << 20)

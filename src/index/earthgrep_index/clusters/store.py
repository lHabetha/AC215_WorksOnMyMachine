"""Where a build reads and writes: one root URL (EARTHGREP_STORE), a local path or gs:// (s3:// later), via fsspec.

Layout under the root (year, level and source live in the build id and manifest, never in code):
    tmp-build/{build_id}/tiles/{tile_id}/{vec,ids,reg,clu,sample}.npy + done.json, clu.json   pass 1 chunks
    tmp-build/{build_id}/steps/{step}.json                                                  timings per step
    tmp-build/{build_id}/centroids.f32, kmeans.json                                         trained centroids
    index/l{level}-{year}/{build_id}/{REGION}.bin, {REGION}.offsets, centroids.f32, manifest.json
"""

import json
from pathlib import Path
from typing import Any

from fsspec.core import url_to_fs


class Store:
    def __init__(self, root: str) -> None:
        self.url = root.rstrip("/")
        self.fs, self.root = url_to_fs(self.url)
        self.local = self.fs.protocol in ("file", ("file", "local")) or "file" in self.fs.protocol

    def path(self, rel: str) -> str:
        return f"{self.root.rstrip('/')}/{rel}"

    def uri(self, rel: str) -> str:
        return f"{self.url}/{rel}"

    def exists(self, rel: str) -> bool:
        return self.fs.exists(self.path(rel))

    def put(self, local: Path, rel: str) -> None:
        dst = self.path(rel)
        if self.local:
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
        self.fs.put_file(str(local), dst)

    def get(self, rel: str, local: Path) -> None:
        local.parent.mkdir(parents=True, exist_ok=True)
        self.fs.get_file(self.path(rel), str(local))

    def write_json(self, rel: str, obj: Any) -> None:
        dst = self.path(rel)
        if self.local:
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
        with self.fs.open(dst, "w") as f:
            f.write(json.dumps(obj, indent=1))

    def read_json(self, rel: str) -> Any:
        with self.fs.open(self.path(rel), "r") as f:
            return json.loads(f.read())

    def glob(self, pattern: str) -> list[str]:
        """Paths relative to the root that match pattern (itself relative to the root)."""
        base = self.root.rstrip("/") + "/"
        return sorted(p[len(base) :] if p.startswith(base) else p for p in self.fs.glob(self.path(pattern)))

"""Host-only initialization of Grafana's login secret, without printing credentials."""

import argparse
import os
import secrets
import stat
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--secrets-dir", type=Path, default=Path("/opt/earthgrep/monitoring-secrets"))
    args = parser.parse_args()
    if os.name != "posix" or os.geteuid() != 0:
        raise RuntimeError("Run on the approved Linux host as root")
    folder = args.secrets_dir.resolve()
    if folder != Path("/opt/earthgrep/monitoring-secrets"):
        raise RuntimeError("Unexpected monitoring secrets destination")
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or stat.S_IMODE(folder.stat().st_mode) != 0o700:
        raise RuntimeError("Secrets directory must be a real directory with mode 0700")
    for name in ["monitor_db_password", "collector_dsn"]:
        path = folder / name
        if not path.is_file() or path.is_symlink():
            raise RuntimeError(f"Database setup is incomplete: {name} unavailable")
    password = folder / "grafana_password"
    if password.is_symlink():
        raise RuntimeError("Refusing a symlink password target")
    if not password.exists():
        descriptor = os.open(password, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(secrets.token_urlsafe(36))
    os.chown(password, 472, 472)
    password.chmod(0o400)
    print("Grafana secret is ready; existing credentials were preserved and were not printed.")


if __name__ == "__main__":
    main()

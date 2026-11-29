"""Production entry points with platform-specific storage and ingress checks."""
import os
from pathlib import Path
import sys

import uvicorn

VOLUME = Path("/data")
APP_UID = 10001


def start():
    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")),
                workers=1, proxy_headers=False, access_log=False)


def render_main():
    from .deployment import production_config

    config = production_config()
    if config is None or config.ingress != "render-free":
        raise RuntimeError("Render entry point requires B7_PRODUCTION=1 and B7_INGRESS=render-free.")
    start()


def mounted_memory_path(memory: Path, volume: Path, mountinfo: str) -> Path:
    mounted = any(line.split(" - ", 1)[0].split()[4:5] == [str(volume)]
                  for line in mountinfo.splitlines())
    if not mounted:
        raise RuntimeError("Attach a persistent volume at /data before starting B7.")
    if memory.parent != volume or memory == volume or memory.resolve() != memory:
        raise RuntimeError("B7_MEMORY_DIR must be a directory directly under /data.")
    return memory


def main():
    if os.getenv("B7_PRODUCTION") != "1":
        raise RuntimeError("The production entry point requires B7_PRODUCTION=1.")
    memory = None
    if os.getenv("B7_PHONE_MEMORY_ONLY") != "1":
        memory = mounted_memory_path(
            Path(os.environ["B7_MEMORY_DIR"]), VOLUME, Path("/proc/self/mountinfo").read_text()
        )
    if memory is not None and not memory.exists():
        # A custom directory is selected only after a migration or restore.
        if memory != VOLUME / "memory":
            raise RuntimeError("The selected B7 memory directory does not exist.")
        memory.mkdir(mode=0o700)
        os.chown(memory, APP_UID, APP_UID)
    if memory is not None and (
        not memory.is_dir() or memory.stat().st_uid != APP_UID or memory.stat().st_mode & 0o077
    ):
        raise RuntimeError("The B7 memory directory must belong to UID 10001 with mode 0700.")
    os.setgroups([])
    os.setgid(APP_UID)
    os.setuid(APP_UID)
    os.umask(0o077)
    if memory is not None and not os.access(memory, os.R_OK | os.W_OK | os.X_OK):
        raise RuntimeError("The B7 service user cannot access the mounted memory directory.")
    start()


if __name__ == "__main__":
    if sys.argv[1:] == ["render"]:
        render_main()
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit("Usage: python -m app.serve [render]")

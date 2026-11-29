"""Copy device SQLite stores without touching their records or owner IDs."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from .memory.policy import MAX_STORAGE_BYTES

ENTRY = re.compile(r"[0-9a-f]{64}/memory\.sqlite3")
# The runtime may recreate its small coordination database on restore.
SNAPSHOT_LIMIT = MAX_STORAGE_BYTES - 16384


def validate(connection: sqlite3.Connection):
    tables = connection.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='memories'"
    ).fetchone()[0]
    if tables != 1 or connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("A device database failed integrity checks.")


def snapshot(source: Path, archive: Path) -> int:
    source, archive = source.resolve(strict=True), archive.resolve()
    if not source.is_dir() or archive.is_relative_to(source) or archive.exists():
        raise ValueError("Use a new archive path outside the source directory.")
    if not archive.name.endswith(".b7-backup.zip"):
        raise ValueError("Use the .b7-backup.zip extension.")
    count = 0
    total = 0
    with TemporaryDirectory(dir=archive.parent) as workspace:
        work = Path(workspace)
        with ZipFile(work / "backup.zip", "w", compression=ZIP_DEFLATED) as output:
            for database in sorted(source.glob("*/memory.sqlite3")):
                name = database.relative_to(source).as_posix()
                if not ENTRY.fullmatch(name) or database.resolve() != database or not database.is_file():
                    raise ValueError("Unexpected device database path.")
                copy = work / "copy.sqlite3"
                with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as original:
                    with closing(sqlite3.connect(copy)) as target:
                        original.backup(target)
                        validate(target)
                total += copy.stat().st_size
                if total > SNAPSHOT_LIMIT:
                    raise ValueError("Device databases exceed the restore storage budget.")
                output.write(copy, name)
                copy.unlink()
                count += 1
        if not count:
            raise ValueError("No device databases found. Check the source memory directory.")
        # Exclusive creation also works on filesystems that disallow hard links.
        output = archive.open("xb")
        try:
            with output, (work / "backup.zip").open("rb") as data:
                shutil.copyfileobj(data, output)
        except BaseException:
            archive.unlink(missing_ok=True)
            raise
    return count


def restore(archive: Path, destination: Path) -> int:
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError("Restore requires a new memory directory.")
    with ZipFile(archive) as source:
        entries = source.infolist()
        names = {entry.filename for entry in entries}
        if (not entries or len(entries) != len(names) or any(not ENTRY.fullmatch(name) for name in names)
                or sum(entry.file_size for entry in entries) > SNAPSHOT_LIMIT):
            raise ValueError("Invalid B7 snapshot paths, duplicate entries, or storage budget.")
        with TemporaryDirectory(dir=destination.parent) as workspace:
            staging = Path(workspace) / "restored"
            staging.mkdir(mode=0o700)
            for entry in entries:
                target = staging / entry.filename
                target.parent.mkdir(mode=0o700)
                with source.open(entry) as data, target.open("xb") as output:
                    shutil.copyfileobj(data, output)
                with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as connection:
                    validate(connection)
            if destination.exists() or destination.is_symlink():
                raise ValueError("Restore requires a new memory directory.")
            staging.rename(destination)
    return len(entries)


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("operation", choices=("snapshot", "restore"))
    cli.add_argument("source", type=Path)
    cli.add_argument("destination", type=Path)
    args = cli.parse_args()
    count = (snapshot if args.operation == "snapshot" else restore)(args.source, args.destination)
    print(f"{args.operation}: {count} device databases verified.")


if __name__ == "__main__":
    main()

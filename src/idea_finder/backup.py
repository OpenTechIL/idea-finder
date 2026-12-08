import argparse
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic

TABLES = ("results", "evidence", "snapshots")


def readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=15)


def verify(path: Path) -> None:
    with closing(readonly(path)) as conn:
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        for table in TABLES:
            conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()


@contextmanager
def staged_snapshot(source: Path, directory: Path) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(dir=directory, prefix=".sqlite-") as scratch:
        snapshot = Path(scratch) / "snapshot.sqlite3"
        deadline = monotonic() + 300

        def check_deadline(_status: int, _remaining: int, _total: int) -> None:
            if monotonic() >= deadline:
                raise TimeoutError("SQLite snapshot exceeded five minutes")

        # A write-capable connection lets SQLite clean up the WAL when the last
        # connection closes. query_only keeps this operation from modifying data.
        uri = f"{source.resolve().as_uri()}?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=15)) as original:
            original.execute("PRAGMA query_only=ON")
            with closing(sqlite3.connect(snapshot)) as copy:
                original.backup(copy, pages=256, progress=check_deadline)
                copy.execute("PRAGMA journal_mode=DELETE")
        snapshot.chmod(0o600)
        verify(snapshot)
        with snapshot.open("rb") as handle:
            os.fsync(handle.fileno())
        yield snapshot


def sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def backup(database: Path, directory: Path, retention_days: int) -> Path:
    if retention_days < 1:
        raise ValueError("Retention must be at least one day")
    now = datetime.now(UTC)
    artifact = directory / now.strftime("ideas-%Y%m%dT%H%M%S.%fZ.sqlite3")
    with staged_snapshot(database, directory) as snapshot:
        # Exercise the same staging and verification path used by a real restore.
        with staged_snapshot(snapshot, directory):
            pass
        os.link(snapshot, artifact)
        sync_directory(directory)
    cutoff = (now - timedelta(days=retention_days)).timestamp()
    for old in directory.glob("ideas-????????T??????.??????Z.sqlite3"):
        if old != artifact and old.is_file() and old.stat().st_mtime < cutoff:
            old.unlink(missing_ok=True)
    return artifact


def restore(source: Path, database: Path, rollback_dir: Path) -> Path | None:
    if source.resolve() == database.resolve():
        raise ValueError("Choose a backup distinct from the live database")
    for suffix in ("-wal", "-shm", "-journal"):
        if database.with_name(database.name + suffix).exists():
            raise ValueError("SQLite sidecars exist. Stop database users and resolve them first.")
    with staged_snapshot(source, database.parent) as snapshot:
        rollback = None
        if database.exists():
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
            rollback = rollback_dir / f"rollback-{stamp}.sqlite3"
            # Preserve the old file even when corruption is the reason for recovery.
            with tempfile.TemporaryDirectory(dir=rollback_dir, prefix=".rollback-") as scratch:
                previous = Path(scratch) / "previous.sqlite3"
                with database.open("rb") as original, previous.open("xb") as output:
                    previous.chmod(0o600)
                    shutil.copyfileobj(original, output)
                    output.flush()
                    os.fsync(output.fileno())
                os.link(previous, rollback)
                sync_directory(rollback_dir)
        os.replace(snapshot, database)
        sync_directory(database.parent)
    return rollback


def main() -> None:
    import fcntl

    parser = argparse.ArgumentParser(description="Back up and verify the Idea Finder SQLite store")
    parser.add_argument("--db", type=Path, default=os.getenv("IDEA_FINDER_DB"))
    parser.add_argument("--directory", type=Path, default=Path("/backups"))
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--retention-days", type=int, default=14)
    check = commands.add_parser("verify")
    check.add_argument("snapshot", type=Path)
    recover = commands.add_parser("restore")
    recover.add_argument("snapshot", type=Path)
    recover.add_argument("--offline", action="store_true", required=True)
    args = parser.parse_args()
    try:
        if args.command == "verify":
            verify(args.snapshot)
            print(f"Verified {args.snapshot}")
        elif not args.db:
            parser.error("Set IDEA_FINDER_DB or pass --db")
        else:
            with (args.directory / ".operations.lock").open("a", encoding="utf-8") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if args.command == "create":
                    print(backup(args.db, args.directory, args.retention_days))
                else:
                    rollback = restore(args.snapshot, args.db, args.directory)
                    print(f"Restored {args.db}. Previous snapshot: {rollback}")
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f"SQLite operation failed: {exc}\n")


if __name__ == "__main__":
    main()

"""Publish and select recovery points on an independent POSIX backup mount."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from idea_finder.backup import sync_directory, verify

POINT = re.compile(r"[0-9]{8}T[0-9]{6}\.[0-9]{6}Z")
FILES = ("database.sqlite3", "deployment.conf")


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def publish(store: Path, source: Path, config: Path, captured: str) -> Path:
    datetime.strptime(captured, "%Y%m%dT%H%M%S.%fZ")
    if not POINT.fullmatch(captured):
        raise ValueError("Invalid capture timestamp")
    with tempfile.TemporaryDirectory(dir=store, prefix=".pending-") as staging:
        draft = Path(staging) / "point"
        draft.mkdir(mode=0o700)
        for name, original in zip(FILES, (source, config), strict=True):
            shutil.copyfile(original, draft / name)
        verify(draft / FILES[0])
        manifest = {name: digest(draft / name) for name in FILES}
        (draft / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        for path in draft.iterdir():
            with path.open("rb") as handle:
                os.fsync(handle.fileno())
        sync_directory(draft)
        target = store / captured
        draft.rename(target)
        sync_directory(store)
    return target


def select(store: Path, destination: Path) -> str:
    points = sorted(
        (path for path in store.iterdir() if POINT.fullmatch(path.name)),
        reverse=True,
    )
    for point in points:
        try:
            manifest = json.loads((point / "manifest.json").read_text(encoding="utf-8"))
            if not isinstance(manifest, dict) or set(manifest) != set(FILES):
                raise ValueError("Unexpected manifest")
            for name in FILES:
                shutil.copyfile(point / name, destination / name)
                if digest(destination / name) != manifest[name]:
                    raise ValueError(f"SHA-256 mismatch for {name}")
            verify(destination / FILES[0])
        except (OSError, ValueError, sqlite3.Error) as exc:
            print(f"Skipping {point.name}: {exc}", file=sys.stderr)
            continue
        return point.name
    raise ValueError("No usable recovery point")


def main() -> None:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("publish")
    create.add_argument("snapshot", type=Path)
    create.add_argument("config", type=Path)
    create.add_argument("captured")
    recover = commands.add_parser("select")
    recover.add_argument("destination", type=Path)
    commands.add_parser("timestamp")
    args = parser.parse_args()
    try:
        if args.command == "timestamp":
            print(datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ"))
        elif args.command == "publish":
            print(publish(args.store, args.snapshot, args.config, args.captured))
        else:
            print(select(args.store, args.destination))
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Recovery archive: {exc}\n")


if __name__ == "__main__":
    main()

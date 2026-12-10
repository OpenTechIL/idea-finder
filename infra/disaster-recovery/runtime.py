"""Operations piped into the existing app image by recover.sh."""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

from idea_finder.backup import restore, staged_snapshot, verify
from idea_finder.storage import Store

operation = sys.argv[1]
database = Path(os.environ["IDEA_FINDER_DB"])
if operation == "snapshot":
    with staged_snapshot(database, Path("/tmp")) as snapshot, snapshot.open("rb") as source:
        shutil.copyfileobj(source, sys.stdout.buffer)
elif operation == "restore":
    if database.exists():
        raise SystemExit("Restore requires a fresh database volume")
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / "restore.sqlite3"
        with source.open("wb") as output:
            shutil.copyfileobj(sys.stdin.buffer, output)
        restore(source, database, database.parent)
elif operation == "check":
    verify(database)
    for route, expected in (
        ("healthz", b'"ok"'),
        ("readyz", b'"ok"'),
        ("metrics", b"idea_finder"),
        ("", b"</html>"),
    ):
        with urlopen(f"http://127.0.0.1:8000/{route}", timeout=5) as response:
            if expected not in response.read():
                raise SystemExit(f"Unexpected response from /{route}")
    print(json.dumps({"results": len(Store(database).results())}))
else:
    raise SystemExit("Unknown runtime operation")

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from idea_finder.storage import Store

ARCHIVE = Path(__file__).resolve().parents[1] / "infra/disaster-recovery/archive.py"


def test_recovery_archive_fallback_and_failure(tmp_path: Path) -> None:
    store = tmp_path / "store"
    selected = tmp_path / "selected"
    store.mkdir()
    selected.mkdir()
    database = tmp_path / "source.sqlite3"
    Store(database).results()
    config = tmp_path / "config"
    config.write_text("OLLAMA_MODEL=recovery-canary\n", encoding="utf-8")

    def archive(*args: object) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ARCHIVE), str(store), *map(str, args)],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )

    points = [f"20260101T00000{i}.000000Z" for i in range(4)]
    for point in points:
        assert archive("publish", database, config, point).returncode == 0
    (store / points[3] / "deployment.conf").unlink()
    (store / points[2] / "deployment.conf").write_text("wrong", encoding="utf-8")

    # A matching file hash is insufficient if the contents cannot be opened by SQLite.
    broken = store / points[1]
    (broken / "database.sqlite3").write_bytes(b"invalid SQLite")
    manifest = json.loads((broken / "manifest.json").read_text(encoding="utf-8"))
    manifest["database.sqlite3"] = hashlib.sha256(b"invalid SQLite").hexdigest()
    (broken / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    result = archive("select", selected)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == points[0]
    assert result.stderr.count("Skipping ") == 3
    assert (selected / "deployment.conf").read_bytes() == config.read_bytes()
    assert (selected / "database.sqlite3").read_bytes() == database.read_bytes()

    (store / points[0] / "manifest.json").unlink()
    result = archive("select", selected)
    assert result.returncode != 0
    assert not result.stdout
    assert "No usable recovery point" in result.stderr

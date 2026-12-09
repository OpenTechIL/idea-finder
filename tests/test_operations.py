import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from prometheus_client.parser import text_string_to_metric_families

from idea_finder.backup import backup, readonly, restore, verify
from idea_finder.config import secret
from idea_finder.operations import production_app
from idea_finder.storage import Store


def test_production_health_metrics_and_log_privacy(tmp_path, monkeypatch, caplog):
    database = tmp_path / "ideas.sqlite3"
    monkeypatch.setenv("IDEA_FINDER_DB", str(database))
    app = production_app()
    app.logger.setLevel("INFO")
    client = app.test_client()
    assert client.get("/healthz").json == {"status": "ok"}
    assert client.get("/readyz").status_code == 200
    assert client.get("/?q=private-query").status_code == 200
    assert client.get("/private-path").status_code == 404
    samples = {
        (sample.name, tuple(sorted(sample.labels.items()))): sample.value
        for family in text_string_to_metric_families(client.get("/metrics").text)
        for sample in family.samples
    }
    assert samples["idea_finder_http_requests_total", (("route", "/"), ("status", "200"))] == 1
    assert (
        samples["idea_finder_http_requests_total", (("route", "unmatched"), ("status", "404"))] == 1
    )
    assert all("private" not in str(getattr(record, "fields", {})) for record in caplog.records)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("DROP TABLE evidence")
    assert client.get("/readyz").status_code == 503
    assert client.get("/healthz").status_code == 200


@pytest.mark.skipif(not hasattr(os, "O_DIRECTORY"), reason="POSIX backup filesystem required")
def test_online_wal_backup_and_offline_restore(tmp_path):
    database = tmp_path / "ideas.sqlite3"
    store = Store(database)
    backups = tmp_path / "backups"
    backups.mkdir()
    with store.connect() as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO snapshots VALUES ('test', 'before', 1)")
        writer.commit()
        assert database.with_suffix(".sqlite3-wal").stat().st_size > 0
        snapshot = backup(database, backups, 14)
        with closing(readonly(snapshot)) as copy:
            assert copy.execute("SELECT etag FROM snapshots").fetchone() == ("before",)
        writer.execute("UPDATE snapshots SET etag = 'after'")
        writer.commit()
        with pytest.raises(ValueError, match="sidecars"):
            restore(snapshot, database, backups)
    rollback = restore(snapshot, database, backups)
    assert rollback is not None
    assert store.snapshot("test") == ("before", 1)
    assert Store(rollback).snapshot("test") == ("after", 1)


@pytest.mark.skipif(not hasattr(os, "O_DIRECTORY"), reason="POSIX backup filesystem required")
def test_corrupt_restore_preserves_database(tmp_path):
    database = tmp_path / "ideas.sqlite3"
    Store(database)
    original = database.read_bytes()
    corrupt = tmp_path / "corrupt.sqlite3"
    corrupt.write_bytes(b"corrupt")
    with pytest.raises(sqlite3.DatabaseError):
        restore(corrupt, database, tmp_path)
    with pytest.raises(sqlite3.DatabaseError):
        verify(corrupt)
    assert database.read_bytes() == original


def test_secret_file_takes_precedence(tmp_path, monkeypatch):
    path = Path(tmp_path / "secret")
    path.write_text("file-secret\n", encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "env-secret")
    monkeypatch.setenv("OPENAI_API_KEY_FILE", str(path))
    assert secret("OPENAI_API_KEY") == "file-secret"
    path.write_text("", encoding="utf-8")
    assert secret("OPENAI_API_KEY") is None
    monkeypatch.delenv("OPENAI_API_KEY_FILE")
    assert secret("OPENAI_API_KEY") == "env-secret"


@pytest.mark.skipif(not hasattr(os, "O_DIRECTORY"), reason="POSIX backup filesystem required")
def test_restore_replaces_damaged_database_and_preserves_previous_file(tmp_path):
    database = tmp_path / "ideas.sqlite3"
    Store(database)
    snapshot = backup(database, tmp_path, 14)
    database.write_bytes(b"damaged")
    previous = restore(snapshot, database, tmp_path)
    assert previous is not None
    assert previous.read_bytes() == b"damaged"
    verify(database)


def test_dashboard_sheds_load_and_releases_admission(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    monkeypatch.setenv("IDEA_FINDER_DB", str(tmp_path / "ideas.db"))
    monkeypatch.setenv("IDEA_FINDER_DASHBOARD_SLOTS", "1")
    app = production_app()
    entered, release = Event(), Event()
    original = Store.results

    def delayed(store):
        entered.set()
        assert release.wait(5)
        return original(store)

    monkeypatch.setattr(Store, "results", delayed)
    with ThreadPoolExecutor(max_workers=1) as executor:
        admitted = executor.submit(app.test_client().get, "/")
        try:
            assert entered.wait(5)
            response = app.test_client().get("/")
            assert response.status_code == 503
            assert response.headers["Retry-After"] == "1"
            assert app.test_client().get("/readyz").status_code == 200
        finally:
            release.set()
        assert admitted.result().status_code == 200
    assert app.test_client().get("/").status_code == 200


def test_inference_does_not_hold_database_writer(tmp_path):
    from idea_finder.analyzer import DemoAnalyzer
    from idea_finder.scrapers.sample import SampleSource

    store = Store(tmp_path / "ideas.db", timeout=0.1)

    class ConcurrentWriter(DemoAnalyzer):
        def analyze(self, text):
            with store.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("INSERT INTO snapshots VALUES ('concurrent', NULL, 1)")
            return super().analyze(text)

    assert store.record(SampleSource().fetch(1)[0], ConcurrentWriter()) == "relevant"
    assert store.snapshot("concurrent") == (None, 1)


def test_sqlite_exclusive_lock_is_reported_and_recovers(tmp_path, monkeypatch):
    database = tmp_path / "ideas.db"
    monkeypatch.setenv("IDEA_FINDER_DB", str(database))
    client = production_app().test_client()
    with closing(sqlite3.connect(database)) as writer:
        writer.execute("PRAGMA journal_mode=DELETE")
        writer.execute("BEGIN EXCLUSIVE")
        response = client.get("/")
        assert response.status_code == 503
        assert response.json == {"status": "database_busy"}
        assert client.get("/readyz").status_code == 503
        assert client.get("/healthz").status_code == 200
    assert client.get("/").status_code == 200
    assert client.get("/readyz").status_code == 200
    assert "idea_finder_sqlite_busy_total 1.0" in client.get("/metrics").text

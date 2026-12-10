from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from idea_finder.models import Analysis, Evidence, Insight, Post

if TYPE_CHECKING:
    from idea_finder.analyzer import Analyzer


class Result(TypedDict):
    source: str
    url: str
    published_at: str
    provider: str
    comments: int | None
    likes: int | None
    insight: Insight


class Store:
    def __init__(self, path: Path, *, timeout: float = 5) -> None:
        self.path = path
        self.timeout = timeout
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS results (
                    source TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    url TEXT NOT NULL,
                    published_at TEXT NOT NULL,
                    comments INTEGER,
                    likes INTEGER,
                    insight TEXT,
                    PRIMARY KEY (source, external_id, provider),
                    UNIQUE (url, provider)
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS snapshots (
                    source TEXT PRIMARY KEY,
                    etag TEXT,
                    generation INTEGER NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS evidence (
                    source TEXT NOT NULL,
                    key TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (source, key)
                )
            """)

    def snapshot(self, source: str) -> tuple[str | None, int]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT etag, generation FROM snapshots WHERE source = ?", (source,)
            ).fetchone()
            return (row["etag"], row["generation"]) if row else (None, 0)

    def replace_evidence(
        self, source: str, generation: int, etag: str | None, rows: list[Evidence]
    ) -> bool:
        if not rows or any(row.source != source for row in rows):
            raise ValueError("Invalid or empty evidence snapshot")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                "SELECT generation FROM snapshots WHERE source = ?", (source,)
            ).fetchone()
            if generation != (current["generation"] if current else 0):
                return False
            conn.execute("DELETE FROM evidence WHERE source = ?", (source,))
            conn.executemany(
                "INSERT INTO evidence VALUES (?, ?, ?)",
                [(source, row.key, row.model_dump_json()) for row in rows],
            )
            conn.execute(
                """INSERT INTO snapshots VALUES (?, ?, ?)
                   ON CONFLICT(source) DO UPDATE SET etag=excluded.etag,
                                                     generation=excluded.generation""",
                (source, etag, generation + 1),
            )
            return True

    def evidence(self) -> list[Evidence]:
        with self.connect() as conn:
            return [
                Evidence.model_validate_json(row["payload"])
                for row in conn.execute("SELECT payload FROM evidence ORDER BY source, key")
            ]

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=self.timeout)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def record(self, post: Post, analyzer: Analyzer) -> str:
        # Coordinate ingestion across processes without holding the SQLite writer lock.
        lock_path = self.path.resolve().with_suffix(self.path.suffix + ".ingest.lock")
        with closing(sqlite3.connect(lock_path, timeout=130)) as lock, lock:
            lock.execute("BEGIN IMMEDIATE")
            return self._record(post, analyzer)

    def _record(self, post: Post, analyzer: Analyzer) -> str:
        identity = (analyzer.name, post.source, post.external_id, str(post.url))
        predicate = "provider = ? AND ((source = ? AND external_id = ?) OR url = ?)"
        with self.connect() as conn:
            existing = conn.execute(f"SELECT 1 FROM results WHERE {predicate}", identity).fetchone()
        analysis = (
            None
            if existing
            else Analysis.model_validate_json(analyzer.analyze(post.text).model_dump_json())
        )
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            duplicate = conn.execute(
                f"""UPDATE results SET comments = ?, likes = ? WHERE {predicate}
                    AND (comments IS NOT ? OR likes IS NOT ?)""",
                (post.comments, post.likes, *identity, post.comments, post.likes),
            )
            if (
                duplicate.rowcount
                or conn.execute(f"SELECT 1 FROM results WHERE {predicate}", identity).fetchone()
            ):
                return "skipped"
            # An offline restore or external deletion may have invalidated the initial lookup.
            if analysis is None:
                raise RuntimeError("Existing classification disappeared. Retry ingestion.")
            insight = analysis.insight
            conn.execute(
                """INSERT INTO results
                   (source, external_id, provider, url, published_at, comments, likes, insight)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    post.source,
                    post.external_id,
                    analyzer.name,
                    str(post.url),
                    post.published_at.isoformat(),
                    post.comments,
                    post.likes,
                    insight.model_dump_json() if insight else None,
                ),
            )
            return "relevant" if insight else "irrelevant"

    def results(self) -> list[Result]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT source, url, published_at, provider, comments, likes, insight
                   FROM results WHERE insight IS NOT NULL
                   ORDER BY published_at DESC, url, provider"""
            )
            return [
                Result(
                    source=row["source"],
                    url=row["url"],
                    published_at=row["published_at"],
                    provider=row["provider"],
                    comments=row["comments"],
                    likes=row["likes"],
                    insight=Insight.model_validate_json(row["insight"]),
                )
                for row in rows
            ]

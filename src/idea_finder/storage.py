import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypedDict

from idea_finder.analyzer import Analyzer
from idea_finder.models import Analysis, Insight, Post


class Result(TypedDict):
    source: str
    url: str
    published_at: str
    provider: str
    comments: int | None
    likes: int | None
    insight: Insight


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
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

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=90)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def record(self, post: Post, analyzer: Analyzer) -> str:
        # Serialize writers across the lookup and model call. WAL keeps reads available.
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            duplicate = conn.execute(
                """UPDATE results SET comments = ?, likes = ?
                   WHERE provider = ? AND ((source = ? AND external_id = ?) OR url = ?)""",
                (
                    post.comments,
                    post.likes,
                    analyzer.name,
                    post.source,
                    post.external_id,
                    str(post.url),
                ),
            )
            if duplicate.rowcount:
                return "skipped"

            analysis = Analysis.model_validate_json(analyzer.analyze(post.text).model_dump_json())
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

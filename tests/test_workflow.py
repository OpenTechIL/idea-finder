import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from pydantic import ValidationError

from idea_finder.analyzer import DemoAnalyzer, redact_contacts
from idea_finder.dashboard import create_app
from idea_finder.models import Analysis
from idea_finder.pipeline import ingest
from idea_finder.scrapers.sample import SampleSource
from idea_finder.storage import Store


def test_offline_workflow(tmp_path: Path) -> None:
    store = Store(tmp_path / "results.db")
    assert ingest(SampleSource(), DemoAnalyzer(), store, 10) == {
        "relevant": 3,
        "irrelevant": 1,
        "skipped": 0,
    }
    assert ingest(SampleSource(), DemoAnalyzer(), store, 10)["skipped"] == 4
    dashboard = create_app(store).test_client()
    page = dashboard.get(
        "/",
        query_string={
            "q": "חציה",
            "city": "חיפה",
            "min_score": 5,
            "category": "Transport & parking",
        },
    )
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "1 of 3 results" in html
    assert "מעבר החציה" in html
    assert "ספריית משחקים" not in html
    assert dashboard.get("/?min_score=0").status_code == 400
    with store.connect() as conn:
        assert conn.execute("SELECT count(*) FROM results").fetchone()[0] == 4


def test_validation_rejects_bad_model_output() -> None:
    insight = DemoAnalyzer().analyze(SampleSource().fetch(1)[0].text).insight
    assert insight is not None
    for edits in ({"potential": "5"}, {"potential": 6}, {"category": "Wrong"}, {"extra": 0}):
        with pytest.raises(ValidationError):
            Analysis.model_validate_json(json.dumps({"insight": insight.model_dump() | edits}))


def test_concurrent_scans_share_one_analysis(tmp_path: Path) -> None:
    store = Store(tmp_path / "results.db")
    post = SampleSource().fetch(1)[0]

    class CountingAnalyzer(DemoAnalyzer):
        calls = 0

        def analyze(self, text: str) -> Analysis:
            self.calls += 1
            return super().analyze(text)

    analyzer = CountingAnalyzer()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(store.record, post, analyzer)
        second = pool.submit(store.record, post, analyzer)
        assert sorted((first.result(), second.result())) == ["relevant", "skipped"]
    assert analyzer.calls == 1
    assert len(store.results()) == 1


def test_failure_can_be_retried(tmp_path: Path) -> None:
    class FailingAnalyzer(DemoAnalyzer):
        def analyze(self, text: str) -> Analysis:
            raise ValueError("test failure")

    store = Store(tmp_path / "results.db")
    post = SampleSource().fetch(1)[0]
    with pytest.raises(ValueError, match="test failure"):
        store.record(post, FailingAnalyzer())
    assert store.record(post, DemoAnalyzer()) == "relevant"


def test_contact_patterns_are_redacted() -> None:
    text = "Reach @resident at test@example.invalid or +972 50-000-0000"
    assert redact_contacts(text) == "Reach [redacted] at [redacted] or [redacted]"

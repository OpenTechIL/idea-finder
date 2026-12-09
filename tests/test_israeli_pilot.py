import csv
import io
import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from idea_finder.analyzer import OllamaAnalyzer
from idea_finder.dashboard import create_app
from idea_finder.pipeline import ingest
from idea_finder.scrapers.http import PublicHTTP
from idea_finder.scrapers.tel_aviv import FIELDS
from idea_finder.scrapers.tel_aviv_sample import SOURCE, TOPICS, TelAviv106Sample
from idea_finder.storage import Store


def test_tel_aviv_pilot_to_dashboard(tmp_path: Path) -> None:
    output = io.StringIO()
    writer = csv.DictWriter(
        output, fieldnames=[*sorted(FIELDS), "description", "new_neighborhood"], delimiter=";"
    )
    writer.writeheader()
    for value, count in (("מידע", "1"), ("קריאת שירות", "2"), ("קריאת שירות", "1")):
        writer.writerow(
            {
                "new_level3idName": TOPICS[0],
                "Value": value,
                "cnt_incidentId": count,
                "year_create": "2025",
                "month_create": "1",
                "description": "Private Example test@example.invalid",
                "new_neighborhood": "Example neighborhood",
            }
        )
    model_calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal model_calls
        if request.method == "GET":
            assert request.url.host == "saopendata.blob.core.windows.net"
            return httpx.Response(200, content=output.getvalue().encode("utf-16"))
        model_calls += 1
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        assert body["format"]["required"] == ["insight"]
        assert "בדיקת סף" in body["messages"][0]["content"]
        assert "תחזוקת תחנות אוטובוס" in body["messages"][0]["content"]
        assert TOPICS[0] in body["messages"][1]["content"]
        assert "Private Example" not in body["messages"][1]["content"]
        assert "Example neighborhood" not in body["messages"][1]["content"]
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "message": {
                    "content": json.dumps(
                        {
                            "insight": {
                                "summary": TOPICS[0],
                                "category": "Sanitation & cleanliness",
                                "item_type": "Problem or complaint",
                                "city": "תל אביב-יפו",
                                "potential": 3,
                                "technology_suggestion": None,
                            },
                        }
                    )
                },
            },
        )

    store = Store(tmp_path / "pilot.sqlite3")
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        source = TelAviv106Sample(PublicHTTP(client, interval=0))
        analyzer = OllamaAnalyzer(client, "http://localhost:11434", "test", pilot=True)
        assert analyzer.name != OllamaAnalyzer(client, "http://localhost:11434", "test").name
        assert ingest(source, analyzer, store, 1)["relevant"] == 1
        assert ingest(source, analyzer, store, 1)["skipped"] == 1
    assert model_calls == 1
    result = create_app(store).test_client().get("/", query_string={"lang": "he", "source": SOURCE})
    assert result.status_code == 200
    page = result.get_data(as_text=True)
    assert 'lang="he" dir="rtl"' in page
    assert all(label in page for label in ("עיר", "קטגוריה", "פוטנציאל מזערי"))
    assert TOPICS[0] in page
    assert "PniyotKriyot106.csv#row=4" in page


def test_ollama_rejects_bad_schema() -> None:
    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"done": True, "done_reason": "stop", "message": {"content": '{"insight": 4}'}},
        )

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(ValidationError),
    ):
        OllamaAnalyzer(client, "http://localhost:11434", "test").analyze("example")


def test_aggregate_refresh_failure_is_isolated(tmp_path: Path) -> None:
    from idea_finder.collection import collect
    from idea_finder.scrapers.tel_aviv import SOURCE as AGGREGATE_SOURCE
    from idea_finder.scrapers.tel_aviv import TelAviv106

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=sorted(FIELDS), delimiter=";")
    writer.writeheader()
    writer.writerow(
        {
            "new_level1idName": "איכות הסביבה",
            "new_level2idName": "רעש",
            "Value": "קריאת שירות",
            "cnt_incidentId": "15",
            "year_create": "2025",
            "month_create": "1",
            "k_rova": "03",
        }
    )

    class BrokenSource:
        name = "Broken example"

        def fetch(self, etag: str | None) -> None:
            raise ValueError("Example schema change")

    def respond(request: httpx.Request) -> httpx.Response:
        if request.headers.get("If-None-Match") == '"first"':
            return httpx.Response(304)
        return httpx.Response(
            200, content=output.getvalue().encode("utf-16"), headers={"ETag": '"first"'}
        )

    store = Store(tmp_path / "aggregates.sqlite3")
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        source = TelAviv106(PublicHTTP(client, interval=0))
        assert not collect(store, [BrokenSource(), source])
        assert collect(store, [source])
    assert store.snapshot(AGGREGATE_SOURCE) == ('"first"', 1)
    [evidence] = store.evidence()
    assert evidence.requests == 15
    assert evidence.area == "3"
    response = create_app(store).test_client().get("/")
    assert b"Noise disturbances" in response.data
    assert b'<meter min="0" max="15" value="15"' in response.data

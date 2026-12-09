import json

import httpx
import pytest

from idea_finder.analyzer import OllamaAnalyzer, OpenAIAnalyzer
from idea_finder.scrapers import nyc311


def test_public_adapter_selects_only_needed_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nyc311, "sleep", lambda _: None)

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "data.cityofnewyork.us"
        assert request.url.params["$select"] == nyc311.FIELDS
        assert request.url.params["$limit"] == "2"
        return httpx.Response(
            200,
            json=[
                {
                    "unique_key": "123",
                    "created_date": "2025-01-15T09:00:00.000",
                    "complaint_type": "Street Condition",
                    "descriptor": "Pothole",
                }
            ],
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        [post] = nyc311.NYC311Source(client).fetch(2)
    assert post.external_id == "123"
    assert post.published_at.isoformat() == "2025-01-15T14:00:00+00:00"
    assert str(post.url).endswith("?unique_key=123")
    assert post.comments is None
    assert post.likes is None


def test_rate_limit_stops_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nyc311, "sleep", lambda _: None)

    def throttle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "30"})

    with httpx.Client(transport=httpx.MockTransport(throttle)) as client:
        with pytest.raises(ValueError, match="Retry-After: 30"):
            nyc311.NYC311Source(client).fetch(1)


def test_openai_structured_request_and_response() -> None:
    from openai import OpenAI

    def complete(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.url.path == "/v1/responses"
        assert body["text"]["format"]["strict"] is True
        assert body["store"] is False
        assert "test@example.invalid" not in body["input"]
        return httpx.Response(
            200,
            json={
                "id": "resp_test",
                "object": "response",
                "created_at": 0.0,
                "model": "gpt-4o-mini",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "id": "msg_test",
                        "status": "completed",
                        "content": [
                            {
                                "type": "output_text",
                                "annotations": [],
                                "text": '{"insight":null}',
                            }
                        ],
                    }
                ],
            },
        )

    analyzer = OpenAIAnalyzer("synthetic-key", "gpt-4o-mini")
    try:
        with httpx.Client(transport=httpx.MockTransport(complete)) as client:
            analyzer.client.close()
            analyzer.client = OpenAI(api_key="synthetic-key", http_client=client)
            assert (
                analyzer.analyze("Ask test@example.invalid for the opening hours").insight is None
            )
    finally:
        analyzer.client.close()


@pytest.mark.parametrize(
    ("failure", "attempts"),
    [(httpx.ConnectError, 2), (httpx.ReadTimeout, 1)],
)
def test_ollama_retries_only_before_submission(monkeypatch, failure, attempts):
    calls = 0
    monkeypatch.setattr("idea_finder.analyzer.sleep", lambda _: None)

    def unavailable(request):
        nonlocal calls
        calls += 1
        raise failure("test transport failure", request=request)

    with httpx.Client(transport=httpx.MockTransport(unavailable)) as client:
        analyzer = OllamaAnalyzer(client, "http://localhost:11434", "test")
        with pytest.raises(failure):
            analyzer.analyze("Synthetic pothole report")
    assert calls == attempts

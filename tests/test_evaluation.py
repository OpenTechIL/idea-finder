import json
from pathlib import Path

import httpx
import pytest

from idea_finder.analyzer import PILOT_PROMPT, OllamaAnalyzer
from idea_finder.evaluation import Case, Dataset, evaluate, main, score
from idea_finder.models import Category
from idea_finder.scrapers.tel_aviv_sample import TOPICS

FIXTURES = Path(__file__).resolve().parents[1] / "evaluation"
CATEGORY: Category = "Other"


def load(split: str) -> Dataset:
    return Dataset.model_validate_json((FIXTURES / f"{split}.json").read_bytes())


def test_original_datasets_are_separate_and_keep_label_provenance() -> None:
    pilot = load("pilot")
    holdout = load("held-out")
    assert len(pilot.cases) == len(holdout.cases) == 24
    assert [case.text.split(": ", 1)[1][:-1] for case in pilot.cases] == list(TOPICS)
    assert not {case.source_row for case in pilot.cases} & {c.source_row for c in holdout.cases}
    assert not {case.text for case in pilot.cases} & {case.text for case in holdout.cases}
    assert all(case.label_provenance == "ai_reference" for case in pilot.cases + holdout.cases)
    assert sum(case.expected_category is not None for case in pilot.cases) == 20
    assert [
        sum(case.stratum == s for case in holdout.cases)
        for s in ("relevant", "information", "ambiguous")
    ] == [8, 8, 8]


def test_metrics_with_misses_and_wrong_category() -> None:
    cases = {case.source_row: case for case in load("held-out").cases}
    result = score(
        [
            (cases[76], None),
            (cases[122], CATEGORY),
            (cases[248], CATEGORY),
            (cases[664], CATEGORY),
            (cases[766], None),
        ]
    )
    assert result == {
        "cases": 5,
        "true_positives": 2,
        "true_negatives": 1,
        "false_positives": 1,
        "false_negatives": 1,
        "accuracy": 3 / 5,
        "precision": 2 / 3,
        "recall": 2 / 3,
        "f1": 2 / 3,
        "category_correct": 1,
        "category_accuracy": 1 / 2,
        "end_to_end_category_accuracy": 1 / 3,
    }
    assert score([(cases[76], None)])["f1"] is None
    assert score([(cases[248], None)])["category_accuracy"] is None


def test_cache_identity_provenance_and_failed_inference(tmp_path: Path) -> None:
    dataset = load("held-out")
    first, second = dataset.cases[:2]
    second.label_provenance = "human_validated"
    dataset.cases = [first, second]
    calls = []
    fail = True

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"digest": "a", "size": 1024}]})
        payload = json.loads(request.content)
        assert payload["messages"][0]["content"].startswith(PILOT_PROMPT)
        calls.append(payload)
        if fail and second.text in payload["messages"][1]["content"]:
            return httpx.Response(
                200,
                json={
                    "done": True,
                    "done_reason": "length",
                    "message": {"content": '{"insight":null}'},
                },
            )
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "message": {"content": '{"insight":null}'},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        analyzer = OllamaAnalyzer(client, "http://localhost", "model:latest", pilot=True)
        result = evaluate(dataset, analyzer, "a", "1", tmp_path)
        assert result["label_groups"]["ai_reference"]["metrics"] is not None
        assert result["label_groups"]["human_validated"]["metrics"] is None
        assert result["performance"]["peak_observed_model_memory_bytes"] == 1024
        assert result["performance"]["throughput_records_per_second"] is not None
        fail = False
        result = evaluate(dataset, analyzer, "a", "1", tmp_path)
        assert result["performance"]["cache_hits"] == 1
        assert result["label_groups"]["human_validated"]["errors"] == 0
        cached = evaluate(dataset, analyzer, "a", "1", tmp_path)
        assert cached["performance"]["cache_hits"] == 2
        assert cached["performance"]["mean_latency_seconds"] is None
        assert len(calls) == 3
        assert evaluate(dataset, analyzer, "b", "1", tmp_path)["performance"]["cache_hits"] == 0
        assert evaluate(dataset, analyzer, "a", "2", tmp_path)["performance"]["cache_hits"] == 0
        assert (
            evaluate(dataset, analyzer, "a", "1", tmp_path, fresh=True)["performance"]["cache_hits"]
            == 0
        )
        first.text += " revised"
        assert evaluate(dataset, analyzer, "a", "1", tmp_path)["performance"]["cache_hits"] == 1
        analyzer.instructions += " revised"
        assert evaluate(dataset, analyzer, "a", "1", tmp_path)["performance"]["cache_hits"] == 0


def test_cli_writes_report_for_multiple_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_client = httpx.Client

    def handle(request: httpx.Request) -> httpx.Response:
        match request.url.path:
            case "/api/version":
                payload = {"version": "test"}
            case "/api/tags":
                payload = {"models": [{"name": f"{tag}:latest", "digest": tag} for tag in "ab"]}
            case "/api/chat":
                payload = {
                    "done": True,
                    "done_reason": "stop",
                    "message": {"content": '{"insight":null}'},
                }
            case _:
                return httpx.Response(404)
        return httpx.Response(200, json=payload)

    def mock_client(**kwargs: float) -> httpx.Client:
        return original_client(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx, "Client", mock_client)
    assert (
        main(
            [
                "--split",
                "pilot",
                "--model",
                "a",
                "--model",
                "b:latest",
                "--fixtures",
                str(FIXTURES),
                "--cache",
                str(tmp_path / "cache"),
                "--output",
                str(tmp_path),
            ]
        )
        == 0
    )
    result = json.loads((tmp_path / "results.json").read_text())
    assert result["split"] == "pilot"
    assert [run["configuration"]["model_digest"] for run in result["runs"]] == ["a", "b"]
    assert all(
        run["performance"]["peak_observed_model_memory_bytes"] is None for run in result["runs"]
    )
    report = (tmp_path / "comparison.md").read_text()
    assert "| a:latest | ai_reference |" in report
    assert "| b:latest | ai_reference |" in report


def test_fixture_rejects_inconsistent_labels() -> None:
    with pytest.raises(ValueError, match="expected category"):
        Case(
            source_row=12,
            text="test",
            expected_category=None,
            stratum="relevant",
            label_provenance="human_validated",
        )

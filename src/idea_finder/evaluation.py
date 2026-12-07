"""Offline fixtures and deterministic scoring for the unchanged Ollama classifier."""

import argparse
import hashlib
import json
import os
import statistics
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, TypedDict

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from idea_finder.analyzer import OllamaAnalyzer
from idea_finder.models import Analysis, Category, ShortText

Split = Literal["pilot", "held-out"]
Provenance = Literal["ai_reference", "human_validated"]


Metrics = dict[str, int | float | None]


class LabelGroup(TypedDict):
    errors: int
    metrics: Metrics | None
    by_stratum: dict[str, Metrics] | None


class Performance(TypedDict):
    cache_hits: int
    successful_live_calls: int
    failed_live_calls: int
    mean_latency_seconds: float | None
    median_latency_seconds: float | None
    throughput_records_per_second: float | None
    peak_observed_model_memory_bytes: int | None
    model_memory_samples: int


class Run(TypedDict):
    configuration: dict[str, str | int]
    label_groups: dict[Provenance, LabelGroup]
    performance: Performance
    predictions: list[dict[str, object]]


class Result(TypedDict):
    schema_version: int
    split: Split
    fixture_sha256: str
    runs: list[Run]


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_row: int = Field(gt=1)
    text: ShortText
    expected_category: Category | None
    stratum: Literal["relevant", "information", "ambiguous"]
    label_provenance: Provenance

    @model_validator(mode="after")
    def check_category(self) -> "Case":
        if (self.expected_category is not None) != (self.stratum == "relevant"):
            raise ValueError("Only relevant cases must have an expected category.")
        return self


class Dataset(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1]
    split: Split
    source_url: str
    source_etag: str
    source_period: str
    cases: list[Case] = Field(min_length=1)

    @model_validator(mode="after")
    def check_unique_cases(self) -> "Dataset":
        for keys in ([case.source_row for case in self.cases], [c.text for c in self.cases]):
            if len(set(keys)) != len(self.cases):
                raise ValueError("Duplicate source rows or inputs in fixture.")
        return self


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def score(labels: list[tuple[Case, Category | None]]) -> Metrics:
    tp = tn = fp = fn = category_correct = 0
    for case, predicted in labels:
        expected = case.expected_category
        if expected is None:
            if predicted is None:
                tn += 1
            else:
                fp += 1
        elif predicted is None:
            fn += 1
        else:
            tp += 1
            category_correct += predicted == expected

    return {
        "cases": len(labels),
        "true_positives": tp,
        "true_negatives": tn,
        "false_positives": fp,
        "false_negatives": fn,
        "accuracy": ratio(tp + tn, len(labels)),
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "category_correct": category_correct,
        "category_accuracy": ratio(category_correct, tp),
        "end_to_end_category_accuracy": ratio(category_correct, tp + fn),
    }


def write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    )
    temp_path = Path(temporary.name)
    try:
        with temporary:
            temporary.write(value)
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def write_json(path: Path, value: object) -> None:
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def get_api(client: httpx.Client, endpoint: str) -> httpx.Response:
    response = client.get(endpoint)
    response.raise_for_status()
    return response


def observed_memory(client: httpx.Client, base: str, model_digest: str) -> int | None:
    """Sample Ollama's reported loaded-model allocation, in bytes."""
    try:
        for model in get_api(client, base + "/api/ps").json()["models"]:
            size = model.get("size")
            if model.get("digest") == model_digest and type(size) is int and size > 0:
                return size
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return None


def evaluate(
    dataset: Dataset,
    analyzer: OllamaAnalyzer,
    model_digest: str,
    server_version: str,
    cache: Path,
    *,
    fresh: bool = False,
) -> Run:
    base = analyzer.endpoint.removesuffix("/api/chat")
    config: dict[str, str | int] = {
        "cache_schema": 1,
        "endpoint": base,
        "server_version": server_version,
        "model": analyzer.model,
        "model_digest": model_digest,
        "prompt_version": analyzer.name.rsplit(":", 1)[-1],
        "request_template_hash": digest(analyzer.request_payload("")),
    }
    predictions: list[dict[str, object]] = []
    labels: list[tuple[Case, Category | None]] = []
    durations: list[float] = []
    memory_samples: list[int] = []
    errors: dict[Provenance, int] = {}
    hits = 0
    for case in dataset.cases:
        input_hash = digest(case.text)
        key = digest({**config, "input_hash": input_hash})
        path = cache / dataset.split / f"{key}.json"
        row: dict[str, object] = {**case.model_dump(exclude={"text"}), "input_hash": input_hash}
        analysis = None
        if not fresh:
            try:
                analysis = Analysis.model_validate_json(path.read_bytes())
            except (FileNotFoundError, ValueError):
                pass
        cached = analysis is not None
        if analysis is None:
            started = time.perf_counter()
            try:
                analysis = analyzer.analyze(case.text)
            except (httpx.HTTPError, ValueError) as exc:
                errors[case.label_provenance] = errors.get(case.label_provenance, 0) + 1
                error: dict[str, object] = {"type": type(exc).__name__}
                if isinstance(exc, httpx.HTTPStatusError):
                    error["http_status"] = exc.response.status_code
                predictions.append({**row, "error": error})
                continue
            elapsed = time.perf_counter() - started
            durations.append(elapsed)
            row["latency_seconds"] = elapsed
            memory = observed_memory(analyzer.client, base, model_digest)
            if memory is not None:
                memory_samples.append(memory)
            write_text(path, analysis.model_dump_json() + "\n")
        hits += cached
        predicted = analysis.insight.category if analysis.insight else None
        labels.append((case, predicted))
        predictions.append({**row, "cached": cached, "predicted_category": predicted})

    groups: dict[Provenance, LabelGroup] = {}
    for provenance in sorted({case.label_provenance for case in dataset.cases}):
        group = [(case, pred) for case, pred in labels if case.label_provenance == provenance]
        error_count = errors.get(provenance, 0)
        groups[provenance] = {
            "errors": error_count,
            "metrics": score(group) if not error_count else None,
            "by_stratum": {
                stratum: score([(c, p) for c, p in group if c.stratum == stratum])
                for stratum in sorted({case.stratum for case, _ in group})
            }
            if not error_count
            else None,
        }
    return {
        "configuration": config,
        "label_groups": groups,
        "performance": {
            "cache_hits": hits,
            "successful_live_calls": len(durations),
            "failed_live_calls": sum(errors.values()),
            "mean_latency_seconds": statistics.mean(durations) if durations else None,
            "median_latency_seconds": statistics.median(durations) if durations else None,
            "throughput_records_per_second": len(durations) / sum(durations) if durations else None,
            "peak_observed_model_memory_bytes": max(memory_samples, default=None),
            "model_memory_samples": len(memory_samples),
        },
        "predictions": predictions,
    }


def report(result: Result) -> str:
    def cell(value: float | None, digits: int = 2) -> str:
        return "—" if value is None else f"{value:.{digits}f}"

    lines = [
        f"# Ollama comparison · {result['split']}",
        "",
        "| Model | Labels | Errors | Accuracy | Precision | Recall | F1 | FP | FN |"
        " Category accuracy | Live calls | Mean s | Records/s | Peak model MiB |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
        " ---: | ---: | ---: | ---: |",
    ]
    # The same JSON-compatible structure is written to disk and rendered here.
    for run in result["runs"]:
        perf = run["performance"]
        memory = perf["peak_observed_model_memory_bytes"]
        model = str(run["configuration"]["model"]).replace("|", r"\|")
        for provenance, group in run["label_groups"].items():
            metrics = group["metrics"] or {}
            values = [
                cell(metrics.get(key), 3) for key in ("accuracy", "precision", "recall", "f1")
            ]
            counts = [str(metrics.get(key, "—")) for key in ("false_positives", "false_negatives")]
            lines.append(
                "| "
                + " | ".join(
                    [
                        model,
                        provenance,
                        str(group["errors"]),
                        *values,
                        *counts,
                        cell(metrics.get("category_accuracy"), 3),
                        str(perf["successful_live_calls"]),
                        cell(perf["mean_latency_seconds"]),
                        cell(perf["throughput_records_per_second"]),
                        cell(memory / 1024**2 if memory is not None else None),
                    ]
                )
                + " |"
            )
    lines += [
        "",
        "Category accuracy uses correctly detected relevant cases.",
        "Performance uses successful live calls. Peak memory is the largest sampled model"
        " allocation reported by Ollama.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("pilot", "held-out"), required=True)
    parser.add_argument("--model", action="append", help="Installed Ollama tag. Repeat to compare.")
    parser.add_argument(
        "--endpoint", default=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    )
    parser.add_argument("--fixtures", type=Path, default=Path("evaluation"))
    parser.add_argument("--cache", type=Path, default=Path("data/evaluation/cache"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument(
        "--fresh", action="store_true", help="Run live inference and refresh cache."
    )
    args = parser.parse_args(argv)
    models = args.model or [os.getenv("OLLAMA_MODEL", "qwen3:4b-instruct")]
    models = list(
        dict.fromkeys(
            model if ":" in model.rsplit("/", 1)[-1] else model + ":latest" for model in models
        )
    )
    try:
        raw_dataset = (args.fixtures / f"{args.split}.json").read_bytes()
        dataset = Dataset.model_validate_json(raw_dataset)
        if dataset.split != args.split:
            raise ValueError("Requested split does not match fixture split.")
        with httpx.Client(timeout=args.timeout) as client:
            analyzers = [
                OllamaAnalyzer(client, args.endpoint, model, pilot=True) for model in models
            ]
            base = analyzers[0].endpoint.removesuffix("/api/chat")
            version = get_api(client, base + "/api/version").json()["version"]
            tags = get_api(client, base + "/api/tags").json()["models"]
            digests = {tag["name"]: tag["digest"] for tag in tags}
            for model in models:
                if not digests.get(model):
                    raise ValueError(f"Ollama model {model!r} was not found in installed tags.")
            runs = [
                evaluate(
                    dataset,
                    analyzer,
                    digests[analyzer.model],
                    version,
                    args.cache,
                    fresh=args.fresh,
                )
                for analyzer in analyzers
            ]
        result: Result = {
            "schema_version": 1,
            "split": dataset.split,
            "fixture_sha256": hashlib.sha256(raw_dataset).hexdigest(),
            "runs": runs,
        }
        write_json(args.output / "results.json", result)
        write_text(args.output / "comparison.md", report(result))
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Evaluation failed: {exc}\n")
    return int(any("error" in row for run in runs for row in run["predictions"]))


if __name__ == "__main__":
    raise SystemExit(main())

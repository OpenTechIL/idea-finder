"""Closed-loop HTTP and inference benchmarks using disposable local services."""

import argparse
import json
import math
import os
import platform
import socket
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep

import httpx

from idea_finder.analyzer import OllamaAnalyzer
from idea_finder.storage import Store


@contextmanager
def service(command, directory, health, **env):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    address = f"127.0.0.1:{port}"
    url = f"http://{address}"
    log = Path(directory) / f"{command[0]}-{port}.log"
    with log.open("w") as output:
        process = subprocess.Popen(
            [part.format(address=address) for part in command],
            env=os.environ
            | {key: str(value).format(address=address) for key, value in env.items()},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = monotonic() + 20
            while process.poll() is None and monotonic() < deadline:
                try:
                    if httpx.get(url + health, timeout=1, trust_env=False).is_success:
                        break
                except httpx.TransportError:
                    pass
                sleep(0.1)
            else:
                raise RuntimeError(log.read_text()[-4000:])
            yield url, process.pid
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def batch(concurrency, count, operation, *, timeout=10):
    barrier = Barrier(concurrency, timeout=30)

    def worker(index):
        results = []
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            barrier.wait()
            for sequence in range(index, count, concurrency):
                start = monotonic()
                try:
                    status, size = operation(client, sequence)
                except (httpx.HTTPError, ValueError) as error:
                    status, size = type(error).__name__, 0
                results.append((monotonic() - start, status, size))
        return results

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        start = monotonic()
        outcomes = [row for group in pool.map(worker, range(concurrency)) for row in group]
        elapsed = monotonic() - start
    durations = sorted(duration for duration, _, _ in outcomes)
    successes = sorted(duration for duration, status, _ in outcomes if status == "200")
    statuses = Counter(status for _, status, _ in outcomes)
    return {
        "concurrency": concurrency,
        "requests": count,
        "statuses": dict(statuses),
        "error_rate": 1 - statuses["200"] / count,
        "throughput": count / elapsed,
        "successful_per_second": statuses["200"] / elapsed,
        "successful_p95_ms": (
            1000 * successes[math.ceil(len(successes) * 0.95) - 1] if successes else None
        ),
        "units_per_second": sum(size for _, _, size in outcomes) / elapsed,
        **{f"p{p}_ms": 1000 * durations[math.ceil(count * p / 100) - 1] for p in (50, 95, 99)},
    }


def fixture(database, count):
    with Store(database).connect() as conn:
        conn.executemany(
            "INSERT INTO results VALUES ('fixture', ?, 'demo', ?, '2024-01-01', NULL, NULL, ?)",
            (
                (
                    str(index),
                    f"https://example.test/{index}",
                    json.dumps(
                        dict(
                            summary=f"Pothole report {index}",
                            category="Transport & parking",
                            item_type="Problem or complaint",
                            city="Haifa",
                            potential=3,
                            technology_suggestion=None,
                        )
                    ),
                )
                for index in range(count)
            ),
        )


def resources(parent):
    children = Path(f"/proc/{parent}/task/{parent}/children").read_text().split()
    pid = children[0]
    stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (
        (int(stat[11]) + int(stat[12])) / os.sysconf("SC_CLK_TCK"),
        int(stat[21]) * os.sysconf("SC_PAGE_SIZE"),
    )


def http(args, directory):
    database = Path(directory) / "benchmark.sqlite3"
    fixture(database, args.rows)
    command = [
        "gunicorn",
        "--bind={address}",
        "--threads=4",
        "--config=python:idea_finder.gunicorn_config",
        "idea_finder.operations:production_app()",
    ]
    with service(command, directory, "/readyz", IDEA_FINDER_DB=database) as (url, pid):

        def request(client, sequence):
            path = ("/", "/?lang=he", "/?q=pothole", "/?q=missing")[sequence % 4]
            response = client.get(url + path)
            return str(response.status_code), len(response.content)

        batch(1, 12, request)
        results = []
        for concurrency in args.concurrency:
            cpu_before, _ = resources(pid)
            start = monotonic()
            result = batch(concurrency, args.requests, request)
            cpu_after, rss = resources(pid)
            result.update(
                worker_cpu_cores=(cpu_after - cpu_before) / (monotonic() - start),
                worker_rss_bytes=rss,
            )
            results.append(result)
        disk = sum(item.stat().st_size for item in database.parent.glob("benchmark.sqlite3*"))
    return {"rows": args.rows, "sqlite_bytes": disk, "stages": results}


def llm(args, directory):
    with (
        service(
            ["ollama", "serve"],
            directory,
            "/api/tags",
            OLLAMA_HOST="{address}",
            OLLAMA_NOPRUNE=1,
            OLLAMA_MODELS=args.models,
            OLLAMA_NUM_PARALLEL=args.parallel,
            OLLAMA_MAX_QUEUE=8,
            OLLAMA_MAX_LOADED_MODELS=1,
            CUDA_VISIBLE_DEVICES="-1",
            ROCR_VISIBLE_DEVICES="-1",
        ) as (url, _),
        httpx.Client(timeout=10, trust_env=False) as client,
    ):
        models = client.get(url + "/api/tags").raise_for_status().json()["models"]
        model = next(item for item in models if item["name"] == args.model)
        from idea_finder.analyzer import OllamaResponse, sanitize_analysis
        from idea_finder.models import Analysis

        def infer(client, sequence):
            if args.generation:
                response = client.post(
                    url + "/api/generate",
                    json={
                        "model": args.model,
                        "stream": False,
                        "prompt": f"Name ways a city can maintain roads. Case {sequence}.",
                        "options": {"num_predict": 48, "temperature": 0, "seed": 42},
                    },
                )
                if not response.is_success:
                    return str(response.status_code), 0
                body = response.json()
                return ("200", body["eval_count"]) if body.get("done") else ("incomplete", 0)
            analyzer = OllamaAnalyzer(client, url, args.model)
            payload = analyzer.request_payload(f"A dangerous pothole on public road {sequence}.")
            response = client.post(analyzer.endpoint, json=payload)
            if not response.is_success:
                return str(response.status_code), 0
            output = OllamaResponse.model_validate_json(response.content)
            if not output.done or output.done_reason != "stop":
                return "incomplete", 0
            sanitize_analysis(Analysis.model_validate_json(output.message.content))
            return "200", response.json()["eval_count"]

        cold = batch(1, 1, infer, timeout=90)
        stages = []
        for concurrency in args.concurrency:
            result = batch(concurrency, args.requests, infer, timeout=90)
            running = client.get(url + "/api/ps").raise_for_status().json()["models"]
            result["ollama_loaded_bytes"] = sum(item["size"] for item in running)
            result["ollama_vram_bytes"] = sum(item["size_vram"] for item in running)
            stages.append(result)
        return {
            "model": model,
            "parallel": args.parallel,
            "workload": "generation" if args.generation else "classification",
            "cold": cold,
            "stages": stages,
            "version": client.get(url + "/api/version").raise_for_status().json()["version"],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["http", "llm"])
    parser.add_argument("--requests", type=int)
    parser.add_argument("--rows", type=int, default=400)
    parser.add_argument("--concurrency", type=int, nargs="+")
    parser.add_argument("--model", default="gemma3:1b")
    parser.add_argument("--models", type=Path, default=Path.home() / ".ollama/models")
    parser.add_argument("--parallel", type=int, default=1)
    parser.add_argument("--generation", action="store_true", help="Run bounded raw generation.")
    parser.add_argument("--gate", action="store_true", help="Check the HTTP CI budget.")
    parser.add_argument("--baseline", type=Path, help="Compare HTTP against a same-host run.")
    args = parser.parse_args()
    if args.requests is None:
        args.requests = 120 if args.mode == "http" else 8
    if args.concurrency is None:
        args.concurrency = [1, 4, 8, 16] if args.mode == "http" else [1, 2, 4]
    if (
        not 1 <= args.rows
        or not 1 <= args.parallel <= 8
        or any(not 1 <= level <= min(64, args.requests) for level in args.concurrency)
    ):
        parser.error(
            "Use positive rows, parallelism 1–8 and concurrency 1–64 within request count."
        )
    if (args.gate or args.baseline) and args.mode != "http":
        parser.error("The HTTP regression checks require HTTP mode.")
    with tempfile.TemporaryDirectory(prefix="idea-finder-perf-") as directory:
        result = (http if args.mode == "http" else llm)(args, directory)
    result["host"] = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "available_cpus": len(os.sched_getaffinity(0)),
    }
    print(json.dumps(result, indent=2))
    if args.gate and any(
        stage["error_rate"] or stage["p95_ms"] > 150 or stage["successful_per_second"] < 40
        for stage in result["stages"]
    ):
        return 1
    if args.baseline:
        previous = json.loads(args.baseline.read_text())
        keys = ("concurrency", "requests")
        if (
            previous["host"] != result["host"]
            or previous["rows"] != result["rows"]
            or [tuple(stage[key] for key in keys) for stage in previous["stages"]]
            != [tuple(stage[key] for key in keys) for stage in result["stages"]]
        ):
            parser.error("Baseline host metadata, row count and workload must match.")
        for old, new in zip(previous["stages"], result["stages"], strict=True):
            old_p95 = old.get("successful_p95_ms")
            new_p95 = new.get("successful_p95_ms")
            if (
                new["error_rate"] > old["error_rate"] + 0.01
                or new["successful_per_second"] < old["successful_per_second"] * 0.8
                or (old_p95 is not None and (new_p95 is None or new_p95 > old_p95 * 1.25))
            ):
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

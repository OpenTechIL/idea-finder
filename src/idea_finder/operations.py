import argparse
import json
import logging
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from urllib.request import urlopen

from flask import Flask, Response, g, request
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    ProcessCollector,
    generate_latest,
)
from werkzeug.exceptions import HTTPException

from idea_finder.dashboard import create_app
from idea_finder.storage import Store


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
                **getattr(record, "fields", {}),
            }
        )


def production_app() -> Flask:
    store = Store(Path(os.environ["IDEA_FINDER_DB"]), timeout=0.25)
    app = create_app(store)
    registry = CollectorRegistry()
    ProcessCollector(registry=registry)
    requests = Counter(
        "idea_finder_http_requests",
        "Completed HTTP requests",
        ["route", "status"],
        registry=registry,
    )
    duration = Histogram(
        "idea_finder_http_request_duration_seconds",
        "HTTP response duration",
        ["route"],
        registry=registry,
    )

    slots = BoundedSemaphore(int(os.getenv("IDEA_FINDER_DASHBOARD_SLOTS", "3")))
    active = Gauge("idea_finder_dashboard_active", "Admitted dashboard requests", registry=registry)
    readiness = Gauge("idea_finder_ready", "Latest SQLite readiness result", registry=registry)
    busy = Counter("idea_finder_sqlite_busy", "SQLite contention failures", registry=registry)

    @app.get("/healthz")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def ready() -> tuple[dict[str, str], int]:
        try:
            with store.connect() as conn:
                for table in ("results", "evidence", "snapshots"):
                    conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
        except sqlite3.Error:
            readiness.set(0)
            return {"status": "unavailable"}, 503
        readiness.set(1)
        return {"status": "ok"}, 200

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(registry), content_type=CONTENT_TYPE_LATEST)

    @app.before_request
    def start() -> Response | None:
        g.started_at = monotonic()
        if request.endpoint == "dashboard":
            if not slots.acquire(blocking=False):
                return unavailable("overloaded")
            g.dashboard_slot = True
            active.inc()
        return None

    def unavailable(status: str) -> Response:
        return Response(
            json.dumps({"status": status}),
            503,
            headers={"Retry-After": "1"},
            mimetype="application/json",
        )

    @app.teardown_request
    def release(_error: BaseException | None) -> None:
        if g.pop("dashboard_slot", False):
            active.dec()
            slots.release()

    @app.after_request
    def observe(response: Response) -> Response:
        if request.endpoint in {"live", "ready", "metrics"}:
            return response
        route = request.url_rule.rule if request.url_rule else "unmatched"
        elapsed = monotonic() - g.started_at
        requests.labels(route, str(response.status_code)).inc()
        duration.labels(route).observe(elapsed)
        app.logger.info(
            "http_request",
            extra={
                "fields": {
                    "method": request.method,
                    "route": route,
                    "status": response.status_code,
                    "duration_ms": round(elapsed * 1000, 2),
                }
            },
        )
        return response

    @app.errorhandler(Exception)
    def internal_error(error: Exception) -> HTTPException | Response | tuple[dict[str, str], int]:
        if isinstance(error, HTTPException):
            return error
        if isinstance(error, sqlite3.OperationalError):
            code = getattr(error, "sqlite_errorcode", 0)
            if code & 255 in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                busy.inc()
                return unavailable("database_busy")
        app.logger.error(
            "request_failed", extra={"fields": {"exception_type": type(error).__name__}}
        )
        return {"status": "internal_error"}, 500

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["probe"])
    parser.parse_args()
    with urlopen("http://127.0.0.1:8000/readyz", timeout=3) as response:
        response.read()


if __name__ == "__main__":
    main()

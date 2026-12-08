import argparse
import json
import logging
import os
import sqlite3
import sys
from pathlib import Path
from time import sleep

import httpx
from dotenv import load_dotenv
from openai import OpenAIError
from pydantic import ValidationError

from idea_finder.analyzer import Analyzer, DemoAnalyzer, OllamaAnalyzer, OpenAIAnalyzer
from idea_finder.collection import SOURCES, collect
from idea_finder.config import secret
from idea_finder.dashboard import create_app
from idea_finder.pipeline import ingest
from idea_finder.scrapers import Source
from idea_finder.scrapers.http import PublicHTTP
from idea_finder.scrapers.nyc311 import NYC311Source
from idea_finder.scrapers.sample import SampleSource
from idea_finder.scrapers.tel_aviv_sample import TelAviv106Sample
from idea_finder.storage import Store


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Municipal Idea & Pain-Point Finder")
    parser.add_argument(
        "--db", type=Path, default=os.getenv("IDEA_FINDER_DB") or "data/ideas.sqlite3"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    scan = commands.add_parser("ingest", help="Analyze public records or synthetic samples")
    scan.add_argument(
        "--source", choices=["sample", "nyc311", "telaviv106-sample"], default="sample"
    )
    scan.add_argument("--file", type=Path, help="Local JSON file in the sample format")
    scan.add_argument(
        "--provider",
        choices=["openai", "ollama", "demo"],
        default=os.getenv("IDEA_FINDER_PROVIDER") or "openai",
    )
    scan.add_argument("--limit", type=int, choices=range(1, 101), default=25, metavar="1–100")
    export = commands.add_parser("export", help="Write relevant rows as JSON to stdout")
    export.add_argument("--evidence", action="store_true", help="Export aggregate evidence")
    for command in ("collect", "scheduler"):
        public = commands.add_parser(command, help="Collect official Israeli 106 statistics")
        public.add_argument("--sources", default=os.getenv("IDEA_FINDER_SOURCES") or "haifa106")
        if command == "scheduler":
            public.add_argument(
                "--interval", type=int, default=os.getenv("IDEA_FINDER_INTERVAL") or "86400"
            )
    serve = commands.add_parser("serve", help="Start the local dashboard")
    serve.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()
    if args.command == "ingest" and args.provider not in {"openai", "ollama", "demo"}:
        parser.error("Choose an analysis provider from openai, ollama or demo.")
    try:
        return run(args, parser)
    except ValidationError:
        print("Source data or model output failed schema validation.", file=sys.stderr)
    except OpenAIError as exc:
        print(
            f"OpenAI request failed ({type(exc).__name__}). Check model and key.", file=sys.stderr
        )
    except httpx.HTTPError as exc:
        print(f"Public source request failed ({type(exc).__name__}).", file=sys.stderr)
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(str(exc), file=sys.stderr)
    return 1


def run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.command == "ingest":
        if args.file and args.source != "sample":
            parser.error("--file is supported only with the sample adapter")
        analyzer: Analyzer
        if args.provider == "demo":
            if args.source != "sample" or args.file:
                parser.error("The demo classifier works only with the bundled synthetic records.")
            analyzer = DemoAnalyzer()
        elif args.provider == "openai":
            key = secret("OPENAI_API_KEY")
            if not key:
                parser.error(
                    "Set OPENAI_API_KEY or OPENAI_API_KEY_FILE before using the OpenAI provider."
                )
            analyzer = OpenAIAnalyzer(key, os.getenv("OPENAI_MODEL") or "gpt-4o-mini")
        with httpx.Client(
            timeout=httpx.Timeout(120, connect=10),
            headers={"User-Agent": "OpenTechIL-IdeaFinder/0.1"},
        ) as client:
            if args.provider == "ollama":
                analyzer = OllamaAnalyzer(
                    client,
                    os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434",
                    os.getenv("OLLAMA_MODEL") or "qwen2.5:3b",
                    pilot=args.source == "telaviv106-sample",
                )
            source: Source = SampleSource(args.file)
            if args.source == "nyc311":
                source = NYC311Source(client, secret("NYC_OPEN_DATA_APP_TOKEN"))
            elif args.source == "telaviv106-sample":
                source = TelAviv106Sample(PublicHTTP(client))
            print(json.dumps(ingest(source, analyzer, Store(args.db), args.limit)))
        return 0

    store = Store(args.db)
    if args.command in {"collect", "scheduler"}:
        names = list(dict.fromkeys(name.strip() for name in args.sources.split(",")))
        if any(name not in SOURCES for name in names):
            parser.error(f"Choose sources from {', '.join(SOURCES)}")
        if args.command == "scheduler" and args.interval < 3600:
            parser.error("Set a polling interval of at least 3600 seconds.")
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        with httpx.Client(
            timeout=httpx.Timeout(45, connect=10),
            headers={"User-Agent": "OpenTechIL-IdeaFinder/0.2"},
        ) as client:
            http = PublicHTTP(client)
            sources = [SOURCES[name](http) for name in names]
            try:
                while True:
                    success = collect(store, sources)
                    if args.command == "collect":
                        return 0 if success else 1
                    sleep(args.interval)
            except KeyboardInterrupt:
                return 130
    if args.command == "serve":
        create_app(store).run(host="127.0.0.1", port=args.port)
    elif args.evidence:
        print(
            json.dumps(
                [row.model_dump(mode="json") for row in store.evidence()], ensure_ascii=False
            )
        )
    else:
        results = [
            {**row, "insight": row["insight"].model_dump(mode="json")} for row in store.results()
        ]
        print(json.dumps(results, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

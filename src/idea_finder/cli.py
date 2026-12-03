import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv
from openai import OpenAIError
from pydantic import ValidationError

from idea_finder.analyzer import Analyzer, DemoAnalyzer, OpenAIAnalyzer
from idea_finder.dashboard import create_app
from idea_finder.pipeline import ingest
from idea_finder.scrapers import Source
from idea_finder.scrapers.nyc311 import NYC311Source
from idea_finder.scrapers.sample import SampleSource
from idea_finder.storage import Store


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Municipal Idea & Pain-Point Finder")
    parser.add_argument(
        "--db", type=Path, default=os.getenv("IDEA_FINDER_DB") or "data/ideas.sqlite3"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    scan = commands.add_parser("ingest", help="Analyze public records or synthetic samples")
    scan.add_argument("--source", choices=["sample", "nyc311"], default="sample")
    scan.add_argument("--file", type=Path, help="Local JSON file in the sample format")
    scan.add_argument("--provider", choices=["openai", "demo"], default="openai")
    scan.add_argument("--limit", type=int, choices=range(1, 101), default=25, metavar="1–100")
    commands.add_parser("export", help="Write relevant rows as JSON to stdout")
    serve = commands.add_parser("serve", help="Start the local dashboard")
    serve.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()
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
        else:
            key = os.getenv("OPENAI_API_KEY")
            if not key:
                parser.error("Set OPENAI_API_KEY before using the OpenAI provider.")
            analyzer = OpenAIAnalyzer(key, os.getenv("OPENAI_MODEL") or "gpt-4o-mini")
        with httpx.Client(
            timeout=15, headers={"User-Agent": "OpenTechIL-IdeaFinder/0.1"}
        ) as client:
            source: Source = SampleSource(args.file)
            if args.source == "nyc311":
                source = NYC311Source(client, os.getenv("NYC_OPEN_DATA_APP_TOKEN"))
            print(json.dumps(ingest(source, analyzer, Store(args.db), args.limit)))
        return 0

    store = Store(args.db)
    if args.command == "serve":
        create_app(store).run(host="127.0.0.1", port=args.port)
    else:
        results = [
            {**row, "insight": row["insight"].model_dump(mode="json")} for row in store.results()
        ]
        print(json.dumps(results, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

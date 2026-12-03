# Municipal Idea & Pain-Point Finder

OpenTechIL's Python tool collects public municipal records, classifies problems, proposed
solutions and existing initiatives, and presents the findings in a searchable dashboard.
It supports Hebrew and English source text.

## Quick start

Requires Python 3.11 or newer. From the repository root:

```sh
python -m venv .venv
```

Activate the environment with `.\.venv\Scripts\Activate.ps1` in PowerShell or
`source .venv/bin/activate` on macOS/Linux, then run:

```sh
python -m pip install -e .
idea-finder --db data/demo.sqlite3 ingest --provider demo
idea-finder --db data/demo.sqlite3 serve
```

Open [the dashboard](http://127.0.0.1:8000). The bundled data is synthetic. The offline
classifier recognizes these four fixtures only. A first run reports three relevant records
and one irrelevant record. Running it again against the same database skips all four.
Filter by city, category and minimum potential, or search the summary and suggestion.

## Run with OpenAI and live public data

Copy `.env.example` to `.env` and fill in `OPENAI_API_KEY`. The default `OPENAI_MODEL`
is `gpt-4o-mini`. An alternative model must support Responses API Structured Outputs.
Environment variables take precedence over `.env`. The default database is
`data/ideas.sqlite3`, configurable with `IDEA_FINDER_DB` or the global `--db` flag.

```sh
idea-finder ingest --source sample --provider openai
idea-finder ingest --source nyc311 --provider openai --limit 25
idea-finder serve
idea-finder export > data/findings.json
```

Use `--file path/to/records.json` with the sample adapter to run the POC on a local JSON
array. Each record follows [the sample format](src/idea_finder/scrapers/sample.json):
source label, stable external ID, public HTTP(S) URL, publication timestamp, and source
text. Optional nonnegative `comments` and `likes` use null when unavailable. Only submit
cleared public records and remove names, contact information, and other identifiers first.

[NYC 311](https://data.cityofnewyork.us/resource/erm2-nwe9) exposes municipal complaints
through an official public endpoint. This adapter requests the ID, creation timestamp,
complaint type and descriptor. It links to the individual public API record and converts NYC
local timestamps to UTC. The dataset does not publish discussion or engagement information.
The adapter makes one request per scan for the latest 1–100 records, waits one second before
the request, and stops on HTTP 429. Observe the reported Retry-After before rerunning. A
[optional Socrata app token](https://dev.socrata.com/docs/app-tokens.html) can be configured
with `NYC_OPEN_DATA_APP_TOKEN`. Schedule scans at a cadence appropriate for the dataset,
which updates daily. This scan window is intended for recent findings. Busy periods can
produce more records than the window captures.

## Implementation

- `scrapers/` implements the `Source` protocol, whose `fetch(limit)` yields normalized
  `Post` records. To add a source, implement the protocol and wire it into the CLI.
  Select only fields needed for classification and links. Use a stable source name,
  stable IDs, canonical public URLs, and publication dates with timezone offsets.
  Confirm the publisher's collection and reuse rules before enabling the adapter.
- `analyzer.py` implements the replaceable `Analyzer` protocol. A provider declares a
  stable `name` and returns a validated `Analysis` from `analyze(text)`. To enable a new
  provider, implement the protocol and register it in the CLI. With OpenAI, the Pydantic
  schema constrains relevance, category, item type, city, score and optional technology
  suggestion. A null insight marks an irrelevant record. Potential is a model estimate,
  with a rubric from limited impact or feasibility to severe impact or strong opportunity.
- `storage.py` caches relevant and irrelevant decisions keyed by source and ID or source URL,
  within each provider/model. Reruns refresh engagement counts. Changing the provider/model
  creates a fresh analysis. Use a separate database for demo runs. SQLite WAL lets the
  dashboard read while a scan holds a write transaction during each classification. A
  failed record rolls back, and reruns resume from previously committed records. If the
  process dies after a provider accepts a request but before SQLite commits, the next scan
  can submit that record again. Reclassification after prompt changes requires a fresh
  database or a new provider cache name.
- `dashboard.py` is a read-only Flask UI. It serves on loopback and uses Flask's local
  development server. For a shared deployment, use a production WSGI server and configure
  access controls for your environment.

Raw text and author fields stay out of SQLite and JSON export. The OpenAI adapter masks
common contact patterns and instructs the model to omit identifying details. Pattern masking
cannot reliably identify names or addresses, so review new sources and example payloads
before sending them to a hosted model. Keep `.env` and `data/` local. The project currently
ships one NYC live adapter and synthetic Hebrew examples. Prompt quality on 20–30 real
records and coverage of Israeli sources require separate validation.

## Development

```sh
python -m pip install -e '.[dev]'
ruff check .
ruff format --check .
mypy
pytest -q
```

CI runs the same checks and the offline CLI on Python 3.11 and 3.13. Tests use synthetic
records and mocked HTTP requests. See [LICENSE](LICENSE).

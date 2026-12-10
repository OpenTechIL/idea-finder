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
before sending them to a hosted model. Keep `.env` and `data/` local. The Israeli adapters below process an allowlisted municipal taxonomy and aggregate
counts. See the pilot report for classification quality and coverage.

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

## Israeli pilot with local AI

Run Ollama locally with a downloaded model. Set `OLLAMA_MODEL` to a tag shown by
`ollama list`. Set `OLLAMA_BASE_URL` to the base URL of your server if it differs
from `http://127.0.0.1:11434`. The provider runs in JSON mode and strictly validates
the resulting object against the shared analysis schema before storing it.

```sh
ollama pull qwen2.5:3b
idea-finder --db data/israel-pilot.sqlite3 ingest --source telaviv106-sample --provider ollama --limit 24
idea-finder --db data/israel-pilot.sqlite3 export
idea-finder --db data/israel-pilot.sqlite3 serve
```

The [Tel Aviv-Yafo 106 Plus dataset](https://opendatasource.tel-aviv.gov.il/he/Pages/item.aspx?ids=128)
is a public, semicolon-delimited UTF-16 CSV published under the
[municipality's open-data terms](https://opendatasource.tel-aviv.gov.il/he/Pages/faq.aspx).
The adapter picks the first row with one counted service request per reviewed taxonomy label.
These are structured municipal service-request records. It passes only the municipality
and reviewed topic label to the model. The displayed source date uses the first day of the
recorded month because exact dates are unavailable. CSV links carry a row locator for the
downloaded edition. Row order can change across editions. The index is one-based and counts
the header. The [Hebrew pilot report](reports/israeli-pilot.he.md) records the observations
and limitations. The measured run used the locally available tag `qwen3:4b-instruct`.
Use `OLLAMA_MODEL=qwen3:4b-instruct` for that run if the same tag is installed.
Telegram, Reddit, and Facebook are outside this pilot.

### Official aggregate collection

The independent statistical collection command works without an AI provider. The Haifa adapter
requires Poppler's `pdftotext` (package `poppler-utils` on Debian/Ubuntu). It reads six reviewed
department series for 2022–2024 from table 14.42 in the
[Haifa infrastructure yearbook](https://opendata.haifa.muni.il/dataset/stat_infrastructures/resource/ea9d49cb-5e7e-4299-b5e4-0735019826c7),
published under ODbL. It is pinned to the 2025 edition. The Tel Aviv adapter streams the
official CSV, groups selected municipal classifications by month and district, and omits
cells below five requests. Counts represent selected service requests and cannot establish
unique incidents, unresolved cases, or comparative rates per resident.

```sh
idea-finder collect --sources haifa106,telaviv106
idea-finder export --evidence
idea-finder scheduler --sources haifa106,telaviv106 --interval 86400
```

Conditional requests use the publisher's ETag when available. A successful fetch replaces
its source snapshot atomically. An adapter failure preserves the prior snapshot and lets
other sources finish. The worker retries selected server errors and defers rate-limited
sources to a later scan. The Tel Aviv download was about 96 MB at verification.

## Evaluate Ollama models

From the repository root, with Ollama running and the model installed:

```bash
python -m idea_finder.evaluation --split pilot --model qwen3:4b-instruct \
  --fresh --output data/evaluation/pilot
python -m idea_finder.evaluation --split held-out --model qwen3:4b-instruct \
  --fresh --output data/evaluation/held-out
```

Repeat `--model` to compare installed models in one run. The defaults use
`OLLAMA_MODEL` and `OLLAMA_BASE_URL` when set. See `--help` for cache and fixture
paths. Each output directory contains `results.json` with case-level predictions
and `comparison.md` with a summary across models.

Use the pilot for development and reserve held-out for evaluation after the
prompt and configuration are fixed. Both fixtures freeze the 24 inputs and
reference decisions per split from the [pilot report](reports/israeli-pilot.he.md).
The checked-in input text was recovered from a newer publisher snapshot by
matching the report's row positions, labels and strata. Pilot preferred categories
use the report's rubric mapped to the current production category names.
All current labels have `ai_reference` provenance. Use `human_validated` only
after independent human validation. The evaluator scores each provenance
group separately.

A non-null category predicts relevance. Category accuracy uses true positives
as its denominator. JSON also includes end-to-end category accuracy over all
expected positives and metrics by stratum. Undefined ratios are `null`.
Invalid or failed model responses are recorded as errors, suppress metrics for
the affected label group, and cause a nonzero exit after reports are written.

The cache is split-specific and keyed by input hash, installed model digest,
server version, endpoint, prompt version and request template hash. Use
`--fresh` for comparable live timings. Latency measures successful sequential
classification calls, including model loading when it occurs, and throughput
uses their total duration. Memory is the highest sampled Ollama model allocation
after a successful live call, in bytes, when the server exposes it. Temporary
inference allocations and other processes are outside that measurement. Cached
calls have no performance samples. [Ollama running-model API](https://docs.ollama.com/api/ps)

## Production operations

Use the [operations guide](infra/OPERATIONS.md) for Docker Compose with Ollama, Prometheus and
Grafana, automated SQLite backups and recovery, and Ansible deployment to a Linux server.

Use the [performance and reliability guide](infra/performance/README.md) for local benchmarks,
fault drills, SLOs, and incident response. See the [technical report](reports/performance-reliability.md)
for measured results and their limits.

The [security assessment](reports/security-hardening.md) records the trust boundaries,
local security checks, and structured classification results.

The [Kubernetes deployment guide](infra/kubernetes/README.md) covers Helm and Argo CD.
See the [Kind verification report](reports/kubernetes-gitops.md) for observed rollout
and recovery behavior.

Use the [minimal deployment profiles](infra/resource-optimization/README.md) for low-resource
hosts. The [resource and cost report](reports/resource-optimization.md) compares Compose and
Kubernetes, with the tested limits and cost assumptions.

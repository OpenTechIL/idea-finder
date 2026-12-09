# Performance and reliability operations

Run on a Linux host from the repository root with the production extra installed and the
virtual environment active. The two Python modes start their own loopback services. HTTP
uses a fresh SQLite database with deterministic synthetic rows and a four-query mix. The
driver maintains one reusable client per virtual user and sends the next request as soon
as the preceding response completes. Run on an otherwise quiet host and reuse JSON only
for the same code, host, dependency versions, and workload.

```sh
python infra/performance/benchmark.py http > http.json
python infra/performance/benchmark.py http --rows 2000 --requests 240 --concurrency 1 4 16 64
python infra/performance/benchmark.py http --concurrency 1 2 --gate > low-load.json
python infra/performance/benchmark.py http --concurrency 1 2 --baseline low-load.json
python infra/performance/benchmark.py llm --requests 8 --concurrency 1 2 4 > llm.json
```

HTTP reports response body bytes/s, completed and successful requests/s, the status mix,
nearest-rank percentiles, worker CPU core equivalents, end-of-stage worker RSS and
SQLite footprint with sidecars. Percentiles include client queuing, network and transfer
time. The driver uses closed-loop concurrency, so the observed rate falls when service
slows and rises when errors return quickly. For overload studies, compare goodput and
successful-response latency alongside total throughput. The CI budget allows no errors,
requires 40 successful requests/s per stage and caps P95 at 150 ms. For matched local
runs, the relative gate tolerates a one-percentage-point error increase, a 20% goodput
drop, and a 25% increase in successful P95. Exceeding any limit fails the comparison. Use repeated same-host runs
before attributing small deviations to a change.

LLM mode requires the Ollama executable and an existing local model. Use
`--models /path/to/model-store --model MODEL` with an operator-provisioned store.
The script records the model digest and server version, validates the response with the
production schema, and counts output tokens from successful classifications. Pass `--generation` for a separate 48-token raw-generation workload. The first
request includes loading the model into a fresh process. The OS page cache may already
be warm. Memory is Ollama's post-stage model allocation from `/api/ps`. Compare
`--parallel 1` and `--parallel 2` at the same client concurrency before changing the
deployment setting. More slots can raise allocation and tail latency.

Run `docker compose --env-file .env.example build app` before
`infra/performance/chaos.sh`. The latter uses its own named project, service network,
database and temporary filesystem. It mounts the checkout read-only over a locally built
app image. It checks Ollama stop/start, network detach/reattach, SQLite writer contention,
bounded tmpfs exhaustion and persistence across an app restart. The separate
`infra/smoke.sh` exercises the built image and backup recovery end to end.

## Proposed service objectives

Use a rolling 30-day window. Start in observation mode and confirm the objectives with
production traffic and a user-facing probe before paging.

| SLI | Measurement | Proposed SLO |
| --- | --- | --- |
| Dashboard availability | Non-5xx valid dashboard requests divided by valid dashboard requests at ingress. Count upstream timeouts and connection failures as unsuccessful. Exclude client-generated 4xx. | 99.9% |
| Dashboard latency | Valid requests with complete responses within 250 ms divided by valid requests at ingress. Count missing responses against the objective. | 95% |
| External reachability | Successful synthetic dashboard requests divided by scheduled checks. Probe from the access network. | 99.9% |
| Evidence freshness | Sources with a successful verified poll within 26 hours divided by configured daily sources. Use scheduler outcomes including verified 304 responses. | 100% at daily review |
| Recovery | Time until a verified restore serves the dashboard and age of the last verified backup. Measure in restore drills. | RTO 1 hour, RPO 24 hours |

Grafana provides worker-side proxies for availability and latency. Its histogram
starts after Gunicorn dispatch and includes rejected responses. Traffic missing the
worker must be measured at ingress. A scrape gap is unknown for request-based indicators.
Use synthetic monitoring for idle intervals. At 99.9% availability, 0.1% of valid
requests is the monthly error budget. As a starting point, page when both 5-minute and
1-hour burn exceed 14.4×, and ticket sustained lower burn after checking volume.
The repository ships dashboard instrumentation. Ingress and scheduler SLI collection
and paging integration are deployment follow-ups.

## Incident response

- **Dashboard errors or high latency.** Compare 503s, active requests, SQLite contention,
  CPU cores, RSS and external probe results. Check Gunicorn logs for worker restarts.
  Reduce high-rate clients at ingress, honoring `Retry-After` with jitter. Confirm
  normal latency and goodput after recovery. Change admission or connection limits only
  after repeating the representative stress run.
- **SQLite unavailable.** Check `/healthz` and `/readyz`, then inspect active writer jobs,
  free space, inode counts, and the database directory permissions. WAL readers can run
  alongside a normal writer. A persistent readiness failure calls for resolving the lock
  holder or filesystem problem. For corruption, follow the verified offline restore
  procedure in [Operations](../OPERATIONS.md). Keep SQLite sidecars with the live database.
- **Ollama unavailable or overloaded.** Check `/api/tags`, then `/api/ps`, container logs
  and resource limits. Pause additional ingestion, restore Ollama, and run one known
  classification before replaying ingestion. The dashboard and official evidence
  collection can continue from SQLite. Ingestion preserves already committed records,
  and reruns skip existing classifications. Connect failures get one retry. Ambiguous
  read failures and overload are surfaced so callers can defer rather than amplify load.
- **Storage or memory exhausted.** Inspect volume usage, WAL growth, retained backups,
  model allocation, and container exit reason. Free space through normal retention or
  move backups to appropriate storage. Never remove active database sidecars. For
  inference memory pressure, reduce concurrency and loaded models before re-benchmarking.
  Confirm a successful probe, classification and backup after recovery.

A separate SQLite coordination file beside the database preserves serialized ingestion
across processes. The main writer lock is held only for database work. Use a local
filesystem with SQLite locking semantics. A four-thread production worker admits three
dashboard requests by default. Socket limits and fast 503s limit backlog growth, while
probe endpoints bypass dashboard admission. Use a production ingress timeout for an
end-to-end deadline. SQLite's busy timeout and HTTPX connect/read timeouts bound
individual phases.

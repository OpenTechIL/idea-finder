# Performance and reliability engineering report

## Local HTTP measurements

Measured on an Intel Core i7-1165G7 workstation with eight logical CPUs, 15 GiB RAM,
Linux and Python 3.14.10. The base checkout was `6573821`. Each stage sent 120 requests
over loopback to one four-thread Gunicorn worker. A fresh database held 400 synthetic
findings. Each stage mixed full-page English and Hebrew reads, a matching search, and
a zero-result search. The client consumed the body. Twenty-six tests cover the
application and regression scenarios, including admission rejection and SQLite recovery.

| Build | Clients | Completed/s | Successful/s | Errors | P50 ms | P95 ms | P99 ms | Worker CPU cores | Worker RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Base | 1 | 101.6 | 101.6 | 0% | 11.28 | 12.23 | 14.04 | 0.94 | 73.6 |
| Base | 4 | 80.0 | 80.0 | 0% | 46.59 | 79.88 | 92.46 | 1.40 | 77.5 |
| Base | 8 | 78.1 | 78.1 | 0% | 98.48 | 133.67 | 150.33 | 1.44 | 77.5 |
| Base | 16 | 77.6 | 77.6 | 0% | 197.28 | 241.68 | 252.98 | 1.42 | 77.7 |
| Feature | 1 | 107.1 | 107.1 | 0% | 10.63 | 11.50 | 13.49 | 0.95 | 73.5 |
| Feature | 4 | 257.0 | 111.4 | 56.7% | 0.83 | 38.10 | 55.57 | 1.11 | 76.9 |
| Feature | 8 | 198.6 | 74.5 | 62.5% | 2.29 | 59.96 | 68.19 | 1.16 | 76.8 |
| Feature | 16 | 763.2 | 114.5 | 85.0% | 5.63 | 18.87 | 63.40 | 1.14 | 76.9 |

The base saturated by the four-client stage. Additional concurrency increased latency
while goodput remained near 80 requests/s. The worker used roughly one to one and a
half cores, with server-side Python rendering and filtering sharing a single worker
process. The results show worker saturation and queue growth. They do not isolate
the relative CPU cost of templating, SQLite decoding and log serialization.

The feature changes the overload behavior deliberately. All stress errors were
admission 503s. Fast failures pull down aggregate percentiles and increase completed/s.
Goodput depends on the timing and query mix of the requests admitted in each short
stage. In a separate low-load gate run, one and two clients completed 120 requests
per stage without errors. Two clients delivered 104.6 successful requests/s, with
a P95 of 24.56 ms and P99 of 52.37 ms. Treat the small single-client difference
between builds as exploratory because both samples came from a single run.

The SQLite fixture occupied 156 KiB. The base single-client workload transferred
about 18.99 MB/s of uncompressed response bodies, or about 187 kB/request. Full-row
rendering and repeated payload transfer are the next capacity concerns. Evaluate
ingress compression for network-constrained deployments and pagination with a
representative data volume before changing response semantics. Changes in this branch
skip unnecessary case folding and avoid rewriting unchanged duplicate metadata.
Shared writers can now commit while inference is running. Warm-stage Ollama memory
is bounded operationally by the configured model residency and parallelism, and request
logging retains the existing Docker size limits.

Raw measurements are retained for [base HTTP](performance/http-base.json),
[feature HTTP](performance/http-feature.json), and [low-load HTTP](performance/http-low-load.json).

## Local inference measurements

Ollama 0.40.19 ran CPU-only with one inference slot, using the locally available
`gemma3:1b` Q4_K_M model. The cold raw generation request took 3.64 seconds in a
fresh server, including model load and generation. Warm stages generated 48 tokens
per request:

| Clients | Successful requests | Requests/s | Output tokens/s | P50 s | P95 and P99 s |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 4/4 | 0.44 | 21.20 | 2.11 | 2.47 |
| 2 | 4/4 | 0.54 | 25.82 | 3.48 | 3.94 |
| 4 | 4/4 | 0.51 | 24.31 | 3.88 | 7.88 |

Ollama reported 842.3 MiB of resident model allocation and zero VRAM after each
warm stage. Its allocation excludes other process memory and may miss transient
peaks. Model files were approximately 778 MiB. The additional clients enabled
little or no throughput improvement beyond two clients while increasing queued
latency. Each stage has four observations, so both high percentiles equal its
maximum. The page cache was uncontrolled and the model differs from the default
Compose classification model. [Raw inference JSON](performance/ollama-generation.json)

A separate classification probe using the production request shape returned HTTP 500
for both the cold and warm calls, at 20.12 s and 14.71 s respectively. Successful
classification throughput for this host and model was zero in that probe. The
structured error and the default Compose model need separate investigation before
using these generation timings for ingestion planning.
[Classification probe JSON](performance/ollama-classification.json)

## Fault drills

| Injection | Observed local behavior |
| --- | --- |
| Ollama service stopped | Its API became unreachable. Dashboard and SQLite readiness continued serving. The API returned after the service started. |
| Ollama removed from the project network | The app could no longer reach the Ollama API. Dashboard and readiness continued serving. Reattaching with the service alias restored connectivity. |
| SQLite write transaction held open | A competing write failed with SQLITE_BUSY within the two-second drill bound. The dashboard remained available in WAL mode. A writer acquired the lock after release. A separate test also verified HTTP 503 and recovery under an exclusive reader-blocking lock. |
| Isolated 1 MiB tmpfs filled | A bounded write failed with ENOSPC. Database readiness stayed healthy, and the tmpfs accepted writes after cleanup. |
| App container restarted | The loopback port was resolved again, readiness returned, and the exported database contents matched byte for byte. |

The Ollama outage drill verifies service separation and API reconnection. It uses an
empty model volume. The real inference workload runs separately. The disk drill bounds
the fault to a disposable mount. Host disk, cgroup OOM, remote packet loss, and
multi-host failures remain outside these results.

The rebuilt pinned Compose stack also passed the standard smoke test, including
Prometheus scraping through Grafana and matching database exports after backup and
offline restore.

## Production interpretation

Use these measurements to reproduce regressions and select the next experiments.
Production capacity depends on dataset size and query mix, worker layout, upstream
timeouts, disk, model and CPU or GPU hardware. Replay representative traffic from
a separate client at a controlled arrival rate before choosing capacity or deciding
whether to change admission. The [operations guide](../infra/performance/README.md)
defines proposed objectives, measurements and incident procedures. Production ingress
telemetry and production SLO attainment remain unverified.

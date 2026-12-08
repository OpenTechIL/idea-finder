# Project state

- `feature/model-evaluation` extends `feature/next-stage` at `4caefeb`.
  Evaluation runs separately from production and reuses the Ollama request and response path.
- The frozen pilot and held-out fixtures contain 24 municipal records each.
  Reference labels are AI-generated. Human-validated labels can be scored as a separate group.
- The evaluator scores predictions deterministically, caches valid responses, and writes JSON
  and Markdown reports with live latency, throughput and sampled model allocation.
- Verified with 16 automated tests, Ruff, mypy and Git whitespace checks. For future prompt
  development, use the pilot split and reserve held-out for evaluation after settings are fixed.

## DevOps infrastructure

- `feature/devops-infrastructure` builds on `feature/model-evaluation` at `6f2cecf`.
- Added the opt-in Gunicorn entry point with SQLite readiness, structured request
  logging and Prometheus metrics. Existing CLI and dashboard behavior is preserved.
- Added online SQLite snapshots, restore verification, retention and atomic offline
  recovery with preservation of the previous database.
- Runtime verification passed with 21 tests, Ruff and mypy.
- Added digest-pinned container defaults, Compose with Ollama and monitoring, CI with a Trivy
  gate, and Ansible deployment with Vault-backed credentials and a daily systemd backup timer.
- Local verification passed for the Gunicorn HTTP smoke test, JSON log privacy, SQLite restore
  and export comparison, Compose configuration, official image manifests, Grafana JSON,
  Ansible syntax, rendered systemd units, workflow syntax and Git whitespace checks. A clean
  production package install passed `pip check` and the HTTP smoke test. A disposable Docker
  project verified Compose's ephemeral loopback networking.
- Verified the cached Python image against its pinned digest and built the app image locally.
  The disposable app and backup services passed readiness, metrics, structured logs, online
  backup, and offline restore with identical exports. The Compose app also reached a temporary
  Ollama 0.40.19 container over the service network.
- Applied Debian security updates, removed pip from the runtime image, and moved to a
  verified, digest-pinned Debian 13 Python base. The final image has zero Trivy critical
  findings and zero fixable HIGH or CRITICAL findings. The broader scan reports 11 distinct
  HIGH advisories across Debian packages with no reported fix.
- The full smoke script passed with digest-pinned Grafana and Prometheus and a temporary
  Ollama 0.40.19 image. It verified Grafana provisioning and file-backed login, a live
  Prometheus scrape through Grafana, the app-to-Ollama API, and SQLite recovery.
- The default Ollama 0.40.21 container remains unverified. The mirror connection dropped
  during the final layer download, and Docker Hub timed out on that layer. GitHub Actions
  and deployment to a Linux target have not been exercised.

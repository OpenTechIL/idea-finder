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
  backup, and offline restore with identical exports.
- Applied Debian security updates, removed pip from the runtime image, and moved to a
  verified, digest-pinned Debian 13 Python base. The final image has zero Trivy critical
  findings and zero fixable HIGH or CRITICAL findings. The broader scan reports 11 distinct
  HIGH advisories across Debian packages with no reported fix.
- `infra/smoke.sh` passed locally with the exact default Compose stack, including digest-pinned
  Ollama 0.40.21, Prometheus, and Grafana. It verified the app-to-Ollama API, Grafana provisioning
  and file-backed login, a live Prometheus scrape through Grafana, and identical SQLite exports
  after backup and recovery.
- GitHub Actions and deployment to a Linux target have not been exercised.

## Performance and reliability

- `feature/performance-reliability` extends the DevOps branch at `6573821`.
- Dashboard admission, socket limits, SQLite timeout and Ollama queue bounds limit
  overload. A separate ingestion lock preserves deduplication while releasing the live
  database writer during inference.
- See [performance operations](infra/performance/README.md) for workload commands,
  proposed objectives and runbooks, and [local measurements](reports/performance-reliability.md)
  for results and limitations.
- Verified 26 tests, Ruff, mypy, HTTP load and CI budget runs, the image build,
  infrastructure validation, the pinned monitoring and restore smoke test, and all
  five disposable Compose fault scenarios. CPU-only Ollama results are local.
- Next production validation needs representative traffic, the deployment model
  and hardware, ingress telemetry, and observation of the proposed SLOs.

## Security hardening

- `feature/security-hardening` extends `feature/performance-reliability` at `16edfb6`.
- Browser defenses cover escaped text, legacy outbound links, and restrictive headers.
  CI checks committed secrets, container isolation, OS and Python advisories, and
  CycloneDX inventory. See the [security assessment](reports/security-hardening.md).
- On isolated Ollama 0.40.19, installed Qwen returned valid structure in all three
  probes and misclassified the pilot exclusion. Gemma's reproduced token-repeat
  HTTP 500 cleared for the same input when the schema was sent to the server.
- Verified 30 tests, Ruff, mypy, the HTTP gate, the final image and pinned Compose
  smoke test, all five fault drills, zero secret scanner findings, and a 116-component
  CycloneDX inventory. The local advisory database download timed out through the
  primary and mirror registries. Verify the vulnerability verdict in CI.

## Kubernetes and GitOps

- `feature/kubernetes-gitops` extends `feature/security-hardening` at `de5fb91`.
- Added a Helm chart and scoped Argo CD templates. Stateful workloads use singleton
  Recreate updates. Compose is unchanged.
- The existing Kind cluster passed full-stack and app-only rollout, missing-image
  failure, rollback, and pod replacement drills. SQLite export and claim identity
  survived rollback. Monitoring, security boundaries, and Ollama reachability passed.
- See the [deployment guide](infra/kubernetes/README.md) and
  [verification report](reports/kubernetes-gitops.md). Live Argo reconciliation,
  GitHub Actions, and production storage, ingress, and inference remain unverified.

## Disaster recovery

- `feature/disaster-recovery` extends `feature/kubernetes-gitops` at `0aa8a16`.
- Added automated external SQLite and deployment configuration backups, SHA-256 and
  SQLite verification, and fresh-target restores for Compose and Helm. The archive
  selects the newest valid generation and falls back when newer generations are missing
  or corrupted. Credentials come from separately managed files.
- The [runbook](infra/disaster-recovery/README.md) covers Terraform reconstruction of a
  disposable Kind cluster, Ansible preparation of a replacement Compose host, backup
  scheduling and recovery checks.
- See the [drill report](reports/disaster-recovery.md) for timings and evidence. Production
  storage, provisioning, secret-manager access and cold image/model pulls remain unverified.
- Verified both disposable drills and 31 tests. Compose recovered in 20.992 s from a
  3.489 s-old point. Kind recovered in 75.270 s from a 3.529 s-old point.

## Resource optimization

- `feature/resource-optimization` extends `feature/disaster-recovery` at `7447024`.
- Flattened the patched app filesystem and avoided importing the inference SDK from the
  dashboard process. Image size fell from 251.0 to 224.8 MB.
- Added [minimal Compose and Helm profiles](infra/resource-optimization/README.md) and
  configurable Ollama idle residency. With the tested Qwen3 4B model, 15 seconds of
  residency preserved relevance and category decisions on all 24 held-out records.
- Verified 31 tests, both disaster recovery paths, full Compose smoke and fault drills,
  restricted Helm rollout and rollback, and an optimized image SBOM and secret scan.
  The remote Trivy vulnerability advisory database timed out at both registries.
- See the [report](reports/resource-optimization.md) for measured CPU, memory, disk,
  startup and latency, resource-cap boundaries and cost scenarios.

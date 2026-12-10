# Resource profiles and measurement

## Minimal deployment

Use the same application image and SQLite store. The minimal profiles keep the dashboard,
health endpoints, metrics and backup tools. They omit local inference and the monitoring
stack unless enabled separately. The app starts with 0.5 CPU and 128 MiB memory limits.

```bash
docker compose -f compose.yaml -f compose.minimal.yaml up -d
helm upgrade --install idea infra/kubernetes/chart \
  -f infra/kubernetes/profiles/minimal.yaml --namespace idea --create-namespace
```

For Compose, keep `COMPOSE_PROFILES` empty for app-only operation. Enable `inference` for Ollama
or `monitoring` for both Prometheus and Grafana. Supply the Grafana password file when monitoring
is enabled. `IDEA_FINDER_APP_CPUS` and `IDEA_FINDER_APP_MEMORY` override the minimal app limits.
For Helm, override `ollama.enabled` and `monitoring.enabled` independently and provide the
Grafana Secret when needed. Existing monitoring volumes and claims can be retained.

For real classification from the minimal profile, set `IDEA_FINDER_OLLAMA_URL` in Compose or
`app.ollamaURL` in Helm to a trusted external Ollama service and use `ingest --provider ollama`.
For OpenAI inference, configure the existing OpenAI credential path. A Kubernetes deployment with enforced network policies also needs a matching
egress allowlist. The demo provider handles bundled synthetic inputs. Ollama resource controls
retain the same prompts, context and model selection. `OLLAMA_KEEP_ALIVE` in Compose and
`ollama.keepAlive` in Helm default to 15 seconds. Use a longer value for frequent bursts where
reload latency matters. The memory needed during a classification remains model-dependent.

For disaster recovery, use the `compose-minimal` backend for both publication and restoration
of the Compose profile. Kubernetes archives the effective values, including its profile
overrides. Follow the existing [backup and recovery runbook](../disaster-recovery/README.md).

## Reproduce the measurements

Use a Linux Docker host with cgroup v2, the installed Python project and a cached app image on
each platform. Build the parent commit and current checkout under different local image tags.
For Kubernetes, supply a private kubeconfig for a disposable Kind context starting with
`kind-idea-dr-opt`, and load each app image into the cluster before measuring. Keep background
load steady and run each case separately.

```bash
.venv/bin/python infra/resource-optimization/benchmark.py compose idea-finder:before \
  --cpus 1 --memory 512
.venv/bin/python infra/resource-optimization/benchmark.py kubernetes idea-finder:after \
  --kubeconfig /tmp/local-kind/kubeconfig --context kind-idea-dr-optlocal
infra/resource-optimization/ollama-check.sh /path/to/readable/models qwen3:4b-instruct /tmp/model-check
```

The HTTP benchmark seeds the same 400-row SQLite fixture, warms four dashboard routes and
runs three batches of 120 requests with two concurrent clients. Each batch reports application
cgroup CPU time, working memory and OOM counts. Docker image size comes from the local image
store. Kubernetes readiness includes the workload rollout and port-forward; Compose includes
its published port. The inference check uses the frozen held-out suite, disables result caching,
keeps the same model and request parameters, and samples residency again after 23 seconds idle.

See the [benchmark and cost report](../../reports/resource-optimization.md).

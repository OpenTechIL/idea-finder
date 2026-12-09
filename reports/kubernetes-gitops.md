# Kubernetes deployment verification

The Helm chart packages the app, Ollama, Prometheus and Grafana as four restricted,
single-replica Deployments. Services are private, and each workload has its own
persistent claim. The [deployment guide](../infra/kubernetes/README.md) covers storage
and secret prerequisites, Helm deployment and rollback, GitOps promotion, and
network configuration. Argo CD receives a namespace- and resource-scoped project.
The workload ServiceAccount has no API grants and no mounted token.

## Measured on the existing Kind cluster

Tests used the existing single-node `kind-chaoslab` cluster, Kubernetes v1.37.0,
Helm v3.21.1, and its local-path default StorageClass. They ran in disposable
namespaces with restricted Pod Security enforced. The first setup attempt could
not see the Docker images because the all-platform Kind importer required OCI
descriptors absent in the cached images. A Linux amd64-only import recovered the
cache using the same locally verified image content. No model downloads were needed.

These are elapsed shell times, rounded to seconds. Pod replacement and rollback
include verification of the resulting export.

| Stage | All four components | App only |
| --- | ---: | ---: |
| Initial Helm install until ready | 20 s | 6 s |
| Failed Helm upgrade with a deliberately missing image | 26 s | 26 s |
| Helm rollback and data verification | 6 s | 7 s |
| Pod replacement and data verification | 18 s | 6 s |

The bad upgrade reported `ErrImageNeverPull` and a failed Helm revision. Manual
rollback returned the app to readiness with the same PVC UID and a byte-for-byte
identical SQLite export. The export remained identical after pod replacement.
The app ran as UID 10001 with no effective capabilities, no-new-privileges enabled,
and no service account token. The workload identity could not read Secrets
through the Kubernetes API.

An unrelated pod could not connect to the ready app Service in either release.
In the full stack, the app reached Ollama's tags endpoint, Prometheus reported
a successful app scrape, and authenticated Grafana served the provisioned
dashboard using the file-backed admin credential. This checks the tested policy
paths and service wiring on that Kind cluster.

Helm lint, chart packaging, server-side validation, both rollout drills, all 30
Python tests, Ruff, mypy, and existing Compose/Ansible configuration checks passed.
Compose manifests and the Dockerfile have no changes relative to the security branch.

## Deployment limits

The Kind timings characterize one node, cached images, fresh local volumes and
synthetic SQLite data. They are not outage durations measured from external
traffic and are not production availability estimates. Recreate updates allow
an interruption to protect local-state workloads. App and Ollama autoscaling
are intentionally omitted under the current SQLite and model-residency topology.
Use a Git revert for Argo CD or the verified Helm rollback for a Helm-owned release.

The Argo CD manifests were statically checked on this branch. No Argo CD controller
was installed or synced as part of the drill. GitHub Actions execution, managed
storage and multi-node failover remain unverified. The Ollama check covered server
reachability only. Model loading, inference limits and GPU placement need
deployment-specific validation. Verify external ingress, backup retention and
restore against the production CNI, CSI and access policies before serving users.

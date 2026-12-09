# Kubernetes and GitOps deployment

This Helm chart runs the same application image as Compose. The default release has four
private ClusterIP services. The app reads SQLite from its own PVC and sends inference requests
to Ollama on a separate model PVC. Prometheus scrapes application metrics and Grafana queries
Prometheus. Both monitoring services have independent PVCs. Disable Ollama or monitoring with
`ollama.enabled=false` or `monitoring.enabled=false`. Docker Compose remains an independent
deployment option.

Every pod has CPU and memory requests and limits, startup, readiness and liveness probes,
a read-only root filesystem, and a writable data mount and bounded temporary volume.
Startup/liveness check process health. App readiness checks SQLite. Ollama readiness
checks the server API and does not imply a model is installed or warmed. Grafana and
Prometheus use their health endpoints. Workload service accounts have no RBAC grants or
mounted API tokens. Argo CD's project admits only the repository, destination namespace, and
resource types it needs. Scope the pre-existing Argo cluster credentials separately.

## Prepare a namespace

Use a Kubernetes cluster with an enforced NetworkPolicy CNI and a StorageClass supporting
single-node filesystem volumes and pod `fsGroup`. The bundled policy permits DNS and only
required cross-service traffic. Set `network.appIngressPeers` and
`network.grafanaIngressPeers` for the exact ingress-controller pods if adding an authenticated
TLS ingress. Restrict access to the app metrics path at that ingress. Publisher collection,
external inference providers and Ollama registry pulls require explicitly approved HTTPS peers
through `network.appHTTPSPeers` or `network.ollamaHTTPSPeers`. Use a controlled egress proxy
where IP allowlists are unsuitable. The default DNS selector assumes CoreDNS in `kube-system`.
Adjust it if the cluster uses a different DNS topology.

Each component accepts `storage.storageClassName`, `storage.size`,
`storage.accessMode` and `storage.existingClaim`. Prefer a supported
`ReadWriteOncePod` CSI configuration for the SQLite PVC. The Kind local-path provisioner
uses `ReadWriteOnce`. It does not provide multi-node durability. On provisioners with a
Delete reclaim policy, deleting a PVC or its namespace can delete the backing data. Use a
retained storage policy and verified off-volume backups when the data needs to survive namespace
or node loss. The app volume must provide SQLite-compatible filesystem locking.

Create the namespace and restricted Pod Security policy before installing. Provide a
Grafana secret through an existing secret manager or the following file-based bootstrap.
Keep plaintext files out of Git and administrator command arguments.

```sh
kubectl create namespace idea-finder
kubectl label namespace idea-finder pod-security.kubernetes.io/enforce=restricted
kubectl -n idea-finder create secret generic idea-finder-grafana-admin \
  --from-file=admin-password=/secure/grafana-admin-password
```

Grafana uses that password when initializing an empty data volume. Use Grafana's rotation
procedure for an existing database. The optional `app.existingSecret` can supply
`openai_api_key` and `nyc_open_data_token` as mounted files. Include the keys for the
integrations you use. Kubernetes Secret encryption at rest, backups and operator privileges
are platform responsibilities. Use `imagePullSecrets` for existing registry credentials.
Provision models on the Ollama PVC before enabling inference traffic. An operator can run
`kubectl -n idea-finder exec deploy/idea-finder-ollama -- ollama pull MODEL` if registry
egress is approved. Prefer a pre-populated claim when avoiding network pulls.

## Deploy and recover

Build the existing Dockerfile, scan the image with the repository's CI gate, and publish
it to your approved registry. Put the registry digest in the environment values file. The
chart's `idea-finder:local` default is for local testing.

```sh
helm upgrade --install idea-finder infra/kubernetes/chart -n idea-finder \
  -f /secure/kubernetes-values.yaml --atomic --wait --timeout 5m
kubectl -n idea-finder port-forward --address=127.0.0.1 svc/idea-finder-app 8000:8000
```

All workloads write local state. The release uses Recreate updates to prevent concurrent
writers during normal upgrades. A zero-downtime rolling update or HPA is inappropriate
for this topology. App replicas would either contend for one SQLite database or diverge
across databases. Ollama replicas would duplicate model residency and require
load balancing and separately budgeted storage. Grafana and Prometheus also keep local
state. Measure pod resources and inference queue pressure before tuning limits. Move to
a shared database or a separate stateless inference tier before introducing an HPA.

For a manual Helm release, inspect `helm history`, pod events, and readiness. If the
atomic upgrade has not already recovered, run
`helm rollback idea-finder REVISION -n idea-finder --wait --timeout 5m`, then compare
exports and verify readiness. Helm rollback restores the pod template and configuration.
It does not revert a schema migration or restore data to a previous point in time. Before
any schema migration, create a verified online backup with the existing backup command,
copy it out of the pod to controlled storage, and practice the offline restore with the
writer stopped. See the [operations guide](../OPERATIONS.md).

## Argo CD

Install and administer Argo CD independently. Adapt `argocd/project.yaml` and
`argocd/application.yaml` for the approved repository, namespace, immutable Git revision,
and app image digest. The provided application points at the feature branch for review.
Apply the project and application to the existing Argo CD namespace after creating the
destination and secrets. Keep deployment values in Git and secret contents in your
secret manager. Start with manual sync and inspect the rendered diff before synchronizing.
Chart-owned claims are marked to skip Argo pruning and deletion during release changes.

For GitOps rollback, revert the deployment values or image change in Git, then sync and
verify the app export. Avoid Helm upgrades and Helm rollbacks on Argo CD-owned releases.
Only enable automatic sync after promotion and rollback are tested. The examples use the
Argo CD [Application spec](https://argo-cd.readthedocs.io/en/stable/user-guide/application-specification/)
and [project allowlists](https://argo-cd.readthedocs.io/en/stable/user-guide/projects/).

## Verification

`infra/kubernetes/check.sh kind-CONTEXT` creates a disposable namespace, enforces
restricted Pod Security, lints and server-validates the chart, tests a missing-image
upgrade, rolls back, and verifies PVC identity and byte-for-byte exports after rollback
and pod replacement. It also probes whether an unrelated pod can reach the app.
Set `REQUIRE_NETWORK_POLICY=1` to require that the connection be blocked.
Pass Helm flags after the context to select cached images and
disable optional components. It deletes the namespace and its temporary test data at
exit. Use only on a Kind context that you administer and can use for testing.

CI uses checksum-pinned Helm and Kubernetes tooling and the existing built app image.
It exercises the app-only release on an ephemeral Kind node to avoid additional image
loads. The full chart is still linted. The pins come from the official
[Helm release](https://github.com/helm/helm/releases/tag/v3.21.1) and
[Kind release](https://github.com/kubernetes-sigs/kind/releases/tag/v0.31.0).

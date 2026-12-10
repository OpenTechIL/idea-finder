# Resource optimization and FinOps

The tests ran on one x86-64 Linux workstation with an Intel Core i7-1165G7, eight logical CPUs,
15.26 GiB of Docker-visible memory and an NVMe filesystem. The baseline was the cached application
image from the disaster recovery branch. The optimized image used the same Python dependency
versions, lazy loading of the inference SDK from the dashboard process, and a flattened filesystem
that retains Debian security updates and package metadata. The image sizes below are Docker's
reported uncompressed sizes in decimal units.

| Image | Local size |
| --- | ---: |
| Application before | 251.0 MB |
| Application after | 224.8 MB |
| Ollama | 8.63 GB |
| Prometheus | 363.6 MB |
| Grafana | 2.02 GB |
| Kind node | 1.34 GB |

Flattening saved 26.2 MB (10.4%) per app image. SQLite fixtures and archives are separate.
The full Compose stack had about 11.27 GB of application and service images by gross reported
size. Choosing app-only avoids up to 11.02 GB of optional image sizes on a fresh host.
Image stores can share layers or retain older builds. Removing a service from a profile does
not reclaim preexisting images or volumes.

During a full-stack smoke test with an empty model store, a single Docker stats sample showed
Ollama at 120 MiB, Prometheus at 96 MiB and Grafana at 881 MiB of working memory respectively.
The same sample showed 0%, 0.19% and 1.76% of one CPU core for those services. Grafana was
still in its startup and initial dashboard activity window. These readings capture a point in
time and include active file cache. Enable monitoring when scrape history and dashboards are
needed. The application keeps its health and metrics endpoints in the minimal profile.

## Matched Compose and Kubernetes workload

Both backends used the same 400-row SQLite fixture, four dashboard routes and three batches
of 120 requests at concurrency two. The baseline and matched optimized cases had the same
limit of one CPU and 512 MiB. The shipped minimal profile used 0.5 CPU and 128 MiB. Image pulls
and control-plane creation are excluded from workload startup. Application CPU includes
Gunicorn and its worker. RAM is cgroup working memory, calculated as current usage less
inactive file cache.

| Platform and image | Ready (s) | Warm idle RAM (MiB) | Highest sampled RAM (MiB) | CPU s per 120 requests | Dashboard p95 (ms) | Requests/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Compose baseline | 1.51 | 74.7 | 129.2 | 2.53 | 89.8 | 49.8 |
| Compose optimized, matched limit | 0.86 | 54.1 | 65.1 | 1.87 | 43.5 | 65.1 |
| Compose optimized, minimal | 0.79 | 54.2 | 67.9 | 1.99 | 92.2 | 31.7 |
| Kubernetes baseline | 7.44 | 81.9 | 109.8 | 1.86 | 43.0 | 65.6 |
| Kubernetes optimized, matched limit | 6.26 | 54.2 | 73.5 | 1.81 | 41.9 | 66.8 |
| Kubernetes optimized, minimal | 7.64 | 54.7 | 70.9 | 1.87 | 91.4 | 32.6 |

CPU, p95 latency and throughput are medians across the three batches. All six runs completed
360 successful requests and recorded zero OOM kills. The measured SQLite volume held 159,744
bytes of database and sidecar files in each case. Samples were taken after warm-up and at batch
boundaries. They do not capture instantaneous memory peaks. At matched limits, the optimized
image reduced warm memory by 28% in Compose and 34% in Kubernetes. The 0.5 CPU cap roughly halved
throughput and doubled p95 versus the optimized one-CPU runs on this host. Warm application
overhead was similar across the backends. Helm rollout and port-forward accounted for extra
startup time on Kubernetes. An idle Docker stats sample of the Kind node showed 800.3 MiB
of working memory and 0.102 CPU cores, including containerd and the control plane.

## Tested resource floor

The practical criterion for this dashboard workload was 360 successful requests with no
observed OOM kills or restarts and median batch p95 at or below 250 ms. Compose at 48 MiB
and 0.5 CPU failed before finishing a run. At 64 MiB, 241 requests failed with 0.5 CPU
and 325 failed with 0.25 CPU. A repeat at 64 MiB and 0.5 CPU confirmed a container restart.
At 96 MiB and 0.25 CPU, all requests succeeded, but median p95 was 304.8 ms. The lowest tested
Compose limit meeting the criterion was 96 MiB and 0.5 CPU, with 102.2 ms p95 and no restarts.
The shipped profile reserves headroom with 128 MiB and 0.5 CPU.

A running Kind node capped at two CPUs passed at both 1.5 GiB and 1 GiB, with 100.4 ms and
98.3 ms median p95 respectively. The 1 GiB case had no failed requests, app restarts or app
OOM kills. The app used its shipped minimal limits inside the node. The 1 GiB cap was the
lowest tested for the already-running node. A cold control-plane boot at that cap was not tested.

These limits simulate scarce resources using Linux cgroups on the same laptop. The Compose
container limits exclude the Docker daemon and host OS. The Kind node limit includes its
control plane and app. It still excludes the host OS and Docker. Image and fixture sizes
measure a populated test installation. Allow space for Docker, logs, larger SQLite databases
and external backups separately. Physical low-end hardware and boot under low-memory
host limits remain untested.

## Ollama residency and classification

The CPU-only Ollama 0.40.21 test ran the existing Qwen3 4B Instruct model under a four-CPU,
5 GiB container cap with swap disabled. It used the same 24 held-out records, model digest and
request template in both runs. All 48 live responses parsed. The two runs had identical relevance
and category decisions, 75% relevance accuracy, 0.70 relevance F1 and 62.5% end-to-end category
accuracy against the fixture's AI reference labels.

| Policy | Loaded working memory | Working memory after 23 s idle | First call | Median | Mean |
| --- | ---: | ---: | ---: | ---: | ---: |
| 5 min | 3.176 GiB | 3.176 GiB | 23.29 s | 9.45 s | 7.80 s |
| 15 s | 3.177 GiB | 125.2 MiB | 24.90 s | 8.59 s | 8.40 s |

The shorter residency freed about 3.05 GiB of working memory at the idle measurement. The unloaded
runner must load the model again after longer gaps. These single sequential runs include different
host activity and support the memory and classification comparison. They do not establish a speed
improvement or equivalence for other models. The model weights consumed approximately 2.4 GiB on
disk. The tested 5 GiB cap applies to this model alone and must be added to host and other workloads.

## Infrastructure cost scenarios

No paid resources were provisioned. These are budget comparisons on published Linux Lightsail
bundles with a public IPv4 address, in USD per month. They are sizing scenarios with OS and
runtime headroom. The VPS classes, burst limits and inference performance were not tested.
[Amazon Lightsail pricing](https://aws.amazon.com/lightsail/pricing/)

| Scenario | Example budget | Included capacity |
| --- | ---: | --- |
| Minimal Compose dashboard and SQLite, inference supplied separately | $7/month | 2 vCPUs, 1 GB RAM, 40 GB SSD |
| Small single-node Kubernetes lab or extra Compose headroom | $12/month | 2 vCPUs, 2 GB RAM, 60 GB SSD |
| Local model with extra RAM and a smaller CPU allocation than the tested cap | $44/month | 2 vCPUs, 8 GB RAM, 160 GB SSD |
| Local model with the same nominal CPU count as the tested model cap | $84/month | 4 vCPUs, 16 GB RAM, 320 GB SSD |

The $37/month difference between the first and third scenarios is host cost only. Inference
still needs a separate host or API with its own cost if removed from the application host.
Billing for an unchanged VM will not drop simply because its containers use less memory.
External backups, data transfer, TLS or load balancing, managed Kubernetes fees, taxes and
inference costs are excluded. At home, illustrative continuous draw of 10 W and 25 W over
730 hours at $0.15/kWh would cost $1.10 and $2.74 per month respectively. Power was not measured.

## Verification and limits

The optimized image passed the full Compose smoke test, including runtime isolation, Grafana
authentication, a Prometheus scrape, Ollama connectivity and a byte-identical SQLite export
after restore. All five existing Compose fault scenarios passed. The minimal Helm profile
passed restricted Pod admission, automated rollback, and pod replacement with data preserved.
The minimal Compose disaster recovery drill passed with a 15.052-second recovery time and a
4.462-second-old recovery point. Kubernetes disaster recovery with the optimized app image
passed in 93.752 seconds from a 3.411-second-old point. Both skipped damaged backups and
restored the expected data and configuration. The optimized image SBOM contained 116 components
and its secret scan found zero matches. The local vulnerability verdict is pending because
the Trivy advisory database timed out through both configured registries.

The tests measure one client load and one model on one host. They do not establish capacity
for larger databases, production concurrency, different hardware, cold image downloads or
full production Kubernetes control planes.

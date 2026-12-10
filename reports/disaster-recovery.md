# Disaster recovery verification

The disposable drills used a local Docker daemon, cached application images and existing
tooling. The external archive and synthetic credential files lived in a private controller
directory outside the destroyed project or cluster and its volumes.

The drill objectives were **RTO ≤ 300 seconds** and **RPO ≤ 60 seconds**. RTO started immediately
before the deliberate outage and ended after health, data, configuration, credential-mount and
write assertions. The recovery point age is the time from the start of the selected snapshot
to the deliberate loss. A marker committed before that snapshot survived. A second marker,
committed after all backups, was absent after recovery. Both drills also compared recovered
application exports with the exports before loss.

| Target | Recovery time | Recovery point age | Observed data loss |
| --- | ---: | ---: | --- |
| Docker Compose | 20.992 s | 3.489 s | 1 of 2 synthetic write markers. All 3 application results recovered. |
| Terraform, Kind and Helm | 75.270 s | 3.529 s | 1 of 2 synthetic write markers. All 3 application results recovered. |

Compose lost its containers, project network and SQLite volume. Recovery attached fresh
volumes, restored SQLite offline, then verified app and Ollama service health. The Kind
drill deleted the control-plane container and local PVC data. Terraform created its
replacement from fresh state, and Helm deployed the app after SQLite restoration.
Both runs met the local objectives and cleaned up their disposable infrastructure.

The drill makes the newest backup incomplete by deleting its SQLite file and damages the
second newest by replacing its SQLite bytes. Recovery rejects the set when the valid backup
is removed and falls back to the older verified generation when it is available again.
An archive regression test also covers configuration tampering and a non-SQLite file whose
SHA-256 matches its manifest.

## Remaining limitations

The controller directory and image caches survived both workload failures. The drill did
not measure recovery after workstation or regional loss, remote backup transport, cold image
pulls, production traffic, or model downloads. Kubernetes used the app-only chart, local
storage and synthetic Secret files. The Ansible preparation path was syntax-checked.
Production infrastructure provisioning, ingress, real secret-manager access, model serving
and monitoring history remain outside the measured result. See the
[recovery runbook](../infra/disaster-recovery/README.md) for the operational dependencies.

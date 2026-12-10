# Disaster recovery

The recovery unit is the application's SQLite database and effective deployment configuration.
Keep the deployment revision, images, recovery credentials and backup store available from
outside the workload's failure domain. Local SQLite backups remain useful for maintenance.

## Prepare the external backup store

- Mount a separately administered, encrypted backup filesystem on the recovery controller.
  Use an authenticated transport and keep storage credentials in the OS or a secret manager.
  Use a private directory per deployment and backend. The filesystem must support POSIX rename
  and fsync. Set `DR_BACKUP_MOUNT` to its mountpoint so an unavailable mount fails the job.
- Keep snapshots or versioned copies under separate administrative access. Configure retention
  and capacity monitoring on the storage system. The publisher never deletes older points.
  SHA-256 detects corruption; the store's access controls and immutable copies protect against
  replacement of both a file and its manifest.
- Store a complete nonsecret Compose dotenv or Helm values file for the deployed revision.
  Include changed images, ports, model, storage and enabled profiles as appropriate. For
  Compose, put profiles such as `COMPOSE_PROFILES=monitoring` in the file and remove shell
  overrides. Keep secret values, credential-bearing URLs, raw Secret manifests and kubeconfig
  out of these inputs. Keep release images and the corresponding Git revision available
  independently. Restore onto new storage and review any explicit `existingClaim` setting.
- Install this repository's Python package on the controller and set `DR_PYTHON` to that
  interpreter if needed. For Kubernetes, set `DR_KUBECONFIG` and `DR_CONTEXT` explicitly.
  The workflow uses Helm release `idea` and deployment `idea-app` in the named namespace.
  Compose uses the supplied project name. Use the `compose-minimal` backend for the
  [minimal Compose configuration](../resource-optimization/README.md) in both directions. The controller needs access to the corresponding
  Docker daemon or Kubernetes API.

```bash
export DR_PYTHON="$PWD/.venv/bin/python"
export DR_BACKUP_MOUNT=/mnt/idea-finder-recovery
infra/disaster-recovery/recover.sh backup compose \
  "$DR_BACKUP_MOUNT/compose-prod" idea-prod /etc/idea-finder/compose.env
infra/disaster-recovery/recover.sh backup kubernetes \
  "$DR_BACKUP_MOUNT/kube-prod" idea-prod /etc/idea-finder/helm-values.yaml
```

A backup streams an online SQLite snapshot to the controller. The publisher verifies SQLite,
hashes the database and configuration, and publishes them together with a manifest by renaming
a staging directory. Use the example [systemd units](systemd/) on the controller to attempt a
backup every 30 seconds. Install and enable the timer after testing the service manually. Set
`DR_BACKEND`, `DR_STORE`, `DR_TARGET`, `DR_CONFIG`, `DR_PYTHON` and any required kubeconfig
settings in the private `/etc/idea-finder/recovery-backup.env`. Adjust the installation and mount
paths in the service for your host. Run under a dedicated identity with only the required
access. Alert on a failed service or a latest valid point older than the RPO. A timer invocation
can be skipped while a previous backup is still running.

## Recover the service

1. Fence application writers and suspend reconciliation for the failed release before cutover.
   Record incident start time and the newest known committed write. Choose a fresh project or
   namespace in the replacement environment and keep traffic away until verification passes.
2. For a Compose target, prepare a replacement Linux host with systemd, Docker, Compose and
   Buildx. The existing [Ansible playbook](../ansible/deploy.yml) accepts
   `-e idea_finder_prepare_only=true` to stage the deployment and render Vault-backed secrets
   without starting any services or backup timers. Run the recovery script from a versioned
   checkout with the package installed and the recovered image available. The restored dotenv
   comes from the external archive. Ansible's generated files can supply the credentials.
3. For disposable Kubernetes infrastructure, copy [the Terraform configuration](terraform/)
   into a private working directory. Run `terraform init` and
   `terraform apply -var=cluster=idea-dr-example -var=kubeconfig=/private/dir/kubeconfig`.
   Terraform creates a fresh Kind control plane, CNI and storage provisioner and loads the
   cached app image. For a real cluster, use the platform's infrastructure provisioning and
   supply its new kubeconfig, storage class and registry access; the same Helm recovery command
   applies the release. Suspend Argo CD until recovery is verified.
4. Retrieve the credentials from Ansible Vault or an independent secret manager into a private
   directory. Point `DR_SECRET_DIR` at that directory. It should contain `grafana_password`,
   `openai_api_key`, and `nyc_open_data_token`. Unused API tokens may be empty. Set permissions
   for the invoking identity and the relevant Compose container UIDs if using Compose file
   mounts. Kubernetes imports the files directly through the API, then mounts Secrets in
   workloads. Use restricted RBAC and encryption at rest in production. If credentials are
   unnecessary for the selected settings, leave `DR_SECRET_DIR` unset.
5. From the correct checkout, run the command for the replacement:
   ```bash
   infra/disaster-recovery/recover.sh restore compose \
     "$DR_BACKUP_MOUNT/compose-prod" idea-recovered -
   infra/disaster-recovery/recover.sh restore kubernetes \
     "$DR_BACKUP_MOUNT/kube-prod" idea-recovered -
   ```
   Missing or corrupt generations are logged and skipped newest-first. With no valid point,
   recovery stops before deployment. An interrupted deployment may leave resources for inspection;
   use a fresh target for the next attempt. SQLite is restored before the app starts.
6. Record the selected point, readiness time and any missing writes. The script verifies
   SQLite integrity, liveness, readiness, metrics, dashboard rendering and stored result access.
   Check any site-specific ingress, inference and monitoring dependencies before switching
   traffic. Reacquire the configured Ollama model from its trusted source if needed. Update
   the external backup job's target and reenable reconciliation only after matching the
   recovered Helm values and storage.

The archive covers the application's persistent SQLite state. Ollama's model cache and
provisioned monitoring configuration can be rebuilt from their sources. Grafana UI changes,
Prometheus historical metrics and any other PVCs require separate backups if they are in
your recovery scope.

## Reproduce the drill

Run on a Docker workstation with the existing `idea-finder:local` and Ollama images cached,
plus Kind, the pinned Kind node image, kubectl, Helm and Terraform for Kubernetes.

```bash
infra/disaster-recovery/drill.sh compose
infra/disaster-recovery/drill.sh kubernetes
```

Each invocation generates its own disposable target, backup store and synthetic secrets.
It deletes the workload resources and database volume or the entire Kind cluster, then
reconstructs from the surviving controller-side inputs. The Kubernetes run uses fresh
Terraform state for the replacement. Evidence stays in a private temporary directory.
See the [measured results](../../reports/disaster-recovery.md).

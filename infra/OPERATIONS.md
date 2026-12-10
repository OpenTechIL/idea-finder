# Idea Finder operations

## Local containers

Use Linux with Docker Engine, Compose v2.24 or later, and Buildx. Run commands from the repository
root. The dashboard binds to `127.0.0.1:8000`; Ollama is reachable from Compose services at
`http://ollama:11434`. Start the stack and download a model only when needed for ingestion.

```sh
docker compose up --build -d --wait
curl -fsS http://127.0.0.1:8000/readyz
docker compose exec ollama ollama pull qwen2.5:3b
docker compose exec app idea-finder ingest --provider ollama --limit 5
```

The web service reads the database and needs no model or credentials. Run existing
`idea-finder ingest`, `collect`, and `export` commands with `docker compose exec app`.
For periodic source collection, run the existing `scheduler` as a supervised process or schedule
`collect` with your host scheduler. Configure provider, model, sources, ports and image overrides
through the environment or a local `.env`. Compose stores SQLite, models, metrics, Grafana state
and backups in named volumes. The host CLI's `IDEA_FINDER_DB` does not change the container database path.

## Monitoring and credentials

```sh
install -d -m 0700 secrets
(umask 077; openssl rand -hex 24 > secrets/grafana_password)
chmod 0444 secrets/grafana_password
docker compose --profile monitoring up -d --wait
docker compose logs -f app
```

Open Grafana at `http://127.0.0.1:3000` and sign in as `admin` using that file. The file is readable
by Grafana's container user via a read-only bind mount and protected on the host by the private
directory. For an existing Grafana volume, rotate the stored admin password through Grafana as well.
Prometheus is internal. The provisioned dashboard shows scrape availability, request and error rates,
p95 request duration, and worker memory. Request graphs populate after dashboard traffic. Request logs
are JSON with route templates, status and duration. Docker rotates container logs locally.

The app exposes `/healthz` for liveness, `/readyz` for SQLite readiness, and `/metrics` for scraping.
Keep these endpoints private when placing a public TLS reverse proxy in front of the dashboard.
Use an SSH tunnel for Grafana. The app uses one Gunicorn worker with four threads so its in-process
metrics remain complete. Changing the worker count requires a multiprocess metrics design.

For API credentials, create `secrets/openai_api_key` and `secrets/nyc_open_data_token` with the
same private-directory pattern and include `-f compose.yaml -f compose.secrets.yaml` before the
Compose subcommand. An unused credential file can be empty. Keep values in files or Ansible Vault.
Compose mounts file-backed secrets read-only. Recreate the affected container after file replacement.

## SQLite backup and recovery

For loss of the deployment or its storage, use the
[external disaster recovery workflow](disaster-recovery/README.md).

On a deployed server the systemd timer runs daily at 02:15 UTC and catches up after downtime.
Check it with `systemctl list-timers idea-finder-backup.timer` and
`journalctl -u idea-finder-backup.service`. To run on demand, use
`sudo systemctl start idea-finder-backup.service` or run the Compose job directly.

```sh
docker compose run --rm --no-deps backup create --retention-days 14
docker compose run --rm --no-deps backup verify /backups/ideas-YYYYMMDDTHHMMSS.ffffffZ.sqlite3
```

Each backup uses SQLite's online backup API, checks integrity and required tables, and verifies
a second copy through the restore staging procedure before publishing. The job prunes routine
snapshots by age. Copy verified snapshots to encrypted off-host storage on a schedule appropriate
for your recovery objectives. Local named volumes share the server's failure domain.

To recover, pick and verify a snapshot, then stop every database user, including host or one-off
ingestion and collection processes. Use the same Compose project and configuration as the running
stack. Restore takes an exclusive maintenance lock shared with the backup command. It refuses
existing SQLite sidecars, which must be inspected with the database offline. Preserve the database
and its sidecars together if recovering from a crash. For an unreadable source database with
sidecars, quarantine them together before recovery. Never discard an uncheckpointed WAL.

```sh
docker compose stop app
docker compose run --rm --no-deps backup restore --offline /backups/ideas-YYYYMMDDTHHMMSS.ffffffZ.sqlite3
docker compose up -d --wait app
curl -fsS http://127.0.0.1:8000/readyz
docker compose exec app idea-finder export
```

Recovery atomically replaces the live file and saves the previous file under
`/backups/rollback-*.sqlite3`. Those files are retained for operator review. To undo a recovery,
verify the previous file and repeat the same offline procedure with it. For a deployment that uses
the secrets override, include it when bringing the app back up.

## Linux deployment

The playbook targets a systemd Linux host with SSH, sudo, Python, rootful Docker Engine and the
Compose and Buildx plugins already installed. It uses `/opt/idea-finder`, builds locally on the host,
starts the stack, verifies the web and Grafana endpoints, and enables and exercises the backup
service. Set `ollama_pull_model=true` to provision the configured model during deployment.
Keep SSH host-key checking enabled and verify the target fingerprint before connecting.

```sh
cp infra/ansible/inventory.example.ini infra/ansible/inventory.ini
cp infra/ansible/vault.example.yml infra/ansible/vault.yml
# Set the intended host and Vault values, using a Grafana password of at least 16 characters.
ansible-vault encrypt infra/ansible/vault.yml
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy.yml --ask-vault-pass
```

## Validation

Run `infra/validate.sh` with Python, Ansible and Compose installed. With Docker daemon access,
build `idea-finder:local` using `docker compose build app`, then run `infra/smoke.sh`.
It uses disposable volumes and checks app readiness and metrics, Ollama health, Grafana provisioning,
a successful Prometheus scrape, and a full offline restore with identical export output. It does
not download a model. CI also runs Python tests, lint and type checking, and gates the application
image on fixable high and critical vulnerabilities reported by Trivy.

The image defaults and scanner use multi-platform digests. Update tags and digests together,
then rerun validation, the image scan, and the stack smoke test.

Run `docker compose build --no-cache app` to refresh Debian packages with the same base image digest.

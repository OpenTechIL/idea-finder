#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose --env-file .env.example --profile monitoring --profile ops config --format json |
  python -c '
import json
import sys

services = json.load(sys.stdin)["services"]
for name in ("app", "backup", "ollama"):
    mounts = services[name]["tmpfs"]
    if len(mounts) != 1 or not mounts[0].startswith("/tmp:"):
        sys.exit(f"{name} must have one /tmp mount with its options in a single entry")
'
docker compose --env-file .env.example -f compose.yaml -f compose.secrets.yaml \
  --profile monitoring --profile ops config --quiet
python -m json.tool infra/grafana/dashboards/idea-finder.json >/dev/null
ansible-playbook -i infra/ansible/inventory.example.ini infra/ansible/deploy.yml \
  -e idea_finder_vault_file=vault.example.yml --syntax-check
bash -n infra/smoke.sh

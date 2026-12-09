#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
scratch=$(mktemp -d)
project="idea-finder-chaos-${scratch##*.}"
project=${project,,}
export IDEA_FINDER_PORT=0
cat > "$scratch/override.yml" <<'YAML'
services:
  app:
    environment:
      PYTHONPATH: /checkout/src
    volumes:
      - ./src:/checkout/src:ro
    tmpfs:
      - /fault:rw,noexec,nosuid,nodev,size=1m,mode=1777
YAML
compose=(timeout 180 docker compose --env-file .env.example -f compose.yaml
         -f "$scratch/override.yml" --project-name "$project")
cleanup() {
  "${compose[@]}" down --volumes --remove-orphans >/dev/null
  rm -rf -- "$scratch"
}
trap cleanup EXIT

"${compose[@]}" up -d --no-build --wait --wait-timeout 90 app ollama
address=$("${compose[@]}" port app 8000)
check() {
  curl --max-time 5 --fail --silent --show-error "http://$address$1" >/dev/null
}
ollama_reachable() {
  "${compose[@]}" exec -T app python -c '
import os
from urllib.request import urlopen
urlopen(os.environ["OLLAMA_BASE_URL"] + "/api/tags", timeout=2).close()
' >/dev/null 2>&1
}
verify_outage() {
  if ollama_reachable; then
    echo "Ollama unexpectedly reachable" >&2
    exit 1
  fi
  check /readyz
  check /
}
ollama_reachable
"${compose[@]}" stop ollama
verify_outage
"${compose[@]}" up -d --wait --wait-timeout 90 ollama
ollama_reachable
echo "Ollama outage and recovery passed"

container=$("${compose[@]}" ps -q ollama)
timeout 15 docker network disconnect "${project}_default" "$container"
verify_outage
timeout 15 docker network connect --alias ollama "${project}_default" "$container"
ollama_reachable
echo "Network isolation and recovery passed"

"${compose[@]}" exec -T app python - <<'PY'
import errno
import os
import sqlite3
from pathlib import Path
from time import monotonic
from urllib.request import urlopen
from idea_finder.storage import Store

store = Store(Path(os.environ["IDEA_FINDER_DB"]), timeout=0.25)
with store.connect() as writer:
    writer.execute("BEGIN IMMEDIATE")
    start = monotonic()
    try:
        with store.connect() as contender:
            contender.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as error:
        assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
        assert monotonic() - start < 2
    else:
        raise AssertionError("Expected a contested write")
    assert urlopen("http://127.0.0.1:8000/", timeout=3).status == 200
with store.connect() as recovered:
    recovered.execute("BEGIN IMMEDIATE")
print("SQLite writer contention and recovery passed")

pressure = Path("/fault/fill")
try:
    pressure.write_bytes(b"x" * (2 * 1024 * 1024))
except OSError as error:
    assert error.errno == errno.ENOSPC
else:
    raise AssertionError("Expected tmpfs exhaustion")
finally:
    assert urlopen("http://127.0.0.1:8000/readyz", timeout=3).status == 200
    pressure.unlink(missing_ok=True)
pressure.write_bytes(b"recovered")
print("Isolated tmpfs exhaustion and recovery passed")
PY

"${compose[@]}" exec -T app idea-finder ingest --provider demo
"${compose[@]}" exec -T app idea-finder export > "$scratch/before.json"
"${compose[@]}" restart app
for attempt in {1..20}; do
  address=$("${compose[@]}" port app 8000)
  if check /readyz 2>/dev/null; then break; fi
  if (( attempt == 20 )); then exit 1; fi
  sleep 1
done
"${compose[@]}" exec -T app idea-finder export > "$scratch/after.json"
cmp "$scratch/before.json" "$scratch/after.json"
unlink "$scratch/before.json"
unlink "$scratch/after.json"
echo "Container restart and durable data passed"

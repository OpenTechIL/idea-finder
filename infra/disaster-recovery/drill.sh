#!/usr/bin/env bash
# All deletion targets are created by this invocation; no caller-supplied names.
set -euo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
dr=$PWD/infra/disaster-recovery
[[ $# == 1 && $1 =~ ^(compose|compose-minimal|kubernetes)$ ]]
backend=$1
image=${DR_DRILL_IMAGE:-idea-finder:local}
work=$(mktemp -d /tmp/idea-dr-XXXXXXXX)
id=${work##*-}
id=${id,,}
target=idea-dr-$id
export DR_PYTHON=${DR_PYTHON:-$PWD/.venv/bin/python}
export DR_SECRET_DIR=$work/secrets
mkdir "$work/store" "$work/secrets" "$work/input"
# Synthetic credential material is independent of the backup and the workload.
for name in grafana_password openai_api_key nyc_open_data_token; do
    "$DR_PYTHON" -c 'import secrets; print(secrets.token_hex(24), end="")' \
        > "$DR_SECRET_DIR/$name"
    chmod 0444 "$DR_SECRET_DIR/$name"
done
export DR_KUBECONFIG=$work/kubeconfig DR_CONTEXT=kind-$target
unset COMPOSE_PROFILES
config=$work/input/config
recover=("$dr/recover.sh")
compose=(timeout 180 docker compose -p "$target" -f compose.yaml --env-file "$work/cleanup.env")
if [[ $backend == compose-minimal ]]; then compose+=(-f compose.minimal.yaml); fi
printf 'IDEA_FINDER_PORT=0\n' > "$work/cleanup.env"
kube=(kubectl --kubeconfig "$DR_KUBECONFIG" --context "$DR_CONTEXT" -n "$target")
cluster_owned=0
compose_owned=0
cleanup() {
    if (( cluster_owned )); then
        timeout 120 kind delete cluster --name "$target" --kubeconfig "$DR_KUBECONFIG"
    elif (( compose_owned )); then
        "${compose[@]}" down --volumes
    fi
}
trap cleanup EXIT
provision() {
    local state_dir=$work/$1
    mkdir "$state_dir"
    cp "$dr/terraform/main.tf" "$state_dir/"
    terraform -chdir="$state_dir" init -input=false -no-color
    terraform -chdir="$state_dir" apply -auto-approve -input=false -no-color \
        -var="cluster=$target" -var="kubeconfig=$DR_KUBECONFIG" -var="app_image=$image"
}
if [[ $backend == compose* ]]; then
    printf 'IDEA_FINDER_PORT=0\nOLLAMA_MODEL=dr-config-canary\nIDEA_FINDER_IMAGE=%s\nOLLAMA_IMAGE=ollama/ollama:0.40.21\n' \
        "$image" > "$config"
    cluster_check=$(docker compose ls --all --format json)
    if [[ $cluster_check == *"\"$target\""* ]]; then
        echo "Compose project collision" >&2
        exit 1
    fi
    compose_owned=1
    "${compose[@]}" --env-file "$config" up --detach --no-build --wait app
    live=("${compose[@]}" exec -T app)
else
    printf 'ollama: {enabled: false}\nmonitoring: {enabled: false}\napp: {model: dr-config-canary, image: "%s"}\n' \
        "$image" > "$config"
    existing=$(kind get clusters)
    if grep -Fxq "$target" <<< "$existing"; then
        echo "Kind cluster collision" >&2
        exit 1
    fi
    cluster_owned=1
    provision original
    timeout 220 helm --kubeconfig "$DR_KUBECONFIG" --kube-context "$DR_CONTEXT" \
        install idea "$PWD/infra/kubernetes/chart" --namespace "$target" --create-namespace \
        -f "$config" --wait --timeout 180s
    live=("${kube[@]}" exec deployment/idea-app --)
fi
"${live[@]}" idea-finder ingest --source sample --provider demo
marker='
import os, sqlite3, sys, time
with sqlite3.connect(os.environ["IDEA_FINDER_DB"]) as db:
    db.execute("CREATE TABLE IF NOT EXISTS dr_markers (id INTEGER PRIMARY KEY, written REAL)")
    if len(sys.argv) > 1:
        db.execute("INSERT INTO dr_markers VALUES (?, ?)", (int(sys.argv[1]), time.time()))
    else:
        for row in db.execute("SELECT id FROM dr_markers ORDER BY id"):
            print(row[0])
'
"${live[@]}" python -c "$marker" 1
expected=$("${live[@]}" idea-finder export)
good=$("${recover[@]}" backup "$backend" "$work/store" "$target" "$config")
bad=$("${recover[@]}" backup "$backend" "$work/store" "$target" "$config")
missing=$("${recover[@]}" backup "$backend" "$work/store" "$target" "$config")
printf 'corruption drill\n' > "$bad/database.sqlite3"
unlink "$missing/database.sqlite3"
mkdir "$work/unusable"
mv "$good" "$work/unusable/"
if "${recover[@]}" restore "$backend" "$work/store" "$target" - > "$work/rejected.log" 2>&1; then
    echo "No-valid-backups drill unexpectedly succeeded" >&2
    exit 1
fi
grep -F 'No usable recovery point' "$work/rejected.log"
mv "$work/unusable/${good##*/}" "$work/store/"
unlink "$config"
"${live[@]}" python -c "$marker" 2
# The clock starts with deliberate loss and includes infrastructure reconstruction.
clock() { "$DR_PYTHON" -c 'import time; print(time.monotonic())'; }
start=$(clock)
loss_time=$("$DR_PYTHON" -c 'import time; print(time.time())')
cleanup
if [[ $backend == kubernetes ]]; then
    provision replacement
fi
"${recover[@]}" restore "$backend" "$work/store" "$target" -
[[ $("${live[@]}" python -c "$marker") == 1 ]]
[[ $("${live[@]}" idea-finder export) == "$expected" ]]
[[ $("${live[@]}" printenv OLLAMA_MODEL) == dr-config-canary ]]
"${live[@]}" python -c "$marker" 3
[[ $("${live[@]}" python -c "$marker") == $'1\n3' ]]
if [[ $backend == kubernetes ]]; then
    "${live[@]}" test -s /run/credentials/openai_api_key
else
    restored_compose=("${compose[@]}" -f compose.secrets.yaml)
    "${restored_compose[@]}" exec -T app test -s /run/secrets/openai_api_key
    if [[ $backend == compose-minimal ]]; then
        [[ $("${restored_compose[@]}" ps --status running --services) == app ]]
    fi
fi
end=$(clock)
"$DR_PYTHON" - "$start" "$end" "$loss_time" "${good##*/}" <<'PY'
import sys
from datetime import UTC, datetime

start, end, loss = map(float, sys.argv[1:4])
capture = datetime.strptime(sys.argv[4], "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=UTC).timestamp()
rto, rpo = end - start, loss - capture
print(f"RTO {rto:.3f}s (target 300s); recovery point age {rpo:.3f}s (target 60s); 1 of 2 markers lost")
if not (0 <= rto <= 300 and 0 <= rpo <= 60):
    raise SystemExit("Drill exceeded its recovery objectives")
PY
printf 'Drill evidence retained at %s\n' "$work"

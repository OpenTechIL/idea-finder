#!/usr/bin/env bash
set -euo pipefail
umask 077
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
dr=$root/infra/disaster-recovery
if [[ $# != 5 || ! $1 =~ ^(backup|restore)$ || ! $2 =~ ^(compose|compose-minimal|kubernetes)$ ]]; then
    echo "Usage: $0 backup|restore compose|compose-minimal|kubernetes STORE TARGET CONFIG_OR_DASH" >&2
    exit 2
fi
operation=$1 backend=$2 store=$3 target=$4 config=$5
[[ $target =~ ^[a-z][a-z0-9-]{0,29}$ ]]
[[ -d $store ]]
if [[ -n ${DR_BACKUP_MOUNT:-} ]]; then
    # An unavailable remote mount must not silently become a local backup directory.
    mount=$(realpath "$DR_BACKUP_MOUNT")
    mountpoint -q "$mount"
    [[ $(realpath "$store") == "$mount/"* ]]
fi
scratch=$(mktemp -d)
pod=
cleanup() {
    if [[ -n $pod ]]; then
        "${kube[@]}" delete pod "$pod" --ignore-not-found --wait=true >&2
    fi
    # Only fixed files in the private staging directory are removed.
    unlink "$scratch/database.sqlite3" 2>/dev/null || true
    unlink "$scratch/deployment.conf" 2>/dev/null || true
    rmdir "$scratch" 2>/dev/null || true
}
trap cleanup EXIT
archive=("${DR_PYTHON:-python3}" "$dr/archive.py" "$store")
runtime=$(cat "$dr/runtime.py")

if [[ $operation == restore ]]; then
    [[ $config == - ]]
    point=$("${archive[@]}" select "$scratch")
    printf 'Selected recovery point %s\n' "$point"
    config=$scratch/deployment.conf
fi
[[ -r $config ]]
if [[ $operation == restore && -n ${DR_SECRET_DIR:-} ]]; then
    for name in grafana_password openai_api_key nyc_open_data_token; do
        [[ -r $DR_SECRET_DIR/$name ]] || { echo "Missing secret file: $name" >&2; exit 1; }
    done
fi
if [[ $backend == compose* ]]; then
    compose=(timeout 300 docker compose --project-directory "$root" -p "$target"
        -f "$root/compose.yaml" --env-file "$config")
    if [[ $backend == compose-minimal ]]; then
        compose+=(-f "$root/compose.minimal.yaml")
    fi
    if [[ -n ${DR_SECRET_DIR:-} ]]; then
        export GRAFANA_PASSWORD_FILE="$DR_SECRET_DIR/grafana_password"
        export OPENAI_SECRET_FILE="$DR_SECRET_DIR/openai_api_key"
        export NYC_OPEN_DATA_SECRET_FILE="$DR_SECRET_DIR/nyc_open_data_token"
        compose+=(-f "$root/compose.secrets.yaml")
    fi
    live=("${compose[@]}" exec -T app)
else
    : "${DR_KUBECONFIG:?Set the path to the intended cluster kubeconfig}"
    : "${DR_CONTEXT:?Set the intended Kubernetes context}"
    kube=(kubectl --kubeconfig "$DR_KUBECONFIG" --context "$DR_CONTEXT" --namespace "$target"
        --request-timeout=90s)
    helm=(timeout 310 helm --kubeconfig "$DR_KUBECONFIG" --kube-context "$DR_CONTEXT"
        --namespace "$target")
    live=("${kube[@]}" exec -i deployment/idea-app --)
fi

if [[ $operation == backup ]]; then
    captured=$("${archive[@]}" timestamp)
    "${live[@]}" python -c "$runtime" snapshot > "$scratch/database.sqlite3"
    "${archive[@]}" publish "$scratch/database.sqlite3" "$config" "$captured"
    exit
fi

if [[ $backend == compose* ]]; then
    "${compose[@]}" config --quiet
    existing=$("${compose[@]}" ps --all --quiet app)
    if [[ -n $existing ]]; then
        echo "Use a fresh Compose project for recovery" >&2
        exit 1
    fi
    "${compose[@]}" run --no-deps --rm -T --entrypoint python backup -c "$runtime" restore \
        < "$scratch/database.sqlite3"
    "${compose[@]}" up --detach --wait --wait-timeout 180 --no-build
else
    existing=$("${kube[@]}" get namespace "$target" --ignore-not-found -o name)
    if [[ -n $existing ]]; then
        echo "Use a fresh Kubernetes namespace for recovery" >&2
        exit 1
    fi
    "${kube[@]}" create namespace "$target"
    values=(-f "$config")
    if [[ -n ${DR_SECRET_DIR:-} ]]; then
        "${kube[@]}" create secret generic idea-finder-grafana-admin \
            --from-file="admin-password=$DR_SECRET_DIR/grafana_password"
        "${kube[@]}" create secret generic idea-finder-app \
            --from-file="openai_api_key=$DR_SECRET_DIR/openai_api_key" \
            --from-file="nyc_open_data_token=$DR_SECRET_DIR/nyc_open_data_token"
        values+=(--set-string app.existingSecret=idea-finder-app
            --set-string grafana.existingSecret=idea-finder-grafana-admin)
    fi
    chart=$root/infra/kubernetes/chart
    "${helm[@]}" install idea "$chart" "${values[@]}" --set app.replicas=0
    # Use the deployed workload's exact image, identity and storage settings.
    restore_pod=idea-recovery
    "${kube[@]}" get deployment idea-app -o json |
        python3 -c '
import json, sys
spec = json.load(sys.stdin)["spec"]["template"]["spec"]
container = spec["containers"][0]
for field in ("startupProbe", "readinessProbe", "livenessProbe"):
    del container[field]
container["command"] = ["sleep", "600"]
spec.update(restartPolicy="Never", activeDeadlineSeconds=600)
json.dump(dict(apiVersion="v1", kind="Pod", metadata={"name": sys.argv[1]}, spec=spec), sys.stdout)
' "$restore_pod" | "${kube[@]}" create -f -
    pod=$restore_pod
    "${kube[@]}" wait --for=condition=Ready "pod/$pod" --timeout=85s
    "${kube[@]}" exec -i "$pod" -- python -c "$runtime" restore < "$scratch/database.sqlite3"
    "${kube[@]}" delete pod "$pod" --wait=true
    pod=
    "${helm[@]}" upgrade idea "$chart" "${values[@]}" --set app.replicas=1 --wait --timeout 240s
fi
"${live[@]}" python -c "$runtime" check

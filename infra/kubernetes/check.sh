#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
context=${1:?Pass a Kind kubeconfig context explicitly}
shift
[[ "$context" == kind-* ]] || { echo "This test requires a disposable namespace on Kind." >&2; exit 2; }
scratch=$(mktemp -d)
namespace="idea-k8s-check-${scratch##*.}"
namespace=${namespace,,}
chart=infra/kubernetes/chart
kube=(kubectl --context "$context" --namespace "$namespace")
release=(helm --kube-context "$context" --namespace "$namespace")
created=false
forward_pid=
cleanup() {
  local status=$?
  if [[ -n "$forward_pid" ]]; then kill "$forward_pid" 2>/dev/null || true; fi
  if "$created"; then
    if (( status )); then
      "${kube[@]}" get pods,pvc -o wide >&2 || true
      "${kube[@]}" get events --sort-by=.metadata.creationTimestamp | tail -18 >&2 || true
    fi
    "${kube[@]}" delete namespace "$namespace" --wait=true --timeout=75s >/dev/null || true
  fi
  rm -rf -- "$scratch"
}
trap cleanup EXIT

cmp infra/grafana/dashboards/idea-finder.json "$chart/files/idea-finder.json"
helm lint "$chart" --strict
helm lint "$chart" --strict "$@"
"${kube[@]}" create namespace "$namespace" >/dev/null
created=true
"${kube[@]}" label namespace "$namespace" pod-security.kubernetes.io/enforce=restricted >/dev/null
python -c 'import secrets; print(secrets.token_urlsafe(32), end="")' > "$scratch/password"
"${kube[@]}" create secret generic idea-finder-grafana-admin \
  --from-file="admin-password=$scratch/password" >/dev/null
"${release[@]}" template idea "$chart" "$@" > "$scratch/chart.yaml"
"${kube[@]}" apply --dry-run=server --validate=strict -f "$scratch/chart.yaml" >/dev/null

start=$SECONDS
"${release[@]}" upgrade --install idea "$chart" --wait --timeout 180s "$@"
printf 'Healthy release in %ss\n' "$((SECONDS - start))"
if "${kube[@]}" auth can-i get secrets --as="system:serviceaccount:$namespace:idea" --quiet; then
  echo "Workload service account unexpectedly reads secrets" >&2
  exit 1
fi
"${kube[@]}" exec deployment/idea-app -- python -c '
import os
from pathlib import Path
assert os.getuid() == 10001
assert not Path("/var/run/secrets/kubernetes.io/serviceaccount/token").exists()
status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
assert int(status["CapEff"], 16) == 0 and status["NoNewPrivs"].strip() == "1"
'
"${kube[@]}" exec deployment/idea-app -- idea-finder ingest --provider demo
"${kube[@]}" exec deployment/idea-app -- idea-finder export > "$scratch/before.json"
claim=$("${kube[@]}" get pvc idea-app -o jsonpath='{.metadata.uid}')

if "${kube[@]}" get deployment/idea-ollama >/dev/null 2>&1; then
  "${kube[@]}" exec deployment/idea-app -- python -c '
import json, os
from urllib.request import urlopen
with urlopen(os.environ["OLLAMA_BASE_URL"] + "/api/tags", timeout=5) as response:
    assert isinstance(json.load(response)["models"], list)
'
  echo "App-to-Ollama service connectivity passed"
fi

if "${kube[@]}" get deployment/idea-prometheus >/dev/null 2>&1; then
  "${kube[@]}" port-forward --address=127.0.0.1 svc/idea-prometheus :9090 \
    > "$scratch/forward.log" 2>&1 &
  forward_pid=$!
  port=
  for attempt in {1..15}; do
    port=$(sed -n 's/^Forwarding from 127.0.0.1:\([0-9]*\).*/\1/p' "$scratch/forward.log")
    [[ -n "$port" ]] && break
    sleep 1
  done
  [[ -n "$port" ]]
  for attempt in {1..22}; do
    if curl --silent --fail --max-time 2 --get --data-urlencode 'query=up{job="idea-finder"}' \
      "http://127.0.0.1:$port/api/v1/query" | python -c '
import json, sys
sys.exit(not any(row["value"][1] == "1" for row in json.load(sys.stdin)["data"]["result"]))
' 2>/dev/null; then break; fi
    if (( attempt == 22 )); then exit 1; fi
    sleep 1
  done
  kill "$forward_pid"
  wait "$forward_pid" || true
  forward_pid=
  echo "Prometheus recorded a live app scrape"
fi

# An unrelated pod has no matching ingress peer. A Kind CNI may accept the
# policy objects without enforcing them, so distinguish those observations.
target=$("${kube[@]}" get service idea-app -o jsonpath='{.spec.clusterIP}')
"${kube[@]}" get deployment idea-app -o json | python -c '
import json, sys
app = json.load(sys.stdin)["spec"]["template"]["spec"]
container = app["containers"][0]
command = """
import socket, sys
try:
    with socket.create_connection((sys.argv[1], 8000), timeout=3):
        print("reachable")
except OSError:
    print("blocked")
"""
pod = {
    "apiVersion": "v1",
    "kind": "Pod",
    "metadata": {"name": "network-probe"},
    "spec": {
        "restartPolicy": "Never",
        "serviceAccountName": app["serviceAccountName"],
        "automountServiceAccountToken": False,
        "securityContext": app["securityContext"],
        "containers": [{
            "name": "probe",
            "image": container["image"],
            "imagePullPolicy": container["imagePullPolicy"],
            "securityContext": container["securityContext"],
            "resources": container["resources"],
            "command": ["python", "-c", command, sys.argv[1]],
        }],
    },
}
print(json.dumps(pod))
' "$target" | "${kube[@]}" create -f - >/dev/null
"${kube[@]}" wait pod/network-probe --for=jsonpath='{.status.phase}'=Succeeded --timeout=45s >/dev/null
network_result=$("${kube[@]}" logs network-probe)
case "$network_result" in
  blocked) echo "Unrelated pod could not connect to the ready app service" ;;
  reachable)
    echo "Unrelated pod reached the app service. NetworkPolicy enforcement is absent or ineffective."
    [[ ${REQUIRE_NETWORK_POLICY:-0} != 1 ]]
    ;;
  *) echo "Unexpected network probe result" >&2; exit 1 ;;
esac

start=$SECONDS
if "${release[@]}" upgrade idea "$chart" "$@" \
  --set-string app.image=localhost/idea-finder:nonexistent \
  --set app.imagePullPolicy=Never --wait --timeout 25s > "$scratch/failure.log" 2>&1; then
  echo "Missing-image upgrade unexpectedly succeeded" >&2
  exit 1
fi
"${kube[@]}" get pods -l app.kubernetes.io/component=app \
  -o jsonpath='{.items[*].status.containerStatuses[*].state.waiting.reason}' |
  grep -q 'ErrImageNeverPull'
[[ $("${release[@]}" status idea -o json | python -c 'import json,sys; print(json.load(sys.stdin)["info"]["status"])') == failed ]]
printf 'Missing-image failure detected in %ss\n' "$((SECONDS - start))"

start=$SECONDS
"${release[@]}" rollback idea 1 --wait --timeout 120s
"${kube[@]}" exec deployment/idea-app -- idea-finder export > "$scratch/after.json"
cmp "$scratch/before.json" "$scratch/after.json"
[[ $("${kube[@]}" get pvc idea-app -o jsonpath='{.metadata.uid}') == "$claim" ]]
printf 'Rollback restored the app and preserved SQLite in %ss\n' "$((SECONDS - start))"

start=$SECONDS
pod=$("${kube[@]}" get pod -l app.kubernetes.io/component=app -o jsonpath='{.items[0].metadata.name}')
"${kube[@]}" delete pod "$pod" --wait=true --timeout=60s >/dev/null
"${kube[@]}" rollout status deployment/idea-app --timeout=90s
"${kube[@]}" exec deployment/idea-app -- idea-finder export > "$scratch/recovered.json"
cmp "$scratch/before.json" "$scratch/recovered.json"
printf 'Pod replacement and export verification completed in %ss\n' "$((SECONDS - start))"

#!/usr/bin/env bash
# Compare model residency policy without changing the classification request.
set -euo pipefail
[[ $# == 3 ]] || { echo "Usage: $0 MODEL_STORE MODEL OUTPUT_DIRECTORY" >&2; exit 2; }
model_store=$(realpath "$1")
model=$2
output=$(realpath "$3")
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
python=${RESOURCE_PYTHON:-.venv/bin/python}
container=
cleanup() {
    if [[ -n $container ]]; then timeout 20 docker stop -t 2 "$container" >/dev/null || true; fi
}
trap cleanup EXIT

for variant in baseline tuned; do
    keep_alive=5m
    [[ $variant == baseline ]] || keep_alive=15s
    container=$(timeout 30 docker run --detach --rm --pull never --cpus "${OLLAMA_TEST_CPUS:-4}" \
        --memory "${OLLAMA_TEST_MEMORY:-5g}" --memory-swap "${OLLAMA_TEST_MEMORY:-5g}" \
        --read-only --cap-drop ALL --security-opt no-new-privileges \
        --tmpfs /tmp:rw,nosuid,nodev --publish 127.0.0.1::11434 \
        --mount "type=bind,src=$model_store,dst=/models,readonly" \
        --env HOME=/tmp --env OLLAMA_MODELS=/models --env OLLAMA_NOPRUNE=true \
        --env OLLAMA_HOST=0.0.0.0 --env OLLAMA_NUM_PARALLEL=1 --env OLLAMA_MAX_QUEUE=8 \
        --env OLLAMA_MAX_LOADED_MODELS=1 --env "OLLAMA_KEEP_ALIVE=$keep_alive" \
        --entrypoint /bin/ollama "${OLLAMA_TEST_IMAGE:-ollama/ollama:0.40.21}" serve)
    endpoint=http://$(docker port "$container" 11434/tcp)
    timeout 30 bash -c 'until curl -fsS --max-time 2 "$1/api/tags" >/dev/null 2>&1; do sleep 1; done' _ "$endpoint"
    timeout 900 "$python" -m idea_finder.evaluation --split held-out --model "$model" --fresh \
        --endpoint "$endpoint" --fixtures "${OLLAMA_FIXTURES:-evaluation}" \
        --cache "$output/$variant/cache" --output "$output/$variant"
    docker stats --no-stream --format '{{json .}}' "$container" > "$output/$variant/loaded-stats.json"
    sleep 23
    curl -fsS --max-time 5 "$endpoint/api/ps" > "$output/$variant/idle-models.json"
    docker stats --no-stream --format '{{json .}}' "$container" > "$output/$variant/idle-stats.json"
    timeout 20 docker stop -t 2 "$container" >/dev/null
    container=
done

"$python" - "$output" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
runs = [json.loads((root / name / "results.json").read_text()) for name in ("baseline", "tuned")]
baseline, tuned = [result["runs"][0] for result in runs]
assert runs[0]["fixture_sha256"] == runs[1]["fixture_sha256"]
assert {k: v for k, v in baseline["configuration"].items() if k != "endpoint"} == {
    k: v for k, v in tuned["configuration"].items() if k != "endpoint"
}
assert baseline["label_groups"] == tuned["label_groups"]
for before, after in zip(baseline["predictions"], tuned["predictions"], strict=True):
    assert before["predicted_category"] == after["predicted_category"], before["source_row"]
idle = [json.loads((root / name / "idle-models.json").read_text()) for name in ("baseline", "tuned")]
assert any(model["digest"] == tuned["configuration"]["model_digest"] for model in idle[0]["models"])
assert idle[1]["models"] == []
print(f"Identical relevance and category predictions on {len(tuned['predictions'])} held-out records")
PY

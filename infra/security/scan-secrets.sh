#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
mkdir "$scratch/source"
git archive HEAD | tar -x -C "$scratch/source"
if command -v trivy >/dev/null; then
  timeout 90 trivy fs --quiet --scanners secret --skip-db-update --format json \
    "$scratch/source" > "$scratch/findings.json"
else
  timeout 90 docker run --rm --network none \
    --mount "type=bind,src=$scratch/source,dst=/checkout,readonly" \
    aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 \
    fs --quiet --scanners secret --skip-db-update --format json /checkout > "$scratch/findings.json"
fi
# Print rule IDs only. Trivy's report contains matched text and source line contents.
python - "$scratch/findings.json" <<'PY'
import json
import sys
from collections import Counter
from pathlib import Path

report = json.loads(Path(sys.argv[1]).read_text())
findings = Counter(
    item["RuleID"]
    for result in report.get("Results", [])
    for item in result.get("Secrets", [])
)
print(f"Secret findings in the committed snapshot: {sum(findings.values())}")
for rule, count in sorted(findings.items()):
    print(f"{rule}: {count}")
sys.exit(bool(findings))
PY

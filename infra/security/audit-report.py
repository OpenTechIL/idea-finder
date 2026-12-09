"""Summarize a Trivy audit and enforce the existing image severity gate."""

import argparse
import json
from collections import Counter
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    args = parser.parse_args()

    directory = Path(args.directory)
    audit = json.loads((directory / "audit.json").read_text())
    sbom = json.loads((directory / "sbom.cdx.json").read_text())
    results = audit["Results"]
    classes = {target.get("Class") for target in results if target.get("Packages")}
    if not {"os-pkgs", "lang-pkgs"}.issubset(classes):
        parser.error("Audit must contain OS and language package inventories.")
    if sbom.get("bomFormat") != "CycloneDX" or not sbom.get("components"):
        parser.error("CycloneDX inventory is missing components.")
    findings = {
        (
            item["VulnerabilityID"],
            item["PkgName"],
            item["Severity"],
            bool(item.get("FixedVersion")),
        )
        for target in results
        for item in target.get("Vulnerabilities", [])
    }
    by_severity = Counter(severity for _, _, severity, _ in findings)
    print(f"CycloneDX components: {len(sbom['components'])}")
    print(f"Distinct advisory/package/severity/fix-availability combinations: {dict(by_severity)}")
    blocking = sorted(
        (advisory, package, severity)
        for advisory, package, severity, fix in findings
        if fix and severity in {"HIGH", "CRITICAL"}
    )
    for advisory, package, severity in blocking:
        print(f"{severity} {advisory} {package} has a fix")
    return int(bool(blocking))


if __name__ == "__main__":
    raise SystemExit(main())

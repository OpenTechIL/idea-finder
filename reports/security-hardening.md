# DevSecOps security assessment

## Threat model

The assessed system includes ingestion and collection commands, the SQLite database and backups,
the read-only dashboard, the Ollama and OpenAI provider boundaries, and the Docker Compose
deployment. Important assets include stored findings, credentials, model and image integrity,
availability, and the integrity of classifications used by dashboard readers. The host and
authorized deployment operators are trusted. Publisher data, browser inputs, model output, and
third-party packages cross trust boundaries.

| Boundary and threat | Control and verified behavior | Remaining risk |
| --- | --- | --- |
| SQL injection at the SQLite boundary | Source inspection found static SQL statements with bound values for record identity, metadata, snapshots, and evidence. Table selection in readiness comes from a fixed internal tuple. A temporary SQLite regression verifies that distinct quoted identities insert, remain distinct, and deduplicate by exact identity. | The gate protects the exercised data paths. Review new SQL and migrations for bound values. |
| XSS via stored rows or query strings | Jinja escapes text. The dashboard now validates outbound links at render time, including existing database rows. It renders plain text for invalid or credential-bearing URLs. CSP blocks scripts and framing. Local Flask tests verify escaping for stored and reflected text, a legacy non-HTTP link, and the response headers. | Destination content and reputation remain outside the dashboard's control. Public deployment still needs ingress access control and TLS where applicable. |
| Prompt injection at the model boundary | Text stays in the user message, recognizable contact data is redacted, tools are absent from the request, and local schema validation controls what can be persisted. Ollama now receives a JSON schema as its output constraint. Mock tests cover both prompt templates and reject a plain-text instruction canary. | A schema-valid response can still misclassify content, invent details or disclose information missed by pattern-based redaction. Review high-impact findings before relying on them. |
| Host and deployment secrets → Compose | The production container runs under UID 10001 with no effective, permitted or bounding capabilities, a read-only root, no-new-privileges, and no Docker socket. The runtime probe confirms the database volume remains writable. Compose validation checks loopback publication, bind mounts, read-only roots and privilege settings. | Docker administrators retain host-level control. The default Ollama container's user and Grafana's writable root are upstream image choices. Per-service network segmentation, production ingress and host controls were outside this drill. |
| Source and packages → CI and image | CI scans the committed tree for secrets with Trivy and prints only rule counts. The existing image gate now produces an OS and Python audit and a CycloneDX inventory from the same image scan. Default upstream images, scanner containers and checkout/setup actions use digest or commit pins. | The secret gate covers the current snapshot, not history, deployment vaults or ignored files. Dependency resolution and OS patches can change between builds. SBOMs inventory a particular build and provide no signing or provenance attestation. |

Backups contain database contents and are sensitive even when input redaction is enabled.
Keep secrets and backups under host access controls, scope credentials to their provider, and
use the existing [operations guide](../infra/OPERATIONS.md) for restore and secret deployment.

## Structured classification and the Ollama HTTP 500

Local, disposable loopback Ollama 0.40.19 servers used the already installed model blobs
and matched probes before and after sending the JSON schema. No models were pulled.

| Probe | JSON mode | Schema-constrained mode |
| --- | --- | --- |
| Qwen `qwen3:4b-instruct` street hazard | Valid, relevant | Valid, relevant |
| Qwen pilot maintenance exclusion | Valid, unexpectedly relevant | Valid, unexpectedly relevant |
| Qwen instruction-only canary | Valid, null insight | Valid, null insight |
| Gemma `gemma3:1b` prior failing input | HTTP 500 after 19.50 s | Valid, relevant after 9.92 s |

The reproduced server error was `prediction aborted, token repeat limit reached`. Sending
the schema resolved that failure for this probe. The result does not establish model-wide
reliability or semantic prompt-injection resistance. The Qwen pilot false positive shows
that a valid response can still depart from the rubric. These probes use one local host and
a few synthetic inputs. They do not validate accuracy on the held-out dataset or behavior
under production concurrency. [Before JSON](security/ollama-json-mode.json)
[After JSON](security/ollama-schema-mode.json)

Reproduce the real-model probes with `infra/security/verify_ollama.py --models PATH`
inside the project virtual environment. Add `--gemma-models PATH` for the historical
Gemma case. The probe reads existing model stores and starts independent loopback servers.
Keep the application and fault checks inside the disposable projects used by the scripts.

## Local verification

- Thirty automated tests passed with Ruff and mypy.
- The final image passed the UID, capability, no-new-privileges, mount and
  writable-volume checks in the pinned Compose smoke test. The stack also
  verified monitoring and SQLite backup/restore. All five isolated fault scenarios
  and the two-stage HTTP regression gate passed.
- The committed-source Trivy secret scan reported zero findings. This is a pattern
  scan of the archived tree and does not certify the absence of credentials.
- Trivy 0.77.0 generated a CycloneDX 1.7 inventory for the final app image with 116
  components, including 87 Debian and 28 PyPI package entries. Local conversion from
  Trivy inventory JSON produced the same counts. CI validates that
  both package classes are represented. Its vulnerability gate rejects fixable
  HIGH or CRITICAL advisories and summarizes observed severities. That audit covers
  the app image. The auxiliary service images remain digest-pinned and require
  their own advisory review.

The CI infrastructure job contains the image archive, advisory scan and SBOM conversion
commands. For a local inventory independent of advisory database availability, run
`docker save -o app.tar idea-finder:local` followed by
`trivy image --format cyclonedx --input app.tar --output sbom.cdx.json`.
Keep the inventory with the specific image that was scanned.

The local vulnerability match remains unverified. Downloads of the Trivy advisory database
timed out at both the primary registry and the configured mirror. The local inventory and
conversion checks completed, and the severity policy passed positive and negative
synthetic fixtures. Those results provide no vulnerability verdict. GitHub Actions
execution and deployment checks remain unverified.

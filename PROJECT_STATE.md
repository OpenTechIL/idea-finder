# Project state

- `feature/model-evaluation` extends `feature/next-stage` at `4caefeb`.
  Evaluation runs separately from production and reuses the Ollama request and response path.
- The frozen pilot and held-out fixtures contain 24 municipal records each.
  Reference labels are AI-generated. Human-validated labels can be scored as a separate group.
- The evaluator scores predictions deterministically, caches valid responses, and writes JSON
  and Markdown reports with live latency, throughput and sampled model allocation.
- Verified with 16 automated tests, Ruff, mypy and Git whitespace checks. For future prompt
  development, use the pilot split and reserve held-out for evaluation after settings are fixed.

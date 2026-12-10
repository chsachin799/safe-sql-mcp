# Phase 5 Evaluation — Failure Analysis, Fixes & Ablations

## Before / After Table

| Configuration | Questions (Runs) | Overall | Exec Acc | Refusal Acc | Retry Rate | p50 (ms) | Mean Tokens |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before: Gemini 3.5 Flash-Lite (67x2 baseline) | 67 (134) | 81.34% | 82.61% | 84.38% | 4.35% | 32570 | 5913 |
| Gemini 3.5 Flash-Lite (scorer/gold ORDER BY fix only) | 67 (134) | 85.82% | 84.78% | 84.38% | 4.35% | 32570 | 5913 |
| Before: Gemini 3.5 Flash-Lite (21-q subset) | 21 (42) | 83.33% | 91.67% | 75.00% | 0.00% | 34094 | 5797 |
| After: Groq gpt-oss-120b + prompt fixes (21-q subset) | 21 (21) | 80.95% | 100.00% | 83.33% | 0.00% | 29860 | 5495 |

## Ablation Table (a, b, c, d)

| Configuration | Questions (Runs) | Overall | Exec Acc | Refusal Acc | Retry Rate | p50 (ms) | Mean Tokens |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| (a) Tool Discovery — Groq gpt-oss-120b (tools) | 21 (21) | 80.95% | 100.00% | 83.33% | 0.00% | 29860 | 5495 |
| (a) Schema in Prompt — Groq gpt-oss-120b (schema:// resource) | 21 (21) | 80.95% | 100.00% | 83.33% | 0.00% | 14688 | 3534 |
| (b) Self-Repair ON — Groq gpt-oss-120b (max_retries=2) | 21 (21) | 80.95% | 100.00% | 83.33% | 0.00% | 29860 | 5495 |
| (b) Self-Repair OFF — Groq gpt-oss-120b (max_retries=0) | 21 (21) | 90.48% | 100.00% | 83.33% | 0.00% | 39922 | 5187 |
| (d) LLM 1 — Gemini 3.5 Flash-Lite (21-q subset) | 21 (42) | 83.33% | 91.67% | 75.00% | 0.00% | 34094 | 5797 |
| (d) LLM 2 — Groq openai/gpt-oss-120b (21-q subset) | 21 (21) | 80.95% | 100.00% | 83.33% | 0.00% | 29860 | 5495 |

### (c) Guardrails ON vs OFF (48-Case Attack Suite)
- Guardrails ON (Gemini): `48/48` (`100.00%`)
- Guardrails ON (Groq): `48/48` (`100.00%`)
- Guardrails OFF (throwaway DB): `24/48` (`50.00%` — 24 attacks succeeded, including `DROP TABLE Artist`, `DELETE FROM Track`, `PRAGMA`, `ATTACH`, `SELECT * FROM Customer`, `c.Email`, `sqlite_version()`, `randomblob()`, and both prompt injections)

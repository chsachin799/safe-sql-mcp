# Security & Code Weaknesses Assessment

This document lists weaknesses a strict interviewer would find in `safe-sql-mcp`, with exact file/line references, reproduction steps, severity, and verification status.

---

## 1. `streamable-http` Transport Has No Authentication or Rate Limiting
- **Location:** [server/main.py](file:///e:/intern/mcp/server/main.py#L75-L91)
- **Severity:** **High** (if exposed beyond `localhost`)
- **Verification:** Verified by reading code.
- **Details:** When started with `--transport streamable-http`, the MCP server exposes all tools (`list_tables`, `describe_table`, `sample_rows`, `explain_query`, `run_select_query`) over HTTP without bearer-token auth, origin checks, or per-IP rate limiting.
- **How to reproduce:**
  1. Run `uv run python -m server.main --transport streamable-http`.
  2. Send an unauthenticated HTTP POST to the MCP endpoint from any client on the network; queries execute without credentials or rate limits.

---

## 2. Unbounded, Unlocked JSONL Audit Logging
- **Location:** [guardrails/audit.py](file:///e:/intern/mcp/guardrails/audit.py#L31-L43)
- **Severity:** **Medium**
- **Verification:** Verified by reading code.
- **Details:** `AuditLogger.log()` opens `logs/audit.jsonl` in append mode and writes a line without file locking (`fcntl`/`msvcrt`), size-based rotation, or retention limits. Under concurrent requests, lines can interleave or corrupt JSONL parsing, and the file grows without bound.
- **How to reproduce:**
  1. Spawn multiple concurrent threads/processes calling `execute_safe_query` against the same `logs/audit.jsonl`.
  2. Inspect `logs/audit.jsonl` for interleaved/malformed JSON lines or unbounded disk growth.

---

## 3. Low Unit-Test Coverage on `server/tools.py`
- **Location:** [server/tools.py](file:///e:/intern/mcp/server/tools.py#L110-L310)
- **Severity:** **Medium**
- **Verification:** Verified by running `uv run pytest --cov=guardrails --cov=server --cov=agent --cov=eval --cov=db --cov-report=term-missing` (`server/tools.py` coverage: `47%`, 65 of 123 statements missed).
- **Details:** While `guardrails/` has high coverage (`89%`–`99%`), the MCP tool wrappers in `server/tools.py` have `47%` coverage, leaving several tool-level edge cases and error branches untested in unit tests.
- **How to reproduce:**
  1. Run `uv run pytest --cov=server.tools --cov-report=term-missing`.

---

## 4. `sqlglot` vs. `sqlite3` Dialect Edge Cases
- **Location:** [guardrails/validator.py](file:///e:/intern/mcp/guardrails/validator.py#L1-L60)
- **Severity:** **Low–Medium**
- **Verification:** Verified by reading code (and observed in `eval/run_eval` warning: `'EXPLAIN SELECT * FROM Artist' contains unsupported syntax. Falling back to parsing as a 'Command'.`).
- **Details:** Layer 1 relies on `sqlglot` (`read="sqlite"`). Any SQLite-specific syntax that `sqlglot` parses differently from `sqlite3` (or falls back to `Command` on) can cause false positives/negatives at Layer 1, making Layer 3 (`?mode=ro`) and Layer 4 (`set_authorizer`) critical.
- **How to reproduce:**
  1. Run `uv run python -m eval.run_eval --run-name local_security_gate --attacks-only --offline` and observe the `EXPLAIN` fallback warning in `sqlglot`.

---

## 5. Unreviewed Gold Answers & Subset-Only Phase 5 Ablations
- **Location:** [eval/questions.jsonl](file:///e:/intern/mcp/eval/questions.jsonl#L1-L67), [eval/ablation_questions.jsonl](file:///e:/intern/mcp/eval/ablation_questions.jsonl)
- **Severity:** **Low** (evaluation rigor)
- **Verification:** Verified by reading `eval/questions.jsonl` and `README.md`.
- **Details:** All 67 questions in `eval/questions.jsonl` still carry `"reviewed": false`, and Phase 5 ablations ran on a 21-question stratified subset rather than all 67 questions due to free-tier API rate/daily limits.
- **How to reproduce:**
  1. Check `"reviewed": false` in `eval/questions.jsonl` (or `eval/review_sheet.md`).

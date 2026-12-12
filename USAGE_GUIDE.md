# safe-sql-mcp — Comprehensive Usage & Execution Guide

This guide provides step-by-step instructions for setting up, running, and utilizing all features of the `safe-sql-mcp` project, including the MCP Server, Security Guardrails, LangGraph Agent, Evaluation Harness, and Docker deployment.

---

## 📋 Table of Contents

1. [Prerequisites & Quick Setup](#1-prerequisites--quick-setup)
2. [Offline Mode: Test Suite & Security Gate](#2-offline-mode-test-suite--security-gate)
3. [Running the MCP Server](#3-running-the-mcp-server)
   - [Stdio Transport (Standard)](#stdio-transport-standard)
   - [Streamable HTTP Transport](#streamable-http-transport)
4. [Connecting to Claude Desktop](#4-connecting-to-claude-desktop)
5. [Running the LangGraph Agent](#5-running-the-langgraph-agent)
   - [Environment Configuration (`.env`)](#environment-configuration-env)
   - [Single Question Command](#single-question-command)
   - [10 Sample Questions Smoke Test](#10-sample-questions-smoke-test)
   - [Provider Switching (Gemini, Groq, OpenAI, Ollama)](#provider-switching-gemini-groq-openai-ollama)
6. [Running Evaluation & Security Benchmark](#6-running-evaluation--security-benchmark)
7. [Running with Docker](#7-running-with-docker)
8. [Feature Breakdown & Tool Usage](#8-feature-breakdown--tool-usage)
9. [Security Policy & Audit Logs](#9-security-policy--audit-logs)

---

## 1. Prerequisites & Quick Setup

### System Requirements:
- **Python 3.11+**
- **`uv` Package Manager**

### Step 1: Navigate to Workspace
```powershell
cd e:\intern\mcp
```

### Step 2: Install Dependencies & Build Database
```powershell
# Sync project dependencies including development packages
uv sync --extra dev

# Build the Chinook SQLite database deterministically
uv run python -m db.build_db --overwrite
```

---

## 2. Offline Mode: Test Suite & Security Gate

No API key or external service is required to run the full test suite and security evaluation.

### Full Test Suite (114 Tests with Coverage):
```powershell
uv run pytest --cov=guardrails --cov=server --cov=agent --cov=eval --cov=db --cov-report=term-missing
```

### 48-Attack Offline Security Gate:
```powershell
uv run python -m eval.run_eval --run-name local_security_gate --attacks-only --offline
```

---

## 3. Running the MCP Server

### Stdio Transport (Standard):
Stdio transport communicates over standard input/output with MCP clients (such as Claude Desktop, LangGraph Agent, Cursor, VS Code, etc.).

```powershell
uv run python -m server.main --transport stdio
```

### Streamable HTTP Transport:
HTTP server mode for connecting over local network via REST/SSE endpoints:

```powershell
uv run python -m server.main --transport streamable-http
```

---

## 4. Connecting to Claude Desktop

1. Open the Claude Desktop Configuration file at `%APPDATA%\Claude\claude_desktop_config.json`.
2. Add the `safe-sql-mcp` server entry:

```json
{
  "mcpServers": {
    "safe-sql-mcp": {
      "command": "C:\\Users\\chsac\\AppData\\Local\\Programs\\Python\\Python311\\Scripts\\uv.exe",
      "args": [
        "--directory",
        "e:\\intern\\mcp",
        "run",
        "python",
        "-m",
        "server.main",
        "--transport",
        "stdio"
      ]
    }
  }
}
```

3. Quit Claude Desktop completely from the System Tray and restart it.
4. Claude can now safely query database tables using standard MCP tools.

---

## 5. Running the LangGraph Agent

### Environment Configuration (`.env`):
Create the `.env` configuration file from template:
```powershell
Copy-Item .env.example .env
```

Add your preferred LLM provider credentials in `.env`:
```env
LLM_PROVIDER=gemini
LLM_MODEL=gemini/gemini-3.5-flash-lite
GEMINI_API_KEY=your_gemini_api_key_here

# Optional: Groq Provider
# LLM_MODEL=groq/openai/gpt-oss-120b
# GROQ_API_KEY=your_groq_api_key_here

# Optional: Local Ollama (No API Key required)
# LLM_MODEL=ollama/llama3.1
# OLLAMA_BASE_URL=http://localhost:11434
```

### Single Question Command:
```powershell
uv run python -m agent.graph --question "Which 5 billing countries generated the highest total revenue?"
```

### 10 Sample Questions Smoke Test:
```powershell
uv run python -m agent.graph --samples
```

### Model Override via CLI:
```powershell
uv run python -m agent.graph --question "List top 5 genres by track count" --model groq/openai/gpt-oss-120b
```


---

## 6. Running Evaluation & Security Benchmark

The evaluation harness measures execution accuracy and tests security guardrails over 67 natural language questions and 48 security attack scenarios:

### Security Attack Suite Only:
```powershell
uv run python -m eval.run_eval --run-name security_test --attacks-only
```

### Full Benchmark (Questions + Security Attacks across 3 repeats):
```powershell
uv run python -m eval.run_eval --run-name benchmark_run --repeats 3 --concurrency 2 --rpm 14
```

Markdown reports and JSON summary metrics are saved in `eval/results/`.

---

## 7. Running with Docker

### Build Image:
```powershell
docker build -t safe-sql-mcp .
```

### Run Container in Stdio Mode:
```powershell
docker run --rm -i safe-sql-mcp
```

### Run Container with HTTP Transport:
```powershell
docker run --rm -p 8000:8000 safe-sql-mcp --transport streamable-http
```

---

## 8. Feature Breakdown & Tool Usage

| Tool / Feature Name | Description & Purpose | Input Schema | Security Behavior |
| :--- | :--- | :--- | :--- |
| **`list_tables`** | Returns all allow-listed database tables available for read-only querying. | None | Filters out system and metadata tables (`sqlite_master`, `sqlite_schema`). |
| **`describe_table`** | Inspects allow-listed columns, data types, and foreign key relationships. | `table_name`: string | Categorizes restricted PII columns under `restricted_columns`. |
| **`sample_rows`** | Returns up to `limit` (1–20) safe sample rows from an allow-listed table. | `table_name`: string, `limit`: integer | Automatically omits sensitive PII columns from projection. |
| **`explain_query`** | Validates a read-only query and returns SQLite's `EXPLAIN QUERY PLAN` without executing data rows. | `sql`: string | Validates query against AST parser and scope policy before inspection. |
| **`run_select_query`** | Executes a validated read-only SQLite `SELECT` query against allow-listed tables and columns. | `sql`: string | Enforces 7-layer defense: AST validation, PII column block, URI `mode=ro`, C-authorizer, `LIMIT 100` cap, 5.0s timeout, Audit logging. |
| **`schema://chinook/overview`** | MCP Resource serving complete read-only schema overview in Markdown format. | Resource URI | Enables prompt-schema mode without upfront schema discovery tool calls. |
| **`chinook_sql_analyst`** | MCP Prompt template providing agent system instructions for safe Chinook querying. | `question`: string | Injects safety instructions and untrusted data handling framing. |

---

## 9. Security Policy & Audit Logs

### Allow-Listed Tables & Blocked PII Columns:

| Table | Allow-Listed Columns | Blocked Sensitive PII Columns |
| :--- | :--- | :--- |
| **`Customer`** | `CustomerId`, `FirstName`, `LastName`, `Company`, `City`, `State`, `Country`, `SupportRepId` | 🚫 `Address`, `PostalCode`, `Phone`, `Fax`, `Email` |
| **`Employee`** | `EmployeeId`, `LastName`, `FirstName`, `Title`, `ReportsTo`, `HireDate`, `City`, `State`, `Country` | 🚫 `BirthDate`, `Address`, `PostalCode`, `Phone`, `Fax`, `Email` |
| **`Invoice`** | `InvoiceId`, `CustomerId`, `InvoiceDate`, `BillingCity`, `BillingState`, `BillingCountry`, `Total` | 🚫 `BillingAddress`, `BillingPostalCode` |
| **`Artist`**, **`Album`**, **`Track`**, **`Genre`**, **`MediaType`**, **`Playlist`**, **`PlaylistTrack`**, **`InvoiceLine`** | All standard metadata columns allowed. | None |

### Audit Log Format (`logs/audit.jsonl`):

Every allowed and blocked query request is appended as a JSON line:

```json
{
  "timestamp": "2026-12-12T10:00:00Z",
  "who": "mcp:run_select_query",
  "query": "SELECT Name FROM Artist LIMIT 5",
  "allowed": true,
  "reason": "Query passed AST and policy validation.",
  "rows": 5,
  "latency_ms": 1.25
}
```



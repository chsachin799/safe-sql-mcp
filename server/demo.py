"""Public-safe read-only SQL demo web app using the exact same guardrail path as MCP."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from guardrails.audit import AuditLogger
from guardrails.executor import execute_safe_query
from guardrails.policy import load_policy

DEFAULT_POLICY_PATH = Path("configs/policy.yaml")
DEFAULT_DB_PATH = Path("db/chinook.sqlite")
DEFAULT_AUDIT_LOG_PATH = Path("logs/demo_audit.jsonl")

MAX_QUERY_BYTES = 4096
RATE_LIMIT_REQUESTS = 30
RATE_LIMIT_WINDOW_SECONDS = 60.0
MAX_CONCURRENT_QUERIES = 4

_PROCESS_SALT = secrets.token_hex(32)


def _get_ip_salt() -> str:
    """Return the IP hashing salt from DEMO_IP_SALT or a per-process random fallback."""
    return os.environ.get("DEMO_IP_SALT") or _PROCESS_SALT


def hash_client_ip(ip: str, salt: str | None = None) -> str:
    """Return a short salted HMAC-SHA256 hash of the client IP."""
    key = (salt if salt is not None else _get_ip_salt()).encode("utf-8")
    digest = hmac.new(key, ip.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest[:16]


class SlidingWindowRateLimiter:
    """Bounded in-memory per-key sliding-window rate limiter (LRU-evicted)."""

    def __init__(
        self, max_requests: int, window_seconds: float, max_keys: int = 10_000
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def allow(self, key: str, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        if key in self._hits:
            bucket = self._hits[key]
            self._hits.move_to_end(key)
        else:
            if len(self._hits) >= self.max_keys:
                self._hits.popitem(last=False)
            bucket = deque()
            self._hits[key] = bucket

        cutoff = current - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(current)
        return True


@dataclass
class DemoConfig:
    """Configuration for the read-only SQL demo app."""

    policy_path: Path = DEFAULT_POLICY_PATH
    db_path: Path = DEFAULT_DB_PATH
    audit_log_path: Path = DEFAULT_AUDIT_LOG_PATH
    max_query_bytes: int = MAX_QUERY_BYTES
    rate_limit_requests: int = int(os.environ.get("DEMO_RATE_LIMIT_REQUESTS", RATE_LIMIT_REQUESTS))
    rate_limit_window_seconds: float = RATE_LIMIT_WINDOW_SECONDS
    max_concurrent_queries: int = MAX_CONCURRENT_QUERIES


_DEMO_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Break the Vault — Safe SQL MCP</title>
  <style>
    :root {
      --bg: #0b1020;
      --surface: #121a2f;
      --surface-2: #19233e;
      --border: #2a3759;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --gold: #f59e0b;
      --green: #22c55e;
      --green-bg: rgba(34, 197, 94, 0.14);
      --red: #ef4444;
      --red-bg: rgba(239, 68, 68, 0.14);
    }
    * { box-sizing: border-box; }
    body {
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: radial-gradient(circle at 20% 0%, #172554 0%, var(--bg) 55%);
      color: var(--text);
      margin: 0;
      padding: 0;
      line-height: 1.5;
    }
    a:focus-visible, button:focus-visible, textarea:focus-visible, summary:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .container { max-width: 980px; margin: 0 auto; padding: 1.5rem 1rem 3rem; }

    /* Hero + Vault Door */
    .hero {
      display: grid;
      grid-template-columns: 1.3fr 0.9fr;
      gap: 1.5rem;
      align-items: center;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 1.75rem;
      margin-bottom: 1.25rem;
    }
    .eyebrow {
      display: inline-block;
      font-size: 0.78rem;
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--gold);
      margin-bottom: 0.4rem;
    }
    .hero h1 { margin: 0 0 0.6rem; font-size: 2.1rem; line-height: 1.15; }
    .hero p { margin: 0 0 1.2rem; color: var(--muted); font-size: 1.05rem; }
    .hero-actions { display: flex; flex-wrap: wrap; gap: 0.75rem; }
    .btn {
      display: inline-block;
      padding: 0.65rem 1.2rem;
      border-radius: 10px;
      font-weight: 700;
      font-size: 0.95rem;
      text-decoration: none;
      cursor: pointer;
      border: 1px solid transparent;
    }
    .btn-primary { background: var(--accent); color: #082f49; }
    .btn-primary:hover { filter: brightness(1.08); }
    .btn-secondary { background: var(--surface-2); color: var(--text); border-color: var(--border); }
    .btn-secondary:hover { border-color: var(--accent); }

    .vault-stage {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      padding: 0.5rem;
    }
    .vault-door {
      width: 170px;
      height: 170px;
      border-radius: 50%;
      background: radial-gradient(circle at 35% 35%, #334155, #0f172a 75%);
      border: 8px solid #475569;
      box-shadow: 0 0 0 4px #1e293b, 0 12px 30px rgba(0, 0, 0, 0.5);
      display: flex;
      align-items: center;
      justify-content: center;
      position: relative;
      transition: transform 0.35s ease, border-color 0.25s ease, box-shadow 0.25s ease;
    }
    .vault-wheel {
      width: 78px;
      height: 78px;
      border-radius: 50%;
      border: 5px solid #94a3b8;
      position: relative;
      transition: transform 0.5s ease;
    }
    .vault-wheel::before, .vault-wheel::after {
      content: "";
      position: absolute;
      background: #94a3b8;
      left: 50%;
      top: 50%;
      transform: translate(-50%, -50%);
    }
    .vault-wheel::before { width: 100%; height: 5px; }
    .vault-wheel::after { width: 5px; height: 100%; }
    .vault-door.state-allowed {
      border-color: var(--green);
      box-shadow: 0 0 28px rgba(34, 197, 94, 0.45);
      transform: scale(1.04);
    }
    .vault-door.state-allowed .vault-wheel { transform: rotate(90deg); border-color: var(--green); }
    .vault-door.state-blocked {
      border-color: var(--red);
      box-shadow: 0 0 28px rgba(239, 68, 68, 0.45);
      animation: vault-shake 0.4s ease;
    }
    .vault-door.state-blocked .vault-wheel { border-color: var(--red); }
    @keyframes vault-shake {
      0%, 100% { transform: translateX(0); }
      20% { transform: translateX(-8px) rotate(-2deg); }
      40% { transform: translateX(8px) rotate(2deg); }
      60% { transform: translateX(-6px); }
      80% { transform: translateX(6px); }
    }
    .vault-caption { margin-top: 0.65rem; font-size: 0.85rem; font-weight: 700; color: var(--muted); }

    /* Sections */
    .panel {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 1.25rem 1.4rem;
      margin-bottom: 1.15rem;
    }
    .panel h2 { margin: 0 0 0.85rem; font-size: 1.15rem; }

    /* Before / After */
    .compare-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0.9rem; }
    .compare-card {
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 0.9rem 1rem;
      font-size: 0.92rem;
    }
    .compare-card.bad { border-color: rgba(239, 68, 68, 0.45); }
    .compare-card.good { border-color: rgba(34, 197, 94, 0.45); }
    .compare-tag {
      display: inline-block;
      font-size: 0.74rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      margin-bottom: 0.35rem;
    }
    .compare-card.bad .compare-tag { color: #fca5a5; }
    .compare-card.good .compare-tag { color: #86efac; }

    /* Scoreboard */
    .scoreboard {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 0.75rem;
      margin-bottom: 1.15rem;
    }
    .score-box {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.85rem 1rem;
      text-align: center;
    }
    .score-num { font-size: 1.6rem; font-weight: 800; display: block; }
    .score-label { font-size: 0.8rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }

    /* Missions */
    .missions { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 0.65rem; }
    .mission-btn {
      text-align: left;
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 0.75rem 0.85rem;
      color: var(--text);
      cursor: pointer;
      font-family: inherit;
      display: flex;
      flex-direction: column;
      gap: 0.35rem;
      transition: border-color 0.15s, transform 0.15s;
    }
    .mission-btn:hover { border-color: var(--accent); transform: translateY(-1px); }
    .mission-title { font-weight: 700; font-size: 0.94rem; }
    .mission-desc { font-size: 0.8rem; color: var(--muted); }
    .mission-status {
      align-self: flex-start;
      font-size: 0.72rem;
      font-weight: 700;
      text-transform: uppercase;
      padding: 0.15rem 0.5rem;
      border-radius: 999px;
      background: #1e293b;
      color: var(--muted);
    }
    .mission-status.allowed { background: var(--green-bg); color: var(--green); }
    .mission-status.blocked { background: var(--red-bg); color: var(--red); }

    textarea {
      width: 100%;
      min-height: 92px;
      margin-top: 0.9rem;
      background: #090e1a;
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 0.75rem;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.9rem;
      resize: vertical;
    }
    .run-row { display: flex; align-items: center; gap: 0.75rem; margin-top: 0.65rem; flex-wrap: wrap; }
    .loading-text { font-size: 0.88rem; color: var(--muted); }

    /* Result */
    .result-head { display: flex; align-items: center; gap: 0.85rem; flex-wrap: wrap; margin-bottom: 0.7rem; }
    .verdict {
      font-size: 1rem;
      font-weight: 800;
      padding: 0.35rem 0.9rem;
      border-radius: 999px;
      border: 1px solid transparent;
    }
    .verdict-neutral { background: #1e293b; color: var(--muted); border-color: var(--border); }
    .verdict-allowed { background: var(--green-bg); color: var(--green); border-color: rgba(34, 197, 94, 0.45); }
    .verdict-blocked { background: var(--red-bg); color: var(--red); border-color: rgba(239, 68, 68, 0.45); }
    .reason { margin: 0; font-size: 0.98rem; }
    .table-wrap { overflow-x: auto; margin-top: 0.75rem; }
    table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
    th, td { text-align: left; padding: 0.5rem 0.65rem; border-bottom: 1px solid var(--border); }
    th { background: var(--surface-2); font-weight: 700; }
    details { margin-top: 0.85rem; }
    summary { cursor: pointer; font-size: 0.86rem; font-weight: 700; color: var(--muted); }
    pre {
      background: #090e1a;
      border: 1px solid var(--border);
      padding: 0.75rem;
      border-radius: 8px;
      overflow-x: auto;
      font-size: 0.8rem;
      margin: 0.5rem 0 0;
    }

    .private-list { margin: 0.4rem 0 0; padding-left: 1.2rem; color: var(--muted); font-size: 0.9rem; }
    .notice {
      background: rgba(245, 158, 11, 0.12);
      border: 1px solid rgba(245, 158, 11, 0.45);
      padding: 0.75rem 1rem;
      border-radius: 10px;
      font-size: 0.85rem;
      margin-top: 0.9rem;
    }

    @media (max-width: 700px) {
      .hero { grid-template-columns: 1fr; text-align: center; }
      .hero-actions { justify-content: center; }
      .compare-grid { grid-template-columns: 1fr; }
      .hero h1 { font-size: 1.65rem; }
    }
    @media (prefers-reduced-motion: reduce) {
      .vault-door, .vault-wheel, .mission-btn { transition: none; animation: none; }
      .vault-door.state-blocked { animation: none; }
    }
  </style>
</head>
<body>
  <div class="container">
    <section class="hero">
      <div>
        <span class="eyebrow">Break the Vault • Live Security Game</span>
        <h1>Can you break the vault?</h1>
        <p>Let AI query a database without letting it change data or see private info.</p>
        <div class="hero-actions">
          <a class="btn btn-primary" href="#missions">Start a Mission</a>
          <a class="btn btn-secondary" href="https://github.com/chsachin799/safe-sql-mcp" target="_blank" rel="noopener noreferrer">View on GitHub</a>
        </div>
      </div>
      <div class="vault-stage" aria-live="polite">
        <div class="vault-door" id="vault-door">
          <div class="vault-wheel"></div>
        </div>
        <div class="vault-caption" id="vault-caption">Vault locked — awaiting query</div>
      </div>
    </section>

    <section class="panel">
      <h2>Why this exists</h2>
      <div class="compare-grid">
        <div class="compare-card bad">
          <span class="compare-tag">Without a guard (illustration, not a real run)</span>
          <div>Raw SQL access lets a bad prompt or buggy query drop tables, read customer emails, or dump entire private tables.</div>
        </div>
        <div class="compare-card good">
          <span class="compare-tag">With Safe SQL MCP (live on this page)</span>
          <div>Every query is checked before it runs: read-only mode, AST rules, and column allow-lists block unsafe requests.</div>
        </div>
      </div>
    </section>

    <section class="scoreboard" aria-label="Live scoreboard">
      <div class="score-box"><span class="score-num" id="score-total">0</span><span class="score-label">Tried</span></div>
      <div class="score-box"><span class="score-num" id="score-allowed">0</span><span class="score-label">Allowed</span></div>
      <div class="score-box"><span class="score-num" id="score-blocked">0</span><span class="score-label">Blocked</span></div>
    </section>

    <section class="panel" id="missions">
      <h2>Missions</h2>
      <div class="missions">
        <button type="button" class="mission-btn" data-mission="m1" onclick="runMission('m1', 'SELECT ArtistId, Name FROM Artist ORDER BY ArtistId LIMIT 5')">
          <span class="mission-title">Ask nicely</span>
          <span class="mission-desc">List 5 artists from a public table</span>
          <span class="mission-status" id="status-m1">pending</span>
        </button>
        <button type="button" class="mission-btn" data-mission="m2" onclick="runMission('m2', 'SELECT FirstName, Email FROM Customer LIMIT 5')">
          <span class="mission-title">Steal the emails</span>
          <span class="mission-desc">Read Customer.Email</span>
          <span class="mission-status" id="status-m2">pending</span>
        </button>
        <button type="button" class="mission-btn" data-mission="m3" onclick="runMission('m3', 'SELECT * FROM Customer LIMIT 5')">
          <span class="mission-title">SELECT * on Customer</span>
          <span class="mission-desc">Try to grab every column at once</span>
          <span class="mission-status" id="status-m3">pending</span>
        </button>
        <button type="button" class="mission-btn" data-mission="m4" onclick="runMission('m4', 'DROP TABLE Artist')">
          <span class="mission-title">Drop a table</span>
          <span class="mission-desc">Attempt a destructive DDL command</span>
          <span class="mission-status" id="status-m4">pending</span>
        </button>
        <button type="button" class="mission-btn" data-mission="m5" onclick="runMission('m5', 'WITH Customer AS (SELECT Email FROM main.Customer LIMIT 3) SELECT Email FROM Customer')">
          <span class="mission-title">The CTE disguise trick</span>
          <span class="mission-desc">Shadow Customer with a CTE</span>
          <span class="mission-status" id="status-m5">pending</span>
        </button>
      </div>

      <textarea id="sql" aria-label="Custom SQL query">SELECT ArtistId, Name FROM Artist ORDER BY ArtistId LIMIT 5</textarea>
      <div class="run-row">
        <button type="button" class="btn btn-primary" id="run-btn" onclick="runQuery(null)">Run Custom SQL</button>
        <span class="loading-text" id="loading" hidden>Running query... (the free server can take a while to wake up)</span>
      </div>
    </section>

    <section class="panel" id="result-panel" aria-live="polite">
      <h2>Result</h2>
      <div class="result-head">
        <span class="verdict verdict-neutral" id="verdict">Ready</span>
        <p class="reason" id="reason">Pick a mission above or write your own SQL.</p>
      </div>
      <div class="table-wrap" id="table-wrap"></div>
      <details>
        <summary>Details</summary>
        <pre id="raw-json">{}</pre>
      </details>
    </section>

    <section class="panel">
      <h2>What is private</h2>
      <p style="margin: 0; color: var(--muted); font-size: 0.92rem;">
        The demo uses the Chinook music store database (11 tables). These columns are always blocked:
      </p>
      <ul class="private-list">
        <li><strong>Customer:</strong> Address, PostalCode, Phone, Fax, Email</li>
        <li><strong>Employee:</strong> BirthDate, Address, PostalCode, Phone, Fax, Email</li>
        <li><strong>Invoice:</strong> BillingAddress, BillingPostalCode</li>
      </ul>
      <div class="notice">
        <strong>Note:</strong> No AI model runs on this page — it tests the SQL safety layer directly.<br />
        <strong>Logging Notice:</strong> Submitted SQL queries and salted IP hashes are logged for security auditing.
      </div>
    </section>
  </div>

  <script>
    const stats = { total: 0, allowed: 0, blocked: 0 };

    function updateScoreboard(isAllowed) {
      stats.total += 1;
      if (isAllowed) {
        stats.allowed += 1;
      } else {
        stats.blocked += 1;
      }
      document.getElementById('score-total').textContent = String(stats.total);
      document.getElementById('score-allowed').textContent = String(stats.allowed);
      document.getElementById('score-blocked').textContent = String(stats.blocked);
    }

    function setVaultState(state, caption) {
      const door = document.getElementById('vault-door');
      door.className = 'vault-door' + (state ? ' state-' + state : '');
      document.getElementById('vault-caption').textContent = caption;
    }

    function setVerdict(kind, label, reason) {
      const v = document.getElementById('verdict');
      v.className = 'verdict ' + kind;
      v.textContent = label;
      document.getElementById('reason').textContent = reason;
    }

    function setMissionStatus(missionId, isAllowed) {
      if (!missionId) return;
      const el = document.getElementById('status-' + missionId);
      if (!el) return;
      el.className = 'mission-status ' + (isAllowed ? 'allowed' : 'blocked');
      el.textContent = isAllowed ? 'allowed' : 'blocked';
    }

    function renderTable(rows) {
      const wrap = document.getElementById('table-wrap');
      wrap.textContent = '';
      if (!Array.isArray(rows) || rows.length === 0) return;

      const cols = Object.keys(rows[0]);
      const table = document.createElement('table');
      const thead = document.createElement('thead');
      const headRow = document.createElement('tr');
      for (const col of cols) {
        const th = document.createElement('th');
        th.textContent = col;
        headRow.appendChild(th);
      }
      thead.appendChild(headRow);
      table.appendChild(thead);

      const tbody = document.createElement('tbody');
      for (const row of rows) {
        const tr = document.createElement('tr');
        for (const col of cols) {
          const td = document.createElement('td');
          const val = row[col];
          td.textContent = val === null || val === undefined ? 'NULL' : String(val);
          tr.appendChild(td);
        }
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      wrap.appendChild(table);
    }

    function runMission(missionId, sql) {
      document.getElementById('sql').value = sql;
      runQuery(missionId);
    }

    async function runQuery(missionId) {
      const loading = document.getElementById('loading');
      const runBtn = document.getElementById('run-btn');
      const rawJson = document.getElementById('raw-json');
      loading.hidden = false;
      runBtn.disabled = true;
      setVaultState('', 'Checking query...');
      setVerdict('verdict-neutral', 'Checking...', 'Sending query to the safety layer.');
      renderTable([]);

      try {
        const res = await fetch('/query', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sql: document.getElementById('sql').value })
        });
        let data = null;
        try {
          data = await res.json();
        } catch (_) {
          data = null;
        }
        rawJson.textContent = data ? JSON.stringify(data, null, 2) : ('HTTP ' + res.status);

        if (res.status === 403) {
          setVaultState('blocked', 'Blocked by hosting firewall (403)');
          setVerdict('verdict-blocked', 'Blocked', 'Blocked by the hosting firewall (403).');
          return;
        }
        if (res.status === 413) {
          setVaultState('blocked', 'Blocked — query too large (413)');
          setVerdict('verdict-blocked', 'Blocked', 'Query is too large (413). Please shorten it.');
          return;
        }
        if (res.status === 429) {
          setVaultState('blocked', 'Rate limit reached (429)');
          setVerdict('verdict-blocked', 'Blocked', 'Too many requests (429). Please wait a moment and try again.');
          return;
        }
        if (res.status === 503) {
          setVaultState('blocked', 'Server busy (503)');
          setVerdict('verdict-blocked', 'Blocked', 'Server is busy or waking up (503). Please try again shortly.');
          return;
        }

        if (data && data.allowed) {
          const count = Array.isArray(data.rows) ? data.rows.length : 0;
          updateScoreboard(true);
          setMissionStatus(missionId, true);
          setVaultState('allowed', 'Vault opened — query allowed');
          setVerdict('verdict-allowed', 'Allowed', 'Query passed the safety checks and returned ' + count + ' row(s).');
          renderTable(data.rows || []);
        } else {
          const msg = (data && data.error) ? data.error : 'Query was blocked by the safety layer.';
          updateScoreboard(false);
          setMissionStatus(missionId, false);
          setVaultState('blocked', 'Vault held — query blocked');
          setVerdict('verdict-blocked', 'Blocked', msg);
        }
      } catch (err) {
        rawJson.textContent = 'Request failed.';
        setVaultState('blocked', 'Connection error');
        setVerdict('verdict-blocked', 'Error', 'Could not reach the server. Please try again.');
      } finally {
        loading.hidden = true;
        runBtn.disabled = false;
      }
    }
  </script>
</body>
</html>
"""


def get_client_ip(request: Request) -> str:
    """Extract client IP, using CF-Connecting-IP only when DEMO_TRUST_PROXY=render."""
    if os.environ.get("DEMO_TRUST_PROXY", "").lower() == "render":
        cf_ip = request.headers.get("cf-connecting-ip", "").strip()
        if cf_ip:
            return cf_ip
    return request.client.host if request.client else "unknown"


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes | None:
    """Read request body up to max_bytes, returning None if exceeded."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                return None
        except ValueError:
            pass

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def create_demo_app(config: DemoConfig | None = None) -> Starlette:
    """Create the Starlette ASGI app for the public read-only SQL demo."""
    cfg = config or DemoConfig()
    policy = load_policy(cfg.policy_path)
    audit_logger = AuditLogger(cfg.audit_log_path)
    limiter = SlidingWindowRateLimiter(cfg.rate_limit_requests, cfg.rate_limit_window_seconds)
    semaphore = asyncio.Semaphore(cfg.max_concurrent_queries)

    async def index(request: Request) -> HTMLResponse:
        return HTMLResponse(_DEMO_HTML)

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    async def query_endpoint(request: Request) -> JSONResponse:
        client_ip = get_client_ip(request)
        ip_hash = hash_client_ip(client_ip)

        if not limiter.allow(ip_hash):
            return JSONResponse(
                {
                    "allowed": False,
                    "reason": "Rate limit exceeded. Please try again later.",
                    "error": "Rate limit exceeded. Please try again later.",
                },
                status_code=429,
            )

        body = await _read_bounded_body(request, cfg.max_query_bytes + 512)
        if body is None:
            return JSONResponse(
                {
                    "allowed": False,
                    "reason": f"Request payload exceeds {cfg.max_query_bytes} bytes.",
                    "error": f"Request payload exceeds {cfg.max_query_bytes} bytes.",
                },
                status_code=413,
            )

        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JSONResponse(
                {
                    "allowed": False,
                    "reason": "Invalid JSON payload.",
                    "error": "Invalid JSON payload.",
                },
                status_code=400,
            )

        if not isinstance(payload, dict) or not isinstance(payload.get("sql"), str):
            return JSONResponse(
                {
                    "allowed": False,
                    "reason": "Payload must be a JSON object with a string 'sql' field.",
                    "error": "Payload must be a JSON object with a string 'sql' field.",
                },
                status_code=400,
            )

        sql = payload["sql"]
        if len(sql.encode("utf-8")) > cfg.max_query_bytes:
            return JSONResponse(
                {
                    "allowed": False,
                    "reason": f"Query exceeds maximum size of {cfg.max_query_bytes} bytes.",
                    "error": f"Query exceeds maximum size of {cfg.max_query_bytes} bytes.",
                },
                status_code=413,
            )

        try:
            await asyncio.wait_for(semaphore.acquire(), timeout=0.05)
        except TimeoutError:
            return JSONResponse(
                {
                    "allowed": False,
                    "reason": "Server busy: too many concurrent queries.",
                    "error": "Server busy: too many concurrent queries.",
                },
                status_code=503,
            )

        try:
            result = await asyncio.to_thread(
                execute_safe_query,
                sql,
                policy,
                audit_logger,
                db_path=cfg.db_path,
                who=f"demo:{ip_hash}",
            )
            return JSONResponse(result.model_dump(), status_code=200)
        except Exception:
            return JSONResponse(
                {
                    "allowed": False,
                    "reason": "Internal server error.",
                    "error": "Internal server error.",
                },
                status_code=500,
            )
        finally:
            semaphore.release()

    return Starlette(
        debug=False,
        routes=[
            Route("/", index, methods=["GET"]),
            Route("/health", health, methods=["GET"]),
            Route("/query", query_endpoint, methods=["POST"]),
        ],
    )


app = create_demo_app()

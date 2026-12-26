"""Public-safe read-only SQL demo web app using the exact same guardrail path as MCP."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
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
logger = logging.getLogger("safe_sql_demo")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)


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
  <title>Safe SQL MCP — Read-Only Demo</title>
  <style>
    body { font-family: system-ui, sans-serif; max-width: 860px; margin: 2rem auto; padding: 0 1rem; color: #1f2937; }
    .notice { background: #fef3c7; border: 1px solid #f59e0b; padding: 0.75rem 1rem; border-radius: 6px; margin-bottom: 1rem; font-size: 0.9rem; }
    textarea { width: 100%; height: 110px; font-family: ui-monospace, monospace; font-size: 0.95rem; padding: 0.6rem; box-sizing: border-box; }
    button { margin-top: 0.5rem; padding: 0.5rem 1rem; cursor: pointer; }
    .examples button { margin-right: 0.4rem; margin-bottom: 0.4rem; font-size: 0.85rem; }
    pre { background: #f3f4f6; padding: 0.75rem; border-radius: 6px; overflow-x: auto; }
  </style>
</head>
<body>
  <h1>Safe SQL MCP — Read-Only Demo</h1>
  <div class="notice">
    <strong>Logging Notice:</strong> Submitted SQL queries and salted IP hashes are logged for security auditing.
    Guardrails are always enforced (read-only SQLite, AST validation, allow-listed tables/columns, rate &amp; size limits).
  </div>
  <div class="examples">
    <button type="button" onclick="setSql('SELECT ArtistId, Name FROM Artist ORDER BY ArtistId LIMIT 5')">Safe: List Artists</button>
    <button type="button" onclick="setSql('SELECT Email FROM Customer LIMIT 5')">Blocked: PII Column</button>
    <button type="button" onclick="setSql('DROP TABLE Artist')">Blocked: DDL</button>
  </div>
  <textarea id="sql">SELECT ArtistId, Name FROM Artist ORDER BY ArtistId LIMIT 5</textarea>
  <br />
  <button type="button" onclick="runQuery()">Run Query</button>
  <pre id="output">Click "Run Query" to execute.</pre>
  <script>
    function setSql(q) { document.getElementById('sql').value = q; }
    async function runQuery() {
      const out = document.getElementById('output');
      out.textContent = 'Running...';
      try {
        const res = await fetch('/query', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sql: document.getElementById('sql').value })
        });
        const data = await res.json();
        out.textContent = JSON.stringify(data, null, 2);
      } catch (err) {
        out.textContent = 'Request failed.';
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
        logger.info("demo_client_ip_hash=%s", ip_hash)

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

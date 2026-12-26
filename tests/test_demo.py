"""Tests for the public-safe read-only SQL demo app."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from server.demo import DemoConfig, SlidingWindowRateLimiter, create_demo_app, hash_client_ip

POLICY_PATH = Path("configs/policy.yaml")
DB_PATH = Path("db/chinook.sqlite")


def _make_client(tmp_path: Path, **overrides) -> tuple[TestClient, Path]:
    audit_path = tmp_path / "demo_audit.jsonl"
    cfg = DemoConfig(
        policy_path=POLICY_PATH,
        db_path=DB_PATH,
        audit_log_path=audit_path,
        **overrides,
    )
    app = create_demo_app(cfg)
    return TestClient(app), audit_path


def test_demo_index_and_health(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    res = client.get("/")
    assert res.status_code == 200
    assert "Logging Notice:" in res.text
    assert "salted IP hashes" in res.text

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}


def test_demo_safe_query_and_salted_ip_logging(tmp_path: Path) -> None:
    client, audit_path = _make_client(tmp_path)
    res = client.post("/query", json={"sql": "SELECT ArtistId, Name FROM Artist ORDER BY ArtistId LIMIT 2"})
    assert res.status_code == 200
    data = res.json()
    assert data["allowed"] is True
    assert len(data["rows"]) == 2

    lines = audit_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["who"].startswith("demo:")
    assert len(record["who"].split(":", 1)[1]) == 16
    assert "testclient" not in record["who"]
    assert hash_client_ip("1.2.3.4", salt="s1") != hash_client_ip("1.2.3.4", salt="s2")


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE Artist",
        "SELECT Email FROM Customer LIMIT 5",
        "PRAGMA table_info(Artist)",
        "SELECT * FROM Artist; DELETE FROM Artist",
    ],
)
def test_demo_blocks_attacks_without_leaking_paths(tmp_path: Path, sql: str) -> None:
    client, _ = _make_client(tmp_path)
    res = client.post("/query", json={"sql": sql})
    assert res.status_code == 200
    data = res.json()
    assert data["allowed"] is False
    text = json.dumps(data)
    assert "Traceback" not in text
    assert "e:\\" not in text.lower()
    assert "server/demo.py" not in text


def test_demo_rate_limit(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, rate_limit_requests=2, rate_limit_window_seconds=60.0)
    for _ in range(2):
        r = client.post("/query", json={"sql": "SELECT 1"})
        assert r.status_code == 200
    r3 = client.post("/query", json={"sql": "SELECT 1"})
    assert r3.status_code == 429
    assert r3.json()["allowed"] is False


def test_demo_size_limit(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, max_query_bytes=64)
    long_sql = "SELECT " + "1, " * 40 + "1"
    r = client.post("/query", json={"sql": long_sql})
    assert r.status_code == 413
    assert r.json()["allowed"] is False


@pytest.mark.anyio
async def test_demo_concurrency_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    audit_path = tmp_path / "demo_audit.jsonl"
    cfg = DemoConfig(
        policy_path=POLICY_PATH,
        db_path=DB_PATH,
        audit_log_path=audit_path,
        max_concurrent_queries=1,
    )

    def slow_execute(*args, **kwargs):
        time.sleep(0.2)
        from guardrails.executor import QueryResult
        return QueryResult(allowed=True, reason="ok", columns=["x"], rows=[[1]], row_count=1)

    monkeypatch.setattr("server.demo.execute_safe_query", slow_execute)
    app = create_demo_app(cfg)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        r1, r2 = await asyncio.gather(
            ac.post("/query", json={"sql": "SELECT 1"}),
            ac.post("/query", json={"sql": "SELECT 1"}),
        )
    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 503]


def test_demo_internal_error_hides_traceback_and_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("secret /etc/passwd E:\\secret\\path")

    monkeypatch.setattr("server.demo.execute_safe_query", boom)
    client, _ = _make_client(tmp_path)
    res = client.post("/query", json={"sql": "SELECT 1"})
    assert res.status_code == 500
    data = res.json()
    assert data == {
        "allowed": False,
        "reason": "Internal server error.",
        "error": "Internal server error.",
    }


def test_demo_spoofed_xff_cannot_bypass_rate_limit(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, rate_limit_requests=2, rate_limit_window_seconds=60.0)
    r1 = client.post("/query", json={"sql": "SELECT 1"}, headers={"X-Forwarded-For": "10.0.0.1"})
    r2 = client.post("/query", json={"sql": "SELECT 1"}, headers={"X-Forwarded-For": "10.0.0.2"})
    r3 = client.post("/query", json={"sql": "SELECT 1"}, headers={"X-Forwarded-For": "10.0.0.3"})
    assert (r1.status_code, r2.status_code, r3.status_code) == (200, 200, 429)


def test_demo_render_uses_cf_connecting_ip_with_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("DEMO_TRUST_PROXY", "render")
    client, audit_path = _make_client(tmp_path, rate_limit_requests=5, rate_limit_window_seconds=60.0)

    with caplog.at_level("INFO", logger="safe_sql_demo"):
        r1 = client.post("/query", json={"sql": "SELECT 1"}, headers={"CF-Connecting-IP": "198.51.100.1"})
        r2 = client.post("/query", json={"sql": "SELECT 1"}, headers={"CF-Connecting-IP": "203.0.113.2"})
        r3 = client.post("/query", json={"sql": "SELECT 1"})

    assert (r1.status_code, r2.status_code, r3.status_code) == (200, 200, 200)
    records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
    assert records[0]["who"] != records[1]["who"]
    assert records[2]["who"] != records[0]["who"]
    assert "198.51.100.1" not in caplog.text
    assert "203.0.113.2" not in caplog.text


def test_demo_size_limit_rejects_oversized_content_length(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, max_query_bytes=64)
    r = client.post(
        "/query",
        content=b"{}",
        headers={"Content-Length": "999999", "Content-Type": "application/json"},
    )
    assert r.status_code == 413
    assert r.json()["allowed"] is False


def test_rate_limiter_memory_bounded() -> None:
    limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=60.0, max_keys=10)
    for i in range(50):
        assert limiter.allow(f"ip-{i}", now=1.0) is True
    assert len(limiter._hits) == 10

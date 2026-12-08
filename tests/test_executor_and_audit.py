"""End-to-end tests for read-only executor, authorizer, timeout, error sanitization, and audit log."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from guardrails.audit import AuditLogger
from guardrails.executor import _build_readonly_authorizer, execute_safe_query, open_readonly_connection
from guardrails.policy import GuardrailPolicy, LimitsConfig, load_policy


def test_execute_safe_query_returns_rows_and_writes_audit(tmp_path: Path) -> None:
    policy = load_policy(Path("configs/policy.yaml"))
    audit_path = tmp_path / "audit.jsonl"
    logger = AuditLogger(audit_path)

    res = execute_safe_query(
        "SELECT ArtistId, Name FROM Artist ORDER BY ArtistId LIMIT 3",
        policy,
        logger,
        who="pytest-user",
    )

    assert res.allowed is True
    assert res.error is None
    assert res.columns == ["ArtistId", "Name"]
    assert res.row_count == 3
    assert len(res.rows) == 3

    lines = audit_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["who"] == "pytest-user"
    assert entry["allowed"] is True
    assert entry["rows"] == 3
    assert entry["latency_ms"] >= 0.0


def test_blocked_query_is_audited_and_sanitized(tmp_path: Path) -> None:
    policy = load_policy(Path("configs/policy.yaml"))
    audit_path = tmp_path / "audit.jsonl"
    logger = AuditLogger(audit_path)

    res = execute_safe_query(
        "SELECT Email FROM Customer",
        policy,
        logger,
        who="attacker",
    )

    assert res.allowed is False
    assert res.row_count == 0
    assert res.error is not None
    assert "Traceback" not in res.error
    assert "chinook.sqlite" not in res.error

    lines = audit_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["who"] == "attacker"
    assert entry["allowed"] is False
    assert entry["rows"] == 0


def test_sqlite_authorizer_blocks_sensitive_column_even_without_ast(tmp_path: Path) -> None:
    policy = load_policy(Path("configs/policy.yaml"))
    conn = open_readonly_connection(Path(policy.database.path))
    try:
        conn.set_authorizer(_build_readonly_authorizer(policy))
        # Direct driver-level check proves layer 2 blocks sensitive columns independently.
        try:
            conn.execute("SELECT Email FROM Customer").fetchall()
            raise AssertionError("Expected authorizer to deny Customer.Email")
        except sqlite3.DatabaseError as exc:
            err_msg = str(exc).lower()
            assert "not authorized" in err_msg or "prohibited" in err_msg
    finally:
        conn.close()


def test_query_timeout_interrupts_runaway_cross_join(tmp_path: Path) -> None:
    base = load_policy(Path("configs/policy.yaml"))
    fast_timeout_policy = GuardrailPolicy(
        database=base.database,
        audit=base.audit,
        limits=LimitsConfig(
            max_rows=100,
            query_timeout_seconds=0.05,
            progress_handler_steps=100,
        ),
        tables=base.tables,
    )
    audit_path = tmp_path / "audit.jsonl"
    logger = AuditLogger(audit_path)

    # 3503^4 cross join would take minutes if not interrupted.
    res = execute_safe_query(
        "SELECT COUNT(*) FROM Track a, Track b, Track c, Track d",
        fast_timeout_policy,
        logger,
        who="dos-test",
    )
    assert res.allowed is False
    assert res.error is not None
    assert "timed out" in res.error.lower()


def test_query_timeout_interrupts_infinite_recursive_cte(tmp_path: Path) -> None:
    base = load_policy(Path("configs/policy.yaml"))
    fast_timeout_policy = GuardrailPolicy(
        database=base.database,
        audit=base.audit,
        limits=LimitsConfig(
            max_rows=100,
            query_timeout_seconds=0.05,
            progress_handler_steps=100,
        ),
        tables=base.tables,
    )
    logger = AuditLogger(tmp_path / "audit.jsonl")

    res = execute_safe_query(
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 10000000) SELECT COUNT(*) FROM cnt",
        fast_timeout_policy,
        logger,
        who="dos-cte",
    )
    assert res.allowed is False
    assert res.error is not None
    assert "timed out" in res.error.lower()


def test_missing_db_error_does_not_leak_filesystem_paths(tmp_path: Path) -> None:
    base = load_policy(Path("configs/policy.yaml"))
    logger = AuditLogger(tmp_path / "audit.jsonl")
    secret_path = tmp_path / "super_secret_folder" / "missing.sqlite"

    res = execute_safe_query(
        "SELECT Name FROM Artist LIMIT 1",
        base,
        logger,
        db_path=secret_path,
        who="path-leak-check",
    )
    assert res.allowed is False
    assert res.error is not None
    assert "super_secret_folder" not in res.error
    assert "missing.sqlite" not in res.error
    assert "Traceback" not in res.error

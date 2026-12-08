"""Tests for Chinook database build, schema parity with policy.yaml, and read-only driver."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from db.build_db import build_database
from guardrails.executor import open_readonly_connection
from guardrails.policy import TablePolicy, load_policy


def test_policy_matches_actual_chinook_schema() -> None:
    policy = load_policy(Path("configs/policy.yaml"))
    conn = open_readonly_connection(Path(policy.database.path))
    try:
        actual_tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert set(policy.list_allowed_tables()) == actual_tables

        for table_name in actual_tables:
            tbl = policy.get_table(table_name)
            assert tbl is not None
            _, table_policy = tbl
            actual_cols = {
                row[1] for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
            }
            configured_cols = set(table_policy.allowed_columns) | set(table_policy.sensitive_columns)
            assert configured_cols == actual_cols, f"Column mismatch on {table_name}"
    finally:
        conn.close()


def test_table_policy_rejects_overlap_between_allowed_and_sensitive() -> None:
    with pytest.raises(ValueError, match="both allowed and sensitive"):
        TablePolicy(allowed_columns=["Email"], sensitive_columns=["Email"])


def test_driver_level_readonly_blocks_writes() -> None:
    policy = load_policy(Path("configs/policy.yaml"))
    conn = open_readonly_connection(Path(policy.database.path))
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("INSERT INTO Artist (Name) VALUES ('ShouldFail')")
    finally:
        conn.close()


def test_build_database_on_temp_path(tmp_path: Path) -> None:
    out_db = tmp_path / "chinook_copy.sqlite"
    built = build_database(db_path=out_db, overwrite=True)
    assert built.exists()
    with sqlite3.connect(built) as conn:
        count = conn.execute("SELECT COUNT(*) FROM Track").fetchone()[0]
        assert count > 3000

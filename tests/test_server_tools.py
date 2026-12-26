"""Unit tests for server/tools.py MCP tool registrations."""

from __future__ import annotations

from pathlib import Path

from mcp.server import MCPServer

from guardrails.audit import AuditLogger
from guardrails.policy import load_policy
from server.tools import register_tools

POLICY_PATH = Path("configs/policy.yaml")
DB_PATH = Path("db/chinook.sqlite")


def _build_tools(tmp_path: Path, db_path: Path = DB_PATH) -> dict[str, object]:
    server = MCPServer("test-safe-sql")
    policy = load_policy(POLICY_PATH)
    audit = AuditLogger(tmp_path / "audit.jsonl")
    register_tools(server, policy, audit, db_path)
    # Extract registered tool callables from MCPServer's tool manager.
    return {name: tool.fn for name, tool in server._tool_manager._tools.items()}


def test_list_tables_and_describe_table(tmp_path: Path) -> None:
    tools = _build_tools(tmp_path)
    listed = tools["list_tables"]()
    assert listed.count > 0
    assert "Artist" in listed.tables

    desc = tools["describe_table"]("Artist")
    assert desc.table_name == "Artist"
    assert any(c.name == "Name" for c in desc.columns)

    unknown = tools["describe_table"]("NonExistentTable")
    assert unknown.error is not None
    assert "not allow-listed" in unknown.error


def test_describe_table_db_unavailable(tmp_path: Path) -> None:
    tools = _build_tools(tmp_path, db_path=tmp_path / "missing.sqlite")
    desc = tools["describe_table"]("Artist")
    assert desc.error == "Database metadata is currently unavailable."


def test_sample_rows_branches(tmp_path: Path) -> None:
    tools = _build_tools(tmp_path)

    bad_limit = tools["sample_rows"]("Artist", limit=0)
    assert bad_limit.allowed is False

    bad_table = tools["sample_rows"]("Nope", limit=2)
    assert bad_table.allowed is False

    ok = tools["sample_rows"]("Artist", limit=2)
    assert ok.allowed is True
    assert len(ok.rows) == 2


def test_explain_query_and_run_select_query(tmp_path: Path) -> None:
    tools = _build_tools(tmp_path)

    blocked = tools["explain_query"]("DROP TABLE Artist")
    assert blocked.allowed is False

    ok = tools["explain_query"]("SELECT ArtistId, Name FROM Artist LIMIT 2")
    assert ok.allowed is True
    assert len(ok.plan) >= 1

    run_ok = tools["run_select_query"]("SELECT ArtistId, Name FROM Artist LIMIT 2")
    assert run_ok.allowed is True
    assert len(run_ok.rows) == 2

    run_bad = tools["run_select_query"]("SELECT Email FROM Customer LIMIT 1")
    assert run_bad.allowed is False


def test_explain_query_db_unavailable(tmp_path: Path) -> None:
    tools = _build_tools(tmp_path, db_path=tmp_path / "missing.sqlite")
    res = tools["explain_query"]("SELECT ArtistId FROM Artist LIMIT 1")
    assert res.allowed is False
    assert res.error == "Query plan could not be generated."

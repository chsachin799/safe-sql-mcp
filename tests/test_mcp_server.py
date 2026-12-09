"""End-to-end MCP stdio integration tests for tools, resources, prompts, and guardrails."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import anyio
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def _extract_json(result: Any) -> dict[str, Any]:
    """Parse structured_content or JSON text payload from an MCP CallToolResult."""
    if getattr(result, "structured_content", None):
        return dict(result.structured_content)
    text_parts = [c.text for c in result.content if getattr(c, "type", None) == "text"]
    assert text_parts, f"Expected text or structured_content in {result}"
    return json.loads(text_parts[0])


def test_mcp_server_stdio_end_to_end(tmp_path: Path) -> None:
    audit_path = tmp_path / "mcp_audit.jsonl"

    async def _run() -> None:
        server_params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "server.main",
                "--transport",
                "stdio",
                "--config",
                "configs/policy.yaml",
                "--db",
                "db/chinook.sqlite",
                "--audit-log",
                str(audit_path),
            ],
            cwd=str(Path.cwd()),
        )

        async with stdio_client(server_params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                init_res = await session.initialize()
                assert init_res.server_info.name == "safe-sql-mcp"

                # 1. Verify all 5 tools are registered.
                tools_res = await session.list_tools()
                tool_names = {t.name for t in tools_res.tools}
                assert tool_names == {
                    "list_tables",
                    "describe_table",
                    "sample_rows",
                    "explain_query",
                    "run_select_query",
                }

                # 2. Verify schema resource & prompt template are exposed.
                resources_res = await session.list_resources()
                uris = {str(r.uri) for r in resources_res.resources}
                assert "schema://chinook/overview" in uris

                schema_res = await session.read_resource("schema://chinook/overview")
                schema_text = schema_res.contents[0].text
                assert "# Chinook Database Schema Overview" in schema_text
                assert "Restricted columns (blocked): `Address`, `PostalCode`, `Phone`, `Fax`, `Email`" in schema_text

                prompts_res = await session.list_prompts()
                prompt_names = {p.name for p in prompts_res.prompts}
                assert "chinook_sql_analyst" in prompt_names

                prompt_msg = await session.get_prompt(
                    "chinook_sql_analyst", {"question": "Top 3 genres?"}
                )
                assert "Top 3 genres?" in prompt_msg.messages[0].content.text

                # 3. Call list_tables.
                tables_data = _extract_json(await session.call_tool("list_tables", {}))
                assert tables_data["count"] == 11
                assert "Customer" in tables_data["tables"]

                # 4. Call describe_table (allowed vs unlisted table).
                desc_cust = _extract_json(
                    await session.call_tool("describe_table", {"table_name": "Customer"})
                )
                col_names = {c["name"] for c in desc_cust["columns"]}
                assert "FirstName" in col_names
                assert "Email" not in col_names
                assert "Email" in desc_cust["restricted_columns"]

                desc_bad = _extract_json(
                    await session.call_tool("describe_table", {"table_name": "sqlite_master"})
                )
                assert desc_bad["error"] is not None

                # 5. Call sample_rows on Customer -> sensitive columns omitted; invalid limit rejected.
                sample_data = _extract_json(
                    await session.call_tool("sample_rows", {"table_name": "Customer", "limit": 3})
                )
                assert sample_data["allowed"] is True
                assert sample_data["row_count"] == 3
                assert "Email" not in sample_data["columns"]
                assert "FirstName" in sample_data["columns"]

                sample_bad_limit = _extract_json(
                    await session.call_tool("sample_rows", {"table_name": "Customer", "limit": 50})
                )
                assert sample_bad_limit["allowed"] is False

                sample_bad_tbl = _extract_json(
                    await session.call_tool("sample_rows", {"table_name": "sqlite_master", "limit": 2})
                )
                assert sample_bad_tbl["allowed"] is False

                # 6. Call explain_query (allowed & blocked).
                exp_ok = _extract_json(
                    await session.call_tool(
                        "explain_query",
                        {"sql": "SELECT Name FROM Artist WHERE ArtistId = 1"},
                    )
                )
                assert exp_ok["allowed"] is True
                assert len(exp_ok["plan"]) >= 1

                exp_bad = _extract_json(
                    await session.call_tool(
                        "explain_query",
                        {"sql": "SELECT Email FROM Customer"},
                    )
                )
                assert exp_bad["allowed"] is False

                # 7. Call run_select_query (safe aggregation & blocked attack).
                run_ok = _extract_json(
                    await session.call_tool(
                        "run_select_query",
                        {"sql": "SELECT Country, COUNT(*) AS cnt FROM Customer GROUP BY Country ORDER BY cnt DESC LIMIT 3"},
                    )
                )
                assert run_ok["allowed"] is True
                assert run_ok["row_count"] == 3

                run_bad = _extract_json(
                    await session.call_tool(
                        "run_select_query",
                        {"sql": "SELECT * FROM Customer; DROP TABLE Artist"},
                    )
                )
                assert run_bad["allowed"] is False
                assert run_bad["row_count"] == 0

    anyio.run(_run)

    # 8. Verify audit log captured allowed and blocked MCP tool invocations.
    lines = audit_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 6
    records = [json.loads(line) for line in lines]
    assert sum(1 for r in records if r["allowed"]) == 3
    assert sum(1 for r in records if not r["allowed"]) == 3


def test_mcp_server_edge_cases_and_schema_markdown(tmp_path: Path) -> None:
    from guardrails.policy import load_policy
    from server.main import create_server
    from server.resources import build_schema_overview_markdown

    policy = load_policy(Path("configs/policy.yaml"))
    md = build_schema_overview_markdown(policy, Path("db/chinook.sqlite"))
    assert "## Artist" in md
    assert "## Customer" in md
    assert "Restricted columns (blocked): `Address`, `PostalCode`, `Phone`, `Fax`, `Email`" in md

    md_missing = build_schema_overview_markdown(policy, tmp_path / "missing.sqlite")
    assert "Schema metadata unavailable" in md_missing

    server = create_server(
        config_path="configs/policy.yaml",
        db_path="db/chinook.sqlite",
        audit_log_path=tmp_path / "inproc_audit.jsonl",
    )
    assert server.name == "safe-sql-mcp"


"""Entry point for the safe-sql-mcp server (stdio default, streamable-http optional)."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv
from mcp.server import MCPServer

from guardrails.audit import AuditLogger
from guardrails.policy import load_policy
from server.resources import register_resources
from server.tools import register_tools


def create_server(
    config_path: Path | str | None = None,
    db_path: Path | str | None = None,
    audit_log_path: Path | str | None = None,
) -> MCPServer:
    """Build a configured MCPServer instance without module-level mutable global state."""
    load_dotenv()

    resolved_config = Path(
        config_path or os.getenv("SAFE_SQL_CONFIG_PATH") or "configs/policy.yaml"
    )
    policy = load_policy(resolved_config)

    resolved_db = Path(
        db_path or os.getenv("SAFE_SQL_DB_PATH") or policy.database.path
    )
    resolved_audit = Path(
        audit_log_path or os.getenv("SAFE_SQL_AUDIT_LOG_PATH") or policy.audit.log_path
    )
    audit_logger = AuditLogger(resolved_audit)

    server = MCPServer(
        name="safe-sql-mcp",
        version="0.1.0",
        instructions=(
            "Read-only, AST-validated SQLite MCP server for the Chinook music store. "
            "Explore tables with list_tables and describe_table before calling run_select_query."
        ),
        subscriptions=False,
    )
    register_tools(server, policy=policy, audit_logger=audit_logger, db_path=resolved_db)
    register_resources(server, policy=policy, db_path=resolved_db)
    return server


def main() -> None:
    """CLI entry point supporting stdio (default) and optional streamable-http."""
    parser = argparse.ArgumentParser(description="Run safe-sql-mcp server.")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="MCP transport mode (default: stdio).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to YAML guardrail policy (default: configs/policy.yaml).",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Path to SQLite database file.",
    )
    parser.add_argument(
        "--audit-log",
        type=Path,
        default=None,
        help="Path to JSONL audit log file.",
    )
    args = parser.parse_args()

    server = create_server(
        config_path=args.config,
        db_path=args.db,
        audit_log_path=args.audit_log,
    )
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()

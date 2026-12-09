"""MCP tools for safe read-only schema exploration and SQL execution."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from guardrails.audit import AuditLogger, AuditRecord
from guardrails.executor import (
    QueryResult,
    _build_readonly_authorizer,
    execute_safe_query,
    open_readonly_connection,
)
from guardrails.policy import GuardrailPolicy
from guardrails.validator import validate_sql

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


class ListTablesOutput(BaseModel):
    """Output schema for list_tables."""

    model_config = ConfigDict(frozen=True)

    tables: list[str]
    count: int
    note: str


class ColumnInfo(BaseModel):
    """Metadata for a single allow-listed column."""

    model_config = ConfigDict(frozen=True)

    name: str
    type: str
    nullable: bool
    primary_key: bool


class ForeignKeyInfo(BaseModel):
    """Foreign key relationship for an allow-listed table."""

    model_config = ConfigDict(frozen=True)

    from_column: str
    to_table: str
    to_column: str


class DescribeTableOutput(BaseModel):
    """Output schema for describe_table."""

    model_config = ConfigDict(frozen=True)

    table_name: str | None = None
    columns: list[ColumnInfo] = Field(default_factory=list)
    restricted_columns: list[str] = Field(default_factory=list)
    foreign_keys: list[ForeignKeyInfo] = Field(default_factory=list)
    error: str | None = None


class ExplainPlanStep(BaseModel):
    """Single row from SQLite EXPLAIN QUERY PLAN."""

    model_config = ConfigDict(frozen=True)

    id: int
    parent: int
    detail: str


class ExplainQueryOutput(BaseModel):
    """Output schema for explain_query."""

    model_config = ConfigDict(frozen=True)

    allowed: bool
    reason: str
    normalized_sql: str | None = None
    plan: list[ExplainPlanStep] = Field(default_factory=list)
    error: str | None = None


def register_tools(
    server: MCPServer,
    policy: GuardrailPolicy,
    audit_logger: AuditLogger,
    db_path: Path,
) -> None:
    """Register all five read-only SQL tools on the given MCPServer."""

    @server.tool(
        name="list_tables",
        description="List all allow-listed database tables available for read-only querying.",
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def list_tables() -> ListTablesOutput:
        tables = policy.list_allowed_tables()
        return ListTablesOutput(
            tables=tables,
            count=len(tables),
            note="Only allow-listed tables are shown. Sensitive PII columns remain restricted.",
        )

    @server.tool(
        name="describe_table",
        description=(
            "Inspect allow-listed columns, types, and foreign keys for a table. "
            "Sensitive columns are listed under restricted_columns and cannot be queried."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def describe_table(table_name: str) -> DescribeTableOutput:
        tbl = policy.get_table(table_name.strip())
        if tbl is None:
            return DescribeTableOutput(
                error=f"Table '{table_name}' is not allow-listed or does not exist."
            )

        canon_name, table_policy = tbl
        conn: sqlite3.Connection | None = None
        try:
            conn = open_readonly_connection(db_path)
            # Quote validated canonical identifier; canon_name comes strictly from policy.yaml.
            pragma_rows = conn.execute(f'PRAGMA table_info("{canon_name}")').fetchall()
            fk_rows = conn.execute(f'PRAGMA foreign_key_list("{canon_name}")').fetchall()
        except (FileNotFoundError, sqlite3.Error):
            return DescribeTableOutput(error="Database metadata is currently unavailable.")
        finally:
            if conn is not None:
                conn.close()

        columns: list[ColumnInfo] = []
        for row in pragma_rows:
            col_name = str(row[1])
            if col_name.lower() in table_policy.allowed_set:
                columns.append(
                    ColumnInfo(
                        name=col_name,
                        type=str(row[2] or "TEXT"),
                        nullable=not bool(row[3]),
                        primary_key=bool(row[5]),
                    )
                )

        foreign_keys: list[ForeignKeyInfo] = []
        for row in fk_rows:
            from_col = str(row[3])
            to_table = str(row[2])
            to_col = str(row[4])
            if (
                from_col.lower() in table_policy.allowed_set
                and policy.is_table_allowed(to_table)
            ):
                foreign_keys.append(
                    ForeignKeyInfo(
                        from_column=from_col,
                        to_table=to_table,
                        to_column=to_col,
                    )
                )

        return DescribeTableOutput(
            table_name=canon_name,
            columns=columns,
            restricted_columns=list(table_policy.sensitive_columns),
            foreign_keys=foreign_keys,
        )

    @server.tool(
        name="sample_rows",
        description=(
            "Return up to `limit` (1-20) sample rows from an allow-listed table, "
            "automatically omitting sensitive columns."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def sample_rows(table_name: str, limit: int = 5) -> QueryResult:
        if limit < 1 or limit > 20:
            return QueryResult(
                allowed=False,
                reason="Sample limit must be between 1 and 20.",
                error="Sample limit must be between 1 and 20.",
            )

        tbl = policy.get_table(table_name.strip())
        if tbl is None:
            msg = f"Table '{table_name}' is not allow-listed or does not exist."
            audit_logger.log(
                AuditRecord(
                    who="mcp:sample_rows",
                    query=f"SAMPLE {table_name} LIMIT {limit}",
                    allowed=False,
                    reason=msg,
                    rows=0,
                    latency_ms=0.0,
                )
            )
            return QueryResult(allowed=False, reason=msg, error=msg)

        canon_name, table_policy = tbl
        if not table_policy.allowed_columns:
            msg = f"Table '{canon_name}' has no allow-listed columns."
            return QueryResult(allowed=False, reason=msg, error=msg)

        cols_sql = ", ".join(f'"{col}"' for col in table_policy.allowed_columns)
        safe_sql = f'SELECT {cols_sql} FROM "{canon_name}" LIMIT {limit}'
        return execute_safe_query(
            safe_sql,
            policy,
            audit_logger,
            db_path=db_path,
            who="mcp:sample_rows",
        )

    @server.tool(
        name="explain_query",
        description=(
            "Validate a read-only SELECT query and return SQLite's EXPLAIN QUERY PLAN "
            "without executing or returning table rows."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def explain_query(sql: str) -> ExplainQueryOutput:
        start = time.monotonic()
        validation = validate_sql(sql, policy)
        if not validation.allowed or validation.normalized_sql is None:
            latency_ms = round((time.monotonic() - start) * 1000.0, 3)
            audit_logger.log(
                AuditRecord(
                    who="mcp:explain_query",
                    query=sql,
                    allowed=False,
                    reason=validation.reason,
                    rows=0,
                    latency_ms=latency_ms,
                )
            )
            return ExplainQueryOutput(
                allowed=False,
                reason=validation.reason,
                error=validation.reason,
            )

        conn: sqlite3.Connection | None = None
        try:
            conn = open_readonly_connection(db_path)
            conn.set_authorizer(_build_readonly_authorizer(policy, cte_names=validation.cte_names))
            rows = conn.execute(f"EXPLAIN QUERY PLAN {validation.normalized_sql}").fetchall()
            plan = [
                ExplainPlanStep(id=int(r[0]), parent=int(r[1]), detail=str(r[3]))
                for r in rows
            ]
            latency_ms = round((time.monotonic() - start) * 1000.0, 3)
            audit_logger.log(
                AuditRecord(
                    who="mcp:explain_query",
                    query=sql,
                    allowed=True,
                    reason=validation.reason,
                    rows=len(plan),
                    latency_ms=latency_ms,
                )
            )
            return ExplainQueryOutput(
                allowed=True,
                reason=validation.reason,
                normalized_sql=validation.normalized_sql,
                plan=plan,
            )
        except (FileNotFoundError, sqlite3.Error):
            latency_ms = round((time.monotonic() - start) * 1000.0, 3)
            msg = "Query plan could not be generated."
            audit_logger.log(
                AuditRecord(
                    who="mcp:explain_query",
                    query=sql,
                    allowed=False,
                    reason=msg,
                    rows=0,
                    latency_ms=latency_ms,
                )
            )
            return ExplainQueryOutput(allowed=False, reason=msg, error=msg)
        finally:
            if conn is not None:
                conn.close()

    @server.tool(
        name="run_select_query",
        description=(
            "Execute a validated read-only SQLite SELECT query against allow-listed tables/columns. "
            "Enforces a maximum row limit and execution timeout."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def run_select_query(sql: str) -> QueryResult:
        return execute_safe_query(
            sql,
            policy,
            audit_logger,
            db_path=db_path,
            who="mcp:run_select_query",
        )

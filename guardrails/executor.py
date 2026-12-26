"""Read-only SQLite query executor with authorizer, progress timeout, and audit logging."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from guardrails.audit import AuditLogger, AuditRecord
from guardrails.policy import GuardrailPolicy
from guardrails.validator import validate_sql


class QueryResult(BaseModel):
    """Sanitized query execution response (Pydantic v2)."""

    model_config = ConfigDict(frozen=True)

    allowed: bool
    reason: str
    executed_sql: str | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    limit_clamped: bool = False
    latency_ms: float = 0.0
    error: str | None = None


_AUTHORIZER_BLOCKED_FUNCTIONS: frozenset[str] = frozenset(
    {
        "edit",
        "fts3_tokenizer",
        "fts5",
        "load_extension",
        "randomblob",
        "readfile",
        "sqlar_compress",
        "sqlar_uncompress",
        "sqlite_compileoption_get",
        "sqlite_compileoption_used",
        "sqlite_offset",
        "sqlite_source_id",
        "sqlite_version",
        "writefile",
        "zeroblob",
    }
)


def _build_readonly_authorizer(
    policy: GuardrailPolicy,
    cte_names: tuple[str, ...] = (),
    db_tables: frozenset[str] = frozenset(),
):
    """Create a SQLite authorizer callback as a second defense layer beneath the AST."""
    allowed_actions = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        getattr(sqlite3, "SQLITE_RECURSIVE", 33),
    }
    # Never allow a CTE name matching a real DB table, SQLite internal table, or policy table
    # to exempt table/column checks.
    blocked_tables = frozenset(t.lower() for t in db_tables)
    cte_set = frozenset(
        name.lower()
        for name in cte_names
        if not name.lower().startswith("sqlite_")
        and name.lower() not in blocked_tables
        and policy.get_table(name) is None
    )

    def authorizer(
        action: int,
        arg1: str | None,
        arg2: str | None,
        _db_name: str | None,
        _trigger: str | None,
    ) -> int:
        if action not in allowed_actions:
            return sqlite3.SQLITE_DENY

        if action == sqlite3.SQLITE_FUNCTION and arg2 is not None:
            fname = arg2.lower()
            if (
                fname in _AUTHORIZER_BLOCKED_FUNCTIONS
                or fname.startswith("sqlite_")
                or fname.startswith("pragma_")
            ):
                return sqlite3.SQLITE_DENY

        if action == sqlite3.SQLITE_READ and arg1 is not None:
            if arg1.lower() in cte_set:
                return sqlite3.SQLITE_OK
            tbl = policy.get_table(arg1)
            if tbl is None:
                return sqlite3.SQLITE_DENY
            _, table_policy = tbl
            # SQLite passes arg2 == "" for row-existence reads such as COUNT(*).
            if arg2:
                col_lower = arg2.lower()
                if col_lower in table_policy.sensitive_set or col_lower not in table_policy.allowed_set:
                    return sqlite3.SQLITE_DENY

        return sqlite3.SQLITE_OK

    return authorizer


def open_readonly_connection(db_path: Path | str) -> sqlite3.Connection:
    """Open SQLite in driver-level read-only mode (URI ?mode=ro)."""
    resolved = Path(db_path).resolve()
    if not resolved.exists():
        raise FileNotFoundError("Configured database is unavailable.")
    uri = f"file:{resolved.as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True, check_same_thread=False)


def execute_safe_query(
    sql: str,
    policy: GuardrailPolicy,
    audit_logger: AuditLogger,
    *,
    db_path: Path | str | None = None,
    who: str = "unknown",
) -> QueryResult:
    """Validate, execute (if allowed), and audit a SQL query.

    Errors are sanitized so file paths and Python tracebacks are never returned.
    """
    start = time.monotonic()
    validation = validate_sql(sql, policy)

    if not validation.allowed or validation.normalized_sql is None:
        latency_ms = round((time.monotonic() - start) * 1000.0, 3)
        audit_logger.log(
            AuditRecord(
                who=who,
                query=sql,
                allowed=False,
                reason=validation.reason,
                rows=0,
                latency_ms=latency_ms,
            )
        )
        return QueryResult(
            allowed=False,
            reason=validation.reason,
            latency_ms=latency_ms,
            error=validation.reason,
        )

    target_db = Path(db_path) if db_path is not None else Path(policy.database.path)
    timeout_sec = policy.limits.query_timeout_seconds
    steps = policy.limits.progress_handler_steps
    max_rows = policy.limits.max_rows

    conn: sqlite3.Connection | None = None
    timer: threading.Timer | None = None
    timed_out = False

    def _on_timeout() -> None:
        nonlocal timed_out
        timed_out = True
        if conn is not None:
            conn.interrupt()

    try:
        conn = open_readonly_connection(target_db)
        db_tables = frozenset(
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
            if isinstance(row[0], str)
        )
        conn.set_authorizer(
            _build_readonly_authorizer(
                policy,
                cte_names=validation.cte_names,
                db_tables=db_tables,
            )
        )

        deadline = start + timeout_sec

        def _progress() -> int:
            nonlocal timed_out
            if time.monotonic() > deadline:
                timed_out = True
                return 1
            return 0

        conn.set_progress_handler(_progress, steps)
        timer = threading.Timer(timeout_sec, _on_timeout)
        timer.daemon = True
        timer.start()

        cursor = conn.execute(validation.normalized_sql)
        columns = [desc[0] for desc in (cursor.description or [])]
        fetched = cursor.fetchmany(max_rows)
        rows = [list(row) for row in fetched]
        latency_ms = round((time.monotonic() - start) * 1000.0, 3)

        audit_logger.log(
            AuditRecord(
                who=who,
                query=sql,
                allowed=True,
                reason=validation.reason,
                rows=len(rows),
                latency_ms=latency_ms,
            )
        )
        return QueryResult(
            allowed=True,
            reason=validation.reason,
            executed_sql=validation.normalized_sql,
            columns=columns,
            rows=rows,
            row_count=len(rows),
            limit_clamped=validation.limit_clamped,
            latency_ms=latency_ms,
        )
    except sqlite3.OperationalError as exc:
        latency_ms = round((time.monotonic() - start) * 1000.0, 3)
        if timed_out or "interrupted" in str(exc).lower():
            msg = f"Query timed out after {timeout_sec:.1f}s."
        elif "not authorized" in str(exc).lower():
            msg = "Query blocked by database authorizer."
        else:
            msg = "Query execution error."
        audit_logger.log(
            AuditRecord(
                who=who,
                query=sql,
                allowed=False,
                reason=msg,
                rows=0,
                latency_ms=latency_ms,
            )
        )
        return QueryResult(
            allowed=False,
            reason=msg,
            executed_sql=validation.normalized_sql,
            latency_ms=latency_ms,
            error=msg,
        )
    except (FileNotFoundError, sqlite3.Error) as exc:
        latency_ms = round((time.monotonic() - start) * 1000.0, 3)
        err_lower = str(exc).lower()
        if isinstance(exc, FileNotFoundError):
            msg = "Configured database is unavailable."
        elif "not authorized" in err_lower or "prohibited" in err_lower:
            msg = "Query blocked by database authorizer."
        else:
            msg = "Database query could not be executed."
        audit_logger.log(
            AuditRecord(
                who=who,
                query=sql,
                allowed=False,
                reason=msg,
                rows=0,
                latency_ms=latency_ms,
            )
        )
        return QueryResult(
            allowed=False,
            reason=msg,
            latency_ms=latency_ms,
            error=msg,
        )
    finally:
        if timer is not None:
            timer.cancel()
        if conn is not None:
            conn.close()

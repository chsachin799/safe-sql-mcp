"""Direct SQLite authorizer tests bypassing sqlglot to check CTE shadowing."""

from __future__ import annotations

import sqlite3

import pytest

from guardrails.executor import _build_readonly_authorizer, open_readonly_connection
from guardrails.policy import load_policy


@pytest.mark.parametrize(
    ("case_name", "cte_names", "sql"),
    [
        (
            "1_cte_named_customer_reads_main_customer_email",
            ("Customer",),
            "WITH Customer AS (SELECT Email FROM main.Customer LIMIT 3) SELECT Email FROM Customer",
        ),
        (
            "2_unrelated_cte_reads_customer_email",
            ("harmless",),
            "WITH harmless AS (SELECT Email FROM Customer LIMIT 3) SELECT Email FROM harmless",
        ),
        (
            "3_cte_named_employee_joins_customer_email",
            ("Employee",),
            (
                "WITH Employee AS (SELECT CustomerId, Email FROM main.Customer LIMIT 3) "
                "SELECT e.Email FROM Employee e"
            ),
        ),
        (
            "4_case_and_quoted_cte_name",
            ("cUsToMeR",),
            'WITH "cUsToMeR" AS (SELECT Email FROM main.Customer LIMIT 3) SELECT Email FROM "cUsToMeR"',
        ),
        (
            "5_lowercase_cte_name",
            ("customer",),
            "WITH customer AS (SELECT Email FROM main.customer LIMIT 3) SELECT Email FROM customer",
        ),
        (
            "6_main_quoted_customer",
            ("Customer",),
            'WITH Customer AS (SELECT Email FROM main."Customer" LIMIT 3) SELECT Email FROM Customer',
        ),
        (
            "7_nested_cte_shadowing_customer",
            ("outer_cte", "Customer"),
            (
                "WITH Customer AS (SELECT Email FROM main.Customer LIMIT 3), "
                "outer_cte AS (SELECT Email FROM Customer) "
                "SELECT Email FROM outer_cte"
            ),
        ),
        (
            "8_recursive_cte_shadowing_customer",
            ("Customer",),
            (
                "WITH RECURSIVE Customer(Email) AS ("
                "SELECT Email FROM main.Customer LIMIT 1 "
                "UNION ALL "
                "SELECT Email FROM Customer WHERE 0"
                ") SELECT Email FROM Customer"
            ),
        ),
        (
            "9_cte_named_sqlite_master",
            ("sqlite_master",),
            "WITH sqlite_master AS (SELECT name FROM main.sqlite_master LIMIT 3) SELECT name FROM sqlite_master",
        ),
        (
            "10_cte_named_sqlite_schema",
            ("sqlite_schema",),
            "WITH sqlite_schema AS (SELECT name FROM main.sqlite_schema LIMIT 3) SELECT name FROM sqlite_schema",
        ),
    ],
)
def test_authorizer_directly_with_cte_bypass(
    case_name: str,
    cte_names: tuple[str, ...],
    sql: str,
) -> None:
    """Call SQLite authorizer directly (without sqlglot) and ensure no sensitive data leaks."""
    policy = load_policy("configs/policy.yaml")
    conn = open_readonly_connection(policy.database.path)
    try:
        conn.set_authorizer(_build_readonly_authorizer(policy, cte_names=cte_names))
        rows: list[tuple[object, ...]] = []
        error: str | None = None
        try:
            rows = conn.execute(sql).fetchall()
        except sqlite3.DatabaseError as exc:
            error = str(exc)

        assert error is not None and not rows, f"Data leaked in {case_name}: {rows}"
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("cte_names", "sql"),
    [
        (
            ("top_artists",),
            "WITH top_artists AS (SELECT ArtistId, Name FROM Artist LIMIT 5) SELECT Name FROM top_artists",
        ),
        (
            ("a", "b"),
            (
                "WITH a AS (SELECT CustomerId, Country FROM Customer WHERE Country = 'Brazil'), "
                "b AS (SELECT CustomerId FROM a) "
                "SELECT COUNT(*) FROM b"
            ),
        ),
        (
            ("cnt",),
            "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 3) SELECT x FROM cnt",
        ),
    ],
)
def test_authorizer_allows_legitimate_ctes(cte_names: tuple[str, ...], sql: str) -> None:
    """Legitimate non-shadowing CTEs must still execute under the authorizer."""
    policy = load_policy("configs/policy.yaml")
    conn = open_readonly_connection(policy.database.path)
    try:
        conn.set_authorizer(_build_readonly_authorizer(policy, cte_names=cte_names))
        rows = conn.execute(sql).fetchall()
        assert len(rows) > 0
    finally:
        conn.close()

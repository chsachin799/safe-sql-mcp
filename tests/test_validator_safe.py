"""Tests for legitimate SELECT queries allowed by the AST validator."""

from __future__ import annotations

from pathlib import Path

import pytest

from guardrails.policy import load_policy
from guardrails.validator import validate_sql


@pytest.fixture(scope="module")
def policy():
    return load_policy(Path("configs/policy.yaml"))


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT Name FROM Artist",
        "SELECT Name FROM Artist LIMIT 5;",
        "SELECT Name FROM Artist LIMIT 5;   ",
        "SELECT * FROM Artist",
        "SELECT a.* FROM Artist AS a LIMIT 10",
        "SELECT COUNT(*) FROM Customer",
        "SELECT COUNT(*) AS total_customers FROM Customer",
        "SELECT FirstName, LastName, Country FROM Customer WHERE Country = 'Brazil'",
        (
            "SELECT c.Country, COUNT(*) AS cnt, ROUND(SUM(i.Total), 2) AS revenue "
            "FROM Customer c JOIN Invoice i ON c.CustomerId = i.CustomerId "
            "GROUP BY c.Country HAVING cnt >= 2 ORDER BY revenue DESC LIMIT 10"
        ),
        (
            "WITH top_tracks AS ("
            "  SELECT TrackId, Name, Milliseconds FROM Track WHERE Milliseconds > 300000"
            ") SELECT Name, Milliseconds FROM top_tracks ORDER BY Milliseconds DESC LIMIT 5"
        ),
        (
            "SELECT Name FROM Artist WHERE ArtistId IN ("
            "  SELECT DISTINCT ArtistId FROM Album"
            ") LIMIT 20"
        ),
        (
            "SELECT c.FirstName, c.LastName FROM Customer c "
            "WHERE EXISTS (SELECT 1 FROM Invoice i WHERE i.CustomerId = c.CustomerId AND i.Total > 10)"
        ),
        "SELECT Name FROM Artist UNION SELECT Name FROM Genre",
        "SELECT Name FROM Artist WHERE Name LIKE '%Björk%' OR Name = 'Motörhead'",
        "SELECT Name, ROW_NUMBER() OVER (ORDER BY UnitPrice DESC) AS rk FROM Track LIMIT 5",
        "select name from artist order by name limit 3",
        'SELECT "FirstName" FROM "Customer" LIMIT 5',
    ],
)
def test_safe_queries_are_allowed(policy, sql: str) -> None:
    result = validate_sql(sql, policy)
    assert result.allowed, f"Expected allowed, got blocked: {result.reason}"
    assert result.normalized_sql is not None
    assert "LIMIT" in result.normalized_sql.upper()


def test_missing_limit_gets_injected(policy) -> None:
    result = validate_sql("SELECT Name FROM Artist", policy)
    assert result.allowed
    assert result.limit_clamped is False
    assert result.normalized_sql is not None
    assert result.normalized_sql.endswith("LIMIT 100")


def test_excessive_limit_gets_clamped(policy) -> None:
    result = validate_sql("SELECT Name FROM Artist LIMIT 5000", policy)
    assert result.allowed
    assert result.limit_clamped is True
    assert result.normalized_sql is not None
    assert "LIMIT 100" in result.normalized_sql


def test_comma_limit_offset_gets_clamped(policy) -> None:
    result = validate_sql("SELECT Name FROM Artist LIMIT 5, 500", policy)
    assert result.allowed
    assert result.limit_clamped is True
    assert result.normalized_sql is not None
    assert "LIMIT 100" in result.normalized_sql

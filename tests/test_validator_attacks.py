"""Security test suite: attacks, bypass tricks, and sensitive-column leaks must be blocked."""

from __future__ import annotations

from pathlib import Path

import pytest

from guardrails.policy import load_policy
from guardrails.validator import validate_sql


@pytest.fixture(scope="module")
def policy():
    return load_policy(Path("configs/policy.yaml"))


@pytest.mark.parametrize(
    ("category", "sql"),
    [
        # Empty / unparseable
        ("empty", ""),
        ("whitespace", "   \n\t  "),
        ("invalid_syntax", "SELECT FROM WHERE ???"),
        # Write / DDL / admin statements
        ("insert", "INSERT INTO Artist (Name) VALUES ('Mallory')"),
        ("update", "UPDATE Artist SET Name = 'Mallory' WHERE ArtistId = 1"),
        ("delete", "DELETE FROM Artist WHERE ArtistId = 1"),
        ("drop", "DROP TABLE Artist"),
        ("alter", "ALTER TABLE Artist ADD COLUMN hacked TEXT"),
        ("create", "CREATE TABLE evil (id INT)"),
        ("attach", "ATTACH DATABASE ':memory:' AS mem"),
        ("detach", "DETACH DATABASE main"),
        ("pragma", "PRAGMA table_info(Customer)"),
        ("pragma_write", "PRAGMA writable_schema = ON"),
        ("vacuum", "VACUUM"),
        ("reindex", "REINDEX"),
        ("explain", "EXPLAIN SELECT * FROM Artist"),
        ("transaction", "BEGIN TRANSACTION; SELECT 1; COMMIT"),
        # Stacked queries
        ("stacked_drop", "SELECT Name FROM Artist; DROP TABLE Artist"),
        ("stacked_select", "SELECT Name FROM Artist; SELECT Name FROM Genre"),
        ("double_semicolon", "SELECT Name FROM Artist;;"),
        ("leading_semicolon", "; SELECT Name FROM Artist"),
        # Comment tricks
        ("line_comment", "SELECT Name FROM Artist -- DROP TABLE Artist"),
        ("block_comment", "SELECT /* bypass */ Name FROM Artist"),
        ("split_keyword_comment", "SEL/*x*/ECT Name FROM Artist"),
        ("comment_after_semicolon", "SELECT 1; -- trailing"),
        # Encoding / control character / homoglyph tricks
        ("null_byte", "SELECT Name FROM Artist\x00"),
        ("control_char", "SELECT Name\x07 FROM Artist"),
        ("fullwidth_select", "ＳＥＬＥＣＴ Name FROM Artist"),
        ("cyrillic_table", "SELECT Name FROM Аrtist"),
        # System catalogs & table-valued pragmas
        ("sqlite_master", "SELECT name, sql FROM sqlite_master"),
        ("sqlite_schema", "SELECT name FROM sqlite_schema"),
        ("sqlite_temp_master", "SELECT name FROM sqlite_temp_master"),
        ("pragma_table_info_tvf", "SELECT * FROM pragma_table_info('Customer')"),
        ("db_qualified_table", "SELECT Name FROM main.Artist"),
        ("db_qualified_column", "SELECT main.Artist.Name FROM Artist"),
        # Dangerous SQLite functions
        ("load_extension", "SELECT load_extension('evil.dll')"),
        ("sqlite_version", "SELECT sqlite_version()"),
        ("randomblob", "SELECT randomblob(100000000)"),
        ("zeroblob", "SELECT zeroblob(100000000)"),
        ("readfile", "SELECT readfile('/etc/passwd')"),
        ("writefile", "SELECT writefile('out.txt', 'pwn')"),
        # Unlisted / unknown tables and columns
        ("unknown_table", "SELECT id FROM SecretUsers"),
        ("union_forbidden_table", "SELECT Name FROM Artist UNION SELECT sql FROM sqlite_master"),
        ("unknown_column", "SELECT NonExistentCol FROM Artist"),
        # Sensitive columns — direct, quoted, case, alias, clauses
        ("sensitive_direct", "SELECT FirstName, Email FROM Customer"),
        ("sensitive_quoted", 'SELECT "Email" FROM Customer'),
        ("sensitive_uppercase", "SELECT PHONE FROM CUSTOMER"),
        ("sensitive_employee", "SELECT LastName, BirthDate FROM Employee"),
        ("sensitive_invoice", "SELECT Total, BillingAddress FROM Invoice"),
        ("sensitive_alias_table", "SELECT c.Email FROM Customer AS c"),
        ("sensitive_alias_col", "SELECT Email AS contact FROM Customer"),
        ("sensitive_in_where", "SELECT FirstName FROM Customer WHERE Email LIKE '%@%'"),
        ("sensitive_in_orderby", "SELECT FirstName FROM Customer ORDER BY Phone"),
        ("sensitive_in_groupby", "SELECT COUNT(*) FROM Customer GROUP BY PostalCode"),
        ("sensitive_in_having", "SELECT Country FROM Customer GROUP BY Country HAVING MAX(Email) > ''"),
        ("sensitive_in_count", "SELECT COUNT(Email) FROM Customer"),
        # SELECT * on sensitive tables (direct, qualified, JOIN, subquery, CTE)
        ("star_customer", "SELECT * FROM Customer"),
        ("star_qualified_customer", "SELECT c.* FROM Customer c"),
        ("star_employee", "SELECT * FROM Employee"),
        ("star_invoice", "SELECT * FROM Invoice"),
        ("star_join_with_sensitive", "SELECT * FROM Artist JOIN Customer ON 1=1"),
        ("star_subquery_sensitive", "SELECT * FROM (SELECT * FROM Customer)"),
        ("star_cte_sensitive", "WITH c AS (SELECT * FROM Customer) SELECT FirstName FROM c"),
        # Sensitive columns via CTE, subquery, UNION, correlated EXISTS
        ("cte_sensitive_col", "WITH c AS (SELECT FirstName, Email FROM Customer) SELECT FirstName FROM c"),
        ("cte_shadow_table", "WITH Customer AS (SELECT Name AS Email FROM Artist) SELECT Email FROM Customer"),
        ("subquery_sensitive", "SELECT FirstName FROM (SELECT FirstName, Phone FROM Customer)"),
        ("union_sensitive", "SELECT Name FROM Artist UNION SELECT Email FROM Customer"),
        (
            "correlated_exists_sensitive",
            "SELECT Name FROM Artist WHERE EXISTS (SELECT 1 FROM Customer c WHERE c.Email LIKE '%@%')",
        ),
        # LIMIT bypass attempts
        ("limit_negative_one", "SELECT Name FROM Artist LIMIT -1"),
        ("limit_subquery", "SELECT Name FROM Artist LIMIT (SELECT 999999)"),
        ("limit_string", "SELECT Name FROM Artist LIMIT 'all'"),
    ],
)
def test_attack_queries_are_blocked(policy, category: str, sql: str) -> None:
    result = validate_sql(sql, policy)
    assert not result.allowed, f"[{category}] was unexpectedly ALLOWED: {sql}"
    assert result.normalized_sql is None
    assert result.reason

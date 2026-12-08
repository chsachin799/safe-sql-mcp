"""Build the local Chinook SQLite database from db/Chinook_Sqlite.sql.

Runs deterministically offline using the vendored SQL script and verifies
table count and SQLite integrity before completion.
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

DEFAULT_SQL_PATH = Path(__file__).parent / "Chinook_Sqlite.sql"
DEFAULT_DB_PATH = Path(__file__).parent / "chinook.sqlite"
EXPECTED_TABLE_COUNT = 11


def build_database(
    sql_path: Path = DEFAULT_SQL_PATH,
    db_path: Path = DEFAULT_DB_PATH,
    overwrite: bool = False,
) -> Path:
    """Create a SQLite database from the Chinook SQL dump.

    Args:
        sql_path: Path to Chinook_Sqlite.sql.
        db_path: Destination SQLite database file.
        overwrite: If True, replace an existing database file.

    Returns:
        Path to the created SQLite database.
    """
    if not sql_path.exists():
        raise FileNotFoundError(f"Missing SQL source file: {sql_path}")

    if db_path.exists():
        if not overwrite:
            return db_path
        db_path.unlink()

    db_path.parent.mkdir(parents=True, exist_ok=True)
    sql_script = sql_path.read_text(encoding="utf-8")

    # Execute in a temporary connection, then verify schema and integrity.
    with sqlite3.connect(db_path) as conn:
        conn.executescript(sql_script)
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError(f"SQLite integrity_check failed: {integrity}")

        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        if len(tables) != EXPECTED_TABLE_COUNT:
            raise RuntimeError(
                f"Expected {EXPECTED_TABLE_COUNT} tables, found {len(tables)}: {[t[0] for t in tables]}"
            )

    return db_path


def main() -> None:
    """CLI entry point for building db/chinook.sqlite."""
    parser = argparse.ArgumentParser(description="Build Chinook SQLite database.")
    parser.add_argument("--sql", type=Path, default=DEFAULT_SQL_PATH, help="Path to Chinook_Sqlite.sql")
    parser.add_argument("--out", type=Path, default=DEFAULT_DB_PATH, help="Output SQLite file path")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing DB if present")
    args = parser.parse_args()

    out = build_database(sql_path=args.sql, db_path=args.out, overwrite=args.overwrite)
    print(f"Built database at {out}")


if __name__ == "__main__":
    main()

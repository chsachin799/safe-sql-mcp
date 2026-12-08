"""Policy loading and schema allow-list models (Pydantic v2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator


class TablePolicy(BaseModel):
    """Allow-listed and sensitive columns for a single database table."""

    model_config = ConfigDict(frozen=True)

    allowed_columns: list[str] = Field(default_factory=list)
    sensitive_columns: list[str] = Field(default_factory=list)

    _allowed_lower: frozenset[str] = PrivateAttr(default_factory=frozenset)
    _sensitive_lower: frozenset[str] = PrivateAttr(default_factory=frozenset)

    @model_validator(mode="after")
    def _build_lookup_sets(self) -> TablePolicy:
        allowed = frozenset(col.lower() for col in self.allowed_columns)
        sensitive = frozenset(col.lower() for col in self.sensitive_columns)
        overlap = allowed & sensitive
        if overlap:
            raise ValueError(f"Columns cannot be both allowed and sensitive: {sorted(overlap)}")
        self._allowed_lower = allowed
        self._sensitive_lower = sensitive
        return self

    @property
    def allowed_set(self) -> frozenset[str]:
        """Lowercased allow-listed column names."""
        return self._allowed_lower

    @property
    def sensitive_set(self) -> frozenset[str]:
        """Lowercased sensitive column names."""
        return self._sensitive_lower


class LimitsConfig(BaseModel):
    """Execution bounds enforced by the server regardless of client input."""

    model_config = ConfigDict(frozen=True)

    max_rows: int = Field(default=100, ge=1, le=1000)
    query_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    progress_handler_steps: int = Field(default=10_000, ge=100)
    allow_select_star_on_safe_tables: bool = True


class DatabaseConfig(BaseModel):
    """Database path settings."""

    model_config = ConfigDict(frozen=True)

    path: str = "db/chinook.sqlite"


class AuditConfig(BaseModel):
    """Audit log path settings."""

    model_config = ConfigDict(frozen=True)

    log_path: str = "logs/audit.jsonl"


class GuardrailPolicy(BaseModel):
    """Top-level guardrail policy parsed from configs/policy.yaml."""

    model_config = ConfigDict(frozen=True)

    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    audit: AuditConfig = Field(default_factory=AuditConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    tables: dict[str, TablePolicy] = Field(default_factory=dict)

    _table_lookup: dict[str, tuple[str, TablePolicy]] = PrivateAttr(default_factory=dict)

    @model_validator(mode="after")
    def _build_table_lookup(self) -> GuardrailPolicy:
        lookup: dict[str, tuple[str, TablePolicy]] = {}
        for name, table_policy in self.tables.items():
            key = name.lower()
            if key in lookup:
                raise ValueError(f"Duplicate table entry (case-insensitive): {name}")
            lookup[key] = (name, table_policy)
        self._table_lookup = lookup
        return self

    def get_table(self, table_name: str) -> tuple[str, TablePolicy] | None:
        """Return (canonical_name, TablePolicy) for an allow-listed table, else None."""
        return self._table_lookup.get(table_name.lower())

    def is_table_allowed(self, table_name: str) -> bool:
        """Check whether a table name is in the allow-list (case-insensitive)."""
        return table_name.lower() in self._table_lookup

    def list_allowed_tables(self) -> list[str]:
        """Return canonical allow-listed table names in config order."""
        return list(self.tables.keys())


def load_policy(config_path: Path | str = Path("configs/policy.yaml")) -> GuardrailPolicy:
    """Load and validate a GuardrailPolicy from a YAML file.

    Args:
        config_path: Path to the YAML policy file.

    Returns:
        Validated immutable GuardrailPolicy instance.
    """
    path = Path(config_path)
    raw_text = path.read_text(encoding="utf-8")
    data: Any = yaml.safe_load(raw_text) or {}
    return GuardrailPolicy.model_validate(data)

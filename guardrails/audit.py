"""Structured JSONL audit logger for allowed and blocked SQL requests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class AuditRecord(BaseModel):
    """Single audit log entry written as one JSON line."""

    model_config = ConfigDict(frozen=True)

    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    who: str
    query: str
    allowed: bool
    reason: str
    rows: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)


class AuditLogger:
    """Append-only JSONL audit logger without global mutable state."""

    def __init__(self, log_path: Path | str) -> None:
        self._log_path = Path(log_path)

    @property
    def log_path(self) -> Path:
        """Path to the JSONL audit log file."""
        return self._log_path

    def log(self, record: AuditRecord) -> None:
        """Append one validated AuditRecord as a JSON line."""
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        line = record.model_dump_json() + "\n"
        with self._log_path.open("a", encoding="utf-8") as fh:
            fh.write(line)

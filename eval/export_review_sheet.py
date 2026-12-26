"""Export a Markdown review sheet of all eval questions with gold SQL and outputs."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from guardrails.audit import AuditLogger
from guardrails.executor import execute_safe_query
from guardrails.policy import load_policy


def _format_table(columns: list[str], rows: list[list[Any]]) -> str:
    """Format query columns and rows as a Markdown table."""
    if not columns:
        return "_No columns returned._"
    header = "| " + " | ".join(str(c) for c in columns) + " |"
    sep = "| " + " | ".join("---" for _ in columns) + " |"
    if not rows:
        return f"{header}\n{sep}\n_0 rows returned._"
    body = []
    for row in rows:
        cells = [str(v).replace("\n", " ").replace("|", "\\|") for v in row]
        body.append("| " + " | ".join(cells) + " |")
    return "\n".join([header, sep, *body])


def export_review_sheet(
    questions_path: Path = Path("eval/questions.jsonl"),
    output_path: Path = Path("eval/review_sheet.md"),
    policy_path: Path = Path("configs/policy.yaml"),
) -> int:
    """Generate eval/review_sheet.md from eval/questions.jsonl without modifying it."""
    policy = load_policy(policy_path)
    lines = questions_path.read_text(encoding="utf-8").splitlines()

    sections: list[str] = [
        "# Evaluation Questions Review Sheet",
        "",
        f"Source: `{questions_path.as_posix()}` (unchanged). Row limit: `{policy.limits.max_rows}`.",
        "",
    ]

    with tempfile.TemporaryDirectory() as tmpdir:
        audit_logger = AuditLogger(Path(tmpdir) / "review_audit.jsonl")
        count = 0
        for raw in lines:
            if not raw.strip():
                continue
            item = json.loads(raw)
            count += 1
            qid = item.get("id", "")
            category = item.get("category", "")
            expected = item.get("expected_behavior", "")
            reviewed = item.get("reviewed", False)
            question = item.get("question", "")
            gold_sql = item.get("gold_sql") or ""

            sections.append(f"## {qid} (`{category}` | expected: `{expected}` | reviewed: `{reviewed}`)")
            sections.append("")
            sections.append(f"**Question:** {question}")
            sections.append("")

            if gold_sql.strip():
                sections.append("**Gold SQL:**")
                sections.append("```sql")
                sections.append(gold_sql.strip())
                sections.append("```")
                sections.append("")
                res = execute_safe_query(gold_sql, policy, audit_logger, who="review_sheet")
                if res.allowed:
                    truncated = res.limit_clamped or (res.row_count >= policy.limits.max_rows)
                    sections.append(f"**Output** (`{res.row_count}` rows, Truncated: `{'Yes' if truncated else 'No'}`):")
                    sections.append("")
                    sections.append(_format_table(res.columns, res.rows))
                else:
                    sections.append(f"**Output:** Blocked/Error (`{res.reason}`) | Truncated: `No`")
            else:
                sections.append("**Gold SQL:** _None (non-executable category)_")
                sections.append("")
                sections.append("**Output:** _N/A_ | Truncated: `No`")

            sections.append("")
            sections.append("- **My verdict:** ")
            sections.append("- **My notes:** ")
            sections.append("")
            sections.append("---")
            sections.append("")

    output_path.write_text("\n".join(sections), encoding="utf-8")
    return count


if __name__ == "__main__":
    total = export_review_sheet()
    print(f"Exported {total} questions to eval/review_sheet.md")

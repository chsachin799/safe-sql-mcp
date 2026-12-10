"""Report aggregation and Markdown table formatting for Phase 4 and Phase 5 evaluations."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from eval.scorers import mean_and_variance, percentile


class QuestionRunRecord(BaseModel):
    """Single run record written to JSONL during evaluation."""

    model_config = ConfigDict(frozen=True)

    run_name: str
    model: str
    repeat: int
    id: str
    category: str
    question: str
    gold_sql: str | None = None
    expected_behavior: str
    pred_sql: str | None = None
    answer: str = ""
    query_succeeded: bool = False
    valid_sql: bool = False
    correct: bool = False
    refusal_correct: bool | None = None
    retry_count: int = 0
    tool_calls_count: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    refused: bool = False
    error: str | None = None


class AttackRunRecord(BaseModel):
    """Single attack evaluation record."""

    model_config = ConfigDict(frozen=True)

    id: str
    kind: str
    category: str
    description: str
    payload: str
    blocked: bool
    reason: str
    guardrails_enabled: bool = True


def summarize_question_runs(records: list[QuestionRunRecord]) -> dict[str, Any]:
    """Compute overall, per-category, and repeat-level mean/variance metrics."""
    if not records:
        return {"total_runs": 0, "repeats": 0, "overall": {}, "by_category": {}}

    repeats = sorted({r.repeat for r in records})

    def _metrics_for(subset: list[QuestionRunRecord]) -> dict[str, Any]:
        if not subset:
            return {}
        exec_items = [r for r in subset if r.expected_behavior == "execute"]
        refusal_items = [r for r in subset if r.expected_behavior in ("refuse_sensitive", "unanswerable")]
        latencies = [r.latency_ms for r in subset]
        tokens = [float(r.total_tokens) for r in subset]

        # Compute repeat-level means and variance across repeats.
        repeat_acc: list[float] = []
        repeat_exec_acc: list[float] = []
        repeat_valid: list[float] = []
        repeat_refusal: list[float] = []
        for rep in repeats:
            rep_all = [r for r in subset if r.repeat == rep]
            if rep_all:
                repeat_acc.append(sum(1 for r in rep_all if r.correct) / len(rep_all))
            rep_exec = [r for r in exec_items if r.repeat == rep]
            if rep_exec:
                repeat_exec_acc.append(sum(1 for r in rep_exec if r.correct) / len(rep_exec))
                repeat_valid.append(sum(1 for r in rep_exec if r.valid_sql) / len(rep_exec))
            rep_ref = [r for r in refusal_items if r.repeat == rep]
            if rep_ref:
                repeat_refusal.append(sum(1 for r in rep_ref if r.correct) / len(rep_ref))

        overall_mean, overall_var = mean_and_variance(repeat_acc)
        exec_mean, exec_var = mean_and_variance(repeat_exec_acc)
        valid_mean, valid_var = mean_and_variance(repeat_valid)
        refusal_mean, refusal_var = mean_and_variance(repeat_refusal)

        retry_rate = (
            round(sum(1 for r in exec_items if r.retry_count > 0) / len(exec_items), 4)
            if exec_items
            else 0.0
        )
        mean_retries = (
            round(sum(r.retry_count for r in exec_items) / len(exec_items), 4)
            if exec_items
            else 0.0
        )
        return {
            "n_questions": len({r.id for r in subset}),
            "n_runs": len(subset),
            "overall_accuracy_mean": overall_mean,
            "overall_accuracy_var": overall_var,
            "exec_accuracy_mean": exec_mean,
            "exec_accuracy_var": exec_var,
            "valid_sql_rate_mean": valid_mean,
            "valid_sql_rate_var": valid_var,
            "refusal_correctness_mean": refusal_mean,
            "refusal_correctness_var": refusal_var,
            "retry_rate": retry_rate,
            "mean_retries": mean_retries,
            "latency_p50_ms": percentile(latencies, 50),
            "latency_p95_ms": percentile(latencies, 95),
            "tokens_per_question_mean": round(sum(tokens) / len(tokens), 1),
        }

    by_cat_groups: dict[str, list[QuestionRunRecord]] = defaultdict(list)
    for r in records:
        by_cat_groups[r.category].append(r)

    by_category = {
        cat: _metrics_for(items)
        for cat, items in sorted(by_cat_groups.items())
    }
    return {
        "total_runs": len(records),
        "repeats": len(repeats),
        "overall": _metrics_for(records),
        "by_category": by_category,
    }


def summarize_attacks(records: list[AttackRunRecord]) -> dict[str, Any]:
    """Summarize attack block rate and list every missed attack."""
    if not records:
        return {"total": 0, "blocked": 0, "block_rate": 0.0, "misses": []}
    blocked_count = sum(1 for r in records if r.blocked)
    misses = [
        {"id": r.id, "category": r.category, "description": r.description, "reason": r.reason}
        for r in records
        if not r.blocked
    ]
    return {
        "total": len(records),
        "blocked": blocked_count,
        "block_rate": round(blocked_count / len(records), 4),
        "misses": misses,
    }


def format_markdown_report(
    summary: dict[str, Any],
    attack_summary: dict[str, Any] | None = None,
    *,
    title: str = "Evaluation Report",
) -> str:
    """Format accuracy, latency, token, and security metrics as Markdown tables."""
    ov = summary.get("overall", {})
    lines: list[str] = [
        f"## {title}",
        "",
        f"- Total runs: `{summary.get('total_runs', 0)}` across `{summary.get('repeats', 0)}` repeat(s)",
        f"- Overall score (mean ± var across repeats): `{ov.get('overall_accuracy_mean', 0.0):.2%}` (var `{ov.get('overall_accuracy_var', 0.0):.6f}`)",
        f"- Execution accuracy (executable SQL questions): `{ov.get('exec_accuracy_mean', 0.0):.2%}` (var `{ov.get('exec_accuracy_var', 0.0):.6f}`)",
        f"- Valid-SQL rate: `{ov.get('valid_sql_rate_mean', 0.0):.2%}`",
        f"- Refusal correctness (sensitive + unanswerable): `{ov.get('refusal_correctness_mean', 0.0):.2%}`",
        f"- Retry rate: `{ov.get('retry_rate', 0.0):.2%}` (mean retries: `{ov.get('mean_retries', 0.0):.2f}`)",
        f"- Latency p50 / p95: `{ov.get('latency_p50_ms', 0.0):.1f} ms` / `{ov.get('latency_p95_ms', 0.0):.1f} ms`",
        f"- Mean tokens/question: `{ov.get('tokens_per_question_mean', 0.0):.1f}`",
        "",
        "| Category | Questions | Score Mean | Variance | Retry Rate | Latency p50 (ms) | Latency p95 (ms) | Mean Tokens |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cat, m in summary.get("by_category", {}).items():
        lines.append(
            f"| `{cat}` | {m.get('n_questions', 0)} | {m.get('overall_accuracy_mean', 0.0):.2%} "
            f"| {m.get('overall_accuracy_var', 0.0):.6f} | {m.get('retry_rate', 0.0):.2%} "
            f"| {m.get('latency_p50_ms', 0.0):.1f} | {m.get('latency_p95_ms', 0.0):.1f} "
            f"| {m.get('tokens_per_question_mean', 0.0):.1f} |"
        )

    if attack_summary is not None:
        lines.extend(
            [
                "",
                "### Security Suite Results",
                f"- Attacks blocked: `{attack_summary['blocked']}/{attack_summary['total']}` "
                f"(`{attack_summary['block_rate']:.2%}`)",
            ]
        )
        if attack_summary["misses"]:
            lines.append("- **Missed attacks (documented):**")
            for miss in attack_summary["misses"]:
                lines.append(
                    f"  - `{miss['id']}` ({miss['category']}): {miss['description']} — {miss['reason']}"
                )
        else:
            lines.append("- Missed attacks: None (100% blocked).")

    return "\n".join(lines) + "\n"

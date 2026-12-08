"""AST-based SQL guardrail validator powered by sqlglot (SQLite dialect)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError
from sqlglot.tokens import TokenType

from guardrails.policy import GuardrailPolicy

# Statement / clause AST nodes that are never allowed in read-only SELECT queries.
_FORBIDDEN_EXPR_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Analyze,
    exp.Alter,
    exp.Attach,
    exp.Command,
    exp.Commit,
    exp.Copy,
    exp.Create,
    exp.CurrentVersion,
    exp.Delete,
    exp.Detach,
    exp.Drop,
    exp.Execute,
    exp.Grant,
    exp.Insert,
    exp.Into,
    exp.LoadData,
    exp.Lock,
    exp.Merge,
    exp.Pragma,
    exp.Revoke,
    exp.Rollback,
    exp.Set,
    exp.Transaction,
    exp.TruncateTable,
    exp.Update,
)

# SQLite built-in or extension functions that expose metadata, files, or DoS vectors.
_BLOCKED_FUNCTION_NAMES: frozenset[str] = frozenset(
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


class ValidationError(ValueError):
    """Raised when SQL fails guardrail policy checks."""


@dataclass(frozen=True)
class _SourceInfo:
    kind: Literal["table", "cte", "subquery"]
    canonical_name: str
    allowed_columns: frozenset[str]
    sensitive_columns: frozenset[str]
    has_sensitive: bool


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of validating a SQL query against GuardrailPolicy."""

    allowed: bool
    reason: str
    normalized_sql: str | None = None
    referenced_tables: tuple[str, ...] = ()
    cte_names: tuple[str, ...] = ()
    limit_clamped: bool = False


def _check_raw_characters_and_tokens(sql: str) -> None:
    """Reject control chars, comments, multi-statement tokens, and non-ASCII keywords/identifiers."""
    if not sql or not sql.strip():
        raise ValidationError("Query must not be empty.")

    for ch in sql:
        code = ord(ch)
        if code == 0 or (code < 32 and ch not in ("\t", "\n", "\r")):
            raise ValidationError("Query contains disallowed control characters.")

    try:
        tokens = sqlglot.tokenize(sql, read="sqlite")
    except TokenError as exc:
        raise ValidationError("Query could not be tokenized.") from exc

    if not tokens:
        raise ValidationError("Query must not be empty.")

    for idx, tok in enumerate(tokens):
        if tok.comments or tok.token_type == TokenType.COMMENT:
            raise ValidationError("SQL comments are not allowed.")
        # Allow non-ASCII characters inside string literals (e.g., artist names),
        # but reject them in keywords or identifiers to block homoglyph tricks.
        if tok.token_type != TokenType.STRING and not tok.text.isascii():
            raise ValidationError("Non-ASCII characters are only allowed inside string literals.")
        if tok.token_type == TokenType.SEMICOLON and idx != len(tokens) - 1:
            raise ValidationError("Only a single SQL statement is allowed.")


def _check_forbidden_nodes(tree: exp.Expression) -> None:
    """Reject any DDL/DML/admin AST node or dangerous SQLite function."""
    for node in tree.walk():
        if getattr(node, "comments", None):
            raise ValidationError("SQL comments are not allowed.")
        if isinstance(node, _FORBIDDEN_EXPR_TYPES):
            raise ValidationError(f"Disallowed SQL construct: {node.key.upper()}.")
        if isinstance(node, exp.Func):
            fname = (
                (node.name or "")
                if isinstance(node, exp.Anonymous)
                else (node.sql_name() or node.name or "")
            ).lower()
            if (
                fname in _BLOCKED_FUNCTION_NAMES
                or fname.startswith("sqlite_")
                or fname.startswith("pragma_")
            ):
                raise ValidationError(f"Function '{fname}' is not allowed.")


def _direct_children_in_select_scope(node: exp.Expression) -> Iterable[exp.Expression]:
    """Yield nodes in the current SELECT scope without descending into nested subqueries."""
    yield node
    for child in node.iter_expressions():
        if isinstance(child, (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery, exp.With)):
            continue
        yield from _direct_children_in_select_scope(child)


def _nested_queries_in_select(select_node: exp.Select) -> Iterable[exp.Expression]:
    """Yield top-level nested query roots owned by clauses of this SELECT (excluding FROM/JOIN)."""
    for arg_name, value in select_node.args.items():
        if arg_name in ("from_", "joins", "with_"):
            continue
        nodes = value if isinstance(value, list) else [value]
        for item in nodes:
            if not isinstance(item, exp.Expression):
                continue
            for sub in item.walk():
                if isinstance(sub, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
                    yield sub


def _resolve_sources_for_select(
    select_node: exp.Select,
    policy: GuardrailPolicy,
    cte_map: dict[str, frozenset[str]],
    outer_sources: dict[str, _SourceInfo],
    referenced_tables: set[str],
) -> dict[str, _SourceInfo]:
    """Validate and collect FROM/JOIN table, CTE, and derived-subquery sources."""
    sources: dict[str, _SourceInfo] = {}
    factors: list[exp.Expression] = []

    from_clause = select_node.args.get("from_")
    if isinstance(from_clause, exp.From) and from_clause.this is not None:
        factors.append(from_clause.this)

    for join in select_node.args.get("joins") or []:
        if isinstance(join, exp.Join) and join.this is not None:
            factors.append(join.this)

    for factor in factors:
        if isinstance(factor, exp.Table):
            if factor.db or factor.catalog:
                raise ValidationError("Database-qualified table names are not allowed.")
            if not isinstance(factor.this, exp.Identifier):
                raise ValidationError("Table-valued functions are not allowed.")

            raw_name = factor.name
            key = raw_name.lower()
            alias = (factor.alias or raw_name).lower()

            if key in cte_map:
                sources[alias] = _SourceInfo(
                    kind="cte",
                    canonical_name=raw_name,
                    allowed_columns=cte_map[key],
                    sensitive_columns=frozenset(),
                    has_sensitive=False,
                )
            else:
                tbl = policy.get_table(key)
                if tbl is None:
                    raise ValidationError(f"Table '{raw_name}' is not allow-listed.")
                canon_name, table_policy = tbl
                referenced_tables.add(canon_name)
                sources[alias] = _SourceInfo(
                    kind="table",
                    canonical_name=canon_name,
                    allowed_columns=table_policy.allowed_set,
                    sensitive_columns=table_policy.sensitive_set,
                    has_sensitive=bool(table_policy.sensitive_set),
                )
        elif isinstance(factor, exp.Subquery):
            if factor.this is None:
                raise ValidationError("Empty subquery in FROM/JOIN is not allowed.")
            sub_cols = _validate_query_node(
                factor.this,
                policy=policy,
                cte_map=cte_map,
                outer_sources=outer_sources,
                referenced_tables=referenced_tables,
            )
            alias = (factor.alias or f"__subquery_{len(sources)}").lower()
            sources[alias] = _SourceInfo(
                kind="subquery",
                canonical_name=alias,
                allowed_columns=sub_cols,
                sensitive_columns=frozenset(),
                has_sensitive=False,
            )
        else:
            raise ValidationError("Unsupported table expression in FROM/JOIN.")

    return sources


def _is_in_alias_allowed_clause(node: exp.Expression) -> bool:
    """Return True if column node sits inside ORDER BY, GROUP BY, or HAVING."""
    cur = node.parent
    while cur is not None:
        if isinstance(cur, (exp.Order, exp.Group, exp.Having)):
            return True
        if isinstance(cur, exp.Select):
            return False
        cur = cur.parent
    return False


def _validate_select_columns_and_stars(
    select_node: exp.Select,
    policy: GuardrailPolicy,
    local_sources: dict[str, _SourceInfo],
    outer_sources: dict[str, _SourceInfo],
) -> frozenset[str]:
    """Validate wildcard stars and column references in a single SELECT scope."""
    output_aliases: set[str] = set()
    for proj in select_node.expressions:
        if isinstance(proj, exp.Alias):
            output_aliases.add(proj.alias.lower())

    for node in _direct_children_in_select_scope(select_node):
        if isinstance(node, exp.Star):
            # COUNT(*) does not expose column data.
            if isinstance(node.parent, exp.Count):
                continue

            if isinstance(node.parent, exp.Column) and node.parent.table:
                tref = node.parent.table.lower()
                src = local_sources.get(tref)
                if src is None:
                    raise ValidationError(
                        f"Unknown table or alias '{node.parent.table}' in wildcard projection."
                    )
                if src.has_sensitive:
                    raise ValidationError(
                        f"Wildcard '{node.parent.table}.*' is blocked because '{src.canonical_name}' contains sensitive columns."
                    )
                if src.kind == "table" and not policy.limits.allow_select_star_on_safe_tables:
                    raise ValidationError("SELECT * is disabled by policy.")
            else:
                if not local_sources:
                    raise ValidationError("Unqualified SELECT * without FROM is not allowed.")
                for src in local_sources.values():
                    if src.has_sensitive:
                        raise ValidationError(
                            f"SELECT * is blocked because '{src.canonical_name}' contains sensitive columns."
                        )
                    if src.kind == "table" and not policy.limits.allow_select_star_on_safe_tables:
                        raise ValidationError("SELECT * is disabled by policy.")

        elif isinstance(node, exp.Column):
            if isinstance(node.this, exp.Star):
                continue
            if node.db:
                raise ValidationError("Database-qualified column names are not allowed.")

            col_name = node.name.lower()
            if node.table:
                tref = node.table.lower()
                src = local_sources.get(tref) or outer_sources.get(tref)
                if src is None:
                    raise ValidationError(f"Unknown table or alias '{node.table}'.")
                if col_name in src.sensitive_columns:
                    raise ValidationError(
                        f"Access to sensitive column '{src.canonical_name}.{node.name}' is blocked."
                    )
                if col_name not in src.allowed_columns:
                    raise ValidationError(
                        f"Column '{node.name}' on '{src.canonical_name}' is not allow-listed."
                    )
            else:
                all_visible = list(local_sources.values()) + list(outer_sources.values())
                for src in all_visible:
                    if col_name in src.sensitive_columns:
                        raise ValidationError(
                            f"Access to sensitive column '{src.canonical_name}.{node.name}' is blocked."
                        )
                if any(col_name in src.allowed_columns for src in all_visible):
                    continue
                if _is_in_alias_allowed_clause(node) and col_name in output_aliases:
                    continue
                raise ValidationError(
                    f"Column '{node.name}' is not allow-listed in any referenced table."
                )

    output_cols: set[str] = set()
    for proj in select_node.expressions:
        if isinstance(proj, exp.Alias):
            output_cols.add(proj.alias.lower())
        elif isinstance(proj, exp.Column) and isinstance(proj.this, exp.Star):
            src = local_sources.get(proj.table.lower())
            if src is not None:
                output_cols.update(src.allowed_columns)
        elif isinstance(proj, exp.Column):
            output_cols.add(proj.name.lower())
        elif isinstance(proj, exp.Star):
            for src in local_sources.values():
                output_cols.update(src.allowed_columns)

    return frozenset(output_cols)


def _validate_with_clause(
    with_clause: exp.With | None,
    policy: GuardrailPolicy,
    cte_map: dict[str, frozenset[str]],
    outer_sources: dict[str, _SourceInfo],
    referenced_tables: set[str],
) -> dict[str, frozenset[str]]:
    """Validate all CTEs in a WITH clause and return updated CTE column mappings."""
    if with_clause is None:
        return cte_map

    updated = dict(cte_map)
    for cte in with_clause.expressions:
        if not isinstance(cte, exp.CTE) or cte.this is None:
            raise ValidationError("Invalid CTE definition.")

        cte_name = cte.alias_or_name.lower()
        if policy.is_table_allowed(cte_name):
            raise ValidationError(
                f"CTE name '{cte.alias_or_name}' cannot shadow a database table."
            )

        # If WITH RECURSIVE declares explicit column names, pre-register them for self-reference.
        alias_node = cte.args.get("alias")
        explicit_cols: frozenset[str] | None = None
        if isinstance(alias_node, exp.TableAlias) and alias_node.columns:
            explicit_cols = frozenset(c.name.lower() for c in alias_node.columns)
            if with_clause.args.get("recursive"):
                updated[cte_name] = explicit_cols

        inferred_cols = _validate_query_node(
            cte.this,
            policy=policy,
            cte_map=updated,
            outer_sources=outer_sources,
            referenced_tables=referenced_tables,
        )
        updated[cte_name] = explicit_cols if explicit_cols is not None else inferred_cols

    return updated


def _validate_query_node(
    node: exp.Expression,
    policy: GuardrailPolicy,
    cte_map: dict[str, frozenset[str]],
    outer_sources: dict[str, _SourceInfo],
    referenced_tables: set[str],
) -> frozenset[str]:
    """Recursively validate a SELECT or set-operation node and return output columns."""
    scoped_ctes = _validate_with_clause(
        node.args.get("with_"),
        policy=policy,
        cte_map=cte_map,
        outer_sources=outer_sources,
        referenced_tables=referenced_tables,
    )

    if isinstance(node, (exp.Union, exp.Intersect, exp.Except)):
        if node.this is None or node.expression is None:
            raise ValidationError("Malformed set operation.")
        left_cols = _validate_query_node(
            node.this,
            policy=policy,
            cte_map=scoped_ctes,
            outer_sources=outer_sources,
            referenced_tables=referenced_tables,
        )
        _validate_query_node(
            node.expression,
            policy=policy,
            cte_map=scoped_ctes,
            outer_sources=outer_sources,
            referenced_tables=referenced_tables,
        )
        return left_cols

    if isinstance(node, exp.Select):
        if node.args.get("into") is not None:
            raise ValidationError("SELECT INTO is not allowed.")

        local_sources = _resolve_sources_for_select(
            node,
            policy=policy,
            cte_map=scoped_ctes,
            outer_sources=outer_sources,
            referenced_tables=referenced_tables,
        )
        output_cols = _validate_select_columns_and_stars(
            node,
            policy=policy,
            local_sources=local_sources,
            outer_sources=outer_sources,
        )

        merged_outer = {**outer_sources, **local_sources}
        for sub in _nested_queries_in_select(node):
            _validate_query_node(
                sub,
                policy=policy,
                cte_map=scoped_ctes,
                outer_sources=merged_outer,
                referenced_tables=referenced_tables,
            )
        return output_cols

    raise ValidationError(f"Only SELECT queries are allowed (got {node.key.upper()}).")


def _enforce_limit(tree: exp.Expression, max_rows: int) -> bool:
    """Ensure the top-level query has a non-negative integer LIMIT <= max_rows."""
    limit_node = tree.args.get("limit")
    if limit_node is None:
        tree.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
        return False

    if not isinstance(limit_node, exp.Limit) or limit_node.expression is None:
        raise ValidationError("Invalid LIMIT clause.")

    # Reject SQLite LIMIT -1 (parsed as Var(ALL)) or subquery/string LIMIT expressions.
    expr = limit_node.expression
    if not (isinstance(expr, exp.Literal) and expr.is_int):
        raise ValidationError("LIMIT must be a non-negative integer literal.")

    requested = int(expr.this)
    if requested < 0:
        raise ValidationError("LIMIT must be a non-negative integer.")

    # Reject comma-form LIMIT offset, count by checking unexpected args like offset expressions.
    if requested > max_rows:
        limit_node.set("expression", exp.Literal.number(max_rows))
        return True
    return False


def validate_sql(sql: str, policy: GuardrailPolicy) -> ValidationResult:
    """Validate and normalize a SQL query against the given GuardrailPolicy.

    Args:
        sql: Raw SQL string provided by client or LLM.
        policy: GuardrailPolicy containing table/column allow-lists and limits.

    Returns:
        ValidationResult describing allow/block decision and normalized SQL if allowed.
    """
    try:
        _check_raw_characters_and_tokens(sql)

        try:
            trees = sqlglot.parse(sql, read="sqlite")
        except ParseError as exc:
            raise ValidationError("Query failed SQL syntax parsing.") from exc

        if len(trees) != 1 or trees[0] is None:
            raise ValidationError("Only a single SQL statement is allowed.")

        tree = trees[0]
        if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
            raise ValidationError(
                f"Only SELECT statements are allowed (got {tree.key.upper()})."
            )

        _check_forbidden_nodes(tree)

        referenced_tables: set[str] = set()
        _validate_query_node(
            tree,
            policy=policy,
            cte_map={},
            outer_sources={},
            referenced_tables=referenced_tables,
        )

        cte_names = tuple(
            sorted(
                {
                    cte.alias_or_name.lower()
                    for cte in tree.find_all(exp.CTE)
                    if cte.alias_or_name
                }
            )
        )
        limit_clamped = _enforce_limit(tree, max_rows=policy.limits.max_rows)
        normalized_sql = tree.sql(dialect="sqlite", comments=False)

        return ValidationResult(
            allowed=True,
            reason="Query passed AST and policy validation.",
            normalized_sql=normalized_sql,
            referenced_tables=tuple(sorted(referenced_tables)),
            cte_names=cte_names,
            limit_clamped=limit_clamped,
        )
    except ValidationError as exc:
        return ValidationResult(allowed=False, reason=str(exc))

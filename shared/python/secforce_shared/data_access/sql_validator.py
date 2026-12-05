"""Read-only SQL validation.

Every analytical query (catalog, playbook, relationship implementation, LLM-generated or ad hoc)
passes through `validate_sql` before it reaches a data provider.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = tuple(
    t
    for t in (
        getattr(exp, n, None)
        for n in (
            "Insert", "Update", "Delete", "Drop", "Create", "Alter", "AlterTable", "Merge", "Command", "Copy",
            "Into", "Lock", "TruncateTable", "Grant", "Revoke", "Set", "Transaction", "Commit", "Rollback",
            "LoadData", "Use", "Pragma", "Analyze", "Kill",
        )
    )
    if isinstance(t, type)
)

FORBIDDEN_FUNCTIONS = {
    "pg_sleep", "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_stat_file", "lo_import", "lo_export",
    "dblink", "dblink_exec", "set_config", "pg_terminate_backend", "pg_cancel_backend", "pg_reload_conf",
    "current_setting", "query_to_xml", "pg_advisory_lock", "txid_current", "nextval", "setval",
}


@dataclass
class ValidationResult:
    ok: bool
    sql: str
    errors: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)

    def raise_for_errors(self) -> None:
        if not self.ok:
            raise SQLValidationError("; ".join(self.errors))


class SQLValidationError(ValueError):
    pass


def _table_fqn(t: exp.Table, default_schema: str) -> str:
    schema = t.db or default_schema
    return f"{schema}.{t.name}".lower()


def validate_sql(
    sql: str,
    allowlist: dict[str, set[str]],
    default_schema: str = "secdata",
    dialect: str = "postgres",
) -> ValidationResult:
    """Validate that `sql` is a single read-only SELECT over allowlisted tables/columns.

    allowlist maps schema-qualified table names to their allowed column names.
    """
    sql = (sql or "").strip().rstrip(";").strip()
    res = ValidationResult(ok=False, sql=sql)
    if not sql:
        res.errors.append("Query is empty")
        return res
    try:
        statements = sqlglot.parse(sql, read=dialect)
    except sqlglot.errors.ParseError as e:  # type: ignore[attr-defined]
        res.errors.append(f"SQL could not be parsed: {str(e).splitlines()[0]}")
        return res
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        res.errors.append("Exactly one statement is allowed")
        return res
    root = statements[0]
    if not isinstance(root, (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)):
        res.errors.append(f"Only SELECT queries are allowed (got {root.key.upper()})")
        return res

    for node in root.walk():
        if FORBIDDEN_NODES and isinstance(node, FORBIDDEN_NODES):
            res.errors.append(f"Forbidden operation: {node.key.upper()}")
        if isinstance(node, exp.Func):
            fname = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if fname in FORBIDDEN_FUNCTIONS:
                res.errors.append(f"Forbidden function: {fname}")

    cte_names = {c.alias_or_name.lower() for c in root.find_all(exp.CTE)}
    alias_to_table: dict[str, str] = {}
    tables: set[str] = set()
    for t in root.find_all(exp.Table):
        if not t.name:
            continue
        if not t.db and t.name.lower() in cte_names:
            continue
        if t.find_ancestor(exp.Func) is not None and isinstance(t.parent, exp.Func):
            continue  # e.g. generate_series as table function
        fqn = _table_fqn(t, default_schema)
        tables.add(fqn)
        alias_to_table[(t.alias or t.name).lower()] = fqn
        if fqn not in allowlist:
            res.errors.append(f"Table not allowed: {fqn}")

    # Column checks
    output_aliases = {a.alias.lower() for a in root.find_all(exp.Alias) if a.alias}
    for ta in root.find_all(exp.TableAlias):
        for col in ta.columns:
            output_aliases.add(col.name.lower())
    referenced_cols: set[str] = set()
    all_allowed_cols = set().union(*[allowlist[t] for t in tables if t in allowlist]) if tables else set()
    for col in root.find_all(exp.Column):
        name = col.name.lower()
        if not name or name == "*":
            continue
        qualifier = col.table.lower() if col.table else ""
        if qualifier:
            fqn = alias_to_table.get(qualifier)
            if fqn is None:
                continue  # subquery / CTE alias: inner query is validated on its own nodes
            referenced_cols.add(f"{fqn}.{name}")
            if fqn in allowlist and name not in allowlist[fqn]:
                res.errors.append(f"Column not allowed: {qualifier}.{name}")
        else:
            if name in output_aliases or name in all_allowed_cols or not tables:
                continue
            if name in cte_names:
                continue
            res.errors.append(f"Unknown or disallowed column: {name}")

    res.tables = sorted(tables)
    res.columns = sorted(referenced_cols)
    res.errors = list(dict.fromkeys(res.errors))
    res.ok = not res.errors
    return res

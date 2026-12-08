"""Last-resort SQL: one validated read-only SELECT, for what no metric or dataset query can express.

The caller states why (the reason is written to the query log). The statement is validated and allowlisted by the
QueryExecutor, refused when it reads a dataset the role may not see, capped in rows, and restricted columns are masked.
"""
from __future__ import annotations

import logging
from typing import Any

from secforce_shared.datasets import catalog
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.data_access.sql_validator import SQLValidationError
from secforce_shared.ontology.service import OntologyService

log = logging.getLogger(__name__)

ROW_CAP = 200
MIN_REASON = 10


class SQLRefused(ValueError):
    pass


def run(onto: OntologyService, ex: QueryExecutor, policy: dict[str, Any], sql: str, reason: str, *, caller: str = "api") -> dict[str, Any]:
    reason = (reason or "").strip()
    if len(reason) < MIN_REASON:
        raise SQLRefused("SQL is the last resort: give a `reason` saying what the dataset and metric queries could not express")
    if policy.get("allow_adhoc_sql") is False:
        raise SQLRefused("policy does not allow ad-hoc SQL for this role")
    v = ex.validate(sql or "")
    if not v.ok:
        raise SQLRefused("SQL rejected: " + "; ".join(v.errors))
    by_table = {e.source_table: e for e in onto.entities() if e.source_table}
    denied = [by_table[tb].key for tb in v.tables if tb in by_table and catalog.visible(onto, policy, by_table[tb].key) is None]
    if denied:
        raise SQLRefused(f"policy denies reading {', '.join(sorted(denied))}")
    cap = min(ROW_CAP, int(policy.get("max_rows") or ROW_CAP))
    try:
        res = ex.run(v.sql, {}, purpose=f"Last-resort SQL ({caller}): {reason[:200]}", max_rows=cap)
    except SQLValidationError as e:
        raise SQLRefused(str(e)) from None
    except Exception as e:
        raise SQLRefused(f"query failed: {str(getattr(e, 'orig', None) or e).splitlines()[0][:300]}") from None
    masked: set[str] = set()
    for tb in v.tables:
        if tb in by_table:
            masked |= catalog.denied_attributes(policy, by_table[tb].key)
    rows = [{k: ("•••" if k in masked else val) for k, val in r.items()} for r in res.rows] if masked else res.rows
    log.info("Last-resort SQL used by %s: %s", caller, reason[:200])
    return {"last_resort": True, "reason": reason, "sql": v.sql, "tables": v.tables, "columns": res.columns, "rows": rows,
            "row_count": res.row_count, "truncated": res.truncated, "masked_columns": sorted(masked & set(res.columns))}

"""Deterministic evaluation of security context conditions against the data.

Three-valued logic, encoded per record as 2 = true, 1 = unknown, 0 = false, so that `any` is the maximum and `all`
the minimum of its rules:

* A rule on an attribute the ontology does not have is **unavailable**. In an `any` group it is left out (the result
  rests on the criteria that can be checked, and is marked partial); in an `all` group it makes the result unknown,
  because the condition cannot be confirmed. Either way it is reported as missing data, never assumed.
* A record whose value is null is **unknown** for that rule.

Records are read with validated, read-only SQL from the entity's ontology source table; related records are found
through the ontology relationship between the two entities.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from secforce_agent.context.items import ContextItem
from secforce_shared import security_context as sc
from secforce_shared.data_access.sql_validator import SQLValidationError

TRUE, UNKNOWN, FALSE = 2, 1, 0
ROW_CAP = 50000


class Unavailable(Exception):
    """A rule cannot be evaluated with the data model (missing attribute, entity, relationship, definition or metric)."""


@dataclass
class EvalResult:
    item: ContextItem
    entity: str | None
    values: pd.Series | None  # per record id: 2 / 1 / 0; None when the entity's data is not available at all
    available_values: pd.Series | None = None  # the same, ignoring unavailable rules (what "the checkable part" says)
    unavailable: list[str] = field(default_factory=list)
    rules: list[tuple[str, pd.Series | None]] = field(default_factory=list)  # top-level rules: text and values
    estate: dict[str, Any] | None = None
    error: str | None = None

    @property
    def entity_available(self) -> bool:
        return self.values is not None

    @property
    def partial(self) -> bool:
        return bool(self.unavailable)

    def ids(self, value: int = TRUE) -> list[str]:
        if self.values is None:
            return []
        return list(self.values.index[self.values == value])

    def counts(self) -> dict[str, int]:
        if self.values is None:
            return {"true": 0, "false": 0, "unknown": 0, "total": 0}
        v = self.values
        return {"true": int((v == TRUE).sum()), "false": int((v == FALSE).sum()), "unknown": int((v == UNKNOWN).sum()), "total": int(len(v))}

    def potential_ids(self) -> list[str]:
        """Records that meet every condition that can be checked, but whose result is unknown (not confirmed)."""
        if self.values is None or self.available_values is None:
            return []
        return list(self.values.index[(self.values == UNKNOWN) & (self.available_values == TRUE)])

    def basis(self, rid: str) -> list[str]:
        """The top-level rules that hold for one record (why it is classified)."""
        return [t for t, s in self.rules if s is not None and rid in s.index and s.loc[rid] == TRUE]

    def value(self, rid: str) -> int | None:
        if self.values is None or rid not in self.values.index:
            return None
        return int(self.values.loc[rid])


class ContextEvaluator:
    """Evaluates definitions for one request. Caches entity data, relationships and classifications."""

    def __init__(self, executor, ontology, items: list[ContextItem], as_of: date, metrics: dict[str, pd.DataFrame] | None = None) -> None:
        self.ex = executor
        self.onto = ontology
        self.items = items
        self.by_label = {i.label: i for i in items if i.label}
        self.as_of = as_of
        self.as_of_ts = pd.Timestamp(as_of, tz="UTC") + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
        self.metrics = metrics or {}  # entity key -> DataFrame of per-record metrics (e.g. the application risk model)
        self._frames: dict[str, pd.DataFrame | None] = {}
        self._pairs: dict[tuple[str, str], pd.DataFrame | None] = {}
        self._results: dict[tuple[str, str], EvalResult] = {}
        self._stack: list[str] = []
        self.queries = 0

    # ------------------------------------------------------------------ data
    def frame(self, entity: str) -> pd.DataFrame | None:
        """All records of an entity, attributes as columns (index = primary key as text). None if it is not mapped/readable."""
        if entity in self._frames:
            return self._frames[entity]
        e = self.onto.entity(entity)
        df = None
        if e is not None and e.source_table and e.primary_key:
            attrs = [a for a in e.attributes if a.column_name]
            cols = ", ".join(f"t.{a.column_name} AS {a.name}" if a.name != a.column_name else f"t.{a.column_name}" for a in attrs)
            pk = next((a.name for a in attrs if a.column_name == e.primary_key), e.primary_key)
            try:
                res = self.ex.run(f"SELECT {cols} FROM {e.source_table} t", {}, purpose=f"Security context: load {e.name} records", max_rows=ROW_CAP)
                self.queries += 1
                df = pd.DataFrame(res.rows, columns=res.columns)
                if pk in df.columns:
                    df.index = df[pk].astype(str)
            except (SQLValidationError, Exception):  # not registered for analysis, or the table is missing
                df = None
        self._frames[entity] = df
        return df

    def attributes(self, entity: str) -> set[str] | None:
        e = self.onto.entity(entity)
        return {a.name for a in e.attributes} if e is not None else None

    def pairs(self, src: str, dst: str) -> pd.DataFrame | None:
        """Links between records of two entities (columns `src`, `dst`), through their ontology relationship."""
        key = (src, dst)
        if key in self._pairs:
            return self._pairs[key]
        out = None
        for r in self.onto.relationships(active_only=True):
            if {r.source_entity, r.target_entity} != {src, dst}:
                continue
            impl = self.onto.active_implementation(r)
            if impl is None:
                continue
            try:
                res = self.onto.execute_relationship(self.ex, r.key, limit=ROW_CAP, purpose=f"Security context: link {src} to {dst}")
                self.queries += 1
            except Exception:
                continue
            df = pd.DataFrame(res["rows"], columns=res["columns"])
            a, b = (impl.source_key, impl.target_key) if r.source_entity == src else (impl.target_key, impl.source_key)
            if a in df.columns and b in df.columns:
                out = pd.DataFrame({"src": df[a].astype(str), "dst": df[b].astype(str)}).dropna().drop_duplicates()
                break
        self._pairs[key] = out
        return out

    # ------------------------------------------------------------------ evaluation
    def evaluate(self, item: ContextItem, entity: str | None = None) -> EvalResult:
        ent = entity or item.entity
        ck = (item.key, ent or "")
        if ck in self._results:
            return self._results[ck]
        res = EvalResult(item=item, entity=ent, values=None)
        if not item.conditions or not ent:
            self._results[ck] = res
            return res
        if item.key in self._stack:
            res.error = "circular classification reference"
            return res
        self._stack.append(item.key)
        try:
            index = self._index(ent, item.conditions)
            if index is None:
                res.unavailable.append(f"{ent.replace('_', ' ')} data is not mapped in the ontology or not readable")
            else:
                vals, avail, unavailable, rules = self._group(item.conditions, ent, index, top=True)
                res.values, res.available_values, res.rules = vals, avail, rules
                res.unavailable = list(dict.fromkeys(unavailable))
                est = [r for r in sc.iter_rules(item.conditions) if "estate" in r]
                if est:
                    res.estate = self._estate_detail(est[0], ent)
        finally:
            self._stack.pop()
        self._results[ck] = res
        return res

    def classify(self, label: str, entity: str) -> EvalResult | None:
        it = self.by_label.get(label)
        if it is None:
            return None
        return self.evaluate(it, entity if it.entity is None else it.entity)

    def _index(self, ent: str, cond: dict[str, Any]) -> pd.Index | None:
        f = self.frame(ent)
        if f is not None:
            return f.index
        m = self.metrics.get(ent)
        if m is not None and all(sc.rule_kind(r) in ("metric", "estate") for r in sc.iter_rules(cond)):
            return pd.Index(m.index.astype(str))
        return None

    def _group(self, g: dict[str, Any], ent: str, index: pd.Index, top: bool = False):
        if "rules" not in g:
            g = {"match": "all", "rules": [g]}
        match = g.get("match", "all")
        parts, avail_parts, unavailable, rules = [], [], [], []
        for r in g.get("rules") or []:
            try:
                if "rules" in r:
                    v, av, un, _ = self._group(r, ent, index)
                    unavailable += un
                else:
                    v = self._rule(r, ent, index)
                    av = v
                parts.append(v)
                avail_parts.append(av)
                if top:
                    rules.append((sc.describe_rule(r), v))
            except Unavailable as e:
                unavailable.append(str(e))
                if top:
                    rules.append((sc.describe_rule(r), None))
                if match == "all":
                    parts.append(pd.Series(UNKNOWN, index=index, dtype="int8"))
        if not parts:
            vals = pd.Series(UNKNOWN, index=index, dtype="int8")
        else:
            stack = np.vstack([p.reindex(index).fillna(UNKNOWN).to_numpy(dtype="int8") for p in parts])
            vals = pd.Series(stack.max(axis=0) if match == "any" else stack.min(axis=0), index=index, dtype="int8")
        if avail_parts:
            astack = np.vstack([p.reindex(index).fillna(UNKNOWN).to_numpy(dtype="int8") for p in avail_parts])
            avail = pd.Series(astack.max(axis=0) if match == "any" else astack.min(axis=0), index=index, dtype="int8")
        else:
            avail = pd.Series(UNKNOWN, index=index, dtype="int8")
        return vals, avail, unavailable, rules

    def _rule(self, r: dict[str, Any], ent: str, index: pd.Index) -> pd.Series:
        kind = sc.rule_kind(r)
        if kind == "classification":
            target = r.get("entity") or ent
            sub = self.classify(r["classification"], target)
            if sub is None:
                raise Unavailable(f"no published definition establishes '{r['classification'].replace('_', ' ')}'")
            if sub.values is None:
                raise Unavailable("; ".join(sub.unavailable) or f"'{r['classification'].replace('_', ' ')}' cannot be evaluated")
            return self._lift(sub.values, sub.entity, ent, index)
        if kind == "attribute":
            target = r.get("entity") or ent
            attrs = self.attributes(target)
            if attrs is None:
                raise Unavailable(f"{target.replace('_', ' ')} is not in the ontology")
            if r["attribute"] not in attrs:
                raise Unavailable(f"{target}.{r['attribute']} is not recorded in the data")
            f = self.frame(target)
            if f is None:
                raise Unavailable(f"{target.replace('_', ' ')} data is not readable")
            vals = self._compare(f[r["attribute"]], r)
            return self._lift(vals, target, ent, index)
        if kind == "metric":
            return self._metric(r, ent, index)
        if kind == "estate":
            return self._estate(r, ent, index)
        raise Unavailable(f"unsupported rule {r}")

    def _lift(self, vals: pd.Series, src: str, dst: str, index: pd.Index) -> pd.Series:
        """Values of `src` records as values of `dst` records: true if any linked record is true (false if none linked)."""
        if src == dst:
            return vals.reindex(index).fillna(UNKNOWN).astype("int8")
        p = self.pairs(dst, src)
        if p is None:
            raise Unavailable(f"no ontology relationship links {dst.replace('_', ' ')} to {src.replace('_', ' ')}")
        linked = p.assign(v=p["dst"].map(vals)).dropna(subset=["v"])
        agg = linked.groupby("src")["v"].max()
        return agg.reindex(index).fillna(FALSE).astype("int8")

    def _compare(self, col: pd.Series, r: dict[str, Any]) -> pd.Series:
        op, val = r.get("operator"), r.get("value")
        out = pd.Series(UNKNOWN, index=col.index, dtype="int8")
        null = col.isna()
        if op == "is_null":
            return pd.Series(np.where(null, TRUE, FALSE), index=col.index, dtype="int8")
        if op == "not_null":
            return pd.Series(np.where(null, FALSE, TRUE), index=col.index, dtype="int8")
        c = col[~null]
        if op in ("eq", "neq", "in", "not_in", "contains"):
            s = c.astype(str).str.lower()
            vals = [str(x).lower() for x in (val if isinstance(val, list) else [val])]
            hit = {"eq": s == vals[0], "neq": s != vals[0], "in": s.isin(vals), "not_in": ~s.isin(vals),
                   "contains": s.str.contains(vals[0], regex=False)}[op]
        elif op in ("gt", "gte", "lt", "lte"):
            n = pd.to_numeric(c, errors="coerce")
            v = float(val)
            hit = {"gt": n > v, "gte": n >= v, "lt": n < v, "lte": n <= v}[op]
            hit = hit.where(n.notna(), other=np.nan)
        elif op in ("is_true", "is_false"):
            b = c.map(lambda x: x if isinstance(x, bool) else str(x).strip().lower() in ("true", "t", "1", "yes", "y"))
            hit = b if op == "is_true" else ~b.astype(bool)
        elif op in ("older_than_days", "before_as_of", "after_as_of"):
            ts = pd.to_datetime(c, utc=True, errors="coerce")
            if op == "older_than_days":
                hit = (self.as_of_ts - ts).dt.days > float(val)
            elif op == "before_as_of":
                hit = ts < self.as_of_ts
            else:
                hit = ts > self.as_of_ts
            hit = hit.where(ts.notna(), other=np.nan)
        else:
            raise Unavailable(f"unsupported operator '{op}'")
        hit = hit.astype("float")
        out.loc[hit.index[hit == 1]] = TRUE
        out.loc[hit.index[hit == 0]] = FALSE
        return out

    # ------------------------------------------------------------------ metrics (application-level guidance)
    def _metric_series(self, r: dict[str, Any], ent: str) -> pd.Series:
        if r.get("metric") == "count":
            child = None
            parts = []
            for lab in r.get("classifications") or []:
                it = self.by_label.get(lab)
                if it is None:
                    raise Unavailable(f"no published definition establishes '{lab.replace('_', ' ')}'")
                child = child or it.entity
                res = self.evaluate(it)
                if res.values is None:
                    raise Unavailable(f"'{lab.replace('_', ' ')}' cannot be evaluated: " + "; ".join(res.unavailable))
                parts.append(res.values == TRUE)
            both = pd.concat(parts, axis=1).all(axis=1)
            p = self.pairs(ent, child)
            if p is None:
                raise Unavailable(f"no ontology relationship links {ent} to {child}")
            hit = p[p["dst"].map(both).fillna(False).astype(bool)]
            base = self.metrics.get(ent)
            idx = base.index.astype(str) if base is not None else (self.frame(ent).index if self.frame(ent) is not None else pd.Index([]))
            return hit.groupby("src").size().reindex(idx).fillna(0)
        m = self.metrics.get(ent)
        if m is None or r["metric"] not in m.columns:
            raise Unavailable(f"metric '{r['metric']}' is not computed for {ent.replace('_', ' ')} in this analysis")
        s = m[r["metric"]].astype(float)
        s.index = s.index.astype(str)
        return s

    def _threshold(self, s: pd.Series, val: Any) -> float:
        if isinstance(val, str) and val in sc.METRIC_REFS:
            q = {"estate_median": 0.5, "estate_p75": 0.75, "estate_p90": 0.9}[val]
            return float(s.dropna().quantile(q)) if s.notna().any() else float("nan")
        return float(val)

    def _metric(self, r: dict[str, Any], ent: str, index: pd.Index) -> pd.Series:
        s = self._metric_series(r, ent)
        thr = self._threshold(s, r.get("value"))
        return self._compare(s, {**r, "value": thr}).reindex(index).fillna(UNKNOWN).astype("int8")

    def _estate(self, r: dict[str, Any], ent: str, index: pd.Index) -> pd.Series:
        d = self._estate_detail(r, ent)
        if d is None:
            raise Unavailable("estate measure could not be computed")
        v = TRUE if d["holds"] else FALSE
        return pd.Series(v, index=index, dtype="int8")

    def _estate_detail(self, r: dict[str, Any], ent: str) -> dict[str, Any] | None:
        try:
            s = self._metric_series(r, ent).fillna(0)
        except Unavailable:
            return None
        total = float(s.sum())
        n = int(r.get("top_n") or 5)
        top = s.sort_values(ascending=False).head(n)
        share = float(top.sum() / total) if total else 0.0
        thr = self._threshold(s, r.get("value"))
        op = r.get("operator", "gte")
        holds = {"gt": share > thr, "gte": share >= thr, "lt": share < thr, "lte": share <= thr}.get(op, False) and total > 0
        return {"measure": r["estate"], "top_n": n, "share": round(share, 3), "threshold": thr, "total": total, "holds": bool(holds),
                "top_ids": [str(i) for i in top.index if top.loc[i] > 0], "top_values": {str(i): float(top.loc[i]) for i in top.index if top.loc[i] > 0}}

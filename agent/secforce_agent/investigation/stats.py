"""Statistics behind deeper findings, run in the secure Python sandbox (pandas over the metric results only).

`analyse` is shipped to the sandbox as source code and also used in process when the policy turns the sandbox off, so
the same logic runs either way. It never sees raw records: only the per-entity metric values the governed metric service
returned.
"""
from __future__ import annotations

import inspect
from typing import Any

DEFAULTS = {"ratio": 1.5, "percentile": 0.8, "share": 0.4, "min_n": 5, "min_share_total": 10}


def analyse(inputs, params):
    """Peer comparison of the signal's entities on each measure, and concentration of counts in related members."""
    import pandas as pd

    out = {"profile": [], "deviations": [], "concentrations": []}
    m = inputs.get("measures")
    if m is not None and len(m):
        m = m.copy()
        m["value"] = pd.to_numeric(m["value"], errors="coerce")
        m["n"] = pd.to_numeric(m["n"], errors="coerce").fillna(0)
        for metric, g in m.groupby("metric"):
            g = g.dropna(subset=["value"])
            peers = g[~g["in_set"].astype(bool)]
            base = peers if len(peers) >= 3 else g
            med = float(base["value"].median()) if len(base) else None
            hib = bool(g["higher_is_better"].iloc[0]) if len(g) else True
            for _, r in g[g["in_set"].astype(bool)].iterrows():
                v = float(r["value"])
                if hib:
                    pct = float((base["value"] > v).mean()) if len(base) else None
                    ratio = (med / v) if v else None
                else:
                    pct = float((base["value"] < v).mean()) if len(base) else None
                    ratio = (v / med) if med else None
                worse = med is not None and ((v < med) if hib else (v > med))
                row = {"metric": metric, "label": r["label"], "member": str(r["member"]), "value": v, "n": int(r["n"]), "peer_median": med,
                       "peers": int(len(base)), "ratio": round(ratio, 3) if ratio is not None else None,
                       "percentile": round(pct, 3) if pct is not None else None, "worse": bool(worse), "unit": r.get("unit")}
                out["profile"].append(row)
                if (worse and ratio is not None and ratio >= params["ratio"] and pct is not None and pct >= params["percentile"]
                        and int(r["n"]) >= params["min_n"]):
                    out["deviations"].append(row)
    s = inputs.get("shares")
    if s is not None and len(s):
        s = s.copy()
        s["value"] = pd.to_numeric(s["value"], errors="coerce").fillna(0)
        for grp, g in s.groupby("group"):
            if str(g["unit"].iloc[0]) != "count":
                continue
            total = float(g["value"].sum())
            if total < params["min_share_total"]:
                continue
            top = g.sort_values("value", ascending=False).iloc[0]
            share = float(top["value"]) / total
            members = int(len(g))
            if members >= 2 and share >= params["share"] and float(top["value"]) >= params["min_n"]:
                out["concentrations"].append({"group": grp, "metric": top["metric"], "label": top["label"], "dimension": top["dimension"],
                                              "member": str(top["member"]), "member_name": str(top["member_name"]), "value": float(top["value"]),
                                              "total": total, "share": round(share, 3), "members": members, "flagged": bool(top["flagged"])})
    out["deviations"] = sorted(out["deviations"], key=lambda r: -(r["ratio"] or 0))
    out["concentrations"] = sorted(out["concentrations"], key=lambda r: -r["share"])
    return out


def code() -> str:
    return inspect.getsource(analyse) + "\nresult = analyse(inputs, params)\n"


def run(rt: dict[str, Any], measures: list[dict[str, Any]], shares: list[dict[str, Any]], params: dict[str, Any], *,
        python_enabled: bool, investigation_id: str | None) -> dict[str, Any]:
    """Run in the sandbox (recorded with the investigation); in process only when the policy disables the sandbox."""
    import pandas as pd

    p = {**DEFAULTS, **(params or {})}
    if python_enabled:
        from secforce_agent.sandbox.executor import run_python

        res = run_python(code(), {"measures": {"columns": list(measures[0].keys()) if measures else [], "rows": measures},
                                  "shares": {"columns": list(shares[0].keys()) if shares else [], "rows": shares}}, p,
                         purpose="Signal investigation: peer deviation and concentration", origin="registered",
                         db=rt["db"], investigation_id=investigation_id)
        if res.ok and res.result is not None:
            return {**res.result, "sandbox": {"execution_id": res.execution_id, "status": res.status, "duration_ms": res.duration_ms, "backend": res.backend}}
        return {"profile": [], "deviations": [], "concentrations": [], "sandbox": {"execution_id": res.execution_id, "status": res.status, "error": res.error}}
    frames = {"measures": pd.DataFrame(measures), "shares": pd.DataFrame(shares)}
    return {**analyse(frames, p), "sandbox": {"status": "disabled by policy", "in_process": True}}

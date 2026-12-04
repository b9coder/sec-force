"""Guard for model-written SQL: durations must reach the user in days.

The SQL prompt asks for days, but a model can still return EXTRACT(EPOCH ...) seconds or a raw interval. A duration
column (named for time, days, age, fix...) holding an interval, or numbers no day count could reach, is converted to
days (1 decimal) and its name made to say so.
"""
from __future__ import annotations

import re
from datetime import timedelta
from statistics import median
from typing import Any

DURATION_NAME = re.compile(r"(time|days?|duration|(^|_)age(_|$)|aging|mttr|mttd|mttc|to_fix|to_remediate|to_resolve|to_close|open_for|elapsed|seconds|secs|(^|_)lag(_|$)|delay)")
MAX_PLAUSIBLE_DAYS = 36500  # 100 years: a larger "day" count is a value in seconds


def _days_name(col: str) -> str:
    n = re.sub(r"(_in)?_(seconds|secs|sec)\b", "_days", col)
    if n != col:
        return n
    return col if re.search(r"days?", col) else f"{col}_days"


def durations_in_days(columns: list[str], rows: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, Any]], list[str]]:
    """Return (columns, rows, converted column names). Rows are copied only when something changes."""
    convert: dict[str, str] = {}
    for c in columns:
        vals = [r.get(c) for r in rows if r.get(c) is not None]
        if not vals:
            continue
        if all(isinstance(v, timedelta) for v in vals):
            convert[c] = "interval"
        elif DURATION_NAME.search(c.lower()) and all(isinstance(v, (int, float)) and not isinstance(v, bool) or _is_decimal(v) for v in vals):
            if median(abs(float(v)) for v in vals) > MAX_PLAUSIBLE_DAYS:
                convert[c] = "seconds"
    if not convert:
        return columns, rows, []
    names = {c: _days_name(c) for c in convert}
    new_rows = []
    for r in rows:
        out = {}
        for k, v in r.items():
            if k in convert and v is not None:
                secs = v.total_seconds() if convert[k] == "interval" else float(v)
                out[names[k]] = round(secs / 86400, 1)
            else:
                out[names.get(k, k)] = v
        new_rows.append(out)
    return [names.get(c, c) for c in columns], new_rows, [names[c] for c in columns if c in convert]


def _is_decimal(v: Any) -> bool:
    return type(v).__name__ == "Decimal"

"""JSON-safe conversion of results (numpy scalars, dates, decimals, NaN)."""
from __future__ import annotations

from typing import Any

def safe(obj: Any) -> Any:
    """Make a structure JSON-serialisable (numpy, dates, decimals)."""
    import datetime as dt
    import decimal
    import math

    if isinstance(obj, dict):
        return {str(k): safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [safe(v) for v in obj]
    if hasattr(obj, "item") and not isinstance(obj, (str, bytes)):
        try:
            obj = obj.item()
        except Exception:
            return str(obj)
    if isinstance(obj, float):
        return None if math.isnan(obj) or math.isinf(obj) else obj
    if isinstance(obj, decimal.Decimal):
        return float(obj)
    if isinstance(obj, (dt.date, dt.datetime)):
        return obj.isoformat()
    if obj is None or isinstance(obj, (str, int, bool)):
        return obj
    return str(obj)


_safe = safe

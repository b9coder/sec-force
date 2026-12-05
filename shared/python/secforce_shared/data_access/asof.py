"""Reference date of the analytical dataset."""
from __future__ import annotations

from datetime import date

def get_as_of(executor) -> date:
    try:
        res = executor.run("SELECT as_of FROM secdata.dataset_meta", {}, purpose="Resolve dataset reference date", max_rows=1)
        if res.rows:
            return date.fromisoformat(str(res.rows[0]["as_of"])[:10])
    except Exception:
        pass
    return date.today()

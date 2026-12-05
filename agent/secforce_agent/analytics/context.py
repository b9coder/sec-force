from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

import pandas as pd


@dataclass
class AnalysisContext:
    """Mutable state shared by the steps of one playbook execution."""

    capability: dict[str, Any]
    params: dict[str, Any]
    as_of: date
    executor: Any  # QueryExecutor
    ontology: Any = None  # OntologyService
    llm: Any = None  # LLM client (optional)
    scope_ids: list[str] | None = None
    population: dict[str, Any] | None = None  # working set every query is restricted to (analytics.population)
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)
    values: dict[str, Any] = field(default_factory=dict)
    steps: list[dict[str, Any]] = field(default_factory=list)
    signals: list[dict[str, Any]] = field(default_factory=list)
    hypotheses: list[str] = field(default_factory=list)
    relationships_used: list[dict[str, Any]] = field(default_factory=list)
    calculations: list[str] = field(default_factory=list)
    stopped: str | None = None
    emit: Callable[[str, dict], None] | None = None

    def sql_params(self) -> dict[str, Any]:
        from datetime import timedelta

        lb = int(self.params.get("lookback_days", 90))
        return {
            "as_of": self.as_of,
            "since": self.as_of - timedelta(days=lb),
            "prior_since": self.as_of - timedelta(days=2 * lb),
            "lookback_days": lb,
        }

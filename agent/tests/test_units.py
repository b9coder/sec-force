"""Unit tests: model-written durations reach the user in days."""
from datetime import timedelta
from decimal import Decimal

from secforce_agent.agents.units import durations_in_days


def test_seconds_are_converted_to_days_and_renamed():
    cols, rows, fixed = durations_in_days(["scanner", "total", "avg_time_to_fix"],
                                          [{"scanner": "AppScan", "total": 217, "avg_time_to_fix": 3332546.35},
                                           {"scanner": "NetScan", "total": 230, "avg_time_to_fix": Decimal("2875004.04")}])
    assert cols == ["scanner", "total", "avg_time_to_fix_days"] and fixed == ["avg_time_to_fix_days"]
    assert rows[0]["avg_time_to_fix_days"] == 38.6 and rows[1]["avg_time_to_fix_days"] == 33.3 and rows[0]["total"] == 217


def test_seconds_suffix_becomes_days():
    cols, rows, _ = durations_in_days(["mean_fix_seconds"], [{"mean_fix_seconds": 864000}])
    assert cols == ["mean_fix_days"] and rows[0]["mean_fix_days"] == 10.0


def test_intervals_become_days():
    cols, rows, fixed = durations_in_days(["median_age"], [{"median_age": timedelta(days=12, hours=12)}])
    assert cols == ["median_age_days"] and rows[0]["median_age_days"] == 12.5 and fixed


def test_plausible_days_and_counts_are_left_alone():
    rows = [{"avg_days_to_fix": 38.6, "open_count": 500000, "component": "openssl"}]
    assert durations_in_days(["avg_days_to_fix", "open_count", "component"], rows) == (["avg_days_to_fix", "open_count", "component"], rows, [])


def test_words_that_merely_contain_age_are_not_durations():
    rows = [{"average_findings": 90000, "coverage_percentage": 99999}]
    assert durations_in_days(["average_findings", "coverage_percentage"], rows)[2] == []


def test_grouped_query_retries_once_with_the_database_error_and_reports_days():
    from types import SimpleNamespace as NS

    from secforce_agent.agents.nodes.core import _grouped_adhoc

    asks: list[str] = []
    sqls = iter(["SELECT v.scanner, MEDIAN(x) FROM secdata.vulnerabilities v GROUP BY v.scanner",
                 "SELECT v.scanner, AVG(EXTRACT(EPOCH FROM (v.remediated_at - v.detected_at))) AS avg_time_to_fix "
                 "FROM secdata.vulnerabilities v GROUP BY v.scanner"])

    class LLM:
        is_live = True

        def generate_sql(self, ask, schema):
            asks.append(ask)
            return NS(sql=next(sqls), explanation="Per scanner.")

    class Ex:
        def validate(self, sql):
            return NS(ok=True, sql=sql, errors=[], tables=["secdata.vulnerabilities"])

        def run(self, sql, params, purpose, max_rows):
            if "MEDIAN" in sql:
                raise RuntimeError("function median(numeric) does not exist")
            return NS(columns=["scanner", "avg_time_to_fix"], rows=[{"scanner": "AppScan", "avg_time_to_fix": 3332546.35}], row_count=1)

    rt = {"ontology": NS(schema_context=lambda keys: "schema", entity=lambda k: None), "executor": Ex(), "llm": LLM(), "llm_cfg": {}}
    g = {"label": "scanner", "column": "scanner", "table": "secdata.vulnerabilities", "entity": "vulnerability"}
    out = _grouped_adhoc({"question": "Which scanners take longest to fix?"}, rt, g)["adhoc"]
    assert len(asks) == 2 and "median(numeric) does not exist" in asks[1]
    assert out["kind"] == "generated_sql" and out["columns"] == ["scanner", "avg_time_to_fix_days"]
    assert out["rows"][0]["avg_time_to_fix_days"] == 38.6 and "converted from seconds to days" in out["explanation"]

"""The agent answers ad hoc questions with a dataset query from the data service (mcp-server), and writes SQL only as the
last resort."""
import pytest
from fastapi.testclient import TestClient




@pytest.fixture
def data_service(services):
    """The data service in-process (its project is installed in the dev environment), as the agent calls it over REST."""
    server = pytest.importorskip("secforce_mcp.server")
    from secforce_shared import data_service_client

    before = data_service_client._override
    with TestClient(server.app) as c:
        data_service_client.use_client(c)
        yield c
    data_service_client.use_client(before)


# ----------------------------------------------------------------------------- the agent prefers a dataset query
@pytest.mark.integration
def test_agent_fills_in_a_dataset_query_retries_once_and_falls_back_to_sql_only_when_not_expressible(db, data_service):
    from types import SimpleNamespace as NS

    from secforce_agent.agents.llm import DatasetFilterIn, DatasetGroupIn, DatasetMeasureIn, DatasetQueryPlan
    from secforce_agent.agents.nodes.core import _dataset_adhoc

    plans = iter([
        DatasetQueryPlan(expressible=True, dataset="vulnerability", output="aggregate", group_by=[DatasetGroupIn(field="scaner")]),
        DatasetQueryPlan(expressible=True, dataset="vulnerability", output="aggregate", group_by=[DatasetGroupIn(field="scanner")],
                         filters=[DatasetFilterIn(field="severity", op="in", value=["critical", "high"])],
                         measures=[DatasetMeasureIn(fn="avg", field="remediated_at", since="detected_at", name="avg_days_to_fix")],
                         sort=["-avg_days_to_fix"], explanation="Mean days to fix per scanner."),
        DatasetQueryPlan(expressible=False, reason="needs a running total"),
    ])
    asks = []

    class LLM:
        is_live = True

        def plan_dataset_query(self, q, ctx):
            asks.append((q, ctx))
            return next(plans)

    rt = {"db": db, "llm": LLM(), "llm_cfg": {}}
    state = {"question": "Which scanners take longest to fix critical and high vulns?", "context": {"role": "analyst"}}
    out, why = _dataset_adhoc(state, rt, state["question"], ["vulnerability"])
    assert why is None and len(asks) == 2 and "no field 'scaner'" in asks[1][0] and "## vulnerability" in asks[0][1]
    a = out["adhoc"]
    assert a["kind"] == "dataset_query" and a["columns"] == ["scanner", "avg_days_to_fix"] and a["request"]["dataset"] == "vulnerability"
    days = [r["avg_days_to_fix"] for r in a["rows"]]
    assert days == sorted(days, reverse=True) and "no SQL written" in out["_summary"]
    out, why = _dataset_adhoc(state, rt, "running total of findings", ["vulnerability"])
    assert out is None and why == "needs a running total"


def test_when_the_data_service_is_down_the_step_falls_back_with_the_reason():
    import httpx

    from secforce_agent.agents.nodes.core import _dataset_adhoc
    from secforce_shared import data_service_client

    class Down:
        def request(self, *a, **kw):
            raise httpx.ConnectError("refused")

    class LLM:
        is_live = True

        def plan_dataset_query(self, q, ctx):  # pragma: no cover - never reached
            raise AssertionError

    before = data_service_client._override
    data_service_client.use_client(Down())
    try:
        out, why = _dataset_adhoc({"question": "q"}, {"llm": LLM(), "llm_cfg": {}}, "q", ["vulnerability"])
    finally:
        data_service_client.use_client(before)
    assert out is None and "data service is unavailable" in why

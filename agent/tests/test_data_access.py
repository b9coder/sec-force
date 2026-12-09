"""The agent reads security data only through the data service: its executor has no connection of its own."""
from datetime import date

import pytest

from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.metadata import source_of
from secforce_shared.testing import sse_events

pytestmark = pytest.mark.integration


def test_an_agent_session_executor_runs_its_queries_in_the_data_service(db, monkeypatch):
    from secforce_mcp import data

    calls = []
    real = data.execute_sql
    monkeypatch.setattr(data, "execute_sql", lambda body: calls.append(body) or real(body))
    ex = QueryExecutor(db)
    assert ex.remote
    res = ex.run("SELECT COUNT(*) AS n FROM secdata.vulnerabilities v WHERE v.detected_at >= :since",
                 {"since": date(2024, 1, 1)}, purpose="count recent vulnerabilities")
    assert res.rows[0]["n"] > 0 and ex.log[-1]["via"] == "data service" and ex.log[-1]["status"] == "ok"
    assert calls and calls[0]["params"]["since"] == {"$type": "date", "value": "2024-01-01"}  # the date stays a date


def test_the_data_service_validates_again_and_reports_errors_as_before(db):
    from secforce_shared.data_access.remote import remote_provider
    from secforce_shared.data_access.sql_validator import SQLValidationError

    with pytest.raises(SQLValidationError):  # refused by the data service's own validator, not only the agent's
        remote_provider().execute("DELETE FROM secdata.servers")
    with pytest.raises(SQLValidationError, match="Column not allowed"):
        remote_provider().execute("SELECT s.no_such_column FROM secdata.servers s")
    with pytest.raises(RuntimeError, match="division by zero"):  # a database error comes back as one, as from a connection of its own
        remote_provider().execute("SELECT 1 / (COUNT(*) - COUNT(*)) AS x FROM secdata.servers s")
    assert "secdata.servers" in remote_provider().list_tables("secdata")


def test_a_whole_answer_reads_every_record_through_the_data_service(client, monkeypatch):
    ran = []
    real = QueryExecutor.run

    def spy(self, sql, params=None, **kw):
        if source_of(self.db) is not None:  # an agent session
            ran.append(self.remote)
        return real(self, sql, params, **kw)

    monkeypatch.setattr(QueryExecutor, "run", spy)
    for q in ("Show me list of vulns associated with pro-db-0077", "Which applications have the most critical vulnerabilities?"):
        conv = client.post("/api/chat/conversations", json={}).json()
        events = sse_events(client.post(f"/api/chat/conversations/{conv['id']}/messages", json={"content": q}))
        assert dict(events).get("result")
    assert len(ran) > 3 and all(ran)

import pytest

pytest_plugins = ["secforce_shared.testing"]


@pytest.fixture()
def db(agent_db):
    """Agent code runs on an agent session: metadata is read from the admin API, never from the database."""
    return agent_db

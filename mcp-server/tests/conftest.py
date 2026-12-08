import os

# before the server module (and its settings) is imported
os.environ.setdefault("MCP_API_TOKEN", "test-mcp-token")
os.environ.setdefault("MCP_ALLOWED_HOSTS", "testserver,localhost:*")
os.environ.setdefault("MCP_CATALOG_TTL_SECONDS", "0")

import pytest  # noqa: E402

pytest_plugins = ["secforce_shared.testing"]


@pytest.fixture(scope="session")
def mcp_http(database):
    """The data service in-process, on the seeded test database."""
    from fastapi.testclient import TestClient

    from secforce_mcp.server import app

    with TestClient(app) as c:
        yield c

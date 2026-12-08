import os

# before the server module (and its settings) is imported
os.environ.setdefault("MCP_API_TOKEN", "test-mcp-token")
os.environ.setdefault("MCP_ALLOWED_HOSTS", "testserver,localhost:*")
os.environ.setdefault("MCP_CATALOG_TTL_SECONDS", "0")

import pytest  # noqa: E402

pytest_plugins = ["secforce_shared.testing"]


@pytest.fixture(scope="session")
def mcp_http(services):
    """The MCP server in-process, calling the agent service in-process (as in production, over its REST API)."""
    from fastapi.testclient import TestClient

    from secforce_mcp import agent_api
    from secforce_mcp.server import app

    agent_api.use_client(TestClient(services["agent"], headers={"X-Internal-Token": "test-internal-token"}))
    with TestClient(app) as c:
        yield c
    agent_api.use_client(None)

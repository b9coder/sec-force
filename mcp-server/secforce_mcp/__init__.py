"""SecForce MCP server: governed tools over the security data, for any MCP client.

Its own project and service (port 8004). It holds no database connection and no business logic: every tool is a call
to the agent service's REST API (`/v1/datasets`, `/v1/metrics`, `/v1/sql/run`), where the ontology, the caller's
policy and the governed query executor apply.

  config      settings from the environment
  agent_api   the HTTP client for the agent service
  tools       tool definitions (one query tool per dataset) and dispatch
  server      the MCP server (official Python SDK, Streamable HTTP), bearer-token check and health route
"""

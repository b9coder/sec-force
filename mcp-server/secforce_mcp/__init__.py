"""SecForce data service: governed dataset, metric and last-resort SQL tools, over MCP for any client and over an
internal REST API for the platform's own services (the agent).

Its own project and service (port 8004), connected to the database: it reads the ontology, policies and metric
definitions from the metadata tables and the security data through the read-only analytics connection of the governed
QueryExecutor. The query engine itself is shared code (secforce_shared.datasets).

  config      MCP settings from the environment (database settings come from secforce_shared)
  data        the operations: list/describe/query datasets, metrics, last-resort SQL
  rest        the internal REST API (X-Internal-Token)
  tools       MCP tool definitions (one query tool per dataset) and dispatch
  server      the ASGI app: MCP (official Python SDK, Streamable HTTP, bearer token), REST and /health
"""

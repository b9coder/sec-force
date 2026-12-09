"""The data service's query engine: everything that reads security records.

Typed dataset queries (records, counts, aggregates, pivots), the record selection behind the agent's data requests and
drill-downs, read-only ontology exploration, and last-resort SQL. Requests are checked against the ontology and the
caller's effective policy, compiled into parameterised SQL and run by the governed executor. The agent reaches all of it
over the internal REST API (secforce_shared.data_service_client), MCP clients through the tools.

The relationship graph and the named conditions are ontology metadata, shared with the agent's planner, so they stay in
secforce_shared.ontology.graph; glossary matching is Studio metadata (secforce_shared.studio.glossary).

  selection the governed record selection: named records, relationship hops, one parameterised SELECT
  catalog   what each dataset offers: fields, types, operators, values, related datasets, named conditions
  ops       typed filter operators compiled to bound SQL predicates
  query     validate, compile and run a dataset query
  explore   read-only ontology tools: relationships, paths, terms, named records, related records
  sql       last-resort SQL with a stated reason
"""

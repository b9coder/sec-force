"""Dataset query interface: ask any ontology dataset for records, counts, aggregates or pivots with typed parameters.

A caller (the agent's own planner, or an MCP client) names a dataset, filters, groupings, measures and the output shape it
wants. The request is checked against the dataset's ontology definition and the caller's effective policy, compiled into
parameterised SQL by the record selection the agent's data requests and drill-downs also use (selection.select), and
run by the governed executor. Free-form SQL stays available only as a last resort (sql.run behind the MCP service's `run_sql`
tool, and the agent's ad hoc step when a question cannot be expressed as a dataset query).

The data service that offers all this (REST for the agent, MCP for everyone else) is the mcp-server project.

  selection the governed record selection (shared with agents/data_request)
  catalog   what each dataset offers: fields, types, operators, values, related datasets, named conditions
  ops       typed filter operators compiled to bound SQL predicates
  query     validate, compile and run a dataset query
  sql       last-resort SQL with a stated reason
"""

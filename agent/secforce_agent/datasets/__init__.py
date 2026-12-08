"""Dataset query interface: ask any ontology dataset for records, counts, aggregates or pivots with typed parameters.

A caller (the agent's own planner, or an MCP client) names a dataset, filters, groupings, measures and the output shape it
wants. The request is checked against the dataset's ontology definition and the caller's effective policy, compiled into
parameterised SQL by the same record selection the data requests and drill-downs use (agents/data_request.select), and
run by the governed executor. Free-form SQL stays available only as a last resort (mcp.server's `run_sql` tool, and the
agent's ad hoc step when a question cannot be expressed as a dataset query).

  catalog   what each dataset offers: fields, types, operators, values, related datasets, named conditions
  ops       typed filter operators compiled to bound SQL predicates
  query     validate, compile and run a dataset query
"""

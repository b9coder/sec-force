"""Evidence-backed signal investigation.

Every signal an analysis finds is an entry point into a deeper, contextual investigation:

  evidence.py   the signal's evidence package (built when the analysis finishes), revalidation and supporting records
  catalog.py    what the governed knowledge offers for a signal: its entity key, the metrics and dimensions that can measure
                it, display names. Metrics declare which entity each filter and dimension stands for, so nothing here is
                specific to applications, components or servers
  resolve.py    which signal (or signals) a follow-up question refers to, or a clarification question when it is ambiguous
  asks.py       what the follow-up wants to know: an overview, a comparison, related entities, a link between two signals,
                specific measures, a trend, the supporting records or the evidence behind the finding
  stats.py      the statistics (deviation from peers, concentration) that run in the secure Python sandbox
  graph.py      the signal investigation LangGraph graph: resolve, load evidence, plan, execute, validate, child signals, respond
  runner.py     runs a follow-up as its own audited investigation inside the signal's branch
"""

"""Secure Python execution for agent analysis (Layer 5 of the orchestration flow).

    Agent -> plan -> approved data retrieval -> Python code -> isolated execution -> structured results -> validation

Code never runs inside the API / LangGraph process. Each execution:
  * is statically checked (AST): only allow-listed imports, no dunder access, no file / network / process APIs;
  * runs in a fresh, ephemeral child (a `python -I` subprocess with an empty environment, its own temporary
    working directory, CPU / memory / file-size / process limits and a wall-clock timeout), or in an ephemeral
    `docker run --network none --read-only` container when SANDBOX_BACKEND=docker;
  * receives only the approved data frames it needs (JSON), never application secrets or DB connections;
  * must return a JSON-serialisable `result` dict, which is size-checked and validated;
  * is recorded in `sandbox_executions` (code hash, origin, limits, inputs summary, status, result, duration);
  * has its working directory removed afterwards.
"""
from secforce_agent.sandbox.executor import SandboxResult, run_python, validate_code  # noqa: F401

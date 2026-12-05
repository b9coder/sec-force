"""Host side of the secure Python sandbox: static checks, isolation, limits, output validation and audit."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from secforce_agent.sandbox.child import BEGIN, END

CHILD = Path(__file__).with_name("child.py")

DEFAULT_LIMITS = {"timeout_seconds": 30, "cpu_seconds": 20, "memory_mb": 1024, "max_input_rows": 20000, "max_output_bytes": 2_000_000}
DEFAULT_MODULES = ["pandas", "numpy", "math", "statistics", "json", "collections", "itertools", "datetime", "functools", "re"]

FORBIDDEN_NAMES = {"eval", "exec", "compile", "open", "input", "globals", "locals", "vars", "breakpoint", "__import__", "getattr",
                   "setattr", "delattr", "memoryview", "help", "exit", "quit", "type", "object", "super", "classmethod", "staticmethod"}
# pandas / numpy I/O and code-evaluation entry points that would reach the file system or network
FORBIDDEN_ATTR_PREFIXES = ("read_", "to_csv", "to_pickle", "to_parquet", "to_excel", "to_sql", "to_hdf", "to_feather", "to_stata",
                           "to_json", "to_html", "to_clipboard", "to_latex", "to_xml", "to_orc", "save", "load", "fromfile", "tofile",
                           "memmap", "system", "popen", "ctypeslib", "f2py", "testing", "distutils")


class SandboxRejected(ValueError):
    pass


@dataclass
class SandboxResult:
    ok: bool
    status: str  # ok | rejected | error | timeout
    result: dict[str, Any] | None
    error: str | None = None
    stdout: str = ""
    duration_ms: int = 0
    backend: str = "subprocess"
    execution_id: str | None = None
    code_sha256: str = ""
    limits: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "status": self.status, "result": self.result, "error": self.error, "stdout": self.stdout,
                "duration_ms": self.duration_ms, "backend": self.backend, "execution_id": self.execution_id, "code_sha256": self.code_sha256,
                "limits": self.limits}


def validate_code(code: str, allowed_modules: list[str] | None = None) -> list[str]:
    """Static policy check. Returns a list of violations (empty = acceptable)."""
    allowed = set(allowed_modules or DEFAULT_MODULES)
    problems: list[str] = []
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"syntax error: {e.msg} (line {e.lineno})"]
    assigns_result = False
    for nd in ast.walk(tree):
        if isinstance(nd, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in nd.names] if isinstance(nd, ast.Import) else [nd.module or ""]
            for m in mods:
                if m.split(".")[0] not in allowed:
                    problems.append(f"import of '{m}' is not approved (allowed: {', '.join(sorted(allowed))})")
        elif isinstance(nd, ast.Name) and nd.id in FORBIDDEN_NAMES:
            problems.append(f"use of '{nd.id}' is not allowed")
        elif isinstance(nd, ast.Attribute):
            if nd.attr.startswith("__"):
                problems.append(f"dunder attribute access '{nd.attr}' is not allowed")
            elif nd.attr.startswith(FORBIDDEN_ATTR_PREFIXES):
                problems.append(f"I/O or system attribute '{nd.attr}' is not allowed")
        elif isinstance(nd, (ast.Global, ast.Nonlocal)):
            problems.append("global/nonlocal statements are not allowed")
        elif isinstance(nd, ast.Name) and nd.id == "result" and isinstance(nd.ctx, ast.Store):
            assigns_result = True
        elif isinstance(nd, ast.Constant) and isinstance(nd.value, str) and nd.value.startswith("__"):
            problems.append("dunder string constants are not allowed")
    if not assigns_result:
        problems.append("analysis code must assign its output to `result` (a dict)")
    return list(dict.fromkeys(problems))


def _frame_payload(inputs: dict[str, Any], max_rows: int) -> tuple[dict[str, Any], dict[str, Any]]:
    out, summary = {}, {}
    for name, v in (inputs or {}).items():
        if hasattr(v, "to_dict") and hasattr(v, "columns"):  # DataFrame
            cols = [str(c) for c in v.columns]
            rows = json.loads(v.head(max_rows).to_json(orient="records", date_format="iso"))
            total = len(v)
        else:
            cols, rows = list((v or {}).get("columns") or []), list((v or {}).get("rows") or [])
            if not cols and rows:
                cols = list(rows[0].keys())
            total = len(rows)
            rows = rows[:max_rows]
        out[name] = {"columns": cols, "rows": rows}
        summary[name] = {"columns": cols, "rows": total, "passed": len(rows), "truncated": total > len(rows)}
    return out, summary


def _backend() -> str:
    return os.environ.get("SANDBOX_BACKEND", "subprocess").strip().lower() or "subprocess"


def _command(workdir: str, limits: dict[str, Any]) -> list[str]:
    if _backend() == "docker":
        image = os.environ.get("SANDBOX_IMAGE", "secforce-sandbox:latest")
        return ["docker", "run", "--rm", "-i", "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--pids-limit", "64", "--memory", f"{int(limits['memory_mb'])}m", "--cpus", "1", "--tmpfs", "/tmp:size=16m",
                "-v", f"{CHILD}:/sandbox/child.py:ro", "-w", "/tmp", image, "python", "-I", "/sandbox/child.py"]
    return [sys.executable, "-I", str(CHILD)]


def run_python(code: str, inputs: dict[str, Any] | None = None, params: dict[str, Any] | None = None, *, purpose: str = "",
               origin: str = "registered", limits: dict[str, Any] | None = None, allowed_modules: list[str] | None = None,
               db=None, investigation_id: str | None = None, plan_id: str | None = None) -> SandboxResult:
    """Execute analysis code in an isolated, ephemeral child and record the execution when a DB session is given."""
    lim = {**DEFAULT_LIMITS, **{k: v for k, v in (limits or {}).items() if v is not None}}
    modules = list(allowed_modules or DEFAULT_MODULES)
    sha = hashlib.sha256(code.encode()).hexdigest()
    payload_inputs, summary = _frame_payload(inputs or {}, int(lim["max_input_rows"]))
    t0 = time.perf_counter()
    violations = validate_code(code, modules)
    if violations:
        res = SandboxResult(False, "rejected", None, "; ".join(violations), backend=_backend(), code_sha256=sha, limits=lim)
        return _audit(res, code, origin, purpose, summary, db, investigation_id, plan_id, t0)
    workdir = tempfile.mkdtemp(prefix="secforce-sbx-")
    env = {"PATH": "/usr/bin:/bin", "HOME": workdir, "TMPDIR": workdir, "LANG": "C.UTF-8", "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
           "MPLCONFIGDIR": workdir}
    doc = json.dumps({"code": code, "inputs": payload_inputs, "params": params or {}, "limits": lim, "allowed_modules": modules}, default=str)
    try:
        proc = subprocess.run(_command(workdir, lim), input=doc, capture_output=True, text=True, cwd=workdir, env=env,
                              timeout=float(lim["timeout_seconds"]))
        raw = proc.stdout
        if len(raw) > int(lim["max_output_bytes"]):
            res = SandboxResult(False, "error", None, f"output exceeded {lim['max_output_bytes']} bytes", backend=_backend(), code_sha256=sha, limits=lim)
        elif BEGIN not in raw and proc.returncode < 0:
            res = SandboxResult(False, "timeout" if proc.returncode in (-9, -24) else "error", None,
                                f"terminated by a resource limit (signal {-proc.returncode})", backend=_backend(), code_sha256=sha, limits=lim)
        elif BEGIN not in raw:
            tail = (proc.stderr or "").strip().splitlines()[-1:] or [f"exit code {proc.returncode}"]
            res = SandboxResult(False, "error", None, f"sandbox process failed: {tail[0][:300]}", backend=_backend(), code_sha256=sha, limits=lim)
        else:
            body = json.loads(raw.split(BEGIN, 1)[1].split(END, 1)[0])
            res = SandboxResult(bool(body.get("ok")), "ok" if body.get("ok") else "error", body.get("result"), body.get("error"),
                                (body.get("stdout") or "")[-4000:], backend=_backend(), code_sha256=sha, limits=lim)
    except subprocess.TimeoutExpired:
        res = SandboxResult(False, "timeout", None, f"execution exceeded {lim['timeout_seconds']}s", backend=_backend(), code_sha256=sha, limits=lim)
    except (OSError, ValueError) as e:
        res = SandboxResult(False, "error", None, f"{type(e).__name__}: {str(e)[:300]}", backend=_backend(), code_sha256=sha, limits=lim)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)  # artifact isolation + cleanup
    return _audit(res, code, origin, purpose, summary, db, investigation_id, plan_id, t0)


def _audit(res: SandboxResult, code: str, origin: str, purpose: str, summary: dict[str, Any], db, investigation_id, plan_id, t0) -> SandboxResult:
    res.duration_ms = int((time.perf_counter() - t0) * 1000)
    if db is None:
        return res
    from secforce_shared.models import SandboxExecution

    row = SandboxExecution(investigation_id=investigation_id, plan_id=plan_id, purpose=purpose[:2000], code_origin=origin, code=code,
                           code_sha256=res.code_sha256, backend=res.backend, limits=res.limits, input_summary=summary, status=res.status,
                           result=_trim(res.result), stdout=res.stdout, error=res.error, duration_ms=res.duration_ms)
    db.add(row)
    db.flush()
    res.execution_id = row.id
    return res


def _trim(result: dict[str, Any] | None) -> dict[str, Any]:
    if not result:
        return {}
    s = json.dumps(result, default=str)
    return result if len(s) < 200_000 else {"truncated": True, "keys": list(result)[:50]}

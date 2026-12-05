"""Entry point executed inside the isolated child process / container. Standard library + pandas/numpy only.

Protocol: one JSON document on stdin {"code", "inputs": {name: {"columns", "rows"}}, "params", "limits", "allowed_modules"};
one JSON document on stdout between the markers below. Anything the code prints is captured separately.
"""
import builtins
import io
import json
import sys

BEGIN, END = "<<<SECFORCE_SANDBOX_RESULT>>>", "<<<END_SECFORCE_SANDBOX_RESULT>>>"


def _limits(lim):
    try:
        import resource

        mem = int(lim.get("memory_mb", 1024)) * 1024 * 1024
        cpu = int(lim.get("cpu_seconds", 20))
        for name, val in (("RLIMIT_AS", mem), ("RLIMIT_CPU", cpu), ("RLIMIT_FSIZE", 1024 * 1024), ("RLIMIT_NOFILE", 64)):
            r = getattr(resource, name, None)
            if r is None:
                continue
            try:
                soft, hard = resource.getrlimit(r)
                hard_v = val if hard == resource.RLIM_INFINITY else min(val, hard)
                resource.setrlimit(r, (hard_v, hard_v))
            except (ValueError, OSError):
                pass  # not supported on this platform (e.g. RLIMIT_AS on macOS)
    except ImportError:
        pass


def _block_network():
    import socket

    def _denied(*a, **k):
        raise PermissionError("network access is disabled in the analysis sandbox")

    socket.socket = _denied  # type: ignore[assignment]
    socket.create_connection = _denied  # type: ignore[assignment]
    socket.getaddrinfo = _denied  # type: ignore[assignment]


def _jsonable(v):
    import math

    try:
        import numpy as np
        import pandas as pd
    except ImportError:  # pragma: no cover
        np = pd = None
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_jsonable(x) for x in v]
    if pd is not None and isinstance(v, pd.DataFrame):
        return {"columns": [str(c) for c in v.columns], "rows": _jsonable(v.to_dict(orient="records"))}
    if pd is not None and isinstance(v, pd.Series):
        return _jsonable(v.to_dict())
    if np is not None and isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float):
        return None if (math.isnan(v) or math.isinf(v)) else v
    if v is None or isinstance(v, (str, int, bool)):
        return v
    return str(v)


def main():
    payload = json.loads(sys.stdin.read())
    lim = payload.get("limits") or {}
    _limits(lim)
    import numpy as np  # noqa: F401  (pre-import allowed heavy modules before the import guard is installed)
    import pandas as pd

    _block_network()
    allowed = set(payload.get("allowed_modules") or [])
    real_import = builtins.__import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        root = name.split(".")[0]
        caller = (globals or {}).get("__name__", "")
        if caller == "__sandbox__" and root not in allowed:
            raise ImportError(f"module '{root}' is not approved for analysis code")
        return real_import(name, globals, locals, fromlist, level)

    builtins.__import__ = guarded_import
    frames = {name: pd.DataFrame(d.get("rows") or [], columns=d.get("columns") or None) for name, d in (payload.get("inputs") or {}).items()}
    safe_builtins = {k: getattr(builtins, k) for k in (
        "abs", "all", "any", "bool", "dict", "enumerate", "filter", "float", "int", "isinstance", "len", "list", "map", "max",
        "min", "pow", "range", "reversed", "round", "set", "sorted", "str", "sum", "tuple", "zip", "print", "ValueError",
        "KeyError", "Exception", "ZeroDivisionError", "TypeError", "IndexError", "frozenset", "divmod", "hasattr")}
    safe_builtins["__import__"] = guarded_import
    env = {"__name__": "__sandbox__", "__builtins__": safe_builtins, "inputs": frames, "params": payload.get("params") or {}, "result": None}
    out, err = io.StringIO(), None
    old = sys.stdout
    sys.stdout = out
    try:
        exec(compile(payload["code"], "<analysis>", "exec"), env)  # noqa: S102 - this is the sandbox
    except BaseException as e:  # report every failure as data
        err = f"{type(e).__name__}: {e}"
    finally:
        sys.stdout = old
    res = env.get("result")
    doc = {"ok": err is None and isinstance(res, dict), "error": err or (None if isinstance(res, dict) else "analysis code must assign a dict to `result`"),
           "result": _jsonable(res) if isinstance(res, dict) else None, "stdout": out.getvalue()[-4000:]}
    sys.stdout.write(BEGIN + json.dumps(doc) + END)


if __name__ == "__main__":
    main()

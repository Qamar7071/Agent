"""Sandboxed execution of generated Python (used by the Budget agent's estimate_costs tool).

Two layers of protection:
1. Static check (always): the code is parsed and only a small whitelist of syntax is allowed:
   assignments, for/if, arithmetic, comparisons, literals, comprehensions and calls to a few
   safe built-ins (round, min, max, sum, len, ...). No imports, no attribute access except a
   few dict/list methods, no names starting with "_", no while loops, no `**`, no def/class/
   lambda/try/with. So the code cannot read files, open sockets or escape to the interpreter.
2. Process isolation (when available): the code runs in a separate Python process with CPU,
   memory and file-size limits and a wall-clock timeout. Where a subprocess cannot be started,
   it runs in-process after the static check (still safe: loops are bounded, see `_range`).

The program must assign a JSON-serialisable value to `result`. Inputs are passed as the
variable `inputs` (a JSON object).
"""
from __future__ import annotations

import ast
import json
import logging
import subprocess
import sys
import time

log = logging.getLogger("raahi.group.sandbox")

MAX_CODE_CHARS = 20_000
MAX_NODES = 6_000
MAX_RANGE = 100_000
TIMEOUT_S = 5.0

SAFE_BUILTINS = ("round", "min", "max", "sum", "len", "abs", "int", "float", "str", "bool", "sorted", "list",
                 "dict", "enumerate", "zip", "range")
SAFE_METHODS = {"get", "items", "keys", "values", "append", "copy"}
ALLOWED = (
    ast.Module, ast.Assign, ast.AugAssign, ast.Expr, ast.For, ast.If, ast.Pass, ast.Break, ast.Continue,
    ast.Compare, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.IfExp, ast.Call, ast.Name, ast.Load, ast.Store,
    ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Subscript, ast.Slice, ast.Attribute,
    ast.ListComp, ast.DictComp, ast.GeneratorExp, ast.comprehension, ast.keyword,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot,
)


class SandboxError(ValueError):
    pass


def check(code: str) -> ast.Module:
    """Reject anything outside the whitelist. Raises SandboxError with the reason."""
    if not isinstance(code, str) or not code.strip():
        raise SandboxError("No code to run.")
    if len(code) > MAX_CODE_CHARS:
        raise SandboxError("The program is too long.")
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise SandboxError(f"Syntax error: {exc.msg} (line {exc.lineno})") from None
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_NODES:
        raise SandboxError("The program is too complex.")
    for node in nodes:
        if not isinstance(node, ALLOWED):
            raise SandboxError(f"Not allowed: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise SandboxError(f"Not allowed: name {node.id}")
        if isinstance(node, ast.Attribute) and (node.attr.startswith("_") or node.attr not in SAFE_METHODS):
            raise SandboxError(f"Not allowed: attribute .{node.attr}")
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name):
                if fn.id not in SAFE_BUILTINS:
                    raise SandboxError(f"Not allowed: call to {fn.id}()")
            elif not (isinstance(fn, ast.Attribute) and fn.attr in SAFE_METHODS):
                raise SandboxError("Not allowed: this kind of call")
        if isinstance(node, ast.Constant) and isinstance(node.value, (bytes, complex)):
            raise SandboxError("Not allowed: bytes/complex constants")
    return tree


def _range(*args):
    r = range(*args)
    if len(r) > MAX_RANGE:
        raise SandboxError("Loop too long.")
    return r


def _builtins() -> dict:
    import builtins
    out = {name: getattr(builtins, name) for name in SAFE_BUILTINS}
    out["range"] = _range
    return out


# Runs in the child process: limits, restricted globals, exec, print JSON.
_RUNNER = r"""
import json, sys
payload = json.loads(sys.stdin.read())
try:
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
except Exception:
    pass  # Windows or a restricted host: the parent's timeout still applies
import builtins
names = payload["builtins"]
safe = {n: getattr(builtins, n) for n in names}
def _range(*a):
    r = range(*a)
    if len(r) > payload["max_range"]:
        raise ValueError("Loop too long.")
    return r
safe["range"] = _range
g = {"__builtins__": safe, "inputs": payload["inputs"]}
try:
    exec(compile(payload["code"], "<budget>", "exec"), g)
    print(json.dumps({"ok": True, "result": g.get("result")}))
except Exception as exc:
    print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}))
"""


def _json_safe(value) -> bool:
    try:
        json.dumps(value)
        return True
    except (TypeError, ValueError):
        return False


def run(code: str, inputs: dict | None = None, timeout: float = TIMEOUT_S) -> dict:
    """Check and run a program. Returns {"ok", "result" | "error", "mode", "ms"}."""
    started = time.monotonic()
    tree = check(code)   # raises SandboxError; callers turn it into a failed tool result
    inputs = inputs or {}
    payload = json.dumps({"code": code, "inputs": inputs, "builtins": list(SAFE_BUILTINS), "max_range": MAX_RANGE})
    try:
        proc = subprocess.run([sys.executable, "-I", "-S", "-c", _RUNNER], input=payload, capture_output=True,
                              text=True, timeout=timeout)
        line = (proc.stdout or "").strip().splitlines()[-1:] or [""]
        out = json.loads(line[0]) if line[0] else {"ok": False, "error": (proc.stderr or "no output")[-200:]}
        mode = "subprocess"
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "The calculation took too long and was stopped.", "mode": "subprocess",
                "ms": int((time.monotonic() - started) * 1000)}
    except (OSError, ValueError) as exc:
        # No subprocess on this host: run in-process. Safe because the static check passed.
        log.info("sandbox subprocess unavailable (%s); running in-process", type(exc).__name__)
        g = {"__builtins__": _builtins(), "inputs": json.loads(json.dumps(inputs))}
        try:
            exec(compile(tree, "<budget>", "exec"), g)
            out = {"ok": True, "result": g.get("result")}
        except Exception as e:
            out = {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}
        mode = "in_process"
    if out.get("ok") and not _json_safe(out.get("result")):
        out = {"ok": False, "error": "The program's result is not plain data."}
    out.update(mode=mode, ms=int((time.monotonic() - started) * 1000))
    return out

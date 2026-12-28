"""Private, isolated Python-subset worker. Only the parent may dispatch tools."""
from __future__ import annotations

import ast
import builtins
import json
import sys
import types

MAX_FRAME = 2_000_000
METHODS = frozenset("get items keys values append extend insert pop remove clear copy count index sort reverse join split rsplit splitlines strip lstrip rstrip lower upper casefold startswith endswith replace find rfind isdigit isalpha isalnum dumps loads".split())
NODES = frozenset((ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign,
    ast.For, ast.While, ast.If, ast.Break, ast.Continue, ast.Pass, ast.Import,
    ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Lambda, ast.Raise,
    ast.Try, ast.ExceptHandler, ast.Assert, ast.Starred,
    ast.List, ast.Tuple, ast.Set, ast.Dict, ast.Constant, ast.Name, ast.Load, ast.Store,
    ast.Subscript, ast.Slice, ast.Attribute, ast.Call, ast.keyword, ast.alias,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension,
    ast.JoinedStr, ast.FormattedValue, ast.Add, ast.Sub, ast.Mult, ast.Div,
    ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.Is, ast.IsNot))
SAFE = "abs all any bool dict divmod enumerate float int isinstance len list max min range reversed round set sorted str sum tuple zip Exception ValueError RuntimeError TypeError KeyError AssertionError".split()


def validate(code):
    tree = ast.parse(code, filename="<program>")
    for node in ast.walk(tree):
        if type(node) not in NODES:
            raise ValueError("Unsupported Python syntax: " + type(node).__name__)
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ValueError("Private names are unavailable")
        binder = node.arg if isinstance(node, ast.arg) else node.name if isinstance(node, (ast.FunctionDef, ast.ExceptHandler)) else None
        if binder and binder.startswith("_"):
            raise ValueError("Private names are unavailable")
        if isinstance(node, ast.alias) and node.asname and node.asname.startswith("_"):
            raise ValueError("Private names are unavailable")
        if isinstance(node, ast.Attribute) and node.attr not in METHODS:
            raise ValueError("Unavailable attribute: " + node.attr)
        if isinstance(node, ast.Import) and any(row.name != "json" for row in node.names):
            raise ValueError("Only import json is supported; use tools for workspace access")
    return tree


def _mac_memory():
    """Return mapped and resident bytes for this worker before installing its audit guard."""
    import ctypes
    import os

    # Darwin sys/proc_info.h, PROC_PIDTASKINFO. Using the full fixed-size
    # structure permits checking the kernel's byte count on this ABI.
    class TaskInfo(ctypes.Structure):
        _fields_ = [("virtual", ctypes.c_uint64), ("resident", ctypes.c_uint64),
                    ("times", ctypes.c_uint64 * 4), ("counters", ctypes.c_int32 * 12)]

    query = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
    query.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
    query.restype = ctypes.c_int
    info = TaskInfo()
    count = ctypes.sizeof(info)
    if (query(os.getpid(), 4, 0, ctypes.byref(info), count) != count
            or not 0 < info.resident <= info.virtual):
        raise RuntimeError("Cannot measure program memory")
    return info.virtual, info.resident


def _memory_limit(memory_mb):
    if sys.platform == "win32":
        return  # The parent installs a Windows job before sending this request.
    import resource
    if type(memory_mb) is not int or not 64 <= memory_mb <= 1024:
        raise ValueError("Invalid program memory budget")
    limit = memory_mb * 1024 * 1024
    if sys.platform == "darwin":
        # XNU refuses an address-space limit below the existing map.
        # Charge the interpreter's resident high water mark and permit
        # only the remainder as new mappings. Never relax inherited limits.
        mapped, resident = _mac_memory()
        used = max(resident, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        if used >= limit:
            raise MemoryError("Program memory budget exhausted during startup")
        limit = mapped + (limit - used)
        for inherited in resource.getrlimit(resource.RLIMIT_AS):
            if inherited != resource.RLIM_INFINITY:
                limit = min(limit, inherited)
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    if resource.getrlimit(resource.RLIMIT_AS) != (limit, limit):
        raise RuntimeError("Program memory limit was not installed")


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    request = json.loads(sys.stdin.readline(MAX_FRAME))
    try:
        _memory_limit(request["memoryMb"])
    except (AttributeError, ImportError, MemoryError, OSError, RuntimeError, ValueError):
        print(json.dumps({"kind": "done", "status": "failed",
                          "error": "Program memory limit could not be installed."}), flush=True)
        return
    # All imports and limit setup precede the audit guard. The program has no OS
    # objects, reflection, arbitrary imports, callbacks from external code, or IO.
    def audit(event, args):
        if event == "open" or event.startswith(("socket.", "subprocess.", "ctypes.", "os.", "winreg.")):
            raise PermissionError("Program IO must use Neyvia tools")
    sys.addaudithook(audit)

    def send(value):
        text = json.dumps(value, ensure_ascii=True)
        if len(text) > MAX_FRAME:
            raise ValueError("Program message exceeds the transport limit")
        sys.stdout.write(text + "\n")
        sys.stdout.flush()

    class Gate(BaseException):
        pass

    class ToolRefused(RuntimeError):
        """One call refused (nothing ran). Catch it to go on (except ToolRefused / RuntimeError / Exception as e);
        e["tool"], e["status"], e["message"] and e.get("nextAction") say which call, why and what to do.
        Programs reach attributes only through the method allowlist, so the details are read by key.
        """
        def __init__(self, refusal):
            super().__init__(f"{refusal['tool']} refused ({refusal['status']}): {refusal['message']}"
                             + (f" Next: {refusal['nextAction']}" if refusal.get("nextAction") else ""))
            self.refusal = dict(refusal)

        def __getitem__(self, key):
            return self.refusal[key]

        def get(self, key, default=None):
            return self.refusal.get(key, default)

    def tool(name, arguments=None, action_id="", **kwargs):
        args = dict(arguments or {})
        args.update(kwargs)
        send({"kind": "call", "tool": name, "arguments": args, "actionId": action_id})
        reply = json.loads(sys.stdin.readline(MAX_FRAME))
        if reply.get("gate"):
            raise Gate()
        if "refused" in reply:
            raise ToolRefused(reply["refused"])
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply["value"]

    output_left = request["maxOutputBytes"]
    def printed(*values, sep=" ", end="\n"):
        nonlocal output_left
        raw = (sep.join(str(value) for value in values) + end).encode("utf-8")
        clipped = raw[:output_left].decode("utf-8", errors="ignore")
        output_left -= len(clipped.encode("utf-8"))
        send({"kind": "stdout", "text": clipped, "truncated": len(raw) > len(clipped.encode("utf-8"))})

    json_api = types.SimpleNamespace(loads=json.loads, dumps=json.dumps)
    def importer(name, *args, **kwargs):
        if name != "json":
            raise ImportError("Only json is available")
        return json_api
    scope = {"__builtins__": {name: getattr(builtins, name) for name in SAFE},
             "print": printed, "tool": tool, "json": json_api, "ToolRefused": ToolRefused}
    scope["__builtins__"]["__import__"] = importer
    for alias, name in request["tools"].items():
        if alias not in scope and alias not in scope["__builtins__"]:
            scope[alias] = lambda arguments=None, action_id="", _name=name, **kw: tool(_name, arguments, action_id, **kw)
    try:
        exec(compile(validate(request["code"]), "<program>", "exec"), scope)
        send({"kind": "done", "status": "completed"})
    except Gate:
        send({"kind": "done", "status": "approval_required"})
    except MemoryError:
        send({"kind": "done", "status": "failed", "error": "Program exceeded its memory budget."})
    except BaseException as exc:
        send({"kind": "done", "status": "failed", "error": type(exc).__name__ + ": " + str(exc)[:2000]})


if __name__ == "__main__":
    main()

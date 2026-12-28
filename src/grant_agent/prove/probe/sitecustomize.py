"""Runs inside the checked program's own Python, before its code (neyvia.prove puts this folder first on PYTHONPATH).

It always does two things: an editable install of the project points at the person's checkout, so those import paths are
turned to the copy, and what the program does outside the copy is written down (_neyvia_outside). When asked it also
writes down which changed lines ran and what the changed functions were given and gave back. Standard library only, nothing is printed, and any trouble here leaves the program running as it was.
"""
import json
import os
import re
import sys

_SECRET = re.compile(r"pass(?:word|wd|phrase)|secret|token|api_?key|authorization|credential|cookie|private_?key", re.I)
_PLAIN = (int, float, complex, bool, type(None))
_MAX_TEXT, _MAX_ITEMS, _MAX_ATTRS, _MAX_DEPTH = 120, 12, 8, 3


def _short(value, depth=0):
    """A bounded picture of a value that never calls the program's own __repr__ and never shows a secret by name."""
    kind = type(value)
    if kind in _PLAIN:
        return repr(value)
    if kind is str:
        return repr(value if len(value) <= _MAX_TEXT else value[:_MAX_TEXT] + "...(%d characters)" % len(value))
    if kind in (bytes, bytearray):
        return repr(bytes(value[:40])) + ("...(%d bytes)" % len(value) if len(value) > 40 else "")
    if depth >= _MAX_DEPTH:
        return kind.__name__ + "(...)"
    if kind in (list, tuple, set, frozenset):
        items = list(value)
        if kind in (set, frozenset):
            items = sorted(items, key=lambda item: (type(item).__name__, _short(item, depth + 1)))
        inner = ", ".join(_short(item, depth + 1) for item in items[:_MAX_ITEMS])
        inner += ", ...(%d items)" % len(items) if len(items) > _MAX_ITEMS else "," if kind is tuple and len(items) == 1 else ""
        return {list: "[%s]", tuple: "(%s)"}.get(kind, "{%s}") % inner
    if isinstance(value, dict):
        rows = ["%s: %s" % (_short(key, depth + 1), "[hidden]" if isinstance(key, str) and _SECRET.search(key) else _short(item, depth + 1))
                for key, item in list(value.items())[:_MAX_ITEMS]]
        inner = "{%s}" % (", ".join(rows) + (", ...(%d entries)" % len(value) if len(value) > _MAX_ITEMS else ""))
        return inner if kind is dict else kind.__name__ + "(" + inner + ")"
    if isinstance(value, type) or callable(value) and hasattr(value, "__qualname__"):
        return getattr(value, "__qualname__", kind.__name__)
    module = kind.__module__ or ""
    if module in ("datetime", "decimal", "fractions", "uuid", "pathlib", "pathlib._local", "enum", "ipaddress", "re", "collections", "array") \
            or getattr(kind, "__mro__", ()) and any(base.__module__ == "enum" for base in kind.__mro__):
        return str(value) if module in ("pathlib", "pathlib._local", "uuid", "decimal") else repr(value)[:_MAX_TEXT]
    shape = getattr(value, "shape", None)
    if shape is not None and hasattr(value, "dtype"):
        return "%s(shape=%s, dtype=%s)" % (kind.__name__, tuple(shape) if hasattr(shape, "__iter__") else shape, value.dtype)
    fields = getattr(value, "__dict__", None)
    if not isinstance(fields, dict):
        slots = [name for base in kind.__mro__ for name in (getattr(base, "__slots__", ()) or ()) if isinstance(name, str)]
        fields = {name: getattr(value, name, None) for name in slots if not name.startswith("__")}
    if isinstance(value, BaseException):
        return "%s(%s)" % (kind.__name__, ", ".join(_short(item, depth + 1) for item in value.args[:4]))
    if not fields:
        return kind.__name__ + "()"
    rows = ["%s=%s" % (name, "[hidden]" if _SECRET.search(name) else _short(item, depth + 1))
            for name, item in list(fields.items())[:_MAX_ATTRS]]
    return "%s(%s)" % (kind.__name__, ", ".join(rows) + (", ..." if len(fields) > _MAX_ATTRS else ""))


def _safe(value):
    try:
        return _short(value)
    except Exception:
        return "<" + type(value).__name__ + ">"


def _turn_to_copy(real, copy):
    norm = os.path.normcase
    real = norm(os.path.abspath(real))

    def moved(path):
        full = norm(os.path.abspath(path)) if isinstance(path, str) and path else ""
        if full == real or full.startswith(real + os.sep):
            inside = os.path.abspath(path)[len(real):]
            if not re.search(r"[\\/](?:site-packages|\.venv|venv|node_modules)(?:[\\/]|$)", inside):
                return copy + inside
        return path
    sys.path[:] = [moved(path) for path in sys.path]
    for name, module in list(sys.modules.items()):  # setuptools' editable finders keep a name -> folder table
        if name.startswith("__editable__") and isinstance(getattr(module, "MAPPING", None), dict):
            module.MAPPING.update({key: moved(path) for key, path in module.MAPPING.items()})


class _Watch:
    def __init__(self, config):
        self.root = os.path.normcase(os.path.abspath(config["root"]))
        self.real = os.path.normcase(os.path.abspath(config["real"]))
        self.here = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
        self.files = {os.path.normcase(os.path.join(self.root, *name.split("/"))): name for name in config.get("files") or []}
        self.targets = {name: set(rows) for name, rows in (config.get("calls") or {}).items()}
        self.lines = bool(config.get("lines"))
        self.known, self.counts, self.open, self.escaped = {}, {}, {}, set()
        self.limit = int(config.get("limit") or 400)
        self.out = os.open(os.path.join(config["out"], "%d-%s.jsonl" % (os.getpid(), os.urandom(3).hex())),
                           os.O_CREAT | os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0))
        self.order = 0
        self.write(k="python")

    def write(self, **row):
        # One write per record, so a program that ends with os._exit or is stopped keeps what it did.
        try:
            os.write(self.out, (json.dumps(row) + "\n").encode("utf-8"))
        except Exception:
            pass

    def file_of(self, code):
        name = code.co_filename
        if name not in self.known:
            full = os.path.normcase(os.path.abspath(name)) if not name.startswith("<") else ""
            self.known[name] = self.files.get(full)
            if full.startswith(self.real + os.sep) and not full.startswith((self.root + os.sep, self.here + os.sep)) and name not in self.escaped \
                    and not re.search(r"[\\/](?:site-packages|\.venv|venv|node_modules)[\\/]", full):
                self.escaped.add(name)
                self.write(k="escaped", f=full[len(self.real) + 1:].replace(os.sep, "/"))
            if self.known[name]:
                self.write(k="loaded", f=self.known[name])
        return self.known[name]

    def wanted(self, code, file):
        names = self.targets.get(file)
        return bool(names) and (getattr(code, "co_qualname", code.co_name) in names or code.co_name in names and not hasattr(code, "co_qualname"))

    def begin(self, frame, code, file):
        key = (file, getattr(code, "co_qualname", code.co_name))
        self.counts[key] = self.counts.get(key, 0) + 1
        if self.counts[key] > self.limit:
            return
        import time
        count = code.co_argcount + code.co_kwonlyargcount + bool(code.co_flags & 4) + bool(code.co_flags & 8)
        names, local = code.co_varnames[:count], frame.f_locals
        given = [[name, "[hidden]" if _SECRET.search(name) else _safe(local.get(name))] for name in names]
        self.order += 1
        self.open[id(frame)] = {"frame": frame, "n": self.order, "f": file, "q": key[1], "given": given, "names": names,
                                "up": next(reversed([row["n"] for row in self.open.values()]), 0) if self.open else 0,
                                "yields": [], "at": time.perf_counter()}

    def end(self, frame, outcome, value):
        row = self.open.pop(id(frame), None)
        if row is None:
            return
        import time
        spent = time.perf_counter() - row["at"]
        local, changed = frame.f_locals, []
        for name, before in row["given"]:
            if before != "[hidden]" and before[:1] in "[{" or name == "self":
                after = _safe(local.get(name))
                if after != before:
                    changed.append([name, after])
        self.write(k="call", n=row["n"], up=row["up"], f=row["f"], q=row["q"], given=row["given"], how=outcome,
                   value=_safe(value) if outcome == "returned" else "%s: %s" % (type(value).__name__, str(value)[:200]),
                   yields=row["yields"], changed=changed, ms=round(spent * 1000, 3))


def _monitor(watch):
    mon = sys.monitoring
    tool = next(number for number in (4, 3, 2) if mon.get_tool(number) is None)
    mon.use_tool_id(tool, "neyvia-prove")
    event, off = mon.events, mon.DISABLE

    def start(code, _offset):
        file = watch.file_of(code)
        if not file:
            return off
        wanted = watch.wanted(code, file)
        if watch.lines or wanted:
            mon.set_local_events(tool, code, (event.LINE if watch.lines else 0) | (event.PY_RETURN | event.PY_YIELD if wanted else 0))
        if not wanted:
            return off
        watch.begin(sys._getframe(1), code, file)

    def line(code, number):
        file = watch.file_of(code)
        if file:
            watch.write(k="line", f=file, n=number, q=getattr(code, "co_qualname", code.co_name))
        return off

    def returned(code, _offset, value):
        watch.end(sys._getframe(1), "returned", value)

    def yielded(code, _offset, value):
        row = watch.open.get(id(sys._getframe(1)))
        if row is not None and len(row["yields"]) < 5:
            row["yields"].append(_safe(value))

    def unwound(code, _offset, error):
        if watch.open and watch.known.get(code.co_filename):
            watch.end(sys._getframe(1), "raised", error)

    for kind, callback in ((event.PY_START, start), (event.LINE, line), (event.PY_RETURN, returned), (event.PY_YIELD, yielded),
                           (event.PY_UNWIND, unwound)):
        mon.register_callback(tool, kind, callback)
    mon.set_events(tool, event.PY_START | (event.PY_UNWIND if watch.targets else 0))


def _trace(watch):
    """The same record for Python before 3.12, through the older and slower trace hook."""
    import threading
    raised = {}

    def local(frame, event, arg):
        file = watch.file_of(frame.f_code)
        if event == "line" and watch.lines:
            watch.write(k="line", f=file, n=frame.f_lineno, q=getattr(frame.f_code, "co_qualname", frame.f_code.co_name))
            raised.pop(id(frame), None)
        elif event == "exception":
            raised[id(frame)] = arg[1] if isinstance(arg[1], BaseException) else arg[0](arg[1])
        elif event == "return":
            error = raised.pop(id(frame), None)
            watch.end(frame, "raised" if error is not None and arg is None else "returned", error if error is not None and arg is None else arg)
        return local

    def begin(frame, event, _arg):
        file = watch.file_of(frame.f_code)
        if not file:
            return None
        if watch.wanted(frame.f_code, file):
            watch.begin(frame, frame.f_code, file)
        elif not watch.lines:
            return None
        return local
    sys.settrace(begin)
    threading.settrace(begin)


def _next_sitecustomize():
    """This file stands in front of any sitecustomize the environment already had; that one runs as it would have."""
    here = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
    for folder in sys.path:
        path = os.path.join(folder or ".", "sitecustomize.py")
        if os.path.normcase(os.path.abspath(folder or ".")) != here and os.path.isfile(path):
            with open(path, "rb") as handle:
                exec(compile(handle.read(), path, "exec"), {"__name__": "sitecustomize", "__file__": path})
            return


def _begin():
    path = os.environ.get("NEYVIA_PROVE_PROBE")
    if not path:
        return
    with open(path, encoding="utf-8") as handle:
        config = json.load(handle)
    import _neyvia_outside
    here = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:] = [folder for folder in sys.path if os.path.normcase(os.path.abspath(folder or ".")) != here or not folder]
    _turn_to_copy(config["real"], config["root"])
    if config.get("files"):
        watch = _Watch(config)
        _monitor(watch) if hasattr(sys, "monitoring") and not config.get("plain") else _trace(watch)
    _neyvia_outside.begin(config)


try:
    _begin()
except Exception:
    pass
try:
    _next_sitecustomize()
except ImportError:
    pass

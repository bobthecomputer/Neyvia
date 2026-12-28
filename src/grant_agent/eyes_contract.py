"""The shared, model-free Eyes/Ears finding contract (intent SPEC section 2)."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import time


def finding(check, where, value, limit=None, *, kind="broken", medium="screen", at=None,
            source="pixels", on_purpose=()):
    if kind not in {"broken", "unusual"}:
        raise ValueError("A finding must declare broken or unusual")
    row = dict(check=check, kind=kind, where=str(where), value=value, limit=limit,
               medium=medium, at=None if at is None else round(float(at), 6), source=source)
    if check in (on_purpose or ()):
        row["silenced"] = True
    return row


def blocks(row):
    return row["kind"] == "broken" and not row.get("silenced", False)


@lru_cache(maxsize=1)
def _format():
    manual = Path(__file__).resolve().parents[2] / "manuals/cl/laya-glance.cl"
    for line in manual.read_text(encoding="utf-8").splitlines():
        if line.startswith("-- @eyes-format "):
            return json.loads(line[len("-- @eyes-format "):])
    raise RuntimeError("The Eyes CL finding format is missing from laya-glance.cl")


def cl_line(row):
    values = {k: json.dumps(row.get(k), ensure_ascii=True, allow_nan=False)
              for k in ("check", "kind", "where", "value", "limit", "medium", "at", "source")}
    values["silenced"] = "true" if row.get("silenced") else "false"
    return _format()['finding'].format(**values)


def report(rows, *, source, started=None, complete=True, unknown=(), **extra):
    observed=_format()['observation'].format(source=json.dumps(source),complete=json.dumps(complete),
                                           unknown=json.dumps(list(unknown)[:8]))
    return {"schema": "neyvia.eyes.v1", "ok": True, "passed": complete and not any(map(blocks, rows)),
            "complete": complete, "findings": rows, "cl": "\n".join([observed,*map(cl_line, rows)]),
            "source": source, "unknown": list(unknown),
            "seconds": round(time.perf_counter() - started, 6) if started else 0, **extra}

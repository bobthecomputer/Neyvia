"""Run-bound native observations across the existing MCP process boundary.

The parent owns the initial metadata; the MCP gateway records results at dispatch
time. Only the matching run/root is consumed and hashes are re-read by the parent.
No transcripts, credentials or prior turn receipts are imported.
"""
import hashlib
import json
from types import SimpleNamespace

from .durability import atomic_write_json


def _path(gate, suffix):
    identity = hashlib.sha256(gate.run_id.encode()).hexdigest()
    return gate.root / ".agent_control" / "turn-completion" / (identity + suffix + ".json")


def start(gate):
    import time
    started = time.perf_counter()
    atomic_write_json(_path(gate, "-input"), {"runId": gate.run_id, "root": str(gate.root), "metadata": gate.metadata, "useGit": gate.use_git,
                                              "beganNs": gate.began_ns})
    gate.overhead_ms += (time.perf_counter() - started) * 1000


def attach(gateway):
    from .turn_completion import TurnCompletion
    identity = gateway.cl_task_id
    if not identity:
        return
    # Locate by the task id, not an arbitrary model-supplied receipt path.
    stub = SimpleNamespace(run_id=identity, root=gateway.root.resolve())
    path = _path(stub, "-input")
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 8_000_000:
        return
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("runId") != identity or manifest.get("root") != str(stub.root):
        return
    # Reuse the parent's baseline. Rediscovering it in the MCP worker both
    # wastes a git launch and loses edits made before lazy gateway construction.
    gate = TurnCompletion(stub.root, run_id=identity, initial_metadata=manifest["metadata"], use_git=manifest.get("useGit"),
                          began_ns=manifest.get("beganNs") or 1)
    gate.publish_native = True
    gate.attach_gateway(gateway)


def publish(gate):
    atomic_write_json(_path(gate, "-native"), {"runId": gate.run_id, "root": str(gate.root),
        "calls": gate.calls, "checks": gate.checks, "ui": gate.ui, "overheadMs": gate.overhead_ms})


def merge(gate):
    path = _path(gate, "-native")
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 8_000_000:
        return
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if value.get("runId") != gate.run_id or value.get("root") != str(gate.root):
            return
        counts = getattr(gate, "native_counts", (0, 0, 0))
        for key, seen in zip(("calls", "checks", "ui"), counts):
            getattr(gate, key).extend(value[key][seen:])
        gate.native_counts = tuple(len(value[k]) for k in ("calls", "checks", "ui"))
        gate.calls.sort(key=lambda call: call.get("atNs", 0))
        gate.native_overhead_ms = value["overheadMs"]
    except (OSError, ValueError, KeyError, TypeError):
        # An incomplete journal cannot clear acceptance; the ordinary gate still
        # requires fresh command evidence or CL observers.
        return

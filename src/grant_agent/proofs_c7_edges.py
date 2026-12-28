"""c7-edges area: the adversarial campaign's local effect journeys (edge_journeys.run) as one area self-check.

The campaign itself (scripts/verify_c7_edges.py) needs assigned ports and the whole schema matrix; this adapter runs only
the real journeys that witness the area's own contracts, so the area gets a per-area receipt and neyvia.verify.area can
answer for it. A contract passes only when every journey that names it ran and passed.
"""

from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path


def _closed_port() -> int:
    """A loopback port with no listener, for the offline journey (it observes a refused TCP connect).

    Under the gate only its assigned ports may be touched, so one of those is used; standalone, an ephemeral one."""
    from .proof_ports import ALLOWED_ENV
    if os.environ.get(ALLOWED_ENV):
        from .edge_journeys import offline_endpoint_error
        for port in json.loads(os.environ[ALLOWED_ENV]):
            try:
                offline_endpoint_error(port)
                return port
            except ValueError:
                continue
        raise RuntimeError("every assigned proof port has a listener; the offline journey needs one without")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    from .edge_journeys import run
    manifest = json.loads((Path(__file__).resolve().parents[2] / "config/proofs/c7-edges.json").read_text(encoding="utf-8"))
    own = [row["id"] for row in manifest["contracts"] if wants(row["id"])]
    if not own:
        return {"ok": False, "cases": [], "contracts": [], "error": "no c7-edges contract selected"}
    root = (Path(scratch or tempfile.mkdtemp(prefix="proofs-c7-")) / "c7").resolve()
    previous = os.environ.get("NEYVIA_C7_PORT")
    os.environ["NEYVIA_C7_PORT"] = str(_closed_port())
    try:
        rows = run(root)
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_C7_PORT", None)
        else:
            os.environ["NEYVIA_C7_PORT"] = previous
    cases = []
    for identity in own:
        witnesses = [row for row in rows if identity in row["contracts"]]
        failed = [row["id"] + ": " + str(row["detail"]) for row in witnesses if row["status"] != "passed"]
        ok = bool(witnesses) and not failed
        cases.append({"id": identity, "contracts": [identity], "ok": ok,
                      "observed": {"journeys": [row["id"] for row in witnesses], "categories": sorted({row["category"] for row in witnesses}),
                                   **({"failed": failed} if failed else {}), **({} if witnesses else {"error": "no journey witnesses it"})}})
    return {"ok": all(case["ok"] for case in cases), "cases": cases,
            "contracts": [case["id"] for case in cases if case["ok"]],
            "failed": [[case["id"], case["observed"].get("failed") or case["observed"].get("error")] for case in cases if not case["ok"]],
            "boundary": "real workspace writes and a read-only gateway on a scratch root; the schema matrix stays with scripts/verify_c7_edges.py"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))

"""Read installed learning preflights without starting a service or changing state."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import socket
import sys
import urllib.error
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(args.backend.resolve() / "src"))
    from grant_agent.laya_host import LayaHost, load_config

    host = LayaHost(args.workspace, load_config(args.workspace))
    reason = host._preflight()  # Observation only. Never call start/restart.
    ports = {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for port in sorted({host.port}):
        with socket.socket() as probe:
            probe.settimeout(.5)
            listening = probe.connect_ex(("127.0.0.1", port)) == 0
        try:
            with opener.open(f"http://127.0.0.1:{port}/v1/health", timeout=2) as response:
                observation = {"httpStatus": response.status, "body": json.load(response)}
        except (OSError, ValueError) as exc:
            cause = getattr(exc, "reason", exc)
            observation = {"errorType": type(exc).__name__, "error": str(cause),
                           "causeType": type(cause).__name__, "errno": getattr(cause, "errno", None),
                           "winerror": getattr(cause, "winerror", None)}
        ports[str(port)] = {"listening": listening, **observation}
    value = {"schema": "neyvia.installed-learning-diagnosis.v1", "readOnly": True,
             "backend": str(args.backend.resolve()), "workspace": str(args.workspace.resolve()),
             "configuredPort": host.port,
             "preflight": {"reason": reason, "problem": host.problem, "detail": host.detail},
             "ports": ports}
    core = args.backend / "rust/evolver-core/target/debug/evolver-text-core.exe"
    value["evolverCore"] = {"path": str(core), "present": core.is_file()}
    service_log = args.workspace / ".neyvia/laya/service.log"
    if service_log.is_file():
        # Keep only exception lines, not arbitrary prompts or interaction data.
        value["startupErrors"] = [line for line in service_log.read_text(encoding="utf-8", errors="replace").splitlines()
                                  if line.startswith(("FileNotFoundError:", "ValueError:", "ModuleNotFoundError:"))][-5:]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(value, indent=2))


if __name__ == "__main__":
    main()

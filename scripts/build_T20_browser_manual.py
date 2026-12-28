"""Compile the authored Browser manual and validate its live tool bindings."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from grant_agent.cl.manuals import cl_to_manual
from grant_agent.native_tools import NativeToolRegistry
from grant_agent.neyvia_manuals import validate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    authored = REPO / "manuals/cl/browser.cl"
    data = cl_to_manual(authored.read_text(encoding="utf-8"))
    registry = NativeToolRegistry(REPO / ".agent_control/T20/manual-authoring")
    result = validate(data, registry)
    source = REPO / "manuals/browser.manual.json"
    if args.check:
        if not source.exists() or json.loads(source.read_text(encoding="utf-8")) != data:
            raise ValueError("Compiled Browser manual differs from its authored CL source")
    else:
        encoded = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        source.write_text(encoded, encoding="utf-8")
        (REPO / "config/browser.manual.contract.json").write_text(encoded, encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()

"""Run a game-art recipe (a JSON list of Image Studio calls) through neyvia.cl, the route agents use, with LAYA's goal on every step.

A mod's art pipeline is data, not a script: each step names a game-art action and its arguments, and this runner sends
it to the real stdio MCP (neyvia_mcp_bootstrap.py) as CL lines. Every step gets a G: goal LAYA must meet on the file the
step writes (pow2 for an atlas sheet; the step's own brief when it gives "laya"), and the CL host admits the mutation
through the Image Studio manual and observes it through the game-art effect family. A receipt with every step, its
time and the sha256 of each output is written next to the recipe.

Recipe file::

    {"root": "D:/mods/stands",                       # the workspace the calls may read and write in
     "steps": [
       {"tool": "image.slice", "args": {"source": "art/hud-kit.png", "out": "work/kit", "names": {"hud/frame": [0, 0]}}},
       {"tool": "image.pixelize", "args": {"sources": ["work/kit/hud/frame.png"], "outDir": "work/tiles", "scale": 4, "colors": 24}},
       {"tool": "image.atlas", "args": {"folder": "work/tiles", "out": "overlay/stands", "name": "ui"}},
       {"tool": "image.layout_preview", "args": {"layout": "layouts/hud.json", "data": "mock-hud.json",
                                                 "atlas": "overlay/stands/ui.json", "out": "previews/hud.png"}},
       {"tool": "image.pixelize", "args": {"source": "art/portrait.png", "out": "work/portrait.png", "size": "64x64", "colors": 32},
        "laya": {"maxColours": 32, "hardAlpha": true}}]}

Relative paths resolve against root. Usage: python scripts/gameart_recipe.py recipe.json [--receipt out.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs  # noqa: E402

TOOLS = {"image.pixelize", "image.recolor", "image.slice", "image.atlas", "image.atlas_patch", "image.layout_preview", "image.judge", "image.assets"}
PATH_KEYS = {"source", "out", "outDir", "folder", "page", "atlas", "layout", "background", "project"}


def absolute(tool: str, args: dict, root: Path) -> dict:
    def fix(key, value):
        if key == "background" and tool != "image.layout_preview":
            return value
        if key in PATH_KEYS and isinstance(value, str) and value and not value.startswith("#"):
            return str((root / value).resolve()) if not Path(value).is_absolute() else value
        if key == "sources" and isinstance(value, list):
            return [fix("source", item) for item in value]
        if key == "data" and isinstance(value, str):
            return fix("source", value)
        if key == "tiles" and isinstance(value, list):
            return [{**row, **({"path": fix("source", row["path"])} if isinstance(row, dict) and row.get("path") else {})} for row in value]
        return value
    return {key: fix(key, value) for key, value in args.items()}


def written(tool: str, args: dict) -> list[Path]:
    if tool == "image.atlas":
        return [Path(args["out"]) / (args.get("name", "atlas") + ".png")]
    if tool == "image.slice":
        return [Path(args["out"]) / "slices.json"]
    if args.get("outDir"):
        return [Path(args["outDir"]) / (Path(s).stem + ".png") for s in args["sources"]]
    return [Path(args["out"])] if args.get("out") else []


def goal(tool: str, args: dict, brief: dict) -> str:
    if tool == "image.judge":
        return f'G: image.ledger(project={json.dumps(args.get("project", ""))}).ok == true'
    if tool == "image.slice":
        return f'G: image.check(path={json.dumps(args["source"])}).ok == true'
    if tool == "image.assets":
        return 'G: image.jobs().ok == true'
    brief = {**({"pow2": True} if tool == "image.atlas" else {}), **brief}
    extra = "".join(f", {key}={json.dumps(value)}" for key, value in brief.items())
    return f'G: image.check(path={json.dumps(str(written(tool, args)[0]))}{extra}).goal == true'


class Host:
    def __init__(self, root: Path):
        env = {**os.environ, "PYTHONPATH": str(REPO / "src"), "NEYVIA_TOOL_AUTO_UPDATE": "0", "NEYVIA_COORDINATOR_AUTOSTART": "0",
               "FLUXIO_WATCHDOG_AUTOSTART": "0"}
        self.process = subprocess.Popen([sys.executable, str(REPO / "src/grant_agent/neyvia_mcp_bootstrap.py"), "--root", str(root),
                                         "--permission-mode", "full-access", "--session-id", "gameart-recipe"], cwd=REPO, env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                        **hidden_windows_subprocess_kwargs())
        self.answers: queue.Queue = queue.Queue()
        threading.Thread(target=lambda: [self.answers.put(json.loads(line)) for line in self.process.stdout if line.startswith("{")],
                         daemon=True).start()
        self.sequence = 0
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "gameart-recipe", "version": "1"}})
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.process.stdin.flush()

    def rpc(self, method: str, params: dict, timeout: float = 1200) -> dict:
        self.sequence += 1
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params}) + "\n")
        self.process.stdin.flush()
        while True:
            answer = self.answers.get(timeout=timeout)
            if answer.get("id") == self.sequence:
                return answer

    def cl(self, lines: str) -> tuple[dict, bool]:
        answer = self.rpc("tools/call", {"name": "neyvia.cl", "arguments": {"actionId": f"gameart-recipe-{self.sequence + 1}", "lines": lines}})
        if answer.get("error"):
            return {"error": answer["error"]}, True
        result = answer["result"]
        value = result.get("structuredContent") or json.loads(result["content"][0]["text"])
        return value, bool(result.get("isError")) or value.get("ok") is False

    def close(self) -> None:
        self.process.stdin.close()
        self.process.terminate()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("recipe")
    parser.add_argument("--receipt")
    options = parser.parse_args(argv)
    path = Path(options.recipe).resolve()
    recipe = json.loads(path.read_text(encoding="utf-8"))
    root = Path(recipe.get("root") or path.parent).resolve()
    steps = recipe["steps"] if isinstance(recipe, dict) else recipe
    unknown = [step.get("tool") for step in steps if step.get("tool") not in TOOLS]
    if unknown:
        raise SystemExit(f"Not a game-art action: {', '.join(map(str, unknown))} (use {', '.join(sorted(TOOLS))})")
    host = Host(root)
    receipts, started, failed = [], time.time(), False
    try:
        for index, step in enumerate(steps, 1):
            args = absolute(step["tool"], step.get("args") or {}, root)
            lines = goal(step["tool"], args, step.get("laya") or {}) + "\n" + step["tool"] + "(" + ", ".join(
                f"{key}={json.dumps(value)}" for key, value in args.items()) + ")"
            t = time.time()
            value, failed = host.cl(lines)
            files = [{"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in written(step["tool"], args) if p.is_file()]
            receipts.append({"step": index, "tool": step["tool"], "ok": not failed, "seconds": round(time.time() - t, 1), "files": files,
                             **({"error": value} if failed else {})})
            print(f"{index:3d} {step['tool']:<22} {'ok' if not failed else 'FAILED'} {receipts[-1]['seconds']}s", flush=True)
            if failed:
                break
    finally:
        host.close()
    receipt = {"recipe": str(path), "root": str(root), "route": "neyvia_mcp_bootstrap.py stdio -> neyvia.cl", "ok": not failed,
               "seconds": round(time.time() - started, 1), "steps": receipts}
    target = Path(options.receipt) if options.receipt else path.with_name(path.stem + ".receipt.json")
    target.write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(json.dumps({"ok": receipt["ok"], "steps": len(receipts), "seconds": receipt["seconds"], "receipt": str(target)}))
    return 0 if receipt["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

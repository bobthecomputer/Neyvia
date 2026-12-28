"""Replay the local image measurements through both bundled MCP clients and a private backend."""

import argparse
from datetime import datetime, timezone
import hashlib
from http.server import ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import uuid

from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))


def run(media, sheet, output):
    for key in list(os.environ):
        if key.startswith(("NEYVIA_", "NX_", "FLUXIO_")):
            del os.environ[key]
    base = (REPO / ".agent_control/proofs").resolve()
    assert base.is_relative_to(REPO)
    base.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="cl45-image-", dir=base)).resolve()
    assert root.parent == base and output.resolve().is_relative_to(REPO)
    os.environ.update(
        NEYVIA_UI_STATE_ROOT=str(root),
        NEYVIA_PROOF_ROOT=str(root),
        NEYVIA_TOOL_AUTO_UPDATE="0",
        NEYVIA_COORDINATOR_AUTOSTART="0",
        FLUXIO_WATCHDOG_AUTOSTART="0",
        CLAUDE_CONFIG_DIR=str(root / "claude"),
        CODEX_HOME=str(root / "codex"),
        USERPROFILE=str(root / "home"),
        HOME=str(root / "home"),
    )
    from grant_agent.proof_credential_guard import install, prepare_broker_fixture

    install(root)
    prepare_broker_fixture(root)
    from grant_agent.web_backend import FluxioWebBackend, make_handler

    sid = "mcp-" + str(os.getpid())
    folder = root / "claude/projects/image"
    folder.mkdir(parents=True)
    (folder / (sid + ".jsonl")).write_text(
        json.dumps(
            {
                "type": "user",
                "uuid": str(uuid.uuid4()),
                "sessionId": sid,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "cwd": str(root),
                "message": {"role": "user", "content": "Observe frames"},
            }
        )
        + "\n"
    )
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(FluxioWebBackend(root, root / "static"))
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    clients = []
    for rel in ["plugins/neyvia-core", "plugins/neyvia/core"]:
        spec = importlib.util.spec_from_file_location(
            "image_mod_" + str(len(clients)), REPO / rel / "mcp/neyvia_mcp.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        client = mod.Server(mod.Backend("http://127.0.0.1:" + str(server.server_port)))
        client.tools()
        clients.append((rel, client))
    receipts = []

    def observe(label, source, *, layer="image", direct=False, reset=False, client=0):
        rel, plugin = clients[client]
        args = {"layer": layer, "source": source}
        if reset:
            args["reset"] = True
        expr = (
            "perception.observe("
            + ", ".join(k + "=" + json.dumps(v) for k, v in args.items())
            + ")"
        )
        tool = "neyvia.perception.observe" if direct else "neyvia.cl"
        arguments = args if direct else {"lines": expr}
        start = time.perf_counter()
        reply = plugin.call("tools_call", {"tool": tool, "arguments": arguments})
        ms = round((time.perf_counter() - start) * 1000, 2)
        body = reply["content"][0]["text"]
        rows = [
            line
            for line in body.splitlines()
            if line.startswith(("E ", "D ", "S image"))
        ]
        if reply.get("isError") or not rows:
            raise RuntimeError(label + " failed: " + body[:1000])
        record = {
            "at": datetime.now(timezone.utc).isoformat(),
            "case": label,
            "mod": rel,
            "tool": tool,
            "arguments": arguments,
            "sha256": hashlib.sha256((root / source["path"]).read_bytes()).hexdigest(),
            "ms": ms,
            "rows": rows,
        }
        receipts.append(record)
        print(label, ms, rows[:2], flush=True)
        return rows

    try:
        paths = sorted((media / "frames").glob("*.png"))
        if len(paths) != 26:
            raise ValueError("Expected the supplied 26 beat stills")
        for i, p in enumerate(paths):
            shutil.copyfile(p, root / p.name)
            observe(p.stem, {"path": p.name}, client=i % 2)
        for i in range(5):
            observe(
                "warm-" + str(i),
                {"path": paths[10].name},
                direct=bool(i % 2),
                client=i % 2,
                reset=True,
            )
        shutil.copyfile(sheet, root / "sheet.png")
        observe("sprite", {"path": "sheet.png"})
        im = Image.open(paths[2]).convert("RGB")
        font = ImageFont.truetype("arialbd.ttf", 60)
        for defect in ("cut", "overlap", "low"):
            target = root / (defect + ".png")
            im.save(target)
            observe(defect + "-base", {"path": target.name})
            edited = im.copy()
            pen = ImageDraw.Draw(edited)
            if defect == "cut":
                pen.text((1670, 155), "BOUNDARY", font=font, fill="white")
            elif defect == "overlap":
                pen.text((150, 190), "DOCUMENT", font=font, fill="white")
                pen.rectangle((125, 220, 560, 224), fill="#cb4949")
            else:
                pen.text((170, 190), "Muted label", font=font, fill="#575a58")
            edited.save(target)
            observe(defect + "-edit", {"path": target.name}, client=1)
        observe("compare", {"path": "cut.png", "compareTo": paths[2].name}, direct=True)
        frames = [Image.new("RGB", (150, 100), "white") for _ in range(2)]
        ImageDraw.Draw(frames[1]).rectangle((10, 20, 39, 49), fill="black")
        frames[0].save(
            root / "animation.gif",
            save_all=True,
            append_images=frames[1:],
            duration=100,
        )
        observe("animation", {"path": "animation.gif"}, direct=True, client=1)
        shutil.copyfile(media / "features-v5.mp4", root / "film.mp4")
        observe("timeline-hold", {"path": "film.mp4", "time": 65.067}, layer="video")
        # Verify the named outcomes against the actual MCP text delivered to the model.
        cases = {r["case"]: r for r in receipts}
        assert all(any(" text " in row for row in cases[p.stem]["rows"]) for p in paths)
        for label, needle in (
            ("02-f96", 'text "Is it?"'),
            ("sprite", "grid rows=3 columns=7"),
            ("animation", "pixels=900 at=10,20,30,30"),
            ("timeline-hold", "1920x1080"),
        ):
            row = next(row for row in cases[label]["rows"] if needle in row)
            print(label, cases[label]["ms"], row, flush=True)
        assert sum(" cell " in row for row in cases["sprite"]["rows"]) == 21
        for label, expected in (
            ("cut", "cut-text,clipped-content"),
            ("overlap", "overlap"),
            ("low", "low-contrast"),
        ):
            ops = [
                json.loads(row[2:])
                for row in cases[label + "-edit"]["rows"]
                if row.startswith("D ")
            ]
            faults = [
                op["value"]
                for op in ops
                if str(op.get("value", "")).startswith(("defect ", "candidate "))
            ]
            assert len(faults) == 1 and expected in faults[0], faults
        from grant_agent.proofs_manual_checks_perception import (
            checked,
            check_perception,
            _service,
        )

        checked(
            receipts,
            "perception.manual",
            "perception.manual.checks-observe-goal",
            check_perception,
            _service(root / "contract"),
        )
        reply = clients[0][1].call("cl", {"lines": 'help("perception")'})
        help_rows = [line for line in reply["content"][0]["text"].splitlines() if "compareTo" in line]
        assert help_rows and not reply.get("isError"), reply
        receipts.append({"case":"help","rows":help_rows})
        output.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in receipts),
            encoding="utf-8",
        )
    finally:
        server.shutdown()
        server.server_close()
        print(root, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--media", type=Path, required=True)
    parser.add_argument("--sheet", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.media, args.sheet, args.output)

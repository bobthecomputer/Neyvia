"""Measure real local plugin calls on a film and two same-path fault edits."""
import argparse
from collections import Counter
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import ThreadingHTTPServer

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("film", type=Path)
    args = parser.parse_args()
    original = args.film.resolve(strict=True)
    for k in list(os.environ):
        if k.startswith(("NEYVIA_", "NX_", "FLUXIO_")):
            del os.environ[k]
    parent = (REPO / ".agent_control/proofs").resolve()
    assert parent.is_relative_to(REPO)
    parent.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=parent, prefix="film-review-")).resolve()
    assert root.parent == parent
    print(root, flush=True)
    os.environ.update(NEYVIA_UI_STATE_ROOT=str(root), NEYVIA_PROOF_ROOT=str(root),
        NEYVIA_RUNS_ROOT=str(root / "runs"), NEYVIA_RESOURCE_DIR=str(root / "resources"),
        NEYVIA_TOOL_AUTO_UPDATE="0", NEYVIA_COORDINATOR_AUTOSTART="0", FLUXIO_WATCHDOG_AUTOSTART="0",
        CLAUDE_CONFIG_DIR=str(root / "claude"), CODEX_HOME=str(root / "codex"),
        HOME=str(root / "home"), USERPROFILE=str(root / "home"))
    from grant_agent.proof_credential_guard import install, prepare_broker_fixture
    install(root)
    prepare_broker_fixture(root)
    from grant_agent.web_backend import FluxioWebBackend, make_handler
    sid = "mcp-" + str(os.getpid())
    folder = root / "claude/projects/film"
    folder.mkdir(parents=True)
    (folder / (sid + ".jsonl")).write_text(json.dumps(dict(type="user", uuid=str(uuid.uuid4()),
        sessionId=sid, timestamp="2026-12-02T07:00:00Z", cwd=str(root),
        message={"role":"user","content":"Review film"})) + "\n")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(FluxioWebBackend(root, root / "static")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        routes = ["plugins/neyvia/mcp/neyvia_mcp.py", "plugins/neyvia-core/mcp/neyvia_mcp.py"]
        clients = []
        for i, route in enumerate(routes):
            spec = importlib.util.spec_from_file_location("review_mod_" + str(i), REPO / route)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            client = mod.Server(mod.Backend("http://127.0.0.1:" + str(server.server_port)))
            client.tools()
            clients.append(client)
        dest = root / "review.mp4"
        shutil.copyfile(original, dest)
        def call(i, name, args):
            reply = clients[i].call("tools_call", {"tool":name, "arguments":args})
            body = reply["content"][0]["text"]
            if reply.get("isError"):
                raise RuntimeError(body[:1500])
            return body

        help_text = call(0, "neyvia.cl", {"lines":'help("video")'})
        assert 'video.review' in help_text
        applied = {}
        for seq, label in enumerate(["original", "picture-edit", "sound-edit", "unchanged", "full-replay"]):
            command = None
            if seq == 1:
                overlay = ("drawtext=fontfile='C\\:/Windows/Fonts/arialbd.ttf':text=BOUNDARY:"
                      "fontsize=82:fontcolor=white:x=w-tw+30:y=64:enable='between(n,300,359)'")
                # freezeframes takes a second input as its freeze source.
                graph = ("[0:v]split=2[a][b];[a][b]freezeframes=first=1200:last=1219:replace=1200,"
                         + overlay
                         + ",drawbox=color=black:t=fill:enable='eq(n,1800)'[out]")
                command = ["ffmpeg","-v","error","-nostdin","-i",str(original),"-filter_complex",graph,
                           "-map","[out]","-map","0:a:0","-c:v","libx264","-threads","4","-preset",
                           "ultrafast","-qp","0","-c:a","copy",str(root/"picture.mp4")]
            if seq == 2:
                command = ["ffmpeg","-v","error","-nostdin","-i",str(root/"picture.mp4"),"-c:v","copy",
                           "-af","volume=0:enable='between(t,0,5)+between(t,30,33)'",
                           "-c:a","aac","-b:a","256k",str(root/"sound.mp4")]
            if command:
                subprocess.run(command, timeout=180, check=True, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                shutil.copyfile(command[-1],dest)
            i = seq % 2
            name = "neyvia.video.review" if seq < 2 else "neyvia.cl"
            arguments = {"path":"review.mp4"} if seq < 2 else {"lines":'video.review(path="review.mp4")'}
            if label == "full-replay":
                arguments = {"lines":'video.review(path="review.mp4", reset=true)'}
            start = time.perf_counter()
            body = call(i, name, arguments)
            elapsed = time.perf_counter() - start
            (root/(label+".reply")).write_text(body,encoding="utf8")
            if name == "neyvia.cl":
                if "R video.review ok" not in body or "S video.review " not in body:
                    raise RuntimeError(body[-1600:])
                import re
                manifest = json.loads(re.search(r'^S video.review .* manifest=(.+)$',body,re.M)[1])
            else:
                manifest = json.loads(body)["manifestPath"]
            folder = Path(manifest).parent
            result = json.loads((folder/"result.json").read_bytes())
            assert result["mode"] == ("full" if label in ("original", "full-replay") else "delta")
            assert elapsed < result["coverage"]["duration"], (elapsed, label)
            if label == "picture-edit":
                for rule, a, b in [("cut-text",10,12),("frozen-hold",40,40.667),("black",60,60.033)]:
                    assert any(f["rule"] == rule and f["start"] == a and f["end"] == b for f in result["findings"])
            if label == "sound-edit":
                assert any(f["rule"] == "silence" and 30 <= f["start"] < 30.2 and f["end"] == 33 for f in result["findings"])
            if label == "unchanged":
                assert not any(result[k] for k in ("findings","withdraw","frames","reviewedRows","patchOperations"))
            if label == "full-replay":
                assert applied == {(f["key"],f["rule"]): f for f in result["findings"]}
            else:
                removed = set(result["withdraw"])
                applied = {k:v for k,v in applied.items() if k[0] not in removed}
                applied.update({(f["key"],f["rule"]): f for f in result["findings"]})
            counts = dict(Counter(f["rule"] for f in result["findings"]))
            with dest.open("rb") as source:
                digest = hashlib.file_digest(source,"sha256").hexdigest()
            row = dict(label=label, route=routes[i], tool=name, arguments=arguments,
                       command=command, inputSha256=digest,
                       elapsedSeconds=elapsed, counts=counts, result=result)
            with (root/"runs.jsonl").open("a",encoding="utf8") as out:
                out.write(json.dumps(row,ensure_ascii=False)+"\n")
            print(label, round(elapsed,3), counts, result["reviewedRows"], len(result["frames"]), flush=True)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()

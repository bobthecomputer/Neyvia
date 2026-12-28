"""Forty first calls by an agent that has the right idea and imperfect arguments: how many work at once, and how many
round trips the others take.

Plays bench/first-calls.json as an outside agent: this build's own pack server over stdio, a real Neyvia service on a
free port, an empty state and home folder, and a small project folder as the agent's working folder. `--repo` plays an
older build the same way (its exact tools only), so the two numbers come from the same script and the same calls.

    python scripts/tool_first_calls.py --surface doors
    python scripts/tool_first_calls.py --surface exact --repo <folder with an older build>

After a first call that did not work, the player does the least an agent can do: send the filled-in example when the
answer carries one (one more round trip), else search when the name was wrong, read the tool's inputs, and call again.
No model is started: a helper start stops at a stand-in broker.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ASKED = re.compile(r"requires_?approval|requiresApproval|approval_required|waiting_approval|needs_approval|mutation_grant|cl_goal_required", re.I)


def project(folder: Path) -> Path:
    """The small project the agent works in."""
    for name in ("src", "shots", "sounds", "notes"):
        (folder / name).mkdir(parents=True)
    (folder / "README.md").write_text("# Small shop demo\n\nA seamless way to buy one lamp.\n", encoding="utf-8")
    (folder / "src/app.py").write_text("PRICE = 12\n\n\ndef total_price(count):\n    return PRICE * count\n\nprint(total_price(2))\n", encoding="utf-8")
    (folder / "notes/draft.txt").write_text("draft\n", encoding="utf-8")
    (folder / "notes/old.txt").write_text("old\n", encoding="utf-8")
    (folder / "report.html").write_text("<!doctype html><title>Report</title><p>Two lamps sold.</p>\n", encoding="utf-8")
    from PIL import Image, ImageDraw
    picture = Image.new("RGB", (320, 180), (24, 30, 44))
    ImageDraw.Draw(picture).rectangle((90, 70, 230, 110), fill=(230, 170, 60))
    picture.save(folder / "shots/menu.png")
    with wave.open(str(folder / "sounds/coin.wav"), "wb") as sound:
        sound.setparams((1, 2, 44100, 0, "NONE", ""))
        import math
        import struct
        sound.writeframes(b"".join(struct.pack("<h", int(12000 * math.sin(i * 0.12) * max(0, 1 - i / 13000))) for i in range(13000)))
    return folder


class Agent:
    """One outside agent's MCP connection: the installed pack's server over stdio."""

    def __init__(self, pack: Path, folder: Path, home: Path, state: Path, port: int):
        from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs
        from grant_agent.worker_wall import walled_env
        env = walled_env(state_root=state, port=port)
        env.update(NEYVIA_PACK_SESSION="first-calls", NEYVIA_HARNESS="codex", NEYVIA_MCP="1", HOME=str(home), USERPROFILE=str(home),
                   CODEX_HOME=str(home / ".codex"), PYTHONUTF8="1")
        self.process = subprocess.Popen([sys.executable, "-B", str(pack / "mcp/pack_server.py")], cwd=folder, env=env, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", **hidden_windows_subprocess_kwargs())
        self.count = 0
        self.hello = self.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "first-calls", "version": "1"}})
        self.tools = self.send("tools/list", {})["tools"]
        self.direct = {row["name"] for row in self.tools}

    def send(self, method: str, params: dict) -> dict:
        self.count += 1
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.count, "method": method, "params": params}) + "\n")
        self.process.stdin.flush()
        while True:
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError("the pack server stopped")
            message = json.loads(line)
            if message.get("id") == self.count:
                return message["result"] if "result" in message else {"isError": True, "content": [{"type": "text", "text": json.dumps(message["error"])}]}

    def call(self, name: str, arguments: dict) -> tuple[bool, str]:
        flat = name.removeprefix("neyvia.").replace(".", "_")
        if flat in self.direct:
            answer = self.send("tools/call", {"name": flat, "arguments": arguments})
        else:
            answer = self.send("tools/call", {"name": "tools_call", "arguments": {"tool": name, "arguments": arguments}})
        text = "\n".join(row.get("text", "") for row in answer.get("content") or [])
        return bool(answer.get("isError")), text


def worked(row: dict, failed: bool, text: str) -> bool:
    """The answer holds what was asked, or the call stands at the owner's approval with nothing left to repair."""
    if re.search(r'"status":\s*"(inputs_needed|which_one|changes_something|confirm_target|menu|not_here)"', text):
        return False
    if row.get("gate") and ASKED.search(text) and "cl_goal_required" not in text:
        return True
    return not failed and not re.search(r'^\s*\{\s*"ok":\s*false', text) and bool(re.search(row["expect"], text, re.I))


def play(agent: Agent, row: dict, surface: str, folder: Path) -> dict:
    fill = lambda value: json.loads(json.dumps(value).replace("$W", str(folder).replace("\\", "/")))  # noqa: E731
    name, arguments = row["door"] if surface == "doors" else row["exact"]
    failed, text = agent.call(("neyvia." if surface == "doors" else "") + name, arguments)
    result = {"want": row["want"], "sent": [name, arguments], "first": worked(row, failed, text), "trips": 1, "answer": text[:600]}
    if result["first"]:
        return {**result, "solved": True}
    right, given = fill(row["right"])
    if "example" in text or "which_one" in text or "recipe" in text or "confirm_target" in text:
        pass  # the answer says what to send: one more call
    elif re.search(r"unknown|not (?:offered|registered|available)|no tool|not found", text, re.I) and not re.search(r"argument", text, re.I):
        agent.call("tools_search", {"query": row["want"]})
        agent.call("tools_describe", {"name": right})
        result["trips"] += 2
    else:
        agent.call("tools_describe", {"name": right})
        result["trips"] += 1
    if "cl_goal_required" in text:  # the same change again as the CL line the refusal carries
        line = right.removeprefix("neyvia.") + "(" + ", ".join(f"{key}={json.dumps(value)}" for key, value in given.items()) + ")"
        failed, text = agent.call("neyvia.cl", {"lines": "do " + line})
    else:
        failed, text = agent.call(right, given)
    result["trips"] += 1
    return {**result, "solved": worked(row, failed, text), "lastAnswer": text[:600]}


def tokens(text: str) -> int:
    try:
        import tiktoken
        return len(tiktoken.get_encoding("o200k_base").encode(text))
    except Exception:
        return len(text) // 4


def seen_at_start(agent: Agent, home: Path) -> dict:
    """What a new session reads before its first word: the server's instructions, the listed tools, the skill list and
    the block the pack adds to the agent's own instruction file."""
    skills = []
    for path in sorted((home / ".agents/skills").glob("*/SKILL.md")):
        head = path.read_text(encoding="utf-8").split("---", 2)[1]
        skills.append("- " + "".join(re.findall(r"^(?:name|description):\s*(.*)$", head, re.M)[:1]) + ": "
                      + "".join(re.findall(r"^description:\s*(.*)$", head, re.M)))
    block = (home / ".codex/AGENTS.md").read_text(encoding="utf-8")
    rows = {"instructions": tokens(agent.hello.get("instructions", "")), "tools": tokens(json.dumps(agent.tools, ensure_ascii=False)),
            "skillList": tokens("\n".join(skills)), "packBlock": tokens(block)}
    return {**rows, "total": sum(rows.values()), "toolsListed": len(agent.tools), "skillsListed": len(skills)}


@contextlib.contextmanager
def session(repo: Path, root: Path):
    sys.path.insert(0, str(repo / "src"))
    from grant_agent import harness_mods as mods
    from grant_agent.connected_sessions import broker
    from grant_agent.web_backend import FluxioWebBackend, _HandshakeSafeThreadingHTTPServer, make_handler
    from grant_agent.worker_wall import mark_walled
    assert Path(mods.__file__).resolve().is_relative_to(repo.resolve()), "another build is on the path"
    broker.ConnectedBroker.new = lambda self, app, cwd, message, request_id, *args, **kwargs: {
        "runId": request_id, "sessionId": "external:codex:first-calls:child", "state": "running"}  # nothing is launched
    mark_walled(root / "state")
    home = root / "home"
    wall = runpy.run_path(str(HERE / "src/grant_agent/worker_wall.py"))  # this build's guard, whichever build is played
    handler, heard = make_handler(FluxioWebBackend(root / "state", root / "static")), []

    class Counting(handler):
        def parse_request(self):
            good = super().parse_request()
            heard.append(getattr(self, "path", ""))
            return good

        def do_GET(self):
            if self.path != "/health":
                return super().do_GET()
            said = json.dumps({"ok": True, "walled": wall["walled_id"](root / "state")}).encode()  # an older build does not say it itself
            self.send_response(200)
            self.send_header("Content-Length", str(len(said)))
            self.end_headers()
            self.wfile.write(said)
    server = _HandshakeSafeThreadingHTTPServer(("127.0.0.1", 0), Counting)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = wall["own_service"](f"http://127.0.0.1:{server.server_port}", root / "state")
    mods.install("codex", home=home, backend=url)
    pack = home / ".neyvia/mods/packs/codex"
    agent = Agent(pack, project(root / "work"), home, root / "state", server.server_port)
    try:
        heard.clear()
        agent.call("tools_search", {"query": "what time is it"})  # reads only: the pack server too must reach this service before a call that writes
        if not any("harness-mods" in path for path in heard):
            raise RuntimeError("the pack server did not reach this run's own service, so no call was played")
        yield agent, root / "work", home
    finally:
        agent.process.kill()
        server.shutdown()
        server.server_close()


def keep_inside(root: Path):
    """Nothing in this process, the service it runs included, connects to the Neyvia in use or writes outside the temp folder."""
    temp = os.path.normcase(str(root.parent)) + os.sep
    changes = {"open": 0, "os.mkdir": 0, "os.remove": 0, "os.rmdir": 0, "os.rename": 1, "shutil.copyfile": 1, "shutil.move": 1, "sqlite3.connect": 0}

    def watch(event: str, args: tuple) -> None:
        if event == "socket.connect" and isinstance(args[1], tuple) and args[1][1] == 47881:
            raise PermissionError("port 47881 is the Neyvia in use")
        if event not in changes or not isinstance(args[changes[event]], (str, bytes, os.PathLike)):
            return
        if event == "open" and not (set(args[1] or "") & set("wax+") or (args[2] or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)):
            return
        path = os.fsdecode(args[changes[event]])
        if path.startswith(("\\\\.\\", "file:")) or path.lower() in ("nul", ":memory:", ""):
            return
        path = os.path.normcase(os.path.abspath(path))
        if not path.startswith(temp):
            print(f"stopped a write outside the run: {event} {path}", file=sys.stderr, flush=True)
            raise PermissionError(f"outside this run: {path}")
    return watch


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--surface", choices=("doors", "exact"), default="doors")
    parser.add_argument("--repo", type=Path, default=HERE, help="The build to play (its src, plugins and config)")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--only", type=int, nargs="*", help="Only these calls, counted from 1")
    options = parser.parse_args()
    for key in [key for key in os.environ if key.startswith(("NEYVIA_", "FLUXIO_"))]:
        del os.environ[key]
    root = Path(tempfile.mkdtemp(prefix="neyvia-first-calls-")).resolve()
    sys.addaudithook(keep_inside(root))
    os.environ.update(NEYVIA_UI_STATE_ROOT=str(root / "state"), NEYVIA_NOTES_DIR=str(root / "notes"), NEYVIA_TASK_MEMORY_ROOT=str(root / "state/.neyvia/task-memory"), NEYVIA_WALLED="1")
    calls = json.loads((HERE / "bench/first-calls.json").read_text(encoding="utf-8"))["calls"]
    rows = []
    try:
        with session(options.repo.resolve(), root) as (agent, folder, home):
            start = seen_at_start(agent, home)
            for number, row in enumerate(calls, 1):
                if options.only and number not in options.only:
                    continue
                began = time.perf_counter()
                rows.append({"n": number, **play(agent, row, options.surface, folder), "seconds": round(time.perf_counter() - began, 1)})
                last = rows[-1]
                print(f"{number:2} {'ok   ' if last['first'] else 'later' if last['solved'] else 'never'} {last['trips']} {row['want']}", flush=True)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    later = [row["trips"] for row in rows if not row["first"]]
    summary = {"surface": options.surface, "calls": len(rows), "firstCallWorked": sum(row["first"] for row in rows),
               "solved": sum(row["solved"] for row in rows), "roundTrips": sum(row["trips"] for row in rows),
               "tripsWhenNotFirst": round(sum(later) / len(later), 2) if later else None, "tokensAtStart": start}
    if options.out:
        options.out.write_text(json.dumps({**summary, "rows": rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

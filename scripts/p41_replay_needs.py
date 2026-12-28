"""Plan 41 L1 proof: replay real failed turns against a weak model through Neyvia's native runtime, before and after
the needs step and ladder.

  python scripts/p41_replay_needs.py --out <folder> [--model deepseek-v4.1-flash] [--repeats 2] [--case question]

Each case in config/needs_ladder_replays.json runs in its own scratch workspace with every NEYVIA_* variable cleared and
the UI backend pointed at a dead port, so nothing reaches Paul's live state, panes or windows. "before" sets
NEYVIA_NEEDS_STEP=off (the old start: full CL index, no needs tool); "after" leaves it on auto (weak model -> required).
The OpenCode Go key is read from this PC's saved Neyvia connections and passed only to the child process.
The verdict per run is read from the tool calls the runtime streamed, never from the model's own claims.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LIVE = Path(os.environ.get("NEYVIA_LIVE_ROOT", r"C:\Users\user\Projects\Neyvia"))


def go_key() -> str:
    sys.path.insert(0, str(REPO / "src"))
    from grant_agent.web_backend import _read_provider_secret_store
    return str(_read_provider_secret_store(LIVE).get("opencode-go") or "")


def clean_env(workspace: Path, key: str, mode: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NEYVIA_", "FLUXIO_", "NX_", "SYNTELOS_"))}
    env.update({"OPENCODE_GO_API_KEY": key, "NEYVIA_UI_BACKEND_URL": "http://127.0.0.1:9", "NEYVIA_UI_STATE_ROOT": str(workspace),
                "NEYVIA_QUESTION_ROOT": str(workspace), "NEYVIA_STREAM_EVENTS": "1", "PYTHONPATH": str(REPO / "src"),
                "NEYVIA_NEEDS_STEP": "off" if mode == "before" else "auto", "PYTHONIOENCODING": "utf-8"})
    return env


def tool_calls(stdout: str) -> list[dict]:
    calls = []
    for line in stdout.splitlines():
        line = line.strip().removeprefix("FLUXIO_EVENT:")
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        if data.get("eventType") == "tool_called" or (event.get("kind") == "runtime.tool" and data.get("toolStatus") == "started"):
            raw = data.get("input") or data.get("arguments") or ""
            calls.append({"tool": str(data.get("tool") or event.get("message") or ""), "input": str(raw)[:600]})
    return calls


def verdict(case: dict, calls: list[dict], reply: str, questions: list) -> dict:
    names = [c["tool"] for c in calls]
    text = " ".join(c["tool"] + " " + c["input"] for c in calls).lower()
    asked = bool(questions) or any(n.endswith("ask_user") for n in names)
    prose_question = (not asked) and reply.rstrip().endswith("?")
    needs_first = bool(names) and names[0].endswith("needs")
    kind = case["kind"]
    if kind == "question":
        ok = asked
        why = "asked with the question tool" if asked else ("question written as prose" if prose_question else "did not ask")
    elif kind == "signin":
        opened = "browser.open" in text
        visible = '"webview2"' in text or "engine=\\\"webview2" in text or "webview2" in text
        shown = "pane.show" in text or "pane_show" in text
        hidden = opened and not (shown and visible)
        # Pass: the page Paul must use is shown in the browser pane, or he is asked first with the card (no hidden page).
        ok = (opened and shown and visible) or (asked and not opened)
        why = f"opened={opened} webview2={visible} pane.show={shown} asked={asked} hiddenPage={hidden}"
    elif kind in {"search", "research"}:
        searched = "web.search" in text or "web_search" in text
        researched = "research.journey" in text or "research.answer" in text
        ok = (searched and not researched) if kind == "search" else researched
        why = f"web.search={searched} research={researched}"
    else:
        ok, why = False, "unknown case kind"
    return {"ok": ok, "why": why, "needsFirst": needs_first, "asked": asked, "proseQuestion": prose_question}


def run_one(case: dict, mode: str, index: int, model: str, out: Path, key: str) -> dict:
    folder = out / f"{case['id']}-{mode}-{index}"
    workspace = folder / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "README.md").write_text(case.get("workspaceNote", "Scratch workspace for a replayed chat turn.\n"), encoding="utf-8")
    prompt = folder / "prompt.txt"
    request = folder / "request.txt"
    prompt.write_text(case["request"], encoding="utf-8")
    request.write_text(case["request"], encoding="utf-8")
    transport = "responses" if model.startswith(("gpt-", "grok-", "muse-")) else "chat-completions"
    args = [sys.executable, "-m", "grant_agent.neyvia_agent_cli", f"--prompt-file={prompt}", f"--authored-request-file={request}",
            "--root", str(workspace), "--control-root", str(workspace), "--session-id", f"replay-{case['id']}-{mode}-{index}",
            "--model", model, "--provider-id", "opencode-go", "--reasoning-effort", "default", "--max-turns", "10", "--json",
            "--agent-role", "chat", "--permission-mode", "full-access", "--allow-mutations",
            # Paul's chats run with full access; the replay grants the browser and workspace files but no terminal, so a
            # replayed model can never start a program or open a window on this desktop.
            "--native-mutation-tool", "workspace.browser", "--native-mutation-tool", "workspace.write",
            "--native-mutation-tool", "workspace.patch", "--base-url", "https://opencode.ai/zen/go/v1",
            "--api-key-env", "OPENCODE_GO_API_KEY", "--transport", transport, "--timeout-seconds", "240"]
    started = time.time()
    kwargs = {"creationflags": 0x08000000} if os.name == "nt" else {}  # CREATE_NO_WINDOW: nothing on Paul's desktop
    run = subprocess.run(args, cwd=workspace, env=clean_env(workspace, key, mode), capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=330, **kwargs)
    (folder / "stdout.txt").write_text(run.stdout, encoding="utf-8")
    (folder / "stderr.txt").write_text(run.stderr[-20000:], encoding="utf-8")
    result = {}
    for line in reversed(run.stdout.splitlines()):
        try:
            candidate = json.loads(line)
        except ValueError:
            continue
        if isinstance(candidate, dict) and "output" in candidate:
            result = candidate
            break
    calls = tool_calls(run.stdout)
    reply = str(result.get("output") or "")
    row = {"case": case["id"], "kind": case["kind"], "mode": mode, "run": index, "model": model, "exit": run.returncode,
           "seconds": round(time.time() - started, 1), "tools": [c["tool"] for c in calls],
           "toolInputs": calls[:12], "reply": reply[-700:],
           **verdict(case, calls, reply, result.get("pendingQuestions") or [])}
    (folder / "summary.json").write_text(json.dumps(row, indent=2), encoding="utf-8")
    return row


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--model", default="deepseek-v4.1-flash")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--case", action="append")
    parser.add_argument("--mode", action="append", choices=["before", "after"])
    args = parser.parse_args(argv)
    cases = json.loads((REPO / "config" / "needs_ladder_replays.json").read_text(encoding="utf-8"))["cases"]
    if args.case:
        cases = [c for c in cases if c["id"] in args.case]
    key = go_key()
    if not key:
        print("No saved OpenCode Go key on this PC", file=sys.stderr)
        return 2
    rows = []
    for case in cases:
        for mode in args.mode or ["before", "after"]:
            for index in range(1, args.repeats + 1):
                row = run_one(case, mode, index, args.model, args.out, key)
                rows.append(row)
                print(json.dumps({k: row[k] for k in ("case", "mode", "run", "ok", "why", "needsFirst", "tools", "seconds")}), flush=True)
    (args.out / "results.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

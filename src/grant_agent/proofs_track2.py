"""Self-check for the track2 lane (plan 40 ideas 57-60, wave 42): no web helper used without its import,
the voice round trip, summary cards in the chat, and landing clips.

Contracts only (no test files): each case runs the real producer on a temporary root and says what it saw.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web" / "src"
NODE_MODULES = ROOT / "node_modules"

CONTRACTS = {
    "track2.web-no-unbound-helper": "src/grant_agent/proofs_track2.py:unbound_helpers",
    "track2.helper-plan-finishes": "src/grant_agent/connected_sessions/plan.py:note_task_created",
    "track2.voice-reply-local": "src/grant_agent/voice_reply.py:speak",
    "track2.landing-clip-recipes": "src/grant_agent/landing_clips.py:matching",
    "track2.today-read-bounded": "src/grant_agent/change_history.py:scan_bounded",
    "track2.undo-skips-undone": "src/grant_agent/change_history.py:undone_ids",
}


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


# --------------------------------------------------------------------------- web: no helper used without its import


def _web_files(root: Path = WEB) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.suffix in (".js", ".jsx", ".mjs", ".ts", ".tsx")
                  and "node_modules" not in p.parts and p.is_file() and not p.name.endswith(".d.ts"))


def scan_names(sources: dict[str, str], timeout: float = 180) -> dict[str, dict]:
    """One node process parses every source (Babel parser + scope analysis); returns per file its exports and the
    names it uses without any binding (no import, no declaration, no parameter)."""
    env = {"P22_BABEL_PARSER_PATH": str(NODE_MODULES / "@babel" / "parser"),
           "P22_BABEL_TRAVERSE_PATH": str(NODE_MODULES / "@babel" / "traverse"),
           "PATH": __import__("os").environ.get("PATH", ""), "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    payload = "".join(json.dumps({"file": name, "source": text}) + "\n" for name, text in sources.items())
    done = subprocess.run(["node", str(ROOT / "scripts" / "p22_unbound_names.cjs")], input=payload, capture_output=True,
                          text=True, encoding="utf-8", timeout=timeout, env=env)
    if done.returncode:
        raise RuntimeError(f"name scan failed: {done.stderr[-800:]}")
    rows = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
    return {row["file"]: row for row in rows}


def unbound_helpers(sources: dict[str, str]) -> list[dict]:
    """Every use of a name that another web module exports, in a file that neither imports nor declares it.
    In the browser such a call throws ReferenceError the first time it runs (28 Oct - 2 Nov: commandText in the
    command approval card took the whole UI down at boot)."""
    scanned = scan_names(sources)
    errors = [row for row in scanned.values() if row.get("error")]
    _require(not errors, f"could not parse {len(errors)} file(s): {errors[:3]}")
    exported: dict[str, list[str]] = {}
    for name, row in scanned.items():
        for symbol in row.get("exports") or []:
            exported.setdefault(symbol, []).append(name)
    found = []
    for name, row in scanned.items():
        for use in row.get("unbound") or []:
            owners = [owner for owner in exported.get(use["name"], []) if owner != name]
            if owners:
                found.append({"file": name, "line": use["line"], "name": use["name"], "exportedBy": owners[:3]})
    return found


def _web_no_unbound_helper(base: Path) -> dict:
    files = _web_files()
    sources = {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8", errors="replace") for p in files}
    started = time.time()
    found = unbound_helpers(sources)
    _require(not found, f"helpers used without their import: {found[:10]}")
    # The guard must catch the real 28 Oct defect: the approval card (NxThread.jsx then, NxPendingCard.jsx since
    # 17 Dec) with its commandText import removed.
    thread = "web/src/neyvia/next/NxPendingCard.jsx"
    _require(thread in sources and "commandText(" in sources[thread], "NxPendingCard.jsx no longer calls commandText; update this case")
    broken = dict(sources)
    broken[thread] = broken[thread].replace('import { commandText } from "./nxCommandText.js";', "", 1)
    _require(broken[thread] != sources[thread], "could not reproduce the 28 Oct import line")
    caught = [row for row in unbound_helpers(broken) if row["file"] == thread]
    _require([row["name"] for row in caught] == ["commandText"], f"the 28 Oct defect was not caught exactly: {caught}")
    return {"files": len(files), "ms": int((time.time() - started) * 1000), "found": 0, "caughtRegression": caught}


# --------------------------------------------------------------------------- a helper's own plan really finishes


def _helper_plan_finishes(base: Path):
    """A Claude Code helper's own transcript (sidechain) has no structured TaskCreate result, only its text. The id
    comes from that text, so the helper's later TaskUpdate calls land; without it (the 2 Nov defect) every helper
    step stayed 'Not started'."""
    from .connected_sessions.claude_items import apply_tool_result
    from .connected_sessions.plan import latest_plan, plan_op

    def run(with_text: bool):
        items, seq = [], 0
        for task, subject in (("5", "Read helper.md"), ("6", "Set status")):
            data = {"plan": plan_op("TaskCreate", {"subject": subject})}
            apply_tool_result(data, text=f"Task #{task} created successfully: {subject}" if with_text else "", is_error=False,
                              structured=None)
            seq += 1
            items.append({"seq": seq, "data": data})
        for task in ("5", "6"):
            for status in ("in_progress", "completed"):
                data = {"plan": plan_op("TaskUpdate", {"taskId": task, "status": status})}
                apply_tool_result(data, text=f"Updated task #{task} status", is_error=False, structured=None)
                seq += 1
                items.append({"seq": seq, "data": data})
        return [(item["id"], item["status"]) for item in latest_plan(items)["items"]]

    done = run(True)
    _require(done == [("5", "completed"), ("6", "completed")], f"helper steps did not finish: {done}")
    old = run(False)
    _require(old == [("1", "pending"), ("2", "pending")], f"the 2 Nov defect was not reproduced without the text: {old}")
    failed = {"plan": plan_op("TaskCreate", {"subject": "x"})}
    apply_tool_result(failed, text="Task #9 created successfully: x", is_error=True, structured=None)
    _require("plan" not in failed, "a failed TaskCreate still changed the plan")
    return {"finished": done, "withoutText": old}


# --------------------------------------------------------------------------- spoken reply: local voice, own folder only


def _voice_reply_local(base: Path):
    import os

    from . import voice_reply
    form = voice_reply.spoken_form("Done. I changed `app.py`:\n\n```python\nprint(1)\n```\n| a | b |\n|---|---|\n| 1 | 2 |\n"
                                   "See [the file](C:/x/app.py). " + "More words here. " * 40)
    _require("print(1)" not in form["text"] and "|" not in form["text"] and "](" not in form["text"], f"code/table/link read aloud: {form}")
    _require(form["cut"] and form["text"].endswith("The rest is in the chat."), f"long reply not cut with its note: {form['text'][-80:]}")
    _require(voice_reply.spoken_form("Bonjour. J'ai changé le fichier et vérifié le résultat.")["language"] == "fr", "French reply not French")
    previous = os.environ.get("NEYVIA_VOICE_REPLY")
    os.environ["NEYVIA_VOICE_REPLY"] = "0"
    try:
        voice_reply.speak(base, "Hello.")
        raise AssertionError("NEYVIA_VOICE_REPLY=0 still spoke")
    except voice_reply.VoiceReplyError as error:
        _require(error.code == "off", f"off switch said {error.code}")
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_VOICE_REPLY", None)
        else:
            os.environ["NEYVIA_VOICE_REPLY"] = previous
    result = {"available": voice_reply.available()}
    if result["available"]:
        spoken = voice_reply.speak(base, "The change is done and checked.")
        again = voice_reply.speak(base, "The change is done and checked.")
        _require(spoken["seconds"] > 0.5 and not spoken["cached"] and again["cached"], f"speak/cache: {spoken} {again}")
        written = sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())
        _require(written and all(name.startswith(".neyvia/voice-replies/") for name in written), f"wrote outside its folder: {written}")
        _require(not any("dictation" in name for name in written), "touched dictation settings")
        result.update(seconds=spoken["seconds"], ms=spoken["ms"], cachedMs=again["ms"], voice=spoken["voice"], files=written)
    row = voice_reply.record_round(base, {"sessionId": "s", "heardText": "x" * 900, "roundMs": 4200, "secret": "no"})
    _require(len(row["heardText"]) == 400 and "secret" not in row, f"round row not bounded: {row}")
    return result


# --------------------------------------------------------------------------- landing clips: recipes and file access


def _landing_clip_recipes(base: Path):
    import os

    from . import landing_clips
    rows = landing_clips.recipes()
    _require(len(rows) >= 5 and all(row["steps"] for row in rows), f"recipes: {len(rows)}")
    picked = landing_clips.matching(["src/grant_agent/landing_clips.py", "README.md"], rows)
    _require([row["feature"] for row in picked] == ["57"], f"landing_clips.py picked {[r['feature'] for r in picked]}")
    picked = landing_clips.matching(["src\\grant_agent\\agents_overview_sources.py"], rows)
    _require([row["feature"] for row in picked] == ["58"], f"windows path picked {[r['feature'] for r in picked]}")
    _require(landing_clips.matching(["docs/x.md"], rows) == [], "an unrelated file picked a recipe")
    try:
        landing_clips.clean_recipe({"feature": "x", "steps": [{"eval": "alert(1)"}]})
        raise AssertionError("a script step was accepted")
    except ValueError:
        pass
    store = landing_clips.store(base)
    name = "clip-20261102-140000-58-abcd.mp4"
    (store / name).write_bytes(b"x")
    (base / "secret.txt").write_text("no", encoding="utf-8")
    _require(landing_clips.clip_file(base, name) is None, "a clip with no receipt was served")
    (store / "clip-20261102-140000-58-abcd.json").write_text(json.dumps({"file": name}), encoding="utf-8")
    _require(landing_clips.clip_file(base, name) == store / name, "a clip named by its receipt was not served")
    _require(landing_clips.clip_file(base, "../secret.txt") is None, "a path outside the store was served")
    previous = os.environ.pop("NEYVIA_LANDING_CLIPS", None)
    _require(not landing_clips.enabled(base), "landing clips are on with no switch set (they are off by default)")
    (base / ".neyvia" / "landing-clips.json").write_text(json.dumps({"on": True}), encoding="utf-8")
    _require(landing_clips.enabled(base), "the state switch did not turn landing clips on")
    os.environ["NEYVIA_LANDING_CLIPS"] = "0"
    try:
        out = landing_clips.on_landing(kind="merge-desk", session_id="s", cwd=base, commit="0" * 40, files=["web/x.jsx"],
                                          state_root=base, origin="http://127.0.0.1:9")
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_LANDING_CLIPS", None)
        else:
            os.environ["NEYVIA_LANDING_CLIPS"] = previous
    _require(not out, f"NEYVIA_LANDING_CLIPS=0 still started a recording: {out}")
    return {"recipes": len(rows), "features": sorted({row["feature"] for row in rows})}


# --------------------------------------------------------------------------- Today: one hung chat never freezes the day


def _today_read_bounded(base: Path):
    """2 Nov: one OpenCode history read that never returned kept Today at 'reading 0 of 118' for 50 minutes, and the
    builder never ended, so no later read started. Each chat's read is now bounded: the hung chat is listed as
    unread in plain words, the others are read, and a second pass does not start a second read of it."""
    import threading
    from datetime import datetime, timezone

    from . import change_history

    release = threading.Event()
    now = time.time()
    stamp = datetime.fromtimestamp(now - 60, timezone.utc).isoformat()

    class Broker:
        reads: dict = {}

        def list_sessions(self, limit=200, observe=False):
            return {"sessions": [{"id": "hung", "title": "Hung chat", "updated_at": stamp},
                                 {"id": "fine", "title": "Fine chat", "updated_at": stamp}]}

        def read(self, session, before_seq=None, recent=True, limit=200):
            self.reads[session] = self.reads.get(session, 0) + 1
            if session == "hung":
                release.wait(30)
            return {"items": [{"id": f"{session}-1", "seq": 1, "kind": "assistant", "at": stamp, "data": {"text": "ok"}}],
                    "has_earlier": False}

    broker = Broker()
    previous = change_history.SCAN_ONE_S
    change_history.SCAN_ONE_S = 1.5
    try:
        started = time.time()
        first = change_history.today(broker, base, now=now, budget=10)
        took = time.time() - started
        second = change_history.today(broker, base, now=now, budget=10)
    finally:
        change_history.SCAN_ONE_S = previous
        release.set()
    _require(took < 5, f"one hung chat held Today for {took:.1f} s")
    _require(first["sessionsScanned"] == 1 and [row["sessionId"] for row in first["unread"]] == ["hung"],
             f"first pass: scanned {first['sessionsScanned']}, unread {first['unread']}")
    _require("longer than" in first["unread"][0]["error"], f"no plain reason: {first['unread'][0]}")
    _require(broker.reads["hung"] == 1 and "earlier pass" in second["unread"][0]["error"],
             f"the hung chat was read again while its first read was running: {broker.reads}, {second['unread']}")
    return {"firstPassS": round(took, 2), "unread": first["unread"], "secondPass": second["unread"]}


# --------------------------------------------------------------------------- undo one, then the last 10 minutes


def _undo_skips_undone(base: Path):
    """2 Nov on scratch: after one change was undone from Today, 'Undo last 10 min' refused the whole lot, calling
    Neyvia's own undo 'someone edited these lines after the agent did'. A change a finished undo reversed (and no redo
    put back) is now left out of the minutes selection; after a redo it counts again."""
    from . import change_history as ch

    now = time.time()
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now - 120)) + "Z"
    changes = [ch.Change(id=f"t{i}:diff", session="s", at=stamp, path=f"f{i}.txt", kind="replace") for i in (1, 2, 3)]
    folder = ch._receipts(base) / "20261102-000000-a"
    folder.mkdir(parents=True)
    receipt = {"id": "20261102-000000-a", "action": "undo", "state": "done", "session": "s", "changes": ["t2:diff"]}
    (folder / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    left = [c.id for c in ch.select(changes, minutes=10, now=now, undone=ch.undone_ids(base, "s"))]
    _require(left == ["t1:diff", "t3:diff"], f"an undone change stayed in the 10-minute selection: {left}")
    _require(len(ch.select(changes, minutes=10, now=now, undone=ch.undone_ids(base, "other"))) == 3, "another chat's undo was applied")
    _require([c.id for c in ch.select(changes, ids=["t2:diff"])] == ["t2:diff"], "a chosen change can no longer be named")
    (folder / "receipt.json").write_text(json.dumps({**receipt, "redoneBy": "20261102-000100-b"}), encoding="utf-8")
    _require(len(ch.select(changes, minutes=10, now=now, undone=ch.undone_ids(base, "s"))) == 3, "a redone change stayed left out")
    return {"left": left}


CASES = (("track2.web-no-unbound-helper", _web_no_unbound_helper),
         ("track2.helper-plan-finishes", _helper_plan_finishes),
         ("track2.voice-reply-local", _voice_reply_local),
         ("track2.landing-clip-recipes", _landing_clip_recipes),
         ("track2.today-read-bounded", _today_read_bounded),
         ("track2.undo-skips-undone", _undo_skips_undone))


def self_check(scratch=None, only=None) -> dict:
    cases = []
    for identity, case in CASES:
        if only and identity not in only:
            continue
        base = Path(tempfile.mkdtemp(prefix="track2-", dir=scratch))
        started = time.time()
        try:
            cases.append({"id": identity, "ok": True, "result": case(base), "ms": int((time.time() - started) * 1000)})
        except Exception as exc:  # noqa: BLE001 - a failed case is reported, never hidden
            cases.append({"id": identity, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return {"area": "track2", "ok": all(case["ok"] for case in cases), "cases": cases, "contracts": list(CONTRACTS)}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1, default=str))

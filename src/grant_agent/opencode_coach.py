"""The coach around OpenCode runs, tuned first for DeepSeek V4.1 Flash.

Flash models are quick and cheap, and in Paul's own OpenCode history they lose most of their real-world results in the
same few ways:
- they stop after a tool call without finishing (27% of 103 Flash turns);
- they edit and never run what they changed (20% of turns with edits; some then say it works);
- they end on a check that failed;
- they send PowerShell to a POSIX shell, or the other way round;
- an edit fails on exact matching and is never redone.

The coach reads one attempt's own event stream and names what is unfinished, with the evidence (the failing command and
its last lines, the edit error). The bridge then resumes the same session with that continuation, up to a few rounds,
and stops when a round makes no progress. For design and creative work it adds one review round that replaces the most
generic choices. Nothing here judges by a hidden answer: every check is something a careful person would do.

Lessons: every coached run adds its issue counts per model to `.agent_control/opencode-coach/lessons.json`. The rules a
run receives (plugins/neyvia-opencode/coach.ts) gain a standing line for each failure that keeps recurring for that
model, so the coach gets more specific with normal use and never needs labels.
"""
from __future__ import annotations

import json
import sys
import re
import threading
import time
from pathlib import Path
from typing import Any, Iterable

ROUNDS = 3
EDIT_TOOLS = {"edit", "write", "patch", "multiedit", "apply_patch"}
RUN_TOOLS = {"bash", "shell"}
CREATIVE_KINDS = {"ui_ux", "creative", "image_generation", "writing"}
# Changed files that something can run or render; notes and plans need no command.
CODE_SUFFIX = re.compile(r"\.(py|pyw|js|mjs|cjs|ts|tsx|jsx|html?|css|json|rs|go|java|kt|cs|cpp|cc|c|h|hpp|rb|php|sh|ps1|lua|gd|toml|ya?ml|sql|vue|svelte)$", re.I)
# Files a person looks at: a design or writing review only makes sense when one of these changed.
PRESENTED = re.compile(r"\.(html?|css|scss|svg|jsx|tsx|vue|svelte|md|mdx)$", re.I)
DESIGN_ASK = re.compile(r"\b(landing ?page|web ?page|website|home ?page|hero|ui|ux|interface|layout|logo|poster|branding|mockup|"
                        r"dashboard|stylesheet|visual design|redesign)\b", re.I)
CODE_ASK = re.compile(r"\.(py|js|mjs|ts|csv|json|log|txt|sql|sh|ps1)\b|\b(bug|crash|refactor|script|function|tests?)\b", re.I)
CREATIVE_ASK = re.compile(r"\b(tagline|slogan|story|stories|poem|lyrics|name ideas|naming|announcement|launch copy|pitch|manifesto|"
                          r"character|worldbuilding|trailer)\b", re.I)
CLAIM = re.compile(r"\b(tested|verified|works|working|passes|passed|confirmed|fixed|all good|done)\b", re.I)
SHELL_POSIX_MISS = re.compile(r"command not found", re.I)
SHELL_WINDOWS_MISS = re.compile(r"is not recognized as|CommandNotFoundException|n'est pas reconnu", re.I)
PROVIDER_STOP = re.compile(r"api key|quota|rate limit|insufficient|unauthorized|401|403|429|billing|expired|unavailable|overloaded"
                           r"|isRetryable|\b50[0234]\b|\b529\b", re.I)
# Upstream trouble that passes: OpenCode Go answers 429 "Upstream request failed: Endpoint is unavailable." with isRetryable
# true in the middle of real runs. A key, billing or quota problem never passes by waiting.
PROVIDER_TRANSIENT = re.compile(r"isRetryable'?\"?:\s*(true|True)|\b(429|500|502|503|504|529)\b|unavailable|overloaded|temporarily"
                                r"|rate limit|timed out|ECONNRESET|socket hang up", re.I)
PROVIDER_FATAL = re.compile(r"api key|unauthori[sz]ed|\b40[13]\b|billing|expired|insufficient|quota|exceeded|usage limit", re.I)


# OpenCode's own store is one SQLite file; parallel runs (several Neyvia chats, a bench) can start while another holds it.
LOCAL_TRANSIENT = re.compile(r"database is locked|SQLITE_BUSY", re.I)


def transient(error: str) -> bool:
    """A provider error worth waiting out and resuming, rather than ending the run."""
    return bool(PROVIDER_TRANSIENT.search(error or "")) and not PROVIDER_FATAL.search(error or "")

BASE_RULES = [
    "Work until the task is really done, then end with a final answer. Never stop right after a tool call.",
    "Read a file before you edit it, and copy oldString exactly from that read (indentation and line endings included).",
    "After every change, run the smallest command that exercises it (the script, the test, a build, a render) and read its output. "
    "If it fails, fix and run again. Say 'works' only when a run you made shows it.",
    "Check which shell the bash tool runs from its own output: POSIX sh needs POSIX syntax; PowerShell or cmd needs Windows syntax. "
    "From POSIX sh, run Windows commands as: powershell -NoProfile -Command \"...\".",
    "Write a large file (a full page, more than about 250 lines) in parts: create it with the first part, then add the rest "
    "with edits. One huge tool call can be cut off at the output limit and then nothing is written.",
    "Keep the final answer short: what changed, the command you ran, and its result.",
]
CREATIVE_RULES = [
    "Before building, write three one-line directions that differ in concept, not only colour. Choose the one a person would "
    "remember that still meets every stated requirement, and say in the final answer which unexpected choice you made.",
    "Avoid generic defaults: system or Inter fonts by reflex, a centred hero on a purple-blue gradient, identical card grids, "
    "emoji as icons, placeholder or lorem text. Use real content and details from the subject's own world.",
    "Invent texture, voice and concrete detail, never facts: keep every fact the brief gives (names, places, hours, prices, "
    "numbers) exactly, and do not invent rules, limits, policies or premises it did not give. The reader must be able to trust it.",
]
# How a design task sees its page: a ready check instead of installing a browser (Flash spent most of a design task on that).
PAGE_CHECK_RULE = ("To see a web page you built, run: {command} <file.html>. It renders the page at desktop and phone width and "
                   "lists sideways scrolling, overlapping text, cut-off elements, small tap targets and errors, and saves "
                   "screenshots. Fix what it lists and run it again. Do not install browsers or write your own screenshot scripts.")
STANDING = {  # a line added when this failure keeps recurring for a model
    "stopped": "You often stop right after a tool call. Finish the work and always end with a final answer.",
    "unverified": "You often change code without running it. Run what you changed before you answer.",
    "failed-run": "You often end on a failing check. Read the error, fix it, and rerun until it passes.",
    "edit-failed": "Your edits often fail on exact matching. Read the current file first and copy the text exactly.",
    "shell": "You often use the wrong shell syntax. Check the shell from its output and match it.",
}


def _text(value: Any, limit: int = 2000) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False) if value is not None else ""
    return text[-limit:]


def attempt_from_events(events: Iterable[dict]) -> dict:
    """One `opencode run --format json` attempt as facts: tool calls in order (last state wins), finish reasons, texts."""
    order: list[str] = []
    tools: dict[str, dict] = {}
    finishes: list[str] = []
    texts: list[str] = []
    step_texts: list[str] = []
    final: list[str] = []
    errors: list[str] = []
    for payload in events:
        if not isinstance(payload, dict):
            continue
        kind = str(payload.get("type") or "")
        part = payload.get("part") if isinstance(payload.get("part"), dict) else {}
        if kind == "error":
            errors.append(_text(payload.get("error") or payload, 400))
        if kind == "step_start":
            step_texts = []
        if part.get("type") == "text" and part.get("text"):
            texts.append(str(part["text"]))
            step_texts.append(str(part["text"]))
        if part.get("type") == "tool":
            ident = str(part.get("id") or part.get("callID") or len(order))
            if ident not in tools:
                order.append(ident)
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            meta = state.get("metadata") if isinstance(state.get("metadata"), dict) else {}
            arguments = state.get("input") if isinstance(state.get("input"), dict) else {}
            tools[ident] = {"tool": str(part.get("tool") or ""), "status": str(state.get("status") or ""),
                            "file": str(arguments.get("filePath") or arguments.get("path") or ""),
                            "command": str(arguments.get("command") or "")[:400],
                            "output": _text(state.get("output") or meta.get("output"), 3000),
                            "error": _text(state.get("error"), 600), "exit": meta.get("exit")}
        if kind == "step_finish":
            reason = str(part.get("reason") or "")
            finishes.append(reason)
            if reason == "stop":
                final = list(step_texts)
    calls = [tools[i] for i in order]
    return {"calls": calls, "finishes": finishes, "final": "\n".join(final).strip(), "text": "\n".join(texts).strip(),
            "errors": errors}


def _failed(call: dict) -> bool:
    if isinstance(call.get("exit"), int) and not isinstance(call.get("exit"), bool):
        return call["exit"] != 0
    return call["status"] == "error"


def _tail(text: str, lines: int = 20) -> str:
    return "\n".join(str(text or "").rstrip().splitlines()[-lines:])


def assess(attempt: dict, *, kind: str = "", reviewed: bool = False) -> list[dict]:
    """What a careful person would still do before calling this finished, most important first."""
    calls = attempt["calls"]
    issues: list[dict] = []
    if any(PROVIDER_STOP.search(error) for error in attempt["errors"]):
        return [{"code": "provider", "evidence": attempt["errors"][-1], "final": True, "transient": transient(attempt["errors"][-1])}]
    done = [i for i, c in enumerate(calls) if c["tool"] in EDIT_TOOLS and c["status"] == "completed"]
    last_edit = done[-1] if done else -1
    # Edits that failed and were never redone on that file.
    for index, call in enumerate(calls):
        if call["tool"] in EDIT_TOOLS and call["status"] == "error" and call["file"]:
            later = [c for c in calls[index + 1:] if c["tool"] in EDIT_TOOLS and c["file"] == call["file"] and c["status"] == "completed"]
            if not later:
                issues.append({"code": "edit-failed", "file": call["file"], "evidence": call["error"]})
    runs_after = [c for c in calls[last_edit + 1:] if c["tool"] in RUN_TOOLS and c["status"] in ("completed", "error")]
    runnable = [c["file"] for c in calls if c["tool"] in EDIT_TOOLS and c["status"] == "completed" and CODE_SUFFIX.search(c["file"] or "")]
    last = runs_after[-1] if runs_after else None
    mismatch = bool(last and _failed(last) and (SHELL_POSIX_MISS.search(last["output"]) or SHELL_WINDOWS_MISS.search(last["output"])))
    if mismatch:
        # The command never ran: name the shell that answered rather than calling it a failed check.
        issues.append({"code": "shell", "evidence": _tail(last["output"], 4), "posix": bool(SHELL_POSIX_MISS.search(last["output"]))})
    elif done and last and _failed(last):
        # Only after a change: a failing command in a task that changed nothing may be the answer itself.
        issues.append({"code": "failed-run", "command": last["command"], "exit": last.get("exit"), "evidence": _tail(last["output"] or last["error"])})
    if done and runnable and not runs_after:
        issues.append({"code": "unverified", "files": sorted(set(runnable))[:6], "claimed": bool(CLAIM.search(attempt["final"] or ""))})
    finish = attempt["finishes"][-1] if attempt["finishes"] else ""
    if finish != "stop" or not attempt["final"]:
        issues.append({"code": "stopped", "reason": finish or "none"})
    presented = [c for c in calls if c["tool"] in EDIT_TOOLS and c["status"] == "completed" and PRESENTED.search(c["file"] or "")]
    if kind in CREATIVE_KINDS and presented and not reviewed and not issues:
        issues.append({"code": "creative-review"})
    return issues


def continuation(issues: list[dict]) -> str:
    """The message that resumes the same session: what is unfinished, with its evidence, and what finished looks like."""
    lines = ["Neyvia check before this is finished:"]
    for issue in issues:
        code = issue["code"]
        if code == "edit-failed":
            lines.append(f"- Your edit to {issue['file']} failed and was not redone: {issue['evidence'].strip()[:300]}. "
                         "Read the file again, copy the exact current text (indentation, line endings), and redo the change.")
        elif code == "failed-run":
            lines.append(f"- The last check failed (exit {issue.get('exit')}): `{issue['command'][:200]}`\n```\n{issue['evidence']}\n```\n"
                         "  Read the error, fix the cause, and run it again until it passes.")
        elif code == "unverified":
            claimed = " You said it works, but no run shows it." if issue.get("claimed") else ""
            lines.append(f"- You changed {', '.join(issue['files'])} and did not run anything afterwards.{claimed} "
                         "Run the smallest command that exercises the change and read the output; fix anything that fails.")
        elif code == "shell":
            if issue.get("posix"):
                lines.append("- The bash tool runs a POSIX shell, so PowerShell commands fail there. Use POSIX syntax, or wrap Windows "
                             "commands as: powershell -NoProfile -Command \"...\".")
            else:
                lines.append("- The bash tool runs a Windows shell (PowerShell or cmd), so POSIX commands fail there. Use Windows syntax "
                             "(Get-ChildItem, Select-String, Get-Content) or python -c for portable one-liners.")
        elif code == "stopped" and issue.get("reason") == "length":
            # Flash writes a whole page in one tool call and is cut at the output limit, so the file never lands.
            lines.append("- Your last reply was cut off at the output limit, so its file was never written. Write large files in "
                         "parts: create the file with its first part, then add each further part with an edit. Check what is on "
                         "disk first and continue from there.")
        elif code == "stopped":
            lines.append("- You stopped before finishing (no final answer). Continue the task from where you are.")
        elif code == "provider":
            lines.append("- The model provider dropped your last request (a temporary upstream error), so your work stopped "
                         "mid-way. Check what is already on disk, then continue the task from there.")
        elif code == "creative-review":
            lines.append("- Review what you built against the brief like a demanding designer. Name the two most generic choices in it "
                         "(fonts by reflex, a centred gradient hero, identical cards, emoji icons, filler text) and replace them with "
                         "choices specific to this subject. Then check every fact against the brief: remove anything you invented "
                         "that contradicts it or that the client would have to correct (rules, limits, premises). Keep every "
                         "requirement, check it again, then answer.")
    # Paul, 26 Nov: a send-back must not end on "I did not complete this task". When part of the job is blocked,
    # the agent still delivers the most useful part it can, proved, and names what is left and what would unblock it.
    lines.append("If part of the task cannot be done here, do not stop at saying so: deliver the most useful part you can, "
                 "check it works, then say plainly what is left and what would unblock it.")
    lines.append("When it is done, end with a short final answer: what changed, the command you ran, and its result.")
    return "\n".join(lines)


def progress(previous: dict | None, current: dict) -> bool:
    """A round counts as progress when it completed a new edit or run; otherwise more rounds only spend tokens."""
    if previous is None:
        return True
    useful = [c for c in current["calls"] if c["tool"] in EDIT_TOOLS | RUN_TOOLS and c["status"] == "completed"]
    return bool(useful) or bool(current["final"])


class Lessons:
    """Per-model counts of what the coach caught and whether the next round fixed it; recurring failures become rules."""

    _lock = threading.Lock()

    def __init__(self, root: str | Path):
        self.path = Path(root) / ".agent_control" / "opencode-coach" / "lessons.json"

    def read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def record(self, model: str, rounds: list[dict]) -> dict:
        """rounds: [{'issues': [codes], 'resolved': [codes]}] for one coached run."""
        with self._lock:
            data = self.read()
            entry = data.setdefault(model or "unknown", {"runs": 0, "caught": {}, "resolved": {}, "updatedAt": None})
            entry["runs"] += 1
            for item in rounds:
                for code in item.get("issues", []):
                    entry["caught"][code] = entry["caught"].get(code, 0) + 1
                for code in item.get("resolved", []):
                    entry["resolved"][code] = entry["resolved"].get(code, 0) + 1
            entry["updatedAt"] = time.time()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
            temporary.replace(self.path)
            return entry

    def standing(self, model: str, *, minimum: int = 3, share: float = 0.2) -> list[str]:
        entry = self.read().get(model or "unknown") or {}
        runs = max(1, int(entry.get("runs") or 0))
        caught = entry.get("caught") or {}
        return [STANDING[code] for code, count in sorted(caught.items(), key=lambda kv: -kv[1])
                if code in STANDING and count >= minimum and count / runs >= share]


def refine_kind(prompt: str, kind: str) -> str:
    """The shared classifier reads 'write report.py' as writing and a landing page as communication; the coach needs to know
    whether a person will look at the result (design rules, a review round) or run it (verification only)."""
    text = str(prompt or "")[:4000]
    if DESIGN_ASK.search(text):
        return "ui_ux"
    if kind in CREATIVE_KINDS and CODE_ASK.search(text):
        return "implementation"
    if kind not in CREATIVE_KINDS and CREATIVE_ASK.search(text) and not CODE_ASK.search(text):
        return "writing"
    return kind


def page_check_command() -> str:
    python = Path(sys.executable).as_posix()
    return (f'"{python}"' if " " in python else python) + " -P -m grant_agent.opencode_page_check"  # -P: it runs in the project


def rules_for(root: str | Path, model: str, kind: str, note: str = "") -> dict:
    """What the OpenCode run gets as instructions."""
    rules = list(BASE_RULES) + Lessons(root).standing(model)
    if kind in CREATIVE_KINDS:
        rules += CREATIVE_RULES
    if kind == "ui_ux":
        rules.append(PAGE_CHECK_RULE.format(command=page_check_command()))
    if note:
        rules.append(note.strip()[:1500])
    return {"schema": "neyvia.opencode-coach.rules.v1", "model": model, "kind": kind, "creative": kind in CREATIVE_KINDS, "rules": rules}

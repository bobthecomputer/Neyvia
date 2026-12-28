"""Which model does which step of a chat turn, in one small table Paul can read and change.

A routed turn runs as a few real turns of the same chat (same session, same folder, same history), each on the model
its step calls for:

- work: the person's message, on the cheap model (reading, searching, routine edits and running checks are most of
  the tokens);
- repair: when the coach finds the work unfinished (a failed check, an edit never run, a failed edit), the cheap model
  gets the coach's evidence once more;
- step-up: when the same problem comes back or a round makes no progress, the strong model gets the hard part, with
  a short note of what was already tried;
- hand-back: after the strong fix, the cheap model re-runs the checks and finishes;
- final check: before a turn that changed files ends, the strong model checks the work against the request and fixes
  what is wrong.

The checks are the OpenCode coach's (``opencode_coach.assess`` and ``continuation``), read from the chat's own
normalized items, so the same rules judge every app. Nothing here calls a model: the broker runs each step as an
ordinary turn (``ConnectedBroker._worker``) and this module only decides the next one.

Off switches: the environment variable ``NEYVIA_MODEL_ROUTING=0`` stops all routing; the owner setting
``modelRouting.enabled`` (default off) turns it on for chats whose model was not picked by hand; a turn sent with
``routing: "on"`` or ``"off"`` decides for itself. A hand-picked model is never replaced unless routing was turned on
for that turn.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from .state_recovery import database_address

SCHEMA = "neyvia.model_routing.v1"
TIERS = ("cheap", "strong")
STEPS = ("work", "repair", "step-up", "hand-back", "final-check")

# The table. One row per step: which model tier runs it, and why.
TABLE = (
    ("work", "cheap", "Reading, searching, routine edits and running checks are most of a turn's tokens."),
    ("repair", "cheap", "The first retry after a failed check is usually a small fix; the coach hands over its evidence."),
    ("step-up", "strong", "The same problem twice or a round with no progress (and, if switched on, a cheap step whose "
                          "own checks failed struggleAfter times before it called the work done): the hard part goes to "
                          "the strong model with a note of what was tried."),
    ("hand-back", "cheap", "After the strong fix, the cheap model re-runs the checks and finishes the turn."),
    ("final-check", "strong", "Before a turn that changed files ends, the strong model checks the work against the "
                              "request and fixes what is wrong."),
)

# Cheap and strong model per app, as each app's own model id. "neyvia" is the Native chat on the Codex route.
MODELS = {
    "claude-code": {"cheap": "claude-haiku-5-5", "strong": "claude-opus-5-5"},
    "neyvia": {"cheap": "neyvia-agent|openai-codex|gpt-6-luna", "strong": "neyvia-agent|openai-codex|gpt-6.1-sol"},
    "codex": {"cheap": "gpt-6-luna", "strong": "gpt-6.1-sol"},
}
NAMES = {"claude-haiku-5-5": "Haiku 5.5", "claude-opus-5-5": "Opus 5.5", "claude-sonnet-5-5": "Sonnet 5.5",
         "gpt-6-luna": "GPT-6 Luna", "gpt-6.1-sol": "GPT-6.1 Sol", "gpt-6-astra": "GPT-6 Astra"}

DEFAULTS = {
    "enabled": False,       # owner choice; routing runs on chats with no hand-picked model only when this is on
    "finalCheck": True,     # the strong final check on turns that changed files
    "maxSteps": 6,          # sub-turns after the first, at most
    "stuckAfter": 2,        # the same problem this many rounds in a row means stuck
    # A cheap step whose own checks failed this many times before it said "done" struggled, even when its last check
    # passed. Off (0) by default: it fired on 5 of 5 routed runs of task 32 and never changed the result (with the
    # clear prompt Haiku's own work already passed the hidden check; with the ambiguous one Opus read it the same way),
    # at about $0.17 more a turn. 3 is the value the Settings switch turns on.
    "struggleAfter": 0,
    "steps": {step: tier for step, tier, _ in TABLE},
    "models": MODELS,
    # Where a strong step runs. "chat": a turn of the same chat on the strong model. "side": a separate lean run of
    # the strong model in the same folder, given a short note of what was tried (Claude Code: a strong model entering
    # a Neyvia chat first re-reads the chat's whole context, which cost $0.47 a step against $0.08 for Opus alone).
    "strongIn": {"claude-code": "side", "neyvia": "chat", "codex": "chat"},
}

# How a strong step reads the work: a quick look passed code that broke one sentence of the request (task 32: redo()
# with nothing to redo returned before closing the open group, which the request says redo() always does).
RULE_BY_RULE = ("Go through the request sentence by sentence and find the code that does each rule, including the early "
                "returns and error paths; a rule with no code that does it is a bug. ")
FINAL_CHECK = ("Neyvia final check, by the stronger model. Read the request again and check the files changed in this "
               "chat against every rule it states, including edge cases it implies. " + RULE_BY_RULE + "Run the project's own checks if it "
               "has any, but do not rely on the tests written in this chat: write your own quick checks of the rules "
               "(outside the project folder) and run them. If everything holds, start your answer with 'Final check: passed.' If anything is wrong, fix it, "
               "run the check again, and start your answer with 'Final check: fixed.' and what you fixed.")
HAND_BACK = ("Neyvia: the stronger model has worked on the hard part above. Finish the task: run the checks again, fix "
             "anything small that is left, and end with a short final answer (what changed, the command you ran, its result).")


SIDE_FINAL_CHECK = ("You are Neyvia's final check, the stronger model, for work another model did in this folder.\n"
                    "The request was:\n{asked}\n\nWhat {cheap} reported:\n{report}\n\nFiles it changed: {files}\n\n"
                    "Check the changed files against every rule the request states, including edge cases it implies. "
                    + RULE_BY_RULE + "Run the "
                    "project's own checks if it has any, but do not rely on the other model's tests or its report: write your "
                    "own quick checks of the rules (outside the project folder) and run them. If everything holds, start your answer with 'Final check: passed.' and "
                    "say what you checked. If anything is wrong, fix it, run the check again, and start with 'Final check: "
                    "fixed.' and what you fixed. If you cannot fix it, start with 'Final check: failed.' and the exact problem.")
SIDE_STEP_UP = ("You are Neyvia's step-up, the stronger model. Another model got stuck on a task in this folder: {reason}.\n"
                "The request was:\n{asked}\n\nWhat was tried so far:\n{tried}\n\nThe open problem:\n{problem}\n\n"
                "Do not trust the other model's tests (it may have changed them to fit its code): check the rules the "
                "request states with your own quick checks (outside the project folder). " + RULE_BY_RULE +
                "Fix the hard part and run the "
                "check. End with what you changed and the check you ran; the cheaper model "
                "finishes the task after you.")
# A failed command that was a check (a traceback, a failed assert, an error report), not a lookup with no match.
CHECK_FAILED = re.compile(r"traceback|assert|error|fail", re.I)
SIDE_HAND_BACK = "Neyvia: {strong} worked on this in the same folder ({why}). Its report:\n{report}\n\n"


def disabled_by_env() -> bool:
    return os.environ.get("NEYVIA_MODEL_ROUTING", "").strip().lower() in {"0", "off", "false", "no"}


def read_settings(root: str | Path) -> dict[str, Any]:
    """The owner's routing settings from the settings store (read only), merged over the defaults."""
    saved: dict[str, Any] = {}
    from .ui_command_bus import state_root
    path = state_root(Path(root)) / ".agent_control" / "ui_commands.sqlite3"
    if path.exists():
        try:
            with closing(sqlite3.connect(database_address(path), uri=True, timeout=5)) as db:
                row = db.execute("SELECT value FROM state WHERE key='settings'").fetchone()
            value = json.loads(row[0]).get("modelRouting") if row else None
            saved = value if isinstance(value, dict) else {}
        except (sqlite3.Error, ValueError, AttributeError):
            saved = {}
    return merged(saved)


def merged(saved: dict[str, Any] | None) -> dict[str, Any]:
    saved = saved if isinstance(saved, dict) else {}
    models = {app: dict(pair) for app, pair in MODELS.items()}
    for app, pair in (saved.get("models") or {}).items():
        if isinstance(pair, dict):
            models.setdefault(app, {}).update({k: v for k, v in pair.items() if k in TIERS and isinstance(v, str) and v})
    strong_in = {**DEFAULTS["strongIn"], **{k: v for k, v in (saved.get("strongIn") or {}).items() if v in ("chat", "side")}}
    return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS and k not in ("steps", "models", "strongIn")},
            "strongIn": strong_in,
            "steps": {**DEFAULTS["steps"], **{k: v for k, v in (saved.get("steps") or {}).items() if k in STEPS and v in TIERS}},
            "models": models}


def validate(current: dict[str, Any], patch: Any) -> dict[str, Any]:
    """An owner settings patch for modelRouting (neyvia_settings.validate calls this)."""
    if not isinstance(patch, dict) or set(patch) - set(DEFAULTS):
        raise ValueError("Unknown model routing field")
    for key in ("enabled", "finalCheck"):
        if key in patch and not isinstance(patch[key], bool):
            raise ValueError(f"modelRouting.{key} must be true or false")
    for key, low, high in (("maxSteps", 0, 12), ("stuckAfter", 1, 5), ("struggleAfter", 0, 20)):
        if key in patch and (type(patch[key]) is not int or not low <= patch[key] <= high):
            raise ValueError(f"modelRouting.{key} must be an integer from {low} to {high}")
    steps = patch.get("steps", {})
    if not isinstance(steps, dict) or any(k not in STEPS or v not in TIERS for k, v in steps.items()):
        raise ValueError("modelRouting.steps maps a step (" + ", ".join(STEPS) + ") to cheap or strong")
    strong_in = patch.get("strongIn", {})
    if not isinstance(strong_in, dict) or any(v not in ("chat", "side") for v in strong_in.values()):
        raise ValueError("modelRouting.strongIn maps an app to chat or side")
    models = patch.get("models", {})
    if not isinstance(models, dict) or any(not isinstance(pair, dict) or set(pair) - set(TIERS) or
                                          any(not isinstance(v, str) or not 1 <= len(v) <= 200 for v in pair.values())
                                          for pair in models.values()):
        raise ValueError("modelRouting.models maps an app to {cheap, strong} model ids")
    base = merged(current)
    return merged({**base, **patch, "steps": {**base["steps"], **steps}, "strongIn": {**base["strongIn"], **strong_in},
                   "models": {app: {**base["models"].get(app, {}), **pair} for app, pair in {**base["models"], **models}.items()}})


def table(settings: dict[str, Any] | None = None, app: str = "") -> list[dict[str, str]]:
    """The routing table as rows a person reads: step, tier, model, why."""
    settings = merged(settings) if settings is not None else merged({})
    rows = []
    for step, _, why in TABLE:
        tier = settings["steps"][step]
        row = {"step": step, "tier": tier, "why": why}
        if app:
            row["model"] = settings["models"].get(app, {}).get(tier, "")
        rows.append(row)
    return rows


def label(model: str) -> str:
    bare = str(model or "").rsplit("|", 1)[-1]
    return NAMES.get(bare, bare)


def decide(app: str, options: Any, settings: dict[str, Any]) -> tuple[bool, str]:
    """(route this turn, why). A hand-picked model is kept unless the turn turned routing on."""
    if disabled_by_env():
        return False, "NEYVIA_MODEL_ROUTING is off"
    if app not in settings["models"] or not all(settings["models"][app].get(t) for t in TIERS):
        return False, "no cheap and strong model set for " + app
    asked = getattr(options, "routing", None)
    if asked == "off":
        return False, "routing turned off for this turn"
    if asked == "on":
        return True, "routing turned on for this turn"
    if getattr(options, "model_picked", False):
        return False, "the model was picked by hand"
    if getattr(options, "tool_scope", None) or getattr(options, "fork_from", None):
        return False, "scoped or branched turns keep their model"
    if not settings.get("enabled"):
        return False, "routing is off in settings"
    return True, "routing is on in settings and no model was picked by hand"


def _changed_file(data: dict[str, Any]) -> str:
    files = data.get("files") or []
    if files:
        first = files[0]
        return str(first.get("path") if isinstance(first, dict) else first or "")
    try:
        changes = json.loads(str(data.get("input") or ""))
    except ValueError:
        return ""
    first = changes[0] if isinstance(changes, list) and changes else {}
    return str(first.get("path") or "") if isinstance(first, dict) else ""


def _coach_call(data: dict[str, Any]) -> dict[str, Any]:
    category = str(data.get("category") or "")
    name = str(data.get("name") or data.get("title") or "")
    if name.replace("_", "").lower() in ("filechange", "applypatch"):
        category = "edit"  # the Codex route's file edits; the Native item rules file them under "other"
    status = str(data.get("status") or "")
    output = str(data.get("output") or "")
    return {"tool": {"edit": "edit", "command": "bash"}.get(category, category or name),
            "status": {"ok": "completed", "error": "error", "failed": "error"}.get(status, status),
            "file": _changed_file(data) if category == "edit" else str((data.get("files") or [""])[0] or ""), "command": str(data.get("input") or data.get("title") or "")[:400],
            "output": output[-3000:], "error": output[-600:] if status == "error" else "",
            "exit": data.get("exitCode") if isinstance(data.get("exitCode"), int) else None}


def side_env(environ: dict[str, str]) -> dict[str, str]:
    """The environment of a strong side run: none of Neyvia's variables (it must not reach a Neyvia service) and none of
    a parent Claude Code session's (CLAUDE_CODE_PLUGIN_DIRS would load the Neyvia plugin and its whole context)."""
    drop = ("NEYVIA_", "NX_", "CLAUDE", "BAGGAGE", "AI_AGENT")
    return {**{k: v for k, v in environ.items() if not k.upper().startswith(drop)}, "PYTHONIOENCODING": "utf-8"}


class Router:
    """The model plan of one person's turn. ``observe`` sees every event, ``next_step`` names the next sub-turn."""

    def __init__(self, app: str, settings: dict[str, Any], options: Any, asked: str, why: str):
        self.app = app
        self.settings = settings
        self.models = settings["models"][app]
        self.asked = asked
        self.why = why
        self.original_model = getattr(options, "model", None)
        self.steps: list[dict[str, Any]] = []
        self.session_calls: list[dict[str, Any]] = []
        self.history: list[list[str]] = []
        self.checked = False
        self.stepped_up = False
        self.began = time.time()
        self._items: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._final = ""
        self._texts: dict[str, str] = {}
        self._cost_total = 0.0
        self.side_ok = settings.get("strongIn", {}).get(app) == "side"
        self.permission_mode = getattr(options, "permission_mode", None)

    @classmethod
    def for_turn(cls, root: str | Path, app: str, options: Any, asked: str) -> "Router | None":
        if disabled_by_env():
            return None
        settings = read_settings(root)
        route, why = decide(app, options, settings)
        return cls(app, settings, options, asked, why) if route else None

    # -- the steps -------------------------------------------------------------------------------

    def model_for(self, step: str) -> str:
        return self.models[self.settings["steps"][step]]

    def start(self, step: str, message: str) -> str:
        model = self.model_for(step)
        self._items, self._order, self._final, self._texts = {}, [], "", {}
        side = self.side_ok and self.settings["steps"][step] == "strong"
        self.steps.append({"step": step, "tier": self.settings["steps"][step], "model": model, "label": label(model),
                           "message": message[:400], "startedAt": time.time(), "where": "side" if side else "chat"})
        return model

    def current_side(self) -> bool:
        return bool(self.steps) and self.steps[-1].get("where") == "side"

    def first(self) -> str:
        return self.start("work", self.asked)

    def observe(self, event: dict[str, Any]) -> bool:
        """Note what the current step did; True for the step's own "completed" state, which the broker holds back so
        the run stays alive until the last step (the broker sets the run's final state itself)."""
        if not self.steps or not isinstance(event, dict):
            return False
        if event.get("type") == "run.state" and event.get("state") == "completed":
            return True
        if event.get("type") in {"usage.updated"} and isinstance(event.get("usage"), dict):
            self.steps[-1]["usage"] = event["usage"]
            return False
        if event.get("type") == "item.delta" and str(event.get("itemId")) in self._texts:
            ident = str(event["itemId"])
            self._texts[ident] += str(event.get("textDelta") or "")
            self._final, self._last_text_after = self._texts[ident], len(self._order)
            return False
        item = event.get("item") if isinstance(event.get("item"), dict) else None
        if not item:
            return False
        if os.environ.get("MODELROUTER_TRACE"):
            self.steps[-1].setdefault("trace", []).append([event.get("type"), item.get("kind"), str(item.get("id"))[-24:],
                                                           str((item.get("data") or {}).get("status")),
                                                           len(str((item.get("data") or {}).get("text") or "")),
                                                           str((item.get("data") or {}).get("name") or ""),
                                                           str((item.get("data") or {}).get("category") or "")])
        ident = str(item.get("id") or len(self._order))
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        if item.get("kind") == "tool":
            if ident not in self._items:
                self._order.append(ident)
            self._items[ident] = data
        elif item.get("kind") == "assistant":
            # Text streams in as item.delta events (Claude Code) or comes whole in the item (Native).
            text = data.get("text") if isinstance(data.get("text"), str) else ""
            if len(text) >= len(self._texts.get(ident, "")):
                self._texts[ident] = text
            if self._texts[ident].strip():
                self._final, self._last_text_after = self._texts[ident], len(self._order)
        return False

    def _close_step(self, failed: bool) -> dict[str, Any]:
        calls = [_coach_call(self._items[i]) for i in self._order]
        ended_on_text = bool(self._final) and getattr(self, "_last_text_after", -1) == len(self._order)
        step = self.steps[-1]
        step.pop("openSeconds", None)
        step.update(seconds=round(time.time() - step.pop("startedAt"), 1), toolCalls=len(calls),
                    failedCalls=sum(c["status"] == "error" for c in calls),
                    # A live edit row can still read "running" when the step ends (the Codex route settles it later).
                    edits=sum(c["tool"] == "edit" and c["status"] != "error" for c in calls),
                    runs=sum(c["tool"] == "bash" for c in calls), failed=failed)
        cost = (step.get("usage") or {}).get("costUsd")
        if step.get("where") == "side":
            pass  # its own process: costUsd was set from that run's result
        elif isinstance(cost, (int, float)):
            # Claude Code reports the session's running total; a step costs what it added.
            step["costUsd"] = round(cost - self._cost_total if cost >= self._cost_total else cost, 6)
            self._cost_total = max(self._cost_total, float(cost))
        if step["step"] == "final-check":
            head = self._final.strip().lower()
            step["verdict"] = next((word for word in ("passed", "fixed", "failed") if head.startswith("final check: " + word)),
                                   "unclear")
        return {"calls": calls, "finishes": ["stop"] if ended_on_text else ["tool"], "final": self._final.strip(),
                "text": self._final.strip(), "errors": []}

    def next_step(self, failed: bool = False) -> tuple[str, str] | None:
        """(message, model) of the next sub-turn, or None when the turn is finished."""
        from .opencode_coach import assess, continuation, progress
        failed = failed or bool(self.steps and self.steps[-1].get("error"))
        facts = self._close_step(failed)
        self.session_calls.extend(facts["calls"])
        issues = assess({**facts, "calls": list(self.session_calls)})
        issues = [issue for issue in issues if issue["code"] != "provider"]
        if self.settings["finalCheck"] and not self.checked and self.model_for("final-check") != self.model_for("work"):
            # Edits nobody ran are what the strong final check is for: no cheap repair round and no step-up for them.
            issues = [issue for issue in issues if issue["code"] != "unverified"]
        signature = sorted(issue["code"] + ":" + str(issue.get("command") or issue.get("file") or "")[:120] for issue in issues)
        self.steps[-1]["issues"] = [issue["code"] for issue in issues]
        moved = progress(None if len(self.steps) == 1 else {}, facts)
        repeats = 1
        for previous in reversed(self.history):
            if previous != signature or not signature:
                break
            repeats += 1
        self.history.append(signature)
        just = self.steps[-1]["step"]
        cheap_step = just in ("work", "repair", "hand-back")
        stuck = bool(issues) and (repeats >= self.settings["stuckAfter"] or not moved)
        if just == "final-check":
            verdict = self.steps[-1].get("verdict")
            if self.steps[-1].get("where") == "side" and verdict != "passed":
                # The chat hears what the strong check found; a fix is re-checked by the cheap model, a failure repaired.
                return self._go("hand-back", SIDE_HAND_BACK.format(strong=self.steps[-1]["label"], why="final check",
                                                                    report=facts["final"][:1500]) + HAND_BACK)
            return None  # the strong model passed the work (or fixed it in this chat); the turn ends on its answer
        if just == "hand-back" and self.checked:
            # The re-check after the strong final check ends the turn whatever it reports: one strong check per turn,
            # and a quiet re-check (no edits, a question) is not a cheap model being stuck.
            if issues:
                self.steps[-1]["stop"] = "open after the final check: " + ", ".join(self.steps[-1]["issues"])
            return None
        if len(self.steps) > self.settings["maxSteps"]:
            self.steps[-1]["stop"] = "max steps"
            return None
        if failed and cheap_step and not self.stepped_up:
            return self._step_up(issues, "the step ended with an error")
        side_report = (SIDE_HAND_BACK.format(strong=self.steps[-1]["label"], why="step-up", report=facts["final"][:1500])
                       if just == "step-up" and self.steps[-1].get("where") == "side" else "")
        if issues:
            if just == "step-up":
                return self._go("hand-back", side_report + continuation(issues) + "\n\n" + HAND_BACK)
            if stuck and not self.stepped_up:
                return self._step_up(issues, "the same problem came back" if repeats >= self.settings["stuckAfter"]
                                     else "the round made no progress")
            if stuck:
                self.steps[-1]["stop"] = "still stuck after the step-up"
                return None
            return self._go("repair", continuation(issues))
        if just == "step-up":
            return self._go("hand-back", side_report + HAND_BACK)
        struggled = [c for c in facts["calls"] if c["tool"] == "bash" and c["status"] == "error"
                     and CHECK_FAILED.search(c["output"] or c["error"])]
        if (just in ("work", "repair") and not self.stepped_up and self.settings.get("struggleAfter")
                and len(struggled) >= self.settings["struggleAfter"]):
            self.steps[-1]["failedChecks"] = len(struggled)
            problem = ("Its own checks failed these times before it said the work was done (the last ones first):\n" +
                       "\n".join(f"- `{c['command'][:160]}`: {(c['error'] or c['output'])[-300:].strip()}"
                                 for c in reversed(struggled[-4:])) +
                       "\nFind what is still wrong against the request and fix it.")
            return self._step_up([], f"its own checks failed {len(struggled)} times in one step before it called the "
                                     "work done", problem)
        edited = any(c["tool"] == "edit" and c["status"] != "error" for c in self.session_calls)
        last_editor = next((s for s in reversed(self.steps) if s.get("edits")), None)
        if (self.settings["finalCheck"] and edited and not self.checked and last_editor is not None
                and last_editor["tier"] == "cheap" and self.model_for("final-check") != last_editor["model"]):
            self.checked = True
            if self.side_ok and self.settings["steps"]["final-check"] == "strong":
                files = sorted({c["file"] for c in self.session_calls if c["tool"] == "edit" and c["file"]})
                cheap = next((s["label"] for s in reversed(self.steps) if s["tier"] == "cheap"), "the cheaper model")
                return self._go("final-check", SIDE_FINAL_CHECK.format(asked=self.asked[:4000], cheap=cheap,
                                                                       report=facts["final"][:1500] or "(no answer)",
                                                                       files=", ".join(files[:20]) or "(none named)"))
            return self._go("final-check", FINAL_CHECK)
        return None

    def _go(self, step: str, message: str) -> tuple[str, str]:
        return message, self.start(step, message)

    def _step_up(self, issues: list[dict[str, Any]], reason: str, problem: str = "") -> tuple[str, str]:
        from .opencode_coach import continuation
        self.stepped_up = True
        self.steps[-1]["stuck"] = reason
        problem = problem or (continuation(issues) if issues else "Find why the task is not done and fix it.")
        tried = [f"- {s['label']} ({s['step']}): {s.get('toolCalls', 0)} tool calls, {s.get('edits', 0)} edits, "
                 f"open: {', '.join(s.get('issues') or []) or 'none'}" for s in self.steps]
        note = ("Neyvia step-up: " + reason + ", so a stronger model takes over the hard part. "
                "Same chat, same files; what was tried so far:\n" + "\n".join(tried) + "\n\n" + problem +
                "\nDo not trust the tests written so far; check the request's rules with your own quick checks. " + RULE_BY_RULE +
                "\nFix the hard part and run the check; the cheaper model finishes after you.")
        if self.side_ok and self.settings["steps"]["step-up"] == "strong":
            note = SIDE_STEP_UP.format(reason=reason, asked=self.asked[:4000], tried="\n".join(tried), problem=problem)
        return self._go("step-up", note)

    def side_command(self, message: str, cwd: str | None) -> list[str]:
        """The strong side run's command line. It gets the person's standing rules for this folder (the learn lane's
        learned_rules.instructions, the same text a Claude Code chat gets; NEYVIA_LEARNING=0 or a removed rule leaves it
        out) but none of the parent's plugins, MCP servers, settings or credentials."""
        from .tool_discovery import command as start
        mode = self.permission_mode if self.permission_mode in ("bypassPermissions", "acceptEdits", "default", "plan") else "default"
        from .project_programs import claude as without_programs, claude_limits
        own_text = without_programs(None, cwd, limit=6000) if cwd else None
        command = [*start("claude"), "-p", message, "--model", self.steps[-1]["model"], "--permission-mode", mode,
                   "--setting-sources=" + ("project" if own_text is None else ""), "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                   "--output-format", "stream-json", "--verbose", *(claude_limits(cwd) if own_text is not None else [])]
        try:
            from .learned_rules import instructions  # absent in builds without the learn lane
            rules = instructions(scope=cwd) if cwd else ""
        except Exception:  # noqa: BLE001 - a strong step runs without rules rather than not at all
            rules = ""
        rules = "\n\n".join(part for part in (rules, own_text) if part)
        if rules:
            command += ["--append-system-prompt", rules]
        return command

    def run_side(self, message: str, cwd: str | None, timeout: float = 900, stopped: Any = None) -> None:
        """Run the current strong step as its own lean Claude Code process in the chat's folder. No Neyvia plugin, MCP
        servers or settings, and none of the parent session's variables; the chat's permission mode is kept, so a chat
        that asks before edits gets a strong step that can only read and report."""
        import subprocess
        step = self.steps[-1]
        from .tool_discovery import agent_env
        command = self.side_command(message, cwd)
        env = agent_env(command[0], side_env(os.environ))
        import tempfile
        with tempfile.TemporaryFile() as out:
            process = subprocess.Popen(command, cwd=cwd or None, env=env, stdout=out, stderr=subprocess.DEVNULL,
                                       stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline = time.time() + timeout
            while process.poll() is None:
                if time.time() > deadline or (callable(stopped) and stopped()):
                    from .connected_sessions.claude_stream import kill_process_tree
                    kill_process_tree(process)  # Stop in the chat, or too long: end the strong run and what it started
                    step["stopped"] = True
                    break
                time.sleep(0.5)
            process.wait()
            code = process.returncode
            out.seek(0)
            lines = out.read().decode("utf-8", "replace").splitlines()
        results: dict[str, dict[str, Any]] = {}
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type")
            content = (event.get("message") or {}).get("content") if kind in ("assistant", "user") else None
            for part in content if isinstance(content, list) else []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "tool_use":
                    name = str(part.get("name") or "")
                    args = part.get("input") if isinstance(part.get("input"), dict) else {}
                    category = ("edit" if name in ("Edit", "Write", "MultiEdit", "NotebookEdit") else
                                "command" if name in ("Bash", "PowerShell") else
                                "read" if name == "Read" else "search" if name in ("Grep", "Glob") else "other")
                    ident = "side:" + str(part.get("id"))
                    self._order.append(ident)
                    self._items[ident] = {"name": name, "category": category, "status": "running",
                                          "input": str(args.get("command") or args.get("file_path") or args.get("pattern") or "")[:400],
                                          "files": [args["file_path"]] if args.get("file_path") else [], "output": ""}
                elif part.get("type") == "tool_result":
                    ident = "side:" + str(part.get("tool_use_id"))
                    if ident in self._items:
                        body = part.get("content")
                        text = body if isinstance(body, str) else " ".join(str(b.get("text") or "") for b in body or [] if isinstance(b, dict))
                        failed = bool(part.get("is_error"))
                        self._items[ident].update(status="error" if failed else "ok", output=text[-3000:])
                        if self._items[ident]["category"] == "command":
                            self._items[ident]["exitCode"] = 1 if failed else 0
                elif part.get("type") == "text" and kind == "assistant" and str(part.get("text") or "").strip():
                    self._final, self._last_text_after = str(part["text"]), len(self._order)
            if kind == "result":
                results["result"] = event
        result = results.get("result") or {}
        if isinstance(result.get("result"), str) and result["result"].strip():
            self._final, self._last_text_after = result["result"], len(self._order)
        if isinstance(result.get("total_cost_usd"), (int, float)):
            step["costUsd"] = round(float(result["total_cost_usd"]), 6)
        step["exit"] = code
        if code != 0 and not self._final:
            step["error"] = True

    def receipt(self) -> dict[str, Any]:
        for step in self.steps:
            if "startedAt" in step and "seconds" not in step:
                step["openSeconds"] = round(time.time() - step["startedAt"], 1)  # running now, or the run ended mid-step
        strong = [s for s in self.steps if s["tier"] == "strong"]
        costs = [s["costUsd"] for s in self.steps if isinstance(s.get("costUsd"), (int, float))]
        return {"schema": SCHEMA, "app": self.app, "why": self.why, "models": self.models,
                "steps": self.steps, "stepCount": len(self.steps), "steppedUp": self.stepped_up,
                "strongSteps": len(strong), "seconds": round(time.time() - self.began, 1),
                "costUsd": round(sum(costs), 6) if costs else None,
                "table": table(self.settings, self.app)}

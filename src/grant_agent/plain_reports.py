"""Plain reports: one plain summary per turn, unread results like mail, checked / claimed / felt marks, plain words,
question triage and the stall line (harness build 18 Nov, Idea Atlas neyvia-come-back-recent-plain-reports-anti-samen).

Paul, 17 Nov: finish notices were unclear and not trustworthy, chats lacked a plain account of what happened, coming
home there was no notice of what finished while he was away, and agents kept writing internal words. One stored turn
summary feeds the finish notice, the Recent list and the come-back brief, so no surface invents its own wording.

Everything here is extractive and deterministic: it describes what the agent wrote and what its tools did. It never
certifies the work. A line is "checked" only when a matching check really ran in the same turn.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any

from .state_recovery import read_quietly, read_saved

MAX_TURNS = 400
LOOK_BACK_S = 7 * 86400
SEND_BACK_COOLDOWN = 20 * 60  # an agent told to decide once gets its next question through to Paul
_lock = threading.Lock()

# --------------------------------------------------------------------------- plain words

# Internal names agents copy from their instructions. Each becomes the everyday word a person would use.
JARGON: list[tuple[re.Pattern[str], str]] = [(re.compile(p, re.I), r) for p, r in (
    (r"\bconnected[- ]language (?:proofs?|contracts?|checks?)\b", "checks"),
    (r"\bCL(?: 1\.1)? (?:contracts?|checks?|proofs?|lines?)\b", "checks"),
    (r"\b(?:executable |grounded )?CL contracts?\b", "checks"),
    (r"\bCL[- ]?(?:manuals?|procedures?)\b", "instructions"),
    (r"\bmanual procedures?\b", "steps"),
    (r"\b(?:contracts?|proofs?) (?:passed|pass|passes)\b", "checks passed"),
    (r"\bexecutable contracts?\b", "checks"),
    (r"\bcontracts\b(?= (?:fail|failed|failing|ran|run))", "checks"),
    (r"\breceipts\b", "records"),
    (r"\breceipt\b", "record"),
    (r"\bobserved goals?\b", "goal"),
    (r"\bobservers\b", "readings"),
    (r"\bobserver\b", "reading"),
    (r"\b(?:release |full |merge )?gates\b", "checks"),
    (r"\b(?:release |full |merge )?gate\b", "check"),
    (r"\bfrontier\b", "known limits"),
    (r"\bdone\(\)", "finish"),
    (r"\bproof (?:runs?|chats?)\b", "test runs"),
    (r"\bproofs?\b", "evidence"),
    (r"\bCL\b", "the instructions"),
)]
_JARGON_WORDS = re.compile(r"\b(?:CL|contracts?|receipts?|observers?|gates?|frontier|proofs?|done\(\))\b|\bdone\(\)", re.I)


def jargon_hits(text: str) -> list[str]:
    """The internal words left in a text (empty when it reads plainly)."""
    return sorted({m.group(0).lower() for m in _JARGON_WORDS.finditer(str(text or ""))})


# Names are never reworded: code spans, file names, paths and joined names (neyvia-plain-proof, proof_runner.py).
# (A name is tried from where it starts, not from every letter of it: a long run of letters froze everything for minutes.)
_NAME = re.compile(r"`[^`\n]*`|(?<![^\s`\"'()\[\]{}<>,;])[^\s`\"'()\[\]{}<>,;]*\w[-_./\\:]\w[^\s`\"'()\[\]{}<>,;]*")


def plain_words(text: Any) -> str:
    """The same text with internal names replaced by everyday words; meaning and numbers are kept. Names stay."""
    kept: list[str] = []

    def keep(match: re.Match[str]) -> str:
        kept.append(match.group(0))
        return f"\x00{len(kept) - 1}\x00"

    out = _NAME.sub(keep, str(text or ""))
    for pattern, replacement in JARGON:
        out = pattern.sub(lambda m, r=replacement: _case(m.group(0), r), out)
    out = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], out)
    out = re.sub(r"\b(checks|records|evidence) \1\b", r"\1", out, flags=re.I)
    out = re.sub(r"[ \t]{2,}", " ", out).strip()
    # A replaced word that opens a sentence still starts with a capital.
    return re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), out) if out != str(text or "").strip() else out


def _case(original: str, replacement: str) -> str:
    return replacement[:1].upper() + replacement[1:] if original[:1].isupper() and original[:2] != "CL" else replacement


# --------------------------------------------------------------------------- marks

FELT = re.compile(r"\b(?:seems?|seemed|looks? (?:like|good|right|fine|correct|better)|feels?|felt|I think|I believe|I suspect|"
                  r"probably|likely|should (?:now )?(?:work|be fine|be fixed)|appears? to|my (?:sense|impression)|in my view)\b", re.I)
CLAIM_CHECK = re.compile(r"\b(?:tests?|tested|ran|run|checked|verified|confirmed|pass(?:es|ed|ing)?|screenshots?|rendered|"
                         r"opened|built|builds|compiled|measured|reproduced|looked at|inspected|works|working)\b", re.I)
_RUN = re.compile(r"\b(?:tests?|tested|ran|run|pass(?:es|ed|ing)?|built|builds|compiled|measured|reproduced)\b", re.I)
_LOOK = re.compile(r"\b(?:screenshots?|rendered|opened|looked at|inspected)\b", re.I)
_TEST_COMMAND = re.compile(r"\b(?:test|pytest|vitest|jest|check|verify|build|compile|cargo|npm run|node --test|tsc|lint|"
                           r"contracts?|self_check|python -m)\b", re.I)
_LOOK_TOOL = re.compile(r"screenshot|read_page|navigate|get_page_text|computer|browser|preview|zoom|render", re.I)
MARKS = ("checked", "claimed", "felt")


def evidence(items: list[dict[str, Any]]) -> dict[str, Any]:
    """What the agent's own tools did in this turn: commands that ran, checks that ran, pages it looked at, files it changed."""
    ran = tests = failed = looked = read = 0
    changed: set[str] = set()
    for item in items or []:
        if item.get("kind") != "tool":
            continue
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        status = str(data.get("status") or "").lower()
        ok = status in {"ok", "completed", "success", "done"} or data.get("exitCode") == 0
        bad = status in {"error", "failed"} or (isinstance(data.get("exitCode"), int) and data["exitCode"] != 0)
        category = data.get("category")
        name = str(data.get("name") or "")
        title = str(data.get("command") or data.get("title") or "")
        if category == "command":
            if ok and not bad:
                ran += 1
                tests += bool(_TEST_COMMAND.search(title))
            elif bad:
                failed += 1
        elif category == "edit":
            changed.update(str(f) for f in (data.get("files") or []) if f)
            if not data.get("files") and title:
                changed.add(title)
        elif category == "read" and ok:
            read += 1
        if ok and not bad and (category == "web" or _LOOK_TOOL.search(name)):
            looked += 1
    return {"ran": ran, "tests": tests, "failed": failed, "looked": looked, "read": read, "changed": sorted(changed)}


def mark(sentence: str, seen: dict[str, Any]) -> str:
    """checked = a real check behind the line ran in this turn; claimed = the agent says so; felt = an impression."""
    if FELT.search(sentence):
        return "felt"
    if not CLAIM_CHECK.search(sentence):
        return "claimed"
    runs, looks = bool(_RUN.search(sentence)), bool(_LOOK.search(sentence))
    if runs and (seen.get("tests") or (seen.get("ran") and not re.search(r"\btests?\b", sentence, re.I))):
        return "checked"
    if looks and seen.get("looked"):
        return "checked"
    if not runs and not looks and (seen.get("ran") or seen.get("looked") or seen.get("read")):
        return "checked"
    return "claimed"


# --------------------------------------------------------------------------- one summary per turn

_FILLER = re.compile(r"^(?:here(?:'s| is| are)\b|summary\b|in summary\b|let me know\b|i hope\b|hope this\b|feel free\b|"
                     r"done\.?$|ok\.?$|all set\b|great\b|sure\b)", re.I)


def readable(reply: str) -> str:
    """Code spans read as their words (a path as its file name), so a sentence never loses them: a backticked path -> hello.txt.

    The ticks that open and close a whole code block are left alone: without them the block's lines read as sentences."""
    def name(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if inner and " " not in inner and re.search(r"[\\/]", inner):
            inner = re.split(r"[\\/]", inner.rstrip("\\/"))[-1] or inner
        return inner
    return re.sub(r"(?<!`)`([^`\n]+)`(?!`)", name, str(reply or ""))


def summarize_turn(reply: str, items: list[dict[str, Any]] | None = None, state: str = "done", error: str = "") -> dict[str, Any]:
    """Two or three plain sentences (what it did, what changed, what is left) with one mark per line."""
    from .owner_update_text import clip, sentences
    from .summary_signals import card_words
    seen = evidence(items or [])
    picked = []
    for line in sentences(readable(card_words(reply))):  # a card reads as its words, never as its JSON
        line = plain_words(line).strip()
        if len(line.split()) < 3 or _FILLER.match(line) or line.endswith(":"):
            continue
        picked.append(clip(line, 220))
        if len(picked) == 3:
            break
    if not picked:
        picked = [plain_words(error) or "Stopped before it finished."] if state == "failed" else \
                 ["Ended its turn without a written report."]
    lines = [{"text": text if text.endswith((".", "?", "!", "…")) else text + ".", "mark": mark(text, seen)} for text in picked]
    changed = len(seen["changed"])
    text = " ".join(row["text"] for row in lines)
    if changed and not re.search(r"\bchang|\bedit|\bwrote|\bupdated", text, re.I):
        text = f"Changed {changed} file{'s' if changed != 1 else ''}. " + text
    return {"text": clip(text, 420), "lines": lines, "changedFiles": changed,
            "checks": {"ran": seen["ran"], "tests": seen["tests"], "failed": seen["failed"], "looked": seen["looked"]},
            "outcome": {"done": "finished", "failed": "failed", "needs_you": "needs_you"}.get(state, "finished"),
            "checked": any(row["mark"] == "checked" for row in lines)}


def strength(lines: list[dict[str, Any]]) -> str:
    """How a notice may read: checked only when a checked line exists, never mixing a claim into a check."""
    marks = {row.get("mark") for row in lines or []}
    return "checked" if "checked" in marks else "claimed" if "claimed" in marks else "felt" if "felt" in marks else "claimed"


# --------------------------------------------------------------------------- question triage

OWNER_ONLY = [(re.compile(p, re.I), why) for p, why in (
    (r"\b(?:buy|pay|paid|price|cost|budget|subscription|spend|purchase|invoice|refund)\b|[$€£]\s?\d", "money"),
    (r"\b(?:password|credential|api key|token|sign(?:ed)? in|log ?in|2fa|verification code|access to|permission to|account)\b", "access"),
    (r"\b(?:push|publish|post|tweet|email|send (?:it|this|a message)|delete|wipe|release|deploy|ship it|merge (?:it )?(?:into|to) main|go live)\b", "it reaches outside or cannot be undone"),
    (r"\b(?:prefer|preference|your taste|do you like|which (?:one )?(?:do|would) you (?:like|want|prefer|pick)|look and feel|your call|up to you)\b", "taste"),
    (r"\b(?:plug|unplug|restart (?:your|the) (?:pc|computer|phone)|reboot|unlock|press the|physically|on your phone|insert)\b", "a physical action"),
)]
INTERNAL = re.compile(
    r"^(?:(?:should|shall|can|may) I\b|(?:do|would) you (?:want|like) me to\b|want me to\b|is it (?:ok|okay|fine) (?:if|to)\b|"
    r"(?:let me know|tell me) if you(?:'d)? (?:want|like) me to\b|which (?:file|approach|option|library|name|method|folder|branch|port) should\b|"
    r"(?:should|shall) we\b|ready (?:for me )?to (?:continue|proceed)\b|(?:continue|proceed)\?)", re.I)


def asked(reply: str) -> str:
    """The question a turn ends on (or an explicit 'Needs you' line), or ''."""
    from .neyvia_notify import quiet_result
    from .owner_update_text import sentences
    result = quiet_result(reply)
    if result and result[0] == "needs_you":
        return result[1]
    if str(reply or "").rstrip().endswith(("```", "~~~")):
        return ""  # it ends on a card or a code block, not on a sentence
    lines = sentences(readable(reply))
    if not lines:
        return ""
    # 12 Dec: "Should I group the list by shop aisle or by recipe? • By shop aisle • By recipe" (a choice written out
    # with its options) was recorded as finished, so the away evaluator never saw the question.
    last = lines[-1].rstrip("*` ")
    with_options = re.match(r"^(.*\?)\s*(?:[•·]\s*[^•·?]{1,80}?\s*){1,6}$", last)
    if with_options:
        return with_options.group(1).strip()
    if len(lines) > 1 and re.fullmatch(r"(?:[•·]\s*[^•·?]{1,80}?\s*){1,6}", last) and lines[-2].rstrip("*` ").endswith("?"):
        return lines[-2].rstrip("*` ")
    return lines[-1] if last.endswith("?") else ""


def triage_question(text: str) -> dict[str, Any]:
    """Can only the person answer this (taste, money, access, a physical action, something that leaves the PC)?

    An agent's own procedure (should I continue, run the tests, which file) goes back to the agent. Anything unclear
    reaches the person: a real decision is never swallowed."""
    question = " ".join(str(text or "").split())
    for pattern, why in OWNER_ONLY:
        if pattern.search(question):
            return {"owner": True, "why": why, "question": question}
    if INTERNAL.search(question):
        return {"owner": False, "why": "the agent can decide this itself", "question": question}
    return {"owner": True, "why": "it could not be told apart from a real decision", "question": question}


SEND_BACK = ("Neyvia sent this back instead of asking the person: \"{question}\" is something you can decide yourself. "
             "Choose the option that best fits what they asked, say in one sentence which you chose and why, and keep going. "
             "Ask the person only about taste, money, access, a physical action or something that leaves the PC.")


def send_back(root: Path, broker, session_id: str, question: str) -> bool:
    """Return an internal question to the agent once per cooldown; a second question in a row reaches Paul."""
    with _lock:
        data = _load(root)
        last = data.get("sentBack", {}).get(session_id, 0)
        if time.time() - last < SEND_BACK_COOLDOWN:
            return False
        data.setdefault("sentBack", {})[session_id] = time.time()
        _save(root, data)
    try:
        from .connected_sessions.authors import automation
        broker.send(session_id, SEND_BACK.format(question=question[:300]), "triage-" + str(int(time.time() * 1000)),
                    {}, quiet=True, sender=automation("question-triage", session_id))
        return True
    except Exception:  # noqa: BLE001 - a chat that cannot take a message keeps its question for Paul
        with _lock:
            data = _load(root)
            data.get("sentBack", {}).pop(session_id, None)
            _save(root, data)
        return False


# --------------------------------------------------------------------------- stall line

def _minutes(ms: float) -> str:
    minutes = max(1, int(ms // 60000))
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min" if rest and hours < 6 else f"{hours} h"


def stall_line(quiet_ms: float | None, waiting_on: str = "", last_step: str = "") -> str:
    """'No progress for 12 min: waiting on X', or the last step it took, or '' while it is moving."""
    if quiet_ms is None or quiet_ms < 5 * 60000:
        return ""
    if waiting_on:
        return f"No progress for {_minutes(quiet_ms)}: waiting on {waiting_on.rstrip('.')}"
    if last_step:
        return f"No progress for {_minutes(quiet_ms)}: last step was {last_step.rstrip('.')}"
    return f"No progress for {_minutes(quiet_ms)}: no step reported"


# --------------------------------------------------------------------------- store: turns and what Paul has read

def _path(root: Path) -> Path:
    return Path(root) / ".neyvia" / "plain-reports" / "state.json"


_DAMAGED = "The short reports of what your chats finished could not be read, so that list starts again. The chats themselves are not touched."


def _load(root: Path) -> dict[str, Any]:
    return read_saved(_path(root), root, _DAMAGED) or {}


def _save(root: Path, data: dict[str, Any]) -> None:
    from .durability import atomic_write_json
    _path(root).parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(_path(root), data)


def _floor(data: dict[str, Any]) -> float:
    # The first reading starts the clock: turns from before plain reports existed are not "unread".
    if not data.get("startedAt"):
        data["startedAt"] = time.time()
    return float(data.get("lookedAt") or data["startedAt"])


def _since(data: dict[str, Any]) -> float:
    # "Since you last looked" reaches back a week at most: on 17 Dec it still counted from 18 Nov and said 29 need you.
    return max(float(data.get("lookedAt") or data.get("startedAt") or 0), time.time() - LOOK_BACK_S)


def _clock_put_right(data: dict[str, Any], session_id: str, moment: float) -> None:
    """The clock was ahead when some of these times were saved, and has been put right since: nothing that ends now would
    be later than them, so all of it would count as read. Bring them back to just before ``moment``; what was read stays
    read and what was not stays unread."""
    now = time.time()
    read, before = data.get("readAt") or {}, min(moment, now) - 0.001
    floor = float(data.get("lookedAt") or data.get("startedAt") or 0)
    for row in data.get("turns", []):
        if row["at"] > now:
            row["at"] = before if row["at"] <= max(floor, float(read.get(row["sessionId"], 0))) else before + 0.0005
    for key in ("startedAt", "lookedAt"):
        if float(data.get(key) or 0) > now:
            data[key] = before
    if float(read.get(session_id) or 0) > now:
        read[session_id] = before


def record_turn(root: Path, *, session_id: str, run_id: str, title: str, project: str = "", state: str = "done",
                summary: dict[str, Any], at: float | None = None, sent_back: str = "", question: str = "",
                extra: dict[str, Any] | None = None) -> dict[str, Any]:
    from .connected_sessions.titles import tidy_title
    entry = {"id": run_id or f"{session_id}:{int((at or time.time()) * 1000)}", "sessionId": session_id,
             "title": tidy_title(title) or "Untitled chat", "project": project or "", "at": at or time.time(),
             "state": state, "outcome": summary.get("outcome"), "text": summary.get("text", ""),
             "lines": summary.get("lines", []), "changedFiles": summary.get("changedFiles", 0),
             "checks": summary.get("checks", {}), "strength": strength(summary.get("lines", []))}
    if sent_back:
        entry["sentBack"] = sent_back
    if question:
        entry["question"] = question[:600]  # waiting_agents answers it when Paul stays away
    entry.update(extra or {})
    with _lock:
        data = _load(root)
        _clock_put_right(data, session_id, entry["at"])
        data.setdefault("startedAt", entry["at"] - 0.001)  # the first turn ever recorded is new, not history
        turns = [row for row in data.get("turns", []) if row.get("id") != entry["id"]]
        turns.append(entry)
        data["turns"] = turns[-MAX_TURNS:]
        _save(root, data)
    return entry


def latest(root: Path) -> dict[str, dict[str, Any]]:
    """The newest turn summary of each chat, with whether Paul has read it."""
    data = read_quietly(_path(root), root, _DAMAGED) or {}
    floor = _since(data)
    read = data.get("readAt", {})
    out: dict[str, dict[str, Any]] = {}
    for row in data.get("turns", []):
        out[row["sessionId"]] = {**row, "unread": row["at"] > max(floor, float(read.get(row["sessionId"], 0)))}
    return out


def brief(root: Path) -> dict[str, Any]:
    """The come-back brief: what finished, failed or needs Paul since he last looked, newest first, one row per chat."""
    with _lock:
        data = _load(root)
        if not data.get("startedAt"):
            _floor(data)
            _save(root, data)
    floor = _since(data)
    read = data.get("readAt", {})
    newest: dict[str, dict[str, Any]] = {}
    count: dict[str, int] = {}
    for row in data.get("turns", []):
        sid = row["sessionId"]
        if row["at"] > max(floor, float(read.get(sid, 0))):
            newest[sid] = row
            count[sid] = count.get(sid, 0) + 1
    items = sorted(({**row, "turns": count[row["sessionId"]]} for row in newest.values()), key=lambda row: -row["at"])
    counts = {"finished": sum(r["outcome"] == "finished" for r in items), "failed": sum(r["outcome"] == "failed" for r in items),
              "needsYou": sum(r["outcome"] == "needs_you" for r in items)}
    # Waiting on Paul (waiting_agents): what agents decided on their own while he was away, and what they held for him.
    from .waiting_agents import decisions
    away = decisions(root, since=floor)
    decided = [row for row in away if not row.get("held")]
    counts["decided"] = len(decided)
    parts = [f"{counts['finished']} finished" if counts["finished"] else "",
             f"{counts['decided']} decided on {'its' if counts['decided'] == 1 else 'their'} own" if counts["decided"] else "",
             f"{counts['needsYou']} need{'s' if counts['needsYou'] == 1 else ''} you" if counts["needsYou"] else "",
             f"{counts['failed']} failed" if counts["failed"] else ""]
    return {"since": floor, "items": items[:40], "counts": counts, "unread": len(items), "decided": decided[:20],
            "held": [row for row in away if row.get("held")][:20],
            "line": ", ".join(p for p in parts if p) or "Nothing new since you last looked"}


def mark_read(root: Path, session_id: str = "", everything: bool = False) -> dict[str, Any]:
    with _lock:
        data = _load(root)
        stamp = time.time()
        _clock_put_right(data, session_id, stamp)
        _floor(data)
        if everything:
            data["lookedAt"] = stamp
            data["readAt"] = {}
        elif session_id:
            data.setdefault("readAt", {})[session_id] = stamp
        _save(root, data)
    return brief(root)


# --------------------------------------------------------------------------- turn end hook

def on_turn_end(root: Path, broker, event: dict[str, Any], summary_row, reply: str) -> dict[str, Any]:
    """Called once per ended turn (neyvia_notify._describe_run): summary, marks, triage and the stored entry.

    Returns {summary, entry, state, sentBack}: the notice uses the same summary and state."""
    from .neyvia_notify import normalized
    session_id = str(event.get("sessionId") or "")
    state = normalized(event.get("state")) or "done"
    items = []
    try:
        page = broker.read(session_id, limit=120) if session_id else {}
        started = event.get("startedAt")
        items = [item for item in (page.get("items") or []) if not started or str(item.get("at") or "") >= str(started)]
    except Exception:  # noqa: BLE001 - a summary without tool evidence marks every line as claimed
        items = []
    # The run's result text can be a later short repeat (a stop-hook step after the visible answer) or missing, so the
    # question is also read from the newest message Paul sees in the chat, and that message is the reply when none came.
    shown = next((str((item.get("data") or {}).get("text") or "") for item in reversed(items)
                  if item.get("kind") == "assistant" and str((item.get("data") or {}).get("text") or "").strip()), "")
    # A run keeps only the end of a long answer; the chat has all of it, and its first sentence is what happened.
    if not reply or shown.rstrip().endswith(str(reply).strip()[-400:]):
        reply = shown or reply
    sent_back = question = ""
    if state == "done" and not (event.get("pendingRequest") or {}).get("requestId"):
        if event.get("parallelDocument") is not True:
            question = asked(reply) or asked(shown)
        if question:
            verdict = triage_question(question)
            if not verdict["owner"] and send_back(root, broker, session_id, verdict["question"]):
                sent_back = verdict["question"]
            else:
                state = "needs_you"
    summary = summarize_turn(reply, items, state, str(event.get("error") or ""))
    if sent_back:
        summary["text"] = plain_words(f"Sent its question back to it to decide: {sent_back}")[:420] + " " + summary["text"]
    entry = record_turn(root, session_id=session_id, run_id=str(event.get("runId") or ""),
                        title=getattr(summary_row, "title", "") or "Untitled chat",
                        project=getattr(summary_row, "project", "") or "", state=state, summary=summary, sent_back=sent_back,
                        question=question if state == "needs_you" and not sent_back else "")
    return {"summary": summary, "entry": entry, "state": state, "sentBack": sent_back,
            "question": question if state == "needs_you" and not sent_back else ""}


# --------------------------------------------------------------------------- tools (native, Codex and the Claude Code mod)

TOOLS = {
    "neyvia.reports.brief": ("Read the come-back brief: what finished, failed or needs the person since they last looked, one plain summary per "
                             "chat with checked / claimed / felt lines. Read-only.", {}),
    "neyvia.reports.triage": ("Before asking the person a question, check whether only they can answer it (taste, money, access, a physical action, "
                              "something that leaves the PC). owner=false means decide it yourself and say which you chose.",
                              {"question": {"type": "string", "minLength": 1, "maxLength": 2000}}),
    "neyvia.reports.contracts": ("Run the plain reports contracts (turn summary, marks, unread brief, question triage, stall line) "
                                 "in disposable folders; no model calls.", {}),
}


def register_tools(registry, spec_type):
    for name, (description, properties) in TOOLS.items():
        registry._specs[name] = spec_type(
            name=name, description=description, category="manuals" if name.endswith("contracts") else "agents",
            input_schema={"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False},
            mutability_class="read", parallel_safe=name != "neyvia.reports.contracts")
        registry._handlers[name] = lambda args, op=name: call_tool(op, args, root=registry.root)


def call_tool(name, args, *, root=None):
    if name == "neyvia.reports.brief":
        # The brief lives in the service's state folder, not in the chat's working folder.
        import os
        from .chat_reading import shown
        state = Path(os.environ.get("NEYVIA_UI_STATE_ROOT") or root)
        return shown(state, name, brief(state))
    if name == "neyvia.reports.triage":
        return triage_question(str(args.get("question") or ""))
    from .plain_reports_contracts import self_check
    return self_check()

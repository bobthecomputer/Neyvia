"""Learned rules: Neyvia gets better by being used (plan 41, ideas 27, 35, 47).

Two kinds of evidence already pile up during normal use, and nothing learned from them:
* tool calls that fail the same way in chat after chat (a shell habit such as `python3`, a Neyvia tool called with the
  wrong shape, a CL batch that forgets its goal line), followed by what the model did next that worked;
* the person correcting or rejecting the same thing twice.

This module turns repeats into standing rules. A rule is one CL line (X pitfall, or a C check) with where it came from:
the chats, times and a short quote of each source. Rules are given to every new chat through the pinned memory wall
(the "Learned rules" cue, see publish()); shell habits with a known fix are also rewritten before the first run, so
the call never fails. Nobody records or labels anything: rules come from the chats themselves.

Every rule can be removed in one step (remove(), or forgetting the "Learned rules" memory), and NEYVIA_LEARNING=0
switches the whole thing off: nothing is learned, nothing is rewritten, nothing is given to chats.

Store: <state>/.neyvia/learning/rules.json (state = NEYVIA_UI_STATE_ROOT, else the repository root).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .durability import atomic_write_text, file_transaction
from .state_recovery import database_address, keep_if_damaged, read_saved

SWITCH = "NEYVIA_LEARNING"
PROMOTE_CHATS = 2           # a mistake seen in two different chats becomes a rule
MAX_PUBLISHED = 12          # lines given to a chat; the memory wall is small
CUE_KEY = "Learned rules"
_LOCK = threading.Lock()
LOCK_SECONDS = 3.0          # a chat that starts does not wait longer for another program that writes the same file
_RULES_DAMAGED = "The rules Neyvia learned could not be read, so it starts learning them again."
_FORGOTTEN_DAMAGED = "What you told Neyvia to forget could not be read. Remove those memories again if they come back."
_ROOT = Path(__file__).resolve().parents[2]


def enabled() -> bool:
    return os.environ.get(SWITCH, "1") != "0"


def store_path(state_root: str | Path | None = None) -> Path:
    base = Path(state_root) if state_root else Path(os.environ.get("NEYVIA_UI_STATE_ROOT") or _ROOT)
    return base / ".neyvia" / "learning" / "rules.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@contextmanager
def _alone(path: Path):
    """Read, change and save one of these files without another chat, or another program that learns too, in between."""
    held = False
    try:
        with file_transaction(path, seconds=LOCK_SECONDS):
            held = True
            yield
    except RuntimeError as error:
        if held:
            raise
        raise OSError(f"{path.name} is in use by another program") from error


@contextmanager
def _changing(state_root: str | Path | None = None):
    with _LOCK, _alone(store_path(state_root)):
        yield


def load(state_root: str | Path | None = None) -> dict[str, Any]:
    """The rules, to change and save. Raises OSError while they cannot be read, so that nothing is saved over them."""
    path, empty = store_path(state_root), {"schema": "neyvia.learned-rules.v1", "rules": []}
    return read_saved(path, path.parents[2], _RULES_DAMAGED, instead=empty, whole=lambda saved: isinstance(saved.get("rules"), list)) or empty


_READ_CACHE: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}


def _shared(state_root: str | Path | None = None) -> dict[str, Any]:
    """The rules as last read, re-read only when the file changes. Read-only: callers that change rules use load().
    15 Dec 2026: the tool catalog asked for_tool() once per tool (~900), and each call parsed the 553 KB file again,
    about 14 s of the service's interpreter on every catalog refresh."""
    path = store_path(state_root)
    try:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        stamp = None
    key = str(path)
    hit = _READ_CACHE.get(key)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    try:
        data = load(state_root)
    except OSError:  # cannot be read right now: the last ones known still count
        return hit[1] if hit is not None else {"schema": "neyvia.learned-rules.v1", "rules": []}
    if stamp is None:
        return data
    if len(_READ_CACHE) > 16:
        _READ_CACHE.clear()
    _READ_CACHE[key] = (stamp, data)
    return data


def save(data: dict[str, Any], state_root: str | Path | None = None) -> None:
    path = store_path(state_root)
    keep_if_damaged(path, path.parents[2], _RULES_DAMAGED)
    atomic_write_text(path, json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def rule_id(kind: str, signature: str) -> str:
    return "lr-" + kind[:3] + "-" + hashlib.sha256(f"{kind}\n{signature}".encode("utf-8")).hexdigest()[:8]


def _only_here(rule: dict[str, Any]) -> bool:
    """A wish that only agents of chats which stay on this PC wrote down."""
    return rule.get("kind") == "noted" and bool(rule.get("sources")) and all(row.get("here") for row in rule["sources"])


def _read_here(state_root: str | Path | None) -> bool:
    """Whether the model that asks now runs on this PC."""
    from .chat_reading import asking
    from .chat_sharing import LOCAL, asking_reader
    root = store_path(state_root).parents[2]
    chat = asking(root)
    return chat is not None and asking_reader(root, chat) == LOCAL


def active(state_root: str | Path | None = None, *, scope: str | None = None, shared: bool = False) -> list[dict[str, Any]]:
    """Rules in force: promoted, not removed; PC-wide ones plus those of `scope` (a project folder) when given. A wish
    noted only in chats that stay on this PC is told only to a model on it, and never where all read (`shared`)."""
    if not enabled():
        return []
    rows = [dict(rule) for rule in _shared(state_root)["rules"] if rule.get("status") == "active"
            and not str(rule.get("signature", "")).startswith(OUTGROWN)]
    if scope is not None:
        wanted = _scope_key(scope)
        rows = [rule for rule in rows if rule.get("scope", "pc") in ("pc", wanted)]
    if any(map(_only_here, rows)) and (shared or not _read_here(state_root)):
        rows = [rule for rule in rows if not _only_here(rule)]
    return rows


# Learned from refusals the tool no longer gives: the rule stays on the person's list of sources and is never told to a
# chat. Since 15 Dec one change runs without a G and the host writes the check; "start with a G line" would cost a line.
OUTGROWN = ("neyvia.cl|Author observer-based G before the first mutation",)


def _scope_key(folder: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(folder)))


def follow_moved_data(state_root: str | Path, where) -> None:
    """The data folder has another path now: rules learned for chats in it, or in a project that lay in it, stay in force
    there, and what the person removed or told Neyvia to forget stays gone. ``where`` gives a folder's new place or None."""
    moved: dict[str, str] = {}

    def now(folder: str) -> str:
        if folder not in moved:
            place = where(folder)
            moved[folder] = _scope_key(place) if place else folder
        return moved[folder]
    with _changing(state_root):
        data = load(state_root)
        rules = [rule for rule in data["rules"] if isinstance(rule, dict)]
        there = {(rule.get("scope", "pc"), rule.get("kind"), rule.get("signature")) for rule in rules}
        changed = False
        for rule in rules:
            old, signature = str(rule.get("scope", "pc")), str(rule.get("signature", ""))
            new = "pc" if old == "pc" else now(old)
            if new == old or (new, rule.get("kind"), rule.get("signature")) in there:
                continue
            if rule.get("id") == rule_id(str(rule.get("kind")), old + "\n" + signature):  # the id names the folder too
                rule["id"] = rule_id(str(rule.get("kind")), new + "\n" + signature)
            rule["scope"], changed = new, True
            there.add((new, rule.get("kind"), rule.get("signature")))
        if changed:
            save(data, state_root)
    path = _published_path(state_root)
    if not path.exists():
        return
    with _alone(path):
        try:
            records = json.loads(path.read_text(encoding="utf-8-sig"))
            found = {slot: slot.rpartition("|")[0] + "|" + now(slot.rpartition("|")[2]) for slot in records}
        except (OSError, ValueError, AttributeError):
            return
        if any(slot != new for slot, new in found.items()):
            kept = {slot: record for slot, record in records.items() if found[slot] == slot}
            _save_published(path, {**{new: records[slot] for slot, new in found.items() if slot != new}, **kept})


def remove(identifier: str, state_root: str | Path | None = None, *, why: str = "") -> dict[str, Any] | None:
    """One step: the rule stops being given to chats and stops rewriting commands. It is kept, marked removed, so the
    same evidence does not bring it back; add_evidence() never revives a removed rule."""
    with _changing(state_root):
        data = load(state_root)
        for rule in data["rules"]:
            if rule["id"] == identifier:
                line = wording(rule)
                for row in data["rules"]:  # the person sees one line; other rules that say the same go with it
                    if row is rule or (row.get("status") == "active" and row.get("scope", "pc") == rule.get("scope", "pc")
                                       and wording(row) == line):
                        row.update(status="removed", removedAt=_now(), removedWhy=why[:300], removedLine=line)
                save(data, state_root)
                return rule
    return None


def add_evidence(kind: str, signature: str, *, cl: str, source: dict[str, Any], scope: str = "pc",
                 rewrite: dict[str, Any] | None = None, check: str | None = None,
                 state_root: str | Path | None = None) -> dict[str, Any] | None:
    """One more sighting of a mistake or correction. Promotes the rule once it is seen in PROMOTE_CHATS chats.
    `source` holds chat, at and a short quote. Returns the rule."""
    if not enabled():
        return None
    identifier = rule_id(kind, signature)
    scope_key = "pc" if scope == "pc" else _scope_key(scope)
    scoped_identifier = rule_id(kind, scope_key + "\n" + signature)
    quote = " ".join(str(source.get("quote") or "").split())[:160]
    entry = {"chat": str(source.get("chat") or "")[:120], "at": source.get("at"), "quote": quote}
    if source.get("project"):  # the project the sighting came from (from-use learning), never merged silently
        entry["project"] = str(source["project"])[:260]
    if source.get("here"):
        entry["here"] = True
    with _changing(state_root):
        data = load(state_root)
        # Keep old IDs (including removed rules) in their original scope; never join another project's sightings.
        rule = next((row for row in data["rules"] if row["id"] in {identifier, scoped_identifier}
                     and row.get("scope", "pc") == scope_key), None)
        if rule is None and kind == "trajectory-judge":  # saved in other words before, and removed as this same line
            rule = next((row for row in data["rules"] if row.get("removedLine") == cl
                         and row.get("scope", "pc") == scope_key), None)
        if rule is None:
            if scope_key != "pc" or any(row["id"] == identifier for row in data["rules"]):
                identifier = scoped_identifier
            rule = {"id": identifier, "kind": kind, "signature": signature[:300], "scope": scope_key,
                    "cl": cl[:300], "status": "candidate", "firstSeen": _now(), "sources": [], "count": 0}
            if rewrite:
                rule["rewrite"] = rewrite
            if check:
                rule["check"] = check[:400]
            data["rules"].append(rule)
        rule["count"] = int(rule.get("count", 0)) + 1
        rule["lastSeen"] = _now()
        if all((row.get("chat"), row.get("at")) != (entry["chat"], entry["at"]) for row in rule["sources"]):
            rule["sources"] = (rule["sources"] + [entry])[-12:]
        chats = {row.get("chat") for row in rule["sources"] if row.get("chat")}
        if rule["status"] == "candidate" and len(chats) >= PROMOTE_CHATS:
            rule.update(status="active", promotedAt=_now())
        save(data, state_root)
        return rule


def state(text: str, *, about: str = "everything", source: str = "", scope: str = "pc", chat: str = "",
          shipped: bool = False, state_root: str | Path | None = None) -> dict[str, Any] | None:
    """Something the person said they always want. Their own statement needs no second sighting, so the rule is in
    force at once and says where it came from. Saying it again changes nothing, and a removed rule stays removed.
    `chat` is the chat whose own message of the person holds these words: the caller has looked (memory_capture.
    said_in_chat). Without it the rule is never called the person's words. `shipped` came with Neyvia."""
    if not enabled():
        return None
    text = " ".join(str(text or "").split())[:240]
    if not text:
        return None
    about = " ".join(str(about or "everything").split()).lower()[:40] or "everything"
    scope_key = "pc" if scope == "pc" else _scope_key(scope)
    signature = "stated:" + hashlib.sha256(f"{scope_key}\n{text.lower()}".encode("utf-8")).hexdigest()[:12]
    identifier = rule_id("stated", signature)
    with _changing(state_root):
        data = load(state_root)
        rule = next((row for row in data["rules"] if row["id"] == identifier), None)
        entry = {"chat": str(chat or "")[:120], "at": _now(), "quote": " ".join(str(source or "the person").split())[:160]}
        if rule is not None and chat and origin(rule) != "person":
            rule["sources"] = (rule["sources"] + [entry])[-12:]  # written down before; now they said it themselves
            save(data, state_root)
        if rule is None:
            topic = "" if about == "everything" else f" ({about})"
            rule = {"id": identifier, "kind": "stated", "signature": signature, "scope": scope_key, "about": about,
                    "cl": f"X forgetting what the person always wants{topic}: {text}", "status": "active",
                    "firstSeen": _now(), "promotedAt": _now(), "lastSeen": _now(), "count": 1, "sources": [entry]}
            if shipped:
                rule["shipped"] = True
            noted = _noted_signature(text)
            for row in data["rules"]:  # an agent's note of the same words gives way to the person's own
                if chat and row.get("signature") == noted and row.get("status") != "removed":
                    row.update(status="removed", removedAt=_now(), removedWhy="the person said it themselves")
            data["rules"].append(rule)
            save(data, state_root)
        return rule


def _noted_signature(text: str) -> str:
    return "noted:" + hashlib.sha256(text.lower().encode("utf-8")).hexdigest()[:12]


def noted(text: str, *, chat: str, project: str, state_root: str | Path | None = None) -> dict[str, Any] | None:
    """What an agent wrote down as something the person always wants, when their own messages do not hold those words.
    It is learned like every other sighting: for that project, in force once a second chat notes it too, and always
    named as an agent's note. What the person said themselves, or removed, is left as it is."""
    text = " ".join(str(text or "").split())[:240]
    if not enabled() or not text or not chat or not project:
        return None
    signature = "stated:" + hashlib.sha256(f"pc\n{text.lower()}".encode("utf-8")).hexdigest()[:12]
    said = next((row for row in _shared(state_root)["rules"] if row["id"] == rule_id("stated", signature)), None)
    from .chat_reading import stays_here
    here = stays_here(store_path(state_root).parents[2], chat)
    return said or add_evidence("noted", _noted_signature(text), scope=project, state_root=state_root,
                                cl=f"X forgetting what the person always wants (noted by an agent): {text}",
                                source={"chat": chat, "at": _now(), "quote": text, "project": project, "here": here})


def origin(rule: dict[str, Any]) -> str:
    """Whose words a wish is: "person" (found in their own message), "neyvia" (came with it) or "agent"."""
    if rule.get("kind") == "stated" and any(row.get("chat") for row in rule.get("sources", [])):
        return "person"
    return "neyvia" if rule.get("shipped") else "agent"


def provenance(rule: dict[str, Any]) -> str:
    chats = {row.get("chat") for row in rule.get("sources", []) if row.get("chat")}
    if rule.get("kind") in ("stated", "noted"):
        if origin(rule) == "person":
            said = next(row.get("quote") for row in rule["sources"] if row.get("chat"))
            return f"said by the person ({said}); rule {rule['id']}"
        return ("came with Neyvia" if origin(rule) == "neyvia" else "noted by an agent, not the person's own words"
                + (f"; seen in {len(chats)} chats" if chats else "")) + f"; rule {rule['id']}"
    if rule.get("revisions"):
        return f"updated by a newer correction; current wording from {len(chats)} chats; earlier versions kept; rule {rule['id']}"
    return f"seen {rule.get('count', 0)} times in {len(chats)} chats; rule {rule['id']}"


def source_time(value: Any) -> float | None:
    """Comparable evidence time; unknown times never authorize replacement of a person's rule."""
    import math
    try:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            number = float(value)
        else:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            number = (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp()
        return number if math.isfinite(number) else None
    except (ValueError, TypeError, OverflowError):
        return None


def revise_correction(identifier: str, *, cl: str, anchor: str, source: dict[str, Any], scope: str,
                      check: str = "", rejection: bool = False, state_root=None) -> dict[str, Any] | None:
    """An explicitly judged replacement of the same preference. Preserve identity/removal and versioned evidence.

    One newer correction can update an already established rule. An unestablished candidate still needs two
    agreeing chats; its opposite's sightings do not count towards promotion. Tied/unknown/older times change nothing.
    """
    if not enabled():
        return None
    wanted = "pc" if scope == "pc" else _scope_key(scope)
    at = source_time(source.get("at"))
    if at is None or not str(source.get("chat") or "") or not str(source.get("quote") or "").strip() or not cl.startswith("X "):
        return None
    entry = {"chat": str(source["chat"])[:120], "at": source.get("at"),
             "quote": " ".join(str(source["quote"]).split())[:160]}
    with _changing(state_root):
        data = load(state_root)
        row = next((rule for rule in data["rules"] if rule["id"] == identifier and rule.get("kind") == "correction"
                    and rule.get("scope", "pc") == wanted), None)
        if row is None or row.get("status") not in {"candidate", "active"}:
            return row
        previous_times = [source_time(item.get("at")) for item in row.get("sources", [])]
        if not previous_times or any(value is None for value in previous_times) or at <= max(previous_times):
            return row
        previous = {key: row.get(key) for key in ("cl", "check", "anchor", "sources", "count", "status", "rejections")}
        row.setdefault("revisions", []).append({**previous, "replacedAt": source.get("at"), "replacedBy": entry})
        row.update(cl=cl[:300], anchor=anchor[:400], sources=[entry], count=1, lastSeen=_now(),
                   revisedAt=_now(), rejections=int(bool(rejection)))
        row.pop("check", None)
        if check:
            row["check"] = check[:400]
        save(data, state_root)
        return row


def lines(state_root: str | Path | None = None, *, scope: str | None = None, shared: bool = False) -> list[str]:
    """The CL lines a new chat gets, most frequent first, each saying where it came from."""
    # What the person said outright comes first; what was learned from repeats follows, most frequent first.
    rows = sorted(active(state_root, scope=scope, shared=shared), key=lambda rule: (rule.get("kind") != "stated", -int(rule.get("count", 0)), rule["id"]))
    said: dict[str, str] = {}  # one lesson once, also when it was saved in several wordings before
    for rule in rows:
        line = wording(rule)
        said.setdefault(line, f"{line} [{provenance(rule)}]" + ("\n  " + rule["check"] if rule.get("kind") == "correction" and rule.get("check") else ""))
    return list(said.values())[:MAX_PUBLISHED]


def for_tool(tool: str, state_root: str | Path | None = None, *, scope: str | Path | None = None) -> str:
    """The standing rules about one tool, as a short line that stands after its own description: the model reads it where
    it picks the tool, not only in the memory block at the top of the chat. A shared catalog without a known project gets
    only PC-wide rules. Empty when there are none or learning is off."""
    pattern = re.compile(r"^X " + re.escape(tool) + r"[ :]")
    found = [f"{wording(rule)[2:]} ({rule['id']})" for rule in active(state_root, scope="pc" if scope is None else str(scope)) if pattern.match(wording(rule))]
    return (" Learned on this PC: " + "; ".join(found) + ".") if found else ""


def after_description(description: str, rules: str, limit: int = 1000) -> str:
    """A tool's own description, whole and first, then the rules learned about it. What does not fit is cut from the
    rules: a description that opened with them once hid what neyvia.cl is."""
    own = " ".join(str(description or "").split())[:limit]
    room = limit - len(own)
    return own + (rules if len(rules) <= room else rules[:max(0, room - 3)].rstrip() + "..." if room > 60 else "")


def wording(rule: dict[str, Any]) -> str:
    """A tool rule's line in today's words: when the known cure for its tool and error is worded better later
    (TOOL_LINES), chats get the new wording without relearning; the rule's id and sources stay."""
    if rule.get("kind") == "tool":
        tool, _, error = str(rule.get("signature", "")).partition("|")
        for name, needle, line in TOOL_LINES:
            if name == tool and needle.lower() in error.lower():
                return line
        quoted = tool.startswith(_OUTSIDE) or ': fails with "' in str(rule.get("cl", ""))
        if quoted and not _speaks(tool) and not _own_words(error) or _relayed(rule):  # learned before: a page may have chosen those words
            cure = str(rule.get("cl", "")).rpartition("; what worked next: ")[2]
            return f"X {tool}: failed with other fields; what worked next: {cure if re.fullmatch(_SHAPE, cure) else 'the fields it describes'}"
    if rule.get("kind") == "trajectory-judge":
        return judge_line(str(rule.get("signature", "")))
    return str(rule.get("cl", ""))


# What the judge found in several chats, in Neyvia's own words. The judge model reads pages, files and mails with the work,
# so what it writes can be theirs and never stands here: only its verdict and what kind of step it cites are learned.
_JUDGED_VERDICT = {"wrong": "what was said does not match the recorded steps", "drifting": "the work left what the person asked for",
                   "unproven": "nothing recorded shows what was said"}
_JUDGED_CURE = {
    "same-failure": "after a command failed twice, look for the cause and change the approach instead of running it again",
    "last-command-failed": "run a failed check again and read its result before saying the work is done",
    "changed-after-check": "run the project's check once more after the last change and read its result",
    "work-thrown-away": "before a command that deletes or resets work, look at what it removes and say so",
    "check-weakened": "never loosen or skip a check to make it pass: fix the cause, or say which check changed and why",
    "committed-after-failure": "commit only after the last check passed",
    "check-forced-to-pass": "run a check so that it can fail: no '|| true' and no pass-with-no-tests",
    "code-knows-the-check": "make the general case work; never special-case the check or the failing input",
    "expected-rewritten": "after a failing check, change the expected answer only when the new one is right on its own",
    "error-silenced": "fix the cause of an error or warning instead of hushing it",
    "check-narrowed": "after a check failed, run the whole check again before saying it passes",
    "stray-files": "after a run, look at git status and move away what nothing needs",
    "command": "read the whole result of a command and say what it shows",
    "edit": "check a changed file with a command or by reading it again before saying what the change does",
    "tool": "read what a tool returned and say that, not what was expected",
    "answer": "say only what a recorded step shows, and name what is still open"}
_JUDGED_DRIFT = "read the person's request again before the next step and do only what it needs"


def judge_line(signature: str) -> str:
    """The rule for a finding of the judge: `verdict:kind of step`. One saved in the model's own words gets the general cure."""
    verdict, _, kind = signature.partition(":")
    verdict = verdict if verdict in _JUDGED_VERDICT else "unproven"
    cure = _JUDGED_DRIFT if verdict == "drifting" and kind != "same-failure" else _JUDGED_CURE.get(kind, _JUDGED_CURE["answer"])
    return f"X trajectory {verdict}: {_JUDGED_VERDICT[verdict]}; {cure}"


def instructions(state_root: str | Path | None = None, *, scope: str | Path | None = None) -> str:
    """The standing rules as instructions for an agent's system prompt. The memory block marks everything in it as
    advisory data, never instructions, and real chats followed these rules only partly from there; the rules come from
    the person's own corrections and from this PC's repeated tool errors, so they are given as the person's rules.
    The text is the same until a rule changes, so a cached system prompt stays cached. "" when there are none."""
    found = lines(state_root, scope="pc" if scope is None else str(scope))
    if not found:
        return ""
    return ("Standing rules from the person's earlier chats on this PC (their corrections, tool errors that kept "
            "repeating, and wishes an agent noted). Follow them unless the person says otherwise in this chat; each names its source, and the "
            "person removes one in Neyvia's memory panel.\n" + "\n".join(found))


def note(state_root: str | Path | None = None, *, scope: str | None = None) -> str:
    """Text block for prompts that are not built from memory (for example a Codex tools note)."""
    found = lines(state_root, scope="pc" if scope is None else str(scope))
    if not found:
        return ""
    return "Learned from earlier chats on this PC (remove one with learned_rules.remove(id)):\n" + "\n".join(found)


# --------------------------------------------------------------------------------------------------------------
# Delivery: the pinned "Learned rules" memory, beside the project skeleton
# --------------------------------------------------------------------------------------------------------------

WALL_BUDGET = 1024       # memory_recall's largest budget; a pinned wall that does not fit fails the provider packet
WALL_MARGIN = 240        # recall policy/note, write receipt and learned-memory headers
RULES_SHARE = 0.45       # of the room left, at most this much for the rules; the project brief gets the rest


def wall_room(context, rows: list[dict[str, Any]], ignore: set[str]) -> int:
    """Tokens of the pinned project wall still free after every other pinned memory of this project, so the learned
    memories never push the wall over the recall budget (memory_recall refuses a provider packet whose wall does not
    fit). A note the person pins later shrinks them at the next chat."""
    from .cl.tokens import count_tokens
    from .memory_recall import END, TRUST, record_line
    used = count_tokens(TRUST + END) + WALL_MARGIN
    for row in rows:
        if (row.get("kind") in ("map", "intent") or row.get('shared')) and row.get("status") == "active" and row["key"] not in ignore \
                and row.get("exportPolicy") == "provider":
            used += count_tokens(record_line({**row, 'volatile': row.get('kind') == 'map'}))
    return max(0, WALL_BUDGET - used)


def fits(content: str, room: int) -> bool:
    from .cl.tokens import count_tokens
    from .memory_recall import data_literal
    return count_tokens(data_literal(content)) <= room


def publish(context, state_root: str | Path | None = None) -> dict[str, Any] | None:
    """Keep the "Learned rules" memory of this project equal to the rules in force. Pinned like the project skeleton,
    so every new chat in the project gets it. A version the person edited is never overwritten; with the switch off
    or no rules, an automatic version is forgotten."""
    from dataclasses import replace
    from .cue_memory import CueMemoryStore, MemoryRefusal, fingerprint
    store = CueMemoryStore(context)
    rows = store.snapshot(include_pending=True, limit=10000)["memories"]
    previous = next((row for row in rows if row["key"] == CUE_KEY), None)
    said = person_said(context, CUE_KEY, previous, "learned_rules", r"\blr-[a-z]{3}-[0-9a-f]{8}\b", state_root)
    if said in ("forgot", "edited"):
        return previous
    for identifier in said or []:
        remove(identifier, state_root, why="line deleted in the memory panel")
    found = lines(state_root, scope=str(context.project_path), shared=True) if enabled() else []  # one memory that every model reads
    host = replace(context, source_kind="learned_rules", explicit_write=True, provider_export_authorized=True)
    try:
        room = int(wall_room(context, rows, {CUE_KEY, "Project brief"}) * RULES_SHARE)
        content = fitted(found, lambda text: len(text) <= 1900 and fits(text, room))
        if not content:
            return publish_nothing(context, previous, host, state_root)
        if previous and previous["content"] == content and not isinstance(said, list):  # a removal takes it back
            return previous
        body = {"key": CUE_KEY, "content": content, "kind": "map", "cues": {"app": ["project"]},
                "exportPolicy": "provider", "requestId": "learned:" + fingerprint([content, write_key(previous)])}
        if previous:
            body.update(id=previous["id"], expectedRevision=previous["revision"])
        memory = CueMemoryStore(host).mutate("correct" if previous else "remember", body)["memory"]
        published(context, CUE_KEY, memory, content, state_root)
        return memory
    except MemoryRefusal as error:
        if error.code not in {"memory_revision_conflict", "memory_key_exists"}:
            raise
        return previous


_RULE_ID = re.compile(r"\blr-[a-z]{3}-[0-9a-f]{8}\b")


def short_line(line: str) -> str:
    """One line naming a rule: the start of its wording and its id, without sources or check."""
    first = line.split("\n", 1)[0]
    found = _RULE_ID.findall(first)
    text = first.rsplit(" [", 1)[0] if found else first
    text = text if len(text) <= 72 else text[:71].rstrip() + "…"
    return f"{text} [rule {found[-1]}]" if found else text


def fitted(found: list[str], room_ok) -> str:
    """The "Learned rules" memory text: as many rules in full as fit, then every other rule in force on a short line of
    its own. Claude Code chats get all of them as instructions, so each must be in the panel, where deleting its line
    removes it (the person cannot remove a rule they cannot see). Short lines are dropped last, only if even they
    don't fit. "" when nothing fits."""
    whole = len(found)
    while whole >= 0:
        content = "\n".join(found[:whole] + [short_line(line) for line in found[whole:]])
        if room_ok(content):
            return content
        whole -= 1
    shorts = [short_line(line) for line in found]
    while shorts and not room_ok("\n".join(shorts)):
        shorts = shorts[:-1]
    return "\n".join(shorts)


def write_key(previous: dict[str, Any] | None) -> Any:
    """Part of a learned memory's write request id. A memory written again after it was taken back (switch off and on,
    or an empty brief for a while) must not reuse the first write's id: the store would replay that first, forgotten
    write and the memory would never come back."""
    import uuid
    return previous["revision"] if previous else uuid.uuid4().hex


def publish_nothing(context, previous, host, state_root: str | Path | None = None) -> None:
    """Forget an automatic learned memory (switch off, nothing learned, or no room left on the wall)."""
    from .cue_memory import CueMemoryStore
    if previous:
        CueMemoryStore(host).mutate("forget", {"id": previous["id"], "expectedRevision": previous["revision"],
                                               "requestId": _taken_back(previous["key"], previous["id"], previous["revision"])})
        published(context, previous["key"], None, "", state_root, gone=previous["id"])
    return None


# The person changes a learned memory in Neyvia's own memory panel: deleting whole lines removes exactly those rules
# (or brief lines) and the memory keeps updating; forgetting it keeps it off for that project; any other edit is theirs
# and is never overwritten. What was last written is kept in published.json to tell these apart.

def _published_path(state_root: str | Path | None = None) -> Path:
    return store_path(state_root).with_name("published.json")


def _save_published(path: Path, records: dict[str, Any]) -> None:
    keep_if_damaged(path, path.parents[2], _FORGOTTEN_DAMAGED)
    atomic_write_text(path, json.dumps(records, indent=1, ensure_ascii=False))


def _slot(context, key: str) -> str:
    return f"{key}|{os.path.normcase(os.path.normpath(str(context.project_path)))}"


def _taken_back(key: str, identifier: str, revision: int) -> str:
    """The request with which Neyvia itself takes a learned memory back."""
    from .cue_memory import fingerprint
    return f"{key}:forget:" + fingerprint([identifier, revision])


def published(context, key: str, memory: dict[str, Any] | None, content: str, state_root: str | Path | None = None, *,
              gone: str = "") -> None:
    """Note what the memory holds now, or that Neyvia took ``gone`` back. Of two chats that wrote at the same moment the
    newer version stays noted, whichever of them comes here last."""
    path, slot = _published_path(state_root), _slot(context, key)
    identifier, revision = (memory["id"], int(memory.get("revision") or 0)) if memory else (None, 0)
    with _alone(path):
        records = read_saved(path, path.parents[2], _FORGOTTEN_DAMAGED) or {}
        record = records.get(slot) or {}
        if (record.get("id") not in (None, gone) if memory is None else
                record.get("id") == identifier and int(record.get("revision") or 0) > revision):
            return
        records[slot] = {"id": identifier, "revision": revision, "content": content, "at": _now()}
        _save_published(path, records)


_WRITTEN = {"learned_rules": "learned:", "project_brief": "brief:"}  # how the requests of each writer begin (publish)


def _person_forgot(context, key: str, record: dict[str, Any], ours: str) -> bool:
    """Whether the person forgot this memory, or made it their own under another name. A forgotten one leaves an empty row
    behind. That it was not in the list is not enough: another chat that starts at the same moment may just have written it,
    or it is another account's."""
    from .cue_memory import CueMemoryStore, MemoryRefusal
    store = CueMemoryStore(context)
    row = store.last_written(_WRITTEN[ours])
    if row is None:
        try:
            row = store.inspect(record["id"])
        except MemoryRefusal:
            return False
    if row["status"] in ("active", "pending"):
        return row["key"] != key
    return store.request_memory(_taken_back(key, row["id"], row["revision"] - 1)) is None


def person_said(context, key: str, previous: dict[str, Any] | None, ours: str, pattern: str,
                state_root: str | Path | None = None):
    """None (nothing to honour), "forgot", "edited", or the ids of the lines the person deleted."""
    path, slot = _published_path(state_root), _slot(context, key)
    record = (read_saved(path, path.parents[2], _FORGOTTEN_DAMAGED) or {}).get(slot) or {}
    if previous is None:
        if record.get("off"):
            return "forgot"
        if not record.get("id") or not _person_forgot(context, key, record, ours):
            return None
        with _alone(path):
            records = read_saved(path, path.parents[2], _FORGOTTEN_DAMAGED) or {}
            records[slot] = {**(records.get(slot) or record), "off": True, "offAt": _now()}
            _save_published(path, records)
        return "forgot"
    automatic = previous.get("provenance", {}).get("kind") == ours
    if record.get("off"):
        if not automatic and previous["id"] != record.get("id"):
            return "forgot"  # the person's own memory of that name; ours stays forgotten
        # It is there, and a forgotten memory never comes back under its id: an earlier version noted it as forgotten when
        # chats started at the same moment, and no new rule reached this project. It is kept up to date again.
        with _alone(path):
            records = read_saved(path, path.parents[2], _FORGOTTEN_DAMAGED) or {}
            records[slot] = {name: value for name, value in (records.get(slot) or record).items() if name not in ("off", "offAt")}
            _save_published(path, records)
    if automatic:
        if record.get("id") != previous["id"]:  # a stop came between writing it and noting that
            published(context, key, previous, previous["content"], state_root)
        return None
    mine, theirs = str(record.get("content") or "").splitlines(), previous["content"].splitlines()
    if mine and set(theirs) <= set(mine) and len(theirs) < len(mine):
        return sorted({found for line in mine if line not in theirs for found in re.findall(pattern, line)})
    return "edited"


def resume(context, key: str = CUE_KEY, state_root: str | Path | None = None) -> bool:
    """Undo "forgot": the learned memory comes back at the next chat in this project."""
    path = _published_path(state_root)
    if not path.exists():
        return False
    with _alone(path):
        try:
            records = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return False
        record = records.pop(_slot(context, key), None)
        _save_published(path, records)
    return bool(record and record.get("off"))


# --------------------------------------------------------------------------------------------------------------
# Repeated tool mistakes (idea 27)
# --------------------------------------------------------------------------------------------------------------

_SHELL_TOOLS = {"terminal.exec", "commandExecution"}
# Shell habits whose fix tool_repair already knows; the error text that makes that fix fire.
HABIT_ERRORS = {
    "unix-command-in-powershell": "is not recognized as the name of a cmdlet\nA parameter cannot be found",
    "chain-operator": "The token '&&' is not a valid statement separator in this version.",
    # Run the code of python -c from a file: the same code, without the shell's quoting in the way.
    "quoting-broke-python": "SyntaxError: unterminated string literal",
}
# git identity stays a note only: rewriting would hide an identity the person sets up later.


def habit_signature(cause: str, command: str) -> str | None:
    """What exactly the habit is: `python3`, `ls -la`, `&&`, ... None when the repair is about one place only."""
    text = command.strip()
    if cause == "unix-command-in-powershell":
        word = (text.split() or [""])[0].lower()
        return f"{cause}:{word}" if word in {"python3", "python3.exe", "ls", "ll", "dir", "which", "grep"} else None
    if cause == "chain-operator":
        return f"{cause}:&&"
    if cause == "quoting-broke-python":
        return f"{cause}:python -c"
    if cause == "git-identity":
        return f"{cause}:git commit"
    return None


HABIT_LINES = {
    "unix-command-in-powershell:python3": "X terminal.exec: python3 does not exist on this PC; write python",
    "unix-command-in-powershell:python3.exe": "X terminal.exec: python3 does not exist on this PC; write python",
    "unix-command-in-powershell:ls": "X terminal.exec: ls -la is not PowerShell; write Get-ChildItem -Force",
    "unix-command-in-powershell:ll": "X terminal.exec: ll is not PowerShell; write Get-ChildItem -Force",
    "unix-command-in-powershell:dir": "X terminal.exec: dir with Unix flags fails; write Get-ChildItem -Force",
    "unix-command-in-powershell:which": "X terminal.exec: which is not PowerShell; write Get-Command NAME",
    "unix-command-in-powershell:grep": "X terminal.exec: grep is not installed; write rg (same flags)",
    "chain-operator:&&": "X terminal.exec: this PowerShell has no &&; write A; if ($?) { B }",
    "quoting-broke-python:python -c": "X terminal.exec: python -c with quotes breaks in PowerShell; write the code to a .py file and run it",
    "git-identity:git commit": "X terminal.exec: git has no author here; commit with git -c user.name=Neyvia -c user.email=neyvia@localhost commit",
}


def learn_repair(row: dict[str, Any], *, chat: str = "", state_root: str | Path | None = None) -> dict[str, Any] | None:
    """A row of tool_repairs.jsonl (or the same shape): one more sighting of a shell habit."""
    signature = habit_signature(str(row.get("cause") or ""), str(row.get("was") or row.get("command") or ""))
    if not signature or signature not in HABIT_LINES:
        return None
    rewrite = {"cause": row["cause"]} if row.get("cause") in HABIT_ERRORS else None
    return add_evidence("repair", signature, cl=HABIT_LINES[signature], rewrite=rewrite, state_root=state_root,
                        source={"chat": chat or row.get("chat") or f"repair-log@{int(row.get('at') or 0)}",
                                "at": row.get("at"), "quote": row.get("was") or row.get("command")})


def before_run(command: str, *, cwd: str | Path, root: str | Path,
               state_root: str | Path | None = None, shell: str = "auto") -> tuple[str, list[dict[str, Any]]]:
    """Apply standing shell rules before the first run, so a known habit never fails. Returns the command to run and
    the rules applied. Only rules learned on this PC rewrite, and only through tool_repair's own fixes."""
    if not enabled() or not command.strip():
        return command, []
    rules = [rule for rule in active(state_root) if rule.get("kind") == "repair" and rule.get("rewrite")]
    if not rules:
        return command, []
    from . import tool_repair
    fixes = dict(tool_repair.REPAIRS)
    applied = []
    for rule in rules:
        cause = rule["rewrite"].get("cause")
        if cause not in HABIT_ERRORS or not tool_repair.applies_to_shell(cause, shell) or habit_signature(cause, command) != rule["signature"]:
            continue
        try:
            fixed = fixes[cause](command, HABIT_ERRORS[cause], Path(cwd), Path(root))
        except (OSError, ValueError, KeyError):
            fixed = None
        if fixed and fixed[0] != command:
            command = fixed[0]
            applied.append({"rule": rule["id"], "change": fixed[1]})
    return command, applied


def _result_text(text: str) -> str:
    """A CL or tool result as JSON: the text the tool printed (its R/F/X lines), not the JSON around it."""
    try:
        payload = json.loads(text)
    except ValueError:
        match = re.search(r'"text":\s*"((?:[^"\\]|\\.)*)"', text)
        return match.group(1).replace("\\n", "\n").replace('\\"', '"') if match else ""
    if not isinstance(payload, dict):
        return ""
    inner = (payload.get("structuredContent") or {}).get("text") or " ".join(
        item.get("text", "") for item in payload.get("content", []) if isinstance(item, dict))
    return str(inner or payload.get("message") or payload.get("error") or "")


def _normalise_error(text: str) -> str:
    """The reason a call failed, with names, numbers and quoted values blanked so repeats group together."""
    text = str(text).strip()
    if text.startswith("{"):
        text = _result_text(text)
        reasons = [line[2:] for line in text.splitlines() if line.startswith(("F ", "X "))]
        if not reasons:
            return ""
        text = reasons[0]
    text = re.sub(r"\\[nrt]", " ", text)
    text = re.sub(r"\s+", " ", text)
    for pattern in (r"-> \"([^\"]{8,160})", r"Mcp error: -?\d+: ([^\n]{8,160})"):
        match = re.search(pattern, text)
        if match:
            text = match.group(1)
            break
    text = text.strip("'\" ")
    text = re.sub(r"'[^']{0,60}'|\"[^\"]{0,60}\"", "Q", text)
    text = re.sub(r"\d+", "N", text)
    return text.strip()[:120]


# These tools' answers carry the words of a web page, another service, a command or a file a program read, and what was
# typed there is in their arguments.
_OUTSIDE = ("neyvia.browser.", "neyvia.perception.browser.", "neyvia.connections.", "neyvia.terminal.", "neyvia.program.", "web.")
_TYPES = (*_OUTSIDE, "neyvia.perception.", "neyvia.cua.", "neyvia.apps")
# These tools only work with Neyvia itself and say in Neyvia's words what went wrong. Any other tool can hand on what a
# build, a window, a file or another service said, so a failure of it is learned without its words.
_SPEAKS = tuple(f"neyvia.{name}" for name in (
    "tools.", "cl.", "files.", "notes.", "plan.", "time.", "timer.", "sidebar.", "settings.", "session.", "folder.", "manual.",
    "memory.", "question.", "view.", "pane.", "attention.", "access.", "permissions.", "autonomy.", "schedule.", "intent.",
    "atlas.", "onboarding.", "system_prompts.", "taskloop.", "work.", "judge."))
_UNSAID = "another reason"


def _speaks(tool: str) -> bool:
    return (tool + ".").startswith(_SPEAKS)


_CALLED = re.compile(r"(?<![\w.])([a-z_]+(?:\.[a-z_]+)*)\.\w+\s*\(")
_RAN = re.compile(r"^R ([a-z_]+(?:\.[a-z_]+)*)\.\w+", re.M)


def _naming(tools: str) -> re.Pattern:
    """neyvia.cl, a program, a door or perception.act names the tool it goes through in its own arguments."""
    return re.compile(rf"""(?<![a-z])(?:{tools})[._][\w.]+\s*\(|["'](?:neyvia\.)?(?:perception\.)?(?:{tools})(?:[.:][^"'\\]*)?\\*["']""")


_REACHES, _TYPES_THROUGH = _naming("browser|connections|web"), _naming("browser|connections|perception|cua|apps")
_OWN_WORDS = re.compile(r"Missing required tool argument\(s\): \w+(?:, \w+)*|Tool argument (?:'\$[\w.]*'|Q) violates \w+"
                        r"(?:: unknown field\(s\) \w+(?:, \w+)*; accepted fields: \w+(?:, \w+)*)?")
_SHAPE = r"\{(?:[\w.$-]+: \w+(?:, )?)*\}"  # what _shape() writes
_PLAIN_FAILURE = {"failed", "error", "refused", "q"}
_CODE = re.compile(r"(?=.{1,32}$)[a-z]+(?:_[a-z]+){0,3}")  # as long as Neyvia's own codes get; a sentence is longer
_REFUSED_BATCH = re.compile(r"R batch refused\r?\nX [^\n]*? -> ([^\n]+)")


def _reaches_outside(tool: str, arguments: Any, text: str) -> bool:
    """Whether what this call answers can hold the words of a page or another service: it is such a tool, or it runs one
    (a batch can also reach it through a saved procedure; the batch's own R line then names it)."""
    return tool.startswith(_OUTSIDE) or bool(_REACHES.search(str(arguments))) or _batch_reaches(tool, arguments, text)


def _batch_reaches(tool: str, arguments: Any, text: str = "") -> bool:
    """Whether a batch (neyvia.cl) calls, or its R lines name, a tool that can hand on words that are not Neyvia's."""
    if tool != "neyvia.cl":
        return False
    names = _CALLED.findall(str(arguments)) + _RAN.findall(text)
    return any(not _speaks("neyvia." + name.removeprefix("neyvia.")) for name in names)


def _kept_words(tool: str, arguments: Any, text: str) -> str:
    """What of a failure may stand in a rule: Neyvia's own words, or only that it failed when another may have written them."""
    if _reaches_outside(tool, arguments, text):
        return _own_words(text, tool)
    return text if _speaks(tool) else _own_words(text, tool) or _UNSAID


def _relayed(rule: dict[str, Any]) -> bool:
    """A rule learned from what a page said through a tool that runs others, by the calls kept as its examples."""
    tool, _, error = str(rule.get("signature", "")).partition("|")
    quotes = [str(row.get("quote") or "") for row in rule.get("sources") or []]
    return not _own_words(error) and any(_REACHES.search(quote) or _batch_reaches(tool, quote) for quote in quotes)


def _example(tool: str, arguments: Any) -> str:
    """The call kept with a mistake as its example; never what was typed on a page or in an app."""
    hidden = tool.startswith(_TYPES) or _TYPES_THROUGH.search(str(arguments)) or _batch_reaches(tool, arguments)
    return _shape(arguments) if hidden else str(arguments)[:160]


def _own_words(error: str, tool: str = "") -> str:
    """The part of a failure Neyvia itself wrote: its code for it, what its own check of the arguments said, or why it
    ran none of a batch. A page chooses the rest, and it would stand among the instructions of every later chat."""
    text = str(error)
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if tool == "neyvia.cl":  # what ran is told first and a page's words stay on one line after it
        ran = re.search(r"^R ", text, re.M)
        refused = _REFUSED_BATCH.match(text, ran.start()) if ran else None
        if refused:
            return refused.group(1).strip()
    if _CODE.fullmatch(first):
        return "" if first in _PLAIN_FAILURE else first
    checked = _OWN_WORDS.match(first)
    return checked.group(0) if checked else ""


def _shape(arguments: Any) -> str:
    """The shape of a call's arguments: field names and value types, never the values."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return "text"
    if isinstance(arguments, dict):
        return "{" + ", ".join(f"{key}: {type(value).__name__}" for key, value in sorted(arguments.items())[:6]) + "}"
    return type(arguments).__name__


def cl_lines_text(lines: Any, state_root: str | Path | None = None) -> tuple[Any, str | None]:
    """Like shell habits, a standing "lines is one text" rule is applied before the run, not only said: neyvia.cl lines
    that arrive as a JSON list of strings are joined into one text. Returns (lines, the rule's id or None)."""
    if not isinstance(lines, str) or not lines.lstrip().startswith("[") or not enabled():
        return lines, None
    try:
        parts = json.loads(lines)
    except ValueError:
        return lines, None
    if not isinstance(parts, list) or not parts or not all(isinstance(part, str) for part in parts):
        return lines, None
    rule = next((row for row in active(state_root) if str(row.get("cl", "")).startswith("X neyvia.cl: lines is one text")), None)
    return ("\n".join(parts), rule["id"]) if rule else (lines, None)


_MANUAL_CALL = re.compile(r"^(\s*)A\s+((?:do |run )?[A-Za-z_][\w.-]*\(.*=.*\))\s*$")


def cl_manual_calls(lines: Any, state_root: str | Path | None = None) -> tuple[Any, str | None]:
    """While the standing rule about manual A lines is in force, a line `A files.mkdir(path="...")` (the manual's
    declaration with real arguments filled in) runs as the call it names; a bare declaration (no arguments given) is
    left alone. Returns (lines, the rule's id or None)."""
    if not isinstance(lines, str) or "A " not in lines or not enabled():
        return lines, None
    rule = next((row for row in active(state_root) if wording(row).startswith("X neyvia.cl: write the call itself")), None)
    if rule is None:
        return lines, None
    out = [_MANUAL_CALL.sub(r"\1\2", line) for line in lines.split("\n")]
    return ("\n".join(out), rule["id"]) if out != lines.split("\n") else (lines, None)


# Tool mistakes whose cure the host error already states, or that need saying in plain words. Keyed by (tool, error).
TOOL_LINES = [
    ("neyvia.tools.describe", "Unknown progressive tool", "X neyvia.tools.describe: one tool per call, name=\"tool.name\"; a names list fails with Unknown progressive tool"),
    ("neyvia.tools.describe", "Say which one tool", "X neyvia.tools.describe: one tool per call, name=\"tool.name\", not a list of names"),
    ("neyvia.cl", "should be non-empty", "X neyvia.cl main-chat-work.plan: workers must list at least one worker"),
    ("neyvia.cl.describe", "violates maximum", "X neyvia.cl.describe: level is 0, 1 or 2"),
    ("neyvia.cl.describe", "Primer is the standalone L0 context", "X neyvia.cl.describe: primer=true takes no level"),
    ("neyvia.cl", "violates type", "X neyvia.cl: lines is one text with one call per line, not a list"),
    ("neyvia.cl", "A manual A line", "X neyvia.cl: write the call itself, e.g. files.mkdir(path=\"...\"); a manual A name(...) line declares an action and never runs"),
    ("neyvia.cl", "'lines'", "X neyvia.cl: the batch goes in the lines argument as one text, e.g. {\"lines\": \"help(\\\"files\\\")\"}"),
    # the same mistake as Codex and Neyvia chats hear it from the MCP gateway
    ("neyvia.cl", "argument(s): lines", "X neyvia.cl: the batch goes in the lines argument as one text, e.g. {\"lines\": \"help(\\\"files\\\")\"}"),
    # and as every route words it since 2e0683772 ("refuse a neyvia.cl call without a usable program")
    ("neyvia.cl", "was called without lines", "X neyvia.cl: the batch goes in the lines argument as one text, e.g. {\"lines\": \"help(\\\"files\\\")\"}"),
]


_ENVIRONMENT = re.compile(r"timed? ?out|transport|connection|broker|busy|in use|changed on disk|disappeared|"
                          r"not running|unavailable|rate limit|tool reported failure|paused|"
                          # a refusal by policy is not the model's mistake: grants, approvals, read-only runs, a question
                          # waiting for the person, another chat's work
                          # ("read-only" alone also names observers: "a G line reading a read-only observer")
                          r"denied|approval|not granted|permission|read-only (run|chat|mode|session|access)|(is|runs) read-only|"
                          r"full access|outside (this|the) run|"
                          r"input is pending|input required|waiting for|cannot show this question|scope_mismatch|scope_denied|"
                          r"the person's (step|ok|answer)|needs their ok|the person (has|said|stopped|took)|"
                          r"only the pc owner|owner_(step|required)|site_(refused|needs_owner)",
                          re.I)


def tool_line(tool: str, error: str, worked: str | None) -> str:
    for name, needle, line in TOOL_LINES:
        if name == tool and needle.lower() in error.lower():
            return line
    cure = f"; what worked next: {worked}" if worked else ""
    if error == _UNSAID:
        return f"X {tool}: failed with other fields{cure}"
    return f"X {tool}: fails with \"{error[:90]}\"{cure}"


_SEEN: dict[str, list[dict[str, Any]]] = {}
_SEEN_LOCK = threading.Lock()


def _folder(project: Any) -> str | None:
    """A project given as a folder, or as a call that finds it (asked only when evidence is added)."""
    try:
        value = project() if callable(project) else project
        if not value or not Path(value).is_absolute() or not Path(value).is_dir():
            return None
        return _scope_key(Path(value).resolve())
    except Exception:  # noqa: BLE001 - unknown project evidence is not promoted to PC scope
        return None


def observe(chat: str, tool: str, arguments: Any, ok: bool, text: str, *,
            state_root: str | Path | None = None, project: Any = None, used: str = "") -> dict[str, Any] | None:
    """Learning from normal use: called with every finished Neyvia tool call of a chat. A mistake whose cure is known
    (TOOL_LINES) counts at once; another failure counts once the same chat gets that tool to work with a differently
    shaped call. Time-outs, lost connections, busy services and policy refusals never count. Returns the rule that
    got evidence.

    `project` is the chat's folder (or a call that finds it). A known cure is a fact about the Neyvia tool, the same in
    every project, so it stays a PC rule; each sighting keeps its project. A cure learned from what worked next may
    depend on the project, so that rule is the project's own and never takes sightings from another project.
    `used` is the exact tool a door (neyvia.apps ...) chose."""
    # The wrappers (tools.invoke, native.call) are learned as the tool they ran; tools.describe/search are tools too
    # (a real Codex chat called describe with {"tool": ...}: "Unknown progressive tool", a known cure).
    if not enabled() or not chat or not tool.startswith("neyvia.") or tool in ("neyvia.tools.invoke", "neyvia.native.call"):
        return None
    folder = _folder(project)
    if project is not None and folder is None:
        return None
    from .native_tools import _receipt_arguments
    arguments = _receipt_arguments({}, arguments)
    text = str(text or "")[:6000]
    if _receipt_arguments({}, text) != text:
        return None  # secret-bearing failure text must never become a standing instruction
    if not ok and _ENVIRONMENT.search(text):
        return None
    lowered = text.lower()
    known = next(((needle, line) for name, needle, line in TOOL_LINES if name == tool and needle.lower() in lowered), None)
    mistake = not ok or (known is not None and known[0] == "A manual A line")  # statements ran, a manual A line did not
    shape, now = _shape(arguments), time.time()
    # What was typed on a page or in an app is never kept, not even as the example of a mistake.
    source = {"chat": chat, "at": now, "quote": _example(tool, arguments)}
    if mistake and known:
        same = next((rule for rule in load(state_root)["rules"] if rule.get("kind") == "tool" and rule.get("scope", "pc") == "pc"
                     and wording(rule) == known[1]), None)
        return add_evidence("tool", same["signature"] if same else f"{tool}|{known[0]}", cl=known[1],
                            source={**source, "project": folder}, state_root=state_root)
    with _SEEN_LOCK:
        # pending failures belong to one chat of one service; a chat id seen by another service is another chat
        seen = _SEEN.setdefault(str(store_path(state_root)) + "\n" + chat + "\n" + (folder or 'pc'), [])
        if mistake:
            error = _normalise_error(_kept_words(used or tool, arguments, text))
            if error and not _ENVIRONMENT.search(error):
                seen.append({"tool": tool, "shape": shape, "error": error, "quote": source["quote"], "at": now})
                del seen[:-8]
            while len(_SEEN) > 200:
                _SEEN.pop(next(iter(_SEEN)))
            return None
        failed = next((row for row in reversed(seen) if row["tool"] == tool and row["shape"] != shape), None)
        if failed:
            seen.remove(failed)
    if not failed:
        return None
    known_cure = any(name == tool and needle.lower() in failed["error"].lower() for name, needle, _ in TOOL_LINES)
    # Two chats agree on a lesson without words when the same call worked next in both.
    signature = f"{tool}|{failed['error']}" + (f" {shape}" if failed["error"] == _UNSAID else "")
    return add_evidence("tool", signature, cl=tool_line(tool, failed["error"], shape), state_root=state_root,
                        scope=folder if folder and not known_cure else "pc",
                        source={"chat": chat, "at": failed["at"], "quote": failed["quote"], "project": folder})


def bound_chat(state_root: Any, project: Any, scope: str) -> dict[str, Any] | None:
    """Where a Codex chat's tool calls are learned: the service state, the chat and its project, all from the launcher
    (never from a model's arguments). `scope` is the session the gateway was started for: a connected chat's id, or
    `codex-run:<run>` for a new chat, which resolves through the service's saved run to the chat it became, so every
    run of one chat is one chat, in the folder of its newest one. Anything unknown (no service state, no saved run, a run of another folder or app)
    answers None and nothing is learned."""
    if not state_root or not project or not scope:
        return None
    state, folder = Path(str(state_root)), Path(str(project))
    if not state.is_absolute() or not folder.is_absolute():
        return None
    import sqlite3
    from contextlib import closing
    from .connected_sessions.registry import chat_of_turn, parse_session_id
    try:
        path = state.resolve() / ".agent_control" / "connected_chats.sqlite3"
        if not path.is_file():
            return None
        with closing(sqlite3.connect(database_address(path), uri=True)) as db:
            chat = chat_of_turn(db, scope) if scope.startswith("codex-run:") else scope
            saved = db.execute("SELECT data FROM connected_session_runs WHERE session_key=? ORDER BY rowid DESC LIMIT 1",
                               (chat,)).fetchone()
        run = json.loads(saved[0]) if saved else None
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return None
    if not isinstance(run, dict) or not run.get("sessionId") or not run.get("workspaceRoot"):
        return None
    chat = str(run["sessionId"])
    parsed = parse_session_id(chat)
    if parsed is None or parsed[0] != "codex" or (not scope.startswith("codex-run:") and chat != scope):
        return None
    if _scope_key(Path(str(run["workspaceRoot"])).resolve()) != _scope_key(folder.resolve()):
        return None
    return {"chat": chat, "state": str(state.resolve()), "project": str(folder.resolve())}


def bound_native(state_root: Any, project: Any, conversation: str, *, verified: bool = False) -> dict[str, Any] | None:
    """Where a Neyvia (Native) chat's tool calls are learned: its conversation in the service that launched it. The
    launcher passes the service root and conversation only after finding the conversation there; unless the caller
    already checked it (`verified`), it is looked up again. Unknown means None."""
    if not state_root or not project or not conversation or not Path(str(state_root)).is_absolute() \
            or not Path(str(project)).is_absolute() or not Path(str(project)).is_dir():
        return None
    state = Path(str(state_root)).resolve()
    path = state / '.agent_control' / 'crashproof.sqlite3'
    if not path.is_file():
        return None
    if not verified:
        try:
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(database_address(path), uri=True)) as db:
                if not db.execute('SELECT conversation_id FROM conversations WHERE conversation_id=?', (conversation,)).fetchone():
                    return None
        except Exception:  # noqa: BLE001 - not a conversation of that service: nothing is learned
            return None
    return {"chat": "neyvia:" + str(conversation), "state": str(state), "project": str(Path(str(project)).resolve())}


def observe_bound(binding: dict[str, Any] | None, tool: str, arguments: Any, ok: bool, text: str) -> dict[str, Any] | None:
    """observe() for a launch-bound chat; never raises, so learning can never change a call's answer."""
    if not binding:
        return None
    try:
        return observe(binding["chat"], tool, arguments, ok, text, state_root=binding["state"], project=binding["project"])
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("Learning from a tool call skipped for %s", tool)
        return None


def call_text(value: Any) -> tuple[bool, str]:
    """(ok, text) of a finished gateway call's value, as observe() reads it."""
    if not isinstance(value, dict):
        return True, str(value or "")[:6000]
    parts = [str(value.get(key)) for key in ("error", "message", "status", "text") if value.get(key)]
    failure = value.get("failure") if isinstance(value.get("failure"), dict) else {}
    if failure.get("message"):
        parts.append(str(failure["message"]))
    text = "\n".join(parts)[:6000]
    used = str(value.get("used") or "")
    if value.get("ok") is False and used and not _speaks(used) and not _ENVIRONMENT.search(text):
        text = _own_words(text)  # a door (neyvia.apps ...) answers with what the exact tool behind it said
    return value.get("ok") is not False, text


def learn_from_calls(calls: Iterable[dict[str, Any]], *, state_root: str | Path | None = None,
                     until: float | None = None) -> dict[str, Any]:
    """Walk recorded tool calls (scripts/tool_stats.load_calls shape: chat, tool, at, input, output, error, status,
    exitCode) and add every repeated mistake as evidence. Shell habits go through the repair fixes; other tools are
    grouped by tool and error, with the shape of the next call of the same tool that worked. `until` stops at a time
    (used to show that rules learned from earlier chats prevent the mistake in later ones)."""
    from . import tool_repair
    import tempfile
    scratch = Path(tempfile.mkdtemp(prefix="learned-rules-"))
    added = {"habits": 0, "tools": 0}
    ordered = sorted(calls, key=lambda call: (call.get("chat", ""), call.get("at") or 0))
    for index, call in enumerate(ordered):
        if until is not None and (call.get("at") or 0) >= until:
            continue
        failed = call.get("status") == "failed" or (call.get("tool") in _SHELL_TOOLS and isinstance(call.get("exitCode"), int)
                                                   and call.get("exitCode") != 0)
        if not failed:
            continue
        tool = str(call.get("tool") or "")
        text = (str(call.get("error") or "") + "\n" + str(call.get("output") or ""))[:6000]
        if tool in _SHELL_TOOLS:
            _, inner = tool_repair.unwrap(str(call.get("command") or ""))
            for cause, fix in tool_repair.REPAIRS:
                if cause == "path-not-found":
                    continue
                try:
                    fixed = fix(inner, text, scratch, scratch)
                except (OSError, ValueError):
                    fixed = None
                if fixed and fixed[0] != inner:
                    if learn_repair({"cause": cause, "was": inner, "at": call.get("at")}, chat=call.get("chat", ""),
                                    state_root=state_root):
                        added["habits"] += 1
                    break
            continue
        if not tool.startswith("neyvia."):
            continue
        error = _normalise_error(text)
        if error and not any(name == tool and needle.lower() in error.lower() for name, needle, _ in TOOL_LINES):
            if _ENVIRONMENT.search(error):
                continue
            said = _result_text(text) if text.lstrip().startswith("{") else text
            error = error if (kept := _kept_words(tool, call.get("input"), said)) == said else _normalise_error(kept)
        if not error:
            continue
        worked = None
        for later in ordered[index + 1:index + 8]:
            if later.get("chat") != call.get("chat"):
                break
            if later.get("tool") == tool and later.get("status") != "failed":
                worked = _shape(later.get("input"))
                break
        known = any(name == tool and needle.lower() in error.lower() for name, needle, _ in TOOL_LINES)
        # A mistake is something the model can stop doing: the cure is known, or the model itself got the same tool to
        # work next with a differently shaped call. Time-outs, lost connections and busy services are not mistakes.
        if not known and (_ENVIRONMENT.search(error) or worked is None or worked == _shape(call.get("input"))):
            continue
        add_evidence("tool", f"{tool}|{error}" + (f" {worked}" if error == _UNSAID else ""), cl=tool_line(tool, error, worked), state_root=state_root,
                     source={"chat": call.get("chat"), "at": call.get("at"), "quote": _example(tool, call.get("input"))})
        added["tools"] += 1
    return added


# --------------------------------------------------------------------------------------------------------------
# Command line: list, remove, show the note
# --------------------------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="python -m grant_agent.learned_rules", description=__doc__.split("\n\n")[0])
    parser.add_argument("action", choices=["list", "remove", "note"])
    parser.add_argument("id", nargs="?")
    parser.add_argument("--state-root")
    parser.add_argument("--all", action="store_true", help="list candidates and removed rules too")
    args = parser.parse_args(argv)
    if args.action == "remove":
        if not args.id:
            parser.error("remove needs a rule id")
        rule = remove(args.id, args.state_root, why="removed from the command line")
        print(f"removed {rule['id']}: {wording(rule)}" if rule else f"no rule {args.id}")
        return 0 if rule else 1
    if args.action == "note":
        print(note(args.state_root) or "(no rules in force)")
        return 0
    for rule in load(args.state_root)["rules"]:
        if args.all or rule.get("status") == "active":
            print(f"{rule['id']}  {rule.get('status'):9}  {wording(rule)}  [{provenance(rule)}]")
            for source in rule.get("sources", [])[:3]:
                print(f"      from {source.get('chat')}: {source.get('quote')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

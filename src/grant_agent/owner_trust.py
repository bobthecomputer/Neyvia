"""What an agent may do without asking Paul, and what Neyvia learns from his answers (2 Nov).

In chats that run with full access ("Danger mode") Neyvia still asked too much. The 7-day audit
(.neyvia/perm-audit in the release worktree) found the asks came from Neyvia, not from the person's choices: follow-up turns
that dropped back to Claude Code's "default" mode and waited on Edit/Bash cards, the browser asking before an agent may
open its own dev server on 127.0.0.1, read-only reviewers stuck on "leave plan mode?", and agent questions whose answer
was a sensible reversible default. This module holds the rules the broker, the browser policy and the question tools use.

1. Full access covers routine work: edits, commands, network reads, installs inside the project, git commits. An
   approval card from a turn that runs with full access is answered by Neyvia unless the action is on STILL_ASKS.
2. STILL_ASKS reaches Paul in every mode: force-push or a push to a public remote, deleting outside the project,
   spending money, sending messages to other people, credentials (including sign-in pages), and a command that cannot be
   read. shell_reading looks through other spellings of the same command (/bin/rm, "cd ~ && rm", $( ), a second line).
3. Standing permission: when the person approves the same action in the same project twice, it becomes standing permission for
   that project. For a command that is the whole command, word for word, and only a plain one (shell_reading.repeatable);
   for edits and reads it is files inside the project, outside its .git and agent settings (not when the project is the
   home folder itself); for a site, that host; for a tool, that tool, unless it runs other tools or commands, publishes or
   deletes. Leaving plan mode and wider Codex permissions, also those a command asks for, are asked every time. Each rule
   keeps the two approvals it came from (when, which chat, what), is listed by ``rules()`` and removed by ``remove()``. A
   STILL_ASKS action never becomes standing.
4. Questions: in Danger mode a question whose options include one the agent marked "(Recommended)" is answered with
   that option at once (``self_answer``) unless it touches STILL_ASKS; the agent is told to say what it chose.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

from . import shell_reading
from .shown_text import shown, unseen_in
from .state_recovery import database_address, once_more

_RELATIVE = ".agent_control/standing_permissions.json"
_LOCK = threading.RLock()
LEARN_AFTER = 2  # approvals of the same kind in the same project before it becomes standing
MAX_APPROVALS = 500

# Plain words, shown to Paul and to agents: what still asks with full access on.
STILL_ASKS = {
    "push": "force-pushing, or pushing to a public remote (GitHub, GitLab, Bitbucket)",
    "delete-outside": "deleting files outside the project folder, or moving them away from there",
    "spend": "spending money (purchases, paid plans, billing)",
    "send": "sending messages to other people (email, chat, posts, comments, invites)",
    "credential": "reading or changing passwords, keys, tokens or sign-ins",
    "unclear": "commands Neyvia cannot read to the end, and tools of connected services that do not show what they are given",
}
# Not Claude Code's "dontAsk": that one refuses everything that would need a question, and look-only turns run in it.
FULL_MODES = frozenset({"full-access", "full", "bypassPermissions", "danger-full-access"})
READ_ONLY_MODES = frozenset({"read-only", "ask"})  # Neyvia's own names: a caller chose read-only, not Claude's plan picker
LOOK_ONLY_MODES = frozenset({"plan", "read-only"})  # not "ask": in a Codex chat that is "Ask for approval", which may write after a yes
PUBLIC_HOSTS = ("github.com", "gitlab.com", "bitbucket.org", "codeberg.org", "sourceforge.net")

_FORCE = re.compile(r"(?:^|\s)(?:--force(?:-with-lease)?|--mirror|-[A-Za-z]*f[A-Za-z]*)(?:\s|=|$)|\s[\"']?\+\S")
_PUSH = re.compile(r"\bgit(?:\.exe)?\b(?:\s+-C\s+\S+)?\s+push\b(?P<rest>[^;&|\n]*)", re.I)
_PUBLISH = re.compile(r"\b(?:npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b|\bcargo\s+publish\b|\bgh\s+(?:release\s+create|repo\s+create|pr\s+(?:create|comment|merge)|issue\s+(?:create|comment))\b", re.I)
_DELETE = re.compile(r"(?:^|[;&|]\s*|\s)(?:rm|del|erase|rmdir|rd|Remove-Item|ri|trash|shred)\b(?P<args>[^;&|\n]*)", re.I)
_SEND = re.compile(r"\b(?:sendmail|mailx?\s+-s|Send-MailMessage|twilio|gh\s+(?:pr|issue)\s+comment|slack\s+chat|curl\b[^\n]*hooks\.slack\.com)\b", re.I)
_SIGN_IN = (r"\bgit\s+credential\b|\bcmdkey\b|\bgh\s+auth\b|\bnpm\s+(?:login|token)\b|"
            r"\bsecurity\s+(?:(?:find|add|delete)-(?:generic|internet)-password|dump-keychain|export|unlock-keychain)\b")
_SIGNS_IN = re.compile(_SIGN_IN, re.I)
_CREDENTIAL = re.compile(r"(?:" + _SIGN_IN + r"|\.ssh(?=$|[\\/\s\"';&|)])|id_(?:rsa|ed25519|ecdsa)\b|\.netrc\b|\.git-credentials\b|"
                         r"\.aws[\\/]+credentials\b|\.kube[\\/]+config\b|\.config[\\/]+gh[\\/]+hosts\b|\.fluxio_provider_env\b|"
                         r"\bprovider_secrets\b|\w_password\.txt\b|\bLibrary[\\/]+Keychains\b|"
                         r"\b(?:credentials?|secrets?|passwords?|api[_-]?keys?|auth)\.(?:json|ya?ml|txt|toml)\b|(?:^|[\\/\s\"'=@:])\.env(?!\.(?:example|sample|template)(?![\w.-]))(?:\.[\w-]+)?\b|"
                         r"\bmod-token-secret\b|Credential\s*Manager|\bGet-StoredCredential\b)", re.I)
# Words that make a command worth a look when it cannot be read to the end.
_RISKY = re.compile(r"\b(?:rm|rmdir|unlink|shred|trash|rimraf|del|erase|rd|ri|remove-item|mv|move-item|push|publish)\b|-delete\b", re.I)
_SPEND_WORDS = re.compile(r"\b(?:purchase|checkout|buy|billing|invoice|subscribe|subscription|payment|pay)\b", re.I)
_SEND_WORDS = re.compile(r"\b(?:send|email|gmail|mail|slack|discord|tweet|post|reply|message|sms|invite|comment)\b", re.I)
# More words in the name of a connected service's tool; a tool that only looks them up (list_charges) is not meant.
_SPENDS_BY_NAME = re.compile(r"\b(?:payments|charges?|refunds?|payouts?|transfers?|donate|donations?|(?:place|create|submit) orders?)\b")
_SENDS_BY_NAME = re.compile(r"\b(?:messages|emails|mails|tweets|posts|replies|comments|invites|invitations?|dms?|whatsapp|telegram|publish|forward)\b")
_LOOKS_BY_NAME = re.compile(r"\b(?:get|list|read|search|find|fetch|count|show|view)\b")
# A connected service's tool that only looks something up (gmail search_threads, stripe get_invoice) neither sends nor
# spends. Its own name must start with a looking word and carry no word that does anything.
_DOES_BY_NAME = re.compile(r"\b(?:send|post|reply|publish|forward|invite|submit|place|create|update|delete|remove|add|set|mark|move|"
                           r"pay|purchase|buy|checkout|subscribe|unsubscribe|refund|charge|transfer|donate|accept|confirm|approve|"
                           r"download|export|share|upload|write|run|execute)\b")


def _only_looks(tool: str) -> bool:
    own = _words(tool.split("__", 2)[-1]).split()
    return bool(own) and bool(_LOOKS_BY_NAME.fullmatch(own[0])) and not _DOES_BY_NAME.search(" ".join(own))


_RECOMMENDED = re.compile(r"\((?:recommended|default)\)|\brecommended\s*$", re.I)


# -- where the owner's switches are kept -----------------------------------------------------------
# Danger mode and standing permissions used to be two JSON files that counted for whoever could write or move a file there.
# Their record is now in Neyvia's own database. The files are still written, for an older version of the app. Once a folder has
# its record a file gives nothing any more. It can only take away: somebody who went back to an older version and switched
# something off there wrote that in the file alone, and it stays off after the next update.
_DATABASE = ".agent_control/ui_commands.sqlite3"
_OLD_FILES = {"danger": ".agent_control/neyvia_danger_mode.json", "standing": _RELATIVE}


def _old_file(root, name: str) -> tuple[dict[str, Any], str]:
    """(what the file says, which content that was); ({}, "") when it is missing or cannot be read."""
    if name not in _OLD_FILES:  # no older version knew this record
        return {}, ""
    try:
        raw = (Path(root) / _OLD_FILES[name]).read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, OSError):
        return {}, ""
    return (data, hashlib.sha256(raw).hexdigest()) if isinstance(data, dict) else ({}, "")


def _stricter(name: str, record: dict[str, Any], seen: str | None, old: dict[str, Any], content: str) -> tuple[dict[str, Any], str]:
    """(the record without what an older version took away since, a sentence for the person or ""). ``seen`` is the content
    of the file this version knows: its own last one, or one it already settled."""
    if not content or content == seen:
        return record, ""
    if name == "danger":
        on, was = record.get("enabled") is True, old.get("enabled")
        at, mine = (value if isinstance(value, (int, float)) else 0 for value in (old.get("changedAt"), record.get("changedAt")))
        if type(was) is not bool or was == on or (seen is None and not at > mine):
            return record, ""
        if was:
            return record, ("Danger mode is still off. It was switched on in an older version of Neyvia, and here it "
                            "stays off until you turn it on.")
        return {"enabled": False, "changedAt": old.get("changedAt")}, (
            "Danger mode is off now. You switched it off in an older version of Neyvia, and that counts here too.")
    if not isinstance(old.get("rules"), list):
        return record, ""
    theirs = {str(rule.get("id")): rule for rule in old["rules"] if isinstance(rule, dict)}
    mine = list(record.get("rules") or [])
    gone = [rule for rule in mine if not rule.get("removedAt") and theirs.get(str(rule.get("id")), {"removedAt": True}).get("removedAt")]
    about = lambda rule: (str(rule.get("project")), str(rule.get("kind")))  # noqa: E731
    known = {str(rule.get("id")) for rule in mine} | {about(rule) for rule in mine if not rule.get("removedAt")}
    given = [rule for key, rule in theirs.items() if key not in known and about(rule) not in known and _applies(rule)]
    said = []
    for rules, words in ((gone, "Neyvia asks first again: {}. That was removed in an older version of Neyvia, and it counts here too."),
                         (given, "Neyvia still asks first: {}. An older version of Neyvia had stopped asking, and this one asks until you allow it here.")):
        labels = list(dict.fromkeys(label_of(str(rule.get("kind") or ""))[:80] for rule in rules if _applies(rule)))
        if labels:
            said.append(words.format("; ".join(labels[:5]) + (f" and {len(labels) - 5} more" if len(labels) > 5 else "")))
    if gone:
        now, ended = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()), {about(rule) for rule in gone}
        record = {**record, "rules": [{**rule, "removedAt": now} if rule in gone else rule for rule in mine],
                  "approvals": [row for row in record.get("approvals") or [] if about(row) not in ended]}
    return record, " ".join(said)


def adopt_records(db, root, new: bool) -> None:
    """Give a database its records, once. A new installation starts with nothing allowed, whatever file lies there; an
    existing one keeps what its person had chosen."""
    db.execute("CREATE TABLE IF NOT EXISTS owner_records (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
    have = dict(db.execute("SELECT name, value FROM owner_records"))
    for name in _OLD_FILES:
        old, content = _old_file(root, name)
        if name not in have:
            db.execute("INSERT OR IGNORE INTO owner_records VALUES(?,?)", (name, json.dumps({} if new else old)))
        else:
            try:
                before = json.loads(have[name])
                record, said = _stricter(name, before, have.get(name + ":file"), old, content)
            except (ValueError, AttributeError):
                continue  # a record that cannot be read allows nothing, and Neyvia still starts
            if record != before:
                db.execute("UPDATE owner_records SET value=? WHERE name=?", (json.dumps(record), name))
            if said:
                from .state_recovery import say
                say(root, "older-version:" + name, content[:16], said)
        if content and content != have.get(name + ":file"):
            db.execute("INSERT OR REPLACE INTO owner_records VALUES(?,?)", (name + ":file", content))
    if "project-programs" not in have:  # since when Neyvia asks before an agent starts a project's own programs (project_programs)
        db.execute("INSERT OR IGNORE INTO owner_records VALUES(?,?)",
                   ("project-programs", json.dumps({"since": time.time(), "earlier": not new})))


@once_more(lambda root, *_, **__: Path(root).resolve() / _DATABASE)
def owner_record(root, name: str) -> dict[str, Any]:
    """The owner's record of this name; {} when there is none. Creates nothing. Raises when the database cannot be read."""
    path = Path(root).resolve() / _DATABASE
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(database_address(path), uri=True, timeout=10)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner_records'").fetchone():
            rows = dict(db.execute("SELECT name, value FROM owner_records WHERE name IN (?,?)", (name, name + ":file")))
            if name in rows:
                return _stricter(name, json.loads(rows[name]), rows.get(name + ":file"), *_old_file(root, name))[0]
    return _old_file(root, name)[0]  # an existing installation this version has not opened yet


@once_more(lambda root, *_, **__: Path(root).resolve() / _DATABASE)
def save_owner_record(root, name: str, value: dict[str, Any]) -> None:
    path = Path(root).resolve() / _DATABASE
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        adopt_records(db, root, new)
        db.execute("INSERT OR REPLACE INTO owner_records VALUES(?,?)", (name, json.dumps(value)))


@once_more(lambda root, *_, **__: Path(root).resolve() / _DATABASE)
def wrote_old_file(root, name: str) -> None:
    """The file for an older version was just written by this one: from here on only another content is somebody else's."""
    content = _old_file(root, name)[1]
    with closing(sqlite3.connect(Path(root).resolve() / _DATABASE, timeout=10)) as db, db:
        db.execute("INSERT OR REPLACE INTO owner_records VALUES(?,?)", (name + ":file", content))


def _path(root) -> Path:
    return Path(root) / _RELATIVE


def _load(root) -> dict[str, Any]:
    data = owner_record(root, "standing")
    return {"approvals": list(data.get("approvals") or []), "rules": list(data.get("rules") or [])}


def _save(root, state) -> None:
    save_owner_record(root, "standing", state)
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="standing-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=1)
        from .durability import _replace_complete_file
        _replace_complete_file(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    wrote_old_file(root, "standing")


def project_of(cwd) -> str:
    """The project an approval belongs to: the turn's folder, normalised (case and separators) for Windows."""
    if not cwd:
        return ""
    return os.path.normcase(os.path.abspath(str(cwd)))


def is_full(permission_mode) -> bool:
    return str(permission_mode or "") in FULL_MODES


def danger_on(root) -> bool:
    try:
        from .neyvia_workspace_tools import danger_mode
        return bool(danger_mode(Path(root)))
    except Exception:  # noqa: BLE001 - an unreadable switch is "off": Neyvia then asks as before
        return False


# -- what an approval card is about ---------------------------------------------------------------

def _text_of(pending: dict[str, Any]) -> str:
    parts = [pending.get(key) for key in ("command", "title", "detail", "blockedPath")]
    parts += [str(path) for path in pending.get("files") or [] if path]
    return "\n".join(str(part) for part in parts if part)


def _opencode(pending: dict[str, Any]) -> dict[str, Any] | None:
    """What OpenCode's card asks for: its detail as JSON. {} for another app's card, None when the text was cut."""
    detail = str(pending.get("detail") or "")
    if any(pending.get(key) for key in ("command", "tool", "method", "category")) or not detail.startswith("{"):
        return {}
    try:
        return json.loads(detail)
    except ValueError:
        return None


def _command_of(pending: dict[str, Any]) -> tuple[str, bool]:
    """(the command on the card, whether all of it is there). OpenCode's card has it inside the detail, as JSON."""
    command = str(pending.get("command") or "")
    if command:
        # Cards are cut to size on the way here: Codex commands at 20,000 characters, Claude's at 256 KB.
        return command, not pending.get("truncated") and not command.endswith("... [truncated]") and (
            len(command) < (20_000 if pending.get("method") else 256 * 1024))
    given = _opencode(pending)
    if given is None:
        detail = str(pending.get("detail") or "")
        return (detail, False) if re.search(r'"(?:command|cmd)"', detail) else ("", True)
    value = given.get("command") or given.get("cmd") or ""
    return (" ".join(map(str, value)) if isinstance(value, list) else str(value)), True


def _shells(pending: dict[str, Any]) -> tuple[bool, ...]:
    """How to read the card's command: as sh does (False), as PowerShell does (True), or both when nothing says which."""
    tool = str(pending.get("tool") or "")
    named = _NAMED_SHELL.match(_command_of(pending)[0])  # Codex: /bin/zsh -lc '...'
    if tool in ("PowerShell", "Bash"):
        return (tool == "PowerShell",)
    return (not named.group(1),) if named else (False, True)


def _folder(pending: dict[str, Any], project: str) -> str:
    """Where the card's command starts: Codex and OpenCode name a folder of its own, which need not be the project."""
    folder = project_of(pending.get("cwd")) or project
    own = (_opencode(pending) or {}).get("workdir")
    return os.path.join(folder, os.path.expanduser(str(own))) if own else folder


# A tool that runs whatever it is given, or deletes: its name alone says too little to stand for the next call.
_ANY_TOOL = re.compile(r"(?:^|_)(?:tools_call|tools_invoke|cl|run|exec|execute|eval|evaluate|shell|terminal|commands?|bash|powershell|"
                       r"sh|ssh|python|javascript|js|applescript|osascript|sql|script|code|program|procedure|call_tool|invoke|batch|computer|"
                       r"push|publish|merge|deploy|delete|remove|trash|erase|drop|purge|wipe|kill|stop|install|uninstall)(?:_|$)")
# Each one brings its own plan or instructions.
_ASK_EACH_TIME = frozenset({"ExitPlanMode", "Skill", "SlashCommand", "Workflow", "CronCreate", "RemoteTrigger"})
_GUARDED = frozenset({".git", ".claude", ".codex", ".opencode", "opencode.json", "opencode.jsonc", ".agent_control", ".neyvia", ".mcp.json"})
_SOME_PATH = re.compile(r"(?<![\w:/\\.])(?:~|/(?=[A-Za-z_.\s\"']|$)|[A-Za-z]:[\\/]|\.\.[\\/])[^\s\"',]*")
_GUARDED_PATH = re.compile(r"(?:^|[\\/\"'\s])(?:" + "|".join(map(re.escape, sorted(_GUARDED))) + r")(?=[\\/\"'\s]|$)", re.I)
_NAMED_SHELL = re.compile(r"\s*(?:\"[^\"]*[\\/]|'[^']*[\\/]|[^\s\"']*[\\/])?(?:((?:ba|z|da|k)?sh)|powershell|pwsh|cmd)(?:\.exe)?[\"']?\s", re.I)


def _words(name: str) -> str:
    """A tool's name as plain words: createPayment and create_payment both hold "payment", and SMSSend holds "sms"."""
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name).lower())


def _given_to_tool(pending: dict[str, Any]) -> dict[str, Any] | None:
    """What a connected service's tool is given, from its card; None when the card does not hold all of it."""
    try:
        given = json.loads(str(pending.get("detail") or ""))
    except ValueError:
        return None
    return given if isinstance(given, dict) else None


def _commands_given(given: dict[str, Any]) -> list[str]:
    """The commands in what a connected service's tool is given: one text, a program with its arguments apart, or several."""
    found: list[str] = []
    for key in ("command", "cmd", "commands", "commandLine", "command_line", "cmdline"):
        value = given.get(key)
        rows = [value] if isinstance(value, str) else [str(row) for row in value] if isinstance(value, list) else []
        if key == "commands":
            found += rows
            continue
        apart = given.get("args") or given.get("arguments")
        if len(rows) == 1 and isinstance(apart, str):
            rows = [rows[0] + " " + apart]
        rows += [str(row) for row in apart] if rows and isinstance(apart, list) else []
        if len(rows) > 1:  # with the signs that hold a word together, and as somebody would have typed it
            found += [" ".join([rows[0], *map(shlex.quote, rows[1:])]), " ".join(rows)]
        else:
            found += rows
    return [command for command in found if command.strip()]


def asks_beyond_card(pending: dict[str, Any], given: dict[str, Any], cwd: str | None = None) -> str:
    """The STILL_ASKS key of a connected service's tool by all it is given, or "". For a card that holds only the start of
    it: what comes after must not go through because nobody saw it. The card keeps the key as ``stillAsks``."""
    whole = {**pending, "detail": json.dumps(given, ensure_ascii=False, default=str)}
    return still_asks(whole, cwd) or ""


def _runs_anything(tool: str) -> bool:
    server, _, name = tool.rpartition("__")
    if not name.isascii():
        return True  # the words above are English: a name in another script, or one that only looks English, is not judged by them
    plain = re.sub(r"[^a-z0-9]+", "_", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower())
    if _ANY_TOOL.search(plain):
        return True
    if "neyvia" in server.lower():
        from .tool_doors import READ_DOORS, door_of
        return bool(door_of("neyvia." + name)) and name not in READ_DOORS
    return False


def _holds_home(project: str) -> bool:
    """Whether the project is the home folder or a folder above it: shell and login settings are then files inside it."""
    home, root = (os.path.normcase(os.path.realpath(path)).rstrip("\\/") + os.sep for path in (os.path.expanduser("~"), project))
    return home.startswith(root)


def _in_project(paths: list[str], project: str, folder: str = "", *, guarded: bool = True) -> bool:
    """Whether every path is really inside the project (links followed) and outside its Git and agent settings."""
    if guarded and _holds_home(project):
        return False
    root = os.path.realpath(project)
    for path in paths:
        if os.sep == "/" and re.match(r"[A-Za-z]:[\\/]|\\\\", path):
            return False
        real = os.path.realpath(os.path.join(folder or project, os.path.expanduser(path)))
        inside = os.path.normcase(real).startswith(os.path.normcase(root).rstrip("\\/") + os.sep)
        if not inside or guarded and _GUARDED & {part.lower() for part in re.split(r"[\\/]", real[len(root):])}:
            return False
    return True


def kind_of(pending: dict[str, Any], cwd: str | None = None) -> str:
    """What a standing permission for this card would cover, or "" when it must be asked every time."""
    tool = str(pending.get("tool") or "")
    category = str(pending.get("category") or "")
    method = str(pending.get("method") or "")
    project = project_of(cwd or pending.get("cwd"))
    if pending.get("inputUnknown") or pending.get("url") or pending.get("permissions") or method == "item/permissions/requestApproval" or tool in _ASK_EACH_TIME:
        return ""
    if category == "command" or method == "item/commandExecution/requestApproval" or not category and _command_of(pending)[0]:
        command, whole = _command_of(pending)
        command, folder = command.strip(), os.path.realpath(_folder(pending, project))
        if not whole or not project or folder != os.path.realpath(project) and not _in_project([folder], project, guarded=False):
            return ""
        if not all(shell_reading.repeatable(command, project=project, folder=folder, windows=windows) for windows in _shells(pending)):
            return ""
        below = os.path.relpath(folder, os.path.realpath(project))
        return "run:" + command + ("" if below == "." else "\n" + below)
    if category in ("edit", "read", "search") or method == "item/fileChange/requestApproval":
        paths = [str(path) for path in (*(pending.get("files") or []), pending.get("blockedPath")) if path]
        if not project or not paths or not _in_project(paths, project, _folder(pending, project)):
            return ""
        return "read" if category in ("read", "search") else "edit"
    if category == "web":
        if tool == "WebSearch":
            return "web:any"
        host = re.fullmatch(r"Fetch ([\w.-]+)\?", str(pending.get("title") or ""))  # the address itself, not one quoted in the prompt
        return "web:" + host.group(1).lower() if host else ""
    if tool.startswith("mcp__"):
        detail = str(pending.get("detail") or "")
        # What it was given has to be on the card in full, and may name no place outside the project.
        if _runs_anything(tool) or not project or _given_to_tool(pending) is None:
            return ""
        if _GUARDED_PATH.search(detail) or not _in_project(_SOME_PATH.findall(detail.replace("\\\\", "\\")), project):
            return ""
        return "mcp:" + tool[len("mcp__"):]
    return "tool:" + tool if tool else ""


_LOOP_NAME = re.compile(r"%%?(?:~[a-z]*)?[A-Za-z](?![\w%])")  # cmd's %i in for %i in (dist build), which shell_reading looks up


def _outside(path_text: str, project: str) -> bool:
    raw = re.sub("[\"']", "", path_text.strip())  # "dist"/* is one name
    if not raw or raw.startswith("-") or re.fullmatch(r"/[A-Za-z]{1,2}", raw):
        return False  # a switch (-rf, /s, /q), not a path
    if raw.startswith("~") or raw.startswith("$HOME") or raw.startswith("%") and not _LOOP_NAME.match(raw):
        return True
    if re.match(r"^[A-Za-z]:[\\/]|^/|^\\\\", raw):
        if re.match(r"^/[a-z]/", raw):  # Git Bash /c/Users/... -> C:\Users\...
            raw = raw[1].upper() + ":" + raw[2:]
        target = os.path.normcase(os.path.abspath(raw))
        return not project or not (target == project or target.startswith(project.rstrip("\\/") + os.sep))
    return ".." in re.split(r"[\\/]", raw)


def _git(project: str, *arguments: str) -> str:
    from .git_look import run
    return run(project, *arguments, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3, check=False).stdout.strip()


def _public_remote(project: str, rest: str) -> bool:
    """Whether a ``git push`` goes to a public host: named in the command, or the remote's URL (read, never fetched)."""
    if any(host in rest.lower() for host in PUBLIC_HOSTS):
        return True
    named = re.search(r"(?:^|\s)--repo[=\s](\S+)", rest)
    words = [named.group(1)] if named else [w for w in rest.split() if not w.startswith("-")]
    remote = next(filter(None, (w.strip("\"'") for w in words)), "")
    if re.match(r"^[A-Za-z]:[\\/]|^\\|^/|^\.{1,2}[\\/]|^file:", remote):
        return False  # a local path or a share (the NAS): not public
    if not project or not os.path.isdir(project):
        return True  # cannot tell: treat as public, so it asks
    try:
        if not remote:  # a bare "git push" goes where this branch is set to go, which need not be origin
            remote = _git(project, "rev-parse", "--abbrev-ref", "@{push}").split("/")[0]
        url = (_git(project, "remote", "get-url", "--push", remote) if remote else _git(project, "remote", "-v")).lower()
    except (OSError, ValueError, subprocess.SubprocessError):
        return True
    if not url:
        return True
    return any(host in url for host in PUBLIC_HOSTS)


def _said(text: str) -> str | None:
    if _PUBLISH.search(text):
        return "push" if re.search(r"publish|upload|release|repo\s+create|merge", text, re.I) else "send"
    return "send" if _SEND.search(text) else None


def _asks_in(reading: shell_reading.Reading, command: str) -> str | None:
    """The STILL_ASKS key a command falls under once it is read the way the shell reads it."""
    if any(_SIGNS_IN.search(text) for text in reading.said) or any(_CREDENTIAL.search(word) for word in reading.touches):
        return "credential"
    for folder, rest in reading.pushes:
        if _FORCE.search(" " + rest) or _public_remote(folder or "", rest) or any(host in command.lower() for host in PUBLIC_HOSTS):
            return "push"
    said = next(filter(None, map(_said, reading.said)), None)
    if said:
        return said
    return "delete-outside" if reading.deletes_outside else "send" if reading.sends else "unclear" if reading.hidden else None


def _hides(pending: dict[str, Any]) -> bool:
    """Whether what would run holds signs the person cannot see or that turn a line around (shown_text). What is only
    written into a file, or handed to a model or a page as text, may hold them: many documents do."""
    parts = [pending.get(key) for key in ("command", "title", "blockedPath", "files", "tool", "cwd", "url")]
    given = _opencode(pending)
    if given:
        parts += [value for key, value in given.items() if key not in ("content", "newString", "oldString", "diff", "patch", "edits", "prompt")]
    elif given is None or pending.get("category") not in ("edit", "read", "agent", "web"):
        parts.append(pending.get("detail"))
    return unseen_in(parts)


def still_asks(pending: dict[str, Any], cwd: str | None = None) -> str | None:
    """The STILL_ASKS key this approval card falls under, or None when it is routine."""
    project = project_of(cwd or pending.get("cwd"))
    text = _text_of(pending)
    tool = str(pending.get("tool") or "")
    if pending.get("stillAsks") in STILL_ASKS:
        return pending["stillAsks"]  # found in the part of a long input that did not fit on the card
    if pending.get("inputUnknown") and not tool:
        return "unclear"  # neither which tool nor what it is given
    if pending.get("url"):
        return "credential"  # a provider's "finish this step in your browser" is a sign-in
    if _hides(pending):
        return "unclear"
    if _CREDENTIAL.search(text):
        return "credential"
    command, whole = _command_of(pending)
    if command:
        shells = _shells(pending)
        while tool != "PowerShell" and (inside := shell_reading.unwrapped(command)):  # as if it had been sent without the shell around it
            command, shells = inside[0], (inside[1],)
        for match in _PUSH.finditer(command):
            rest = match.group("rest") or ""
            if _FORCE.search(rest) or _public_remote(project, rest):
                return "push"
        said = _said(command)
        if said:
            return said
        for match in _DELETE.finditer(command):
            if any(_outside(arg, project) for arg in re.findall(r"(?:\"[^\"]*\"|'[^']*'|[^\s\"'])+", match.group("args") or "")):
                return "delete-outside"
        if len(shells) > 1 and shell_reading.only_powershell(command):
            shells = (True,)
        readings = [shell_reading.read(command, project=project, folder=_folder(pending, project), windows=windows)
                    for windows in shells]
        for reading in readings:
            asks = _asks_in(reading, command)
            if asks:
                return asks
        if not whole or _RISKY.search(command) and not any(reading.clear for reading in readings):
            return "unclear"
    if tool.startswith("mcp__"):
        name = _words(tool)
        looks = _only_looks(tool)
        if not looks and _SPEND_WORDS.search(name):
            return "spend"
        if not looks and _SEND_WORDS.search(name):
            return "send"
        if not _LOOKS_BY_NAME.search(name):
            if _SPENDS_BY_NAME.search(name):
                return "spend"
            if _SENDS_BY_NAME.search(name):
                return "send"
        if not tool.startswith("mcp__neyvia__"):  # Neyvia's own tools ask by themselves, under this chat's permission
            if pending.get("inputUnknown"):
                return "unclear"
            given = _given_to_tool(pending) or {}
            own = next((str(given[key]) for key in ("cwd", "workdir", "working_directory", "workingDirectory") if given.get(key)), "")
            folder = os.path.join(project_of(pending.get("cwd")) or project, os.path.expanduser(own)) if own else pending.get("cwd")
            for command in _commands_given(given):  # a service that runs commands: judged as the command it is
                asks = still_asks({"command": command, "cwd": folder}, cwd or pending.get("cwd"))
                if asks:
                    return asks
    if _SPEND_WORDS.search(str(pending.get("title") or "")) and re.search(r"\$|\beur\b|\busd\b|\bcredit", text, re.I):
        return "spend"
    return None


# -- deciding an approval card ---------------------------------------------------------------------

def decide(root, *, permission_mode: str | None, cwd: str | None, pending: dict[str, Any], subject: str = "",
           plan_approved: bool = False) -> dict[str, Any] | None:
    """Neyvia's own answer to an approval card, or None when Paul must see it.

    {"decision": "approve" | "deny", "basis": "full-access" | "standing" | "read-only-plan", "reason": plain words,
     "ruleId"?: id}. Questions (kind "question") are never answered here.
    """
    if not isinstance(pending, dict) or pending.get("kind") == "question":
        return None
    if pending.get("category") == "folder_trust":
        # Trusting a folder in Claude Code is Paul's own answer, even in a full-access chat (17 Nov): Approve trusts that
        # folder only, Deny fails the chat with the reason.
        return None
    from .permission_scopes import approval_refusal, limits_lost
    refusal = approval_refusal(root, cwd or root, subject, pending)
    if refusal:
        return {"decision": "deny", "basis": "permission-scope", "reason": refusal}
    if str(pending.get("tool") or "") == "ExitPlanMode" and str(permission_mode or "") in READ_ONLY_MODES:
        return {"decision": "deny", "basis": "read-only-plan",
                "reason": "This turn is read-only. Stay in plan mode and give your plan or findings as your answer; "
                          "Neyvia shows it to the person. Nothing was changed."}
    asks = still_asks(pending, cwd)
    if asks or limits_lost(root, cwd or root, subject):
        return None
    mode = str(permission_mode or "")
    if is_full(mode) or (not mode and danger_on(root)):
        return {"decision": "approve", "basis": "full-access",
                "reason": "Allowed without asking: this chat runs with full access and this is routine work "
                          "(not a force-push, public push, delete outside the project, spending, a message to someone, or credentials)."}
    if mode in LOOK_ONLY_MODES and not plan_approved and kind_of(pending, cwd) != "read" and pending.get("category") != "web":
        return None  # the person chose Plan or read-only for this chat: a yes from another chat does not overrule that
    rule = match(root, cwd, pending)
    if rule:
        sources = ", ".join(src.get("at", "")[:16].replace("T", " ") for src in rule.get("from", [])[:2])
        return {"decision": "approve", "basis": "standing", "ruleId": rule["id"],
                "reason": f"Allowed by standing permission '{label_of(rule['kind'])}' in this project, learned from the owner's approvals ({sources}). "
                          "It can be removed in Settings."}
    return None


def label_of(kind: str) -> str:
    if kind.startswith("run:"):
        command, _, folder = kind[len("run:"):].partition("\n")
        return shown("Run " + command + (" (in " + folder + ")" if folder else ""))
    return {"edit": "Edit files", "read": "Read files", "web:any": "Search the web"}.get(kind, shown("Use " + kind.split(":", 1)[-1]))


def _applies(rule: dict[str, Any]) -> bool:
    """Whether a kept rule can still answer a card. Rules from before whole commands were matched ("command:npm") cannot."""
    kind = str(rule.get("kind") or "")
    if rule.get("removedAt"):
        return False
    if kind.startswith("mcp:"):
        return not _runs_anything("mcp__" + kind[len("mcp:"):])
    if kind in ("edit", "read"):
        return not _holds_home(str(rule.get("project") or ""))
    return kind.startswith(("run:", "web:")) or (
        kind.startswith("tool:") and kind[len("tool:"):] not in _ASK_EACH_TIME | {"unknown"})  # "unknown": any OpenCode card


# -- learning from Paul's approvals ----------------------------------------------------------------

def record_approval(root, cwd: str | None, pending: dict[str, Any], *, session_id: str = "", decision: str = "approve") -> dict[str, Any] | None:
    """Remember one of Paul's approvals; the second approval of the same kind in the same project makes it standing.

    Returns the new rule when this approval created one. Denials are not learned, and neither are STILL_ASKS actions and
    those that say too little about the next one (kind_of gives "").
    """
    if decision != "approve" or not isinstance(pending, dict) or pending.get("kind") == "question":
        return None
    project = project_of(cwd or pending.get("cwd"))
    if not project or still_asks(pending, project):
        return None
    kind = kind_of(pending, project)
    if not kind:
        return None
    now = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
    source = {"at": now, "sessionId": str(session_id or "")[:300], "requestId": str(pending.get("requestId") or "")[:200],
              "what": str(pending.get("title") or pending.get("command") or kind)[:300]}
    with _LOCK:
        try:
            state = _load(root)
        except (sqlite3.Error, OSError, ValueError):
            return None  # what was learned before is unreadable right now; it is never overwritten from an empty copy
        if any(r.get("project") == project and r.get("kind") == kind and not r.get("removedAt") for r in state["rules"]):
            return None
        state["approvals"] = [*state["approvals"], {"project": project, "kind": kind, **source}][-MAX_APPROVALS:]
        same = [a for a in state["approvals"] if a.get("project") == project and a.get("kind") == kind]
        distinct = {a.get("requestId") or a.get("at") for a in same}
        rule = None
        if len(distinct) >= LEARN_AFTER:
            rule = {"id": "sp-" + uuid.uuid4().hex[:12], "project": project, "kind": kind, "label": label_of(kind),
                    "createdAt": now, "from": [{k: a.get(k) for k in ("at", "sessionId", "requestId", "what")} for a in same[-LEARN_AFTER:]]}
            state["rules"].append(rule)
        _save(root, state)
    return rule


def match(root, cwd: str | None, pending: dict[str, Any]) -> dict[str, Any] | None:
    project = project_of(cwd or pending.get("cwd"))
    if not project:
        return None
    kind = kind_of(pending, project)
    if not kind:
        return None
    try:
        with _LOCK:
            rules = _load(root)["rules"]
    except (sqlite3.Error, OSError, ValueError):
        return None  # unreadable: Neyvia asks as before
    return next((r for r in rules if r.get("project") == project and r.get("kind") == kind and not r.get("removedAt")), None)


def rules(root, project: str | None = None) -> list[dict[str, Any]]:
    with _LOCK:
        rows = _load(root)["rules"]
    key = project_of(project) if project else None
    return [{**r, "label": label_of(r["kind"])} for r in rows if _applies(r) and (key is None or r.get("project") == key)]


def remove(root, rule_id: str) -> bool:
    """Remove one standing permission; its two approvals are forgotten so it is not learned again at once."""
    with _LOCK:
        state = _load(root)
        rule = next((r for r in state["rules"] if r.get("id") == rule_id and not r.get("removedAt")), None)
        if rule is None:
            return False
        rule["removedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
        state["approvals"] = [a for a in state["approvals"]
                              if not (a.get("project") == rule["project"] and a.get("kind") == rule["kind"])]
        _save(root, state)
    return True


def command(root, payload: dict[str, Any] | None) -> dict[str, Any]:
    """Owner command ``standing_permissions_command``: {action: list|remove|take_back, id?, project?}.

    ``rules`` are the permissions learned from two approvals (``remove`` ends one). ``answers`` are the person's own yes and
    no that count from now on, such as for a connected service's tool or a project's check (``take_back``: ask me again)."""
    payload = dict(payload or {})
    action = str(payload.get("action") or "list")
    if action.startswith("scope_") or action.startswith("maturity_"):
        from .permission_scopes import owner_command
        return owner_command(root, payload)
    from .neyvia_workspace_tools import workspace_for
    service = workspace_for(Path(root))
    if action == "remove":
        removed = remove(root, str(payload.get("id") or ""))
        if not removed:
            raise ValueError("No standing permission with that id")
    elif action == "take_back":
        service.take_back(str(payload.get("id") or ""))
    elif action != "list":
        raise ValueError("Choose list, remove or take_back")
    return {"ok": True, "rules": rules(root, payload.get("project")), "answers": service.standing_answers(payload.get("project")), "stillAsks": dict(STILL_ASKS),
            "learnAfter": LEARN_AFTER, "dangerMode": danger_on(root)}


# -- questions the agent can settle itself ------------------------------------------------------------

def self_answer(root, question: str, options: list[str] | None, context: str = "") -> str | None:
    """The option Neyvia picks for Paul, or None when the question must reach him.

    Only in Danger mode, only when the agent marked exactly one option "(Recommended)", and never when the question
    or that option touches STILL_ASKS (push, delete outside, spend, send, credentials).
    """
    if not options or not danger_on(root):
        return None
    marked = [option for option in options if _RECOMMENDED.search(str(option))]
    if len(marked) != 1:
        return None
    probe = {"title": str(question or ""), "detail": str(context or "") + "\n" + marked[0], "command": marked[0]}
    if still_asks(probe) or _SEND_WORDS.search(marked[0]) and re.search(r"\b(?:to|with)\s+[A-Z@]", marked[0]):
        return None
    if re.search(r"\b(?:push|publish|spend|pay|buy|purchase|send|email|password|token|credential|sign[ -]?in|log ?in)\b",
                 str(question or "") + " " + marked[0], re.I):
        return None
    return marked[0]

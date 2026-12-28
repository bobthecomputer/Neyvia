"""Owner project choices and trusted connected-chat access for the private desktop."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3

from .state_recovery import database_address
from .ui_command_bus import bus_for, from_before_helpers, now

POLICIES = ("ask_each_time", "agent_desktop")
FULL_ACCESS = frozenset({"full-access", "full", "bypassPermissions", "danger-full-access"})
SCREEN_MUTATIONS = frozenset("neyvia.cua.start_session neyvia.cua.end_session neyvia.cua.register_window neyvia.cua.action neyvia.cua.adapt neyvia.cua.flow neyvia.cua.task.run neyvia.perception.act neyvia.perception.watch_rules".split())


# Programs that run commands of their own once they are open: the program's name never says what it will do.
COMMAND_PROGRAMS = frozenset({"powershell_ise", "code", "cursor", "antigravity", "mmc", "git-gui"})
# Windows where a typed line or a run key starts a command.
COMMAND_WINDOWS = COMMAND_PROGRAMS | {"windowsterminal", "wt", "openconsole", "conhost", "cmd", "powershell", "pwsh"}
# Documents a program only shows. Old Office files and the ones with macros (.doc, .xls, .docm, .xlsm) can run code.
PLAIN_DOCUMENTS = frozenset({".docx", ".dotx", ".rtf", ".odt", ".xlsx", ".xltx", ".ods", ".csv", ".tsv", ".txt", ".md", ".pdf",
                             ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".xopp"})
NETWORK_PATH = re.compile(r"[\\/]{2}")
# The switches that only keep a program apart, by the program they belong to: elsewhere the same letters mean something
# else ("dxdiag /x <file>" writes over the file).
OFFICE, FIREFOX, BROWSERS = frozenset({"winword", "excel"}), frozenset({"firefox"}), frozenset({"chrome", "msedge", "firefox"})


def plain_launch(executable, argv, installed, profiles):
    """Whether starting this is what the person's yes to the app already covers: the installed program of that name, with
    nothing but documents and its own private profile folder. Anything else (a file that only carries the name, a switch
    that runs a command, a web address) can do whatever the person's own account can, so the chat has to ask first."""
    program = Path(str(executable))
    if (not installed or NETWORK_PATH.match(str(executable)) or not program.is_absolute() or not Path(str(installed)).is_absolute()
            or program.stem.casefold() in COMMAND_PROGRAMS or program.resolve() != Path(str(installed)).resolve()):
        return False

    def private(folder):
        return bool(folder) and not NETWORK_PATH.match(folder) and Path(folder).resolve().is_relative_to(Path(profiles).resolve())
    values, name = [str(a) for a in argv], program.stem.casefold()
    while values:
        value = values.pop(0)
        if value.casefold() == "/x" and name in OFFICE or value.casefold() == "-no-remote" and name in FIREFOX:
            continue
        if value in {"--user-data-dir", "-profile"} and name in BROWSERS:
            if not values or not private(values.pop(0)):
                return False
        elif value.startswith("--user-data-dir=") and name in BROWSERS:
            if not private(value.split("=", 1)[1]):
                return False
        elif (NETWORK_PATH.match(value) or not Path(value).is_absolute() or Path(value).suffix.casefold() not in PLAIN_DOCUMENTS
                or not Path(value).is_file()):
            return False
    return True


def opens_neyvia(argv):
    """An argument that names Neyvia's own page. That page takes whoever opens it on this PC for the person, so a chat
    that opened it could answer its own requests there."""
    from unicodedata import normalize
    from urllib.parse import unquote
    from .browser_site_policy import own_service
    for value in map(str, argv):
        # As a browser reads it: line breaks and tabs inside an address do not count, %6c is l, a wide digit is a digit.
        value = normalize("NFKC", unquote(re.sub(r"[\t\r\n]", "", value))).strip()
        found = (re.findall(r"""https?:[\\/]*([^\s\\"'<>]+)""", value, re.I)
                 or re.findall(r"^((?:[^\s\\/?#@]*@)?[\w.\[\]:-]*[\w\]]:\d{1,5})(?:[\\/?#].*)?$", value))
        if any(own_service(scheme + address) for address in found for scheme in ("http://", "https://")):
            return True
    return False


def shows_neyvia(process, elements):
    """Whether this browser window is on Neyvia's own page, or has its address typed in: the page and the address box say
    their address as their value. An agent does not act there (opens_neyvia)."""
    if not re.search(r"chrome|msedge|firefox|obscura|brave|opera", str(process or ""), re.I):
        return False
    return opens_neyvia([row["value"] for row in elements or () if isinstance(row, dict) and row.get("value")
                         and (row.get("role") == "Document" and re.match(r"https?:", str(row["value"]), re.I)
                              or row.get("className") == "OmniboxViewViews" or row.get("automationId") == "urlbar-input")])


def project_grant(root, client, tool):
    if tool not in SCREEN_MUTATIONS:
        return False
    policy = access(root, client)
    return policy["source"] == "project" and policy["policy"] == "agent_desktop"


def _git_common(folder):
    """Match sibling worktrees to their registered project without running a command."""
    for parent in (folder, *folder.parents):
        git = parent / ".git"
        if git.is_dir():
            return git.resolve()
        if git.is_file():
            try:
                line = git.read_text(encoding="utf-8").strip()
                if not line.startswith("gitdir: "):
                    return None
                directory = (parent / line[8:]).resolve()
                common = directory / "commondir"
                return (directory / common.read_text(encoding="utf-8").strip()).resolve() if common.is_file() else directory
            except (OSError, ValueError):
                return None
    return None


def remember_chat(root, chat, mode, folder, run_id):
    """Called by the native adapter after it resolves the effective harness mode."""
    bus_for(Path(root)).put("cua:chat:" + str(chat), {
        "permissionMode": mode, "workspaceRoot": str(folder or ""), "runId": run_id, "at": now()})


def project_policy(root, path, policy=...):
    folder = Path(str(path or "")).expanduser().resolve()
    if not path or not folder.is_dir():
        raise ValueError("Choose an existing project folder")
    bus = bus_for(Path(root))
    key = str(folder)
    projects = bus.get("projects", {})
    stored_key = next((p for p in projects if os.path.normcase(str(Path(p).resolve())) == os.path.normcase(key)), key)
    row = dict(projects.get(stored_key) or {"name": folder.name, "path": key})
    if policy is not ...:
        if policy not in POLICIES:
            raise ValueError("Choose ask_each_time or agent_desktop")
        row["screenControl"] = policy
        new = {} if stored_key in projects else {"name": folder.name, "path": key}
        bus.update_row("projects", stored_key, {**new, "screenControl": policy})
        bus.emit("project.screen-control", {"path": key, "policy": policy})
    return {"path": key, "policy": row.get("screenControl"), "inherited": row.get("screenControl") not in POLICIES}


def _chat_record(root, client):
    try:
        return _newest_record(root, client)
    except (sqlite3.Error, ValueError):
        return {}  # Unreadable authority never grants access.


def newest_mode(root, client):
    """The mode of the chat's newest turn; None when no turn is written down. A record that cannot be read counts as the
    least access: nobody can tell whether the chat has been given less since."""
    try:
        return _newest_record(root, client).get("permissionMode")
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return "read-only"


def _newest_record(root, client):
    # A tool argument, environment-supplied mode or project path is never authority.
    from .connected_sessions.registry import chat_of_turn, make_session_id, parse_session_id
    from .external_chat_inventory import _host
    chat = str(client.get("chatId") or "")
    if not chat:
        return {}
    app = {"claude": "claude-code"}.get(client.get("app"), client.get("app"))
    keys = [chat]
    if not parse_session_id(chat) and app in {"neyvia", "codex", "claude-code", "opencode"}:
        keys.append(make_session_id(app, _host()["deviceId"], chat))
    path = Path(root) / ".agent_control/connected_chats.sqlite3"
    run = None
    if path.is_file():
        with closing(sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)) as db:
            # Tools that started with a new chat know it by its first turn: that turn's chat, never that turn alone.
            if of_turn := chat_of_turn(db, chat):
                keys.insert(0, of_turn)
            # The newest turn (rows are only added), not the one written last: a late note on an earlier turn must not
            # bring back the rights that one had.
            row = db.execute("SELECT data FROM connected_session_runs WHERE session_key IN (" + ",".join("?" for _ in keys)
                             + ") ORDER BY rowid DESC LIMIT 1", keys).fetchone()
            run = json.loads(row[0]) if row else None
            from .danger_access import mode_now, over, settled
            run = settled(root, run, lambda: [json.loads(data) for data, in db.execute(
                "SELECT data FROM connected_session_runs WHERE session_key IN (" + ",".join("?" for _ in keys) + ") ORDER BY rowid", keys)])
    bus = bus_for(Path(root))
    saved = next((row for key in keys if (row := bus.get("cua:chat:" + key))), None)
    ended = {"permissionMode": mode_now(root, run)} if run and over(root, run) else {}  # Danger mode's, which is off by now
    if saved and (not run or saved.get("runId") == run.get("runId")):
        return {**(run or {}), **saved, **ended}
    return {**(run or {}), **ended}


def access(root, client):
    try:
        return _access(root, client)
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return {"automatic": False, "source": "unavailable", "policy": None, "project": None,
                "permissionMode": None, "scope": "agent-desktop", "externalActions": "existing-rules"}


def _access(root, client):
    record = _chat_record(root, client or {})
    mode = record.get("permissionMode")
    folder = record.get("workspaceRoot")
    matches = []
    if folder:
        target = Path(folder).resolve()
        common = _git_common(target)
        for row in bus_for(Path(root)).get("projects", {}).values():
            if row.get("path") and row.get("screenControl") in POLICIES:
                project = Path(row["path"]).resolve()
                if target.is_relative_to(project) or (common is not None and common == _git_common(project)):
                    matches.append((target.is_relative_to(project), len(project.parts), row["screenControl"], str(project)))
    if matches:
        _, _, policy, project = max(matches)
        return {"automatic": policy == "agent_desktop", "source": "project", "policy": policy, "project": project,
                "permissionMode": mode, "scope": "agent-desktop", "externalActions": "existing-rules"}
    if from_before_helpers(Path(root)):
        # v0.2.2 asked before a chat used an app and before every risky step, also in full access. That stays so until the
        # person allows the agent desktop for a project.
        return {"automatic": False, "asksFirst": True, "source": "earlier-installation", "policy": None, "project": None,
                "permissionMode": mode, "scope": "agent-desktop", "externalActions": "existing-rules"}
    return {"automatic": mode in FULL_ACCESS, "source": "chat", "policy": None, "project": None,
            "permissionMode": mode, "scope": "agent-desktop", "externalActions": "existing-rules"}

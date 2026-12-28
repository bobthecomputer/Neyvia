"""PC-owned MIT Cua Driver sessions, background preview, receipts and takeover."""
from __future__ import annotations

import atexit
from contextvars import ContextVar
import base64
import contextlib
import hashlib
import io
import functools
import json
import shutil
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .cua_native import NativeWorker
CLOSE_GRACE_S = 10  # End: an app asked to close gets this long to quit by itself (Excel saving state, a game exiting)
# End promises that unsaved changes are lost, so an app's save prompt on close is answered with its own "don't save"
# button (Excel, Word, Notepad in the languages Paul's PCs use). Stopping Office by force instead made it ask, the next
# time, whether to open the document at all ("it caused a serious error").
DONT_SAVE = {"ne pas enregistrer", "don't save", "dont save", "do not save", "nicht speichern", "no guardar", "non salvare",
             "não salvar", "não guardar", "niet opslaan", "no", "non"}
from .durability import atomic_write_bytes, atomic_write_json
from .shown_text import shown, shown_all
from .ui_command_bus import bus_for
from .cua_task import PROPERTIES as TASK_PROPERTIES, DECIDER, INTERNAL

TEXT = {"type": "string"}
SESSION = {"sessionId": TEXT}
TARGET = {**SESSION, "window_id": {"type": "integer"}}
ACTIONS = frozenset("click double_click right_click type_text press_key hotkey scroll drag set_value invoke_menu".split())
DEFINITIONS = [
    ("cua.state", "Read private-desktop readiness, open native sessions, app grants, control and shared log. Ended sessions are "
                  "only counted (endedSessions); pass sessionId to read one, ended or not. When the input guard has tripped, "
                  "agentDesktop.guard says what tripped it and how it is re-armed.", SESSION, []),
    ("cua.start_session", "Start an app-scoped session on the private agent desktop. It starts at once there; full access or the saved project choice also authorizes local actions automatically. A project set to Ask each time keeps the request in the owner's bell until answered; retry after approval_pending.", {**SESSION, "app": TEXT}, ["app"]),
    ("cua.end_session", "End this chat's agent-desktop session, cancel its pending approvals and close the apps it launched.", SESSION, []),
    ("cua.windows", "List the owner-allowed native windows.", SESSION, []),
    ("cua.register_window", "Register one window launched by this session on the private agent desktop as an Agent view surface. Owner-desktop and other sessions' windows refuse; launch_app on this session first.", TARGET, ["window_id"]),
    ("cua.inspect", "Observe a background window. diff_only=true returns typed CL-State handles then semantic diffs; a window without readable controls is read from its picture on this PC (in a Codex chat by Codex, with explicit model provenance), never one with a password field.", {**TARGET, "query": TEXT, "diff_only": {"type": "boolean"}, "previousHandle": TEXT, "reset": {"type": "boolean"}, "max_elements": {"type": "integer", "minimum": 1, "maximum": 2000}}, ["window_id"]),
    ("cua.action", "Act on the private agent desktop under this chat's saved access and project choice. Every action is logged; takeover pauses execution. Consequential actions ask unless full access or the project allows them; outbound actions (send, publish, buy) keep their owner approval, except in a window this session launched itself under full access, where only money and credentials ask.", {**SESSION, "tool": {"type": "string", "enum": "click double_click right_click type_text press_key hotkey scroll drag set_value invoke_menu launch_app preview_show preview_offer preview_note".split()}, "args": {"type": "object"}}, ["tool", "args"]),
    ("cua.capture", "Capture an allowed background window; return frame metadata and managed PNG path.", TARGET, ["window_id"]),
    ("cua.log", "Read the shared log of agent, person and driver actions.", {**SESSION, "since_seq": {"type": "integer", "minimum": 0}}, []),
    ("cua.wait", "Wait for the person to give back control, then read their actions and note.", {**SESSION, "timeout_ms": {"type": "integer", "minimum": 0, "maximum": 600000}}, ["timeout_ms"]),
    ("cua.verify", "Check a structured postcondition on an allowed window. In Excel, read cells back as recorded proof: expect=[{\"cell\": \"A1\", \"equals\": \"lamb\"}, ...] (up to 64 cells, Sheet!A1 allowed) reads each cell's displayed text from Excel itself.", {**TARGET, "expect": {"type": "array", "minItems": 1, "maxItems": 64}, "timeout_ms": {"type": "integer", "minimum": 0, "maximum": 10000}}, ["window_id", "expect"]),
]
SELECTOR = {"type": "object", "properties": {k: TEXT for k in ("role", "label", "automationId", "className")}, "minProperties": 1, "additionalProperties": False}
STEP = {"type": "object", "properties": {"selector": SELECTOR, "tool": {"enum": ["click", "type_text", "set_value", "press_key", "scroll"]}, "args": {"type": "object"}, "expect": {"type": "array", "minItems": 1, "maxItems": 8}}, "required": ["selector", "tool", "expect"], "additionalProperties": False}
DEFINITIONS += [
    ("cua.task.run", "LAYA drives an owner-granted app on the agent desktop, verifies every effect and escalates unseen or unsafe steps. allowModel explicitly permits bounded agent planning; learnOnly watches agent CUA calls.", TASK_PROPERTIES, ["window_id", "goal", "expect"]),
    ("cua.adapt", "Safely observe an allowed unseen app and quarantine a draft CL manual. visual=true has Codex read the picture of a window without readable controls (it goes to OpenAI), never one with a password field; no actions are dispatched.", {**TARGET, "visual": {"type": "boolean"}}, ["window_id"]),
    ("cua.flow", "Observe, resolve fresh controls, act and verify each step. Successful flows promote a scoped draft and repeated runs compile through the grounded manual runner. Stops on takeover or failed checks.", {**TARGET, "steps": {"type": "array", "items": STEP, "minItems": 1, "maxItems": 16}}, ["window_id", "steps"]),
]
OPS = "state start_session end_session windows open snapshot input control allow foreground approve apps end inspect action capture log wait verify driver adapt flow live".split()
OPS += ["task_run", "register_window"]
COMMANDS = frozenset("cua_" + op + "_command" for op in OPS)
NOT_HERE = "Work with the browser, file and command tools here, or ask the person to do the step in that app."
OWNER_OPS = frozenset("open open_file input control allow foreground approve end install_driver live".split())
# Open in Preview: the real program for a document, started on the hidden agent desktop (never Paul's screen).
OPEN_WITH = {".docx": "winword.exe", ".doc": "winword.exe", ".docm": "winword.exe", ".dotx": "winword.exe", ".rtf": "winword.exe",
             ".odt": "winword.exe", ".xlsx": "excel.exe", ".xls": "excel.exe", ".xlsm": "excel.exe", ".xltx": "excel.exe",
             ".csv": "excel.exe", ".ods": "excel.exe"}
PROGRAM_NAMES = {"winword.exe": "Word", "excel.exe": "Excel"}


def installed_program(exe_name):
    """The installed path of an Office program from its App Paths entry (the same lookup the shell uses)."""
    if os.name != "nt":
        return None
    import winreg
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe_name) as key:
                value = str(winreg.QueryValueEx(key, None)[0]).strip('"')
        except OSError:
            continue
        if value and Path(value).is_file():
            return str(Path(value).resolve())
    return None


def office_own_instance(executable, argv):
    """Word and Excel run on the hidden desktop only as their own instance, which is what /x asks for. Neyvia adds it
    instead of refusing (11 Dec: agents asked for Excel three times and got "Office requires /x" each time)."""
    if Path(str(executable)).name.casefold() in {"winword.exe", "excel.exe"} and "/x" not in [a.casefold() for a in argv]:
        return ["/x", *argv]
    return list(argv)


def launch_path(name):
    """An app named the way its grant names it ("Microsoft Excel", "Excel", "excel.exe") is its installed program
    (11 Dec: launch_app(app="Microsoft Excel") was refused as isolated_launch_unavailable, needing the full path)."""
    if "/" in name or "\\" in name:
        return name
    from .cua_office import APPS
    key = name.casefold().removeprefix("microsoft ").removesuffix(".exe")
    exe = next((row[1] for app, row in APPS.items() if app.casefold().removeprefix("microsoft ") == key
                or row[1].casefold().removesuffix(".exe") == key), name if name.casefold().endswith(".exe") else name + ".exe")
    try:
        return installed_program(exe) or shutil.which(exe) or name
    except OSError:
        return name


def granted_launch(grant, launch):
    """A launch matches a grant by app name, or as the very program the grant's app installs (11 Dec: a session granted
    "Microsoft Excel" refused launch_app(path="...\\EXCEL.EXE") as app_not_allowed)."""
    if app_name(grant["app"]) == app_name(launch):
        return True
    if "/" not in str(launch) and "\\" not in str(launch):
        return False
    target = grant.get("exe") or launch_path(str(grant["app"]))
    try:
        return bool(target) and Path(str(launch)).resolve() == Path(str(target)).resolve()
    except OSError:
        return False


def steam_game_env(executable):
    """A Steam game started outside Steam asks Steam to relaunch it (SteamAPI_RestartAppIfNecessary), and Steam
    starts that copy on Paul's own desktop. Steam tells its games their app id through SteamAppId/SteamGameId; giving
    the game the same two values keeps it where Neyvia started it. The id comes from the library's own manifest
    (steamapps/appmanifest_<id>.acf whose installdir is the game's folder). None for anything outside a Steam library."""
    parts = Path(str(executable)).resolve().parts
    lowered = [part.casefold() for part in parts]
    for i in range(len(parts) - 2):
        if lowered[i] == "steamapps" and lowered[i + 1] == "common":
            library, folder = Path(*parts[:i + 1]), parts[i + 2].casefold()
            for manifest in library.glob("appmanifest_*.acf"):
                try:
                    text = manifest.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                found = re.search(r'"installdir"\s+"([^"]+)"', text)
                appid = re.search(r'"appid"\s+"(\d+)"', text)
                if found and appid and found.group(1).casefold() == folder:
                    return {"SteamAppId": appid.group(1), "SteamGameId": appid.group(1)}
    return None


HELPER_EXE = re.compile(r"crash|unins|setup|redist|dxsetup|launcher|helper|report|utility|workshop|easyanticheat|be(service|launcher)", re.I)


def steam_games():
    """Installed Steam games for Open in Preview: name, app id and the game's own program (the largest .exe in its
    folder named like the game, else the largest that is not a crash reporter, installer, launcher or tool). Read from
    Steam's library manifests only. Windows only: the games open on its hidden desktop."""
    if os.name != "nt":
        return []
    import winreg
    steam = None
    for hive, key, value in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                             (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
        try:
            with winreg.OpenKey(hive, key) as handle:
                steam = Path(str(winreg.QueryValueEx(handle, value)[0]))
                break
        except OSError:
            continue
    if steam is None:
        return []
    libraries = [steam]
    try:
        vdf = (steam / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
        libraries += [Path(m.replace("\\\\", "\\")) for m in re.findall(r'"path"\s+"([^"]+)"', vdf)]
    except OSError:
        pass
    games, seen = [], set()
    for library in libraries:
        apps = library / "steamapps"
        if not apps.is_dir() or os.path.normcase(str(apps.resolve())) in seen:
            continue
        seen.add(os.path.normcase(str(apps.resolve())))
        for manifest in apps.glob("appmanifest_*.acf"):
            try:
                text = manifest.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            name, folder, appid = (re.search(rf'"{k}"\s+"([^"]+)"', text) for k in ("name", "installdir", "appid"))
            if not (name and folder and appid) or "redistributable" in name.group(1).casefold():
                continue
            home = apps / "common" / folder.group(1)
            try:
                exes = [e for e in home.glob("*.exe") if not HELPER_EXE.search(e.stem)]
            except OSError:
                continue
            if exes:
                key = lambda text: re.sub(r"[^a-z0-9]", "", text.casefold())
                named = {key(name.group(1)), key(folder.group(1))}
                best = max(exes, key=lambda e: (key(e.stem) in named, e.stat().st_size))
                games.append({"name": name.group(1), "appid": appid.group(1), "path": str(best.resolve())})
    return sorted(games, key=lambda g: g["name"].casefold())
# Requests that only start or widen an agent-desktop session. Consequential actions still ask unless the chat's saved
# access (full access) or its project's Screen control choice allows them (cua_policy); a project set to "Ask each time"
# asks for these too, and so does an installation that comes from v0.2.2. Outbound actions always ask.
AUTO_ALLOW = frozenset({"session", "app"})
NATIVE_CLIENT = ContextVar("cua_native_client", default=None)
CHAT_ALIASES = {}


def bind_chat(alias, identity):
    if alias and identity:
        CHAT_ALIASES[str(alias)] = str(identity)


def _owner_named(row):
    """A saved session or log row in today's words: older versions wrote the owner as "paul"."""
    for key in ("by", "control"):
        if row.get(key) == "paul":
            row[key] = "owner"
    counts = row.get("counts")
    if isinstance(counts, dict) and "paul" in counts:
        counts["owner"] = counts.get("owner", 0) + counts.pop("paul")
    return row


def canonical_client(client):
    client = dict(client)
    chat = client.get("chatId")
    if isinstance(chat, str) and chat.startswith("external:") and chat.count(":") >= 3:
        # A connected chat's id (external:<app>:<host>:<chat>) names the same chat its own agent calls <chat>;
        # a session opened under one form refused the other's tools with session_pending.
        client["chatId"] = chat = chat.split(":", 3)[3]
    client["chatId"] = CHAT_ALIASES.get(str(chat), chat)
    if client.get("app") == "claude-code":
        client["app"] = "claude"
    return client
DANGEROUS = re.compile(r"\b(delete|remove|erase|uninstall|format|send|submit|pay|buy|purchase|publish|overwrite|replace|discard|empty recycle bin|don't save|do not save|supprimer|envoyer|payer|acheter)\b", re.I)
EXTERNAL = re.compile(r"\b(send|submit|pay|buy|purchase|publish|upload|post|share|deploy|push|checkout|email|envoyer|payer|acheter|publier|partager)\b", re.I)


def external_action(tool, args, element, window):
    """Keep existing consent for outbound actions, including unlabelled browser controls, even in full access."""
    label = str((element or {}).get("label") or "")
    menu = str(args.get("menu_path") or args.get("path") or args.get("menu") or "") if tool == "invoke_menu" else ""
    key = str(args.get("keys") or "") + str(args.get("modifiers") or args.get("modifier") or "") + str(args.get("key") or "")
    # Typed text without a named field goes in as keys, so a line break in it is Enter.
    enter = bool(re.search(r"enter|return", key, re.I)) or (tool == "type_text" and not element and pressed_key(tool, args) == "enter")
    send_chord = enter and re.search(r"ctrl|control|cmd|command|meta", key, re.I)
    if EXTERNAL.search(label + " " + menu) or send_chord:
        return True
    network_app = re.search(r"chrome|msedge|firefox|obscura|outlook|thunderbird|slack|discord|teams|powershell|cmd|terminal", str(window.get("processName") or ""), re.I)
    unmapped = not element or (element or {}).get("role") in {"Custom", "Pane", "Window"}
    return bool(network_app and (tool == "invoke_menu" or (tool in {"press_key", "hotkey", "type_text"} and enter)
                                or (unmapped and tool in {"click", "double_click", "right_click"})))


MONEY = re.compile(r"\b(pay|buy|purchase|checkout|check out|order now|place order|subscribe|donate|payer|acheter|commander|s'abonner)\b", re.I)
SECRET = re.compile(r"password|passcode|passphrase|mot de passe|\bpin\b|card number|cvv|cvc|iban|security code|one-time code|2fa", re.I)


# In these a space is a character or a selection, not a press.
TYPED_ROLES = frozenset({"edit", "document", "combobox", "dataitem", "datagrid", "table"})
UNPRESSED = TYPED_ROLES | {"window", "pane"}  # and a window itself is no button, whatever its title says
RUNS = re.compile(r"\b(run|debug|execute|exécuter|ausführen|ejecutar|esegui|eseguire|executar|uitvoeren)\b|f[58](?!\d)", re.I)


def pressed_key(tool, args):
    """"enter" or "space" when this action presses that key on what has the focus (typed text presses Enter for a line
    break), else ""."""
    if tool == "type_text":
        text = str(args.get("text") or "")
        return "enter" if re.search(r"[\r\n]", text) else "space" if text and not text.strip(" ") else ""
    if tool not in {"press_key", "hotkey"}:
        return ""
    keys = args.get("keys")
    named = [str(k) for k in [*(keys if isinstance(keys, (list, tuple)) else [keys]), args.get("key")] if k]
    if any(re.search(r"enter|return", name, re.I) for name in named):
        return "enter"
    return "space" if any(name == " " or re.search(r"\bspace(bar)?\b", name, re.I) for name in named) else ""


def send_pay_step(tool, args, element, elements=()):
    """The words when this action presses or submits a Send/Pay control, else "": the same check the browser's own gate
    makes. A click names its control. Enter (a key, or a newline typed) presses what has focus, else what the window's
    Send/Pay button would (11 Dec: computer-use clicks and Enter skipped that check in a window the agent launched).
    Space presses the control that has the focus, and only that one."""
    from .browser_owner_steps import SIGN_IN_WITH, STEP, plain
    label = plain((element or {}).get("label"))
    if tool in {"click", "double_click", "invoke_menu"}:
        menu = str(args.get("menu_path") or args.get("path") or args.get("menu") or "") if tool == "invoke_menu" else ""
        return (label + " " + menu).strip() if STEP.search(label + " " + plain(menu)) or SIGN_IN_WITH.search(label) else ""
    pressing = pressed_key(tool, args)
    if not pressing:
        return ""
    focused = element or next((row for row in elements or () if isinstance(row, dict) and row.get("focused")), None)
    if pressing == "space" and str((focused or {}).get("role") or "").casefold() in UNPRESSED:
        return ""
    if STEP.search(plain((focused or {}).get("label"))):
        return str(focused["label"])
    if pressing == "space":
        return ""
    button = next((str(row.get("label")) for row in elements or () if isinstance(row, dict)
                   and str(row.get("role") or "").casefold() in {"button", "menuitem", "hyperlink"}
                   and STEP.search(plain(row.get("label")))), "")
    return button


MESSAGE_APPS = re.compile(r"chrome|chromium|msedge|edge|firefox|safari|brave|opera|vivaldi|arc|obscura|outlook|thunderbird|\bmail|slack|discord|teams|whatsapp|telegram|signal|messenger|messages", re.I)
NOT_A_MESSAGE = re.compile(r"address|adress|adresse|url|location|search|such|recherche|buscar|cerca|procurar|find|filter|zoek|szukaj|поиск|検索|搜索", re.I)


def wordless_send(tool, element, elements, window):
    """Whether a click in a browser, mail or message app presses a button that says nothing while something is typed there:
    many of them send with a paper plane and no word."""
    if tool not in {"click", "double_click"} or str((element or {}).get("role") or "").casefold() != "button":
        return False
    if any(str(element.get(key) or "").strip() for key in ("label", "helpText", "value")) or not MESSAGE_APPS.search(str(window.get("processName") or "")):
        return False
    return any(isinstance(row, dict) and str(row.get("role") or "").casefold() == "edit" and str(row.get("value") or "").strip()
               and not NOT_A_MESSAGE.search(str(row.get("label") or "") + " " + str(row.get("automationId") or "")) for row in elements or ())


def leaving_window(words, elements):
    """(what a send or payment in this window is about, for its card, what an Allow of it covers): browser_owner_steps'
    rules on an app's own controls."""
    from .browser_owner_steps import SPEND, _agreed, _shortened, leaves_of
    roles = {"edit": "textbox", "document": "textbox", "combobox": "combobox", "spinner": "spinbutton", "checkbox": "checkbox", "radiobutton": "radio"}
    rows = [{"role": roles.get(role, role), "name": row.get("label"), "value": row.get("value"), "selected": row.get("selected"),
             "checked": bool(row.get("toggleState") or row.get("selected")), "secret": bool(row.get("protected") or row.get("isPassword"))}
            for row in elements or () if isinstance(row, dict) and (role := str(row.get("role") or "").casefold())]
    kind = "spend" if MONEY.search(words) or SPEND.search(words) else "send"
    leaves = leaves_of(kind, words, "", None, rows)
    shown = [leaf["label"] + ": " + _shortened(leaf["value"], 400) for leaf in leaves if leaf["value"] not in words]
    return " (" + "; ".join(shown) + ")" if shown else "", _agreed(kind, leaves, None, rows)


def what_is_typed(args):
    """The text or keys of a call, for its approval; the length of what does not fit is said."""
    typed = json.dumps(args.get("text") or args.get("keys") or args.get("key"), ensure_ascii=False)
    return typed if len(typed) <= 400 else typed[:400] + f"... and {len(typed) - 400} more characters that are not shown here"


# A click on a save button writes the file like Ctrl+S does (F12 and its combinations are Office's save keys).
SAVES = re.compile(r"\b(save|enregistrer|speichern|guardar|salvar|salva|opslaan)\b", re.I)
SAVE_KEYS = re.compile(r"ctrl\W+(shift\W+)?s\b|f12", re.I)


def unsaved_text(row):
    name = re.split(r"[\\/]", str(row["document"]))[-1]
    return (f"{name} still had unsaved changes. The file was left as it was; the changes are in a copy: {row['copy']}." if row.get("copy")
            else f"{name} still had unsaved changes. The file was left as it was, and a copy of the changes could not be written.")


def owner_control(tool, args, element):
    """What full access never covers, even in a window the agent launched itself: money and credentials (Paul, 19 Nov).
    Everything else on the agent's own disposable profile is the agent's own work."""
    label = str((element or {}).get("label") or "") + " " + str((element or {}).get("role") or "")
    menu = str(args.get("menu_path") or args.get("path") or args.get("menu") or "") if tool == "invoke_menu" else ""
    if MONEY.search(label + " " + menu):
        return True
    return tool in {"type_text", "set_value"} and bool(SECRET.search(label) or (element or {}).get("protected") or (element or {}).get("isPassword"))


def now():
    return datetime.now(timezone.utc).isoformat()


def app_name(value):
    """An app's process stem. Office apps answer to their friendly names too (11 Dec: a session granted "Microsoft
    Excel" listed no windows, because its process is EXCEL and the grant's name never matched it)."""
    stem = str(value or "").replace("\\", "/").split("/")[-1].casefold().removesuffix(".exe")
    return _OFFICE_STEMS().get(stem.removeprefix("microsoft "), stem)


@functools.lru_cache(maxsize=1)
def _OFFICE_STEMS():
    from .cua_office import APPS
    return {app.casefold().removeprefix("microsoft "): row[1].casefold().removesuffix(".exe") for app, row in APPS.items()}


def result(value):
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}], "structuredContent": value, "isError": False}


def refusal(code, hint):
    value = {"effect": "refused", "route": "accessibility", "error": {"code": code, "hint": hint}, "summary": hint}
    return {"content": [{"type": "text", "text": hint}], "structuredContent": value, "isError": True}


def no_session(exc):
    """Why no computer-use session could start, and what to do next."""
    if os.name != "nt":
        return refusal("unsupported", str(exc) + " " + NOT_HERE)
    from .cua_guard import WAITS
    if str(exc).startswith(WAITS):  # nothing is broken: the person closes one window
        return refusal("isolated_desktop_unavailable", str(exc) + " Tell the person which window it is, then call cua.state again.")
    return refusal("isolated_desktop_unavailable", str(exc) + ". Restore the private desktop and guard, then call cua.state. No owner-desktop fallback is allowed.")


def saved_object(path):
    """The JSON object saved in ``path``. A damaged file is set aside under a new name and computer use starts empty: no
    app is allowed by a file that cannot be read, and the sessions in it closed with the service that wrote it."""
    from .state_recovery import _read_patiently
    try:
        raw = _read_patiently(path)  # one that another program holds for a moment is asked for again
        value = {} if raw is None else json.loads(raw.decode("utf-8"))
        if isinstance(value, dict):
            return value
        problem = "not a JSON object"
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        problem = type(exc).__name__
    aside = path.with_name(path.name + ".damaged-" + time.strftime("%Y%m%d-%H%M%S"))
    try:
        os.replace(path, aside)
    except OSError:
        aside = path
    import logging
    logging.getLogger(__name__).warning("Computer use could not read %s (%s) and starts without it; the file is kept as %s", path.name, problem, aside.name)
    return {}


def recent_lines(path, most):
    """The end of a log, whole lines only. An older start than ``most`` bytes is let go on disk too: only the end is ever
    read, and the texts agents typed are in it."""
    with path.open("rb") as stream:
        skipped = max(0, path.stat().st_size - most)
        stream.seek(skipped)
        recent = stream.read()
    if skipped:
        recent = recent[recent.find(b"\n") + 1:]
        try:
            atomic_write_bytes(path, recent)
        except OSError:  # in use by another program: the next start tries again
            pass
    return recent


class CuaService:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.directory = self.root / ".neyvia/cua"
        # Profiles live under the service's own root, not the release folder: a release switch must not drop the
        # agent browser's sign-ins (16 Oct: every release moved them to releases/<stamp>/backend/.agent_control).
        self.native = NativeWorker(profile_root=os.environ.get("NEYVIA_CUA_PROFILE_ROOT") or self.directory)
        self._upstream = None
        self._driver_setup = {"state": "idle"}
        self.lock, self.action_lock = threading.RLock(), threading.RLock()
        self.sessions, self.frames, self.snapshots = {}, {}, {}
        self.app_permissions = {key: row for key, row in saved_object(self.directory / "app-permissions.json").items() if isinstance(row, dict)}
        self.displayed_frames = {}
        self._live = None
        self._live_controls = {}
        self._live_observing = {}  # (session, window) -> when a background observation for live frames last started
        self._live_observe_busy = set()  # (session, window) with a quiet observation still running
        self.replays = {}
        from .cua_adaptation import Adaptation
        self.adaptation = Adaptation(self)
        self.log, self.events = deque(maxlen=1000), deque(maxlen=2000)
        self.sequence = 0
        receipts = self.directory / "receipts.jsonl"
        if receipts.is_file():
            for line in recent_lines(receipts, RECEIPTS_BYTES).decode("utf-8", errors="replace").rstrip("\n").split("\n")[-1000:]:
                try:
                    row = _owner_named(json.loads(line))
                    existing = next((i for i, saved in enumerate(self.log) if saved.get("id") == row.get("id")), None)
                    if existing is None:
                        self.log.append(row)
                    else:
                        self.log[existing] = row
                    self.sequence = max(self.sequence, int(row.get("seq", 0)))
                except (ValueError, TypeError, AttributeError):
                    continue
        self.stopped = threading.Event()
        saved = saved_object(self.directory / "sessions.json").get("sessions")
        if saved:
            import psutil
            def whole(row):
                return (isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("status"), str)
                        and isinstance(row.get("allow"), list) and isinstance(row.get("approvals", []), list)
                        and all(isinstance(a, dict) and a.get("id") for a in row.get("approvals", [])))
            for s in [row for row in saved if whole(row)] if isinstance(saved, list) else []:
                reason = s.get("pausedReason") if _owner_named(s).get("control") == "owner" else None
                s.update(control="owner", pausedReason=reason or "backend_restarted", _lastUsed=time.monotonic())
                for approval in s.setdefault("approvals", []):
                    approval["expiresAt"] = None
                # Their inbox entries are already raised (attention.sqlite3); a later answer resolves them.
                s["_attentionRequests"] = {a["id"] for a in s["approvals"]}
                if s.get("openedFile") and s.get("status") != "ended":
                    # Open in Preview programs run in this service's job and close with it. A restored session whose
                    # program is gone came back "active" with no window, and Preview kept showing it (L9b).
                    try:
                        alive = psutil.Process(int(s.get("pid") or 0)).name().casefold() == str(s.get("program") or s["openedFile"].get("program") or "").casefold()
                    except (psutil.Error, ValueError):
                        alive = False
                    if not alive:
                        s.update(status="ended", pausedReason="program_closed")
                elif s.get("status") != "ended" and self.launched_gone(s):
                    # Apps the agent launched run in the service's job and closed with it. Restored, the session came
                    # back "active" with no window, listed as "Neyvia also has open: EXCEL" in every later chat, and,
                    # with no launch of its own left, took the next session's Excel as its own (12 Dec, L5a).
                    s.update(status="ended", pausedReason="program_closed")
                self.sessions[s["id"]] = s
        self.monitor = threading.Thread(target=self._monitor, name="cua-physical-takeover", daemon=True)
        self.monitor.start()
        atexit.register(self.shutdown)

    @property
    def upstream(self):
        with self.lock:
            if self._upstream is None:
                from .cua_upstream import UpstreamDriver
                self._upstream = UpstreamDriver(self.root, desktop=self.native.isolation())
            return self._upstream

    @property
    def live_frames(self):
        """One shared live picture per watched window (cua_live_frames), created on first use."""
        with self.lock:
            if self._live is None:
                from .cua_live_frames import LiveFrames
                self._live = LiveFrames(self)
            return self._live

    def shutdown(self):
        self.stopped.set()
        try:  # a service that stops cleanly closes agent Office the same way (its job would force-close it)
            self.quit_office([p for s in list(self.sessions.values()) for p in s.get("_processes") or []], wait=4.0)
        except Exception:  # noqa: BLE001
            pass
        if self._live:
            self._live.close()
        self.native.close()
        if self._upstream:
            self._upstream.close()

    def access(self, s):
        """This chat's screen-control access from saved provider state and the project choice (cua_policy), briefly cached:
        it is read on every receipt."""
        if s.get("_ephemeral"):
            return {"automatic": False, "source": "remote", "policy": None, "project": None, "permissionMode": None,
                    "scope": "agent-desktop", "externalActions": "existing-rules"}
        cached = s.get("_access")
        if cached and time.monotonic() - cached[0] < (60.0 if s.get("status") == "ended" else 2.0):  # an ended one can do nothing more
            return cached[1]
        from .cua_policy import access
        value = access(self.root, canonical_client(s.get("owner") or {}))
        s["_access"] = (time.monotonic(), value)
        return value

    def public(self, s):
        view = {k: v for k, v in s.items() if not k.startswith("_")}
        view["access"] = self.access(s)
        view["foregroundAvailable"] = False
        view["approvals"] = [shown_all({k: v for k, v in a.items() if not k.startswith("_")}) for a in s["approvals"]]
        return view

    def event(self, kind, s, data):
        with self.lock:
            self.sequence += 1
            e = {"cursor": self.sequence, "type": kind, "sessionId": s["id"], "data": data}
            self.events.append(e)
            return e

    def changed(self, s):
        from .neyvia_notify import cua_attention
        cua_attention(self.root, s)
        self.event("session", s, self.public(s))
        if not s.get("_ephemeral"):
            atomic_write_json(self.directory / "sessions.json", {"sessions": [self.public(row) for row in self.sessions.values() if not row.get("_ephemeral")]})

    def record(self, s, by, tool, args=None, outcome=None, *, status=None, text=None, element=None, window=None, started=None, preservation=None):
        with self.lock:
            row = {"id": "l-" + secrets.token_hex(8), "seq": self.sequence + 1, "sessionId": s["id"], "at": now(), "by": by,
                "who": (s.get("owner") or {}).get("app", "Agent") if by == "agent" else "The person" if by == "owner" else "Driver",
                "tool": tool, "windowId": int(window["windowId"]) if window else None,
                "app": window.get("processName") if window else None, "element": element,
                "args": {k: v[:500] if isinstance(v, str) else v for k, v in (args or {}).items() if k != "client"},
                "result": outcome, "status": status or ("refused" if (outcome or {}).get("effect") == "refused" else "ok"),
                "ms": round((time.perf_counter() - started) * 1000, 2) if started else 0,
                "captureId": (args or {}).get("capture_id"), "text": text or (outcome or {}).get("summary") or tool.replace("_", " ")}
            if by == "agent" and DECIDER.get() == "laya":
                row.update(by="laya", decidedBy="laya", who="LAYA", source="laya-drive", text="LAYA · " + row["text"])
            if preservation:
                row["preservation"] = preservation
            if s.get("_ephemeral"):
                # Remote control is live, not a transcript. Redact before either
                # the shared log or event queue can retain supplied/read-back text.
                row.update(by="remote" if by == "owner" else by, who="Remote owner" if by == "owner" else "Driver",
                           args={}, result={"effect": (outcome or {}).get("effect"), "route": (outcome or {}).get("route")},
                           element=None, text=tool.replace("_", " "))
            self.log.append(row)
            s["logSeq"] = row["seq"]
            if by in {"agent", "owner"} and tool in ACTIONS | {"launch_app"}:
                s["counts"][by] += 1
                s["lastActionAt"], s["_lastUsed"] = now(), time.monotonic()
            self.event("log", s, row)
            if not s.get("_ephemeral"):
                self.directory.mkdir(parents=True, exist_ok=True)
                with (self.directory / "receipts.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            return row

    def postchecked(self, session, effect, passed):
        """Attach the independent native check to the exact dispatched receipt."""
        output = effect.get("structuredContent", {})
        output["postcheck"] = {"status": "passed" if passed else "failed",
                               "reason": "Expected native state confirmed" if passed else "Expected native state was not confirmed"}
        with self.lock:
            row = next((r for r in reversed(self.log) if r["sessionId"] == session["id"] and r.get("result") is output), None)
            if row is None:
                return
            # Append the same id as an update: reload and live clients see the check too.
            with (self.directory / "receipts.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            self.event("postcheck", session, row)
            self.changed(session)

    def pause(self, s, reason):
        with self.lock:
            if s["status"] != "ended" and (s["control"] != "owner" or s.get("pausedReason") != reason):
                s.update(control="owner", pausedReason=reason)
                self.record(s, "driver", "control", text="Agent paused until Give back")
                self.changed(s)
                bus_for(self.root).emit("cua.paused", {"sessionId": s["id"], "reason": reason})

    def marker(self, fresh=True):
        status = self.native.request("status", timeout=8)
        guard = getattr(self.native, "guard", None)
        if guard is not None and getattr(self.native, "desktop", None) is not None:
            # fresh: wait for one more observation pass (after an action, for attribution). Otherwise the guard's state
            # now (cua_guard.peek): monitoring and before-baselines, where a stale view can only add a pause.
            observed = guard.check() if fresh or not hasattr(guard, "peek") else guard.peek()
            if not observed.get("ok") or not observed.get("input_hooks_installed"):
                from .cua_guard import waits_for
                raise RuntimeError(waits_for(observed) or "Attributed input-desktop guard unavailable; execution is paused")
            counters = {k: observed[k] for k in ("foreground_changes", "new_visible_windows",
                "injected_mouse_events", "injected_keyboard_events")}
            status.update(preservationObservable=True, attributedGuard=counters,
                unownedActivity=observed.get("unowned_activity", {}))
            # Injected input between two actions is another program on the person's desktop, like their own typing: it
            # pauses a session only when it falls within an action (preservation compares every counter).
            return status, [self.native.generation, counters["foreground_changes"], counters["new_visible_windows"]]
        if status.get("hooksReady") is not True:
            raise RuntimeError("Physical input hooks unavailable; execution is paused")
        status["preservationObservable"] = status.get("foregroundWindowId") not in {"0", 0, None}
        return status, [self.native.generation, status.get("inputGeneration")]

    @staticmethod
    def preservation(before, after):
        observable = before.get("preservationObservable", True) and after.get("preservationObservable", True)
        row = {"foregroundBefore": before["foregroundWindowId"], "foregroundAfter": after["foregroundWindowId"],
               "foregroundGenerationBefore": before.get("foregroundGeneration"),
               "foregroundGenerationAfter": after.get("foregroundGeneration"), "preservationObservable": observable,
               "foregroundPreserved": observable and before["foregroundWindowId"] == after["foregroundWindowId"]
                    and before.get("foregroundGeneration") == after.get("foregroundGeneration"),
               "cursorPreserved": observable and before["cursor"] == after["cursor"]}
        if "attributedGuard" in before and "attributedGuard" in after:
            deltas = {k: after["attributedGuard"][k] - v for k, v in before["attributedGuard"].items()}
            intact = observable and all(v == 0 for v in deltas.values())
            row.update(foregroundPreserved=intact, cursorPreserved=intact, policy="agent-attribution",
                attributedDeltas=deltas, unownedActivity=after.get("unownedActivity", {}))
        return row

    def permission_request(self, s, policy, executable):
        key = policy.get("appKey") or Path(executable).name.casefold()
        record = self.app_permissions.get(key)
        created = record is None
        if record is None:
            record = {"app": key, "executable": executable, "status": "pending", "at": now(),
                "approvalId": "a-" + secrets.token_hex(12), "sessionId": s["id"], "reason": policy["reason"]}
            self.app_permissions[key] = record
        if record["status"] == "pending" and not any(a["id"] == record["approvalId"] for a in s["approvals"]):
            for session in self.sessions.values():
                if session["id"] != s["id"] and any(a["id"] == record["approvalId"] for a in session["approvals"]):
                    session["approvals"] = [a for a in session["approvals"] if a["id"] != record["approvalId"]]
                    self.changed(session)
            record["sessionId"] = s["id"]
            s["approvals"].append({"id": record["approvalId"], "kind": "app_visibility", "app": key,
                "summary": "Allow " + shown(key) + " to open on your desktop? Background containment is unavailable.",
                "at": record["at"], "expiresAt": None, "_expires": float("inf"), "_decision": None})
            self.changed(s)
            if created:
                self.event("permission", s, record)
                bus_for(self.root).emit("cua.approval", {"sessionId": s["id"], "approvalId": record["approvalId"],
                    "kind": "app_visibility", "summary": s["approvals"][-1]["summary"]})
        atomic_write_json(self.directory / "app-permissions.json", self.app_permissions)
        return result({"effect": "needs-permission" if record["status"] == "pending" else "blocked", "app": key,
            "permissionRequired": record["status"] == "pending",
            "permissionStatus": record["status"], "approvalId": record["approvalId"], "launchPolicy": policy,
            "summary": "Background containment is unavailable; no visible launch was attempted."})

    def check_input(self, s, fresh=True):
        status, marker = self.marker(fresh)
        if marker != s.get("_inputMarker"):
            self.pause(s, "real_input")
        return status

    def _release_idle_driver(self):
        """With no session open for ten minutes, close the native driver: its input guard walked every process on
        the PC four times a second and its window hooks stayed installed for as long as the service ran, even when no
        agent had used the hidden desktop for hours (10 Dec). The next session opens it again (NativeWorker.isolation)."""
        if any(s["status"] in {"active", "pending"} for s in list(self.sessions.values())):
            self._idle_since = None
            return
        native = self.native
        if getattr(native, "guard", None) is None and getattr(native, "proc", None) is None:
            return
        if self._idle_since is None:
            self._idle_since = time.monotonic()
        elif time.monotonic() - self._idle_since > 600 and self.action_lock.acquire(blocking=False):
            try:
                with self.lock:
                    if not any(s["status"] in {"active", "pending"} for s in list(self.sessions.values())):
                        upstream, self._upstream = self._upstream, None  # it holds the desktop being closed
                        if upstream is not None:
                            upstream.close()
                        native.close()
                        self._idle_since = None
            finally:
                self.action_lock.release()

    def _monitor(self):
        self._idle_since = None
        while not self.stopped.wait(0.15):
            try:
                self._release_idle_driver()
            except Exception:  # noqa: BLE001 - an idle driver that cannot close now is retried on the next pass
                import logging
                logging.getLogger(__name__).warning("Idle native driver could not close", exc_info=True)
            if time.monotonic() - getattr(self, "_gone_checked", 0) > 5:
                self._gone_checked = time.monotonic()
                for s in [s for s in list(self.sessions.values()) if s["status"] == "active" and s.get("launched") and not s["approvals"]]:
                    try:
                        if self.launched_gone(s):
                            s["pausedReason"] = "program_closed"
                            self.end_session(s)
                    except Exception:  # noqa: BLE001 - retried on the next pass
                        continue
            active = [s for s in list(self.sessions.values()) if s["status"] == "active" and s["control"] == "agent"]
            for s in active:
                try:
                    self.check_input(s, fresh=False)  # every 0.15 s: a barrier here kept the guard thread busy
                    if not s["approvals"] and time.monotonic() - s.get("_lastUsed", time.monotonic()) > 1800:
                        s["pausedReason"] = "idle_timeout"
                        self.end_session(s)
                except Exception:
                    self.pause(s, "driver_unavailable")
            # A paused session (driver lost, service restarted, input seen) was never timed out, so they piled up
            # until the eight-session cap refused every chat's start_session (2 Dec: six days-old Edge sessions).
            # Paul's own Take over stays until Give back; other pauses end after two idle hours with nothing to answer.
            for s in [s for s in list(self.sessions.values()) if s["status"] == "active" and s["control"] == "owner"
                      and s.get("pausedReason") != "take_over" and not s["approvals"]
                      and time.monotonic() - s.get("_lastUsed", time.monotonic()) > 7200]:
                try:
                    s["pausedReason"] = "idle_timeout"
                    self.end_session(s)
                except Exception:  # noqa: BLE001 - a session that cannot end now is retried on the next pass
                    continue

    def windows(self):
        value = self.native.request("windows")
        return value if isinstance(value, list) else value.get("windows", [])

    def allowed(self, s, w):
        pins = s.get("_windowPins")
        if pins is not None:
            pin = pins.get(int(w["windowId"]))
            if not pin or any(w.get(k) != pin.get(k) for k in ("pid", "exe", "processStartTime")):
                return False
        grant = next((a for a in s["allow"] if app_name(a["app"]) == app_name(w["processName"])), None)
        if not (grant and (not grant.get("exe") or str(w.get("exe", "")).casefold() == grant["exe"].casefold())):
            return False
        # A program opened in Preview owns only its own windows: a second copy of the same app (an earlier session's
        # installer still running) showed up in the new session and took its clicks (L9c). When none of its process
        # tree is alive any more (a launcher that handed over to another process), the app's name decides, as before.
        tree = self.opened_tree(s)
        if tree:
            return int(w["pid"]) in tree
        # Apps the agent launched in this session run in the session's own nested job (cua_desktop): another session's
        # copy of the same app, or a window that was already on the agent desktop, is not this session's.
        launched = s.get("_processes")
        if launched and not s.get("_ephemeral"):
            return any(process.contains(int(w["pid"])) for process in launched)
        return True

    @staticmethod
    def launched_here(s, w):
        """True when the window belongs to a process this session launched itself (its own nested job)."""
        try:
            return any(process.contains(int(w["pid"])) for process in s.get("_processes") or [])
        except (TypeError, ValueError, KeyError):
            return False

    def document_folder(self, s):
        """The chat's own folder (its recorded working folder), else this session's folder under the service."""
        try:
            from .cua_policy import _chat_record
            folder = _chat_record(self.root, canonical_client(s.get("owner") or {})).get("workspaceRoot")
        except Exception:  # noqa: BLE001 - an unreadable chat record falls back to the session's own folder
            folder = None
        return Path(folder) if folder and Path(folder).is_dir() else self.directory / "documents" / s["id"]

    @staticmethod
    def launched_gone(s):
        """True when the session launched programs and none of them is running any more (checked by start time, so a
        reused PID never counts). A session that launched nothing is never 'gone' by this rule."""
        rows = s.get("launched") or []
        if not rows:
            return False
        import psutil
        for row in rows:
            try:
                if abs(psutil.Process(int(row["pid"])).create_time() - float(row.get("started") or 0)) < 1:
                    return False
            except (psutil.Error, ValueError, TypeError, KeyError):
                continue
        return True

    def opened_tree(self, s):
        """The live PIDs of the program Open in Preview started and every child it started (an installer's UI, a game's
        helper), each checked by its start time so a reused PID never counts. None when the session opened nothing."""
        root = s.get("pid")
        if not s.get("openedFile") or not root:
            return None
        cached = s.get("_tree")
        moment = time.monotonic()
        if cached and moment - cached[0] < 1.0:
            return set(cached[1])
        import psutil
        known = dict(cached[1]) if cached else {}
        try:
            process = psutil.Process(int(root))
            if abs(process.create_time() - float(s.get("pidStarted") or 0)) < 1:
                known[process.pid] = process.create_time()
                for child in process.children(recursive=True):
                    try:
                        known[child.pid] = child.create_time()
                    except psutil.Error:
                        pass
        except (psutil.Error, ValueError):
            pass
        alive = {}
        for pid, started in known.items():
            try:
                if abs(psutil.Process(pid).create_time() - started) < 1:
                    alive[pid] = started
            except psutil.Error:
                pass
        s["_tree"] = (moment, alive)
        return set(alive)

    def close_opened(self, s):
        """Ending a session that opened a program closes that program: its windows are asked to close, and whatever of its
        process tree is still running CLOSE_GRACE_S later is stopped. Before, End left it running on the hidden desktop (an
        installer and its UI child kept running under the service, and the next session of that app listed them)."""
        s.pop("_tree", None)
        tree = self.opened_tree(s)
        if not tree:
            return
        # Each process's main window only (its largest titled one): a close sent to Excel's hidden helper windows made it
        # answer "you can't close Excel, a dialog is open" and stay.
        main = {}
        for row in s.get("windows") or []:
            area = (row.get("bounds") or {}).get("width", 0) * (row.get("bounds") or {}).get("height", 0)
            if row.get("window_id") and row.get("title") and area > main.get(row["pid"], (0, 0))[1]:
                main[row["pid"]] = (int(row["window_id"]), area)
        windows = [hwnd for hwnd, _ in main.values()]

        def run():
            import psutil
            asked, refused = [], []
            try:  # every window of the tree before the close (the session lists fewer: no invisible twins or helpers)
                before = {int(w["windowId"]) for w in self.windows() if int(w.get("pid") or 0) in tree}
            except Exception:  # noqa: BLE001 - without it a question is not recognised, and the grace decides
                before = None
            desktop = getattr(self.native, "desktop", None)
            if os.name == "nt" and desktop is not None:
                # The hidden desktop's windows answer only a thread on that desktop (from elsewhere: WinError 1400).
                import ctypes
                post = ctypes.WinDLL("user32", use_last_error=True).PostMessageW
                try:
                    desktop.bind_thread()
                    for hwnd in windows:
                        # WM_CLOSE: the app's own close. Office stopped by force asks next time whether to open the
                        # document at all ("it caused a serious error"), so it gets time to quit cleanly.
                        if post(hwnd, 0x0010, 0, 0):
                            asked.append(hwnd)
                        else:
                            refused.append(ctypes.get_last_error())
                except Exception as exc:  # noqa: BLE001 - the stop below still ends the program
                    refused.append(str(exc)[:80])
                finally:
                    try:
                        desktop.restore_thread()
                    except Exception:  # noqa: BLE001
                        pass
            processes = []
            for pid in tree:
                try:
                    processes.append(psutil.Process(pid))
                except psutil.Error:
                    pass
            answers, question, offered = [], None, None
            deadline = time.monotonic() + (CLOSE_GRACE_S if asked else 0.5)
            alive = processes
            while alive and time.monotonic() < deadline:
                _, alive = psutil.wait_procs(alive, timeout=0.4)
                if not alive or not asked or before is None:
                    continue
                # The app answered the close with a question (a save prompt, Office's recovery question, an installer's
                # "really cancel?"): a new window of its own process tree. Each one is answered in turn, or the app stops.
                try:
                    dialog = next((w for w in self.windows() if int(w.get("pid") or 0) in tree and w.get("title")
                                   and int(w["windowId"]) not in before), None)
                    if dialog is None:
                        continue
                    before.add(int(dialog["windowId"]))
                    question, offered = dialog["title"], None
                    answer = self.answer_on_close(dialog)
                    offered = answer.get("offered")
                    if not answer.get("pressed"):
                        break  # nothing to answer that loses only what End promises: stop it now, not after the grace
                    answers.append(answer["pressed"])
                    question = None
                    deadline = max(deadline, time.monotonic() + 5)
                except Exception as exc:  # noqa: BLE001 - the stop below still ends the program
                    question = f"{question or 'a window'} (not answered: {type(exc).__name__}: {str(exc)[:100]})"
                    break
            for process in alive:
                try:
                    process.kill()
                except psutil.Error:
                    pass
            program = s["openedFile"].get("program") or "the program"
            said = f' it asked "{question}"' + (f" ({offered})" if offered else "") if question else ""
            replied = f'answered {", then ".join(answers)}' if answers else ""
            if not alive:
                how = f" ({replied})" if answers else " (it closed itself)" if asked else ""
            elif not asked:
                how = f" (stopped; close not delivered: {refused[:2]})"
            elif question:
                how = f" (stopped at once:{' ' + replied + ';' if answers else ''}{said}, which End does not answer)"
            else:
                how = f" (stopped after {CLOSE_GRACE_S:g} s{'; ' + replied if answers else ''})"
            self.record(s, "owner", "end_session", {}, {"summary": f"Closed {program}{how}"}, status="ok")

        threading.Thread(target=run, name=f"cua-close-opened:{s['id']}", daemon=True).start()

    def answer_on_close(self, dialog):
        """The question an app asks when End closes it, answered only where the answer loses nothing beyond what End
        promises: a save prompt gets its "don't save" button; Office's recovery question ("show the recovered files next
        time?") gets OK only with "keep them" chosen and confirmed (Office's own choice there deletes them). Anything else
        is left unanswered, and the caller stops the app.
        Returns {"pressed": what was pressed, "offered": the dialog's buttons}."""
        window = str(dialog["windowId"])
        for attempt in range(3):  # a new window's first read gets 0.3 s; Office's dialogs need more, learned per try
            if attempt:
                time.sleep(1.05)  # the worker answers from Win32 alone for 1 s after a timed-out read
            nodes = self.native.request("inspect", {"windowId": window, "maxDepth": 8, "maxNodes": 400})["tree"]
            if any(str(e.get("role")).casefold() == "button" and e.get("name") for e in nodes):
                break
        clean = lambda e: str(e.get("name") or "").replace("&", "").replace("\u2019", "'").strip()
        buttons = [e for e in nodes if str(e.get("role")).casefold() == "button" and clean(e)]
        names = {clean(e).casefold() for e in buttons}
        offered = " / ".join(clean(e) for e in buttons[:4]) or f"no buttons read in {len(nodes)} nodes"
        press = lambda e, action="click", **more: self.native.request("action", {"windowId": window, "elementId": e["id"], "action": action,
                                                                                "expectedName": e["name"], **more})
        words = " ".join(clean(e).casefold() for e in nodes if str(e.get("role")).casefold() == "text")
        radios = [e for e in nodes if str(e.get("role")).casefold() == "radiobutton"]
        ok = next((e for e in buttons if clean(e).casefold() == "ok"), None)
        if radios:
            offered += "; chosen: " + (", ".join(clean(e)[:60] for e in radios if e.get("selected")) or "none readable")
        if ok and radios and ("récupér" in words or "recover" in words):
            keep = next((e for e in radios if clean(e).casefold().startswith(("oui", "yes"))), None)
            # Office's own choice here is "delete them": End chooses "keep them" first and presses OK only when that
            # choice is confirmed by its read-back (unconfirmed, the worker refuses the OK and the app is stopped instead).
            if keep is None:
                return {"offered": offered}
            if not keep.get("selected"):
                press(keep, "select", expect=[{"selector": {"id": keep["id"]}, "selected_equals": True}])
            press(ok)
            return {"pressed": f'OK to "{dialog["title"]}" (recovered files kept)', "offered": offered}
        choice = next((e for e in buttons if clean(e).casefold() in DONT_SAVE), None)
        # "No" means "don't save" only when the question is about saving; to "really cancel?" it keeps the app running.
        if choice and clean(choice).casefold() in {"no", "non"} and not ("enregistr" in words or "save" in words or names & {"save", "enregistrer"}):
            choice = None
        if not choice:
            return {"offered": offered}
        press(choice)
        return {"pressed": f'"{clean(choice)}" to "{dialog["title"]}"', "offered": offered}

    def grant(self, s, app):
        normalized = app_name(app)
        if not normalized or normalized in {"neyvia", "neyvia-next", "cua-driver", "cua-driver-uia"}:
            raise ValueError("Choose an explicit target app outside Neyvia and the driver")
        existing = next((w for w in self.windows() if app_name(w["processName"]) == normalized), None)
        s["allow"] = [a for a in s["allow"] if app_name(a["app"]) != normalized]
        s["allow"].append({"app": str(app), "name": normalized, "by": "owner", **({"exe": existing["exe"]} if existing and existing.get("exe") else {})})

    def refresh(self, s):
        rows = [{"window_id": int(w["windowId"]), "pid": w["pid"], "app_name": w["processName"], "process": w["processName"] + ".exe",
                 "title": w["title"], "bounds": w["bounds"], "is_on_screen": not w.get("minimized"), "minimized": bool(w.get("minimized")),
                 "allowed": True, "manual": None, "frame": self.frames.get((s["id"], str(w["windowId"])), {}).get("metadata")}
                for w in self.windows() if self.allowed(s, w)]
        if rows != s["windows"]:
            with self.lock:
                s["windows"] = rows
                # An app's untitled helper windows (Office keeps two) are not what anyone wants to see first: the
                # default is its largest titled window, and an untitled default gives way once a titled one appears.
                best = max(rows, key=lambda r: (bool(r["title"]), (r.get("bounds") or {}).get("width", 0) * (r.get("bounds") or {}).get("height", 0)), default=None)
                current = next((r for r in rows if r["window_id"] == s.get("focusWindow")), None)
                if best is not None and (current is None or (not current["title"] and best["title"])):
                    s["focusWindow"] = best["window_id"]
                self.changed(s)
        return rows

    def new_session(self, apps, client, *, pending=False, ephemeral=False):
        if not client.get("title") and client.get("chatId") not in {None, "", "native", "owner-preview"}:
            # The pane names the chat a session belongs to; native chats sent no title, so every agent session read
            # "Not tied to a chat" though its chat started it (12 Dec, L5a).
            client = {**client, "title": self.chat_title(client)}
        with self.lock:
            if len([s for s in self.sessions.values() if s["status"] != "ended"]) >= 8:
                raise ValueError("End an existing native session first")
            s = {"id": "s-" + secrets.token_hex(12), "owner": client, "status": "pending" if pending else "active", "control": "owner" if pending else "agent",
                 "pausedReason": None, "foreground": False, "allow": [], "windows": [], "focusWindow": None, "approvals": [],
                 "counts": {"agent": 0, "owner": 0}, "startedAt": now(), "lastActionAt": None, "logSeq": 0, "_lastUsed": time.monotonic(), "_ephemeral": ephemeral}
            for app in apps:
                self.grant(s, app)
            _, s["_inputMarker"] = self.marker()
            self.sessions[s["id"]] = s
            self.refresh(s)
            self.changed(s)
            return s

    def chat_title(self, client):
        try:
            from .cua_policy import _chat_record
            record = _chat_record(self.root, canonical_client(client))
        except Exception:  # noqa: BLE001
            record = {}
        text = " ".join(str(record.get("title") or record.get("taskText") or "").split())
        return (text[:57].rstrip() + "…" if len(text) > 58 else text) or "This chat"

    def session(self, args, client=None):
        identity = args.get("sessionId") or args.get("session")
        if isinstance(identity, dict):
            identity = identity.get("id")
        s = self.sessions.get(str(identity)) if identity else next((row for row in reversed(list(self.sessions.values())) if row["status"] != "ended"
            and (not client or canonical_client(row.get("owner") or {}).get("chatId") == canonical_client(client).get("chatId"))), None)
        if not s:
            raise ValueError("session_pending")
        if client and any(canonical_client(s.get("owner") or {}).get(k) != canonical_client(client).get(k) for k in ("chatId", "app")):
            raise ValueError("session_pending")
        return s

    def target(self, s, args):
        if s["status"] != "active":
            raise ValueError("session_ended" if s["status"] == "ended" else "approval_pending")
        t = args.get("target") or {}
        identity, pid, token = args.get("window_id", args.get("windowId", t.get("window_id"))), args.get("pid", t.get("pid")), args.get("element_token")
        resolver = s.get("_resolveTarget")
        if resolver and identity is not None:
            choices = [resolver(identity)]
            if pid is not None and int(choices[0]["pid"]) != int(pid):
                choices = []
        elif token and identity is None:
            choices = [v["window"] for (sid, _), v in self.snapshots.items() if sid == s["id"] and any(e.get("element_token") == token for e in v["data"].get("elements", []))]
        elif identity is not None:
            current_window = self.native.request("window", {"windowId": str(identity)})
            choices = [current_window] if pid is None or int(current_window["pid"]) == int(pid) else []
        else:
            choices = [w for w in self.windows() if (identity is None or str(w["windowId"]) == str(identity)) and (pid is None or int(w["pid"]) == int(pid))]
        if len(choices) != 1:
            raise ValueError("ambiguous_window_target" if choices else "window_target_not_found")
        w = choices[0]
        current = w if identity is not None else resolver(w["windowId"]) if resolver else self.native.request("window", {"windowId": str(w["windowId"])})
        if not current or any(current.get(k) != w.get(k) for k in ("pid", "processStartTime")):
            raise ValueError("window_target_not_found")
        # A project path or document title is not the executable's identity.
        # Keep host/driver protection independent of mutable window text.
        protected = {"neyvia", "neyvia-next", "cua-driver", "cua-driver-uia"}
        if not self.allowed(s, current) or any(app_name(current.get(k)) in protected for k in ("exe", "processName")):
            raise ValueError("app_not_allowed")
        if s.get("_targetGuard"):
            s["_targetGuard"](current)
        return current

    def snapshot(self, s, w, *, image=True, elements=True, max_elements=256):
        # Hover/stream observations must not replace the admitted token while
        # preview input is resolving and dispatching its fresh target.
        from .cua_adaptation import QUIET
        if QUIET.get() or not elements:
            # The pane's background observation, and any picture-only capture (agent view, frame fetch), reads without
            # the action lock and takes it only to store: the agent's actions waited up to 1.1 s behind these reads (L9c).
            # A picture-only read never replaces the admitted element token.
            began = time.monotonic()
            value = self.read_window(s, w, image, elements, max_elements)
            with self.action_lock:
                return self._snapshot(s, w, image=image, elements=elements, max_elements=max_elements, value=value, began=began)
        with self.action_lock:
            return self._snapshot(s, w, image=image, elements=elements, max_elements=max_elements)

    def openai_sees(self, s):
        """Whether a picture of this chat's windows may go to OpenAI without anybody asking for it: only a Codex chat's,
        and not one with a model on this PC or while everything is kept here (chat_sharing)."""
        from .chat_sharing import last_look
        return canonical_client(s.get("owner") or {}).get("app") == "codex" and not last_look(self.root, "openai")

    def read_window(self, s, w, image, elements, max_elements):
        """The window's controls and picture. One with no usable controls is also read from its picture: on this PC, or in
        a Codex chat by Codex, which sees the chat's windows already. No other chat's windows go to OpenAI by themselves."""
        if s.get("_snapshot"):
            return s["_snapshot"](w, image, elements)
        from .cua_adaptation import LOCAL_VISUAL
        here = LOCAL_VISUAL.set(LOCAL_VISUAL.get() or (not self.openai_sees(s) and "spaced"))
        try:
            return self.adaptation.snapshot(w, image, elements, max_elements)
        finally:
            LOCAL_VISUAL.reset(here)

    def live_picture(self, window, after, wait=0.25):
        """The watched live feed's newest picture of ``window`` taken after ``after``, or None (cua_live_frames)."""
        live = self._live
        if live is None:
            return None
        hwnd = str(int(window["windowId"]))
        for (_, key), feed in list(getattr(live, "feeds", {}).items()):
            if key == hwnd and not feed.stopped.is_set() and feed.viewers() > 0 and all(
                    feed.window.get(k) == window.get(k) for k in ("pid", "processStartTime")):
                return feed.latest_picture(after, wait)
        return None

    def _snapshot(self, s, w, *, image=True, elements=True, max_elements=256, value=None, began=None):
        began = time.monotonic() if began is None else began
        if value is None:
            value = self.read_window(s, w, image, elements, max_elements)
        live_pixel = value.pop("_livePixel", None)
        data = value.get("structuredContent") or {}
        if not value.get("isError"):
            # Both UIA and Win32 observations retain the admitted process identity.
            data.update(pid=int(w["pid"]), window_id=int(w["windowId"]))
            value["structuredContent"] = data
        if not value.get("isError") and elements:
            key = (s["id"], str(w["windowId"]))
            prior = self.snapshots.get(key)
            from .cua_adaptation import QUIET
            # A background read that ran out of time (part of the tree) never replaces a complete, recent read of the
            # same window: the agent may be about to act on a control only the complete read has.
            keep_prior = (QUIET.get() and data.get("elements_complete") is False and prior
                          and prior["data"].get("elements_complete", True) is not False
                          and prior.get("window", {}).get("bounds") == w.get("bounds") and time.monotonic() - prior["at"] < 60)
            if not keep_prior:
                self.snapshots[key] = {"window": w, "data": data, "at": time.monotonic(), "began": began}
        for b in value.get("content", []):
            if b.get("type") == "image":
                from PIL import Image
                raw = base64.b64decode(b["data"], validate=True)
                picture = Image.open(io.BytesIO(raw)); picture.load()
                if max(picture.size) > 1600:
                    raise ValueError("Capture exceeds1600px preview bound")
                from .cua_live_frames import picture_digest
                key, sha = (s["id"], str(w["windowId"])), hashlib.sha256(raw).hexdigest()
                # The same pixels in a live preview frame (JPEG) share this digest: the owner's click admission compares it.
                pixel = live_pixel or picture_digest(picture)
                old = self.frames.get(key)
                meta = {"seq": self.sequence + 1, "windowId": int(w["windowId"]), "captureId": data.get("capture_id") or data.get("snapshot_id"),
                        "width": picture.width, "height": picture.height, "scale": data.get("screenshot_scale", 1), "at": now(), "unavailable": None}
                frame = {"raw": raw, "metadata": meta, "sha256": sha, "pixelSha": pixel, "mimeType": b.get("mimeType", "image/png")}
                if not s.get("_ephemeral"):
                    path = self.directory / "frames" / (s["id"] + "-" + str(w["windowId"]) + ".png")
                    path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(raw)
                    frame["path"] = str(path)
                self.frames[key] = frame
                if not old or old.get("sha256") != sha:
                    self.event("frame", s, meta)
                else:
                    meta["seq"] = old["metadata"]["seq"]
                    meta["captureId"] = old["metadata"]["captureId"]
                    data["capture_id"] = meta["captureId"]
                    if s.get("_ephemeral"):
                        # A fresh safe UIA observation may accompany identical
                        # pixels. Keep projection and displayed-frame binding
                        # coherent for T16's exact preview-coordinate admission.
                        data["capture_id"] = meta["captureId"]
                        data["snapshot_id"] = meta["captureId"]
                cached = self.snapshots.get(key, {})
                projection = data if elements else cached.get("data", {}) if all(
                    cached.get("window", {}).get(k) == w.get(k) for k in ("pid", "processStartTime", "bounds")) else {}
                projected_controls = []
                for e in projection.get("elements", []):
                    if e.get("visualId"):
                        continue
                    control = {k: e.get(k) for k in ("nativeId", "nativeHandle", "label", "role", "className", "screenshot_frame", "enabled", "protected", "actions")}
                    bounds = e.get("frame") or {}
                    if not control["screenshot_frame"] and all(k in bounds for k in ("x", "y", "width", "height")):
                        scale = meta["scale"]
                        control["screenshot_frame"] = {"x": (bounds["x"] - w["bounds"]["x"]) * scale,
                            "y": (bounds["y"] - w["bounds"]["y"]) * scale,
                            "w": bounds["width"] * scale, "h": bounds["height"] * scale}
                    projected_controls.append(control)
                admitted = {"metadata": dict(meta), "sha256": sha, "pixelSha": pixel, "raw": raw, "mimeType": frame["mimeType"], "at": time.monotonic(), "admittedAt": time.monotonic(),
                            "window": {k: w.get(k) for k in ("pid", "processStartTime", "bounds")},
                            "controls": projected_controls}
                history = self.displayed_frames.setdefault(key, deque(maxlen=DISPLAYED_FRAMES))
                # A deadline may produce only part of the same rendered
                # window. Retain already observed controls for identical
                # pixels and identity; the action still resolves and validates
                # the chosen native control afresh before dispatch.
                matching = [row for row in history if not row.get("live") and row["sha256"] == sha and row["window"] == admitted["window"]]
                controls = {str(e.get("nativeHandle") or e["nativeId"]): e
                            for row in matching for e in row["controls"]}
                for e in admitted["controls"]:
                    identity = str(e.get("nativeHandle") or e["nativeId"])
                    previous = controls.get(identity)
                    # An image-only observation may use a cached projection
                    # without screenshot-relative bounds. It cannot erase
                    # geometry already proved for these exact pixels and HWND.
                    if previous and not e.get("screenshot_frame"):
                        e = {**e, "screenshot_frame": previous.get("screenshot_frame")}
                    controls[identity] = e
                admitted["controls"] = list(controls.values())
                for row in matching:
                    row["controls"] = admitted["controls"]
                if not history or history[-1].get("live") or history[-1]["metadata"]["captureId"] != meta["captureId"]:
                    history.append(admitted)
                else:
                    # Identical rendered pixels may acquire a more complete
                    # native projection after provider warmup. Bind that fresh
                    # observation to the same displayed frame, rather than
                    # permanently retaining its first partial control list.
                    history[-1].update(admitted)
                break
        if elements and not s.get("_ephemeral") and not value.get("isError"):
            data["manual"] = self.adaptation.draft(w, data)
        if not image:
            value["content"] = [b for b in value.get("content", []) if b.get("type") != "image"]
        return value

    def admit_live_frame(self, s, w, meta, sha, pixel):
        """Admit a live preview frame (cua_live_frames) for the owner's clicks, like a driver capture: its exact pixels
        (``pixel``, shared with a driver capture of the same picture) and the controls last observed in that window."""
        key = (s["id"], str(w["windowId"]))
        identity = {k: w.get(k) for k in ("pid", "processStartTime", "bounds")}
        with self.lock:
            cached = self.snapshots.get(key) or {}
            observed = bool(cached) and all(cached.get("window", {}).get(k) == identity[k] for k in identity)
            # A UI Automation read that ran out of time returns part of the tree (elements_complete false).
            complete = observed and cached.get("data", {}).get("elements_complete", True) is not False
            # A window whose UI Automation read never completes in time (Excel on the hidden desktop) is read again
            # every LIVE_PARTIAL_S, not on every changing frame: each read holds the action lock the agent needs.
            age = time.monotonic() - cached.get("at", 0)
            stale = not observed or age > (LIVE_REFRESH_S if complete else LIVE_PARTIAL_S)
            if stale and key not in self._live_observe_busy and time.monotonic() - self._live_observing.get(key, -LIVE_OBSERVE_S) >= LIVE_OBSERVE_S:
                # No recent, complete observation of this window as it is now (a fresh feed, the window moved, a partial
                # read, or the picture kept changing since): take one in the background, so the frames that follow carry
                # its current controls and a click on a changing window can be re-resolved instead of refused.
                self._live_observing[key] = time.monotonic()
                self._live_observe_busy.add(key)  # one quiet observation per window at a time, never a queue of them
                threading.Thread(target=self._observe_quietly, args=(s, dict(w)), name="cua-live-observe", daemon=True).start()
            saved = self._live_controls.get(key)
            if saved and saved[2] != identity:
                saved = self._live_controls[key] = None
            if observed:
                # One projection per observation and scale, shared by every live frame that follows it. A partial
                # observation does not replace a complete one of the same window as it is now.
                stamp = (id(cached.get("data")), cached.get("at"), meta["scale"])
                if (not saved or saved[0] != stamp) and (complete or not saved or not saved[3]):
                    projected = []
                    for e in cached.get("data", {}).get("elements", []):
                        if e.get("visualId"):
                            continue
                        control = {k: e.get(k) for k in ("nativeId", "nativeHandle", "label", "role", "className", "screenshot_frame", "enabled", "protected", "actions")}
                        bounds = e.get("frame") or {}
                        if not control["screenshot_frame"] and all(k in bounds for k in ("x", "y", "width", "height")):
                            scale = meta["scale"]
                            control["screenshot_frame"] = {"x": (bounds["x"] - w["bounds"]["x"]) * scale, "y": (bounds["y"] - w["bounds"]["y"]) * scale,
                                                           "w": bounds["width"] * scale, "h": bounds["height"] * scale}
                        projected.append(control)
                    saved = self._live_controls[key] = (stamp, projected, identity, complete)
            controls = saved[1] if saved else []
            history = self.displayed_frames.setdefault(key, deque(maxlen=DISPLAYED_FRAMES))
            history.append({"metadata": dict(meta), "sha256": sha, "pixelSha": pixel, "mimeType": "image/jpeg", "at": time.monotonic(),
                            "admittedAt": time.monotonic(), "window": identity, "controls": controls, "live": True})

    def _hold_live(self, s, window_id):
        """The owner's input on a live preview is being resolved: the window's feed eases off its capture and no
        background observation starts meanwhile, so the app answers the click's own observation and action first."""
        feed = self._live.get(s["id"], window_id) if self._live else None
        if feed is not None:
            feed.hold_for_input()
            self._live_observing[(s["id"], str(window_id))] = time.monotonic()
        return feed

    def _observe_quietly(self, s, w):
        from .cua_adaptation import QUIET
        key = (s["id"], str(w["windowId"]))
        quiet = QUIET.set(True)
        try:
            self.snapshot(s, self.target(s, {"windowId": w["windowId"]}), image=False)
        except Exception:
            pass  # the next frame without a matching observation asks again
        finally:
            QUIET.reset(quiet)
            with self.lock:
                self._live_observe_busy.discard(key)

    def touch_live_frame(self, key, capture_id):
        """An unchanged live picture is still what the owner sees: keep it admitted (owner_point accepts 60 s)."""
        with self.lock:
            row = next((r for r in reversed(self.displayed_frames.get(key, [])) if r["metadata"].get("captureId") == capture_id), None)
            if row is not None:
                row["at"] = time.monotonic()

    def state(self, args, agent=False):
        # A tripped input guard blocks the agent's actions, not Paul's view: the live previews, sessions and Take
        # control keep answering, and the guard's own error is reported in place of a 503 for the whole pane.
        blocked = None
        try:
            desk = {"available": True, **self.native.request("agentDesktop")}
        except (RuntimeError, OSError, ValueError) as exc:
            desk = {"available": False, "ok": False, "isolation": "unavailable", "reason": str(exc)[:300], "error": str(exc)[:300],
                    "nextStep": "Restore the private Windows desktop and its input guard, then call cua.state again. Owner-desktop capture and input are refused."
                    if os.name == "nt" else NOT_HERE}
        # agentDesktop reports agent readiness (no owner-desktop fallback); a tripped guard still refreshes Paul's view.
        for s in list(self.sessions.values()):
            if s["status"] != "ended":
                try:
                    self.refresh(s)
                except RuntimeError as exc:
                    if "zero_disturbance_guard_failed" not in str(exc):
                        raise
                    blocked = str(exc)[:300]
        from .cua_upstream import runtime_status
        if blocked and isinstance(desk, dict):
            desk = {**desk, "blocked": blocked}
        tripped = blocked or (desk.get("reason") if isinstance(desk, dict) and "guard" in str(desk.get("reason") or "") else None)
        guard = getattr(self.native, "guard", None)
        waiting = ""
        if hasattr(guard, "peek"):
            from .cua_guard import waits_for
            waiting = waits_for(guard.peek())
        if waiting:
            # Nothing tripped: computer use goes on once that window is closed, without a restart.
            desk = {**desk, "nextStep": waiting, "guard": {"tripped": False, "waiting": True, "cause": waiting}}
        elif tripped and isinstance(desk, dict):
            # 1 Dec: an agent found the private desktop unavailable (the guard had tripped earlier) and nothing
            # said how to get it back. The trip is sticky by design: it stays until Neyvia's service starts again.
            desk = {**desk, "guard": {"tripped": True, "cause": tripped,
                                      "reArm": "The input guard re-arms only when Neyvia's service restarts (by quitting and "
                                               "reopening Neyvia). Agents cannot clear it. Until then, work without computer use or ask the person "
                                               "to restart it; previews and Take control still answer."}}
        value = {"driver": {**runtime_status(), "name": "cua-driver (MIT Windows)", "version": "0.32.0", "platform": "windows", "install": dict(self._driver_setup)},
                 "agentDesktop": desk,
                 "livePreview": self._live.status() if self._live else [],
                 "takeOver": self._take_over_status(),
                 "session": self.public(self.sessions[args["sessionId"]]) if args.get("sessionId") in self.sessions else None,
                 # An agent gets open sessions only: ended ones piled up into a long dump (1 Dec); a sessionId still
                 # reads an ended one. Paul's Preview pane keeps every session (it shows an ended one's History).
                 "sessions": [self.public(s) for s in self.sessions.values()
                              if (s["id"] == args["sessionId"] if args.get("sessionId") else not agent or s["status"] != "ended")],
                 "endedSessions": sum(1 for s in self.sessions.values() if s["status"] == "ended")}
        # The guard receipt keys process births by integer PID. A tool receipt
        # must equal its durable JSON copy, so return the JSON form itself.
        return json.loads(json.dumps(value, ensure_ascii=False))

    def _take_over_status(self):
        """Open Take control live views (live_app relays keyed app:<session>:<hwnd>) and how current each picture is:
        the relay's fps/viewers plus the window's frameAgeMs and Paul's last input-to-picture time (inputToFrameMs)."""
        from . import live_view
        rows = []
        for s in list(self.sessions.values()):
            # Sessions keep no window list (windows are read live), so look the relays up by key.
            for key in live_view.open_keys(f"app:{s['id']}:"):
                relay = live_view.get(key)
                if relay is None:
                    continue
                hwnd = int(key.rsplit(":", 1)[1])
                status = relay.status()
                source = getattr(relay, "source", None)
                fresh = source.freshness() if source is not None and hasattr(source, "freshness") else {}
                rows.append({"sessionId": s["id"], "windowId": hwnd, "viewers": status["viewers"], "fps": status["fps"],
                             "relayFrameAgeMs": status.get("frameAgeMs"), **fresh})
        return rows

    def activate_session(self, s):
        _, s["_inputMarker"] = self.marker()
        s["status"] = "active"
        if s.get("pausedReason") in {None, "backend_restarted"}:
            s.update(control="agent", pausedReason=None)

    def approval(self, s, kind, summary, *, agreed=None, **fields):
        """Decide at once or queue the request once and return "pending" promptly (#206). The request waits in the owner's
        inbox and the Preview pane, survives a restart and never expires; a transport timeout never decides for the owner.
        Returns allow, deny, pending or cancelled. ``agreed``: what the window said when it was asked (browser_owner_steps._agreed);
        an Allow covers only that."""
        key = hashlib.sha256(json.dumps({"kind": kind, **fields}, sort_keys=True, default=str).encode()).hexdigest()
        summary = shown(summary)  # names of apps and controls are their maker's words
        with self.lock:
            if s["status"] == "ended":
                return "cancelled"
            for decided in s.setdefault("approvalDecisions", []):
                if decided.get("requestKey") == key:
                    # The owner answered this exact request: the retry uses that answer once.
                    s["approvalDecisions"].remove(decided)
                    self.changed(s)
                    said = decided.get("agreed") or {}
                    if agreed and decided["decision"] == "allow" and (
                            said.get("card") != agreed["card"] or decided.get("moved") and (not said.get("all") or said["all"] != agreed["all"])):
                        summary += " (the window may say something else since you allowed this, so you are asked again)"
                        break
                    return decided["decision"]
            policy = self.access(s)
            ask_first = policy.get("asksFirst") or policy.get("source") == "project" and policy.get("policy") == "ask_each_time"
            if fields.get("external"):
                automatic, source = False, None
            elif kind in AUTO_ALLOW and not ask_first:
                # Starting a session or adding an app runs hidden on the agent desktop: no click from Paul needed.
                automatic, source = True, policy.get("source") if policy.get("automatic") else "agent-desktop"
            else:
                automatic, source = kind == "action" and policy.get("automatic") and not s.get("_ephemeral"), policy.get("source")
            if automatic:
                if kind in AUTO_ALLOW and fields.get("app"):
                    try:
                        self.grant(s, fields["app"])
                    except ValueError:            # Neyvia itself or the driver: never a target
                        return "deny"
                if kind == "session" and s["status"] == "pending":
                    self.activate_session(s)
                for pending in list(s["approvals"]):
                    if pending.get("requestKey") == key:
                        s["approvals"].remove(pending)
                        self._history(s, {**pending, "decision": "allow", "source": source})
                self.record(s, "driver", "auto_approved", {"kind": kind, "source": source, "policy": policy.get("policy")},
                            text=summary.rstrip("?") + ": allowed automatically (" + str(source) + ")")
                self.changed(s)
                return "allow"
            for waiting in [a for a in s["approvals"] if a.get("requestKey") == key]:
                if not agreed or (waiting.get("agreed") or {}).get("card") == agreed["card"]:
                    return "pending"
                s["approvals"].remove(waiting)  # it shows what the window no longer says
                self._history(s, {**waiting, "decision": "cancelled"})
            a = {"id": "a-" + secrets.token_hex(12), "kind": kind, "summary": summary, "tool": None, "app": None, "element": None,
                 "at": now(), "expiresAt": None, "requestKey": key, **({"agreed": agreed} if agreed else {}), **fields}
            s["approvals"].append(a)
            self.record(s, "driver", "approval", status="pending_approval", text=summary)
            self.changed(s)
            bus_for(self.root).emit("cua.approval", {"sessionId": s["id"], "approvalId": a["id"], "kind": kind, "summary": summary})
        return "pending"

    @staticmethod
    def _history(s, row):
        s["approvalHistory"] = [*s.get("approvalHistory", []), row][-50:]

    def end_session(self, s):
        """End: cancel its pending requests, stop its live feeds, close what Open in Preview started and the apps this
        session launched (their own nested jobs; another session's apps are untouched)."""
        with self.action_lock, self.lock:
            pending = list(s["approvals"])
            for a in pending:
                self._history(s, {**a, "decision": "cancelled"})
            s.update(status="ended", control="owner", approvals=[], approvalDecisions=[])
            if self._live:
                self._live.stop_session(s["id"])
            self.changed(s)
            self.forget(s)
            processes = s.pop("_processes", [])
        self.close_opened(s)
        kept = self.quit_office(processes)
        for process in processes:
            try:
                if process.poll() is not None:
                    continue
                process.terminate()
                process.wait(3)
            except Exception:  # noqa: BLE001 - the desktop's own job still ends it when the service stops
                pass
            finally:
                process.close_handle()
        return kept

    def forget(self, s):
        """Let go of an ended session's pictures and readings: nothing can look at or act on its windows any more."""
        for kept in (self.displayed_frames, self.frames, self.snapshots, self._live_controls, self._live_observing,
                     getattr(self, "laya_tasks", {})):
            for key in [key for key in list(kept) if key[0] == s["id"]]:
                kept.pop(key, None)

    def may_save(self, s):
        """Whether closing the session's Office may write the person's own files: the chat changes files without asking,
        and the person said no to no save in this session."""
        def save(row):
            args = row["binding"].get("args") or {} if isinstance(row.get("binding"), dict) else {}
            keys = " ".join(str(args.get(k) or "") for k in ("keys", "modifier", "modifiers", "key"))
            return bool(SAVES.search(str((row.get("element") or {}).get("label") or "")) or SAVE_KEYS.search(keys))
        return bool(self.access(s).get("automatic")) and not any(
            row.get("decision") == "denied" and save(row) for row in s.get("approvalHistory", []))

    def quit_office(self, processes, wait=8.0):
        """Excel and Word the session launched close through their own Quit before any force-close (cua_sheet), so an
        agent's documents never land in the owner's Document Recovery list. Returns the person's documents whose unsaved
        changes were kept in a copy instead, [{"document", "copy"}]."""
        desktop = getattr(self.native, "desktop", None)
        kept = []
        for process in processes:
            try:
                import psutil
                if process.poll() is not None or psutil.Process(process.pid).name().casefold() not in {"excel.exe", "winword.exe"}:
                    continue
                from .cua_sheet import quit_office
                made = getattr(process, "neyvia", None) or {}
                s, copies = made.get("session"), []
                quitting = quit_office(process.pid, bind=desktop.bind_thread if desktop is not None else None,
                                       own=[made["blank"]] if made.get("blank") else [], save=bool(s) and self.may_save(s),
                                       folder=self.directory / "documents" / (s["id"] if s else "unsaved"), kept=copies)
                for row in copies:
                    kept.append(row)
                    if s:
                        self.record(s, "driver", "unsaved_changes", text=unsaved_text(row))
                if quitting:
                    try:
                        process.wait(wait)
                    except Exception:  # noqa: BLE001 - still running: the force-close follows
                        pass
            except Exception:  # noqa: BLE001 - a graceful close that fails falls back to the force-close
                continue
        return kept

    def meta(self, value, s, client):
        cursor = s.setdefault("_clientCursor", {}).get(client.get("chatId", "native"), 0)
        mine = [r for r in self.log if r["sessionId"] == s["id"] and r["by"] == "owner" and r["seq"] > cursor]
        s["_clientCursor"][client.get("chatId", "native")] = self.sequence
        note = s.pop("_note", None) if client.get("app") != "owner" else None
        preview = {"session": s["id"], "control": s["control"], "personActions": mine, "note": note}
        value = {**value, "_meta": {**value.get("_meta", {}), "neyvia/preview": preview}}
        if mine or note:
            value["content"] = [*value.get("content", []), {"type": "text", "text": "The person did since your last call: " + "; ".join(r["text"] for r in mine) + (". Note: " + note if note else "")}]
        return value

    def focus(self, s, w, tool, args, by, phase):
        data = self.snapshots.get((s["id"], str(w["windowId"])), {}).get("data", {})
        e = next((e for e in data.get("elements", []) if e.get("element_token") == args.get("element_token")), None)
        element = {"token": e.get("element_token"), "role": e.get("role"), "label": e.get("label"), "frame": e.get("screenshot_frame") or e.get("frame")} if e else None
        if s.get("_ephemeral") and element:
            element = {**element, "label": None}
        # What the action will type or press, so a watcher can say it in plain words (agent view).
        say = {} if s.get("_ephemeral") else {k: (args[k][:120] if isinstance(args[k], str) else args[k])
                                              for k in ("text", "value", "key", "keys", "modifiers", "direction") if k in args}
        self.event("focus", s, {"windowId": int(w["windowId"]), "by": "laya" if by == "agent" and DECIDER.get() == "laya" else by, "tool": tool, "phase": phase, "element": element, "say": say,
                   "point": {"x": args["x"], "y": args["y"]} if "x" in args and "y" in args else None, "captureId": args.get("capture_id") or data.get("capture_id")})
        return element

    def native_message(self, w, tool, args, element, s=None):
        """Classic HWND controls need messages: their UIA providers call SetFocus."""
        if element and element.get("nativeId"):
            return self.adaptation.action(w, tool, args, element)
        if tool == "press_key" and not element and args.get("key"):
            # A window with no controls to target (a game, a canvas): the key goes to the window itself as real posted
            # key messages, the same way Take control live sends Paul's keys. hold_ms keeps it down (a character moves).
            hold = args.get("hold_ms", 0)
            if type(hold) not in {int, float} or not 0 <= hold <= 2000:
                return refusal("invalid_request", "hold_ms must be a number from 0 to 2000")
            try:
                # Paul's Take control live path: key state set while down. Posted messages alone did not reach a game
                # that reads key state (L9b: a game's menu).
                from .live_app import press_key
                if s is None:
                    raise RuntimeError("no session")
                raw = press_key(self, s["id"], w["windowId"], str(args["key"]), hold / 1000)
            except (RuntimeError, OSError, ValueError):  # no relay, or a key the live path does not map
                raw = self.native.request("action", {"windowId": str(w["windowId"]), "action": "key", "key": str(args["key"]), "holdMs": hold})
            held = f" held {raw.get('heldMs')} ms" if raw.get("heldMs") else ""
            live = raw.get("mechanism") == "live_app.key"
            how = ("through the window's input path (key state set, as Take control live does)" if live
                   else "as the character itself, the way typed text arrives" if raw.get("mechanism") == "live_app.text"
                   else "as a posted window message")
            return result({"effect": raw["effect"], "route": "synthetic_events", "mechanism": raw.get("mechanism") or "posted_message",
                           "delivery": {"mode": "background", "delivered_count": 1},
                           "summary": f"Pressed {args['key']}{held} {how}; look at the picture for what it did"})
        if tool == "type_text" and not element and isinstance(args.get("text"), str) and args["text"] and s is not None:
            # A window with no text field to target (Excel's grid): the characters go in as typed text, the way Take
            # control live types; before this type_text was refused and the agent pressed letters one by one (L5a).
            try:
                from .live_app import type_text as live_type
                raw = live_type(self, s["id"], w["windowId"], args["text"])
            except (RuntimeError, OSError, ValueError):
                return None
            return result({"effect": raw["effect"], "route": "synthetic_events", "mechanism": raw["mechanism"],
                           "delivery": {"mode": "background", "delivered_count": raw["chars"]},
                           "summary": f"Typed {raw['chars']} characters where the window's cursor is, as typed text (Tab and Enter as keys); look at the picture for what it did"})
        if not element or tool not in {"click", "type_text", "set_value"}:
            return None
        tree = self.native.request("inspect", {"windowId": str(w["windowId"]), "maxDepth": 12, "maxNodes": 2000})["tree"]
        choices = [e for e in tree if e.get("name") == element.get("label") and e.get("role") == element.get("role")]
        if len(choices) != 1:
            return None
        e = choices[0]
        cls = str(e.get("className", ""))
        action = None
        if tool in {"type_text", "set_value"} and (cls.startswith("WindowsForms10.EDIT") or cls == "Edit"):
            action = "editAppend" if tool == "type_text" else "editSetValue"
        if tool == "click" and e.get("nativeWindowHandle") and not args.get("action") and not args.get("modifier") and args.get("count", 1) == 1 and args.get("button", "left") == "left" and (cls.startswith("WindowsForms10.BUTTON") or cls == "Button"):
            action = "buttonClick"
        if not action:
            # Standard WPF ButtonAutomationPeer focuses its owner on Invoke.
            if tool == "click" and cls == "Button":
                return refusal("background_unavailable", "This WPF Invoke provider changes focus; no native dispatch occurred")
            if tool == "click" and (cls.startswith("WindowsForms10.EDIT") or cls == "Edit"):
                return refusal("background_unavailable", "Native caret clicks can change focus; text goes through the background edit route")
            return None
        raw = self.native.request("action", {"windowId": str(w["windowId"]), "elementId": e["id"], "action": action,
                                  "text": args.get("text") if tool == "type_text" else str(args.get("value", ""))})
        structured = {"effect": raw["effect"], "route": "synthetic_events", "delivery": {"mode": "background", "delivered_count": 1},
                      "summary": raw["mechanism"] + " delivered to the validated native child control; inspect the app postcondition"}
        if raw["effect"] == "confirmed":
            structured["evidence"] = [{"kind": "value_readback", "detail": str(raw.get("readback", ""))[:1000]}]
        value = result(structured)
        value["_meta"] = {"neyvia/nativeRoute": {"mechanism": raw["mechanism"], "child": e.get("nativeWindowHandle")}}
        return value

    def owner_point(self, s, w, args, required_action=None):
        """Admit the exact displayed pixels, then resolve a current semantic token."""
        key = (s["id"], str(w["windowId"]))
        old = next((f for f in reversed(self.displayed_frames.get(key, []))
                    if args.get("capture_id") == f["metadata"].get("captureId")
                    and time.monotonic() - f["at"] <= 60), None)
        if not old or any(old["window"].get(k) != w.get(k) for k in ("pid", "processStartTime", "bounds")):
            raise ValueError("stale_element_token")
        x, y = float(args["x"]), float(args["y"])
        if not 0 <= x < old["metadata"]["width"] or not 0 <= y < old["metadata"]["height"]:
            raise ValueError("invalid_coordinates")
        deadline = self.observation_deadline(args)
        observations = 0
        # A frame from the shared live feed (cua_live_frames) is compared with the feed's own picture of the window
        # taken after this observation began: the same exact-pixel check without a second capture of the window.
        feed = self._live.get(s["id"], w["windowId"]) if self._live and old.get("live") else None
        # The pane asks for an observation when the button goes down (op "prepare"); the click on release uses it when
        # it was taken after the clicked frame was shown and is still recent. Its pixels are checked against the feed's
        # picture taken after that observation, so a change in between still refuses or re-resolves the click.
        prepared = self.snapshots.get(key) if feed is not None else None
        if prepared and not (prepared["at"] >= old.get("admittedAt", old["at"]) and time.monotonic() - prepared["at"] <= PREPARED_S
                             and all(prepared["window"].get(k) == w.get(k) for k in ("pid", "processStartTime", "bounds"))):
            prepared = None
        while True:
            observations += 1
            began = time.monotonic()
            try:
                if prepared is not None:
                    # Like an observation taken here: the feed's picture must be from after it began.
                    fresh, began, prepared = {"structuredContent": prepared["data"]}, prepared.get("began", prepared["at"]), None
                else:
                    fresh = self.snapshot(s, w, image=feed is None)
            except TimeoutError:
                # Only observation is retried. No action has been dispatched;
                # a busy provider/capture lane may finish within this budget.
                if time.monotonic() >= deadline:
                    raise ValueError("background_unavailable")
                time.sleep(.02)
                continue
            if feed is not None:
                pixel = feed.current_pixels(began)
                if pixel is None:
                    feed = None  # the feed paused or the window changed state: observe it fully instead
                    observations -= 1
                    continue
                current = {"pixelSha": pixel}
                scale = old["metadata"].get("scale") or 1
                for e in (fresh.get("structuredContent") or {}).get("elements", []):
                    bounds = e.get("frame") or {}
                    if not e.get("screenshot_frame") and all(k in bounds for k in ("x", "y", "width", "height")):
                        e["screenshot_frame"] = {"x": (bounds["x"] - w["bounds"]["x"]) * scale, "y": (bounds["y"] - w["bounds"]["y"]) * scale,
                                                 "w": bounds["width"] * scale, "h": bounds["height"] * scale}
            else:
                current = self.frames.get((s["id"], str(w["windowId"])))
            if not current:
                raise ValueError("stale_element_token")
            hits = []
            for e in (fresh.get("structuredContent") or {}).get("elements", []):
                b = e.get("screenshot_frame") or {}
                semantic = e.get("role") not in {"Window", "Pane", "TitleBar", "MenuBar"}
                if required_action:
                    semantic = required_action in e.get("actions", [])
                if e.get("role") == "Custom":
                    semantic = bool(e.get("visualId") or e.get("patterns"))
                if semantic and e.get("enabled") and not e.get("protected") and b and b.get("x", 0) <= x < b.get("x", 0) + b.get("w", 0) and b.get("y", 0) <= y < b.get("y", 0) + b.get("h", 0) and e.get("actions"):
                    hits.append((b["w"] * b["h"], e))
            if hits:
                break
            if time.monotonic() >= deadline:
                args["frameAdmission"] = {"observationAttempts": observations,
                    "source": (fresh.get("structuredContent") or {}).get("source"),
                    "controls": [{k: e.get(k) for k in ("nativeId", "nativeHandle", "role", "label", "enabled", "protected", "actions", "screenshot_frame")}
                                 for e in (fresh.get("structuredContent") or {}).get("elements", [])]}
                raise ValueError("background_unavailable")
        args["observationAttempts"] = observations
        target = min(hits, key=lambda row: row[0])[1]
        same_pixels = old.get("sha256") == current.get("sha256") or bool(old.get("pixelSha") and old.get("pixelSha") == current.get("pixelSha"))
        if not same_pixels:
            # Carets and prior typing change pixels without changing the
            # named control being clicked. Admit a native semantic target only
            # when its displayed identity, label, role and position still match.
            # Visual-only coordinates retain exact-pixel admission.
            previous = [e for e in old["controls"] if e.get("nativeId") == target.get("nativeId")
                        or (target.get("nativeHandle") and e.get("nativeHandle") == target["nativeHandle"])]
            fields = ("label", "role", "className", "screenshot_frame", "enabled", "protected", "actions")
            previous = previous[0] if len(previous) == 1 else None
            if target.get("visualId") or not previous or any(previous.get(k) != target.get(k) for k in fields):
                args["frameAdmission"] = {"previous": previous,
                    "current": {k: target.get(k) for k in ("nativeId", "nativeHandle", *fields)}}
                raise ValueError("stale_element_token")
        args["element_token"] = target["element_token"]
        selected = s.setdefault("_previewTargets", {})
        if target.get("protected"):
            selected.pop(str(w["windowId"]), None)
        else:
            selected[str(w["windowId"])] = {"id": target["nativeId"], "handle": target.get("nativeHandle"),
                "role": target["role"], "className": target["className"]}
        # Cua's element-token route rejects capture_id; our SHA admission above
        # binds the original frame before selecting this newly observed token.
        args.pop("capture_id", None)
        args.pop("x", None); args.pop("y", None)

    @staticmethod
    def observation_deadline(args):
        budget = args.get("observation_timeout_ms", 1500)
        if type(budget) is not int or not 0 <= budget <= 10000:
            raise ValueError("Invalid observation_timeout_ms")
        return time.monotonic() + budget / 1000

    def preview_target(self, s, w, tool, args):
        """Resolve fresh controls before dispatch, including provider warmup."""
        chosen = s.get("_previewTargets", {}).get(str(w["windowId"]))
        deadline = self.observation_deadline(args)
        observations = 0
        while True:
            observations += 1
            try:
                observed = self.snapshot(s, w, image=False)
            except TimeoutError:
                if time.monotonic() >= deadline:
                    raise ValueError("background_unavailable")
                time.sleep(.02)
                continue
            controls = (observed.get("structuredContent") or {}).get("elements", [])
            selected = [e for e in controls if chosen and not e.get("protected") and
                        ((e.get("nativeId") == chosen.get("id")) or
                         (chosen.get("handle") and e.get("nativeHandle") == chosen["handle"]
                          and e.get("role") == chosen["role"] and e.get("className") == chosen["className"]))]
            if tool == "type_text":
                selected = [e for e in selected if "set_value" in e.get("actions", [])]
                if not chosen:
                    selected = [e for e in controls if e.get("role") in {"Document", "Edit"}
                                and "set_value" in e.get("actions", [])]
            if len(selected) == 1 or time.monotonic() >= deadline:
                break
        args["observationAttempts"] = observations
        if len(selected) == 1:
            args["element_token"] = selected[0]["element_token"]
            args.pop("capture_id", None)

    def verify_values(self, s, w, args):
        """Stable, explicit native ValuePattern checks; unsupported checks stay unknown."""
        expected = args.get("expect")
        if isinstance(expected, list) and expected and len(expected) <= 64 and all(
                isinstance(p, dict) and set(p) == {"cell", "equals"} and isinstance(p["equals"], str) for p in expected):
            return self.verify_cells(s, w, expected)
        if isinstance(expected, list) and expected and all(isinstance(p, dict) and ("element" in p or "visual" in p) for p in expected):
            try:
                return result(self.adaptation.verify(s, w, expected, args.get("timeout_ms", 500)))
            except ValueError:
                pass
        expected = args.get("expect")
        if not isinstance(expected, list) or not 1 <= len(expected) <= 8:
            return None
        for predicate in expected:
            element = predicate.get("element") if isinstance(predicate, dict) else None
            if not isinstance(element, dict) or set(predicate) != {"element"} or set(element) != {"selector", "value_equals"} or not isinstance(element["value_equals"], str):
                return None
            selector = element["selector"]
            if not isinstance(selector, dict) or not selector or set(selector) - {"role", "label_contains"} or any(not isinstance(v, str) for v in selector.values()):
                return None
        started, previous, samples = time.monotonic(), None, 0
        timeout = max(0, min(10000, int(args.get("timeout_ms", 5000)))) / 1000
        while True:
            current = self.target(s, {"window_id": int(w["windowId"]), "pid": w["pid"]})
            if current.get("processStartTime") != w.get("processStartTime"):
                raise ValueError("window_target_not_found")
            tree = self.native.request("inspect", {"windowId": str(w["windowId"]), "maxDepth": 12, "maxNodes": 2000})["tree"]
            rows = []
            for index, predicate in enumerate(expected):
                element, selector = predicate["element"], predicate["element"]["selector"]
                matches = [e for e in tree if (not selector.get("role") or e["role"] == selector["role"])
                           and selector.get("label_contains", "").casefold() in str(e.get("name", "")).casefold()]
                reason = "target_missing" if not matches else "multi_match" if len(matches) != 1 else "unsupported_predicate" if "value" not in matches[0] else None
                observed = {"matches": len(matches), **({"value": matches[0]["value"]} if len(matches) == 1 and "value" in matches[0] else {})}
                status = "unknown" if reason else "satisfied" if observed["value"] == element["value_equals"] else "unsatisfied"
                rows.append({"index": index, "status": status, "unknown_reason": reason, "observed_json": json.dumps(observed, ensure_ascii=False)})
            samples += 1
            stable = rows == previous and all(r["status"] != "unknown" for r in rows)
            elapsed = time.monotonic() - started
            if stable or elapsed >= timeout or any(r["status"] == "unknown" for r in rows):
                status = "unknown" if any(r["status"] == "unknown" for r in rows) else "unsatisfied" if any(r["status"] == "unsatisfied" for r in rows) else "satisfied"
                if status == "satisfied" and not stable:
                    status = "unknown"
                    rows = [{**r, "status": "unknown", "unknown_reason": "stability_unproven"} for r in rows]
                value = result({"status": status, "stable": stable, "elapsed_ms": round(elapsed * 1000), "samples": samples, "predicates": rows})
                value["_meta"] = {"neyvia/nativeVerifier": {"source": "Windows UI Automation ValuePattern", "pid": w["pid"], "window_id": int(w["windowId"]), "processStartTime": w.get("processStartTime")}}
                return value
            previous = rows
            time.sleep(min(.1, max(0, timeout - elapsed)))

    def verify_cells(self, s, w, expected):
        """Each cell's displayed text, read from the Excel that owns the window (cua_sheet.read_cells), compared and
        recorded in the session log: "checked every cell" becomes a read the judge can see (12 Dec, L5a)."""
        from .cua_sheet import read_cells
        started = time.perf_counter()
        try:
            desktop = getattr(self.native, "desktop", None)
            seen = read_cells(w["pid"], [p["cell"] for p in expected], bind=desktop.bind_thread if desktop is not None else None)
        except ValueError as exc:
            rows = [{"index": i, "status": "unknown", "unknown_reason": "cell_read_failed", "observed_json": json.dumps({"error": str(exc)})} for i, _ in enumerate(expected)]
            value = result({"status": "unknown", "stable": False, "elapsed_ms": round((time.perf_counter() - started) * 1000), "samples": 0, "predicates": rows})
            self.record(s, "agent", "read_cells", {"cells": [p["cell"] for p in expected]}, value["structuredContent"], status="failed", window=w,
                        text="Couldn't read the cells back: " + str(exc)[:160])
            return value
        rows = [{"index": i, "status": "satisfied" if seen[p["cell"]].strip() == p["equals"].strip() else "unsatisfied", "unknown_reason": None,
                 "observed_json": json.dumps({"cell": p["cell"], "value": seen[p["cell"]]}, ensure_ascii=False)} for i, p in enumerate(expected)]
        wrong = [p["cell"] for p, r in zip(expected, rows) if r["status"] != "satisfied"]
        value = result({"status": "unsatisfied" if wrong else "satisfied", "stable": True, "elapsed_ms": round((time.perf_counter() - started) * 1000),
                        "samples": 1, "predicates": rows, "cells": seen})
        value["_meta"] = {"neyvia/nativeVerifier": {"source": "Excel's own cell values", "pid": w["pid"], "window_id": int(w["windowId"]), "processStartTime": w.get("processStartTime")}}
        listed = ", ".join(f"{ref} {text!r}" for ref, text in list(seen.items())[:12]) + (" …" if len(seen) > 12 else "")
        self.record(s, "agent", "read_cells", {"cells": list(seen)}, value["structuredContent"], status="ok" if not wrong else "failed", window=w,
                    text=(f"Read {len(seen)} cells back from Excel, all as expected: " if not wrong else f"Read {len(seen)} cells back from Excel; {len(wrong)} differ ({', '.join(wrong[:6])}): ") + listed)
        return value

    def lifecycle(self, s):
        # The PC service owns grants; its ids are not upstream transport leases.
        idle = max(0, int(time.monotonic() - s.get("_lastUsed", time.monotonic())))
        return {"session": s["id"], "implicit": False, "state": s["status"], "control": s["control"],
                "approvals": self.public(s)["approvals"], "isolation": "agent-desktop",
                "client_kind": "mcp", "transport": "mcp_stdio", "cursor_visible": False,
                "recording_active": False, "idle_seconds": idle, "expires_in_seconds": max(0, 1800 - idle)}

    def driver(self, envelope, *, by="agent"):
        entered = time.perf_counter()
        tool, args = str(envelope.get("tool") or ""), dict(envelope.get("arguments") or {})
        client = canonical_client(envelope.get("client") or {"chatId": "native", "app": "neyvia", "title": "Native model"})
        if by == "owner":
            # Owner input must not acknowledge/consume the agent's feedback cursor.
            client = {"chatId": "owner-preview", "app": "owner", "title": "Owner"}
        if tool in {"cua.state", "cua_state", "state"}:
            return result(self.state({**args, "sessionId": args.get("sessionId") or envelope.get("sessionId")}, agent=by != "owner"))
        if (tool in {"get_desktop_state", "get_screen_size", "get_cursor_position"} or args.get("capture_scope") == "desktop"
                or args.get("scope") == "desktop" or (args.get("target") or {}).get("kind") == "desktop"):
            return refusal("isolated_desktop_required", "The person's desktop is unavailable to agents. Call cua.state, then start_session(app=\"<app>\", capture_scope=\"window\"). Launch and inspect/capture only the app's agent-desktop window.")
        if tool == "list_apps":
            return self.upstream.call(tool, args)
        if tool == "list_sessions":
            rows = [self.lifecycle(s) for s in self.sessions.values() if s["status"] != "ended"
                    and all(canonical_client(s.get("owner") or {}).get(k) == client.get(k) for k in ("chatId", "app"))]
            limit = max(0, min(100, int(args.get("limit") or 50)))
            return result({"sessions": rows[:limit], "next_cursor": None})
        if tool == "preview_offer" and args.get("build"):
            # This chat's own build: no app session needed (playable_build starts it hidden with its live channel).
            return result(self.offer_live(str(client.get("chatId") or ""), args, client.get("title")))
        if tool == "list_windows" and not envelope.get("sessionId") and not any(canonical_client(s.get("owner") or {}).get("chatId") == client.get("chatId") for s in self.sessions.values()):
            return result({"windows": [], "isolation": "agent-desktop", "reason": "Open an app-scoped session first"})
        try:
            s = self.session({"sessionId": envelope.get("sessionId") or args.get("session")}, client if by == "agent" else None)
        except ValueError:
            if tool not in ACTIONS | {"start_session", "get_window_state", "launch_app"}:
                return refusal("session_pending", "Call cua.state, then start_session(app=\"<app>\"). Launch the app in that session, then register_window(window_id=...) for Agent view.")
            app = args.get("app") or args.get("app_name") or args.get("name")
            if tool == "launch_app":
                app = args.get("path") or app
            if not app and (args.get("window_id") or (args.get("target") or {}).get("window_id")):
                window_id = args.get("window_id") or args["target"]["window_id"]
                app = next((w["processName"] for w in self.windows() if str(w["windowId"]) == str(window_id)), None)
            if not app and args.get("pid"):
                app = next((w["processName"] for w in self.windows() if int(w["pid"]) == int(args["pid"])), None)
            if not app:
                return refusal("app_required", "Call cua.state, then start_session(app=\"<app name or absolute executable>\").")
            try:
                s = self.new_session([], client, pending=True)
            except (RuntimeError, OSError, ValueError) as exc:
                return no_session(exc)
            label = str(app).replace("\\", "/").split("/")[-1]
            decision = self.approval(s, "session", "Allow this agent to use " + label + " on its own desktop?", app=app)
            if decision == "deny":
                self.end_session(s)
            if decision == "cancelled":
                return self.meta(refusal("session_ended", "The session ended before the request was queued. Call start_session(app=\"<app>\") for a new app-scoped session."), s, client)
            if decision != "allow":
                return self.meta(refusal("denied_by_user" if decision == "deny" else "approval_pending", "The app-scoped request is pending in the owner's inbox and bell on desktop and phone (this project asks each time). It does not expire. Poll cua.state or get_session; retry start_session with this session after Allow."), s, client)
        if tool == "end_session":
            kept = self.end_session(s)
            return self.meta(result({"session": s["id"], "active": False,
                                     **({"unsavedChanges": kept, "summary": " ".join(unsaved_text(row) for row in kept)} if kept else {})}), s, client)
        if s["status"] == "ended":
            return self.meta(refusal("session_ended", "This session ended; call start_session(app=\"<app>\") for a new app-scoped session."), s, client)
        if tool == "get_session":
            return self.meta(result(self.lifecycle(s)), s, client)
        if s["status"] == "pending":
            pending = next((a for a in s["approvals"] if a["kind"] == "session"), None)
            if not pending or self.approval(s, "session", pending["summary"], app=pending["app"]) != "allow":
                return self.meta(refusal("approval_pending", "The owner must answer this session's existing request in the inbox, bell or Preview pane. Poll cua.state/get_session, then retry; do not create another request."), s, client)
        if tool == "start_session":
            app = args.get("app")
            if app and not any(app_name(a["app"]) == app_name(app) for a in s["allow"]):
                # Another app for the same chat's session widens it like request_app does.
                decision = self.approval(s, "app", "Allow this agent to use " + str(app).replace("\\", "/").split("/")[-1] + " on its own desktop?", app=app)
                if decision != "allow":
                    return self.meta(refusal("denied_by_user" if decision == "deny" else "session_ended" if decision == "cancelled" else "approval_pending",
                                             "This session's approval covers its original app; the request for " + str(app) + " waits for the owner."), s, client)
            if s.get("pausedReason") == "backend_restarted":
                # Reconnect after a restart: the agent resumes; an owner takeover stays until Give back.
                _, s["_inputMarker"] = self.marker()
                s.update(control="agent", pausedReason=None)
                self.changed(s)
            return self.meta(result({"session": s["id"], "capture_scope": "window", "effective_scope": "window",
                "isolation": "agent-desktop", "agentDesktop": getattr(getattr(self.native, "desktop", None), "name", None),
                "desktop_capture_authorized": False, "desktop_unlocked": False, "escalation_reason": None,
                "escalation_detail": None, "active": s["status"] == "active", "revived": False}), s, client)
        if tool == "register_window":
            try:
                window = self.target(s, args)
            except (ValueError, TypeError) as exc:
                return self.meta(refusal(str(exc), "Only a window of this session on the private agent desktop can be registered. Call start_session(app=...), launch_app, list_windows, then register_window(window_id=...). Never select a window on the person's desktop."), s, client)
            launched = s.get("_processes") or []
            tree = self.opened_tree(s)
            if not (tree and int(window["pid"]) in tree) and not any(process.contains(int(window["pid"])) for process in launched):
                return self.meta(refusal("app_not_allowed", "Register only a window this session launched (launch_app on this session first)."), s, client)
            from .neyvia_agentview import view_for
            view = view_for(self.root)
            run = view.cua_session(s)
            surface = view.cua_surface(run, s, int(window["windowId"]), window["processName"], window.get("title"))
            run.dirty = True
            view.save(run, force=True)
            return self.meta(result({"run": run.key, "surface": surface.id, "window_id": int(window["windowId"]),
                "pid": window["pid"], "scope": "window", "isolation": "agent-desktop", "registered": True}), s, client)
        if tool == "task_run":
            from .cua_task import run
            output = run(self, s, {**args, "sessionId": s["id"]})
            return self.meta(result(output), s, client)
        if tool.startswith("preview_") or tool == "request_app":
            return self.meta(result(self.preview_tool(s, tool, args)), s, client)
        if tool in {"adapt_app", "run_flow"}:
            w = self.target(s, args)
            with self.action_lock:
                output = self.adaptation.adapt(s, w, args) if tool == "adapt_app" else self.adaptation.flow(s, w, args["steps"])
            value = result(output)
            value["isError"] = output.get("ok") is False
            return self.meta(value, s, client)
        if tool == "list_windows":
            return self.meta(result({"windows": [w for w in self.refresh(s) if not args.get("pid") or int(w["pid"]) == int(args["pid"])]}), s, client)
        if tool not in ACTIONS | {"get_window_state", "verify_state", "launch_app"}:
            return self.meta(refusal("app_not_allowed", "Tool is outside the native app surface"), s, client)
        if args.get("delivery_mode", "background") != "background":
            return self.meta(refusal("foreground_not_allowed", "T16 supports background delivery only"), s, client)
        if tool == "launch_app":
            # The manual's launch-check-handoff names the app as args.app.
            launch = args.get("path") or args.get("name") or args.get("app") or args.get("aumid") or args.get("bundle_id") or args.get("launch_path")
            grant = None if args.get("urls") or not launch else next((a for a in s["allow"] if granted_launch(a, launch)), None)
            if grant is None:
                return self.meta(refusal("app_not_allowed", "Request an explicit app grant before launching; URL launch is outside native scope"), s, client)
            if grant.get("exe") and ("/" in str(launch) or "\\" in str(launch)) and Path(str(launch)).resolve() != Path(grant["exe"]).resolve():
                return self.meta(refusal("app_not_allowed", "Launch path differs from the owner-authorized executable"), s, client)
            before = self.check_input(s)
            if by == "agent" and s["control"] != "agent":
                return self.meta(refusal("paused_by_user", self.paused_hint(s)), s, client)
            argv = args.get("args", args.get("additional_arguments", []))
            if not isinstance(argv, list) or any(not isinstance(a, str) for a in argv):
                return self.meta(refusal("invalid_request", "Launch arguments must be a string array"), s, client)
            executable = grant.get("exe") or launch_path(str(launch))
            argv = office_own_instance(executable, argv)
            # Asked outside the action lock: the preview keeps streaming while the request waits.
            unasked = self.launch_question(s, by, grant, executable, argv)
            if unasked:
                self.record(s, by, "launch_app", args, unasked["structuredContent"], status="denied")
                return self.meta(unasked, s, client)
            with self.action_lock:
                started = time.perf_counter()
                if s["status"] == "ended":
                    return self.meta(refusal("session_ended", "The host ended this session"), s, client)
                try:
                    from .cua_sheet import blank_document, wants_blank
                    blank = None
                    if wants_blank(argv) and (blank := blank_document(executable, self.document_folder(s))):
                        # Office with no file opens on its start screen, which lists recent files with full paths:
                        # a blank document in the chat's folder, at a zoom a viewer can read, instead (12 Dec, L5a).
                        argv = [*argv, str(blank)]
                    policy = self.native.launch_policy([executable, *argv])
                    if not policy["allowed"] or policy.get("route") != "agent-desktop":
                        # Owner approval never enables a launch on Paul's desktop, nor on a Bureau view of it (#206).
                        policy.setdefault("reason", "This app has no verified private Windows-desktop route")
                        policy.update(allowed=False, status="isolation-unavailable", permissionRequired=False)
                        value = refusal("isolated_launch_unavailable", str(policy["reason"]) + ". Use an executable with a verified private-desktop route. Owner approval never enables a launch on the person's desktop.")
                        value["structuredContent"]["launchPolicy"] = policy
                        self.record(s, by, "launch_app", args, value["structuredContent"], status="refused", started=started)
                        return self.meta(value, s, client)
                    process = self.native.launch([executable, *argv], environment=policy['route'], disposable_target=args.get("disposable_target"),
                                                 env=steam_game_env(executable))
                    process.neyvia = {"session": s, "blank": str(blank) if blank else None}  # quit_office: whose files these are
                    s.setdefault("_processes", []).append(process)
                    try:  # kept across a restart: a restored session whose programs are gone ends (cua.launched_gone)
                        import psutil
                        s.setdefault("launched", []).append({"pid": process.pid, "started": psutil.Process(process.pid).create_time()})
                    except Exception:  # noqa: BLE001 - an exited launch has nothing to resume either
                        s.setdefault("launched", []).append({"pid": process.pid, "started": 0})
                    # ActionResult shape (manual cua.action returns): the job-owned
                    # process started on the private route; the window is observed next.
                    value = result({"pid": process.pid, "desktop": self.native.desktop.name, "launched": True,
                                    "route": policy['route'], "delivery": {"mode": "background", "environment": policy['route']},
                                    "effect": "confirmed", "summary": "Started in its own job on " + policy['route'] + "; observe the window before acting"
                                    + (f". It opened a new blank document, {blank.name}, in this chat's folder: type into it directly. Ctrl+N and"
                                       " other shortcuts have no background route, and a file made outside the app is not this app's work"
                                       if blank else ""),
                                    **({"document": str(blank)} if blank else {})})
                except (ValueError, RuntimeError, OSError) as exc:
                    value = refusal("isolated_launch_unavailable", str(exc) + ". Call cua.state and use a supported private-desktop executable; no owner-desktop fallback was attempted.")
                after = self.check_input(s)
                preservation = self.preservation(before, after)
                if not preservation["foregroundPreserved"] or not preservation["cursorPreserved"]: self.pause(s, "focus_changed")
                self.record(s, by, "launch_app", args, value.get("structuredContent"), preservation=preservation, started=started,
                            status="failed" if value.get("isError") or not preservation["foregroundPreserved"] or not preservation["cursorPreserved"] else "ok")
                self.changed(s)
                self.refresh(s)
                value = {**value, "_meta": {**value.get("_meta", {}), "neyvia/preservation": preservation}}
            return self.meta(value, s, client)
        early = {"session": round((time.perf_counter() - entered) * 1000)}
        try:
            w = self.target(s, args)
        except (ValueError, TypeError) as exc:
            return self.meta(refusal(str(exc), "Select one currently allowed PID/window"), s, client)
        early["firstTarget"] = round((time.perf_counter() - entered) * 1000) - early["session"]
        if tool in {"get_window_state", "verify_state"} and by == "agent":
            s.pop("_outcomeUnknown", None)
        if tool == "get_window_state":
            if args.get("screenshot_out_file"):
                return self.meta(refusal("app_not_allowed", "Use cua.capture's managed output; arbitrary screenshot file writes are not allowed"), s, client)
            with self.action_lock:
                value = self.snapshot(s, w, image=args.get("include_screenshot", True), elements=args.get("include_accessibility_tree", True))
            return self.meta(value, s, client)
        if tool == "verify_state":
            args.update(pid=w["pid"], window_id=int(w["windowId"])); args.pop("session", None)
            value = self.verify_values(s, w, args)
            if value is None:
                value = result({"status": "unknown", "stable": False, "elapsed_ms": 0, "samples": 0,
                    "predicates": [{"index": i, "status": "unknown", "unknown_reason": "unsupported_predicate", "observed_json": "null"}
                                   for i, _ in enumerate(args.get("expect") or [])]})
                value["_meta"] = {"neyvia/nativeVerifier": {"source": "unsupported predicate; no upstream query dispatched",
                    "pid": w["pid"], "window_id": int(w["windowId"])}}
            if not INTERNAL.get():
                from .cua_task import task_for
                task_for(self, s, w).watch_verify(args.get("expect"), value)
            return self.meta(value, s, client)
        if by == "agent":
            mark0 = time.perf_counter()
            self.check_input(s, fresh=False)
            early["preCheck"] = round((time.perf_counter() - mark0) * 1000)
            if s["control"] != "agent":
                return self.meta(refusal("paused_by_user", self.paused_hint(s)), s, client)
            if s.get("_outcomeUnknown"):
                return self.meta(refusal("inspect_first", "The last action's outcome is unknown. Look at the window (get_window_state or cua.verify) before acting again; nothing was replayed."), s, client)
        replay_key = (s["id"], client.get("chatId"), envelope.get("connectionId"), str(envelope.get("requestId"))) if envelope.get("requestId") is not None and by == "agent" else None
        request_hash = hashlib.sha256(json.dumps({"tool": tool, "args": args}, sort_keys=True).encode()).hexdigest()
        if replay_key in self.replays:
            old = self.replays[replay_key]
            if old["hash"] != request_hash:
                return self.meta(refusal("invalid_request", "A requestId cannot be reused for a different action"), s, client)
            return self.meta(old["result"], s, client)
        waiting = time.perf_counter()
        with self.action_lock:
            early["lockWait"] = round((time.perf_counter() - waiting) * 1000)
            if s["status"] == "ended":
                return self.meta(refusal("session_ended", "The host ended this session"), s, client)
            if s.get("_dispatchGuard"):
                s["_dispatchGuard"]()
            if replay_key in self.replays:
                old = self.replays[replay_key]
                return self.meta(old["result"] if old["hash"] == request_hash else refusal("invalid_request", "A requestId cannot change its action"), s, client)
            args.update(pid=w["pid"], window_id=int(w["windowId"]), delivery_mode="background"); args.pop("session", None)
            if by == "owner" and tool in {"click", "scroll"} and not args.get("element_token") and "x" in args and "y" in args:
                try:
                    self.owner_point(s, w, args, "scroll" if tool == "scroll" else None)
                except ValueError as exc:
                    value = refusal(str(exc), "The displayed frame changed or has no supported background control; refresh it")
                    self.record(s, by, tool, args, value["structuredContent"], window=w)
                    return self.meta(value, s, client)
            if tool == "scroll" and args.get("direction"):
                direction = args.get("direction")
                amount = args.get("amount", 1)
                if direction not in {"up", "down", "left", "right"} or type(amount) is not int or not 1 <= amount <= 10:
                    return self.meta(refusal("invalid_request", "Scroll requires a direction and amount from 1 to 10"), s, client)
                magnitude = "Large" if amount >= 3 else "Small"
                change = "Increment" if direction in {"down", "right"} else "Decrement"
                args["horizontal"] = magnitude + change if direction in {"left", "right"} else "NoAmount"
                args["vertical"] = magnitude + change if direction in {"up", "down"} else "NoAmount"
            if by == "owner" and tool in {"type_text", "press_key", "hotkey"} and not args.get("element_token"):
                self.preview_target(s, w, tool, args)
            snap = self.snapshots.get((s["id"], str(w["windowId"])))
            if not snap or time.monotonic() - snap["at"] > 60:
                return self.meta(refusal("stale_element_token", "Take a fresh window snapshot before acting"), s, client)
            token = args.get("element_token")
            element = next((e for e in snap["data"].get("elements", []) if e.get("element_token") == token), None) if token else None
            if token and element is None and ":" in token:
                # A background read of the live picture may have replaced the snapshot this token came from (L9: 7/7
                # agent actions on a watched Excel were refused this way). The driver resolves a control by its native
                # id, so the same control in the current read is the same target: act on that one.
                native = token.split(":", 1)[1]
                same = [e for e in snap["data"].get("elements", []) if e.get("nativeId") == native]
                if len(same) == 1:
                    element = same[0]
                    args["element_token"] = element["element_token"]
            if token and element is None:
                return self.meta(refusal("stale_element_token", "Element belongs to another or expired snapshot"), s, client)
            if args.get("capture_id") and args["capture_id"] not in {snap["data"].get("capture_id"), self.frames.get((s["id"], str(w["windowId"])), {}).get("metadata", {}).get("captureId")}:
                return self.meta(refusal("stale_element_token", "The preview frame changed; capture again"), s, client)
            if by == "owner" and not s.get("_ephemeral"):
                # Our isolated driver validates frame identity itself. Native
                # preview input never starts a second upstream desktop driver.
                pass
            elif s.get("_ephemeral"):
                args.pop("capture_id", None)
            if by not in {"owner", "remote"} and not element and tool in {"type_text", "press_key", "hotkey"}:
                snap, refused = self.typing_target(s, w, snap, tool, args)
                if refused:
                    self.record(s, by, tool, args, refused["structuredContent"], window=w)
                    return self.meta(refused, s, client)
            keys = str(args.get("keys") or "") + str(args.get("modifier") or args.get("modifiers") or "") + str(args.get("key") or "")
            pressing, pressed = pressed_key(tool, args), element
            if pressing and not element:
                # Space or Enter without a named control presses the one that has the focus: its words count like a click's.
                pressed = next((e for e in snap["data"].get("elements") or [] if e.get("focused")
                                and str(e.get("role") or "").casefold() not in UNPRESSED), None)
            dangerous = bool(DANGEROUS.search(str((pressed or {}).get("label", ""))) or DANGEROUS.search(keys) or re.search(r"alt.*f4|shift.*delete|ctrl.*[sw]|f12", keys, re.I))
            dangerous = dangerous or tool == "invoke_menu" or (tool in {"press_key", "hotkey"} and pressing == "enter")
            from .cua_policy import COMMAND_WINDOWS
            if app_name(w["processName"]) in COMMAND_WINDOWS:
                # There a line break or a run key starts a command with the person's own rights.
                dangerous = dangerous or pressing == "enter" or bool(RUNS.search(str((element or {}).get("label", "")) if tool in {"click", "double_click"} else keys))
            pressable = pressing and str((pressed or {}).get("role") or "").casefold() not in UNPRESSED
            dangerous = dangerous or ((tool in {"click", "double_click"} or pressable) and bool(SAVES.search(str((pressed or {}).get("label", "")))))
            dangerous = dangerous or (not element and tool in {"click", "double_click", "right_click", "invoke_menu"})
            dangerous = dangerous or (bool(element) and element.get("role") in {"Custom", "Pane", "Window"} and tool in {"click", "press_key", "type_text"})
            external = own_window = False
            if by not in {"owner", "remote"}:
                # A project set to "Ask each time" asks for every agent action; outbound actions ask even in full access.
                access = self.access(s)
                dangerous = dangerous or (access.get("source") == "project" and access.get("policy") == "ask_each_time")
                external = external_action(tool, args, element, w)
                if external and access.get("automatic") and not s.get("_ephemeral") and self.launched_here(s, w):
                    # 19 Nov: Astra (full access) launched Edge on the agent desktop with its own disposable profile
                    # (cua_desktop refuses a browser launch without one) and a coordinate click in its own game page
                    # waited for Paul as an "outbound" browser click. A window this session launched holds no Paul
                    # identity, so in full access only money and credentials keep the owner's approval there.
                    external, own_window = owner_control(tool, args, element), True
                # Send and Pay stay Paul's on every route, even in full access and in a window the agent launched.
                if send_pay_step(tool, args, element, snap["data"].get("elements") or ()):
                    external = True
                # A button that says nothing only may send: in a window this session launched it is the agent's own work.
                external = external or not own_window and wordless_send(tool, element, snap["data"].get("elements"), w)
                from .cua_policy import shows_neyvia
                if shows_neyvia(w["processName"], snap["data"].get("elements")):
                    value = refusal("app_not_allowed", "This window is on Neyvia's own page, which only the person uses. End this session, and use Neyvia's tools instead.")
                    self.record(s, by, tool, args, value["structuredContent"], status="refused", window=w)
                    return self.meta(value, s, client)
            if (dangerous or external) and by not in {"owner", "remote"}:
                # Paul's own input from his pane is his decision already: asking him to approve "Neyvia wants to press
                # Enter" for a key he pressed is wrong (L9). The approval guards the agent's actions only.
                # The preview must keep streaming while an approval is pending.
                self.action_lock.release()
                try:
                    words = str((pressed or {}).get("label", "unmapped control")) or "a button without words"
                    if not element and (tool == "type_text" or not pressed and app_name(w["processName"]) in COMMAND_WINDOWS and tool in {"press_key", "hotkey"}):
                        words = what_is_typed(args) + " in " + w["processName"]
                    leaving, agreed = leaving_window(words, snap["data"].get("elements")) if external else ("", None)
                    decision = self.approval(s, "action", tool.replace("_", " ") + " " + words + leaving, agreed=agreed, tool=tool, app=w["processName"], external=external,
                        element={k: (pressed or {}).get(k) for k in ("role", "label")},
                        binding={"window": {k: w.get(k) for k in ("windowId", "pid", "processStartTime")},
                                 "control": {k: (pressed or {}).get(k) for k in ("nativeId", "nativeHandle")},
                                 "args": {k: v for k, v in args.items() if k not in {"element_token", "capture_id"}}})
                finally:
                    self.action_lock.acquire()
                if decision == "cancelled":
                    return self.meta(refusal("session_ended", "The session ended before the action request was queued. Call start_session(app=\"<app>\") for a new app-scoped session."), s, client)
                if decision != "allow":
                    value = refusal("denied_by_user" if decision == "deny" else "approval_pending", "Review the pending action in the owner's inbox, bell or Preview pane. After Allow, inspect again and retry the same action; changed arguments need another approval.")
                    self.record(s, by, tool, args, value["structuredContent"], status="denied", window=w)
                    return self.meta(value, s, client)
            phases, mark = dict(early), [time.perf_counter()]
            def phase(name):
                now = time.perf_counter(); phases[name] = round((now - mark[0]) * 1000); mark[0] = now
            before = self.check_input(s, fresh=False) if by == "agent" else self.marker(False)[0]
            phase("guardBefore")
            if by == "agent" and s["control"] != "agent":
                return self.meta(refusal("paused_by_user", "The person took over before dispatch"), s, client)
            current = self.target(s, {"pid": w["pid"], "window_id": int(w["windowId"])})
            if current.get("processStartTime") != w.get("processStartTime"):
                return self.meta(refusal("window_target_not_found", "The approved process was replaced"), s, client)
            phase("target")
            projected, started = self.focus(s, w, tool, args, by, "about"), time.perf_counter()
            phase("focus")
            try:
                if s["status"] == "ended":
                    return self.meta(refusal("session_ended", "The host ended this session"), s, client)
                if s.get("_dispatchGuard"):
                    s["_dispatchGuard"]()
                # Only the PC-owner session flag grants the final foreground
                # route; a model-supplied argument cannot grant it.
                args["_ownerForegroundAllowed"] = bool(s.get("foreground"))
                watched = None
                if by == "agent" and not s.get("_ephemeral") and not INTERNAL.get():
                    from .cua_task import task_for
                    watched = task_for(self, s, w)
                    watched.watch_before(tool, args, element)
                # Input-to-picture is timed from here, after any approval wait (L9: Paul's approval is not app latency).
                s["_dispatchedAt"] = time.monotonic()
                self.moved(s, w["windowId"], tool, args)
                phase("prepare")
                phases["toDispatch"] = round((time.perf_counter() - entered) * 1000)
                value = s["_dispatch"](w, tool, args, element) if s.get("_dispatch") else self.native_message(w, tool, args, element, s) or refusal("background_unavailable", "No isolated background route supports this action")
                self.moved(s, w["windowId"], tool, args)  # and now: a read made while it was under way may have missed its effect
                phase("dispatch")
            except Exception as exc:
                # A timeout after dispatch can have an effect. Never replay it automatically: the agent looks at the
                # window before its next action. Handing control to Paul here put "You're driving" on agent-only work
                # he never touched (11-12 Dec, L5a).
                if by == "agent":
                    s["_outcomeUnknown"] = True
                value = result({"effect": "unverifiable", "route": "accessibility", "delivery": {"mode": "background"},
                    "summary": "Native action outcome is unknown; inspect before retrying: " + str(exc)[:240]})
                value["isError"] = True
                value["_meta"] = {"neyvia/outcomeUnknown": True}
            after = self.check_input(s) if by == "agent" else self.marker()[0]
            phase("guardAfter")
            preservation = self.preservation(before, after)
            native_route=value.get("_meta", {}).get("neyvia/nativeRoute", {})
            preservation["focusRestored"] = bool(s.get("foreground") and native_route.get("focusRestored")
                and before.get("inputGeneration") == after.get("inputGeneration"))
            intact = (preservation["foregroundPreserved"] or preservation["focusRestored"]) and preservation["cursorPreserved"]
            if not intact:
                self.pause(s, "focus_changed")
                value = {**value, "isError": True, "content": [*value.get("content", []), {"type": "text", "text": "Foreground/cursor preservation failed. Execution paused; inspect the target before any retry."}]}
            self.record(s, by, tool, args, value.get("structuredContent"), status="failed" if not intact or value.get("isError") else None,
                        element=projected, window=w, started=started, preservation=preservation)
            self.changed(s)
            self.focus(s, w, tool, args, by, "done")
            phase("record")
            # Where an action's time went (L9b: game key presses took 1-10 s; the press itself is ~0.1 s).
            value = {**value, "_meta": {**value.get("_meta", {}), "neyvia/preservation": preservation, "neyvia/phasesMs": {**phases, "total": round((time.perf_counter() - entered) * 1000)}}}
            if by == "agent" and not s.get("_ephemeral") and not INTERNAL.get():
                from .cua_task import task_for
                task_for(self, s, w).watch_after(value)
            if replay_key:
                self.replays[replay_key] = {"hash": request_hash, "result": value}
                if len(self.replays) > 1000: self.replays.pop(next(iter(self.replays)))
            if not s.get("_ephemeral") and w["processName"] not in s.setdefault("_announcedApps", set()):
                s["_announcedApps"].add(w["processName"])
                bus_for(self.root).emit("cua.session", {"sessionId": s["id"], "owner": s.get("owner"), "app": w["processName"], "title": w["title"]})
            return self.meta(value, s, client)

    @staticmethod
    def moved(s, window_id, tool, args):
        """Remember when something last happened in this window that can put the focus elsewhere or show another page:
        anything but plain characters and arrow keys (typing_target reads the window again after it)."""
        if tool != "scroll":  # and an Allow waiting in this session was for what its window said before this
            for row in [*s.get("approvals", []), *s.get("approvalDecisions", [])]:
                row["moved"] = True
        key = str(args.get("key") or "").strip()
        plain = (not re.search(r"[\t\r\n]", str(args.get("text") or "")) if tool == "type_text" else
                 tool == "press_key" and (len(key) == 1 or key.casefold().removeprefix("arrow") in {"up", "down", "left", "right"}))
        if not plain:
            s.setdefault("_moved", {})[int(window_id)] = time.monotonic()

    def typing_target(self, s, w, snap, tool, args):
        """(the window's controls as they are now, None), or a refusal, before text or a key that names no control: it
        goes to whatever has the focus. A password field is the person's to fill in, with a token or without one."""
        keys = " ".join(str(args.get(k) or "") for k in ("keys", "modifier", "modifiers", "key"))
        writes = (tool == "type_text" or pressed_key(tool, args) == "space" or (tool == "press_key" and len(str(args.get("key") or "").strip()) == 1)
                  or bool(re.search(r"ctrl\W+v\b|shift\W+insert", keys, re.I)))
        if not writes and not pressed_key(tool, args):
            return snap, None
        rows, read = snap["data"].get("elements") or [], snap.get("began", snap["at"])
        guarded = any(e.get("protected") for e in rows)
        # >=: Windows' clock moves only every 16 ms, so a change in the same moment as the reading counts as after it.
        moved = max((s.get("_moved") or {}).get(int(w["windowId"]), 0), s.get("_gaveBackAt", 0)) >= read
        # Reading Excel or Word takes seconds, and their password question is a window of its own. A game or canvas (no
        # controls) is read again at most every five seconds: its keys must stay quick.
        from .cua_adaptation import usable
        quick = app_name(w["processName"]) in {"excel", "winword"} or (time.monotonic() - read < 5 and not usable(rows))
        if guarded or (moved and not quick):
            from .cua_adaptation import QUIET
            quiet = QUIET.set(True)
            try:
                fresh = self.snapshot(s, w, image=False)
            except Exception:  # noqa: BLE001 - what cannot be read is not typed into blindly
                fresh = {"isError": True}
            finally:
                QUIET.reset(quiet)
            data = fresh.get("structuredContent") or {}
            if fresh.get("isError") or not isinstance(data.get("elements"), list):
                return snap, refusal("inspect_first", "The window changed since you last looked and could not be read just now. Look at it (get_window_state), then type.")
            snap = {**snap, "data": {**snap["data"], "elements": data["elements"]}}
            guarded = any(e.get("protected") for e in data["elements"]) or (guarded and data.get("elements_complete") is False)
        if not writes:
            return snap, None
        if guarded and tool == "type_text" and re.search(r"[\t\r\n].", str(args.get("text") or ""), re.S):
            return snap, refusal("protected_field", "This window has a password field, and Tab or Enter in the text could move the cursor into it. Fill in one field at a time, each named with its element_token.")
        focused = [e for e in snap["data"].get("elements") or [] if e.get("focused")]
        if any(e.get("protected") for e in focused):
            return snap, refusal("protected_field", "The cursor is in a password field, which only the person fills in. Offer them the window with preview_offer.")
        if guarded and not any(e.get("role") not in {"Window", "Pane", "Custom"} for e in focused):
            return snap, refusal("protected_field", "This window has a password field and it is not clear where the cursor is. Name the field you mean with its element_token; only the person fills in the password.")
        return snap, None

    def launch_question(self, s, by, grant, executable, argv):
        """None when this launch may start, else the refusal to return. A program started here runs with the person's own
        rights, whatever the chat itself is limited to, so a chat without full access asks for everything beyond opening
        the installed app on a document (cua_policy.plain_launch). A yes covers exactly this file and these arguments."""
        if by in {"owner", "remote"}:
            return None
        from .cua_policy import opens_neyvia, plain_launch
        if opens_neyvia(argv):
            return refusal("app_not_allowed", "That is Neyvia's own page, which only the person opens. Use Neyvia's tools instead.")
        if self.access(s)["automatic"]:
            return None
        name = str(grant["app"]).replace("\\", "/").split("/")[-1]
        try:
            profiles = self.native.isolation().profile_root
        except (ValueError, RuntimeError, OSError) as exc:
            return refusal("isolated_launch_unavailable", str(exc) + ". Call cua.state; no owner-desktop fallback was attempted.")
        try:
            installed = launch_path(name)
        except (ImportError, OSError):  # this computer keeps no register of installed programs
            installed = None
        if plain_launch(executable, argv, installed, profiles):
            return None
        pin = None
        try:
            if not str(executable).startswith(("\\\\", "//")):  # a network address is not opened before the answer
                with open(executable, "rb") as source:
                    pin = hashlib.file_digest(source, "sha256").hexdigest()
        except OSError:
            pass  # the launch itself says what is wrong with the file
        shown = " ".join('"' + a + '"' if " " in a else a for a in argv)
        decision = self.approval(s, "action", "start " + str(executable) + (" with " + shown if shown else "") +
                                 ". It runs with your own rights, not this chat's limits", tool="launch_app", app=name,
                                 binding=[str(executable), *argv, pin])
        if decision == "allow":
            return None
        if decision == "cancelled":
            return refusal("session_ended", "The session ended before the request was queued. Call start_session(app=\"<app>\") for a new app-scoped session.")
        if decision == "deny":
            return refusal("denied_by_user", "The person said no to starting this program.")
        return refusal("approval_pending", "The person is asked first, because this is more than opening the installed app on a document. The request"
                       " waits in the owner's inbox, bell or Preview pane. After Allow, send the same launch_app again; another file or argument asks again.")

    def paused_hint(self, s):
        if s.get("pausedReason") == "backend_restarted":
            return "The backend restarted. Call start_session(app=...) to reconnect this private session, then launch_app and register_window for its new window."
        return "The person has control of this session. Use preview_wait until they press Give back. Full access never overrides Take over."

    def offer_live(self, target, args, by=None):
        from .live_view import LiveError, offer_target
        try:  # the broker already exists in the service; a build offer reaches it through its root
            return offer_target(self.root, None, {"target": target, "note": args.get("note") or ""}, by=str(by or "Your agent")[:80], own=True)
        except LiveError as exc:
            raise ValueError(exc.message) from exc

    def preview_tool(self, s, tool, args):
        if tool == "preview_log":
            rows = [r for r in self.log if r["sessionId"] == s["id"] and r["seq"] > int(args.get("since_seq", 0))]
            return {"session": s["id"], "entries": rows[:max(1, min(200, int(args.get("limit", 200))))], "next_seq": self.sequence}
        if tool == "preview_wait":
            end = time.monotonic() + min(600000, max(0, int(args.get("timeout_ms", 30000)))) / 1000
            while s["control"] == "owner" and s["status"] != "ended" and time.monotonic() < end and not self.stopped.wait(0.1):
                pass
            return {"control": s["control"], "note": s.get("_note"), "timedOut": s["control"] == "owner"}
        if tool == "preview_note":
            self.record(s, "agent", "note", text=str(args.get("text", ""))[:500]); return {"recorded": True}
        if tool == "preview_offer":
            if args.get("window_id") is None:
                raise ValueError("Give window_id (a window of this session) or build: true")
            return self.offer_live(f"app:{s['id']}:{int(args['window_id'])}", args, (s.get("owner") or {}).get("title"))
        if tool == "preview_show":
            bus_for(self.root).emit("pane.show", {"kind": "preview", "target": s["id"]}); return {"shown": True}
        if tool == "request_app":
            decision = self.approval(s, "app", "Allow " + str(args.get("app")) + ": " + str(args.get("reason", ""))[:200], app=args.get("app"))
            return {"allowed": decision == "allow", "code": None if decision == "allow" else "session_ended" if decision == "cancelled" else "denied_by_user" if decision == "deny" else "approval_pending"}
        raise ValueError("Unknown preview operation")

    @staticmethod
    def open_on_mac(path, ext):
        """There is no hidden desktop on a Mac: the document the person clicked opens in its usual app, as from Finder.
        Documents only. There is no session, so the id is empty."""
        if ext == ".exe":
            raise ValueError(f"{path.name} is a Windows program; it can't run on a Mac")
        if ext not in {*OPEN_WITH, ".pptx", ".ppt"}:
            raise ValueError(f"Neyvia doesn't know an app for {ext or 'this kind of'} file")
        done = subprocess.run(["/usr/bin/open", str(path)], capture_output=True, text=True, timeout=30)
        if done.returncode:
            raise ValueError(f"No app on this Mac could open {path.name}")
        return {"id": "", "openedInApp": True, "personSees": f"{path.name} opens in its usual app on this Mac."}

    def open_file(self, args):
        """Paul's Open in Preview: the real program (Word, Excel, or the .exe itself: an installer, a game build)
        starts on Neyvia's hidden agent desktop, in a computer-use session of its own that the Preview pane shows live
        and that he (or an agent he hands it to) drives there. Never a file viewer, never a window on his screen."""
        path = Path(str(args.get("path") or "")).expanduser()
        if not path.is_absolute() or not path.is_file():
            raise ValueError("Open in Preview needs a file on this PC")
        path = path.resolve()
        ext = path.suffix.casefold()
        if sys.platform == "darwin":
            return self.open_on_mac(path, ext)
        desktop = self.native.isolation()
        if ext == ".exe":
            executable, argv, title = desktop.admit_owner_program(path), [], path.stem
        elif ext in OPEN_WITH:
            executable = installed_program(OPEN_WITH[ext])
            if not executable:
                raise ValueError(f"{PROGRAM_NAMES[OPEN_WITH[ext]]} is not installed on this PC, so {path.name} can't open in Preview")
            argv, title = ["/x", str(path)], path.name  # /x: a separate Office instance, never Paul's own window
        elif ext in {".pptx", ".ppt"}:
            raise ValueError("PowerPoint runs as one shared instance, so it can't be kept apart on the hidden desktop yet")
        else:
            raise ValueError(f"Neyvia doesn't know a program for {ext or 'this kind of'} file to open in Preview")
        client = {"chatId": str(args.get("chatId") or "owner-preview"), "app": "neyvia", "title": title}
        # Earlier Open in Preview sessions whose program has closed (or that a restart left without a process) are
        # over: end them, so they neither fill the session limit nor sit in the list as "active" with no window.
        for old in list(self.sessions.values()):
            if old["status"] != "ended" and old.get("openedFile") and (old.get("owner") or {}).get("chatId") == client["chatId"]:
                try:
                    self.refresh(old)
                except Exception:
                    pass
                if not old.get("windows"):
                    with self.lock:
                        old.update(status="ended", control="owner", approvals=[])
                        if self._live:
                            self._live.stop_session(old["id"])
                        self.forget(old)
                        self.changed(old)
        s = self.new_session([executable], client)
        with self.lock:
            s["allow"][-1]["exe"] = executable
            s["openedFile"] = {"path": str(path), "program": Path(executable).name, "by": "owner", "at": now()}
            # Paul opened it to use it himself: he drives until he hands it to an agent (control "agent").
            s.update(control="owner", pausedReason="opened_by_owner")
        started = time.perf_counter()
        try:
            process = self.native.launch([executable, *argv], cwd=str(path.parent), environment="agent-desktop",
                                         env=steam_game_env(executable))
        except (ValueError, RuntimeError, OSError) as exc:
            with self.lock:
                s["status"] = "ended"
                self.changed(s)
            if getattr(exc, "winerror", None) == 740:
                raise ValueError(f"{path.name} asks for administrator rights; Neyvia can't run it on the hidden desktop") from exc
            raise ValueError(f"{Path(executable).name} could not start on the hidden desktop: {exc}") from exc
        try:
            import psutil
            launched_at = psutil.Process(process.pid).create_time()
        except Exception:  # noqa: BLE001 - exited at once: the watch below ends the session
            launched_at = 0
        with self.lock:
            # The program's own process tree is this session's (allowed, close_opened); a restart checks it by pid.
            s.update(pid=process.pid, pidStarted=launched_at, program=Path(executable).name)
            s.pop("_tree", None)
        self.refresh(s)
        self.record(s, "owner", "launch_app", {"app": Path(executable).name, "args": argv}, {"pid": process.pid, "route": "agent-desktop",
                    "summary": f"Opened {path.name} in Preview"}, status="ok", started=started)

        def watch():
            # Office takes a few seconds to show its window: keep the session's window list current meanwhile.
            for _ in range(60):
                if self.stopped.is_set() or s["status"] == "ended":
                    return
                try:
                    if any(r["title"] for r in self.refresh(s)):
                        return
                except Exception:
                    pass
                time.sleep(0.5)
        threading.Thread(target=watch, name=f"cua-open-file:{s['id']}", daemon=True).start()
        return {**self.public(s), "pid": process.pid, "program": Path(executable).name, "file": str(path),
                "personSees": f"{path.name} opens in {PROGRAM_NAMES.get(Path(executable).name.casefold(), Path(executable).stem)} "
                            "on Neyvia's hidden desktop; the Preview pane shows it live."}

    def install_driver(self, args):
        """Owner-started, one at a time: stage the pinned, hash-checked helper in the shared
        per-user runtime (a 31 MB download, or a verified local copy) in the background."""
        from .cua_upstream import WINDOWS_ONLY, install_runtime, runtime_status
        if os.name != "nt":
            raise ValueError(WINDOWS_ONLY)
        with self.lock:
            if self._driver_setup.get("state") == "running":
                return {"install": dict(self._driver_setup)}
            if runtime_status()["available"]:
                self._driver_setup = {"state": "done", "at": time.time()}
                return {"install": dict(self._driver_setup)}
            self._driver_setup = {"state": "running", "startedAt": time.time()}
        # An offline or managed PC can point Neyvia at a verified copy instead of the 31 MB download.
        source = args.get("source") or os.environ.get("NEYVIA_CUA_DRIVER_SOURCE")

        def run():
            try:
                result = install_runtime(Path(source) if source else None)
                value = {"state": "done", "at": time.time(), "runtime": result["runtime"], "downloaded": result["downloaded"]}
            except Exception as exc:  # noqa: BLE001 - reported to the owner in plain words
                text = str(exc)
                plain = ("The download didn't finish. Check the internet connection and try again."
                         if any(word in text.lower() for word in ("urlopen", "timed out", "connection", "network", "getaddrinfo"))
                         else "The helper couldn't be set up: " + text[:200])
                value = {"state": "failed", "at": time.time(), "error": plain}
            with self.lock:
                self._driver_setup = value

        threading.Thread(target=run, name="cua-driver-setup", daemon=True).start()
        return {"install": dict(self._driver_setup)}

    def request(self, op, args=None, *, owner=False):
        args = dict(args or {})
        if op in OWNER_OPS and not owner:
            raise ValueError("Only the PC owner can grant native app access, approve or give back")
        if op == "state": return self.state(args, agent=not owner)
        if op in {"start_session", "end_session", "register_window"}:
            return self.driver({"tool": op, "arguments": args, "sessionId": args.get("sessionId"), "client": args.get("client")})
        if op == "end":
            s = self.session(args)
            self.end_session(s)
            return self.public(s)
        if op == "install_driver": return self.install_driver(args)
        if op == "native":
            client = canonical_client(args.get("client") or {})
            if not client.get("chatId") or client.get("app") != "neyvia":
                raise ValueError("A bound Neyvia chat identity is required")
            name, arguments = str(args.get("name") or ""), args.get("arguments") or {}
            if not name.startswith("cua.") or name.removeprefix("cua.") not in {d[0].removeprefix("cua.") for d in DEFINITIONS}:
                raise ValueError("Unknown native CUA tool")
            return native_request(self, name, arguments, client)
        if op == "apps": return self.upstream.call("list_apps", {}).get("structuredContent")
        if op == "driver": return self.driver(args)
        if op == "open":
            apps = args.get("apps", [])
            if not isinstance(apps, list) or len(apps) > 8 or any(not isinstance(a, str) for a in apps): raise ValueError("Choose up to eight explicit app names")
            client = {"chatId": args.get("chatId") or "native", "app": args.get("app") or "neyvia", "title": args.get("title") or "Computer use"}
            return self.public(self.new_session(apps, client))
        if op == "open_file": return self.open_file(args)
        if op == "games":  # they run on the hidden desktop, which only Windows has
            return {"games": steam_games() if os.name == "nt" else [], "supported": os.name == "nt"}
        if op == "windows" and not args.get("sessionId") and not self.sessions:
            return {"windows": []}
        s = self.session(args)
        if op in {"task.run", "task_run"}:
            from .cua_task import run
            return run(self, s, args)
        if op == "windows": return {"windows": self.refresh(s)}
        if op == "prepare":
            # The owner's button went down on the live preview: observe the window now, so the click on release does
            # not wait for it (owner_point). Read-only, like hover.
            w = self.target(s, args)
            self._hold_live(s, w["windowId"])
            try:
                self.snapshot(s, w, image=False)
            except TimeoutError:
                return {"prepared": False}
            return {"prepared": True}
        if op == "live":
            # The owner takes the window over live (live_app.py: its own picture up to 60 fps, his mouse and keys
            # back, all on the agent desktop). The agent pauses as for Take over; control mode "agent" hands it back.
            from .live_app import open_live
            key = open_live(self, s["id"], args.get("windowId", args.get("window_id")))
            s["_handovers"] = s.get("_handovers", 0) + 1  # an offer hands back only what nobody took over since (live_view)
            self.pause(s, "take_over")
            return {"key": key, "kind": "app", "command": "connected_live_command", "session": self.public(s)}
        if op in OWNER_OPS:
            with self.lock:
                if op == "control":
                    s["_handovers"] = s.get("_handovers", 0) + 1
                    if args.get("mode") in {"owner", "paul"}: self.pause(s, "take_over")
                    elif args.get("mode") == "agent":
                        _, s["_inputMarker"] = self.marker(); s.update(control="agent", pausedReason=None, _note=str(args.get("note") or "")[:1000] or None)
                        self.record(s, "owner", "control", text="Gave back control" + (": " + s["_note"] if s["_note"] else ""))
                        s["_gaveBackAt"] = time.monotonic()  # the cursor may be anywhere now (typing_target)
                    else: raise ValueError("Control mode must be owner or agent")
                elif op == "allow":
                    if args.get("allowed") is True: self.grant(s, args["app"])
                    elif args.get("allowed") is False:
                        s["allow"] = [a for a in s["allow"] if app_name(a["app"]) != app_name(args["app"])]
                        for key in list(self.frames):
                            if key[0] == s["id"]: self.frames.pop(key)
                        s["windows"] = []
                    else: raise ValueError("allowed must be boolean")
                    self.record(s, "owner", "allow", args, text="App allow-list changed")
                elif op == "foreground":
                    if not isinstance(args.get("allowed"), bool): raise ValueError("allowed must be boolean")
                    if args["allowed"]:
                        raise ValueError("Foreground delivery is disabled; use the isolated preview")
                    s["foreground"] = args["allowed"]
                elif op == "approve":
                    a = next((a for a in s["approvals"] if a["id"] == args.get("approvalId")), None)
                    if not a or s["status"] == "ended": raise ValueError("This request is no longer pending; refresh the inbox")
                    if args.get("decision") not in {"allow", "deny"}: raise ValueError("Choose allow or deny")
                    decision = args["decision"]
                    if a["kind"] == "app_visibility":
                        record = self.app_permissions[a["app"]]
                        record.update(status="allowed" if args["decision"] == "allow" else "denied", decidedAt=now())
                        atomic_write_json(self.directory / "app-permissions.json", self.app_permissions)
                    if args["decision"] == "allow":
                        if a["kind"] in {"app", "session"} and a.get("app"): self.grant(s, a["app"])
                        if a["kind"] == "session":
                            self.activate_session(s)
                    elif a["kind"] == "session":
                        s.update(status="ended", control="owner")
                    if a["kind"] in {"action", "app"}:
                        # The agent's retry of this exact request reads the answer once (approval()).
                        s.setdefault("approvalDecisions", []).append({"requestKey": a.get("requestKey"), "decision": decision,
                                                                             **{k: a[k] for k in ("agreed", "moved") if k in a}})
                    s["approvals"].remove(a)
                    self._history(s, {**a, "decision": "allowed" if decision == "allow" else "denied"})
                    self.record(s, "owner", "approval", text=("Allowed" if args["decision"] == "allow" else "Denied") + " the request")
                self.changed(s)
            if op != "input": return self.public(s)
        client = s.get("owner") or {"chatId": "native", "app": "neyvia"}
        if op == "input":
            tool = args.get("kind")
            if tool not in ACTIONS: raise ValueError("Unsupported preview input")
            a = {k: v for k, v in args.items() if k not in {"sessionId", "kind", "windowId", "captureId", "frameSeq"} and v is not None}
            a["window_id"] = args["windowId"]
            capture = args.get("captureId")
            if not capture and args.get("frameSeq") is not None:
                # The live preview names the frame Paul saw by its stream sequence (cua_live_frames).
                wanted = int(args["frameSeq"])
                row = next((r for r in reversed(self.displayed_frames.get((s["id"], str(args["windowId"])), []))
                            if r.get("live") and r["metadata"].get("seq") == wanted), None)
                capture = row["metadata"]["captureId"] if row else "live-expired"
            if capture and str(capture).startswith("live-") and tool not in {"click", "scroll"}:
                # Only clicks and scrolls are resolved against the pixels shown (owner_point); keys go to the control
                # Paul chose last, and the remaining pointer tools keep their own checks.
                capture = None
            if capture: a["capture_id"] = capture
            original_capture = a.get("capture_id")
            feed = self._hold_live(s, args["windowId"])
            with self.action_lock:
                before_sequence = self.sequence
                value = None
                try:
                    value = self.driver({"tool": tool, "arguments": a, "sessionId": s["id"], "client": client}, by="owner")
                finally:
                    if feed is not None:
                        feed.release_input(reached=bool(value) and not value.get("isError"))
                row = next((r for r in reversed(self.log) if r["seq"] > before_sequence and r["sessionId"] == s["id"] and r["by"] in {"owner", "remote"} and r["tool"] == tool), None)
                if row is None:
                    row = self.record(s, "owner", tool, a, value.get("structuredContent"), status="refused")
            return {**row, "captureId": original_capture}
        if op in {"adapt", "flow"}:
            w = self.target(s, args)
            with self.action_lock:
                return self.adaptation.adapt(s, w, args) if op == "adapt" else self.adaptation.flow(s, w, args["steps"])
        if op in {"capture", "snapshot", "inspect", "verify"}:
            w = self.target(s, args)
            if op == "verify":
                value = self.driver({"tool": "verify_state", "arguments": {"pid": w["pid"], "window_id": int(w["windowId"]), "expect": args["expect"], "timeout_ms": args.get("timeout_ms", 5000)}, "sessionId": s["id"], "client": client})
                return {**value.get("structuredContent", {}), "_meta": value.get("_meta", {})}
            deadline = self.observation_deadline(args)
            while True:
                try:
                    # A picture-only capture locks only to store (snapshot); element reads keep the whole read locked.
                    with (self.action_lock if op != "capture" else contextlib.nullcontext()):
                        value = self.snapshot(s, w, image=op != "inspect", elements=op != "capture", max_elements=args.get("max_elements", 256))
                    break
                except TimeoutError:
                    # Hover and refresh are read-only. Recover from a cold
                    # provider within the same bounded observation budget.
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(.02)
            if value.get("isError"): raise ValueError("Background capture/inspection unavailable: " + str(value.get("content"))[:250])
            if op != "capture":
                data = value.get("structuredContent") or value
                if op == "inspect" and args.get("query"):
                    query = str(args["query"]).casefold()
                    data = {**data, "elements": [e for e in data.get("elements", [])
                            if query in str(e.get("label", "")).casefold() or query in str(e.get("role", "")).casefold()]}
                if op == "inspect" and args.get("diff_only"):
                    if s.get("_ephemeral"):
                        raise ValueError("CL-State persistence requires a local recording-enabled session")
                    return self.adaptation.cl_state(s, w, data, args)
                return data
            frame = self.frames.get((s["id"], str(w["windowId"])))
            if not frame: raise ValueError("Background capture unavailable")
            return {**frame["metadata"], **({"path": frame["path"]} if "path" in frame else {}), "sha256": frame["sha256"]}
        if op in {"action", "log", "wait"}:
            sent_at = time.monotonic()
            value = self.driver({"tool": args["tool"] if op == "action" else "preview_" + op, "arguments": args.get("args", {}) if op == "action" else args, "sessionId": s["id"], "client": client})
            if op == "action" and args.get("tool") in ACTIONS and self._live and not value.get("isError"):
                # The agent's action reached the app: the watched feed times how long until its result is on screen.
                inner = args.get("args") or {}
                window = inner.get("window_id", inner.get("windowId", (inner.get("target") or {}).get("window_id")))
                feed = self._live.get(s["id"], window) if window is not None else None
                if feed is not None:
                    # Timed from when the action was sent: its change may already be on screen when the call returns
                    # (actions wait for their own check), and the next change after that is unrelated.
                    feed.mark_input(at=max(sent_at, s.pop("_dispatchedAt", sent_at)))
            return {**value.get("structuredContent", {}), "_meta": value.get("_meta", {})}
        raise ValueError("Unknown CUA operation")


_SERVICES, _LOCK = {}, threading.Lock()
RECEIPTS_BYTES = 8 * 1024 * 1024  # the computer-use log kept on disk; trimmed when the service starts
DISPLAYED_FRAMES = 96  # frames admitted for owner clicks per window: live frames come up to 60 a second
PREPARED_S = 0.6       # an observation made when the owner's button went down serves the click on release this long
LIVE_OBSERVE_S = 2.0   # live frames without a matching observation ask for one at most this often per window
LIVE_REFRESH_S = 5.0   # ...and changing live frames ask again once the observation they carry is older than this
LIVE_PARTIAL_S = 10.0  # ...or this, when the last read was partial (UI Automation ran out of time)


def service_for(root):
    key = str(Path(root).resolve())
    with _LOCK:
        created = key not in _SERVICES
        if created: _SERVICES[key] = CuaService(root)
        service = _SERVICES[key]
    if created:
        # Every native session is mirrored and kept as a time-lapse, watched or not.
        from .neyvia_agentview import view_for
        view_for(root)
    return service


def call(workspace, name, args):
    client = canonical_client(NATIVE_CLIENT.get() or {"chatId": "native", "app": "neyvia"})
    if getattr(workspace, "backend", None) is None and os.environ.get("NEYVIA_UI_BACKEND_URL"):
        from .neyvia_cua_mcp import CuaMCPServer
        bridge = CuaMCPServer()
        bridge._authenticate()
        return bridge._http("/api/ui/cua", {"op": "native", "args": {"name": name, "arguments": args, "client": client}}, timeout=610 if name == "cua.wait" else 130)
    return native_request(service_for(workspace.bus.root), name, args, client)


def native_request(service, name, args, client):
    op = name.removeprefix("cua.")
    if op == "state" and not args.get("sessionId"):
        selected = next((s for s in reversed(list(service.sessions.values()))
                         if all(canonical_client(s.get("owner") or {}).get(k) == client.get(k) for k in ("chatId", "app"))), None)
        if selected:
            args = {**args, "sessionId": selected["id"]}
    if op in {"start_session", "end_session", "register_window"}:
        value = service.driver({"tool": op, "arguments": args, "sessionId": args.get("sessionId"), "client": client})
        data = dict(value["structuredContent"])
        identity = (value.get("_meta", {}).get("neyvia/preview") or {}).get("session") or data.get("session")
        if identity in service.sessions and (not value.get("isError") or data.get("error", {}).get("code") == "approval_pending"):
            session = service.sessions[identity]
            return {**data, "session": identity, "status": session["status"], "control": session["control"],
                    "effect": data.get("effect") or "confirmed", "approvals": service.public(session)["approvals"]}
        if value.get("isError"):
            raise ValueError(str(data.get("error", {}).get("code") or "refused") + ": " + str(data.get("summary") or ""))
        return data
    if op != "state":
        session = service.session(args, client)
        if session["status"] == "ended" and op not in {"log", "wait"}:
            raise ValueError("session_ended")
    return service.request(op, args, owner=False)


def handle_command(root, command, payload, *, owner=False):
    if command not in COMMANDS: raise ValueError("Unknown CUA command")
    return service_for(root).request(command.removeprefix("cua_").removesuffix("_command"), payload, owner=owner)


def serve_http(backend, handler, parsed, method):
    from .web_backend import _json_response, _read_json_body, _apply_security_headers, _send_cors_headers
    query, suffix = {k: v[0] for k, v in parse_qs(parsed.query).items()}, parsed.path.removeprefix("/api/ui/cua").strip("/")
    session = backend.authenticated_session(handler)
    if not session or str(session.get("username", "")).casefold() != backend.username.casefold():
        _json_response(handler, 403, {"ok": False, "error": "The PC owner's account is required for native preview"}); return
    from .neyvia_remote import _loopback, _origin
    from .web_backend import DESKTOP_SHELL_ORIGINS
    # The desktop app's own page (tauri.localhost) is this PC too; it was refused here, so Preview never worked in the app.
    desktop = str(handler.headers.get("Origin") or "").strip() in DESKTOP_SHELL_ORIGINS
    # The owner answers a screen-control request and sets a project's choice from the bell on any of his devices.
    owner_route = (suffix == "project-policy" and method in {"GET", "POST"}) or (suffix == "approvals" and method == "POST")
    same_origin_read = owner_route and method == "GET" and handler.headers.get("Sec-Fetch-Site") == "same-origin"
    if (not owner_route and not _loopback(handler.client_address[0])) or not (desktop or same_origin_read or _origin(handler)):
        _json_response(handler, 403, {"ok": False, "error": "Native preview is host-local; use the explicitly enabled remote route"}); return
    from .neyvia_browser import from_person
    by_person = from_person(handler)
    person_only = {"ok": False, "error": "Answer this in Neyvia's own window or on your phone.", "code": "person_required"}
    if owner_route and method == "POST" and not by_person:  # an agent's own script never answers for the person
        _json_response(handler, 403, person_only); return
    try:
        if suffix == "project-policy":
            from .cua_policy import project_policy
            if method == "GET":
                value = project_policy(backend.root, query.get("path"))
            else:
                body = _read_json_body(handler)
                if set(body) != {"path", "policy"}:
                    raise ValueError("Supply path and policy only")
                value = project_policy(backend.root, body["path"], body["policy"])
            _json_response(handler, 200, {"ok": True, "data": value})
            return
        service = service_for(backend.root)
        if suffix == "approvals":
            body = _read_json_body(handler)
            if set(body) != {"sessionId", "approvalId", "decision"}:
                raise ValueError("Supply sessionId, approvalId and decision only")
            _json_response(handler, 200, {"ok": True, "data": service.request("approve", body, owner=True)})
            return
        if method == "GET" and suffix == "stream": stream(service, handler, query); return
        if method == "GET" and suffix == "live": live(service, handler, query); return
        if method == "GET" and suffix == "tools":
            from .neyvia_cua_mcp import agent_tools
            value = {"tools": agent_tools(service)}
        elif method == "POST":
            body = _read_json_body(handler)
            expected = (body.get("args") or {}).get("_expectedStateRoot")
            if expected and Path(expected).resolve() != Path(backend.root).resolve():
                raise ValueError("CUA desktop state root differs from the selected service")
            if str(body.get("op") or suffix) in {"approve", "allow"} and not by_person:
                _json_response(handler, 403, person_only); return
            selected = service.sessions.get(str((body.get("args") or {}).get("sessionId")))
            if selected and selected.get("_ephemeral"):
                raise ValueError("Use the remote route for this host-consented session")
            value = service.request(str(body.get("op") or suffix), body.get("args") or {}, owner=by_person and body.get("op") != "driver")
        elif method == "GET" and suffix == "frame":
            s, w = service.session(query), service.target(service.session(query), query)
            if s.get("_ephemeral"):
                raise ValueError("Use the remote route for this host-consented session")
            key = (s["id"], str(w["windowId"]))
            # The stream publishes captures. Fetching their image must not
            # emit another frame, which cancels the pane's pending Image load
            # and causes an endless request/capture/event loop.
            with service.action_lock:
                f = service.frames.get(key)
                if not f or not f.get("raw"):
                    service.request("capture", query, owner=True)
                    f = service.frames[key]
                if f.get("metadata", {}).get("unavailable"):
                    raise ValueError("Background capture unavailable")
                if query.get("seq"):
                    wanted = int(query["seq"])
                    f = next((row for row in reversed(service.displayed_frames.get(key, []))
                              if row["metadata"]["seq"] == wanted), None)
                    if not f:
                        raise ValueError("Displayed frame expired; wait for the next live frame")
            handler.send_response(200)
            for k, v in {"Content-Type": f["mimeType"], "Content-Length": str(len(f["raw"])), "Cache-Control": "no-store", "X-Frame-Seq": str(f["metadata"]["seq"]),
                         "X-Capture-Id": str(f["metadata"]["captureId"] or ""), "X-CUA-Frame-SHA256": f["sha256"]}.items(): handler.send_header(k, v)
            _apply_security_headers(handler); _send_cors_headers(handler); handler.end_headers(); handler.wfile.write(f["raw"]); return
        elif method == "GET" and suffix in {"state", "windows", ""}: value = service.request(suffix or "state", query, owner=True)
        else: raise ValueError("Unknown CUA route")
        _json_response(handler, 200, {"ok": True, "data": value})
    except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError): pass
    except (ValueError, KeyError, TypeError) as exc: _json_response(handler, 400, {"ok": False, "error": str(exc)[:500], "code": "invalid_request"})
    except (RuntimeError, OSError) as exc: _json_response(handler, 503, {"ok": False, "error": str(exc)[:500], "code": "driver_unavailable"})


def stream(service, handler, query):
    from .connected_sessions.api import _client_gone
    from .web_backend import _apply_security_headers, _send_cors_headers
    handler.send_response(200)
    for k, v in {"Content-Type": "text/event-stream", "Cache-Control": "no-store", "Connection": "keep-alive"}.items(): handler.send_header(k, v)
    _apply_security_headers(handler); _send_cors_headers(handler); handler.end_headers()
    cursor, identity = int(query.get("cursor") or handler.headers.get("Last-Event-ID") or 0), query.get("sessionId")
    def send(e):
        handler.wfile.write(("id: " + str(e["cursor"]) + "\ndata: " + json.dumps(e, ensure_ascii=False) + "\n\n").encode()); handler.wfile.flush()
    for s in list(service.sessions.values()):
        if not identity or s["id"] == identity: send({"cursor": cursor, "type": "session", "sessionId": s["id"], "data": service.public(s)})
    # Events only. Pictures come from the shared live feed (GET /api/ui/cua/live); this stream used to capture up to
    # 8 windows every 0.5 s per viewer under the action lock.
    keepalive = time.monotonic()
    while not service.stopped.wait(0.1) and not _client_gone(handler):
        for e in [e for e in list(service.events) if e["cursor"] > cursor]:
            if not identity or e["sessionId"] == identity: send(e)
            cursor = max(cursor, e["cursor"])
        if time.monotonic() - keepalive >= 5:
            handler.wfile.write(b": keep-alive\n\n"); handler.wfile.flush(); keepalive = time.monotonic()


def live(service, handler, query):
    """The window's live picture: NXLF JPEG frames (live_view.stream), newest only, from the one shared feed."""
    import socket
    from . import live_view
    from .connected_sessions.api import _client_gone
    from .web_backend import _apply_security_headers, _send_cors_headers
    s = service.session(query)
    if s.get("_ephemeral"):
        raise ValueError("Use the remote route for this host-consented session")
    if s["status"] != "active":
        raise ValueError("This computer-use session is not active")
    feed = service.live_frames.feed(s, service.target(s, query))
    handler.send_response(200)
    for k, v in {"Content-Type": "application/x-neyvia-live", "Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"}.items(): handler.send_header(k, v)
    _apply_security_headers(handler); _send_cors_headers(handler); handler.end_headers()
    handler.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    def write(data):
        handler.wfile.write(data); handler.wfile.flush()
    live_view.stream(feed.relay, write, lambda: _client_gone(handler))


def forward_desktop(root, command, payload, *, window=False):
    import http.cookiejar
    import urllib.request
    from .connected_sessions.forward import service_port
    base = f"http://127.0.0.1:{service_port()}"  # this PC's own service, on the port it runs on
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def post(path, body):
        with opener.open(urllib.request.Request(base.rstrip("/") + path, data=json.dumps(body).encode(), headers={
                "Content-Type": "application/json", **({"Origin": "tauri://localhost"} if window else {})}), timeout=135) as response: return json.load(response)
    post("/api/auth/local-session", {})
    answer = post("/api/ui/cua", {"op": command.removeprefix("cua_").removesuffix("_command"), "args": {**payload, "_expectedStateRoot": str(Path(root).resolve())}})
    return answer.get("data") or answer

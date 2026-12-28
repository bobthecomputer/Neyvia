"""Canonical owner preferences on the existing durable UI bus."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from .ui_command_bus import NOTICE_CHANNELS, earlier_installation_in, now, state_root
from .subprocess_utils import hidden_windows_subprocess_kwargs

COMMANDS = frozenset({"settings_get_command", "settings_update_command", "settings_setup_command", "settings_network_check_command",
                      "settings_background_save_command", "settings_background_get_command"})
LEVELS = ("suggest", "act-and-tell", "silent")
DENSITIES = ("calm", "workshop", "grove")
TOOL_UPDATES = ("ask", "off", "allow")
THEMES = {"forest": "dark", "morning": "light", "sunset": "sunset", "night-green": "night",
          "terminal": "terminal", "paper": "paper", "north-star": "star",
          "ember": "ember"}
# Settings > Look: typeface pair, text size and what sits behind the chats (the
# shell applies them; web/src/neyvia/next/nxLookModel.js keeps the same names and limits).
FONTS = ("neyvia", "windows", "inter", "geist", "editorial")
TEXT_SIZES = ("s", "m", "l")
BACKGROUND_KINDS = ("theme", "preset", "solid", "image")
# Follow the sun (Settings > Look; plan 29 THEMES2): off by default, offered only for themes with a day/night pair
# (nxThemeRegistry.js daypair). Sunrise and sunset are the person's own local times, "HH:MM".
SUN_DEFAULTS = {"follow": False, "intoNight": False, "sunrise": "07:00", "sunset": "19:30"}
SUN_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"
SUN_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
LOOK_DEFAULTS = {"font": "neyvia", "textSize": "m",
                 "background": {"kind": "theme", "preset": "", "color": "", "image": "", "dim": 0, "blur": 0},
                 "sun": SUN_DEFAULTS}
BACKGROUND_FILE = re.compile(r"^bg-[0-9a-f]{16}\.(png|jpg|webp)$")
DEFAULTS = {"density": "calm", "theme": "morning", "initiative": "suggest", "projectInitiative": {}, "localOnly": False,
            "toolAutoUpdate": "allow", "look": LOOK_DEFAULTS, "notifications": {}}  # harness CLIs stay current by default (Paul, 9 Oct); Settings can switch to ask or off
PATCH_SCHEMA = {"type": "object", "properties": {
    "density": {"type": "string", "enum": ["calm", "workshop", "grove"]},
    "theme": {"type": "string", "enum": list(THEMES)},
    "initiative": {"type": "string", "enum": list(LEVELS)},
    "projectInitiative": {"type": "object", "additionalProperties": {"type": "string", "enum": list(LEVELS)}},
    "localOnly": {"type": "boolean"}, "cleanup": {"type": "object"}, "nightShift": {"type": "object"}},
    "additionalProperties": False}
PATCH_SCHEMA["properties"]["notifications"] = {"type": "object"}
# Which model does which step of a chat turn (model_router.py); off by default, a hand-picked model is always kept.
DEFAULTS["modelRouting"] = {"enabled": False}
from .connected_sessions.folder_policy import DEFAULTS as FOLDER_DEFAULTS, SCHEMA as FOLDER_SCHEMA
DEFAULTS["newChatFolder"] = FOLDER_DEFAULTS
PATCH_SCHEMA["properties"]["newChatFolder"] = FOLDER_SCHEMA
PATCH_SCHEMA["properties"]["modelRouting"] = {"type": "object"}
# Clean-up of what Neyvia itself made and no longer needs (agent_cleanup.py): on by default because it takes nothing
# else by itself. PC-wide, so the saved value also lives in ~/.neyvia/file-cleanup/settings.json where sweeps read it.
from .agent_cleanup import DEFAULTS as FILE_CLEANUP_DEFAULTS
from .state_recovery import database_address
DEFAULTS["fileCleanup"] = FILE_CLEANUP_DEFAULTS
PATCH_SCHEMA["properties"]["fileCleanup"] = {"type": "object"}
PATCH_SCHEMA["properties"]["toolAutoUpdate"] = {"type": "string", "enum": ["ask", "off", "allow"]}
# New releases of the desktop program itself (src-tauri/src/app_update.rs). ask: say that one is ready, the person
# installs it. allow: also install it by itself, once no work runs and the window is not in use. off: do not look.
# A new installation asks. One from before this choice existed keeps installing them by itself.
APP_UPDATES = ("ask", "off", "allow")
DEFAULTS["appAutoUpdate"] = "ask"
PATCH_SCHEMA["properties"]["appAutoUpdate"] = {"type": "string", "enum": list(APP_UPDATES)}
# Where the one-GPU lock lives (gpulock.py with gpu.mutex / gpu.info): the Agents overview shows its holder and
# waiters. Empty = no GPU queue shown. A setting, not a plan folder written into the code (3 Dec).
DEFAULTS["gpuLock"] = {"folder": ""}
PATCH_SCHEMA["properties"]["gpuLock"] = {"type": "object", "additionalProperties": False, "properties": {"folder": {"type": "string", "maxLength": 1000}}}
# Whether a chat with one company's model may also be sent to another company's model for Neyvia's own background work:
# recaps, side checks, questions left unanswered (chat_sharing.py). Off, except on an installation that already worked
# that way. A chat on a model on this PC is never sent, whatever this says.
DEFAULTS["otherCompanyModels"] = False
PATCH_SCHEMA["properties"]["otherCompanyModels"] = {"type": "boolean"}
# Whether recaps of recent chats are written by themselves, before anyone opens them, with the person's own Codex plan
# (story_summary_fill.py). Off, except on an installation that already wrote them. A chat's Story asks for its own.
DEFAULTS["storyRecaps"] = False
PATCH_SCHEMA["properties"]["storyRecaps"] = {"type": "boolean"}
# Whether the mission watchdog's notices may go to the ntfy topic or Telegram chat that is set on this computer for any
# program (delivery_receipt.OUTSIDE_NAMES). Off, except where they already went there. A place chosen in Neyvia needs none.
DEFAULTS["outsideNotices"] = {channel: False for channel in NOTICE_CHANNELS}
PATCH_SCHEMA["properties"]["outsideNotices"] = {"type": "object", "additionalProperties": False, "properties": {
    channel: {"type": "boolean"} for channel in NOTICE_CHANNELS}}
PATCH_SCHEMA["properties"]["look"] = {"type": "object", "additionalProperties": False, "properties": {
    "font": {"type": "string", "enum": list(FONTS)}, "textSize": {"type": "string", "enum": list(TEXT_SIZES)},
    "background": {"type": "object", "additionalProperties": False, "properties": {
        "kind": {"type": "string", "enum": list(BACKGROUND_KINDS)}, "preset": {"type": "string", "maxLength": 40},
        "color": {"type": "string", "pattern": "^(#[0-9a-f]{6})?$"}, "image": {"type": "string", "maxLength": 40},
        "dim": {"type": "integer", "minimum": 0, "maximum": 90}, "blur": {"type": "integer", "minimum": 0, "maximum": 40}}},
    "sun": {"type": "object", "additionalProperties": False, "properties": {
        "follow": {"type": "boolean"}, "intoNight": {"type": "boolean"},
        "sunrise": {"type": "string", "pattern": SUN_PATTERN}, "sunset": {"type": "string", "pattern": SUN_PATTERN}}}}}
DEFINITIONS = [
    ("settings.get", "Read canonical persistent settings and enforced local-only status.", {}, []),
    ("settings.propose", "Propose settings to the PC owner; never applies without owner approval. Reuse the observed revision.",
     {"patch": PATCH_SCHEMA, "expectedRevision": {"type": "integer", "minimum": 0}}, ["patch", "expectedRevision"]),
    ("settings.setup", "Re-enter existing setup without erasing installation or credentials.", {}, []),
    ("settings.network_check", "Check local-only TCP, UDP, DNS, HTTP and child-process refusals. Runs only when local-only is on.", {}, []),
]


class SettingsConflict(ValueError):
    status = 409


def _state(db):
    from .connected_sessions.sidebar_cleanup import DEFAULT_POLICY
    from .nightshift_resources import DEFAULTS as RESOURCE_DEFAULTS
    values = {row["key"]: json.loads(row["value"]) for row in db.execute(
        "SELECT key,value FROM state WHERE key IN ('settings','cleanupPolicy','nightshift.resources','density','theme')")}
    saved = {**DEFAULTS, "otherCompanyModels": earlier_installation_in(db, "sharing"),
             "storyRecaps": earlier_installation_in(db, "recaps"), **values.get("settings", {})}
    outside = values.get("settings", {}).get("outsideNotices")
    outside = outside if isinstance(outside, dict) else {}
    saved["outsideNotices"] = {channel: outside[channel] if isinstance(outside.get(channel), bool) else earlier_installation_in(db, channel)
                               for channel in NOTICE_CHANNELS}
    density = values.get("density", {})
    saved["density"] = density.get("level", saved["density"]) if isinstance(density, dict) else saved["density"]
    saved["theme"] = {v: k for k, v in THEMES.items()}.get(values.get("theme"), saved["theme"])
    # Saved by a newer Neyvia with choices this version does not have: they read as the default here, and tool updates
    # and agent initiative as the careful choice. Otherwise every later change is refused because of a field nobody touched.
    for field, choices, instead in (("density", DENSITIES, DEFAULTS["density"]), ("theme", THEMES, DEFAULTS["theme"]),
                                    ("initiative", LEVELS, "suggest"), ("toolAutoUpdate", TOOL_UPDATES, "ask")):
        if not isinstance(saved[field], str) or saved[field] not in choices:
            saved[field] = instead
    if not isinstance(saved["localOnly"], bool):
        saved["localOnly"] = True  # what local_network_policy already makes of it
    levels = saved["projectInitiative"] if isinstance(saved["projectInitiative"], dict) else {}
    # A folder of another system (the state folder was moved from Windows to a Mac) is not a project here.
    saved["projectInitiative"] = {path: level if level in LEVELS else "suggest" for path, level in levels.items() if Path(path).is_absolute()}
    saved["cleanup"] = {**DEFAULT_POLICY, **values.get("cleanupPolicy", {})}
    saved["nightShift"] = {**RESOURCE_DEFAULTS, **values.get("nightshift.resources", {})}
    look = saved.get("look") if isinstance(saved.get("look"), dict) else {}
    saved["look"] = {**LOOK_DEFAULTS, **look, "background": {**LOOK_DEFAULTS["background"], **(look.get("background") or {})},
                     "sun": {**SUN_DEFAULTS, **(look.get("sun") if isinstance(look.get("sun"), dict) else {})}}
    for field, choices in (("font", FONTS), ("textSize", TEXT_SIZES)):
        if saved["look"][field] not in choices:
            saved["look"][field] = LOOK_DEFAULTS[field]
    if saved["look"]["background"].get("kind") not in BACKGROUND_KINDS:
        saved["look"]["background"] = dict(LOOK_DEFAULTS["background"])
    from .neyvia_notify import preferences
    saved["notifications"] = preferences(saved.get("notifications"))
    from .model_router import merged as routing_settings
    saved["modelRouting"] = routing_settings(saved.get("modelRouting"))
    chosen_updates = values.get("settings", {}).get("appAutoUpdate", "allow" if earlier_installation_in(db) else "ask")
    saved["appAutoUpdate"] = chosen_updates if chosen_updates in APP_UPDATES else "ask"
    from .agent_cleanup import merged as cleanup_merged, nothing_saved, saved_settings as cleanup_saved
    # The PC-wide file wins once it exists (another Neyvia root may have changed it); before that, this root's value.
    # When a crash damaged the file, no sweep runs: show it off, with this root's copy of the folders to keep.
    try:
        chosen = cleanup_saved()
    except ValueError:
        chosen = {**(values.get("settings", {}).get("fileCleanup") or {}), "enabled": False}
    saved["fileCleanup"] = cleanup_merged(chosen if chosen is not None else values.get("settings", {}).get("fileCleanup") or nothing_saved())
    return saved.pop("revision", 0), saved


def saved_theme(root):
    """The theme saved on this PC, as the shell's own id, for the page's first paint.
    None while nothing was ever saved (the browser's own choice stands) or when it cannot be read."""
    try:
        from .ui_command_bus import bus_for
        with bus_for(root).connect() as db:
            values = {row["key"]: json.loads(row["value"])
                      for row in db.execute("SELECT key,value FROM state WHERE key IN ('settings','theme')")}
        settings = values.get("settings") or {}
        if values.get("theme") in THEMES.values():  # a theme picked through the UI command wins, as in _state
            return values["theme"]
        return THEMES.get(settings.get("theme")) if settings.get("revision") else None
    except Exception:  # the page must load whatever state the settings store is in
        return None


def app_update_choice(root) -> str:
    """What the desktop program may do about a new release of itself. Local only: it does not look for one.
    Only reads: the program also asks when no service runs, or an earlier one."""
    path = state_root(Path(root)) / ".agent_control" / "ui_commands.sqlite3"
    if not path.is_file():
        return DEFAULTS["appAutoUpdate"]  # nothing was ever saved here
    with closing(sqlite3.connect(database_address(path), uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        _, settings = _state(db)
    return "off" if settings["localOnly"] else settings["appAutoUpdate"]


def get(service):
    from .local_network_policy import install, status
    install(service.bus.root, owner=service)
    with service.bus.connect() as db:
        revision, settings = _state(db)
    from .agent_cleanup import last_report
    from .delivery_receipt import problem_notices
    from .neyvia_sidebar_semantics import can_run
    report = last_report()
    last = report.get("last") or {}
    return {"revision": revision, "settings": settings, "network": status(),
            "setup": service.bus.get("settings.setup", {}),
            # Where a notice about a blocked or failed mission goes outside this computer, in plain words.
            "problemNotices": problem_notices(service.bus.root),
            # Whether this PC can group chats by subject (the sidebar's Sort).
            "sidebarSort": can_run(),
            # What the automatic clean-up removed last time, how much space came back, and the biggest things it kept.
            "fileCleanup": {"summary": last.get("summary", ""), "at": last.get("at"), "freedBytes": last.get("freedBytes", 0),
                            "freeAfter": last.get("freeAfter"), "diskFree": last.get("diskFree"), "removed": (last.get("removed") or [])[:12],
                            "kept": [row for row in last.get("kept") or [] if row.get("bytes", 0) >= 50 * 1024 ** 2][:12],
                            "protected": [row for row in last.get("kept") or [] if str(row.get("reason", "")).startswith("Protected:")][:40],
                            "totals": report.get("totals") or {}, "history": (report.get("history") or [])[-5:]}}


# Of the owner's settings another person's account gets how Neyvia looks and which parts are on. The rest stays the
# owner's: whoever knows the ntfy topic can read their notices and send them some, and folder names tell what they work on.
_MEMBER_SETTINGS = ("density", "theme", "look", "localOnly", "initiative", "toolAutoUpdate", "appAutoUpdate", "otherCompanyModels",
                    "storyRecaps", "outsideNotices", "cleanup")


def for_member(value):
    """An answer of ``get``, or a settings.changed event, as another person's account gets it. The parts that stay the
    owner's have the shape of an untouched setting, so a page reads them as before; the ntfy fields are left out."""
    from .model_router import merged as routing_settings
    from .neyvia_notify import preferences
    if not isinstance(value.get("settings"), dict):
        return value
    settings = value["settings"]
    notifications = {key: row for key, row in preferences(settings.get("notifications")).items() if key in {"webPush", "digest", "kinds"}}
    shown = {**{key: settings[key] for key in _MEMBER_SETTINGS if key in settings}, "notifications": notifications,
             "projectInitiative": {}, "modelRouting": routing_settings({"enabled": bool((settings.get("modelRouting") or {}).get("enabled"))}),
             "newChatFolder": {"mode": (settings.get("newChatFolder") or {}).get("mode", FOLDER_DEFAULTS["mode"]), "root": ""},
             "gpuLock": {"folder": ""},
             "fileCleanup": {**FILE_CLEANUP_DEFAULTS, "enabled": bool((settings.get("fileCleanup") or {}).get("enabled")), "keep": [], "protect": []}}
    if "nightShift" in settings:
        from .nightshift_resources import DEFAULTS as RESOURCE_DEFAULTS
        shown["nightShift"] = {**RESOURCE_DEFAULTS, "paused": bool((settings.get("nightShift") or {}).get("paused"))}
    result = {**value, "settings": shown}
    if "problemNotices" in result:
        result["problemNotices"] = []
    if "fileCleanup" in result:
        result["fileCleanup"] = {"summary": "", "at": None, "freedBytes": 0, "freeAfter": None, "diskFree": None, "removed": [], "kept": [],
                                 "protected": [], "totals": {}, "history": []}
    return result


def validate(current, patch):
    from .connected_sessions.sidebar_cleanup import DEFAULT_POLICY, normalize_policy
    from .nightshift_resources import validate_policy
    if not isinstance(patch, dict) or not patch or set(patch) - (set(DEFAULTS) | {"cleanup", "nightShift"}):
        raise ValueError("Give a nonempty settings patch with known fields")
    value = {**current, **patch}
    for field, choices in (("density", DENSITIES), ("theme", THEMES), ("initiative", LEVELS),
                           ("toolAutoUpdate", TOOL_UPDATES)):
        if not isinstance(value[field], str) or value[field] not in choices:
            raise ValueError("Unknown " + field)
    if not isinstance(value["localOnly"], bool):
        raise ValueError("localOnly must be boolean")
    for field in ("otherCompanyModels", "storyRecaps"):
        if not isinstance(value[field], bool):
            raise ValueError(field + " must be boolean")
    if "outsideNotices" in patch:
        outside = patch["outsideNotices"]
        if not isinstance(outside, dict) or set(outside) - set(NOTICE_CHANNELS) or any(type(chosen) is not bool for chosen in outside.values()):
            raise ValueError("outsideNotices takes ntfy and telegram, each true or false")
        value["outsideNotices"] = {**current["outsideNotices"], **outside}
    elif isinstance(patch.get("notifications"), dict) and "ntfyTopic" in patch["notifications"]:
        # The person just said in Neyvia where ntfy notices go, or that none do: the topic for other programs is out.
        value["outsideNotices"] = {**current["outsideNotices"], "ntfy": False}
    overrides = value["projectInitiative"]
    if not isinstance(overrides, dict) or len(overrides) > 200:
        raise ValueError("projectInitiative must be a map of at most 200 absolute project paths")
    for path, level in overrides.items():
        if not isinstance(path, str) or not Path(path).is_absolute() or level not in LEVELS:
            raise ValueError("Project initiative needs absolute paths and supported levels")
    value["projectInitiative"] = {str(Path(path).resolve()): level for path, level in overrides.items()}
    if "cleanup" in patch:
        cleanup = patch["cleanup"]
        if not isinstance(cleanup, dict) or set(cleanup) - set(DEFAULT_POLICY):
            raise ValueError("Unknown cleanup rule")
        if "autoArchive" in cleanup and not isinstance(cleanup["autoArchive"], bool):
            raise ValueError("autoArchive must be boolean")
        for field in ("noFolderDays", "projectDays", "tidyThreshold"):
            if field in cleanup and (not isinstance(cleanup[field], int) or isinstance(cleanup[field], bool)):
                raise ValueError(field + " must be an integer")
        value["cleanup"] = normalize_policy({**current["cleanup"], **cleanup})
    if "nightShift" in patch:
        value["nightShift"] = validate_policy(current["nightShift"], patch["nightShift"])
    if "appAutoUpdate" in patch and patch["appAutoUpdate"] not in APP_UPDATES:
        raise ValueError("Unknown appAutoUpdate")
    if "look" in patch:
        value["look"] = validate_look(current["look"], patch["look"])
    if "modelRouting" in patch:
        from .model_router import validate as validate_routing
        value["modelRouting"] = validate_routing(current.get("modelRouting") or {}, patch["modelRouting"])
    if "newChatFolder" in patch:
        from .connected_sessions.folder_policy import choose
        value["newChatFolder"] = choose(current.get("newChatFolder") or {}, patch["newChatFolder"])
    if "gpuLock" in patch:
        lock = patch["gpuLock"]
        folder = lock.get("folder", "") if isinstance(lock, dict) and set(lock) <= {"folder"} else None
        if not isinstance(folder, str) or folder.strip() and not Path(folder.strip()).is_absolute():
            raise ValueError("gpuLock.folder is an absolute folder path, or empty for none")
        value["gpuLock"] = {"folder": str(Path(folder.strip())) if folder.strip() else ""}
    if "fileCleanup" in patch:
        from .agent_cleanup import validate as validate_file_cleanup
        value["fileCleanup"] = validate_file_cleanup(current.get("fileCleanup") or {}, patch["fileCleanup"])
    if "notifications" in patch:
        from .neyvia_notify import validate_preferences
        value["notifications"] = validate_preferences(current["notifications"], patch["notifications"])
    return value


def validate_look(current, patch):
    """Merge a Look patch (font, textSize, background fields) into the saved look."""
    if not isinstance(patch, dict) or set(patch) - set(LOOK_DEFAULTS):
        raise ValueError("Unknown look field")
    background = patch.get("background", {})
    if not isinstance(background, dict) or set(background) - set(LOOK_DEFAULTS["background"]):
        raise ValueError("Unknown background field")
    sun = patch.get("sun", {})
    if not isinstance(sun, dict) or set(sun) - set(SUN_DEFAULTS):
        raise ValueError("Unknown follow-the-sun field")
    value = {**current, **{k: v for k, v in patch.items() if k not in ("background", "sun")},
             "background": {**current["background"], **background}, "sun": {**SUN_DEFAULTS, **current.get("sun", {}), **sun}}
    if value["font"] not in FONTS:
        raise ValueError("Unknown font; choose " + ", ".join(FONTS))
    if value["textSize"] not in TEXT_SIZES:
        raise ValueError("Text size is s, m or l")
    bg = value["background"]
    if bg["kind"] not in BACKGROUND_KINDS:
        raise ValueError("Background is theme, preset, solid or image")
    if not isinstance(bg["preset"], str) or not re.fullmatch(r"[a-z0-9-]{0,40}", bg["preset"]):
        raise ValueError("Unknown background preset")
    if not isinstance(bg["color"], str) or not re.fullmatch(r"(#[0-9a-f]{6})?", bg["color"]):
        raise ValueError("Background colour must look like #1a2b3c")
    if not isinstance(bg["image"], str) or (bg["image"] and not BACKGROUND_FILE.fullmatch(bg["image"])):
        raise ValueError("Unknown background image")
    for field, top in (("dim", 90), ("blur", 40)):
        if type(bg[field]) is not int or not 0 <= bg[field] <= top:
            raise ValueError(f"{field} must be a whole number from 0 to {top}")
    sun = value["sun"]
    for field in ("follow", "intoNight"):
        if type(sun[field]) is not bool:
            raise ValueError(f"{field} must be true or false")
    for field in ("sunrise", "sunset"):
        if not isinstance(sun[field], str) or not SUN_TIME.fullmatch(sun[field]):
            raise ValueError(f"{field} must look like 07:00")
    minutes = {f: int(sun[f][:2]) * 60 + int(sun[f][3:]) for f in ("sunrise", "sunset")}
    if minutes["sunset"] - minutes["sunrise"] < 240:
        raise ValueError("Sunset must be at least four hours after sunrise")
    needed = {"preset": "preset", "solid": "color", "image": "image"}.get(bg["kind"])
    if needed and not bg[needed]:
        raise ValueError(f"A {bg['kind']} background needs its {needed}")
    return value


# ---- your own background image (Settings > Look) ---------------------------

MAX_BACKGROUND_BYTES = 12 * 1024 * 1024
KEEP_BACKGROUNDS = 4
_IMAGE_KINDS = {"image/png": (".png", b"\x89PNG\r\n\x1a\n"), "image/jpeg": (".jpg", b"\xff\xd8\xff"), "image/webp": (".webp", b"RIFF")}


def background_dir(root):
    return Path(root) / ".neyvia" / "look"


def save_background(root, data_url):
    """Keep an uploaded background in the app's state folder; returns its file name."""
    match = re.fullmatch(r"data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=\s]+)", str(data_url or ""))
    if not match:
        raise ValueError("Choose a PNG, JPEG or WebP image")
    data = base64.b64decode(match.group(2), validate=False)
    extension, magic = _IMAGE_KINDS[match.group(1)]
    if not data.startswith(magic) or (extension == ".webp" and data[8:12] != b"WEBP"):
        raise ValueError("That file is not the image type it claims to be")
    if len(data) > MAX_BACKGROUND_BYTES:
        raise ValueError("Background images can be up to 12 MB")
    folder = background_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    name = "bg-" + hashlib.sha256(data).hexdigest()[:16] + extension
    target = folder / name
    if not target.exists():
        partial = folder / (name + ".part")
        partial.write_bytes(data)
        partial.replace(target)
    target.touch()
    # Only the few newest uploads are kept; the one just saved is always among them.
    others = sorted((p for p in folder.glob("bg-*") if BACKGROUND_FILE.fullmatch(p.name) and p.name != name),
                    key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in others[KEEP_BACKGROUNDS - 1:]:
        stale.unlink(missing_ok=True)
    return {"image": name, "bytes": len(data)}


def read_background(root, name):
    if not isinstance(name, str) or not BACKGROUND_FILE.fullmatch(name):
        raise ValueError("Unknown background image")
    path = background_dir(root) / name
    if not path.is_file():
        # Only the newest uploads are kept, so a saved look can name one that is gone. Every page asks for it on load,
        # so this is an answer, not a failed request: the page draws the theme and Settings says what happened.
        return {"image": name, "dataUrl": "", "missing": True}
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}[path.suffix]
    return {"image": name, "dataUrl": f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")}


def update(service, patch, expected_revision=None, *, request_id=None):
    try:
        return _update(service, patch, expected_revision, request_id=request_id)
    finally:
        if isinstance(patch, dict) and "localOnly" in patch:
            # Turned off, or refused after some helpers had already stopped: they come back. While it is on, none does.
            from .local_network_policy import resume
            resume()


def _update(service, patch, expected_revision=None, *, request_id=None):
    if request_id is not None and (not isinstance(request_id, str) or not 1 <= len(request_id) <= 128):
        raise ValueError('Settings request ID must contain 1 to 128 characters')
    from .local_network_policy import install, transition, status
    from .proofs_settings import snapshot, check_revision, check_rejection, check_committed
    install(service.bus.root, owner=service)
    # Network lock precedes SQLite everywhere: no child start can race activation.
    with transition(False):
        with service.bus.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            revision, current = _state(db)
            check_revision(expected_revision, revision)
            before, previous_revision = snapshot(db), revision
            try:
                value = validate(current, patch)
            except ValueError:
                check_rejection(db, before)
                raise
            with transition(value["localOnly"] and not current["localOnly"]):
                revision += 1
                def put(key, item):
                    db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (key, json.dumps(item)))
                put("settings", {**value, "revision": revision})
                put("cleanupPolicy", value["cleanup"])
                if value["cleanup"]["autoArchive"] and not current["cleanup"]["autoArchive"]:
                    put("cleanupArchiveYes", True)  # turned on now: chats are put away from the next round on
                put("nightshift.resources", value["nightShift"])
                put("density", {"level": value["density"]})
                put("theme", THEMES[value["theme"]])
                events = []
                actions = [("settings.changed", {"revision": revision, "settings": value, "changedKeys": list(patch)})]
                if "nightShift" in patch:
                    actions.append(("nightshift.resources.updated", value["nightShift"]))
                if value["density"] != current["density"]:
                    actions.append(("view.layout", {"level": value["density"]}))
                if value["theme"] != current["theme"]:
                    actions.append(("view.theme", {"theme": THEMES[value["theme"]]}))
                for action, payload in actions:
                    if request_id and action in {"settings.changed", "view.layout", "view.theme"}:
                        payload = {**payload, "settingsRequestId": request_id}
                    at = now()
                    cursor = db.execute("INSERT INTO events(ts,action,payload) VALUES(?,?,?)", (at, action, json.dumps(payload)))
                    events.append({"id": str(cursor.lastrowid), "ts": at, "action": action, "payload": payload})
                check_committed(db, patch, value, previous_revision, revision, events)
    with service.bus.changed:
        service.bus.changed.notify_all()
    if "fileCleanup" in patch:
        from .agent_cleanup import save_settings
        save_settings(value["fileCleanup"], service.bus.root)
    if current["notifications"].get("digest") != value["notifications"].get("digest"):
        # Turning the progress digest on starts a new window: older results never become a digest.
        from .neyvia_notify import notifier
        from .neyvia_owner_digest import reset
        reset(notifier(service.bus.root))
    service.wake.set()
    if "nightShift" in patch and service.backend is not None:
        from .nightshift import refresh_settings
        refresh_settings(service.bus.root)
    return {"revision": revision, "settings": value, "network": status(),
            "setup": service.bus.get("settings.setup", {}), "events": events}


def project_initiative(service, project):
    """The level the person set for this project alone, or ""."""
    saved = service.bus.get("settings", DEFAULTS)
    if isinstance(project, dict):
        project = project.get("path")
    if project:
        from .service_handover import now_at
        project = now_at(service.bus.root, project)
    return saved.get("projectInitiative", {}).get(str(Path(project).resolve()) if project else "", "")


def effective_initiative(service, project=None):
    return project_initiative(service, project) or service.bus.get("settings", DEFAULTS).get("initiative", "suggest")


def setup(service):
    value = {"requestedAt": now()}
    service.bus.put("settings.setup", value)
    return {"ok": True, "setup": value, "events": [service.bus.emit("setup.open", {"resume": True})]}


def call(service, name, args):
    if name == "settings.get":
        return {"ok": True, **get(service)}
    if name == "settings.setup":
        return setup(service)
    if name == "settings.network_check":
        return network_check(service)
    if name != "settings.propose":
        raise ValueError("Unknown settings operation")
    observed = get(service)
    revision = args.get("expectedRevision")
    if type(revision) is not int:
        raise SettingsConflict("Settings changed. Read settings.get before proposing.")
    details = {"patch": args.get("patch"), "expectedRevision": revision}
    digest = hashlib.sha256(json.dumps(details, sort_keys=True).encode()).hexdigest()
    # Repeating an approved proposal returns its durable receipt. Look it up before the revision
    # check: the approval itself moved the revision on, so the retry can never match it again.
    receipt = service.bus.get("settings.applied:" + digest)
    if receipt:
        return {"ok": True, "status": "approved", **receipt}
    if revision != observed["revision"]:
        raise SettingsConflict("Settings changed. Read settings.get before proposing.")
    validate(observed["settings"], args.get("patch"))
    return service.require_approval("settings:" + digest, "Review the proposed Settings change", details)


def handle_command(backend, command, payload):
    from .neyvia_workspace_tools import workspace_for
    expected_root = payload.get("_expectedStateRoot")
    if expected_root and Path(expected_root).resolve() != backend.root:
        raise SettingsConflict("The service uses a different state folder")
    service = workspace_for(backend.root, backend)
    if command == "settings_get_command":
        return get(service)
    if command == "settings_setup_command":
        return setup(service)
    if command == "settings_network_check_command":
        return network_check(service)
    if command == "settings_background_save_command":
        return save_background(backend.root, payload.get("dataUrl"))
    if command == "settings_background_get_command":
        return read_background(backend.root, payload.get("image"))
    if command != "settings_update_command" or type(payload.get("expectedRevision")) is not int:
        raise ValueError("expectedRevision is required")
    return update(service, payload.get("patch"), payload["expectedRevision"], request_id=payload.get("requestId"))


def _worker_check(port):
    """What Neyvia's own worker reports of these attempts (local_network_policy._worker_check)."""
    import os
    import subprocess
    from .local_network_policy import CHECK_ENV, LOCAL_WORKER, local_worker_start, worker_policy
    from .subprocess_utils import own_python_path
    try:
        with local_worker_start():
            done = subprocess.run(list(LOCAL_WORKER), env={**os.environ, "PYTHONPATH": own_python_path(), **worker_policy(), CHECK_ENV: str(port)},
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                                  **hidden_windows_subprocess_kwargs())
        rows = json.loads(done.stdout.strip().splitlines()[-1])
        return [{key: row[key] for key in ("name", "blocked", "error") if key in row} for row in rows]
    except (OSError, ValueError, IndexError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        return [{"name": "child", "blocked": False, "error": type(exc).__name__}]


def network_check(service):
    """Real denied operations, serialized against disabling; never probe online."""
    import asyncio
    import socket
    import subprocess
    import sys
    import os
    import urllib.error
    import urllib.request
    from .local_network_policy import LocalOnlyError, enabled, transition
    results = []
    port = int(os.environ.get("NEYVIA_NETWORK_CHECK_PORT", "48259"))
    if not 1024 <= port <= 65535 or port == 47881:
        raise ValueError("Use an explicit non-public network-check port")
    with transition(False):
        if not enabled():
            raise SettingsConflict("Enable local-only mode before running its network check")
        def probe(name, operation):
            try:
                operation()
            except LocalOnlyError:
                results.append({"name": name, "blocked": True})
            except urllib.error.URLError as exc:
                # Only a policy refusal counts as blocked; a timeout or reset means the attempt left Neyvia.
                blocked = isinstance(exc.reason, LocalOnlyError)
                results.append({"name": name, "blocked": True} if blocked else
                               {"name": name, "blocked": False, "error": type(exc.reason).__name__})
            except Exception as exc:  # noqa: BLE001 - not refused by the policy: report it as got through, keep checking the rest
                results.append({"name": name, "blocked": False, "error": type(exc).__name__})
            else:
                results.append({"name": name, "blocked": False})
        with socket.socket() as stream:
            stream.settimeout(0.2)
            probe("tcp", lambda: stream.connect(("192.0.2.1", port)))
            probe("connect_ex", lambda: stream.connect_ex(("192.0.2.1", port)))
        with socket.socket(socket.AF_INET6) as stream:
            probe("ipv6", lambda: stream.connect(("2001:db8::1", port)))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as stream:
            probe("udp", lambda: stream.sendto(b"local-only-check", ("192.0.2.1", port)))
        probe("dns", lambda: socket.getaddrinfo("local-only-check.invalid", port))
        # The way Neyvia's own requests go: through the proxy this computer is set to use, when there is one.
        probe("http", lambda: urllib.request.urlopen(f"http://192.0.2.1:{port}/", timeout=0.2))
        def https():
            try:
                import primp  # the web search sends through it, past Python's sockets: both ways have to be refused
                primp.Client(timeout=0.2).get(f"https://192.0.2.1:{port}/")
            except (LocalOnlyError, ImportError):
                urllib.request.urlopen(f"https://192.0.2.1:{port}/", timeout=0.2)
        probe("https", https)
        probe("child", lambda: subprocess.run([sys.executable, "-c", "pass"], check=True, timeout=2, **hidden_windows_subprocess_kwargs()))
        from .connected_sessions.claude_terminal import spawn_terminal
        # The program that answers with a model on this computer starts while Local only is on. The same attempts are made
        # from inside it, and one of these is only blocked when it is blocked there too.
        got_through = {row["name"]: row for row in _worker_check(port) if row["blocked"] is not True}
        results[:] = [{**row, "blocked": False, "error": got_through[row["name"]].get("error") or "worker"} if row["name"] in got_through else row
                      for row in results]
        probe("conpty_child", lambda: spawn_terminal([sys.executable, "-c", "pass"], str(service.bus.root), {}))
        async def async_tcp():
            with socket.socket() as stream:
                stream.setblocking(False)
                await asyncio.get_running_loop().sock_connect(stream, ("192.0.2.1", port))
        probe("async_tcp", lambda: asyncio.run(async_tcp()))
    return {"ok": all(row["blocked"] for row in results), "checks": results, "network": get(service)["network"]}

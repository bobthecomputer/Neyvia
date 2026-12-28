"""One list of everything Neyvia installs or keeps current, with real state and one-click actions.

Onboarding renders its download sections from ``components_status_command`` (live state) and
``config/components.json`` (titles, groups, what each unlocks). Commands, all taking
``{"component": "<id>"}`` where relevant:

* ``components_status_command``   all components, or one: state, installed and bundled versions, actions
* ``components_install_command``  install (claude-mod, codex-skills); opts the person in to automatic updates
* ``components_update_command``   bring one component to this build (python-env, claude-mod, codex-skills);
                                  ``check`` for app-updater
* ``components_remove_command``   remove what Neyvia installed and opt out
* ``components_sync_command``     update every installed, opted-in component; run on startup after an app update

State values: ``not-installed`` ``current`` ``update-available`` ``broken`` ``unavailable``
``check-only`` (version reported, no installer) ``unknown``.
Nothing is installed without the person's click; updates apply only to what they installed.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import claude_mod, codex_skills, compat, venv_sync
from .component_install import REPO, app_version, components_root, now
from .durability import atomic_write_json
from .state_recovery import read_quietly, read_saved
from .runtimes.base import neyvia_managed_runtime_root

COMMANDS = frozenset({
    "components_status_command", "components_install_command", "components_update_command",
    "components_remove_command", "components_sync_command",
})
MANIFEST = REPO / "config" / "components.json"
UPDATER_ENDPOINT_DEFAULT = "https://github.com/bobthecomputer/Neyvia/releases/latest/download/latest.json"


def manifest() -> list[dict[str, Any]]:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))["components"]


def _state_path(runtime_root: str | Path | None) -> Path:
    return components_root(runtime_root) / "state.json"


_CHOICES_DAMAGED = "Which extras you had switched on could not be read, so none count as switched on. Switch them on again in Settings."


def _told() -> str | None:
    """The service whose bell says it: the parts belong to this computer, not to one state folder."""
    from .native_access import own_state_root
    return own_state_root() or os.environ.get("NEYVIA_UI_STATE_ROOT") or None


def optins(runtime_root: str | Path | None = None) -> dict[str, Any]:
    return read_quietly(_state_path(runtime_root), _told(), _CHOICES_DAMAGED) or {}


def _set_optin(runtime_root: str | Path | None, component: str, enabled: bool) -> None:
    data = read_saved(_state_path(runtime_root), _told(), _CHOICES_DAMAGED) or {}
    data[component] = {"enabled": enabled, "at": now(), "appVersion": app_version()}
    atomic_write_json(_state_path(runtime_root), data)


def venv_root(runtime_root: str | Path | None = None) -> Path:
    if runtime_root:
        return Path(runtime_root) / "venv"
    override = os.environ.get("NEYVIA_RUNTIME_ROOT", "").strip()
    return (Path(override) / "runtime" / "venv") if override else neyvia_managed_runtime_root() / "venv"


def requirements_file() -> Path | None:
    for candidate in (os.environ.get("NEYVIA_BACKEND_REQUIREMENTS"), REPO / "backend-requirements.txt",
                      REPO / "src-tauri" / "resources" / "backend-requirements.txt"):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def _row(spec: dict[str, Any], **live: Any) -> dict[str, Any]:
    return {"id": spec["id"], "group": spec["group"], "title": spec["title"], "summary": spec["summary"],
            "unlocks": spec.get("unlocks", []), "needs": spec.get("needs", []), "required": bool(spec.get("required")),
            "autoUpdate": bool(spec.get("autoUpdate")), "actions": list(spec.get("actions", [])),
            "updatePath": spec.get("updatePath", ""), "appVersion": app_version(), **live}


def _python_env(spec: dict[str, Any], runtime_root: str | Path | None) -> dict[str, Any]:
    requirements = requirements_file()
    if requirements is None:
        return _row(spec, state="unknown", detail="No bundled requirements file in this build (a source checkout uses its own .venv).")
    info = venv_sync.status(venv_root(runtime_root), requirements)
    state = {"current": "current", "stale": "update-available", "unrecorded": "update-available", "missing": "not-installed"}[info["state"]]
    return _row(spec, state=state, installedVersion=(info["installedHash"] or "")[:12] or None, bundledVersion=info["bundledHash"][:12],
                installedAt=info["installedAt"], detail=f"Pinned packages: {len(venv_sync.pinned(requirements))}. Environment: {info['venv']}")


def _claude(spec: dict[str, Any], runtime_root: str | Path | None) -> dict[str, Any]:
    info = claude_mod.status(runtime_root)
    live = {k: info.get(k) for k in ("state", "installedVersion", "bundledVersion", "installedAt", "problems") if k in info}
    live["detail"] = info.get("detail") or ("Claude Code finds the plugin in " + info["marketplaceDir"] if info["state"] != "not-installed" else "")
    return _row(spec, **live)


def _codex(spec: dict[str, Any], runtime_root: str | Path | None) -> dict[str, Any]:
    info = codex_skills.status()
    states = [s["state"] for s in info["skills"]]
    # A same-named skill Neyvia did not install is skipped by update, so it is offered as a replace, not an update.
    managed = [s for s in states if s != "unmanaged"]
    if all(s == "not-installed" for s in managed):
        state = "not-installed"
    elif all(s == "current" for s in managed) and not info["stale"]:
        state = "current"
    elif any(s == "modified" for s in states):
        state = "broken"
    else:
        state = "update-available"
    unmanaged = [s["name"] for s in info["skills"] if s["state"] == "unmanaged"]
    detail = f"{len(states)} skills into {info['target']}."
    if unmanaged:
        detail += " Already there but not installed by Neyvia: " + ", ".join(unmanaged) + " (installing asks before replacing them)."
    versions = {s["installedVersion"] for s in info["skills"] if s["installedVersion"]}
    return _row(spec, state=state, installedVersion=", ".join(sorted(versions)) or None,
                bundledVersion=f"{len(states)} skills", skills=info["skills"], unmanaged=unmanaged, detail=detail)


LAYA_LOOK_SECONDS = 15.0
_laya_started_with: tuple[str, int] | None = None  # the model this process last started LAYA with


def laya_model(root: str | Path | None) -> Path | None:
    """The folder with LAYA's model on this computer, or None. Only looks."""
    from . import laya_host
    project = laya_host.load_config(root).get("project", "")
    try:
        from .laya_models import small_model
    except ImportError:  # a LAYA from before its small model pack
        folder = laya_host._expand(project)
        return folder if (folder / "evidence/r5/candidates.json").is_file() else None
    return small_model(root, project)


def _laya_model_version(root: str | Path | None) -> tuple[str, int] | None:
    folder = laya_model(root)
    if folder is None:
        return None
    listing = next(path for path in (folder / "model.json", folder / "evidence/r5/candidates.json") if path.is_file())
    return str(folder), listing.stat().st_mtime_ns


def start_laya(root: str | Path) -> None:
    """Start LAYA if its model is on this computer, and as soon as one arrives or is replaced. Never raises.

    Without a model nothing is started and nothing is asked over the network; LAYA's status says what is missing.
    """
    global _laya_started_with
    import atexit
    from . import laya_host
    try:
        found = _laya_model_version(root)
        if found or os.environ.get("NEYVIA_INSTANT_ENCODER") or not laya_host.load_config(root).get("enabled", True):
            _laya_started_with = found
            laya_host.start(root)
        else:
            with laya_host._LOCK:
                if laya_host._HOST is None:
                    host = laya_host.LayaHost(root)
                    host.state, host.problem = "unavailable", "model-missing"
                    host.reason = "LAYA's model is not on this computer. Neyvia works without it and asks your chat model instead."
                    laya_host._HOST = host
                    atexit.register(laya_host.stop)
    except Exception:  # noqa: BLE001 - Neyvia must start whatever is wrong with LAYA
        logging.getLogger(__name__).warning("LAYA was not started", exc_info=True)
    threading.Thread(target=_follow_laya_model, args=(root,), name="neyvia-laya-model", daemon=True).start()


def laya_after_local_only(root: str | Path) -> None:
    """Local only stopped LAYA or kept it from starting: start it now that it is off."""
    from . import laya_host
    host = laya_host.host_for()
    if host is not None and host.problem == "local-only":
        laya_host.restart(root)


def _follow_laya_model(root: str | Path, ended: threading.Event | None = None) -> None:
    """An add-on is installed by another process, and a model can be unpacked by hand: notice both."""
    global _laya_started_with
    from . import laya_host
    before, ended, told = _laya_started_with, ended or threading.Event(), ""
    while not ended.wait(LAYA_LOOK_SECONDS):
        try:
            found = _laya_model_version(root)
            if found and found != _laya_started_with and found == before:  # seen twice alike: nothing is still unpacking it
                _laya_started_with, host = found, laya_host.host_for()
                if host is None or host.state != "stopped":  # someone switched LAYA off; the new model waits for them
                    laya_host.restart(root)
            elif found is None:
                _laya_started_with = None  # taken away; the same one counts as new when it comes back
            before, told = found, ""
        except Exception as exc:  # noqa: BLE001 - look again next time, and say each problem once
            if told != (told := repr(exc)):
                logging.getLogger(__name__).warning("LAYA's model could not be looked up", exc_info=True)


def _laya(spec: dict[str, Any], runtime_root: str | Path | None, root: str | Path | None = None) -> dict[str, Any]:
    """Observes LAYA for this workspace. The backend starts it (start_laya), a status read never does."""
    from . import laya_host
    from .addon_runtime import component_state
    live = component_state("laya-weights")
    if live["state"] not in {"current", "update-available"}:
        by_hand = None if live["installing"] or live["state"] == "broken" else laya_model(root)
        if by_hand is None:
            return _row(spec, **live)
        live = {**live, "state": "current", "target": str(by_hand)}
    host = laya_host.status(root)
    live["modelState"] = host["state"]
    if host["ready"]:
        words = "LAYA is running."
    elif host["state"] == "not-started":
        words = "LAYA is not running."
    elif host["state"] == "unavailable" and _laya_model_version(root) != _laya_started_with:
        words = "LAYA starts in a moment."
    else:
        words = host["reason"] or "LAYA is not running."
        if host.get("problem") in {"model-missing", "runtime-missing"}:
            # The files are the published ones, or came by hand: fetching them again changes nothing.
            live.update({"state": "broken", "actions": []} if live["state"] == "current" else {"state": "broken"})
    if live["state"] != "update-available":
        live["detail"] = "Installed · " + words
    return _row(spec, **live)


def _dictation(spec: dict[str, Any], runtime_root: str | Path | None) -> dict[str, Any]:
    from .addon_runtime import UNDELIVERABLE, component_state
    detail = UNDELIVERABLE["dictation"]
    if (REPO / "config/addon_components.json").is_file():
        live = component_state("dictation")
        if live.get("actions") != []:
            return _row(spec, **live)
        detail = live["detail"]
    try:
        from .neyvia_dictation import _engine_dir, read_settings
        engine = _engine_dir(read_settings(REPO))
    except Exception:  # noqa: BLE001 - settings API differs between roots; fall back to the env/default places
        engine = None
        for candidate in (os.environ.get("NEYVIA_DICTATION_ENGINE_DIR"), str(Path.home() / "Projects" / "dictation-phonon2")):
            if candidate and (Path(candidate) / "phonon2_engine.py").is_file():
                engine = Path(candidate)
                break
    if engine is None:
        return _row(spec, state="not-installed", installedVersion=None, actions=[], detail=detail)
    version = None
    try:
        from .git_look import run
        done = run(engine, "rev-parse", "--short", "HEAD", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        version = done.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return _row(spec, state="check-only", installedVersion=version or time.strftime("%Y-%m-%d", time.localtime((engine / "phonon2_engine.py").stat().st_mtime)),
                actions=[], detail=f"Engine folder: {engine}")


def _bridge_versions() -> dict[str, str]:
    base = REPO / "scripts" / "gamedev"
    found: dict[str, str] = {}
    try:
        found["unity"] = str(json.loads((base / "unity" / "package.json").read_text(encoding="utf-8")).get("version"))
    except (OSError, ValueError):
        pass
    import re
    for name, path, pattern in (("godot", base / "godot" / "addons" / "neyvia_bridge" / "plugin.cfg", r'^version="([^"]+)"'),
                                ("blender", base / "blender" / "neyvia_bridge" / "__init__.py", r'"version":\s*\((\d+),\s*(\d+),\s*(\d+)\)')):
        try:
            match = re.search(pattern, path.read_text(encoding="utf-8"), re.MULTILINE)
            if match:
                found[name] = ".".join(match.groups())
        except OSError:
            pass
    return found


def _bridges(spec: dict[str, Any], runtime_root: str | Path | None) -> dict[str, Any]:
    versions = _bridge_versions()
    return _row(spec, state="check-only" if versions else "unknown", bundledVersion=", ".join(f"{k} {v}" for k, v in sorted(versions.items())) or None,
                installedVersion=None, bridges=versions,
                detail="Neyvia cannot see the copy inside your game project, so compare these numbers with the add-on's own version there.")


def _updater(spec: dict[str, Any], runtime_root: str | Path | None) -> dict[str, Any]:
    endpoint, slim = UPDATER_ENDPOINT_DEFAULT, False
    try:
        config = json.loads((REPO / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
        endpoint = (config.get("plugins", {}).get("updater", {}).get("endpoints") or [endpoint])[0]
        slim = not json.loads((REPO / "src-tauri" / "tauri.slim.conf.json").read_text(encoding="utf-8")).get("plugins", {}).get("updater", {}).get("endpoints")
    except (OSError, ValueError):
        pass
    return _row(spec, state="check-only", installedVersion=app_version(), endpoint=endpoint, slimHasNoSelfUpdate=slim,
                detail=f"Looks for releases at {endpoint}")


BUILDERS = {"python-env": _python_env, "claude-mod": _claude, "codex-skills": _codex, "laya-weights": _laya,
            "dictation": _dictation, "gamedev-bridges": _bridges, "app-updater": _updater}


def status(runtime_root: str | Path | None = None, component: str | None = None, root: str | Path | None = None) -> dict[str, Any]:
    """``root`` is the running backend's own folder, where LAYA keeps its data."""
    opted = optins(runtime_root)
    rows = []
    for spec in manifest():
        if component and spec["id"] != component:
            continue
        try:
            row = _laya(spec, runtime_root, root) if spec["id"] == "laya-weights" else BUILDERS[spec["id"]](spec, runtime_root)
        except Exception as exc:  # noqa: BLE001 - one broken probe must not hide the others
            row = _row(spec, state="unknown", detail=f"Could not read state: {exc}"[:300])
        row["optedIn"] = bool(opted.get(spec["id"], {}).get("enabled"))
        rows.append(row)
    if component and not rows:
        raise ValueError(f"Unknown component: {component}")
    return {"ok": True, "schema": "neyvia.components_status/v1", "appVersion": app_version(),
            "compat": {"neyviaApi": compat.NEYVIA_API, "sdkAbi": compat.SDK_ABI}, "components": rows}


def _in_running_venv(venv: Path) -> bool:
    try:
        return Path(sys.prefix).resolve() == venv.resolve()
    except OSError:
        return False


_ACT_LOCK = threading.Lock()


def act(action: str, component: str, runtime_root: str | Path | None = None, *, adopt: bool = False, root: str | Path | None = None) -> dict[str, Any]:
    with _ACT_LOCK:  # one install at a time: they all write to the person's tool folders
        return _act(action, component, runtime_root, adopt=adopt, root=root)


def _act(action: str, component: str, runtime_root: str | Path | None = None, *, adopt: bool = False, root: str | Path | None = None) -> dict[str, Any]:
    spec = next((s for s in manifest() if s["id"] == component), None)
    if spec is None:
        raise ValueError(f"Unknown component: {component}")
    if action not in spec.get("actions", []):
        raise ValueError(f"{spec['title']} does not support {action}. {spec.get('updatePath', '')}".strip())
    if component == "claude-mod":
        receipt = claude_mod.install(runtime_root) if action in {"install", "update"} else claude_mod.remove(runtime_root)
    elif component == "codex-skills":
        receipt = codex_skills.install(runtime_root=runtime_root, adopt=adopt) if action in {"install", "update"} else codex_skills.remove(runtime_root=runtime_root)
    elif component == "python-env":
        requirements = requirements_file()
        venv = venv_root(runtime_root)
        if requirements is None:
            raise ValueError("This build has no bundled requirements file")
        if _in_running_venv(venv):
            return {"ok": False, "status": "restart_required", "component": component,
                    "detail": "The backend is running from this environment. The desktop app syncs it before the backend starts; restart Neyvia."}
        receipt = venv_sync.sync(venv, requirements, create_with=sys.executable, runtime_root=runtime_root)
    elif component in {"laya-weights", "dictation"}:
        if not (REPO / "config/addon_components.json").is_file():  # a public copy: these downloads are not published yet
            row = status(runtime_root, component, root)["components"][0]
            return {"ok": False, "status": "unavailable", "component": component, "detail": row["detail"], "state": row}
        from .addon_runtime import install_component
        receipt = install_component(component)
        if component == "laya-weights" and receipt.get("status") == "installed" and root:
            from .laya_host import restart  # already there: the click means "try again"
            restart(root)
    elif component == "app-updater":
        receipt = check_updater(runtime_root)
    else:
        raise ValueError(f"No installer for {component}")
    if receipt.get("ok") and component in {"claude-mod", "codex-skills"}:
        _set_optin(runtime_root, component, action != "remove")
    return {**receipt, "component": component, "state": status(runtime_root, component, root)["components"][0]}


def check_updater(runtime_root: str | Path | None = None) -> dict[str, Any]:
    from .component_install import write_receipt
    row = _updater(next(s for s in manifest() if s["id"] == "app-updater"), runtime_root)
    request = urllib.request.Request(row["endpoint"], method="HEAD", headers={"User-Agent": "neyvia-updater-check"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - fixed https endpoint from tauri.conf.json
            code, reachable = response.status, True
    except urllib.error.HTTPError as exc:
        code, reachable = exc.code, False
    except (urllib.error.URLError, OSError) as exc:
        return write_receipt(runtime_root, {"component": "app-updater", "action": "check", "ok": False, "status": "offline",
                                            "endpoint": row["endpoint"], "detail": str(exc)[:200]})
    detail = ("The release feed is reachable." if reachable else
              f"The release feed answers HTTP {code}. Anyone without access to that repository gets no updates; publish releases to a public repository or host latest.json elsewhere.")
    return write_receipt(runtime_root, {"component": "app-updater", "action": "check", "ok": reachable, "status": "reachable" if reachable else "unreachable",
                                        "endpoint": row["endpoint"], "httpStatus": code, "detail": detail})


def sync(runtime_root: str | Path | None = None) -> dict[str, Any]:
    """After an app update: bring each installed, opted-in component to this build. Installs nothing new."""
    done, current = [], []
    chosen = optins(runtime_root)
    for row in status(runtime_root)["components"]:
        wants = row["required"] or chosen.get(row["id"], {}).get("enabled")
        if row["id"] == "claude-mod" and row["id"] not in chosen and row["state"] != "not-installed":
            wants = True  # installed by Neyvia before opt-ins were recorded; only Remove turns it off, and Remove deletes it
        if not wants or not row["autoUpdate"]:
            continue
        if row["id"] == "python-env" and _in_running_venv(venv_root(runtime_root)):
            continue  # the desktop app syncs it before the backend starts
        if row["state"] in {"update-available", "broken"}:
            try:
                result = act("update", row["id"], runtime_root, adopt=False)
                done.append({"component": row["id"], "ok": bool(result.get("ok")), "status": result.get("status")})
            except Exception as exc:  # noqa: BLE001
                done.append({"component": row["id"], "ok": False, "status": "error", "detail": str(exc)[:200]})
        else:
            current.append(row["id"])
    return {"ok": all(item["ok"] for item in done), "updated": done, "alreadyCurrent": current}


def handle_command(backend: Any, command: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    payload = payload or {}
    component = str(payload.get("component") or "").strip() or None
    root = getattr(backend, "root", None)  # None in the desktop's short-lived helper, which owns no LAYA
    if command == "components_status_command":
        return status(None, component, root)
    if command == "components_sync_command":
        return sync(None)
    if not component:
        raise ValueError("component is required")
    action = {"components_install_command": "install", "components_update_command": "update",
              "components_remove_command": "remove"}[command]
    if component == "app-updater" and action == "update":
        action = "check"
    return act(action, component, None, adopt=bool(payload.get("adopt")), root=root)

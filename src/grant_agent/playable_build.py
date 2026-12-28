"""Play this build: a chat's folder says which build its owner can play now, and the side panel plays it.

The agent writes one receipt, PLAYABLE.json, in the chat's folder (schema neyvia.playable/2; /1 remains readable) whenever a build is the
one it would hand the owner: what is new, agent-reported checks, the files with their hashes, how to switch the build on,
start it and switch it off, the file that says when the agent itself is using the game, and where its newest frames
land. The "This chat" panel reads it with ``command`` and shows the newest frame live while the agent plays.

Play is the owner's click and runs only what the receipt names, in the chat's folder, after every file still
matches its hash and nothing else is using the game: ``on`` and ``off`` run hidden, ``launch`` starts the game for
the owner. An agent can only offer the build: nothing of the receipt runs before the owner takes control. One action
at a time per folder; the screen polls ``get`` for how it went.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from datetime import datetime, timezone
import re
import uuid
from typing import Any

from .subprocess_utils import background_creationflags

RECEIPT = "PLAYABLE.json"
MADE = "MADE.json"            # Forge's receipt (neyvia.made/1): read when the folder has no PLAYABLE.json
MADE_SCHEMA = "neyvia.made/1"
SCHEMA = "neyvia.playable/2"
LEGACY_SCHEMA = "neyvia.playable/1"
BEHAVIOR_SCHEMA = "neyvia.playable.behavior/1"
CHECKER = "neyvia.playable.dom-text/1"

# PLAYABLE.json schema text:
# /1 remains readable, but all its checks are Agent-reported, never observed.
# /2 checks: {id, name, ok?: strict bool, receipt?: {sha256: <issued receipt digest>}}.
# buildSha256 = SHA256(canonical JSON of sorted {path, sha256} manifest entries).
# An issued behavior receipt binds checkId, buildSha256, folder, runId, observedAt,
# checker, spec, ok and content-addressed output + screenshot evidence. See observe_behavior.
# Names of observed checks come from the observer's exact predicate, not agent prose.
# Receipt/evidence bytes live in root/.agent_control/playable/observations and are
# written once; references are digests, never arbitrary evidence paths. Hashes are
# integrity, not authentication against a writer with access to Neyvia's own store.
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
STEP_TIMEOUT = 900  # a pak copy has taken more than 120 s; switching on may take minutes
BUSY_S = 12 * 3600  # an agent's run writes its busy file again when it ends; one older than this belongs to a run that died
START_S = 3  # a program that cannot run ends with an error within this time
AGAIN_S = (1, 60)  # the second press that lets Neyvia end a game: not the second half of a double click, not an hour later
BROWSER = re.compile(r"(google[ -]chrome|chrome|chromium|microsoft edge|msedge|firefox|safari|brave|opera|vivaldi|arc|zen|librewolf|waterfox"
                     r"|duckduckgo|iexplore)([ _-](beta|dev|canary|nightly|stable|esr|bin|browser|gx|technology preview))*(\.exe)?")
MAX_ARGS = 40
MAX_NOTES = 6
MAX_CHECKS = 12

_lock = threading.Lock()
_busy: dict[str, str] = {}          # folder -> the action running now
_hashes: dict[tuple, str] = {}      # (path, size, mtime) -> sha256, so a big pak is hashed once per change
_folders: dict[str, tuple[float, str | None]] = {}
_games: dict[int, subprocess.Popen] = {}  # what this service started, so a game that ended is seen to have ended
_asked: dict[str, tuple[str, int, float]] = {}  # folder -> the press that was told a game still runs: action, its pid, when
_views: dict[str, dict] = {}        # folder -> the live views of the game that runs now: their timelines, and whether the newest was "silent"


class PlayError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _error(code: str, message: str, status: int = 409):
    try:
        from .connected_sessions.broker import ConnectedError
        return ConnectedError(code, message, status)
    except Exception:  # noqa: BLE001
        return PlayError(code, message, status)


# ---- the receipt -------------------------------------------------------------------------------------------------

def _inside(folder: Path, value: str) -> Path:
    path = (folder / value).resolve() if not Path(value).is_absolute() else Path(value).resolve()
    try:
        path.relative_to(folder.resolve())
    except ValueError:
        raise _error("playable_invalid", f"{RECEIPT} names {value!r}, which is outside the chat's folder.", 422) from None
    return path


def _argv(receipt: dict, key: str, *, required: bool) -> list[str] | None:
    step = receipt.get(key)
    if step is None and not required:
        return None
    argv = step.get("argv") if isinstance(step, dict) else None
    if not isinstance(argv, list) or not argv or len(argv) > MAX_ARGS or not all(isinstance(arg, str) and arg for arg in argv):
        raise _error("playable_invalid", f"{RECEIPT}: \"{key}\" needs an argv list of words (no shell).", 422)
    return argv


def _made_path(folder: Path) -> Path | None:
    """The folder's MADE.json, or the newest one a Forge project one level down holds (a chat often makes it there)."""
    if (folder / MADE).is_file():
        return folder / MADE
    found = []
    try:
        with os.scandir(folder) as entries:
            for count, entry in enumerate(entries):
                if count >= 400:
                    break
                made = Path(entry.path) / MADE
                if entry.is_dir() and made.is_file() and (Path(entry.path) / "forge.json").is_file():
                    found.append((made.stat().st_mtime, made))
    except OSError:
        return None
    return max(found)[1] if found else None


def _forge_script() -> Path | None:
    script = Path(os.environ.get("FORGE_ROOT") or Path.home() / "Projects/forge/skills/forge") / "scripts" / "forge.py"
    return script if script.is_file() else None


def _from_made(folder: Path, path: Path) -> dict:
    """A Forge receipt as a /2 playable receipt: its files (paths from the chat's folder), its gate-measured checks
    (red first, at most 12) and its own actions. A mod switches on and off; anything else starts with its primary
    action, and its on/off steps only re-hash the build through Forge (there is nothing to switch)."""
    try:
        made = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise _error("playable_invalid", f"{MADE} could not be read: {exc}", 422) from None
    if not isinstance(made, dict) or made.get("schema") != MADE_SCHEMA:
        raise _error("playable_invalid", f"{MADE} is not {MADE_SCHEMA}.", 422)
    project = path.parent
    prefix = "" if project.resolve() == folder.resolve() else project.relative_to(folder).as_posix() + "/"
    actions = made.get("actions") if isinstance(made.get("actions"), dict) else {}
    checks = sorted((c for c in made.get("checks") or [] if isinstance(c, dict)), key=lambda c: c.get("ok") is True)[:MAX_CHECKS]
    receipt = {
        "schema": SCHEMA, "title": made.get("title"), "build": made.get("build"), "builtAt": made.get("builtAt"),
        "notes": made.get("notes") or [], "kind": str(made.get("kind") or ""), "draft": made.get("draft") is True,
        "files": [{**f, "path": prefix + str(f.get("path"))} for f in made.get("files") or [] if isinstance(f, dict) and f.get("path")],
        "checks": [{"id": str(c.get("id") or c.get("name")), "name": c.get("name"), "ok": c.get("ok") is True,
                    "note": c.get("note"), "gate": True} for c in checks],
        "frame": next((prefix + str(made[key]) for key in ("frame", "sheet")  # the gate's sheet until frames land
                       if isinstance(made.get(key), str) and made[key] and (project / made[key]).exists()), None),
        "_made": {"path": str(path), "project": str(project), "gate": made.get("gate") or {}},
    }
    if isinstance(made.get("busy"), dict) and made["busy"].get("file"):
        receipt["busy"] = {**made["busy"], "file": prefix + str(made["busy"]["file"])}
    primary = actions.get(actions.get("primary")) if actions.get("primary") not in ("on", "off", "switch") else None
    if receipt["kind"] == "mod" and actions.get("on") and actions.get("off"):
        receipt["on"], receipt["off"] = actions["on"], actions["off"]
        if isinstance(primary, dict):
            receipt["launch"] = primary
    else:
        forge = _forge_script() if (made.get("made") or {}).get("tool") == "forge" else None
        rehash = {"argv": [sys.executable, str(forge), "--project", str(project), "receipt", "--verify"]} if forge else None
        receipt["on"] = receipt["off"] = rehash or {"argv": [sys.executable, "-c", "pass"]}
        if isinstance(primary, dict):
            receipt["launch"] = primary
    return receipt


def load(folder: Path) -> dict | None:
    """The receipt, checked; None when the folder has none. PLAYABLE.json wins; else a Forge MADE.json is read."""
    path = folder / RECEIPT
    if not path.is_file():
        made = _made_path(folder)
        if made is None:
            return None
        receipt = _from_made(folder, made)
        _validate(folder, receipt, made.name)
        return {**receipt, "_mtime": made.stat().st_mtime}
    try:
        receipt = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise _error("playable_invalid", f"{RECEIPT} could not be read: {exc}", 422) from None
    if not isinstance(receipt, dict) or receipt.get("schema") not in (SCHEMA, LEGACY_SCHEMA):
        raise _error("playable_invalid", f"{RECEIPT} is not {SCHEMA}.", 422)
    _validate(folder, receipt, RECEIPT)
    return {**receipt, "_mtime": path.stat().st_mtime}


def _validate(folder: Path, receipt: dict, source: str) -> None:
    RECEIPT = source  # noqa: N806  every message names the file the receipt came from
    if not str(receipt.get("build") or "").strip():
        raise _error("playable_invalid", f"{RECEIPT} names no build.", 422)
    files = receipt.get("files")
    if not isinstance(files, list) or not files or not all(isinstance(f, dict) and f.get("path") and f.get("sha256") for f in files):
        raise _error("playable_invalid", f"{RECEIPT} lists no files with their sha256, so Neyvia cannot check the build.", 422)
    for entry in files:
        _inside(folder, str(entry["path"]))
    notes = receipt.get("notes") or []
    if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes):
        raise _error("playable_invalid", f"{RECEIPT}: \"notes\" needs a list of short texts, one for each thing that is new.", 422)
    checks = receipt.get("checks", [])
    if not isinstance(checks, list) or len(checks) > MAX_CHECKS:
        raise _error("playable_invalid", "checks must be a list of at most 12 entries.", 422)
    ids = set()
    for check in checks:
        if not isinstance(check, dict) or ("ok" in check and type(check["ok"]) is not bool):
            raise _error("playable_invalid", "Check ok must be a JSON boolean, never text or a number.", 422)
        if receipt["schema"] == SCHEMA:
            ident = check.get("id")
            if not isinstance(ident, str) or not ident.strip() or ident in ids:
                raise _error("playable_invalid", "Each /2 check needs a unique id.", 422)
            ids.add(ident)
    _argv(receipt, "on", required=True)
    _argv(receipt, "off", required=True)
    _argv(receipt, "launch", required=False)
    if isinstance(receipt.get("live"), dict):
        _argv(receipt["live"], "launch", required=False)
    for key, name in (("frame", ""), ("busy", "file"), ("live", "dir")):
        value = receipt.get(key)
        if isinstance(value, dict):
            value = value.get(name)
        if value:
            _inside(folder, str(value))


_hash_store: list[Path] = []  # where the hash cache persists (set by the first command): a 136 MB pak on a USB disk
                              # took 11 s to hash, so a cold card waited that long after every service start


def _hash_file() -> Path | None:
    return _hash_store[0] / ".agent_control" / "playable" / "hashes.json" if _hash_store else None


def _use_root(root: Path) -> None:
    if _hash_store:
        return
    _hash_store.append(Path(root))
    try:
        rows = json.loads(_hash_file().read_text(encoding="utf-8"))
        for path, size, mtime_ns, digest in rows if isinstance(rows, list) else []:
            _hashes.setdefault((str(path), int(size), int(mtime_ns)), str(digest))
    except (OSError, ValueError, TypeError):
        pass


def _save_hashes() -> None:
    target = _hash_file()
    if target is None:
        return
    rows = [[path, size, mtime_ns, digest] for (path, size, mtime_ns), digest in list(_hashes.items())[-200:]]
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(target, json.dumps(rows))
    except OSError:
        pass


def _sha(path: Path, *, fresh: bool = False) -> str | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if fresh or key not in _hashes:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        _hashes[key] = digest.hexdigest()
        _save_hashes()
    return _hashes[key]


def _files(folder: Path, receipt: dict, *, fresh: bool = False) -> list[dict]:
    rows = []
    for entry in receipt["files"]:
        path = _inside(folder, str(entry["path"]))
        found = _sha(path, fresh=fresh) if path.is_file() else None
        rows.append({"path": str(entry["path"]), "exists": found is not None,
                     "ok": found is not None and found.lower() == str(entry["sha256"]).lower()})
    return rows


def _changed(folder: Path, receipt: dict, *, fresh: bool = False) -> str:
    """What to tell the owner when the build is not the one that was marked; "" when it is."""
    bad = [row["path"] for row in _files(folder, receipt, fresh=fresh) if not row["ok"]]
    return f"The build changed after it was marked playable ({', '.join(bad)}). Ask the chat to mark it again." if bad else ""


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def build_hash(receipt: dict) -> str:
    files = [{"path": str(f["path"]), "sha256": str(f["sha256"]).lower()} for f in receipt["files"]]
    return hashlib.sha256(_canonical(sorted(files, key=lambda f: (f["path"], f["sha256"])))).hexdigest()


def _store(root: Path) -> Path:
    return Path(root) / ".agent_control" / "playable" / "observations"


def _put(root: Path, data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()
    path = _store(root) / digest
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as handle:
            handle.write(data)
    except FileExistsError:
        if path.read_bytes() != data:
            raise ValueError("An immutable observation was changed; refusing to overwrite it.") from None
    return digest


def _get(root: Path, digest: str) -> bytes:
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Invalid observation digest")
    data = (_store(root) / digest).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Observation bytes changed")
    return data


# A fixed observer, not an agent-supplied script or verdict. Network is disabled;
# only files from the hashed manifest may load. No arbitrary JS/evaluate input.
_DOM_OBSERVER = r"""
const {chromium} = require('playwright');
const {fileURLToPath} = require('node:url');
const fs = require('node:fs');
(async () => {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  const browser = await chromium.launch({headless:true,executablePath:chromium.executablePath()});
  try {
    const context = await browser.newContext({serviceWorkers:'block'});
    await context.route('**/*', route => {
      let path; try { path = fileURLToPath(route.request().url()); } catch {}
      return input.files.includes(path) ? route.continue() : route.abort();
    });
    const page = await context.newPage();
    page.setDefaultTimeout(4000);
    await page.goto(input.url, {waitUntil:'load'});
    for (const selector of input.spec.clicks) await page.locator(selector).click();
    const target = page.locator(input.spec.selector);
    const visible = await target.isVisible();
    const actual = await target.innerText();
    const screenshot = (await page.screenshot()).toString('base64');
    process.stdout.write(JSON.stringify({visible, actual, screenshot}));
  } finally { await browser.close(); }
})().catch(e => { console.error(e.message); process.exitCode = 1; });
"""


SOURCE = Path(__file__).resolve().parents[2]


def _page_check_help() -> str:
    if not (SOURCE / "package.json").is_file():
        return "Page checks are not part of the installed Neyvia; they run only from its source code."
    return "In the Neyvia source folder, with Node.js installed, run: npm install, then npx playwright install chromium."


class ObserverUnavailable(ValueError):
    """The page observer's own tools are missing: nothing was checked, so nothing failed either."""


def observe_behavior(root: Path, folder: Path, check_id: str, spec: dict) -> dict:
    """Issue an immutable receipt from a real headless local-HTML interaction.

    spec = {entry: manifest HTML path, clicks: [CSS selectors], selector: CSS,
            text: exact expected visible text}. No game semantics are inferred.
    /2 check IDs must already exist. Caller gets {sha256} to put in that check's
    receipt field. An arbitrary external report is not an input to this producer.
    """
    import base64
    receipt = load(folder)
    if not receipt or receipt["schema"] != SCHEMA or check_id not in {c["id"] for c in receipt.get("checks", [])}:
        raise ValueError("Observation needs an existing /2 check id")
    if not isinstance(spec, dict) or set(spec) != {"entry", "clicks", "selector", "text"}:
        raise ValueError("Observer needs entry, clicks, selector and text")
    if (not all(isinstance(spec[k], str) and spec[k] for k in ("entry", "selector", "text"))
            or not isinstance(spec["clicks"], list) or len(spec["clicks"]) > 20
            or not all(isinstance(c, str) and c for c in spec["clicks"])):
        raise ValueError("Invalid DOM observation predicate")
    entry = _inside(folder, spec["entry"])
    files = [str(_inside(folder, f["path"])) for f in receipt["files"]]
    if str(entry) not in files or entry.suffix.lower() not in {".html", ".htm"}:
        raise ValueError("Observer entry must be an HTML file in the hashed build")
    if not all(f["ok"] for f in _files(folder, receipt)):
        raise ValueError("Build bytes do not match the manifest")
    before = build_hash(receipt)
    node = shutil.which("node")
    if not node:
        raise ObserverUnavailable("Checking a page needs Node.js, which was not found on this computer. " + _page_check_help())
    done = subprocess.run([node, "-e", _DOM_OBSERVER], cwd=str(SOURCE),
                          input=json.dumps({"url": entry.as_uri(), "files": files, "spec": spec}),
                          capture_output=True, text=True, encoding="utf-8", timeout=120, **_hidden())
    if done.returncode:
        if "Cannot find module" in done.stderr or "Executable doesn't exist" in done.stderr:
            raise ObserverUnavailable("Checking a page needs Playwright and its Chromium, which were not found on this computer. "
                                      + _page_check_help())
        raise ValueError(f"The page could not be checked: {done.stderr[-600:]}")
    result = json.loads(done.stdout)
    # Rehash, do not reuse size/mtime cache across the actual run.
    _hashes.clear()
    current = load(folder)
    if not current or build_hash(current) != before or not all(f["ok"] for f in _files(folder, current)):
        raise ValueError("Build changed during observation")
    shot = _put(root, base64.b64decode(result.pop("screenshot"), validate=True))
    output = _put(root, _canonical(result))
    record = {"schema": BEHAVIOR_SCHEMA, "checkId": check_id, "buildSha256": before,
              "folder": str(folder.resolve()), "runId": uuid.uuid4().hex,
              "observedAt": datetime.now(timezone.utc).isoformat(), "checker": CHECKER,
              "spec": spec, "ok": result["visible"] is True and result["actual"] == spec["text"],
              "outputSha256": output, "screenshotSha256": shot}
    return {"sha256": _put(root, _canonical(record))}


def _checks(root: Path, folder: Path, receipt: dict, files: list[dict]) -> list[dict]:
    rows = []
    for check in receipt.get("checks", []):
        row = {"name": str(check.get("name") or "Unnamed check")[:80], "ok": None,
               "reportedOk": check.get("ok"), "basis": "agent-reported", "status": "Agent-reported",
               "note": str(check.get("note") or "")[:200]}
        if check.get("gate") and receipt.get("_made"):
            row.update(_gate_basis(receipt, files, check))
            rows.append(row)
            continue
        ref = check.get("receipt")
        if receipt["schema"] == SCHEMA and ref is not None:
            try:
                record = json.loads(_get(root, ref["sha256"]))
                if (record["schema"] != BEHAVIOR_SCHEMA or record["checker"] != CHECKER
                        or record["checkId"] != check["id"] or record["folder"] != str(folder.resolve())
                        or record["buildSha256"] != build_hash(receipt) or not all(f["ok"] for f in files)
                        or not record["runId"] or type(record["ok"]) is not bool):
                    raise ValueError("Receipt does not match this check and build")
                datetime.fromisoformat(record["observedAt"])
                result = json.loads(_get(root, record["outputSha256"]))
                _get(root, record["screenshotSha256"])
                ok = result["visible"] is True and result["actual"] == record["spec"]["text"]
                if ok is not record["ok"]:
                    raise ValueError("Verdict does not match observed output")
                row.update(name=f'{record["spec"]["selector"]} shows {record["spec"]["text"]!r}',
                           ok=ok, basis="observed", status="Observed pass" if ok else "Observed fail",
                           note=f'{record["checker"]} · {record["observedAt"]} · run {record["runId"]}',
                           runId=record["runId"], observedAt=record["observedAt"], receiptSha256=ref["sha256"])
            except (OSError, ValueError, KeyError, TypeError):
                row.update(basis="unavailable", status="Not verified", note="Behavior receipt missing, changed or not bound to this check/build.")
        rows.append(row)
    return rows

def _gate_state(receipt: dict, files: list[dict]) -> dict:
    """Is the Forge gate the receipt names still the one on disk, for these exact files?"""
    made = receipt["_made"]
    gate = made.get("gate") or {}
    path = Path(made["project"]) / str(gate.get("path") or "out/forge/gate.json")
    found = _sha(path) if path.is_file() else None
    fresh = bool(found and gate.get("sha256") and found.lower() == str(gate["sha256"]).lower() and all(f["ok"] for f in files))
    return {"green": gate.get("green") is True, "passed": gate.get("passed"), "total": gate.get("total"),
            "measuredAt": gate.get("measuredAt"), "fresh": fresh, "draft": receipt.get("draft") is True}


def _gate_basis(receipt: dict, files: list[dict], check: dict) -> dict:
    # Forge measured the real artifact, but in the agent's own harness: its own basis, never counted as "observed".
    if not _gate_state(receipt, files)["fresh"]:
        return {"basis": "unavailable", "status": "Not verified", "note": "The gate result or the build changed after Forge marked it."}
    return {"basis": "gate-measured", "reportedOk": check.get("ok"), "status": "Gate pass" if check.get("ok") else "Gate fail"}


def _in_use(folder: Path, receipt: dict) -> str | None:
    """What the busy file says is using the game now (the agent's own run), or None."""
    busy = receipt.get("busy")
    if not isinstance(busy, dict) or not busy.get("file"):
        return None
    try:
        path = _inside(folder, str(busy["file"]))
        if time.time() - path.stat().st_mtime > BUSY_S:
            return None
        state = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    value = state.get(str(busy.get("key") or "active")) if isinstance(state, dict) else None
    return str(value) if value else None


def _newest_image(folder: Path, value: Any) -> Path | None:
    """The receipt's frame: a file, or the newest image in a folder, its newest sub-folders or theirs (bounded)."""
    if not isinstance(value, str) or not value.strip():
        return None
    path = _inside(folder, value)
    if path.is_file():
        return path if path.suffix.lower() in IMAGE_EXT else None
    if not path.is_dir():
        return None

    def scan(where: Path, limit: int = 4000):
        files, dirs = [], []
        try:
            with os.scandir(where) as entries:
                for count, entry in enumerate(entries):
                    if count >= limit:
                        break
                    if entry.is_file() and Path(entry.name).suffix.lower() in IMAGE_EXT:
                        files.append((entry.stat().st_mtime, Path(entry.path)))
                    elif entry.is_dir():
                        dirs.append((entry.stat().st_mtime, Path(entry.path)))
        except OSError:
            pass
        return files, dirs

    files, dirs = scan(path)
    for _, sub in sorted(dirs, reverse=True)[:3]:  # runs/<run>/frame.png and runs/<run>/samples/frame.png
        found, inner = scan(sub)
        files += found
        for _, deeper in sorted(inner, reverse=True)[:2]:
            files += scan(deeper)[0]
    return max(files)[1] if files else None


# ---- state of the last action --------------------------------------------------------------------------------------

def _state_file(root: Path, folder: Path) -> Path:
    key = hashlib.sha256(os.path.normcase(str(folder.resolve())).encode()).hexdigest()[:16]
    return Path(root) / ".agent_control" / "playable" / f"{key}.json"


def _record(root: Path, folder: Path, **values) -> dict:
    path = _state_file(root, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state.update(values, at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    path.write_text(json.dumps(state, indent=1), encoding="utf-8")
    return state


def _last(root: Path, folder: Path) -> dict:
    try:
        return json.loads(_state_file(root, folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _hidden() -> dict:
    if os.name != "nt":
        return {}
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": info}


def _program(folder: Path, argv: list[str]) -> list[str]:
    """Windows looks for "Game.exe" beside Neyvia, and no system looks for a bare name in the folder it runs in."""
    return [str(folder / argv[0]), *argv[1:]] if (folder / argv[0]).is_file() else argv


def _step(folder: Path, argv: list[str]) -> tuple[bool, str]:
    try:
        done = subprocess.run(_program(folder, argv), cwd=str(folder), capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=STEP_TIMEOUT, stdin=subprocess.DEVNULL, **_hidden())
    except FileNotFoundError:
        return False, f"{argv[0]} was not found."
    except PermissionError:
        return False, f"This computer does not let {argv[0]} run as a program."
    except subprocess.TimeoutExpired:
        return False, f"{' '.join(argv[:3])} took longer than {STEP_TIMEOUT // 60} minutes."
    said = (done.stdout + ("\n" + done.stderr if done.stderr else "")).strip()
    return done.returncode == 0, said[-1200:]


_OPEN = "/usr/bin/open"


def _launch(folder: Path, argv: list[str]) -> int:
    name, argv = argv[0], _program(folder, argv)
    if sys.platform == "darwin" and name.rstrip("/").endswith(".app") and (folder / name).is_dir():
        # a Mac app is a folder: only "open" starts it, and -W stays until it is closed
        argv = [_OPEN, "-W", str(folder / name), *(["--args", *argv[1:]] if argv[1:] else [])]
    flags = background_creationflags()  # detached, a Python program would open an empty black window
    try:
        game = subprocess.Popen(argv, cwd=str(folder), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True, start_new_session=True)
    except FileNotFoundError:
        raise OSError(f"{name} was not found") from None
    except PermissionError:
        raise OSError(f"this computer does not let {name} run as a program") from None
    try:
        code = game.wait(timeout=START_S)
        if code and Path(name).stem.lower() != "explorer":  # Windows' Explorer answers 1 when it did open the file
            raise OSError(f"macOS could not open {name}" if argv[0] == _OPEN else f"{name} stopped at once with an error (code {code})")
    except subprocess.TimeoutExpired:
        pass  # it runs
    for pid in [pid for pid, old in list(_games.items()) if old.poll() is not None]:
        _games.pop(pid, None)
    _games[game.pid] = game
    return game.pid


def _build_id(receipt: dict) -> list[str]:
    return [str(receipt["build"]), build_hash(receipt)]


def _began(pid: int) -> float | None:
    """When this process started: together with its number that names one process, also after Neyvia was restarted."""
    import psutil
    try:
        process = psutil.Process(pid)
        return None if process.status() == psutil.STATUS_ZOMBIE else process.create_time()
    except psutil.Error:
        return None


def _playing(root: Path, folder: Path) -> dict | None:
    """The game that was started here and still runs: its pid, its build and whether it is hidden."""
    last = _last(root, folder)
    pid, game = last.get("pid"), last.get("game")
    if not isinstance(pid, int) or not isinstance(game, dict):
        return None
    began = _began(pid)
    return {**game, "pid": pid} if began and abs(began - float(game.get("began") or 0)) < 1 else None


def _opened(pid: int) -> bool:
    """Is this only "open" waiting for a Mac app? Ending it would leave the app itself open."""
    import psutil
    try:
        return psutil.Process(pid).exe() == _OPEN
    except psutil.Error:
        return False


def _browser(pid: int, build: list[Path]) -> bool:
    """Is this the person's web browser? It can be what was started, and it holds every page opened in it since."""
    import psutil
    try:
        program = Path(psutil.Process(pid).exe())
    except psutil.Error:
        return False
    if not BROWSER.fullmatch(program.name.lower()):
        return False
    # A game may be called Safari too, but only the receipt says so: a browser can be installed below the chat's folder.
    for file in build:
        try:
            if file.samefile(program):
                return False
        except OSError:
            pass
    return True


def _tree(process, build: list[Path]) -> list:
    """A process and all it started, but never a web browser."""
    import psutil
    if _browser(process.pid, build):
        return []
    try:
        children = process.children()
    except psutil.Error:
        children = []
    return [process, *(one for child in children for one in _tree(child, build))]


def _stop(pid: int, build: list[Path]) -> bool:
    """End a game Neyvia started, with what it started itself: asked first where the system can ask, then forced."""
    import psutil
    try:
        tree = _tree(psutil.Process(pid), build)
    except psutil.Error:
        return not psutil.pid_exists(pid)
    for end in ("terminate", "kill"):
        for one in tree:
            try:
                getattr(one, end)()
            except psutil.Error:
                pass
        tree = psutil.wait_procs(tree, timeout=5)[1]
        if not tree:
            return True
    return False


def _again(key: str, action: str, pid: int) -> bool:
    """Is this the second press of the same button, by a person who was told what it ends?"""
    asked, now = _asked.get(key), time.monotonic()
    if not asked or asked[:2] != (action, pid) or now - asked[2] > AGAIN_S[1]:
        _asked[key] = asked = (action, pid, now)
    return now - asked[2] > AGAIN_S[0]


def _make_way(folder: Path, action: str, receipt: dict, running: dict) -> None:
    """Files are not switched under a running game. One that can be on the screen is the person's to close; but a small
    server has no window, so the second press ends it. A hidden game, or the server of a site, nobody can close.
    A web browser is not in the way: it stays open, as it does when it was open before the build was started."""
    key, pid, opened = os.path.normcase(str(folder)), running["pid"], _opened(running["pid"])
    build = [folder / str(entry["path"]) for entry in receipt["files"]]
    if _browser(pid, build) or opened and receipt.get("kind") == "site":
        return
    if opened or not running.get("hidden") and receipt.get("kind") != "site":
        then = {"play": "press Play again", "off": "switch back"}.get(action, "take control")
        said = f"It is still running. Close it first, then {then}."
        if opened or action == "live":
            raise _error("playable_running", said)
        if not _again(key, action, pid):
            raise _error("playable_running", said + " If it has no window to close, press this button once more: Neyvia then ends it, "
                                                    "and what it has not saved is lost.")
    _asked.pop(key, None)
    if not _stop(pid, build):
        raise _error("playable_running", "It is still running and Neyvia could not end it. Close it yourself, then try again.")


def _run(root: Path, folder: Path, action: str, receipt: dict) -> None:
    key = os.path.normcase(str(folder))
    try:
        if action in ("play", "live"):
            # The card's polling trusts size and time; what is about to run is read again, here where nobody waits for it.
            changed = _changed(folder, receipt, fresh=True)
            ok, said = (False, changed) if changed else _step(folder, receipt["on"]["argv"])
            if not ok:
                _record(root, folder, action=action, phase="failed", build=receipt["build"], said=said or "Switching the build on failed.")
                return
            launch = receipt["live"]["launch"] if action == "live" else receipt.get("launch")
            if not launch:
                _record(root, folder, action=action, phase="on", build=receipt["build"], said=said)
                return
            try:
                pid = _launch(folder, launch["argv"])  # live: on the service's own desktop, the hidden agent desktop
            except OSError as exc:
                undone, _ = _step(folder, receipt["off"]["argv"])
                _record(root, folder, action=action, phase="failed", build=receipt["build"], said=f"It did not start: {exc}. " + (
                    "The build was switched off again." if undone else "The build is still switched on, and switching it off failed too."))
                return
            _record(root, folder, action=action, phase="live" if action == "live" else "playing", build=receipt["build"], said=said, pid=pid,
                    game={"hidden": action == "live", "build": _build_id(receipt), "began": _began(pid)})
        else:
            ok, said = _step(folder, receipt["off"]["argv"])
            _record(root, folder, action=action, phase="normal" if ok else "failed", build=receipt["build"],
                    said=said or ("Back to the normal game." if ok else "Switching back failed."))
    except Exception as exc:  # noqa: BLE001
        _record(root, folder, action=action, phase="failed", build=receipt.get("build"), said=str(exc)[:600])
    finally:
        with _lock:
            _busy.pop(key, None)


def start(root: Path, folder: Path, action: str, *, wait: bool = False) -> dict:
    """Play the receipt's build (check hashes, nothing else using the game, on, launch) or switch back (off)."""
    receipt = load(folder)
    if receipt is None:
        raise _error("playable_missing", "This chat's folder has no playable build yet.", 404)
    if action in ("play", "live"):
        changed = _changed(folder, receipt)
        if changed:
            raise _error("playable_changed", changed)
        using = _in_use(folder, receipt)
        if using:
            raise _error("playable_busy", f"The chat's agent is using the game right now ({using}). Try again when its run ends. "
                                          f"If that run was stopped, delete {receipt['busy']['file']} in the chat's folder.")
    key = os.path.normcase(str(folder))
    with _lock:
        if key in _busy:
            raise _error("playable_running", f"Neyvia is still {'starting' if _busy[key] in ('play', 'live') else 'switching back'} the game.")
        _busy[key] = action
    try:
        running = _playing(root, folder)
        if running:
            _make_way(folder, action, receipt, running)
        _views.pop(key, None)
        _record(root, folder, action=action, phase="switching" if action in ("play", "live") else "restoring", build=receipt["build"], said="",
                pid=None, game=None)
    except Exception:
        with _lock:
            _busy.pop(key, None)
        raise
    worker = threading.Thread(target=_run, args=(Path(root), folder, action, receipt), name=f"playable-{action}", daemon=True)
    worker.start()
    if wait:
        worker.join()
    return view(Path(root), folder)


# ---- take control: the live channel ----------------------------------------------------------------------------------
# A receipt may name "live": {"dir": <folder inside the chat folder>, "token": <run token>} (a plain string is the dir).
# The build runs on the agent desktop, so nothing lands on the owner's screen; Windows does not draw hidden desktops, so it
# can only be seen and steered through the build's own hook, which speaks NEYVIA LIVE PROTOCOL v1 (live_view.py): while
# live/enabled exists (it holds the token) the build serves its frames and takes a virtual controller over one local
# socket named in live/port.json. Neyvia creates and removes enabled and relays frames (60 a second) and the owner's pad;
# it never sends keys to a window.
PAD_BUTTONS = ("left", "right", "up", "down", "a", "b", "x", "y", "lb", "rb", "lt", "rt", "start", "back", "ls", "rs")
PAD_AXES = ("lx", "ly", "rx", "ry")
_live_tokens: dict[str, str] = {}


def _live(folder: Path, receipt: dict) -> tuple[Path, str] | None:
    value = receipt.get("live")
    if isinstance(value, str):
        value = {"dir": value}
    if not isinstance(value, dict) or not str(value.get("dir") or "").strip():
        return None
    return _inside(folder, str(value["dir"])), str(value.get("token") or "")


def _write_atomic(path: Path, text: str) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def _live_view(session_id: str, folder: Path, receipt: dict) -> dict | None:
    if _live(folder, receipt) is None:
        return None
    from . import live_view
    relay = live_view.get(session_id)
    return {"available": True, "enabled": relay is not None, **({"status": relay.status()} if relay else {})}


def _alive(pid: int) -> bool:
    game = _games.get(pid)
    if game is not None:  # on a Mac an ended child still answers a signal until its exit is read
        return game.poll() is None
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:  # it runs, for another user
            return True
        except (OSError, OverflowError):
            return False
    import ctypes  # os.kill(pid, 0) on Windows sends CTRL_C to the target; ask for its exit code instead
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    try:
        return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        kernel.CloseHandle(handle)


def _target_running(where: Path) -> bool:
    try:
        pid = int(json.loads((where / "port.json").read_text(encoding="utf-8")).get("pid") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    return pid > 0 and _alive(pid)


def _pictured(key: str) -> bool:
    """Was the game that runs now seen in any view? Then it is loaded, and it may hold what the person played."""
    return any("firstFrame" in timeline for timeline in _views.get(key, {}).get("timelines", ()))


def _given_up(key: str, running: dict) -> bool:
    """Is the hidden game to be ended, because its newest view waited its full time without a picture? One that was seen
    before may only be busy, so the person says so with a second press. After a minute without it, it gets another view."""
    views, pid = _views.get(key, {}), running["pid"]
    if not views.get("silent"):
        return False
    if not _pictured(key):
        return True
    asked = _asked.get(key)
    if not running.get("hidden") or asked and asked[:2] == ("live", pid) and time.monotonic() - asked[2] > AGAIN_S[1]:
        _asked.pop(key, None)
        views["silent"] = False
        return False
    if _again(key, "live", pid):
        return True
    raise _error("playable_running", "This hidden build sends no picture any more. Try again now and Neyvia ends it and starts it "
                                     "again; what it has not saved is lost. Or wait a minute, and Neyvia only looks again.")


def live_switch(session_id: str, folder: Path, on: bool, viewer: str = "", root: Path | None = None) -> dict:
    """Take control (on) or hand back (off). On writes live/enabled with a fresh token and connects the relay. A view
    hands back only what it took: an off from a view that a newer view replaced (``viewer`` differs) changes nothing."""
    from . import live_view
    receipt = load(folder)
    live = _live(folder, receipt) if receipt else None
    if live is None:
        raise _error("live_unavailable", "This build has no live channel, so it can't be taken over from here.", 404)
    where, fixed = live
    if on:
        relay = live_view.get(session_id)
        if relay is None:
            spec = receipt["live"] if isinstance(receipt.get("live"), dict) else {}
            key = os.path.normcase(str(folder))
            with _lock:
                started = _busy.get(key) in ("play", "live")  # a start already under way: wait for it
            running = _playing(root, folder) if root is not None and not started else None
            # A game of another build, or one that shows no picture in all the time it has, is not what the person wants.
            stale = running and (running["build"] != _build_id(receipt) or _given_up(key, running))
            if not started and spec.get("launch") and root is not None and (stale if running else not _target_running(where)):
                start(root, folder, "live")  # switch the build on and start it hidden; the relay waits for its socket
                started = True
            # One token per live folder for the service's lifetime: a quick re-take (or a view mounted twice) must not
            # leave the target serving an older token than the relay expects.
            token = fixed or _live_tokens.setdefault(os.path.normcase(str(where)), live_view.token())
            where.mkdir(parents=True, exist_ok=True)
            _write_atomic(where / "enabled", token)
            usual = 120.0 if started or running and running.get("hidden") and not _pictured(key) else 30.0  # it may still be loading
            try:
                wait_s = float(spec.get("startSeconds") or 0) or usual
            except (TypeError, ValueError):
                wait_s = usual
            wait_s = max(5.0, min(600.0, wait_s))  # what the relay really waits
            relay = live_view.open_socket(session_id, where, token, kind=str(receipt.get("kind") or "game"),
                                          title=str(receipt.get("title") or "This build")[:80], wait_s=wait_s)
            views = _views.setdefault(key, {"timelines": [], "silent": False})
            views["timelines"].append(relay.timeline)
            relay.on_close = _chain(relay.on_close, lambda: _unlink(where / "enabled"))
            if root is not None:  # its last seconds become the card's "last run" strip once it stops
                from .play_recent import recording_dir
                relay.record_to = recording_dir(Path(root), folder)
                relay.record_build = str(receipt.get("build") or "")

                def silent():  # a channel that broke off early is no reason to end a game
                    if "firstFrame" in relay.timeline:
                        views["silent"] = False
                    elif relay.error and time.monotonic() - relay.timeline["opened"] >= wait_s:
                        views["silent"] = True
                relay.on_close = _chain(relay.on_close, silent)
        relay.viewer = viewer
    else:
        relay = live_view.get(session_id)
        if relay is not None and viewer and getattr(relay, "viewer", "") not in ("", viewer):
            return _live_view(session_id, folder, receipt) or {}
        live_view.close(session_id)
        _unlink(where / "enabled")
    return _live_view(session_id, folder, receipt) or {}


def offer(root: Path, session_id: str, folder: Path, *, note: str = "", by: str = "") -> dict:
    """An agent shows its build to the owner. The receipt's commands are the agent's own words, so none runs here:
    Take control on the card (live_on) is the owner's click that starts them."""
    receipt = load(folder)
    if receipt is None or _live(folder, receipt) is None:
        raise _error("live_unavailable", "This build has no live channel, so it can't be offered to try here.", 404)
    changed = _changed(folder, receipt)
    if changed:
        raise _error("playable_changed", changed)
    payload = {"key": session_id, "kind": str(receipt.get("kind") or "game"), "title": str(receipt.get("title") or "This build")[:80],
               "note": note[:300], "by": by[:80], "command": "connected_playable_command", "offeredAt": time.time()}
    from .ui_command_bus import bus_for
    bus_for(Path(root)).emit("live.offer", payload)
    return payload


def _chain(first, second):
    def both():
        if first:
            first()
        second()
    return both


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def live_input(session_id: str, body: dict) -> dict:
    """The owner's pad state, as the build reads it: buttons 0/1, sticks -1..1."""
    from . import live_view
    relay = live_view.get(session_id)
    if relay is None:
        raise _error("live_off", "Take control first.", 409)
    raw = body.get("pad") if isinstance(body.get("pad"), dict) else {}
    pad = {name: 1 if raw.get(name) else 0 for name in PAD_BUTTONS}
    for name in PAD_AXES:
        try:
            pad[name] = max(-1.0, min(1.0, round(float(raw.get(name) or 0), 3)))
        except (TypeError, ValueError):
            pad[name] = 0.0
    try:
        return {"ok": True, "seq": relay.send({"pad": pad})}
    except live_view.LiveError as exc:
        raise _error(exc.code, exc.message, exc.status) from exc


# ---- what the screen gets --------------------------------------------------------------------------------------------

def view(root: Path, folder: Path, *, grant=None, session_id: str = "") -> dict:
    try:
        receipt = load(folder)
    except (PlayError, Exception) as exc:  # noqa: BLE001  a broken receipt is shown, not hidden
        return {"exists": True, "problem": getattr(exc, "message", str(exc)), "folder": str(folder)}
    if receipt is None:
        return {"exists": False, "folder": str(folder)}
    frame = _newest_image(folder, receipt.get("frame"))
    frame_row = None
    if frame is not None:
        stat = frame.stat()
        frame_row = {"name": frame.name, "modified": stat.st_mtime,
                     "mediaRef": grant(str(frame), stat.st_mtime) if grant else None}
    key = os.path.normcase(str(folder))
    with _lock:
        running = _busy.get(key)
    files = _files(folder, receipt)
    checks = _checks(root, folder, receipt, files)
    return {
        "exists": True, "folder": str(folder), "title": str(receipt.get("title") or "This build")[:80],
        "build": str(receipt["build"])[:120], "builtAt": receipt.get("builtAt"), "markedAt": receipt["_mtime"],
        "notes": [note[:240] for note in (receipt.get("notes") or [])[:MAX_NOTES]], "checks": checks,
        "files": files, "buildSha256": build_hash(receipt), "inUse": _in_use(folder, receipt), "canLaunch": bool(receipt.get("launch")),
        "frame": frame_row, "running": running, "last": _last(root, folder),
        "kind": receipt.get("kind") or None, "source": MADE if receipt.get("_made") else RECEIPT,
        "gate": _gate_state(receipt, files) if receipt.get("_made") else None,
        "live": _live_view(session_id, folder, receipt),
        "recent": _recent(root, folder, receipt),
    }


def _recent(root: Path, folder: Path, receipt: dict) -> dict | None:
    from .play_recent import summary
    try:
        return summary(Path(root), folder, receipt)
    except Exception:  # noqa: BLE001 - the strip is a nicety; the card still shows the newest frame
        return None


def _folder_of(broker, session_id: str) -> Path:
    now = time.monotonic()
    cached = _folders.get(session_id)
    if cached and now - cached[0] < 60:
        cwd = cached[1]
    else:
        cwd = None
        try:  # the chat's summary names its folder; reading its transcript (the old way) took seconds on a long chat
            cwd = broker.session_cwd(session_id)
        except Exception:  # noqa: BLE001 - fall back to the transcript's own session row
            pass
        if not cwd:
            page = broker.read(session_id, limit=1) or {}
            cwd = (page.get("session") or {}).get("cwd")
        _folders[session_id] = (now, cwd)
    if not cwd or not Path(cwd).is_dir():
        raise _error("playable_missing", "This chat has no folder on this PC.", 404)
    return Path(cwd)


def _granter(session_id: str):
    def grant(path: str, modified: float) -> str:
        from .connected_run_view import _granted, _granted_lock
        from .connected_sessions.codex_items import media_token
        token = media_token(f"{path}|{modified}")  # a new token per frame, so the screen never shows a stale one
        with _granted_lock:
            _granted.setdefault(session_id, {})[token] = path
        return token
    return grant


def command(broker, body: dict) -> dict:
    """connected_playable_command {id, action: get | play | off | live_on | live_off | input (+ pad) | offer (+ note, by)}.

    The live picture itself streams from GET /api/connected/live-stream?id=<chat id> (live_view.stream)."""
    session_id = str(body.get("id") or body.get("sessionId") or "")
    if not session_id.startswith("external:"):
        raise _error("invalid_request", "id is a chat id (external:<app>:<device>:<chat>).", 400)
    action = str(body.get("action") or "get")
    if action == "input":  # up to 60 a second: no folder lookup
        return live_input(session_id, body)
    _use_root(Path(broker.root))
    folder = _folder_of(broker, session_id)
    if action == "get":
        return view(Path(broker.root), folder, grant=_granter(session_id), session_id=session_id)
    if action in ("play", "off"):
        start(Path(broker.root), folder, action)
        return view(Path(broker.root), folder, grant=_granter(session_id), session_id=session_id)
    if action in ("live_on", "live_off"):
        return live_switch(session_id, folder, action == "live_on", str(body.get("viewer") or "")[:64], root=Path(broker.root))
    if action == "offer":
        return offer(Path(broker.root), session_id, folder, note=str(body.get("note") or ""), by=str(body.get("by") or ""))
    raise _error("invalid_request", "action is get, play, off, live_on, live_off, input or offer.", 400)

"""Where the apps made with App Factory lie: one small list in Neyvia's own data folder (app -> the folder it was made in).

An app is made in the folder of the chat that was open. The list lets every chat, Home and the next day find it again. It is
only a list and no permission: a folder in it is used when it is Neyvia's own, a saved project or one the person opened, or
when the person made the app there themselves. A program or an agent is never helped to a folder it could not name itself.
Each app stays in its own folder below that place (app_factory._in_place), whatever its file says.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from .app_factory import APP_FACTORY_JOBS, APP_FACTORY_ROOT, AppFactory, job_id_fits
from .durability import atomic_write_json

FILE = APP_FACTORY_ROOT / "places.json"
SCHEMA = "neyvia.app-places/v1"
ANSWER_SECONDS = 2.0  # a disk that says nothing for so long counts as not connected
MOST_LISTED = 100
_lock = threading.RLock()
_asked: dict[str, tuple[threading.Thread, float]] = {}  # disk -> the look at it that has not come back, and since when


def _disk(folder: str) -> str:
    from .folder_moves import _drive
    return Path(folder).anchor if os.name == "nt" else _drive(folder)


def state_of(folder: str) -> str:
    """"here", "gone", or "away" when the disk of this folder is not connected or does not answer."""
    from .folder_moves import _can_be_away
    disk, found = _disk(folder), []

    def look() -> None:
        try:
            found.append("here" if os.path.isdir(folder) else "gone" if os.path.isdir(disk) else "away")
        except (OSError, ValueError):
            found.append("away")
    if not _can_be_away(folder):
        look()
        return found[0] if os.name == "nt" or found[0] == "here" else "gone"
    waiting, since = _asked.get(disk) or (None, 0.0)
    if waiting is not None and waiting.is_alive():
        if time.monotonic() - since > ANSWER_SECONDS:
            return "away"  # one look at a disk that does not answer is enough
    else:
        waiting = None
    thread = threading.Thread(target=look, name="app-places", daemon=True)
    if waiting is None:
        _asked[disk] = thread, time.monotonic()
    thread.start()
    thread.join(ANSWER_SECONDS)
    return found[0] if found else "away"


class AppPlaces:
    def __init__(self, backend: Any) -> None:
        self.backend, self.home = backend, Path(backend.root).resolve()

    # ---- the list -------------------------------------------------------------------------------

    def _read(self) -> dict[str, Any]:
        try:
            saved = json.loads((self.home / FILE).read_text(encoding="utf-8"))
            places = {job: row for job, row in saved["places"].items() if job_id_fits(job) and isinstance(row, dict) and isinstance(row.get("root"), str)}
            return {"schema": SCHEMA, "places": places, "waiting": [text for text in saved.get("waiting") or [] if isinstance(text, str)]}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def _write(self, saved: dict[str, Any]) -> None:
        atomic_write_json(self.home / FILE, saved)

    def _short(self, root: Path) -> str:
        """Folders in Neyvia's own data folder are named from there, so they are still right after that was moved."""
        return root.relative_to(self.home).as_posix() if root.is_relative_to(self.home) else str(root)

    def _full(self, text: str) -> str:
        return str(self.home / text)  # a full path stays what it is

    def note(self, root: Path, jobs: list[dict[str, Any]], *, person: bool) -> None:
        """These apps lie in ``root``, a folder that was just checked. The first place of an app stays while the app is there."""
        with _lock:
            saved = self._read() or self._first_look()
            changed = False
            for job in jobs:
                job_id, name = str(job.get("jobId") or ""), str((job.get("spec") or {}).get("name") or "")
                known, row = saved["places"].get(job_id) or {}, {"root": self._short(root), "name": name, "person": person}
                if known.get("root") == row["root"]:
                    row["person"] = bool(known.get("person") or person)
                elif known and self._has(self._full(known["root"]), job_id) is not False:
                    continue
                if job_id_fits(job_id) and known != row:
                    saved["places"][job_id], changed = row, True
            if changed:
                self._write(saved)

    @staticmethod
    def _has(root: str, job_id: str) -> bool | None:
        """Whether the app is in this folder; None when its disk is away."""
        state = state_of(root)
        return None if state == "away" else state == "here" and (Path(root) / APP_FACTORY_JOBS / f"{job_id}.json").is_file()

    def _known_folders(self) -> dict[str, bool]:
        """Every folder in which the person can have made an app before there was this list; False for one that is only
        known from a chat that ran there. Home, Documents and the like are not among them: no chat works in all of them, and
        a Mac asks the person before a program looks into them."""
        from .connected_sessions.broker import broker_for
        from .connected_sessions.registry import APPS
        from .neyvia_files_tools import OPENED
        from .ui_command_bus import bus_for
        folders = [str(self.home), *(text.strip().strip('"') for name in ("FLUXIO_WORKSPACE_ROOTS", "FLUXIO_FOLDER_ROOTS")
                                     for text in re.split(r"[;\n]", os.environ.get(name, "")))]
        try:
            rows = json.loads((self.home / ".agent_control" / "workspaces.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rows = []
        rows = rows.get("workspaces") if isinstance(rows, dict) else rows
        folders += [str(row.get("root_path") or row.get("rootPath") or "") for row in rows or [] if isinstance(row, dict)]
        bus = bus_for(self.home)
        folders += [str(row.get("path") or "") for key in ("projects", OPENED) for row in (bus.get(key) or {}).values() if isinstance(row, dict)]
        chats = self.home / ".neyvia" / "chats"
        folders += [str(folder) for folder in (chats.iterdir() if chats.is_dir() else ())]
        store = broker_for(self.home, self.backend).store
        ran = [str(folder) for app in APPS for folder in store.last_folders(app).values() if folder]
        return {folder: sure for sure, some in ((False, ran), (True, folders)) for folder in some if folder and Path(folder).is_absolute()}

    def _first_look(self, folders: dict[str, bool] | None = None) -> dict[str, Any]:
        """The apps made before this list, taken up once. A disk that is away is asked again when apps are listed."""
        from .caller_paths import _holds_home
        saved = self._read() or {"schema": SCHEMA, "places": {}, "waiting": []}
        later = []
        folders = self._known_folders() if folders is None else folders
        for folder in sorted(folders, key=folders.get, reverse=True):  # of a copied project the place the person named counts
            state = state_of(folder)
            if state == "away":
                later.append(folder)
            if state != "here":
                continue
            try:
                root = Path(folder).resolve()
                if root != self.home and _holds_home(root):
                    continue
                files = sorted((root / APP_FACTORY_JOBS).glob("app-*.json"))
            except OSError:
                continue  # a folder that cannot be read has no app to show
            for file in files:
                if not job_id_fits(file.stem) or file.stem in saved["places"]:
                    continue
                try:
                    name = json.loads(file.read_text(encoding="utf-8"))["spec"]["name"]
                except (OSError, ValueError, KeyError, TypeError):
                    continue  # one damaged file hides no other app
                saved["places"][file.stem] = {"root": self._short(root), "name": str(name or ""), "person": folders[folder]}
        saved["waiting"] = later
        self._write(saved)
        return saved

    def _all(self) -> dict[str, dict[str, Any]]:
        with _lock:
            return (self._read() or self._first_look())["places"]

    # ---- finding an app -------------------------------------------------------------------------

    def _may(self, row: dict[str, Any], person: bool) -> bool:
        """Whether whoever asks may use the folder of this app."""
        root = self._full(row["root"])
        try:
            if person and row.get("person") and str(Path(root).resolve()) == root:
                return True
            self.backend._resolve_execution_workspace(root, person=person)
            return True
        except (RuntimeError, ValueError, OSError):
            return False

    def factory(self, job_id: object, sent: object = None, *, person: bool) -> AppFactory:
        """The App Factory of the folder this app was made in, whichever chat asks. ``sent``: the folder of that chat."""
        job_id = str(job_id or "").strip()
        if not job_id_fits(job_id):
            raise RuntimeError("App Factory job id is invalid.")
        row = self._all().get(job_id)
        root = self._full(row["root"]) if row else ""
        state = state_of(root) if row else ""
        if state == "here" and self._may(row, person) and self._has(root, job_id):
            return AppFactory(root)
        trouble = None
        if sent:
            try:
                factory = AppFactory(self.backend._resolve_execution_workspace(sent, person=person))
                if self._has(str(factory.root), job_id):
                    self.note(factory.root, [factory.get_job(job_id)], person=person)
                    return factory
            except RuntimeError as error:
                trouble = error
        if state in ("away", "gone") and person:
            raise RuntimeError(self.missing(row, state))
        raise trouble or RuntimeError(f"App Factory job was not found: {job_id}")

    def missing(self, row: dict[str, Any], state: str) -> str:
        """In plain words why an app cannot be opened now, and what helps. Only for the person: it names their folder."""
        root, name = self._full(row["root"]), row.get("name") or "This app"
        if state == "away":
            return f"{name} is in {root}. That disk or computer is not connected or does not answer. Connect it, then open the app again."
        from .folder_moves import place_now
        place = place_now(self.home, root)
        found = f"It seems to be {place} now. Start" if place else "It was renamed, moved or deleted. If it has another name or place now, start"
        return f"{name} was in {root}, and that folder is not there any more. {found} a chat in that folder and open App Factory beside it."

    def jobs(self, own: AppFactory, *, person: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """(every app whoever asks may use, the newest first; the ones of the person that cannot be opened now, and why).
        ``own``: the App Factory of the folder that was asked for."""
        with _lock:
            saved = self._read() or self._first_look()
            if saved["waiting"]:
                saved = self._first_look(dict.fromkeys(saved["waiting"], False))
        jobs = own.list_jobs(limit=200)
        self.note(own.root, jobs, person=person)
        found, not_here = {job["jobId"]: job for job in jobs}, []
        folders: dict[str, dict[str, dict[str, Any]]] = {}
        for job_id, row in self._all().items():
            folders.setdefault(self._full(row["root"]), {})[job_id] = row
        for root, rows in folders.items():
            state = state_of(root)
            if state != "here":
                not_here += [{"jobId": job_id, "name": row.get("name") or "", "folder": root, "state": state, "detail": self.missing(row, state)}
                             for job_id, row in rows.items() if person]
            elif root != str(own.root) and (mine := {job_id for job_id, row in rows.items() if self._may(row, person)}):
                # Of a copied project the first place counts, so one app is not listed twice.
                found.update({job["jobId"]: job for job in AppFactory(root).list_jobs(limit=200) if job["jobId"] in mine})
        return sorted(found.values(), key=lambda job: str(job.get("updatedAt") or ""), reverse=True)[:MOST_LISTED], not_here

"""Owner-only browser password export/import. Jobs retain only safe public summaries.

No export path or bytes enter browser state, action receipts, model tools or logs.
A native picker and a short-lived Downloads watch are the only file selectors.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import copy
import ctypes
import hashlib
import os
from pathlib import Path
import stat
import threading
import time

from . import browser_password_sources as sources
from .browser_password_exports import MAX_BYTES, decode

ACTIVE = {"choosing", "waiting", "importing", "deleting"}
OPERATIONS = {"vault.import.sources", "vault.import.start", "vault.import.pick", "vault.import.status",
              "vault.import.cancel", "vault.import.delete"}


def _signature(status):
    return (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns)


def _file_stamp(stream):
    """Private identity/content stamp. Windows can finalise write timestamps only on close."""
    stream.flush()
    stream.seek(0)
    digest, size = hashlib.sha256(), 0
    while block := stream.read(65536):
        size += len(block)
        if size > MAX_BYTES:
            raise OSError("Export grew while open")
        digest.update(block)
    status = os.fstat(stream.fileno())
    return (status.st_dev, status.st_ino, status.st_size, digest.digest())


@contextmanager
def _open_export(path):
    """No links/junctions, devices, hard links or shared Windows writer handles."""
    from .neyvia_browser import fail
    path = Path(path)
    if not path.is_absolute() or not sources._plain_path(path) or path.suffix.lower() not in {".csv", ".json", ".1pux"}:
        fail("unsafe_export_file", "Choose a regular CSV, JSON or 1PUX file, outside linked folders")
    named = path.stat()
    if os.name == "nt":
        import msvcrt
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = ctypes.c_void_p
        kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                      ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        # READ|WRITE|DELETE; share=0 keeps browser/scanner writers out. Delete via this handle below.
        handle = kernel.CreateFileW(str(path), 0xC0010000, 0, None, 3, 0x00200000, None)
        if handle == ctypes.c_void_p(-1).value:
            fail("export_file_busy", "Close the exported file in other apps, then choose it again")
        try:
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
        except Exception:
            kernel.CloseHandle(ctypes.c_void_p(handle))
            raise
    else:
        descriptor = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "r+b") as stream:
        status = os.fstat(stream.fileno())
        if (not stat.S_ISREG(status.st_mode) or status.st_nlink != 1 or
                getattr(status, "st_file_attributes", 0) & 0x400 or status.st_size > MAX_BYTES or
                (status.st_dev, status.st_ino) != (named.st_dev, named.st_ino)):
            fail("unsafe_export_file", "Choose an unlinked regular export under 20 MB")
        yield stream


def _erase(stream, path):
    """Overwrite + fsync before unlink. This makes no forensic-erasure promise for SSDs/backups."""
    stream.seek(0)
    remaining = os.fstat(stream.fileno()).st_size
    block = b"\0" * 65536
    while remaining:
        written = stream.write(block[:min(remaining, len(block))])
        if not written:
            raise OSError("Export overwrite incomplete")
        remaining -= written
    stream.flush()
    os.fsync(stream.fileno())
    if os.name == "nt":
        # share=0 prevents unlink-by-path on Windows. Set disposition on the exact open file instead.
        import msvcrt
        delete = ctypes.c_ubyte(1)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        if not kernel.SetFileInformationByHandle(ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno())),
                                                4, ctypes.byref(delete), ctypes.sizeof(delete)):
            raise OSError("Export deletion incomplete")
    else:
        opened, named = os.fstat(stream.fileno()), path.stat()
        if (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino):
            raise OSError("Export path changed")
        path.unlink()


def _stays(imported, left):
    """What the person reads when the export holds more than Neyvia keeps: it may be the only copy of the rest."""
    rows = "; ".join(f"{count} {'row' if count == 1 else 'rows'} {why}" for why, count in left.items())
    return (f"{imported} sign-ins imported. The export file was not deleted, because it still holds something Neyvia does not keep: "
            f"{rows}. The passwords in it can be read by anybody who opens it, so save what you need from it and then delete it yourself.")


def merge(service, rows, profile):
    """One encrypted commit. Existing credentials update by profile + origin + username."""
    from .browser_vault import MAX_ENTRIES, _read, _write, _summary
    from .neyvia_browser import fail, identity
    with service.lock:
        if not any(p["id"] == profile for p in service.state["profiles"]):
            fail("unknown_profile", "Choose an existing Neyvia browser profile")
        data = _read(service)
        groups = {}
        for entry in data["entries"]:
            if entry["profileId"] == profile:
                groups.setdefault((entry["origin"], entry["username"]), []).append(entry)
        index = {key: next((e for e in group if e["active"]), group[0]) for key, group in groups.items()}
        added = sum((r["origin"], r["username"]) not in index for r in rows)
        if len(data["entries"]) + added > MAX_ENTRIES:
            fail("vault_limit", "The vault is full; no sign-ins were imported and the export was left intact")
        updated, unchanged, result = 0, 0, []
        for row in rows:
            key = (row["origin"], row["username"])
            entry = index.get(key)
            if entry is None:
                entry = {"id": identity("login"), "profileId": profile, "label": row["origin"], "revision": 1,
                         "shared": False, "active": True, **row}
                data["entries"].append(entry)
                index[key] = entry
            else:
                changed = entry["password"] != row["password"] or entry["shared"] or not entry["active"]
                entry.update(password=row["password"], active=True, shared=False,
                             revision=entry["revision"] + int(changed))
                updated += int(changed)
                unchanged += int(not changed)
            # Older manually saved duplicates must not leave a second shared handle usable.
            for duplicate in groups.get(key, []):
                if duplicate is not entry and (duplicate["active"] or duplicate["shared"]):
                    duplicate.update(active=False, shared=False, revision=duplicate["revision"] + 1)
            result.append(_summary(entry))
        _write(service, data)  # Uses the existing Windows-account DPAPI helper and durable atomic replace.
        return {"imported": len(rows), "added": added, "updated": updated, "unchanged": unchanged, "entries": result}


class PasswordImport:
    def __init__(self, service):
        self.service = service
        self.lock = threading.RLock()
        self.job = None
        self.stop = threading.Event()

    def view(self):
        with self.lock:
            return {"ok": True, "job": {k: copy.deepcopy(v) for k, v in self.job.items() if not k.startswith("_")} if self.job else None}

    def request(self, op, args):
        from .neyvia_browser import fail, identity
        if op == "vault.import.sources":
            return {"ok": True, "sources": [sources.public_source(row) for row in sources.discover()]}
        if op == "vault.import.status":
            return self.view()
        with self.lock:
            if op in {"vault.import.cancel", "vault.import.delete"}:
                if not self.job or args.get("importId") != self.job["id"]:
                    fail("unknown_import", "Open the current password import")
                if op == "vault.import.cancel":
                    if self.job["status"] in {"choosing", "waiting"}:
                        self.stop.set()
                        if self.job["status"] == "choosing":
                            # The native dialog owns its Cancel button. Do not open a second picker behind it.
                            self.job.update(message="Close the file picker on this PC to cancel. No file will be imported.")
                        else:
                            self.job.update(status="cancelled", message="Import cancelled. No file was changed.")
                    return self.view()
                if self.job["status"] != "cleanup_required" and not (self.job["status"] == "done" and self.job.get("fileKept")):
                    fail("invalid_import", "Only a pending file deletion can be retried")
                self.job.update(status="deleting", message="Deleting the imported export…")
                threading.Thread(target=self._retry_delete, daemon=True, name="vault-export-delete").start()
                return self.view()
            if self.job and (self.job["status"] in ACTIVE or self.job["status"] == "cleanup_required"):
                fail("import_in_progress", "Finish or cancel the current import; retry any pending file deletion first")
            profile = args.get("profileId")
            with self.service.lock:
                if not any(p["id"] == profile for p in self.service.state["profiles"]):
                    fail("unknown_profile", "Choose an existing Neyvia browser profile")
            source = None
            if op == "vault.import.start":
                source = next((row for row in sources.discover() if row["id"] == args.get("sourceId")), None)
                if source is None:
                    fail("unknown_browser_profile", "Refresh the installed browser profiles and choose one")
            self.stop = threading.Event()
            self.job = {"id": identity("import"), "profileId": profile, "status": "waiting" if source else "choosing",
                        "fileDeleted": False, "message": source["instruction"] if source else "Choose an export in the file picker on this PC.",
                        **({"source": sources.public_source(source)} if source else {})}
            threading.Thread(target=self._run, args=(source, self.job, self.stop), daemon=True, name="vault-password-import").start()
            return self.view()

    def _update(self, **values):
        with self.lock:
            self.job.update(values)

    def _run(self, source, job, stop):
        from .neyvia_browser import BrowserError
        try:
            if source:
                directory = sources.downloads_directory()
                before = self._downloads(directory)
                sources.open_export(source)
                path = self._watch(directory, before, stop)
            else:
                path = sources.pick_export()
            with self.lock:
                if self.job is not job:
                    return
                if stop.is_set():
                    self.job.update(status="cancelled", message="Import cancelled. No file was changed.")
                    return
                if path is None:
                    self.job.update(status="cancelled", message="No export selected. No file was changed.")
                    return
                self.job.update(status="importing", message="Importing sign-ins into this profile…")
            self._consume(path)
        except BrowserError as error:
            self._failed(job, stop, error.code, str(error))
        except Exception:
            # Native/OS/parser errors may contain secret text. Never log or return them.
            self._failed(job, stop, "password_import_failed",
                         "The export could not be imported. No file was deleted. Close it in other apps and choose it again.")

    def _failed(self, job, stop, code, message):
        with self.lock:
            if self.job is not job:
                return
            if stop.is_set():
                self.job.update(status="cancelled", message="Import cancelled. No file was changed.")
            elif self.job.get("imported"):
                self.job.update(status="cleanup_required", fileDeleted=False, errorCode=code,
                                message=f"{self.job['imported']} sign-ins imported; file deletion could not be confirmed. Retry file deletion.")
            else:
                self.job.update(status="error", errorCode=code, message=message)

    @staticmethod
    def _downloads(directory):
        try:
            if not sources._plain_path(directory):
                raise OSError("Linked Downloads folder")
            return {p: _signature(p.stat()) for p in directory.iterdir() if p.suffix.lower() == ".csv" and
                    p.is_file() and sources._plain_path(p)}
        except OSError:
            return {}

    def _watch(self, directory, before, stop):
        from .neyvia_browser import fail, BrowserError
        deadline, stable, rejected = time.monotonic() + 600, {}, {}
        while time.monotonic() < deadline:
            if stop.wait(1):
                return None
            candidates = []
            for path, signature in self._downloads(directory).items():
                if before.get(path) == signature or rejected.get(path) == signature:
                    continue
                previous, since = stable.get(path, (None, time.monotonic()))
                stable[path] = (signature, since) if previous == signature else (signature, time.monotonic())
                if previous != signature or time.monotonic() - since < 2 or signature[2] == 0:
                    continue
                try:
                    with _open_export(path) as stream:
                        # Only a new, complete, supported password CSV qualifies; unrelated downloads stay intact.
                        decode(stream.read(MAX_BYTES + 1), ".csv")
                    candidates.append(path)
                except BrowserError as error:
                    if error.code in {"invalid_password_export", "unsafe_export_file"}:
                        rejected[path] = signature
                except OSError:
                    pass  # A browser may still hold the file; retry once it closes the handle.
            if len(candidates) > 1:
                fail("ambiguous_password_export", "Several password exports appeared. Choose the file to import; no files were changed")
            if candidates:
                return candidates[0]
        fail("password_export_timeout", "No password CSV arrived in Downloads within 10 minutes. Choose the exported file instead")

    def _consume(self, path):
        with _open_export(path) as stream:
            left = Counter()
            rows, skipped, duplicates = decode(stream.read(MAX_BYTES + 1), path.suffix.lower(), left)
            stamp = _file_stamp(stream)
            result = merge(self.service, rows, self.job["profileId"])
            del rows
            if left:  # deleting it would take the only copy of what was not imported; the person can still ask for it
                self._update(**result, _cleanup=(path, stamp), skipped=skipped, duplicates=duplicates, status="done", fileKept=True,
                             message=_stays(result["imported"], left))
                return
            self._update(**result, _cleanup=(path, stamp),
                         skipped=skipped, duplicates=duplicates, status="deleting", message="Sign-ins saved. Deleting the export…")
            try:
                _erase(stream, path)
                expected = _file_stamp(stream)
            except Exception:
                self._cleanup_needed(path, stream)
                return
        if path.exists():
            # Windows only removes a disposition-marked file when the handle closes.
            self._update(status="cleanup_required", _cleanup=(path, expected),
                         message=f"{self.job['imported']} sign-ins imported; file deletion could not be confirmed. Retry file deletion.")
            return
        self._deleted()

    def _cleanup_needed(self, path, stream):
        try:
            stream.flush()
        except OSError:
            pass
        self._update(status="cleanup_required", _cleanup=(path, _file_stamp(stream)),
                     message=f"{self.job['imported']} sign-ins imported; file deletion failed. Retry file deletion.")

    def _retry_delete(self):
        try:
            path, expected = self.job["_cleanup"]
            if not sources._plain_path(path):
                raise OSError("Export path changed")
            try:
                path.lstat()
            except FileNotFoundError:
                self._deleted()  # The owner removed the export after a failed cleanup.
                return
            with _open_export(path) as stream:
                if _file_stamp(stream) != expected:
                    raise OSError("Export changed")
                try:
                    _erase(stream, path)
                except Exception:
                    self._cleanup_needed(path, stream)
                    return
            if path.exists():
                raise OSError("Export still present")
            self._deleted()
        except Exception:
            self._update(status="cleanup_required", message=f"{self.job['imported']} sign-ins imported; file deletion failed. Close the export in other apps and retry, or remove it yourself on this PC.")

    def _deleted(self):
        with self.lock:
            self.job.pop("_cleanup", None)
            self.job.pop("fileKept", None)
            self.job.update(status="done", fileDeleted=True, message=f"{self.job['imported']} sign-ins imported, file deleted")


def request(service, op, args, *, owner):
    from .neyvia_browser import fail
    if not owner:
        fail("owner_required", "Only the owner may import passwords or inspect password imports")
    if os.name != "nt":
        fail("vault_unavailable", "Saved passwords work on Windows only for now, so there is nothing to import them into. You can still sign in on the page yourself.")
    if op not in OPERATIONS or set(args) - {"sourceId", "profileId", "importId"}:
        fail("invalid_import", "Use the password import controls in Profiles & passwords")
    # Initialisation only under the service lock. Jobs never hold it while opening a dialog or waiting for a file.
    with service.lock:
        importer = getattr(service, "password_import", None)
        if importer is None:
            importer = service.password_import = PasswordImport(service)
    return importer.request(op, args)

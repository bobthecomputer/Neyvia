"""Bounded password-export decoding. Call only inside the private owner import worker.

No raw row, parser exception, title, notes or credential is returned to the UI.
Python's csv/zipfile/json readers suffice; no browser database or vendor SDK is needed.
"""
from __future__ import annotations

from collections import Counter
import csv
import io
import json
import zipfile

MAX_BYTES = 20 * 1024 * 1024
MAX_ROWS = 20000
# What an import leaves in the file, in the words the person reads.
NOT_A_LOGIN, NO_PASSWORD, NO_ADDRESS = "of another kind, such as a note or a card", "without a name or password Neyvia can use", "for an address that is not a secure website"
MORE_THAN_A_LOGIN = "with a note, a one-time code or a field of their own"
ANOTHER_PASSWORD = "with another password for a sign-in that is in the file twice (the last one was kept)"
# Columns of a CSV that say nothing a person would miss. Whatever stands in any other one is not kept, whoever wrote the file.
_OF_NO_USE = {"name", "title", "type", "folder", "favorite", "fav", "group", "grouping", "category", "tags", "archived", "archiveddate", "reprompt",
              "httprealm", "formactionorigin", "guid", "timecreated", "timelastused", "timepasswordchanged"}


def _bad():
    from .neyvia_browser import fail
    fail("invalid_password_export", "Choose a browser password CSV, an unencrypted Bitwarden CSV/JSON, or a 1Password CSV/1PUX export")


def _csv(raw):
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
        _bad()
    headers = {key.strip().lower(): key for key in reader.fieldnames}
    def column(*names):
        return next((headers[n] for n in names if n in headers), None)
    site = column("url", "website", "origin", "login_uri")
    user = column("username", "login_username")
    secret = column("password", "login_password")
    if not all((site, user, secret)):
        _bad()
    more = [header for name, header in headers.items() if name not in _OF_NO_USE and header not in (site, user, secret)]
    for row in reader:
        if None in row:  # malformed extra cells: no guessing about shifted secret columns
            _bad()
        if "type" in headers and (row.get(headers["type"]) or "").lower() not in {"login", "1"}:
            yield None
        else:
            yield ([row.get(site)], row.get(user), row.get(secret), any((row.get(name) or "").strip() for name in more))


def _bitwarden(raw):
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or data.get("encrypted") is not False or not isinstance(data.get("items"), list):
        _bad()
    for item in data["items"]:
        if not isinstance(item, dict) or item.get("type") != 1:
            yield None
            continue
        login = item.get("login") or {}
        yield ([u.get("uri") for u in (login.get("uris") or []) if isinstance(u, dict)], login.get("username"), login.get("password"),
               bool(item.get("notes") or item.get("fields") or login.get("totp") or login.get("fido2Credentials")))


def _onepassword(raw):
    # Read only export.data in memory. Never extract attachments or trust archive paths.
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members = [info for info in archive.infolist() if info.filename == "export.data"]
        if len(members) != 1 or members[0].file_size > MAX_BYTES or members[0].flag_bits & 1:
            _bad()
        with archive.open(members[0]) as stream:
            payload = stream.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            _bad()
        data = json.loads(payload)
    if not isinstance(data, dict) or not isinstance(data.get("accounts"), list):
        _bad()
    for account in data["accounts"]:
        for vault in account.get("vaults") or []:
            for item in vault.get("items") or []:
                if item.get("categoryUuid") != "001" or item.get("trashed"):
                    yield None
                    continue
                details = item.get("details") or {}
                fields = details.get("loginFields") or []
                username = next((f.get("value") for f in fields if f.get("designation") == "username"), "")
                password = next((f.get("value") for f in fields if f.get("designation") == "password"), None)
                overview = item.get("overview") or {}
                urls = [u.get("url") for u in (overview.get("urls") or []) if isinstance(u, dict)]
                sections = [s for s in (details.get("sections") or []) if isinstance(s, dict)]
                yield (urls or [overview.get("url")], username, password, bool(details.get("notesPlain") or any(s.get("fields") for s in sections)))


def decode(raw, extension, left=None):
    """Private rows keyed by exact normalized origin + username; last occurrence wins. ``left``: a Counter that receives
    how many rows hold something that is not among them, and why."""
    from .browser_vault import origin
    from .neyvia_browser import BrowserError
    if not raw or len(raw) > MAX_BYTES:
        _bad()
    try:
        rows = _csv(raw) if extension == ".csv" else _bitwarden(raw) if extension == ".json" else _onepassword(raw) if extension == ".1pux" else None
        if rows is None:
            _bad()
        entries, skipped, duplicates = {}, 0, 0
        left = Counter() if left is None else left
        for index, row in enumerate(rows):
            if index >= MAX_ROWS:
                _bad()
            if row is None:
                skipped += 1
                left[NOT_A_LOGIN] += 1
                continue
            urls, username, password, more = row
            if (not isinstance(username, str) or len(username) > 512 or
                    not isinstance(password, str) or not password or len(password) > 8192 or
                    not isinstance(urls, list) or len(urls) > 100):
                skipped += 1
                left[NO_PASSWORD] += 1
                continue
            accepted = other = False
            for url in urls:
                if not isinstance(url, str) or len(url) > 8192:
                    continue
                try:
                    site = origin(url)
                except (BrowserError, ValueError, UnicodeError):
                    continue
                key = (site, username)
                duplicates += int(key in entries)
                other = other or key in entries and entries[key]["password"] != password
                entries[key] = {"origin": site, "username": username, "password": password}
                accepted = True
            skipped += int(not accepted)
            if not accepted or more:
                left[MORE_THAN_A_LOGIN if accepted else NO_ADDRESS] += 1
            if other:
                left[ANOTHER_PASSWORD] += 1
        if not entries:
            _bad()
        return list(entries.values()), skipped, duplicates
    except BrowserError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, csv.Error, zipfile.BadZipFile, RuntimeError, OSError):
        _bad()  # Never echo decoder exceptions: they may contain exported secrets.

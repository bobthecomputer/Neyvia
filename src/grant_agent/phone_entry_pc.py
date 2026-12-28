"""A small PC tool surface for the owner's NAS session. Never send PC cookies to a model."""
import json
from urllib.parse import urlsplit

from .phone_entry import release, request_cookies


class PCSession:
    def __init__(self, entry, pc, cookie):
        self.entry, self.pc = entry, pc
        self.cookie = request_cookies(cookie, pc)
        self.wrote = False

    def _call(self, path, body=None):
        if not self.cookie or self.entry.status(self.pc) != "online":
            raise ValueError("PC sign-in required")
        connection = self.entry.connector(self.pc.origin, timeout=70)
        try:
            headers = {"Host": urlsplit(self.pc.origin).netloc, "Origin": self.pc.origin, "Cookie": self.cookie,
                       "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"}
            connection.request("POST" if body else "GET", path, json.dumps(body).encode() if body else None, headers)
            response = connection.getresponse()
            raw = response.read(1024 * 1024 + 1)
            if response.status != 200 or len(raw) > 1024 * 1024:
                raise ValueError("PC unavailable")
            value = json.loads(raw)
            if value.get("ok") is False:
                raise ValueError("PC refused the request")
            return value["data"]
        finally:
            release(connection)

    def connected(self):
        data = self._call("/api/auth/status")
        return data.get("authenticated") is True and bool((data.get("user") or {}).get("username"))

    def save_note(self, text):
        if self.wrote or not text.strip() or len(text) > 100000 or not self.connected():
            raise ValueError("Cannot create note")
        # Never pass a path to write. A new note cannot replace an existing document.
        self.wrote = True
        created = self._call("/api/ui/notes", {"op": "write", "args": {"body": text}})
        result = self._call("/api/ui/notes", {"op": "read", "args": {"path": created["path"]}})
        if result.get("body") != text:
            raise ValueError("Could not verify the new note")
        return created["path"].replace("\\", "/").split("/")[-1]

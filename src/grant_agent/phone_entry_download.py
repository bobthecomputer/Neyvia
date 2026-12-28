"""Stream an existing file to the signed-in browser through the selected PC."""
import hashlib
from http.client import HTTPException
import json
import re
from urllib.parse import quote, urlencode

from .phone_entry import release, request_cookies

CHUNK = 8 * 1024 * 1024
MAXIMUM = 2 * 1024 ** 3  # existing peer hash limit


PRIVATE = "This PC keeps that file to itself, because it can hold sign-ins, keys or settings."
# Neyvia's own folder on a Windows PC lies in AppData. What chats make is in there, and that PC still decides about each file.
WORKSPACE = re.compile(r"(?i)/appdata/local/neyvia/workspace/")


class Kept(Exception):
    """The PC answered, and does not give this file. The text says why."""


def private(path):
    """Whether a file's name or folder says that it holds sign-ins, keys or settings. `.neyvia` is where chats put what they
    make; the PC knows which part of it is that."""
    normalized = path.replace("\\", "/")
    parts = WORKSPACE.sub("/", normalized, count=1).split("/")
    return (normalized.startswith("//") or ":" in normalized[2:]
            or any(part.startswith(".") and part.casefold() != ".neyvia" or part.casefold() in {"credentials", "appdata"} for part in parts)
            or bool(re.search(r"(?i)(?:^|/)(?:id_rsa|id_ed25519|credentials|secrets?|passwords?|tokens?)(?:\.|$)|\.(key|pem|pfx|p12|kdbx)$", normalized)))


def send_file(handler, entry, pc, query):
    cookies = request_cookies(handler.headers.get("Cookie", ""), pc)
    if not cookies:
        return handler.reply(401, {"error": "Sign in to this PC first."})
    if (query.get("phonePC") != [pc.id] or len(query.get("path", [])) != 1
            or handler.headers.get("Sec-Fetch-Site") not in (None, "same-origin")):
        return handler.reply(400, {"error": "Choose one file from the open PC."})
    path = query["path"][0]
    if len(path) > 4096 or private(path):
        return handler.reply(403, {"error": PRIVATE})

    def read(route, body=None, length=None):
        # The PC's UI checks the browser's real session. Its peer API then
        # enforces the pairing, that session or the share, and the path rules
        # on every single chunk.
        headers = {"Cookie": cookies, **({"Origin": pc.origin} if route == "/api/ui/files" else
                                         {"Authorization": "Neyvia-Peer " + pc.token})}
        conn = entry.connector(pc.origin, timeout=60)
        try:
            headers["Content-Type"] = "application/json"
            conn.request("GET" if body is None else "POST", route,
                         body=None if body is None else json.dumps(body).encode(), headers=headers)
            response = conn.getresponse()
            if response.status == 401 and route == "/api/ui/files":
                raise PermissionError()
            if response.status in (401, 403):
                raise Kept("Sign in with the account of this PC's owner to download files." if route == "/api/ui/files" else
                           "This PC does not give this file to your phone. It is in a private folder, or Neyvia on that PC needs an update.")
            if response.status != 200:
                raise ValueError("File unavailable")
            data = response.read((65536 if length is None else length) + 1)
            if length is not None:
                if len(data) != length:
                    raise ValueError("Wrong length")
                return data, response.headers
            if len(data) > 65536:
                raise ValueError("Bad metadata")
            return json.loads(data)
        finally:
            release(conn)

    started = False
    try:
        ui = read("/api/ui/files", {"op": "stat", "args": {"path": path}})
        info = ui.get("data") or {}
        if ui.get("ok") is not True or info.get("kind") != "file":
            raise ValueError("File unavailable")
        # The full path too: what a link, or a shorter way to write the path, leads to.
        if info.get("hidden") or info.get("protected") or private(info["path"]):
            return handler.reply(403, {"error": PRIVATE})
        name, size = info["name"], info["size"]
        if not 0 <= size <= MAXIMUM:
            return handler.reply(413, {"error": "Choose a file up to 2 GB."})
        meta = read("/api/peer/v1/files/stat", {"path": info["path"], "hash": True})
        if any(info[k] != meta[k] for k in ("path", "size", "modified", "name", "kind")):
            raise ValueError("File changed")
        expected = meta["sha256"]
        if query.get("sha256", [expected]) != [expected]:
            return handler.reply(409, {"error": "The published file changed. Check its current version first."})
        digest = hashlib.sha256()
        for offset in range(0, max(1, size), CHUNK):
            length = min(CHUNK, size - offset)
            args = urlencode({"path": info["path"], "offset": offset, "length": length})
            data, headers = read("/api/peer/v1/files/raw?" + args, length=length)
            if (headers.get("X-Neyvia-Sha256") != expected or headers.get("X-Neyvia-Size") != str(size)
                    or headers.get("X-Neyvia-Chunk-Sha256") != hashlib.sha256(data).hexdigest()):
                raise ValueError("File changed")
            digest.update(data)
            if offset + length == size and digest.hexdigest() != expected:
                raise ValueError("File changed")
            if not started:
                started = True
                handler.send_response(200)
                handler.send_header("Content-Type", "application/octet-stream")
                handler.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(name, safe=""))
                handler.send_header("Content-Length", str(size))
                handler.send_header("X-Content-Type-Options", "nosniff")
                handler.send_header("Cache-Control", "private, no-store")
                handler.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
                handler.end_headers()
            handler.wfile.write(data)
    except (ValueError, KeyError, TypeError, OSError, HTTPException, Kept) as failed:
        # After headers, an incomplete body must stay incomplete.
        if started:
            return
        if isinstance(failed, PermissionError):
            return handler.reply(401, {"error": "Sign in to this PC first."})
        if isinstance(failed, Kept):
            return handler.reply(403, {"error": str(failed)})
        if isinstance(failed, (OSError, HTTPException)):
            return handler.reply(503, {"error": "This PC stopped responding. Try the download again."})
        return handler.reply(409, {"error": "This file is gone or changed just now. Open it again, then download it."})

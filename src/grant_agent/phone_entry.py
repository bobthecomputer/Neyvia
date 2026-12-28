"""One private phone origin, hosted on an always-on member of the owner's tailnet.

Loopback only, behind Tailscale Serve. No public listener, token URLs, redirects to
PCs, or automatic retries of proxied requests. Pair tokens live in a private file,
never in the browser. The existing peer network endpoint checks revocation.
"""
from __future__ import annotations

import argparse
import gzip
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from http.client import HTTPSConnection
from http.client import HTTPException
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

class OwnPort(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # Windows would let a second listener share the port without a word


def same_owner(headers):
    from .neyvia_devices import same_owner as check
    return check(headers)

ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"}


def private_origin(value):
    parsed = urlsplit(str(value))
    if (parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".ts.net")
            or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment
            or parsed.port not in (None, 443, 8443)):
        raise ValueError("Use a private Tailscale HTTPS origin, without a path or credentials")
    return parsed.geturl().rstrip("/")


def tailnet_ip(value):
    address = ipaddress.ip_address(value)
    return address in ipaddress.ip_network("100.64.0.0/10") or address in ipaddress.ip_network("fd7a:115c:a1e0::/48")


class PinnedConnection(HTTPSConnection):
    def connect(self):
        addresses = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        if not addresses or not all(tailnet_ip(row[4][0]) for row in addresses):
            raise OSError("PC address is outside the private network")
        # Connect to exactly the checked address; TLS still verifies the DNS name.
        self.sock = socket.create_connection(addresses[0][4][:2], self.timeout)
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)


def connect(origin, timeout=8):
    parsed = urlsplit(private_origin(origin))
    return PinnedConnection(parsed.hostname, parsed.port or 443, timeout=timeout, context=ssl.create_default_context())


def release(connection):
    connection.close()
    if hasattr(connection, "finish"):
        connection.finish()


@dataclass(frozen=True)
class PC:
    id: str
    name: str
    origin: str
    node: str
    token: str = field(repr=False)


def load_config(path):
    path = Path(path)
    if os.name != "nt" and path.stat().st_mode & 0o077:
        raise ValueError("The phone entry configuration must be readable only by its owner (chmod 600)")
    value = json.loads(path.read_text(encoding="utf-8"))
    origin = private_origin(value["origin"])
    pcs = []
    for row in value.get("pcs", []):
        if row.get("directOnly") is True and not row.get("peerToken"):
            continue  # no proxy and no session for a direct, owner-opened link
        if not ID.fullmatch(str(row["id"])) or not row.get("node") or not row.get("peerToken"):
            raise ValueError("Each PC needs a stable id, Tailscale node id and existing network pairing token")
        if not isinstance(row["peerToken"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{10,128}\.[A-Za-z0-9_-]{20,256}", row["peerToken"]):
            raise ValueError("Invalid pairing credential")
        pcs.append(PC(row["id"], str(row["name"])[:100], private_origin(row["origin"]), str(row["node"]), row["peerToken"]))
    if not pcs or len(pcs) > 16 or len({pc.id for pc in pcs}) != len(pcs) or len({pc.origin for pc in pcs}) != len(pcs):
        raise ValueError("Configure one to sixteen distinct paired PCs")
    return origin, pcs


def save_private(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class Refused(Exception):
    """A PC answered, and the answer was no."""


def join_config(path, *, connector=connect, nodes=None):
    """Explicit operator setup only. Reuse same-owner join; never override a removal.

    This command is not run by the service or browser. Pending requests are
    journalled, so a rerun first reads what became of them. One that was refused,
    ran out or whose answer got lost is asked again; that PC decides anew.
    """
    path = Path(path)
    if os.name != "nt" and path.stat().st_mode & 0o077:
        raise ValueError("Keep the configuration private (chmod 600)")
    config = json.loads(path.read_text(encoding="utf-8"))
    origin = private_origin(config["origin"])
    owned = nodes if nodes is not None else owner_nodes()
    pcs = [pc for pc in config.get("pcs", []) if pc.get("directOnly") is not True]
    if not pcs or len(pcs) > 16:
        raise ValueError("Choose one to sixteen PCs")
    for pc in pcs:
        if not ID.fullmatch(str(pc["id"])) or owned.get(pc["node"]) != urlsplit(private_origin(pc["origin"])).hostname:
            raise ValueError("Every PC must belong to this same untagged Tailscale person")
    config.setdefault("id", "phone-entry-" + secrets.token_hex(12))
    save_private(path, config)

    def call(pc, route, body=None, authorization=None):
        connection = connector(pc["origin"], timeout=8)
        try:
            headers = {"Content-Type": "application/json"}
            if authorization: headers["Authorization"] = authorization
            connection.request("POST" if body is not None else "GET", "/api/peer/v1/" + route,
                               body=json.dumps(body).encode() if body is not None else None, headers=headers)
            response = connection.getresponse()
            raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError(f"{pc['name']} gave an answer that Neyvia does not understand. Is Neyvia up to date there? Then run this command again.")
            try:
                value = json.loads(raw)
            except ValueError:
                value = None
            if 400 <= response.status < 500:
                raise Refused(str(value.get("error") or "")[:300] if isinstance(value, dict) else "")
            if response.status != 200 or not isinstance(value, dict):
                raise ValueError(f"{pc['name']} did not answer properly. Check that Neyvia is running there, then run this command again.")
            return value
        except (OSError, HTTPException):
            raise ValueError(f"{pc['name']} did not answer. Check that it is on and that Neyvia and Tailscale run there, then run this command again.") from None
        finally:
            release(connection)

    def over(pc):
        """That PC will not answer this request with a pairing any more, so the next one is a new request."""
        pc.pop("pending", None)
        save_private(path, config)

    for pc in pcs:
        asked = False
        while not pc.get("peerToken"):
            pending = pc.get("pending")
            if not pending or not pending.get("request"):
                # Recorded before it is sent. When the answer got lost, a rerun sends the same proof under the same id: that PC
                # keeps only the newest request of one id, and one it had already approved is replaced.
                pending = pc["pending"] = pending or {"proof": secrets.token_hex(16) + "." + secrets.token_urlsafe(40)}
                save_private(path, config)
                asked, code = True, f"{secrets.randbelow(10000):04d}"
                try:
                    result = call(pc, "pair/request", {"fromId": config["id"], "fromName": "Neyvia phone entry", "fromUrl": origin, "role": "phone-entry",
                        "code": code, "token": pending["proof"], "join": True,
                        "share": {"folders": [], "inbox": "", "writeAnywhere": False}})
                except Refused as refused:
                    over(pc)
                    said = f' It says: "{refused}"' if str(refused) else ""
                    raise ValueError(f"{pc['name']} refused the pairing.{said} Once that is solved, run this command again.") from None
                pending.update(request=result["request"]["id"], code=code)
                save_private(path, config)
            try:
                result = call(pc, "pair/status?" + urlencode({"request": pending["request"]}), authorization="Neyvia-Pair " + pending["proof"])
            except Refused:
                result = {}  # that PC no longer knows the request
            if result.get("status") == "pending":
                raise ValueError(f"{pc['name']} is waiting for your answer. In Neyvia there, open Settings, Other PCs and phones. Choose Let them "
                                 f"reach it if it is offered, allow Neyvia phone entry if it shows the code {pending.get('code', '')}, "
                                 "then run this command again.")
            if result.get("status") == "approved" and result.get("network") and result.get("token"):
                pc["peerToken"] = result["token"]
            over(pc)  # a yes by hand counts as well: it ends the ban of a removed entry, and the next request joins
            if asked and not pc.get("peerToken"):
                raise ValueError(f"{pc['name']} did not let the phone entry in as one of your own devices. In Neyvia there, open Settings, "
                                 "Other PCs and phones, and choose Let them reach it if it is offered. Then run this command again.")
    load_config(path)


def owner_nodes():
    from .connected_device_inventory import _tailscale_executable, _tailscale_json
    executable = _tailscale_executable()
    status = _tailscale_json(executable, "status") if executable else {}
    me = status.get("Self") or {}
    if not me.get("UserID") or me.get("Tags") or status.get("BackendState") != "Running":
        return {}
    return {str(node.get("ID")): str(node.get("DNSName") or "").rstrip(".").lower()
            for node in (status.get("Peer") or {}).values()
            if node.get("UserID") == me["UserID"] and not node.get("Tags") and not node.get("Expired")}


class Entry:
    def __init__(self, origin, pcs, build, *, connector=connect, nodes=owner_nodes, owner=same_owner, direct=None, remember=None):
        self.origin, self.pcs, self.build = origin, {pc.id: pc for pc in pcs}, Path(build).resolve()
        self.connector, self.nodes, self.owner = connector, nodes, owner
        self.direct = direct
        self.lock, self.cached = threading.Lock(), {}
        self.check_locks = {pc.id: threading.Lock() for pc in pcs}
        # What each PC last said of the devices that were signed out there. Kept in a file too: a PC that is off must not
        # let a signed-out phone back in here after a restart of this entry.
        self.remember = Path(remember) if remember else None
        self.signed_out, self.asking = self._remembered(), {}
        if not (self.build / "index.html").is_file():
            raise ValueError("Build the Neyvia web app before starting its private entry")

    def _remembered(self):
        if not self.remember or not self.remember.exists():
            return {}
        try:
            value = json.loads(self.remember.read_text(encoding="utf-8"))
            return {pc: row for pc, row in value.items() if pc in self.pcs and signed_out_list(row)}
        except (OSError, ValueError, AttributeError):
            # Who was signed out can't be read: until each PC says it again, every device is asked for the password.
            return {pc: {"since": True, "trusted": [], "out": [], "unlinked": []} for pc in self.pcs}

    def _keep_signed_out(self, pc, value):
        if not signed_out_list(value):
            return  # an older Neyvia on that PC says nothing about it
        with self.lock:
            if self.signed_out.get(pc.id) == value:
                return
            self.signed_out[pc.id] = value
            if self.remember:  # one at a time: an earlier list must not replace a later one
                try:
                    save_private(self.remember, self.signed_out)
                except OSError:
                    pass  # it still counts for as long as this entry runs

    def was_signed_out(self, handler):
        """Whether the phone or PC that asks was signed out on one of the PCs. It then gets the page and that PC's password
        form, and nothing of the entry's own. The PCs are asked first. One that is off keeps the answer it gave last, and
        nobody waits for it: it is asked again meanwhile."""
        waiting = []
        for pc in self.pcs.values():
            with self.lock:
                known, running = self.cached.get(pc.id), self.asking.get(pc.id)
            if known and known[1] != "online" and time.monotonic() - known[0] < 30:
                continue
            if not running or not running.is_alive():
                running = threading.Thread(target=self.status, args=(pc,), daemon=True)
                with self.lock:
                    self.asking[pc.id] = running
                running.start()
            if not known or known[1] == "online":
                waiting.append(running)
        until = time.monotonic() + 4
        for thread in waiting:
            thread.join(max(0, until - time.monotonic()))
        from . import signed_out_devices as devices
        with self.lock:
            values = [value for value in self.signed_out.values() if devices.listed(value)]
        if not values:
            return False
        who = devices.device_at(handler)
        return any(devices.refuses(value, who) for value in values)

    def status(self, pc, fresh=False):
        # A burst of app requests should share one live authorization check.
        started = time.monotonic()
        with self.check_locks[pc.id]:
            with self.lock:
                cached = self.cached.get(pc.id)
                if cached and cached[0] >= started:
                    return cached[1]
            return self._check(pc, fresh, retry=True)

    def _check(self, pc, fresh, retry):
        with self.lock:
            cached = self.cached.get(pc.id)
            if not fresh and cached and time.monotonic() - cached[0] < (0.25 if cached[1] == "unreachable" else 2):
                return cached[1]
        state = "unreachable"
        connection = None
        interrupted = False
        retry_delay = 0
        try:
            if self.nodes().get(pc.node) != urlsplit(pc.origin).hostname:
                state = "not_allowed"
            else:
                # The PC can still be resolving its owner when the first
                # probe times out. The second probe shares that lookup.
                connection = self.connector(pc.origin, timeout=3 if retry else 12)
                connection.request("GET", "/api/peer/v1/network/check", headers={"Authorization": "Neyvia-Peer " + pc.token, "Accept": "application/json"})
                response = connection.getresponse()
                data = response.read(65537)
                payload = json.loads(data) if response.status == 200 and len(data) <= 65536 else {}
                if payload.get("neyvia") is True and payload.get("network") is True and payload.get("ok") is not False:
                    state = "online"
                    self._keep_signed_out(pc, payload.get("signedOut"))
                elif response.status in (401, 403):
                    state = "not_paired"
                elif response.status == 404:
                    state = "needs_update"
                elif response.status == 503 and retry:
                    # The paired PC could not resolve its Tailscale identity.
                    # Only retry this read-only check, never a proxied action.
                    interrupted = True
                    retry_delay = 1.05
        except (ssl.SSLCertVerificationError, ValueError):
            pass
        except (OSError, HTTPException):
            interrupted = True
        finally:
            if connection:
                release(connection)
        # Retry only a lost read-only network check. Never retry a refused
        # pairing, a certificate error, or a request from the browser.
        if retry and interrupted:
            if retry_delay:
                time.sleep(retry_delay)
            return self._check(pc, fresh=True, retry=False)
        with self.lock:
            self.cached[pc.id] = (time.monotonic(), state)
        return state

    def snapshot(self):
        with ThreadPoolExecutor(max_workers=min(8, len(self.pcs) + 1)) as pool:
            links = pool.submit(self.direct) if self.direct else None
            states = list(pool.map(self.status, self.pcs.values()))
        rows = [{"id": pc.id, "name": pc.name, "state": state} for pc, state in zip(self.pcs.values(), states)]
        if links:
            try:
                rows.extend(links.result())
            except OSError:
                pass
        return {"pcs": rows}


def signed_out_list(value):
    """Whether this is a PC's list of signed-out devices (signed_out_devices.shared_lists)."""
    return isinstance(value, dict) and all(isinstance(value.get(key), list) and all(isinstance(row, dict) for row in value[key])
                                           for key in ("out", "trusted", "unlinked"))


def cookie_prefix(pc):
    return "neyvia_pc_" + pc.id + "_"


def request_cookies(raw, pc):
    cookies = SimpleCookie()
    cookies.load(raw)
    prefix = cookie_prefix(pc)
    return "; ".join(f"{key[len(prefix):]}={item.coded_value}" for key, item in cookies.items() if key.startswith(prefix))


def response_cookie(raw, pc):
    cookies = SimpleCookie()
    cookies.load(raw)
    result = []
    for key, item in cookies.items():
        updated = SimpleCookie()
        updated[cookie_prefix(pc) + key] = item.value
        target = updated[cookie_prefix(pc) + key]
        for attr in ("expires", "max-age"):
            if item[attr]:
                target[attr] = item[attr]
        target.update({"path": "/", "secure": True, "httponly": True, "samesite": "Strict"})
        result.append(target.OutputString())
    return result


# What a browser sees when the device is not on the owner's Tailscale account. Same look as phone-entry-offline.html. It
# names no account: whoever reads it may not be the owner.
REFUSED_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#0c1612"><title>Neyvia</title>
<style>body{margin:0;background:#0c1612;color:#edf2ea;font:16px/1.5 system-ui;display:grid;min-height:100dvh;place-items:center}main{padding:28px;max-width:32em}h1{font-size:24px}p{color:#cbd7cd}button{font:inherit;min-height:44px;border:0;border-radius:10px;padding:10px 16px;background:#14231b;color:#edf2ea}</style>
<main><h1>This device cannot open Neyvia yet</h1><p>Neyvia opens only for the Tailscale account that is signed in on the computer running it. On this device, open the Tailscale app, sign in with that same account and turn it on.</p><p>Already signed in with it? The computer may still be starting. Wait a moment, then try again.</p><button onclick="location.reload()">Try again</button></main></html>
"""


# What the entry itself shows or does for the owner. A phone that was signed out on a PC gets none of it.
OWNERS_PAGES = {"/api/phone-entry/connections", "/api/phone-entry/work", "/api/phone-entry/companion", "/api/phone-entry/profiles",
                "/api/phone-entry/codex", "/connect/windows", "/connect/apple", "/connect/intel"}


def make_handler(entry):
    @lru_cache(maxsize=240)
    def asset(path, compressed):
        body = path.read_bytes()
        return gzip.compress(body, compresslevel=4, mtime=0) if compressed else body

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *args):
            pass  # No session-bearing query strings, bodies, or credentials in access logs.

        def reply(self, status, data, content_type="application/json", *, immutable=False, compressed=False):
            body = json.dumps(data).encode() if content_type == "application/json" else data
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if getattr(self,"work_cookie",None):
                self.send_header("Set-Cookie",self.work_cookie)
            self.send_header("Cache-Control", "private, max-age=31536000, immutable" if immutable else "no-store")
            if immutable:
                self.send_header("Vary", "Accept-Encoding")
            if compressed:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Referrer-Policy", "same-origin")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def private_transport(self):
            from .local_caller import OTHER, peer_account
            host = urlsplit(entry.origin).netloc
            # Another person's account on this computer can write Tailscale's headers itself.
            return (peer_account(self) != OTHER and ipaddress.ip_address(self.client_address[0]).is_loopback
                    and self.headers.get("Host", "").lower() == host.lower()
                    and self.headers.get("X-Forwarded-Proto", "").lower() == "https"
                    and not self.headers.get("Tailscale-Funnel-Request")
                    and (self.headers.get("Origin") in (None, entry.origin)))

        def signed_out(self):
            """Refused, with the way back in: the page where a PC's password form opens."""
            if self.command in ("GET", "HEAD") and "text/html" in self.headers.get("Accept", "") and not self.path.startswith("/api/"):
                self.send_response(302)
                self.send_header("Location", "/phone")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self.reply(403, {"error": "This device was signed out. Open your PC here and type its Neyvia password, then try again.",
                                    "code": "signed_out"})

        def handle_request(self):
            self.close_connection = True
            if hasattr(entry, "chat") and self.private_transport():
                if self.path.startswith("/chat/") or self.path in ("/chat", "/phone?nas=work&mode=web"):
                    return self.signed_out() if entry.owner(self.headers) and entry.was_signed_out(self) else entry.chat.serve(self)
            if self.private_transport() and self.path == "/requests" and hasattr(entry, "requests"):
                if entry.owner(self.headers) and entry.was_signed_out(self):
                    return self.signed_out()
                from .phone_entry_requests import serve
                return serve(self, entry)
            if not self.private_transport() or not entry.owner(self.headers):
                if (self.command in ("GET", "HEAD") and "text/html" in self.headers.get("Accept", "")
                        and not self.path.startswith("/api/")):
                    return self.reply(403, REFUSED_PAGE.encode(), "text/html; charset=utf-8")
                return self.reply(403, {"error": "Open Neyvia through your own private Tailscale account."})
            parsed = urlsplit(self.path)
            if parsed.scheme or parsed.netloc or not parsed.path.startswith("/") or self.path.startswith("//"):
                return self.reply(400, {"error": "Invalid route"})
            if parsed.path == "/" and self.command == "GET":
                self.send_response(302)
                self.send_header("Location", "/phone")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            if self.command in ("GET", "HEAD") and parsed.path == "/api/phone-entry/info":
                return self.reply(200, {"phoneEntry": entry.origin + "/phone", "version": 1})
            if self.command == "GET" and parsed.path == "/api/phone-entry/status":
                return self.reply(200, entry.snapshot())
            if parsed.path in OWNERS_PAGES and entry.was_signed_out(self):
                return self.signed_out()
            if self.command == "GET" and parsed.path == "/api/phone-entry/connections":
                inspect = getattr(entry, "connections", None)
                return self.reply(200, {"tools": inspect() if inspect else []})
            if self.command == "POST" and self.path == "/api/phone-entry/work" and hasattr(entry, "workspace"):
                return entry.workspace.serve(self)
            if self.command == "POST" and self.path == "/api/phone-entry/companion" and hasattr(entry, "workspace"):
                return entry.workspace.companions.serve(self)
            packages = {"/connect/windows":"Neyvia-Connect-Windows-x64.zip",
                        "/connect/apple":"Neyvia-Connect-Mac-arm64.zip",
                        "/connect/intel":"Neyvia-Connect-Mac-x64.zip"}
            if self.command in ("GET","HEAD") and self.path in packages:
                package = entry.build.parent / "packages" / packages[self.path]
                if not package.is_file():
                    return self.reply(404, {"error":"This build is unavailable."})
                self.send_response(200)
                self.send_header("Content-Type","application/zip")
                self.send_header("Content-Disposition",'attachment; filename="'+package.name+'"')
                self.send_header("Cache-Control","private, no-store")
                self.send_header("X-Content-Type-Options","nosniff")
                self.send_header("Content-Length",str(package.stat().st_size))
                self.end_headers()
                if self.command == "GET":
                    with package.open("rb") as stream:
                        for chunk in iter(lambda: stream.read(65536), b""):
                            self.wfile.write(chunk)
                return
            if self.command == "POST" and parsed.path == "/api/phone-entry/profiles" and hasattr(entry, "accounts"):
                if (self.headers.get("Origin") != entry.origin or self.headers.get("Sec-Fetch-Site") != "same-origin"
                        or self.headers.get("X-Neyvia-Profile") != "owner" or self.headers.get("X-Neyvia-Phone-PC")
                        or self.headers.get("Content-Type") != "application/json" or parsed.query
                        or self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1):
                    return self.reply(403, {"error": "Use Connections on your private NAS page."})
                try:
                    size = int(self.headers["Content-Length"])
                    if not 0 < size <= 100000:
                        raise ValueError()
                    request = json.loads(self.rfile.read(size))
                    if not isinstance(request, dict):
                        raise ValueError()
                    directory = request.get("action") in ("directory", "link", "unlink", "catalog", "share", "refresh", "open")
                    target = (entry.pcs.get(request.get("host")) if directory else
                              entry.pcs.get(request.get("pc")) if request.get("saveNote") is True else None)
                    client = None
                    if target:
                        from .phone_entry_pc import PCSession
                        client = PCSession(entry, target, self.headers.get("Cookie", ""))
                    if directory:
                        try:
                            return self.reply(200, entry.providers.handle(request, client))
                        except (OSError, ValueError, TypeError, KeyError, HTTPException, AttributeError):
                            return self.reply(409, {"error": "Check both PCs are online and signed in as their owners. Then refresh Connections."})
                    return self.reply(200, entry.accounts.handle(request, client))
                except (ValueError, TypeError, RecursionError):
                    return self.reply(400, {"error": "Check the selected PC and profile name."})
                except OSError:
                    return self.reply(503, {"error": "Could not verify the PC or save settings."})
            if self.command == "POST" and parsed.path == "/api/phone-entry/codex" and hasattr(entry, "codex"):
                action = self.headers.get("X-Neyvia-Account-Action")
                flow = self.headers.get("X-Neyvia-Account-Flow", "")
                if (self.headers.get("Origin") != entry.origin or self.headers.get("Sec-Fetch-Site") != "same-origin"
                        or self.headers.get("X-Neyvia-Phone-PC") or parsed.query or self.headers.get("Transfer-Encoding")
                        or self.headers.get("Content-Length", "0") != "0"
                        or action not in ("status", "start", "poll", "cancel", "logout")
                        or (flow and not re.fullmatch("[0-9a-f]{48}", flow))):
                    return self.reply(403, {"error": "Use Connections on the private NAS page."})
                return self.reply(200, entry.codex.request(action, flow))
            download = parsed.path == "/api/phone-entry/download" and self.command == "GET"
            if parsed.path.startswith("/api/phone-entry/") and not download:
                return self.reply(405, {"error": "This entry has no settings or pairing actions."})
            query = parse_qs(parsed.query)
            prefixed = re.match(r"^/pc/([a-zA-Z0-9_-]{1,64})(/.*)$", parsed.path)
            bindings = {value for value in (*self.headers.get_all("X-Neyvia-Phone-PC", []), *query.get("phonePC", []), prefixed[1] if prefixed else "") if value}
            if len(bindings) > 1:
                return self.reply(409, {"error": "This request names different PCs. No action was sent."})
            explicit = next(iter(bindings), "")
            if prefixed:
                parsed = parsed._replace(path=prefixed[2])
            referer = urlsplit(self.headers.get("Referer", ""))
            if not explicit and referer.scheme + "://" + referer.netloc == entry.origin:
                explicit = parse_qs(referer.query).get("phonePC", [""])[0]
            pc = entry.pcs.get(explicit)
            # The entry's own shell is independent of every PC and available when all are off.
            local = parsed.path in ("/", "/phone", "/manifest.webmanifest", "/service-worker.js", "/notification-worker.js", "/offline.html")
            if (self.command in ("GET","HEAD") and parsed.path == "/phone"
                    and parse_qs(parsed.query).get("nas") == ["work"]
                    and (entry.build / "workspace.html").is_file()):
                return self.static("/workspace.html")
            if self.command in ("GET", "HEAD") and (local or parsed.path.startswith(("/assets/", "/icons/", "/fonts/"))):
                return self.static(parsed.path)
            if not pc:
                return self.reply(409, {"error": "Choose a PC in Neyvia before continuing.", "code": "phone_pc_required"})
            # A write always carries its frame's immutable PC id, never a last-selected cookie.
            if self.command not in ("GET", "HEAD") and self.headers.get("X-Neyvia-Phone-PC") != pc.id:
                return self.reply(409, {"error": "This action was not sent. Reopen this PC and try again."})
            if entry.status(pc) != "online":
                return self.reply(503, {"error": "This PC cannot be reached or is no longer paired. No action was sent.", "code": "phone_pc_unreachable"})
            if download:
                from .phone_entry_download import send_file
                return send_file(self, entry, pc, query)
            if parsed.path == "/control" and self.command in ("GET", "HEAD"):
                return self.static("/phone")
            return self.proxy(pc, parsed)

        def static(self, route):
            if route == "/manifest.webmanifest":
                manifest = json.loads((entry.build / "manifest.webmanifest").read_text())
                manifest.update(id="/phone", start_url="/phone", scope="/", display="standalone", display_override=["standalone"])
                return self.reply(200, json.dumps(manifest).encode(), "application/manifest+json")
            if route == "/service-worker.js":
                return self.reply(200, (entry.build / "phone-entry-worker.js").read_bytes(), "application/javascript")
            if route == "/offline.html":
                return self.reply(200, (entry.build / "phone-entry-offline.html").read_bytes(), "text/html; charset=utf-8")
            path = entry.build / ("index.html" if route in ("/", "/phone") else route.lstrip("/"))
            if entry.build not in path.resolve().parents or not path.is_file():
                return self.reply(404, {"error": "Not found"})
            immutable = bool(re.fullmatch(r"/assets/[^/]+-[A-Za-z0-9_-]{8,}\.[a-z0-9]+", route))
            compressed = (immutable and path.suffix in {".js", ".css", ".svg"}
                          and "gzip" in [s.strip() for s in self.headers.get("Accept-Encoding", "").split(",")])
            body = asset(path, compressed) if immutable else path.read_bytes()
            return self.reply(200, body, mimetypes.guess_type(path)[0] or "application/octet-stream",
                              immutable=immutable, compressed=compressed)

        def proxy(self, pc, parsed):
            connection = None
            started = False
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size < 0 or size > 64 * 1024 * 1024 or self.headers.get("Transfer-Encoding") or self.headers.get("Upgrade"):
                    return self.reply(413, {"error": "This request cannot be forwarded."})
                headers = {key: value for key, value in self.headers.items()
                           if key.lower() not in HOP | {"host", "cookie", "origin", "referer", "x-neyvia-phone-pc",
                                                        "x-neyvia-entry", "x-neyvia-entry-phone"}
                           and not key.lower().startswith(("tailscale-", "x-forwarded-", "proxy-"))}
                headers["Host"] = urlsplit(pc.origin).netloc
                headers["Cookie"] = request_cookies(self.headers.get("Cookie", ""), pc)
                # The PC decides which phone may open it without the password, so it has to know which phone this is.
                from .neyvia_devices import serve_caller
                phone = serve_caller(self.client_address[0], self.headers)
                if phone:
                    headers.update({"X-Neyvia-Entry": pc.token, "X-Neyvia-Entry-Phone": phone})
                if self.headers.get("Origin"):
                    headers["Origin"] = pc.origin
                # No redirect or retry, even if the upstream consumes a write then disconnects.
                connection = entry.connector(pc.origin, timeout=45)
                query = parse_qs(parsed.query, keep_blank_values=True)
                query.pop("phonePC", None)
                route = urlunsplit(("", "", parsed.path, urlencode(query, doseq=True), ""))
                connection.putrequest(self.command, route, skip_host=True, skip_accept_encoding=True)
                for key, value in headers.items():
                    connection.putheader(key, value)
                connection.endheaders()
                remaining = size
                while remaining:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        raise OSError("Incomplete request")
                    connection.send(chunk)
                    remaining -= len(chunk)
                response = connection.getresponse()
                location = response.getheader("Location")
                target = urlsplit(location) if location else None
                if target and (target.scheme or target.netloc) and target.scheme + "://" + target.netloc != pc.origin:
                    return self.reply(502, {"error": "This page tried to leave the private PC connection. It was not opened."})
                self.send_response(response.status)
                started = True
                excluded = HOP | {"set-cookie", "location", "x-frame-options", "referrer-policy", "cache-control"}
                for key, value in response.getheaders():
                    if key.lower() not in excluded:
                        self.send_header(key, value)
                if location:
                    redirected = parse_qs(target.query, keep_blank_values=True)
                    redirected["phonePC"] = [pc.id]
                    self.send_header("Location", urlunsplit(("", "", target.path or "/", urlencode(redirected, doseq=True), target.fragment)))
                for raw in response.headers.get_all("Set-Cookie", []):
                    for cookie in response_cookie(raw, pc):
                        self.send_header("Set-Cookie", cookie)
                self.send_header("X-Frame-Options", "SAMEORIGIN")
                self.send_header("Referrer-Policy", "same-origin")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    while chunk := response.read1(65536):
                        self.wfile.write(chunk)
                        self.wfile.flush()
            except (OSError, ValueError, TimeoutError, HTTPException):
                if not started:
                    self.reply(503, {"error": "This PC stopped responding. Check the chat before trying the action again.", "code": "phone_pc_unreachable"})
            finally:
                if connection:
                    release(connection)

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = handle_request

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--build")
    parser.add_argument("--join", action="store_true", help="Explicitly pair the private entry with the configured same-owner PCs, then exit")
    parser.add_argument("--port", type=int, default=47883)
    args = parser.parse_args()
    args.config = Path(args.config).expanduser()  # not every Windows shell does it
    if not args.join and not args.build:
        parser.error("--build is required to serve the phone entry")
    try:
        if args.join:
            join_config(args.config)
            print("Private phone entry pairing is ready. No credentials were printed.")
            return
        origin, pcs = load_config(args.config)
        entry = Entry(origin, pcs, args.build, remember=args.config.with_name(args.config.name + ".signed-out"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        parser.exit(1, f"{args.config} is not valid JSON: {exc}\n")
    except ValueError as exc:
        parser.exit(1, str(exc) + "\n")
    except (KeyError, TypeError, AttributeError):
        parser.exit(1, f"{args.config} is incomplete. It needs origin and pcs, and each PC an id, name, origin and node, "
                       "as in docs/phone-entry-setup.md.\n")
    except OSError as exc:
        parser.exit(1, f"{exc.filename or args.config} could not be read or saved: {exc.strerror or exc}\n")
    except (RuntimeError, subprocess.TimeoutExpired):
        parser.exit(1, "Tailscale on this computer did not answer. Check that it is on and signed in, then run this command again.\n")
    server = OwnPort(("127.0.0.1", args.port), make_handler(entry))
    print("Private phone entry ready on loopback. Configure private Tailscale Serve separately.", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

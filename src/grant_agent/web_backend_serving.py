from __future__ import annotations

import base64
import gzip
import json
import hashlib
import hmac
import re
import secrets
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable

from .caller_paths import leaves_folder

# The interface's text files travel compressed when the browser can read that. Packed once per version of a file:
# {file: (changed, size, packed)}.
PACKED_KINDS = frozenset({".js", ".mjs", ".css", ".html", ".svg", ".json", ".webmanifest"})
PACK_FROM_BYTES = 1024
_packed: dict[str, tuple[int, int, bytes]] = {}


def packed(target: Path, body: bytes) -> bytes:
    stamp, known = target.stat().st_mtime_ns, _packed.get(str(target))
    if known is None or known[:2] != (stamp, len(body)):
        known = _packed[str(target)] = (stamp, len(body), gzip.compress(body, compresslevel=6))
    return known[2]


@dataclass(frozen=True)
class HttpServingDependencies:
    """Current facade policy and callbacks, supplied explicitly at each operation."""

    application_asset_content_types: dict[str, str]
    artifact_content_types: dict[str, str]
    desktop_shell_origins: frozenset[str]
    desktop_update_file: re.Pattern[str]
    product_name: str
    accepts_gzip: Callable[..., Any]
    apply_security_headers: Callable[..., Any]
    json_response: Callable[..., Any]
    send_cors_headers: Callable[..., Any]
    write_response_body: Callable[..., Any]
    desktop_updates_dir: Callable[..., Any]
    load_delivery_receipts: Callable[..., Any]
    parse_qs: Callable[..., Any]
    quote: Callable[..., Any]
    unquote: Callable[..., Any]
    urlparse: Callable[..., Any]


class HttpServingMixin:
    """Owns serving behavior; the backend supplies state and external callbacks."""

    def serve_file(self, handler: BaseHTTPRequestHandler) -> bool:
        deps = self._serving_dependencies()
        parsed = deps.urlparse(handler.path)
        query = deps.parse_qs(parsed.query)
        raw_path = deps.unquote(parsed.path.lstrip("/"))
        candidate_paths = [raw_path or "index.html"]
        if raw_path == "control" or raw_path.startswith("control/"):
            control_relative = raw_path.removeprefix("control/").strip("/")
            candidate_paths.append(control_relative or "index.html")
        # Judge the text before any look-up: this route needs no sign-in, and on Windows only asking whether
        # "\\server\share" exists already signs in to that server with the person's Windows account.
        if any(map(leaves_folder, candidate_paths)):
            deps.json_response(handler, 403, {"error": "Forbidden"})
            return True
        target = next(
            (
                self.static_root / candidate
                for candidate in candidate_paths
                if (self.static_root / candidate).exists()
            ),
            self.static_root / (candidate_paths[0] or "index.html"),
        )
        if target.is_dir():
            target = target / "index.html"
        if not target.exists():
            if raw_path.startswith("assets/"):
                deps.json_response(handler, 404, {"error": "Build asset not found. Reload to use the current build."})
                return True
            target = self.static_root / "index.html"
        try:
            target.resolve().relative_to(self.static_root)
        except ValueError:
            deps.json_response(handler, 403, {"error": "Forbidden"})
            return True
        if not target.exists():
            deps.json_response(handler, 404, {"error": "Build web/dist first or run Vite dev."})
            return True
        content_type = "text/html; charset=utf-8"
        if target.suffix in {".js", ".mjs"}:
            content_type = "text/javascript; charset=utf-8"
        elif target.suffix == ".css":
            content_type = "text/css; charset=utf-8"
        elif target.suffix == ".svg":
            content_type = "image/svg+xml"
        elif target.suffix == ".webmanifest":
            content_type = "application/manifest+json; charset=utf-8"
        elif target.suffix == ".json":
            content_type = "application/json; charset=utf-8"
        elif target.suffix == ".png":
            content_type = "image/png"
        elif target.suffix == ".woff2":
            content_type = "font/woff2"
        body = target.read_bytes()
        request_headers = getattr(handler, "headers", None)
        packs = target.suffix in PACKED_KINDS and len(body) >= PACK_FROM_BYTES
        sent = packed(target, body) if packs and request_headers is not None and deps.accepts_gzip(handler) else None
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        if sent is not None:
            handler.send_header("Content-Encoding", "gzip")
        if packs:
            handler.send_header("Vary", "Accept-Encoding")
        handler.send_header("Content-Length", str(len(body if sent is None else sent)))
        cache_control = "public, max-age=300"
        if target.name in {"index.html", "service-worker.js"} or target.suffix in {".html", ".js", ".mjs", ".css"}:
            cache_control = "no-store"
        if (
            target.parent == self.static_root / "assets"
            and re.search(r"-[A-Za-z0-9_-]{8,}\.(?:js|mjs|css|woff2|woff|ttf)$", target.name)
        ):
            # Vite changes this URL when its content or imported build changes.
            # Keep the entry HTML fresh while reusing identical bundles across routes.
            cache_control = "public, max-age=31536000, immutable"
        frame_options = "DENY"
        if target.name == "index.html":
            embedded_target = (query.get("embedded") or [""])[0]
            if embedded_target in {"browser-proof", "fluxio-browser"}:
                frame_options = "SAMEORIGIN"
        origin = str(request_headers.get("Origin") or "") if request_headers is not None else ""
        cors = origin in deps.desktop_shell_origins and target.name != "index.html"
        from .proofs_e_wz import check_static_response
        check_static_response(self.static_root, target, body, origin, cors, deps.desktop_shell_origins,
                              cache_control, frame_options, query)
        if cors:
            # Interface files (never the page itself) for the desktop app's loader.
            handler.send_header("Access-Control-Allow-Origin", origin)
            handler.send_header("Vary", "Origin")
        deps.apply_security_headers(handler, cache_control=cache_control, frame_options=frame_options)
        if target.name == "index.html":
            # The saved theme travels with the page, so a browser that never saw it still paints it first
            # (index.html reads this cookie before anything draws; it only has to outlive this load).
            from .neyvia_settings import saved_theme
            theme = saved_theme(self.root)
            if theme:
                handler.send_header("Set-Cookie", f"neyvia_theme={theme}; Path=/; Max-Age=120; SameSite=Lax")
        handler.end_headers()
        deps.write_response_body(handler, body if sent is None else sent)
        return True

    def serve_desktop_update(self, handler: BaseHTTPRequestHandler, name: str) -> None:
        """Signed desktop builds and their ``latest.json`` feed, public like any release download.

        The desktop updater verifies every file against the public key built into the app,
        so serving them without a sign-in cannot install anything that was not signed.
        """
        deps = self._serving_dependencies()
        folder = deps.desktop_updates_dir(self.root)
        if not deps.desktop_update_file.fullmatch(name or "") or not (folder / name).is_file():
            deps.json_response(handler, 404, {"error": "No such desktop update file."})
            return
        target = folder / name
        try:
            target.resolve().relative_to(folder.resolve())
        except ValueError:
            deps.json_response(handler, 403, {"error": "Forbidden"})
            return
        content_type = {".json": "application/json; charset=utf-8", ".sig": "text/plain; charset=utf-8"}.get(
            target.suffix, "application/octet-stream")
        body = target.read_bytes()
        from .proofs_e_wz import check_update_response
        check_update_response(folder, target, body, deps.desktop_update_file)
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        deps.apply_security_headers(handler, cache_control="no-store" if target.suffix == ".json" else "public, max-age=3600")
        handler.end_headers()
        deps.write_response_body(handler, body)

    def _resolve_active_application_asset(
        self,
        application_id: str,
        requested_path: str,
    ) -> tuple[Path, str]:
        deps = self._serving_dependencies()
        application_id = str(application_id or "").strip()
        source_item = None
        if getattr(self, "root", None):
            from .source_marketplace import SourceMarketplace
            from .compat import check
            source_item = SourceMarketplace(self.root)._load()["items"].get(application_id)
            if source_item and (source_item["kind"] != "app" or not source_item["enabled"] or
                                check(source_item.get("descriptor") or {})["status"] != "compatible"):
                raise RuntimeError("Application is not active.")
        # Source assets are verified individually against their installed hashes.
        # Rehashing the whole repository for each image/font/script stalled real apps.
        catalog = {"modules": []} if source_item else self.module_marketplace.installed_catalog()
        module = {**source_item, "runtime": {"entrypoint": source_item["entrypoint"]}} if source_item else next(
            (
                item
                for item in catalog.get("modules") or []
                if item.get("moduleId") == application_id
                and item.get("state") == "active"
            ),
            None,
        )
        if not isinstance(module, dict):
            raise RuntimeError("Application is not active.")
        runtime = module.get("runtime") if isinstance(module.get("runtime"), dict) else {}
        target_root = Path(str(module.get("targetPath") or "")).resolve()
        entrypoint = (target_root / str(runtime.get("entrypoint") or "")).resolve()
        try:
            entrypoint.relative_to(target_root)
        except ValueError as exc:
            raise RuntimeError("Application entry point escapes its verified package.") from exc
        if not entrypoint.is_file() or entrypoint.suffix.lower() not in {".html", ".htm"}:
            raise RuntimeError("Active application has no static HTML entry point.")

        asset_root = entrypoint.parent
        relative = deps.unquote(str(requested_path or "")).replace("\\", "/").lstrip("/")
        if not relative:
            candidate = entrypoint
        else:
            parts = Path(relative).parts
            if any(part in {"", ".", ".."} or part.startswith(".") for part in parts):
                raise RuntimeError("Application asset path is invalid.")
            candidate = (asset_root / Path(*parts)).resolve()
        try:
            candidate.relative_to(asset_root)
        except ValueError as exc:
            raise RuntimeError("Application asset escapes its verified package surface.") from exc
        content_type = deps.application_asset_content_types.get(candidate.suffix.lower())
        if (
            not content_type
            or not candidate.is_file()
            or candidate.is_symlink()
            or candidate.stat().st_size > 32 * 1024 * 1024
        ):
            raise RuntimeError("Application asset is unavailable or unsupported.")
        if source_item and hashlib.sha256(candidate.read_bytes()).hexdigest() != source_item["sourceHashes"].get(candidate.relative_to(target_root).as_posix()):
            raise RuntimeError("Application files changed. Update or reinstall it before opening.")
        return candidate, content_type

    def _preview_key(self, job_id: str, username: object, testing: bool = False) -> str:
        """The secret in an App Factory preview's own address: one for each account, and another for Neyvia's own test."""
        secret = str(self.admin_config.get("sessionSecret") or "") or self.__dict__.setdefault("_address_secret", secrets.token_urlsafe(48))
        words = json.dumps(["app-factory preview", job_id, str(username or "").strip().casefold(), testing])
        return base64.urlsafe_b64encode(hmac.new(secret.encode(), words.encode(), hashlib.sha256).digest())[:32].decode()

    def _preview_data(self, job_id: str, username: object, testing: bool = False, changes: list | None = None) -> dict:
        """What a preview keeps for one account, or changes to it. A test starts empty and never meets a person's data."""
        from .source_marketplace import SourceMarketplace
        whose = json.dumps(["app-factory preview", str(username or "").strip().casefold(), testing])
        return SourceMarketplace(self.root).app_data({"id": job_id}, whose, changes)

    def _apart_preview(self, job_id: str, asset_path: str) -> tuple[str, bool, str, str]:
        """(the account, whether it is a test, the key, its file) for a request to a preview's own address, `~<key>/<file>`.
        The key is empty for every other request."""
        asked, _, own_path = asset_path.partition("/")
        asked = self._serving_dependencies().unquote(asked).encode()
        for user in self.admin_users:
            for testing in (False, True):
                key = self._preview_key(job_id, user.get("username"), testing)
                if hmac.compare_digest(asked, ("~" + key).encode()):
                    return str(user.get("username") or ""), testing, key, own_path
        return "", False, "", ""

    def app_factory_test_address(self, job_id: str, username: str) -> str:
        """Where Neyvia's own browser tests a preview: apart like the person's, with data of its own that starts empty."""
        kept = self._preview_data(job_id, username, True)
        if kept:
            self._preview_data(job_id, username, True, [[name, None] for name in kept])
        return f"/api/app-factory/{job_id}/~{self._preview_key(job_id, username, True)}/"

    def _apart_policy(self, handler: BaseHTTPRequestHandler, own_address: str) -> tuple[str, str, str, str]:
        """(sandbox, sources, calls, who may frame it) for a page that runs apart from the owner's sign-in.

        Its page has an origin of its own: the browser asks before the page may read even its own files, and Safari takes
        'self' for nothing there, so the policy names the app's address too. It may call only that, and send a form only
        there: Safari adds the owner's sign-in to a form that such a page sends in a new window. Neyvia's own page and its
        desktop window may frame it, and no other site. A proxy in front may pass on another Host than the person's browser
        uses, so the public address set for this service counts too."""
        deps = self._serving_dependencies()
        hosts = {str(handler.headers.get(name) or "") for name in ("Host", "X-Forwarded-Host")}
        hosts.add(deps.urlparse(str(getattr(self, "public_url", "") or "")).netloc)
        origins = [f"{scheme}://{host}" for host in sorted(hosts) if re.fullmatch(r"[A-Za-z0-9.-]+(:\d+)?", host) for scheme in ("http", "https")]
        address = "".join(f" {origin}{own_address}" for origin in origins)
        return ("sandbox allow-scripts allow-forms allow-modals allow-popups allow-downloads; ", "'self'" + address,
                "connect-src" + (address or " 'none'") + "; form-action" + (address or " 'none'"),
                " ".join(["'self'", *origins, *sorted(deps.desktop_shell_origins)]))

    def _apart_application(self, application_id: str, asset_path: str) -> tuple[dict | None, str, str]:
        """(the app, an account's key, its file) when an installed app runs apart from the owner's sign-in. The key and the
        file are empty unless the request uses the app's own address, `~<key>/<file>`. (None, "", "") for every other app."""
        if not getattr(self, "root", None):
            return None, "", ""
        from .source_marketplace import SourceMarketplace, apart_key
        item = SourceMarketplace(self.root)._load()["items"].get(application_id)
        if not item or not item.get("apart"):
            return None, "", ""
        asked, _, own_path = asset_path.partition("/")
        asked = self._serving_dependencies().unquote(asked).encode()
        for user in self.admin_users:
            key = apart_key(item, user.get("username"))
            if hmac.compare_digest(asked, ("~" + key).encode()):
                return item, key, own_path
        return item, "", ""

    def save_application_data(self, handler: BaseHTTPRequestHandler) -> None:
        """POST /api/application/<id>/~<key>/__neyvia/storage, and the same under /api/app-factory/<job>/: what an app that
        runs apart keeps on this PC. Its address is the permission, because the page has no sign-in; it reaches that app's
        own texts and nothing else."""
        deps = self._serving_dependencies()
        _, _, kind, identity, asset_path = (deps.urlparse(handler.path).path.split("/", 4) + ["", ""])[:5]
        identity = deps.unquote(identity)
        if kind == "app-factory":
            username, testing, key, own_path = self._apart_preview(identity, asset_path)
            keeps = bool(key)
        else:
            item, key, own_path = self._apart_application(identity, asset_path)
            keeps = bool(key) and item["enabled"]
        status, answer = 404, {"ok": False, "error": "This app has no such address."}
        if keeps and own_path == "__neyvia/storage":
            from .source_marketplace import APP_DATA_LIMIT, SourceMarketplace
            try:
                length = int(handler.headers.get("Content-Length") or 0)
                if not 0 < length <= 6 * APP_DATA_LIMIT:
                    raise ValueError("The app sent nothing to keep, or too much.")
                changes = json.loads(handler.rfile.read(length))
                if kind == "app-factory":
                    self._preview_data(identity, username, testing, changes)
                else:
                    SourceMarketplace(self.root).app_data(item, key, changes)
                status, answer = 200, {"ok": True}
            except ValueError as exc:
                status, answer = 400, {"ok": False, "error": str(exc)}
        body = json.dumps(answer).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Access-Control-Allow-Origin", "*")
        deps.apply_security_headers(handler)
        handler.end_headers()
        deps.write_response_body(handler, body)

    def serve_application(self, handler: BaseHTTPRequestHandler) -> bool:
        deps = self._serving_dependencies()
        parsed = deps.urlparse(handler.path)
        prefix = "/api/application/"
        remainder = parsed.path[len(prefix) :] if parsed.path.startswith(prefix) else ""
        application_id, separator, asset_path = remainder.partition("/")
        apart, key, own_path = self._apart_application(deps.unquote(application_id), asset_path)
        if key:
            asset_path = own_path
        elif not self.is_authenticated(handler):
            deps.json_response(
                handler,
                401,
                {
                    "ok": False,
                    "error": f"{deps.product_name} login is required.",
                    "loginRequired": True,
                },
            )
            return True
        if not application_id:
            deps.json_response(handler, 404, {"ok": False, "error": "Application id is required."})
            return True
        if apart and not key:
            # A signed-in person opened it: go to the app's own address, where its files need no sign-in and it gets none.
            from .source_marketplace import apart_key
            key = apart_key(apart, (self.authenticated_session(handler) or {}).get("username"))
            asset_path = re.sub(r"^~[\w-]{32}(/|$)", "", asset_path)  # an address from before the app was added again
            handler.send_response(302)
            handler.send_header("Location", f"{prefix}{application_id}/~{key}/{asset_path}" + ("?" + parsed.query if parsed.query else ""))
            handler.send_header("Content-Length", "0")
            deps.apply_security_headers(handler, cache_control="private, no-store", frame_options="SAMEORIGIN")
            handler.end_headers()
            return True
        if asset_path == "__neyvia_device__.js":
            from .source_marketplace import SourceMarketplace
            from .marketplace_host_adapters import SCROLL_DEVICE
            item = SourceMarketplace(self.root)._load()["items"].get(deps.unquote(application_id))
            if not item or item.get("hostAdapter") != "scroll-study-device" or SourceMarketplace(self.root)._project(item)["state"] != "active":
                deps.json_response(handler, 404, {"ok": False, "error": "Application adapter is not active."})
                return True
            handler.send_response(200)
            handler.send_header("Content-Type", "text/javascript; charset=utf-8")
            handler.send_header("Content-Length", str(len(SCROLL_DEVICE)))
            deps.apply_security_headers(handler, cache_control="private, no-store")
            handler.end_headers()
            deps.write_response_body(handler, SCROLL_DEVICE)
            return True
        try:
            target, content_type = self._resolve_active_application_asset(
                deps.unquote(application_id),
                asset_path if separator else "",
            )
        except RuntimeError as exc:
            deps.json_response(handler, 404, {"ok": False, "error": str(exc)})
            return True
        try:
            body = target.read_bytes()
        except OSError:
            deps.json_response(handler, 409, {"ok": False, "error": "Application changed while opening. Open it again."})
            return True
        item = None
        if getattr(self, "root", None):
            from .source_marketplace import SourceMarketplace
            source_store = SourceMarketplace(self.root)
            item = source_store._load()["items"].get(deps.unquote(application_id))
            if not item and target.is_relative_to(source_store.store / "items"):
                deps.json_response(handler, 409, {"ok": False, "error": "Application was removed while opening."})
                return True
            try:
                relative = target.relative_to(Path(item["targetPath"])).as_posix() if item else ""
            except ValueError:
                relative = ""
            if item and (not item["enabled"] or hashlib.sha256(body).hexdigest() != item["sourceHashes"].get(relative)):
                deps.json_response(handler, 409, {"ok": False, "error": "Application changed while opening. Open it again."})
                return True
        if item and target.suffix.lower() in {".html", ".htm"}:
            from .marketplace_host_adapters import adapt_html, keep_data
            try:
                body = adapt_html(deps.unquote(application_id), item, body)
                if apart:
                    body = keep_data(f"{prefix}{application_id}/~{key}/__neyvia/storage", source_store.app_data(item, key), body)
            except ValueError as exc:
                deps.json_response(handler, 409, {"ok": False, "error": str(exc)})
                return True
        if item and item.get("hostAdapter") == "scroll-study-device" and relative == "www/app.js":
            from .marketplace_host_adapters import adapt_script
            try:
                body = adapt_script(item, body)
            except ValueError as exc:
                deps.json_response(handler, 409, {"ok": False, "error": str(exc)})
                return True
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("X-Neyvia-Application-Id", deps.unquote(application_id))
        if item:
            handler.send_header("X-Neyvia-Application-Version", item["version"])
        deps.apply_security_headers(
            handler,
            cache_control="private, no-store" if item else "private, max-age=60",
            frame_options="" if apart else "SAMEORIGIN",
        )
        sandbox, own, calls, framed_by = "", "'self'", "connect-src 'self'", "'self'"
        if apart:
            handler.send_header("Access-Control-Allow-Origin", "*")
            sandbox, own, calls, framed_by = self._apart_policy(handler, f"{prefix}{application_id}/~{key}/")
        handler.send_header(
            "Content-Security-Policy",
            f"{sandbox}default-src {own} data: blob:; "
            f"img-src {own} data: blob:; "
            f"style-src {own} 'unsafe-inline'; "
            f"script-src {own} 'unsafe-inline'; "
            f"{calls}; frame-ancestors {framed_by}",
        )
        handler.end_headers()
        deps.write_response_body(handler, body)
        return True

    def _preview_asset(self, job_id: str, asset_path: str, *, person: bool = False) -> tuple[Path, str, dict]:
        """(the file, its type, the job) from the workspace that has this job; RuntimeError says why not. ``person``: the
        owner looks at it in their own window, so it may lie in any folder they opened or made it in (app_places.py)."""
        from .app_factory import AppFactory
        error, trouble = RuntimeError("App Factory preview job was not found in an allowed workspace."), None
        roots = dict.fromkeys(Path(value).resolve() for value in (self.root, *self._workspace_roots()))
        if person:
            from .app_places import AppPlaces
            try:
                roots = [AppPlaces(self).factory(job_id, self.root, person=True).root]
            except RuntimeError as exc:
                trouble = exc
        for root in roots:
            factory = AppFactory(root)
            try:
                target, content_type = factory.resolve_preview_asset(job_id, asset_path)
                return target, content_type, factory.get_job(job_id)
            except RuntimeError as exc:
                error = exc
        raise trouble or error

    def _owner_looks(self, handler: BaseHTTPRequestHandler, username: object) -> bool:
        from .neyvia_browser import from_person
        return str(username or "").casefold() == self.username.casefold() and from_person(handler)

    def serve_app_address(self, handler: BaseHTTPRequestHandler) -> None:
        """GET /api/app-address?application=<id> or ?job=<App Factory job>: the address the signed-in interface puts in the
        frame that shows this app. It names no host. In the desktop window, which is another site than this service and so
        never sends it a sign-in, that can only be an app that runs apart.

        ?page=<address>: the same for one page or file of Neyvia's own that a frame, picture, sound, video or link shows
        (page_tickets.PAGES); &tab=1 for a link or download. Only the desktop window needs, and gets, a ticket in it."""
        deps = self._serving_dependencies()
        session = self.authenticated_session(handler)
        if not session:
            deps.json_response(handler, 401, {"ok": False, "error": f"{deps.product_name} login is required.", "loginRequired": True})
            return
        query = deps.parse_qs(deps.urlparse(handler.path).query)
        application_id, job_id = ((query.get(name) or [""])[0].strip() for name in ("application", "job"))
        window = str(handler.headers.get("Origin") or "").strip() in deps.desktop_shell_origins
        username = session.get("username")
        page = (query.get("page") or [""])[0]
        if page:
            from . import page_tickets
            from .neyvia_browser import from_person
            from .web_backend_http import OWNER_ONLY, is_owner
            if not is_owner(self, handler) or not from_person(handler):
                deps.json_response(handler, 403, {"ok": False, "code": "owner_required", "error": OWNER_ONLY})
            elif application_id or job_id or not page_tickets.one_page(page):
                deps.json_response(handler, 400, {"ok": False, "error": "Name one page or file that Neyvia shows by its address."})
            elif not window:
                deps.json_response(handler, 200, {"ok": True, "data": {"path": page, "access": "session"}})
            else:
                path = page_tickets.give(self.root, handler, page, self._presented_session_token(handler),
                                         own_tab=(query.get("tab") or [""])[0] == "1")
                deps.json_response(handler, 200, {"ok": True, "data": {"path": path, "access": "ticket", "expiresIn": page_tickets.SECONDS}})
            return
        if bool(application_id) == bool(job_id):
            deps.json_response(handler, 400, {"ok": False, "error": "Name one app: application=<id> or job=<App Factory job>."})
            return
        try:
            if job_id:
                self._preview_asset(job_id, "", person=self._owner_looks(handler, username))
                # A browser goes through Neyvia's own page first: it may still hold data from before previews ran apart.
                path, access = f"/api/app-factory/{job_id}/", "apart"
                if window:
                    path += f"~{self._preview_key(job_id, username)}/"
            else:
                self._resolve_active_application_asset(application_id, "")
                from .source_marketplace import SourceMarketplace, _asks, apart_key
                item = SourceMarketplace(self.root)._load()["items"].get(application_id) or {}
                path, access = f"/api/application/{deps.quote(application_id, safe='')}/", "apart" if item.get("apart") else "everything"
                if item.get("apart"):
                    path += f"~{apart_key(item, username)}/"
                elif window:
                    name = item.get("name") or application_id
                    again = item and not _asks(item) and not item.get("hostAdapter")
                    deps.json_response(handler, 409, {"ok": False, "code": "opens_in_browser", "error": (
                        f"{name} was added before Neyvia could show apps in this window. Remove it and add it again to open it here; "
                        "it then starts without what it saved so far. Or open Neyvia in your browser and start it there." if again else
                        f"{name} works with your Neyvia sign-in, which this window gives to no app. Open Neyvia in your browser and start it there.")})
                    return
        except RuntimeError as exc:
            deps.json_response(handler, 404, {"ok": False, "error": str(exc)})
            return
        deps.json_response(handler, 200, {"ok": True, "data": {"path": path, "access": access}})

    def serve_app_factory(self, handler: BaseHTTPRequestHandler) -> bool:
        """An App Factory preview. The app runs apart, at its own address `~<key>/`, as an installed app does: its code was
        written by a model and must not have the owner's sign-in. Signed in, `/api/app-factory/<job>/` leads there."""
        deps = self._serving_dependencies()
        parsed = deps.urlparse(handler.path)
        prefix = "/api/app-factory/"
        remainder = parsed.path[len(prefix) :] if parsed.path.startswith(prefix) else ""
        job_id, _, asset_path = remainder.partition("/")
        job_id = deps.unquote(job_id).strip()  # it goes into headers, where a line end would cut off the ones that follow
        username, testing, key, own_path = self._apart_preview(job_id, asset_path)
        if key:
            asset_path = own_path
        elif not self.is_authenticated(handler):
            deps.json_response(
                handler,
                401,
                {
                    "ok": False,
                    "error": f"{deps.product_name} login is required.",
                    "loginRequired": True,
                },
            )
            return True
        else:
            username = str((self.authenticated_session(handler) or {}).get("username") or "")
            asset_path = re.sub(r"^~[\w-]{32}(/|$)", "", asset_path)  # an address that no longer holds
        if not job_id:
            deps.json_response(
                handler,
                404,
                {"ok": False, "error": "App Factory job id is required."},
            )
            return True
        try:
            # The key was given to someone who was signed in; without one, the request itself has to be the owner's window.
            person = str(username).casefold() == self.username.casefold() if key else self._owner_looks(handler, username)
            target, content_type, job = self._preview_asset(job_id, deps.unquote(asset_path), person=person)
            body = target.read_bytes()
        except (RuntimeError, OSError) as exc:
            deps.json_response(handler, 404, {"ok": False, "error": str(exc) if isinstance(exc, RuntimeError) else "The app changed while opening. Open it again."})
            return True
        from .marketplace_host_adapters import bring_over_page, data_script, with_script
        own_address = f"{prefix}{job_id}/~{key or self._preview_key(job_id, username)}/"
        page = content_type.startswith("text/html")
        script = b""
        if key:
            sandbox, own, calls, framed_by = self._apart_policy(handler, own_address)
            if page:
                script = data_script(own_address + "__neyvia/storage", self._preview_data(job_id, username, testing))
                body = with_script(script, body)
        elif page:
            spec = job.get("spec") or {}
            body, script = bring_over_page(own_address + asset_path, own_address + "__neyvia/storage", self._preview_data(job_id, username),
                                           str(spec.get("appId") or ""), f"{job_id}.{hashlib.sha256(username.casefold().encode()).hexdigest()[:12]}",
                                           "neyvia:capability-run-bundle:v2" if spec.get("template") == "capability" else "")
        else:
            handler.send_response(302)
            handler.send_header("Location", own_address + asset_path + ("?" + parsed.query if parsed.query else ""))
            handler.send_header("Content-Length", "0")
            deps.apply_security_headers(handler, cache_control="private, no-store", frame_options="SAMEORIGIN")
            handler.end_headers()
            return True
        runs = " 'sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode() + "'" if script else ""
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("X-Neyvia-App-Factory-Job", job_id)
        deps.apply_security_headers(
            handler,
            cache_control="private, no-store",
            frame_options="" if key else "SAMEORIGIN",
        )
        if key:
            handler.send_header("Access-Control-Allow-Origin", "*")
            policy = (f"{sandbox}default-src {own} data: blob:; "
                      f"img-src {own} data: blob:; "
                      f"style-src {own}; "
                      f"script-src {own}{runs}; "
                      f"{calls}; frame-ancestors {framed_by}")
        else:
            policy = (f"default-src 'none'; style-src 'unsafe-inline'; script-src{runs}; connect-src 'self'; frame-src 'self'; "
                      "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
        handler.send_header("Content-Security-Policy", policy)
        handler.end_headers()
        deps.write_response_body(handler, body)
        return True

    def serve_project_files(self, handler: BaseHTTPRequestHandler) -> bool:
        """Read the PC's registered project without relaying file bytes through chat."""
        deps = self._serving_dependencies()
        session = self.authenticated_session(handler)
        if not session:
            deps.json_response(handler, 401, {"ok": False, "loginRequired": True, "error": "Sign in to view and download project files."})
            return True
        if str(session.get("username") or "").casefold() != self.username.casefold():
            deps.json_response(handler, 403, {"ok": False, "error": "The PC owner's account is required for project files."})
            return True
        # Downloads are same-origin authenticated reads. Do not reflect arbitrary
        # cross-origin credentials onto file content.
        origin = str(handler.headers.get("Origin") or "").strip()
        if origin and deps.urlparse(origin).netloc.casefold() != str(handler.headers.get("Host") or "").casefold():
            deps.json_response(handler, 403, {"ok": False, "error": "Open project files from this Neyvia controller."})
            return True

        from .project_files import (
            ProjectFilesError,
            create_project_archive,
            list_project_entries,
            open_project_download,
            preview_project_file,
        )

        parsed = deps.urlparse(handler.path)
        query = deps.parse_qs(parsed.query)
        workspace_id = (query.get("workspaceId") or [""])[0]
        relative_path = (query.get("path") or [""])[0]
        download = None
        archive = None
        stream = None
        headers_sent = False
        try:
            if parsed.path == "/api/project-files":
                result = list_project_entries(self.root, workspace_id, relative_path, offset=int((query.get("offset") or ["0"])[0]))
                deps.json_response(handler, 200, {"ok": True, "data": result})
                return True
            if parsed.path == "/api/project-files/preview":
                result = preview_project_file(self.root, workspace_id, relative_path)
                deps.json_response(handler, 200, {"ok": True, "data": result})
                return True
            if parsed.path == "/api/project-files/download":
                download = open_project_download(self.root, workspace_id, relative_path)
                stream, filename, size = download.file, download.filename, download.size
                content_type = "application/octet-stream"
            elif parsed.path == "/api/project-files/archive":
                archive = create_project_archive(self.root, workspace_id, relative_path)
                stream, filename, size = archive.path.open("rb"), archive.filename, archive.size
                content_type = "application/zip"
            else:
                deps.json_response(handler, 404, {"ok": False, "error": "Unknown project files route."})
                return True
            ascii_name = re.sub(r"[^A-Za-z0-9._ -]", "_", filename).strip() or "download"
            handler.send_response(200)
            handler.send_header("Content-Type", content_type)
            handler.send_header("Content-Length", str(size))
            handler.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{deps.quote(filename, safe='')}")
            deps.apply_security_headers(handler)
            handler.end_headers()
            headers_sent = True
            remaining = size
            while remaining:
                chunk = stream.read(min(1024 * 1024, remaining))
                if not chunk:
                    # A short response is a failed download, never a successful
                    # partial export. The browser enforces Content-Length.
                    handler.close_connection = True
                    break
                handler.wfile.write(chunk)
                remaining -= len(chunk)
            handler.wfile.flush()
        except ProjectFilesError as exc:
            if not headers_sent:
                deps.json_response(handler, getattr(exc, "status_code", 400), {"ok": False, "error": str(exc)})
        except ValueError:
            if not headers_sent:
                deps.json_response(handler, 400, {"ok": False, "error": "Invalid project files request."})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            handler.close_connection = True
        except OSError:
            if not headers_sent:
                deps.json_response(handler, 409, {"ok": False, "error": "The project changed or a file could not be read. Refresh and try again."})
        finally:
            if stream is not None:
                stream.close()
            if download is not None:
                download.close()
            if archive is not None:
                archive.cleanup()
        return True

    def serve_artifact(self, handler: BaseHTTPRequestHandler) -> bool:
        # Artifacts can contain sensitive build output; same-origin iframes
        # still send the session cookie, so the in-app preview keeps working.
        deps = self._serving_dependencies()
        if not self.is_authenticated(handler):
            deps.json_response(
                handler,
                401,
                {
                    "ok": False,
                    "error": f"{deps.product_name} login is required.",
                    "loginRequired": True,
                },
            )
            return True
        parsed = deps.urlparse(handler.path)
        query = deps.parse_qs(parsed.query)
        raw_id = (query.get("id") or [""])[0]
        raw_path = (query.get("path") or [""])[0]
        try:
            target = self._resolve_artifact_id(raw_id) if raw_id else self._resolve_artifact_path(raw_path)
        except RuntimeError as exc:
            deps.json_response(handler, 404, {"ok": False, "error": str(exc)})
            return True
        content_type = deps.artifact_content_types.get(target.suffix.lower())
        if not content_type:
            deps.json_response(handler, 415, {"ok": False, "error": "Unsupported artifact type"})
            return True
        from .proofs_e_wz import check_artifact_access
        check_artifact_access(self, handler)
        body = target.read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("X-Syntelos-Artifact-Id", self._artifact_id(target))
        if target.suffix.lower() == ".html":
            # Agent-authored HTML has an opaque origin even when opened in a
            # separate tab. Interactive inline scripts remain available, but
            # the artifact cannot call authenticated application APIs.
            handler.send_header(
                "Content-Security-Policy",
                "sandbox allow-scripts; default-src 'none'; "
                "script-src 'unsafe-inline' blob:; style-src 'unsafe-inline'; "
                "img-src data: blob: https:; font-src data: https:; "
                "connect-src 'none'; form-action 'none'; base-uri 'none'; "
                "frame-src 'none'",
            )
        elif target.suffix.lower() != ".pdf":
            # An SVG opened as a page runs its scripts too, and no other type needs any. A picture shown in the
            # interface is not affected. A PDF has no scripts here, and browsers refuse to show one in a sandbox.
            handler.send_header("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'")
        # SAMEORIGIN so the in-app Preview window can iframe the artifact.
        deps.apply_security_headers(
            handler, cache_control="private, max-age=60", frame_options="SAMEORIGIN"
        )
        deps.send_cors_headers(handler)
        handler.end_headers()
        deps.write_response_body(handler, body)
        return True

    def serve_delivery_receipts(self, handler: BaseHTTPRequestHandler) -> bool:
        deps = self._serving_dependencies()
        parsed = deps.urlparse(handler.path)
        if not self.is_authenticated(handler):
            deps.json_response(
                handler,
                401,
                {
                    "ok": False,
                    "error": f"{deps.product_name} login is required.",
                    "loginRequired": True,
                },
            )
            return True
        from .web_backend_http import OWNER_ONLY, is_owner
        if not is_owner(self, handler):  # titles and messages of every chat, also those kept from this account
            deps.json_response(handler, 403, {"ok": False, "code": "owner_required", "error": OWNER_ONLY})
            return True
        query = deps.parse_qs(parsed.query)
        try:
            limit = int((query.get("limit") or ["50"])[0])
        except (TypeError, ValueError):
            limit = 50
        receipts = [asdict(item) for item in deps.load_delivery_receipts(self.root, limit=max(1, min(limit, 200)))]
        deps.json_response(handler, 200, {"ok": True, "data": {"receipts": receipts}})
        return True

    def serve_semantic_inspection(self, handler: BaseHTTPRequestHandler) -> bool:
        """Read-only, bounded semantic projection for an authenticated operator."""
        deps = self._serving_dependencies()
        if not self.is_authenticated(handler):
            deps.json_response(handler, 401, {"ok": False, "error": f"{deps.product_name} login is required.", "loginRequired": True})
            return True
        from .web_backend_http import OWNER_ONLY, is_owner
        if not is_owner(self, handler):  # reads any chat by its id, also those kept from this account
            deps.json_response(handler, 403, {"ok": False, "code": "owner_required", "error": OWNER_ONLY})
            return True
        query = deps.parse_qs(deps.urlparse(handler.path).query)
        identity = str((query.get("conversationId") or query.get("sessionId") or [""])[0]).strip()
        if not identity:
            deps.json_response(handler, 400, {"ok": False, "error": "conversationId or sessionId is required."})
            return True
        try:
            limit = max(1, min(int((query.get("limit") or ["50"])[0]), 100))
        except (TypeError, ValueError):
            limit = 50
        store = self.neyvia_mcp.conversations
        try:
            conversation = store.get_conversation(identity, include_turns=False)
        except KeyError:
            deps.json_response(handler, 404, {"ok": False, "error": "Conversation/session was not found."})
            return True
        projection = conversation.get("semantic") if isinstance(conversation.get("semantic"), dict) else {}

        def safe(value: Any, key: str = "") -> Any:
            lowered = key.casefold()
            if any(term in lowered for term in ("password", "secret", "token", "credential", "authorization", "rawbody")):
                return "[redacted]"
            if isinstance(value, dict):
                return {str(k): safe(v, str(k)) for k, v in value.items() if str(k).casefold() not in {"raw", "body", "contentbody"}}
            if isinstance(value, list):
                return [safe(item, key) for item in value[:limit]]
            if isinstance(value, str):
                text = re.sub(r"(?i)(bearer\s+|api[_-]?key\s+)[^\s,;]+", r"\1[redacted]", value)
                return text[:400]
            return value

        objects = list(projection.get("objects") or [])[:limit]
        mission = safe(projection.get("mission"))
        event_rows: list[dict[str, Any]] = []
        from .neyvia_conversations import _decode
        try:
            with store._connection() as connection:
                rows = connection.execute("SELECT event_id, kind, payload_json, meaningful, created_at FROM conversation_events WHERE conversation_id = ? ORDER BY event_id DESC LIMIT ?", (identity, limit)).fetchall()
                for row in rows:
                    event_rows.append({"eventId": row["event_id"], "kind": row["kind"], "payload": safe(_decode(row["payload_json"], {})), "meaningful": bool(row["meaningful"]), "createdAt": row["created_at"]})
        except Exception:
            event_rows = []
        buckets = {"operations": [], "recovery": [], "proof": [], "memory": [], "application": []}
        for event in event_rows:
            kind = str(event.get("kind") or "").casefold()
            for bucket in buckets:
                if bucket in kind or (bucket == "operations" and "action" in kind):
                    buckets[bucket].append(event)
        data = {"schema": "neyvia.semantic-inspection.v1", "identity": {"conversationId": identity, "workspaceId": conversation.get("workspaceId"), "kind": conversation.get("kind")}, "mission": mission, "workspace": {"objects": [safe(item) for item in objects], "objectCount": len(objects), "truncated": len(projection.get("objects") or []) > len(objects)}, "summaries": buckets}
        try:
            scoped = self.semantic_snapshot({"conversationId": identity, "limit": limit})
            for key in ("operations", "recoveries", "proofs", "memory", "application"):
                data[key] = scoped.get(key)
        except Exception:
            data["operations"], data["recoveries"], data["proofs"] = [], [], []
        deps.json_response(handler, 200, {"ok": True, "data": data})
        return True

    def semantic_snapshot(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Command-dispatch equivalent of semantic inspection for the desktop UI."""
        request = payload if isinstance(payload, dict) else {}
        identity = str(request.get("conversationId") or request.get("sessionId") or "").strip()
        if not identity:
            raise ValueError("conversationId or sessionId is required")
        limit = max(1, min(int(request.get("limit") or 50), 100))
        conversation = self.neyvia_mcp.conversations.get_conversation(identity, include_turns=False)
        semantic = conversation.get("semantic") if isinstance(conversation.get("semantic"), dict) else {}
        mission = semantic.get("mission")
        objects = list(semantic.get("objects") or [])[:limit]
        # These stores are independently durable; scope them to the selected
        # identity so an operator never receives another mission's records.
        from .verified_operations import VerifiedOperationStore
        from .recovery_objects import RecoveryObjectStore
        from .proof_capsules import ProofCapsuleStore
        from .working_memory import WorkingMemoryStore
        operations = VerifiedOperationStore(self.root, identity).list(limit=limit).get("operations", [])
        recoveries = RecoveryObjectStore(self.root, identity).list(limit=limit)
        proof_store = ProofCapsuleStore(self.root, identity)
        proofs = []
        for path in sorted(proof_store.base.glob("*.json"))[:limit]:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                proofs.append({key: raw.get(key) for key in ("capsuleId", "status", "claim", "createdAt", "updatedAt", "contentHash")})
            except (OSError, ValueError, TypeError):
                continue
        memory = WorkingMemoryStore(self.root, identity).snapshot()
        from .adaptive_work import AdaptiveWorkStore
        adaptive_work = AdaptiveWorkStore(self.root, identity).packet(token_budget=1800)
        memory["adaptiveWork"] = adaptive_work
        memory_summary = {"memoryId": memory.get("memoryId"), "revision": memory.get("revision"), "updatedAt": memory.get("updatedAt"), "counts": {key: len(memory.get(key) or []) for key in ("decisions", "observations", "evidence", "hypotheses", "failures")}, "integritySha256": memory.get("integritySha256")}
        return {"schema": "neyvia.semantic-inspection.v1", "conversationId": identity, "mission": mission, "objects": [{"id": item.get("objectId"), "kind": item.get("objectType"), "status": (item.get("content") or {}).get("state") or "recorded", "summary": ((item.get("content") or {}).get("statement") or "Semantic workspace object")[:280], "updatedAt": item.get("createdAt"), "detail": {key: item.get(key) for key in ("objectId", "objectType", "objectHash", "provenance", "createdAt")}} for item in objects], "operations": operations, "recoveries": recoveries, "proofs": proofs, "memory": memory_summary, "adaptiveWork": adaptive_work, "application": {"status": "unavailable", "reason": "No application instance is attached to this conversation."}, "limitations": ["Read-only projection; proof claims remain unverified until a referenced receipt or artifact is checked.", "Records are bounded to the selected conversation/session."]}

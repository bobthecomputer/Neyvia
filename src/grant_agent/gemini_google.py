"""Sign in with Google for Gemini.

Two official doors into the same provider, shown on one Connections card (key-gemini):

* **Sign in with Google**: OAuth 2.0 for installed apps (Google's Gemini API OAuth guide): Paul's own *Desktop app*
  OAuth client from his Google Cloud project, the consent page in his own browser, the code caught on a one-time
  loopback port with a PKCE verifier. Neyvia never borrows another vendor's client (the Gemini CLI's login is for the
  Gemini CLI). The one-time client setup is three linked steps; Neyvia finds the downloaded client file itself when
  Paul presses Connect, so nothing is copied by hand.
* **AI Studio key**: the key Paul makes at aistudio.google.com, pasted into the existing key field (provider_keys).

What the card says is only what is true now: signed in as whom (Google's own userinfo answer), which models answered
``models.list`` (Gemini 4 Neon called out when Google lists it), and limits as Google states them, which is not
through the API: Neyvia shows what it observed (requests today, the last refusal and Google's retry time) and links
the AI Studio page that shows the tier. Unknown stays unknown.

Native Neyvia chats use Google's OpenAI-compatible endpoint (``/v1beta/openai/``) with either credential: the key, or
a fresh access token minted from the saved refresh token plus the ``x-goog-user-project`` quota header.

Store: <root>/.agent_control/google_gemini/ (client.json, token.json, observed.jsonl, models.json, settings.json).
Tokens, client secrets and codes are never logged, returned or written anywhere else; files are owner-only.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Awaitable, Callable

from .platform_config import known_folder
from .provider_state_io import write_private_text

SCHEMA = "neyvia.gemini-google.v1"
# Endpoints are module values so the offline contracts can point them at a loopback stand-in for Google.
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
API_BASE = "https://generativelanguage.googleapis.com"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
# The scopes Google's Gemini API OAuth guide asks for, plus openid/email so the card can say who signed in.
SCOPES = ("openid", "email",
          "https://www.googleapis.com/auth/cloud-platform",
          "https://www.googleapis.com/auth/generative-language.retriever")
HOSTS = ["accounts.google.com"]
SIGNIN_SECONDS = 600
NEON = "gemini-4-neon"
STUDIO_KEYS = "https://aistudio.google.com/api-keys"
STUDIO_LIMITS = "https://aistudio.google.com/usage"
SETUP_STEPS = (
    {"id": "api", "label": "Turn on the Gemini API in your Google Cloud project",
     "url": "https://console.cloud.google.com/apis/library/generativelanguage.googleapis.com"},
    {"id": "consent", "label": "Set up the sign-in screen (Audience: External, add your own Google address as a test user)",
     "url": "https://console.cloud.google.com/auth/overview"},
    {"id": "client", "label": "Create an OAuth client of type Desktop app and press Download JSON",
     "url": "https://console.cloud.google.com/auth/clients/create"},
)
_lock = threading.RLock()
_signins: dict[str, dict[str, Any]] = {}


# --------------------------------------------------------------------------------------------- store

def folder(root: str | Path) -> Path:
    from .ui_command_bus import state_root
    path = state_root(Path(root)) / ".agent_control" / "google_gemini"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_private(path: Path, data: Any) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    write_private_text(temp, json.dumps(data, indent=1))
    os.replace(temp, path)


def _now() -> float:
    return time.time()


def _iso(stamp: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))


def _local_day(iso: str) -> str:
    from datetime import datetime
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().date().isoformat()
    except ValueError:
        return ""


def _local(iso: str) -> str:
    """'2026-11-20T17:26:00Z' -> '18:26' in this PC's time zone (Paul reads his own clock)."""
    from datetime import datetime
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%H:%M")
    except ValueError:
        return iso[11:16]


# ------------------------------------------------------------------------------------------- client

def _client_from(data: Any) -> dict[str, Any] | None:
    """Google's downloaded client JSON ({"installed": {...}}) reduced to what the flow needs."""
    block = data.get("installed") if isinstance(data, dict) else None
    if not isinstance(block, dict) or not str(block.get("client_id") or "").endswith(".apps.googleusercontent.com"):
        return None
    return {"clientId": block["client_id"], "clientSecret": str(block.get("client_secret") or ""),
            "projectId": str(block.get("project_id") or "")}


def client(root: str | Path) -> dict[str, Any] | None:
    return _client_from(_read(folder(root) / "client.json", None))


def download_folders() -> list[Path]:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    return list(dict.fromkeys([home / "Downloads", home / "Desktop", *map(known_folder, ("Downloads", "Desktop"))]))


def find_client_file(places: list[Path] | None = None) -> Path | None:
    """The newest Google Desktop-app client file Paul downloaded (client_secret_*.json with an "installed" block)."""
    found = []
    for place in places if places is not None else download_folders():
        try:
            for path in place.glob("client_secret*.json"):
                if _client_from(_read(path, None)):
                    found.append(path)
        except OSError:
            continue
    return max(found, key=lambda path: path.stat().st_mtime, default=None)


def import_client(root: str | Path, path: str | Path | None = None, places: list[Path] | None = None) -> dict[str, Any]:
    """Keep Paul's client file in Neyvia's private store (a Connect click; the file stays where it was)."""
    source = Path(path) if path else find_client_file(places)
    if not source:
        return {"ok": False, "why": "No Google client file found in Downloads or on the Desktop yet."}
    data = _read(source, None)
    if not _client_from(data):
        return {"ok": False, "why": "That file is not a Desktop-app OAuth client from Google Cloud."}
    _write_private(folder(root) / "client.json", data)
    picked = _client_from(data)
    return {"ok": True, "projectId": picked["projectId"], "from": source.name}


# --------------------------------------------------------------------------------------- http helper

def _http(url: str, *, data: dict[str, Any] | None = None, headers: dict[str, str] | None = None,
          method: str | None = None, timeout: float = 20.0) -> tuple[int, dict[str, Any], dict[str, str]]:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    request = urllib.request.Request(url, data=body, method=method or ("POST" if body is not None else "GET"),
                                     headers={"User-Agent": "Neyvia", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw, status, head = response.read(), response.status, dict(response.headers.items())
    except urllib.error.HTTPError as error:
        raw, status, head = error.read(), error.code, dict(error.headers.items()) if error.headers else {}
    try:
        parsed = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}, head


# ------------------------------------------------------------------------------------------ sign-in

class _Catcher(BaseHTTPRequestHandler):
    """The one-time loopback page Google sends the browser back to."""
    signin: dict[str, Any] = {}

    def log_message(self, *args: Any) -> None:  # never log the query: it holds the code
        return

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        row = self.server.signin  # type: ignore[attr-defined]
        if query.get("state", [""])[0] != row["state"]:
            self._page(400, "This sign-in link is not the one Neyvia opened. Press Connect in Neyvia again.")
            return
        if query.get("error"):
            row.update(status="failed", message="Google said: " + query["error"][0].replace("_", " ") + ". Nothing was saved.")
            self._page(200, "Sign-in stopped. You can close this tab.")
        else:
            row["code"] = query.get("code", [""])[0]
            self._page(200, "Signed in. You can close this tab and go back to Neyvia.")
        threading.Thread(target=row["finish"], daemon=True).start()

    def _page(self, status: int, text: str) -> None:
        body = ("<!doctype html><meta charset=utf-8><title>Neyvia</title><body style='font:16px system-ui;padding:40px'>"
                + text + "</body>").encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_signin(root: str | Path, *, places: list[Path] | None = None, open_server: bool = True) -> dict[str, Any]:
    """Start Sign in with Google. Returns the consent URL for Paul's own browser (the Connections card opens it)."""
    root = Path(root)
    picked = client(root)
    if not picked:
        imported = import_client(root, places=places)
        picked = client(root) if imported.get("ok") else None
    if not picked:
        return {"status": "failed", "needsSetup": True, "setup": setup(root, places=places),
                "message": "Google sign-in needs your own Google client first: three steps, about two minutes."}
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    session = "g-" + secrets.token_hex(8)
    row: dict[str, Any] = {"session": session, "state": secrets.token_urlsafe(24), "verifier": verifier,
                           "status": "waiting", "message": "Finish on Google's page in your browser.", "started": _now()}
    server = HTTPServer(("127.0.0.1", 0), _Catcher) if open_server else None
    redirect = f"http://127.0.0.1:{server.server_port}/" if server else "http://127.0.0.1:1/"
    row["redirect"] = redirect

    def finish() -> None:
        try:
            if row.get("code"):
                exchange(root, row["code"], verifier=row["verifier"], redirect=redirect)
                row.update(status="authenticated", message="Signed in with Google.")
        except Exception as error:  # noqa: BLE001 - the card shows a plain reason, never the response body
            row.update(status="failed", message=str(error) if isinstance(error, SigninError) else
                       "Google did not accept the sign-in. Press Connect to try again.")
        finally:
            row.pop("code", None)
            if server:
                threading.Thread(target=server.shutdown, daemon=True).start()

    row["finish"] = finish
    if server:
        server.signin = row  # type: ignore[attr-defined]
        server.timeout = 1
        threading.Thread(target=server.serve_forever, daemon=True, name="google-signin-" + session).start()
        timer = threading.Timer(SIGNIN_SECONDS, lambda: (row["status"] == "waiting" and row.update(status="expired"),
                                                         server.shutdown()))
        timer.daemon = True  # an unanswered consent page never keeps Neyvia (or a contracts run) alive
        timer.start()
    with _lock:
        _signins[session] = row
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": picked["clientId"], "redirect_uri": redirect, "response_type": "code",
        "scope": " ".join(SCOPES), "state": row["state"], "code_challenge": challenge,
        "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"})
    return {"status": "waiting", "sessionId": session, "authUrl": url}


def signin_status(root: str | Path, session: str) -> dict[str, Any]:
    with _lock:
        row = dict(_signins.get(session) or {})
    if not row:
        return {"status": "expired", "authenticated": False}
    return {"status": row["status"], "authenticated": row["status"] == "authenticated", "message": row["message"]}


class SigninError(RuntimeError):
    pass


def exchange(root: str | Path, code: str, *, verifier: str, redirect: str) -> dict[str, Any]:
    picked = client(root)
    if not picked:
        raise SigninError("The Google client file is missing. Press Connect to set it up again.")
    status, answer, _ = _http(TOKEN_URL, data={"code": code, "client_id": picked["clientId"],
                                               "client_secret": picked["clientSecret"], "redirect_uri": redirect,
                                               "grant_type": "authorization_code", "code_verifier": verifier})
    if status != 200 or not answer.get("access_token"):
        raise SigninError("Google refused the sign-in code (" + str(answer.get("error") or status) + ").")
    if not answer.get("refresh_token"):
        raise SigninError("Google signed you in but gave no lasting sign-in. Press Connect again and allow access.")
    token = {"refreshToken": answer["refresh_token"], "accessToken": answer["access_token"],
             "expiresAt": _now() + int(answer.get("expires_in") or 3600) - 60,
             "scope": answer.get("scope", ""), "signedInAt": _iso(_now())}
    code_status, who, _ = _http(USERINFO_URL, headers={"Authorization": "Bearer " + token["accessToken"]})
    token["account"] = str(who.get("email") or "") if code_status == 200 else ""
    _write_private(folder(root) / "token.json", token)
    settings = _read(folder(root) / "settings.json", {})
    settings["prefer"] = "google"
    _write_private(folder(root) / "settings.json", settings)
    list_models(root, refresh=True)
    return {"ok": True, "account": token["account"]}


def access_token(root: str | Path) -> str:
    """A live access token, refreshed from the saved refresh token when it is within a minute of expiring."""
    path = folder(root) / "token.json"
    token = _read(path, {})
    if not token.get("refreshToken"):
        return ""
    if token.get("accessToken") and float(token.get("expiresAt") or 0) > _now():
        return token["accessToken"]
    picked = client(root)
    if not picked:
        return ""
    status, answer, _ = _http(TOKEN_URL, data={"client_id": picked["clientId"], "client_secret": picked["clientSecret"],
                                               "refresh_token": token["refreshToken"], "grant_type": "refresh_token"})
    if status != 200 or not answer.get("access_token"):
        token["refreshFailed"] = {"at": _iso(_now()), "error": str(answer.get("error") or status)}
        token.pop("accessToken", None)
        _write_private(path, token)
        return ""
    token.update(accessToken=answer["access_token"], expiresAt=_now() + int(answer.get("expires_in") or 3600) - 60)
    token.pop("refreshFailed", None)
    _write_private(path, token)
    return token["accessToken"]


def sign_out(root: str | Path) -> dict[str, Any]:
    path = folder(root) / "token.json"
    token = _read(path, {})
    if token.get("refreshToken"):
        try:
            _http(REVOKE_URL, data={"token": token["refreshToken"]}, timeout=8)
        except OSError:
            pass
    path.unlink(missing_ok=True)
    return {"ok": True, "message": "Signed out of Google in Neyvia. An AI Studio key, if saved, still works."}


# -------------------------------------------------------------------------------------- credentials

def credential(root: str | Path, key: str = "") -> dict[str, Any]:
    """Which door a call goes through now: Google sign-in (preferred when chosen last) or the AI Studio key."""
    root = Path(root)
    prefer = _read(folder(root) / "settings.json", {}).get("prefer", "google")
    token = access_token(root) if (folder(root) / "token.json").exists() else ""
    picked = client(root) or {}
    google = {"via": "google", "headers": {"Authorization": "Bearer " + token,
                                          **({"x-goog-user-project": picked["projectId"]} if picked.get("projectId") else {})},
              "token": token, "project": picked.get("projectId", "")} if token else None
    studio = {"via": "ai-studio-key", "headers": {"x-goog-api-key": key}, "key": key} if key else None
    order = (google, studio) if prefer == "google" else (studio, google)
    return next((door for door in order if door), {"via": "", "headers": {}})


def list_models(root: str | Path, key: str = "", *, refresh: bool = False) -> dict[str, Any]:
    """models.list with the current door; only models that can answer chat turns (generateContent)."""
    path = folder(root) / "models.json"
    cached = _read(path, {})
    if cached and not refresh:
        return cached
    door = credential(root, key)
    if not door["via"]:
        return {"via": "", "models": [], "checkedAt": "", "why": "Not signed in and no AI Studio key."}
    rows, page = [], ""
    for _ in range(5):
        url = API_BASE + "/v1beta/models?pageSize=200" + ("&pageToken=" + urllib.parse.quote(page) if page else "")
        status, answer, head = _http(url, headers=door["headers"])
        observe(root, status=status, retry_after=head.get("Retry-After") or head.get("retry-after"), via=door["via"], what="models.list")
        if status != 200:
            result = {"via": door["via"], "models": cached.get("models", []), "checkedAt": _iso(_now()),
                      "why": f"Google answered {status} to the model list." + (" Using the last list." if cached.get("models") else "")}
            _write_private(path, {**result, "failed": status})
            return result
        for model in answer.get("models") or []:
            if "generateContent" not in (model.get("supportedGenerationMethods") or []):
                continue
            ident = str(model.get("name") or "").split("/", 1)[-1]
            rows.append({"model": ident, "label": str(model.get("displayName") or ident),
                         "input": model.get("inputTokenLimit"), "output": model.get("outputTokenLimit"),
                         "thinking": bool(model.get("thinking"))})
        page = str(answer.get("nextPageToken") or "")
        if not page:
            break
    rows.sort(key=newest_first)
    result = {"via": door["via"], "models": rows, "checkedAt": _iso(_now()), "neon": any(r["model"] == NEON for r in rows)}
    _write_private(path, result)
    return result


# ------------------------------------------------------------------------------------------- limits

def observe(root: str | Path, *, status: int, retry_after: Any = None, via: str = "", what: str = "chat",
            model: str = "") -> None:
    """One line per Gemini answer: the status and Google's retry time on a refusal. Never the request or reply."""
    row = {"at": _iso(_now()), "status": int(status), "via": via, "what": what, "model": model}
    if retry_after not in (None, ""):
        row["retryAfter"] = str(retry_after)[:16]
    with _lock, (folder(root) / "observed.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


def observed_file(root: str | Path) -> Path:
    return folder(root) / "observed.jsonl"


def limits(root: str | Path) -> dict[str, Any]:
    """Limits as far as they are known: Google does not report them to apps, so only what happened is shown."""
    today = _local_day(_iso(_now()))
    rows = []
    try:
        for line in observed_file(root).read_text(encoding="utf-8").splitlines()[-2000:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    mine = [row for row in rows if _local_day(str(row.get("at", ""))) == today]
    refusals = [row for row in mine if row.get("status") == 429]
    last = refusals[-1] if refusals else None
    plain = ("Google does not tell apps your limits; your tier is on the AI Studio usage page. "
             + (f"Today Neyvia sent {len(mine)} request{'s' if len(mine) != 1 else ''} to Gemini"
                if mine else "No Gemini requests from Neyvia today")
             + (f"; Google refused {len(refusals)} for rate (last at {_local(last['at'])}"
                + (f", try again after {last['retryAfter']} s" if last.get("retryAfter") else "") + ")." if last else "."))
    return {"known": False, "source": "observed", "page": STUDIO_LIMITS, "requestsToday": len(mine),
            "refusedToday": len(refusals), "lastRefusal": last, "plain": plain}


# ------------------------------------------------------------------------------------------ setup

def setup(root: str | Path, places: list[Path] | None = None) -> dict[str, Any]:
    has_client = bool(client(root))
    waiting = None if has_client else find_client_file(places)
    steps = [{**step, "done": has_client} for step in SETUP_STEPS]
    if waiting:
        steps[-1]["done"] = True
    return {"ready": has_client, "found": waiting.name if waiting else "", "steps": steps,
            "note": ("Google keeps a sign-in for 7 days while the sign-in screen is in Testing; Neyvia asks again then. "
                     "Publishing the screen (still only you) keeps it."),
            "pricing": ("This door bills your own Cloud project at Gemini API prices (its free tier first), not your Google AI "
                        "Pro or Ultra subscription. For the subscription, use the Antigravity card."),
            "keyDoor": {"label": "Or use an AI Studio key (fastest)", "url": STUDIO_KEYS}}


# ------------------------------------------------------------------------------------------ status

def status(root: str | Path, key: str = "", *, refresh: bool = False) -> dict[str, Any]:
    """Everything the Connections card and the model picker need, in plain words."""
    root = Path(root)
    door = credential(root, key)  # first: a refused refresh is written to the token file before it is read
    token = _read(folder(root) / "token.json", {})
    models = list_models(root, key, refresh=refresh) if door["via"] else {"models": [], "via": ""}
    names = [row["label"] for row in models.get("models", [])]
    lines = []
    if door["via"] == "google":
        lines.append("Signed in with Google" + (f" as {token['account']}" if token.get("account") else "")
                     + ", at API prices on your Cloud project (not your Google AI subscription).")
    elif door["via"] == "ai-studio-key":
        lines.append("Using your AI Studio key, at API prices (not your Google AI subscription).")
    elif token.get("refreshFailed"):
        lines.append("Google ended the sign-in (" + token["refreshFailed"]["error"] + "). Press Connect to sign in again.")
    if names:
        lines.append(f"{len(names)} model{'s' if len(names) != 1 else ''} answered: " + ", ".join(names[:4])
                     + (f" and {len(names) - 4} more" if len(names) > 4 else "") + ".")
        lines.append("Gemini 4 Neon is ready." if models.get("neon") else "Gemini 4 Neon is not in your list yet.")
    elif door["via"]:
        lines.append(models.get("why") or "No model answered the list yet.")
    gate = limits(root)
    if door["via"]:
        lines.append(gate["plain"])
    state = ("connected" if door["via"] and names else "configured" if door["via"] else
             "needs-signin" if token.get("refreshFailed") else "not-connected")
    return {"schema": SCHEMA, "state": state, "via": door["via"], "account": token.get("account", "") if door["via"] == "google" else "",
            "signedInAt": token.get("signedInAt", ""), "project": (client(root) or {}).get("projectId", ""),
            "models": models.get("models", []), "modelsCheckedAt": models.get("checkedAt", ""), "neon": bool(models.get("neon")),
            "limits": gate, "setup": setup(root), "lines": lines, "plain": " ".join(lines)}


def card_overlay(root: str | Path, card: dict[str, Any], key: str = "") -> dict[str, Any]:
    """Fold the Google sign-in into the existing Gemini key card: one card, both doors."""
    try:
        google = status(root, key)
    except Exception:  # noqa: BLE001 - the key card stays as it was
        return card
    card["google"] = {k: google[k] for k in ("via", "account", "project", "neon", "limits", "setup", "lines", "modelsCheckedAt")}
    card["google"]["models"] = [{"model": r["model"], "label": r["label"]} for r in sorted(google["models"], key=newest_first)]
    if google["via"] == "google" and google["state"] in {"connected", "configured"}:
        # The headline says who; the card's own list says models and limits, so nothing is said twice.
        card.update(state=google["state"], why=google["lines"][0] if google["lines"] else google["plain"], fix=None,
                    authObservedAt=google["signedInAt"] or card.get("authObservedAt"))
    elif card.get("state") == "connected" and google["lines"]:
        card["why"] = (card.get("why") or "") + " " + " ".join(google["lines"][1:])
    return card


# ------------------------------------------------------------------------------------- native chats

OPENAI_PATH = "/v1beta/openai/"
TOKEN_ENV = "GEMINI_OAUTH_ACCESS_TOKEN"
KEY_ENV = "GEMINI_API_KEY"
PROJECT_ENV = "GEMINI_QUOTA_PROJECT"
OBSERVED_ENV = "GEMINI_OBSERVED_FILE"


def native_route(root: str | Path, key: str = "") -> dict[str, Any]:
    """Arguments and environment for a native Neyvia chat on a Gemini model (OpenAI-compatible chat completions)."""
    door = credential(root, key)
    if not door["via"]:
        raise RuntimeError("Gemini is not connected. Open Connections, Gemini: Sign in with Google or add an AI Studio key.")
    env = {OBSERVED_ENV: str(observed_file(root))}
    if door["via"] == "google":
        env[TOKEN_ENV] = door["token"]
        if door.get("project"):
            env[PROJECT_ENV] = door["project"]
        credential_env = TOKEN_ENV
    else:
        env[KEY_ENV] = door["key"]
        credential_env = KEY_ENV
    return {"args": ["--base-url", API_BASE + OPENAI_PATH, "--api-key-env", credential_env, "--transport", "chat-completions"],
            "env": env, "via": door["via"]}


def is_gemini_base(url: str | None) -> bool:
    """Google's OpenAI-compatible endpoint (or, in the contracts, its loopback stand-in announced by OBSERVED_ENV)."""
    if not url or not urllib.parse.urlsplit(str(url)).path.startswith(OPENAI_PATH.rstrip("/")):
        return False
    return urllib.parse.urlsplit(str(url)).hostname == "generativelanguage.googleapis.com" or bool(os.environ.get(OBSERVED_ENV))


def provider_headers() -> dict[str, str] | None:
    project = os.environ.get(PROJECT_ENV, "").strip()
    return {"x-goog-user-project": project} if project else None


def response_hook(model: str = "") -> Callable[[Any], Awaitable[None]]:
    """An httpx response hook for the native agent: one observed line per Gemini answer (status, retry time). It is awaited:
    the agent asks through an async client, and a plain function there loses every answer and sends the request again."""
    path = os.environ.get(OBSERVED_ENV, "")

    async def hook(response: Any) -> None:
        if not path:
            return
        try:
            row = {"at": _iso(_now()), "status": int(response.status_code), "via": "native", "what": "chat", "model": model}
            retry = response.headers.get("retry-after")
            if retry:
                row["retryAfter"] = str(retry)[:16]
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
        except Exception:  # noqa: BLE001 - observing never breaks a turn
            pass
    return hook


# Listed by Google as answering text requests too, but made to draw, speak or steer a machine: no chat runs on them.
_NOT_FOR_CHATS = re.compile(r"-(?:image|tts|audio|live|robotics|computer-use|embedding)(?:-|$)")


def newest_first(row: dict[str, Any]) -> tuple:
    """The order of Google's models: the newest Gemini first and in each version Flash, Pro, then the rest; aliases without a
    number and Gemma come after. The first one is what a new chat gets where a Gemini key is all there is."""
    name = row["model"]
    version = re.match(r"gemini-(\d+(?:\.\d+)?)", name)
    kind = 2 if "-lite" in name else 0 if "-flash" in name else 1 if "-pro" in name else 3
    return (name != NEON, not name.startswith("gemini-"), -float(version[1]) if version else 0.0, kind,
            "preview" in name or "-exp" in name, len(name), name)


def model_rows(root: str | Path) -> list[dict[str, Any]]:
    """Gemini models for the picker: only the ones Google listed for this PC's sign-in or key."""
    cached = _read(folder(root) / "models.json", {})
    if not cached.get("via"):
        return []
    rows = sorted((row for row in cached.get("models", [])
                   if row["model"].startswith(("gemini-", "gemma-")) and not _NOT_FOR_CHATS.search(row["model"])), key=newest_first)
    return [{"model": row["model"], "label": row["label"], "efforts": ["low", "medium", "high", "xhigh"]
             if row["model"] == NEON else [], "defaultEffort": None} for row in rows]


# ------------------------------------------------------------------------------------------ tool

DEFINITIONS = [
    ("gemini.status", "Gemini through Google: signed in as whom, which models answered (Gemini 4 Neon called out), "
     "limits as observed, and the setup steps left. Read-only; refresh=true asks Google for the model list again.",
     {"refresh": {"type": "boolean"}}, []),
    ("gemini.check", "Run the Gemini sign-in contracts against a loopback stand-in for Google: no network, no model call.",
     {}, []),
]
MUTABILITY = {"gemini.status": "read", "gemini.check": "read"}


def call(service: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    root = Path(getattr(getattr(service, "bus", None), "root", None) or service.root)
    if name == "gemini.check":
        from .gemini_google_contracts import self_check
        return self_check()
    key = ""
    try:
        from .neyvia_connections import gemini_key
        key = gemini_key(service)
    except Exception:  # noqa: BLE001 - no key is a normal state
        key = ""
    return status(root, key, refresh=bool(args.get("refresh")))

"""How Neyvia's own programs reach the internet: through the proxy this computer has now, trusting the certificates this
computer trusts, and never through a proxy when the other end is on this computer.

urllib reads the proxy settings once, at a program's first request, and keeps them. The service runs for days, so after a
change of network it went on asking the old proxy until it was restarted. `follow_this_computer()` makes every plain
`urllib.request.urlopen` of a program look at the settings for each request.
"""
from __future__ import annotations

import http.client
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from .local_caller import on_this_pc

_lock = threading.RLock()
_context: ssl.SSLContext | None = None
_reread_at = 0.0
_found_more = False
REREAD_SECONDS = 30.0

# X509_verify_cert codes: nobody this computer trusts vouches for the certificate / the certificate is outside its dates.
_UNTRUSTED, _DATES = frozenset({2, 18, 19, 20, 21, 27}), frozenset({9, 10})
_REFUSED_TUNNEL = re.compile(r"(?:Tunnel connection failed: |^)([45]\d\d)\b[ :]*(.*)", re.S)


# ------------------------------------------------------------------ certificates

def _custom_certificates() -> bool:
    """The person chose the certificates themselves; nothing is added to their choice."""
    return any(os.environ.get(name) for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"))


def _system_context() -> ssl.SSLContext:
    """ssl.create_default_context, also when one certificate in Windows' store is damaged. Python loads that store as one
    piece, so a single bad entry fails all of it; then each certificate is taken by itself and the bad one is left out."""
    try:
        return ssl.create_default_context()
    except ssl.SSLError:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # checks the certificate and the name, like the default one
        context.set_default_verify_paths()
        _add_windows_store(context)
        return context


def _add_windows_store(context: ssl.SSLContext) -> None:
    for store in ("CA", "ROOT") if hasattr(ssl, "enum_certificates") else ():
        try:
            for certificate, encoding, trusted in ssl.enum_certificates(store):
                if encoding == "x509_asn" and (trusted is True or ssl.Purpose.SERVER_AUTH.oid in trusted):
                    try:
                        context.load_verify_locations(cadata=certificate)
                    except ssl.SSLError:
                        continue
        except OSError:
            continue


def tls_context() -> ssl.SSLContext:
    """One verified TLS context for this program: the system's certificates (on Windows its own store, where a company
    puts its certificate) and certifi's list, which a system store can lack parts of. Building one takes up to seconds."""
    global _context
    with _lock:
        if _context is None:
            context = _system_context()
            context.set_alpn_protocols(["http/1.1"])
            if not _custom_certificates():
                try:
                    import certifi
                    context.load_verify_locations(cafile=certifi.where())
                except (ImportError, OSError):
                    pass
            _context = context
        return _context


def reread_certificates() -> bool:
    """After a certificate was refused: also trust what this computer trusts by now. True when that adds something, so
    the same request is worth one more try.

    Python reads Windows' store at the start and never reads the Mac's Keychain, where a company or a security program
    puts the certificate that every other program on that Mac accepts."""
    global _reread_at, _found_more
    context = tls_context()
    if _custom_certificates():
        return False
    with _lock:
        if not _reread_at or time.monotonic() - _reread_at > REREAD_SECONDS:
            before = context.cert_store_stats()["x509_ca"]
            if sys.platform == "darwin":
                for pem in _keychain_authorities():
                    context.load_verify_locations(cadata=pem)
            elif os.name == "nt":
                _add_windows_store(context)
            _found_more = _found_more or context.cert_store_stats()["x509_ca"] > before
            _reread_at = time.monotonic()
        return _found_more


def _security(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/usr/bin/security", *arguments], capture_output=True, text=True, errors="replace", timeout=10, check=False)


def _keychain_authorities() -> list[str]:
    """The certificate authorities added to this Mac's keychains that macOS itself says it trusts, as PEM text."""
    trusted = []
    try:
        listed = _security("find-certificate", "-a", "-p").stdout
        with tempfile.TemporaryDirectory(prefix="neyvia-certificates-") as folder:
            path = os.path.join(folder, "authority.pem")
            for pem in dict.fromkeys(re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----\n?", listed, re.S)):
                if not _is_root(pem):
                    continue
                with open(path, "w", encoding="ascii") as file:
                    file.write(pem)
                if _security("verify-cert", "-q", "-L", "-l", "-p", "basic", "-c", path).returncode == 0:
                    trusted.append(pem)
    except (OSError, subprocess.SubprocessError):
        pass  # what was found so far still counts; without any, the refusal stands
    return trusted


def _is_root(pem: str) -> bool:
    alone = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        alone.load_verify_locations(cadata=pem)
    except (ssl.SSLError, ValueError):
        return False
    return any(row["subject"] == row["issuer"] for row in alone.get_ca_certs())


# ------------------------------------------------------------------ requests

class LiveProxies(urllib.request.ProxyHandler):
    """urllib's proxy handling, with the settings read for each request and this computer never asked through a proxy."""

    def __init__(self) -> None:
        super().__init__({})

    def _route(self, request):
        if request._tunnel_host:
            # The same request once more. urllib left the way through the proxy in it and would take the address for a
            # plain http one the next time: the words and the key would go to the proxy unencrypted.
            left_as = request.type
            request.full_url, request._tunnel_host = request.full_url, None  # read anew from its address
            if request.type != left_as:
                return self.parent.open(request, timeout=request.timeout)
        proxy = None if on_this_pc(request.full_url) else urllib.request.getproxies().get(request.type)
        return self.proxy_open(request, proxy, request.type) if proxy else None

    http_open = https_open = ftp_open = _route


class _Https(urllib.request.HTTPSHandler):
    def __init__(self) -> None:
        urllib.request.AbstractHTTPHandler.__init__(self)  # the context is made at the first https request

    def https_open(self, request):
        try:
            return self.do_open(http.client.HTTPSConnection, request, context=tls_context())
        except urllib.error.URLError as error:
            # Refused before anything was sent, so asking again repeats nothing.
            if certificate_refusal(error) is None or not reread_certificates():
                raise
        return self.do_open(http.client.HTTPSConnection, request, context=tls_context())


def opener(*handlers) -> urllib.request.OpenerDirector:
    """build_opener for a program that lives on: this computer's proxy and certificates as they are at each request."""
    return urllib.request.build_opener(LiveProxies(), _Https(), *handlers)


def follow_this_computer() -> None:
    """From here on, every plain `urllib.request.urlopen` in this program takes this computer's current route."""
    urllib.request.install_opener(opener())


def httpx_options(url: str, *, direct: bool = False) -> dict[str, Any]:
    """`verify` and `trust_env` for an httpx client of this address. httpx asks a system proxy for this computer's own
    addresses too, which would hand the key and the chat to it, so such a client takes no proxy at all."""
    if direct or on_this_pc(url):
        return {"trust_env": False, "verify": tls_context()}
    return {} if _custom_certificates() else {"verify": tls_context()}


# ------------------------------------------------------------------ why it failed

def _causes(error: BaseException | None) -> list[BaseException]:
    """The error and what it came from, the deepest last. Clients wrap the reason away: 'Connection error.' (httpcore
    even raises its own error `from None`, so the context counts too.)"""
    found: list[BaseException] = []
    while error is not None and not any(error is seen for seen in found):
        found.append(error)
        reason = error.exceptions[0] if isinstance(error, BaseExceptionGroup) else getattr(error, "reason", None)
        error = reason if isinstance(reason, BaseException) else error.__cause__ or error.__context__
    return found


def certificate_refusal(error: BaseException) -> ssl.SSLCertVerificationError | None:
    return next((cause for cause in _causes(error) if isinstance(cause, ssl.SSLCertVerificationError)), None)


def _proxy_refusal(error: BaseException) -> tuple[int, str] | None:
    """The status a proxy gave instead of opening the connection, and its words."""
    for cause in _causes(error):
        if type(cause).__name__ == "ProxyError" or isinstance(cause, OSError) and "Tunnel connection failed" in str(cause):
            said = _REFUSED_TUNNEL.search(str(cause))
            if said:
                return int(said[1]), " ".join(said[2].split())[:80]
    return None


def _kept_here(error: BaseException) -> BaseException | None:
    """The refusal of "Keep everything on this PC", when that is what stopped the request."""
    return next((cause for cause in _causes(error) if getattr(cause, "code", None) == "local_only"), None)


def will_not_pass(error: BaseException) -> bool:
    """A certificate this computer does not accept, a proxy that said no, or everything kept on this PC: the next try gets the same answer."""
    refused = _proxy_refusal(error)
    return _kept_here(error) is not None or certificate_refusal(error) is not None or refused is not None and refused[0] < 500


def _proxy_for(url: str) -> str:
    """The proxy a request to this address takes now, without the name and password it may hold."""
    parts = urlsplit(url)
    if not parts.hostname or on_this_pc(url) or urllib.request.proxy_bypass(parts.hostname):
        return ""
    proxies = urllib.request.getproxies()
    proxy = proxies.get(parts.scheme) or proxies.get("all") or ""
    return (proxy.rpartition("@")[2] if "@" in proxy else proxy.rpartition("://")[2]).strip("/")


def why(error: BaseException, url: str = "") -> str:
    """What stopped a request, for the person: what happened, and what to do when that is known."""
    causes = _causes(error)
    host = urlsplit(url).hostname or "the other side"
    kept = _kept_here(error)
    if kept is not None:
        if url and on_this_pc(url):  # the server here answered with the address of another computer
            return ("The model server on this PC pointed to another address, so nothing was sent. "
                    "Choose a model that runs on this PC, or turn off Keep everything on this PC.")
        return str(kept)
    certificate = certificate_refusal(error)
    if certificate is not None:
        code, said = getattr(certificate, "verify_code", 0), getattr(certificate, "verify_message", "") or "not accepted"
        if code in _UNTRUSTED:
            return (f"This computer does not trust the certificate shown for {host} ({said}), so nothing was sent. A company network or "
                    "a security program often shows its own; the people who run it can install it on this computer. Anywhere else, "
                    "use another network.")
        if code in _DATES:
            return f"The certificate shown for {host} is not valid today ({said}). Check this computer's date and time."
        return f"The certificate shown for {host} was not accepted ({said})."
    refused = _proxy_refusal(error)
    if refused is not None:
        if refused[0] == 407:
            return ("This network's proxy asks for a name and password (407), and Neyvia has none for it. Ask the people who run "
                    "the network to let Neyvia through, or use another network.")
        said = " ".join(str(part) for part in refused if part)
        return f"This network's proxy did not open the connection to {host} ({said}). Ask the people who run it, or use another network."
    connecting = any(isinstance(cause, (ConnectionRefusedError, socket.gaierror)) or type(cause).__name__ == "ConnectTimeout" for cause in causes)
    proxy = _proxy_for(url) if url and connecting else ""
    if proxy:
        return f"The proxy set on this computer ({proxy}) did not answer. Check it, or turn it off in the network settings."
    if any(isinstance(cause, socket.gaierror) for cause in causes):
        return f"This computer could not find {host} on the network. Check the internet connection."
    if any(isinstance(cause, ConnectionRefusedError) for cause in causes):
        return (f"Nothing answered at {urlsplit(url).netloc.rpartition('@')[2] or host}. "
                + ("Start that program, then try again." if url and on_this_pc(url) else "Check the address and the internet connection."))
    if any(isinstance(cause, TimeoutError) or "Timeout" in type(cause).__name__ for cause in causes):
        return f"No answer from {host} in time."
    if any(type(cause).__name__ in {"RemoteProtocolError", "IncompleteRead"} or isinstance(cause, ConnectionResetError) for cause in causes):
        cut = any("without sending complete" in str(cause) for cause in causes)
        return f"{host} closed the connection " + ("before its answer was complete." if cut else "without an answer.")
    said = next((" ".join(str(cause).split()) for cause in reversed(causes) if str(cause).strip()), "")
    return (said or type(error).__name__)[:300]

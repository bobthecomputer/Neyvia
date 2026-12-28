"""Which of the local addresses a chat mentioned still show a page.

Windows takes about two seconds to say nothing listens on a port of this PC (it repeats the request), so asking six old
addresses one after another held a chat's side panel for 4 to 9 s (17 Dec). The PC's own list of listening ports answers
the same question in milliseconds; only an address somebody listens on is asked for its page, all of them at once.
Nothing is remembered: every call looks again.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse


def tcp_connections() -> list[tuple]:
    """(process id, connection) of this PC's TCP connections. macOS shows the whole list only to root, so there each
    process is asked for its own and the ones of other accounts are left out: a port missing here can still be in use."""
    import psutil
    try:
        return [(row.pid, row) for row in psutil.net_connections(kind="tcp")]
    except (psutil.AccessDenied, RuntimeError, SystemError, OSError):
        found = []
        for process in psutil.process_iter():
            try:
                found += [(process.pid, row) for row in process.net_connections(kind="tcp")]
            except (psutil.Error, OSError, RuntimeError, SystemError):
                # macOS can lose a process between the two descriptor reads.
                continue
        return found


def listening_ports() -> set[int] | None:
    """The TCP ports something on this PC listens on, or None when the PC does not say (then every address is asked)."""
    try:
        import psutil
        return {row.laddr.port for row in psutil.net_connections(kind="tcp") if row.status == psutil.CONN_LISTEN and row.laddr}
    except Exception:  # noqa: BLE001 - another system, or no right to look
        return None


def observe(urls: list[str], ask) -> list[dict]:
    """``ask(url)`` for each address that can answer, in the order given; the others are unconfirmed at once."""
    if not urls:
        return []
    ports = listening_ports()

    def one(url: str) -> dict:
        try:
            port = urlparse(url).port or 80
        except ValueError:
            return {"ok": False, "basis": "unconfirmed address"}
        if ports is not None and port not in ports:
            return {"ok": False, "basis": "Nothing listens on that port", "observedAt": time.time()}
        return ask(url)

    if len(urls) == 1:
        return [one(urls[0])]
    with ThreadPoolExecutor(max_workers=len(urls), thread_name_prefix="local-page") as pool:
        return list(pool.map(one, urls))

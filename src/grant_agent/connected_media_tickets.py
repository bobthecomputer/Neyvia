"""Short-lived, single-item credentials for native desktop media range requests."""
from collections import OrderedDict
from pathlib import Path
import secrets
import threading
import time

TTL_SECONDS = 120
MAX_TICKETS = 1024
_tickets = OrderedDict()
_lock = threading.Lock()


def mint(root, session_id, media_id, username, origin, sign_in=""):
    now = time.monotonic()
    token = secrets.token_urlsafe(32)
    with _lock:
        while _tickets and (next(iter(_tickets.values()))[0] <= now or len(_tickets) >= MAX_TICKETS):
            _tickets.popitem(last=False)
        _tickets[token] = (now + TTL_SECONDS, str(Path(root).resolve()), session_id, media_id, username, origin, sign_in)
    return token


def lookup(root, session_id, media_id, token, origin):
    with _lock:
        ticket = _tickets.get(token)
        if ticket and ticket[0] <= time.monotonic():
            _tickets.pop(token, None)
            ticket = None
    if ticket and ticket[1:4] == (str(Path(root).resolve()), session_id, media_id) and ticket[5] == origin:
        return {"username": ticket[4]}
    return None


def revoke_account(root, username):
    """Logging out retires the account's issued clip URLs in this state root."""
    root = str(Path(root).resolve())
    with _lock:
        for token, ticket in list(_tickets.items()):
            if ticket[1] == root and ticket[4] == username:
                _tickets.pop(token, None)


def revoke_sign_ins(root, sign_ins):
    """The same for the clip URLs that were issued to these sign-ins (WebAuthSessions' public ids)."""
    root, sign_ins = str(Path(root).resolve()), {value for value in sign_ins if value}
    with _lock:
        for token, ticket in list(_tickets.items()):
            if ticket[1] == root and ticket[6] in sign_ins:
                _tickets.pop(token, None)

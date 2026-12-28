"""Read-only network discovery, retaining the last verified shared address locally.

Learning this URL never changes a PC's own pairing address or Tailscale settings.
Only untagged nodes owned by this same Tailscale person may advertise it.
"""
import json
import os
import subprocess
from pathlib import Path
import threading
import time
from http.client import HTTPException
from concurrent.futures import ThreadPoolExecutor

from .phone_entry import connect, private_origin
from .connected_device_inventory import _tailscale_executable, _tailscale_json
from .durability import atomic_write_json

_lock = threading.Lock()
_cache = {}
_refreshing = {}  # the searches that run, each with an event set once the saved address was checked on this PC
# The search asks every same-owner PC over the network, so it runs in the background and its answer lasts a while.
CACHE_SECONDS = 600
# Asking Tailscale on this PC whose account it is takes a moment; a first read after a restart waits no longer than this.
ACCOUNT_CHECK_SECONDS = 1.0
# Only PCs can host the private phone entry; phones and tablets are never asked.
PC_SYSTEMS = {"windows", "macos", "linux"}


def validate_phone_url(value):
    if not str(value).endswith("/phone"):
        raise ValueError("Use the private entry's /phone address")
    return private_origin(str(value)[:-6]) + "/phone"


def find_entry(nodes, connector=connect):
    def inspect(origin):
        connection = None
        try:
            connection = connector(origin, timeout=1.5)
            connection.request("GET", "/api/phone-entry/info")
            response = connection.getresponse()
            body = response.read(4097)
            if response.status == 200 and len(body) <= 4096:
                data = json.loads(body)
                if data.get("version") == 1 and data.get("phoneEntry") == origin + "/phone":
                    return origin + "/phone"
        except (OSError, ValueError, HTTPException):
            pass
        finally:
            if connection:
                connection.close()
        return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        found = {url for url in pool.map(inspect, nodes[:16]) if url}
    # Two competing entries are a setup problem, not a per-PC election.
    return next(iter(found)) if len(found) == 1 else ""


class PhoneEntryContractError(RuntimeError):
    """A postcondition of the phone-entry search failed (manuals/cl/cross-pc.cl, proof contracts)."""


def contract(identity, ok):
    """Executable postconditions, checked on every real invocation; the id names the manual contract."""
    if not ok:
        raise PhoneEntryContractError("Phone entry contract " + identity + " failed")


def probe_nodes(status):
    """The https origins worth asking: online, untagged, unexpired PCs of this same Tailscale person."""
    me = status.get("Self") or {}
    owner = me.get("UserID") if not me.get("Tags") else None
    asked = [node for node in (status.get("Peer") or {}).values()
             if owner and node.get("UserID") == owner and not node.get("Tags") and node.get("Online")
             and not node.get("Expired") and node.get("DNSName") and str(node.get("OS") or "").lower() in PC_SYSTEMS]
    contract("devices.phone-entry-pcs-only", all(node.get("UserID") == owner and str(node.get("OS") or "").lower() in PC_SYSTEMS
                                                 for node in asked))
    return ["https://" + str(node["DNSName"]).rstrip(".").lower() + port for node in asked for port in (":8443", "")]


def shared_phone_entry(root):
    """The last verified shared phone entry, answered at once from memory.

    Never waits on the network: a stale or missing answer starts one background search and returns what is known. After
    a restart that is the address saved before, once this PC's own Tailscale says the account is still the same."""
    configured = os.environ.get("NEYVIA_PHONE_ENTRY_URL", "")
    if configured:
        try:
            return validate_phone_url(configured)
        except ValueError:
            return ""
    # Proof fixtures never consult or join the person's network.
    if os.environ.get("NEYVIA_NO_NETWORK_JOIN") == "1":
        return ""
    key = str(Path(root).resolve())
    with _lock:
        cached = _cache.get(key)
        fresh = cached and time.monotonic() - cached[0] < CACHE_SECONDS
        start = not fresh and key not in _refreshing
        if start:
            _refreshing[key] = threading.Event()
        checked = _refreshing.get(key)
    if start:
        threading.Thread(target=_refresh_in_background, args=(root, key), name="phone-entry-search", daemon=True).start()
    if not cached and checked and _saved_address(root).is_file():
        checked.wait(ACCOUNT_CHECK_SECONDS)
        with _lock:
            cached = _cache.get(key)
    return cached[1] if cached else ""


def _saved_address(root):
    return Path(root) / "phone_entry_address.json"


def _refresh_in_background(root, key):
    try:
        refresh_phone_entry(root)
    except Exception:  # a background search never takes the backend down; the next read starts another
        pass
    finally:
        with _lock:
            checked = _refreshing.pop(key, None)
        if checked:
            checked.set()


def refresh_phone_entry(root):
    """Search the tailnet for the shared phone entry now (blocking) and remember the answer."""
    key = str(Path(root).resolve())
    with _lock:
        cached = _cache.get(key)
    result = ""
    try:
        executable = _tailscale_executable()
        status = _tailscale_json(executable, "status") if executable else {}
        me = status.get("Self") or {}
        # A tagged PC, or one not signed in, belongs to no person: it learns no entry (and remembers that for a while).
        if me.get("UserID") and not me.get("Tags"):
            owner = str(me["UserID"])
            saved = _saved_address(root)
            try:
                previous = json.loads(saved.read_text(encoding="utf-8"))
                if previous.get("owner") == owner:
                    result = validate_phone_url(previous["url"])
            except (OSError, ValueError, KeyError):
                pass
            with _lock:
                if result and not cached:
                    _cache[key] = (time.monotonic() - CACHE_SECONDS, result)  # known again, and still searched for
                checked = _refreshing.get(key)
            if checked:
                checked.set()
            discovered = find_entry(probe_nodes(status))
            if discovered:
                result = discovered
                atomic_write_json(saved, {"owner": owner, "url": result})
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
        # Retain a verified stable origin when its host is temporarily offline.
        result = result or (cached[1] if cached else "")
    with _lock:
        _cache[key] = (time.monotonic(), result)
    return result

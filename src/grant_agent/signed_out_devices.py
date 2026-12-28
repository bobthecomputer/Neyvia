"""Which of the owner's own devices have to type the password again.

The owner's phone and PCs open Neyvia over Tailscale without a password. Ending a sign-in is therefore not enough: the
page there would sign in again by itself. The devices that were signed out are kept beside the linked PCs, in the
``signIn`` part of peers.json:

``out``      devices signed out one by one: the id Tailscale gives that device, with its address. The address decides only
             while the id isn't known, because another device can get that address later.
``since``    when everything else was signed out at once (Sign out everywhere else, or a new password of the owner).
``trusted``  the devices that still open without the password after that: the one that did it, and each one where the
             owner's password was typed since, or that was linked by hand since.
``once``     each device types the password once before it opens by itself. ``always`` in a data folder from a version
             that asked every device (the public v0.2.2): an update opens nothing to a device that had to type it.
             ``closed`` in a new installation: only until this person chose Let them reach it. Devices.__init__ decides it.

A device with an entry asks for the password; the right one takes the entry away. An installation that already let every
own device in has no ``once``; while nobody was signed out it has no list and looks nobody up. A sign-in that only ran out
changes nothing here. Once there is a list, a device Tailscale can't name gets the password form too. This PC itself is
never on the list. ``once`` is about opening Neyvia in a browser there; a link between two PCs doesn't wait for it.
"""
from __future__ import annotations

import ipaddress
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable, NamedTuple

log = logging.getLogger("neyvia.accounts")

# The phone entry sends these with what a phone asks for: its own pairing, and the address that phone came from. It drops
# what a browser says in them, and a PC reads the second only with the first.
ENTRY_HEADER = "X-Neyvia-Entry"
ENTRY_PHONE_HEADER = "X-Neyvia-Entry-Phone"
MOST = 200  # devices kept in each list; the oldest go first
WAITS = ("This PC was signed out there, so the link between the two PCs waits. On this PC, open that Neyvia's own address in "
         "the browser and type its password, or link the two PCs again.")


class Caller(NamedTuple):
    """The device behind a request that came through Tailscale Serve, as Tailscale names it. ``node`` is empty when it
    could not, and for a phone behind a phone entry that doesn't say which one (``via`` is that entry)."""
    address: str = ""
    node: str = ""
    addresses: tuple[str, ...] = ()
    name: str = ""
    via: str = ""
    here: bool = False  # this PC, opening its own tailnet address


# -- who is asking -------------------------------------------------------------------------


_seen: dict[str, tuple[float, dict]] = {}
_seen_lock = threading.Lock()


def _who(address: str, remember: float = 0.0) -> dict:
    """Tailscale's record of the device at a tailnet address; {} when it can't say. ``remember``: seconds an earlier
    answer may be used, for what a page asks for many times."""
    from . import neyvia_devices as devices

    if remember:
        with _seen_lock:
            at, found = _seen.get(address, (-1e9, {}))
        if time.monotonic() - at < remember:
            return found
    found = devices._whois(address) or {}
    if found:
        with _seen_lock:
            _seen.pop(address, None)
            _seen[address] = (time.monotonic(), found)
            while len(_seen) > MOST:
                del _seen[next(iter(_seen))]
    return found


def node_at(address: str | None) -> str:
    """Tailscale's id of the device at a tailnet address, or ""."""
    return str(_who(address, 30.0).get("node") or "") if address else ""


def _tailnet_address(value: object) -> str:
    from .neyvia_devices import _tailnet

    try:
        address = str(ipaddress.ip_address(str(value or "").strip()))
        return address if _tailnet(address) else ""
    except ValueError:
        return ""


def _is_here(address: str, node: str = "") -> bool:
    from . import neyvia_devices as devices

    me = devices.tailnet_identity() or {}
    return bool(address) and address in (me.get("addresses") or ()) or bool(node) and node == me.get("node")


def _entries(state: dict) -> set[str]:
    """The devices that run a phone entry: many phones come from there with one address."""
    return {str(peer["node"]) for peer in state["peers"].values()
            if peer.get("role") == "phone-entry" and peer.get("status") == "paired" and peer.get("node")}


def device_at(handler: Any) -> Caller | None:
    """For the phone entry, which has no Neyvia data of its own: the device behind a request, as Tailscale names it there."""
    from .neyvia_devices import serve_caller

    address = serve_caller(handler.client_address[0], handler.headers)
    if not address:
        return None
    if _is_here(address):
        return Caller(address=address, here=True)
    found = _who(address, 30.0)
    return Caller(address=address, node=str(found.get("node") or ""), addresses=tuple(found.get("addresses") or ()),
                  name=str(found.get("name") or ""))


def caller(root: Path | str, handler: Any, *, remember: float = 0.0) -> Caller | None:
    """The device that sent this request; None when it didn't come through this PC's own Tailscale Serve."""
    from . import neyvia_devices as devices

    headers = getattr(handler, "headers", None)
    if headers is None:
        return None
    address = devices.serve_caller(str((getattr(handler, "client_address", None) or ("",))[0] or ""), headers)
    if not address:
        return None
    via = ""
    phone, token = _tailnet_address(headers.get(ENTRY_PHONE_HEADER)), str(headers.get(ENTRY_HEADER) or "")
    if phone and token:
        try:
            entry = devices.devices_for(root).auth("Neyvia-Peer " + token)
        except devices.PeerError:
            entry = {}
        if entry.get("role") == "phone-entry":
            address, via = phone, str(entry.get("node") or "")
    if _is_here(address):
        return Caller(address=address, via=via, here=True)
    found = _who(address, remember)
    node = str(found.get("node") or "")
    if node and not via:
        with devices.devices_for(root).state() as state:
            if node in _entries(state):
                return Caller(address=address, via=node)
    return Caller(address=address, node=node, addresses=tuple(found.get("addresses") or ()), name=str(found.get("name") or ""),
                  via=via, here=_is_here("", node))


# -- the list ------------------------------------------------------------------------------


def lists(state: dict) -> dict[str, Any]:
    """The list as every reader can use it. One in a shape Neyvia never wrote can't say who was signed out, so then every
    device counts as signed out."""
    value = state.get("signIn")
    if value is None:
        value = {}
    if not isinstance(value, dict) or any(not isinstance(value.get(key, []), list) for key in ("out", "trusted")):
        value = {"since": "unknown"}
    network = state.get("network")
    reachable = isinstance(network, dict) and network.get("on") is True
    return {"since": str(value.get("since") or ""), "once": bool(value.get("once")) and not (value["once"] == "closed" and reachable),
            **{key: [row for row in value.get(key) or [] if isinstance(row, dict)] for key in ("out", "trusted")}}


def _save(state: dict, value: dict[str, Any]) -> None:
    kept = {key: rows for key, rows in (("since", value["since"]), ("out", value["out"][-MOST:]), ("trusted", value["trusted"][-MOST:])) if rows}
    earlier = state.get("signIn")
    if isinstance(earlier, dict):
        kept.update((key, earlier[key]) for key in ("environment", "once") if earlier.get(key))
    if kept:
        state["signIn"] = kept
    else:
        state.pop("signIn", None)


def _unlinked(state: dict) -> list[dict]:
    """The PCs this person unlinked, as far as they aren't linked again."""
    linked = {peer.get("node") for peer in state["peers"].values() if peer.get("status") == "paired"} - {None, ""}
    return [{key: entry.get(key) for key in ("node", "dns", "addresses", "name") if entry.get(key)}
            for entry in state["blocked"].values() if not entry.get("asked") and entry.get("node") not in linked]


def shared_lists(state: dict) -> dict[str, Any]:
    """What a phone entry needs to keep a signed-out phone out of its own pages: Tailscale's ids and addresses, no names."""
    value = lists(state)
    return {"since": bool(value["since"]), "trusted": [{"node": row.get("node")} for row in value["trusted"]],
            "out": [{"node": row.get("node"), "address": row.get("address")} for row in value["out"]],
            "unlinked": [{key: row[key] for key in ("node", "dns", "addresses") if key in row} for row in _unlinked(state)]}


def _named(row: dict, who: Caller) -> bool:
    """Whether a row means this device: by Tailscale's id, and by its address only when the row has no id."""
    if row.get("node"):
        return row["node"] == who.node
    return bool(row.get("address")) and row["address"] in (who.address, *who.addresses)


def _unlinked_here(row: dict, who: Caller) -> bool:
    if row.get("node"):
        return row["node"] == who.node
    # Unlinked while Tailscale was silent, so its id was never learned: the name or address it had tells.
    if row.get("dns") or row.get("addresses"):
        return bool(who.name) and who.name == row.get("dns") or bool({who.address, *who.addresses} & set(row.get("addresses") or ()))
    first = str(row.get("name") or "").split(".")[0].casefold()
    return bool(first) and first == who.name.split(".")[0].casefold()


def listed(value: dict[str, Any]) -> bool:
    return any(value.get(key) for key in ("since", "out", "unlinked"))


def refuses(value: dict[str, Any], who: Caller | None) -> bool:
    """Whether a device has to type the password, by the lists of ``shared_lists`` or ``lists`` with ``unlinked``."""
    if not listed(value) and not value.get("once"):
        return False
    if who is None:
        return True
    if who.here:
        return False
    if not who.node:  # Tailscale can't say who it is, or many phones share this address
        return True
    if any(_named(row, who) for row in value["out"]) or any(_unlinked_here(row, who) for row in value.get("unlinked") or ()):
        return True
    return bool(value["since"] or value.get("once")) and not any(row.get("node") == who.node for row in value["trusted"])


def _read(root: Path | str) -> dict[str, Any]:
    from .neyvia_devices import devices_for

    with devices_for(root).state() as state:
        return {**lists(state), "unlinked": _unlinked(state)}


def needs_password(root: Path | str, handler: Any, *, remember: float = 0.0) -> bool:
    """Whether this own device gets the password form. Nobody is looked up where every own device may come in."""
    value = _read(root)
    return (value["once"] or listed(value)) and refuses(value, caller(root, handler, remember=remember))


def trust_in(state: dict, node: object, *, typed: bool = False) -> None:
    """Inside the devices lock: this device opens without the password again. ``typed``: the password was typed there. A
    link made by hand is a yes to that link, and doesn't stand for the first password of ``once``."""
    if not node or "signIn" not in state:
        return
    value = lists(state)
    value["out"] = [row for row in value["out"] if row.get("node") != node]
    if value["since"] or value["once"] and typed:
        value["trusted"] = [row for row in value["trusted"] if row.get("node") != node] + [{"node": str(node), "at": _now()}]
    _save(state, value)


def trust(root: Path | str, who: Caller | None) -> None:
    """The owner's password was typed on this device. One that Tailscale can't name just now, or that shares its address
    with others, stays as it is: its new sign-in works, and it asks again after that one."""
    from .neyvia_devices import devices_for

    if who is None or who.here or not who.node:
        return
    with devices_for(root).state() as state:
        if "signIn" not in state:
            return
        value = lists(state)
        value["out"] = [row for row in value["out"] if not _named(row, who)]
        _save(state, value)
        trust_in(state, who.node, typed=True)


def _now() -> str:
    from .ui_command_bus import now

    return now()


def sign_out(root: Path | str, gone: Iterable[dict], *, everything: bool = False, acting: Caller | None = None,
             staying: Iterable[dict] = ()) -> None:
    """Remember the devices whose sign-ins end (``gone``: rows with ``node``, ``address`` and ``via``), before they end.

    ``everything``: from now on each own device needs the password, except ``acting``. The same happens when a sign-in that
    ends can't be tied to one phone, because an older phone entry didn't say which one it was; the devices of the sign-ins
    that stay (``staying``) are let in as before."""
    from .neyvia_devices import devices_for

    found: dict[tuple[str, str], dict] = {}
    asked: dict[str, str] = {}  # many older sign-ins have one address, and Tailscale may take seconds to say nothing
    unnamed = False
    for row in gone:
        address, node, via = _tailnet_address(row.get("address")), str(row.get("node") or ""), str(row.get("via") or "")
        if not node and not address:
            continue  # it didn't come over Tailscale, so it can't open Neyvia without the password anyway
        if _is_here(address, node):
            continue
        if not node and not via:
            if address not in asked:
                asked[address] = str(_who(address).get("node") or "")
            node = asked[address]
        found[node, "" if node else address] = {"node": node, "address": address, "at": _now(), "via": via}
    if not found and not everything:
        return
    with devices_for(root).state() as state:
        value, entries = lists(state), _entries(state)
        for row in found.values():
            via = row.pop("via")
            if row["node"] in entries or via and not row["node"]:
                unnamed = True
                continue
            value["out"] = [old for old in value["out"] if (old.get("node"), old.get("address")) != (row["node"], row["address"])
                            and not (row["node"] and old.get("node") == row["node"])] + [row]
            value["trusted"] = [old for old in value["trusted"] if not row["node"] or old.get("node") != row["node"]]
        if everything or unnamed:
            stay = [] if everything else [str(row.get("node") or "") for row in staying] + [old.get("node") for old in value["trusted"]]
            if acting and acting.node and not acting.here:
                stay.append(acting.node)
            if everything and acting and acting.node:  # another browser there was signed out too, but the device is in use
                value["out"] = [row for row in value["out"] if row.get("node") != acting.node]
            left = {row.get("node") for row in value["out"]}
            value["since"] = _now()
            value["trusted"] = [{"node": node, "at": _now()} for node in dict.fromkeys(stay) if node and node not in left]
        _save(state, value)


# -- everything else a device held ---------------------------------------------------------


def named(root: Path | str, rows: list[dict]) -> list[dict]:
    """These sign-ins with the device each one is of, also those from before Neyvia wrote that down: Tailscale says who has
    their address now. One that came through a phone entry then says so, because many phones share that address."""
    from .neyvia_devices import devices_for

    asked = {}
    for row in rows:
        address = "" if row.get("node") or row.get("via") else _tailnet_address(row.get("address"))
        if address and address not in asked and not _is_here(address):
            asked[address] = str(_who(address, 30.0).get("node") or "")
    if not asked:
        return rows
    with devices_for(root).state() as state:
        entries = _entries(state)
        shared = {str(address): str(peer["node"]) for peer in state["peers"].values() if peer.get("node") in entries
                  for address in peer.get("addresses") or ()}

    def name(row: dict) -> dict:
        address = "" if row.get("node") or row.get("via") else _tailnet_address(row.get("address"))
        node = asked.get(address, "")
        if node in entries or address in shared:
            return {**row, "via": node or shared[address]}
        return {**row, "node": node} if node else row
    return [name(row) for row in rows]


def same_device(row: dict, other: dict) -> bool:
    """Whether two sign-ins are of one device: by Tailscale's id, or by the address while one of them has no id. An address
    that a phone entry shares between phones says nothing."""
    if row.get("node") and other.get("node"):
        return row["node"] == other["node"]
    return bool(_tailnet_address(row.get("address"))) and row.get("address") == other.get("address") \
        and not row.get("via") and not other.get("via")


def end_with(backend: Any, gone: list[dict], *, handler: Any = None, everything: bool = False, owner: bool = False,
             record: bool = True) -> None:
    """What the devices of these sign-ins still hold ends first; the caller ends the sign-ins themselves right after.

    ``gone``: rows of WebAuthSessions.sessions(). ``everything``: the owner signs out every other device, also those whose
    sign-in had run out. ``owner``: the request is the owner's own (``handler``), so that device stays trusted."""
    root = backend.root
    ids = [str(row.get("id") or "") for row in gone]
    from .connected_media_tickets import revoke_sign_ins

    revoke_sign_ins(root, ids)
    staying = [row for row in backend.web_auth_sessions.sessions(getattr(backend, "username", None)) if row["id"] not in ids]
    if any(row.get("node") or _tailnet_address(row.get("address")) for row in gone):  # else nobody has to be looked up
        staying = named(root, staying)
    acting = caller(root, handler) if handler is not None else None
    # Another person's sign-ins end because their account changed. A phone the owner is signed in on too stays the owner's.
    name = str(getattr(backend, "username", None) or "").casefold()
    out = [row for row in gone if handler is None or str(row.get("username") or "").casefold() == name
           or not any(same_device(row, one) for one in staying)]
    if record:
        sign_out(root, out, everything=everything, acting=acting if owner else None, staying=staying)
    from .web_push_sign_ins import end_messages

    end_messages(root, gone, staying=staying, everything=everything)
    end_remote_control(root, out, everything=everything, acting=acting)


def sign_out_here(backend: Any, handler: Any, session: dict | None) -> None:
    """Sign out, chosen on the device itself: it asks for the password next time, also where it opened without one, and gets
    no more messages. The sign-in itself ends whatever happens here."""
    from .local_caller import from_browser
    from .neyvia_devices import same_owner

    try:
        identity = str((session or {}).get("sessionId") or "")
        device = caller(backend.root, handler)
        if device and not session and not same_owner(handler.headers):
            device = None
        if not device and not (identity and from_browser(handler.headers)):
            return  # a program on this PC, such as the desktop bridge, signs in and out for every call
        saved = next((row for row in backend.web_auth_sessions.sessions() if row["id"] == identity), {}) if identity else {}
        seen = {"node": device.node, "address": device.address, "via": device.via} if device else {}
        end_with(backend, [{**saved, "id": identity, **seen}])
    except (OSError, ValueError, sqlite3.Error):
        log.warning("The signed-out device could not be written down", exc_info=True)


def sign_out_everything(root: Path | str) -> None:
    """A new password for the owner that was set outside Neyvia's own page, such as from the command line."""
    from .web_push_sign_ins import end_messages

    sign_out(root, (), everything=True)
    end_messages(root, (), everything=True)


def environment_password(root: Path | str, password: str) -> None:
    """The owner's password comes from this PC's environment: another one than at the last start is a new password."""
    from .neyvia_devices import devices_for
    from .web_backend import _hash_record, _verify_password

    with devices_for(root).state() as state:
        value = state.get("signIn")
        known = value.get("environment") if isinstance(value, dict) else None
    if isinstance(known, dict) and _verify_password(password, known):
        return
    if known:
        sign_out_everything(root)
    record = _hash_record(password)
    with devices_for(root).state() as state:
        value = state.get("signIn")
        state["signIn"] = {**(value if isinstance(value, dict) else {}), "environment": record}


def end_remote_control(root: Path | str, gone: Iterable[dict], *, everything: bool = False, acting: Caller | None = None) -> None:
    """Stop the control of windows on this PC that these devices have right now."""
    from . import neyvia_remote

    service = neyvia_remote._SERVICES.get(str(Path(root).resolve()))
    if service is None:
        return
    gone = list(gone)
    nodes = {str(row["node"]) for row in gone if row.get("node")}
    addresses = {str(row["address"]) for row in gone if row.get("address") and not row.get("node")}
    for grant in list(service.grants.values()):
        address = str(grant.get("address") or "")
        if grant["status"] == "stopped" or not address:
            continue
        if everything:
            ends = not (acting and address in (acting.address, *acting.addresses))
        else:
            ends = address in addresses or bool(nodes) and (_who(address).get("node") or "") in nodes | {""}
        if ends:
            service.stop(grant, "signed_out")


def link_waits(state: dict, peer: dict, node: object = "") -> bool:
    """Whether a linked PC was signed out here: its link gets nothing until the password was typed there, or it was linked
    again by hand. A phone entry isn't a device of its own; the phones behind it are asked one by one."""
    value = lists(state)
    if peer.get("role") == "phone-entry" or not listed(value):
        return False
    node = str(peer.get("node") or node or "")
    if any(row["node"] == node if row.get("node") else row.get("address") in (peer.get("addresses") or ()) for row in value["out"]):
        return True
    # Somebody else's PC, linked with a code, never opened this Neyvia without the password.
    own = bool(peer.get("network") or peer.get("sameOwner"))
    return own and bool(value["since"]) and not any(node and row.get("node") == node for row in value["trusted"])


def link_state(state: dict, peer: dict) -> bool | str:
    """The same for a request over that link; "ask" when Tailscale has to say first which device an own PC is."""
    if link_waits(state, peer):
        return True if peer.get("node") else "ask"
    unnamed = not peer.get("node") and peer.get("role") != "phone-entry" and (peer.get("network") or peer.get("sameOwner"))
    return "ask" if unnamed and listed(lists(state)) else False


def was_signed_out(root: Path | str, handler: Any) -> bool:
    """Whether this very device was signed out or unlinked. One that only came later than Sign out everywhere else isn't
    meant: an invitation made for it since is this person's own yes."""
    value = {**_read(root), "since": "", "once": False, "trusted": []}
    return listed(value) and refuses(value, caller(root, handler))


def holds_nothing(backend: Any, handler: Any) -> bool:
    """For an address that carries its own key (a preview, an app's page, a download): whether the device that asks was signed
    out and has no sign-in left. Without this, such an address would go on working there."""
    from .neyvia_devices import serve_caller

    if not serve_caller(str((getattr(handler, "client_address", None) or ("",))[0] or ""), handler.headers):
        return False
    value = {**_read(backend.root), "once": False}  # a device that only never typed the password wasn't signed out
    if not listed(value):
        return False
    who = caller(backend.root, handler, remember=30.0)
    if not refuses(value, who):
        return False
    if not who.node and who.via:
        return True  # many phones come from this address
    return not any(who.node and row["node"] == who.node or row["address"] == who.address
                   for row in backend.web_auth_sessions.sessions())

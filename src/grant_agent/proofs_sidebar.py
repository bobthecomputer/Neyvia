"""Contracts for the sidebar (plan 37 B8): the chat list's own reads, Sort into subject folders (preview, confirm, undo),
the honest answer when the sorting model is missing, and Tidy into Fallen leaves with its undo and cleanup rules.

Every case runs the real sidebar code (neyvia_sidebar, neyvia_sidebar_projection, neyvia_sidebar_cleanup) on a scratch
state root, against a real ConnectedBroker whose one adapter serves fixture chats (prompts and ages chosen here); no
live chat is read. Each manual check is proven on the real result of its goal and shown to fail on results that miss it
(manual_check_proof.require); the grounded Tidy effect check (cl/sidebar_tidy_effects) is proven the same way.

The sorting model (sentence-transformers/all-MiniLM-L6-v2, 91 MB, pinned) is not downloaded by a self-check. When it is
installed (scripts/setup_t7_embeddings.py) the sort case uses it; otherwise it uses FIXTURE_ENCODER, a deterministic
word-hash encoder that stands in for the model's vectors only, and the receipt says which ran. The missing-model case
always runs the real encoder against an empty model folder and a closed loopback mirror, so nothing leaves the PC.
"""
from __future__ import annotations

import contextlib
import hashlib
import math
import os
import re
import tempfile
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

CONTRACTS = ("sidebar.state.observed", "sidebar.sort.preview-confirm-undo", "sidebar.sort.model-missing",
             "sidebar.tidy.archive-undo", "sidebar.policy.saved")
FIXTURE_ENCODER = "fixture-word-hash-v1"
DAY = 86400


def _require(condition, contract, detail):
    if not condition:
        raise ValueError(f"Contract {contract}: {detail}")


def _iso(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


# ---- fixture chats ------------------------------------------------------------------------------------------------

def _transport_class():
    from .proofs_local_session_fixture import LocalTransport

    class FixtureTransport(LocalTransport):
        """Serves chats with real user prompts and ages; reads return their transcript items."""
        def __init__(self, root):
            super().__init__(root, app="codex")
            self.items = {}

        def add(self, title, prompt, *, age_days=0.0):
            from .connected_sessions.model import Capabilities, SessionSummary
            from .connected_sessions.registry import make_session_id
            from .external_chat_inventory import _host
            identity = make_session_id("codex", _host()["deviceId"], uuid.uuid4().hex)
            stamp = _iso(age_days * DAY)
            self.sessions[identity] = SessionSummary(id=identity, app="codex", title=title, updated_at=stamp, created_at=stamp,
                                                     status="completed", capabilities=Capabilities(continue_session=True))
            self.items[identity] = [("user", prompt), ("assistant", "Here is what I found.")]
            return identity

        def read(self, identity, **kwargs):
            from .connected_sessions.model import ContextUsage, Item, ItemsPage
            rows = [Item(id=f"{kind}-{n}", seq=n + 1, kind=kind, at=self.sessions[identity].updated_at, data={"text": text})
                    for n, (kind, text) in enumerate(self.items[identity])]
            return ItemsPage(self.sessions[identity], rows, ContextUsage())

    return FixtureTransport


CHATS = (
    ("Lunar geology", "What minerals are found in lunar basalt samples?", 10),
    ("Moon rocks", "How do lunar basalt samples reveal Moon geology?", 10),
    ("Tax forms", "Which receipts do I keep for the annual tax return paperwork?", 0.1),
)


def install_fixture(service, root, chats=CHATS):
    """Point the service's broker at fixture chats; returns their ids in CHATS order."""
    from .connected_sessions.broker import ConnectedBroker
    transport = _transport_class()(root)
    ids = [transport.add(title, prompt, age_days=age) for title, prompt, age in chats]
    broker = ConnectedBroker(root, adapters={"codex": transport}, load_defaults=False, autostart=False)
    service.broker = lambda: broker
    return ids, broker, transport


# ---- the sorting model -------------------------------------------------------------------------------------------

def real_model_installed():
    from .sidebar_model_assets import model_path, validate
    try:
        validate(model_path())
        return True
    except Exception:  # noqa: BLE001 - absent or changed bytes: the real model is not usable here
        return False


def _hashed_vector(text, size=256):
    words = [w for w in re.findall(r"[a-z]{3,}", text.lower()) if w not in {"the", "and", "for", "what", "how", "which", "are", "found"}]
    vector = [0.0] * size
    for word in words:
        vector[int(hashlib.sha256(word.encode()).hexdigest(), 16) % size] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


@contextlib.contextmanager
def fixture_encoder():
    """Stand in for the model's vectors (only) while a sort runs; everything else is the real sidebar code."""
    from . import neyvia_sidebar_semantics as semantics
    identity = hashlib.sha256(FIXTURE_ENCODER.encode()).hexdigest()
    original = semantics.encode, semantics.source_identity
    semantics.source_identity = lambda: (Path("fixture"), {"id": FIXTURE_ENCODER}, identity)
    semantics.encode = lambda service, texts: ([_hashed_vector(t) for t in texts],
                                               {"id": FIXTURE_ENCODER, "revision": "1", "device": "cpu", "sourceDigest": identity})
    try:
        yield FIXTURE_ENCODER
    finally:
        semantics.encode, semantics.source_identity = original


@contextlib.contextmanager
def sorting_model():
    if real_model_installed():
        yield "sentence-transformers/all-MiniLM-L6-v2"
    else:
        with fixture_encoder() as name:
            yield name


@contextlib.contextmanager
def _missing_model(root):
    """The real encoder with no model on disk and a loopback mirror nobody listens on: it must fail closed."""
    from .proof_ports import proof_port
    port = proof_port(48495)
    saved = {key: os.environ.get(key) for key in ("NEYVIA_SIDEBAR_EMBEDDING_MODEL", "NEYVIA_SIDEBAR_ASSET_BASE_URL")}
    os.environ["NEYVIA_SIDEBAR_EMBEDDING_MODEL"] = str(Path(root) / "no-model")
    os.environ["NEYVIA_SIDEBAR_ASSET_BASE_URL"] = f"http://127.0.0.1:{port}"
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


# ---- cases ---------------------------------------------------------------------------------------------------------

def check_state(service, ids, receipts):
    from .manual_check_proof import require
    state = service.call("sidebar.state", {"ids": ids})
    _require(state.get("ok") is True and state["errors"] == [] and [row["id"] for row in state["sessions"]] == ids,
             "sidebar.state.observed", f"state did not observe every fixture chat: {state.get('errors')}")
    _require(all(row["sidebar"].get("kind") in {"images", "quick", "other"} for row in state["sessions"]),
             "sidebar.state.observed", "a chat has no kind")
    quick = [row["sidebar"]["kind"] for row in state["sessions"]]
    _require(quick == ["quick"] * len(ids), "sidebar.state.observed", f"fully read one-prompt chats are Quick: {quick}")
    unreadable = service.call("sidebar.state", {"ids": ids + ["external:codex:missing:none"]})
    _require(unreadable["errors"], "sidebar.state.observed", "an unreadable chat was not reported")
    receipts.append(require("sidebar", "overview", "observed", state, inputs={"ids": ids}, tool="neyvia.sidebar.state",
                            args={"ids": ids}, misses=[unreadable, {**state, "sessions": []}, {**state, "ok": False}]))


def _manual_run(service, procedure, inputs):
    from . import neyvia_manuals
    from .native_tools import NativeToolRegistry
    registry = NativeToolRegistry(service.bus.root)

    def dispatch(tool, args, action_id=""):
        _require(tool.startswith("neyvia.sidebar."), "sidebar.sort.preview-confirm-undo", "out-of-area step " + tool)
        return service.call(tool[len("neyvia."):], args)

    return neyvia_manuals.call(service, "manual.run", {"id": "sidebar", "procedure": procedure, "inputs": inputs},
                               dispatcher=dispatch, registry=registry)


def check_sort(service, ids, receipts, encoder):
    from .manual_check_proof import require
    contract = "sidebar.sort.preview-confirm-undo"
    related, other = ids[:2], ids[2]
    before = service.bus.get("sessions", {})
    preview = service.call("sidebar.preview", {"ids": ids})
    _require(preview.get("status") == "preview" and service.bus.get("sessions", {}) == before, contract, "preview moved something")
    group = next((g for g in preview["groups"] if set(g["ids"]) == set(related)), None)
    _require(group is not None and all(other not in g["ids"] for g in preview["groups"]), contract,
             f"the two lunar chats were not grouped apart from the tax chat: {preview['groups']}")
    _require(group["name"] == "Lunar basalt samples", contract, f"group named {group['name']!r}, not from the shared prompt words")
    saved = service.call("sidebar.receipt", {"previewId": preview["previewId"]})
    receipts.append(require("sidebar", "overview", "preview-saved", saved, results={"preview": preview}, tool="neyvia.sidebar.receipt",
                            misses=[{**saved, "status": "completed", "receipt": {"status": "completed"}}, {**saved, "groups": []}]))

    confirmed = _manual_run(service, "confirm-preview", {"previewId": preview["previewId"]})
    _require(confirmed.get("status") == "completed" and all(row["passed"] for row in confirmed["checks"]), contract,
             f"confirm-preview did not complete with its checks: {confirmed.get('error') or confirmed.get('checks')}")
    receipt = service.call("sidebar.receipt", {"previewId": preview["previewId"]})["receipt"]
    _require(set(receipt["moved"]) == set(related) and receipt["conflicts"] == [], contract, "confirm moved the wrong chats")
    filed = service.call("sidebar.state", {"ids": receipt["moved"]})
    target = group["target"]["id"]
    _require(all(row.get("projectOverride", {}).get("id") == target for row in filed["sessions"]), contract, "moved chats are not in the new folder")
    _require("project" not in service.bus.get("sessions", {}).get(other, {}), contract, "the unrelated chat was moved")
    record = service.call("sidebar.receipt", {"previewId": preview["previewId"]})
    receipts.append(require("sidebar", "overview", "confirmed", record, inputs={"previewId": preview["previewId"]},
                            tool="neyvia.sidebar.receipt", misses=[saved]))
    receipts.append(require("sidebar", "overview", "sort-record", record, inputs={"previewId": preview["previewId"]}, tool="neyvia.sidebar.receipt",
                            misses=[{**record, "previewId": "another"}, {**record, "kind": "undo"}, {**record, "groups": []}]))
    receipts.append(require("sidebar", "overview", "filed", filed, results={"receipt": receipt}, tool="neyvia.sidebar.state",
                            misses=[{**filed, "sessions": [{k: v for k, v in row.items() if k != "projectOverride"} for row in filed["sessions"]]}]))

    replay = service.call("sidebar.confirm", {"previewId": preview["previewId"], "confirmed": True})
    _require(replay.get("replayed") is True and replay["undoId"] == receipt["undoId"], contract, "a retried confirm did not replay its receipt")

    undone = _manual_run(service, "undo-grouping", {"undoId": receipt["undoId"]})
    _require(undone.get("status") == "completed" and all(row["passed"] for row in undone["checks"]), contract,
             f"undo-grouping did not complete with its checks: {undone.get('error') or undone.get('checks')}")
    _require(service.bus.get("sessions", {}) == before, contract, "undo did not restore the exact prior assignments")
    back = service.call("sidebar.receipt", {"undoId": receipt["undoId"]})
    receipts.append(require("sidebar", "overview", "restored", back, inputs={"undoId": receipt["undoId"]}, tool="neyvia.sidebar.receipt",
                            misses=[{**back, "status": "not_undone", "receipt": None},
                                    {**back, "receipt": {**back["receipt"], "conflicts": [{"id": related[0], "reason": "assignment_changed"}]}}]))
    after = service.call("sidebar.state", {"ids": back["receipt"]["restored"]})
    receipts.append(require("sidebar", "overview", "unfiled", after, results={"receipt": back["receipt"]}, tool="neyvia.sidebar.state",
                            misses=[filed]))
    return {"encoder": encoder, "group": group["name"], "moved": len(receipt["moved"])}


def check_model_missing(service, ids, root):
    contract = "sidebar.sort.model-missing"
    from .neyvia_sidebar_semantics import _models
    _models.clear()
    before = service.bus.get("sessions", {})
    with _missing_model(root):
        result = service.call("sidebar.preview", {"ids": ids})
    _require(result.get("ok") is False and result.get("status") == "model_unavailable" and result.get("error"), contract,
             f"a missing model did not say so: {result}")
    _require(service.bus.get("sessions", {}) == before, contract, "a failed preview moved chats")
    with service.bus.connect() as db:
        saved = db.execute("SELECT COUNT(*) FROM state WHERE key LIKE 'sidebar:preview:%'").fetchone()[0]
    return {"status": result["status"], "previewsSavedTotal": saved}


def check_policy(service, receipts):
    from .manual_check_proof import require
    contract = "sidebar.policy.saved"
    before = service.call("sidebar.policy", {})
    receipts.append(require("sidebar", "overview", "policy-read", before, tool="neyvia.sidebar.policy",
                            misses=[{**before, "policy": {k: v for k, v in before["policy"].items() if k != "autoArchive"}}]))
    rules = {"noFolderDays": 3, "projectDays": 45, "tidyThreshold": 25, "autoArchive": False}
    saved = service.call("sidebar.policy", {"policy": rules})
    fresh = service.call("sidebar.policy", {})
    from .neyvia_settings import get
    _require(saved.get("ok") and fresh["policy"] == rules and get(service)["settings"]["cleanup"] == rules, contract,
             "Settings and the sidebar read different cleanup rules")
    receipts.append(require("sidebar", "overview", "policy-saved", fresh, inputs=rules, tool="neyvia.sidebar.policy", misses=[before]))
    try:
        service.call("sidebar.policy", {"policy": {**rules, "noFolderDays": 0}})
    except ValueError:
        pass
    else:
        raise ValueError(f"Contract {contract}: a 0-day rule was accepted")
    _require(service.call("sidebar.policy", {})["policy"] == rules, contract, "a refused rule changed the saved rules")


def check_tidy(service, ids, receipts, root):
    from .manual_check_proof import require
    from .cl.sidebar_tidy_effects import _verify
    contract = "sidebar.tidy.archive-undo"
    old, young = ids[:2], ids[2]
    pinned = old[1]
    service.bus.update("sessions", {pinned: {"pinned": True}})
    protocol = SimpleNamespace(gateway=SimpleNamespace(root=Path(root)))

    preview = service.call("sidebar.tidy", {"dryRun": True})
    _require(preview["status"] == "preview" and preview["candidates"] == [old[0]] and preview["archived"] == [] and
             {row["id"]: row["reason"] for row in preview["protected"]} == {pinned: "pinned"} and young not in preview["candidates"],
             contract, f"tidy preview picked the wrong chats: {preview}")
    receipts.append(require("sidebar", "overview", "tidy-previewed", service.call("sidebar.tidy", {"dryRun": True}), tool="neyvia.sidebar.tidy",
                            args={"dryRun": True}, misses=[{**preview, "status": "completed", "dryRun": False, "archived": [old[0]]}]))

    rules_before = service.call("sidebar.policy", {})
    state_before = service.call("sidebar.state", {"ids": [old[0]]})
    snapshot = {"sessions": service.bus.get("sessions", {}), "last": service.bus.get("cleanupLastArchive")}
    done = service.call("sidebar.tidy", {"confirmed": True})
    _require(done["status"] == "completed" and done["archived"] == [old[0]], contract, f"tidy archived {done.get('archived')}")
    _require(_verify(protocol, {"confirmed": True}, done, snapshot), contract, "the grounded tidy effect check failed on the real tidy")
    _require(not _verify(protocol, {"confirmed": True}, {**done, "archived": [old[0], young]}, snapshot), contract,
             "the grounded tidy effect check passed a tidy that claims an extra chat")
    receipts.append(require("sidebar", "overview", "tidied", service.call("sidebar.policy", {}), results={"tidied": done},
                            tool="neyvia.sidebar.policy", misses=[rules_before]))
    hidden = service.call("sidebar.state", {"ids": done["archived"]})
    receipts.append(require("sidebar", "overview", "tidied-hidden", hidden, results={"tidied": done}, tool="neyvia.sidebar.state",
                            misses=[state_before]))
    _require(service.bus.get("sessions", {}).get(pinned, {}).get("archived") is not True, contract, "the pinned chat was archived")

    after_tidy = service.call("sidebar.policy", {})
    snapshot = {"sessions": service.bus.get("sessions", {}), "last": service.bus.get("cleanupLastArchive")}
    back = service.call("sidebar.tidy", {"undoLast": True})
    _require(back["status"] == "restored" and back["restored"] == [old[0]], contract, f"undo restored {back.get('restored')}")
    _require(_verify(protocol, {"undoLast": True}, back, snapshot), contract, "the grounded undo effect check failed on the real undo")
    receipts.append(require("sidebar", "overview", "tidy-undone", service.call("sidebar.policy", {}), tool="neyvia.sidebar.policy",
                            misses=[after_tidy]))
    receipts.append(require("sidebar", "overview", "tidy-back", service.call("sidebar.state", {"ids": back["restored"]}),
                            results={"undone": back}, tool="neyvia.sidebar.state", misses=[hidden]))
    return {"archived": done["archived"], "protected": [row["reason"] for row in done["protected"]]}


def self_check(scratch=None):
    from .contract_gate import wants
    from .neyvia_workspace_tools import WorkspaceTools
    started = time.perf_counter()
    base = Path(scratch or tempfile.mkdtemp(prefix="sidebar-proof-")).resolve()
    base.mkdir(parents=True, exist_ok=True)
    cases, receipts = [], []

    def run(identity, contracts, action):
        if not wants(contracts):
            return
        root = Path(tempfile.mkdtemp(prefix="sb-", dir=base))
        service = WorkspaceTools(root)
        row = {"id": identity, "contracts": contracts, "ok": False}
        cases.append(row)
        try:
            ids, _, _ = install_fixture(service, root)
            row["observed"] = action(service, ids, root)
            row["ok"] = True
        except Exception as error:  # noqa: BLE001 - the case records its failure; the area fails below
            row["error"] = str(error)[:600]
        finally:
            service.close()

    def sort(service, ids, root):
        with sorting_model() as encoder:
            return check_sort(service, ids, receipts, encoder)

    def tidy(service, ids, root):
        check_policy(service, receipts)
        service.call("sidebar.policy", {"policy": {"noFolderDays": 7, "projectDays": 30, "tidyThreshold": 30, "autoArchive": False}})
        return check_tidy(service, ids, receipts, root)

    run("state_reads_every_chat_and_reports_unreadable_ones", ["sidebar.state.observed"],
        lambda service, ids, root: check_state(service, ids, receipts))
    run("sort_preview_confirm_undo_through_the_manual", ["sidebar.sort.preview-confirm-undo"], sort)
    run("sort_without_the_model_says_so_and_moves_nothing", ["sidebar.sort.model-missing"], check_model_missing)
    run("tidy_archives_stale_unpinned_chats_and_undo_puts_them_back", ["sidebar.tidy.archive-undo", "sidebar.policy.saved"], tidy)
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "contracts": list(CONTRACTS), "cases": cases,
            "manualChecks": receipts, "realModel": real_model_installed(),
            "durationMs": round((time.perf_counter() - started) * 1000), "scratchRoot": str(base)}

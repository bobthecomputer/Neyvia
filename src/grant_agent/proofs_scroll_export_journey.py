"""Outcome contracts for Scroll pack export, single-use phone delivery, and the Scroll Study manual's own checks."""
from __future__ import annotations

from .runs_root import p22
import copy
import hashlib
import io
import json
import re
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

CONTRACTS = ("p22.scroll.reviewed-export-singleuse-outcome", "p22.scroll.manual-checks-hold")
MANUAL = "scroll-generator"
MANUAL_CHECKS = ("imported", "archive-on-disk", "one-download-link", "pack-shown", "receipt-read", "honest-costs",
                 "card-approved", "card-dropped", "chapter-approved", "review-saved", "cards-to-review",
                 "job-started", "completed")


def require(condition: bool, detail: str, contract: str = CONTRACTS[0]) -> None:
    if not condition:
        raise ValueError(f"Contract {contract}: {detail}")


def _manual_check(rows, key, observed, misses, **context):
    """The Scroll Study manual's own check must pass on the real result and fail on each real miss."""
    from .manual_check_proof import require as check_holds

    try:
        rows.append(check_holds(MANUAL, "overview", key, observed, misses=misses, **context))
    except AssertionError as error:
        raise ValueError(f"Contract {CONTRACTS[1]}: {error}") from error


class _Response:
    """Small response sink for the production download handler."""

    protocol_version = "HTTP/1.1"

    def __init__(self):
        self.status = None
        self.headers = {}
        self.wfile = io.BytesIO()

    def send_response(self, status, message=None):
        self.status = status

    def send_header(self, name, value):
        self.headers[name.lower()] = value

    def end_headers(self):
        pass


def _download(root: Path, url: str) -> _Response:
    from .neyvia_scroll import download

    response = _Response()
    download(root, response, urlsplit(url))
    return response


def _svg_has_qr_geometry(value: object) -> bool:
    return isinstance(value, str) and bool(
        re.search(r"<svg\b", value, re.I)
        and re.search(r"<path\b[^>]*\bd=['\"][^'\"]{8,}['\"]", value, re.I)
    )


def self_check(root=None):
    """Exercise production Scroll import, review, export, send and download semantics."""
    from .contract_gate import wants

    started = time.perf_counter()
    if not wants(CONTRACTS):
        return {"ok": True, "contracts": [], "cases": [], "durationMs": 0}

    supplied = Path(root).expanduser().resolve() if root else (p22() / "scroll-export-journey").resolve()
    allowed = (p22().resolve(),)
    require(any(supplied.is_relative_to(parent) for parent in allowed),
            "scratch root must stay under the runs folder")
    run_root = supplied / uuid.uuid4().hex
    run_root.mkdir(parents=True, exist_ok=False)
    note = run_root / "naïve résumé Δ.md"
    note_text = "# Café and 東京\n\nA reviewed pack keeps naïve résumé and 東京 exact through export.\n"
    note.write_text(note_text, encoding="utf-8", newline="")
    pack_id = "p22-scroll-export-" + uuid.uuid4().hex[:12]

    from .neyvia_scroll import call, canonical, load, now, save, store
    from .scroll_pack import read_scrollpack

    def safe_path(value):
        resolved = Path(value).resolve()
        if resolved != note.resolve():
            raise ValueError("The Scroll proof accepts only its own Unicode note")
        return resolved

    service = SimpleNamespace(bus=SimpleNamespace(root=run_root), safe_path=safe_path)
    checks = []
    before_import = call(service, "scroll.state", {})
    imported = call(service, "scroll.import", {
        "paths": [str(note)], "packId": pack_id, "title": "Café Δ", "subject": "notes",
    })
    require(imported.get("ok") is True and imported["pack"]["meta"]["id"] == pack_id,
            "production import must create the requested pack from the Unicode note")
    # import-note: the pack lists the note's on-disk sha256 (what workspace.read returns for the same bytes).
    note_read = {"sha256": hashlib.sha256(note.read_bytes()).hexdigest()}
    after_import = call(service, "scroll.state", {"pack": pack_id})
    wrong_hash = copy.deepcopy(after_import)
    for pack in wrong_hash["packs"]:
        for source in pack["sources"]:
            source["sha256"] = "0" * 64
    _manual_check(checks, "imported", after_import, [before_import, wrong_hash],
                  inputs={"packId": pack_id, "path": str(note)}, results={"note": note_read})

    row = load(run_root, pack_id)
    sources = row["sources"]["records"]
    require(len(sources) == 1, "the imported pack must retain its single source record")
    source_id = sources[0]["id"]
    concept_id = "unicode-exactness"
    card_id = concept_id + ".fact.01"
    row["value"]["generation"]["run"] = "p22-export-contract"
    row["value"]["concepts"] = [{
        "id": concept_id, "name": "Unicode archive fidelity", "chapter": "unicode-records",
        "subject": "notes", "prereqs": [], "kind": "fact",
        "definition": "UTF-8 archive members preserve the original Unicode source text.",
    }]
    row["value"]["cards"] = [{
        "id": card_id, "type": "fact", "subject": "notes", "chapter": "unicode-records",
        "concepts": {"teaches": [concept_id], "requires": [], "tests": []},
        "body": "The archive must retain café, naïve résumé, and 東京 exactly.",
        "difficulty": 0.2, "seconds": 20, "lang": "en",
        "source": {"doc": source_id, "span": [0, len(note_text)]},
        "provenance": {"stage": "contract-fixture", "tier": "script", "runId": "p22-export-contract"},
    }]
    row["review"] = {}
    save(run_root, row)

    reviewed = call(service, "scroll.review", {
        "pack": pack_id, "decisions": [{"cardId": card_id, "action": "approve"}],
    })
    require(reviewed.get("ok") is True and
            reviewed["active"]["review"]["chapters"][0]["cards"][0]["status"] == "approved",
            "the real review operation must persist this card as approved")

    exported = call(service, "scroll.pack", {"pack": pack_id})
    require(exported.get("ok") is True and exported.get("bytes", 0) > 0 and
            re.fullmatch(r"[a-f0-9]{64}", exported.get("sha256", "")) is not None,
            "approved export must return a nonempty archive and SHA-256")
    archive_path = Path(exported["path"]).resolve()
    require(archive_path.is_relative_to(run_root.resolve()) and archive_path.suffix == ".scrollpack",
            "export must remain inside the owned workspace scratch root")
    archive_bytes = archive_path.read_bytes()
    require(len(archive_bytes) == exported["bytes"] and
            hashlib.sha256(archive_bytes).hexdigest() == exported["sha256"],
            "export receipt size and digest must match the saved archive bytes")
    unpacked, unpacked_sources = read_scrollpack(archive_path)
    require(unpacked["meta"]["title"] == "Café Δ" and
            unpacked["cards"] == row["value"]["cards"] and
            unpacked["concepts"] == row["value"]["concepts"] and
            unpacked_sources == row["sources"]["source_texts"] and
            next(iter(unpacked_sources.values())) == note_text,
            "archive readback must preserve reviewed semantics and exact Unicode source text")
    # export-pack: the receipt re-hashes the archive from disk, so bytes changed on disk are a miss.
    shipped = call(service, "scroll.receipt", {"pack": pack_id})
    archive_path.write_bytes(archive_bytes[:-1] + bytes([archive_bytes[-1] ^ 0xFF]))
    try:
        tampered = call(service, "scroll.receipt", {"pack": pack_id})
    finally:
        archive_path.write_bytes(archive_bytes)
    require(hashlib.sha256(archive_path.read_bytes()).hexdigest() == exported["sha256"],
            "the tamper probe must restore the exported archive bytes", CONTRACTS[1])
    _manual_check(checks, "archive-on-disk", shipped, [tampered], inputs={"pack": pack_id}, results={"result": exported})

    try:
        call(service, "scroll.send", {"pack": pack_id})
        raise AssertionError("send must refuse while no other device may reach this computer")
    except ValueError as refused:
        require("Let them reach it" in str(refused), "the refusal must say what the person can switch on")
    devices = run_root / ".neyvia" / "devices"
    devices.mkdir(parents=True, exist_ok=True)
    (devices / "peers.json").write_text(json.dumps({"reachable": True, "url": "https://p22.example.ts.net:8443"}), encoding="utf-8")
    delivery = call(service, "scroll.send", {"pack": pack_id})

    require(delivery.get("ok") is True and delivery.get("downloads") == 1 and
            isinstance(delivery.get("expires"), (int, float)) and delivery["expires"] > time.time(),
            "send must issue one unexpired download capability")
    require(urlsplit(delivery.get("url", "")).path.startswith("/api/ui/scroll/download/"),
            "send must return the production download route")
    require(_svg_has_qr_geometry(delivery.get("qrSvg")),
            "send must return SVG with actual QR path geometry (no decode claim)")

    token = urlsplit(delivery["url"]).path.rsplit("/", 1)[-1]
    with store(run_root) as (db, _):
        link = db.execute("SELECT expires,consumed FROM links WHERE token=?", (token,)).fetchone()
    require(link is not None and link["consumed"] == 0 and link["expires"] > time.time(),
            "send must persist one unconsumed, unexpired capability")
    original_expiry = link["expires"]
    unused_link = call(service, "scroll.receipt", {"pack": pack_id})
    with store(run_root) as (db, _):
        changed = db.execute("UPDATE links SET expires=0 WHERE token=? AND consumed=0", (token,)).rowcount
    require(changed == 1, "expiry case must change only its own scratch capability")
    expired_link = call(service, "scroll.receipt", {"pack": pack_id})
    expired = _download(run_root, delivery["url"])
    require(expired.status == 410 and b"expired" in expired.wfile.getvalue(),
            "an expired capability must refuse delivery with 410")
    with store(run_root) as (db, _):
        changed = db.execute("UPDATE links SET expires=? WHERE token=? AND consumed=0 AND expires=0",
                             (original_expiry, token)).rowcount
    require(changed == 1, "expiry probe must leave the issued capability unconsumed and restore its expiry")

    success = _download(run_root, delivery["url"])
    require(success.status == 200 and success.headers.get("content-type") == "application/zip" and
            success.wfile.getvalue() == archive_bytes,
            "first download must return the exact exported archive payload")
    used_link = call(service, "scroll.receipt", {"pack": pack_id})
    repeated = _download(run_root, delivery["url"])
    require(repeated.status == 410 and b"already downloaded" in repeated.wfile.getvalue(),
            "the same capability must refuse a second download with 410")
    # send-pack: the link is unused with one download left; the same link once expired or once used is a miss.
    _manual_check(checks, "one-download-link", unused_link, [expired_link, used_link],
                  inputs={"pack": pack_id}, results={"link": delivery})

    # see-pack, what-left, costs on this pack; a second pack is the miss for the pack-bound checks.
    second_id = pack_id + "-review"
    call(service, "scroll.import", {"paths": [str(note)], "packId": second_id, "title": "Review Δ", "subject": "notes"})
    shown = call(service, "scroll.state", {"pack": pack_id})
    other_shown = call(service, "scroll.state", {"pack": second_id})
    _manual_check(checks, "pack-shown", shown, [other_shown], inputs={"pack": pack_id})
    left = call(service, "scroll.receipt", {"pack": pack_id})
    other_left = call(service, "scroll.receipt", {"pack": second_id})
    _manual_check(checks, "receipt-read", left, [other_left, {"ok": False, "error": "Unknown study pack"}],
                  inputs={"pack": pack_id})
    costs = call(service, "scroll.stats", {"pack": pack_id})
    priced_unknown = {**copy.deepcopy(costs), "unknownPriceOrUsageModels": ["gpt-6-luna"],
                      "totalUsd": costs.get("totalUsd") if isinstance(costs.get("totalUsd"), (int, float)) else 0.0}
    _manual_check(checks, "honest-costs", costs, [priced_unknown], inputs={"pack": pack_id})

    # approve-card, drop-card, approve-chapter, review-cards and cards-to-review on a two-chapter pack.
    review_run = "p22-scroll-review-run"
    second = load(run_root, second_id)
    second_source = second["sources"]["records"][0]["id"]
    second["value"]["generation"]["run"] = review_run
    second["value"]["concepts"] = [
        {"id": "exact-text", "name": "Exact text", "chapter": "exactness", "subject": "notes", "prereqs": [],
         "kind": "fact", "definition": "The pack keeps naïve résumé exact."},
        {"id": "place-names", "name": "Place names", "chapter": "places", "subject": "notes", "prereqs": ["exact-text"],
         "kind": "fact", "definition": "The pack keeps 東京 exact."},
    ]
    def fixture_card(card, concept, chapter, body):
        return {"id": card, "type": "fact", "subject": "notes", "chapter": chapter,
                "concepts": {"teaches": [concept], "requires": [], "tests": []}, "body": body,
                "difficulty": 0.2, "seconds": 20, "lang": "en", "source": {"doc": second_source, "span": [0, len(note_text)]},
                "provenance": {"stage": "contract-fixture", "tier": "script", "runId": review_run}}
    keep, cut, other = "exact-text.fact.01", "exact-text.fact.02", "place-names.fact.01"
    second["value"]["cards"] = [fixture_card(keep, "exact-text", "exactness", "The pack keeps naïve résumé exact."),
                                fixture_card(cut, "exact-text", "exactness", "The pack keeps café exact."),
                                fixture_card(other, "place-names", "places", "The pack keeps 東京 exact.")]
    second["review"] = {}
    save(run_root, second)
    waiting = call(service, "scroll.state", {"pack": second_id})
    approved = call(service, "scroll.review", {"pack": second_id, "decisions": [{"cardId": keep, "action": "approve"}]})
    one_approved = call(service, "scroll.state", {"pack": second_id})
    _manual_check(checks, "card-approved", one_approved, [waiting], inputs={"pack": second_id, "cardId": keep},
                  results={"result": approved})
    dropped = call(service, "scroll.review", {"pack": second_id, "decisions": [{"cardId": cut, "action": "drop"}]})
    one_dropped = call(service, "scroll.state", {"pack": second_id})
    _manual_check(checks, "card-dropped", one_dropped, [one_approved, waiting], inputs={"pack": second_id, "cardId": cut},
                  results={"result": dropped})
    chapter_done = call(service, "scroll.review", {"pack": second_id, "chapter": "places", "action": "approve"})
    all_reviewed = call(service, "scroll.state", {"pack": second_id})
    _manual_check(checks, "chapter-approved", all_reviewed, [one_dropped], inputs={"pack": second_id, "chapter": "places"},
                  results={"result": chapter_done})
    _manual_check(checks, "review-saved", all_reviewed, [one_dropped], inputs={"pack": second_id},
                  results={"result": chapter_done})
    _manual_check(checks, "cards-to-review", waiting, [all_reviewed],
                  inputs={"pack": second_id, "requestId": review_run})
    require(all(card["status"] in {"approved", "dropped"} for chapter in all_reviewed["active"]["review"]["chapters"]
                for card in chapter["cards"]) and
            {card["id"]: card["status"] for chapter in all_reviewed["active"]["review"]["chapters"] for card in chapter["cards"]}
            == {keep: "approved", cut: "dropped", other: "approved"},
            "approve-card, drop-card and approve-chapter must persist exactly their own decisions", CONTRACTS[1])

    # generate-cards: a real generate starts a real worker; a scope with no concept fails it before any model call.
    request_id = "p22-scroll-job-" + uuid.uuid4().hex[:8]
    begun = call(service, "scroll.generate", {"pack": pack_id, "requestId": request_id,
                                              "scope": {"concepts": ["not-in-this-pack"]}})
    failed = call(service, "scroll.job", {"requestId": request_id, "waitMs": 60000})
    require(failed["job"]["state"] == "failed" and failed["job"]["settled"] is True and
            "No concepts in this scope" in (failed["job"].get("error") or ""),
            "the out-of-scope job must fail in the real worker with its reason", CONTRACTS[1])
    _manual_check(checks, "job-started", begun, [failed], inputs={"pack": pack_id, "requestId": request_id})
    # A completed job needs real model answers; this contract writes that one row itself (labelled in the frontier).
    done_id = request_id + "-done"
    with store(run_root) as (db, _):
        db.execute("INSERT INTO jobs VALUES(?,?,?,'completed','review',1,1,NULL,?,NULL)",
                   (done_id, pack_id, canonical({"pack": pack_id, "scope": {}}), now()))
    completed = call(service, "scroll.job", {"requestId": done_id})
    # The real worker's failed job and the real just-started job, read under the completed row's id, are the misses.
    as_done = [{**value, "job": {**value["job"], "id": done_id}} for value in (failed, begun)]
    _manual_check(checks, "completed", completed, as_done, inputs={"requestId": done_id})
    require(sorted({row["check"].rsplit("/", 1)[-1] for row in checks}) == sorted(MANUAL_CHECKS),
            "every listed Scroll Study check must be proven here", CONTRACTS[1])

    manual_case = {
        "id": "scroll-study-manual-checks",
        "contracts": [CONTRACTS[1]],
        "ok": True,
        "checks": checks,
        "realWorkerJob": {"id": request_id, "state": failed["job"]["state"], "error": failed["job"]["error"]},
        "fixtureWrittenCompletedJob": done_id,
        "archiveTamperRestored": True,
    }
    case = {
        "id": "unicode-export-single-use-delivery",
        "contracts": [CONTRACTS[0]],
        "ok": True,
        "unicodeSourceExact": True,
        "archiveSemanticRoundtrip": True,
        "archiveSha256": exported["sha256"],
        "qrSvgHasPathGeometry": True,
        "qrDecodeClaimed": False,
        "expiryProbeRestoredIssuedCapability": True,
        "firstDownload": {"status": success.status, "exactPayload": True},
        "repeatedDownloadStatus": repeated.status,
        "expiredDownloadStatus": expired.status,
    }
    return {
        "ok": True,
        "contracts": list(CONTRACTS),
        "cases": [case, manual_case],
        "failures": [],
        "durationMs": round((time.perf_counter() - started) * 1000, 3),
        "scratchRoot": str(run_root),
        "frontier": "Exercises production Scroll import/review/export/send once and the download handler directly in an isolated D-drive workspace. The issued capability is briefly expired and restored before delivery so expiry, exact 200 payload and replay 410 are checked without a second export or QR generation. It proves QR SVG geometry only; it does not exercise HTTP authentication, a phone scanner, QR decoding, or a UI consumer. The manual-check case evaluates the Scroll Study manual's own checks on these real results and real misses (archive bytes changed on disk, the link expired and used, a real worker job that failed, a second pack). Concepts, cards and the one completed job row are written by the contract: real gpt-6-luna concepts and cards are not called here.",
    }

"""Onboarding semantic contracts and real disposable staging procedures.

No mock transport, suite import, protected credentials or global configuration.
The local HTTP fixture binds only the assigned PROOFS-d port 48496.
"""
from __future__ import annotations
from .proof_ports import proof_port, proof_text

import base64
import hashlib
import json
import os
import re
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

CONTRACTS = (
    "onboarding.manifest-safety", "onboarding.signature-authority", "onboarding.verified-staging",
    "onboarding.resume-reuse", "onboarding.pause", "onboarding.addon-isolation",
    "onboarding.addon-recovery", "onboarding.catalog-integrity", "onboarding.ordered-recommendations",
    "onboarding.choices-durable", "onboarding.tour-catalog", "onboarding.tour-replay", "onboarding.tour-independent-read",
    "onboarding.agent-course", "onboarding.first-result",
)
# Chapters the tour must keep: the things people manage day to day after setup.
TOUR_CHAPTERS = ("nightshift", "routines", "better", "memory", "running", "remote")
WEB = Path(__file__).resolve().parents[2] / "web" / "src" / "neyvia" / "next"
COVERAGE = {
    "tour_independent_read": ["onboarding.tour-independent-read"],
    "test_resumes_a_partial_file_with_a_range_request": ["onboarding.resume-reuse", "onboarding.verified-staging"],
    "test_second_run_skips_verified_files": ["onboarding.resume-reuse"],
    "test_wrong_checksum_fails_and_keeps_nothing": ["onboarding.verified-staging"],
    "test_pause_stops_and_resume_finishes": ["onboarding.pause", "onboarding.resume-reuse"],
    "test_manifest_rejects_unsafe_paths_and_sources": ["onboarding.manifest-safety"],
    "test_bundled_test_manifest_is_valid": ["onboarding.manifest-safety"],
    "test_add_on_worker_installs_local_manifest_on_separate_state": ["onboarding.addon-isolation", "onboarding.verified-staging"],
    "test_add_on_rejects_unavailable_and_mismatched_manifests": ["onboarding.addon-recovery", "onboarding.manifest-safety"],
    "test_download_handles_empty_files_and_rejects_oversized_sources": ["onboarding.verified-staging"],
    "test_signed_remote_manifest_rejects_tampering_and_unknown_or_unprovisioned_keys": ["onboarding.signature-authority"],
    "test_unsigned_manifest_allows_only_test_or_local_sources": ["onboarding.signature-authority"],
    "test_tiers_preselect_and_filter_the_tour": ["onboarding.ordered-recommendations"],
    "test_catalog_only_names_real_apps_and_packs": ["onboarding.catalog-integrity"],
    "test_save_validates_and_persists": ["onboarding.choices-durable"],
    "tour_catalog_chapters": ["onboarding.tour-catalog"],
    "tour_replay_lengths": ["onboarding.tour-replay"],
    "manual_tour_checks": ["onboarding.ordered-recommendations"],
    "manual_staging_checks": ["onboarding.verified-staging", "onboarding.addon-isolation"],
    "saved_tiers": ["onboarding.choices-durable", "onboarding.ordered-recommendations"],
    "first_result": ["onboarding.first-result"],
    "agent_course": ["onboarding.agent-course"],
}


def require(condition, contract, detail):
    if not condition:
        raise ValueError(f"Contract {contract}: {detail}")


def _digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def check_manifest(manifest):
    """Guard even direct downloader callers carrying a normalized manifest."""
    contract = "onboarding.manifest-safety"
    require(manifest.get("schema") == "neyvia.base-pack/v1", contract, "manifest schema")
    for field in ("packId", "version"):
        require(isinstance(manifest.get(field), str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", manifest[field]), contract, "plain pack/version id")
    files = manifest.get("files")
    require(isinstance(files, list) and 0 < len(files) <= 20000, contract, "bounded nonempty file list")
    seen, total = set(), 0
    for row in files:
        path = row.get("path", "")
        require(isinstance(path, str) and path and ":" not in path and "\\" not in path and all(part not in {"", ".", ".."} for part in path.split("/")) and not path.endswith(".part"), contract, "safe relative path")
        require(path.casefold() not in seen, contract, "unique path")
        seen.add(path.casefold())
        require(type(row.get("size")) is int and 0 <= row["size"] <= 4 * 1024 ** 3, contract, "bounded byte size")
        require(isinstance(row.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", row["sha256"]), contract, "SHA256")
        parsed = urlparse(row.get("url", ""))
        require(parsed.scheme in {"https", "file"} or (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}), contract, "HTTPS or local source")
        total += row["size"]
    require(manifest.get("totalSize") == total, contract, "exact aggregate bytes")
    if manifest.get("throttleKbps") is not None:
        require(all(urlparse(row["url"]).scheme == "file" or urlparse(row["url"]).hostname in {"localhost", "127.0.0.1", "::1"} for row in files), contract, "throttle is local only")


def safe_destination(target, relative):
    target = Path(target).resolve()
    destination = target / relative
    require(destination.resolve().is_relative_to(target), "onboarding.manifest-safety", "staged path escapes through a link")
    return destination


def check_staged_file(destination, entry):
    require(Path(destination).is_file() and Path(destination).stat().st_size == entry["size"] and _digest(destination) == entry["sha256"],
            "onboarding.verified-staging", "committed bytes differ from declared size/hash")
    require(not Path(str(destination) + ".part").exists(), "onboarding.verified-staging", "committed file retains a partial")


def check_download_result(pack, target, manifest, status):
    persisted = json.loads((Path(pack) / "status.json").read_text(encoding="utf-8"))
    require(persisted == status, "onboarding.verified-staging", "status was not durably reported")
    if status["state"] == "done":
        for row in manifest["files"]:
            check_staged_file(safe_destination(target, row["path"]), row)
        require(status["doneBytes"] == manifest["totalSize"] and status["files"] == {"done": len(manifest["files"]), "total": len(manifest["files"])}, "onboarding.verified-staging", "completion counters")
        receipt = json.loads((Path(target) / "installed.json").read_text(encoding="utf-8"))
        expected = [{key: row[key] for key in ("path", "size", "sha256")} for row in manifest["files"]]
        require(receipt["files"] == expected and receipt["packId"] == manifest["packId"] and receipt["version"] == manifest["version"] and receipt["target"] == str(target), "onboarding.verified-staging", "receipt differs from installed payload")
    elif status["state"] == "paused":
        require(not (Path(pack) / "pause").exists(), "onboarding.pause", "pause request was not consumed")
    else:
        require(status["state"] == "failed" and bool(status.get("error")), "onboarding.verified-staging", "terminal error missing")


def check_pack_status(root, packs):
    from . import neyvia_onboarding as host
    for row in packs:
        require(isinstance(row["stagedOnly"], bool), "onboarding.addon-isolation", "add-on status must disclose activation")
        if row["state"] == "installed":
            target = Path(row["target"]).resolve()
            from .addon_runtime import payload_root, installation_error
            scope = host._pack_dir(root, row["packId"]).resolve() if row["stagedOnly"] else (payload_root() / row["packId"]).resolve()
            require(target.is_relative_to(scope) and Path(row["receipt"]).is_file(), "onboarding.addon-isolation", "add-on receipt outside separate state")
            if not row["stagedOnly"]:
                require(not installation_error(target), "onboarding.addon-isolation", "runtime activation is incomplete")
        if row["state"] in {"failed", "unavailable"}:
            require(bool(row["error"]), "onboarding.addon-recovery", "unavailable/failed pack must explain why")


def check_staging_scope(root, pack_id=None):
    from . import neyvia_onboarding as host
    pack = host._pack_dir(root, pack_id).resolve()
    require(pack.is_relative_to(Path(root).resolve()), "onboarding.manifest-safety", "staging folder escapes selected root")
    if pack_id:
        require(not pack.is_relative_to(host._pack_dir(root).resolve()), "onboarding.addon-isolation", "add-on staging aliases base-pack state")


def check_catalog(catalog, apps, packs):
    for row in catalog["interests"]:
        require(not (set(row["apps"]) - set(apps)) and not (set(row["packs"]) - set(packs)), "onboarding.catalog-integrity", "interest names missing app/pack")
    check_tour_catalog(catalog)


def check_tour_catalog(catalog):
    """Every chapter is playable and reachable: the interests and the chapters name each other exactly."""
    contract = "onboarding.tour-catalog"
    chapters = catalog["tutorial"]["chapters"]
    ids = [row["id"] for row in chapters]
    require(len(ids) == len(set(ids)), contract, "duplicate chapter id")
    for row in chapters:
        require(all(isinstance(row.get(key), str) and row[key].strip() for key in ("id", "title", "caption")), contract, f"chapter {row.get('id')} needs a title and a caption")
        require(type(row.get("durationMs")) is int and 5000 <= row["durationMs"] <= 15000, contract, f"chapter {row['id']} lasts outside 5-15 s")
        require("workflow" not in (row["title"] + " " + row["caption"]).casefold(), contract, f"chapter {row['id']} says Workflow; the product word is Routine")
    missing = [identity for identity in TOUR_CHAPTERS if identity not in ids]
    require(not missing, contract, "the tour has no chapter for: " + ", ".join(missing))
    named = {}
    for row in catalog["interests"]:
        for identity in row.get("chapters", []):
            named.setdefault(identity, set()).add(row["id"])
    unknown = sorted(set(named) - set(ids))
    require(not unknown, contract, "an interest names a chapter that does not exist: " + ", ".join(unknown))
    for row in chapters:
        require(set(row["interests"]) == named.get(row["id"], set()), contract,
                f"chapter {row['id']} says it is for {sorted(row['interests'])} but those interests list it for {sorted(named.get(row['id'], set()))}")


def check_tour_scenes(catalog, scenes_source):
    """Each chapter id has an entry in the player's SCENES map (a missing one renders an empty stage)."""
    block = scenes_source[scenes_source.index("const SCENES = {"):]
    block = block[:block.index("};")]
    keys = set(re.findall(r"(?:^|[\s,{])([a-z][a-z0-9-]*)\s*:", block))
    missing = [row["id"] for row in catalog["tutorial"]["chapters"] if row["id"] not in keys]
    require(not missing, "onboarding.tour-catalog", "chapters with no scene: " + ", ".join(missing))


_REPLAY_SCRIPT = r"""
import { readFileSync } from "node:fs";
const [modelUri, contractsUri, catalogPath, listsJson] = process.argv.slice(1);
const model = await import(modelUri);
const contracts = await import(contractsUri);
const chapters = JSON.parse(readFileSync(catalogPath, "utf8")).tutorial.chapters;
const full = model.timeline(chapters, { fit: false });
const squeezed = model.timeline(chapters);
let refused = "";
try { contracts.checkedProofsEModel("onboarding.timeline", [chapters, { fit: false }], squeezed); } catch (error) { refused = String(error?.message || error); }
const byId = Object.fromEntries(chapters.map(row => [row.id, row]));
const short = {};
for (const [name, ids] of Object.entries(JSON.parse(listsJson))) short[name] = model.timeline(ids.map(id => byId[id])).totalMs;
short.unique = model.timeline(model.uniqueChapters(chapters)).totalMs;
console.log(JSON.stringify({ full: full.chapters.map(row => [row.id, row.start, row.durationMs]), fullMs: full.totalMs,
  squeezedMs: squeezed.totalMs, refused, short, label: model.tourLength(full.totalMs) }));
"""


def check_tour_replay(catalog, seen):
    """The full replay keeps every authored length; chosen short tours fit 60-90 s; a squeezed replay is refused."""
    contract = "onboarding.tour-replay"
    chapters = catalog["tutorial"]["chapters"]
    start = 0
    require([row[0] for row in seen["full"]] == [row["id"] for row in chapters], contract, "the full replay skips or reorders chapters")
    for (identity, begin, length), row in zip(seen["full"], chapters):
        require(begin == start and length == row["durationMs"], contract, f"chapter {identity} plays {length} ms from {begin}, authored {row['durationMs']} ms from {start}")
        start += length
    require(seen["fullMs"] == start == sum(row["durationMs"] for row in chapters), contract, "full replay total differs from the authored sum")
    if start > 90000:
        require(seen["squeezedMs"] <= 90000 and seen["refused"], contract, "a full replay squeezed into 90 s was not refused")
    for name, total in seen["short"].items():
        require(60000 <= total <= 90000, contract, f"short tour {name} lasts {total} ms, outside 60-90 s")


def _replay_model(catalog_path, lists):
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    done = subprocess.run(["node", "--input-type=module", "-e", _REPLAY_SCRIPT, (WEB / "nxOnboardingModel.js").as_uri(),
                           (WEB / "nxProofsEContracts.js").as_uri(), str(catalog_path), json.dumps(lists)],
                          cwd=str(WEB.parents[3]), capture_output=True, text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, "onboarding.tour-replay", "the onboarding model must load under node: " + done.stderr[-400:])
    return json.loads(done.stdout)


_STARTERS_SCRIPT = r"""
const asks = await import(process.argv[1]);
console.log(JSON.stringify({
  asks: asks.FIRST_ASKS, agent: [asks.firstAgent(["codex", "claude-code"]), asks.firstAgent(["codex"]), asks.firstAgent([])],
}));
"""


def _starters_model():
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    done = subprocess.run(["node", "--input-type=module", "-e", _STARTERS_SCRIPT, (WEB / "nxFirstAsk.js").as_uri()],
                          cwd=str(WEB.parents[3]), capture_output=True, text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, "onboarding.first-result", "the starters must load under node: " + done.stderr[-400:])
    return json.loads(done.stdout)


def starter_sources():
    read = lambda name: (WEB / name).read_text(encoding="utf-8")
    return {"setup": read("NxOnboarding.jsx"), "asks": read("nxFirstAsk.js"), "chat": read("NxNewChat.jsx"),
            "sidebar": read("NxSidebar.jsx"), "shell": read("NxShell.jsx")}


def check_first_result(model, sources):
    """One tap gets a file, through the new chat's own checks; with no agent it only fills the box."""
    contract = "onboarding.first-result"
    require(len(model["asks"]) == 3 and all(len(ask["title"].split()) <= 4 and ask["text"].endswith("Save it as a file.") for ask in model["asks"]), contract, "three asks of a few words, each ending in a file")
    require(model["agent"] == ["claude-code", "codex", ""], contract, "the wrong agent is picked for the first chat")
    setup, chat = sources["setup"], sources["chat"]
    require("FIRST_ASKS.map(" in setup and "if (!startersOnly && ready)" in setup and "if (startersOnly || !ready) addToNewDraft(" in setup, contract, "a tap with no agent must only fill the box")
    require("os.openGuide()" in sources["sidebar"] and 'os.openOnboarding("done", "starters")' in sources["sidebar"], contract, "More must reopen the guide and starters")
    require("<NxGuide" in sources["shell"] and "nx:take-tour" not in setup and "<NxMoment" not in sources["shell"], contract, "the guide must stand alone")
    require("moved.current = request.at" in setup, contract, "setup can move past the first question again")
    require("takeSend()" in chat and "startRef.current" in chat, contract, "the words are not sent by the new chat's own start")
    require(not any(word in sources["asks"] for word in ("sendMessage", "callNx", "fetch(")), contract, "the first ask sends around the new chat")


def check_recommendation(catalog, chosen, result):
    selected = [row for row in catalog["interests"] if row["id"] in chosen]
    require(result["interests"] == [row["id"] for row in selected], "onboarding.ordered-recommendations", "catalog order")
    for key in ("apps", "packs", "runtimes"):
        require(result[key] == list(dict.fromkeys(value for row in selected for value in row.get(key, []))), "onboarding.ordered-recommendations", "ordered unique selections")
    wanted = {value for row in selected for value in row.get("chapters", [])}
    expected = [row for row in catalog["tutorial"]["chapters"] if not row["interests"] or row["id"] in wanted]
    require(result["chapters"] == [row["id"] for row in expected], "onboarding.ordered-recommendations", "filtered tour")
    require(result["tourSeconds"] == (round(min(90, max(60, sum(row["durationMs"] for row in expected) / 1000))) if expected else 0), "onboarding.ordered-recommendations", "tour duration")


def check_saved(root, stored):
    from . import neyvia_onboarding as host
    actual = json.loads((host._dir(root) / "state.json").read_text(encoding="utf-8"))
    require(actual == stored and host.read_state(root) == {**stored, "firstRun": False}, "onboarding.choices-durable", "saved setup differs from returned state")


def tour_snapshot(root):
    """A tour survives a delivery scanner that cannot answer; normal setup still uses that scanner."""
    from unittest.mock import patch
    from . import neyvia_onboarding as host
    catalog = host.load_catalog()
    state = host.read_state(root)
    with patch.object(host, "pack_status", side_effect=RuntimeError("delivery scanner is not ready")), \
         patch.object(host, "base_pack_status", side_effect=RuntimeError("base download is not ready")):
        light = host.handle(root, "onboarding_state_command", {"tourOnly": True})
        require(light == {"state": state, "catalog": catalog}, "onboarding.tour-independent-read", "tour changed its catalog or saved choices")
        for payload in ({}, {"tourOnly": "true"}):
            try:
                host.handle(root, "onboarding_state_command", payload)
            except RuntimeError as error:
                require(str(error) == "delivery scanner is not ready", "onboarding.tour-independent-read", str(error))
            else:
                raise ValueError("Normal setup skipped delivery state")
    return {"chapters": len(catalog["tutorial"]["chapters"]), "deliveryRead": False, "savedChoicesKept": True}


def self_check(root):
    """Exercise real action paths against small disposable files and a loopback CDN."""
    from . import neyvia_onboarding as host
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    started = time.perf_counter()
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    served = root / "cdn"
    served.mkdir(exist_ok=True)
    files = {"shell/app.bin": bytes(range(256)) * 900, "web/index.html": b"<!doctype html>proof"}
    for name, body in files.items():
        path = served / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    requests, cases, observations = [], [], []

    class CDN(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            path = Path(self.translate_path(self.path))
            header = self.headers.get("Range", "")
            requests.append({"path": self.path, "range": header})
            if not path.is_file():
                self.send_error(404)
                return
            body = path.read_bytes()
            offset = int(header.split("=")[1].split("-")[0]) if header else 0
            self.send_response(206 if header else 200)
            self.send_header("Content-Length", str(len(body) - offset))
            self.end_headers()
            try:
                self.wfile.write(body[offset:])
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", proof_port(48496)), partial(CDN, directory=str(served)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = proof_text("http://127.0.0.1:48496/")

    def manifest(payload=None, **extra):
        payload = files if payload is None else payload
        return {"schema": host.MANIFEST_SCHEMA, "packId": "base", "version": "1.0.0", "baseUrl": base,
                "files": [{"path": name, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()} for name, body in payload.items()], **extra}

    def parsed(payload=None, **extra):
        return host.parse_manifest(json.dumps(manifest(payload, **extra)), base + "manifest.json")

    def record(name, action):
        begin = time.perf_counter()
        row = {"case": name, "contracts": COVERAGE.get(name, list(CONTRACTS))}
        try:
            action()
            row["ok"] = True
        except Exception as exc:
            row.update(ok=False, error=str(exc))
        row["durationMs"] = round((time.perf_counter() - begin) * 1000, 3)
        cases.append(row)

    def rejects(action, fragment=""):
        try:
            action()
        except ValueError as exc:
            require(fragment in str(exc), "onboarding.manifest-safety", "rejection reason missing: " + fragment)
        else:
            raise ValueError("Adverse action accepted")

    def download():
        stage_root = root / "resume"
        target = host._pack_dir(stage_root) / "base/1.0.0"
        partial_path = target / "shell/app.bin.part"
        partial_path.parent.mkdir(parents=True)
        partial_path.write_bytes(files["shell/app.bin"][:5000])
        status = host.run_download(stage_root, parsed())
        require(status["state"] == "done" and status["resumedBytes"] == 5000 and any(row["range"] == "bytes=5000-" for row in requests), "onboarding.resume-reuse", "HTTP range resume failed")
        require((target / "shell/app.bin").read_bytes() == files["shell/app.bin"], "onboarding.verified-staging", "resumed bytes")
        require(len(json.loads((target / "installed.json").read_text())["files"]) == 2, "onboarding.verified-staging", "receipt list")
        observations.append({"procedure": "resume", "state": status["state"], "resumedBytes": status["resumedBytes"], "receipt": status["receipt"]})

    def reuse():
        count = len(requests)
        status = host.run_download(root / "resume", parsed())
        require(status["state"] == "done" and len(requests) == count, "onboarding.resume-reuse", "verified files re-downloaded")
        # A forged unchanged timestamp cannot turn corrupt bytes into verified data.
        path = Path(status["target"]) / "shell/app.bin"
        stamp = path.stat()
        path.write_bytes(b"!" * len(files["shell/app.bin"]))
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        repaired = host.run_download(root / "resume", parsed())
        require(repaired["state"] == "done" and path.read_bytes() == files["shell/app.bin"] and len(requests) > count, "onboarding.resume-reuse", "corrupted cache reused")

    def corrupt():
        bad = manifest()
        bad["files"][1]["sha256"] = "0" * 64
        status = host.run_download(root / "corrupt", host.parse_manifest(json.dumps(bad), base))
        require(status["state"] == "failed" and "checksum" in status["error"] and status["retries"] == 1, "onboarding.verified-staging", "checksum failure did not retry once")
        require(list((Path(status["target"]) / "web").iterdir()) == [], "onboarding.verified-staging", "corrupt payload retained")

    def pause():
        stage_root = root / "pause"
        signal = host._pack_dir(stage_root) / "pause"
        signal.parent.mkdir(parents=True)
        signal.write_text("pause", encoding="utf-8")
        status = host.run_download(stage_root, parsed())
        require(status["state"] == "paused" and not signal.exists(), "onboarding.pause", "pause request not consumed")
        require(host.run_download(stage_root, parsed())["state"] == "done", "onboarding.pause", "resume after pause failed")

    def unsafe():
        for path in ("../escape.txt", "C:/Windows/x", "/abs", "a/./b"):
            rejects(lambda path=path: parsed({path: b"x"}))
        rejects(lambda: parsed(baseUrl="http://example.com/"))
        rejects(lambda: parsed(totalSize=1))

    def bundled():
        data = host.load_manifest(str(host.TEST_MANIFEST))
        require(data["totalSize"] > 0 and all(row["url"].startswith("file:") for row in data["files"]), "onboarding.manifest-safety", "bundled local manifest")

    def empty_oversize():
        (served / "empty").write_bytes(b"")
        require(host.run_download(root / "empty", parsed({"empty": b""}))["state"] == "done", "onboarding.verified-staging", "empty source")
        bad = manifest()
        bad["files"][0]["size"] = 1
        status = host.run_download(root / "oversize", host.parse_manifest(json.dumps(bad), base))
        require(status["state"] == "failed" and "declared size" in status["error"], "onboarding.verified-staging", "oversize source accepted")

    def signatures():
        private = Ed25519PrivateKey.generate()
        public = private.public_key().public_bytes_raw()
        data = manifest({"hello.txt": b"hello"}, baseUrl="https://example.com/", channel="stable", description="Édition", dev={"throttleKbps": 5})
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
        data["signature"] = {"keyId": "proof-fixture", "ed25519": base64.b64encode(private.sign(canonical)).decode()}
        key = {"provisioned": True, "publicKeyBase64": base64.b64encode(public).decode(), "fingerprintSha256": hashlib.sha256(public).hexdigest()}
        policy = root / "fixture-public-trust.json"

        def write(value):
            policy.write_text(json.dumps({"signing": {"trustedKeys": {"proof-fixture": value}}}), encoding="utf-8")

        def parse(value):
            return host.parse_manifest(json.dumps(value, indent=4), "https://example.com/manifest.json", trusted_policy=policy)

        write(key)
        require(parse(data)["packId"] == "base", "onboarding.signature-authority", "valid Unicode canonical signature rejected")
        require(parse(data)["throttleKbps"] is None, "onboarding.manifest-safety", "remote source throttled")
        for changed in ({**data, "version": "2"}, {**data, "signature": {**data["signature"], "keyId": "unknown"}}, {**data, "signature": {**data["signature"], "ed25519": "invalid"}}):
            rejects(lambda changed=changed: parse(changed), "signature")
        write({**key, "provisioned": False})
        rejects(lambda: parse(data), "provisioned")
        write({**key, "fingerprintSha256": "0" * 64})
        rejects(lambda: parse(data), "signature")

    def unsigned():
        data = manifest({"hello.txt": b"hello"}, baseUrl="https://example.com/", channel="stable")
        for source in ("https://example.com/manifest.json", str(root / "manifest.json")):
            for channel in ("stable", "test"):  # a remote file cannot excuse itself from its signature
                rejects(lambda source=source, channel=channel: host.parse_manifest(json.dumps({**data, "channel": channel}), source), "signature")
        local = {**data, "baseUrl": base}
        require(host.parse_manifest(json.dumps(local), base + "manifest.json")["channel"] == "stable", "onboarding.signature-authority", "local stable source rejected")
        rejects(lambda: host.parse_manifest(json.dumps(local), "https://example.com/manifest.json"), "signature")

    def addons():
        identity = "pack.ocr-local"
        source = served / "addon.json"
        source.write_text(json.dumps(manifest(baseUrl=served.as_uri() + "/", packId=identity, channel="test")), encoding="utf-8")
        addon_root = root / "addons"
        previous = os.environ.get("NEYVIA_ONBOARDING_PACK_MANIFESTS")
        try:
            os.environ["NEYVIA_ONBOARDING_PACK_MANIFESTS"] = json.dumps({identity: str(source)})
            require(host.handle(addon_root, "onboarding_pack_status_command", {"packId": identity})["packs"][0]["state"] == "not-installed", "onboarding.addon-isolation", "unexpected initial add-on state")
            first = host.handle(addon_root, "onboarding_pack_install_command", {"packId": identity})["packs"][0]
            require(first["state"] in {"queued", "installing", "installed"}, "onboarding.addon-isolation", "worker did not start")
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                row = host.call_tool(addon_root, "pack", {"action": "status", "packId": identity})["packs"][0]
                if row["state"] in {"installed", "failed"}:
                    break
                time.sleep(0.05)
            require(row["state"] == "installed" and row["stagedOnly"] and Path(row["receipt"]).is_file(), "onboarding.addon-isolation", "detached worker did not install: " + row.get("error", ""))
            require((Path(row["target"]) / "shell/app.bin").read_bytes() == files["shell/app.bin"] and host.base_pack_status(addon_root)["state"] == "idle", "onboarding.addon-isolation", "worker payload or base isolation")
            require(host.install_pack(addon_root, identity)["packs"][0]["state"] == "installed", "onboarding.addon-isolation", "installed pack not reused")
            observations.append({"procedure": "detached-addon-worker", "state": row["state"], "receipt": row["receipt"], "stagedOnly": row["stagedOnly"]})
        finally:
            if previous is None:
                os.environ.pop("NEYVIA_ONBOARDING_PACK_MANIFESTS", None)
            else:
                os.environ["NEYVIA_ONBOARDING_PACK_MANIFESTS"] = previous

    def addon_recovery():
        addon_root = root / "addon-recovery"
        unavailable = host.install_pack(addon_root, "pack.documents-office")["packs"][0]
        require(unavailable["state"] == "unavailable" and "grammar" in unavailable["error"], "onboarding.addon-recovery", "missing office grammar not disclosed")
        rejects(lambda: host.install_pack(addon_root, "../../outside"))
        identity = "pack.ocr-local"
        source = served / "recover-addon.json"
        source.write_text(json.dumps(manifest()), encoding="utf-8")
        previous = os.environ.get("NEYVIA_ONBOARDING_PACK_MANIFESTS")
        try:
            os.environ["NEYVIA_ONBOARDING_PACK_MANIFESTS"] = json.dumps({identity: str(source)})
            row = host.install_pack(addon_root, identity, spawn=False)["packs"][0]
            require(row["state"] == "failed" and "packId" in row["error"] and "target" not in row, "onboarding.addon-recovery", "wrong add-on identity")
            source.write_text("{broken", encoding="utf-8")
            require(host.pack_status(addon_root, identity)["packs"][0]["state"] == "failed", "onboarding.addon-recovery", "broken manifest accepted")
            source.unlink()
            require(host.pack_status(addon_root, identity)["packs"][0]["state"] == "failed", "onboarding.addon-recovery", "missing manifest accepted")
            source.write_text(json.dumps(manifest(packId=identity)), encoding="utf-8")
            row = host.install_pack(addon_root, identity, spawn=False)["packs"][0]
            require(row["state"] == "queued" and row["error"] == "", "onboarding.addon-recovery", "repaired manifest cannot retry")
            # Complete the queued action so no scratch job is abandoned.
            require(host.run_download(addon_root, pack_id=identity)["state"] == "done", "onboarding.addon-recovery", "retry did not finish")
        finally:
            if previous is None:
                os.environ.pop("NEYVIA_ONBOARDING_PACK_MANIFESTS", None)
            else:
                os.environ["NEYVIA_ONBOARDING_PACK_MANIFESTS"] = previous

    def tiers():
        catalog = host.load_catalog()
        beginner = host.recommend(catalog, tier="beginner")
        advanced = host.recommend(catalog, tier="advanced")
        require(len(beginner["apps"]) < len(advanced["apps"]) and beginner["chapters"][0] == "basics" and beginner["chapters"][-1] == "help" and "missions" not in beginner["chapters"] and "missions" in advanced["chapters"], "onboarding.ordered-recommendations", "tier selection/tour")
        require(all(60 <= row["tourSeconds"] <= 90 for row in (beginner, advanced)), "onboarding.ordered-recommendations", "tour outside 60–90 seconds")

    def choices():
        choice_root = root / "choices"
        require(host.read_state(choice_root)["firstRun"], "onboarding.choices-durable", "first run missing")
        rejects(lambda: host.save_state(choice_root, {"apps": ["not-an-app"]}))
        require(not (host._dir(choice_root) / "state.json").exists(), "onboarding.choices-durable", "invalid choice changed disk")
        host.save_state(choice_root, {"interests": ["coding"], "apps": ["pdf"], "packs": ["pack.ocr-local"], "completed": True})
        state = host.read_state(choice_root)
        require(not state["firstRun"] and (state["interests"], state["apps"], state["completed"]) == (["coding"], ["pdf"], True), "onboarding.choices-durable", "choices not persisted")
        before = (host._dir(choice_root) / "state.json").read_bytes()
        rejects(lambda: host.save_state(choice_root, {"apps": ["not-an-app"]}))
        require((host._dir(choice_root) / "state.json").read_bytes() == before, "onboarding.choices-durable", "rejected save modified existing choices")

    def grounded_manual():
        from .native_tools import NativeToolRegistry
        from .neyvia_workspace_tools import workspace_for
        from . import neyvia_manuals
        manual_root = root / "manual-procedure"
        service, registry = workspace_for(manual_root), NativeToolRegistry(manual_root)

        def dispatch(tool, args, action_id=""):
            require(tool in {"neyvia.onboarding.save", "neyvia.onboarding.state", "neyvia.onboarding.base_pack"}, "onboarding.choices-durable", "manual fixture requested an out-of-area action")
            return host.call_tool(manual_root, tool.rsplit(".", 1)[-1], args)

        for observer in ("base-staging", "choices"):
            result = neyvia_manuals.call(service, "manual.observe", {"id": "onboarding", "chapter": "proofs-d-downloader", "state": observer, "inputs": {}}, dispatcher=dispatch, registry=registry)
            require(result.get("ok"), "onboarding.choices-durable", "grounded observer failed")
            observations.append({"manual": "onboarding", "observer": observer, "ok": True})
        result = neyvia_manuals.run(service, {"id": "onboarding", "chapter": "proofs-d-downloader", "procedure": "save-and-observe", "inputs": {"interests": ["coding"], "completed": True}}, registry, dispatch)
        require(result.get("ok") and result["status"] == "completed" and all(check["passed"] for check in result["checks"]), "onboarding.choices-durable", "grounded procedure failed")
        observations.append({"manual": "onboarding", "procedure": "save-and-observe", "runId": result["runId"], "checks": len(result["checks"]), "ok": True})

    def refuses(check, value, contract, detail):
        try:
            check(value)
        except ValueError:
            return
        raise ValueError(f"Contract {contract}: {detail}")

    def tour_catalog():
        catalog = host.load_catalog()
        check_tour_catalog(catalog)
        check_tour_scenes(catalog, (WEB / "NxTourScenes.jsx").read_text(encoding="utf-8"))
        contract = "onboarding.tour-catalog"

        def changed(edit):
            copy = json.loads(json.dumps(catalog))
            edit(copy)
            return copy
        chapter = lambda data, identity: next(row for row in data["tutorial"]["chapters"] if row["id"] == identity)
        interest = lambda data, identity: next(row for row in data["interests"] if row["id"] == identity)
        for detail, edit in (
            ("a catalog without the Night Shift chapter", lambda data: data["tutorial"].update(chapters=[row for row in data["tutorial"]["chapters"] if row["id"] != "nightshift"])),
            ("a caption that says Workflow", lambda data: chapter(data, "routines").update(caption="Save a Workflow once")),
            ("a 40 s chapter", lambda data: chapter(data, "memory").update(durationMs=40000)),
            ("a duplicate chapter id", lambda data: data["tutorial"]["chapters"].append(dict(chapter(data, "running")))),
            ("an interest naming a missing chapter", lambda data: interest(data, "coding")["chapters"].append("runtimes")),
            ("an interest-only chapter no interest reaches", lambda data: interest(data, "coding")["chapters"].remove("remote") or interest(data, "game-dev")["chapters"].remove("remote") or interest(data, "video")["chapters"].remove("remote")),
        ):
            refuses(check_tour_catalog, changed(edit), contract, "accepted " + detail)
        refuses(lambda source: check_tour_scenes(catalog, source), (WEB / "NxTourScenes.jsx").read_text(encoding="utf-8").replace("  memory: Memory,\n", "").replace("  memory: Memory,\r\n", ""), contract, "accepted a chapter with no scene")
        observations.append({"procedure": "tour-catalog", "chapters": len(catalog["tutorial"]["chapters"]), "required": list(TOUR_CHAPTERS)})

    def tour_replay():
        catalog = host.load_catalog()
        lists = {"tier-" + row["id"]: host.recommend(catalog, tier=row["id"])["chapters"] for row in catalog["tiers"]}
        lists.update({"interest-" + row["id"]: host.recommend(catalog, [row["id"]])["chapters"] for row in catalog["interests"]})
        seen = _replay_model(host.CATALOG_PATH, lists)
        check_tour_replay(catalog, seen)
        squeezed = {**seen, "full": [[identity, round(begin * 90000 / seen["fullMs"]), round(length * 90000 / seen["fullMs"])] for identity, begin, length in seen["full"]], "fullMs": 90000}
        refuses(lambda value: check_tour_replay(catalog, value), squeezed, "onboarding.tour-replay", "accepted a full replay squeezed into 90 s")
        refuses(lambda value: check_tour_replay(catalog, value), {**seen, "full": seen["full"][1:]}, "onboarding.tour-replay", "accepted a replay that skips the first chapter")
        refuses(lambda value: check_tour_replay(catalog, value), {**seen, "short": {**seen["short"], "unique": 45000}}, "onboarding.tour-replay", "accepted a 45 s short tour")
        nx = (WEB / "NxOnboarding.jsx").read_text(encoding="utf-8")
        require('request?.only === "tour"' in nx and "fit={!fullTour}" in nx, "onboarding.tour-replay", "Replay the tour no longer plays the full catalog unfitted")
        observations.append({"procedure": "tour-replay", "fullMs": seen["fullMs"], "label": seen["label"], "squeezedRefused": bool(seen["refused"]), "short": seen["short"]})

    def manual_tour_checks():
        from .manual_check_proof import require as proves
        catalog = host.load_catalog()
        tool = "neyvia.onboarding.recommend"
        for key, args, extra, gone in (("coding-tour", {"interests": ["coding"]}, "pdf", "remote"),
                                       ("studying-tour", {"interests": ["studying"]}, "nightshift", "notes"),
                                       ("universal-tour", {"interests": []}, "nightshift", "running"),
                                       ("beginner-tour", {"tier": "beginner"}, "remote", "pdf")):
            real = host.recommend(catalog, args.get("interests"), args.get("tier"))
            misses = [{**real, "chapters": real["chapters"] + [extra]}, {**real, "chapters": [cid for cid in real["chapters"] if cid != gone]},
                      {**real, "tourSeconds": round(sum(row["durationMs"] for row in catalog["tutorial"]["chapters"] if row["id"] in real["chapters"]) / 1000)}]
            observations.append({"manual": "onboarding", "check": key, **proves("onboarding", "release-tour", key, real, misses=misses, tool=tool, args=args)})
        real = host.recommend(catalog, ["coding"])
        observations.append({"manual": "onboarding", "check": "recommended-tour", **proves("onboarding", "overview", "recommended-tour", real, inputs={"interests": ["coding"]},
                             misses=[{**real, "chapters": [cid for cid in real["chapters"] if cid != "running"]}, {**real, "tourSeconds": 240}], tool=tool, args={"interests": ["coding"]})})

    def saved_tiers():
        from .manual_check_proof import require as proves
        catalog = host.load_catalog()
        contract = "onboarding.choices-durable"
        path_root = root / "saved-tier"
        rejects(lambda: host.save_state(path_root, {"tier": "expert"}))
        require(not (host._dir(path_root) / "state.json").exists(), contract, "a refused path changed the disk")
        for identity in ("beginner", "intermediate", "advanced", "games"):
            host.save_state(path_root, {"tier": identity})
            require(host.read_state(path_root)["tier"] == identity, contract, f"the {identity} pick was not kept")
        games = host.recommend(catalog, tier="games")
        observations.append({"manual": "onboarding", "check": "games-tour", **proves("onboarding", "release-tour", "games-tour", games, tool="neyvia.onboarding.recommend", args={"tier": "games"},
                             misses=[{**games, "interests": ["game-dev"]}, {**games, "chapters": games["chapters"] + ["pdf"]}, {**games, "apps": [app for app in games["apps"] if app != "roblox"]}, {**games, "tourSeconds": 120}])})
        state = host.call_tool(path_root, "state", {})
        observations.append({"manual": "onboarding", "check": "tier-saved", **proves("onboarding", "overview", "tier-saved", state, inputs={"tier": "games"}, tool="neyvia.onboarding.state", args={},
                             misses=[{**state, "state": {**state["state"], "tier": "beginner"}}])})
        observations.append({"procedure": "saved-tiers", "refusals": 1})

    def first_result():
        contract = "onboarding.first-result"
        model, sources = _starters_model(), starter_sources()
        check_first_result(model, sources)
        refuses(lambda value: check_first_result(value, sources), {**model, "asks": model["asks"][:2]}, contract, "accepted two asks")
        refuses(lambda value: check_first_result(model, value), {**sources, "setup": sources["setup"].replace("if (!startersOnly && ready)", "if (true)")}, contract, "accepted a send with no agent")
        observations.append({"procedure": "first-result", "asks": len(model["asks"]), "refusals": 2})

    def agent_course():
        from . import agent_course as course_tools
        from .native_tools import NativeToolRegistry
        contract = "onboarding.agent-course"
        course, registry = course_tools.load(), NativeToolRegistry(root / "agent-course")

        def check(value):
            found = course_tools.problems(value, registry)
            require(not found, contract, "; ".join(found))

        check(course)
        require(course_tools.written(course) == course_tools.chapter(course), contract, "the manual chapter is not what the list says: run python -m grant_agent.agent_course --write")
        changed = lambda edit: (lambda copy: (edit(copy), copy)[1])(json.loads(json.dumps(course)))
        by_id = lambda data, name: next(row for row in data["lessons"] if row["id"] == name)
        for detail, edit in (
            ("a call to a tool that is gone", lambda data: by_id(data, "full-path")["calls"][0].update(tool="neyvia.art.score")),
            ("a call without its required field", lambda data: by_id(data, "claim-and-release")["calls"][1].update(arguments={})),
            ("a CL change without its content", lambda data: by_id(data, "goal-first")["calls"][0]["arguments"].update(lines='do workspace.write(path="C:/work/a.md")')),
            ("a procedure that does not exist", lambda data: by_id(data, "publish-the-file")["calls"][0]["arguments"].update(lines='run outputs.publish-everything(path="C:/work/a.md")')),
        ):
            refuses(check, changed(edit), contract, "accepted " + detail)

        # What the goal lesson says is run for real: one change alone is checked, plan() runs nothing, and the goal decides.
        from unittest.mock import patch
        from .cl.protocol import Protocol
        from .neyvia_gateway import NeyviaToolGateway
        work = root / "agent-course-run"
        work.mkdir(parents=True, exist_ok=True)
        with patch.dict(os.environ, {"NEYVIA_LANGUAGE_GATE": "0"}):
            protocol = Protocol(NeyviaToolGateway(work, allow_mutations=True, allowed_mutation_tools={"workspace.write"}, managed_capabilities=False), lazy_manuals=True)
            alone, batch = (one["arguments"]["lines"].replace("C:/work", work.as_posix()) for one in by_id(course, "goal-first")["calls"])
            hours, window, door = (work / "cafe" / name for name in ("hours.md", "window.md", "door.md"))
            ran = protocol.run(alone)
            require(ran["ok"] and "host checked" in ran["text"] and hours.is_file(), contract, "one change alone: " + ran["text"][-300:])
            planned = protocol.run(batch)
            require(planned["ok"] and "nothing ran" in planned["text"] and not door.exists(), contract, "plan() first: " + planned["text"][-300:])
            rest = batch.partition("\n")[2]
            apart = Protocol(protocol.gateway, lazy_manuals=True).run(rest.replace("/cafe/", "/apart/").replace("closed Monday", "closed Tuesday", 1))
            require(apart["doneStatus"] == "refused", contract, "two signs that differ were called done: " + apart["text"][-300:])
            together = protocol.run(rest)
            require(together["ok"] and together["doneStatus"] == "ok" and door.read_text(encoding="utf-8") == window.read_text(encoding="utf-8"),
                    contract, "the same lines without plan(): " + together["text"][-300:])
        observations.append({"procedure": "agent-course", "calls": sum(len(row["calls"]) for row in course["lessons"]), "refusals": 4, "ran": 4})

    def manual_staging_checks():
        from .manual_check_proof import require as proves
        # Reuse the real runs above; run them here when a narrowed gate skipped them.
        for folder, action in (("resume", download), ("corrupt", corrupt), ("addons", addons), ("addon-recovery", addon_recovery)):
            if not (root / folder).exists():
                action()
        done = host.base_pack_status(root / "resume")
        require(done["state"] == "done", "onboarding.verified-staging", "the resume case left no finished essentials download")
        idle = host.base_pack_status(root / "never-started")
        failed = {"state": "failed", "doneBytes": 0, "totalBytes": 10}
        observations.append({"manual": "onboarding", "check": "base-pack-done", **proves("onboarding", "overview", "base-pack-done", done, tool="neyvia.onboarding.base_pack", args={"action": "status"},
                             misses=[idle, failed, {key: value for key, value in done.items() if key != "receipt"}, {**done, "state": "verifying"}])})
        for state in (done, idle, host.base_pack_status(root / "corrupt")):
            observations.append({"manual": "onboarding", "check": "base-staging-honest:" + state["state"], **proves("onboarding", "proofs-d-downloader", "base-staging-honest", state, misses=[failed, {**state, "state": "nearly"}])})
        identity = "pack.ocr-local"
        previous = os.environ.get("NEYVIA_ONBOARDING_PACK_MANIFESTS")
        try:
            os.environ["NEYVIA_ONBOARDING_PACK_MANIFESTS"] = json.dumps({identity: str(served / "addon.json")})
            staged = host.call_tool(root / "addons", "state", {})
        finally:
            if previous is None:
                os.environ.pop("NEYVIA_ONBOARDING_PACK_MANIFESTS", None)
            else:
                os.environ["NEYVIA_ONBOARDING_PACK_MANIFESTS"] = previous

        def pack(value, identity=identity, **change):
            copy = json.loads(json.dumps(value))
            row = next(row for row in copy["packs"] if row["id"] == identity)
            row.update(change)
            for key in [key for key, item in change.items() if item is None]:
                row.pop(key)
            return copy
        inputs = {"packId": identity}
        observations.append({"manual": "onboarding", "check": "pack-staged", **proves("onboarding", "overview", "pack-staged", staged, inputs=inputs, tool="neyvia.onboarding.state", args={},
                             misses=[pack(staged, state="installing"), pack(staged, receipt=None), pack(staged, error="checksum failed"), pack(staged, stagedOnly=False)])})
        unavailable = host.call_tool(root / "addon-recovery", "state", {})
        office = {"packId": "pack.documents-office"}
        for chapter in ("overview", "proofs-d-downloader"):
            observations.append({"manual": "onboarding", "check": "pack-status-honest:" + chapter, **proves("onboarding", chapter, "pack-status-honest", unavailable, inputs=office, tool="neyvia.onboarding.state", args={},
                                 misses=[pack(unavailable, "pack.documents-office", error=""), pack(unavailable, "pack.documents-office", stagedOnly=False), {"packs": []}])})
        observations.append({"manual": "onboarding", "check": "pack-status-honest:installed", **proves("onboarding", "overview", "pack-status-honest", staged, inputs=inputs,
                             misses=[pack(staged, state="unavailable", error=""), pack(staged, stagedOnly=False)])})

    from .contract_gate import wants
    try:
        for name, action in (
            ("test_resumes_a_partial_file_with_a_range_request", download),
            ("test_second_run_skips_verified_files", reuse),
            ("test_wrong_checksum_fails_and_keeps_nothing", corrupt),
            ("test_pause_stops_and_resume_finishes", pause),
            ("test_manifest_rejects_unsafe_paths_and_sources", unsafe),
            ("test_bundled_test_manifest_is_valid", bundled),
            ("test_add_on_worker_installs_local_manifest_on_separate_state", addons),
            ("test_add_on_rejects_unavailable_and_mismatched_manifests", addon_recovery),
            ("test_download_handles_empty_files_and_rejects_oversized_sources", empty_oversize),
            ("test_signed_remote_manifest_rejects_tampering_and_unknown_or_unprovisioned_keys", signatures),
            ("test_unsigned_manifest_allows_only_test_or_local_sources", unsigned),
            ("test_tiers_preselect_and_filter_the_tour", tiers),
            ("test_catalog_only_names_real_apps_and_packs", host.load_catalog),
            ("test_save_validates_and_persists", choices),
            ("grounded_manual_observers_and_procedure", grounded_manual),
            ("tour_independent_read", lambda: tour_snapshot(root / "tour-light")),
            ("tour_catalog_chapters", tour_catalog),
            ("tour_replay_lengths", tour_replay),
            ("manual_tour_checks", manual_tour_checks),
            ("manual_staging_checks", manual_staging_checks),
            ("saved_tiers", saved_tiers),
            ("first_result", first_result),
            ("agent_course", agent_course),
        ):
            if wants(COVERAGE.get(name, list(CONTRACTS))):
                record(name, action)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    return {"ok": all(row["ok"] for row in cases), "contracts": list(CONTRACTS), "cases": cases,
            "failures": [row for row in cases if not row["ok"]], "durationMs": round((time.perf_counter() - started) * 1000, 3),
            "scratchRoot": str(root), "observers": ["onboarding.pack.status", "onboarding.state", "onboarding.base_pack.status"],
            "procedures": ["resume-and-verify", "pause-and-resume", "stage-detached-addon", "reject-and-repair-addon", "signed-manifest-admission", "save-setup-choices"],
            "httpRequests": requests, "actionReceipts": observations, "bytesPerFile": {name: len(body) for name, body in files.items()}}

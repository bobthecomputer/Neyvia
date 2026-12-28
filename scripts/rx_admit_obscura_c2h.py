"""Admit a rebuilt Obscura engine, and keep a verified copy of it on the NAS.

The admitted engine was lost twice with nothing to restore from (a deleted worktree in October, then
D:/NeyviaRuns/engines on 28 Oct). Admission now means: the ability suite passes on the staged binaries with
nothing skipped; then scripts/evidence/C2h-engine-admission.json is rewritten and exactly three files go to the NAS:
the two admitted binaries (by name and sha256, never the folder: the engine folder also holds browser profiles with
cookies and saved logins) and that admission. Each copy is read back. A NAS that is down or a copy that does not match
is a warning recorded in the admission ("backup": {"ok": false}); it never blocks the admission.

Usage:
  python scripts/rx_admit_obscura_c2h.py [--engine-dir DIR]   run the suite, back up, rewrite the admission
  python scripts/rx_admit_obscura_c2h.py --restore            copy the admitted engine back from the NAS

DIR defaults to the engine folder in the last build receipt (scripts/evidence/RX-browser-engine-build.json).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EVIDENCE = REPO / "scripts/evidence"
ADMISSION = EVIDENCE / "C2h-engine-admission.json"
BUILD = EVIDENCE / "RX-browser-engine-build.json"
SUITE = "tests/test_obscura_browser_abilities.py"
NAS_FOLDER = "neyvia/engines/obscura-c2h"
NAMES = ("obscura.exe", "obscura-worker.exe")
sys.path.insert(0, str(REPO / "src"))
from grant_agent.runs_root import runs_root  # noqa: E402 - D:/NeyviaRuns, or C:/NeyviaRuns since D: failed (22 Nov)
RUNS = runs_root()
LOGS = RUNS / "rx-browser/admission"
# Fields that describe the upstream source rather than one build; a new admission keeps them.
CARRIED = ("schema", "sourceTag", "upstream", "upstreamCommit", "stealth", "cargoNetwork", "systemInstall")
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while block := stream.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def run_suite(home, ports, hashes=None):
    """The ability suite on these binaries; returns its counts. Nothing skipped, nothing failed, or no admission."""
    report = Path(tempfile.mkdtemp(prefix="rx-admit-")) / "suite.xml"
    hashes = hashes or [sha256(home / name) for name in NAMES]
    LOGS.mkdir(parents=True, exist_ok=True)
    log = LOGS / f"ability-{hashes[0][:12]}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.log"
    env = {key: value for key, value in os.environ.items() if key not in {"NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL"}}
    env.update(NEYVIA_OBSCURA_EXE=str(home / NAMES[0]), NEYVIA_OBSCURA_PROOF_PORTS=ports,
               PYTHONPATH=os.pathsep.join([str(REPO / "src"), str(REPO / "tests")]))
    started = time.time()
    with log.open("wb") as stream:
        code = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", SUITE, "--junitxml", str(report)],
                              cwd=REPO, env=env, stdout=stream, stderr=stream, creationflags=HIDDEN).returncode
    suite = ET.parse(report).getroot()
    suite = suite if suite.tag == "testsuite" else suite.find("testsuite")
    counts = {key: int(suite.get(key, 0)) for key in ("tests", "failures", "errors", "skipped")}
    proof = {"suite": SUITE, "counts": counts, "seconds": round(time.time() - started, 1), "ports": ports, "exitCode": code,
             "engineSha256": hashes[0], "workerSha256": hashes[1], "log": str(log)}
    if code != 0 or counts["tests"] == 0 or counts["failures"] or counts["errors"] or counts["skipped"]:
        raise SystemExit("The ability suite did not pass cleanly on this engine: " + json.dumps(proof))
    return proof


def nas_client(workspace):
    sys.path.insert(0, str(REPO / "src"))
    from grant_agent.nas_transfer import NasTransfer
    return NasTransfer(workspace)


def send_exact(client, source, destination, expected):
    """One file to the NAS, only if it is still these bytes, then read back; returns the transfer id."""
    if sha256(source) != expected:
        raise ValueError(f"{source.name} changed before its NAS copy")
    receipt = client.send(source, destination)
    if sha256(Path(receipt["nasRoot"]) / destination) != expected:
        raise ValueError(f"The NAS copy of {source.name} does not match")
    return receipt.get("transferId")


def back_up(home, hashes):
    """Copy the two admitted binaries and the admission to the NAS; a failure is a warning, never a block."""
    folder = f"{NAS_FOLDER}/{home.name}"
    files = [(home / name, f"{folder}/{name}", digest) for name, digest in zip(NAMES, hashes)]
    files.append((ADMISSION, f"{folder}/{ADMISSION.name}", sha256(ADMISSION)))
    backup = {"at": now(), "nasPath": folder, "files": [], "restore": "python scripts/rx_admit_obscura_c2h.py --restore"}
    try:
        client = nas_client(REPO)
        for source, destination, digest in files:
            backup["files"].append({"file": source.name, "sha256": digest,
                                    "transferId": send_exact(client, source, destination, digest)})
    except Exception as error:  # noqa: BLE001 - any NAS trouble is reported; the admission stands
        backup.update(ok=False, error=str(error)[:300])
        print(f"Warning: the engine is admitted but its NAS copy failed ({backup['error']}); "
              "rerun this script when the NAS is reachable", file=sys.stderr)
        return backup
    backup["ok"] = True
    return backup


def admit(home, ports, reason="The admitted engine's files were lost with no copy left; rebuilt from the recorded inputs"):
    raw = ADMISSION.read_bytes()
    previous = json.loads(raw.decode("utf-8"))
    build = json.loads(BUILD.read_text(encoding="utf-8")) if BUILD.is_file() else {}
    binaries = [home / name for name in NAMES]
    if not all(path.is_file() for path in binaries):
        raise SystemExit(f"No engine to admit in {home}")
    hashes = [sha256(path) for path in binaries]
    proof = run_suite(home, ports, hashes)
    try:
        version = subprocess.run([str(binaries[0]), "--version"], capture_output=True, text=True, timeout=30,
                                 creationflags=HIDDEN).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        version = ""
    admission = {key: previous[key] for key in CARRIED if key in previous}
    admission.update(
        at=now(), home=str(home), engineVersion=version or previous.get("engineVersion"),
        engineBinary={"path": str(binaries[0]), "bytes": binaries[0].stat().st_size, "sha256": hashes[0]},
        workerBinary={"path": str(binaries[1]), "bytes": binaries[1].stat().st_size, "sha256": hashes[1]},
        buildReceipt="scripts/evidence/" + BUILD.name, buildExitCode=build.get("exitCode"),
        buildReceiptSha256=sha256(BUILD) if BUILD.is_file() else None,
        patches=[{"path": row["path"], "sha256": row["lfSha256"]} for row in build.get("patches") or []] or previous.get("patches"),
        rebuild={"why": reason, "lostPatches": build.get("lostPatches") or [], "bitIdentical": False,
                 "hashBoundary": "MSVC release builds embed the build paths, so a rebuild yields new hashes; "
                                 "these binaries are admitted by the ability suite below, not by hash equality."},
        runtimeProof=proof)
    if build.get("lostPatches"):
        admission["lostPatches"] = build["lostPatches"]
    # The previous admission exactly as parsed (no key removed or added), with its file hash and the reason beside it.
    admission.update(supersedes=previous, supersedesSha256=hashlib.sha256(raw).hexdigest(), supersedesReason=reason)
    ADMISSION.write_text(json.dumps(admission, indent=2) + "\n", encoding="utf-8")
    # The NAS gets the admission as written above; the local copy then records how that backup went.
    admission["backup"] = back_up(home, hashes)
    ADMISSION.write_text(json.dumps(admission, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"admitted": str(home), "suite": proof["counts"], "backedUp": admission["backup"]["ok"]}))


def restore():
    """Bring the admitted engine back from its NAS copy, checking both hashes; never overwrite a different file."""
    sys.path.insert(0, str(REPO / "src"))
    from grant_agent.nas_transfer import discover_nas_projects_root
    admission = json.loads(ADMISSION.read_text(encoding="utf-8"))
    if not (admission.get("backup") or {}).get("ok"):
        raise SystemExit("This admission has no verified NAS backup to restore from")
    root, _ = discover_nas_projects_root()
    if root is None:
        raise SystemExit("The NAS is not reachable")
    source = Path(root) / admission["backup"]["nasPath"]
    for key in ("engineBinary", "workerBinary"):
        row = admission[key]
        target = Path(row["path"])
        if target.is_file() and sha256(target) == row["sha256"]:
            continue
        if target.exists():
            raise SystemExit(f"{target} exists and is not the admitted build; move it aside first")
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(".part")
        shutil.copy2(source / target.name, part)
        if sha256(part) != row["sha256"]:
            part.unlink()
            raise SystemExit(f"The NAS copy of {target.name} does not match the admission")
        part.replace(target)
    print(json.dumps({"restored": admission["home"]}))


def main():
    if "--restore" in sys.argv:
        return restore()
    if "--engine-dir" in sys.argv:
        home = Path(sys.argv[sys.argv.index("--engine-dir") + 1])
    else:
        artifacts = json.loads(BUILD.read_text(encoding="utf-8")).get("artifacts") or []
        if not artifacts:
            raise SystemExit("The last build staged no engine; pass --engine-dir")
        home = Path(artifacts[0]["path"]).parent
    ports = os.environ.get("NEYVIA_OBSCURA_PROOF_PORTS", "49025-49029")
    return admit(home.resolve(), ports)


if __name__ == "__main__":
    raise SystemExit(main())

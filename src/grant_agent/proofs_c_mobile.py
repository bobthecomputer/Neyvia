"""Local authoring and package contracts; never claim a compiler/device journey."""
from __future__ import annotations
from .proof_ports import proof_port, proof_text
import hashlib
import json
import plistlib
import tarfile
import zipfile
from pathlib import Path

CONTRACTS = ["proofs-c.mobile.project", "proofs-c.mobile.scope", "proofs-c.mobile.bundle-id",
             "proofs-c.mobile.capsule", "proofs-c.mobile.builder-config", "proofs-c.mobile.compiler-config",
             "proofs-c.mobile.download-digest", "proofs-c.mobile.metadata", "proofs-c.mobile.package",
             "proofs-c.mobile.web-assets", "proofs-c.mobile.error-text", "proofs-c.mobile.backend-wiring"]
STUDIO_CONTRACTS = ["proofs-c.mobile.android-build-verified", "proofs-c.mobile.stop", "proofs-c.mobile.frame-per-platform"]
CONTRACTS = CONTRACTS + STUDIO_CONTRACTS


def check_backend(command, payload, root, result):
    identity = "proofs-c.mobile.backend-wiring"
    if command == "create_ios_app_command":
        bundle = str(payload.get("bundleIdentifier") or payload.get("bundle_identifier") or "").strip()
        target = Path(result["projectRoot"]).resolve()
        require(target.is_relative_to(root.resolve()) and result["bundleIdentifier"] == bundle
                and result["status"]["project"]["recognized"]
                and result["status"]["project"]["bundleIdentifier"] == bundle,
                identity, "create command lost selected root, identity or fresh project recognition")
    elif command == "get_ios_studio_status_command":
        from .ios_studio import _package_metadata
        current = _package_metadata(root)
        require(result["project"]["bundleIdentifier"] == current["bundleIdentifier"]
                and result["project"]["framework"] == current["framework"]
                and result["buildModes"][0]["id"] == "windows-native",
                identity, "status command does not describe selected root")
    else:
        wanted = str(payload.get("minimumIos") or payload.get("minimum_ios") or "16.0").strip()
        require(result["minimumIos"] == wanted and result["distro"] == str(payload.get("distro") or "default").strip(),
                identity, "compiler configuration command lost requested preferences")
    return result


def require(condition, identity, detail):
    if not condition:
        raise ValueError(f"{identity}: {detail}")


def check_project(target, package, config, files):
    require(all((target / name).read_text(encoding="utf-8") == text for name, text in files.items()),
            "proofs-c.mobile.project", "created project differs from requested authoring files")
    require(json.loads((target / "package.json").read_text(encoding="utf-8")) == package
            and package["dependencies"].get("expo") == "~57.0.4"
            and package["dependencies"].get("react-native") == "0.86.0"
            and config["expo"]["ios"]["bundleIdentifier"],
            "proofs-c.mobile.project", "starter dependencies or app identity lost")


def check_config(path, payload, identity):
    require(json.loads(path.read_text(encoding="utf-8")) == payload, identity, "configuration is not durable")
    allowed = ({"schema", "updatedAt", "builder"} if identity.endswith("builder-config") else
               {"schema", "engine", "distro", "minimumIos", "identityFile", "certificateFile", "provisioningProfile", "updatedAt"})
    require(set(payload) <= allowed and not any("password" in key.lower() for key in payload),
            identity, "configuration must store references, never signing passwords")
    if "builder" in payload:
        require(set(payload["builder"]) <= {"label", "host", "user", "port", "remoteRoot", "identityFile",
                "appleTeamId", "knownHostsPolicy", "lastProbe", "lastProbeAt"}, identity, "unexpected builder field")


def check_capsule(path, manifest):
    from .ios_studio import _CAPSULE_EXCLUDED_PARTS, _SECRET_SUFFIXES
    with tarfile.open(path, "r:gz") as archive:
        members = archive.getmembers()
        names = {item.name for item in members}
        require("project" in names and "neyvia-build-manifest.json" in names,
                "proofs-c.mobile.capsule", "capsule lost source or build manifest")
        for item in members:
            parts = Path(item.name).parts
            name = parts[-1]
            require(not (item.issym() or item.islnk()) and not (set(parts[1:]) & _CAPSULE_EXCLUDED_PARTS)
                    and not (name == ".env" or name.startswith(".env.") or Path(name).suffix.lower() in _SECRET_SUFFIXES),
                    "proofs-c.mobile.capsule", "capsule includes generated or confidential content")
        require(json.load(archive.extractfile("neyvia-build-manifest.json")) == manifest,
                "proofs-c.mobile.capsule", "embedded manifest differs from receipt")


def check_plist(path, payload):
    saved = plistlib.loads(path.read_bytes())
    require(saved == payload and saved["CFBundlePackageType"] == "APPL"
            and saved["CFBundleSupportedPlatforms"] == ["iPhoneOS"],
            "proofs-c.mobile.metadata", "iOS metadata differs from requested identity/platform")


def check_package(app_dir, ipa_path):
    expected = {"Payload/" + app_dir.name + "/" + path.relative_to(app_dir).as_posix(): path
                for path in app_dir.rglob("*") if path.is_file() and not path.is_symlink()}
    with zipfile.ZipFile(ipa_path) as archive:
        require(set(archive.namelist()) == set(expected), "proofs-c.mobile.package", "package files/layout differ from app bundle")
        for name, path in expected.items():
            require(archive.read(name) == path.read_bytes(), "proofs-c.mobile.package", "package changed staged bytes")


def check_web_assets(destination, source_text):
    import re
    expected = re.sub(r'''(?P<attr>\b(?:src|href)=['"])/(?!/)''', r"\g<attr>./", source_text)
    bundle_root = destination.parent
    if bundle_root.name == "Resources" and bundle_root.parent.name == "Contents":
        bundle_root = bundle_root.parent.parent
    require(destination.name == "www" and bundle_root.name.endswith(".app")
            and (destination / "index.html").read_text(encoding="utf-8") == expected,
            "proofs-c.mobile.web-assets", "web export escaped bundle or asset links changed")


def self_check(root):
    from . import ios_studio as ios, windows_ios_compiler as compiler
    base = Path(root)
    result = ios.create_ios_app(base, name="Contract Journey", directory="apps/journey",
                               bundle_identifier="com.neyvia.journey", install_dependencies=False)
    project = Path(result["projectRoot"])
    require(result["status"]["project"]["recognized"] and result["status"]["project"]["framework"] == "expo",
            "proofs-c.mobile.project", "real observer cannot recognize the created project")
    cases = [{"id": "create-observe-local-project", "ok": True}]
    for directory, bundle in [("../escape", "com.neyvia.journey"), ("apps/bad", "invalid"),
                              ("apps/bad", "com two.parts"), ("apps/bad", "1com.neyvia.app")]:
        before = sorted(str(p.relative_to(base)) for p in base.rglob("*"))
        try:
            ios.create_ios_app(base, name="Invalid Journey", directory=directory, bundle_identifier=bundle)
        except RuntimeError:
            require(sorted(str(p.relative_to(base)) for p in base.rglob("*")) == before,
                    "proofs-c.mobile.scope", "rejected input wrote authoring state")
        else:
            raise ValueError("Invalid project input accepted")
    cases.append({"id": "invalid-input-preserves-workspace", "ok": True})
    saved = ios.save_ios_builder(project, host="builder.example.invalid", user="builder", port=proof_port(48489),
                                apple_team_id="A1B2C3D4E5")
    require(ios.inspect_ios_studio(project)["builder"] == saved["builder"],
            "proofs-c.mobile.builder-config", "fresh observer lost saved builder metadata")
    saved = compiler.save_windows_ios_config(project, minimum_ios="17.2", distro="default")
    require(compiler.load_windows_ios_config(project)["minimumIos"] == "17.2",
            "proofs-c.mobile.compiler-config", "compiler preference does not survive reload")
    for patch in [{"minimum_ios": "latest"}, {"distro": "bad; command"}, {"engine": "pretend-native"}]:
        path = project / compiler.WINDOWS_IOS_CONFIG
        previous = path.read_bytes()
        try:
            compiler.save_windows_ios_config(project, **patch)
        except RuntimeError:
            require(path.read_bytes() == previous, "proofs-c.mobile.compiler-config", "invalid preference changed durable state")
        else:
            raise ValueError("Invalid compiler preference accepted")
    generated = project / "node_modules" / "generated.js"
    generated.parent.mkdir()
    generated.write_text("generated disposable content", encoding="utf-8")
    capsule = ios.create_ios_build_capsule(project, job_id="local-proof", mode="simulator")
    require(hashlib.sha256(Path(capsule["capsulePath"]).read_bytes()).hexdigest() == capsule["capsuleSha256"],
            "proofs-c.mobile.capsule", "capsule hash differs from actual archive")
    # Confidential-name rejection is exercised without opening any credential file.
    filter_member = ios._capsule_filter(project)
    for name in ["project/.env.production", "project/signing.p12", "project/.git/config"]:
        require(filter_member(tarfile.TarInfo(name)) is None, "proofs-c.mobile.capsule", "excluded name accepted")
    source = base / "release-bytes.bin"
    source.write_bytes(b"local non-network toolchain receipt")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    destination = base / "downloads" / "checked.bin"
    compiler._download_verified(source.as_uri(), destination, digest)
    require(destination.read_bytes() == source.read_bytes(), "proofs-c.mobile.download-digest", "verified bytes differ")
    source.write_bytes(b"changed")
    try:
        compiler._download_verified(source.as_uri(), base / "downloads" / "rejected.bin", digest)
    except RuntimeError:
        require(not (base / "downloads" / "rejected.bin").exists(), "proofs-c.mobile.download-digest", "bad digest promoted")
    else:
        raise ValueError("Changed release bytes accepted")
    export = project / "dist"
    export.mkdir()
    (export / "index.html").write_text('<script src="/assets/app.js"></script>', encoding="utf-8")
    app = base / "staging" / "Journey.app"
    app.mkdir(parents=True)
    compiler._safe_copy_web_assets(project, base / "build", app)
    compiler._write_info_plist(app, executable="NeyviaApp", app_name="Contract Journey",
                               bundle_identifier="com.neyvia.journey", minimum_ios="17.2")
    compiler._zip_payload(app, base / "Journey.ipa")
    require(compiler._clean_error("\x1b[31mLocal failure\x1b[0m", "fallback") == "Local failure",
            "proofs-c.mobile.error-text", "receipt error includes terminal control codes")
    cases.append({"id": "author-configure-package-reload-reject", "ok": True})
    from .web_backend import FluxioWebBackend
    host_root = base / "backend-host"
    host_root.mkdir()
    backend = FluxioWebBackend(host_root, host_root)
    created = backend.dispatch("create_ios_app_command", {"root": str(host_root), "name": "Backend Journey",
        "directory": "apps/backend", "bundleIdentifier": "com.neyvia.backend", "installDependencies": False})
    observed = backend.dispatch("get_ios_studio_status_command", {"root": created["projectRoot"]})
    saved = backend.dispatch("save_windows_ios_config_command", {"root": created["projectRoot"], "distro": "default", "minimumIos": "16.1"})
    require(observed["project"]["recognized"] and observed["readiness"]["windowsPreview"]
            and saved["distro"] == "default" and saved["minimumIos"] == "16.1",
            "proofs-c.mobile.backend-wiring", "real backend authoring/status/preferences journey diverged")
    cases.append({"id": "actual-backend-dispatch-author-observe-configure", "ok": True})
    cases += studio_cases(base / "studio")
    return {"ok": True, "contracts": CONTRACTS, "cases": cases, "scratchRoot": str(base),
            "frontier": ["Native compilation/signing and remote builder deployment require their real hosts."]}


# ------------------------------------------- Mobile Studio jobs: build done, .apk check, Stop, one frame procedure

PROOF_MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="{package}" android:versionCode="1" android:versionName="1.0">
  <application android:hasCode="false" android:label="{label}"/>
</manifest>
"""


def studio_project(root, name):
    """A real starter app made by Mobile Studio's own create, in a scratch workspace."""
    from .neyvia_mobile_studio import create
    from .proofs_local_session_fixture import service_for
    root.mkdir(parents=True, exist_ok=True)
    service, _, _ = service_for(root)
    created = create(service, {"path": str(root / "apps"), "name": name})
    return service, Path(created["created"])


def sdk_package_work(project, tools, *, sign=True):
    """The proof job's work: a real Android package of the app's web files, made with the SDK's own tools (aapt2,
    zipalign, apksigner) through the job's program runner and kept by Mobile Studio's receipt writer. The Gradle route
    needs this PC's Gradle cache, which is not connected, so it is not what runs here; the job, its receipt and the
    check are the product's own."""
    import os
    from . import neyvia_mobile_studio as studio

    def work(step):
        exe = ".exe" if os.name == "nt" else ""
        tools_dir = studio._sdk_tool(tools["sdk"], "aapt2").parent
        android_jar = sorted((Path(tools["sdk"]) / "platforms").glob("android-*"))[-1] / "android.jar"
        info = studio.project_info(project)
        out = project / ".agent_control" / "proof-apk"
        out.mkdir(parents=True, exist_ok=True)
        manifest = out / "AndroidManifest.xml"
        manifest.write_text(PROOF_MANIFEST.format(package=info["androidPackage"], label=info["name"]), encoding="utf-8")
        step("Packaging the web app with aapt2")
        studio._check(studio._run([str(tools_dir / ("aapt2" + exe)), "link", "-o", str(out / "unsigned.apk"), "-I", str(android_jar),
                                   "--manifest", str(manifest), "-A", info["webRoot"], "--min-sdk-version", "24",
                                   "--target-sdk-version", "35"], cwd=out, timeout=300), "aapt2 link")
        step("Aligning the package")
        studio._check(studio._run([str(tools_dir / ("zipalign" + exe)), "-p", "-f", "4", str(out / "unsigned.apk"),
                                   str(out / "aligned.apk")], cwd=out, timeout=120), "zipalign")
        if not sign:
            return studio.record_android_apk(project, out / "aligned.apk", step.job_id)
        keystore = out / "proof-debug.keystore"
        if not keystore.exists():  # Android's public debug-key convention; a scratch key for this proof only
            studio._check(studio._run([str(Path(tools["javaHome"]) / "bin" / ("keytool" + exe)), "-genkeypair", "-keystore",
                                       str(keystore), "-storepass", "android", "-keypass", "android", "-alias", "androiddebugkey",
                                       "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
                                       "-dname", "CN=Android Debug,O=Android,C=US"], cwd=out, timeout=120), "keytool")
        step("Signing with the debug key")
        studio._check(studio._run([str(studio._sdk_tool(tools["sdk"], "apksigner")), "sign", "--ks", str(keystore),
                                   "--ks-pass", "pass:android", "--out", str(out / "app-debug.apk"), str(out / "aligned.apk")],
                                  cwd=out, timeout=300, env=studio._gradle_env(tools)), "apksigner sign")
        return studio.record_android_apk(project, out / "app-debug.apk", step.job_id)
    return work


def check_studio_build(base):
    from copy import deepcopy
    from . import neyvia_mobile_studio as studio
    from .manual_check_proof import evaluate, require as proves
    identity = "proofs-c.mobile.android-build-verified"
    service, project = studio_project(base, "Build Proof")
    tools = studio.android_toolchain(probe_devices=False)
    require(tools["ready"] and studio._sdk_tool(tools["sdk"], "apksigner") and studio._sdk_tool(tools["sdk"], "aapt2"), identity,
            "this PC needs the Android SDK build-tools and Java to prove an Android build")
    blocked = studio.verify_android(project)  # before any build: refused, never invented
    require(blocked["ok"] is False and blocked["status"] == "blocked", identity, "verify claimed a build that never ran")
    started = studio._start_job(service, "build", "android", project, sdk_package_work(project, tools), 300)
    job = started["job"]
    require(started["status"] == "done" and job["status"] == "done" and Path(job["artifact"]).is_file(), identity,
            "the build job did not finish: " + str(job.get("error") or job.get("status")))
    observed = studio.status(service, {"project": str(project)})
    inputs = {"project": str(project), "platform": "android"}
    running, other = deepcopy(observed), deepcopy(observed)
    for row in running["jobs"]:
        if row["id"] == job["id"]:
            row.update(status="running", step="Building")
    for row in other["jobs"]:
        if row["id"] == job["id"]:
            row["id"] = "build-android-another"
    built = proves("mobile-studio", "overview", "build-done", observed, misses=[running, other], inputs=inputs,
                   results={"job": started}, root=base, tool="neyvia.mobile.status", args={"project": str(project.resolve())})
    aapt = studio._sdk_tool(tools["sdk"], "aapt2")
    failed = studio._start_job(service, "build", "android", project, lambda step: studio._check(
        studio._run([str(aapt), "link", "-o", str(base / "none.apk")], timeout=60), "aapt2 link"), 120)
    require(failed["status"] == "failed" and failed["ok"] is False, identity, "a failing build did not read failed")
    after_failure = studio.status(service, {"project": str(project)})
    require(not evaluate("mobile-studio", "overview", "build-done", after_failure, inputs=inputs, results={"job": failed},
                         root=base)["passed"], identity, "build-done passed on a failed job")
    verified = studio.verify_android(project)
    receipt = json.loads(Path(verified["receipt"]).read_text(encoding="utf-8"))
    require(verified["ok"] and verified["jobId"] == job["id"] == receipt["jobId"]
            and verified["package"] == studio.project_info(project)["androidPackage"]
            and verified["artifactSha256"] == hashlib.sha256(Path(verified["artifact"]).read_bytes()).hexdigest() == receipt["artifactSha256"]
            and any(verified["signature"]["schemes"].values()), identity, "the .apk check did not re-read the build")
    _, unsigned_project = studio_project(base / "unsigned", "Unsigned Proof")
    unsigned_job = studio._start_job(service, "build", "android", unsigned_project,
                                     sdk_package_work(unsigned_project, tools, sign=False), 300)
    require(unsigned_job["status"] == "done", identity, "the unsigned package was not built: " + str(unsigned_job.get("error")))
    unsigned = studio.verify_android(unsigned_project)
    require(unsigned["ok"] is False and unsigned["status"] == "unsigned", identity, "an unsigned .apk was called verified")
    checked = proves("mobile-studio", "overview", "apk-verified", verified, misses=[unsigned, blocked],
                     inputs={"project": str(project)}, root=base, tool="neyvia.mobile.verify",
                     args={"platform": "android", "project": str(project.resolve())})
    # Bytes changed after the build are refused, never re-signed or re-recorded.
    apk = Path(verified["artifact"])
    original = apk.read_bytes()
    apk.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    try:
        studio.verify_android(project)
    except ValueError as exc:
        require("differ" in str(exc), identity, "changed .apk bytes were refused for the wrong reason")
    else:
        raise ValueError(identity + ": changed .apk bytes were accepted")
    finally:
        apk.write_bytes(original)
    return {"id": "android-build-done-and-verified", "ok": True, "job": job["id"], "package": verified["package"],
            "schemes": verified["signature"]["schemes"], "certificate": verified["signature"]["certificate"],
            "checks": [built["check"], checked["check"]]}


def check_studio_stop(base):
    import sys
    import time
    from copy import deepcopy
    from types import SimpleNamespace
    import psutil
    from . import neyvia_mobile_studio as studio
    from .cl.mobile_stop_effects import checks_for
    from .manual_check_proof import require as proves
    identity = "proofs-c.mobile.stop"
    service, project = studio_project(base, "Stop Proof")
    child = "import time; time.sleep(300)"
    program = [sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', %r]); time.sleep(300)" % child]

    def work(step):
        step("Running a long program")
        studio._check(studio._run(program, cwd=project, timeout=600), "the long program")
        return {"artifact": ""}
    started = studio._start_job(service, "build", "android", project, work, 0)
    job_id = started["job"]["id"]
    deadline, family = time.monotonic() + 30, []
    while time.monotonic() < deadline:
        programs = [process.pid for process in studio._children.get(job_id) or []]
        try:
            family = [*programs, *[kid.pid for pid in programs for kid in psutil.Process(pid).children(recursive=True)]]
        except psutil.Error:
            family = []
        if len(family) >= 2:
            break
        time.sleep(0.2)
    require(len(family) >= 2, identity, "the job's program and its child did not start")
    before = studio.status(service, {"project": str(project)})
    stopped = studio.stop(service, {"job": job_id})
    ended = {row["pid"] for row in stopped["killed"]}

    def running(pid):
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.Error:
            return False
    require(stopped["ok"] and stopped["workerEnded"] and set(family) <= ended
            and not any(studio._alive(row) for row in stopped["killed"]) and not any(running(pid) for pid in family),
            identity, "Stop left a program the job started running")
    after = studio.status(service, {"project": str(project)})
    row = next(item for item in after["jobs"] if item["id"] == job_id)
    require(row["status"] == "stopped" and row["step"] == "Stopped by you" and not row.get("error"), identity,
            "the stopped job does not read stopped")
    other = deepcopy(after)
    for item in other["jobs"]:
        if item["id"] == job_id:
            item["id"] = "build-android-other"
    proves("mobile-studio", "overview", "job-stopped", after, misses=[before, other], inputs={"project": str(project), "job": job_id},
           root=base, tool="neyvia.mobile.status", args={"project": str(project.resolve())})
    effect = checks_for(SimpleNamespace(gateway=SimpleNamespace(root=base)), "neyvia.mobile.stop", {"job": job_id})[0]["check"]
    require(effect({"job": job_id}, stopped, {"status": "running"}) and not effect({"job": job_id}, stopped, {"status": "done"}),
            identity, "the CL effect check does not read the stopped job")
    again = studio.stop(service, {"job": job_id})
    require(again["ok"] is False and "isn't running any more" in again["error"] and "already stopped" in again["error"], identity,
            "a second stop was not refused in plain words")
    finished = studio._start_job(service, "build", "android", project, lambda step: {"artifact": ""}, 30)
    refused = studio.stop(service, {"job": finished["job"]["id"]})
    require(refused["ok"] is False and "finished" in refused["error"], identity, "stopping a finished job was not refused")
    try:
        studio.stop(service, {"job": "build-android-nothing"})
    except ValueError as exc:
        require("No Mobile Studio job" in str(exc), identity, "an unknown job was refused for the wrong reason")
    else:
        raise ValueError(identity + ": an unknown job was accepted")
    return {"id": "stop-ends-everything-the-job-started", "ok": True, "job": job_id, "ended": sorted(ended)}


def check_studio_frames(base):
    from . import neyvia_mobile_studio as studio
    from .apple_targets import TARGETS
    from .manual_check_proof import require as proves
    service, project = studio_project(base, "Frame Proof")
    seen = {}
    for platform in TARGETS:
        studio.simulate(service, {"project": str(project), "tier": "instant", "platform": platform})
        seen[platform] = studio.status(service, {"project": str(project)})
        require(seen[platform]["frame"]["device"] == TARGETS[platform]["device"], "proofs-c.mobile.frame-per-platform",
                platform + " did not show its own frame")
    for platform, observed in seen.items():
        proves("mobile-studio", "apple-targets", "frame-shown", observed, misses=[seen[other] for other in seen if other != platform],
               inputs={"project": str(project), "platform": platform}, root=base, tool="neyvia.mobile.status")
    return {"id": "one-frame-procedure-per-platform", "ok": True, "platforms": list(seen)}


def studio_cases(base):
    from .contract_gate import wants
    cases = []
    if wants("proofs-c.mobile.android-build-verified"):
        cases.append(check_studio_build(base / "build"))
    if wants("proofs-c.mobile.stop"):
        cases.append(check_studio_stop(base / "stop"))
    if wants("proofs-c.mobile.frame-per-platform"):
        cases.append(check_studio_frames(base / "frames"))
    return cases

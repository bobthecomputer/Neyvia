"""Contracts for the store and the app SDK (plan 37 B17/B18): a mod built into Neyvia can be switched off and stays off,
an installed item rolls back to the exact saved copy of its earlier version, the module map describes each file in the
file's own words, and app_sdk.new makes a counter or a checklist whose JavaScript model and the host's Python mirror
agree. Every case runs in a scratch workspace; nothing touches live data."""
from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

CONTRACTS = ("store.bundled-mod.switch", "store.rollback.saved-copy", "store.broken-mod.isolated", "store.module-map.own-words",
             "store.signed-package.evidence", "app-sdk.templates")
REPO = Path(__file__).resolve().parents[2]


def _require(condition, identity, message):
    if not condition:
        raise ValueError(f"Contract {identity}: {message}")


def _refusal(identity, call, *args):
    try:
        call(*args)
    except (ValueError, PermissionError, RuntimeError, FileExistsError) as error:
        return str(error)
    raise ValueError(f"Contract {identity}: {args!r} was accepted but must be refused")


def checked(cases, identity, contract, case, *args):
    started = time.perf_counter()
    row = {"id": identity, "contracts": [contract], "ok": False, "observed": None}
    cases.append(row)
    try:
        row["observed"] = case(*args)
        row["ok"] = True
    except Exception as error:  # noqa: BLE001 - the record names the failure before the self-check fails
        row["error"] = str(error)[:600]
    finally:
        row["durationMs"] = round((time.perf_counter() - started) * 1000)
    return row["observed"]


# ---------------------------------------------------------------- a built-in mod

def _same_answer(one, other):
    """The same action answer, apart from when it was read: the stamp carries the time to the second, so two calls a second
    apart differed and the check failed about two times in three (18 Dec)."""
    when = {"resultStamp", "whatPersonSees", "uiVisibility"}
    plain = lambda answer: {key: value for key, value in answer.items() if key not in when} if isinstance(answer, dict) else answer  # noqa: E731
    return plain(one) == plain(other)


def check_bundled(root):
    identity = "store.bundled-mod.switch"
    from .module_plugins import manifests
    from .neyvia_workspace_tools import WorkspaceTools
    from .source_marketplace import SourceMarketplace
    service = WorkspaceTools(root)
    try:
        greeted = service.call("mod.hello.greet", {"name": "Sam"})
        row = service.call("marketplace.get", {"id": "hello-module"})["item"]
        _require(row.get("origin") == "bundled" and row.get("builtIn") is True and row.get("state") == "active", identity,
                 f"the built-in hello mod is listed as built in and on: {row}")
        off = service.call("marketplace.set", {"id": "hello-module", "enabled": False})["item"]
        _require(off.get("state") == "disabled" and off.get("builtIn") is True, identity, f"switching it off is answered as off: {off}")
        _require("hello-module" in SourceMarketplace(root).bundled_disabled(), identity, "the choice is saved in the workspace")
        listed = {row["id"]: row for row in manifests(root)}
        _require(listed["hello-module"].get("_enabled") is False, identity, "module_plugins.manifests reads the saved off switch")
        refused = _refusal(identity, service.call, "mod.hello.greet", {"name": "Sam"})
        _require("switched off" in refused and "Marketplace > Installed" in refused, identity,
                 f"its action is refused in plain words that say where to switch it on: {refused}")
        restarted = WorkspaceTools(root)
        try:
            module = restarted.call("modules.get", {"id": "hello-module"})["module"]
            _require(module.get("enabled") is False, identity, "a fresh service (a restart) still reads it as off")
        finally:
            restarted.close()
        removal = _refusal(identity, service.call, "marketplace.remove", {"id": "hello-module"})
        on = service.call("marketplace.set", {"id": "hello-module", "enabled": True})["item"]
        again = service.call("mod.hello.greet", {"name": "Sam"})
        _require(on.get("state") == "active" and _same_answer(again, greeted), identity, "switching it on gives back the same action result")
        _require("hello-module" not in SourceMarketplace(root).bundled_disabled(), identity, "switching on clears the saved choice")
        return {"refusal": refused, "removalRefused": removal, "greeting": again}
    finally:
        service.close()


# ---------------------------------------------------------------- rollback

def _scratch_mod(root, ident, *, keep_paths=False):
    """A copy of apps/hello-module as its own mod. keep_paths leaves the manifest naming hello-module's files (a
    common copy mistake)."""
    source = root / ("src-" + ident)
    shutil.copytree(REPO / "apps" / "hello-module", source, ignore=shutil.ignore_patterns("__pycache__"))
    manifest = json.loads((source / "neyvia.module.json").read_text(encoding="utf-8"))
    manifest.update(id=ident, name=ident.replace("-", " ").title())
    if not keep_paths:
        manifest["files"] = [entry.replace("apps/hello-module/", "apps/" + ident + "/") for entry in manifest["files"]]
    for action in manifest["actions"]:
        action["name"] = action["name"].replace("hello", ident.replace("-", ""))
        if not keep_paths:
            action["file"] = action["file"].replace("apps/hello-module/", "apps/" + ident + "/")
    (source / "neyvia.module.json").write_text(json.dumps(manifest), encoding="utf-8")
    return source


# ---------------------------------------------------------------- a broken mod stays on its own

def check_broken(root):
    identity = "store.broken-mod.isolated"
    from .module_plugins import manifests
    from .neyvia_workspace_tools import WorkspaceTools
    from .source_marketplace import SourceMarketplace
    market = SourceMarketplace(root)
    copied = _refusal(identity, market.install, str(_scratch_mod(root, "copied-wrong", keep_paths=True)))
    _require("names files its folder doesn't have" in copied and "apps/hello-module/greeting.py" in copied, identity,
             f"a manifest naming another mod's files is refused at install, naming the file: {copied}")
    _require(not any(item["id"] == "copied-wrong" for item in market.catalog()["items"]), identity, "nothing was installed")
    good = market.install(str(_scratch_mod(root, "breaks-later")))["item"]
    market.set_enabled("breaks-later", True)
    service = WorkspaceTools(root)
    try:
        _require(service.call("mod.breakslater.greet", {"name": "Sam"}).get("greeting") == "Hello, Sam!", identity, "the installed copy works")
        (Path(good["targetPath"]) / "greeting.py").unlink()
        listed = {row["id"] for row in manifests(root)}
        _require("breaks-later" not in listed and "hello-module" in listed, identity, "a mod whose files went missing is left out, the others stay")
        _require(service.call("mod.hello.greet", {"name": "Sam"}).get("greeting") == "Hello, Sam!", identity, "other mods' actions still run")
        state = service.call("marketplace.get", {"id": "breaks-later"})["item"]["state"]
        _require(state == "integrity-blocked", identity, f"the store shows it as changed on disk: {state}")
        gone = _refusal(identity, service.call, "mod.breakslater.greet", {"name": "Sam"})
        return {"copiedRefused": copied, "brokenState": state, "brokenAction": gone}
    finally:
        service.close()


def check_rollback(root):
    identity = "store.rollback.saved-copy"
    from .source_marketplace import SourceMarketplace
    market = SourceMarketplace(root)
    source = _scratch_mod(root, "store-proof")
    first = market.install(str(source))["item"]
    plain = _refusal(identity, market.rollback, "store-proof")
    _require("no earlier version" in plain, identity, f"an item with one version says it has nothing to go back to: {plain}")
    greeting = source / "greeting.py"
    v1_text = greeting.read_text(encoding="utf-8")
    greeting.write_text(v1_text + "\n# second version\n", encoding="utf-8")
    review = market.update("store-proof", preview=True)
    _require(review["available"] and market.catalog()["items"][0]["version"] == first["version"], identity,
             "preview reports the new files without changing the installed version")
    second = market.call("update", review["apply"])["item"]
    _require(second["version"] != first["version"] and second.get("previousVersion") == first["version"], identity,
             f"an update keeps the earlier version id: {second}")
    back = market.rollback("store-proof")
    item = back["item"]
    _require(back.get("fromVersion") == second["version"] and back.get("toVersion") == first["version"], identity,
             f"the answer names both versions: {back}")
    _require(item["version"] == first["version"] and item.get("previousVersion") == second["version"], identity,
             "the earlier version is current and the newer one becomes the one to go back to")
    target = Path(item["targetPath"])
    _require((target / "greeting.py").read_text(encoding="utf-8") == v1_text, identity, "the running copy holds the earlier bytes")
    _require(item["state"] == second["state"], identity, f"on/off is kept: {first['state']} / {second['state']} / {item['state']}")
    forward = market.rollback("store-proof")["item"]
    _require(forward["version"] == second["version"], identity, "rolling back again returns to the newer version")
    saved = market.store / "items" / "store-proof" / "versions" / first["version"] / "greeting.py"
    saved.write_text("tampered\n", encoding="utf-8")
    tampered = _refusal(identity, market.rollback, "store-proof")
    _require("changed on disk" in tampered, identity, f"a saved copy that no longer matches its version id is refused: {tampered}")
    current = next(row for row in market.catalog()["items"] if row["id"] == "store-proof")
    _require(current["version"] == second["version"], identity, "a refused rollback changes nothing")
    unknown = _refusal(identity, market.rollback, "not-installed")
    return {"versions": [first["version"], second["version"]], "tamperedRefused": tampered, "unknown": unknown, "single": plain}


# ---------------------------------------------------------------- signed packages

_SIGNED_NODE = r"""
const model = await import('file:///' + process.argv[1].replace(/\\/g, '/'));
const rows = JSON.parse(process.argv[2]);
console.log(JSON.stringify(rows.map(row => ({evidence: model.packageEvidence(row), state: model.storeState(row)}))));
"""


def check_signed(root):
    """Given installed-catalog snapshots (a host without cosign can't sign a real package), the store's signed rows keep
    the host's evidence, an unknown catalog format fails closed, and a refused activation is said with its reasons."""
    identity = "store.signed-package.evidence"
    from .module_marketplace import ModuleMarketplace
    from .source_marketplace import SourceMarketplace
    held = {"moduleId": "evidence-held", "version": "1.0.0", "state": "installed", "runtime": {"entrypoint": "index.html"},
            "publisherTrust": {"state": "untrusted", "trusted": False, "detail": "Publisher key is not in the trust list"},
            "signatureReceipt": {"state": "missing"}, "staging": {"state": "none"},
            "securityErrors": ["cosign bundle missing"], "actions": {"activate": True},
            "activationBlockedBy": ["oci-staged-activation-required"]}
    quiet = {"moduleId": "clean-off", "version": "1.0.0", "state": "disabled", "runtime": {"entrypoint": "index.html"},
             "actions": {"activate": True}}
    snapshot = {"catalog": {"schema": "neyvia.installed-module-catalog/v1", "modules": [held, quiet]}}
    asked = []
    refusal = {"activated": False, "blockedBy": ["cosign-bundle-verification", "publisher-trust"],
               "securityEvidenceErrors": ["no cosign bundle for 1.0.0"]}
    real = ModuleMarketplace.installed_catalog, ModuleMarketplace.activate_installed_module
    ModuleMarketplace.installed_catalog = lambda self, **_: json.loads(json.dumps(snapshot["catalog"]))
    ModuleMarketplace.activate_installed_module = lambda self, module_id, **kw: asked.append((module_id, kw)) or dict(refusal)
    try:
        market = SourceMarketplace(root)
        rows = {row["id"]: row for row in market.signed_rows()}
        listed = {row["id"] for row in market.call("list", {})["items"]}
        _require({"evidence-held", "clean-off"} <= listed, identity, f"signed packages are listed in the store: {sorted(listed)}")
        row = rows["evidence-held"]
        for key in ("publisherTrust", "signatureReceipt", "staging", "activationBlockedBy", "securityErrors"):
            _require(row.get(key) == held[key], identity, f"{key} reaches the store unchanged: {row.get(key)!r}")
        _require(row["unavailableReason"] == "cosign bundle missing" and row["canOpen"] is False and row["origin"] == "signed",
                 identity, f"a package with a security error is held with that reason and can't open: {row}")
        blocked = _refusal(identity, market.call, "set", {"id": "clean-off", "enabled": True})
        _require(blocked.startswith("Activation blocked: ") and all(word in blocked for word in [*refusal["blockedBy"], *refusal["securityEvidenceErrors"]]),
                 identity, f"a refused activation names every host reason: {blocked}")
        _require(asked == [("clean-off", {"requested_by": "marketplace"})], identity, f"switching on asks the signed host once: {asked}")
        refusal.update(blockedBy=[], securityEvidenceErrors=[])
        bare = _refusal(identity, market.call, "set", {"id": "clean-off", "enabled": True})
        _require(bare == "Activation did not complete", identity, f"a refusal without reasons still isn't answered as Off: {bare}")
        snapshot["catalog"] = {"schema": "neyvia.installed-module-catalog/v9", "modules": [held, quiet]}
        unknown = _refusal(identity, market.call, "list", {})
        _require("isn't supported" in unknown, identity, f"an unknown catalog format fails closed, nothing listed: {unknown}")
    finally:
        ModuleMarketplace.installed_catalog, ModuleMarketplace.activate_installed_module = real
    done = subprocess.run(["node", "--input-type=module", "-e", _SIGNED_NODE, str(REPO / "web/src/neyvia/neyviaSourceStoreModel.js"),
                           json.dumps([row, rows["clean-off"]])], capture_output=True, text=True, timeout=60)
    _require(done.returncode == 0, identity, "node runs the store model: " + done.stderr[-400:])
    shown = json.loads(done.stdout)
    evidence = {item["label"]: item["value"] for item in shown[0]["evidence"]}
    _require(evidence == {"Publisher trust": held["publisherTrust"]["detail"], "Signature": "missing", "Staged activation": "none",
                          "Runtime": "oci-staged-activation-required"}, identity, f"the card shows the host's evidence: {evidence}")
    _require(shown[0]["state"]["id"] == "blocked", identity, f"the held package's card says it can't run: {shown[0]['state']}")
    missing = [item["value"] for item in shown[1]["evidence"][:3]]
    _require(missing == ["Not reported"] * 3, identity, f"missing evidence is never shown as verified: {missing}")
    return {"evidence": evidence, "missing": missing, "activationRefused": blocked, "bareRefusal": bare, "unknownSchema": unknown}


# ---------------------------------------------------------------- module map

def _python_said(path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    doc = ast.get_docstring(tree)
    if not (doc and doc.strip()):
        doc = next((ast.get_docstring(node) for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    and ast.get_docstring(node)), None)
    return doc.splitlines()[0].strip()[:240] if doc and doc.strip() else None


def check_module_map():
    identity = "store.module-map.own-words"
    from .module_plugins import manifests
    registry = json.loads((REPO / "config/neyvia.modules.json").read_text(encoding="utf-8"))
    rows = registry["modules"]
    from .module_map import documentation
    docs = documentation(registry)
    names = [str(path).casefold() for path in docs]
    _require(len(names) == len(set(names)), identity, "generated documents have unique paths on Windows")
    for row in rows:
        own = next(content for path, content in docs.items() if path.name == "README.md" and path.parent.name.casefold() == row["id"].casefold())
        _require("# " + row["name"] + "\n" in own and row["purpose"].rstrip() in own, identity,
                 "shared document keeps each module's own words: " + row["id"])
    filler = [row["id"] for row in rows if re.fullmatch(r"Provides .+ in Neyvia\.", row["purpose"] or "")]
    _require(not filler, identity, f"no generated filler purposes: {filler[:5]}")
    phantom = [row["id"] for row in rows if row.get("ownerSurface") == "Settings / Modules"]
    _require(not phantom, identity, f"no row names the Settings / Modules surface, which does not exist: {phantom[:5]}")
    plugins = {row["id"] for row in manifests()}
    compared = mismatched = 0
    for row in rows:
        if row["id"] in plugins or len(row["files"]) != 1 or not row["files"][0].endswith(".py"):
            continue
        path = REPO / row["files"][0]
        try:
            said = _python_said(path)
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        if said:
            compared += 1
            if row["purpose"] != said:
                mismatched += 1
                _require(mismatched < 1, identity, f"{row['id']}: the purpose is the file's first docstring line ({said!r}), not {row['purpose']!r}")
    _require(compared >= 200, identity, f"enough single-file Python rows were compared: {compared}")
    surfaces = {row["id"]: row["ownerSurface"] for row in manifests()}
    _require(all(surfaces.values()) and "Settings / Modules" not in surfaces.values(), identity, f"every mod names a surface that exists: {surfaces}")
    return {"rows": len(rows), "pythonRowsCompared": compared, "modSurfaces": sorted(set(surfaces.values()))}


# ---------------------------------------------------------------- app SDK templates

_NODE = r"""
const [counter, checklist] = await Promise.all([process.argv[1], process.argv[2]].map(p => import('file:///' + p.replace(/\\/g, '/'))));
let s = checklist.initial; const states = [];
for (const [name, args] of JSON.parse(process.argv[3])) { s = checklist.reducer(s, name, args); states.push(s); }
const bad = JSON.parse(process.argv[4]).map(state => checklist.check(state));
let refused = ''; try { checklist.reducer(s, 'toggle', {id: 'nope'}); } catch (error) { refused = error.message; }
console.log(JSON.stringify({states, bad, refused, counter: counter.reducer({count: 0}, 'increment', {}), counterCheck: counter.check({count: -1}), checklistInitial: checklist.initial}));
"""


def check_templates(root):
    identity = "app-sdk.templates"
    from . import app_sdk
    made = app_sdk.new_app(root, {"path": "list", "name": "Shopping", "kind": "web", "template": "checklist"})
    plain = app_sdk.new_app(root, {"path": "count", "name": "Count", "kind": "pwa"})
    _require(made.get("template") == "checklist" and plain.get("template") == "counter", identity, "the template is chosen, counter when left out")
    project = root / "list"
    described = app_sdk.describe_app(root, {"project": "list"})
    _require(described["app"].get("template") == "checklist" and described["contract"].get("template") == "checklist", identity,
             "neyvia.app.json and the host contract name the template")
    _require(app_sdk.state_api(project) == {"items": [], "nextId": 1, "revision": 0}, identity, "a new checklist starts empty at revision 0")
    model = (project / "www" / "model.js").read_text(encoding="utf-8")
    _require(model == (REPO / "config/app_sdk/checklist/model.js").read_text(encoding="utf-8"), identity,
             "the project's model is the checklist template's model, byte for byte")
    _require("app.checklist" in described["manual"] and '"add"|"toggle"|"remove"|"clear-done"|"clear"' in described["manual"], identity,
             "the generated manual names the checklist procedure and its actions")
    refused = _refusal(identity, app_sdk.new_app, root, {"path": "desk", "name": "Desk", "kind": "desktop", "template": "checklist"})
    unknown = _refusal(identity, app_sdk.new_app, root, {"path": "other", "name": "Other", "kind": "web", "template": "kanban"})
    _require(not (root / "desk").exists() and not (root / "other").exists(), identity, "a refused template leaves no folder behind")
    steps = [["add", {"text": "Buy milk"}], ["add", {"text": "  Call Sam  "}], ["toggle", {"id": "i1"}], ["remove", {"id": "i2"}],
             ["add", {"text": "Post the letter"}], ["clear-done", {}]]
    bad = [{"items": [{"id": "a", "text": "", "done": False}], "nextId": 2}, {"items": [], "nextId": 0},
           {"items": [{"id": "a", "text": "x", "done": False}, {"id": "a", "text": "y", "done": False}], "nextId": 3},
           {"items": [{"id": "a", "text": "x", "done": "yes"}], "nextId": 2}, {"items": [], "nextId": 1}]
    done = subprocess.run(["node", "--input-type=module", "-e", _NODE, str(REPO / "config/app_sdk/web/model.js"),
                           str(REPO / "config/app_sdk/checklist/model.js"), json.dumps(steps), json.dumps(bad)],
                          capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=root)
    _require(done.returncode == 0, identity, "node runs the JavaScript models: " + done.stderr[-400:])
    js = json.loads(done.stdout)
    state, mirrored = {"items": [], "nextId": 1}, []
    for name, args in steps:
        state = app_sdk._checklist_reduce(state, name, args)
        mirrored.append(state)
    _require(js["states"] == mirrored, identity, "every checklist action gives the same state in the app's model and the host's mirror")
    _require(js["bad"] == [app_sdk._checklist_check(row) for row in bad] and all(js["bad"][:4]) and js["bad"][4] == "", identity,
             f"the app and the host refuse the same broken lists with the same words: {js['bad']}")
    _require(js["refused"] == "There is no item nope", identity, "an unknown item is refused by name")
    _require(js["counter"] == {"count": 1} and js["counterCheck"] and app_sdk._counter_check({"count": -1}), identity, "the counter keeps its invariant")
    receipt = app_sdk.commit_api(project, {"expectedRevision": 0, "state": mirrored[0]})
    _require(receipt["after"] == {**mirrored[0], "revision": 1} and app_sdk.state_api(project) == receipt["after"], identity, "a valid change is saved")
    broken = _refusal(identity, app_sdk.commit_api, project, {"expectedRevision": 1, "state": bad[0]})
    _require(broken == "An item is 1 to 200 characters" and app_sdk.state_api(project)["revision"] == 1, identity,
             "the host refuses a change the checklist's own check refuses and keeps the saved state")
    return {"desktopRefused": refused, "unknownRefused": unknown, "hostRefusal": broken, "finalState": mirrored[-1]}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    base = Path(scratch or tempfile.mkdtemp(prefix="proofs-store-")).resolve()
    cases = []
    if wants("store.bundled-mod.switch"):
        root = base / "bundled"
        root.mkdir(parents=True, exist_ok=True)
        checked(cases, "store.bundled", "store.bundled-mod.switch", check_bundled, root)
    if wants("store.rollback.saved-copy"):
        root = base / "rollback"
        root.mkdir(parents=True, exist_ok=True)
        checked(cases, "store.rollback", "store.rollback.saved-copy", check_rollback, root)
    if wants("store.broken-mod.isolated"):
        root = base / "broken"
        root.mkdir(parents=True, exist_ok=True)
        checked(cases, "store.broken", "store.broken-mod.isolated", check_broken, root)
    if wants("store.signed-package.evidence"):
        root = base / "signed"
        root.mkdir(parents=True, exist_ok=True)
        checked(cases, "store.signed", "store.signed-package.evidence", check_signed, root)
    if wants("store.module-map.own-words"):
        checked(cases, "store.module-map", "store.module-map.own-words", check_module_map)
    if wants("app-sdk.templates"):
        root = base / "sdk"
        root.mkdir(parents=True, exist_ok=True)
        checked(cases, "app-sdk.templates", "app-sdk.templates", check_templates, root)
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": sorted({c for case in cases if case["ok"] for c in case["contracts"]})}

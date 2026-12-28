"""Art-direction contracts checked where the effect happens (src/grant_agent/neyvia_design_taste.py and the chat card model).

Scratch state root only. No network: the picture search replays a recorded result (config/design_taste/pictures-ostend.json)
through the module's node runner, thumbnails come from a stub, and the download step is simulated inside the scratch
project. The direction deal runs the vendored library offline; the page check renders loopback pages in Neyvia's own
headless Chromium.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
from pathlib import Path
from unittest import mock

CONTRACTS = ("design-taste.directions.dealt", "design-taste.pictures.recorded", "design-taste.pictures.confined",
             "design-taste.check.rules", "design-taste.card.harness-shapes", "design-taste.registered", "design-taste.default.public-pages",
             "design-taste.render-checks.positive", "design-taste.directions.again", "design-taste.check.card",
             "design.touch.coarse-targets", "design-taste.directions.job", "design-taste.look.journey")
REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "config/design_taste/pictures-ostend.json"
MODEL = REPO / "web/src/neyvia/next/nxDesignTasteModel.js"
TOUCH_CSS = REPO / "web/src/neyvia/next/nxTouch.css"
TOUCH_SHELL = REPO / "web/src/neyvia/next/NxShell.jsx"
TOOLS = ("design.directions", "design.pictures", "design.pictures.get", "design.pictures.credits", "design.check", "design.read")
MUTABILITY = {"design.directions": "none", "design.pictures": "read", "design.pictures.get": "artifact_write",
              "design.pictures.credits": "read", "design.check": "read", "design.read": "read"}
SAFE = {"cc0", "pd", "by", "by-sa"}
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e2263d2c0000000049454e44ae426082")


def _require(condition, identity, message):
    if not condition:
        raise ValueError(f"Contract {identity}: {message}")


def _refused(identity, message, fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise ValueError(f"Contract {identity}: {message}")


# ---------------------------------------------------------------- design.directions

def check_dealt(options_a, options_b, chosen, roles, home_before, home_after, store):
    """Three distinct, complete directions; a seed deals the same three; the chosen sheet and history stay in Neyvia's state."""
    identity = "design-taste.directions.dealt"
    ids = [row["id"] for row in options_a["options"]]
    _require(list(options_a)[:2] == ["ok", "dealId"] and re.fullmatch(r"dir-[0-9a-f]{12}", options_a["dealId"]), identity,
             "the result must name its dir-<12 hex> id first")
    _require(len(ids) == 3 and len(set(ids)) == 3, identity, "a deal must offer three distinct directions")
    _require(ids == [row["id"] for row in options_b["options"]], identity, "the same seed must deal the same three directions")
    for row in options_a["options"]:
        faces = (row.get("type") or {})
        palette = row.get("palette") or {}
        _require(row.get("idea") and row.get("composition") and (row.get("hero") or {}).get("name"), identity,
                 f"{row['id']} must carry an idea, a composition and a hero")
        _require((faces.get("display") or {}).get("family") and (faces.get("text") or {}).get("family"), identity,
                 f"{row['id']} must name display and text typefaces")
        _require(all(re.fullmatch(r"#[0-9a-fA-F]{6}", str(palette.get(key) or "")) for key in ("bg", "ink", "accent")), identity,
                 f"{row['id']} must give its palette in hex")
        dealt_roles = [section.get("role") for section in row.get("sections") or []]
        _require(dealt_roles == roles, identity, f"{row['id']} must deal one section per requested role, in order (got {dealt_roles})")
    sheet = Path(chosen["sheetPath"])
    _require(chosen["chosen"]["id"] == ids[0] and sheet.is_file() and sheet.stat().st_size > 2000, identity,
             "choosing a direction must write its full sheet")
    _require(str(sheet.resolve()).startswith(str(store.resolve())), identity, "the sheet must be kept in Neyvia's state")
    _require((store / "history.json").is_file(), identity, "the deal history must be kept in Neyvia's state")
    _require(home_before == home_after, identity, "nothing may be written to ~/.taste-skill")


def _directions(root):
    from . import neyvia_design_taste as d
    identity = "design-taste.directions.dealt"
    store = d._store(root)
    home = Path.home() / ".taste-skill"
    stamp = lambda: sorted((p.name, p.stat().st_mtime_ns) for p in home.rglob("*")) if home.exists() else None
    before = stamp()
    roles = ["about", "gallery", "contact"]
    args = {"brief": "A grey-shrimp stall on the Vistrap in Ostend", "sector": "restaurant", "sections": roles, "seed": 4242}
    _refused(identity, "an unknown sector must be refused", d.directions, root, {**args, "sector": "shrimp"})
    _refused(identity, "unknown fields must be refused", d.directions, root, {**args, "colour": "blue"})
    first = d.directions(root, args)
    _require(not (store / "history.json").exists(), identity, "previews must never add to the deal history")
    second = d.directions(root, args)
    chosen = d.directions(root, {**args, "direction": first["options"][0]["id"]})
    check_dealt(first, second, chosen, roles, before, stamp(), store)
    record = d.read(root, chosen["dealId"])
    _require(record["kind"] == "directions" and record["chosen"]["id"] == first["options"][0]["id"], identity,
             "the chosen deal must read back by its id")
    return {"dealt": [row["id"] for row in first["options"]], "chosen": chosen["chosen"]["id"], "seed": first["seed"]}


# ---------------------------------------------------------------- design.pictures (recorded search)

def check_recorded(result, record, payload):
    """Every safe-licence row of the recorded search, complete and cleaned; the saved search reads back the same."""
    identity = "design-taste.pictures.recorded"
    _require(list(result)[0] == "searchId" and re.fullmatch(r"pics-[0-9a-f]{12}", result["searchId"]), identity,
             "the result must name its pics-<12 hex> searchId first")
    safe = [item["ref"] for source in payload["sources"] for item in source.get("items") or [] if item.get("license") in SAFE]
    _require([row["ref"] for row in result["items"]] == safe, identity, "exactly the CC0, public domain, CC BY and CC BY-SA rows must be kept")
    for row in result["items"]:
        for key in ("ref", "image", "page", "creator", "licence", "credit", "title"):
            _require(row.get(key), identity, f"{row.get('ref')} lacks {key}")
        _require(row.get("width") or row.get("duration"), identity, f"{row['ref']} lacks its size")
        _require("QS:" not in row["title"] and "QS:" not in row["credit"], identity, f"{row['ref']} keeps Wikidata label junk in its title")
        _require(row["credit"].startswith('"') and " via " in row["credit"], identity, f"{row['ref']} lacks a one-line credit")
    _require(record["kind"] == "pictures" and [row["ref"] for row in record["items"]] == safe and record["count"] == len(safe), identity,
             "the saved search must read back with the same rows")


def _search(root, project, payload):
    """design.pictures over the recorded result, with one non-commercial row and one failed source added."""
    from . import neyvia_design_taste as d
    identity = "design-taste.pictures.recorded"
    payload = json.loads(json.dumps(payload))
    payload["sources"][0]["items"].append({**payload["sources"][0]["items"][0], "ref": "openverse:proof-noncommercial", "license": "by-nc"})
    payload["sources"].append({"source": "met", "name": "The Met", "error": "proof: source offline", "items": []})
    calls = []

    def node(args, **kwargs):
        calls.append(args)
        _require("--json" in args, identity, "the search must ask assets.mjs for JSON")
        return {"code": 0, "stdout": json.dumps(payload), "stderr": ""}

    with mock.patch.object(d, "_run_node", node), mock.patch.object(d, "_fetch", lambda url, timeout=10.0: PNG):
        result = d.pictures(root, {"query": "ostend harbour", "project": str(project)})
    record = d.read(root, result["searchId"])
    check_recorded(result, record, json.loads(FIXTURE.read_text(encoding="utf-8")))
    _require(all(row.get("thumbPath") and Path(row["thumbPath"]).is_file() and str(Path(row["thumbPath"]).resolve()).startswith(str(d._store(root).resolve()))
                 for row in result["items"]), identity, "thumbnails must be cached under Neyvia's state")
    _require(result["failedSources"] == [{"source": "The Met", "error": "proof: source offline"}], identity,
             "a failed source must be reported, not fail the search")
    _refused(identity, "unknown fields must be refused", d.pictures, root, {"query": "x", "colour": "red"})
    thumb = d.request(type("B", (), {"root": root})(), {"op": "thumb", "id": result["searchId"], "ref": result["items"][0]["ref"]})
    _require(str(thumb.get("dataUrl") or "").startswith("data:image/png;base64,"), identity, "the chat card must get the cached thumbnail as a data URL")
    return {"searchId": result["searchId"], "kept": len(result["items"]), "droppedNonCommercial": True, "nodeCalls": len(calls)}, result


# ---------------------------------------------------------------- design.pictures.get / credits (confined)

def check_confined(saved, project, target, credits_result, record, ref):
    identity = "design-taste.pictures.confined"
    _require(saved["ok"] and len(saved["saved"]) == 1, identity, "the simulated download must be reported as saved")
    path = Path(saved["saved"][0]["path"]).resolve()
    _require(os.path.commonpath([str(path), str(target.resolve())]) == str(target.resolve()) and path.is_file(), identity,
             "the download must land inside the target folder")
    _require(Path(saved["creditsFile"]).resolve() == (target / "credits.json").resolve(), identity, "credits.json must sit next to the pictures")
    rows = json.loads((target / "credits.json").read_text(encoding="utf-8"))
    _require(all("QS:" not in str(row.get("title")) and "QS:" not in str(row.get("credit")) for row in rows), identity,
             "credits.json titles must be cleaned")
    _require(credits_result["count"] == 1 and credits_result["footerHtml"].startswith('<p class="credits">') and credits_result["report"],
             identity, "design.pictures.credits must read the credit back as a footer line and a report list")
    _require(credits_result["missing"] == ["assets/gone.jpg"], identity, "a recorded file that is missing must be flagged")
    _require((record.get("used") or {}).get(ref, {}).get("file") == saved["saved"][0]["file"], identity, "the search record must mark the picture used")


def _confined(root, project, search):
    from . import neyvia_design_taste as d
    identity = "design-taste.pictures.confined"
    item = search["items"][0]
    ref = item["ref"]
    outside = project.parent / "outside"
    outside.mkdir(exist_ok=True)
    base = {"refs": [ref], "project": str(project)}
    _refused(identity, "a relative project must be refused", d.get, root, {**base, "project": "site"})
    _refused(identity, "a target with .. must be refused", d.get, root, {**base, "to": "../outside"})
    _refused(identity, "an absolute target must be refused", d.get, root, {**base, "to": str(outside)})
    _refused(identity, "a malformed ref must be refused", d.get, root, {**base, "refs": ["https://example.com/a.jpg"]})
    link = project / "linked"
    try:
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True, check=True,
                           creationflags=0x08000000)
        else:
            link.symlink_to(outside, target_is_directory=True)
        _refused(identity, "a target through a junction or link must be refused", d.get, root, {**base, "to": "linked"})
        junction = True
    except (OSError, subprocess.CalledProcessError):
        junction = False
    finally:
        if link.exists() or link.is_symlink():
            os.rmdir(link) if os.name == "nt" else link.unlink()

    def node(args, *, cwd, **kwargs):
        # what assets.mjs --get does: write the picture under --to and append its credit, title as the source gave it
        _require("--get" in args and Path(cwd).resolve() == project.resolve(), identity, "the download must run in the project folder")
        folder = Path(cwd) / args[args.index("--to") + 1]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "harbour.jpg").write_bytes(PNG)
        rows = [{"ref": ref, "file": f"{args[args.index('--to') + 1]}/harbour.jpg", "title": "Dutch: Haven title QS:P1476,nl:'Haven'",
                 "creator": item.get("creator"), "license": "CC0", "licenseUrl": "https://creativecommons.org/publicdomain/zero/1.0/",
                 "page": item.get("page"), "via": "Wikimedia Commons", "credit": "\"Haven title QS:P1476\" CC0", "media": "image"},
                {"ref": "commons:1", "file": "assets/gone.jpg", "title": "Gone", "license": "CC0", "page": "https://commons.wikimedia.org/x"}]
        (folder / "credits.json").write_text(json.dumps(rows), encoding="utf-8")
        return {"code": 0, "stdout": "", "stderr": ""}

    with mock.patch.object(d, "_run_node", node):
        backend = type("B", (), {"root": root})()
        used = d.request(backend, {"op": "use", "id": search["searchId"], "ref": ref, "project": str(project)})
    target = project / "assets"
    credits_result = d.credits(root, {"project": str(project)})
    check_confined(used, project, target, credits_result, d.read(root, search["searchId"]), ref)
    _require(used["saved"][0]["file"] == "assets/haven.jpg" and used["record"]["used"][ref]["file"] == "assets/haven.jpg", identity,
             "the picture must be renamed after its cleaned title and Use this must return the card's updated record")
    _require(not any(outside.iterdir()), identity, "nothing may be written outside the project")
    return {"saved": used["saved"][0]["file"], "junctionRefused": junction, "missingFlagged": credits_result["missing"]}


# ---------------------------------------------------------------- design.check

TELL = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Tell</title>
<style>
body{margin:0;font:17px/1.5 Georgia,serif;color:#111;background:#f4f4f2}
header,section{padding:64px 32px;max-width:1100px;margin:0 auto}
.eyebrow{font-size:12px;letter-spacing:.2em;text-transform:uppercase;color:#555;margin:0 0 8px}
h1{font-size:64px;line-height:1.05;margin:0 0 16px;max-width:900px}
h2{font-size:40px;margin:0 0 12px}
.promo{background:linear-gradient(135deg,#dfe7ff,#ffe3ec)}
.card{box-shadow:0 8px 24px rgba(0,0,0,.18);background:#fff;padding:24px;border-radius:12px;margin:12px 0}
hr{border:0;border-top:1px solid #ccc;margin:24px 0}
.rule{border-bottom:1px solid #ddd;padding:12px 0}
a.btn{display:inline-block;padding:14px 22px;background:#111;color:#fff;text-decoration:none}
</style></head><body>
<header><p class="eyebrow">New &middot; harbour kitchen</p>
<h1>Fresh fish from the harbour boats served to ten guests at one long counter every single evening of the week</h1>
<p>Open when the boats come in.</p><a class="btn" href="#book">Book a seat →</a>
<a href="#menu">Menu →</a> <a href="#visit">Visit →</a></header>
<div class="ticker"><span>Harbour kitchen</span> <span>Harbour kitchen</span></div>
<img src="absent.jpg" width="100" height="100" alt="Today's catch">
<hr>
<section class="promo"><p class="eyebrow">The menu</p><h2>What the boats brought</h2>
<div class="card"><p class="rule">Grey shrimp croquettes</p><p class="rule">Sole meuniere</p><p class="rule">Herring, onion, rye</p></div></section>
<hr>
<section><p class="eyebrow">Visit</p><h2>Find us</h2><div class="card"><p>Visserskaai, Ostend</p></div></section>
</body></html>"""

PLAIN = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Plain</title>
<style>
body{margin:0;font:18px/1.5 Georgia,serif;color:#101418;background:#e9eef0}
header{min-height:90vh;padding:48px 32px;background:#1f3a4a;color:#f3f6f7;display:flex;flex-direction:column;justify-content:flex-end}
h1{font-size:9vw;line-height:.95;margin:0 0 24px;letter-spacing:-.03em}
h2{font-size:56px;line-height:1;margin:0 0 24px}
section{padding:160px 32px;min-height:70vh}
section.alt{background:#d5dfe3}
a.btn{display:inline-block;padding:16px 24px;background:#f3f6f7;color:#101418;text-decoration:none;align-self:flex-start;min-height:44px;box-sizing:border-box}
ul{list-style:none;padding:0;font-size:28px;line-height:1.4}
</style></head><body>
<header><h1>Ten seats, one tide</h1><p>A fish counter on the Visserskaai, open when the boats come in.</p><a class="btn" href="#book">Book a seat</a></header>
<section><h2>What the boats brought</h2><ul><li>Grey shrimp croquettes, 14</li><li>Sole meuniere, 32</li><li>Herring, onion, rye, 11</li></ul></section>
<section class="alt" id="book"><h2>Visserskaai 12, Ostend</h2><p>Write to book a seat: one table of ten, from six in the evening.</p></section>
</body></html>"""

TELL_RULES = ("eyebrow", "gradient", "shadow", "hairline", "headline-lines")


def check_rules(tell, plain, launches):
    identity = "design-taste.check.rules"
    failed = lambda report: {row["id"] for row in report["findings"] if row.get("level") == "FAIL"}
    _require(re.fullmatch(r"chk-[0-9a-f]{12}", tell["checkId"] or "") and not tell["errors"], identity, "the check must name a chk- id and measure the page")
    observed = {row["id"] for row in tell["findings"]}
    _require(set(TELL_RULES) <= observed, identity, "Missing measured signals: " + str(set(TELL_RULES) - observed))
    for width in ("390", "1440"):
        counts = tell["measured"][width]["repetition"]
        _require(counts["arrowControls"] == counts["textControls"] == 3 and counts["repeatedBands"] == 1,
                 identity, f"Unexpected repetition measurements at {width}: {counts}")
    _require({"repeated-arrows", "repeated-ticker"} <= observed and not set(TELL_RULES) & failed(tell),
             identity, "Style cues must remain measured and advisory")
    _require("broken-image" in failed(tell) and not tell["ok"], identity, "Missing asset must fail")
    _require(not (set(TELL_RULES) & failed(plain)), identity, "the plain page must FAIL none of " + ", ".join(sorted(set(TELL_RULES) & failed(plain))))
    for report in (tell, plain):
        for width, shots in report["screenshots"].items():
            _require(shots and all(Path(path).is_file() and Path(path).read_bytes()[:4] == b"\x89PNG" for path in shots), identity,
                     f"every width must have PNG screenshots ({width})")
    chrome = [row for row in launches if any("--remote-debugging-port" in str(arg) for arg in row["args"])]
    _require(chrome and all("--headless=new" in row["args"] and any(str(arg).startswith("--user-data-dir=") for arg in row["args"])
                            for row in chrome), identity, "Chromium must start headless with a temporary profile")
    _require(os.name != "nt" or all(row["flags"] & 0x08000000 for row in chrome), identity, "Chromium must start without a window")


def _rules(root, scratch):
    from . import chromium_review
    from . import neyvia_design_taste as d
    pages = scratch / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    (pages / "tell.html").write_text(TELL, encoding="utf-8")
    (pages / "plain.html").write_text(PLAIN, encoding="utf-8")
    launches = []
    real = chromium_review.subprocess.Popen

    def popen(args, *rest, **kwargs):
        launches.append({"args": [str(arg) for arg in args], "flags": int(kwargs.get("creationflags") or 0)})
        return real(args, *rest, **kwargs)

    # Inside the gate the renderer's DevTools port (role 48461) and the page server (role 48462) use this worker's assigned block.
    from .proof_ports import PORT_ENV, proof_port
    assigned = {"NEYVIA_REVIEW_DEVTOOLS_PORT": str(proof_port(48461)), "NEYVIA_REVIEW_PAGE_PORT": str(proof_port(48462))} if PORT_ENV in os.environ else {}
    with mock.patch.object(chromium_review.subprocess, "Popen", popen), mock.patch.dict(os.environ, assigned):
        tell = d.check(root, {"url": str(pages / "tell.html"), "widths": [1440, 390]})
        plain = d.check(root, {"url": str(pages / "plain.html"), "widths": [1440]})
    check_rules(tell, plain, launches)
    _require(d.read(root, tell["checkId"])["fails"] == tell["fails"], "design-taste.check.rules", "the report must read back by its id")
    fails = lambda report: sorted({row["id"] for row in report["findings"] if row.get("level") == "FAIL"})
    return {"tell": fails(tell), "plain": fails(plain), "chromeLaunches": len([row for row in launches if "--headless=new" in row["args"]])}


# ---------------------------------------------------------------- the chat card model

_CARD_SCRIPT = r"""
const { designCall, designCalls } = await import(process.argv[1]);
const at = "2026-10-14T09:00:00Z";
const out = JSON.stringify({ searchId: "pics-aaaaaaaaaaa1", ok: true, query: "ostend harbour" });
const tool = (id, data) => ({ id, kind: "tool", at, data: { status: "ok", ...data } });
const items = [
  tool("claude", { name: "mcp__neyvia__design_pictures", input: JSON.stringify({ query: "ostend harbour" }), output: out }),
  tool("mod-call", { name: "mcp__neyvia__tools_call", input: JSON.stringify({ toolName: "neyvia.design.pictures", arguments: { query: "vistrap" } }),
    output: '{"ok":true,"result":{"searchId":"pics-bbbbbbbbbbb2"' }),
  tool("codex", { name: "neyvia.design.pictures", server: "neyvia", tool: "design.pictures", input: JSON.stringify({ query: "herring", video: true }),
    output: '{"searchId": "pics-ccccccccccc3", "ok": true, "items": [{"ti' }),
  tool("native", { name: "neyvia_native_call", input: JSON.stringify({ tool_id: "neyvia.design.directions", arguments_json: JSON.stringify({ brief: "shrimp stall", sector: "restaurant" }) }),
    output: '{"ok":true,"result":{"ok":true,"dealId":"dir-ddddddddddd4"}}' }),
  tool("running", { name: "mcp__neyvia__design_pictures", input: JSON.stringify({ query: "oostende 1900" }), status: "running", output: "" }),
  tool("failed", { name: "mcp__neyvia__design_pictures", input: JSON.stringify({ query: "x" }), status: "error", output: out }),
  tool("other-design", { name: "mcp__neyvia__design_read", input: JSON.stringify({ id: "pics-aaaaaaaaaaa1" }), output: out }),
  tool("other-native", { name: "neyvia_native_call", input: JSON.stringify({ tool_id: "neyvia.timer.read", arguments_json: "{}" }), output: out }),
  tool("shell", { name: "shell", input: JSON.stringify({ command: "echo design.pictures" }), output: out }),
  tool("check", { name: "mcp__neyvia__design_check", input: JSON.stringify({ url: "C:/site/index.html" }), output: '{"checkId":"chk-eeeeeeeeeee5","ok":false,"fails":2' }),
];
const calls = items.map(designCall);
const block = designCalls({ type: "tools", items });
console.log(JSON.stringify({ calls, block: block.map(entry => entry.item.id) }));
"""


def check_card(seen):
    identity = "design-taste.card.harness-shapes"
    calls = seen["calls"]
    _require([call and call["id"] for call in calls[:4]] == ["pics-aaaaaaaaaaa1", "pics-bbbbbbbbbbb2", "pics-ccccccccccc3", "dir-ddddddddddd4"], identity,
             "Claude Code, the mod's tools_call, Codex MCP and Neyvia Native calls must each find their saved record by id")
    _require([call["tool"] for call in calls[:4]] == ["pictures", "pictures", "pictures", "directions"], identity, "each call must be classed by its tool")
    _require(calls[0]["query"] == "ostend harbour" and calls[1]["query"] == "vistrap" and calls[2]["video"] is True
             and calls[3]["brief"] == "shrimp stall", identity, "each harness shape must read the call's own query or brief")
    _require(calls[4] is not None and calls[4]["running"] is True and calls[4]["id"] == "" and calls[4]["query"] == "oostende 1900", identity,
             "a running call must show a pending card with its query")
    _require(calls[5:9] == [None, None, None, None], identity, "failed calls, other design tools, other Native tools and unrelated tools must not become cards")
    _require(seen["block"][:5] == ["claude", "mod-call", "codex", "native", "running"], identity, "a block must yield one card per call, in order")


def _card():
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    identity = "design-taste.card.harness-shapes"
    done = subprocess.run(["node", "--input-type=module", "-e", _CARD_SCRIPT, MODEL.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    _require(done.returncode == 0, identity, "the card model must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    check_card(seen)
    return {"shapes": 4, "pending": True, "ignored": 4}, seen


# ---------------------------------------------------------------- registration

def _plugin_ported():
    tree = ast.parse((REPO / "plugins/neyvia/mcp/neyvia_mcp.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PORTED" for t in node.targets):
            return set(ast.literal_eval(node.value.args[0]))
    return set()


def check_registered(described, mod_names, plugin, mutating, grounded):
    identity = "design-taste.registered"
    for name in TOOLS:
        _require(described.get(name) == MUTABILITY[name], identity, f"neyvia.{name} must be registered as {MUTABILITY[name]}, not {described.get(name)}")
        _require(name.replace(".", "_") in mod_names, identity, f"the Claude Code mod must offer {name}")
        _require(name in plugin, identity, f"the plugin MCP must offer {name}")
    _require(mutating == {"neyvia.design.pictures.get"}, identity, "CL must treat only neyvia.design.pictures.get as a mutation, not " + ", ".join(sorted(mutating)))
    _require(grounded is True, identity, "the art-direction manual must ground against the live schemas")


def _registered(root):
    from .claude_code_host import _tools
    from .cl.protocol import Protocol
    from .manual_contracts import validate_grounding
    from .native_tools import NativeToolRegistry
    registry = NativeToolRegistry(root)
    described = {name: registry.describe("neyvia." + name).get("mutability_class") for name in TOOLS}
    mod_names = {row["name"] for row in _tools(root)}
    probe = Protocol.__new__(Protocol)
    probe.gateway = type("Gateway", (), {"native": registry})()  # classification reads the registered metadata only
    probe.contracts = {}
    mutating = {"neyvia." + name for name in TOOLS if Protocol._mutating(probe, "neyvia." + name, {})}
    manual = json.loads((REPO / "manuals/art-direction.manual.json").read_text(encoding="utf-8"))
    validate_grounding(manual, registry)
    tools = {row["tool"] for chapter in manual["chapters"].values() for row in chapter["actions"].values()}
    check_registered(described, mod_names, _plugin_ported(), mutating, tools == {"neyvia." + name for name in TOOLS})
    return {"tools": len(TOOLS), "mutating": sorted(mutating), "manual": manual["id"]}


# ---------------------------------------------------------------- the default for public web pages

PUBLIC_ASKS = ("Make a one-page site for a ten-seat fish bar on the Ostend harbour", "Can you build me a landing page for my bakery?",
               "Redesign the website of the Ostend sailing club", "restyle our portfolio site, it looks dated",
               "crée un site web pour la boulangerie de ma mère", "write a marketing page for the new kettle")
OTHER_ASKS = ("Fix the settings page in Neyvia", "build the dashboard for the Neyvia app", "run the tests and build the site package",
              "refactor web_backend.py", "design the app screen for onboarding", "what is the weather in Ostend", "make a site map of the repo")


def check_default(plain, modded, notes, others, broken, broker_source):
    identity = "design-taste.default.public-pages"
    for ask, sent in plain:
        _require(sent.endswith("\n\n" + ask) and "art-direction" in sent and "neyvia.design" in sent, identity,
                 "a public-web-page turn must get the art-direction note ahead of the message: " + ask)
    _require(modded == PUBLIC_ASKS[0] and len(notes) == 1 and "art-direction" in notes[0] and "mcp__neyvia__design_directions" in notes[0], identity,
             "with the Claude Code mod loaded the note must travel as mod context and the message stay as typed")
    _require(all(ask == sent for ask, sent in others), identity, "every other turn must pass through unchanged")
    _require(broken == PUBLIC_ASKS[0], identity, "a failing hint must never fail or change the turn")
    # The broker applies the hint before its capacity loop. That loop delegates
    # to the single metered entry point, which alone may start an adapter turn.
    def unique_call(tree, name):
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and ast.unparse(node.func) == name]
        _require(len(calls) == 1, identity, f"expected exactly one call to {name}, got {len(calls)}")
        return calls[0]

    def inside(tree, function, call):
        return any(isinstance(node, ast.FunctionDef) and node.name == function and call in ast.walk(node)
                   for node in ast.walk(tree))

    broker = ast.parse(broker_source)
    routing = ast.parse((REPO / "src/grant_agent/model_routing.py").read_text(encoding="utf-8"))
    routed = unique_call(broker, "start_model_turn")
    started = unique_call(routing, "run.adapter.start_turn")
    _require(not any(isinstance(node, ast.Call) and ast.unparse(node.func) == "run.adapter.start_turn"
                     for node in ast.walk(broker))
             and inside(broker, "_turn_with_capacity", routed) and inside(routing, "start_model_turn", started),
             identity, "every provider turn must run through both capacity handling and model routing")
    hint = broker_source.find("message = with_turn_hint(self.root, run.data, message)")
    call = broker_source.find("self._turn_with_capacity(run, message,", hint)
    _require(0 < hint < call, identity, "the broker must apply the hint to the message before it starts the turn")


def _default(root):
    from . import claude_code_host, claude_code_mods
    from . import neyvia_design_taste as d
    from .connected_sessions import claude_items
    with mock.patch.object(claude_code_mods, "mod_active", lambda: False):  # Claude Code without the mod: same as the others
        plain = [(ask, d.with_turn_hint(root, {"app": app, "runId": "proof-run", "sessionId": ""}, ask))
                 for ask, app in zip(PUBLIC_ASKS, ("codex", "neyvia", "codex", "claude-code", "neyvia", "codex"))]
    notes = []
    with mock.patch.object(claude_code_mods, "mod_active", lambda: True), \
            mock.patch.object(claude_code_host, "mod_loaded", lambda root, raw: True), \
            mock.patch.object(claude_items, "parse_identity", lambda value: "proof-session"), \
            mock.patch.object(claude_code_host, "note_memory", lambda run, text: notes.append(text)):
        modded = d.with_turn_hint(root, {"app": "claude-code", "runId": "proof-run", "sessionId": "x"}, PUBLIC_ASKS[0])
    others = [(ask, d.with_turn_hint(root, {"app": "codex", "runId": "proof-run"}, ask)) for ask in OTHER_ASKS]

    def boom(*args, **kwargs):
        raise RuntimeError("proof: the mod state cannot be read")

    with mock.patch.object(claude_code_mods, "mod_active", boom):
        broken = d.with_turn_hint(root, {"app": "claude-code", "runId": "proof-run", "sessionId": "x"}, PUBLIC_ASKS[0])
    source = (REPO / "src/grant_agent/connected_sessions/broker.py").read_text(encoding="utf-8")
    check_default(plain, modded, notes, others, broken, source)
    return {"hinted": len(plain), "viaMod": len(notes), "unchanged": len(others), "noteChars": len(plain[0][1]) - len(PUBLIC_ASKS[0])}



# ---------------------------------------------------------------- design.cl's rendered checks (design.report)

SCREEN = ("<!doctype html><html><head><meta name=viewport content='width=device-width'><style>body{font:16px system-ui;margin:24px;"
          "color:#141414;background:#fff}@media (prefers-color-scheme: dark){body{color:#f2f2f2;background:#121212}}</style></head>"
          "<body><main id=ready><h1>Pocket Garden</h1><p>Water the tomatoes before nine.</p><button>Add a plant</button></main></body></html>")
BLANK = "<!doctype html><html><body><div id=ready></div></body></html>"
WIDE = ("<!doctype html><html><head><meta name=viewport content='width=device-width'></head><body style='margin:0;font:16px system-ui'>"
        "<main id=ready><h1>Too wide</h1><div style='width:1900px;background:#ddd'>This row is wider than every screen.</div></main></body></html>")


def check_render_reports(seen, unchanged, tampered, mutating):
    """Each rendered check passes on its real goal report and fails on a blocked page, a blank page and the other scheme."""
    from .manual_check_proof import require as proves
    identity = "design-taste.render-checks.positive"
    good, blank, wide = seen["good-light"], seen["blank-light"], seen["wide-light"]
    _require(good[1]["gate"] == "clear" and good[1]["rendered"] is True, identity, "a real screen must read clear and rendered")
    _require(blank[1]["gate"] == "clear" and blank[1]["rendered"] is False, identity, "a blank page reads clear but must not read rendered")
    _require(wide[1]["gate"] == "blocked", identity, "a page wider than the screen must read blocked")
    cases = [("check-loop", "light-rendered", "light", "good-light", ["blank-light", "wide-light", "good-dark"]),
             ("check-loop", "dark-rendered", "dark", "good-dark", ["blank-dark", "wide-dark", "good-light"]),
             ("layout", "phone-rendered", "phone", "good-phone", ["blank-phone", "wide-phone", "good-dark"])]
    proofs = []
    for chapter, key, save, goal, misses in cases:
        taste, observed = seen[goal]
        proofs.append(proves("design", chapter, key, observed, misses=[seen[name][1] for name in misses], results={save: taste},
                             tool="neyvia.design.report", args={"report": taste["report"]}))
    _require(unchanged, identity, "design.report must not change the report or its screenshots")
    _require(tampered["rendered"] is False and tampered["screens"]["desktop"]["screenshotMatches"] is False, identity,
             "a screenshot whose bytes changed after the render must not count as rendered")
    _require(not mutating, identity, "CL must treat neyvia.design.report as a read")
    return proofs


def _render_reports(root):
    import hashlib
    from .cl.protocol import Protocol
    from .native_tools import NativeToolRegistry
    from .proofs_local_session_fixture import service_for
    from .proof_ports import PORT_ENV, proof_port
    pages = root / "screens"
    pages.mkdir(parents=True, exist_ok=True)
    for name, html in (("good", SCREEN), ("blank", BLANK), ("wide", WIDE)):
        (pages / f"{name}.html").write_text(html, encoding="utf-8")
    registry = NativeToolRegistry(root)
    service, _, _ = service_for(root)
    seen = {}
    assigned = {"NEYVIA_REVIEW_DEVTOOLS_PORT": str(proof_port(48461))} if PORT_ENV in os.environ else {}
    with mock.patch.dict(os.environ, assigned):
        for name in ("good", "blank", "wide"):
            for label, scheme, viewports in (("light", "light", ["desktop", "phone"]), ("dark", "dark", ["desktop", "phone"]),
                                             ("phone", "light", ["phone"])):
                receipt = registry.call("preview.taste", {"url": (pages / f"{name}.html").as_uri(), "colorScheme": scheme,
                                                          "viewports": viewports, "waitFor": "#ready"})
                taste = receipt.get("result", receipt) if isinstance(receipt, dict) else receipt
                seen[f"{name}-{label}"] = (taste, service.call("design.report", {"report": taste["report"]}))
    taste = seen["good-light"][0]
    files = [Path(taste["report"]), *[Path(shot["path"]) for shot in taste["screenshots"].values()]]
    digest = lambda: [hashlib.sha256(path.read_bytes()).hexdigest() for path in files]
    before = digest()
    service.call("design.report", {"report": taste["report"]})
    unchanged = before == digest()
    shot = Path(taste["screenshots"]["desktop"]["path"])
    original = shot.read_bytes()
    shot.write_bytes(original + b"\0")
    try:
        tampered = service.call("design.report", {"report": taste["report"]})
    finally:
        shot.write_bytes(original)
    for bad in ({"report": str(pages / "good.html")}, {"report": ""}, {"report": taste["report"], "extra": 1}):
        _refused("design-taste.render-checks.positive", "design.report must refuse " + str(bad)[:80], service.call, "design.report", bad)
    probe = Protocol.__new__(Protocol)
    probe.gateway = type("Gateway", (), {"native": registry})()
    probe.contracts = {}
    proofs = check_render_reports(seen, unchanged, tampered, Protocol._mutating(probe, "neyvia.design.report", {"report": taste["report"]}))
    return {"reports": {name: [row[1]["gate"], row[1]["rendered"]] for name, row in seen.items()}, "checks": [row["check"] for row in proofs]}


# ---------------------------------------------------------------- Propose three more (design_taste_command op again)

def check_again(first, sets, chain_card, refused_after, refused_chosen, history_before, history_after):
    identity = "design-taste.directions.again"
    proposed = [row["id"] for row in first["options"]]
    _require(len(sets) >= 2, identity, "Propose three more must work at least twice for a brief")
    for position, answer in enumerate(sets):
        ids = [row["id"] for row in answer["record"]["options"]]
        last = position == len(sets) - 1
        _require(ids and len(set(ids)) == len(ids), identity, "each new set must propose distinct directions")
        _require(not set(ids) & set(proposed), identity, "a new set repeated an earlier direction: " + ", ".join(set(ids) & set(proposed)))
        _require(sorted(answer["avoided"]) == sorted(proposed), identity, "each set must avoid every direction proposed before it")
        _require(len(ids) == 3 or (last and answer["exhausted"] is True), identity, "only the last set may hold fewer than three, and it must say so")
        _require(answer["record"]["after"] == first["dealId"] == answer["first"], identity, "a new set must name the proposal it follows")
        proposed += ids
    _require(sets[-1]["exhausted"] is True and refused_after, identity,
             "when the library has no direction left for the brief, the card must say so and refuse more")
    _require(chain_card["again"] == [answer["record"]["id"] for answer in sets], identity,
             "the first proposal must keep the chain, in order, for its card")
    _require(refused_chosen, identity, "a chosen direction must not be followed by three more")
    _require(history_before == history_after, identity, "proposing more must never add to the history of chosen directions")


def _again(root):
    from types import SimpleNamespace
    from . import neyvia_design_taste as d
    backend = SimpleNamespace(root=root)
    store = d._store(root)
    history = store / "history.json"
    stamp = lambda: history.read_bytes() if history.is_file() else None
    brief = {"brief": "A grey-shrimp stall on the Vistrap in Ostend", "sector": "restaurant", "sections": ["about", "contact"]}
    first = d.directions(root, brief)
    before = stamp()
    sets, current = [], first["dealId"]
    while len(sets) < 40:  # the library holds a bounded number of directions per kind of page
        answer = d.request(backend, {"op": "again", "id": current})
        sets.append(answer)
        current = answer["record"]["id"]  # from the newest card: the chain stays on the first
        if answer["exhausted"]:
            break
    try:
        d.request(backend, {"op": "again", "id": current})
        refused_after = False
    except ValueError as exc:
        refused_after = "already proposed" in str(exc)
    after = stamp()
    chain_card = d.request(backend, {"op": "get", "ids": [first["dealId"]]})["records"][0]
    chosen = d.directions(root, {**brief, "direction": first["options"][0]["id"], "seed": first["seed"]})
    try:
        d.request(backend, {"op": "again", "id": chosen["dealId"]})
        refused_chosen = False
    except ValueError:
        refused_chosen = True
    check_again(first, sets, chain_card, refused_after, refused_chosen, before, after)
    return {"sets": [[row["id"] for row in first["options"]], *[[row["id"] for row in answer["record"]["options"]] for answer in sets]]}


# ---------------------------------------------------------------- the page-check card (design.check in the chat)

def check_check_card(seen, card, shot, taken, refusals):
    identity = "design-taste.check.card"
    call = seen["calls"][9]
    _require(call and call["tool"] == "check" and call["id"] == "chk-eeeeeeeeeee5" and call["url"] == "C:/site/index.html", identity,
             "a design.check call must become a check card that finds its chk- record and shows its page")
    _require(seen["block"][-1] == "check", identity, "the check card must sit in its block, after the call's siblings")
    _require(card["kind"] == "check" and card["shots"] == {"390": taken} and taken >= 1 and card["widths"] == [390]
             and isinstance(card["findings"], list) and "screenshots" not in card and "recordPath" not in card, identity,
             "the card record must carry its counts and findings, never the screenshot files' paths")
    _require(shot["dataUrl"].startswith("data:image/png;base64,") and shot["count"] == taken, identity, "the card must get its screenshot as a PNG data URL")
    _require(refusals == [True, True, True], identity, "a missing width, an index out of range and a picture search must be refused")


def _check_card(root, seen):
    from types import SimpleNamespace
    from . import neyvia_design_taste as d
    from .proof_ports import PORT_ENV, proof_port
    page = root / "pages" / "card.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(PLAIN, encoding="utf-8")
    assigned = {"NEYVIA_REVIEW_DEVTOOLS_PORT": str(proof_port(48461)), "NEYVIA_REVIEW_PAGE_PORT": str(proof_port(48462))} if PORT_ENV in os.environ else {}
    with mock.patch.dict(os.environ, assigned):
        checked = d.check(root, {"url": str(page), "widths": [390]})
    backend = SimpleNamespace(root=root)
    card = d.request(backend, {"op": "get", "ids": [checked["checkId"]]})["records"][0]
    shot = d.request(backend, {"op": "shot", "id": checked["checkId"], "width": 390, "index": 0})
    refusals = []
    pictures = next((path.stem for path in d._store(root).glob("pics-*.json")), None)
    for body in ({"op": "shot", "id": checked["checkId"], "width": 1440, "index": 0}, {"op": "shot", "id": checked["checkId"], "width": 390, "index": len(checked["screenshots"]["390"])},
                 {"op": "shot", "id": pictures or checked["checkId"], "width": 390, "index": 0} if pictures else None):
        if body is None:
            refusals.append(True)  # no saved picture search in this run to refuse
            continue
        try:
            d.request(backend, body)
            refusals.append(False)
        except ValueError:
            refusals.append(True)
    check_check_card(seen, card, shot, len(checked["screenshots"]["390"]), refusals)
    return {"checkId": checked["checkId"], "fails": card["fails"], "shots": card["shots"]}


# ---------------------------------------------------------------- touch comfort

def check_touch(css, shell, menu):
    """The shell's touch stylesheet: enough hit area on coarse pointers, no iOS zoom, hover-only
    actions kept reachable, desktop-only pane placement hidden on phone widths, desktop untouched."""
    identity = "design.touch.coarse-targets"
    _require("@media (pointer: coarse)" in css, identity, "the coarse-pointer block is missing")
    _require("width: 40px" in css and "height: 40px" in css and "min-width: 100%" in css and "min-height: 100%" in css,
             identity, "the 40x40 hit slop is missing")
    _require("a[href]::after" in css and "content: none" in css,
             identity, "links inside running text are not excluded from the hit slop")
    _require("phone || !onPlace ? [] : placeItems(" in menu,
             identity, "a phone's title bar menu offers the desktop-only places")
    _require("min-height: 40px !important" in css and "font-size: 16px !important" in css,
             identity, "text fields are not raised to 16px and a 40px floor")
    for selector in (".nx .nx-leaf-actions", ".nx .nx-br-tab-x", ".nx .nx-copy"):
        _require(selector in css, identity, f"hover-only {selector} is not kept visible on touch")
    _require('import "./nxTouch.css";' in shell, identity, "NxShell.jsx does not import nxTouch.css")
    return {"coarseBlock": True, "hitSlopPx": 40, "inputFontPx": 16, "hiddenPaneControls": True, "hoverActions": True}


# ---------------------------------------------------------------- the brief's job and the builder's look

def check_job(task_options, page_options):
    identity = "design-taste.directions.job"
    _require(len(task_options) >= 2 and len(page_options) >= 2, identity, "a deal did not return its options")
    for row in task_options:
        job = row.get("job") or {}
        _require(job.get("kind") == "task", identity, "a pledge flow was not read as a task")
        _require({"£480", "£218", "£15"} <= set(job.get("mustShow") or []), identity, "the brief's amounts are not in mustShow")
        _require(job.get("client") == "Wheel Commons", identity, "the client's name from brand was not kept")
        _require("first control" in (job.get("firstScreen") or ""), identity, "the first screen does not name the first control")
        _require(("boldOnTask" in job) == bool(row.get("bold")), identity, "boldOnTask is not exactly on the bold options")
    _require(any(row.get("bold") for row in task_options), identity, "the task deal lost its bold option")
    for row in page_options:
        job = row.get("job") or {}
        _require(job.get("kind") == "page" and "boldOnTask" not in job, identity, "a microsite was read as a task")
        _require({"20:30", "23:10"} <= set(job.get("mustShow") or []), identity, "the programme times are not in mustShow")
    return {"task": [row["id"] for row in task_options], "page": [row["id"] for row in page_options]}


def _job(root):
    from . import neyvia_design_taste as design
    task = design.directions(root, {"brief": "A community cargo-cycle library wants a pledge flow for a replacement wheel set. Show the "
                                             "£480 target and £218 raised. Pick £15 or a custom amount, confirm, and keep it after reload.",
                                    "sector": "nonprofit", "seed": 4801,
                                    "brand": {"ink": "#20362e", "paper": "#faf2d8", "logo": "brand/logo.svg", "name": "Wheel Commons"}})
    page = design.directions(root, {"brief": "Night Ferry is a two-evening chamber festival. Deliver separate programme, visitor and ticket "
                                             "pages with a Friday quartet at 20:30 and the last return ferry at 23:10.",
                                    "sector": "event", "seed": 4802})
    return check_job(task["options"], page["options"])


LOOK_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Look fixture</title>
<body style="font:18px sans-serif;margin:24px"><h1>Look fixture</h1>
<label for="n">Name</label> <input id="n" style="font-size:18px;min-height:44px">
<button id="s" style="min-height:44px;padding:0 16px">Save</button><p id="o"></p><a href="page2.html">Second</a>
<script>const o=document.getElementById('o');const v=localStorage.getItem('n');if(v)o.textContent='Saved: '+v;
document.getElementById('s').onclick=()=>{const n=document.getElementById('n').value;localStorage.setItem('n',n);o.textContent='Saved: '+n;};</script>
</body></html>"""
LOOK_SECOND = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Second</title>
<body style="font:18px sans-serif;margin:24px"><h1>Second page</h1><p>Reached from the journey.</p></body></html>"""


def check_look(clean, broken, misfiled, malformed, bom_note):
    identity = "design-taste.look.journey"
    _require(clean["journey"]["reached"] and not clean["fails"], identity, f"a working journey failed: {clean['fails'][:2]}")
    _require(all(Path(path).is_file() for path in clean["pictures"].values()), identity, "the look pictures were not written")
    _require(not broken["journey"]["reached"] and any("Journey step 6" in line for line in broken["fails"]), identity,
             "a journey waiting for text that never appears did not fail at its step")
    _require(misfiled["journey"]["reached"] and misfiled["journey"]["ignored"] and not misfiled["fails"], identity,
             "fields outside the format were not dropped and listed while the journey replayed")
    _require(malformed["journey"]["journeyError"] and not malformed["journey"]["pageErrors"], identity,
             "a malformed journey file was not reported as a journey-file error")
    _require(bom_note, identity, "a byte-order mark became a fail instead of a note")
    return {"cleanReached": True, "brokenStep": 6, "ignored": misfiled["journey"]["ignored"][:2],
            "fileError": malformed["journey"]["journeyError"][:80]}


def _look(base):
    import sys
    sites = {}
    clean_steps = [{"action": "type", "label": "Name", "value": "Ada"}, {"action": "click", "role": "button", "name": "Save"},
                   {"action": "wait", "text": "Saved: Ada"}, {"action": "open"}, {"action": "wait", "text": "Saved: Ada"},
                   {"action": "open", "path": "page2.html"}, {"action": "wait", "text": "Second page"}]
    variants = {"clean": clean_steps,
                "broken": clean_steps[:5] + [{"action": "wait", "text": "Saved: Bob"}],
                "misfiled": [dict(step, url="index.html") if step["action"] == "open" else dict(step, type=step["action"])
                             for step in clean_steps],
                "malformed": {"steps": "not a list"}}
    for name, steps in variants.items():
        site = base / "look" / name
        site.mkdir(parents=True, exist_ok=True)
        (site / "index.html").write_bytes(bytes([0xEF, 0xBB, 0xBF]) + LOOK_PAGE.encode("utf-8"))
        (site / "page2.html").write_text(LOOK_SECOND, encoding="utf-8")
        (site / "journey.json").write_text(json.dumps(steps), encoding="utf-8")
        done = subprocess.run([sys.executable, str(REPO / "scripts/design_look.py"), str(site)], capture_output=True,
                              encoding="utf-8", errors="replace", timeout=600)
        if not (site / ".look/look.json").is_file():
            raise RuntimeError("The look did not finish: " + (done.stderr or done.stdout)[-300:])
        sites[name] = json.loads((site / ".look/look.json").read_text(encoding="utf-8"))
    bom_note = any("byte-order mark" in line for line in sites["clean"]["notes"]) and \
        not any("byte-order mark" in line for line in sites["clean"]["fails"])
    return check_look(sites["clean"], sites["broken"], sites["misfiled"], sites["malformed"], bom_note)

# ---------------------------------------------------------------- the host's self-check

def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-design-taste-")) / "design-taste").resolve()
    # The gate reuses a worker's scratch between runs; every run starts from an empty store of its own.
    import shutil
    shutil.rmtree(base, ignore_errors=True)
    project = base / "site"
    project.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(base / "state")
    cases = []
    try:
        if wants("design-taste.directions.dealt"):
            cases.append({"id": "design-taste.directions", "contracts": ["design-taste.directions.dealt"], "ok": True, "observed": _directions(base)})
        if wants(["design-taste.pictures.recorded", "design-taste.pictures.confined"]):
            observed, search = _search(base, project, json.loads(FIXTURE.read_text(encoding="utf-8")))
            cases.append({"id": "design-taste.pictures", "contracts": ["design-taste.pictures.recorded"], "ok": True, "observed": observed})
            cases.append({"id": "design-taste.download", "contracts": ["design-taste.pictures.confined"], "ok": True,
                          "observed": _confined(base, project, search)})
        if wants("design-taste.check.rules"):
            # The check needs a real headless browser; where none can start (gate workers admit only the Obscura
            # engine), this one case fails on its own and the other contracts still report.
            try:
                cases.append({"id": "design-taste.check", "contracts": ["design-taste.check.rules"], "ok": True, "observed": _rules(base, base)})
            except RuntimeError as error:
                if "Chrome did not start" not in str(error):
                    raise
                cases.append({"id": "design-taste.check", "contracts": ["design-taste.check.rules"], "ok": False,
                              "error": "Contract design-taste.check.rules: no headless browser could start here (" + str(error)[:200] + ")"})
        if wants(["design-taste.card.harness-shapes", "design-taste.check.card"]):
            shapes, seen = _card()
            if wants("design-taste.card.harness-shapes"):
                cases.append({"id": "design-taste.card", "contracts": ["design-taste.card.harness-shapes"], "ok": True, "observed": shapes})
            if wants("design-taste.check.card"):
                cases.append({"id": "design-taste.check-card", "contracts": ["design-taste.check.card"], "ok": True,
                              "observed": _check_card(base, seen)})
        if wants("design-taste.directions.again"):
            cases.append({"id": "design-taste.again", "contracts": ["design-taste.directions.again"], "ok": True, "observed": _again(base)})
        if wants("design-taste.render-checks.positive"):
            cases.append({"id": "design-taste.render-checks", "contracts": ["design-taste.render-checks.positive"], "ok": True,
                          "observed": _render_reports(base / "render")})
        if wants("design-taste.registered"):
            cases.append({"id": "design-taste.registered", "contracts": ["design-taste.registered"], "ok": True, "observed": _registered(base)})
        if wants("design-taste.default.public-pages"):
            cases.append({"id": "design-taste.default", "contracts": ["design-taste.default.public-pages"], "ok": True, "observed": _default(base)})
        if wants("design-taste.directions.job"):
            cases.append({"id": "design-taste.job", "contracts": ["design-taste.directions.job"], "ok": True, "observed": _job(base)})
        if wants("design-taste.look.journey"):
            try:
                cases.append({"id": "design-taste.look", "contracts": ["design-taste.look.journey"], "ok": True, "observed": _look(base)})
            except RuntimeError as error:
                cases.append({"id": "design-taste.look", "contracts": ["design-taste.look.journey"], "ok": False,
                              "error": "Contract design-taste.look.journey: " + str(error)[:300]})
        if wants("design.touch.coarse-targets"):
            cases.append({"id": "design-touch", "contracts": ["design.touch.coarse-targets"], "ok": True,
                          "observed": check_touch(TOUCH_CSS.read_text(encoding="utf-8"), TOUCH_SHELL.read_text(encoding="utf-8"),
                                                  TOUCH_SHELL.with_name("NxStageMenu.jsx").read_text(encoding="utf-8"))})
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]})}

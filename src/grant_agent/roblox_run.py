"""Roblox Studio without a window on Paul's screen: build with Rojo, check, play-test hidden, read back, capture.

* ``roblox.project``: one call per change. ``rojo build`` of a Rojo project, then every check Neyvia has on the
  built place (Luau blocks and Roblox pitfalls, luau-analyze with Roblox's own type definitions, selene, spawn,
  reachability, the project's own scene rules in ``neyvia.roblox.json``), answered as a short summary so a change
  costs a few hundred tokens to verify instead of a full place dump.
* ``roblox.studio_test``: a real Studio play test that never shows a window. Studio starts on a private desktop
  (CreateDesktop + a kill-on-close job, the same runner as Unity), the local NeyviaAutotest plugin starts the play
  test through StudioTestService with the test arguments, the game's own test script reports with
  StudioTestService:EndTest, and Neyvia reads the result from Studio's log: no HTTP, no port, no permission prompt.
  Screenshots come from the engine (CaptureService, written by Studio to tmp-capture-storage): the game's test script
  sets ``workspace:SetAttribute("NeyviaShot", label)`` and an injected client script captures the real 3D frame; each
  shot is kept as a JPEG, screened by a LAYA glance (blank, frozen or near-uniform frames fail) and drawn on one labelled
  contact.jpg. Only the Studio this run started is ever closed. The answer is short (studio_brief); the receipt keeps all.
* ``roblox.read``: a compact read-back of a place: counts per class, tagged instances with positions, scripts with
  line counts, tuning values and attributes, so an agent sees what is there without reading XML.

Scene rules (``neyvia.roblox.json`` beside ``default.project.json``)::

    {"rules": {"tags": {"Extraction": {"min": 3, "reachable": true}, "LootCache": {"min": 20}},
               "budget": {"parts": 6000, "unanchored": 40, "scripts": 80},
               "spread": {"tag": "LootCache", "attribute": "Realm", "minEach": 4}}}
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from . import roblox_studio as rb

SCHEMA = "neyvia.roblox.run.v1"
PLUGIN_SOURCE = Path(__file__).resolve().parents[2] / "scripts" / "gamedev" / "roblox" / "NeyviaAutotest.plugin.lua"
TOOLS_BIN = Path.home() / ".neyvia" / "tools" / "roblox" / "bin"
TYPES_FILE = Path.home() / ".neyvia" / "tools" / "roblox" / "luau-lsp" / "globalTypes.d.luau"
CAPTURED = re.compile(r"NEYVIA_CAPTURED\s+([A-Za-z0-9_.\-]{1,48})")
ERROR_LINE = re.compile(r",Error \[FLog::(?:CreatorError|CreatorOutput|Output)\] (.*)|\[FLog::(?:Creator)?Output\] (.*(?:Stack Begin|Script '.*, Line \d+).*)")


def _quiet() -> dict:
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    return hidden_windows_subprocess_kwargs()


def tool(name: str) -> str | None:
    exe = TOOLS_BIN / (name + (".exe" if os.name == "nt" else ""))
    return str(exe) if exe.is_file() else shutil.which(name)


def local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


# ============================================================================================ project: build + check

def rules_of(project: Path) -> dict[str, Any]:
    file = project / "neyvia.roblox.json"
    if not file.is_file():
        return {}
    data = json.loads(file.read_text(encoding="utf-8"))
    return data.get("rules") or {}


def _attributes(item: ET.Element) -> dict[str, Any]:
    """Decode AttributesSerialize (Roblox's binary attribute blob) for strings, numbers and booleans."""
    import base64
    import struct
    raw = rb.prop(item, "AttributesSerialize")
    if raw is None or not (raw.text or "").strip():
        return {}
    try:
        data = base64.b64decode(raw.text.strip())
    except ValueError:
        return {}
    out, at = {}, 0
    try:
        count = struct.unpack_from("<I", data, at)[0]; at += 4
        for _ in range(count):
            size = struct.unpack_from("<I", data, at)[0]; at += 4
            key = data[at:at + size].decode("utf-8", "replace"); at += size
            kind = data[at]; at += 1
            if kind == 0x02:  # string
                size = struct.unpack_from("<I", data, at)[0]; at += 4
                out[key] = data[at:at + size].decode("utf-8", "replace"); at += size
            elif kind == 0x03:  # bool
                out[key] = bool(data[at]); at += 1
            elif kind == 0x06:  # double
                out[key] = struct.unpack_from("<d", data, at)[0]; at += 8
            elif kind == 0x05:  # float
                out[key] = struct.unpack_from("<f", data, at)[0]; at += 4
            elif kind == 0x04:  # int32
                out[key] = struct.unpack_from("<i", data, at)[0]; at += 4
            else:
                break  # other kinds are not needed by the checks; stop rather than misread
    except (struct.error, IndexError):
        pass
    return out


def _tags(item: ET.Element) -> list[str]:
    import base64
    raw = rb.prop(item, "Tags")
    if raw is None or not (raw.text or "").strip():
        return []
    try:
        return [t for t in base64.b64decode(raw.text.strip()).decode("utf-8", "replace").split("\0") if t]
    except ValueError:
        return []


def _position(item: ET.Element) -> list[float] | None:
    frame = rb.prop(item, "CFrame")
    if frame is None:
        return None
    try:
        return [round(float(frame.find(axis).text), 2) for axis in ("X", "Y", "Z")]
    except (AttributeError, TypeError, ValueError):
        return None


def read(place_path: str | Path, *, depth: int = 2, tag: str | None = None, limit: int = 40) -> dict[str, Any]:
    """Compact read-back of a place: what is there, in a few hundred tokens."""
    place = rb.Place.load(place_path)
    classes: dict[str, int] = {}
    tagged: dict[str, list[dict[str, Any]]] = {}
    scripts, tree = [], {}
    parts = unanchored = 0
    for path, item in place.walk():
        cls = item.get("class") or "?"
        classes[cls] = classes.get(cls, 0) + 1
        segments = path.split("/")
        if len(segments) <= depth:
            tree[path] = cls
        if cls in rb.SCRIPT_CLASSES:
            source = rb.get(item, "Source", "") or ""
            scripts.append({"path": path, "class": cls, "lines": source.count("\n") + 1})
        if rb.prop(item, "Size") is not None and rb.prop(item, "CFrame") is not None:
            parts += 1
            if not rb.get(item, "Anchored", False):
                unanchored += 1
        for name in _tags(item):
            if tag and name != tag:
                continue
            rows = tagged.setdefault(name, [])
            if len(rows) < limit:
                rows.append({"path": path, "at": _position(item), **({"attributes": a} if (a := _attributes(item)) else {})})
            else:
                rows.append(None)  # counted, not listed
    summary = {name: {"count": len(rows), "listed": [r for r in rows if r][:limit]} for name, rows in tagged.items()}
    top = sorted(classes.items(), key=lambda kv: -kv[1])[:16]
    return {"schema": SCHEMA + ".read", "place": str(place_path), "sha256": place.sha256()[:16], "parts": parts,
            "unanchored": unanchored, "classes": dict(top), "scripts": scripts if len(scripts) <= 60 else scripts[:60],
            "scriptCount": len(scripts), "tags": summary, "tree": tree, "tuning": rb.tuning_of(place).get("knobs", {})}


RULES_DOMAIN = "roblox-rules"


def rule_vocabulary() -> list[dict[str, Any]]:
    """The LAYA predicates for project scene rules and play-test shots (manuals/cl/laya-3d.cl, domain roblox-rules)."""
    manual = Path(__file__).resolve().parents[2] / "manuals" / "cl" / "laya-3d.cl"
    return [rule for line in manual.read_text(encoding="utf-8").splitlines() if line.startswith("-- @predicate ")
            for rule in [json.loads(line[14:])] if RULES_DOMAIN in rule.get("domains", [])]


def judge_nodes(nodes: list[dict[str, Any]], plain: dict[str, str]) -> list[dict[str, Any]]:
    """Evaluate the roblox-rules predicates on measured nodes with scene_core's own condition language."""
    from .scene_core import evaluate
    findings = []
    for rule in rule_vocabulary():
        for node in nodes:
            if evaluate(rule["condition"], node):
                findings.append({"predicate": rule["id"], "node": node["id"], "severity": rule.get("severity", "error"),
                                 "evidence": {k.split(".", 1)[-1]: node.get("measurements", {}).get(k.split(".", 1)[-1])
                                              for k in rule.get("evidence", [])},
                                 "plain": plain.get(node["id"], rule["id"])})
    return findings


def scene_rules(place_path: Path, rules: dict[str, Any], reach: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The project's own scene rules as measured nodes, judged by the LAYA predicates (domain roblox-rules).

    ``reach``: the place's reach result when the caller already has one (check_place's "reach"), so it is not redone."""
    if not rules:
        return []
    place = rb.Place.load(place_path)
    seen = read(place_path, limit=100000)
    nodes: list[dict[str, Any]] = []
    plain: dict[str, str] = {}
    budget = rules.get("budget") or {}
    for key, value, words in (("parts", seen["parts"], "parts"), ("unanchored", seen["unanchored"], "unanchored parts (they fall or drift)"),
                              ("scripts", seen["scriptCount"], "scripts")):
        if key in budget:
            node_id = "budget:" + key
            nodes.append({"id": node_id, "kind": "roblox-budget", "certainty": "observed",
                          "measurements": {"value": value, "limit": budget[key], "over": max(0, value - budget[key])}})
            plain[node_id] = f"{value} {words}, over the budget of {budget[key]}."
    walkable = set(_walkable(place, reach)) if any(r.get("reachable") for r in (rules.get("tags") or {}).values()) else set()
    for name, rule in (rules.get("tags") or {}).items():
        rows = (seen["tags"].get(name) or {}).get("listed", [])
        need = int(rule.get("min", 0))
        node_id = "tag:" + name
        nodes.append({"id": node_id, "kind": "roblox-tag", "certainty": "observed",
                      "measurements": {"count": len(rows), "min": need, "short": max(0, need - len(rows))}})
        plain[node_id] = f"{len(rows)} instance(s) tagged {name}; the rules want at least {need}."
        if rule.get("reachable"):
            for row in rows:
                ok = row["path"] in walkable
                nodes.append({"id": row["path"], "kind": "roblox-tagged", "certainty": "observed",
                              "attributes": {"tag": name}, "measurements": {"reachable": ok}})
                plain[row["path"]] = f"{row['path'].split('/')[-1]} (tag {name}) cannot be walked to from a spawn."
    spread = rules.get("spread")
    if spread:
        rows = (seen["tags"].get(spread["tag"]) or {}).get("listed", [])
        counts: dict[str, int] = {}
        for row in rows:
            key = str((row.get("attributes") or {}).get(spread["attribute"], "?"))
            counts[key] = counts.get(key, 0) + 1
        for key in spread.get("values") or sorted(counts):
            node_id = f"spread:{spread['tag']}:{key}"
            have, want = counts.get(key, 0), int(spread.get("minEach", 1))
            nodes.append({"id": node_id, "kind": "roblox-spread", "certainty": "observed",
                          "measurements": {"count": have, "minEach": want, "short": max(0, want - have)}})
            plain[node_id] = f"Only {have} {spread['tag']} with {spread['attribute']}={key}; the rules want {want}."
    return judge_nodes(nodes, plain)


def _walkable(place: rb.Place, seen: dict[str, Any] | None = None) -> list[str]:
    """Paths of parts a character can stand on or touch, flood-filled from every spawn over the place's jump physics.

    Unlike roblox.check's obby reach (platform to platform), this treats a target as reached when it touches or sits
    within a step of any reached surface, which is what an arena map needs (pads on the ground, caches on floors)."""
    seen = seen if seen and "unreachable" in seen else rb.reach(place)
    boxes = []
    for path, item in place.walk():
        box = rb._box(item)
        if box:
            boxes.append((path, box))
    unreachable = set(seen.get("unreachable") or [])
    reached = {p for p, _ in boxes if p not in unreachable}
    stand = [b for p, b in boxes if p in reached]
    near = rb._Grid(stand, 1.0)  # only surfaces within a step in x and z can count (all pairs was 30 s on 6456 parts)
    out = set(reached)
    for path, box in boxes:
        if path in out:
            continue
        lo, hi = box["min"], box["max"]
        for index in near.near(box):
            b = stand[index]
            gap = [max(0.0, max(lo[i], b["min"][i]) - min(hi[i], b["max"][i])) for i in range(3)]
            if gap[0] <= 1.0 and gap[2] <= 1.0 and lo[1] <= b["max"][1] + seen.get("jumpHeight", 7.2) and hi[1] >= b["max"][1] - 0.5:
                out.add(path)
                break
    return sorted(out)


# selene lints whose warnings are usually real bugs rather than style (shown as "watch" in roblox.project).
SUSPECT_SELENE = ("shadowing", "almost_swapped", "unbalanced_assignments", "mismatched_arg_count", "if_same_then_else",
                  "suspicious_reverse_loop", "constant_table_comparison", "divide_by_zero", "empty_if", "duplicate_keys")


def _run_files(argv: list[str], files: list[Path], folder: Path, timeout: int) -> str:
    """Run ``argv`` over ``files`` with paths relative to ``folder``, split so no command line passes Windows' 32,767
    characters (441 Luau files of a Roblox project with mesh modules reached 34,321 with absolute paths, 7 Dec)."""
    names = []
    for f in files:
        try:
            names.append(str(f.relative_to(folder)))
        except ValueError:
            names.append(str(f))
    out, batch, size, base = [], [], 0, sum(len(a) + 3 for a in argv)
    for name in names + [None]:
        if name is None or (batch and base + size + len(name) + 3 > 30000):
            done = subprocess.run(argv + batch, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=timeout, cwd=folder, **_quiet())
            out.append(done.stdout + done.stderr)
            batch, size = [], 0
        if name is not None:
            batch.append(name)
            size += len(name) + 3
    return "\n".join(out)


def luau_lint(folder: Path, files: list[Path]) -> list[dict[str, Any]]:
    """luau-analyze with Roblox's global types (from luau-lsp) when present, and selene with the roblox standard."""
    rows = []
    lsp = TYPES_FILE.parent / ("luau-lsp" + (".exe" if os.name == "nt" else ""))
    rojo = tool("rojo")
    spec = folder / "default.project.json"
    if files and lsp.is_file() and TYPES_FILE.is_file():
        # luau-lsp analyze knows Roblox's globals and, with a Rojo sourcemap, what require(script.Parent.X) returns.
        argv = [str(lsp), "analyze", "--formatter=plain", f"--definitions=@roblox={TYPES_FILE}"]
        sourcemap = folder / ".neyvia" / "sourcemap.json"
        if rojo and spec.is_file():
            from .project_privacy import clear_way, private_folder
            private_folder(sourcemap.parent)
            clear_way(sourcemap)
            made = subprocess.run([rojo, "sourcemap", str(spec), "-o", str(sourcemap)], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=120, cwd=folder, **_quiet())
            if made.returncode == 0 and sourcemap.is_file():
                argv.append(f"--sourcemap={sourcemap}")
        has_map = any(a.startswith("--sourcemap") for a in argv)
        # The definitions load is 11-17 s of every cold run; a warm language server (luau_warm) pays it once.
        warm = None
        if os.environ.get("NEYVIA_LUAU_WARM", "1") != "0":
            try:
                from . import luau_warm
                warm = luau_warm.check(folder, files, exe=lsp, definitions=TYPES_FILE,
                                       sourcemap=sourcemap if has_map else None)
            except Exception:
                warm = None
        if warm is not None:
            raw = warm["lines"]
        else:
            raw = _run_files(argv, files, folder, 240).splitlines()
        prefix = re.compile(re.escape(str(folder) + os.sep), re.IGNORECASE)
        lines = list(dict.fromkeys(re.sub(r" \[game/[^\]]*\]", "", prefix.sub("", l)) for l in raw
                                   if re.search(r"\(\d+,\d+\)|:\d+:\d+", l)))
        rows.append({"tool": "luau-analyze", "via": "luau-lsp (warm)" if warm is not None else "luau-lsp", "ran": True,
                     "definitions": True, "sourcemap": has_map, "problems": len(lines), "first": lines[:12],
                     "warmMs": warm.get("ms") if warm else None})
    elif files and tool("luau-analyze"):
        # Plain luau-analyze cannot load Roblox's definitions, so Roblox globals read as unknown; those lines are left out.
        lines = [l for l in _run_files([tool("luau-analyze"), "--formatter=plain"], files, folder, 180).splitlines() if re.search(r"\(\d+,\d+\)|:\d+:\d+", l)
                 and "Unknown global" not in l and "Unknown type" not in l]
        rows.append({"tool": "luau-analyze", "via": "luau-analyze", "ran": True, "definitions": False, "problems": len(lines),
                     "first": lines[:12]})
    else:
        rows.append({"tool": "luau-analyze", "ran": False})
    exe = tool("selene")
    if exe and files:
        config = folder / "selene.toml"
        lines = [l for l in _run_files([exe, "--display-style=quiet"], files, folder, 180).splitlines() if re.search(r":\d+:\d+: (error|warning)", l)]
        # Warnings that are usually bugs, not style: surfaced in the answer without failing the build. A shadowed
        # module-level map kept every skin piece a player ever wore on their character (realm-extraction, 7 Dec).
        suspect = [l for l in lines if ": warning" in l and any(f"[{k}]" in l for k in SUSPECT_SELENE)]
        rows.append({"tool": "selene", "ran": True, "config": config.is_file(), "errors": sum(": error" in l for l in lines),
                     "warnings": sum(": warning" in l for l in lines), "first": lines[:12], "suspect": suspect[:8]})
    else:
        rows.append({"tool": "selene", "ran": False})
    return rows


def _unique(rows: list[Any], limit: int) -> tuple[list[str], int]:
    """Distinct non-empty lines in first-seen order, at most ``limit``, and how many distinct there were."""
    seen = list(dict.fromkeys(str(r).strip() for r in rows if r and str(r).strip()))
    return seen[:limit], len(seen)


def project_brief(result: dict[str, Any], seconds: float | None = None) -> dict[str, Any]:
    """The compact answer of roblox.project: one plain line, ok, the failed check names and their first problems.

    The receipt on disk keeps every field (counts, tags, luau/selene/scene findings); CL checks read that."""
    failed, problems = [], []
    if result.get("stage") == "rojo":
        failed.append("rojo")
    if result.get("scriptErrors"):
        failed.append("scripts")
        problems += [f"{s['path']}:{p.get('line')} {p.get('text')}" for s in result["scriptErrors"] for p in s.get("problems") or []] \
            or [f"{s['path']}: script error" for s in result["scriptErrors"]]
    analyze, selene = result.get("luauAnalyze") or {}, result.get("selene") or {}
    if analyze.get("problems"):
        failed.append("luau-analyze")
        problems += analyze.get("first") or []
    if selene.get("errors"):
        failed.append("selene")
        problems += [line for line in selene.get("first") or [] if ": error" in line]
    if any(f.get("severity") == "error" for f in result.get("findings") or []):
        failed.append("scene-rules")
    problems += [f.get("plain") or f.get("predicate") for f in result.get("findings") or []]
    if "spawns" in result and not result.get("spawns"):
        failed.append("spawn")
    errors, total = _unique(problems, 10)
    watch = list(selene.get("suspect") or [])
    out = {"schema": result.get("schema", SCHEMA + ".project"), "ok": bool(result.get("ok")), "plain": result.get("plain", ""),
           "failed": failed, "errors": errors, "place": result.get("place"), "sha256": result.get("sha256"),
           "receipt": result.get("receipt")}
    if total > len(errors):
        out["moreErrors"] = total - len(errors)
    if watch:
        out["watch"] = watch
    if seconds is not None:
        out["seconds"] = round(seconds, 1)
    return {k: v for k, v in out.items() if v is not None}


def project(folder: str | Path, *, out: str | Path | None = None, detail: bool = False) -> dict[str, Any]:
    """rojo build + every check. Returns the compact brief (project_brief); detail=true returns every field plus the
    full checks and read-back. The receipt on disk always keeps every field. One call per change."""
    begun = time.time()
    folder = Path(folder)
    spec = folder / "default.project.json"
    if not spec.is_file():
        raise ValueError(f"No default.project.json in {folder}; roblox.project builds Rojo projects")
    rojo = tool("rojo")
    if not rojo:
        raise ValueError("rojo is not installed (expected in ~/.neyvia/tools/roblox/bin)")
    target = Path(out) if out else folder / "build" / "place.rbxlx"
    target.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    done = subprocess.run([rojo, "build", str(spec), "-o", str(target)], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=300, cwd=folder, **_quiet())
    if done.returncode != 0:
        failed = {"schema": SCHEMA + ".project", "ok": False, "stage": "rojo", "place": str(target),
                  "plain": "rojo build failed: " + (done.stderr or done.stdout).strip()[-1200:]}
        return failed if detail else project_brief(failed, time.time() - begun)
    built_ms = int((time.time() - started) * 1000)
    checked = rb.check_place(target, outside=False)
    files = sorted(p for p in folder.rglob("*.luau") if "build" not in p.relative_to(folder).parts
                   and not any(part.startswith(".") for part in p.relative_to(folder).parts))
    lint = luau_lint(folder, files)
    rules = rules_of(folder)
    findings = scene_rules(target, rules, checked["reach"])
    # check_place rows carry findings with level/line/rule/text; the errors among them are what blocks.
    script_errors = [{"path": s["path"], "problems": [{k: p.get(k) for k in ("line", "rule", "text")}
                                                     for p in s.get("findings", []) if p.get("level") == "error"][:3]}
                     for s in checked["scripts"] if s.get("errors")]
    spawns = checked["reach"].get("spawns") or 0
    spawns = spawns if isinstance(spawns, int) else len(spawns)
    analyze = next(r for r in lint if r["tool"] == "luau-analyze")
    selene = next(r for r in lint if r["tool"] == "selene")
    blocking = bool(script_errors) or any(f["severity"] == "error" for f in findings) or (analyze.get("problems", 0) > 0) or (selene.get("errors", 0) > 0) \
        or not spawns
    shown = read(target, limit=6)
    result = {
        "schema": SCHEMA + ".project", "ok": not blocking, "place": str(target), "builtMs": built_ms,
        "sha256": shown["sha256"], "parts": shown["parts"], "scripts": shown["scriptCount"],
        "tags": {k: v["count"] for k, v in shown["tags"].items()},
        "spawns": spawns, "scriptErrors": script_errors[:8],
        "luauAnalyze": {k: analyze.get(k) for k in ("ran", "via", "definitions", "sourcemap", "problems", "first") if k in analyze},
        "selene": {k: selene.get(k) for k in ("ran", "errors", "warnings", "first", "suspect") if k in selene},
        "rules": bool(rules), "findings": findings[:12],
    }
    if detail:
        result["checks"] = checked
        result["read"] = shown
    bits = []
    if script_errors:
        bits.append(f"{len(script_errors)} script(s) with errors")
    if analyze.get("problems"):
        bits.append(f"luau-analyze {analyze['problems']} problem(s)")
    if selene.get("errors"):
        bits.append(f"selene {selene['errors']} error(s)")
    if findings:
        bits.append(f"{len(findings)} scene rule finding(s)")
    if not spawns:
        bits.append("no SpawnLocation")
    result["plain"] = (f"Built in {built_ms} ms, checked in {time.time() - started - built_ms / 1000:.1f} s: {shown['parts']} parts, {shown['scriptCount']} scripts, no problems."
                       if not bits else "Built; " + ", ".join(bits) + ".")
    if selene.get("suspect"):
        result["plain"] += f" Worth a look: {len(selene['suspect'])} selene warning(s) that are often bugs."
    receipts = folder / ".neyvia" / "roblox" / "projects"
    from .project_privacy import private_folder
    private_folder(folder / ".neyvia")
    receipts.mkdir(parents=True, exist_ok=True)
    path = receipts / f"{time.strftime('%Y%m%d-%H%M%S')}-{shown['sha256'][:8]}.json"
    result["receipt"] = str(path)
    path.write_text(json.dumps({k: v for k, v in result.items() if k not in ("checks", "read")}, indent=1), encoding="utf-8")
    for old in sorted(receipts.glob("*.json"))[:-20]:
        old.unlink()
    return result if detail else project_brief(result, time.time() - begun)


def receipt(path: str | Path) -> dict[str, Any]:
    """Read back a saved roblox.project or roblox.studio_test receipt (read-only), for CL checks and later turns."""
    path = Path(path)
    parts = [part.lower() for part in path.parts]
    if path.suffix.lower() != ".json" or ".neyvia" not in parts or "roblox" not in parts or not path.is_file():
        raise ValueError(f"Not a Roblox receipt: {path} (expected a .json under .neyvia/roblox/ from roblox.project or roblox.studio_test)")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not str(data.get("schema", "")).startswith(SCHEMA):
        raise ValueError(f"{path} is not a Roblox run receipt")
    return {**data, "receipt": str(path)}


# ============================================================================================ hidden Studio play test

def studio_exe() -> Path:
    from .neyvia_gamedev import ROBLOX_PLAYS_ON_WINDOWS, installed_editor
    if os.name != "nt":
        raise ValueError(ROBLOX_PLAYS_ON_WINDOWS)
    found = installed_editor("roblox")
    path = found.get("path") if isinstance(found, dict) else found
    if not path or not Path(str(path)).is_file():
        raise ValueError("Roblox Studio is not installed on this PC")
    return Path(str(path))


def install_plugin() -> dict[str, Any]:
    """Copy the autotest plugin into Studio's local Plugins folder (inert in every place without the run marker)."""
    folder = local_appdata() / "Roblox" / "Plugins"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "NeyviaAutotest.lua"
    source = PLUGIN_SOURCE.read_bytes()
    changed = not target.is_file() or target.read_bytes() != source
    if changed:
        target.write_bytes(source)
    return {"plugin": str(target), "changed": changed, "sha256": hashlib.sha256(source).hexdigest()[:16]}


# view="max": the biggest window the private desktop takes and Studio's top render quality, for frames a person judges.
VIEWS = {"standard": (1600, 900, ""), "max": (3840, 2160, "max")}
# Studio's panels take a fixed border around the game viewport: window 1600x900 gives 1116x605 frames and 3840x2160
# gives 3356x1865 (receipts, 7-8 Dec). Studio also keeps the viewport at least ~304 px tall, so 844x390 gave 360x304.
# A viewport target (viewport="844x390") sizes the window as target + this border, learned again from every run.
CHROME_DEFAULT = (484, 295)
MIN_VIEWPORT_HEIGHT = 304
CHROME_FILE = Path.home() / ".neyvia" / "tools" / "roblox" / "studio-viewport.json"
QUALITY_LINE = "NEYVIA_AUTOTEST_QUALITY "


def _size(text: Any) -> tuple[int, int] | None:
    found = re.fullmatch(r"\s*(\d{2,5})\s*[xX*]\s*(\d{2,5})\s*", str(text or ""))
    return (int(found.group(1)), int(found.group(2))) if found else None


def studio_chrome() -> tuple[int, int]:
    try:
        data = json.loads(CHROME_FILE.read_text(encoding="utf-8"))
        return int(data["chrome"][0]), int(data["chrome"][1])
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return CHROME_DEFAULT


def _learn_chrome(window: tuple[int, int], frames: tuple[int, int]) -> None:
    """Keep the border a run measured; only from windows big enough that Studio's minimum height did not clamp."""
    border = (window[0] - frames[0], window[1] - frames[1])
    if window[1] < 700 or frames[1] <= MIN_VIEWPORT_HEIGHT or not (100 <= border[0] <= 1500 and 50 <= border[1] <= 800):
        return
    if border == studio_chrome():
        return
    try:
        CHROME_FILE.parent.mkdir(parents=True, exist_ok=True)
        CHROME_FILE.write_text(json.dumps({"chrome": list(border), "window": list(window), "frames": list(frames),
                                           "at": time.strftime("%Y-%m-%dT%H:%M:%S")}), encoding="utf-8")
    except OSError:
        pass


def _saved_quality() -> str:
    """Studio's saved render quality (GlobalSettings), for runs whose plugin did not say (an older warm Studio)."""
    folder = local_appdata() / "Roblox"
    said = []
    for file in sorted(folder.glob("GlobalSettings_*.xml"))[-1:]:
        try:
            text = file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for key in ("EditQualityLevel", "QualityLevel"):
            found = re.search(r'<token name="' + key + r'">(\d+)</token>', text)
            if found:
                level = int(found.group(1))
                said.append(f"{key}={'Automatic' if level == 0 else 'Level%02d' % level}")
    return "; ".join(said)


def run_place(place_path: Path, run_id: str, args: dict[str, Any], quality: str = "", warm: str = "") -> rb.Place:
    """The place with ServerStorage/NeyviaAutotest and the capture script, in memory; the project's place is untouched.
    ``warm``: the warm session's token, which tells the plugin to stay and serve more runs after this one."""
    place = rb.Place.load(place_path)
    storage = place.ensure("ServerStorage", "ServerStorage")
    for item in list(storage.findall("Item")):
        if rb.name_of(item) == "NeyviaAutotest":
            storage.remove(item)
    folder = rb.new_item(place, "Folder", "NeyviaAutotest")
    for name, value in (("RunId", run_id), ("Args", json.dumps(args)), ("Quality", quality), ("Warm", warm)):
        node = rb.new_item(place, "StringValue", name)
        rb.put(node, "Value", value, "string")
        folder.append(node)
    storage.append(folder)
    player_scripts = place.ensure("StarterPlayer", "StarterPlayer")
    scripts = next((i for i in player_scripts.findall("Item") if i.get("class") == "StarterPlayerScripts"), None)
    if scripts is None:
        scripts = rb.new_item(place, "StarterPlayerScripts", "StarterPlayerScripts")
        player_scripts.append(scripts)
    scripts.append(rb.new_script(place, "LocalScript", "NeyviaCapture", CAPTURE_SOURCE))
    return place


def run_copy(place_path: Path, run_dir: Path, run_id: str, args: dict[str, Any], delay: float = 8.0,
             quality: str = "", warm: str = "", place: rb.Place | None = None) -> Path:
    """A copy of the place with ServerStorage/NeyviaAutotest saved in the run folder, for Studio to open."""
    place = place or run_place(place_path, run_id, args, quality, warm)
    target = run_dir / ("run-" + place_path.stem + ".rbxlx")
    place.save(target)
    return target


class Window:
    """This run's Studio window on its private desktop (never Paul's): shown and sized there so the viewport renders
    at a useful size. Screenshots come from the engine itself (CaptureService), not from the window: PrintWindow
    cannot read Studio's GPU viewport even on a visible desktop, and DWM does not compose a private desktop."""

    def __init__(self, hidden: Any):
        import ctypes as C
        from ctypes import wintypes as W
        self.C, self.W, self.hidden = C, W, hidden
        self.u = C.WinDLL("user32", use_last_error=True)

    def windows(self) -> list[tuple[int, int, str]]:
        C, W, u = self.C, self.W, self.u
        found: list[tuple[int, int, str]] = []
        callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

        @callback
        def visit(hwnd, _):
            pid = W.DWORD()
            u.GetWindowThreadProcessId(hwnd, C.byref(pid))
            if pid.value == self.hidden.pid:
                rect = W.RECT()
                u.GetWindowRect(hwnd, C.byref(rect))
                title = C.create_unicode_buffer(300)
                u.GetWindowTextW(hwnd, title, 300)
                found.append(((rect.right - rect.left) * (rect.bottom - rect.top), int(hwnd), title.value))
            return True
        u.EnumDesktopWindows.argtypes = [W.HANDLE, callback, W.LPARAM]
        u.EnumDesktopWindows(W.HANDLE(self.hidden.desk), visit, 0)
        return found

    def show(self, width: int = 1600, height: int = 900) -> bool:
        box: dict[str, Any] = {}

        def work():
            W, u = self.W, self.u
            u.SetThreadDesktop(W.HANDLE(self.hidden.desk))
            titled = [r for r in self.windows() if ".rbxl" in r[2]]
            if not titled:
                return
            hwnd = max(titled)[1]
            # SWP_NOSENDCHANGING: no WM_WINDOWPOSCHANGING, so a window bigger than the screen keeps its size
            u.SetWindowPos(W.HWND(hwnd), None, 0, 0, width, height, 0x0004 | 0x0010 | (0x0400 if width > 1920 or height > 1080 else 0))
            u.ShowWindow(W.HWND(hwnd), 4)  # SW_SHOWNOACTIVATE, on the private desktop
            box["ok"] = True
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(10)
        return bool(box.get("ok"))


# a run keeps up to this many frames: a long VFX or animation section asks for 40-60 at 4K (7 Dec)
MAX_SHOTS = 80


CAPTURE_SOURCE = """-- Injected by Neyvia into run copies only: screenshots on request, from the engine itself.
-- A server test script sets workspace:SetAttribute("NeyviaShot", "<label>") and waits about a second.
local CaptureService = game:GetService("CaptureService")
local function shoot()
	local label = workspace:GetAttribute("NeyviaShot")
	if type(label) ~= "string" or label == "" then
		return
	end
	task.wait(0.15)
	local ok, err = pcall(function()
		CaptureService:CaptureScreenshot(function(contentId)
			print("NEYVIA_CAPTURED " .. label .. " " .. tostring(contentId))
			-- client-local: a game's own client script can wait for this before telling its server to move on
			workspace:SetAttribute("NeyviaCaptured", label)
		end)
	end)
	if not ok then
		print("NEYVIA_CAPTURE_FAILED " .. label .. " " .. tostring(err))
	end
end
workspace:GetAttributeChangedSignal("NeyviaShot"):Connect(shoot)

-- Automated tests are silent (play tests played their sound out loud on the PC). Every Sound on this client is
-- routed into one muted SoundGroup, including sounds made later and sounds a game script moves to its own group.
-- Run copies only: the shipped place never contains this script, so the game keeps its sound.
local mute = Instance.new("SoundGroup")
mute.Name = "NeyviaTestMute"
mute.Volume = 0
mute.Parent = game:GetService("SoundService")
local function silence(item)
	if item:IsA("Sound") then
		item.SoundGroup = mute
		item:GetPropertyChangedSignal("SoundGroup"):Connect(function()
			if item.SoundGroup ~= mute then
				item.SoundGroup = mute
			end
		end)
	end
end
-- the game's own containers (a LocalScript may not walk the core UI, so not game:GetDescendants())
local roots = { workspace, game:GetService("SoundService"), game:GetService("ReplicatedStorage"),
	game:GetService("Lighting"), game:GetService("Players").LocalPlayer }
for _, root in roots do
	pcall(function()
		for _, item in root:GetDescendants() do
			pcall(silence, item)
		end
		root.DescendantAdded:Connect(function(item)
			pcall(silence, item)
		end)
	end)
end
"""


def newest_capture(since: float, taken: set[str], pid: int) -> Path | None:
    """Studio writes CaptureService screenshots to tmp-capture-storage as wob-<pid>...; only this Studio's count."""
    folder = local_appdata() / "Roblox" / "tmp-capture-storage"
    rows = []
    for file in folder.glob(f"wob-{pid}*"):
        try:
            stat = file.stat()
        except OSError:
            continue
        key = f"{file.name}:{stat.st_mtime_ns}"
        if stat.st_mtime >= since - 1 and key not in taken and stat.st_size > 0:
            rows.append((stat.st_mtime, file, key))
    if not rows:
        return None
    # the oldest unclaimed file: captures land in the order they were asked for, and at 4K several can queue up, so
    # taking the newest would hand one label the next label's frame and leave the next with none
    _, file, key = min(rows)
    taken.add(key)
    return file


def glance(image: Any) -> dict[str, Any]:
    """LAYA's cheapest look: is there a picture at all (not black, not one flat colour, enough detail)."""
    from PIL import ImageStat
    small = image.convert("L").resize((160, 90))
    stat = ImageStat.Stat(small)
    mean, spread = stat.mean[0], stat.stddev[0]
    edges = sum(abs(a - b) for a, b in zip(small.tobytes()[1:], small.tobytes()[:-1])) / (160 * 90)
    problems = []
    if mean < 8:
        problems.append("black frame")
    if spread < 6:
        problems.append("near-uniform frame")
    if edges < 1.5:
        problems.append("almost no detail")
    return {"mean": round(mean, 1), "spread": round(spread, 1), "detail": round(edges, 2), "problems": problems,
            "fingerprint": hashlib.sha1(small.resize((16, 9)).tobytes()).hexdigest()[:12]}


def save_shot(source: Path, target: Path, quality: int = 85) -> Any:
    """The engine's PNG as a JPEG (about a tenth of the bytes); returns the decoded RGB image for the glance."""
    import io
    from PIL import Image
    last: Exception | None = None
    for _ in range(5):  # Studio may still be finishing the file
        try:
            with Image.open(io.BytesIO(source.read_bytes())) as image:
                rgb = image.convert("RGB")
            rgb.save(target, "JPEG", quality=quality, optimize=True)
            return rgb
        except OSError as error:
            last = error
            time.sleep(0.2)
    raise last or OSError(f"could not read {source}")


VISION_EDGE, VISION_PIXELS = 1568, 1_150_000  # what a vision model reads without shrinking the picture first


def contact_sheet(shots: list[dict[str, Any]], target: str | Path, *, columns: int = 4, width: int = 400,
                  quality: int = 80) -> str | None:
    """All of a run's screenshots as one labelled grid (one image read instead of one per shot).

    Thumbnails up to ``width`` px wide in ``columns`` columns, each under a strip with its number and label (red when
    the glance found a problem). The width steps down until the sheet fits what a vision model reads unshrunk
    (1568 px edge, about 1.15 MP), so no detail is paid for and then thrown away."""
    from PIL import Image, ImageDraw, ImageFont
    rows = [s for s in shots if s.get("path") and Path(s["path"]).is_file()]
    if not rows:
        return None
    images = []
    for shot in rows:
        with Image.open(shot["path"]) as image:
            images.append((shot, image.convert("RGB")))
    strip, gap = 22, 4
    cols = min(columns, len(images))
    lines = math.ceil(len(images) / cols)
    aspect = max(img.height / img.width for _, img in images)
    while width > 160:
        sheet_w = cols * width + (cols + 1) * gap
        sheet_h = lines * (round(width * aspect) + strip) + (lines + 1) * gap
        if max(sheet_w, sheet_h) <= VISION_EDGE and sheet_w * sheet_h <= VISION_PIXELS:
            break
        width -= 8
    thumbs = [(shot, img.resize((width, max(1, round(img.height * width / img.width))), Image.LANCZOS)) for shot, img in images]
    tall = max(t.height for _, t in thumbs)
    sheet = Image.new("RGB", (cols * width + (cols + 1) * gap, lines * (tall + strip) + (lines + 1) * gap), (22, 22, 22))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("arial.ttf", 15)
    except OSError:
        font = ImageFont.load_default(size=15)
    for index, (shot, thumb) in enumerate(thumbs):
        x = gap + (index % cols) * (width + gap)
        y = gap + (index // cols) * (tall + strip + gap)
        number = Path(shot["path"]).name.split("-", 1)[0]
        bad = shot.get("problems") or shot.get("error")
        draw.text((x + 4, y + 3), f"{number} {shot.get('label', '')}" + (" (" + ", ".join(shot.get("problems") or []) + ")" if bad else ""),
                  fill=(255, 110, 110) if bad else (235, 235, 235), font=font)
        sheet.paste(thumb, (x, y + strip))
    target = Path(target)
    sheet.save(target, "JPEG", quality=quality, optimize=True)
    return str(target)


FAIL_LINE = re.compile(r"\bFAIL(ED)?\b")


def studio_brief(receipt: dict[str, Any]) -> dict[str, Any]:
    """The compact answer of roblox.studio_test: plain line, ok, status, the game's result, errors (distinct, at most
    10), when the run did not pass the prints that name a failed check (any line with FAIL) plus a 5-line tail, or
    the last 15 prints when no line says FAIL, shot file names (in the receipt's folder), the contact
    sheet and the receipt path. Glance numbers, fingerprints, plugin and desktop details stay in the receipt."""
    ok = bool(receipt.get("ok"))
    errors, total = _unique(receipt.get("errors") or [], 10)
    out: dict[str, Any] = {"schema": receipt.get("schema"), "ok": ok, "status": receipt.get("status"), "plain": receipt.get("plain", ""),
                           "value": receipt.get("value") or {}, "errors": errors, "seconds": receipt.get("seconds"),
                           "runId": receipt.get("runId"), "receipt": receipt.get("receipt")}
    if total > len(errors):
        out["moreErrors"] = total - len(errors)
    if receipt.get("error"):
        out["error"] = str(receipt["error"])[:300]
    failures = receipt.get("failures") or []
    if not ok and failures:
        # the failed checks with their details, wherever they were in the run; a short tail for context
        out["failures"] = failures[:20]
        out["prints"] = list(receipt.get("prints") or [])[-5:]
    elif not ok and receipt.get("prints"):
        out["prints"] = list(receipt["prints"])[-15:]
    shots = receipt.get("shots") or []
    out["shots"] = [Path(s["path"]).name if s.get("path") else f"{s.get('label')} ({s.get('error', 'missing')})" for s in shots]
    if receipt.get("shotsDropped"):
        out["shotsDropped"] = receipt["shotsDropped"]
    if receipt.get("viewport"):
        out["viewport"] = {k: v for k, v in receipt["viewport"].items() if k in ("window", "frames", "asked", "matched")}
    if receipt.get("quality"):
        out["quality"] = receipt["quality"].get("renderedAt")
    if receipt.get("contact"):
        out["contact"] = receipt["contact"]
    if receipt.get("shotProblems"):
        out["shotProblems"] = receipt["shotProblems"]
    if receipt.get("repeatedFrames"):
        out["repeatedFrames"] = True
    if receipt.get("only"):
        out["only"] = receipt["only"]
    if receipt.get("retriedAfter"):
        out["retriedAfter"] = (receipt["retriedAfter"] or {}).get("plain")
    return out


def prune_runs(folder: Path, keep: int = 20) -> None:
    """Keep the newest ``keep`` finished run folders (they hold full-size shots); unfinished ones are never touched."""
    runs = sorted(p for p in folder.iterdir() if p.is_dir() and re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", p.name)
                  and (p / "receipt.json").is_file())
    for old in runs[:-keep]:
        shutil.rmtree(old, ignore_errors=True)


# ============================================================================================ warm Studio
# studio_test(warm=True) keeps this place's hidden Studio open between runs. The next run sends only the services whose
# children or simple properties changed, as one model file in Studio's own content folder; the plugin reads it with
# game:GetObjects("rbxasset://neyvia/<token>/req-<n>.rbxmx"), swaps them in and plays again. Measured on a 6456-part
# place (7 Dec): the whole Workspace (8.1 MB, 6901 instances) loads in 0.25 s and parents in 0.30 s, where a fresh
# Studio takes ~22 s to launch, open the place and wait out its recovery check. One warm Studio per place, closed after
# WARM_IDLE seconds unused (each holds 1-2 GB) or with roblox.studio_warm action=stop; the job object ends it with us.
# A warm Studio must never starve other Studios: on 7 Dec one kept its sign-in refresh failing (3281 "401 Unauthorized"
# lines from 11 min in) and every Studio launched after it stopped at the NamedMutex
# "www.roblox.com-RefreshingAccessTokenMutex-Studio" line for 40 min. So it is recycled after WARM_MAX_AGE seconds, as
# soon as its own log shows WARM_AUTH_FAILS sign-in failures, and released after WARM_IDLE seconds between batches.
WARM_IDLE = 120
WARM_MAX_AGE = 600
WARM_AUTH_FAILS = 5
WARM_AUTH_LINE = "401 Unauthorized"
WARM_SKIP_CHILDREN = {"Terrain", "Camera"}  # the engine's own objects stay where they are
_testing: dict[str, Any] = {}  # play tests running in this process: place -> its hidden Studio


def stop_test(place_path: str | Path) -> bool:
    """End a running play test's hidden Studio (only one this process started); the run then reports it did not finish."""
    hidden = _testing.get(str(Path(place_path).resolve()).casefold())
    if hidden:
        hidden.close()
    return bool(hidden)


_warm_lock = threading.Lock()
_warm: dict[str, dict[str, Any]] = {}
_warm_reaper: threading.Thread | None = None
_REFERENT = re.compile(r'referent="([^"]+)"')


def _simple_props(item: ET.Element) -> dict[str, Any]:
    """A service's properties the plugin can set back: bool, numbers, strings, enum tokens, Color3, Vector3."""
    out: dict[str, Any] = {}
    props = item.find("Properties")
    for node in props if props is not None else []:
        key, tag = node.get("name"), node.tag
        if not key or key == "Name":
            continue
        try:
            if tag == "bool":
                out[key] = (node.text or "").strip() == "true"
            elif tag in ("int", "int64", "token"):
                out[key] = int((node.text or "0").strip())
            elif tag in ("float", "double"):
                out[key] = float((node.text or "0").strip())
            elif tag in ("string", "ProtectedString"):
                out[key] = node.text or ""
            elif tag in ("Color3", "Vector3"):
                axes = ("R", "G", "B") if tag == "Color3" else ("X", "Y", "Z")
                out[key] = {tag: [float(node.findtext(a) or 0) for a in axes]}
            elif tag == "Color3uint8":
                value = int((node.text or "0").strip())
                out[key] = {"Color3": [((value >> s) & 255) / 255 for s in (16, 8, 0)]}
        except ValueError:
            continue
    return out


def _service_state(place: rb.Place) -> dict[str, dict[str, Any]]:
    """Per service (by class): a hash of its children and its simple properties. Referents are renumbered in document
    order first, because Rojo writes new random ones on every build."""
    state: dict[str, dict[str, Any]] = {}
    for item in place.root.findall("Item"):
        cls = item.get("class") or ""
        if not cls or cls in state:
            continue
        # the run's own NeyviaAutotest folder changes every run and only matters when Studio opens: never resent
        children = [c for c in item.findall("Item") if c.get("class") not in WARM_SKIP_CHILDREN
                    and not (cls == "ServerStorage" and rb.name_of(c) == "NeyviaAutotest")]
        # whitespace between tags is no change (saving a place re-indents it); referents renumbered in order
        xml = re.sub(r">\s+<", "><", "".join(ET.tostring(c, encoding="unicode") for c in children))
        order: dict[str, str] = {}
        for ref in _REFERENT.findall(xml):
            order.setdefault(ref, str(len(order)))
        xml = re.sub(r'referent="([^"]+)"', lambda m: 'referent="' + order[m.group(1)] + '"', xml)
        xml = re.sub(r"(<Ref [^>]*>)([^<]+)(</Ref>)", lambda m: m.group(1) + order.get(m.group(2), m.group(2)) + m.group(3), xml)
        props = _simple_props(item)
        state[cls] = {"children": hashlib.sha256(xml.encode("utf-8")).hexdigest(), "props": props,
                      "item": item, "kids": children}
    return state


def _xml_value(parent: ET.Element, cls: str, name: str, value: str | None = None) -> ET.Element:
    item = ET.SubElement(parent, "Item", {"class": cls, "referent": "NEYVIA" + uuid.uuid4().hex[:24].upper()})
    props = ET.SubElement(item, "Properties")
    ET.SubElement(props, "string", {"name": "Name"}).text = name
    if value is not None:
        ET.SubElement(props, "string", {"name": "Value"}).text = value
    return item


def _warm_request(entry: dict[str, Any], place: rb.Place, run_id: str, args: dict[str, Any], quality: str) -> dict[str, Any]:
    """Write the next request for the warm Studio: only the services that changed since what it holds."""
    state = _service_state(place)
    root = ET.Element("roblox", {"version": "4"})
    request = _xml_value(root, "Folder", "NeyviaRequest")
    _xml_value(request, "StringValue", "RunId", run_id)
    _xml_value(request, "StringValue", "Args", json.dumps(args))
    _xml_value(request, "StringValue", "Quality", quality)
    services = _xml_value(request, "Folder", "Services")
    sent: list[str] = []
    held = entry["state"]
    for cls, now in state.items():
        was = held.get(cls) or {}
        changed_props = {k: v for k, v in now["props"].items() if was.get("props", {}).get(k) != v}
        swap_children = now["children"] != was.get("children")
        if not changed_props and not swap_children:
            continue
        folder = _xml_value(services, "Folder", cls)
        if changed_props:
            _xml_value(folder, "StringValue", "Props", json.dumps(changed_props))
        if swap_children:
            box = _xml_value(folder, "Folder", "Children")
            box.extend(now["kids"])  # moved, not copied: this in-memory place is used for nothing else
        sent.append(cls + ("" if swap_children else " (properties)"))
    entry["seq"] += 1
    target = entry["content"] / f"req-{entry['seq']}.rbxmx"
    target.parent.mkdir(parents=True, exist_ok=True)
    data = ET.tostring(root, encoding="unicode")
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(data, encoding="utf-8")
    os.replace(temp, target)  # whole or not at all: the plugin polls for this name
    # what the Studio will hold once the plugin reports the swap; adopted only then (a failed swap leaves it unknown)
    entry["pending"] = {cls: {"children": s["children"], "props": s["props"]} for cls, s in state.items()}
    return {"services": sent, "requestKB": round(len(data) / 1024), "file": str(target)}


def _close_warm(entry: dict[str, Any]) -> None:
    """End a warm Studio we started (its job object) and remove its request folder and run copy."""
    hidden = entry.get("hidden")
    if hidden is not None:
        hidden.close()
    if entry.get("content"):
        shutil.rmtree(entry["content"], ignore_errors=True)
    copy = entry.get("copy")
    for leftover in ((copy, copy.with_name(copy.name + ".lock")) if copy else ()):
        try:
            leftover.unlink()
        except OSError:
            pass


def _warm_auth_fails(entry: dict[str, Any]) -> int:
    """Sign-in failures in this warm Studio's own log since it started (read on from where the last look stopped)."""
    log = entry.get("log")
    if not log:
        return entry.get("authFails", 0)
    try:
        with Path(log).open("rb") as handle:
            handle.seek(entry.get("logAt", 0))
            data = handle.read()
            entry["logAt"] = handle.tell()
    except OSError:
        return entry.get("authFails", 0)
    entry["authFails"] = entry.get("authFails", 0) + data.count(WARM_AUTH_LINE.encode())
    return entry["authFails"]


def _warm_spent(entry: dict[str, Any]) -> str:
    """Why this warm Studio must go now ('' while it may serve another run)."""
    if entry.get("hidden") is None or not entry["hidden"].alive():
        return "not running"
    if time.time() - entry.get("born", time.time()) > WARM_MAX_AGE:
        return f"older than {WARM_MAX_AGE} s"
    fails = _warm_auth_fails(entry)
    if fails >= WARM_AUTH_FAILS:
        return f"its sign-in refresh failed {fails} times (it would hold Roblox's token mutex from other Studios)"
    return ""


def _reap_warm() -> None:
    """Close warm Studios unused for WARM_IDLE seconds, spent (_warm_spent) or no longer running; every 20 s."""
    global _warm_reaper
    while True:
        time.sleep(20)
        with _warm_lock:
            for key, entry in list(_warm.items()):
                if entry.get("busy"):
                    continue
                if _warm_spent(entry) or time.time() - entry.get("used", 0) > WARM_IDLE:
                    _warm.pop(key, None)
                    _close_warm(entry)
            if not _warm:
                _warm_reaper = None
                return


def studio_warm(action: str = "status", place_path: str | Path | None = None) -> dict[str, Any]:
    """The warm Studios this Neyvia holds: status lists them; stop closes one place's (or all with no place)."""
    key = str(Path(place_path).resolve()).casefold() if place_path else None
    with _warm_lock:
        rows = [{"place": str(e.get("place")), "pid": e["hidden"].pid if e.get("hidden") else None,
                 "runs": e.get("runs", 0), "busy": bool(e.get("busy")), "idleSeconds": round(time.time() - e.get("used", 0)),
                 "ageSeconds": round(time.time() - e.get("born", time.time())), "authFails": e.get("authFails", 0),
                 "alive": bool(e.get("hidden") and e["hidden"].alive())} for k, e in _warm.items() if key in (None, k)]
        if action == "stop":
            for k in [k for k in _warm if key in (None, k)]:
                _close_warm(_warm.pop(k))
            return {"ok": True, "stopped": rows, "plain": f"Closed {len(rows)} warm Studio(s)."}
    if action != "status":
        raise ValueError("action must be status or stop")
    return {"ok": True, "warm": rows, "idleLimitSeconds": WARM_IDLE, "maxAgeSeconds": WARM_MAX_AGE,
            "plain": f"{len(rows)} warm Studio(s) open." if rows else "No warm Studio open."}


SIGNED_OUT_LINE = "[FLog::QuickSignInUtil] QR Create"  # only a signed-out Studio draws the QR sign-in page
UPDATE_LINE = "About to exit application due to update"  # an out-of-date Studio quits to update itself before opening a place


class LogTail:
    """Read Studio's own log files from the run's start; prints from the game land here.

    Logs that already exist (other Studios, Paul's) are read only from their current end, and a file becomes this
    run's log only once it carries this run's BEGIN line; everything else is ignored."""

    def __init__(self, since: float):
        self.folder = local_appdata() / "Roblox" / "logs"
        self.since = since - 2
        self.offsets: dict[Path, int] = {}
        for file in self.folder.glob("*Studio*.log"):
            try:
                self.offsets[file] = file.stat().st_size
            except OSError:
                pass
        self.offsets_at_start = set(self.offsets)
        self.rest: dict[Path, str] = {}
        self.owner: Path | None = None
        # A Studio log new since the run started that shows Studio's sign-in QR page: the Roblox account on this PC is
        # signed out, and no Studio (ours or another chat's) will open a place until Paul signs in.
        self.signed_out: Path | None = None
        self.updating = False

    def lines(self, run_id: str) -> list[str]:
        out: list[str] = []
        files = [self.owner] if self.owner else list(self.folder.glob("*Studio*.log"))
        for file in files:
            try:
                if file.stat().st_size <= self.offsets.get(file, 0):
                    continue
                with file.open("rb") as handle:
                    handle.seek(self.offsets.get(file, 0))
                    data = handle.read()
                    self.offsets[file] = handle.tell()
            except OSError:
                continue
            text = self.rest.pop(file, "") + data.decode("utf-8", "replace")
            rows = text.split(chr(10))
            self.rest[file] = rows.pop()  # a partial last line waits for the rest
            if self.owner is None and self.signed_out is None and file not in self.offsets_at_start                     and any(SIGNED_OUT_LINE in row for row in rows):
                self.signed_out = file
            if self.owner is None and file not in self.offsets_at_start and any(UPDATE_LINE in row for row in rows):
                self.updating = True
            if self.owner is None:
                index = next((i for i, row in enumerate(rows) if "NEYVIA_AUTOTEST_BEGIN " + run_id in row
                              or "NEYVIA_AUTOTEST_SWAP " + run_id in row), None)
                if index is None:
                    continue
                self.owner, rows = file, rows[index:]
            out.extend(row.rstrip(chr(13)) for row in rows)
        return out


def studio_test(place_path: str | Path, *, args: dict[str, Any] | None = None, seconds: int = 120,
                shots: bool = True, keep_open: bool = False, only: list[str] | None = None,
                detail: bool = False, view: str = "standard", warm: bool = False, viewport: str = "",
                quality: str = "") -> dict[str, Any]:
    """A hidden Studio play test with read-back and screenshots. Closes only the Studio it started.

    Returns the compact brief (studio_brief); detail=true returns the whole receipt. The receipt on disk always has
    every field. ``only`` names the game's test sections to run (passed as args.neyvia.only; the game decides).
    Studio sometimes ends a play test a fraction of a second after starting it, before the game's server exists
    (no prints, empty result). That run proves nothing, so it is reported as ended-early and retried once.
    ``viewport``: "WxH" frames wanted (the window is sized around it; Studio keeps frames at least ~304 px tall);
    ``quality``: "max" or "1".."21" to render at that Studio quality level and put the setting back. The receipt says
    the window, the real frame size and the quality level every run rendered at."""
    only = [str(name).strip() for name in (only or []) if str(name).strip()][:64]
    view = view if view in VIEWS else "standard"
    if warm and not keep_open:
        out = _studio_test_warm(place_path, args=args, seconds=seconds, shots=shots, only=only, view=view,
                                viewport=viewport, quality=quality)
        return out if detail else studio_brief(out)
    first = _studio_test_once(place_path, args=args, seconds=seconds, shots=shots, keep_open=keep_open, only=only,
                              view=view, viewport=viewport, quality=quality)
    if first.get("status") != "ended-early" or keep_open:
        return first if detail else studio_brief(first)
    again = _studio_test_once(place_path, args=args, seconds=seconds, shots=shots, keep_open=keep_open, only=only,
                              view=view, viewport=viewport, quality=quality)
    again["retriedAfter"] = {"runId": first.get("runId"), "receipt": first.get("receipt"), "plain": first.get("plain")}
    Path(again["receipt"]).write_text(json.dumps(again, indent=1), encoding="utf-8")
    return again if detail else studio_brief(again)


def _studio_test_warm(place_path: str | Path, *, args: dict[str, Any] | None, seconds: int, shots: bool,
                      only: list[str], view: str, viewport: str = "", quality: str = "") -> dict[str, Any]:
    """One run on this place's warm Studio, starting it if there is none; a warm Studio that fails is closed and the
    run is tried once more on a fresh one. If another run is using it, this run goes cold."""
    global _warm_reaper
    place_path = Path(place_path).resolve()
    key = str(place_path).casefold()
    recycled = ""
    with _warm_lock:
        entry = _warm.get(key)
        if entry and not entry.get("busy"):
            recycled = _warm_spent(entry)
            if recycled:
                _close_warm(_warm.pop(key))
                entry = None
        busy = bool(entry and entry.get("busy"))
        if entry and not busy:
            entry["busy"] = True
    if busy:
        out = _studio_test_once(place_path, args=args, seconds=seconds, shots=shots, only=only, view=view,
                                viewport=viewport, quality=quality)
        out["warm"] = {"used": False, "why": "this place's warm Studio was serving another run"}
        return out
    for attempt in (1, 2):
        fresh = entry is None
        if fresh:
            entry = {"busy": True, "token": uuid.uuid4().hex[:12], "seq": 0, "state": {}, "place": place_path, "runs": 0,
                     "born": time.time()}
        out = _studio_test_once(place_path, args=args, seconds=seconds, shots=shots, only=only, view=view, warm=entry,
                                viewport=viewport, quality=quality)
        if recycled and fresh and isinstance(out.get("warm"), dict):
            out["warm"]["recycled"] = recycled
        entry["runs"] += 1
        entry["used"] = time.time()
        healthy = out.get("status") in ("played", "ended-early") and entry.get("hidden") is not None and entry["hidden"].alive()
        with _warm_lock:
            if healthy:
                entry["busy"] = False
                _warm[key] = entry
                if _warm_reaper is None:
                    _warm_reaper = threading.Thread(target=_reap_warm, daemon=True, name="neyvia-roblox-warm-reaper")
                    _warm_reaper.start()
            else:
                _warm.pop(key, None)
                _close_warm(entry)
        if healthy or fresh or attempt == 2:
            return out
        entry = None  # the warm Studio failed this run: once more on a fresh one
    return out


def _studio_test_once(place_path: str | Path, *, args: dict[str, Any] | None = None, seconds: int = 120,
                      shots: bool = True, keep_open: bool = False, only: list[str] | None = None,
                      view: str = "standard", warm: dict[str, Any] | None = None, viewport: str = "",
                      quality: str = "") -> dict[str, Any]:
    from .neyvia_unity import Hidden
    place_path = Path(place_path).resolve()
    if not place_path.is_file():
        raise ValueError(f"No place at {place_path}")
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    run_dir = place_path.parent / ".neyvia" / "roblox" / "studio-tests" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    plugin = install_plugin()
    test_args = {"neyvia": {"runId": run_id, "seconds": int(seconds), **(args or {}), **({"only": list(only)} if only else {})}}
    width, height, view_quality = VIEWS.get(view, VIEWS["standard"])
    quality = str(quality or "").strip().lower() or view_quality
    if quality not in ("", "max") and not (quality.isdigit() and 1 <= int(quality) <= 21):
        raise ValueError('quality is "max" or a Studio level 1-21')
    asked = _size(viewport) if viewport else None
    if viewport and not asked:
        raise ValueError('viewport is "WxH", for example "844x390"')
    chrome = studio_chrome()
    if asked:
        width, height = asked[0] + chrome[0], max(asked[1], MIN_VIEWPORT_HEIGHT) + chrome[1]
    reuse = bool(warm and warm.get("hidden"))
    warm_info: dict[str, Any] = {}
    if reuse:
        # the warm Studio already holds the place: send only what changed, no launch, no place load
        place = run_place(place_path, run_id, test_args, quality)
        hidden, window, copy = warm["hidden"], warm["window"], None
        started = time.time()
        tail = LogTail(started)
        warm_info = _warm_request(warm, place, run_id, test_args, quality)
        shown = warm.get("view") == (width, height) or window.show(width, height)
        warm["view"] = (width, height)
        deadline = started + 30 + seconds
    else:
        place = run_place(place_path, run_id, test_args, quality, warm["token"] if warm else "")
        copy = run_copy(place_path, run_dir, run_id, test_args, quality=quality, place=place)
        exe = studio_exe()
        started = time.time()
        tail = LogTail(started)
        # Studio runs on a private desktop (CreateDesktop) in a kill-on-close job: nothing reaches Paul's screen.
        hidden = Hidden([str(exe), str(copy)], str(run_dir), None, show=0, prefix="Neyvia-Roblox-")
        _testing[str(Path(place_path).resolve()).casefold()] = hidden
        window = Window(hidden)
        shown = False
        deadline = started + 90 + seconds
        if warm is not None:
            warm.update(hidden=hidden, window=window, copy=copy, content=exe.parent / "content" / "neyvia" / warm["token"],
                        state={cls: {"children": s["children"], "props": s["props"]} for cls, s in _service_state(place).items()})
    captured, errors, prints, result = [], [], [], None
    dropped: list[str] = []  # labels asked for past MAX_SHOTS
    quality_said = ""
    failures: list[str] = []  # every print that names a failed check, kept whole-run (the tail may not reach them)
    taken: set[str] = set()
    began = ended = None
    status = "no-result"
    try:
        while time.time() < deadline:
            if not hidden.alive():
                tail.lines(run_id)  # Studio's last words say why it quit
                status = "studio-update" if tail.updating and began is None else "studio-exited"
                break
            if not shown and time.time() - started > 4:
                shown = window.show(width, height)
                if shown and warm is not None:
                    warm["view"] = (width, height)
            fresh = tail.lines(run_id)
            if tail.signed_out is not None and began is None:
                status = "signed-out"
                break
            if fresh:
                with (run_dir / "studio.log").open("a", encoding="utf-8") as kept:
                    kept.write(chr(10).join(fresh) + chr(10))
            for line in fresh:
                if "NEYVIA_AUTOTEST_SWAP " + run_id in line:
                    said = line.split("NEYVIA_AUTOTEST_SWAP " + run_id, 1)[1].strip()
                    warm_info["swap"] = said[:300]
                    if " failed: " in said:
                        warm_info["failed"] = True
                    elif warm is not None and warm.get("pending"):
                        warm["state"] = warm.pop("pending")
                    continue
                if "NEYVIA_AUTOTEST_BEGIN " + run_id in line:
                    began = time.time()
                    continue
                if "NEYVIA_AUTOTEST_RESULT " + run_id in line:
                    raw = line.split("NEYVIA_AUTOTEST_RESULT " + run_id, 1)[1].strip()
                    try:
                        result = json.loads(raw)
                    except json.JSONDecodeError:
                        result = {"succeeded": False, "error": "result line was not JSON", "raw": raw[:400]}
                    continue
                if QUALITY_LINE + run_id in line:  # the plugin says it just before BEGIN
                    said = line.split(QUALITY_LINE + run_id, 1)[1].strip().replace("Enum.QualityLevel.", "")
                    quality_said = (said.replace("set ", "set for this run: ", 1) if said.startswith("set ") else
                                    said.replace("studio ", "Studio's own setting: ", 1))[:200]
                    continue
                if began is None:
                    continue
                shot = CAPTURED.search(line)
                if shot and shots and len(captured) >= MAX_SHOTS:
                    dropped.append(shot.group(1))
                    continue
                if shot and shots:
                    label = shot.group(1)
                    file = None
                    for _ in range(20):  # the engine writes the PNG just before the callback; allow a moment
                        file = newest_capture(began, taken, hidden.pid)
                        if file:
                            break
                        time.sleep(0.1)
                    row: dict[str, Any] = {"label": label}
                    if file:
                        path = run_dir / f"{len(captured) + 1:02d}-{label}.jpg"
                        try:
                            made = file.stat().st_mtime
                            image = save_shot(file, path)
                            row.update(glance(image), width=image.width, height=image.height, path=str(path),
                                       capturedAt=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(made)) + f".{int(made % 1 * 1000):03d}",
                                       t=round(made - began, 2))
                        except OSError as error:
                            row["error"] = f"capture unreadable: {error}"[:200]
                    else:
                        row["error"] = "capture file not found"
                    captured.append(row)
                    continue
                if "NEYVIA_CAPTURE_FAILED" in line:
                    captured.append({"label": line.split("NEYVIA_CAPTURE_FAILED", 1)[1].strip()[:80], "error": "capture failed"})
                    continue
                match = ERROR_LINE.search(line)
                if match and "NeyviaAutotest" not in line and "NeyviaCapture" not in line:
                    text = (match.group(1) or match.group(2) or "").strip()
                    if text and len(errors) < 40 and not text.startswith("Flag "):
                        errors.append(text[:300])
                elif "[FLog::CreatorOutput]" in line and "Disconnect from" not in line:
                    said = line.split("[FLog::CreatorOutput]", 1)[1].strip()[:300]
                    prints.append(said)
                    if FAIL_LINE.search(said) and len(failures) < 30:
                        failures.append(re.sub(r"\s{2,}", " ", said))
                    if len(prints) > 400:
                        del prints[:200]  # keep the end: test scripts print their verdict last
            if result is not None:
                status = "played"
                ended = time.time()
                break
            time.sleep(0.2)
    finally:
        _testing.pop(str(Path(place_path).resolve()).casefold(), None)
        if warm is not None and tail.owner is not None and warm.get("log") != str(tail.owner):
            warm["log"], warm["logAt"] = str(tail.owner), 0  # the auth check reads it from the start
        if reuse:
            try:
                Path(warm_info.get("file") or "").unlink()  # read by now, or the run is over
            except OSError:
                pass
        elif not keep_open and warm is None:
            hidden.close()
            for leftover in (copy, copy.with_name(copy.name + ".lock")):  # the run copy is rebuilt every run
                try:
                    leftover.unlink()
                except OSError:
                    pass
    value = (result or {}).get("value") or {}
    repeated = len({c.get("fingerprint") for c in captured if c.get("fingerprint")}) < len([c for c in captured if c.get("fingerprint")])
    shot_nodes = [{"id": "shot:" + c["label"], "kind": "roblox-shot", "certainty": "observed",
                   "measurements": {"problems": len(c.get("problems") or []) + (1 if c.get("error") else 0)}} for c in captured]
    shot_findings = judge_nodes(shot_nodes, {n["id"]: f"Screenshot {n['id'][5:]} is blank, flat or missing." for n in shot_nodes})
    bad_shots = [f["node"][5:] for f in shot_findings if f["severity"] == "error"]
    receipt = {
        "schema": SCHEMA + ".studio-test", "runId": run_id, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "place": str(place_path), "placeSha256": hashlib.sha256(place_path.read_bytes()).hexdigest()[:16],
        "status": status, "succeeded": bool((result or {}).get("succeeded")), "value": value,
        "error": (result or {}).get("error"), "errors": errors, "prints": prints[-30:], "failures": failures,
        "shots": captured, "shotsDropped": len(dropped), "droppedLabels": dropped[:40], "maxShots": MAX_SHOTS,
        "shotProblems": bad_shots, "repeatedFrames": repeated, "plugin": plugin, "studioPid": hidden.pid,
        "desktop": getattr(hidden, "desktop", None), "seconds": round(time.time() - started, 1),
        "startedPlayAfter": round(began - started, 1) if began else None,
    }
    if tail.signed_out is not None:
        receipt["signedOutLog"] = str(tail.signed_out)
    frame_sizes = sorted({(c["width"], c["height"]) for c in captured if c.get("width")})
    frames = frame_sizes[-1] if frame_sizes else None
    receipt["viewport"] = {"window": [width, height], "frames": list(frames) if frames else None,
                           "expected": [width - chrome[0], max(height - chrome[1], MIN_VIEWPORT_HEIGHT)]}
    if len(frame_sizes) > 1:
        receipt["viewport"]["sizes"] = [list(s) for s in frame_sizes]
    if asked:
        receipt["viewport"]["asked"] = list(asked)
        receipt["viewport"]["matched"] = bool(frames and tuple(frames) == asked)
    if frames:
        _learn_chrome((width, height), frames)
    receipt["quality"] = {"asked": quality or "Studio's own setting",
                          "renderedAt": quality_said or ("Studio's saved setting: " + (_saved_quality() or "unreadable"))}
    if warm is not None:
        receipt["warm"] = {"used": True, "reused": reuse, **{k: v for k, v in warm_info.items() if k != "file"}}
    if only:
        receipt["only"] = list(only)
    try:
        receipt["contact"] = contact_sheet(captured, run_dir / "contact.jpg") if captured else None
    except OSError as error:
        receipt["contact"], receipt["contactError"] = None, str(error)[:200]
    passed = value.get("passed") if isinstance(value, dict) else None
    # Studio can end a play test the instant it starts (its auto-recovery check firing at that moment); the game then
    # runs on unobserved. An empty result within seconds of BEGIN proves nothing.
    if warm_info.get("failed"):
        status = receipt["status"] = "warm-swap-failed"
    elif status == "played" and not value and (not prints and not errors or (began and ended and ended - began < 5)):
        status = receipt["status"] = "ended-early"
    # The test script's contract is EndTest({passed=...}); a run without passed=true is not a pass.
    ok = status == "played" and receipt["succeeded"] and not errors and passed is True and not bad_shots
    receipt["ok"] = ok
    receipt["receipt"] = str(run_dir / "receipt.json")
    failed_checks = [f for f in (value.get("failed") or []) if f] if isinstance(value, dict) and isinstance(value.get("failed"), list) else []
    receipt["plain"] = (
        f"Hidden Studio play test passed in {receipt['seconds']} s with {len(captured)} screenshot(s)"
        + (" on the warm Studio (no launch)." if reuse else " (warm Studio started; the next run reuses it)." if warm else ".") if ok else
        f"Hidden Studio play test: {status}" + (" (Studio ended play before the game's server ran; nothing was tested)"
                                                 if status == "ended-early" else
                                                 " (Roblox Studio opened its sign-in page: the account on this PC is "
                                                 "signed out; sign in to Studio once, then run again)"
                                                 if status == "signed-out" else
                                                 " (Roblox Studio has an update waiting and quit to install it: open Roblox "
                                                 "Studio once, let it update, then run again)" if status == "studio-update" else "")
        + (f", game reported passed={passed}" if passed is not None else
           (", the game did not report passed (EndTest({passed=...}))" if status == "played" else ""))
        + (f", failed: {'; '.join(str(f) for f in failed_checks[:5])}" + (f" (+{len(failed_checks) - 5} more)" if len(failed_checks) > 5 else "")
           if failed_checks else "")
        + (f", {len(errors)} error line(s)" if errors else "") + (f", shot problems: {', '.join(bad_shots[:8])}" + (f" (+{len(bad_shots) - 8} more)" if len(bad_shots) > 8 else "")
                                                                  if bad_shots else "")
        + (f", Studio said: {receipt['error']}" if receipt["error"] else "") + ".")
    look = receipt["viewport"]
    receipt["plain"] += (f" Frames {look['frames'][0]}x{look['frames'][1]} (window {width}x{height})" if look["frames"] else
                         f" Window {width}x{height}, no frame captured")
    if asked and look["frames"] and not look.get("matched"):
        receipt["plain"] += f"; asked {asked[0]}x{asked[1]}" + (f" but Studio keeps frames at least {MIN_VIEWPORT_HEIGHT} px tall"
                                                                  if asked[1] < MIN_VIEWPORT_HEIGHT else "")
    receipt["plain"] += f"; quality {receipt['quality']['renderedAt']}."
    if dropped:
        receipt["plain"] += (f" {len(dropped)} screenshot(s) past the {MAX_SHOTS}-shot cap were dropped (first: {dropped[0]});"
                             " split the run with only=[sections].")
    (run_dir / "receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    prune_runs(run_dir.parent)
    return receipt


# ============================================================================================ tools

TEXT = {"type": "string"}
DEFINITIONS = [
    ("roblox.project", "One call per change to a Rojo project: rojo build, then Neyvia's place checks, luau-analyze with "
     "Roblox types, selene and the project's scene rules (neyvia.roblox.json: tags that must exist and be reachable, part "
     "and script budgets, loot spread); answers short: ok, plain, failed check names, the first distinct problems, "
     "receipt. detail=true returns every field and the full checks.",
     {"folder": TEXT, "out": TEXT, "detail": {"type": "boolean"}}, ["folder"]),
    ("roblox.studio_test", "A real Roblox Studio play test with no window on screen: Studio opens a run copy of the "
     "place on a private desktop, the NeyviaAutotest plugin starts play with test arguments, the game's test script "
     "ends with StudioTestService:EndTest(result); Neyvia reads the result and errors from Studio's log, captures "
     "screenshots the game asks for (workspace attribute NeyviaShot) from the engine itself, screens them (LAYA glance) "
     "and closes only that Studio. Answers short: ok, status, plain, the game's value, distinct errors, prints only on a "
     "failed run, shot file names and contact (one JPEG grid of every shot: read it instead of each shot); the receipt "
     "keeps everything, detail=true returns it. only=[names] runs just those test sections (the game reads args.only). "
     "view=\"max\" renders at Studio's top quality in a 4K window (frames for a person to judge; slower), then puts the "
     "Studio quality setting back. warm=true keeps this place's hidden Studio open: later warm runs send only the "
     "services that changed and play again without a launch (about 22 s saved per run); it closes after 10 idle minutes "
     "or with roblox.studio_warm. viewport=\"844x390\" asks for that frame size (Studio keeps frames at least 304 px "
     "tall); quality=\"1\"..\"21\" or \"max\" renders at that level. Every answer says the window, the real frame size, "
     "the quality level and how many shots past the 80-shot cap were dropped; each shot keeps its real capture time.",
     {"place": TEXT, "args": {"type": "object"}, "seconds": {"type": "integer", "minimum": 10, "maximum": 600},
      "shots": {"type": "boolean"}, "only": {"type": "array", "items": TEXT, "maxItems": 64}, "detail": {"type": "boolean"},
      "view": {"type": "string", "enum": ["standard", "max"]}, "warm": {"type": "boolean"},
      "viewport": {"type": "string", "pattern": "^[0-9]{2,5}x[0-9]{2,5}$"}, "quality": TEXT},
     ["place"]),
    ("roblox.studio_warm", "The hidden Studios kept open by roblox.studio_test warm=true: action=status lists them (place, "
     "pid, runs, idle seconds); action=stop closes one place's, or all of them without a place.",
     {"action": {"type": "string", "enum": ["status", "stop"]}, "place": TEXT}, ["action"]),
    ("roblox.read", "Read back a place in a few hundred tokens: counts per class, tagged instances with positions and "
     "attributes, scripts with line counts, tuning values and the top of the tree. tag= narrows to one tag.",
     {"place": TEXT, "depth": {"type": "integer", "minimum": 1, "maximum": 6}, "tag": TEXT,
      "limit": {"type": "integer", "minimum": 1, "maximum": 400}}, ["place"]),
    ("roblox.receipt", "Read back the saved result of roblox.project or roblox.studio_test (ok, findings, play result, "
     "errors, screenshots) from its receipt path; read-only, so CL checks can verify a build or a play test.",
     {"path": TEXT}, ["path"]),
]
MUTABILITY = {"roblox.project": "artifact_write", "roblox.studio_test": "artifact_write", "roblox.read": "read",
              "roblox.receipt": "read", "roblox.studio_warm": "artifact_write"}


def _path(root: Path, value: Any) -> Path:
    path = Path(str(value or "")).expanduser()
    return path if path.is_absolute() else root / path


def call(service: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    root = Path(getattr(getattr(service, "bus", None), "root", None) or service.root)
    if name == "roblox.project":
        return project(_path(root, args["folder"]), out=_path(root, args["out"]) if args.get("out") else None,
                       detail=bool(args.get("detail")))
    if name == "roblox.studio_test":
        return studio_test(_path(root, args["place"]), args=args.get("args") or {}, seconds=int(args.get("seconds") or 120),
                           shots=args.get("shots", True) is not False, only=list(args.get("only") or []),
                           detail=bool(args.get("detail")), view=str(args.get("view") or "standard"),
                           warm=bool(args.get("warm")), viewport=str(args.get("viewport") or ""),
                           quality=str(args.get("quality") or ""))
    if name == "roblox.studio_warm":
        return studio_warm(str(args.get("action") or "status"), _path(root, args["place"]) if args.get("place") else None)
    if name == "roblox.read":
        return read(_path(root, args["place"]), depth=int(args.get("depth") or 2), tag=args.get("tag"),
                    limit=int(args.get("limit") or 40))
    if name == "roblox.receipt":
        return receipt(_path(root, args["path"]))
    raise ValueError("Unknown Roblox run tool")

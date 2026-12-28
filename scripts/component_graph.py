"""Compute Neyvia's component graph from real imports and write the component map.

Every Python module under src/grant_agent, src/neyvia_cl and apps/ is parsed with ``ast``;
each ``import``/``from ... import`` that resolves to a grant_agent module
becomes an edge. Modules are grouped into candidate components by the path
rules in COMPONENTS (first match wins; anything unmatched is ``core``).
Tests under tests/ are attributed to every component whose modules they
import. Web design-system files are graphed from relative JS/CSS imports.

    python scripts/component_graph.py            # print summary JSON
    python scripts/component_graph.py --write    # also refresh the map + JSON
    python scripts/component_graph.py --check    # fail if the committed map is stale

Run it with the repo as working directory; it reads files, never imports them.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "grant_agent"
OUT_JSON = ROOT / "docs" / "architecture" / "component-graph.json"
OUT_MD = ROOT / "docs" / "architecture" / "component-map.md"
MAP_BEGIN = "<!-- component-graph:begin -->"
MAP_END = "<!-- component-graph:end -->"

# (component, regex on the module path relative to src/grant_agent, without .py).
# Ordered: the first match wins, so narrow rules come before broad ones.
COMPONENTS: list[tuple[str, str]] = [
    ("neyvia-cl", r"^neyvia_cl/"),  # extracted; vendored from its own repository
    ("cl-effects", r"^cl/.*_effects$"),
    ("cl-language", r"^cl/"),
    ("manuals", r"^manual_|^neyvia_manual"),
    ("laya-client", r"^laya_client/"),
    ("laya-judges", r"^laya_|^manual_laya"),
    ("scene-core", r"^scene_core/"),
    ("connected-sessions", r"^connected_sessions/|^connected_"),
    ("second-look", r"^second_look/|^second_look"),
    ("options-engine", r"^options_engine/|^better_options"),
    ("game-dev", r"^neyvia_gamedev|^neyvia_unity|^neyvia_game_|^neyvia_image_gameart"),
    ("rea", r"^rea_|^rea$"),
    ("craft-mods", r"^craft_|^apps/"),
    ("browser", r"^browser_"),
    ("cua", r"^cua_|^neyvia_cua"),
    ("proofs", r"^proofs_|^edge_|^proof_"),
    ("vendor", r"^third_party/|^vendor/|^generated/"),
]
# Components the brief names as reuse targets; others are reported for context.
TARGETS = {"neyvia-cl", "cl-language", "manuals", "laya-client", "laya-judges", "scene-core",
           "connected-sessions", "options-engine", "game-dev", "craft-mods",
           "design-system", "second-look"}

DESIGN_ROOT = ROOT / "web" / "src" / "neyvia"
DESIGN_SEEDS = ("next/nxTokens.css",)
JS_IMPORT = re.compile(r"""(?:from\s*|import\s*\(?\s*|@import\s+(?:url\()?\s*)["'](\.[^"']+)["']""")


def component_of(rel: str) -> str:
    for name, pattern in COMPONENTS:
        if re.search(pattern, rel):
            return name
    return "core"


def module_files() -> dict[str, Path]:
    found = {}
    for path in sorted(PKG.rglob("*.py")):
        rel = path.relative_to(PKG).with_suffix("").as_posix()
        if "__pycache__" in rel:
            continue
        found[rel] = path
    for path in sorted((ROOT / "src" / "neyvia_cl").rglob("*.py")):
        found["neyvia_cl/" + path.relative_to(ROOT / "src" / "neyvia_cl").with_suffix("").as_posix()] = path
    for path in sorted((ROOT / "apps").rglob("*.py")):
        found["apps/" + path.relative_to(ROOT / "apps").with_suffix("").as_posix()] = path
    return found


def resolve(name: str, modules: dict[str, Path]) -> str | None:
    """Map a dotted name inside grant_agent to the most specific known module."""
    parts = name.split(".")
    while parts:
        rel = "/".join(parts)
        if rel in modules:
            return rel
        if rel + "/__init__" in modules:
            return rel + "/__init__"
        parts.pop()
    return None


def imports_of(path: Path, rel: str, modules: dict[str, Path]) -> tuple[set[str], set[str]]:
    """Return (grant_agent modules imported, top-level third-party names)."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), str(path))
    except (SyntaxError, UnicodeDecodeError):
        return set(), set()
    package = rel.split("/")[:-1] if not rel.startswith("apps/") else []
    internal, external = set(), set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - (node.level - 1)] if node.level > 1 else list(package)
                prefix = ".".join(base + ([node.module] if node.module else []))
            else:
                prefix = node.module or ""
            names = [f"{prefix}.{alias.name}" if prefix else alias.name for alias in node.names]
            if node.level:
                names = ["grant_agent." + n.lstrip(".") for n in names]
        for name in names:
            if name.startswith(("grant_agent.", "neyvia_cl.")) or name in {"grant_agent", "neyvia_cl"}:
                target = resolve(name.removeprefix("grant_agent").lstrip("."), modules)
                if target and target != rel:
                    internal.add(target)
            elif name:
                external.add(name.split(".")[0])
    return internal, external


def test_edges(modules: dict[str, Path]) -> dict[str, set[str]]:
    edges = {}
    for path in sorted((ROOT / "tests").rglob("test_*.py")):
        internal, _ = imports_of(path, "tests/" + path.stem, modules)
        edges[path.relative_to(ROOT).as_posix()] = internal
    return edges


def design_system() -> dict:
    """Relative-import closure of the design tokens and who pulls the tokens in."""
    files = [p for p in DESIGN_ROOT.rglob("*") if p.suffix in {".js", ".jsx", ".ts", ".tsx", ".css"}]
    graph: dict[Path, set[Path]] = {}
    for path in files:
        deps = set()
        for value in JS_IMPORT.findall(path.read_text(encoding="utf-8-sig", errors="replace")):
            target = (path.parent / value).resolve()
            for cand in (target, *(Path(str(target) + e) for e in (".js", ".jsx", ".ts", ".tsx", ".css"))):
                if cand.is_file():
                    deps.add(cand)
                    break
        graph[path.resolve()] = deps
    seeds = {(DESIGN_ROOT / s).resolve() for s in DESIGN_SEEDS}
    closure, queue = set(), list(seeds)
    while queue:
        cur = queue.pop()
        if cur in closure:
            continue
        closure.add(cur)
        queue.extend(graph.get(cur, ()))
    inbound = sorted({p for p, deps in graph.items() if deps & seeds and p not in closure})
    rel = lambda p: p.relative_to(ROOT).as_posix()
    return {"files": sorted(rel(p) for p in closure), "directImporters": len(inbound),
            "outbound": sorted({rel(d) for p in closure for d in graph.get(p, ()) if d not in closure})}


def sccs(nodes: list[str], edges: dict[str, set[str]]) -> list[list[str]]:
    index, low, stack, on, out, counter = {}, {}, [], set(), [], [0]

    def visit(v: str) -> None:
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in edges.get(v, ()):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            group = []
            while True:
                w = stack.pop()
                on.discard(w)
                group.append(w)
                if w == v:
                    break
            out.append(sorted(group))

    sys.setrecursionlimit(10000)
    for v in nodes:
        if v not in index:
            visit(v)
    return out


def build() -> dict:
    modules = module_files()
    comp = {rel: component_of(rel) for rel in modules}
    loc = {rel: sum(1 for _ in path.open(encoding="utf-8", errors="replace")) for rel, path in modules.items()}
    edges, ext = {}, {}
    for rel, path in modules.items():
        edges[rel], ext[rel] = imports_of(path, rel, modules)

    names = sorted(set(comp.values()))
    info = {n: {"modules": [], "loc": 0, "out": defaultdict(set), "in": defaultdict(set),
                "thirdParty": set(), "tests": [], "outEdges": 0, "inEdges": 0, "internalEdges": 0}
            for n in names}
    stdlib = set(sys.stdlib_module_names) | {"__future__", "grant_agent"}
    for rel in modules:
        c = info[comp[rel]]
        c["modules"].append(rel)
        c["loc"] += loc[rel]
        c["thirdParty"] |= {e for e in ext[rel] if e not in stdlib and e not in {"neyvia_sdk"}}
        for target in edges[rel]:
            tc = comp[target]
            if tc == comp[rel]:
                c["internalEdges"] += 1
            else:
                c["out"][tc].add(target)
                c["outEdges"] += 1
                info[tc]["in"][comp[rel]].add(rel)
                info[tc]["inEdges"] += 1
    for test, targets in test_edges(modules).items():
        for c in sorted({comp[t] for t in targets}):
            info[c]["tests"].append(test)

    # Module-level knot: the largest strongly connected set of modules. A module
    # whose transitive imports stay inside its own component is a "kernel"
    # module and can move out with no seam at all.
    module_sccs = sccs(sorted(modules), edges)
    knot = max(module_sccs, key=len)
    closure_cache: dict[str, set[str]] = {}

    def closure(rel: str) -> set[str]:
        if rel not in closure_cache:
            seen, queue = set(), [rel]
            while queue:
                cur = queue.pop()
                if cur not in seen:
                    seen.add(cur)
                    queue.extend(edges[cur])
            closure_cache[rel] = seen
        return closure_cache[rel]

    comp_edges = {n: set(info[n]["out"]) for n in names}
    cycles = [g for g in sccs(names, comp_edges) if len(g) > 1]
    in_cycle = {n for g in cycles for n in g}

    result = {"modulesTotal": len(modules), "components": {}, "componentCycles": cycles,
              "knot": {"modules": len(knot), "loc": sum(loc[m] for m in knot)}}
    knot_set = set(knot)
    for n in names:
        c = info[n]
        outbound_modules = sum(len(v) for v in c["out"].values())
        size = max(len(c["modules"]), 1)
        # Tangle: outbound module dependencies per own module, plus a penalty
        # for sitting in a component-level cycle (extraction then needs a seam).
        tangle = round(outbound_modules / size + (1.0 if n in in_cycle else 0.0), 2)
        kernel = sorted(m for m in c["modules"] if all(comp[x] == n for x in closure(m)))
        result["components"][n] = {
            "target": n in TARGETS,
            "modules": len(c["modules"]),
            "loc": c["loc"],
            "files": sorted(c["modules"]),
            "internalEdges": c["internalEdges"],
            "outbound": {k: sorted(v) for k, v in sorted(c["out"].items())},
            "inbound": {k: len(v) for k, v in sorted(c["in"].items())},
            "inboundModules": sum(len(v) for v in c["in"].values()),
            "outboundModules": outbound_modules,
            "thirdParty": sorted(c["thirdParty"]),
            "tests": sorted(c["tests"]),
            "inCycle": n in in_cycle,
            "tangle": tangle,
            "kernel": kernel,
            "kernelLoc": sum(loc[m] for m in kernel),
            "inKnot": sum(1 for m in c["modules"] if m in knot_set),
        }
    result["designSystem"] = design_system()
    return result


def tangle_label(c: dict) -> str:
    if c["outboundModules"] == 0:
        return "leaf (no outbound)"
    if c["tangle"] < 0.3 and not c["inCycle"]:
        return "low"
    if c["tangle"] < 1.0 and not c["inCycle"]:
        return "medium"
    return "high"


def render(result: dict) -> str:
    comps = result["components"]
    lines = [MAP_BEGIN,
             f"Generated by `python scripts/component_graph.py --write` from {result['modulesTotal']} Python modules "
             "(src/grant_agent, src/neyvia_cl and apps/). Edges are resolved `import` statements, not names.", "",
             "| Component | Modules | LOC | Kernel modules (LOC) | In knot | Outbound deps (modules → components) | Inbound (modules from) | Tests | Tangle |",
             "|---|---:|---:|---:|---:|---|---|---:|---|"]
    order = sorted(comps, key=lambda n: (not comps[n]["target"], comps[n]["tangle"], n))
    for n in order:
        c = comps[n]
        out = ", ".join(f"{k} {len(v)}" for k, v in sorted(c["outbound"].items(), key=lambda kv: -len(kv[1]))) or "none"
        inn = ", ".join(f"{k} {v}" for k, v in sorted(c["inbound"].items(), key=lambda kv: -kv[1])) or "none"
        name = f"**{n}**" if c["target"] else n
        lines.append(f"| {name} | {c['modules']} | {c['loc']} | {len(c['kernel'])} ({c['kernelLoc']}) | {c['inKnot']} | "
                     f"{out} | {inn} | {len(c['tests'])} | {tangle_label(c)} ({c['tangle']}) |")
    knot = result["knot"]
    lines += ["", f"The knot: {knot['modules']} modules ({knot['loc']} LOC) form one strongly connected set; "
              "every module either stays inside its component transitively (a kernel module) or reaches the knot.", "",
              "Component-level cycles: " + ("; ".join(" ↔ ".join(g) for g in result["componentCycles"]) or "none"), ""]
    ds = result["designSystem"]
    lines += [f"Design system (JS/CSS, from `{DESIGN_SEEDS[0]}`): {len(ds['files'])} file(s) in its import closure, "
              f"{ds['directImporters']} direct importers, outbound: {', '.join(ds['outbound']) or 'none'}.", ""]
    lines.append("Kernel modules of the named targets (movable with no seam):")
    lines.append("")
    for n in order:
        c = comps[n]
        if c["target"] and c["kernel"]:
            shown = [m.split("/")[-1] for m in c["kernel"] if "/lens_programs/" not in m]
            extra = len(c["kernel"]) - len(shown)
            lines.append(f"- **{n}**: {', '.join(shown)}" + (f" (+{extra} lens programs)" if extra else ""))
    lines.append("")
    lines.append("Outbound detail for the named targets (which modules each one would have to bring along or cut):")
    lines.append("")
    for n in order:
        c = comps[n]
        if not c["target"] or not c["outbound"]:
            continue
        lines.append(f"- **{n}** → " + "; ".join(
            f"{k}: {', '.join(v[:6])}{' …+' + str(len(v) - 6) if len(v) > 6 else ''}" for k, v in c["outbound"].items()))
    lines.append(MAP_END)
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = build()
    table = render(result)
    if args.write or args.check:
        doc = OUT_MD.read_text(encoding="utf-8") if OUT_MD.exists() else f"{MAP_BEGIN}\n{MAP_END}\n"
        start, end = doc.index(MAP_BEGIN), doc.index(MAP_END) + len(MAP_END)
        fresh = doc[:start] + table + doc[end:]
        payload = json.dumps(result, indent=1, sort_keys=True) + "\n"
        if args.check:
            stale = fresh != doc or not OUT_JSON.exists() or OUT_JSON.read_text(encoding="utf-8") != payload
            print("component map is stale; run scripts/component_graph.py --write" if stale else "component map is current")
            return 1 if stale else 0
        OUT_MD.parent.mkdir(parents=True, exist_ok=True)
        OUT_MD.write_text(fresh, encoding="utf-8", newline="\n")
        OUT_JSON.write_text(payload, encoding="utf-8", newline="\n")
    summary = {n: {k: c[k] for k in ("modules", "loc", "outboundModules", "inboundModules", "tangle", "kernelLoc", "inKnot")}
               | {"tests": len(c["tests"])} for n, c in result["components"].items()}
    print(json.dumps({"knot": result["knot"], "cycles": result["componentCycles"], "components": summary,
                      "design": {k: (len(v) if isinstance(v, list) else v) for k, v in result["designSystem"].items()}}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

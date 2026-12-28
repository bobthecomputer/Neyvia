"""Compile authored Connected Language manuals to the existing JSON artifact."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from grant_agent.cl.manuals import cl_to_manual, manual_to_cl


def is_skill(path: Path) -> bool:
    """A CL-Skill source (CL 1.1 skill format, e.g. manuals/cl/taste.cl) has no @manual header and no JSON artifact;
    it is checked by parsing it with the cl_skill runner instead of being compiled to a manual."""
    text = path.read_text(encoding="utf-8")
    return not text.startswith("-- @manual") and "\n-- @manual " not in text


def check_skill(path: Path) -> dict:
    from grant_agent.cl_skill import _parse_skill
    skill = _parse_skill(path)
    if not skill.checks or not skill.procedures:
        raise ValueError("CL-Skill without checks or procedures: " + str(path))
    source = path.read_text(encoding="utf-8")
    return {"id": skill.layer, "kind": "skill", "source": str(path), "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
            "checks": len(skill.checks), "judgements": len(skill.judges), "procedures": len(skill.procedures), "equal": True}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-file", type=Path, help="Compile or check one owned authored manual or CL-Skill without rewriting other artifacts")
    parser.add_argument("--source-dir", type=Path, default=REPO / "manuals/cl")
    parser.add_argument("--artifact-dir", type=Path, default=REPO / "manuals")
    parser.add_argument("--index", type=Path, default=REPO / "config/neyvia_manuals.json")
    parser.add_argument("--bootstrap", action="store_true", help="Create CL sources from current JSON once; refuses to overwrite sources")
    parser.add_argument("--check", action="store_true", help="Compile in memory and compare artifacts, without writing")
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--manuals-only", action="store_true",
                        help="Check the manuals only, not the module map. A frozen release holds no web sources and no git history, so the map of the whole source tree cannot be compared there.")
    args = parser.parse_args()
    if args.bootstrap and args.check:
        parser.error("--bootstrap and --check cannot be combined")
    if args.bootstrap:
        args.source_dir.mkdir(parents=True, exist_ok=True)
        existing = list(args.source_dir.glob("*.cl"))
        if existing:
            parser.error("Bootstrap refuses to overwrite existing CL sources")
        pending = []
        for path in sorted(args.artifact_dir.glob("*.manual.json")):
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            source = manual_to_cl(data)
            if cl_to_manual(source) != data:
                raise ValueError("Manual roundtrip changed " + path.name)
            pending.append((args.source_dir / (data["id"] + ".cl"), source))
        for path, source in pending:
            path.write_text(source, encoding="utf-8", newline="\n")
    indexed = {}
    if not args.source_file and args.source_dir.resolve() == (REPO / "manuals/cl").resolve() and args.index.exists():
        entries = json.loads(args.index.read_text(encoding="utf-8"))["manuals"]
        identities = [row["id"] for row in entries]
        if len(identities) != len(set(identities)):
            raise ValueError("Duplicate indexed manual identity")
        if any("clSource" in row for row in entries):
            for row in entries:
                if "clSource" not in row:
                    raise ValueError("Manual index lacks CL source: " + row["id"])
                path = (REPO / row["clSource"]).resolve()
                path.relative_to(args.source_dir.resolve())
                if path in indexed:
                    raise ValueError("Duplicate indexed CL source")
                indexed[path] = row
        if indexed:
            authored = {path for path in args.source_dir.glob("*.cl") if not is_skill(path)}
            if {path.resolve() for path in authored} != set(indexed):
                named = {path.name for path in indexed} ^ {path.name for path in authored}
                raise ValueError("CL sources and manual index differ: " + ", ".join(sorted(named)))
            artifacts = {path.name for path in args.artifact_dir.glob("*.manual.json")}
            expected = {row["id"] + ".manual.json" for row in entries}
            if artifacts != expected:
                raise ValueError("JSON manual artifacts and CL index differ: " + ", ".join(sorted(artifacts ^ expected)))
    skills = sorted(path for path in args.source_dir.glob("*.cl") if is_skill(path))
    sources = sorted(indexed) if indexed else sorted(path for path in args.source_dir.glob("*.cl") if not is_skill(path))
    if args.source_file:
        if not args.source_file.is_file(): parser.error("Selected source file does not exist")
        skills=[args.source_file] if is_skill(args.source_file) else []
        sources=[] if skills else [args.source_file]
    if not sources and not skills:
        parser.error("No authored CL sources found")
    # Only the canonical compiler seal may admit an unchanged pair. Custom
    # source/artifact directories still get an independent projection check.
    seal = {}
    if (args.check and indexed and args.artifact_dir.resolve() == (REPO / "manuals").resolve()):
        from grant_agent.neyvia_manuals import verified_local_seal
        seal = verified_local_seal().get("manuals", {})

    def compile_one(path):
        raw = path.read_bytes()
        source = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        record = indexed.get(path)
        entry = seal.get(record["id"]) if record else None
        if entry and entry["source"] == record["clSource"]:
            artifact = args.artifact_dir / (record["id"] + ".manual.json")
            if (entry["artifact"] == artifact.relative_to(REPO).as_posix()
                    and hashlib.sha256(raw).hexdigest() == entry["sourceSha256"]
                    and artifact.is_file()):
                artifact_bytes = artifact.read_bytes()
                if hashlib.sha256(artifact_bytes).hexdigest() == entry["artifactSha256"]:
                    data = json.loads(artifact_bytes)
                    return receipt(path, source, data, artifact)
        data = cl_to_manual(source)
        if indexed and data["id"] != indexed[path]["id"]:
            raise ValueError("CL source identity differs from index: " + str(path))
        artifact = args.artifact_dir / (data["id"] + ".manual.json")
        if args.check or args.bootstrap:
            if not artifact.exists() or json.loads(artifact.read_text(encoding="utf-8-sig")) != data:
                raise ValueError("Compiled artifact differs: " + str(artifact))
        else:
            args.artifact_dir.mkdir(parents=True, exist_ok=True)
            # A recompile shows only what changed: the artifact keeps the line endings it has.
            crlf = not artifact.is_file() or b"\r\n" in artifact.read_bytes()[:4096]
            artifact.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\r\n" if crlf else "\n")
        return receipt(path, source, data, artifact)

    problems = []

    def each(work):
        """A check goes through every manual and names each one that is wrong, instead of stopping at the first."""
        def attempt(path):
            try:
                return work(path)
            except Exception as exc:  # noqa: BLE001 - reported with its file below
                if not args.check:
                    raise
                problems.append(f"{path.name}: {exc}")
        return attempt

    def receipt(path, source, data, artifact):
        return {"id": data["id"], "source": str(path), "artifact": str(artifact), "source_sha256": hashlib.sha256(source.encode()).hexdigest(), "chapters": len(data["chapters"]), "equal": True}
    if seal:
        # Files and output rows are independent. Ordered map preserves the
        # first authored error and the order of the externally visible receipt.
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(each(compile_one), sources))
    else:
        results = [each(compile_one)(path) for path in sources]
    skill_results = [each(check_skill)(path) for path in skills]
    module_check, drifted = None, ""
    if args.check and not args.manuals_only and not args.source_file and args.source_dir.resolve() == (REPO / "manuals/cl").resolve():
        from grant_agent.module_map import check
        try:
            module_check = check()
        except ValueError as exc:
            drifted = str(exc)
    if problems or drifted:
        raise SystemExit("\n".join([
            *(["1 manual is wrong:" if len(problems) == 1 else f"{len(problems)} manuals are wrong:", *("  " + line for line in sorted(problems))] if problems else
              [f"The {len(results)} manuals are fine."]),
            *([drifted] if drifted else ["The module map is current."] if module_check else [])]))
    receipt = {"schema": "neyvia.cl.manual-compile.v1", "manuals": len(results), "results": results, "skills": skill_results,
               "mode": "bootstrap" if args.bootstrap else "check" if args.check else "compile", "modules": module_check}
    if args.receipt:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"manuals": len(results), "skills": len(skill_results), "equal": True, "mode": receipt["mode"]}))


if __name__ == "__main__":
    main()

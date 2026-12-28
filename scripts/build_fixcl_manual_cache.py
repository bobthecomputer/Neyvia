"""Seal fully checked CL manual artifacts for fast, exact-byte cold admission."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--compile-bytecode", action="store_true",
                        help="Provision ignored local Python bytecode for fresh-process startup")
    args = parser.parse_args()
    if args.check and args.compile_bytecode:
        parser.error("--check cannot write bytecode")
    from grant_agent.neyvia_manuals import _COMPILED_MANIFEST, _COMPILER_FILES, document, records, local_attestation, seal_digest
    from grant_agent.neyvia_manuals import verified_local_seal
    from grant_agent.cl.integration import index_lines, procedure_goal, _goal
    from neyvia_cl.goal_compiler import encode_goal, source_key

    previous = {} if args.check else verified_local_seal()
    os.environ["NEYVIA_MANUAL_CACHE_BYPASS"] = "1"
    images = {}
    def add_goal(source):
        if not source:
            return
        key = source_key(source)
        if key in images:
            return
        image = previous.get("guardPrograms", {}).get(key)
        if image is None:
            try:
                image = encode_goal(source)
            except (TypeError, ValueError, SyntaxError):
                # Unusable legacy expressions still raise their original diagnostic at execution.
                return
        images[key] = image

    compiler = {name: sha(REPO / name) for name in _COMPILER_FILES}
    entries = {}
    declarations = {}
    indexed_paths = set()
    tool_owners = {}
    procedure_owners = {}
    proof_ids = set()
    for record in records():
        if not record.get("clSource"):
            continue
        raw, data = document(record, manifest=previous)  # CL projection, artifact equality, schema validation.
        source_hash = hashlib.sha256(raw).hexdigest()
        indexed_paths.add(REPO / record["clSource"])
        rows = data.get("proofs", {}).get("contracts", [])
        image = previous.get("proofDeclarations", {}).get(source_hash)
        declarations[source_hash] = image if image is not None else json.dumps(rows, separators=(",", ":"))
        for declaration in rows:
            identity = declaration["id"]
            if identity in proof_ids:
                raise ValueError("Duplicate manual proof ID: " + identity)
            proof_ids.add(identity)
        for chapter in data["chapters"].values():
            for section in ("state", "actions", "checks"):
                for row in chapter[section].values():
                    tool_owners.setdefault(row["tool"], set()).add(record["id"])
            layer = "cua" if record["id"] == "computer-use" else record["id"]
            for check in chapter["checks"].values():
                add_goal(_goal(check))
            for name, procedure in chapter["procedures"].items():
                add_goal(procedure_goal(chapter, procedure))
                procedure_owners.setdefault(layer + "." + name, set()).add(record["id"])
        artifact_bytes = (REPO / record["path"]).read_bytes()
        if json.loads(artifact_bytes) != data:
            raise ValueError("Manual artifact changed while compiling " + record["id"])
        entries[record["id"]] = {
            "source": record["clSource"],
            "sourceSha256": source_hash,
            "artifact": record["path"],
            "artifactSha256": hashlib.sha256(artifact_bytes).hexdigest(),
        }
    # CL-Skill manuals have no JSON projection but can also declare proofs.
    from grant_agent.cl.contract_sources import _definitions
    for path in sorted(set((REPO / "manuals/cl").glob("*.cl")) - indexed_paths):
        raw = path.read_bytes()
        key = hashlib.sha256(raw).hexdigest()
        image = previous.get("proofDeclarations", {}).get(key)
        rows = json.loads(image) if image is not None else _definitions(raw.decode("utf-8"))
        declarations[key] = image if image is not None else json.dumps(rows, separators=(",", ":"))
        for row in rows:
            if row["id"] in proof_ids:
                raise ValueError("Duplicate manual proof ID: " + row["id"])
            proof_ids.add(row["id"])
    manifest = {
        "schema": "neyvia.compiled-manual-cache.v1",
        "compiler": {name: sha(REPO / name) for name in _COMPILER_FILES},
        "indexSourceSha256": sha(REPO / "config/neyvia_manuals.json"),
        "indexLines": index_lines(),
        "manuals": entries,
        "guardPrograms": images,
        "proofDeclarations": declarations,
        "toolOwners": {name: sorted(owners) for name, owners in sorted(tool_owners.items())},
        "procedureOwners": {name: sorted(owners) for name, owners in sorted(procedure_owners.items())},
    }
    if compiler != manifest["compiler"]:
        raise ValueError("CL compiler changed during manual generation")
    output = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    if args.check:
        if not _COMPILED_MANIFEST.is_file() or _COMPILED_MANIFEST.read_text(encoding="utf-8") != output:
            raise SystemExit("CL manual cache manifest is stale")
    else:
        from grant_agent.durability import atomic_write_bytes
        atomic_write_bytes(_COMPILED_MANIFEST, output.replace("\n", os.linesep).encode("utf-8"))
    # A clean checkout can use this independently verified artifact on its next
    # startup. --check only writes the ignored local attestation when needed.
    from grant_agent.durability import atomic_write_text
    digest = seal_digest(manifest)
    try:
        if not local_attestation().is_file() or local_attestation().read_bytes() != digest.encode("ascii"):
            atomic_write_text(local_attestation(), digest)
    except OSError:
        if not args.check:
            raise  # Read-only verification also works on immutable release media.
    if args.compile_bytecode:
        from grant_agent.local_provisioning import ensure_bytecode
        if not ensure_bytecode(REPO)["ok"]:
            raise SystemExit("Python bytecode provisioning is disabled")
    print(json.dumps({"manuals": len(entries), "manifestSha256": hashlib.sha256(output.encode()).hexdigest(),
                      "checked": args.check, "bytecodeProvisioned": args.compile_bytecode}))


if __name__ == "__main__":
    main()

"""Generate or check the source-derived module registry; no test framework.

A run reads only the files that changed since the last one on this PC (module_facts) and takes seconds. --full reads
everything again and gives the same bytes. Other chats can keep editing: each file is read once, whole, every output is
replaced in one step, and a file that changed meanwhile is taken in by another pass.
"""
import argparse
import hashlib
import json
import sys
import shutil
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from grant_agent import module_map  # noqa: E402
from grant_agent.durability import _replace_complete_file, file_transaction  # noqa: E402
from grant_agent.module_map import REPO, REGISTRY, check, generate, documentation  # noqa: E402

from grant_agent.runs_root import p22  # noqa: E402 - D:/NeyviaRuns/P22, or C:/NeyviaRuns/P22 without D:

if not (REPO / "src/grant_agent/__pycache__").is_dir():  # compiled code is kept outside a checkout that keeps none
    sys.dont_write_bytecode, sys.pycache_prefix = False, str(p22() / "module-generator/compiled")

GENERATION_RECEIPT = p22() / "module-generator/canonical.json"
GENERATION_RECEIPT_SCHEMA = "neyvia.module-map-generation-receipt.v1"
NEEDS_MB = 200


def write_changed(path, content):
    """Replace a generated file in one step; keep an unchanged one and its time. A release shares files with the one
    before it by hard link, and a replaced name never writes into the other release."""
    if path.is_file() and path.read_text(encoding='utf-8') == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        temporary.write_text(content, encoding='utf-8', newline='\n')
        _replace_complete_file(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def short_of_space():
    """A sentence when a drive this run writes to is nearly full, else None."""
    for folder in dict.fromkeys((REPO, p22())):
        place = next(parent for parent in (folder, *folder.parents) if parent.is_dir())
        free = shutil.disk_usage(place).free / 1e6
        if free < NEEDS_MB:
            return (f"Only {free:.0f} MB is free on {place.anchor} and the module map needs about {NEEDS_MB} MB. "
                    "Nothing was changed. Free some space and run it again.")
    return None


def generation_receipt(result, registry_content, docs):
    """Describe bytes and semantic docs from this completed real generation."""
    registry_bytes = registry_content.encode("utf-8")
    generated_docs = {
        path.relative_to(REPO).as_posix(): hashlib.sha256(
            content.replace("\r\n", "\n").encode("utf-8")
        ).hexdigest()
        for path, content in docs.items()
    }
    return {
        "schema": GENERATION_RECEIPT_SCHEMA,
        "registry": {
            "path": REGISTRY.relative_to(REPO).as_posix(),
            "canonicalLf": True,
            "bytes": len(registry_bytes),
            "sha256": hashlib.sha256(registry_bytes).hexdigest(),
        },
        "sourceHashes": result["sourceHashes"],
        "generatorSources": result["generatorSources"],
        "configurationHashes": result["configurationHashes"],
        "generatedDocCount": len(generated_docs),
        "generatedDocs": generated_docs,
    }


def write(result, reader):
    """Write the registry and every page that changed, and move pages without a module aside. Returns (pages, how many changed)."""
    docs = documentation(result)
    module_root = (REGISTRY.parents[1] / 'modules').resolve()
    expected = {path.parent for path in docs if path.name == "README.md"}
    # An incoming merge can add pages that neither map names, so the folders on disk decide.
    for folder in {path.parent for path in module_root.glob('*/README.md')} - expected:
        retired = p22() / 'module-map-retired' / (folder.name + "-" + uuid.uuid4().hex)
        retired.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(folder), str(retired))
    write_changed(REGISTRY, json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    names = {path: path.relative_to(REPO).as_posix() for path in docs}
    reader.read(names.values(), facts=False)
    stale = [(path, content) for path, content in docs.items()
             if reader.digest(names[path]) != hashlib.sha256(content.encode("utf-8")).hexdigest()]
    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="module-doc-write") as pool:
        return docs, sum(pool.map(lambda item: write_changed(*item), stale))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--full", action="store_true", help="read every file again instead of only the changed ones")
    parser.add_argument("--receipt", type=Path, default=GENERATION_RECEIPT,
                        help="Completed generation receipt destination; use a scoped path for scratch candidates.")
    args = parser.parse_args()
    if args.check:
        print(json.dumps(check()))
        return 0
    if problem := short_of_space():
        print(problem, file=sys.stderr)
        return 1
    started = time.perf_counter()
    updated = 0
    with file_transaction(p22() / "module-generator" / ("run-" + hashlib.sha256(str(REPO).encode()).hexdigest()[:12])):
        before = json.loads(REGISTRY.read_text(encoding="utf-8")) if REGISTRY.is_file() else None
        reader = module_map._reader(args.full)
        if before:
            why = module_map.drift(before, reader)
            print("\n".join(["Since the last map:", *("  " + line for line in why)]) if why else "No source file changed since the last map.",
                  file=sys.stderr, flush=True)
        for _ in range(4):
            result = generate(reader=reader)
            if before and module_map._parts_not_carried():
                result = module_map.keep_omitted(result, before)
            docs, written = write(result, reader)
            updated += written
            try:
                checked = check()
                break
            except ValueError as exc:
                problem = exc
                if not module_map.drift(result, module_map._reader()):
                    raise  # no file moved: the map itself is wrong, and another pass says the same
                reader = module_map._reader()  # another chat saved a file while this ran: take it in
        else:
            raise SystemExit(f"Files kept changing while the map was made. {problem}")
    if checked.get("ok") is not True:
        raise RuntimeError("Generated module registry failed its post-write check")
    receipt = generation_receipt(result, json.dumps(result, indent=2, ensure_ascii=False) + "\n", docs)
    receipt_path = args.receipt.resolve()
    write_changed(receipt_path, json.dumps(receipt, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"modules": len(result["modules"]), "updatedDocuments": updated, "seconds": round(time.perf_counter() - started, 1),
                      "path": str(REGISTRY), "generationReceipt": str(receipt_path)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

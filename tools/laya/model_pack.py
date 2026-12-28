"""Make, check and install the pack with LAYA's small model (17 MB of data, no code).

    python tools/laya/model_pack.py build <LAYA project> <output folder>    from the training project (maintainer)
    python tools/laya/model_pack.py check <pack folder or .zip>             are the files the measured ones?
    python tools/laya/model_pack.py install <pack folder or .zip> [--to <folder>]

``install`` puts the pack into ``~/.neyvia/laya``, where Neyvia looks for it; unpacking the zip there does the same.
Nothing is downloaded, no file of the pack is executed, and any Python 3 can run this.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
from laya_system1.files import NEEDED, describe, file_sha256, verify  # noqa: E402

TEXTS = ("README.md", "NOTICE.md", "LICENSE-Apache-2.0.txt")
FILES = ("model.json", *NEEDED, *TEXTS)
LIMIT = 64 * 1024 * 1024  # an unpacked pack is 17 MB
DATE = (2026, 12, 24, 0, 0, 0)  # fixed, so the same files always give the same archive


def build(project, output):
    folder, name, settings, checksums, manifest = describe(project)
    verify(folder, checksums)
    record = json.loads(manifest.read_text(encoding="utf-8"))
    output = Path(output)
    pack = output / f"laya-small-{name}"
    pack.mkdir(parents=True)
    for file in NEEDED:
        shutil.copyfile(folder / file, pack / file)
    spec = {
        "schema": "neyvia.laya-small@1", "name": name, "settings": settings,
        "artifact_sha256": {file: checksums[file] for file in NEEDED},
        "training": {
            "dataset": "LocalLLaMA/typed-decisions, train split only (Apache-2.0)", "dataset_sha256": record["data_sha256"],
            "labels": "answers of an unnamed teacher model of about 4 billion parameters and of Laya English; not checked by people",
            "fitting_decisions": record["fitting_decisions"], "development_decisions": record["development_decisions"],
            "split": record["split_rule"], "seed": record["seed"], "trained_parameters": record["parameters"],
            "chosen_on": "the 231 public JevBench questions: best of 432 candidates there, settings included, so that score is not held out"},
        "licences": {"embedding.npy": "Apache-2.0 (derived from convaiinnovations/laya)",
                     "tokenizer.json": "Apache-2.0 (answerdotai/ModernBERT-large)", "head.npz": "Apache-2.0"}}
    (pack / "model.json").write_bytes((json.dumps(spec, indent=2) + "\n").encode())
    for source, target in ((TOOLS / "pack/README.md", "README.md"), (TOOLS / "pack/NOTICE.md", "NOTICE.md"),
                           (TOOLS / "laya/LICENSE", "LICENSE-Apache-2.0.txt")):
        (pack / target).write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
    archive = output / f"laya-small-{name}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as package:
        for file in FILES:
            info = zipfile.ZipInfo(f"laya-small-{name}/{file}", DATE)
            info.compress_type, info.external_attr, info.create_system = zipfile.ZIP_DEFLATED, 0o644 << 16, 3
            package.writestr(info, (pack / file).read_bytes())
    lines = [f"{file_sha256(archive)}  {archive.name}"] + [f"{file_sha256(pack / file)}  {pack.name}/{file}" for file in FILES]
    (output / "SHA256SUMS").write_bytes(("\n".join(lines) + "\n").encode())
    return check(archive)


def unpack(archive, folder):
    """Only the files a pack has, each once, by their plain names: an archive never chooses where to write.

    Anything else in it is refused, because the zip may also be unpacked by hand, straight into Neyvia's folder.
    """
    with zipfile.ZipFile(archive) as package:
        found, top = {}, None
        for info in package.infolist():
            parts = info.filename.replace("\\", "/").split("/")
            name = parts[-1]
            top = top or parts[0]  # one folder, or unpacking by hand would give two halves of a model
            if len(parts) != 2 or parts[0] != top or not top.startswith("laya-small-") or name not in FILES and not (info.is_dir() and not name):
                raise ValueError(f"The pack holds a file that does not belong to it: {info.filename[:80]!r}")
            if info.is_dir():
                continue
            if name in found:
                raise ValueError(f"The pack holds {name} twice")
            found[name] = info
        if sum(info.file_size for info in found.values()) > LIMIT:
            raise ValueError("The pack is larger than LAYA's small model can be")
        for name, info in found.items():
            try:
                with package.open(info) as source, (Path(folder) / name).open("wb") as target:
                    shutil.copyfileobj(source, target)
            except (zlib.error, EOFError, RuntimeError, zipfile.BadZipFile) as exc:
                raise ValueError(f"The zip is damaged ({name}: {exc}). Download it again") from exc
    return Path(folder)


def check(place):
    """The model's name when every file is present, unchanged and one of the measured models; else an error that says why."""
    place = Path(place)
    if place.is_file():
        with tempfile.TemporaryDirectory() as folder:
            return check(unpack(place, folder))
    if not (place / "model.json").is_file():
        raise ValueError(f"{place} is not a LAYA model pack: it has no model.json")
    folder, name, settings, checksums, _ = describe(place)
    verify(folder, checksums)
    measured = json.loads((TOOLS / "models.json").read_text(encoding="utf-8"))["models"].get(name)
    if not measured or measured["settings"] != settings or any(measured["artifact_sha256"][file] != checksums.get(file) for file in NEEDED):
        raise ValueError(f"The model {name} is not one this version of Neyvia was measured with")
    for file, released in measured["pack_sha256"].items():
        if not (place / file).is_file():
            raise ValueError(f"{file} is missing from the pack")
        if file_sha256(place / file) != released:
            raise ValueError(f"{file} is not the released one")
    return name


def _move(source, target):
    """On Windows a virus scanner may still read what was just written: try for two seconds."""
    for attempt in range(8):
        try:
            return os.replace(source, target)
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(.3)


def install(place, target=None):
    place, target = Path(place), Path(target) if target else Path.home() / ".neyvia/laya" / f"laya-small-{check(place)}"
    if target.exists() and not (target / "model.json").is_file():
        raise ValueError(f"{target} exists and is not a LAYA model; choose another folder with --to")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as draft:
        folder = Path(draft) / "model"
        folder.mkdir()
        if place.is_file():
            unpack(place, folder)
        else:
            for file in FILES:
                if (place / file).is_file():
                    shutil.copyfile(place / file, folder / file)
        name = check(folder)
        old = Path(draft) / "old"
        if target.exists():  # it is deleted with the draft, once the new one stands
            try:
                _move(target, old)
            except PermissionError as exc:  # Windows, while the service has the files open
                raise ValueError("LAYA is using this model. Close Neyvia, then install again") from exc
        try:
            _move(folder, target)
        except OSError:
            if old.exists():
                _move(old, target)
            raise
    return name, target


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("build")
    one.add_argument("project")
    one.add_argument("output")
    commands.add_parser("check").add_argument("pack")
    two = commands.add_parser("install")
    two.add_argument("pack")
    two.add_argument("--to")
    args = parser.parse_args()
    try:
        if args.command == "build":
            print(f"Built and checked {build(args.project, args.output)} in {args.output}")
        elif args.command == "check":
            print(f"{check(Path(args.pack).expanduser())}: complete, unchanged and measured")
        else:
            before = set((Path.home() / ".neyvia/laya").glob("laya-small-*/model.json"))
            name, target = install(Path(args.pack).expanduser(), Path(args.to).expanduser() if args.to else None)
            then = "Restart Neyvia to use it." if args.to or before else "Neyvia notices it within half a minute."
            print(f"Installed {name} in {target}. {then}")
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()

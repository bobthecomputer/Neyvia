"""Record which licence every dependency of the Windows release declares, from exactly the packages the lock files name.

    python scripts/collect_dependency_license_evidence.py

The release workflow runs this before scripts/generate_dependency_inventory.py, which reads only what is written here
(.agent_control/licenses) and the checked-in lock files. The record belongs to one state of the lock files: a new
version or a new dependency needs a new one, so it is made for each release and not kept in the repository.

Cargo and pip fetch the locked packages this computer does not have yet. Every one is checked against the hash in its
lock file; nothing is installed and nothing in it is run.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from email.parser import Parser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from grant_agent.dependency_inventory import (  # noqa: E402
    CARGO_CAPTURES,
    DEPENDENCY_EVIDENCE_SCHEMA,
    LICENSE_EVIDENCE,
    PYTHON_CAPTURE,
    PYTHON_CAPTURE_SCHEMA,
    PYTHON_REQUIREMENTS,
    DependencyInventory,
    python_license,
    python_name,
)

CARGO_TARGET = "x86_64-pc-windows-msvc"
PYTHON_TARGET = "cpython-3.12-windows-x86_64"
SHIPPED_REQUIREMENTS = "src-tauri/resources/backend-requirements.txt"  # what the installed app gives to pip


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cargo_evidence(root: Path, component: str) -> dict[str, Any]:
    """What `cargo metadata` says about the crates one lock file selects for the Windows build."""
    manifest, capture = CARGO_CAPTURES[component]
    lock_path = root / Path(manifest).with_name("Cargo.lock")
    before = _sha256(lock_path)
    done = subprocess.run(
        ["cargo", "metadata", "--locked", "--format-version", "1", "--filter-platform", CARGO_TARGET, "--manifest-path", manifest],
        cwd=root, capture_output=True, timeout=900, check=False)
    if done.returncode != 0:
        raise SystemExit(f"Cargo could not list the crates of {manifest}:\n" + done.stderr.decode("utf-8", "replace")[-2000:])
    if _sha256(lock_path) != before:
        raise SystemExit(f"{lock_path} changed while it was read.")
    (root / capture).write_bytes(done.stdout)
    locked = {
        (str(item["name"]), str(item["version"]), str(item.get("source") or "")): item
        for item in tomllib.loads(lock_path.read_text(encoding="utf-8"))["package"]
    }
    packages = []
    for item in json.loads(done.stdout)["packages"]:
        key = (str(item["name"]), str(item["version"]), str(item.get("source") or ""))
        if key not in locked:
            raise SystemExit(f"This crate is not in {lock_path}: {key}")
        if not item.get("license"):
            raise SystemExit(f"This crate declares no licence: {key[0]} {key[1]}")
        packages.append({"name": key[0], "version": key[1], "source": key[2],
                         "checksum": locked[key].get("checksum"), "license": item["license"]})
    return {
        "component": component,
        "target": CARGO_TARGET,
        "lockSha256": before,
        "metadataCapturePath": capture,
        "metadataCaptureSha256": _sha256(root / capture),
        "packages": sorted(packages, key=lambda item: (item["name"], item["version"], item["source"])),
    }


def _pip() -> list[str]:
    """This Python's pip, or the copy of pip that Python itself carries. It only downloads here."""
    if importlib.util.find_spec("pip"):
        return [sys.executable, "-m", "pip"]
    if importlib.util.find_spec("ensurepip"):
        import ensurepip

        for wheel in sorted((Path(ensurepip.__file__).parent / "_bundled").glob("pip-*.whl")):
            return [sys.executable, str(wheel / "pip")]
    raise SystemExit("pip is needed to fetch the wheels whose licences are recorded, and this Python has none.")


def shipped_requirements(text: str) -> tuple[list[str], dict[tuple[str, str], list[str]]]:
    """The pinned lines of the shipped list without their hashes, and the hashes of each package."""
    lines, hashes = [], {}
    for block in re.split(r"(?m)^(?=[A-Za-z0-9])", text):
        first = block.split("\n", 1)[0].rstrip("\\ \r")
        match = re.match(r"([A-Za-z0-9_.-]+)==([^\s;]+)", first)
        if match:
            lines.append(first)
            hashes[(python_name(match[1]), match[2])] = re.findall(r"--hash=sha256:([0-9a-f]{64})", block)
    return lines, hashes


def python_evidence(root: Path) -> dict[str, Any]:
    """What the wheels say that pip installs for the Windows app under Python 3.12."""
    lines, hashes = shipped_requirements((root / SHIPPED_REQUIREMENTS).read_text(encoding="utf-8"))
    raw = "\n".join(lines) + "\n"
    selected = sorted(DependencyInventory._target_requirements(raw))
    (root / PYTHON_REQUIREMENTS).write_text("".join(f"{name}=={version}\n" for name, version in selected), encoding="utf-8", newline="\n")
    locked = {(python_name(item["name"]), str(item["version"])): item
              for item in tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))["package"]}
    captures, packages = [], []
    with tempfile.TemporaryDirectory(prefix="neyvia-licenses-") as temporary:
        folder = Path(temporary)
        wanted = folder / "requirements.txt"
        wanted.write_text("".join(f"{name}=={version} " + " ".join(f"--hash=sha256:{value}" for value in hashes[(name, version)]) + "\n"
                                  for name, version in selected), encoding="utf-8")
        done = subprocess.run(
            [*_pip(), "download", "--quiet", "--disable-pip-version-check", "--no-deps", "--require-hashes", "--only-binary", ":all:",
             "--platform", "win_amd64", "--implementation", "cp", "--python-version", "3.12", "--abi", "cp312", "--abi", "abi3", "--abi", "none",
             "--dest", str(folder / "wheels"), "--requirement", str(wanted)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800, check=False)
        if done.returncode != 0:
            raise SystemExit("pip could not fetch the locked wheels:\n" + done.stderr[-2000:])
        for path in sorted((folder / "wheels").glob("*.whl")):
            with zipfile.ZipFile(path) as wheel:
                names = [name for name in wheel.namelist() if re.fullmatch(r"[^/]+\.dist-info/METADATA", name)]
                if len(names) != 1:
                    raise SystemExit(f"{path.name} has no single METADATA file.")
                metadata = wheel.read(names[0]).decode("utf-8")
                tags = wheel.read(names[0].replace("METADATA", "WHEEL")).decode("utf-8")
            parsed = Parser().parsestr(metadata)
            key = (python_name(str(parsed["Name"])), str(parsed["Version"]))
            declared = python_license(parsed)
            if key not in locked or key not in selected:
                raise SystemExit(f"{path.name} is not one of the locked packages.")
            if declared is None:
                raise SystemExit(f"This Python package declares no licence: {key[0]} {key[1]}")
            digest = hashlib.sha256(metadata.encode("utf-8")).hexdigest()
            source = locked[key].get("source") or {}
            captures.append({"name": key[0], "version": key[1], "source": source, "metadata": metadata,
                             "metadataSha256": digest, "wheelMetadata": tags, "wheelSha256": _sha256(path)})
            packages.append({"name": key[0], "version": key[1], "source": source, "license": declared, "metadataSha256": digest})
    missing = set(selected) - {(item["name"], item["version"]) for item in packages}
    if missing:
        raise SystemExit("pip fetched no wheel for: " + ", ".join(f"{name} {version}" for name, version in sorted(missing)))
    bound = {"target": PYTHON_TARGET, "uvLockSha256": _sha256(root / "uv.lock"), "pyprojectSha256": _sha256(root / "pyproject.toml")}
    (root / PYTHON_CAPTURE).write_text(json.dumps({
        "schema": PYTHON_CAPTURE_SCHEMA, **bound, "rawLockedExport": raw,
        "rawLockedExportSha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(), "packages": captures}, indent=2) + "\n", encoding="utf-8")
    return {**bound, "metadataCapturePath": PYTHON_CAPTURE, "metadataCaptureSha256": _sha256(root / PYTHON_CAPTURE),
            "requirementsCapturePath": PYTHON_REQUIREMENTS, "requirementsCaptureSha256": _sha256(root / PYTHON_REQUIREMENTS),
            "packages": packages}


def collect(root: Path = ROOT) -> Path:
    evidence = root / LICENSE_EVIDENCE
    evidence.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": DEPENDENCY_EVIDENCE_SCHEMA,
        "offlineInventoryInput": True,
        "target": "windows-x86_64-msvc-python312",
        "workspaceOverrides": [{"id": "npm:workspace", "license": "MIT",
                                "evidence": ["pyproject.toml project.license", "src-tauri/Cargo.toml package.license"]}],
        "cargo": [cargo_evidence(root, component) for component in CARGO_CAPTURES],
        "python": python_evidence(root),
    }
    evidence.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    path = collect(parser.parse_args().root.resolve())
    evidence = json.loads(path.read_text(encoding="utf-8"))
    counts = [f"{len(item['packages'])} crates of {item['component']}" for item in evidence["cargo"]]
    print(f"{path}: licences of {', '.join(counts)} and {len(evidence['python']['packages'])} Python packages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

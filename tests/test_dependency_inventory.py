from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import grant_agent.dependency_inventory as inventory_module
from grant_agent.dependency_inventory import (
    DEPENDENCY_INVENTORY_SCHEMA,
    LICENSE_EVIDENCE,
    LICENSE_FOLDER,
    PYTHON_CAPTURE,
    DependencyInventory,
    DependencyInventoryError,
    inventory_digest,
)


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import collect_dependency_license_evidence as collector  # noqa: E402


def _copy_inputs(source: Path, destination: Path) -> None:
    for relative in DependencyInventory.REQUIRED_INPUTS:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / relative, target)


def _cargo_says(command, *, cwd, **_) -> SimpleNamespace:
    """What `cargo metadata` would print, made from the lock file: every crate in it, each under a made-up license."""
    manifest = Path(cwd) / command[command.index("--manifest-path") + 1]
    crates = [
        {"id": f"{item['name']}@{item['version']}#{item.get('source', '')}", "name": item["name"], "version": item["version"],
         "source": item.get("source"), "license": "MIT"}
        for item in tomllib.loads(manifest.with_name("Cargo.lock").read_text(encoding="utf-8"))["package"]
    ]
    name = tomllib.loads(manifest.read_text(encoding="utf-8"))["package"]["name"]
    root = next(item["id"] for item in crates if item["name"] == name and not item["source"])
    said = {"version": 1, "packages": crates, "resolve": {"root": root, "nodes": [{"id": item["id"]} for item in crates]}}
    return SimpleNamespace(returncode=0, stdout=json.dumps(said).encode("utf-8"), stderr=b"")


@pytest.fixture(scope="module")
def checkout(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """This checkout's inputs. The release workflow has collected the real licenses before it runs these tests; anywhere
    else they are made up from the lock files, so the tests need no network and hold on every computer."""
    if (ROOT / LICENSE_EVIDENCE).is_file():
        return ROOT
    root = tmp_path_factory.mktemp("inputs")
    for relative in (*DependencyInventory.REQUIRED_INPUTS, collector.SHIPPED_REQUIREMENTS):
        if not relative.startswith(LICENSE_FOLDER):
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, root / relative)
    (root / LICENSE_FOLDER).mkdir(parents=True)
    locked = {(item["name"], item["version"]): item for item in tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))["package"]}
    lines, _ = collector.shipped_requirements((root / collector.SHIPPED_REQUIREMENTS).read_text(encoding="utf-8"))
    raw = "\n".join(lines) + "\n"
    captures, packages = [], []
    for name, version in sorted(DependencyInventory._target_requirements(raw)):
        item = locked[(name, version)]
        metadata = f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\nLicense-Expression: MIT\n"
        digest = hashlib.sha256(metadata.encode("utf-8")).hexdigest()
        wheel = next(wheel for wheel in item["wheels"] if re.search(r"-(any|win_amd64)\.whl$", wheel["url"]))
        captures.append({"name": name, "version": version, "source": item["source"], "metadata": metadata, "metadataSha256": digest,
                         "wheelMetadata": "Wheel-Version: 1.0\nTag: py3-none-any\n", "wheelSha256": wheel["hash"].removeprefix("sha256:")})
        packages.append({"name": name, "version": version, "source": item["source"], "license": {"expression": "MIT"}, "metadataSha256": digest})
    bound = {"target": collector.PYTHON_TARGET, "uvLockSha256": collector._sha256(root / "uv.lock"),
             "pyprojectSha256": collector._sha256(root / "pyproject.toml")}
    (root / inventory_module.PYTHON_REQUIREMENTS).write_text("".join(f"{item['name']}=={item['version']}\n" for item in packages), encoding="utf-8")
    (root / PYTHON_CAPTURE).write_text(json.dumps({
        "schema": inventory_module.PYTHON_CAPTURE_SCHEMA, **bound, "rawLockedExport": raw,
        "rawLockedExportSha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(), "packages": captures}), encoding="utf-8")
    python = {**bound, "metadataCapturePath": PYTHON_CAPTURE, "metadataCaptureSha256": collector._sha256(root / PYTHON_CAPTURE),
              "requirementsCapturePath": inventory_module.PYTHON_REQUIREMENTS,
              "requirementsCaptureSha256": collector._sha256(root / inventory_module.PYTHON_REQUIREMENTS), "packages": packages}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(collector.subprocess, "run", _cargo_says)
        patch.setattr(collector, "python_evidence", lambda _: python)
        collector.collect(root)
    return root


def test_real_inventory_is_deterministic_complete_and_honest(checkout: Path) -> None:
    first = DependencyInventory(checkout).build()
    second = DependencyInventory(checkout).build()

    assert first == second
    assert first["schema"] == DEPENDENCY_INVENTORY_SCHEMA
    assert first["inventorySha256"] == inventory_digest(first)
    assert {item["path"] for item in first["sourceFiles"]} == set(
        DependencyInventory.REQUIRED_INPUTS
    )
    assert first["summary"]["records"] > 1_300
    assert first["summary"]["edges"] > 3_000
    assert first["summary"]["updaterPreflightEligible"] is True

    core = next(item for item in first["packages"] if item["id"] == "core.desktop-shell")
    npm = next(
        item
        for item in first["packages"]
        if item["kind"] == "npm-lock-package"
    )
    python = next(
        item
        for item in first["packages"]
        if item["kind"] == "uv-lock-package"
    )
    assert core["owner"]["value"] == "neyvia-product-maintainers"
    assert core["updateResponsibility"]["value"] == "neyvia-release-engineering"
    assert core["license"]["status"] == "unresolved"
    assert core["releaseScope"] == "logical-install-package"
    assert core["critical"] is False
    assert core["installedSizeBytes"]["status"] == "unresolved"
    assert npm["license"]["status"] == "declared"
    if python["critical"]:
        assert python["license"]["status"] == "declared"
    for item in first["packages"]:
        if (
            item["kind"] in {"npm-lock-package", "uv-lock-package"}
            or item["kind"] == "cargo-lock-package"
        ) and "workspace" not in item["source"]:  # third_party/tauri-runtime-wry is a crate of this repository
            assert len(item["id"].rsplit("#", 1)[1]) == 64


def test_written_inventory_rebuild_detects_report_and_source_tamper(
    tmp_path: Path, checkout: Path
) -> None:
    inventory = DependencyInventory(checkout)
    output = inventory.write(tmp_path / "inventory.json")
    inventory.verify_written(output)

    payload = json.loads(output.read_text(encoding="utf-8"))
    payload["packages"][0]["owner"]["value"] = "forged-owner"
    payload["inventorySha256"] = inventory_digest(payload)
    output.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(DependencyInventoryError, match="stale|canonical"):
        inventory.verify_written(output)

    clean = inventory.write(output)
    source_root = tmp_path / "checkout"
    _copy_inputs(checkout, source_root)
    copied = DependencyInventory(source_root)
    copied_output = copied.write(source_root / "inventory.json")
    with (source_root / "package-lock.json").open("a", encoding="utf-8") as handle:
        handle.write("\n")
    with pytest.raises(DependencyInventoryError, match="stale|canonical"):
        copied.verify_written(copied_output)
    assert clean.exists()


def test_critical_unresolved_entries_fail_updater_preflight(tmp_path: Path, checkout: Path) -> None:
    source_root = tmp_path / "checkout"
    _copy_inputs(checkout, source_root)
    project = source_root / "pyproject.toml"
    project.write_text(
        project.read_text(encoding="utf-8").replace(
            'license = { text = "MIT" }\n', ""
        ),
        encoding="utf-8",
    )
    # This fixture changes only the workspace's own license declaration. Bind
    # that real manifest edit while retaining the captured target dependencies
    # and every third-party metadata byte, so the intended critical blocker is
    # reached after the independent provenance gate.
    capture_path = source_root / PYTHON_CAPTURE
    capture = json.loads(capture_path.read_text(encoding="utf-8"))
    capture["pyprojectSha256"] = hashlib.sha256(project.read_bytes()).hexdigest()
    capture_path.write_text(json.dumps(capture), encoding="utf-8")
    evidence_path = source_root / LICENSE_EVIDENCE
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    evidence["python"]["pyprojectSha256"] = capture["pyprojectSha256"]
    evidence["python"]["metadataCaptureSha256"] = hashlib.sha256(capture_path.read_bytes()).hexdigest()
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    inventory = DependencyInventory(source_root)
    output = inventory.write(source_root / "inventory.json")
    with pytest.raises(
        DependencyInventoryError,
        match="critical dependency ownership/license policy is unresolved",
    ):
        inventory.verify_written(output, require_critical_resolved=True)


def test_validator_rejects_implicit_license_unknown(checkout: Path) -> None:
    payload = DependencyInventory(checkout).build()
    payload["packages"][0]["license"] = {"status": "unresolved"}
    payload["inventorySha256"] = inventory_digest(payload)
    with pytest.raises(DependencyInventoryError, match="explicit blocker"):
        DependencyInventory.validate(payload)


def test_npm_hoisting_resolves_to_nearest_locked_identity(
    tmp_path: Path, checkout: Path
) -> None:
    root = tmp_path / "checkout"
    _copy_inputs(checkout, root)
    lock = {
        "name": "fixture",
        "version": "1.0.0",
        "lockfileVersion": 3,
        "packages": {
            "": {
                "name": "fixture",
                "version": "1.0.0",
                "dependencies": {"consumer": "1.0.0", "shared": "1.0.0"},
            },
            "node_modules/consumer": {
                "version": "1.0.0",
                "license": "MIT",
                "dependencies": {"shared": "1.0.0"},
            },
            "node_modules/shared": {"version": "1.0.0", "license": "MIT"},
        },
    }
    (root / "package-lock.json").write_text(
        json.dumps(lock), encoding="utf-8"
    )
    payload = DependencyInventory(root).build()
    consumer = next(
        item for item in payload["packages"] if item["name"] == "consumer"
    )
    shared = next(
        item
        for item in payload["packages"]
        if item["name"] == "shared" and item["kind"] == "npm-lock-package"
    )
    assert {
        "from": consumer["id"],
        "to": shared["id"],
        "kind": "npm-dependencies",
    } in payload["graph"]["edges"]
    assert len(shared["id"].rsplit("#", 1)[1]) == 64


def test_full_identity_collision_is_detected(
    tmp_path: Path, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "checkout"
    _copy_inputs(checkout, root)
    lock = {
        "name": "fixture",
        "version": "1.0.0",
        "lockfileVersion": 3,
        "packages": {
            "": {"name": "fixture", "version": "1.0.0"},
            "node_modules/a/node_modules/shared": {
                "version": "1.0.0",
                "license": "MIT",
            },
            "node_modules/b/node_modules/shared": {
                "version": "1.0.0",
                "license": "MIT",
            },
        },
    }
    (root / "package-lock.json").write_text(
        json.dumps(lock), encoding="utf-8"
    )
    monkeypatch.setattr(inventory_module, "_identity_digest", lambda _: "0" * 64)
    with pytest.raises(DependencyInventoryError, match="unique"):
        DependencyInventory(root).build()


def test_variant_dependency_resolution_requires_full_identity() -> None:
    python_variants = {
        "demo": [
            ("demo", "1.0.0", '{"registry":"one"}'),
            ("demo", "1.0.0", '{"registry":"two"}'),
        ]
    }
    with pytest.raises(DependencyInventoryError, match="ambiguous"):
        DependencyInventory._resolve_python_dependency(
            {"name": "demo"}, python_variants
        )
    assert DependencyInventory._resolve_python_dependency(
        {"name": "demo", "version": "1.0.0", "source": {"registry": "two"}},
        python_variants,
    ) == ("demo", "1.0.0", '{"registry":"two"}')

    cargo_variants = {
        "demo": [
            ("demo", "1.0.0", "registry+one"),
            ("demo", "1.0.0", "registry+two"),
        ]
    }
    with pytest.raises(DependencyInventoryError, match="ambiguous"):
        DependencyInventory._resolve_cargo_dependency("demo 1.0.0", cargo_variants)
    assert DependencyInventory._resolve_cargo_dependency(
        "demo 1.0.0 (registry+two)", cargo_variants
    ) == ("demo", "1.0.0", "registry+two")


def test_reparse_dependency_input_is_rejected(
    tmp_path: Path, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "checkout"
    _copy_inputs(checkout, root)
    target = root / "config" / "neyvia_dependency_inventory_policy.json"
    real_lstat = inventory_module.os.lstat

    def marked_reparse(path: Path):
        value = real_lstat(path)
        if Path(path) != target:
            return value
        return SimpleNamespace(
            st_mode=value.st_mode,
            st_dev=value.st_dev,
            st_ino=value.st_ino,
            st_size=value.st_size,
            st_mtime_ns=value.st_mtime_ns,
            st_file_attributes=0x400,
        )

    monkeypatch.setattr(inventory_module.os, "lstat", marked_reparse)
    with pytest.raises(DependencyInventoryError, match="non-reparse"):
        DependencyInventory(root).build()


def test_input_changed_during_snapshot_is_rejected(
    tmp_path: Path, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "checkout"
    _copy_inputs(checkout, root)
    target = root / "config" / "neyvia_dependency_inventory_policy.json"
    original = Path.read_bytes
    changed = False

    def racing_read(path: Path) -> bytes:
        nonlocal changed
        value = original(path)
        if path == target and not changed:
            changed = True
            path.write_bytes(value + b"\n")
        return value

    monkeypatch.setattr(Path, "read_bytes", racing_read)
    with pytest.raises(DependencyInventoryError, match="while being snapshotted"):
        DependencyInventory(root).build()


def test_clean_output_release_gate_rebuilds_and_binds_proof(
    tmp_path: Path, checkout: Path
) -> None:
    inventory_path = tmp_path / "dependency-inventory.json"
    proof_path = tmp_path / "dependency-inventory-proof.json"
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "generate_dependency_inventory.py"),
            "--root",
            str(checkout),
            "--output",
            str(inventory_path),
            "--proof-output",
            str(proof_path),
            "--require-updater-eligible",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    assert "updater-preflight-eligible" in completed.stdout
    receipt = json.loads(proof_path.read_text(encoding="utf-8"))
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    assert receipt["inventorySha256"] == inventory["inventorySha256"]
    assert receipt["rebuildVerification"] == {
        "performed": True,
        "comparison": "literal-canonical-bytes",
        "inventoryFileSha256": hashlib.sha256(
            inventory_path.read_bytes()
        ).hexdigest(),
    }


def test_a_missing_license_record_says_how_to_make_it(tmp_path: Path, checkout: Path) -> None:
    _copy_inputs(checkout, tmp_path)
    (tmp_path / PYTHON_CAPTURE).unlink()
    with pytest.raises(DependencyInventoryError, match="collect_dependency_license_evidence.py"):
        DependencyInventory(tmp_path).build()


def test_every_package_the_app_installs_is_in_the_shipped_list() -> None:
    """The installed app gives this list to pip. A dependency missing from it is an import error on every installed copy."""
    named = {collector.python_name(re.match(r"[\w.-]+", line)[0])
             for line in (dependency for group in _declared_dependencies() for dependency in group)}
    text = (ROOT / collector.SHIPPED_REQUIREMENTS).read_text(encoding="utf-8")
    _, shipped = collector.shipped_requirements(text)
    assert named - {name for name, _ in shipped} == set(), (
        "src-tauri/resources/backend-requirements.txt is behind pyproject.toml. Make it again with the command in its first lines.")
    locked = {(item["name"], item["version"]): {wheel["hash"].removeprefix("sha256:") for wheel in item.get("wheels", [])}
              | {item.get("sdist", {}).get("hash", "").removeprefix("sha256:")}
              for item in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]}
    assert [key for key, hashes in shipped.items() if key not in locked or not hashes or not set(hashes) <= locked[key]] == []


def _declared_dependencies() -> list[list[str]]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return [project["dependencies"], *(project["optional-dependencies"][name] for name in ("pdf", "cl"))]


def _wheel(folder: Path, name: str, version: str, tag: str, metadata: str) -> str:
    """A wheel with nothing but its description, as pip would find it on PyPI. Returns its hash."""
    stem = f"{name.replace('-', '_').replace('.', '_')}-{version}"
    path = folder / f"{stem}-{tag}.whl"
    with zipfile.ZipFile(path, "w") as wheel:
        wheel.writestr(f"{stem}.dist-info/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{metadata}")
        wheel.writestr(f"{stem}.dist-info/WHEEL", f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {tag}\n")
        wheel.writestr(f"{stem}.dist-info/RECORD", "")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_licenses_are_read_from_the_locked_windows_wheels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real pip, for the Windows target, on whichever computer this runs; its packages come from a folder, not the network."""
    try:
        collector._pip()
    except SystemExit:
        pytest.skip("no pip on this computer")
    wheels, root = tmp_path / "wheels", tmp_path / "root"
    wheels.mkdir()
    (root / LICENSE_FOLDER).mkdir(parents=True)
    long_license = "License: MIT License\n        \n        Permission is hereby granted " + "to everybody " * 30 + "\n"
    rows = {("winonly.thing", "1.0"): ("cp312-cp312-win_amd64", "License-Expression: Apache-2.0\n", " ; sys_platform == 'win32'"),
            ("token-counter", "2.0"): ("py3-none-any", long_license, "")}
    listed, locked = "", ""
    for (name, version), (tag, metadata, marker) in rows.items():
        digest, plain = _wheel(wheels, name, version, tag, metadata), collector.python_name(name)
        listed += f"{plain}=={version}{marker} \\\n    --hash=sha256:{digest}\n    # via demo\n"
        locked += f'[[package]]\nname = "{plain}"\nversion = "{version}"\nsource = {{ registry = "https://pypi.org/simple" }}\nwheels = [{{ url = "x", hash = "sha256:{digest}" }}]\n'
    listed += "maconly==3.0 ; sys_platform == 'darwin' \\\n    --hash=sha256:" + "0" * 64 + "\n"
    (root / "src-tauri" / "resources").mkdir(parents=True)
    (root / collector.SHIPPED_REQUIREMENTS).write_text("# made by uv\n" + listed, encoding="utf-8")
    (root / "uv.lock").write_text(locked, encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
    for name in [name for name in os.environ if name.startswith("PIP_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("PIP_FIND_LINKS", str(wheels))

    evidence = collector.python_evidence(root)
    said = {item["name"]: item["license"] for item in evidence["packages"]}
    assert said["winonly-thing"] == {"expression": "Apache-2.0"}
    assert said["token-counter"]["declaredText"] == "MIT License" and len(said["token-counter"]["declaredTextSha256"]) == 64
    inventory = DependencyInventory(root)
    inventory._input_bytes = {name: (root / name).read_bytes()
                              for name in ("uv.lock", "pyproject.toml", PYTHON_CAPTURE, inventory_module.PYTHON_REQUIREMENTS)}
    entries = {(item["name"], item["version"], inventory._source_identity(item["source"])): item for item in evidence["packages"]}
    assert inventory._verify_python_capture(evidence, entries) == set(entries)

    _wheel(wheels, "token-counter", "2.0", "py3-none-any", "License-Expression: GPL-3.0-only\n")  # not the wheel that was locked
    with pytest.raises(SystemExit, match="pip could not fetch"):
        collector.python_evidence(root)

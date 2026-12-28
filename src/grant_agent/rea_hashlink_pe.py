"""Workspace-only HashLink builds for PE resources; never loads or starts the target.

REA supplies resource discovery and an open-source serializer supplies bytecode edits.
Growth appends a payload section without moving original sections. Same-size edits preserve every byte
outside the original resource. No architecture-specific injected loader is needed.
"""
from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path
import tempfile

from .rea_formats import Mapped, _resource_directory, parse_pe


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resource_leaves(mapped, parsed) -> list[dict]:
    """Every resource with its place in the file, None for one whose bytes are not in it. Reads no payload."""
    entry = parsed["directories"].get("resource")
    root = parsed["rvaToOffset"](entry["rva"]) if entry else None
    if root is None:
        return []
    tree = _resource_directory(mapped, root, root, parsed["rvaToOffset"], 0, {"entries": 0, "limit": 16384}, [])
    return [language["data"] for kind in tree for name in kind.get("children", [])
            for language in name.get("children", []) if language.get("data")]


def _resources(mapped, parsed):
    entry = parsed["directories"].get("resource")
    if not entry:
        raise ValueError("PE has no resource directory")
    locate = parsed["rvaToOffset"]
    root = locate(entry["rva"])
    if root is None:
        raise ValueError("PE resource directory has no file offset")
    limits = []
    tree = _resource_directory(mapped, root, root, locate, 0, {"entries": 0, "limit": 16384}, limits)
    if limits:
        raise ValueError("PE resource inventory is incomplete: " + "; ".join(limits))
    result = []
    for kind in tree:
        for name in kind.get("children", []):
            for language in name.get("children", []):
                data = language.get("data")
                if not data or data.get("offset") is None:
                    raise ValueError("PE resource has an unmapped payload")
                identity = [row["name"] if "name" in row else row.get("id")
                            for row in (kind, name, language)]
                if any(part is None for part in identity):
                    raise ValueError("PE resource identity is incomplete")
                payload = mapped.read(data["offset"], data["size"])
                result.append({"type": identity[0], "name": identity[1], "language": identity[2],
                               **data, "sha256": _digest(payload)})
    return result


def embedded_hashlink(path: str | Path) -> dict:
    """Find exactly one complete HLB resource using REA's execution-free reader."""
    with Mapped(Path(path)) as mapped:
        parsed = parse_pe(mapped)
        resources = _resources(mapped, parsed)
        candidates = [row for row in resources
                      if row["size"] >= 4 and mapped.read(row["offset"], 3) == b"HLB"]
        if len(candidates) != 1:
            raise ValueError(f"Expected one HashLink PE resource, found {len(candidates)}")
        target = candidates[0]
        payload = mapped.read(target["offset"], target["size"])
        if payload[3] not in range(2, 6):
            raise ValueError("Unsupported HashLink resource version")
        sections = [{"name": row["name"], "sha256": _digest(mapped.read(row["rawPointer"], row["rawSize"]))}
                    for row in parsed["sections"] if row["name"] != ".rsrc"]
        layout = [{key: row[key] for key in ("name", "virtualAddress", "virtualSize", "rawPointer", "rawSize", "characteristics")}
                  for row in parsed["sections"]]
        return {"bytecode": payload, "resource": target, "resources": resources, "sections": sections,
                "sectionLayout": layout, "entryPointRva": parsed["header"]["entryPointRva"],
                "imageBase": parsed["header"]["imageBase"], "directories": parsed["directories"],
                "machine": parsed["header"]["machine"], "architecture": parsed["header"]["architecture"]}


def _append_resource(original: bytes, inventory: dict, payload: bytes) -> bytes:
    """Retarget one resource leaf to a new read-only section, keeping old RVAs.

    UpdateResource can move later executable sections without repairing their
    entry point or internal references. Appending avoids all such relocations.
    PE32 and PE32+ share the section fields used here. Header growth is refused.
    """
    pe = struct.unpack_from("<I", original, 0x3c)[0]
    coff, optional = pe + 4, pe + 24
    count = struct.unpack_from("<H", original, coff + 2)[0]
    optional_size = struct.unpack_from("<H", original, coff + 16)[0]
    if struct.unpack_from("<H", original, optional)[0] not in (0x10b, 0x20b):
        raise ValueError("Unsupported PE optional header")
    if count >= 96 or count != len(inventory["sectionLayout"]):
        raise ValueError("Unsupported PE section count")
    table = optional + optional_size
    slot = table + count * 40
    first_raw = min(row["rawPointer"] for row in inventory["sectionLayout"] if row["rawSize"])
    headers_size = struct.unpack_from("<I", original, optional + 60)[0]
    if slot + 40 > min(first_raw, headers_size) or any(original[slot:slot + 40]):
        raise ValueError("PE has no unused header space for a payload section")
    if any(row["name"] == ".nvhl" for row in inventory["sectionLayout"]):
        raise ValueError("Build from the original container; a payload section already exists")
    if inventory["directories"].get("security", {}).get("size", 0):
        raise ValueError("Signed PE growth is unsupported; signature authority must be resolved separately")
    section_alignment, file_alignment = struct.unpack_from("<II", original, optional + 32)
    if any(value <= 0 or value & (value - 1) for value in (section_alignment, file_alignment)):
        raise ValueError("PE alignments must be positive powers of two")
    if section_alignment < 4096 or not 512 <= file_alignment <= 65536 or section_alignment < file_alignment:
        raise ValueError("Low-alignment or nonstandard PE images need a separate layout route")
    align = lambda value, alignment: (value + alignment - 1) & -alignment
    end = max(row["virtualAddress"] + max(row["virtualSize"], row["rawSize"])
              for row in inventory["sectionLayout"])
    address = align(end, section_alignment)
    pointer = align(len(original), file_alignment)
    raw_size = align(len(payload), file_alignment)
    image_size = align(address + len(payload), section_alignment)
    if max(pointer + raw_size, image_size) > 0xffffffff:
        raise ValueError("PE payload exceeds 32-bit section limits")
    entry = inventory["resource"].get("entryOffset")
    if not isinstance(entry, int) or not 0 <= entry <= len(original) - 16:
        raise ValueError("Resource leaf has no verified data-entry offset")
    old_rva, old_size = struct.unpack_from("<II", original, entry)
    if (old_rva, old_size) != (inventory["resource"]["rva"], inventory["resource"]["size"]):
        raise ValueError("Resource data-entry precondition changed")
    result = bytearray(original)
    struct.pack_into("<H", result, coff + 2, count + 1)
    initialized = struct.unpack_from("<I", original, optional + 8)[0]
    if initialized + raw_size > 0xffffffff:
        raise ValueError("PE initialized data exceeds 32-bit limits")
    struct.pack_into("<I", result, optional + 8, initialized + raw_size)
    struct.pack_into("<I", result, optional + 56, image_size)
    struct.pack_into("<I", result, optional + 64, 0)
    struct.pack_into("<8sIIIIIIHHI", result, slot, b".nvhl\0\0\0", len(payload), address,
                     raw_size, pointer, 0, 0, 0, 0, 0x40000040)
    struct.pack_into("<II", result, entry, address, len(payload))
    result.extend(b"\0" * (pointer - len(result)))
    result.extend(payload)
    result.extend(b"\0" * (raw_size - len(payload)))
    return bytes(result)


def _identity(row):
    return row["type"], row["name"], row["language"]


def _verify_container(original: dict, updated: dict, payload: bytes) -> None:
    if original["machine"] != updated["machine"]:
        raise ValueError("PE architecture changed")
    if _identity(original["resource"]) != _identity(updated["resource"]) or updated["bytecode"] != payload:
        raise ValueError("Reopened PE does not contain the requested bytecode resource")
    target = _identity(original["resource"])
    before = {_identity(row): row["sha256"] for row in original["resources"] if _identity(row) != target}
    after = {_identity(row): row["sha256"] for row in updated["resources"] if _identity(row) != target}
    if before != after:
        raise ValueError("A resource outside the requested HashLink payload changed")
    if original["sections"] != updated["sections"][:len(original["sections"])]:
        raise ValueError("PE section data outside resources changed")
    if original["sectionLayout"] != updated["sectionLayout"][:len(original["sectionLayout"])]:
        raise ValueError("Original PE section addresses, sizes or permissions changed")
    if any(original[key] != updated[key] for key in ("entryPointRva", "imageBase", "directories")):
        raise ValueError("Original PE entry point, image base or directories changed")


def build_from(arguments: dict) -> dict:
    """``build_embedded_patch`` for a reader process."""
    return build_embedded_patch(**arguments)


def build_embedded_patch(input_path, *, expected_sha256, workspace, output_path, manifest,
                         toolchain_root=None, staging=None) -> dict:
    """Dispatch bare HLB or build a SHA-bound copy of its original PE container."""
    from .rea_hashlink_build import (build_hashlink_patch, checked_paths, patch_hlb_bytes, publish_output)

    source, destination, original = checked_paths(input_path, expected_sha256, workspace, output_path)
    if original.startswith(b"HLB"):
        return build_hashlink_patch(source, expected_sha256=expected_sha256, workspace=workspace,
                                    output_path=destination, manifest=manifest, toolchain_root=toolchain_root)
    if not original.startswith(b"MZ"):
        raise ValueError("Patch input must be bare HLB or a PE containing one HashLink resource")
    inventory = embedded_hashlink(source)
    replacement, bytecode_receipt = patch_hlb_bytes(inventory["bytecode"], manifest, toolchain_root=toolchain_root)
    target = inventory["resource"]
    if len(replacement) <= target["size"]:
        offset = target["offset"]
        replacement = replacement.ljust(target["size"], b"\0")
        result = original[:offset] + replacement + original[offset + target["size"]:]
        method = "resource-span-replacement"
    else:
        result = _append_resource(original, inventory, replacement)
        method = "appended-resource-payload-section"
    # Verification uses a staging file, in the caller's own temporary folder or beside the output; the published
    # destination never exists until every bytecode/container check has completed.
    fd, staging_name = tempfile.mkstemp(prefix=".hashlink-verify-", suffix=".exe", dir=staging or destination.parent)
    staging = Path(staging_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(result)
        _verify_container(inventory, embedded_hashlink(staging), replacement)
    finally:
        staging.unlink(missing_ok=True)
    published = publish_output(source, destination, original, result)
    return {**published, "format": "pe", "machine": inventory["machine"], "architecture": inventory["architecture"],
            "resource": target, "resourceWrite": method, "bytecode": bytecode_receipt,
            "limitations": ["Build/reopen checks do not prove that a protected executable boots or that a patch behaves correctly"]}

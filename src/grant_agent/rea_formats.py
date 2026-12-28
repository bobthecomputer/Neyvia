"""Static, execution-free readers for shipped artifacts: PE/ELF/Mach-O layout, strings, archives, ASAR, SQLite, Go and Rust build metadata.

Adapted from the ideas of morluto/rea (MIT): every reader returns plain facts with file
locations and explicit limitations, never runs the target, and treats every byte it
reads as untrusted content.
"""
from __future__ import annotations

import hashlib
import json
import mmap
import os
import re
import sqlite3
import struct
import tarfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from .state_recovery import database_address

MAX_MAP_BYTES = 2 * 1024 * 1024 * 1024
HASH_CHUNK = 1024 * 1024
SQLITE_MAGIC = b"SQLite format 3\x00"
GO_BUILDINFO_MAGIC = b"\xff Go buildinf:"
GO_MOD_SENTINEL = b"\x30\x77\xaf\x0c\x92\x74\x08\x02\x41\xe1\xc1\x07\xe6\xd6\x18\xe6"
ZIP_KINDS = {".zip": "zip", ".jar": "jar", ".war": "jar", ".apk": "apk", ".aab": "apk", ".ipa": "ipa", ".nupkg": "nupkg",
             ".vsix": "vsix", ".xpi": "xpi", ".whl": "wheel", ".egg": "egg", ".pk3": "pk3", ".pak": "pak", ".crx": "crx",
             ".docx": "ooxml", ".xlsx": "ooxml", ".pptx": "ooxml", ".msix": "msix", ".appx": "msix", ".oxt": "oxt", ".epub": "epub"}
TAR_KINDS = {".unitypackage": "unitypackage", ".tgz": "tar", ".tar": "tar", ".gz": "tar"}
PE_MACHINES = {0x14c: "x86", 0x8664: "x86-64", 0x1c0: "arm", 0xaa64: "arm64", 0x1c4: "armnt", 0x200: "ia64", 0x5064: "riscv64", 0x6264: "loongarch64"}
ELF_MACHINES = {3: "x86", 62: "x86-64", 40: "arm", 183: "aarch64", 243: "riscv", 8: "mips", 20: "powerpc", 21: "powerpc64", 22: "s390", 258: "loongarch"}
MACHO_CPUS = {7: "x86", 0x01000007: "x86-64", 12: "arm", 0x0100000c: "arm64", 18: "powerpc"}
PE_DIRECTORIES = ("export", "import", "resource", "exception", "security", "basereloc", "debug", "architecture", "globalptr",
                  "tls", "loadconfig", "boundimport", "iat", "delayimport", "clr", "reserved")
DLL_CHARACTERISTICS = {0x20: "high-entropy-va", 0x40: "dynamic-base", 0x80: "force-integrity", 0x100: "nx-compat",
                       0x200: "no-isolation", 0x400: "no-seh", 0x800: "no-bind", 0x1000: "appcontainer", 0x2000: "wdm-driver",
                       0x4000: "guard-cf", 0x8000: "terminal-server-aware"}
PE_SUBSYSTEMS = {1: "native", 2: "windows-gui", 3: "windows-console", 9: "windows-ce", 10: "efi-application", 14: "xbox", 16: "windows-boot"}
RESOURCE_TYPES = {1: "cursor", 2: "bitmap", 3: "icon", 4: "menu", 5: "dialog", 6: "string", 7: "fontdir", 8: "font", 9: "accelerator",
                  10: "rcdata", 11: "messagetable", 12: "group-cursor", 14: "group-icon", 16: "version", 17: "dlginclude",
                  19: "plugplay", 20: "vxd", 21: "anicursor", 22: "aniicon", 23: "html", 24: "manifest"}


class FormatError(ValueError):
    """The target is not the format the reader expected, or is malformed at the named offset."""


# ---------------------------------------------------------------- bytes and identity

class Mapped:
    """Read-only view of a file; mmap for large files, bytes for small ones. Never writes."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.size = self.path.stat().st_size
        if self.size > MAX_MAP_BYTES:
            raise FormatError(f"File exceeds the {MAX_MAP_BYTES // (1024 * 1024)} MiB static-analysis budget")
        self._handle = self.path.open("rb")
        self.data = mmap.mmap(self._handle.fileno(), 0, access=mmap.ACCESS_READ) if self.size else b""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        try:
            if isinstance(self.data, mmap.mmap):
                self.data.close()
        finally:
            self._handle.close()

    def read(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0 or offset + length > self.size:
            raise FormatError(f"Read of {length} bytes at 0x{offset:x} leaves the file (size {self.size})")
        return bytes(self.data[offset:offset + length])

    def u8(self, offset):
        return self.read(offset, 1)[0]

    def u16(self, offset, big=False):
        return struct.unpack(">H" if big else "<H", self.read(offset, 2))[0]

    def u32(self, offset, big=False):
        return struct.unpack(">I" if big else "<I", self.read(offset, 4))[0]

    def u64(self, offset, big=False):
        return struct.unpack(">Q" if big else "<Q", self.read(offset, 8))[0]

    def cstring(self, offset: int, limit: int = 4096) -> str:
        end = min(self.size, offset + limit)
        chunk = bytes(self.data[offset:end])
        cut = chunk.find(b"\0")
        return (chunk if cut < 0 else chunk[:cut]).decode("utf-8", "replace")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(HASH_CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def subject_for(path: Path, *, with_hash: bool = True) -> dict:
    """Artifact identity: name, absolute path, size and SHA-256 (directories hash nothing)."""
    path = Path(path)
    row = {"name": path.name, "path": str(path), "kind": "directory" if path.is_dir() else "file"}
    if path.is_file():
        row["bytes"] = path.stat().st_size
        if with_hash:
            row["sha256"] = sha256_file(path)
    return row


def _hashlink_detail(path: Path, size: int) -> dict | None:
    """HashLink games (Northgard, Evoland 2...) carry their bytecode inside the exe; rea.hashlink reads it."""
    if size > 512 * 2**20:
        return None
    from .rea_hashlink import probe
    found = probe(path)
    return {"hashlink": found} if found else None


def detect_format(path: Path) -> dict:
    """Format from magic bytes first, extension second. Returns {format, container, detail}."""
    path = Path(path)
    if path.is_dir():
        return {"format": "directory", "container": None, "detail": _directory_detail(path)}
    size = path.stat().st_size
    with path.open("rb") as stream:
        head = stream.read(64)
    suffix = path.suffix.lower()
    if head[:2] == b"MZ":
        return {"format": "pe", "container": None, "detail": _hashlink_detail(path, size)}
    if head[:3] == b"HLB" and 1 <= head[3] <= 5:
        return {"format": "hashlink", "container": None, "detail": _hashlink_detail(path, size)}
    if head[:3] == b"PAK" and head[3] <= 1:
        return {"format": "heaps-pak", "container": None, "detail": {"version": head[3], "dataStart": struct.unpack("<i", head[4:8])[0]}}
    if head[:4] == b"\x7fELF":
        return {"format": "elf", "container": None, "detail": None}
    if head[:4] in {b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe"}:
        return {"format": "macho", "container": None, "detail": None}
    if head[:4] in {b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"} and size > 8 and struct.unpack(">I", head[4:8])[0] < 64:
        return {"format": "macho", "container": "fat", "detail": None}
    if head[:16] == SQLITE_MAGIC:
        return {"format": "sqlite", "container": None, "detail": None}
    if head[:4] == b"PK\x03\x04" or head[:4] == b"PK\x05\x06":
        return {"format": "zip", "container": ZIP_KINDS.get(suffix, "zip"), "detail": None}
    if head[:2] == b"\x1f\x8b":
        return {"format": "tar", "container": TAR_KINDS.get(suffix, "gzip"), "detail": None}
    if head[:5] == b"\xca\xfe\xba\xbe" + b"\x00" or (head[:4] == b"\xca\xfe\xba\xbe" and size > 8 and struct.unpack(">I", head[4:8])[0] >= 64):
        return {"format": "java-class", "container": None, "detail": None}
    if head[:4] == b"dex\n":
        return {"format": "dex", "container": None, "detail": None}
    if head[:4] == b"\x00asm":
        return {"format": "wasm", "container": None, "detail": None}
    if head[:4] == b"%PDF":
        return {"format": "pdf", "container": None, "detail": None}
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return {"format": "png", "container": None, "detail": None}
    if size >= 16 and struct.unpack("<I", head[:4])[0] == 4 and suffix == ".asar":
        return {"format": "asar", "container": None, "detail": None}
    if size >= 16 and struct.unpack("<I", head[:4])[0] == 4 and _looks_like_asar(path):
        return {"format": "asar", "container": None, "detail": None}
    if head[:4] == b"GDPC":
        return {"format": "godot-pck", "container": None, "detail": None}
    if head[:9] == b"UnityFS\x00" or head[:8] == b"UnityWeb" or head[:8] == b"UnityRaw":
        return {"format": "unity-assetbundle", "container": None, "detail": None}
    if suffix in {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}:
        return {"format": "javascript", "container": None, "detail": None}
    if suffix in {".json", ".txt", ".md", ".xml", ".plist", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".lua", ".py", ".cs", ".gd"}:
        return {"format": "text", "container": None, "detail": suffix.lstrip(".")}
    if suffix in {".pak", ".pck"}:
        return {"format": "pak", "container": None, "detail": None}
    return {"format": "unknown", "container": None, "detail": None}


def _looks_like_asar(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            raw = stream.read(32)
        header_len = struct.unpack("<I", raw[12:16])[0]
        return 0 < header_len < 64 * 1024 * 1024 and raw[16:17] == b"{"
    except (OSError, struct.error):
        return False


def _directory_detail(path: Path) -> dict:
    markers = {"package.json": "node-package", "project.godot": "godot-project", "Cargo.toml": "cargo-package",
               "go.mod": "go-module", "pyproject.toml": "python-project", "requirements.txt": "python-requirements",
               "AndroidManifest.xml": "android-source", "Info.plist": "apple-bundle", "game.conf": "luanti-game", "mod.conf": "luanti-mod",
               "modinfo.json": "mod-metadata", "neyvia-mod.json": "neyvia-mod"}
    found = [label for name, label in markers.items() if (path / name).exists()]
    if path.suffix.lower() == ".app" and (path / "Contents" / "Info.plist").exists():
        found.append("macos-app-bundle")
    if any(child.name.endswith("_Data") and child.is_dir() for child in _children(path)) and (path / "UnityPlayer.dll").exists():
        found.append("unity-player")
    return {"markers": found}


def _children(path: Path):
    try:
        return list(path.iterdir())
    except OSError:
        return []


# ---------------------------------------------------------------- PE

MAX_IMPORTS = 100_000


def parse_pe(mapped: Mapped, *, layout_only: bool = False) -> dict:
    """Headers, sections, directories, imports, exports, version info, debug (PDB), CLR header, mitigation flags.

    ``layout_only`` stops after the sections, for a reader that only has to find its way to some bytes."""
    limitations = []
    if mapped.size < 64 or mapped.read(0, 2) != b"MZ":
        raise FormatError("Not a PE file: missing MZ signature")
    pe_offset = mapped.u32(0x3c)
    if pe_offset + 24 > mapped.size or mapped.read(pe_offset, 4) != b"PE\0\0":
        raise FormatError(f"Not a PE file: no PE signature at 0x{pe_offset:x}")
    coff = pe_offset + 4
    machine = mapped.u16(coff)
    section_count = mapped.u16(coff + 2)
    timestamp = mapped.u32(coff + 4)
    optional_size = mapped.u16(coff + 16)
    characteristics = mapped.u16(coff + 18)
    optional = coff + 20
    magic = mapped.u16(optional) if optional_size >= 2 else 0
    plus = magic == 0x20b
    header = {"machine": machine, "machineHex": f"0x{machine:04x}", "architecture": PE_MACHINES.get(machine, "unknown"),
              "sectionCount": section_count, "timestamp": timestamp, "characteristics": characteristics,
              "isDll": bool(characteristics & 0x2000), "optionalHeader": "pe32+" if plus else "pe32" if magic == 0x10b else f"unknown(0x{magic:x})"}
    directories = {}
    dll_characteristics = 0
    if magic in {0x10b, 0x20b} and optional_size >= (112 if plus else 96):
        header["entryPointRva"] = mapped.u32(optional + 16)
        header["imageBase"] = mapped.u64(optional + 24) if plus else mapped.u32(optional + 28)
        header["sectionAlignment"] = mapped.u32(optional + 32)
        header["fileAlignment"] = mapped.u32(optional + 36)
        header["osVersion"] = f"{mapped.u16(optional + 40)}.{mapped.u16(optional + 42)}"
        header["subsystemVersion"] = f"{mapped.u16(optional + 48)}.{mapped.u16(optional + 50)}"
        header["sizeOfImage"] = mapped.u32(optional + 56)
        header["checksum"] = mapped.u32(optional + 64)
        subsystem = mapped.u16(optional + 68)
        header["subsystem"] = PE_SUBSYSTEMS.get(subsystem, f"unknown({subsystem})")
        dll_characteristics = mapped.u16(optional + 70)
        header["dllCharacteristics"] = sorted(label for bit, label in DLL_CHARACTERISTICS.items() if dll_characteristics & bit)
        count_offset = optional + (108 if plus else 92)
        directory_count = min(mapped.u32(count_offset), 16)
        base = count_offset + 4
        for index in range(directory_count):
            rva, size = mapped.u32(base + index * 8), mapped.u32(base + index * 8 + 4)
            if rva or size:
                directories[PE_DIRECTORIES[index]] = {"rva": rva, "size": size}
    else:
        limitations.append("Optional header is missing or truncated; directories and mitigation flags are unknown")
    sections, unmeasured = [], mapped.size  # sections do not share bytes, so together they are never larger than the file
    table = optional + optional_size
    for index in range(section_count):
        entry = table + index * 40
        if entry + 40 > mapped.size:
            limitations.append(f"Section table truncated after {index} sections")
            break
        raw = mapped.read(entry, 40)
        name = raw[:8].rstrip(b"\0").decode("latin-1")
        vsize, va, rsize, rptr = struct.unpack("<IIII", raw[8:24])
        flags = struct.unpack("<I", raw[36:40])[0]
        measured = min(rsize, 4 * 1024 * 1024) if not layout_only and rsize and rptr + rsize <= mapped.size else 0
        if measured > unmeasured:
            if unmeasured >= 0:
                limitations.append("Sections overlap, so how compressed the later ones are was not measured")
            measured, unmeasured = 0, -1
        unmeasured -= measured
        sections.append({"name": name, "virtualAddress": va, "virtualSize": vsize, "rawPointer": rptr, "rawSize": rsize,
                         "characteristics": flags, "executable": bool(flags & 0x20000000), "writable": bool(flags & 0x80000000),
                         "readable": bool(flags & 0x40000000), "code": bool(flags & 0x20),
                         "entropy": _entropy(mapped, rptr, measured)})

    def rva_to_offset(rva: int) -> int | None:
        for section in sections:
            start = section["virtualAddress"]
            span = max(section["virtualSize"], section["rawSize"])
            if start <= rva < start + span:
                delta = rva - start
                if delta < section["rawSize"]:
                    return section["rawPointer"] + delta
                return None
        if rva < (sections[0]["rawPointer"] if sections else mapped.size):
            return rva
        return None

    result = {"header": header, "directories": directories, "sections": sections, "limitations": limitations}
    if layout_only:
        return {**result, "rvaToOffset": rva_to_offset}
    past = next((s["name"] for s in sections if s["rawSize"] and s["rawPointer"] + s["rawSize"] > mapped.size), None)
    if past is not None:
        limitations.append(f"Section {past} runs past the file")
    budget = {"left": MAX_IMPORTS}
    result["imports"] = _pe_imports(mapped, directories, rva_to_offset, plus, limitations, budget)
    result["delayImports"] = _pe_delay_imports(mapped, directories, rva_to_offset, plus, limitations, budget)
    if not budget["left"]:
        limitations.append(f"The list of imports was read up to {MAX_IMPORTS} names; there are more")
    result["exports"] = _pe_exports(mapped, directories, rva_to_offset, limitations)
    result["debug"] = _pe_debug(mapped, directories, rva_to_offset, limitations)
    result["clr"] = _pe_clr(mapped, directories, rva_to_offset, limitations)
    result["resources"] = _pe_resources(mapped, directories, rva_to_offset, limitations)
    result["versionInfo"] = result["resources"].pop("versionInfo", None)
    result["signature"] = {"authenticodePresent": "security" in directories, "verified": False,
                           "note": "Presence of a WIN_CERTIFICATE directory only; the chain is not verified here"}
    result["mitigations"] = {"aslr": bool(dll_characteristics & 0x40), "highEntropyVa": bool(dll_characteristics & 0x20),
                             "dep": bool(dll_characteristics & 0x100), "controlFlowGuard": bool(dll_characteristics & 0x4000),
                             "safeSeh": "unknown" if "loadconfig" not in directories else _pe_safeseh(mapped, directories, rva_to_offset, plus),
                             "forceIntegrity": bool(dll_characteristics & 0x80), "relocations": "basereloc" in directories}
    result["rvaToOffset"] = rva_to_offset
    return result


def _entropy(mapped: Mapped, offset: int, length: int) -> float | None:
    if length <= 0:
        return None
    counts = [0] * 256
    block = mapped.read(offset, length)
    for value in block:
        counts[value] += 1
    import math
    total = float(length)
    return round(-sum((c / total) * math.log2(c / total) for c in counts if c), 3)


def _pe_imports(mapped, directories, rva_to_offset, plus, limitations, budget):
    entry = directories.get("import")
    if not entry:
        return []
    offset = rva_to_offset(entry["rva"])
    if offset is None:
        limitations.append("Import directory RVA maps to no raw section data")
        return []
    rows = []
    for index in range(4096):
        base = offset + index * 20
        if base + 20 > mapped.size:
            limitations.append("Import descriptor table runs past the file")
            break
        original_thunk, _, _, name_rva, first_thunk = struct.unpack("<IIIII", mapped.read(base, 20))
        if not (original_thunk or name_rva or first_thunk):
            break
        name_offset = rva_to_offset(name_rva)
        library = mapped.cstring(name_offset, 260) if name_offset is not None else f"<unmapped rva 0x{name_rva:x}>"
        functions = []
        thunk_rva = original_thunk or first_thunk
        thunk_offset = rva_to_offset(thunk_rva)
        width = 8 if plus else 4
        if thunk_offset is not None:
            for slot in range(65536):
                position = thunk_offset + slot * width
                if position + width > mapped.size:
                    break
                value = mapped.u64(position) if plus else mapped.u32(position)
                if not value or not budget["left"]:
                    break
                budget["left"] -= 1
                if value & (1 << (63 if plus else 31)):
                    functions.append({"ordinal": value & 0xffff})
                else:
                    hint_offset = rva_to_offset(value & 0x7fffffff)
                    if hint_offset is None:
                        functions.append({"name": f"<unmapped rva 0x{value:x}>"})
                    else:
                        functions.append({"name": mapped.cstring(hint_offset + 2, 512), "hint": mapped.u16(hint_offset)})
        rows.append({"library": library, "functions": functions, "count": len(functions), "byOrdinalOnly": bool(functions) and all("ordinal" in f for f in functions)})
    return rows


def _pe_delay_imports(mapped, directories, rva_to_offset, plus, limitations, budget):
    entry = directories.get("delayimport")
    if not entry:
        return []
    offset = rva_to_offset(entry["rva"])
    if offset is None:
        return []
    rows = []
    for index in range(512):
        base = offset + index * 32
        if base + 32 > mapped.size:
            break
        # Attributes, DLL name, module handle, address table, name table, bound table: the names are the fifth field.
        _attributes, name_rva, _, _, int_rva, _ = struct.unpack("<IIIIII", mapped.read(base, 24))
        if not name_rva:
            break
        name_offset = rva_to_offset(name_rva)
        library = mapped.cstring(name_offset, 260) if name_offset is not None else f"<unmapped rva 0x{name_rva:x}>"
        names = []
        thunk_offset = rva_to_offset(int_rva)
        width = 8 if plus else 4
        if thunk_offset is not None:
            for slot in range(4096):
                position = thunk_offset + slot * width
                if position + width > mapped.size:
                    break
                value = mapped.u64(position) if plus else mapped.u32(position)
                if not value or not budget["left"]:
                    break
                budget["left"] -= 1
                if value & (1 << (63 if plus else 31)):
                    names.append({"ordinal": value & 0xffff})
                else:
                    hint_offset = rva_to_offset(value & 0x7fffffff)
                    names.append({"name": mapped.cstring(hint_offset + 2, 512)} if hint_offset is not None else {"name": "<unmapped>"})
        rows.append({"library": library, "functions": names, "count": len(names)})
    return rows


def _pe_exports(mapped, directories, rva_to_offset, limitations):
    entry = directories.get("export")
    if not entry:
        return {"name": None, "functions": [], "count": 0}
    offset = rva_to_offset(entry["rva"])
    if offset is None or offset + 40 > mapped.size:
        limitations.append("Export directory RVA maps to no raw section data")
        return {"name": None, "functions": [], "count": 0}
    raw = mapped.read(offset, 40)
    name_rva, base, function_count, name_count, functions_rva, names_rva, ordinals_rva = struct.unpack("<IIIIIII", raw[12:40])
    name_offset = rva_to_offset(name_rva)
    module_name = mapped.cstring(name_offset, 260) if name_offset is not None else None
    functions_offset, names_offset, ordinals_offset = rva_to_offset(functions_rva), rva_to_offset(names_rva), rva_to_offset(ordinals_rva)
    names_by_index = {}
    if names_offset is not None and ordinals_offset is not None:
        for index in range(min(name_count, 65536)):
            if names_offset + index * 4 + 4 > mapped.size or ordinals_offset + index * 2 + 2 > mapped.size:
                break
            string_offset = rva_to_offset(mapped.u32(names_offset + index * 4))
            ordinal_index = mapped.u16(ordinals_offset + index * 2)
            names_by_index[ordinal_index] = mapped.cstring(string_offset, 1024) if string_offset is not None else "<unmapped>"
    functions = []
    export_start, export_end = entry["rva"], entry["rva"] + entry["size"]
    if functions_offset is not None:
        for index in range(min(function_count, 65536)):
            if functions_offset + index * 4 + 4 > mapped.size:
                break
            rva = mapped.u32(functions_offset + index * 4)
            if not rva:
                continue
            row = {"ordinal": base + index, "rva": rva, "name": names_by_index.get(index)}
            if export_start <= rva < export_end:
                forward_offset = rva_to_offset(rva)
                row["forwarder"] = mapped.cstring(forward_offset, 512) if forward_offset is not None else "<unmapped>"
            functions.append(row)
    return {"name": module_name, "functions": functions, "count": len(functions), "ordinalBase": base}


def _pe_debug(mapped, directories, rva_to_offset, limitations):
    entry = directories.get("debug")
    if not entry:
        return []
    offset = rva_to_offset(entry["rva"])
    if offset is None:
        return []
    rows = []
    for index in range(min(entry["size"] // 28, 32)):
        base = offset + index * 28
        if base + 28 > mapped.size:
            break
        kind, size, _, pointer = struct.unpack("<IIII", mapped.read(base + 12, 16))
        row = {"type": kind, "sizeOfData": size, "pointerToRawData": pointer}
        if kind == 2 and pointer + 24 <= mapped.size and mapped.read(pointer, 4) == b"RSDS":
            guid = mapped.read(pointer + 4, 16)
            row["codeview"] = {"signature": "RSDS", "guid": _guid(guid), "age": mapped.u32(pointer + 20), "pdbPath": mapped.cstring(pointer + 24, 1024)}
        elif kind == 20:
            row["kind"] = "repro"
        elif kind == 16:
            row["kind"] = "ex-dllcharacteristics"
        rows.append(row)
    return rows


def _guid(raw: bytes) -> str:
    a, b, c = struct.unpack("<IHH", raw[:8])
    return f"{a:08x}-{b:04x}-{c:04x}-{raw[8:10].hex()}-{raw[10:16].hex()}"


def _pe_clr(mapped, directories, rva_to_offset, limitations):
    entry = directories.get("clr")
    if not entry:
        return None
    offset = rva_to_offset(entry["rva"])
    if offset is None or offset + 72 > mapped.size:
        limitations.append("CLR header RVA maps to no raw section data")
        return {"present": True, "readable": False}
    raw = mapped.read(offset, 72)
    cb, major, minor, metadata_rva, metadata_size, flags, entry_token = struct.unpack("<IHHIIII", raw[:24])
    resources_rva, resources_size, strong_rva, strong_size = struct.unpack("<IIII", raw[24:40])
    flag_names = [label for bit, label in {1: "il-only", 2: "32bit-required", 4: "il-library", 8: "strong-name-signed",
                                           0x10: "native-entry-point", 0x10000: "track-debug-data", 0x20000: "32bit-preferred"}.items() if flags & bit]
    return {"present": True, "readable": True, "headerSize": cb, "runtimeVersion": f"{major}.{minor}", "metadataRva": metadata_rva,
            "metadataSize": metadata_size, "metadataOffset": rva_to_offset(metadata_rva), "flags": flags, "flagNames": flag_names,
            "entryPointToken": entry_token, "resourcesRva": resources_rva, "resourcesSize": resources_size,
            "strongNameSignature": bool(strong_size), "readyToRun": _pe_ready_to_run(mapped, raw, rva_to_offset)}


def _pe_ready_to_run(mapped, raw, rva_to_offset):
    managed_native_rva, managed_native_size = struct.unpack("<II", raw[56:64])
    if not managed_native_rva:
        return False
    offset = rva_to_offset(managed_native_rva)
    return offset is not None and offset + 4 <= mapped.size and mapped.read(offset, 4) == b"RTR\0"


def _pe_safeseh(mapped, directories, rva_to_offset, plus):
    offset = rva_to_offset(directories["loadconfig"]["rva"])
    if offset is None:
        return "unknown"
    try:
        size = mapped.u32(offset)
        position = offset + (0x60 if plus else 0x40)
        if size < (0x70 if plus else 0x48):
            return "unknown"
        handler_table = mapped.u64(position) if plus else mapped.u32(position)
        count = mapped.u64(position + (8 if plus else 4)) if plus else mapped.u32(position + 4)
        return bool(handler_table and count)
    except FormatError:
        return "unknown"


def _pe_resources(mapped, directories, rva_to_offset, limitations):
    entry = directories.get("resource")
    if not entry:
        return {"types": [], "entryCount": 0}
    root_offset = rva_to_offset(entry["rva"])
    if root_offset is None:
        limitations.append("Resource directory RVA maps to no raw section data")
        return {"types": [], "entryCount": 0}
    budget = {"entries": 0, "limit": 16384}
    tree = _resource_directory(mapped, root_offset, root_offset, rva_to_offset, 0, budget, limitations)
    types, version_info, manifest = [], None, None
    for type_node in tree:
        type_id = type_node.get("id")
        type_name = type_node.get("name") or RESOURCE_TYPES.get(type_id, f"type-{type_id}")
        names = type_node.get("children", [])
        total = sum(len(name.get("children", [])) or 1 for name in names)
        row = {"type": type_name, "typeId": type_id, "names": len(names), "items": total}
        if type_id == 16 and version_info is None:
            data = _first_data(names)
            if data:
                version_info = _parse_version_info(mapped, data, rva_to_offset, limitations)
        if type_id == 24 and manifest is None:
            data = _first_data(names)
            if data:
                offset = rva_to_offset(data["rva"])
                if offset is not None:
                    manifest = mapped.read(offset, min(data["size"], 64 * 1024)).decode("utf-8", "replace")
        if type_id == 14:
            row["iconGroups"] = [name.get("name") or name.get("id") for name in names][:64]
        types.append(row)
    result = {"types": types, "entryCount": budget["entries"], "versionInfo": version_info}
    if manifest:
        result["manifest"] = {"length": len(manifest), "requestedExecutionLevel": _manifest_level(manifest), "dpiAware": "dpiAware" in manifest, "text": manifest[:4000]}
    return result


def _first_data(names):
    for name in names:
        for lang in name.get("children", []) or [name]:
            if lang.get("data"):
                return lang["data"]
    return None


def _manifest_level(text: str):
    match = re.search(r'requestedExecutionLevel[^>]*level="([^"]+)"', text)
    return match.group(1) if match else None


def _resource_directory(mapped, offset, root, rva_to_offset, depth, budget, limitations):
    if offset + 16 > mapped.size or depth > 3:
        return []
    named, by_id = mapped.u16(offset + 12), mapped.u16(offset + 14)
    rows = []
    for index in range(named + by_id):
        if budget["entries"] >= budget["limit"]:
            limitations.append("Resource tree truncated at 16384 entries")
            break
        budget["entries"] += 1
        base = offset + 16 + index * 8
        if base + 8 > mapped.size:
            break
        name_field, data_field = struct.unpack("<II", mapped.read(base, 8))
        row = {}
        if name_field & 0x80000000:
            name_offset = root + (name_field & 0x7fffffff)
            if name_offset + 2 <= mapped.size:
                length = mapped.u16(name_offset)
                row["name"] = mapped.read(name_offset + 2, min(length * 2, 512)).decode("utf-16-le", "replace")
        else:
            row["id"] = name_field
        if data_field & 0x80000000:
            row["children"] = _resource_directory(mapped, root + (data_field & 0x7fffffff), root, rva_to_offset, depth + 1, budget, limitations)
        else:
            data_offset = root + data_field
            if data_offset + 16 <= mapped.size:
                rva, size, codepage = struct.unpack("<III", mapped.read(data_offset, 12))
                row["data"] = {"rva": rva, "size": size, "codepage": codepage, "offset": rva_to_offset(rva), "entryOffset": data_offset}
        rows.append(row)
    return rows


def _parse_version_info(mapped, data, rva_to_offset, limitations):
    offset = rva_to_offset(data["rva"])
    if offset is None or data["size"] < 40:
        return None
    raw = mapped.read(offset, min(data["size"], 64 * 1024))
    result = {"fixed": None, "strings": {}, "translations": []}

    def block(position, end):
        if position + 6 > end:
            return None, end
        length, value_length, kind = struct.unpack("<HHH", raw[position:position + 6])
        if length == 0:
            return None, end
        key_end = raw.find(b"\0\0", position + 6)
        while key_end >= 0 and (key_end - (position + 6)) % 2:
            key_end = raw.find(b"\0\0", key_end + 1)
        key = raw[position + 6:key_end].decode("utf-16-le", "replace") if key_end >= 0 else ""
        value_start = (key_end + 2 + 3) & ~3 if key_end >= 0 else position + 6
        return {"length": length, "valueLength": value_length, "type": kind, "key": key, "valueStart": value_start, "end": min(position + length, end)}, position + length

    top, _ = block(0, len(raw))
    if not top or top["key"] != "VS_VERSION_INFO":
        return None
    position = top["valueStart"]
    if top["valueLength"] >= 52 and position + 52 <= len(raw):
        fixed = struct.unpack("<13I", raw[position:position + 52])
        if fixed[0] == 0xFEEF04BD:
            result["fixed"] = {"fileVersion": f"{fixed[2] >> 16}.{fixed[2] & 0xffff}.{fixed[3] >> 16}.{fixed[3] & 0xffff}",
                               "productVersion": f"{fixed[4] >> 16}.{fixed[4] & 0xffff}.{fixed[5] >> 16}.{fixed[5] & 0xffff}",
                               "fileFlags": fixed[7], "fileOS": fixed[8], "fileType": fixed[9], "fileSubtype": fixed[10]}
        position = (position + top["valueLength"] + 3) & ~3
    while position < top["end"]:
        child, next_position = block(position, top["end"])
        if not child:
            break
        if child["key"] == "StringFileInfo":
            table_position = child["valueStart"]
            while table_position < child["end"]:
                table, next_table = block(table_position, child["end"])
                if not table:
                    break
                language = table["key"]
                entry_position = table["valueStart"]
                strings = {}
                while entry_position < table["end"]:
                    item, next_item = block(entry_position, table["end"])
                    if not item:
                        break
                    value_bytes = raw[item["valueStart"]:item["end"]]
                    strings[item["key"]] = value_bytes.decode("utf-16-le", "replace").split("\0", 1)[0]
                    entry_position = (next_item + 3) & ~3
                result["strings"][language] = strings
                table_position = (next_table + 3) & ~3
        elif child["key"] == "VarFileInfo":
            var_position = child["valueStart"]
            var, _ = block(var_position, child["end"])
            if var and var["key"] == "Translation":
                values = raw[var["valueStart"]:var["end"]]
                for index in range(0, len(values) - 3, 4):
                    lang, codepage = struct.unpack("<HH", values[index:index + 4])
                    result["translations"].append({"language": f"{lang:04x}", "codepage": f"{codepage:04x}"})
        position = (next_position + 3) & ~3
    flat = {}
    for strings in result["strings"].values():
        flat.update(strings)
    result["flat"] = flat
    return result


# ---------------------------------------------------------------- ELF

def parse_elf(mapped: Mapped) -> dict:
    if mapped.size < 64 or mapped.read(0, 4) != b"\x7fELF":
        raise FormatError("Not an ELF file")
    ident = mapped.read(0, 16)
    is64 = ident[4] == 2
    big = ident[5] == 2
    limitations = []
    e_type, e_machine = struct.unpack(">HH" if big else "<HH", mapped.read(16, 4))
    if is64:
        e_entry, e_phoff, e_shoff = struct.unpack(">QQQ" if big else "<QQQ", mapped.read(24, 24))
        e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack(">HHHHH" if big else "<HHHHH", mapped.read(54, 10))
    else:
        e_entry, e_phoff, e_shoff = struct.unpack(">III" if big else "<III", mapped.read(24, 12))
        e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack(">HHHHH" if big else "<HHHHH", mapped.read(42, 10))
    header = {"class": "elf64" if is64 else "elf32", "endian": "big" if big else "little", "osabi": ident[7],
              "type": {0: "none", 1: "relocatable", 2: "executable", 3: "shared-object", 4: "core"}.get(e_type, f"unknown({e_type})"),
              "machine": e_machine, "architecture": ELF_MACHINES.get(e_machine, "unknown"), "entry": e_entry}
    programs = []
    for index in range(min(e_phnum, 1024)):
        base = e_phoff + index * e_phentsize
        if base + e_phentsize > mapped.size:
            limitations.append("Program header table runs past the file")
            break
        if is64:
            p_type, p_flags, p_offset, p_vaddr, _, p_filesz, p_memsz, p_align = struct.unpack((">" if big else "<") + "IIQQQQQQ", mapped.read(base, 56))
        else:
            p_type, p_offset, p_vaddr, _, p_filesz, p_memsz, p_flags, p_align = struct.unpack((">" if big else "<") + "IIIIIIII", mapped.read(base, 32))
        programs.append({"type": {1: "load", 2: "dynamic", 3: "interp", 4: "note", 6: "phdr", 7: "tls", 0x6474e550: "gnu-eh-frame",
                                  0x6474e551: "gnu-stack", 0x6474e552: "gnu-relro", 0x6474e553: "gnu-property"}.get(p_type, f"0x{p_type:x}"),
                         "flags": p_flags, "offset": p_offset, "vaddr": p_vaddr, "fileSize": p_filesz, "memSize": p_memsz, "align": p_align})
    sections = []
    names_offset = None
    raw_sections = []
    for index in range(min(e_shnum, 4096)):
        base = e_shoff + index * e_shentsize
        if not e_shoff or base + e_shentsize > mapped.size:
            if e_shoff:
                limitations.append("Section header table runs past the file")
            break
        if is64:
            sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, sh_info, _, sh_entsize = struct.unpack((">" if big else "<") + "IIQQQQIIQQ", mapped.read(base, 64))
        else:
            sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, sh_info, _, sh_entsize = struct.unpack((">" if big else "<") + "IIIIIIIIII", mapped.read(base, 40))
        raw_sections.append((sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, sh_info, sh_entsize))
    if raw_sections and e_shstrndx < len(raw_sections):
        names_offset = raw_sections[e_shstrndx][4]
    for sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, sh_info, sh_entsize in raw_sections:
        name = mapped.cstring(names_offset + sh_name, 256) if names_offset is not None and names_offset + sh_name < mapped.size else f"#{sh_name}"
        sections.append({"name": name, "type": sh_type, "flags": sh_flags, "address": sh_addr, "offset": sh_offset, "size": sh_size,
                         "link": sh_link, "info": sh_info, "entrySize": sh_entsize, "executable": bool(sh_flags & 4), "writable": bool(sh_flags & 1)})
    interp = next((mapped.cstring(p["offset"], 256) for p in programs if p["type"] == "interp" and p["offset"] < mapped.size), None)
    dynamic = _elf_dynamic(mapped, sections, programs, is64, big)
    symbols = _elf_symbols(mapped, sections, is64, big, limitations)
    stack = next((p for p in programs if p["type"] == "gnu-stack"), None)
    relro = any(p["type"] == "gnu-relro" for p in programs)
    bind_now = "bind-now" in dynamic.get("flags", []) or "now" in dynamic.get("flags1", [])
    names = {s["name"] for s in symbols["sample"]}
    mitigations = {"nx": (stack["flags"] & 1) == 0 if stack else "unknown",
                   "pie": e_type == 3 and ("pie" in dynamic.get("flags1", []) or bool(interp)),
                   "relro": "full" if relro and bind_now else "partial" if relro else False,
                   "stackCanary": any(n.startswith("__stack_chk_fail") for n in symbols["all_names"]),
                   "fortify": any(n.endswith("_chk") and n.startswith("__") for n in symbols["all_names"]),
                   "stripped": not any(s["name"] == ".symtab" for s in sections)}
    return {"header": header, "programs": programs, "sections": sections, "interpreter": interp, "dynamic": dynamic,
            "symbols": {"count": symbols["count"], "sample": symbols["sample"], "functions": symbols["functions"]},
            "mitigations": mitigations, "limitations": limitations}


def _elf_dynamic(mapped, sections, programs, is64, big):
    dyn = next((s for s in sections if s["name"] == ".dynamic"), None)
    offset, size = (dyn["offset"], dyn["size"]) if dyn else next(((p["offset"], p["fileSize"]) for p in programs if p["type"] == "dynamic"), (None, 0))
    if offset is None:
        return {"needed": [], "flags": [], "flags1": []}
    strtab = next((s for s in sections if s["name"] == ".dynstr"), None)
    width = 16 if is64 else 8
    entries = []
    for index in range(min(size // width, 2048)):
        base = offset + index * width
        if base + width > mapped.size:
            break
        tag, value = struct.unpack((">" if big else "<") + ("qQ" if is64 else "iI"), mapped.read(base, width))
        if tag == 0:
            break
        entries.append((tag, value))

    def name(value):
        return mapped.cstring(strtab["offset"] + value, 512) if strtab and strtab["offset"] + value < mapped.size else f"<str {value}>"

    result = {"needed": [name(v) for t, v in entries if t == 1], "soname": next((name(v) for t, v in entries if t == 14), None),
              "rpath": next((name(v) for t, v in entries if t == 15), None), "runpath": next((name(v) for t, v in entries if t == 29), None),
              "flags": [], "flags1": []}
    for tag, value in entries:
        if tag == 30:
            result["flags"] = [label for bit, label in {1: "origin", 2: "symbolic", 4: "textrel", 8: "bind-now", 16: "static-tls"}.items() if value & bit]
        if tag == 0x6ffffffb:
            result["flags1"] = [label for bit, label in {1: "now", 2: "global", 8: "nodelete", 0x08000000: "pie"}.items() if value & bit]
    return result


def _elf_symbols(mapped, sections, is64, big, limitations):
    sample, functions, all_names, count = [], [], set(), 0
    for table_name, string_name in ((".symtab", ".strtab"), (".dynsym", ".dynstr")):
        table = next((s for s in sections if s["name"] == table_name), None)
        strings = next((s for s in sections if s["name"] == string_name), None)
        if not table or not strings or not table["entrySize"]:
            continue
        width = 24 if is64 else 16
        total = min(table["size"] // width, 200000)
        count += total
        for index in range(total):
            base = table["offset"] + index * width
            if base + width > mapped.size:
                limitations.append(f"{table_name} runs past the file")
                break
            if is64:
                st_name, st_info, _, st_shndx, st_value, st_size = struct.unpack((">" if big else "<") + "IBBHQQ", mapped.read(base, 24))
            else:
                st_name, st_value, st_size, st_info, _, st_shndx = struct.unpack((">" if big else "<") + "IIIBBH", mapped.read(base, 16))
            if not st_name:
                continue
            name = mapped.cstring(strings["offset"] + st_name, 512)
            all_names.add(name)
            kind = st_info & 0xf
            if kind == 2 and st_shndx and len(functions) < 2000:
                functions.append({"name": name, "address": st_value, "size": st_size, "table": table_name})
            if len(sample) < 200:
                sample.append({"name": name, "type": {0: "notype", 1: "object", 2: "func", 3: "section", 4: "file", 6: "tls"}.get(kind, str(kind)),
                               "bind": {0: "local", 1: "global", 2: "weak"}.get(st_info >> 4, str(st_info >> 4)), "address": st_value, "size": st_size})
    return {"count": count, "sample": sample, "functions": functions, "all_names": all_names}


# ---------------------------------------------------------------- Mach-O

def parse_macho(mapped: Mapped) -> dict:
    magic = mapped.read(0, 4)
    limitations = []
    if magic in {b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}:
        count = mapped.u32(4, big=True)
        slices = []
        for index in range(min(count, 16)):
            base = 8 + index * 20
            cputype, cpusubtype, offset, size, align = struct.unpack(">IIIII", mapped.read(base, 20))
            slices.append({"cpu": MACHO_CPUS.get(cputype, f"0x{cputype:x}"), "offset": offset, "size": size})
        first = _macho_slice(mapped, slices[0]["offset"], limitations) if slices else None
        return {"fat": True, "slices": slices, "first": first, "limitations": limitations}
    return {"fat": False, "slices": [], "first": _macho_slice(mapped, 0, limitations), "limitations": limitations}


def _macho_slice(mapped, start, limitations):
    magic = mapped.read(start, 4)
    big = magic in {b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf"}
    is64 = magic in {b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe"}
    fmt = ">" if big else "<"
    cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags = struct.unpack(fmt + "IIIIII", mapped.read(start + 4, 24))
    position = start + (32 if is64 else 28)
    segments, dylibs, info = [], [], {}
    for _ in range(min(ncmds, 512)):
        if position + 8 > mapped.size:
            limitations.append("Load commands run past the file")
            break
        cmd, cmdsize = struct.unpack(fmt + "II", mapped.read(position, 8))
        if cmdsize < 8:
            break
        if cmd in {0x1, 0x19}:
            name = mapped.read(position + 8, 16).rstrip(b"\0").decode("latin-1")
            if cmd == 0x19:
                vmaddr, vmsize, fileoff, filesize = struct.unpack(fmt + "QQQQ", mapped.read(position + 24, 32))
                nsects = struct.unpack(fmt + "I", mapped.read(position + 64, 4))[0]
            else:
                vmaddr, vmsize, fileoff, filesize = struct.unpack(fmt + "IIII", mapped.read(position + 24, 16))
                nsects = struct.unpack(fmt + "I", mapped.read(position + 48, 4))[0]
            sections = []
            sect_base = position + (72 if cmd == 0x19 else 56)
            for index in range(min(nsects, 256)):
                sect = sect_base + index * (80 if cmd == 0x19 else 68)
                if sect + 32 > mapped.size:
                    break
                sections.append({"name": mapped.read(sect, 16).rstrip(b"\0").decode("latin-1"), "segment": name})
            if start + fileoff + filesize > mapped.size and filetype in {2, 6, 8}:
                limitations.append(f"Segment {name} runs past the file")
            segments.append({"name": name, "vmaddr": vmaddr, "vmsize": vmsize, "fileOffset": fileoff, "fileSize": filesize, "sections": sections})
        elif cmd in {0xc, 0xd, 0x18, 0x1f, 0x80000018}:
            name_offset = struct.unpack(fmt + "I", mapped.read(position + 8, 4))[0]
            name = mapped.cstring(position + name_offset, 1024)
            (dylibs if cmd != 0xd else info.setdefault("id", [])).append(name)
        elif cmd == 0x1b:
            info["uuid"] = _guid(mapped.read(position + 8, 16))
        elif cmd == 0x1d:
            info["codeSignature"] = True
        elif cmd == 0x32:
            platform, minos, sdk = struct.unpack(fmt + "III", mapped.read(position + 8, 12))
            info["buildVersion"] = {"platform": {1: "macos", 2: "ios", 3: "tvos", 4: "watchos", 6: "maccatalyst", 7: "iossimulator"}.get(platform, str(platform)),
                                    "minOs": f"{minos >> 16}.{(minos >> 8) & 0xff}.{minos & 0xff}", "sdk": f"{sdk >> 16}.{(sdk >> 8) & 0xff}.{sdk & 0xff}"}
        elif cmd == 0x80000028:
            info["entryOffset"] = struct.unpack(fmt + "Q", mapped.read(position + 8, 8))[0]
        elif cmd == 0x1c:
            info["rpath"] = info.get("rpath", []) + [mapped.cstring(position + struct.unpack(fmt + "I", mapped.read(position + 8, 4))[0], 1024)]
        position += cmdsize
    return {"cpu": MACHO_CPUS.get(cputype, f"0x{cputype:x}"), "is64": is64, "fileType": {1: "object", 2: "execute", 6: "dylib", 7: "dylinker", 8: "bundle", 11: "dsym"}.get(filetype, str(filetype)),
            "flags": flags, "pie": bool(flags & 0x200000), "segments": segments, "dylibs": dylibs, **info}


def cut_off(parsed: dict) -> str | None:
    """Why a program was not read to its end: its own tables point past the last byte, as in a download that broke off."""
    return next((line for line in parsed.get("limitations") or [] if "past the file" in line or "table truncated" in line), None)


# ---------------------------------------------------------------- strings

SEARCH_PIECE, SEARCH_STEP = 4096, 2048


def _found_in(regex, text: str) -> bool:
    """Whether the pattern is in the text. A long run is searched in overlapping pieces: an ordinary pattern like
    \\w+@\\w+ takes four times as long for twice the text, and one block of base64 kept the search busy for minutes."""
    if len(text) <= SEARCH_PIECE:
        return regex.search(text) is not None
    for start in range(0, len(text) - SEARCH_STEP, SEARCH_STEP):
        end = start + SEARCH_PIECE
        match = regex.search(text, start, end)
        # A piece's end is not the end of the text, which "$" may have asked for, and "(?!" may ask about what follows it.
        if match and (end >= len(text) or match.end() < end and "(?!" not in regex.pattern or regex.match(text, match.start())):
            return True
    return False


def extract_strings(mapped: Mapped, *, min_length: int = 6, pattern: str | None = None, offset: int = 0, limit: int = 200,
                    encoding: str = "both", section_lookup=None, max_scan: int = 256 * 1024 * 1024) -> dict:
    """ASCII and UTF-16LE runs with file offsets; regex filter; stable paging over the scan order."""
    data = mapped.data if mapped.size <= max_scan else mapped.data[:max_scan]
    regex = re.compile(pattern) if pattern else None
    ascii_run = re.compile(rb"[\x20-\x7e]{%d,}" % min_length)
    utf16_run = re.compile(rb"(?:[\x20-\x7e]\x00){%d,}" % min_length)
    matches = []
    seen = 0
    truncated = in_pieces = False
    wanted = {"ascii": {"ascii"}, "utf16": {"utf16"}, "utf-16le": {"utf16"}, "utf-16": {"utf16"}, "both": {"ascii", "utf16"}}.get(str(encoding).lower(), {"ascii", "utf16"})
    for kind, finder in (("ascii", ascii_run), ("utf16", utf16_run)):
        if kind not in wanted:
            continue
        for match in finder.finditer(data):
            text = match.group(0).decode("ascii" if kind == "ascii" else "utf-16-le", "replace")
            in_pieces = in_pieces or bool(regex) and len(text) > SEARCH_PIECE
            if regex and not _found_in(regex, text):
                continue
            if seen < offset:
                seen += 1
                continue
            if len(matches) >= limit:
                truncated = True
                break
            row = {"offset": match.start(), "length": len(text), "encoding": kind, "text": text[:2000]}
            if section_lookup:
                row["section"] = section_lookup(match.start())
            matches.append(row)
            seen += 1
        if truncated:
            break
    limitations = [f"Texts longer than {SEARCH_PIECE} characters were searched in pieces: a match longer than {SEARCH_STEP} characters inside one can be missed"] if in_pieces else []
    return {"strings": matches, "offset": offset, "limit": limit, "nextOffset": offset + len(matches) if truncated else None, "limitations": limitations,
            "scannedBytes": len(data), "truncatedScan": mapped.size > max_scan, "untrustedContent": True}


def section_lookup_for(parsed: dict | None, kind: str):
    if not parsed:
        return None
    if kind == "pe":
        rows = [(s["rawPointer"], s["rawPointer"] + s["rawSize"], s["name"]) for s in parsed["sections"] if s["rawSize"]]
    elif kind == "elf":
        rows = [(s["offset"], s["offset"] + s["size"], s["name"]) for s in parsed["sections"] if s["size"] and s["type"] != 8]
    else:
        return None
    rows.sort()

    def lookup(position):
        for start, end, name in rows:
            if start <= position < end:
                return name
        return None
    return lookup


# ---------------------------------------------------------------- Go and Rust build metadata

def go_buildinfo(mapped: Mapped) -> dict | None:
    """Embedded Go build info (Go 1.18+ varint layout, older pointer layout falls back to a version string search)."""
    # The block starts at a multiple of 16 and goes on with the pointer size. A program that only looks for such blocks holds the same words elsewhere.
    position = next((m.start() for m in re.finditer(re.escape(GO_BUILDINFO_MAGIC) + rb"[\x04\x08]", mapped.data) if m.start() % 16 == 0), -1)
    if position < 0:
        version = re.search(rb"go1\.\d+(?:\.\d+)?(?:rc\d+|beta\d+)?", mapped.data[:64 * 1024 * 1024])
        return {"version": version.group(0).decode(), "modules": None, "layout": "version-string-only", "limitations": ["No Go buildinfo block; version is a loose string match"]} if version else None
    ptr_size = mapped.u8(position + 14)
    flags = mapped.u8(position + 15)
    if flags & 0x2:
        cursor = position + 32
        version, cursor = _go_varint_string(mapped, cursor)
        modinfo, cursor = _go_varint_string(mapped, cursor)
        layout = "varint"
    else:
        return {"version": None, "modules": None, "layout": "pointer", "pointerSize": ptr_size, "limitations": ["Pre-Go 1.18 pointer layout; module data is not followed here"]}
    if modinfo and len(modinfo) >= 33 and modinfo[:16] == GO_MOD_SENTINEL and modinfo[-16:] == GO_MOD_SENTINEL:
        modinfo = modinfo[16:-16]
    modules = {"path": None, "main": None, "deps": [], "replacements": [], "build": {}}
    for line in modinfo.decode("utf-8", "replace").splitlines():
        parts = line.split("\t")
        if parts[0] == "path" and len(parts) > 1:
            modules["path"] = parts[1]
        elif parts[0] == "mod" and len(parts) > 2:
            modules["main"] = {"name": parts[1], "version": parts[2], "sum": parts[3] if len(parts) > 3 else None}
        elif parts[0] == "dep" and len(parts) > 2:
            modules["deps"].append({"name": parts[1], "version": parts[2], "sum": parts[3] if len(parts) > 3 else None})
        elif parts[0] == "=>" and len(parts) > 2 and modules["deps"]:
            modules["replacements"].append({"for": modules["deps"][-1]["name"], "name": parts[1], "version": parts[2]})
        elif parts[0] == "build" and len(parts) > 1 and "=" in parts[1]:
            key, value = parts[1].split("=", 1)
            modules["build"][key] = value
    return {"version": version.decode("utf-8", "replace") if version else None, "modules": modules, "layout": layout, "offset": position, "limitations": []}


def _go_varint_string(mapped, cursor):
    length, shift = 0, 0
    while True:
        byte = mapped.u8(cursor)
        cursor += 1
        length |= (byte & 0x7f) << shift
        if not byte & 0x80:
            break
        shift += 7
        if shift > 63:
            raise FormatError("Malformed Go varint")
    if length > 16 * 1024 * 1024:
        raise FormatError("Go buildinfo string exceeds 16 MiB")
    return mapped.read(cursor, length), cursor + length


def rust_audit_info(mapped: Mapped, parsed: dict | None, kind: str) -> dict | None:
    """cargo-auditable dependency list from the .dep-v0 section (zlib JSON)."""
    if not parsed:
        return None
    sections = parsed.get("sections") if isinstance(parsed, dict) else None
    if not sections:
        return None  # Mach-O slices keep their sections per segment; cargo-auditable lookup is PE/ELF only here
    section = next((s for s in sections if s.get("name") in {".dep-v0", "dep-v0", "__dep_v0"}), None)
    if not section:
        return None
    offset = section["rawPointer"] if kind == "pe" else section["offset"]
    size = section["rawSize"] if kind == "pe" else section["size"]
    try:
        if size > 16 * 1024 * 1024:
            raise FormatError("dep-v0 section over 16 MiB")
        decompressor = zlib.decompressobj()
        raw = decompressor.decompress(mapped.read(offset, size), 16 * 1024 * 1024)
        if decompressor.unconsumed_tail:
            raise FormatError("dep-v0 payload decompresses past 16 MiB")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise FormatError("dep-v0 payload is not a JSON object")
    except (zlib.error, ValueError, FormatError) as error:
        return {"packages": [], "limitations": [f"dep-v0 section is unreadable: {error}"]}
    packages = payload.get("packages") or []
    rows = [{"name": p.get("name"), "version": p.get("version"), "source": p.get("source"), "kind": p.get("kind", "runtime"),
             "root": bool(p.get("root")), "dependencies": p.get("dependencies", [])} for p in packages]
    return {"packages": rows, "count": len(rows), "section": {"offset": offset, "size": size}, "limitations": []}


# ---------------------------------------------------------------- archives

def inventory_zip(path: Path, *, offset: int = 0, limit: int = 500, pattern: str | None = None, hash_entries: bool = False, hash_limit: int = 8 * 1024 * 1024) -> dict:
    regex = re.compile(pattern) if pattern else None
    rows, total, compressed, by_extension, nested = [], 0, 0, {}, []
    markers = {}
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        count = len(infos)
        for info in infos:
            total += info.file_size
            compressed += info.compress_size
            name = info.filename
            ext = Path(name).suffix.lower()
            if not info.is_dir():
                by_extension[ext or "<none>"] = by_extension.get(ext or "<none>", 0) + 1
            if ext in ZIP_KINDS or ext in {".so", ".dll", ".dylib", ".dex", ".jar", ".apk", ".node", ".asar"}:
                if len(nested) < 200:
                    nested.append(name)
            if name in {"AndroidManifest.xml", "classes.dex", "META-INF/MANIFEST.MF", "package.json", "manifest.json", "neyvia-mod.json", "mod.conf", "modinfo.json", "fabric.mod.json", "mcmod.info", "META-INF/mods.toml"} or name.endswith(".nuspec") or name.startswith("Payload/"):
                markers[name] = True
        selected = [info for info in infos if not regex or regex.search(info.filename)]
        for info in selected[offset:offset + limit]:
            row = {"path": info.filename, "bytes": info.file_size, "compressed": info.compress_size, "crc32": f"{info.CRC:08x}",
                   "method": {0: "store", 8: "deflate", 12: "bzip2", 14: "lzma", 93: "zstd", 99: "aes"}.get(info.compress_type, str(info.compress_type)),
                   "directory": info.is_dir(), "encrypted": bool(info.flag_bits & 1),
                   "ratio": round(info.file_size / info.compress_size, 1) if info.compress_size and info.file_size else None}
            if hash_entries and not info.is_dir() and not (info.flag_bits & 1) and info.file_size <= hash_limit:
                digest, seen = hashlib.sha256(), 0
                with archive.open(info) as stream:
                    for block in iter(lambda: stream.read(min(HASH_CHUNK, hash_limit + 1 - seen)), b""):
                        seen += len(block)
                        if seen > hash_limit:
                            break
                        digest.update(block)
                if seen > hash_limit:
                    row["sha256"] = None
                    row["warning"] = "decompressed size exceeds the declared size and the hash budget"
                else:
                    row["sha256"] = digest.hexdigest()
            rows.append(row)
        manifest = None
        if "META-INF/MANIFEST.MF" in markers:
            with archive.open("META-INF/MANIFEST.MF") as stream:
                manifest = _jar_manifest(stream.read(256 * 1024).decode("utf-8", "replace"))
        bombs = [info.filename for info in infos if info.compress_size and info.file_size / info.compress_size > 1000 and info.file_size > 10 * 1024 * 1024][:20]
    return {"entries": rows, "count": count, "offset": offset, "limit": limit, "nextOffset": offset + limit if offset + limit < len(selected) else None,
            "matched": len(selected), "totalBytes": total, "compressedBytes": compressed, "byExtension": dict(sorted(by_extension.items(), key=lambda kv: -kv[1])[:40]),
            "nestedBinaries": nested, "markers": sorted(markers), "jarManifest": manifest, "suspiciousRatios": bombs}


def _jar_manifest(text: str) -> dict:
    rows = {}
    for line in text.splitlines():
        if ":" in line and not line.startswith(" "):
            key, value = line.split(":", 1)
            rows[key.strip()] = value.strip()
    return {key: rows[key] for key in ("Manifest-Version", "Main-Class", "Implementation-Title", "Implementation-Version", "Created-By", "Multi-Release", "Class-Path") if key in rows}


def inventory_tar(path: Path, *, offset: int = 0, limit: int = 500, pattern: str | None = None) -> dict:
    regex = re.compile(pattern) if pattern else None
    rows, total, count = [], 0, 0
    unity_assets = {}
    with tarfile.open(path, "r:*") as archive:
        members = []
        for member in archive:
            count += 1
            total += member.size
            members.append(member)
            if count >= 200000:
                break
            parts = member.name.split("/")
            if len(parts) == 2 and parts[1] == "pathname" and member.isfile():
                unity_assets[parts[0]] = archive.extractfile(member).read(4096).decode("utf-8", "replace").splitlines()[0]
        selected = [m for m in members if not regex or regex.search(m.name)]
        for member in selected[offset:offset + limit]:
            rows.append({"path": member.name, "bytes": member.size, "type": "dir" if member.isdir() else "link" if member.issym() or member.islnk() else "file", "mode": oct(member.mode)})
    result = {"entries": rows, "count": count, "offset": offset, "limit": limit, "nextOffset": offset + limit if offset + limit < len(selected) else None,
              "matched": len(selected), "totalBytes": total}
    if unity_assets:
        result["unityPackage"] = {"assetCount": len(unity_assets), "assets": [{"guid": guid, "path": name} for guid, name in sorted(unity_assets.items(), key=lambda kv: kv[1])[:500]]}
    return result


# ---------------------------------------------------------------- ASAR

def asar_header(path: Path) -> dict:
    with Path(path).open("rb") as stream:
        raw = stream.read(16)
        if len(raw) < 16 or struct.unpack("<I", raw[:4])[0] != 4:
            raise FormatError("Not an ASAR archive (bad pickle header)")
        header_len = struct.unpack("<I", raw[12:16])[0]
        if header_len > 256 * 1024 * 1024:
            raise FormatError("ASAR header exceeds 256 MiB")
        header = json.loads(stream.read(header_len).decode("utf-8"))
    base = 16 + header_len
    base = (base + 3) & ~3
    return {"header": header, "base": base}


def asar_files(header: dict) -> list[dict]:
    rows = []

    def walk(node, prefix):
        for name, child in (node.get("files") or {}).items():
            logical = f"{prefix}/{name}" if prefix else name
            if "files" in child:
                walk(child, logical)
            else:
                row = {"path": logical, "bytes": int(child.get("size", 0)), "unpacked": bool(child.get("unpacked")), "offset": int(child["offset"]) if "offset" in child else None,
                       "executable": bool(child.get("executable")), "link": child.get("link")}
                if child.get("integrity"):
                    row["integrity"] = {"algorithm": child["integrity"].get("algorithm"), "hash": child["integrity"].get("hash")}
                rows.append(row)
    walk(header, "")
    return rows


def asar_read_unpacked(path: Path, logical: str, *, max_bytes: int = 32 * 1024 * 1024) -> bytes:
    """Read an ``unpacked`` ASAR entry from <app.asar>.unpacked, refusing paths that leave that folder, links, and oversize files."""
    parts = logical.split("/")
    if not parts or any(part in {"", ".", ".."} for part in parts) or ":" in logical or "\\" in logical:
        raise FormatError(f"{logical} is not a plain relative ASAR path")
    root = Path(str(path) + ".unpacked").resolve()
    unpacked = root / PurePosixPath(logical)
    if unpacked.is_symlink() or any((root / PurePosixPath(*parts[:i])).is_symlink() for i in range(1, len(parts))):
        raise FormatError(f"{logical} goes through a link in the .unpacked folder")
    try:
        unpacked.resolve().relative_to(root)
    except ValueError:
        raise FormatError(f"{logical} resolves outside {root}")
    if not unpacked.is_file():
        raise FileNotFoundError(f"{logical} is missing from {root}")
    if unpacked.stat().st_size > max_bytes:
        raise FormatError(f"{logical} exceeds the {max_bytes} byte read budget")
    with unpacked.open("rb") as stream:
        return stream.read(max_bytes)


def asar_read(path: Path, logical: str, *, max_bytes: int = 32 * 1024 * 1024) -> bytes:
    parsed = asar_header(path)
    node = parsed["header"]
    for part in logical.split("/"):
        node = (node.get("files") or {}).get(part)
        if node is None:
            raise FileNotFoundError(f"{logical} is not in the ASAR")
    if "files" in node:
        raise IsADirectoryError(logical)
    if node.get("unpacked"):
        return asar_read_unpacked(path, logical, max_bytes=max_bytes)
    size = int(node.get("size", 0))
    if size > max_bytes:
        raise FormatError(f"{logical} exceeds the {max_bytes} byte read budget")
    with Path(path).open("rb") as stream:
        stream.seek(parsed["base"] + int(node["offset"]))
        return stream.read(size)


# ---------------------------------------------------------------- SQLite

def inspect_sqlite(path: Path, *, table: str | None = None, columns: list[str] | None = None, limit: int = 20, schema_scope: str = "database") -> dict:
    """Read-only schema inventory and a bounded row sample. The database is never written.

    A closed database in WAL mode is opened as immutable: with mode=ro alone SQLite puts new -shm and -wal files beside it.
    With a -wal file there, recent changes stand in that file and an app may have the database open, so both are read as
    SQLite does it."""
    uri = database_address(Path(path).resolve())
    sibling_wal = Path(str(path) + "-wal")
    with Path(path).open("rb") as stream:
        wal_mode = stream.read(20)[18:] == b"\x02\x02"
    wal_present = sibling_wal.exists()
    if wal_mode and not wal_present:
        uri += "&immutable=1"
    connection = sqlite3.connect(uri, uri=True, timeout=2)
    try:
        connection.row_factory = sqlite3.Row
        objects = connection.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name").fetchall()
        tables = []
        for row in objects:
            if row["type"] != "table":
                continue
            if schema_scope == "table" and table and row["name"] != table:
                continue
            columns_rows = connection.execute(f'PRAGMA table_info("{row["name"].replace(chr(34), chr(34) * 2)}")').fetchall()
            tables.append({"name": row["name"], "columns": [{"name": c["name"], "type": c["type"], "notNull": bool(c["notnull"]), "primaryKey": bool(c["pk"]), "default": c["dflt_value"]} for c in columns_rows],
                           "sql": row["sql"], "withoutRowid": bool(row["sql"] and "WITHOUT ROWID" in row["sql"].upper())})
        indexes = [{"name": r["name"], "table": r["tbl_name"], "sql": r["sql"]} for r in objects if r["type"] == "index"]
        views = [{"name": r["name"], "sql": r["sql"]} for r in objects if r["type"] == "view"]
        triggers = [{"name": r["name"], "table": r["tbl_name"], "sql": r["sql"]} for r in objects if r["type"] == "trigger"]
        pragmas = {}
        for name in ("user_version", "application_id", "page_size", "page_count", "journal_mode", "encoding", "schema_version"):
            try:
                pragmas[name] = connection.execute(f"PRAGMA {name}").fetchone()[0]
            except sqlite3.DatabaseError:
                pragmas[name] = None
        sample = None
        if table:
            names = {t["name"] for t in tables} | {r["name"] for r in objects if r["type"] == "table"}
            if table not in names:
                raise ValueError(f"Table {table!r} is not an ordinary table in this database")
            quoted = '"' + table.replace('"', '""') + '"'
            known = {c["name"] for t in tables if t["name"] == table for c in t["columns"]}
            if columns:
                unknown = [c for c in columns if c not in known]
                if unknown:
                    raise ValueError(f"Unknown columns: {unknown}")
                select = ", ".join('"' + c.replace('"', '""') + '"' for c in columns)
            else:
                select = "*"
            limit = max(1, min(int(limit), 500))
            cursor = connection.execute(f"SELECT {select} FROM {quoted} LIMIT ?", (limit + 1,))
            fetched = cursor.fetchall()
            rows = [[_sqlite_value(v) for v in r] for r in fetched[:limit]]
            sample = {"table": table, "columns": [d[0] for d in cursor.description], "rows": rows, "truncated": len(fetched) > limit, "orderUnspecified": True}
        return {"tables": tables, "indexes": indexes, "views": views, "triggers": triggers, "pragmas": pragmas, "sample": sample,
                "walPresent": wal_present, "limitations": ["Row order is unspecified", "A live database may change between reads"] + ([
                    "A -wal file stands beside the database: recent changes were read from it, and SQLite may have added its -shm index file there"] if wal_present else [])}
    finally:
        connection.close()


def _sqlite_value(value):
    if isinstance(value, bytes):
        return {"blob": True, "bytes": len(value), "sha256": hashlib.sha256(value).hexdigest(), "head": value[:32].hex()}
    if isinstance(value, str) and len(value) > 2000:
        return value[:2000] + "…"
    return value

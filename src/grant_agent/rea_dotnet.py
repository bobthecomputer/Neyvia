"""Execution-free .NET (ECMA-335) metadata and IL reader: assembly identity, types, members, signatures, calls, string literals, P/Invokes.

Nothing is loaded into a runtime: the PE is mapped read-only, the #~ tables are decoded by
their declared schema, and method bodies are walked only to list the tokens they reference.
Tokens are build-local: match them across builds by name and signature, never by number.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

from .rea_formats import FormatError, Mapped, parse_pe

TABLE_NAMES = {0x00: "Module", 0x01: "TypeRef", 0x02: "TypeDef", 0x03: "FieldPtr", 0x04: "Field", 0x05: "MethodPtr", 0x06: "MethodDef",
               0x07: "ParamPtr", 0x08: "Param", 0x09: "InterfaceImpl", 0x0A: "MemberRef", 0x0B: "Constant", 0x0C: "CustomAttribute",
               0x0D: "FieldMarshal", 0x0E: "DeclSecurity", 0x0F: "ClassLayout", 0x10: "FieldLayout", 0x11: "StandAloneSig", 0x12: "EventMap",
               0x13: "EventPtr", 0x14: "Event", 0x15: "PropertyMap", 0x16: "PropertyPtr", 0x17: "Property", 0x18: "MethodSemantics",
               0x19: "MethodImpl", 0x1A: "ModuleRef", 0x1B: "TypeSpec", 0x1C: "ImplMap", 0x1D: "FieldRVA", 0x1E: "EncLog", 0x1F: "EncMap",
               0x20: "Assembly", 0x21: "AssemblyProcessor", 0x22: "AssemblyOS", 0x23: "AssemblyRef", 0x24: "AssemblyRefProcessor",
               0x25: "AssemblyRefOS", 0x26: "File", 0x27: "ExportedType", 0x28: "ManifestResource", 0x29: "NestedClass", 0x2A: "GenericParam",
               0x2B: "MethodSpec", 0x2C: "GenericParamConstraint", 0x30: "Document", 0x31: "MethodDebugInformation", 0x32: "LocalScope",
               0x33: "LocalVariable", 0x34: "LocalConstant", 0x35: "ImportScope", 0x36: "StateMachineMethod", 0x37: "CustomDebugInformation"}
TABLE_IDS = {name: number for number, name in TABLE_NAMES.items()}
CODED = {
    "TypeDefOrRef": (2, ["TypeDef", "TypeRef", "TypeSpec"]),
    "HasConstant": (2, ["Field", "Param", "Property"]),
    "HasCustomAttribute": (5, ["MethodDef", "Field", "TypeRef", "TypeDef", "Param", "InterfaceImpl", "MemberRef", "Module", "DeclSecurity", "Property",
                               "Event", "StandAloneSig", "ModuleRef", "TypeSpec", "Assembly", "AssemblyRef", "File", "ExportedType", "ManifestResource",
                               "GenericParam", "GenericParamConstraint", "MethodSpec"]),
    "HasFieldMarshal": (1, ["Field", "Param"]),
    "HasDeclSecurity": (2, ["TypeDef", "MethodDef", "Assembly"]),
    "MemberRefParent": (3, ["TypeDef", "TypeRef", "ModuleRef", "MethodDef", "TypeSpec"]),
    "HasSemantics": (1, ["Event", "Property"]),
    "MethodDefOrRef": (1, ["MethodDef", "MemberRef"]),
    "MemberForwarded": (1, ["Field", "MethodDef"]),
    "Implementation": (2, ["File", "AssemblyRef", "ExportedType"]),
    "CustomAttributeType": (3, [None, None, "MethodDef", "MemberRef", None]),
    "ResolutionScope": (2, ["Module", "ModuleRef", "AssemblyRef", "TypeRef"]),
    "TypeOrMethodDef": (1, ["TypeDef", "MethodDef"]),
    "HasCustomDebugInformation": (5, ["MethodDef", "Field", "TypeRef", "TypeDef", "Param", "InterfaceImpl", "MemberRef", "Module", "DeclSecurity",
                                      "Property", "Event", "StandAloneSig", "ModuleRef", "TypeSpec", "Assembly", "AssemblyRef", "File", "ExportedType",
                                      "ManifestResource", "GenericParam", "GenericParamConstraint", "MethodSpec", "Document", "LocalScope",
                                      "LocalVariable", "LocalConstant", "ImportScope"]),
}
SCHEMAS = {
    "Module": [("Generation", "u2"), ("Name", "S"), ("Mvid", "G"), ("EncId", "G"), ("EncBaseId", "G")],
    "TypeRef": [("ResolutionScope", "C:ResolutionScope"), ("Name", "S"), ("Namespace", "S")],
    "TypeDef": [("Flags", "u4"), ("Name", "S"), ("Namespace", "S"), ("Extends", "C:TypeDefOrRef"), ("FieldList", "T:Field"), ("MethodList", "T:MethodDef")],
    "FieldPtr": [("Field", "T:Field")],
    "Field": [("Flags", "u2"), ("Name", "S"), ("Signature", "B")],
    "MethodPtr": [("Method", "T:MethodDef")],
    "MethodDef": [("RVA", "u4"), ("ImplFlags", "u2"), ("Flags", "u2"), ("Name", "S"), ("Signature", "B"), ("ParamList", "T:Param")],
    "ParamPtr": [("Param", "T:Param")],
    "Param": [("Flags", "u2"), ("Sequence", "u2"), ("Name", "S")],
    "InterfaceImpl": [("Class", "T:TypeDef"), ("Interface", "C:TypeDefOrRef")],
    "MemberRef": [("Class", "C:MemberRefParent"), ("Name", "S"), ("Signature", "B")],
    "Constant": [("Type", "u2"), ("Parent", "C:HasConstant"), ("Value", "B")],
    "CustomAttribute": [("Parent", "C:HasCustomAttribute"), ("Type", "C:CustomAttributeType"), ("Value", "B")],
    "FieldMarshal": [("Parent", "C:HasFieldMarshal"), ("NativeType", "B")],
    "DeclSecurity": [("Action", "u2"), ("Parent", "C:HasDeclSecurity"), ("PermissionSet", "B")],
    "ClassLayout": [("PackingSize", "u2"), ("ClassSize", "u4"), ("Parent", "T:TypeDef")],
    "FieldLayout": [("Offset", "u4"), ("Field", "T:Field")],
    "StandAloneSig": [("Signature", "B")],
    "EventMap": [("Parent", "T:TypeDef"), ("EventList", "T:Event")],
    "EventPtr": [("Event", "T:Event")],
    "Event": [("EventFlags", "u2"), ("Name", "S"), ("EventType", "C:TypeDefOrRef")],
    "PropertyMap": [("Parent", "T:TypeDef"), ("PropertyList", "T:Property")],
    "PropertyPtr": [("Property", "T:Property")],
    "Property": [("Flags", "u2"), ("Name", "S"), ("Type", "B")],
    "MethodSemantics": [("Semantics", "u2"), ("Method", "T:MethodDef"), ("Association", "C:HasSemantics")],
    "MethodImpl": [("Class", "T:TypeDef"), ("MethodBody", "C:MethodDefOrRef"), ("MethodDeclaration", "C:MethodDefOrRef")],
    "ModuleRef": [("Name", "S")],
    "TypeSpec": [("Signature", "B")],
    "ImplMap": [("MappingFlags", "u2"), ("MemberForwarded", "C:MemberForwarded"), ("ImportName", "S"), ("ImportScope", "T:ModuleRef")],
    "FieldRVA": [("RVA", "u4"), ("Field", "T:Field")],
    "EncLog": [("Token", "u4"), ("FuncCode", "u4")],
    "EncMap": [("Token", "u4")],
    "Assembly": [("HashAlgId", "u4"), ("Major", "u2"), ("Minor", "u2"), ("Build", "u2"), ("Revision", "u2"), ("Flags", "u4"), ("PublicKey", "B"), ("Name", "S"), ("Culture", "S")],
    "AssemblyProcessor": [("Processor", "u4")],
    "AssemblyOS": [("OSPlatformId", "u4"), ("OSMajor", "u4"), ("OSMinor", "u4")],
    "AssemblyRef": [("Major", "u2"), ("Minor", "u2"), ("Build", "u2"), ("Revision", "u2"), ("Flags", "u4"), ("PublicKeyOrToken", "B"), ("Name", "S"), ("Culture", "S"), ("HashValue", "B")],
    "AssemblyRefProcessor": [("Processor", "u4"), ("AssemblyRef", "T:AssemblyRef")],
    "AssemblyRefOS": [("OSPlatformId", "u4"), ("OSMajor", "u4"), ("OSMinor", "u4"), ("AssemblyRef", "T:AssemblyRef")],
    "File": [("Flags", "u4"), ("Name", "S"), ("HashValue", "B")],
    "ExportedType": [("Flags", "u4"), ("TypeDefId", "u4"), ("Name", "S"), ("Namespace", "S"), ("Implementation", "C:Implementation")],
    "ManifestResource": [("Offset", "u4"), ("Flags", "u4"), ("Name", "S"), ("Implementation", "C:Implementation")],
    "NestedClass": [("Nested", "T:TypeDef"), ("Enclosing", "T:TypeDef")],
    "GenericParam": [("Number", "u2"), ("Flags", "u2"), ("Owner", "C:TypeOrMethodDef"), ("Name", "S")],
    "MethodSpec": [("Method", "C:MethodDefOrRef"), ("Instantiation", "B")],
    "GenericParamConstraint": [("Owner", "T:GenericParam"), ("Constraint", "C:TypeDefOrRef")],
    "Document": [("Name", "B"), ("HashAlgorithm", "G"), ("Hash", "B"), ("Language", "G")],
    "MethodDebugInformation": [("Document", "T:Document"), ("SequencePoints", "B")],
    "LocalScope": [("Method", "T:MethodDef"), ("ImportScope", "T:ImportScope"), ("VariableList", "T:LocalVariable"), ("ConstantList", "T:LocalConstant"), ("StartOffset", "u4"), ("Length", "u4")],
    "LocalVariable": [("Attributes", "u2"), ("Index", "u2"), ("Name", "S")],
    "LocalConstant": [("Name", "S"), ("Signature", "B")],
    "ImportScope": [("Parent", "T:ImportScope"), ("Imports", "B")],
    "StateMachineMethod": [("MoveNextMethod", "T:MethodDef"), ("KickoffMethod", "T:MethodDef")],
    "CustomDebugInformation": [("Parent", "C:HasCustomDebugInformation"), ("Kind", "G"), ("Value", "B")],
}
ELEMENT_NAMES = {0x01: "void", 0x02: "bool", 0x03: "char", 0x04: "sbyte", 0x05: "byte", 0x06: "short", 0x07: "ushort", 0x08: "int", 0x09: "uint",
                 0x0a: "long", 0x0b: "ulong", 0x0c: "float", 0x0d: "double", 0x0e: "string", 0x16: "TypedReference", 0x18: "IntPtr", 0x19: "UIntPtr", 0x1c: "object"}
TYPE_ATTRIBUTE_VISIBILITY = {0: "private", 1: "public", 2: "nested-public", 3: "nested-private", 4: "nested-family", 5: "nested-assembly", 6: "nested-family-and-assembly", 7: "nested-family-or-assembly"}
METHOD_ACCESS = {0: "compiler-controlled", 1: "private", 2: "family-and-assembly", 3: "assembly", 4: "family", 5: "family-or-assembly", 6: "public"}
FIELD_ACCESS = METHOD_ACCESS
# IL operand kinds for single-byte opcodes: b=int8, i=int32, l=int64, f=float32, d=float64, t=token, s=switch; everything else has no operand.
IL_OPERANDS = {**{op: "b" for op in (0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x1F, 0xDE)}, **{op: "b" for op in range(0x2B, 0x38)},
               **{op: "i" for op in (0x20, 0xDD)}, **{op: "i" for op in range(0x38, 0x45)}, 0x21: "l", 0x22: "f", 0x23: "d", 0x45: "s",
               **{op: "t" for op in (0x27, 0x28, 0x29, 0x6F, 0x70, 0x71, 0x72, 0x73, 0x74, 0x75, 0x79, 0x7B, 0x7C, 0x7D, 0x7E, 0x7F, 0x80, 0x81, 0x8C, 0x8D, 0x8F, 0xA3, 0xA4, 0xA5, 0xC2, 0xC6, 0xD0)}}
IL_OPERANDS_FE = {**{op: "t" for op in (0x06, 0x07, 0x15, 0x16, 0x1C)}, **{op: "h" for op in (0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E)}, 0x12: "u", 0x19: "u"}
IL_NAMES = {0x27: "jmp", 0x28: "call", 0x29: "calli", 0x6F: "callvirt", 0x72: "ldstr", 0x73: "newobj", 0x74: "castclass", 0x75: "isinst", 0x79: "unbox",
            0x7B: "ldfld", 0x7C: "ldflda", 0x7D: "stfld", 0x7E: "ldsfld", 0x7F: "ldsflda", 0x80: "stsfld", 0x8C: "box", 0x8D: "newarr", 0xA5: "unbox.any",
            0xD0: "ldtoken", 0x70: "cpobj", 0x71: "ldobj", 0x81: "stobj", 0x8F: "ldelema", 0xA3: "ldelem", 0xA4: "stelem", 0xC2: "refanyval", 0xC6: "mkrefany",
            0xFE06: "ldftn", 0xFE07: "ldvirtftn", 0xFE15: "initobj", 0xFE16: "constrained.", 0xFE1C: "sizeof"}
CALL_OPCODES = {0x28, 0x6F, 0x73, 0x27, 0xFE06, 0xFE07}


def _compressed_uint(blob: bytes, position: int) -> tuple[int, int]:
    first = blob[position]
    if first < 0x80:
        return first, position + 1
    if first < 0xC0:
        return ((first & 0x3f) << 8) | blob[position + 1], position + 2
    if first < 0xE0:
        return ((first & 0x1f) << 24) | (blob[position + 1] << 16) | (blob[position + 2] << 8) | blob[position + 3], position + 4
    raise FormatError("Malformed compressed integer in metadata blob")


class ManagedAssembly:
    """Lazy reader over one PE/CLI file. Create with a path; close() releases the mapping."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.mapped = Mapped(self.path)
        self.pe = parse_pe(self.mapped)
        self.limitations = list(self.pe["limitations"])
        clr = self.pe["clr"]
        if not clr or not clr.get("readable") or clr.get("metadataOffset") is None:
            self.mapped.close()
            raise FormatError("Not a managed PE/CLI assembly (no readable CLR header)")
        self.clr = clr
        self._tables: dict[str, list] = {}
        self._rows: dict[str, int] = {}
        self._layout: dict[str, tuple[str, list]] = {}
        self._read_metadata_root(clr["metadataOffset"], clr["metadataSize"])
        self._type_by_method: list | None = None
        self._type_by_field: list | None = None
        self._nested: dict | None = None
        self._type_names: list | None = None
        self._spec_names: dict[int, str] = {}

    def close(self):
        self.mapped.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    # ---------------------------------------------------------------- metadata root and heaps
    def _read_metadata_root(self, offset: int, size: int):
        m = self.mapped
        if m.read(offset, 4) != b"BSJB":
            raise FormatError("Metadata root signature is not BSJB")
        version_length = m.u32(offset + 12)
        self.runtime_version = m.read(offset + 16, version_length).split(b"\0", 1)[0].decode("utf-8", "replace")
        position = offset + 16 + ((version_length + 3) & ~3)
        stream_count = m.u16(position + 2)
        position += 4
        self.streams = {}
        for _ in range(stream_count):
            stream_offset, stream_size = m.u32(position), m.u32(position + 4)
            name_end = position + 8
            while m.u8(name_end) != 0:
                name_end += 1
            name = m.read(position + 8, name_end - position - 8).decode("latin-1")
            self.streams[name] = (offset + stream_offset, stream_size)
            position = (name_end + 1 + 3) & ~3
        self.metadata_offset, self.metadata_size = offset, size
        tables_name = "#~" if "#~" in self.streams else "#-" if "#-" in self.streams else None
        if tables_name is None:
            raise FormatError("Metadata has no #~ or #- table stream")
        if tables_name == "#-":
            self.limitations.append("Uncompressed #- metadata stream (ENC); pointer tables are read but not indirected")
        self.strings_heap = self.streams.get("#Strings", (0, 0))
        self.blob_heap = self.streams.get("#Blob", (0, 0))
        self.guid_heap = self.streams.get("#GUID", (0, 0))
        self.us_heap = self.streams.get("#US", (0, 0))
        self._read_tables(*self.streams[tables_name])

    def _read_tables(self, offset: int, size: int):
        m = self.mapped
        heap_sizes = m.u8(offset + 6)
        self.string_index_size = 4 if heap_sizes & 1 else 2
        self.guid_index_size = 4 if heap_sizes & 2 else 2
        self.blob_index_size = 4 if heap_sizes & 4 else 2
        valid = m.u64(offset + 8)
        position = offset + 24
        present = [number for number in range(64) if valid & (1 << number)]
        for number in present:
            self._rows[TABLE_NAMES.get(number, f"table{number:02x}")] = m.u32(position)
            position += 4
        unknown = [name for name in self._rows if name not in SCHEMAS]
        if unknown:
            raise FormatError(f"Metadata declares tables without a known schema: {unknown}")

        def simple_size(table):
            return 4 if self._rows.get(table, 0) >= 0x10000 else 2

        def coded_size(name):
            bits, tables = CODED[name]
            largest = max((self._rows.get(t, 0) for t in tables if t), default=0)
            return 4 if largest >= (1 << (16 - bits)) else 2

        for number in present:
            name = TABLE_NAMES[number]
            fmt, widths = "<", []
            for _, kind in SCHEMAS[name]:
                if kind == "u2":
                    width = 2
                elif kind == "u4":
                    width = 4
                elif kind == "S":
                    width = self.string_index_size
                elif kind == "G":
                    width = self.guid_index_size
                elif kind == "B":
                    width = self.blob_index_size
                elif kind.startswith("T:"):
                    width = simple_size(kind[2:])
                else:
                    width = coded_size(kind[2:])
                fmt += "H" if width == 2 else "I"
                widths.append(width)
            row_size = struct.calcsize(fmt)
            count = self._rows[name]
            self._layout[name] = (fmt, widths)
            total = row_size * count
            if position + total > self.mapped.size:
                raise FormatError(f"Table {name} ({count} rows) runs past the file")
            self._tables[name] = (position, count, row_size, fmt)
            position += total

    def rows(self, table: str) -> list[tuple]:
        """All rows of one table (cached), each a tuple of raw column values."""
        entry = self._tables.get(table)
        if entry is None:
            return []
        cached = self.__dict__.setdefault("_decoded", {}).get(table)
        if cached is None:
            position, count, row_size, fmt = entry
            cached = list(struct.iter_unpack(fmt, self.mapped.read(position, row_size * count))) if count else []
            self.__dict__["_decoded"][table] = cached
        return cached

    def row(self, table: str, index: int) -> tuple | None:
        """1-based row lookup (0 means null)."""
        if index <= 0:
            return None
        rows = self.rows(table)
        return rows[index - 1] if index - 1 < len(rows) else None

    def count(self, table: str) -> int:
        return self._rows.get(table, 0)

    def string(self, index: int) -> str:
        start, size = self.strings_heap
        if index >= size:
            return f"<string {index} out of heap>"
        return self.mapped.cstring(start + index, 4096)

    def blob(self, index: int) -> bytes:
        start, size = self.blob_heap
        if index >= size:
            return b""
        length, position = _compressed_uint(self.mapped.read(start + index, min(4, size - index)), 0)
        return self.mapped.read(start + index + position, min(length, size - index - position))

    def guid(self, index: int) -> str | None:
        start, size = self.guid_heap
        if index <= 0 or (index) * 16 > size:
            return None
        raw = self.mapped.read(start + (index - 1) * 16, 16)
        a, b, c = struct.unpack("<IHH", raw[:8])
        return f"{a:08x}-{b:04x}-{c:04x}-{raw[8:10].hex()}-{raw[10:16].hex()}"

    def user_string(self, index: int) -> str:
        start, size = self.us_heap
        if index >= size:
            return ""
        length, position = _compressed_uint(self.mapped.read(start + index, min(4, size - index)), 0)
        raw = self.mapped.read(start + index + position, min(length, size - index - position))
        if len(raw) % 2:
            raw = raw[:-1]
        return raw.decode("utf-16-le", "replace")

    def coded(self, name: str, value: int) -> tuple[str | None, int]:
        bits, tables = CODED[name]
        table = tables[value & ((1 << bits) - 1)] if (value & ((1 << bits) - 1)) < len(tables) else None
        return table, value >> bits

    # ---------------------------------------------------------------- identity
    def identity(self) -> dict:
        module = self.row("Module", 1)
        assembly = self.row("Assembly", 1)
        result = {"runtimeVersion": self.runtime_version, "clr": {k: self.clr[k] for k in ("runtimeVersion", "flagNames", "entryPointToken", "strongNameSignature", "readyToRun")},
                  "module": {"name": self.string(module[1]), "mvid": self.guid(module[2])} if module else None,
                  "tables": dict(self._rows), "streams": sorted(self.streams), "heapSizes": {"string": self.string_index_size, "guid": self.guid_index_size, "blob": self.blob_index_size}}
        if assembly:
            key = self.blob(assembly[6])
            result["assembly"] = {"name": self.string(assembly[7]), "version": f"{assembly[1]}.{assembly[2]}.{assembly[3]}.{assembly[4]}",
                                  "culture": self.string(assembly[8]) or None, "flags": assembly[5], "hashAlgorithm": assembly[0],
                                  "publicKey": {"bytes": len(key), "token": _public_key_token(key) if key else None}}
        result["references"] = [{"name": self.string(r[6]), "version": f"{r[0]}.{r[1]}.{r[2]}.{r[3]}", "culture": self.string(r[7]) or None,
                                 "publicKeyOrToken": self.blob(r[5]).hex() or None} for r in self.rows("AssemblyRef")]
        result["moduleReferences"] = [self.string(r[0]) for r in self.rows("ModuleRef")]
        result["resources"] = [{"name": self.string(r[2]), "offset": r[0], "flags": r[1], "implementation": self.coded("Implementation", r[3])[0] or "this-module"} for r in self.rows("ManifestResource")]
        result["files"] = [{"name": self.string(r[1]), "flags": r[0]} for r in self.rows("File")]
        result["exportedTypes"] = len(self.rows("ExportedType"))
        result["assemblyAttributes"] = self.assembly_attributes()
        entry = self.clr.get("entryPointToken") or 0
        if entry >> 24 == 0x06:
            method = self.row("MethodDef", entry & 0xffffff)
            result["entryPoint"] = self.method_display(entry & 0xffffff) if method else None
        return result

    def assembly_attributes(self) -> list[dict]:
        """Custom attributes on the assembly whose first fixed argument is a string (TargetFramework, versions, titles)."""
        rows = []
        for parent_value, type_value, blob_index in self.rows("CustomAttribute"):
            parent_table, _ = self.coded("HasCustomAttribute", parent_value)
            if parent_table != "Assembly":
                continue
            ctor_table, ctor_row = self.coded("CustomAttributeType", type_value)
            attribute = self._attribute_type_name(ctor_table, ctor_row)
            value = self.blob(blob_index)
            text = None
            if len(value) >= 3 and value[:2] == b"\x01\x00" and self._ctor_first_parameter(ctor_table, ctor_row) == "string":
                try:
                    length, position = _compressed_uint(value, 2)
                    text = value[position:position + length].decode("utf-8", "replace") if value[2] != 0xff else None
                except (FormatError, IndexError):
                    text = None
            rows.append({"attribute": attribute, "value": text, "blobBytes": len(value)})
        return rows

    def _ctor_first_parameter(self, table, row_index):
        try:
            if table == "MemberRef":
                member = self.row("MemberRef", row_index)
                signature = self.decode_method_signature(self.blob(member[2])) if member else None
            elif table == "MethodDef":
                method = self.row("MethodDef", row_index)
                signature = self.decode_method_signature(self.blob(method[4])) if method else None
            else:
                signature = None
        except (FormatError, IndexError):
            signature = None
        return signature["parameters"][0] if signature and signature["parameters"] else None

    def _attribute_type_name(self, table, row_index):
        if table == "MemberRef":
            member = self.row("MemberRef", row_index)
            if member:
                owner_table, owner_row = self.coded("MemberRefParent", member[0])
                return self.type_reference_name(owner_table, owner_row)
        if table == "MethodDef":
            owner = self.owner_type_of_method(row_index)
            return self.type_full_name(owner) if owner else None
        return None

    # ---------------------------------------------------------------- types
    def _ensure_type_maps(self):
        if self._type_by_method is not None:
            return
        types = self.rows("TypeDef")
        method_count, field_count = self.count("MethodDef"), self.count("Field")
        by_method, by_field = [0] * (method_count + 2), [0] * (field_count + 2)
        for index, row in enumerate(types, start=1):
            next_row = types[index] if index < len(types) else None
            method_start, method_end = row[5], (next_row[5] if next_row else method_count + 1)
            field_start, field_end = row[4], (next_row[4] if next_row else field_count + 1)
            for method in range(method_start, min(method_end, method_count + 1)):
                by_method[method] = index
            for field in range(field_start, min(field_end, field_count + 1)):
                by_field[field] = index
        self._type_by_method, self._type_by_field = by_method, by_field
        self._nested = {nested: enclosing for nested, enclosing in self.rows("NestedClass")}
        self._type_names = [None] * (len(types) + 1)

    def owner_type_of_method(self, method_row: int) -> int:
        self._ensure_type_maps()
        return self._type_by_method[method_row] if 0 < method_row < len(self._type_by_method) else 0

    def owner_type_of_field(self, field_row: int) -> int:
        self._ensure_type_maps()
        return self._type_by_field[field_row] if 0 < field_row < len(self._type_by_field) else 0

    def type_full_name(self, type_row: int) -> str:
        """Namespace.Outer+Inner for a TypeDef row."""
        self._ensure_type_maps()
        if type_row <= 0 or type_row > self.count("TypeDef"):
            return "<unknown type>"
        cached = self._type_names[type_row]
        if cached:
            return cached
        names, at, seen = [], type_row, set()
        while True:  # outwards; damaged metadata can nest two types in each other
            seen.add(at)
            row = self.row("TypeDef", at)
            names.append(self.string(row[1]))
            enclosing = self._nested.get(at)
            if not enclosing or enclosing == at:
                namespace = self.string(row[2])
                names[-1] = f"{namespace}.{names[-1]}" if namespace else names[-1]
                break
            if enclosing in seen or len(seen) > 64 or not 0 < enclosing <= self.count("TypeDef"):
                names.append("<cyclic nesting>" if enclosing in seen or len(seen) > 64 else "<unknown type>")
                break
            at = enclosing
        full = "+".join(reversed(names))
        self._type_names[type_row] = full
        return full

    def type_reference_name(self, table: str | None, row_index: int, depth: int = 0) -> str:
        if depth > 24:
            return "<cyclic reference>"  # malformed metadata can make TypeRef/TypeSpec/NestedClass chains loop
        if table == "TypeDef":
            return self.type_full_name(row_index)
        if table == "TypeRef":
            row = self.row("TypeRef", row_index)
            if not row:
                return "<bad typeref>"
            scope_table, scope_row = self.coded("ResolutionScope", row[0])
            name, namespace = self.string(row[1]), self.string(row[2])
            base = f"{namespace}.{name}" if namespace else name
            if scope_table == "TypeRef":
                if scope_row == row_index:
                    return "<self-nested typeref>+" + name
                return self.type_reference_name("TypeRef", scope_row, depth + 1) + "+" + name
            if scope_table == "AssemblyRef":
                scope = self.row("AssemblyRef", scope_row)
                return f"[{self.string(scope[6])}]{base}" if scope else base
            if scope_table == "ModuleRef":
                scope = self.row("ModuleRef", scope_row)
                return f"[module {self.string(scope[0])}]{base}" if scope else base
            return base
        if table == "TypeSpec":
            row = self.row("TypeSpec", row_index)
            if not row:
                return "<bad typespec>"
            # Worked out once each: a few of them that name each other several times made billions of steps.
            if row_index not in self._spec_names:
                self._spec_names[row_index] = "<cyclic reference>"
                try:
                    name = self.decode_type(self.blob(row[0]), 0, depth + 1)[0]
                    self._spec_names[row_index] = name if len(name) <= 4000 else name[:4000] + "..."
                except (FormatError, IndexError):
                    self._spec_names[row_index] = "<typespec>"
            return self._spec_names[row_index]
        return "<null>"

    def types(self, *, query: str | None = None, namespace: str | None = None, extends: str | None = None, offset: int = 0, limit: int = 100, kind: str | None = None) -> dict:
        """TypeDef inventory with visibility, base type, member counts and interface names; filters are case-insensitive substrings."""
        self._ensure_type_maps()
        rows = self.rows("TypeDef")
        method_count, field_count = self.count("MethodDef"), self.count("Field")
        interfaces: dict[int, list] = {}
        for class_row, interface_value in self.rows("InterfaceImpl"):
            interfaces.setdefault(class_row, []).append(self.type_reference_name(*self.coded("TypeDefOrRef", interface_value)))
        needle = (query or "").lower()
        namespace_needle = (namespace or "").lower()
        extends_needle = (extends or "").lower()
        matched, selected = 0, []
        for index, row in enumerate(rows, start=1):
            full = self.type_full_name(index)
            if needle and needle not in full.lower():
                continue
            if namespace_needle and not self.string(row[2]).lower().startswith(namespace_needle):
                continue
            flags = row[0]
            base = self.type_reference_name(*self.coded("TypeDefOrRef", row[3])) if row[3] else None
            is_interface = bool(flags & 0x20)
            type_kind = "interface" if is_interface else "enum" if base and base.endswith("System.Enum") else "struct" if base and base.endswith("System.ValueType") else "delegate" if base and base.endswith("System.MulticastDelegate") else "class"
            if kind and kind != type_kind:
                continue
            if extends_needle and not ((base or "").lower().find(extends_needle) >= 0 or any(extends_needle in i.lower() for i in interfaces.get(index, []))):
                continue
            matched += 1
            if matched <= offset:
                continue
            if len(selected) >= limit:
                continue
            next_row = rows[index] if index < len(rows) else None
            selected.append({"token": f"0x{0x02000000 | index:08x}", "fullName": full, "name": self.string(row[1]), "namespace": self.string(row[2]) or None,
                             "kind": type_kind, "visibility": TYPE_ATTRIBUTE_VISIBILITY.get(flags & 7), "abstract": bool(flags & 0x80), "sealed": bool(flags & 0x100),
                             "extends": base, "interfaces": interfaces.get(index, []), "flags": flags,
                             "methodCount": max(0, (next_row[5] if next_row else method_count + 1) - row[5]),
                             "fieldCount": max(0, (next_row[4] if next_row else field_count + 1) - row[4]),
                             "nestedIn": self.type_full_name(self._nested[index]) if self._nested.get(index) else None})
        return {"types": selected, "matched": matched, "total": len(rows), "offset": offset, "limit": limit, "nextOffset": offset + limit if matched > offset + limit else None}

    def find_type(self, full_name: str) -> int | None:
        self._ensure_type_maps()
        wanted = full_name.strip()
        for index in range(1, self.count("TypeDef") + 1):
            if self.type_full_name(index) == wanted:
                return index
        lowered = wanted.lower()
        for index in range(1, self.count("TypeDef") + 1):
            name = self.type_full_name(index)
            if name.lower() == lowered or name.lower().endswith("." + lowered) or name.lower().endswith("+" + lowered):
                return index
        return None

    # ---------------------------------------------------------------- members
    def members(self, type_row: int, *, query: str | None = None, limit: int = 400) -> dict:
        self._ensure_type_maps()
        rows = self.rows("TypeDef")
        row = rows[type_row - 1]
        next_row = rows[type_row] if type_row < len(rows) else None
        method_end = next_row[5] if next_row else self.count("MethodDef") + 1
        field_end = next_row[4] if next_row else self.count("Field") + 1
        needle = (query or "").lower()
        methods, fields, pinvokes = [], [], self._pinvoke_map()
        properties = self._property_names(type_row)
        for method_row in range(row[5], min(method_end, self.count("MethodDef") + 1)):
            m = self.row("MethodDef", method_row)
            name = self.string(m[3])
            if needle and needle not in name.lower():
                continue
            if len(methods) >= limit:
                break
            signature = self.decode_method_signature(self.blob(m[4]))
            entry = {"token": f"0x{0x06000000 | method_row:08x}", "name": name, "display": self._method_display_from(name, signature), "rva": m[0],
                     "access": METHOD_ACCESS.get(m[2] & 7), "static": bool(m[2] & 0x10), "virtual": bool(m[2] & 0x40), "abstract": bool(m[2] & 0x400),
                     "special": bool(m[2] & 0x800), "pinvoke": bool(m[2] & 0x2000), "implementation": {0: "il", 1: "native", 2: "optil", 3: "runtime"}.get(m[1] & 3),
                     "internalCall": bool(m[1] & 0x1000), "returnType": signature["returnType"], "parameters": signature["parameters"], "genericArity": signature["genericArity"],
                     "bodySize": self.method_body_size(m[0]) if m[0] else 0}
            if method_row in pinvokes:
                entry["dllImport"] = pinvokes[method_row]
            if name in properties:
                entry["property"] = properties[name]
            methods.append(entry)
        for field_row in range(row[4], min(field_end, self.count("Field") + 1)):
            f = self.row("Field", field_row)
            name = self.string(f[1])
            if needle and needle not in name.lower():
                continue
            if len(fields) >= limit:
                break
            blob = self.blob(f[2])
            field_type = self.decode_type(blob, 1)[0] if blob[:1] == b"\x06" else "<field sig>"
            fields.append({"token": f"0x{0x04000000 | field_row:08x}", "name": name, "type": field_type, "access": FIELD_ACCESS.get(f[0] & 7),
                           "static": bool(f[0] & 0x10), "literal": bool(f[0] & 0x40), "initOnly": bool(f[0] & 0x20)})
        return {"type": self.type_full_name(type_row), "token": f"0x{0x02000000 | type_row:08x}", "methods": methods, "fields": fields,
                "methodCountTotal": max(0, method_end - row[5]), "fieldCountTotal": max(0, field_end - row[4]), "truncated": len(methods) >= limit or len(fields) >= limit}

    def _property_names(self, type_row: int) -> dict:
        result = {}
        for parent, property_start in self.rows("PropertyMap"):
            if parent == type_row:
                maps = self.rows("PropertyMap")
                index = maps.index((parent, property_start))
                end = maps[index + 1][1] if index + 1 < len(maps) else self.count("Property") + 1
                for semantic, method, association in self.rows("MethodSemantics"):
                    assoc_table, assoc_row = self.coded("HasSemantics", association)
                    if assoc_table == "Property" and property_start <= assoc_row < end:
                        prop = self.row("Property", assoc_row)
                        method_name = self.string(self.row("MethodDef", method)[3])
                        result[method_name] = {"name": self.string(prop[1]), "role": {1: "setter", 2: "getter", 4: "other"}.get(semantic, str(semantic))}
        return result

    def _pinvoke_map(self) -> dict:
        cached = self.__dict__.get("_pinvokes")
        if cached is None:
            cached = {}
            for flags, forwarded, import_name, scope in self.rows("ImplMap"):
                table, row_index = self.coded("MemberForwarded", forwarded)
                if table == "MethodDef":
                    module = self.row("ModuleRef", scope)
                    cached[row_index] = {"library": self.string(module[0]) if module else None, "entryPoint": self.string(import_name), "flags": flags}
            self.__dict__["_pinvokes"] = cached
        return cached

    def pinvokes(self) -> list[dict]:
        rows = []
        for method_row, info in sorted(self._pinvoke_map().items()):
            rows.append({"method": self.method_display(method_row), "token": f"0x{0x06000000 | method_row:08x}", **info})
        return rows

    def method_display(self, method_row: int) -> str:
        m = self.row("MethodDef", method_row)
        if not m:
            return f"<methoddef {method_row}>"
        owner = self.owner_type_of_method(method_row)
        try:
            signature = self.decode_method_signature(self.blob(m[4]))
        except (FormatError, IndexError):
            signature = {"returnType": "?", "parameters": [], "genericArity": 0}
        return f"{self.type_full_name(owner)}::{self._method_display_from(self.string(m[3]), signature)}"

    def _method_display_from(self, name: str, signature: dict) -> str:
        arity = f"<{signature['genericArity']}>" if signature["genericArity"] else ""
        return f"{signature['returnType']} {name}{arity}({', '.join(signature['parameters'])})"

    def member_ref_display(self, member_row: int) -> str:
        member = self.row("MemberRef", member_row)
        if not member:
            return f"<memberref {member_row}>"
        owner_table, owner_row = self.coded("MemberRefParent", member[0])
        owner = self.type_reference_name(owner_table, owner_row) if owner_table != "MethodDef" else self.method_display(owner_row)
        if owner_table == "ModuleRef":
            module = self.row("ModuleRef", owner_row)
            owner = f"[module {self.string(module[0])}]" if module else "[module]"
        name = self.string(member[1])
        blob = self.blob(member[2])
        try:
            if blob[:1] == b"\x06":
                return f"{owner}::{self.decode_type(blob, 1)[0]} {name}"
            signature = self.decode_method_signature(blob)
            return f"{owner}::{self._method_display_from(name, signature)}"
        except (FormatError, IndexError):
            return f"{owner}::{name}"

    def token_display(self, token: int) -> str:
        table, index = token >> 24, token & 0xffffff
        if table == 0x06:
            return self.method_display(index)
        if table == 0x0A:
            return self.member_ref_display(index)
        if table == 0x2B:
            spec = self.row("MethodSpec", index)
            if spec:
                method_table, method_row = self.coded("MethodDefOrRef", spec[0])
                base = self.method_display(method_row) if method_table == "MethodDef" else self.member_ref_display(method_row)
                try:
                    blob = self.blob(spec[1])
                    count, position = _compressed_uint(blob, 1)
                    args = []
                    for _ in range(count):
                        text, position = self.decode_type(blob, position)
                        args.append(text)
                    return f"{base} with <{', '.join(args)}>"
                except (FormatError, IndexError):
                    return base
        if table == 0x04:
            field = self.row("Field", index)
            if field:
                return f"{self.type_full_name(self.owner_type_of_field(index))}::{self.string(field[1])}"
        if table in {0x01, 0x02, 0x1B}:
            return self.type_reference_name({0x01: "TypeRef", 0x02: "TypeDef", 0x1B: "TypeSpec"}[table], index)
        if table == 0x70:
            return repr(self.user_string(index))
        if table == 0x11:
            return "<standalone signature>"
        return f"<token 0x{token:08x}>"

    # ---------------------------------------------------------------- signatures
    def decode_method_signature(self, blob: bytes, depth: int = 0) -> dict:
        if not blob:
            return {"callingConvention": None, "hasThis": False, "genericArity": 0, "returnType": "?", "parameters": []}
        convention = blob[0]
        position = 1
        arity = 0
        if convention & 0x10:
            arity, position = _compressed_uint(blob, position)
        count, position = _compressed_uint(blob, position)
        return_type, position = self.decode_type(blob, position, depth)
        parameters = []
        for _ in range(count):
            if position < len(blob) and blob[position] == 0x41:
                parameters.append("...")
                position += 1
            text, position = self.decode_type(blob, position, depth)
            parameters.append(text)
        return {"callingConvention": {0: "default", 1: "c", 2: "stdcall", 3: "thiscall", 4: "fastcall", 5: "vararg"}.get(convention & 0xf),
                "hasThis": bool(convention & 0x20), "genericArity": arity, "returnType": return_type, "parameters": parameters}

    def decode_type(self, blob: bytes, position: int, depth: int = 0) -> tuple[str, int]:
        if depth > 32 or position >= len(blob):
            raise FormatError("Malformed type signature")
        element = blob[position]
        position += 1
        if element in ELEMENT_NAMES:
            return ELEMENT_NAMES[element], position
        if element in {0x1f, 0x20}:
            encoded, position = _compressed_uint(blob, position)
            inner, position = self.decode_type(blob, position, depth + 1)
            return (("modreq(" if element == 0x1f else "modopt(") + self._encoded_type(encoded, depth) + ") " + inner), position
        if element == 0x0f:
            inner, position = self.decode_type(blob, position, depth + 1)
            return inner + "*", position
        if element == 0x10:
            inner, position = self.decode_type(blob, position, depth + 1)
            return "ref " + inner, position
        if element == 0x45:
            inner, position = self.decode_type(blob, position, depth + 1)
            return "pinned " + inner, position
        if element in {0x11, 0x12}:
            encoded, position = _compressed_uint(blob, position)
            return self._encoded_type(encoded, depth), position
        if element == 0x13:
            number, position = _compressed_uint(blob, position)
            return f"!{number}", position
        if element == 0x1e:
            number, position = _compressed_uint(blob, position)
            return f"!!{number}", position
        if element == 0x1d:
            inner, position = self.decode_type(blob, position, depth + 1)
            return inner + "[]", position
        if element == 0x14:
            inner, position = self.decode_type(blob, position, depth + 1)
            rank, position = _compressed_uint(blob, position)
            sizes, position = _compressed_uint(blob, position)
            if rank > 32 or sizes > 32:
                return inner + "[<malformed array shape>]", len(blob)
            for _ in range(sizes):
                _, position = _compressed_uint(blob, position)
            bounds, position = _compressed_uint(blob, position)
            if bounds > 32:
                return inner + "[<malformed array shape>]", len(blob)
            for _ in range(bounds):
                _, position = _compressed_uint(blob, position)
            return inner + "[" + "," * max(rank - 1, 0) + "]", position
        if element == 0x15:
            generic, position = self.decode_type(blob, position, depth + 1)
            count, position = _compressed_uint(blob, position)
            args = []
            for _ in range(count):
                text, position = self.decode_type(blob, position, depth + 1)
                args.append(text)
            return f"{generic}<{', '.join(args)}>", position
        if element == 0x1b:
            signature = self.decode_method_signature(blob[position:], depth + 1)
            return f"method {signature['returnType']}({', '.join(signature['parameters'])})*", len(blob)
        if element == 0x41:
            return "...", position
        return f"<elem 0x{element:02x}>", position

    def _encoded_type(self, encoded: int, depth: int) -> str:
        table = ["TypeDef", "TypeRef", "TypeSpec", None][encoded & 3]
        return self.type_reference_name(table, encoded >> 2, depth if table == "TypeSpec" else 0)

    # ---------------------------------------------------------------- IL
    def method_body(self, rva: int) -> bytes | None:
        if not rva:
            return None
        offset = self.pe["rvaToOffset"](rva)
        if offset is None or offset >= self.mapped.size:
            return None
        first = self.mapped.u8(offset)
        if first & 3 == 2:
            size = first >> 2
            return self.mapped.read(offset + 1, min(size, self.mapped.size - offset - 1))
        if first & 3 == 3:
            header_size = (self.mapped.u8(offset + 1) >> 4) * 4
            size = self.mapped.u32(offset + 4)
            if size > 64 * 1024 * 1024:
                return None
            return self.mapped.read(offset + header_size, min(size, self.mapped.size - offset - header_size))
        return None

    def method_body_size(self, rva: int) -> int:
        body = self.method_body(rva)
        return len(body) if body else 0

    @staticmethod
    def walk_il(body: bytes):
        """Yield (offset, opcode, operand) for the body; opcode is int (0xFExx for two-byte)."""
        position, length = 0, len(body)
        while position < length:
            start = position
            opcode = body[position]
            position += 1
            if opcode == 0xFE:
                if position >= length:
                    return
                opcode = 0xFE00 | body[position]
                position += 1
                kind = IL_OPERANDS_FE.get(opcode & 0xff)
            else:
                kind = IL_OPERANDS.get(opcode)
            operand = None
            if kind == "b":
                operand = struct.unpack_from("<b", body, position)[0] if position < length else None
                position += 1
            elif kind == "u":
                operand = body[position] if position < length else None
                position += 1
            elif kind == "h":
                operand = struct.unpack_from("<H", body, position)[0] if position + 2 <= length else None
                position += 2
            elif kind in {"i", "t"}:
                operand = struct.unpack_from("<I", body, position)[0] if position + 4 <= length else None
                position += 4
            elif kind in {"l", "d"}:
                position += 8
            elif kind == "f":
                position += 4
            elif kind == "s":
                count = struct.unpack_from("<I", body, position)[0] if position + 4 <= length else 0
                position += 4 + 4 * count
            yield start, opcode, operand

    def method_references(self, method_row: int) -> dict:
        """Tokens a method body references: calls, constructed objects, fields, string literals, type tokens."""
        m = self.row("MethodDef", method_row)
        body = self.method_body(m[0]) if m else None
        result = {"method": self.method_display(method_row), "token": f"0x{0x06000000 | method_row:08x}", "bodyBytes": len(body) if body else 0,
                  "calls": [], "fields": [], "strings": [], "types": [], "limitations": []}
        if not body:
            result["limitations"].append("No IL body (abstract, extern, runtime or P/Invoke)")
            return result
        for offset, opcode, operand in self.walk_il(body):
            if operand is None:
                continue
            name = IL_NAMES.get(opcode)
            if opcode in CALL_OPCODES:
                result["calls"].append({"offset": offset, "opcode": name, "target": self.token_display(operand), "token": f"0x{operand:08x}"})
            elif opcode in {0x7B, 0x7C, 0x7D, 0x7E, 0x7F, 0x80}:
                result["fields"].append({"offset": offset, "opcode": name, "field": self.token_display(operand)})
            elif opcode == 0x72:
                result["strings"].append({"offset": offset, "value": self.user_string(operand & 0xffffff)})
            elif opcode in {0x74, 0x75, 0x8C, 0x8D, 0xA5, 0xD0, 0xFE15, 0xFE16, 0xFE1C, 0x70, 0x71, 0x81, 0x8F, 0xA3, 0xA4}:
                result["types"].append({"offset": offset, "opcode": name, "type": self.token_display(operand)})
        return result

    def scan_bodies(self, *, target: str | None = None, literal: str | None = None, limit: int = 200, max_methods: int | None = None) -> dict:
        """Find methods whose IL calls a member matching ``target`` (substring, case-insensitive) or loads a string literal matching ``literal`` (regex)."""
        needle = (target or "").lower()
        regex = re.compile(literal) if literal else None
        if not needle and not regex:
            raise ValueError("Give target (callee substring) or literal (regex)")
        matches, scanned, with_body = [], 0, 0
        total = self.count("MethodDef")
        display_cache: dict[int, str] = {}
        for method_row in range(1, total + 1):
            if max_methods and scanned >= max_methods:
                break
            scanned += 1
            m = self.row("MethodDef", method_row)
            body = self.method_body(m[0]) if m[0] else None
            if not body:
                continue
            with_body += 1
            hits = []
            for offset, opcode, operand in self.walk_il(body):
                if operand is None:
                    continue
                if needle and opcode in CALL_OPCODES | {0x7B, 0x7C, 0x7D, 0x7E, 0x7F, 0x80, 0xD0}:
                    text = display_cache.get(operand)
                    if text is None:
                        text = self.token_display(operand)
                        display_cache[operand] = text
                    if _target_matches(needle, text):
                        hits.append({"offset": offset, "opcode": IL_NAMES.get(opcode), "target": text})
                elif regex and opcode == 0x72:
                    value = self.user_string(operand & 0xffffff)
                    if regex.search(value):
                        hits.append({"offset": offset, "opcode": "ldstr", "value": value[:500]})
            if hits:
                matches.append({"method": self.method_display(method_row), "token": f"0x{0x06000000 | method_row:08x}", "hits": hits[:50]})
                if len(matches) >= limit:
                    break
        return {"matches": matches, "scannedMethods": scanned, "methodsWithBody": with_body, "totalMethods": total,
                "complete": scanned >= total and len(matches) < limit, "limitations": [] if scanned >= total else [f"Scan stopped after {scanned} of {total} methods"]}

    def string_literals(self, *, pattern: str | None = None, offset: int = 0, limit: int = 200) -> dict:
        """Every #US user string (ldstr pool) with its heap offset; regex filter."""
        start, size = self.us_heap
        regex = re.compile(pattern) if pattern else None
        rows, position, matched = [], 1, 0
        while position < size:
            try:
                length, next_position = _compressed_uint(self.mapped.read(start + position, min(4, size - position)), 0)
            except (FormatError, IndexError):
                break
            raw = self.mapped.read(start + position + next_position, min(length, size - position - next_position))
            text = raw[: len(raw) - (len(raw) % 2)].decode("utf-16-le", "replace") if length > 1 else ""
            if text and (not regex or regex.search(text)):
                matched += 1
                if matched > offset and len(rows) < limit:
                    rows.append({"offset": position, "token": f"0x{0x70000000 | position:08x}", "value": text[:2000]})
            position += next_position + length
        return {"strings": rows, "matched": matched, "offset": offset, "limit": limit, "nextOffset": offset + limit if matched > offset + limit else None, "untrustedContent": True}


def _public_key_token(key: bytes) -> str:
    import hashlib
    return hashlib.sha1(key).digest()[-8:][::-1].hex()


def _target_matches(needle: str, display: str) -> bool:
    """``Type::Member`` matches owner substring + exact member name; anything else is a plain substring of the display."""
    text = display.lower()
    if "::" not in needle:
        return needle in text
    owner, _, member = needle.rpartition("::")
    shown_owner, _, shown_member = text.partition("::")
    if owner and owner not in shown_owner:
        return False
    member = member.split("(")[0].strip()
    name = shown_member.split("(")[0].rsplit(" ", 1)[-1].split("<")[0]
    return not member or name == member


def managed_summary(path: Path) -> dict | None:
    """Identity-only view for rea.binary; None when the PE is not managed."""
    try:
        with ManagedAssembly(path) as assembly:
            identity = assembly.identity()
            identity["typeCount"] = assembly.count("TypeDef")
            identity["methodCount"] = assembly.count("MethodDef")
            identity["limitations"] = assembly.limitations
            return identity
    except FormatError:
        return None

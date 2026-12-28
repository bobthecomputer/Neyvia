"""Bounded, DLL-hash-bound imports of existing HashLink standard primitives.

No DLL is loaded or generated. Reservation precedes generated helpers so global
function indices remain contiguous. VM signature/boot acceptance is separate.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re

from .rea_formats import Mapped, parse_pe

MAX_IMPORTS = 8
# Expand only with an independently mapped primitive ABI and runtime proof.
_ALLOWED = {("std", "sys_stat"): ("Bytes", "Array")}
_FIELDS = {"library", "name", "type", "findex", "dll"}
_LIVE_EXPORTS = {"poll", "can_frame", "copy_input", "input_age_ms", "metrics", "publish_frame"}


def _primitive_abi(entry):
    """Known native signatures, including a content-addressed local live bridge."""
    identity = (entry.get("library"), entry.get("name"))
    if identity in _ALLOWED:
        return (8,), 12  # std.sys_stat: bytes -> raw array
    pin = entry.get("dll")
    if not isinstance(pin, dict) or set(pin) != {"path", "sha256"}:
        raise ValueError("Native primitive ABI is not mapped")
    library, name = identity
    digest = pin.get("sha256")
    if (not isinstance(library, str) or not isinstance(name, str) or name not in _LIVE_EXPORTS
            or not isinstance(pin.get("path"), str) or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise ValueError("Native primitive ABI is not mapped")
    path = Path(pin["path"])
    # The unmodified HashLink loader calls LoadLibraryA(library + ".hdll").
    # Admit only the mapped bridge family at its exact content-addressed path.
    if (not path.is_absolute() or path.suffix != ".hdll"
            or path.stem != "neyvia_live_" + digest[:16]
            or library != path.with_suffix("").as_posix()
            or not library.isascii() or len(library.encode("ascii")) > 240):
        raise ValueError("Live primitive requires an exact content-addressed absolute library path")
    return (8, 8, 3), 3  # bytes, bytes, i32 -> i32; accessor signature PBBi_i


def validate_records(additions):
    if not isinstance(additions, list) or len(additions) > MAX_IMPORTS:
        raise ValueError("appendNatives must be a list of at most 8 imports")
    seen = set()
    for entry in additions:
        if not isinstance(entry, dict) or set(entry) != _FIELDS:
            raise ValueError("Native import requires library, name, type, findex and dll")
        identity = (entry["library"], entry["name"])
        if not all(isinstance(v, str) for v in identity):
            raise ValueError("Native primitive identity must contain strings")
        _primitive_abi(entry)
        if identity in seen:
            raise ValueError("Duplicate native import")
        seen.add(identity)
        if type(entry["type"]) is not int or type(entry["findex"]) is not int:
            raise ValueError("Native type and findex must be integers")
        pin = entry["dll"]
        if (not isinstance(pin, dict) or set(pin) != {"path", "sha256"}
                or not isinstance(pin["path"], str) or not Path(pin["path"]).is_absolute()
                or not isinstance(pin["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", pin["sha256"])):
            raise ValueError("Native DLL requires an absolute path and SHA-256")
    return additions


def _check_dll(entry):
    pin = entry["dll"]
    path = Path(pin["path"]).resolve(strict=True)
    if hashlib.sha256(path.read_bytes()).hexdigest() != pin["sha256"]:
        raise ValueError("Native DLL SHA-256 mismatch")
    with Mapped(path) as mapped:
        pe = parse_pe(mapped)
    export = "hlp_" + entry["name"]
    if pe["header"]["machine"] != 332 or not any(
            row.get("name") == export for row in pe["exports"]["functions"]):
        raise ValueError("Native DLL must be x86 and export the exact primitive accessor")
    return {"path": str(path), "sha256": pin["sha256"], "machine": 332, "export": export}


def reserve_import(recipe, library, name, type_index, DLLpin):
    """Return a reserved findex; call before the recipe's first add()."""
    if recipe.manifest["addFunctions"]:
        raise ValueError("Reserve native imports before generating any helpers")
    additions = recipe.manifest.get("appendNatives", [])
    entry = {"library": library, "name": name, "type": type_index,
             "findex": recipe.next_function, "dll": dict(DLLpin) if isinstance(DLLpin, dict) else DLLpin}
    validate_records([*additions, entry])
    types = recipe.model["types"]
    if not 0 <= type_index < len(types):
        raise ValueError("Native signature type out of range")
    sig = types[type_index]
    expected_args, expected_ret = _primitive_abi(entry)
    primitive_names = {3: "i32", 8: "bytes", 12: "array"}
    if (sig["kind"] != "fun" or len(sig["args"]) != len(expected_args)
            or tuple(types[ti]["kind"].lower() for ti in sig["args"]) !=
               tuple(primitive_names[k] for k in expected_args)
            or types[sig["ret"]]["kind"].lower() != primitive_names[expected_ret]):
        raise ValueError("Native signature does not match mapped primitive ABI")
    if any(n["lib"] == library and n["name"] == name for n in recipe.model["natives"]):
        raise ValueError("Native import already exists")
    _check_dll(entry)
    recipe.pool("strings", library)
    recipe.pool("strings", name)
    recipe.manifest.setdefault("appendNatives", []).append(entry)
    fi = recipe.next_function
    recipe.next_function += 1
    recipe.generated["native " + library + "@" + name] = (fi, type_index)
    recipe.generated[fi] = (fi, type_index)
    return fi


def append_natives(code, additions, core):
    """Append raw native records after pools, before _add_functions()."""
    validate_records(additions)
    used = {f.findex.value for f in code.functions} | {n.findex.value for n in code.natives}
    existing = {(code.strings.value[n.lib.value], code.strings.value[n.name.value]) for n in code.natives}
    receipts = []
    for entry in additions:
        fi, ti = entry["findex"], entry["type"]
        identity = (entry["library"], entry["name"])
        if fi != len(used) or fi in used or identity in existing or not 0 <= ti < len(code.types):
            raise ValueError("Native import identity/type invalid or already used")
        sig = code.types[ti].definition
        expected_args, expected_ret = _primitive_abi(entry)
        if (not isinstance(sig, core.Fun) or len(sig.args) != len(expected_args)
                or tuple(code.types[arg.value].kind.value for arg in sig.args) != expected_args
                or code.types[sig.ret.value].kind.value != expected_ret):
            raise ValueError("Native signature does not match mapped primitive ABI")
        evidence = _check_dll(entry)
        if any(value not in code.strings.value for value in identity):
            raise ValueError("Native library/name must be reserved in appendPools")
        native = core.Native()
        native.lib, native.name = [core.strRef(code.strings.value.index(value)) for value in identity]
        native.type, native.findex = core.tIndex(ti), core.fIndex(fi)
        code.natives.append(native)
        used.add(fi)
        existing.add(identity)
        receipts.append({"library": identity[0], "name": identity[1], "findex": fi, "type": ti,
                         "dll": evidence, "runtimeVerified": False})
    return receipts


def add_mtime_helper(recipe, native_findex, anchor):
    """Emit String->f64 over the reserved sys_stat; missing/error returns -1."""
    from .rea_hashlink_observer import _Function
    string, floating, integer = (recipe.type(n) for n in ("String", "f64", "i32"))
    fn = _Function(recipe, recipe.signature([string], floating))
    fn.branch("JNull", 0, target="missing")
    path = fn.field(0, "bytes")
    fn.branch("JNull", path, target="missing")
    values = fn.call(native_findex, path)
    fn.branch("JNull", values, target="missing")
    length = fn.reg(integer)
    fn.emit("ArraySize", length, values)
    fn.branch("JSLt", length, fn.integer(4), target="missing")
    timestamp = fn.reg(integer)
    fn.emit("GetArray", timestamp, values, fn.integer(3))
    result = fn.reg(floating)
    fn.emit("ToSFloat", result, timestamp)
    fn.emit("Ret", result)
    fn.label("missing")
    result = fn.reg(floating)
    fn.emit("Float", result, recipe.pool("floats", -1.0))
    fn.emit("Ret", result)
    return recipe.add("mtimeHelper", fn, anchor)

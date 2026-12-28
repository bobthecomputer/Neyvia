"""Validate hash-bound native primitive readers without allowing VM side effects."""
from __future__ import annotations

import hashlib
import json
import re

from . import rea_hashlink as hl

# Explicit local-register/field/array reads only. Native calls, callbacks,
# stores, allocation, exceptions, virtual calls and global writes are refused.
_READ_OPS = frozenset({
    "Mov", "Int", "Float", "Bool", "Null", "NullCheck", "Field", "GetThis",
    "GetArray", "SafeCast", "UnsafeCast", "Incr", "Decr", "Label", "Ret",
    "JAlways", "JNull", "JNotNull", "JTrue", "JFalse", "JEq", "JNotEq",
    "JNotLt", "JNotGte", "JSLt", "JSGte", "JULt", "JUGte",
})


def validate_readers(recipe, element_type, methods, field_names):
    if not isinstance(methods, dict) or len(methods) > 4:
        raise ValueError("Enemy readMethods must be a bounded mapping")
    if not methods:
        return {}
    source = hl.index(recipe.model)["by_findex"]
    owner = recipe.type(element_type)
    results = {}
    for key, spec in methods.items():
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", key) or key in field_names:
            raise ValueError("Enemy native reader key is invalid or duplicates a field")
        if not isinstance(spec, dict) or set(spec) not in ({"function", "name", "readOnlyFunctions"}, {"function", "name", "readOnlyFunctions", "projection"}):
            raise ValueError("Native reader needs its exact function, name and read-only body pins")
        projection = spec.get("projection", "value")
        if projection not in {"value", "present"}:
            raise ValueError("Native reader projection must be value or present")
        entry = spec["function"]
        pins = spec["readOnlyFunctions"]
        if type(entry) is not int or not isinstance(pins, dict) or not 1 <= len(pins) <= 8:
            raise ValueError("Native reader closure must contain one through eight pinned functions")
        if recipe.model["names"].get(entry) != spec["name"]:
            raise ValueError("Native reader original function identity changed")
        checked, visiting = set(), set()

        def check(findex):
            if findex in checked:
                return
            if findex in visiting or findex not in source or str(findex) not in pins:
                raise ValueError("Native reader has an unpinned, native or recursive call")
            visiting.add(findex)
            fn = source[findex]
            signature = recipe.model["types"][recipe.function(findex)[1]]
            allowed = {"obj", "virtual"} if findex == entry and projection == "present" else {"bool", "i32", "f64"}
            if list(signature.get("args", ())) != [owner] or recipe.model["types"][signature["ret"]]["kind"] not in allowed:
                raise ValueError("Native reader must take its actual owner and return the exact projected type")
            ops = fn["ops"]
            if len(ops) > 256:
                raise ValueError("Native reader exceeds the bounded inspection budget")
            digest = hashlib.sha256(json.dumps(ops, separators=(",", ":")).encode()).hexdigest()
            if pins[str(findex)] != digest:
                raise ValueError("Native reader original instruction-body pin changed")
            for name, args in ops:
                if name == "Call1":
                    if args[2] != 0:
                        raise ValueError("Native reader may call only another pinned reader on its owner")
                    check(args[1])
                elif name not in _READ_OPS:
                    raise ValueError("Native reader contains unsupported or effectful opcode: " + name)
            visiting.remove(findex)
            checked.add(findex)

        check(entry)
        if {str(n) for n in checked} != set(pins):
            raise ValueError("Native reader body pins must equal its entire call closure")
        results[key] = {"function": entry, "projection": projection}
    return results

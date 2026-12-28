"""HashLink bytecode (HLB, as embedded in a game's exe or as hlboot.dat) read into REA facts: classes with fields and
methods, every function with its name, source file and line, natives, and the call graph. Follows the HashLink VM's
own reader (hashlink src/code.c, hl_code_read), versions 2-5."""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

KINDS = ["void", "u8", "u16", "i32", "i64", "f32", "f64", "bool", "bytes", "dyn", "fun", "obj", "array", "type", "ref",
         "virtual", "dynobj", "abstract", "enum", "null", "method", "struct", "packed"]
# (name, argument count) in VM order; -1 = variable
OPS = [("Mov", 2), ("Int", 2), ("Float", 2), ("Bool", 2), ("Bytes", 2), ("String", 2), ("Null", 1),
       ("Add", 3), ("Sub", 3), ("Mul", 3), ("SDiv", 3), ("UDiv", 3), ("SMod", 3), ("UMod", 3), ("Shl", 3), ("SShr", 3),
       ("UShr", 3), ("And", 3), ("Or", 3), ("Xor", 3), ("Neg", 2), ("Not", 2), ("Incr", 1), ("Decr", 1),
       ("Call0", 2), ("Call1", 3), ("Call2", 4), ("Call3", 5), ("Call4", 6), ("CallN", -1), ("CallMethod", -1),
       ("CallThis", -1), ("CallClosure", -1), ("StaticClosure", 2), ("InstanceClosure", 3), ("VirtualClosure", 3),
       ("GetGlobal", 2), ("SetGlobal", 2), ("Field", 3), ("SetField", 3), ("GetThis", 2), ("SetThis", 2),
       ("DynGet", 3), ("DynSet", 3), ("JTrue", 2), ("JFalse", 2), ("JNull", 2), ("JNotNull", 2), ("JSLt", 3),
       ("JSGte", 3), ("JSGt", 3), ("JSLte", 3), ("JULt", 3), ("JUGte", 3), ("JNotLt", 3), ("JNotGte", 3), ("JEq", 3),
       ("JNotEq", 3), ("JAlways", 1), ("ToDyn", 2), ("ToSFloat", 2), ("ToUFloat", 2), ("ToInt", 2), ("SafeCast", 2),
       ("UnsafeCast", 2), ("ToVirtual", 2), ("Label", 0), ("Ret", 1), ("Throw", 1), ("Rethrow", 1), ("Switch", -1),
       ("NullCheck", 1), ("Trap", 2), ("EndTrap", 1), ("GetI8", 3), ("GetI16", 3), ("GetMem", 3), ("GetArray", 3),
       ("SetI8", 3), ("SetI16", 3), ("SetMem", 3), ("SetArray", 3), ("New", 1), ("ArraySize", 2), ("Type", 2),
       ("GetType", 2), ("GetTID", 2), ("Ref", 2), ("Unref", 2), ("Setref", 2), ("MakeEnum", -1), ("EnumAlloc", 2),
       ("EnumIndex", 2), ("EnumField", 4), ("SetEnumField", 3), ("Assert", 0), ("RefData", 2), ("RefOffset", 3),
       ("Nop", 0), ("Prefetch", 3), ("Asm", 3)]
CALLS = {"Call0", "Call1", "Call2", "Call3", "Call4", "CallN"}


class HLError(ValueError):
    pass


def find(data) -> int:
    """Offset of the bytecode: 0 for a bare .hl/hlboot.dat, else the HLB block inside an exe (bytes or mmap)."""
    at = 0
    while True:
        at = data.find(b"HLB", at)
        if at < 0:
            raise HLError("No HashLink bytecode (HLB header) in this file")
        if 1 <= data[at + 3] <= 5 and _plausible(data, at):
            return at
        at += 3


def _plausible(data, at: int) -> bool:
    """A real header is followed by sane counts (a stray 'HLB' in an exe is not)."""
    try:
        r = Reader(data, at + 4)
        r.uindex()
        counts = [r.uindex() for _ in range(7)]
        return 0 < counts[2] < 10_000_000 and 0 < counts[6] < 10_000_000 and all(0 <= c < 10_000_000 for c in counts)
    except (IndexError, HLError):
        return False


def probe(path: str | Path) -> dict | None:
    """Cheap check used by format detection: where the bytecode sits and its version, without parsing it."""
    import mmap
    with open(path, "rb") as f:
        if f.seek(0, 2) < 16:
            return None
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
            try:
                at = _active_offset(path, data)
            except (ValueError, IndexError):  # also a program whose headers or resources are damaged
                return None
            return {"offset": at, "version": data[at + 3], "debug": bool(Reader(data, at + 4).uindex() & 1)}


def probe_apart(path: str | Path) -> dict | None:
    """``probe`` in a reader process: a file can be made so that looking for the bytecode takes minutes."""
    from .read_apart import read_apart
    return read_apart("rea_hashlink", "probe", str(path))


def _active_offset(path, data):
    """Honor PE resource pointers; old unreferenced payload bytes may remain."""
    if data[:2] == b"MZ":
        from .rea_formats import Mapped, parse_pe
        from .rea_hashlink_pe import resource_leaves
        with Mapped(Path(path)) as mapped:
            # A resource without bytes in the file is no bytecode. Packed programs have them.
            candidates = [row for row in resource_leaves(mapped, parse_pe(mapped, layout_only=True)) if row["size"] >= 4
                          and row["offset"] is not None and data[row["offset"]:row["offset"] + 3] == b"HLB"]
            if len(candidates) > 1:
                raise HLError("PE contains multiple active HashLink resources")
            if candidates:
                at = candidates[0]["offset"]
                if not _plausible(data, at):
                    raise HLError("Active PE HashLink resource header is invalid")
                return at
    return find(data)


class Reader:
    def __init__(self, data: bytes, pos: int):
        self.d, self.p = data, pos

    def byte(self):
        b = self.d[self.p]
        self.p += 1
        return b

    def index(self):
        b = self.byte()
        if not b & 0x80:
            return b & 0x7F
        if not b & 0x40:
            v = self.byte() | ((b & 31) << 8)
        else:
            c, d, e = self.byte(), self.byte(), self.byte()
            v = ((b & 31) << 24) | (c << 16) | (d << 8) | e
        return -v if b & 0x20 else v

    def uindex(self):
        v = self.index()
        if v < 0:
            raise HLError(f"Negative index at {self.p}")
        return v

    def i32(self):
        v = struct.unpack_from("<i", self.d, self.p)[0]
        self.p += 4
        return v

    def strings(self, count):
        size = self.i32()
        block = self.d[self.p:self.p + size]
        self.p += size
        out, at = [], 0
        for _ in range(count):
            n = self.uindex()
            out.append(block[at:at + n].decode("utf-8", "replace"))
            at += n + 1
        return out


def read(path: str | Path, *, ops: bool = True) -> dict:
    data = Path(path).read_bytes()
    start = _active_offset(path, data)
    r = Reader(data, start + 3)
    version = r.byte()
    flags = r.uindex()
    debug = bool(flags & 1)
    nints, nfloats, nstrings = r.uindex(), r.uindex(), r.uindex()
    nbytes = r.uindex() if version >= 5 else 0
    ntypes, nglobals, nnatives, nfunctions = r.uindex(), r.uindex(), r.uindex(), r.uindex()
    nconstants = r.uindex() if version >= 4 else 0
    entrypoint = r.uindex()
    ints = [r.i32() for _ in range(nints)]
    floats = list(struct.unpack_from(f"<{nfloats}d", data, r.p))
    r.p += 8 * nfloats
    strings = r.strings(nstrings)
    if version >= 5:
        size = r.i32()
        r.p += size
        for _ in range(nbytes):
            r.uindex()
    files = r.strings(r.uindex()) if debug else []
    s = lambda: strings[r.uindex()]
    types = []
    for _ in range(ntypes):
        kind = r.byte()
        if kind >= len(KINDS):
            raise HLError(f"Unknown type kind {kind} at {r.p}")
        t = {"kind": KINDS[kind]}
        if t["kind"] in ("fun", "method"):
            t["args"] = [r.uindex() for _ in range(r.byte())]
            t["ret"] = r.uindex()
        elif t["kind"] in ("obj", "struct"):
            t["name"] = s()
            sup = r.index()
            t["super"] = sup if sup >= 0 else None
            t["global"] = r.uindex()
            nf, np, nb = r.uindex(), r.uindex(), r.uindex()
            t["fields"] = [(s(), r.uindex()) for _ in range(nf)]
            t["protos"] = [(s(), r.uindex(), r.index()) for _ in range(np)]
            t["bindings"] = [(r.uindex(), r.uindex()) for _ in range(nb)]
        elif t["kind"] in ("ref", "null", "packed"):
            t["of"] = r.uindex()
        elif t["kind"] == "virtual":
            t["fields"] = [(s(), r.uindex()) for _ in range(r.uindex())]
        elif t["kind"] == "abstract":
            t["name"] = s()
        elif t["kind"] == "enum":
            t["name"] = s()
            t["global"] = r.uindex()
            t["constructs"] = [(s(), [r.uindex() for _ in range(r.uindex())]) for _ in range(r.uindex())]
        types.append(t)
    globals_ = [r.uindex() for _ in range(nglobals)]
    natives = [{"lib": s(), "name": s(), "type": r.uindex(), "findex": r.uindex()} for _ in range(nnatives)]
    functions = []
    for _ in range(nfunctions):
        f = {"type": r.uindex(), "findex": r.uindex()}
        nregs, nops = r.uindex(), r.uindex()
        f["regs"] = [r.uindex() for _ in range(nregs)]
        code, spans = [], []
        for _ in range(nops):
            op_start = r.p
            op = r.byte()
            if op >= len(OPS):
                raise HLError(f"Invalid opcode {op} at {r.p}")
            name, n = OPS[op]
            if n == -1:
                if name == "Switch":
                    args = [r.uindex(), r.uindex()]
                    args += [r.uindex() for _ in range(args[1])] + [r.uindex()]
                else:
                    args = [r.index(), r.index()]
                    cnt = r.byte()
                    args += [cnt] + [r.index() for _ in range(cnt)]
            else:
                args = [r.index() for _ in range(n)]
            code.append((name, args))
            if ops:
                spans.append((op_start, r.p))
        f["nops"] = nops
        if ops:
            f["ops"] = code
            f["op_spans"] = spans
        else:
            f["calls"] = sorted({a[1] for nm, a in code if nm in CALLS})
        if debug:
            lines, i, cur, line = [], 0, -1, 0
            while i < nops:
                c = r.byte()
                if c & 1:
                    cur = ((c >> 1) << 8) | r.byte()
                elif c & 2:
                    delta, count = c >> 6, (c >> 2) & 15
                    lines += [(cur, line)] * count
                    i += count
                    line += delta
                elif c & 4:
                    line += c >> 3
                    lines.append((cur, line))
                    i += 1
                else:
                    b2, b3 = r.byte(), r.byte()
                    line = (c >> 3) | (b2 << 5) | (b3 << 13)
                    lines.append((cur, line))
                    i += 1
            if ops:
                f["debug_lines"] = lines
            f["file"], f["line"] = (files[lines[0][0]], lines[0][1]) if lines and lines[0][0] >= 0 else (None, None)
            if version >= 3:
                for _ in range(r.uindex()):
                    r.uindex(), r.index()
        functions.append(f)
    constants = [(r.uindex(), [r.uindex() for _ in range(r.uindex())]) for _ in range(nconstants)]
    # Names: every class method (proto) and static (bound to the class global's fields) names its findex.
    names = {}
    for t in types:
        if t["kind"] == "obj":
            for pname, findex, _ in t["protos"]:
                names.setdefault(findex, f"{t['name']}.{pname}")
            for field, findex in t["bindings"]:
                fname = _field_name(types, t, field)
                if fname:
                    names.setdefault(findex, f"{t['name']}.{fname}")
    for t in types:  # statics live on the class object ("$Name"): its bindings name static functions
        if t["kind"] == "obj" and t["name"].startswith("$"):
            for field, findex in t["bindings"]:
                fname = _field_name(types, t, field)
                if fname:
                    names[findex] = f"{t['name'][1:]}.{fname}"
    for n in natives:
        names[n["findex"]] = f"native {n['lib']}@{n['name']}"
    return {"offset": start, "end": r.p, "version": version, "debug": debug, "counts": {
        "ints": nints, "floats": nfloats, "strings": nstrings, "types": ntypes, "globals": nglobals,
        "natives": nnatives, "functions": nfunctions, "constants": nconstants}, "entrypoint": entrypoint,
        "strings": strings, "files": files, "types": types, "globals": globals_, "natives": natives,
        "functions": functions, "constants": constants, "names": names, "ints": ints, "floats": floats,
        "sha256": hashlib.sha256(data).hexdigest()}


def lineage(types, t) -> list[dict]:
    """The type and what it inherits from, nearest first. A damaged file can name a class as its own ancestor."""
    chain, seen = [t], {id(t)}
    while t.get("super") is not None:
        if t["super"] >= len(types) or id(types[t["super"]]) in seen:
            raise HLError(f"This HashLink code is damaged: {str(t.get('name'))[:200]} inherits from itself or from a type that is not there")
        t = types[t["super"]]
        chain.append(t)
        seen.add(id(t))
    return chain


def _field_name(types, t, index):
    """Field ``index`` counts the inherited fields first, as the VM lays objects out."""
    fields = [f for c in reversed(lineage(types, t)) for f in c.get("fields", [])]
    return fields[index][0] if 0 <= index < len(fields) else None


# ---- queries (what rea.hashlink answers) ----

def type_name(m: dict, index: int) -> str:
    """The type as text, worked out once for each type: types can name each other many times over, or in a circle."""
    known = m.setdefault("_type_names", {})
    if index not in known:
        known[index] = "..."
        name = _type_name(m, index)
        known[index] = name if len(name) <= 4000 else name[:4000] + "..."
    return known[index]


def _type_name(m: dict, index: int) -> str:
    t = m["types"][index]
    if t["kind"] in ("obj", "struct", "abstract", "enum"):
        return t["name"]
    if t["kind"] in ("ref", "null", "packed"):
        return f"{t['kind']}<{type_name(m, t['of'])}>"
    if t["kind"] in ("fun", "method"):
        return "(" + ", ".join(type_name(m, a) for a in t["args"]) + ") -> " + type_name(m, t["ret"])
    return t["kind"]


def index(m: dict) -> dict:
    """findex -> function row, plus callers and string users, built once per bytecode."""
    if "_index" in m:
        return m["_index"]
    by_findex = {f["findex"]: f for f in m["functions"]}
    callers, literal_users = {}, {}
    # v4+ compiles most string literals to String constants (global -> [bytes string index, length]) read by GetGlobal.
    string_type = next((i for i, t in enumerate(m["types"]) if t["kind"] == "obj" and t["name"] == "String"), None)
    literal_globals = {g: fields[0] for g, fields in m.get("constants") or []
                       if fields and m["globals"][g] == string_type and fields[0] < len(m["strings"])}
    for f in m["functions"]:
        for name, args in f.get("ops") or []:
            if name in CALLS:
                callers.setdefault(args[1], set()).add(f["findex"])
            elif name == "CallMethod" or name == "CallThis":
                pass  # virtual dispatch: resolved by class protos, reported as methods not edges
            elif name == "String":
                literal_users.setdefault(args[1], set()).add(f["findex"])
            elif name == "GetGlobal" and args[1] in literal_globals:
                literal_users.setdefault(literal_globals[args[1]], set()).add(f["findex"])
        for target in f.get("calls") or []:
            callers.setdefault(target, set()).add(f["findex"])
    m["_index"] = {"by_findex": by_findex, "callers": callers, "literals": literal_users, "literalGlobals": literal_globals}
    return m["_index"]


def classes(m: dict, query: str = "", limit: int = 100) -> list[dict]:
    import re
    rx = re.compile(query, re.I) if query else None
    out = []
    for t in m["types"]:
        if t["kind"] == "obj" and not t["name"].startswith("$") and (rx is None or rx.search(t["name"])):
            sup = m["types"][t["super"]]["name"] if t.get("super") is not None else None
            out.append({"name": t["name"], "super": sup, "fields": len(t["fields"]), "methods": len(t["protos"])})
    return out[:limit]


def describe_class(m: dict, name: str) -> dict:
    t = next((t for t in m["types"] if t["kind"] == "obj" and t["name"] == name), None)
    if t is None:
        raise HLError(f"No class {name}")
    idx = index(m)
    chain = [s.get("name") for s in lineage(m["types"], t)[1:]]
    static = next((x for x in m["types"] if x["kind"] == "obj" and x["name"] == "$" + name), None)
    def fn(findex):
        f = idx["by_findex"].get(findex) or {}
        return {"findex": findex, "signature": type_name(m, f["type"]) if f else None, "at": f"{f.get('file')}:{f.get('line')}" if f.get("file") else None}
    return {"name": name, "superChain": chain,
            "fields": [{"name": n, "type": type_name(m, ty)} for n, ty in t["fields"]],
            "methods": [{"name": n, **fn(fi)} for n, fi, _ in t["protos"]],
            "statics": [{"name": m["names"].get(fi, "?").split(".")[-1], **fn(fi)} for _, fi in (static or {}).get("bindings", [])]}


def describe_function(m: dict, target) -> dict:
    idx = index(m)
    if isinstance(target, str) and not target.isdigit():
        hits = [fi for fi, n in m["names"].items() if n == target or n.endswith("." + target)]
        if not hits:
            raise HLError(f"No function named {target}")
        findex = hits[0]
    else:
        findex = int(target)
    f = idx["by_findex"].get(findex)
    if f is None:
        raise HLError(f"No function {findex} (natives have no body)")
    calls = sorted({a[1] for n, a in f.get("ops") or [] if n in CALLS} | set(f.get("calls") or []))
    globs = idx["literalGlobals"]
    literals = sorted({m["strings"][a[1]] for n, a in f.get("ops") or [] if n == "String"}
                      | {m["strings"][globs[a[1]]] for n, a in f.get("ops") or [] if n == "GetGlobal" and a[1] in globs})
    return {"findex": findex, "name": m["names"].get(findex), "signature": type_name(m, f["type"]),
            "at": f"{f.get('file')}:{f.get('line')}" if f.get("file") else None, "ops": f["nops"],
            "calls": [{"findex": c, "name": m["names"].get(c)} for c in calls],
            "callers": [{"findex": c, "name": m["names"].get(c)} for c in sorted(idx["callers"].get(findex, ()))],
            "literals": literals[:50]}


def literal_users(m: dict, text: str, limit: int = 50) -> list[dict]:
    idx = index(m)
    out = []
    for si, s in enumerate(m["strings"]):
        if text.lower() in s.lower():
            for fi in sorted(idx["literals"].get(si, ())):
                out.append({"literal": s, "findex": fi, "name": m["names"].get(fi)})
    return out[:limit]


# Operand roles follow HashLink src/opcodes.h and src/jit.c (1.14).
# Dynamic method slots are not direct function indices; do not resolve them as calls.
_OPERAND_ROLES = {
    "Int": ["register", "int_index"], "Float": ["register", "float_index"],
    "Bool": ["register", "boolean"], "Bytes": ["register", "bytes_index"],
    "String": ["register", "string_index"], "StaticClosure": ["register", "function_index"],
    "InstanceClosure": ["register", "function_index", "register"],
    "VirtualClosure": ["register", "register", "method_slot"],
    "GetGlobal": ["register", "global_index"], "SetGlobal": ["global_index", "register"],
    "Field": ["register", "register", "field_index"],
    "SetField": ["register", "field_index", "register"],
    "GetThis": ["register", "field_index"], "SetThis": ["field_index", "register"],
    "DynGet": ["register", "register", "string_index"],
    "DynSet": ["register", "string_index", "register"],
    "Type": ["register", "type_index"], "EnumAlloc": ["register", "constructor_index"],
    "EnumField": ["register", "register", "constructor_index", "enum_field_index"],
    "SetEnumField": ["register", "enum_field_index", "register"],
    "EndTrap": ["boolean"], "RefOffset": ["register", "register", "register"],
    "Prefetch": ["register", "prefetch_field", "prefetch_mode"],
    "Asm": ["asm_mode", "asm_operand", "asm_operand"],
}


def _operand_roles(name, args):
    if name in CALLS:
        return (["register", "function_index", "argument_count"] + ["register"] * args[2]
                if name == "CallN" else ["register", "function_index"] + ["register"] * (len(args) - 2))
    if name in ("CallMethod", "CallThis", "CallClosure", "MakeEnum"):
        target = {"CallMethod": "method_slot", "CallThis": "method_slot",
                  "CallClosure": "register", "MakeEnum": "constructor_index"}[name]
        return ["register", target, "argument_count"] + ["register"] * args[2]
    if name == "Switch":
        # The final encoded value marks the end of the switch, not its default branch.
        # A selector outside the table falls through to the next instruction.
        return ["register", "case_count"] + ["jump_offset"] * args[1] + ["switch_end_offset"]
    if name.startswith("J") or name == "Trap":
        return ["register"] * (len(args) - 1) + ["jump_offset"]
    return _OPERAND_ROLES.get(name, ["register"] * len(args))


def _instruction_operand(m, f, op_index, position, kind, value):
    out = {"position": position, "kind": kind, "value": value}
    if kind == "register":
        valid = 0 <= value < len(f["regs"])
        out["valid"] = valid
        if valid:
            ti = f["regs"][value]
            out.update(typeIndex=ti, type=type_name(m, ti))
    elif kind in ("jump_offset", "switch_end_offset"):
        out["targetIndex"] = op_index + 1 + value
        out["valid"] = 0 <= out["targetIndex"] < f["nops"] or (kind == "switch_end_offset" and out["targetIndex"] == f["nops"])
    elif kind == "function_index":
        out["name"] = m["names"].get(value)
        out["valid"] = value in index(m)["by_findex"] or any(n["findex"] == value for n in m["natives"])
    elif kind == "global_index":
        out["valid"] = 0 <= value < len(m["globals"])
        if out["valid"]:
            ti = m["globals"][value]
            out.update(typeIndex=ti, type=type_name(m, ti))
    elif kind == "type_index":
        out["valid"] = 0 <= value < len(m["types"])
        if out["valid"]:
            out["type"] = type_name(m, value)
    elif kind in ("int_index", "float_index", "string_index", "bytes_index"):
        # Before v5, OBytes indexes the string table; v5+ has a separate byte pool.
        pool = {"int_index": "ints", "float_index": "floats", "string_index": "strings",
                "bytes_index": "strings" if m["version"] < 5 else None}[kind]
        if pool is not None:
            values = m[pool]
            out["valid"] = 0 <= value < len(values)
            if out["valid"]:
                resolved = values[value]
                out["resolved"] = resolved[:256] if isinstance(resolved, str) else resolved
                if isinstance(resolved, str) and len(resolved) > 256:
                    out["resolvedTruncated"] = True
    elif kind == "field_index":
        name, args = f["ops"][op_index]
        receiver = {"Field": args[1], "SetField": args[0], "GetThis": 0, "SetThis": 0}.get(name)
        if receiver is not None and 0 <= receiver < len(f["regs"]):
            ti = f["regs"][receiver]
            t = m["types"][ti]
            out["receiverRegister"] = receiver
            out["receiverType"] = type_name(m, ti)
            if t["kind"] in ("obj", "struct"):
                out["name"] = _field_name(m["types"], t, value)
            elif t["kind"] == "virtual" and 0 <= value < len(t["fields"]):
                out["name"] = t["fields"][value][0]
    return out


def describe_instructions(m: dict, target, offset: int = 0, limit: int = 100) -> dict:
    """A bounded page of decoded instructions. Indices are zero based; spans are absolute file bytes.

    Raw args are preserved beside typed operands. No runtime receiver or virtual dispatch target is inferred.
    Per-op source locations exist only when decoded from the file's debug table.
    """
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise HLError("Instruction offset must be a non-negative integer")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise HLError("Instruction limit must be an integer from 1 to 500")
    description = describe_function(m, target)
    f = index(m)["by_findex"][description["findex"]]
    if "ops" not in f:
        raise HLError("Instructions require read(ops=True); reload this bytecode with instructions")
    rows, registers = [], set()
    opcode_indices = {name: i for i, (name, _) in enumerate(OPS)}
    for i in range(offset, min(offset + limit, f["nops"])):
        name, args = f["ops"][i]
        operands = [_instruction_operand(m, f, i, j, kind, value)
                    for j, (kind, value) in enumerate(zip(_operand_roles(name, args), args))]
        registers.update(o["value"] for o in operands if o["kind"] == "register" and o.get("valid"))
        row = {"index": i, "opcode": opcode_indices[name], "name": name, "args": list(args), "operands": operands}
        if "op_spans" in f:
            begin, end = f["op_spans"][i]
            row.update(byteOffset=begin, byteEnd=end, byteLength=end - begin)
        if "debug_lines" in f:
            file_index, line = f["debug_lines"][i]
            row["source"] = {"file": m["files"][file_index], "line": line} if 0 <= file_index < len(m["files"]) else None
        rows.append(row)
    next_offset = offset + len(rows)
    return {"findex": f["findex"], "name": description["name"], "signature": description["signature"],
            "at": description["at"], "ops": f["nops"], "registerCount": len(f["regs"]),
            "registers": [{"index": r, "typeIndex": f["regs"][r], "type": type_name(m, f["regs"][r])}
                          for r in sorted(registers)],
            "registerScope": "registers referenced by this page", "offset": offset, "limit": limit,
            "nextOffset": next_offset if next_offset < f["nops"] else None, "instructions": rows,
            "sha256": m.get("sha256"), "bytecodeVersion": m["version"],
            "limitations": ["Virtual method slots and closures require runtime receivers; direct targets are not inferred.",
                            "Instruction decoding does not prove runtime behavior or patch loadability."]}

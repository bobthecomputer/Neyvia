"""SHA-bound workspace HashLink edits using a pinned MIT crashlink serializer.

This builds bytecode; it does not execute it or claim a successful game run. The
manifest is data, never Python. Existing instructions are preserved unless an
operation explicitly replaces them. Insertions relocate relative branches.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.machinery
import importlib.util
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import sys
import threading
import types

SCHEMA = "neyvia.hashlink.patch.v1"
TOOLCHAIN_COMMIT = "a7e5a0f26ed8fcaefac690132d234464c6baf266"
_PIN = {
    "core.py": "c44c02d147583950c74f474902098c804c5c7951d90d0475b87e4ac3ee324b00",
    "opcodes.py": "e326842059b953fcc099aac12ae72c713a31a25ad5aa58d3c178b800bb10baef",
    "errors.py": "a52ae207ac58ed81c32b6c002ab3c98fa3c987a2e164a2fd87f692fd5c761b42",
    "globals.py": "cfb41212774ecc6cc7aa1f2b096d87eca81f2354d39879224e2df235cb8259ae",
}
_LOAD_LOCK = threading.Lock()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def checked_paths(input_path, expected_sha256, workspace, output_path):
    """Return (source, destination, original bytes); fail before any write."""
    if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise ValueError("expectedSha256 is required and must be a SHA-256")
    root = Path(workspace).resolve(strict=True)
    source = Path(input_path).resolve(strict=True)
    if not root.is_dir() or not source.is_file():
        raise ValueError("Workspace must be a directory and source a file")
    candidate = Path(output_path)
    if not candidate.is_absolute():
        candidate = root / candidate
    destination = candidate.resolve(strict=False)
    if not destination.is_relative_to(root) or destination == root:
        raise ValueError("Output must stay inside the workspace, including symlink targets")
    if destination == source or destination.exists() or candidate.is_symlink():
        raise ValueError("Output must be new; input and existing files cannot be overwritten")
    if not destination.parent.is_dir():
        raise ValueError("Output parent must already exist inside the workspace")
    original = source.read_bytes()
    if _sha(original) != expected_sha256.lower():
        raise ValueError("Source SHA-256 mismatch; no output written")
    return source, destination, original


def publish_output(source, destination, original_bytes, result):
    """Exclusive-create a checked destination, checking source before and after."""
    source, destination = Path(source), Path(destination)
    original_sha = _sha(original_bytes)
    if _sha(source.read_bytes()) != original_sha:
        raise ValueError("Source changed while building; output refused")
    # Resolve once more immediately before exclusive creation to catch path changes.
    if destination.resolve(strict=False) != destination:
        raise ValueError("Output path changed during build")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(destination, flags, 0o600)
    except FileExistsError as exc:
        raise ValueError("Output exists; overwrite refused") from exc
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(result)
        stream.flush()
        os.fsync(stream.fileno())
    if _sha(source.read_bytes()) != original_sha:
        raise ValueError("Source changed during publication; candidate is not certified")
    actual = destination.read_bytes()
    if actual != result:
        raise ValueError("Output read-back mismatch; candidate is not certified")
    return {"inputPath": str(source), "inputSha256": original_sha,
            "outputPath": str(destination), "outputSha256": _sha(actual),
            "outputBytes": len(actual), "originalUnchanged": True, "outputReadBack": True}


def _toolchain(toolchain_root=None):
    location = toolchain_root or os.environ.get("NEYVIA_HASHLINK_TOOLCHAIN") or Path(__file__).parent / "vendor" / "hashlink_crashlink"
    folder = Path(location).resolve(strict=True) / "crashlink"
    pinned_sources = {}
    for name, digest in _PIN.items():
        pinned_sources[name] = (folder / name).read_bytes()
        if _sha(pinned_sources[name]) != digest:
            raise ValueError(f"Pinned crashlink source mismatch: {name}")
    # Avoid crashlink.__init__, which imports unrelated decompilers and plugins.
    # Only these four hash-checked upstream modules are loaded.
    alias = "_neyvia_crashlink_" + TOOLCHAIN_COMMIT
    with _LOAD_LOCK:
        package = sys.modules.get(alias)
        if package is not None and package.__path__ != [str(folder)]:
            raise ValueError("Pinned toolchain was already loaded from a different location")
        if package is None:
            package = types.ModuleType(alias)
            package.__path__ = [str(folder)]
            package.__package__ = alias
            sys.modules[alias] = package
            class PinnedSourceLoader(importlib.machinery.SourceFileLoader):
                def get_code(self, fullname):
                    # A timestamp-valid .pyc must not bypass source SHA pinning.
                    return self.source_to_code(pinned_sources[Path(self.path).name], self.path)
            for filename in ("errors.py", "globals.py", "opcodes.py", "core.py"):
                module_name = alias + "." + filename[:-3]
                loader = PinnedSourceLoader(module_name, str(folder / filename))
                specification = importlib.util.spec_from_loader(module_name, loader)
                module = importlib.util.module_from_spec(specification)
                sys.modules[module_name] = module
                try:
                    loader.exec_module(module)
                except BaseException:
                    for suffix in ("", ".errors", ".globals", ".opcodes", ".core"):
                        sys.modules.pop(alias + suffix, None)
                    raise
        core = sys.modules[alias + ".core"]
        core.USE_TQDM = False
        return core, sys.modules[alias + ".opcodes"].opcodes


def _integer(value, label):
    if type(value) is not int or not -0x20000000 < value < 0x20000000:
        raise ValueError(f"{label} must be a bounded integer")
    return value


def _decode(core, raw):
    stream = BytesIO(raw)
    code = core.Bytecode().deserialise(stream, search_magic=False, init_globals=False)
    if stream.tell() != len(raw):
        raise ValueError("Trailing data after HLB block; use exact extraction rather than silently truncating")
    return code


def _spec(op, schemas):
    return {"op": op.op, "args": [
        [item.value for item in op.df[name].value] if kind in ("Regs", "JumpOffsets") else op.df[name].value
        for name, kind in schemas[op.op].items()]}


def _opcode(spec, core, schemas):
    if not isinstance(spec, dict) or set(spec) != {"op", "args"}:
        raise ValueError("Instruction must contain exactly op and args")
    name, args = spec["op"], spec["args"]
    if name not in schemas or not isinstance(args, list) or len(args) != len(schemas[name]):
        raise ValueError("Unknown opcode or wrong operand count")
    fields = {}
    for (key, kind), value in zip(schemas[name].items(), args):
        cls = core.Opcode.TYPE_MAP[kind]
        if kind in ("Regs", "JumpOffsets"):
            if not isinstance(value, list) or len(value) > (255 if kind == "Regs" else 65536):
                raise ValueError("Invalid or oversized instruction operand list")
            field = cls()
            item_cls = core.Reg if kind == "Regs" else core.VarInt
            field.value = [item_cls(_integer(item, key)) for item in value]
        else:
            field = cls()
            field.value = _integer(value, key)
        fields[key] = field
    op = core.Opcode(op=name, df=fields)
    try:
        op.validate()
    except Exception as exc:
        raise ValueError(f"Invalid opcode schema: {exc}") from exc
    return op


def _names(code, core):
    names = {}
    for typ in code.types:
        obj = typ.definition
        if not isinstance(obj, core.Obj):
            continue
        owner = code.strings.value[obj.name.value]
        if not owner.startswith("$"):
            for proto in obj.protos:
                names.setdefault(proto.findex.value, owner + "." + code.strings.value[proto.name.value])
        lineage, current = [], obj
        while current is not None:
            lineage.append(current)
            current = code.types[current.super.value].definition if current.super.value >= 0 else None
        fields = [field for item in reversed(lineage) for field in item.fields]
        for binding in obj.bindings:
            if not 0 <= binding.field.value < len(fields):
                raise ValueError("Invalid object binding field")
            name = owner.lstrip("$") + "." + code.strings.value[fields[binding.field.value].name.value]
            if owner.startswith("$"):
                names[binding.findex.value] = name
            else:
                names.setdefault(binding.findex.value, name)
    return names


def _typed(op, function, code, core):
    """Conservative type checks for changed instructions, beyond wire validation."""
    name, df = op.op, op.df
    if name == "EndTrap":
        # HashLink OEndTrap carries a pop flag; upstream labels it Reg.
        if df["exc"].value not in (0, 1):
            raise ValueError("EndTrap pop flag must be zero or one")
        return
    nregs = len(function.regs)
    for value in df.values():
        if isinstance(value, core.Reg) and not 0 <= value.value < nregs:
            raise ValueError("Instruction register out of range")
        if isinstance(value, core.Regs) and any(not 0 <= reg.value < nregs for reg in value.value):
            raise ValueError("Instruction argument register out of range")
    def reg(key):
        return function.regs[df[key].value].value
    def kind(key):
        return code.types[reg(key)].kind.value
    def same(*keys):
        if len({reg(key) for key in keys}) != 1:
            raise ValueError(f"{name} requires matching register types")
    def compatible(source, destination):
        if source == destination:
            return True
        # Existing game code passes object and closure pointers to HDYN slots.
        # Both preserve their pointer ABI; neither uses scalar OToDyn boxing.
        if code.types[source].kind.value in {10, 11} and code.types[destination].kind.value == 9:
            return True
        current = code.types[source].definition
        while isinstance(current, core.Obj) and current.super.value >= 0:
            source = current.super.value
            if source == destination:
                return True
            current = code.types[source].definition
        return False
    def fields(type_index):
        obj = code.types[type_index].definition
        if isinstance(obj, core.Virtual):
            # HVirtual records declare their complete field table directly;
            # unlike HObj, they have no superclass fields to prepend.
            return list(obj.fields)
        if not isinstance(obj, core.Obj):
            raise ValueError("Field access requires an object, struct or virtual register")
        ancestry = []
        while obj is not None:
            ancestry.append(obj)
            obj = code.types[obj.super.value].definition if obj.super.value >= 0 else None
        return [f for ancestor in reversed(ancestry) for f in ancestor.fields]
    if name in {"Nop", "Label", "JAlways"}:
        return
    if name == "EnumIndex":
        if kind("dst") != 3 or not isinstance(code.types[reg("value")].definition, core.Enum):
            raise ValueError("EnumIndex requires i32 destination and exact enum source")
    elif name == "EnumField":
        source, destination = reg("value"), reg("dst")
        if any(type(ti) is not int or not 0 <= ti < len(code.types) for ti in (source, destination)):
            raise ValueError("EnumField register type index out of range")
        enum_type = code.types[source]
        if enum_type.kind.value != 18 or not isinstance(enum_type.definition, core.Enum):
            raise ValueError("EnumField requires a nominal enum source")
        construct, field = df["construct"].value, df["field"].value
        if type(construct) is not int or not 0 <= construct < len(enum_type.definition.constructs):
            raise ValueError("EnumField constructor index out of range")
        parameters = enum_type.definition.constructs[construct].params
        if type(field) is not int or not 0 <= field < len(parameters):
            raise ValueError("EnumField constructor field index out of range")
        expected = parameters[field].value
        if type(expected) is not int or not 0 <= expected < len(code.types):
            raise ValueError("EnumField parameter type index out of range")
        if code.types[expected].kind.value == 0 or destination != expected:
            raise ValueError("EnumField destination must exactly match its constructor field type")
    elif name == "Mov":
        # Shipped HVirtual-to-HDYN Mov instructions preserve the VM pointer.
        # Keep this explicit conversion separate from call-argument widening.
        virtual_to_dynamic = kind("src") == 15 and kind("dst") == 9
        if not compatible(reg("src"), reg("dst")) and not virtual_to_dynamic:
            raise ValueError("Mov register types are incompatible")
    elif name == "Bool":
        if kind("dst") != 7 or df["value"].value not in (0, 1):
            raise ValueError("Bool requires bool destination and value 0 or 1")
    elif name in {"Int", "Float", "String", "Bytes"}:
        allowed = {"Int": {1, 2, 3}, "Float": {5, 6}, "String": {8}, "Bytes": {8}}[name]
        if kind("dst") not in allowed:
            raise ValueError(f"{name} destination type mismatch")
    elif name in {"JTrue", "JFalse"}:
        if kind("cond") != 7:
            raise ValueError("Boolean branch requires bool register")
    elif name in {"Call0", "Call1", "Call2", "Call3", "Call4", "CallN"}:
        from .rea_hashlink_build_diagnostics import function_target
        target = function_target(code, df["fun"].value)
        if target is None:
            raise ValueError("Call target does not exist")
        signature = code.types[target.type.value].definition
        arguments = df["args"].value if name == "CallN" else [df["arg" + str(i)] for i in range(int(name[-1]))]
        if len(arguments) != len(signature.args) or any(not compatible(function.regs[r.value].value, t.value) for r, t in zip(arguments, signature.args)):
            raise ValueError("Call argument types/count must exactly match target signature")
        if reg("dst") != signature.ret.value:
            raise ValueError("Call destination must match target return type")
    elif name in {"MakeEnum", "CallMethod", "CallClosure"}:
        from .rea_hashlink_build_varargs import make_enum, call_method, call_closure
        validator = {"MakeEnum": make_enum, "CallMethod": call_method, "CallClosure": call_closure}[name]
        validator(op, function, code, core, compatible)
    elif name == "StaticClosure":
        from .rea_hashlink_build_diagnostics import function_target
        target = function_target(code, df["fun"].value)
        if target is None:
            raise ValueError("StaticClosure target does not exist")
        if code.types[target.type.value].kind.value != 10 or reg("dst") != target.type.value:
            raise ValueError("StaticClosure destination must exactly match target function type")
    elif name == "InstanceClosure":
        # Native Pad.__constructor__2471@2 binds its receiver and removes only
        # the first target argument from the resulting closure signature.
        from .rea_hashlink_build_diagnostics import function_target
        target = function_target(code, df["fun"].value)
        if target is None:
            raise ValueError("InstanceClosure target does not exist")
        target_type = code.types[target.type.value]
        destination_type = code.types[reg("dst")]
        if target_type.kind.value != 10 or destination_type.kind.value != 10:
            raise ValueError("InstanceClosure target and destination must be function types")
        signature, destination = target_type.definition, destination_type.definition
        if (not signature.args or kind("obj") not in {11, 15}
                or not compatible(reg("obj"), signature.args[0].value)):
            raise ValueError("InstanceClosure receiver must match its mapped first argument")
        if ([arg.value for arg in destination.args] != [arg.value for arg in signature.args[1:]]
                or destination.ret.value != signature.ret.value):
            raise ValueError("InstanceClosure destination must match the exact bound target signature")
    elif name in {"Throw", "Rethrow"}:
        if kind("exc") != 9:
            raise ValueError("Thrown exception register must be dynamic")
    elif name == "Ret":
        if reg("ret") != code.types[function.type.value].definition.ret.value:
            raise ValueError("Return register type mismatch")
    elif name in {"JEq", "JNotEq", "JSLt", "JSGte", "JSGt", "JSLte", "JULt", "JUGte", "JNotLt", "JNotGte"}:
        same("a", "b")
        if name not in {"JEq", "JNotEq"} and kind("a") not in {1, 2, 3, 4, 5, 6}:
            raise ValueError("Ordered branch requires numeric registers")
        if name in {"JULt", "JUGte"} and kind("a") not in {1, 2, 3, 4}:
            raise ValueError("Unsigned branch requires integer registers")
    elif name in {"Incr", "Decr", "Neg", "Not"}:
        if name in {"Neg", "Not"}:
            same("dst", "src")
        allowed = {7} if name == "Not" else {1, 2, 3, 4, 5, 6}
        if kind("dst") not in allowed:
            raise ValueError("Unary instruction register type mismatch")
    elif name in {"Ref", "Unref", "Setref"}:
        reference_key, value_key = {"Ref": ("dst", "src"), "Unref": ("src", "dst"), "Setref": ("dst", "value")}[name]
        reference_type = code.types[reg(reference_key)]
        if reference_type.kind.value != 14 or reference_type.definition.type.value != reg(value_key):
            raise ValueError("Reference instruction requires matching ref<T> and T registers")
    elif name in {"Field", "SetField", "GetThis", "SetThis"}:
        obj_type = function.regs[0].value if name in {"GetThis", "SetThis"} else reg("obj")
        field_list = fields(obj_type)
        field = df["field"].value
        if not 0 <= field < len(field_list):
            raise ValueError("Object field index out of range")
        field_type = field_list[field].type.value
        if name in {"Field", "GetThis"}:
            valid = compatible(field_type, reg("dst"))
        else:
            valid = compatible(reg("src"), field_type)
        if not valid:
            raise ValueError("Object field register type mismatch")
    elif name in {"GetGlobal", "SetGlobal"}:
        index = df["global"].value
        if not 0 <= index < len(code.global_types):
            raise ValueError("Global reference out of range")
        global_type = code.global_types[index].value
        if not (compatible(global_type, reg("dst")) if name == "GetGlobal" else compatible(reg("src"), global_type)):
            raise ValueError("Global register type mismatch")
    elif name == "New":
        if kind("dst") not in {11, 16, 21}:
            raise ValueError("New requires object, dynamic object or struct destination")
    elif name == "EnumAlloc":
        destination_type = code.types[reg("dst")]
        construct = df["construct"].value
        if destination_type.kind.value != 18 or not 0 <= construct < len(destination_type.definition.constructs):
            raise ValueError("EnumAlloc destination or constructor invalid")
        if destination_type.definition.constructs[construct].params:
            raise ValueError("EnumAlloc only supports parameterless constructors")
    elif name == "ArraySize":
        if kind("array") != 12 or kind("dst") != 3:
            raise ValueError("ArraySize requires raw array source and i32 destination")
    elif name == "GetArray":
        # HARRAY does not encode its element type. Shipped code uses both the
        # std/sys_stat i32-array ABI and pointer arrays of dynamic objects.
        if kind("array") != 12 or kind("index") != 3 or kind("dst") not in {3, 9}:
            raise ValueError("GetArray requires raw array, i32 index and i32 or dynamic destination")
    elif name == "SetArray":
        # Every shipped SetArray stores a pointer (obj, virtual, dyn, enum,
        # type, null, fun, abstract, bytes); scalar arrays go through SetMem.
        if kind("array") != 12 or kind("index") != 3 or kind("src") not in {8, 9, 10, 11, 13, 15, 17, 18, 19}:
            raise ValueError("SetArray requires raw array, i32 index and pointer source")
    elif name == "Type":
        if kind("dst") != 13 or not 0 <= df["ty"].value < len(code.types):
            raise ValueError("Type requires a type destination and an existing type")
    elif name in {"GetMem", "SetMem"}:
        value_key = "dst" if name == "GetMem" else "src"
        # Original hxd.Pad.syncPads2469@136 writes f64 at index<<3;
        # byte offsets remain i32 for both original scalar memory ABIs.
        if kind("bytes") != 8 or kind("index") != 3 or kind(value_key) not in {3, 6}:
            raise ValueError("Memory instruction requires bytes, i32 byte offset and mapped i32/f64 value")
    elif name == "Null":
        if kind("dst") not in {8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20}:
            raise ValueError("Null requires a nullable destination")
    elif name in {"NullCheck", "JNull", "JNotNull"}:
        if kind("reg") not in {8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20}:
            raise ValueError("Null check requires a nullable register")
    elif name in {"ToSFloat", "ToUFloat", "ToInt"}:
        sources = {1, 2, 3, 4} if name == "ToUFloat" else {1, 2, 3, 4, 5, 6}
        destinations = {1, 2, 3, 4} if name == "ToInt" else {5, 6}
        if kind("src") not in sources or kind("dst") not in destinations:
            raise ValueError("Numeric conversion requires supported primitive registers")
    elif name == "Trap":
        if kind("exc") != 9:
            raise ValueError("Trap exception register must be dynamic")
    elif name == "ToDyn":
        if kind("dst") == 19:
            nullable = code.types[reg("dst")].definition
            if kind("src") not in {1, 2, 3, 4, 5, 6, 7} or nullable.type.value != reg("src"):
                raise ValueError("Nullable boxing requires its exact primitive source type")
            return
        if kind("dst") != 9:
            raise ValueError("ToDyn requires dynamic or matching nullable primitive destination")
        if kind("src") == 11:
            raise ValueError("Object-to-dynamic conversion must preserve its pointer; use Mov")
    elif name == "ToVirtual":
        if not isinstance(code.types[reg("dst")].definition, core.Virtual) or kind("src") not in {9, 11, 15, 16}:
            raise ValueError("ToVirtual requires a virtual destination and dynamic/object source")
    elif name == "UnsafeCast":
        # The mapped native scene traversal casts raw dynamic-array pointers
        # back to HObj instances. Do not admit scalar reinterpretations.
        if kind("src") != 9 or kind("dst") != 11:
            raise ValueError("UnsafeCast is limited to mapped dynamic-to-object pointer casts")
    elif name == "SafeCast":
        if kind("dst") == 0 or kind("src") == 0:
            raise ValueError("SafeCast cannot use void registers")
    elif name in {"Add", "Sub", "Mul", "SDiv", "UDiv", "SMod", "UMod", "Shl", "SShr", "UShr", "And", "Or", "Xor"}:
        same("dst", "a", "b")
        allowed = {1, 2, 3, 4, 5, 6} if name in {"Add", "Sub", "Mul", "SDiv", "SMod"} else {1, 2, 3, 4}
        if kind("dst") not in allowed:
            raise ValueError("Arithmetic requires numeric registers")
    else:
        raise ValueError(f"Changed opcode {name} has no conservative type validator yet")


def _append_pools(code, pools, core):
    if not isinstance(pools, dict) or set(pools) - {"strings", "ints", "floats"}:
        raise ValueError("appendPools accepts only strings, ints and floats")
    counts = {}
    for kind, values in pools.items():
        if not isinstance(values, list) or len(values) > 65536:
            raise ValueError("Pool additions must be bounded lists")
        counts[kind] = len(values)
        for value in values:
            if kind == "strings":
                if not isinstance(value, str) or "\x00" in value or len(value.encode("utf-8")) > 1048576:
                    raise ValueError("String pool entries must be bounded strings without NUL")
                code.strings.value.append(value)
            elif kind == "ints":
                if type(value) is not int or not -(2**31) <= value < 2**31:
                    raise ValueError("Integer pool entries must be signed int32")
                entry = core.SerialisableInt()
                entry.signed, entry.value = True, value
                code.ints.append(entry)
            else:
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError("Float pool entries must be finite float64 numbers")
                entry = core.SerialisableF64()
                entry.value = float(value)
                code.floats.append(entry)
    return counts


# The generated-function count is review policy, not a HashLink limit: code.c
# reads nfunctions as a 29-bit index and module.c sizes its function tables
# from it, so generated functions are ordinary entries after the ~38k original
# ones. 512 stays the default; a manifest opts in to more with
# "functionBudget" (hash-bound through manifestSha256). The aggregate
# instruction/register budget below still bounds the real work.
FUNCTION_BUDGET_DEFAULT, FUNCTION_BUDGET_MAXIMUM = 512, 2048


def _add_functions(code, additions, names, functions, core, schemas, budget=FUNCTION_BUDGET_DEFAULT):
    # Independent modules need many small callbacks. Bound their total work as
    # well as their count, rather than permitting 256 maximum-size functions.
    if not isinstance(additions, list) or len(additions) > budget:
        raise ValueError(f"addFunctions must be a bounded list (maximum {budget})")
    total_ops = total_registers = 0
    for addition in additions:
        if isinstance(addition, dict):
            if isinstance(addition.get("ops"), list):
                total_ops += len(addition["ops"])
            if isinstance(addition.get("registers"), list):
                total_registers += len(addition["registers"])
    if total_ops > 262144 or total_registers > 131072:
        raise ValueError("addFunctions exceeds aggregate instruction/register budget")
    new = []
    used = set(functions) | {f.findex.value for f in code.natives}
    for addition in additions:
        if not isinstance(addition, dict) or set(addition) != {"findex", "type", "registers", "ops", "debugFrom"}:
            raise ValueError("New function requires findex, type, registers, ops and debugFrom")
        fi, ti = _integer(addition["findex"], "findex"), _integer(addition["type"], "function type")
        if fi != len(used) or fi in used or not 0 <= ti < len(code.types) or not isinstance(code.types[ti].definition, core.Fun):
            raise ValueError("New function identity/type invalid or already used")
        used.add(fi)
        registers, specs = addition["registers"], addition["ops"]
        if not isinstance(registers, list) or len(registers) > 4096 or not isinstance(specs, list) or not 0 < len(specs) <= 16384:
            raise ValueError("New function registers/instructions must be bounded lists")
        if any(not 0 <= _integer(t, "register type") < len(code.types) for t in registers):
            raise ValueError("New function register type out of range")
        signature = code.types[ti].definition
        if registers[:len(signature.args)] != [t.value for t in signature.args]:
            raise ValueError("New function initial registers must match signature arguments")
        function = core.Function()
        function.findex, function.type = core.fIndex(fi), core.tIndex(ti)
        function.regs = [core.tIndex(t) for t in registers]
        function.ops = [_opcode(spec, core, schemas) for spec in specs]
        function.has_debug, function.version = code.has_debug_info, code.version.value
        debug = addition["debugFrom"]
        if code.has_debug_info:
            if not isinstance(debug, dict) or set(debug) != {"function", "op"}:
                raise ValueError("New function needs exact existing debug anchor")
            identity = debug["function"]
            if not isinstance(identity, dict) or set(identity) != {"name", "findex"} or names.get(identity["findex"]) != identity["name"]:
                raise ValueError("New function debug identity mismatch")
            anchor_function = functions.get(identity["findex"])
            at = _integer(debug["op"], "debug op")
            if anchor_function is None or not 0 <= at < len(anchor_function.ops):
                raise ValueError("New function debug anchor out of range")
            function.debuginfo = core.DebugInfo()
            function.debuginfo.value = [anchor_function.debuginfo.value[at]] * len(function.ops)
            function.assigns, function.nassigns = [], core.VarInt(0)
        elif debug is not None:
            raise ValueError("debugFrom must be null for a non-debug HLB")
        code.functions.append(function)
        functions[fi] = function
        new.append(function)
    # Register all additions before validating calls, allowing mutual references.
    from .rea_hashlink_build_diagnostics import validate
    validate(((function, function.ops) for function in new), code, core, _typed)
    return len(new)


def _relocate(function, start, count, schemas, *, intercept_branch_targets=False):
    # Default keeps exact original targets. Instrumentation may explicitly
    # intercept branches landing on its boundary; later targets still shift.
    for pc, op in enumerate(function.ops):
        new_pc = pc + (count if pc >= start else 0)
        for key, kind in schemas[op.op].items():
            if kind not in ("JumpOffset", "JumpOffsets"):
                continue
            offsets = op.df[key].value if kind == "JumpOffsets" else [op.df[key]]
            for offset in offsets:
                target = pc + 1 + offset.value
                shift = target > start or (target == start and not intercept_branch_targets)
                new_target = target + (count if shift else 0)
                offset.value = new_target - new_pc - 1


def patch_hlb_bytes(raw, manifest, *, toolchain_root=None):
    """Return (validated HLB bytes, receipt). Never writes or executes input."""
    if not isinstance(raw, bytes) or raw[:3] != b"HLB":
        raise ValueError("Expected a raw HLB block; use PE adapter for executable input")
    if (not isinstance(manifest, dict) or not {"schema", "operations"} <= manifest.keys()
            or set(manifest) - {"schema", "operations", "appendPools", "appendGlobals", "addFunctions", "appendNatives", "stripDebug", "functionBudget"}
            or manifest["schema"] != SCHEMA):
        raise ValueError("Expected neyvia.hashlink.patch.v1 manifest")
    if type(manifest.get("stripDebug", False)) is not bool:
        raise ValueError("stripDebug must be an explicit boolean")
    budget = manifest.get("functionBudget", FUNCTION_BUDGET_DEFAULT)
    if type(budget) is not int or not FUNCTION_BUDGET_DEFAULT <= budget <= FUNCTION_BUDGET_MAXIMUM:
        raise ValueError("functionBudget must be an integer from 512 to 2048")
    operations = manifest["operations"]
    if not isinstance(operations, list) or len(operations) > 256:
        raise ValueError("operations must be a bounded list")
    for operation in operations:
        if isinstance(operation, dict) and "interceptBranchTargets" in operation:
            if type(operation["interceptBranchTargets"]) is not bool:
                raise ValueError("interceptBranchTargets must be an explicit boolean")
            if operation.get("kind") != "insert_ops":
                raise ValueError("interceptBranchTargets applies only to insert_ops")
    from .rea_hashlink_native_imports import append_natives, validate_records
    validate_records(manifest.get("appendNatives", []))
    core, schemas = _toolchain(toolchain_root)
    try:
        code = _decode(core, raw)
        names = _names(code, core)
        functions = {f.findex.value: f for f in code.functions}
        pools_added = _append_pools(code, manifest.get("appendPools", {}), core)
        natives_added = append_natives(code, manifest.get("appendNatives", []), core)
        globals_added = manifest.get("appendGlobals", [])
        if not isinstance(globals_added, list) or len(globals_added) > 65536:
            raise ValueError("appendGlobals must be a bounded list of existing type indices")
        for ti in globals_added:
            if not 0 <= _integer(ti, "global type") < len(code.types) or code.types[ti].kind.value == 0:
                raise ValueError("New global type out of range or void")
            code.global_types.append(core.tIndex(ti))
        functions_added = _add_functions(code, manifest.get("addFunctions", []), names, functions, core, schemas, budget)
        changes = []
        for operation in operations:
            if not isinstance(operation, dict) or operation.get("kind") not in {"replace_ops", "insert_ops"}:
                raise ValueError("Unsupported patch operation")
            required = {"kind", "function", "start", "expected", "replacement"}
            if not required <= operation.keys() or set(operation) - required - {"appendRegisters", "interceptBranchTargets"}:
                raise ValueError("Invalid patch operation fields")
            identity = operation["function"]
            if not isinstance(identity, dict) or set(identity) != {"name", "findex"}:
                raise ValueError("Function requires exact name and findex")
            fi = _integer(identity["findex"], "findex")
            # Retail closures have no binding/proto name. They are named null and
            # accepted only when the pinned image really has no name for findex;
            # the exact expected opcodes below remain the body identity check.
            if fi not in functions or names.get(fi) != identity["name"] or identity["name"] == "":
                raise ValueError("Function identity precondition failed")
            function = functions[fi]
            start = _integer(operation["start"], "start")
            expected, replacement = operation["expected"], operation["replacement"]
            if not isinstance(expected, list) or not expected or not isinstance(replacement, list) or len(replacement) > 4096:
                raise ValueError("Nonempty expected instructions and bounded replacement required")
            if not 0 <= start < len(function.ops) or start + len(expected) > len(function.ops):
                raise ValueError("Instruction precondition range outside function")
            before = [_spec(op, schemas) for op in function.ops[start:start + len(expected)]]
            if before != expected:
                raise ValueError("Expected opcode/operand precondition failed")
            added = operation.get("appendRegisters", [])
            if not isinstance(added, list) or len(added) > 256:
                raise ValueError("appendRegisters must be a bounded list of existing type indices")
            for ti in added:
                if not 0 <= _integer(ti, "register type") < len(code.types):
                    raise ValueError("New register type out of range")
                function.regs.append(core.tIndex(ti))
            patch = [_opcode(spec, core, schemas) for spec in replacement]
            from .rea_hashlink_build_diagnostics import validate
            validate([(function, patch)], code, core, _typed)
            if operation["kind"] == "replace_ops":
                if len(patch) != len(expected):
                    raise ValueError("replace_ops preserves instruction count; use insert_ops for instrumentation")
                function.ops[start:start + len(expected)] = patch
            else:
                if not patch:
                    raise ValueError("insert_ops requires instructions")
                _relocate(function, start, len(patch), schemas,
                          intercept_branch_targets=operation.get("interceptBranchTargets", False))
                function.ops[start:start] = patch
                # Haxe writes position+1; HashLink's loader subtracts 1. The
                # serializer retains the wire value, including 0's sentinel.
                for _, position in function.assigns or []:
                    if position.value >= start + 1:
                        position.value += len(patch)
                if function.has_debug:
                    anchor = function.debuginfo.value[start]
                    function.debuginfo.value[start:start] = [anchor] * len(patch)
            changes.append({"kind": operation["kind"], "function": identity, "start": start,
                            "expected": before, "replacement": replacement, "registersAdded": len(added),
                            "interceptBranchTargets": operation.get("interceptBranchTargets", False)})
        if manifest.get("stripDebug", False):
            code.has_debug_info = False
            code.ndebugfiles = None
            code.debugfiles = None
            for function in code.functions:
                function.has_debug = False
                function.debuginfo = None
                function.assigns = None
                function.nassigns = None
        result = code.serialise()
        # Free the large parsed graph before decoding the emitted graph again.
        version = code.version.value
        del names, functions, code
        import gc
        gc.collect()
        emitted = _decode(core, result)
        emitted._validate_structure()
        receipt = {"schema": "neyvia.hashlink.build.v1", "toolchain": "crashlink",
                   "toolchainCommit": TOOLCHAIN_COMMIT, "bytecodeVersion": version,
                   "inputHlbSha256": _sha(raw), "outputHlbSha256": _sha(result),
                   "manifestSha256": _sha(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()),
                   "changes": changes, "reloadValidated": True, "debugStripped": manifest.get("stripDebug", False),
                   "poolsAdded": pools_added, "globalsAdded": len(globals_added), "functionsAdded": functions_added,
                   "functionBudget": budget,
                   "nativesAdded": natives_added,
                   "limitations": ["Serialized and reloaded, not VM-executed or gameplay-verified",
                                   "Changed instructions use conservative exact type checks; no full VM dataflow verifier",
                                   "Insertion relocates opcode-relative branches and v3-v5 debug assignment positions",
                                   "New functions reuse existing signature/type indices; no compiled-module linker",
                                   "New globals have HashLink default initialization; generated functions have inherited debug anchors"]}
        return result, receipt
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"HashLink build refused: {type(exc).__name__}: {exc}") from exc


def build_hashlink_patch(input_path, *, expected_sha256, workspace, output_path, manifest, toolchain_root=None):
    source, destination, original = checked_paths(input_path, expected_sha256, workspace, output_path)
    result, receipt = patch_hlb_bytes(original, manifest, toolchain_root=toolchain_root)
    receipt.update(publish_output(source, destination, original, result))
    return receipt

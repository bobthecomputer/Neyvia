"""Compile bounded, SHA-bound HashLink observation recipes to the patch manifest.

The game profile supplies all hook, field and capture-backend identities. This
module emits real VM operations; it neither runs a game nor fabricates samples.
Profiles and generated files belong in the caller's workspace, never the install.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import rea_hashlink as hl


def _spec(name, args):
    if name in {"CallN", "CallMethod", "CallThis", "CallClosure", "MakeEnum"}:
        args = [args[0], args[1], args[3:]]
    elif name == "Switch":
        args = [args[0], args[2:2 + args[1]], args[-1]]
    return {"op": name, "args": args}


class _Function:
    def __init__(self, recipe, signature):
        self.recipe, self.signature = recipe, signature
        self.regs = list(recipe.model["types"][signature]["args"])
        self.ops, self.labels, self.fixups = [], {}, []
        self.void = self.reg(recipe.type("void"))

    def reg(self, ti):
        self.regs.append(ti)
        return len(self.regs) - 1

    def emit(self, name, *args):
        self.ops.append({"op": name, "args": list(args)})

    def label(self, name):
        if name in self.labels:
            raise ValueError("Duplicate bytecode label")
        self.labels[name] = len(self.ops)
        self.emit("Label")

    def branch(self, name, *args, target):
        self.fixups.append((len(self.ops), len(args), target))
        self.emit(name, *args, 0)

    def finish(self):
        for i, operand, label in self.fixups:
            self.ops[i]["args"][operand] = self.labels[label] - i - 1
        return self.ops

    def integer(self, value):
        r = self.reg(self.recipe.type("i32"))
        self.emit("Int", r, self.recipe.pool("ints", value))
        return r

    def literal(self, value):
        # OString yields UTF-16 bytes, not the Haxe String object.
        result = self.reg(self.recipe.type("String"))
        data = self.reg(self.recipe.type("bytes"))
        length = self.integer(len(value.encode("utf-16-le")) // 2)
        self.emit("String", data, self.recipe.pool("strings", value))
        self.emit("New", result)
        self.emit("SetField", result, self.recipe.field(self.regs[result], "bytes")[0], data)
        self.emit("SetField", result, self.recipe.field(self.regs[result], "length")[0], length)
        return result

    def call(self, target, *args):
        fi, signature = self.recipe.function(target)
        result = self.reg(self.recipe.model["types"][signature]["ret"])
        if len(args) <= 4:
            self.emit("Call" + str(len(args)), result, fi, *args)
        else:
            self.emit("CallN", result, fi, list(args))
        return result

    def global_(self, gi):
        ti = (self.recipe.model["globals"] + self.recipe.manifest["appendGlobals"])[gi]
        r = self.reg(ti)
        self.emit("GetGlobal", r, gi)
        return r

    def field(self, obj, name):
        field, ti = self.recipe.field(self.regs[obj], name)
        r = self.reg(ti)
        self.emit("Field", r, obj, field)
        return r

    def number_string(self, value):
        dynamic = self.reg(self.recipe.type("dyn"))
        self.emit("ToDyn", dynamic, value)
        return self.call(self.recipe.profile["functions"]["stringifyNumber"], dynamic)

    def concat(self, *pieces):
        result = pieces[0]
        for piece in pieces[1:]:
            result = self.call(self.recipe.profile["functions"]["concat"], result, piece)
        return result

    def path(self, prefix, sequence, suffix):
        return self.concat(self.literal(prefix), self.number_string(sequence), self.literal(suffix))

    def token_guard(self, path, failed):
        # Publishing closed files does not guarantee an immediately readable
        # Windows handle (sharing filters and removal can race exists()).
        # Reject this update on an actual read failure and retry the same
        # immutable request later; never let input-file I/O stop the game.
        if not hasattr(self.recipe, "marker_read_errors"):
            self.recipe.marker_read_errors = self.recipe.global_("i32")
        suffix = str(len(self.ops))
        absent, unreadable, complete = ("markerAbsent" + suffix,
                                        "markerUnreadable" + suffix,
                                        "markerComplete" + suffix)
        # Guards execute sequentially, so their exception and counter scratch
        # registers never overlap. Reuse them instead of growing the observer
        # update register file once per compiled input identity.
        if not hasattr(self, "marker_error_register"):
            self.marker_error_register = self.reg(self.recipe.type("dyn"))
            self.marker_count_register = self.reg(self.recipe.type("i32"))
        error = self.marker_error_register
        self.branch("Trap", error, target=unreadable)
        exists = self.call(self.recipe.profile["functions"]["exists"], path)
        self.branch("JFalse", exists, target=absent)
        actual = self.call(self.recipe.profile["functions"]["readText"], path)
        self.emit("EndTrap", 1)
        expected = self.literal(self.recipe.profile["runToken"])
        dynamic = self.reg(self.recipe.type("dyn"))
        # Haxe String already has dynamic-object representation. Boxing it
        # with OToDyn would put a String pointer in a vdynamic value slot.
        self.emit("Mov", dynamic, expected)
        compare = self.call(self.recipe.profile["functions"]["compare"], actual, dynamic)
        self.branch("JNotEq", compare, self.integer(0), target=failed)
        self.branch("JAlways", target=complete)
        self.label(absent)
        self.emit("EndTrap", 1)
        self.branch("JAlways", target=failed)
        self.label(unreadable)
        errors = self.marker_count_register
        self.emit("GetGlobal", errors, self.recipe.marker_read_errors)
        self.emit("Incr", errors)
        self.emit("SetGlobal", self.recipe.marker_read_errors, errors)
        self.branch("JAlways", target=failed)
        self.label(complete)


class _Recipe:
    def __init__(self, model, profile):
        self.model, self.profile = model, profile
        self.manifest = {"schema": "neyvia.hashlink.patch.v1", "operations": [],
                         "appendPools": {"strings": [], "ints": [], "floats": []},
                         "appendGlobals": [], "addFunctions": []}
        self.next_function = model["counts"]["functions"] + model["counts"]["natives"]
        self.generated = {}
        from .rea_hashlink_recipe_cache import attach
        attach(self)

    def type(self, name):
        matches = [i for i, t in enumerate(self.model["types"])
                   if t.get("name", t["kind"]) == name or
                   (t["kind"] in {"null", "ref", "packed"} and hl.type_name(self.model, i) == name)]
        if len(matches) != 1:
            raise ValueError("Type must identify one existing type: " + name)
        return matches[0]

    def signature(self, args, ret):
        matches = [i for i, t in enumerate(self.model["types"])
                   if t["kind"] == "fun" and t["args"] == args and t["ret"] == ret]
        if not matches:
            raise ValueError("Recipe requires an existing function signature")
        return matches[0]

    def function(self, target):
        if target in self.generated:
            return self.generated[target]
        if type(target) is int:
            matches = [target]
        else:
            matches = [fi for fi, name in self.model["names"].items() if name == target]
        if len(matches) != 1:
            raise ValueError("Function identity must be exact: " + str(target))
        fi = matches[0]
        f = hl.index(self.model)["by_findex"].get(fi)
        if f is None:
            f = next(n for n in self.model["natives"] if n["findex"] == fi)
        return fi, f["type"]

    def field(self, ti, name):
        chain = hl.lineage(self.model["types"], self.model["types"][ti]) if ti is not None else []
        fields = [field for t in reversed(chain) for field in t.get("fields", [])]
        hits = [(i, typ) for i, (n, typ) in enumerate(fields) if n == name]
        if len(hits) != 1:
            raise ValueError("Field must identify one existing member: " + name)
        return hits[0]

    def pool(self, kind, value):
        original = self.model.get(kind, [])
        if value in original:
            return original.index(value)
        added = self.manifest["appendPools"][kind]
        if value not in added:
            added.append(value)
        return len(original) + added.index(value)

    def global_(self, typename):
        gi = len(self.model["globals"]) + len(self.manifest["appendGlobals"])
        self.manifest["appendGlobals"].append(self.type(typename))
        return gi

    def add(self, name, fn, anchor):
        fi = self.next_function
        self.next_function += 1
        self.generated[name] = (fi, fn.signature)
        self.generated[fi] = (fi, fn.signature)
        source, _ = self.function(anchor)
        self.manifest["addFunctions"].append({"findex": fi, "type": fn.signature,
            "registers": fn.regs, "ops": fn.finish(), "debugFrom": {
                "function": {"name": self.model["names"][source], "findex": source}, "op": 0}})
        return fi

    def insert_call(self, hook, callback, argument_regs):
        intercept = hook.get("interceptBranchTargets", True)
        if type(intercept) is not bool:
            raise ValueError("Hook branch interception must be an explicit boolean")
        fi, _ = self.function(hook["function"])
        f = hl.index(self.model)["by_findex"][fi]
        at = hook["before"]
        name, args = f["ops"][at]
        _, callback_signature = self.function(callback)
        return_type = self.model["types"][callback_signature]["ret"]
        vi = len(f["regs"])
        call = {"op": "Call" + str(len(argument_regs)), "args": [vi, callback, *argument_regs]}
        self.manifest["operations"].append({"kind": "insert_ops",
            "function": {"name": self.model["names"][fi], "findex": fi}, "start": at,
            "expected": [_spec(name, args)], "replacement": [call], "appendRegisters": [return_type],
            "interceptBranchTargets": intercept})


def _clone_capture(recipe):
    profile = recipe.profile["captureClone"]
    fi, signature = recipe.function(profile["function"])
    source = hl.index(recipe.model)["by_findex"][fi]
    fn = _Function(recipe, signature)
    fn.regs = list(source["regs"])
    fn.ops = []
    replacements = {item["start"]: item for item in profile["replacements"]}
    i = 0
    while i < len(source["ops"]):
        fn.label("source" + str(i))
        item = replacements.get(i)
        if item:
            for op in item["ops"]:
                fn.emit(op["op"], *op["args"])
            for skipped in range(i + 1, item["end"]):
                fn.label("source" + str(skipped))
            i = item["end"]
            continue
        name, args = source["ops"][i]
        if name.startswith("J"):
            fn.branch(name, *args[:-1], target="source" + str(i + 1 + args[-1]))
        elif name == "Switch":
            raise ValueError("Capture clone Switch needs explicit recipe support")
        else:
            op = _spec(name, args)
            fn.emit(op["op"], *op["args"])
        i += 1
    # The capture callback supplies null for the source-texture parameter.
    # Reject stale replacement ranges before they leave a direct dereference
    # of that parameter in the cloned routine.
    if any(op["op"] in {"Field", "SetField"} and op["args"][1 if op["op"] == "Field" else 0] == 2
           or op["op"] == "NullCheck" and op["args"][0] == 2 for op in fn.ops):
        raise ValueError("Capture clone still dereferences its null source-texture parameter")
    return recipe.add("capturePixels", fn, profile["function"])


def _json_piece(fn, prefix, value):
    return fn.concat(fn.literal(prefix), fn.number_string(value))


def _enemy_json(fn, profile, prefix="", array_register=None, metadata_prefix=None):
    """Read a bounded, mapped array of real mob objects in the capture callback."""
    maximum = profile["maxEntries"]
    if type(maximum) is not int or not 1 <= maximum <= 512:
        raise ValueError("Enemy sample bound must be one through 512")
    methods = profile.get("readMethods", {})
    if not 1 <= len(profile["fields"]) <= 16 or len(profile["fields"]) + len(methods) > 16 or not 1 <= len(profile["path"]) <= 8:
        raise ValueError("Enemy sample requires bounded mapped fields/readers/path")
    r = fn.recipe
    from .rea_hashlink_observer_reads import validate_readers
    readers = validate_readers(r, profile["elementType"], methods, profile["fields"])
    joined = fn.reg(r.type("String"))
    if array_register is None:
        array_object = fn.global_(profile["global"])
        for field_name in profile["path"]:
            fn.branch("JNull", array_object, target=prefix + "enemiesAbsent")
            array_object = fn.field(array_object, field_name)
    else:
        array_object = array_register
    fn.branch("JNull", array_object, target=prefix + "enemiesAbsent")
    length = fn.field(array_object, "length")
    count = fn.integer(0)
    emitted = fn.integer(0)
    text = fn.literal("[")
    fn.label(prefix + "enemyLoop")
    fn.emit("Label")  # Backward jumps require a real JIT register-cache boundary.
    fn.branch("JSGte", count, length, target=prefix + "enemiesFinished")
    fn.branch("JSGte", count, fn.integer(maximum), target=prefix + "enemiesFinished")
    item = fn.call(profile["getElementFunction"], array_object, count)
    fn.emit("Incr", count)
    fn.branch("JNull", item, target=prefix + "enemyLoop")
    mob = fn.reg(r.type(profile["elementType"]))
    fn.emit("SafeCast", mob, item)
    fn.branch("JEq", emitted, fn.integer(0), target=prefix + "enemyFields")
    fn.emit("Mov", text, fn.concat(text, fn.literal(",")))
    fn.label(prefix + "enemyFields")
    item_json = fn.literal("{")
    for n, (name, source_field) in enumerate(profile["fields"].items()):
        value = fn.field(mob, source_field)
        if r.model["types"][fn.regs[value]]["kind"] not in {"i32", "f64", "bool"}:
            raise ValueError("Enemy fields must be mapped numbers or booleans")
        item_json = fn.concat(item_json, _json_piece(fn, ("," if n else "") + json.dumps(name) + ":", value))
    for number, (name, reader) in enumerate(readers.items()):
        value = fn.call(reader["function"], mob)
        if reader["projection"] == "present":
            present = fn.reg(r.type("bool"))
            fn.emit("Bool", present, 0)
            fn.branch("JNull", value, target=prefix + "enemyReaderPresent" + str(number))
            fn.emit("Bool", present, 1)
            fn.label(prefix + "enemyReaderPresent" + str(number))
            value = present
        item_json = fn.concat(item_json, _json_piece(fn, "," + json.dumps(name) + ":", value))
    fn.emit("Mov", text, fn.concat(text, item_json, fn.literal("}")))
    fn.emit("Incr", emitted)
    fn.branch("JAlways", target=prefix + "enemyLoop")
    fn.label(prefix + "enemiesFinished")
    stem = "enemy" if metadata_prefix is None else metadata_prefix
    suffix = fn.concat(fn.literal('],"' + stem + 'ArrayLength":'), fn.number_string(length),
                       fn.literal(',"' + stem + 'EntriesVisited":'), fn.number_string(count),
                       fn.literal(',"' + stem + 'SampleLimit":' + str(maximum)))
    if metadata_prefix is not None:
        truncated = fn.reg(r.type("bool")); fn.emit("Bool", truncated, 0)
        fn.branch("JSGte", count, length, target=prefix + "metadataComplete")
        fn.emit("Bool", truncated, 1); fn.label(prefix + "metadataComplete")
        suffix = fn.concat(suffix, _json_piece(fn, ',"' + stem + 'Truncated":', truncated))
    fn.emit("Mov", joined, fn.concat(text, suffix))
    fn.branch("JAlways", target=prefix + "enemiesReady")
    fn.label(prefix + "enemiesAbsent")
    if metadata_prefix is None:
        fn.emit("Mov", joined, fn.literal('null,"enemyArrayLength":null,"enemyEntriesVisited":0'))
    else:
        fn.emit("Mov", joined, fn.literal('[],"' + stem + 'ArrayLength":null,"' + stem +
            'EntriesVisited":0,"' + stem + 'SampleLimit":' + str(maximum) + ',"' + stem + 'Truncated":false'))
    fn.label(prefix + "enemiesReady")
    return joined


def find_cache_reads(model: dict, *, global_index: int, field_name: str, limit: int = 64) -> list[dict]:
    """Find actual int32 reads from one global object's named array cache.

    Every reaching definition of bytes/array/object must prove the same origin.
    Functions with exception handlers are excluded rather than guessing their CFG.
    This is static origin proof, not a claim that a read executes in a real run.
    """
    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError("Cache-read discovery limit must be one through 256")
    recipe = _Recipe(model, {})
    field_index, array_type = recipe.field(model["globals"][global_index], field_name)
    bytes_field, _ = recipe.field(array_type, "bytes")
    sites = []
    nonwriting = {"SetGlobal", "SetField", "SetThis", "DynSet", "SetI8", "SetI16", "SetMem", "SetArray",
                  "Setref", "SetEnumField", "Ret", "Throw", "Rethrow", "Switch", "NullCheck", "EndTrap",
                  "Prefetch", "Asm", "Assert", "Nop", "Label"}
    for f in model["functions"]:
        ops = f.get("ops", [])
        name = model["names"].get(f["findex"])
        if not name or not ops or any(n == "Trap" for n, _ in ops):
            continue
        candidates = [i for i, (n, _) in enumerate(ops) if n == "GetMem" and i + 1 < len(ops)]
        if not candidates:
            continue
        predecessors = [[] for _ in ops]
        for i, (n, args) in enumerate(ops):
            targets = [] if n in {"Ret", "Throw", "Rethrow"} else [i + 1]
            if n.startswith("J"):
                targets = ([i + 1] if n != "JAlways" else []) + [i + 1 + args[-1]]
            elif n == "Switch":
                targets += [i + 1 + offset for offset in args[2:2 + args[1]]]
            for target in targets:
                if 0 <= target < len(ops):
                    predecessors[target].append(i)
        def definitions(register, at):
            pending, seen, out = list(predecessors[at]), set(), set()
            if at == 0:
                return {-1}
            while pending:
                pos = pending.pop()
                if pos in seen:
                    continue
                seen.add(pos)
                if len(seen) > 10000:
                    return {-1}
                n, args = ops[pos]
                writes = args and not n.startswith("J") and n not in nonwriting and args[0] == register
                if writes:
                    out.add(pos)
                elif pos == 0:
                    out.add(-1)
                else:
                    pending.extend(predecessors[pos])
            return out or {-1}
        def from_global(register, at):
            defs = definitions(register, at)
            return -1 not in defs and all(ops[d] == ("GetGlobal", [register, global_index]) or
                ops[d] == ["GetGlobal", [register, global_index]] for d in defs)
        def from_array(register, at):
            defs = definitions(register, at)
            return -1 not in defs and all(ops[d][0] == "Field" and ops[d][1][2] == field_index
                and f["regs"][ops[d][1][1]] == model["globals"][global_index]
                and from_global(ops[d][1][1], d) for d in defs)
        for i in candidates:
            value, buffer, offset = ops[i][1]
            defs = definitions(buffer, i)
            if -1 not in defs and all(ops[d][0] == "Field" and ops[d][1][2] == bytes_field
                    and f["regs"][ops[d][1][1]] == array_type and from_array(ops[d][1][1], d) for d in defs):
                sites.append({"function": name, "before": i + 1, "offsetRegister": offset,
                              "valueRegister": value, "readIndex": i})
    sites.sort(key=lambda s: (0 if "Controller.beforeUpdate" in s["function"] else
                             1 if "$Key.is" in s["function"] else 2, s["function"], s["before"]))
    return sites[:limit]


def _emit_control_state(fn, profile, extensions, step, session, token, names):
    """Inline a token-gated, double-buffered state observation, never an image pair.

    This adds no HashLink helper and leaves the ordinary capture cadence intact.
    Readers tolerate a busy buffer and use only a complete, fresh other buffer.
    """
    r = fn.recipe
    fn.token_guard(fn.literal(session + "/control-state.request"), "controlStateDone")
    error = fn.reg(r.type("dyn"))
    errors_global = r.global_("i32")
    fn.branch("Trap", error, target="controlStateFailed")
    clock_fi, clock_signature = r.function("native std@sys_time")
    clock_type = r.model["types"][clock_signature]
    if clock_type.get("args") != [] or clock_type.get("ret") != r.type("f64"):
        raise ValueError("Control-state timing requires native std@sys_time ()->f64")
    began = fn.call(clock_fi)
    text = fn.concat(fn.literal('{"schema":"neyvia.hashlink.control-state/1","runToken":' +
        json.dumps(token) + ',"coherent":true,"imagePaired":false,"sequence":'),
        fn.number_string(step), _json_piece(fn, ',"renderSequence":', step),
        _json_piece(fn, ',"simulationStep":', step),
        fn.literal(',"coherenceBasis":"same synchronous callback after Scene.render; state only","state":{"hero":'))
    root = fn.global_(profile["hero"]["global"])
    hero = root
    for field in profile["hero"]["path"]:
        fn.branch("JNull", hero, target="controlHeroAbsent")
        hero = fn.field(hero, field)
    fn.branch("JNull", hero, target="controlHeroAbsent")
    hero_json = fn.literal("{")
    for index, (name, field) in enumerate(profile["hero"]["fields"].items()):
        hero_json = fn.concat(hero_json, _json_piece(fn, ("," if index else "") + json.dumps(name) + ":", fn.field(hero, field)))
    hero_json = fn.concat(hero_json, fn.literal("}"))
    joined = fn.reg(r.type("String"))
    fn.emit("Mov", joined, fn.concat(text, hero_json))
    fn.branch("JAlways", target="controlHeroReady")
    fn.label("controlHeroAbsent")
    fn.emit("Mov", joined, fn.concat(text, fn.literal("null")))
    fn.label("controlHeroReady")
    text = joined
    if profile.get("enemies"):
        text = fn.concat(text, fn.literal(',"enemies":'), _enemy_json(fn, profile["enemies"], prefix="control_"))
    text = fn.concat(text, fn.literal(',"systems":{'))
    for index, name in enumerate(names):
        contribution = extensions[name]
        text = fn.concat(text, fn.literal(("," if index else "") + json.dumps(name) + ":"))
        json_helper = contribution.get("observerJsonHelper")
        if json_helper is not None:
            _, signature_index = r.function(json_helper)
            signature = r.model["types"][signature_index]
            if signature.get("args") != [] or signature.get("ret") != r.type("String"):
                raise ValueError("Control state needs exact existing ()->String observers")
            text = fn.concat(text, fn.call(json_helper))
        else:
            text = fn.concat(text, fn.literal("{"))
            for field_index, field in enumerate(contribution.get("observerFields", [])):
                value = fn.global_(field["global"])
                if r.model["types"][fn.regs[value]]["kind"] not in {"i32","i64","u8","u16","bool","f32","f64"}:
                    raise ValueError("Control state fields must be observed primitive globals")
                text = fn.concat(text, _json_piece(fn, ("," if field_index else "") + json.dumps(field["name"]) + ":", value))
            text = fn.concat(text, fn.literal("}"))
    delta = fn.reg(r.type("f64")); scale = fn.reg(r.type("f64"))
    fn.emit("Sub", delta, fn.call(clock_fi), began)
    fn.emit("Float", scale, r.pool("floats", 1000000.0))
    fn.emit("Mul", delta, delta, scale)
    text = fn.concat(text, fn.literal('}},"buildMicros":'), fn.number_string(delta),
        _json_piece(fn, ',"writeErrors":', fn.global_(errors_global)), fn.literal("}"))
    buffer_index = fn.reg(r.type("i32"))
    fn.emit("SMod", buffer_index, step, fn.integer(2))
    path = fn.path(session + "/control-state-", buffer_index, ".json")
    fn.call(profile["functions"]["writeText"], path, text)
    fn.emit("EndTrap", 1)
    fn.branch("JAlways", target="controlStateDone")
    fn.label("controlStateFailed")
    errors = fn.global_(errors_global); fn.emit("Incr", errors)
    fn.emit("SetGlobal", errors_global, errors)
    fn.label("controlStateDone")


def compile_observer(model: dict, profile: dict, *, workspace: str | Path, extend=None,
                     controls=None, state_providers=None) -> dict:
    """Return a real patch manifest and an honest first-slice protocol description.

    This deliberately bounded protocol has finite compiled inputs. The request
    content is the exact token, not arbitrary code or paths. A later profile can
    add mapped capabilities; unknown state is never filled with synthetic zeros.

    A game brings its own parts. ``extend`` contributes systems. ``controls``
    serves a profile's dynamicControls: ``prepare_native_imports(recipe)`` and
    ``attach(recipe, state, config)``. ``state_providers`` maps a state name to
    the system that reports it; a sample lists the name as unsupported without it.
    """
    root = Path(workspace).resolve(strict=True)
    folder = Path(profile["sessionDir"]).resolve(strict=False)
    if not folder.is_relative_to(root) or folder == root:
        raise ValueError("Observer folder must stay inside the workspace")
    if model.get("sha256") != profile["expectedSha256"]:
        raise ValueError("Observer recipe source SHA-256 mismatch")
    token = profile["runToken"]
    if not isinstance(token, str) or not 8 <= len(token) <= 128 or not token.isascii() or not token.replace("-", "").isalnum():
        raise ValueError("Run token must be a bounded ASCII identifier")
    limit, maximum = profile["maxSamples"], profile["maxUpdates"]
    if type(limit) is not int or not 1 <= limit <= 3600 or type(maximum) is not int or not 1 <= maximum <= 360000:
        raise ValueError("Observer sample/update limits outside bounds")
    cadence = profile.get("sampleEveryUpdates", 1)
    if type(cadence) is not int or not 1 <= cadence <= 60:
        raise ValueError("Sample cadence must be one through sixty updates")
    burst_limit = profile.get("captureBurstLimit")
    if "captureBurstLimit" in profile and (type(burst_limit) is not int or not 1 <= burst_limit <= 64):
        raise ValueError("Capture burst limit must be an explicit integer from one through sixty-four")
    commands = profile.get("commands", [])
    if len(commands) > 128:
        raise ValueError("At most 128 compiled input commands are supported")
    previous = 0
    for cmd in commands:
        if (type(cmd["sequence"]) is not int or cmd["sequence"] <= previous
                or type(cmd["keyCode"]) is not int or not 1 <= cmd["keyCode"] <= 255
                or type(cmd["holdUpdates"]) is not int or not 1 <= cmd["holdUpdates"] <= 120
                or type(cmd["notBefore"]) is not int or type(cmd["expiresBefore"]) is not int
                or not 0 <= cmd["notBefore"] < cmd["expiresBefore"] <= maximum):
            raise ValueError("Input commands require increasing identities and bounded controls/expiry")
        seconds = cmd.get("holdSeconds")
        keys = cmd.get("keyCodes", [cmd["keyCode"]])
        if (not isinstance(keys, list) or not 1 <= len(keys) <= 3
                or any(type(k) is not int or not 1 <= k <= 255 for k in keys)
                or len(set(keys)) != len(keys) or keys[0] != cmd["keyCode"]):
            raise ValueError("Input chord requires one to three distinct compiled keys, primary first")
        if seconds is not None and (type(seconds) not in (int, float) or not 0.01 <= seconds <= 5
                                    or not profile["clock"].get("timestampField")):
            raise ValueError("Timed input requires mapped engine timestamp and 0.01-5 wall-clock seconds")
        condition = cmd.get("when")
        if condition is not None and (not isinstance(condition, dict)
                or set(condition) != {"field", "equals"}
                or not isinstance(condition["field"], str)
                or not 1 <= len(condition["field"]) <= 128 or not condition["field"].isascii()
                or type(condition["equals"]) is not int
                or not -(1 << 31) <= condition["equals"] < (1 << 31)):
            raise ValueError("Input condition requires one bounded observed i32 field and exact integer equality")
        previous = cmd["sequence"]
    timed_inputs = any("holdSeconds" in cmd for cmd in commands)
    r = _Recipe(model, profile)
    extension_state = extend(r) if extend is not None else {}
    from .rea_hashlink_observer_navigation import validate_navigation
    navigation = validate_navigation(r, profile.get("navigation"))
    control_names = profile.get("controlStateSystems", [])
    if (not isinstance(control_names, list) or len(control_names) > 8
            or any(not isinstance(name,str) or name not in extension_state for name in control_names)
            or len(set(control_names)) != len(control_names)):
        raise ValueError("Control state selects at most eight unique existing observer systems")
    dynamic_config = profile.get("dynamicControls")
    if dynamic_config is not None:
        if (not isinstance(dynamic_config, dict)
                or set(dynamic_config) != {"enabled", "allowedKeyCodes"}
                or dynamic_config.get("enabled") is not True):
            raise ValueError("Dynamic controls require an explicit bounded whitelist")
        if controls is None:
            raise ValueError("Dynamic controls are game-specific; pass the game's controls to compile_observer")
        controls.prepare_native_imports(r)
    # Conditions only read globals already exposed by a contribution.
    condition_fields = {}
    for contribution in extension_state.values():
        if not isinstance(contribution, dict):
            continue
        for observed in contribution.get("observerFields", []):
            name, gi = observed["name"], observed["global"]
            if name in condition_fields and condition_fields[name] != gi:
                raise ValueError("Ambiguous observer condition field")
            condition_fields[name] = gi
    all_globals = model["globals"] + r.manifest["appendGlobals"]
    for cmd in commands:
        condition = cmd.get("when")
        if condition is not None:
            gi = condition_fields.get(condition["field"])
            if gi is None or model["types"][all_globals[gi]]["kind"] != "i32":
                raise ValueError("Input condition must name a unique actually observed i32 global")
    state = {key: r.global_("i32") for key in ["step", "sample", "key", "release", "sequence", "consumed", "cacheGrowths"]}
    if burst_limit is not None:
        state["burstCount"] = r.global_("i32")
    forced_capture = profile.get("forcedRenderCapture")
    if "forcedRenderCapture" in profile:
        if (not isinstance(forced_capture, dict)
                or set(forced_capture) != {"global", "field", "maxPerStep"}
                or type(forced_capture["global"]) is not int
                or not 0 <= forced_capture["global"] < len(model["globals"])
                or not isinstance(forced_capture["field"], str)
                or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", forced_capture["field"]) is None
                or type(forced_capture["maxPerStep"]) is not int
                or not 1 <= forced_capture["maxPerStep"] <= 8):
            raise ValueError("Forced-render capture requires a bounded explicit descriptor")
        receiver = model["globals"][forced_capture["global"]]
        if (model["types"][receiver]["kind"] not in {"obj", "struct"}
                or r.field(receiver, forced_capture["field"])[1] != r.type("bool")):
            raise ValueError("Forced-render capture field must be an actual receiver bool")
        state.update({key: r.global_("i32") for key in ("forceStep", "forceCount")})
    chord_width = max((len(cmd.get("keyCodes", [cmd["keyCode"]])) for cmd in commands), default=1)
    key_slots = ["key"] + ["key" + str(i + 1) for i in range(1, chord_width)]
    if chord_width > 1:
        for key_name in [*key_slots[1:], "chordSize", "consumedKeyMask"]:
            state[key_name] = r.global_("i32")
    if timed_inputs:
        state["releaseTime"] = r.global_("f64")
    dynamic = None
    if dynamic_config is not None:
        dynamic = controls.attach(r, state, {**dynamic_config, "workspace": str(root)})
        if "dynamicControls" in extension_state:
            raise ValueError("Dynamic controls extension namespace is already owned")
        extension_state["dynamicControls"] = dynamic
    def wall_time(fn):
        return fn.field(fn.global_(profile["clock"]["global"]), profile["clock"]["timestampField"])
    def real(fn, value):
        reg = fn.reg(r.type("f64"))
        fn.emit("Float", reg, r.pool("floats", float(value)))
        return reg
    _clone_capture(r)
    session = folder.as_posix()
    funcs = profile["functions"]
    update = _Function(r, r.signature([], r.type("void")))
    step = update.global_(state["step"])
    update.emit("Incr", step)
    update.emit("SetGlobal", state["step"], step)
    if dynamic is not None:
        update.branch("JTrue", update.call(dynamic["helpers"]["tick"]), target="done")
    key = update.global_(state["key"])
    key_root = update.global_(profile["keyCache"]["global"])
    cache = update.field(key_root, profile["keyCache"]["field"])
    update.branch("JNull", cache, target="done")
    length = update.field(cache, "length")
    data = update.field(cache, "bytes")
    update.branch("JEq", key, update.integer(0), target="requests")
    release = update.global_(state["release"])
    if timed_inputs:
        until = update.global_(state["releaseTime"])
        update.branch("JSLte", until, real(update, 0), target="legacyRelease")
        update.branch("JNotGte", wall_time(update), until, target="done")
        update.branch("JAlways", target="releaseKey")
        update.label("legacyRelease")
    update.branch("JSLt", step, release, target="done")
    if timed_inputs:
        update.label("releaseKey")
    update.emit("SetGlobal", state["key"], update.integer(0))
    update.branch("JUGte", key, length, target="releaseExtraKeys" if chord_width > 1 else "requests")
    offset = update.reg(r.type("i32"))
    update.emit("Shl", offset, key, update.integer(2))
    update.emit("SetMem", data, offset, update.integer(0))
    if chord_width > 1:
        update.label("releaseExtraKeys")
        for key_name in key_slots[1:]:
            extra = update.global_(state[key_name])
            update.emit("SetGlobal", state[key_name], update.integer(0))
            update.branch("JEq", extra, update.integer(0), target="releaseSkip" + key_name)
            update.branch("JUGte", extra, length, target="releaseSkip" + key_name)
            extra_offset = update.reg(r.type("i32"))
            update.emit("Shl", extra_offset, extra, update.integer(2))
            update.emit("SetMem", data, extra_offset, update.integer(0))
            update.label("releaseSkip" + key_name)
    update.branch("JAlways", target="done")
    update.label("requests")
    update.branch("JSGte", step, update.integer(maximum), target="done")
    for n, cmd in enumerate(commands):
        end = "command" + str(n)
        accepted = update.global_(state["sequence"])
        sequence = update.integer(cmd["sequence"])
        update.branch("JSGte", accepted, sequence, target=end)
        update.branch("JSLt", step, update.integer(cmd["notBefore"]), target=end)
        update.branch("JSGte", step, update.integer(cmd["expiresBefore"]), target=end)
        request = update.literal(session + "/input/" + str(cmd["sequence"]) + ".request")
        update.token_guard(request, end)
        condition = cmd.get("when")
        if condition is not None:
            actual = update.global_(condition_fields[condition["field"]])
            update.branch("JNotEq", actual, update.integer(condition["equals"]), target=end)
        code = update.integer(cmd["keyCode"])
        keys = cmd.get("keyCodes", [cmd["keyCode"]])
        capacity_code = code if len(keys) == 1 else update.integer(max(keys))
        # Key.initialize intentionally creates a zero-length cache; ordinary
        # events grow it on first use. File-driven input must take that same
        # mapped growth path rather than requiring a physical key beforehand.
        update.branch("JULt", capacity_code, length, target=end + "Capacity")
        update.call("hl.types.ArrayBytes_Int.__expand", cache, capacity_code)
        update.emit("Mov", length, update.field(cache, "length"))
        update.emit("Mov", data, update.field(cache, "bytes"))
        growths = update.global_(state["cacheGrowths"])
        update.emit("Incr", growths)
        update.emit("SetGlobal", state["cacheGrowths"], growths)
        update.label(end + "Capacity")
        timer = update.global_(profile["clock"]["global"])
        pressed_frame = update.field(timer, profile["keyCache"]["pressedValueField"])
        offset = update.reg(r.type("i32"))
        update.emit("Shl", offset, code, update.integer(2))
        update.emit("SetMem", data, offset, pressed_frame)
        update.emit("SetGlobal", state["key"], code)
        if chord_width > 1:
            update.emit("SetGlobal", state["chordSize"], update.integer(len(keys)))
            update.emit("SetGlobal", state["consumedKeyMask"], update.integer(0))
            for slot, key_name in enumerate(key_slots[1:], 1):
                extra = update.integer(keys[slot] if slot < len(keys) else 0)
                update.emit("SetGlobal", state[key_name], extra)
                if slot < len(keys):
                    extra_offset = update.reg(r.type("i32"))
                    update.emit("Shl", extra_offset, extra, update.integer(2))
                    update.emit("SetMem", data, extra_offset, pressed_frame)
        release = update.reg(r.type("i32"))
        update.emit("Add", release, step, update.integer(cmd["holdUpdates"]))
        update.emit("SetGlobal", state["release"], release)
        if timed_inputs:
            until = real(update, 0)
            if "holdSeconds" in cmd:
                update.emit("Add", until, wall_time(update), real(update, cmd["holdSeconds"]))
            update.emit("SetGlobal", state["releaseTime"], until)
        update.emit("SetGlobal", state["sequence"], sequence)
        update.branch("JAlways", target="done")
        update.label(end)
    update.label("done")
    update.emit("Ret", update.void)
    update_fi = r.add("update", update, profile["updateHook"]["function"])
    r.insert_call(profile["updateHook"], update_fi, [])

    engine_type = r.type(profile["capture"]["engineType"])
    capture = _Function(r, r.signature([engine_type], r.type("void")))
    sample = capture.global_(state["sample"])
    capture.branch("JSGte", sample, capture.integer(limit), target="done")
    capture_step = capture.global_(state["step"])
    capture.branch("JSGte", capture_step, capture.integer(maximum), target="done")
    if control_names:
        _emit_control_state(capture, profile, extension_state, capture_step, session, token, control_names)
    if burst_limit is not None:
        burst_active = capture.integer(0)
        burst_count = capture.global_(state["burstCount"])
        capture.branch("JSGte", burst_count, capture.integer(burst_limit), target="burstCadence")
        capture.token_guard(capture.literal(session + "/capture-burst.request"), "burstCadence")
        capture.emit("Mov", burst_active, capture.integer(1))
        capture.branch("JAlways", target="burstCadenceReady")
        capture.label("burstCadence")
    remainder = capture.reg(r.type("i32"))
    capture.emit("SMod", remainder, capture_step, capture.integer(cadence))
    capture.branch("JNotEq", remainder, capture.integer(0), target="done")
    if burst_limit is not None:
        capture.label("burstCadenceReady")
    capture.token_guard(capture.literal(session + "/capture.request"), "done")
    driver_base = capture.field(0, profile["capture"]["driverField"])
    driver = capture.reg(r.type(profile["capture"]["driverType"]))
    capture.emit("SafeCast", driver, driver_base)
    capture.branch("JNull", driver, target="done")
    width, height = capture.field(0, "width"), capture.field(0, "height")
    capture.branch("JSLte", width, capture.integer(0), target="done")
    capture.branch("JSLte", height, capture.integer(0), target="done")
    capture.branch("JSGt", width, capture.integer(profile["maxWidth"]), target="done")
    capture.branch("JSGt", height, capture.integer(profile["maxHeight"]), target="done")
    fmt = capture.field(driver, profile["capture"]["formatField"])
    pixel_format = capture.reg(r.type(profile["capture"]["pixelFormatType"]))
    for n, conversion in enumerate(profile["capture"]["formats"]):
        capture.branch("JNotEq", fmt, capture.integer(conversion["native"]), target="format" + str(n))
        capture.emit("EnumAlloc", pixel_format, conversion["constructor"])
        capture.branch("JAlways", target="formatReady")
        capture.label("format" + str(n))
    capture.branch("JAlways", target="done")
    capture.label("formatReady")
    if forced_capture is not None:
        # Bound admitted forced-render captures only for this explicit profile.
        # Token, dimensions and format have passed; ordinary cadence is unchanged.
        force_step = capture.global_(state["forceStep"])
        capture.branch("JEq", force_step, capture_step, target="forceCaptureSameStep")
        capture.emit("SetGlobal", state["forceStep"], capture_step)
        capture.emit("SetGlobal", state["forceCount"], capture.integer(0))
        capture.label("forceCaptureSameStep")
        in_force_render = capture.field(capture.global_(forced_capture["global"]), forced_capture["field"])
        capture.branch("JFalse", in_force_render, target="forceCaptureReady")
        force_count = capture.global_(state["forceCount"])
        capture.branch("JSGte", force_count, capture.integer(forced_capture["maxPerStep"]), target="done")
        capture.emit("Incr", force_count)
        capture.emit("SetGlobal", state["forceCount"], force_count)
        capture.label("forceCaptureReady")
    pixels = capture.call(funcs["allocatePixels"], width, height, pixel_format)
    texture = capture.reg(r.type(profile["capture"]["textureType"]))
    capture.emit("Null", texture)
    zero = capture.integer(0)
    pixels = capture.call("capturePixels", driver, pixels, texture, zero, zero)
    capture.branch("JNull", pixels, target="done")
    compression = capture.reg(r.type(profile["capture"]["compressionType"]))
    capture.emit("Null", compression)
    png = capture.call(funcs["encodePNG"], pixels, compression)
    capture.emit("Incr", sample)
    png_path = capture.path(session + "/samples/", sample, ".png")
    capture.call(funcs["writeBytes"], png_path, png)
    step = capture.global_(state["step"])
    timer = capture.global_(profile["clock"]["global"])
    elapsed = capture.field(timer, profile["clock"]["elapsedField"])
    timestamp = None
    if profile["clock"].get("timestampField"):
        timestamp = capture.field(timer, profile["clock"]["timestampField"])
    beginning = '{"schema":"neyvia.hashlink.observer.v1","runToken":' + json.dumps(token) + ',"sequence":'
    text = capture.concat(capture.literal(beginning), capture.number_string(sample),
        _json_piece(capture, ',"renderSequence":', sample), _json_piece(capture, ',"simulationStep":', step),
        _json_piece(capture, ',"elapsedTime":', elapsed),
        capture.literal(',"stepBasis":"render-loop update callbacks","clockBasis":' + json.dumps(profile["clock"]["basis"]) +
                        ',"coherent":true,"coherenceBasis":"same synchronous callback after Scene.render","gameCommit":false'))
    if timestamp is not None:
        text = capture.concat(text, _json_piece(capture, ',"engineTimestampSeconds":', timestamp),
            capture.literal(',"timestampBasis":' + json.dumps(profile["clock"].get("timestampBasis", "mapped game clock"))))
    if burst_limit is not None:
        # Count before this pair; admitted is 1 only for a burst-authorized pair.
        text = capture.concat(text,
            capture.literal(',"captureBurst":{"limit":' + str(burst_limit) + ',"capturedBefore":'),
            capture.number_string(burst_count), capture.literal(',"admitted":'),
            capture.number_string(burst_active), capture.literal('}'))
    text = capture.concat(text, capture.literal(',"state":{"hero":'))
    text_prefix = text
    text_joined = capture.reg(r.type("String"))
    root_object = capture.global_(profile["hero"]["global"])
    hero = root_object
    for field_name in profile["hero"]["path"]:
        capture.branch("JNull", hero, target="heroAbsent")
        hero = capture.field(hero, field_name)
    capture.branch("JNull", hero, target="heroAbsent")
    hero_json = capture.literal("{")
    for n, (name, source_field) in enumerate(profile["hero"]["fields"].items()):
        value = capture.field(hero, source_field)
        hero_json = capture.concat(hero_json, _json_piece(capture, ("," if n else "") + json.dumps(name) + ":", value))
    hero_json = capture.concat(hero_json, capture.literal("}"))
    capture.emit("Mov", text_joined, capture.concat(text_prefix, hero_json))
    capture.branch("JAlways", target="heroReady")
    capture.label("heroAbsent")
    text_null = capture.concat(text_prefix, capture.literal("null"))
    capture.emit("Mov", text_joined, text_null)
    capture.label("heroReady")
    text = text_joined
    providers = state_providers or {}
    unsupported = list(providers)
    if profile.get("enemies"):
        text = capture.concat(text, capture.literal(',"enemies":'), _enemy_json(capture, profile["enemies"]))
    else:
        unsupported.append("enemies")
    if navigation is not None:
        from .rea_hashlink_observer_navigation import emit_navigation
        text = capture.concat(text, capture.literal(',"navigation":'), emit_navigation(capture, navigation))
    if extension_state:
        text = capture.concat(text, capture.literal(',"systems":{'))
        for system_number, (system_name, contribution) in enumerate(extension_state.items()):
            prefix = ("," if system_number else "") + json.dumps(system_name) + ":"
            json_helper = contribution.get("observerJsonHelper")
            if json_helper is not None:
                _, signature_index = r.function(json_helper)
                signature = r.model["types"][signature_index]
                if signature.get("args") != [] or signature.get("ret") != r.type("String"):
                    raise ValueError("Extension observer JSON helper must have exact ()->String signature")
                text = capture.concat(text, capture.literal(prefix), capture.call(json_helper))
                continue
            text = capture.concat(text, capture.literal(prefix + "{"))
            field_number = 0
            for field in contribution.get("observerFields", []):
                gi = field["global"]
                ti = (r.model["globals"] + r.manifest["appendGlobals"])[gi]
                if r.model["types"][ti]["kind"] not in {"i32", "i64", "u8", "u16", "bool", "f32", "f64"}:
                    raise ValueError("Extension observer fields must identify primitive game globals")
                text = capture.concat(text, _json_piece(capture,
                    ("," if field_number else "") + json.dumps(field["name"]) + ":", capture.global_(gi)))
                field_number += 1
            text = capture.concat(text, capture.literal("}"))
        text = capture.concat(text, capture.literal("}"))
        unsupported = [name for name in unsupported if providers.get(name) not in extension_state]
    cache_root = capture.global_(profile["keyCache"]["global"])
    cache = capture.field(cache_root, profile["keyCache"]["field"])
    cache_length = capture.integer(-1)
    capture.branch("JNull", cache, target="inputCacheObserved")
    capture.emit("Mov", cache_length, capture.field(cache, "length"))
    capture.label("inputCacheObserved")
    text = capture.concat(text, capture.literal(',"unsupported":' + json.dumps(unsupported, separators=(",", ":")) + '},"inputAck":{"inputCacheLength":'),
        capture.number_string(cache_length), capture.literal(',"inputCacheGrowths":'),
        capture.number_string(capture.global_(state["cacheGrowths"])), capture.literal(',"markerReadErrors":'),
        capture.number_string(capture.global_(r.marker_read_errors)), capture.literal(',"activatedSequence":'),
        capture.number_string(capture.global_(state["sequence"])), capture.literal(',"consumerObservedSequence":'),
        capture.number_string(capture.global_(state["consumed"])))
    if chord_width > 1:
        text = capture.concat(text, capture.literal(',"chordSize":'),
            capture.number_string(capture.global_(state["chordSize"])), capture.literal(',"consumedKeyMask":'),
            capture.number_string(capture.global_(state["consumedKeyMask"])))
    text = capture.concat(text, capture.literal("}}"))
    json_path = capture.path(session + "/samples/", sample, ".json")
    capture.call(funcs["writeText"], json_path, text)
    capture.emit("SetGlobal", state["sample"], sample)
    if burst_limit is not None:
        # Both synchronous PNG and state writes returned; failed guards never charge.
        capture.branch("JEq", burst_active, capture.integer(0), target="done")
        capture.emit("Incr", burst_count)
        capture.emit("SetGlobal", state["burstCount"], burst_count)
    capture.label("done")
    capture.emit("Ret", capture.void)
    capture_fi = r.add("capture", capture, profile["renderHook"]["function"])
    r.insert_call(profile["renderHook"], capture_fi, [profile["renderHook"]["engineRegister"]])
    consume = _Function(r, r.signature([r.type("i32"), r.type("i32")], r.type("void")))
    if dynamic is not None:
        consume.call(dynamic["helpers"]["consume"], 0, 1)
    consume.branch("JSLte", 1, consume.integer(0), target="done")
    observed_key = consume.reg(r.type("i32"))
    consume.emit("SShr", observed_key, 0, consume.integer(2))
    if chord_width > 1:
        matched_bit = consume.reg(r.type("i32"))
        for slot, key_name in enumerate(key_slots):
            consume.branch("JEq", observed_key, consume.global_(state[key_name]), target="chordKey" + str(slot))
        consume.branch("JAlways", target="done")
        for slot, key_name in enumerate(key_slots):
            consume.label("chordKey" + str(slot))
            consume.emit("Mov", matched_bit, consume.integer(1 << slot))
            consume.branch("JAlways", target="chordMatched")
        consume.label("chordMatched")
    else:
        consume.branch("JNotEq", observed_key, consume.global_(state["key"]), target="done")
    step = consume.global_(state["step"])
    if timed_inputs:
        until = consume.global_(state["releaseTime"])
        consume.branch("JSLte", until, real(consume, 0), target="legacyConsume")
        consume.branch("JNotLt", wall_time(consume), until, target="done")
        consume.branch("JAlways", target="consumeLive")
        consume.label("legacyConsume")
    consume.branch("JSGte", step, consume.global_(state["release"]), target="done")
    if timed_inputs:
        consume.label("consumeLive")
    if chord_width > 1:
        mask = consume.global_(state["consumedKeyMask"])
        consume.emit("Or", mask, mask, matched_bit)
        consume.emit("SetGlobal", state["consumedKeyMask"], mask)
    sequence = consume.global_(state["sequence"])
    consume.branch("JSLte", sequence, consume.global_(state["consumed"]), target="done")
    text = consume.concat(consume.literal('{"schema":"neyvia.hashlink.input-ack.v1","runToken":' +
        json.dumps(token) + ',"sequence":'), consume.number_string(sequence),
        _json_piece(consume, ',"observedUpdate":', step), _json_piece(consume, ',"keyCode":', observed_key),
        _json_piece(consume, ',"cacheValue":', 1),
        consume.literal(',"status":"consumed","basis":"actual game keyboard-cache read","gameplayEffectProven":false}'))
    path = consume.path(session + "/acks/", sequence, ".json")
    consume.call(funcs["writeText"], path, text)
    consume.emit("SetGlobal", state["consumed"], sequence)
    consume.label("done")
    consume.emit("Ret", consume.void)
    consume_fi = r.add("consume", consume, profile["updateHook"]["function"])
    proven_reads = find_cache_reads(model, global_index=profile["keyCache"]["global"],
                                   field_name=profile["keyCache"]["field"], limit=256)
    for hook in sorted(profile.get("consumerHooks", []), key=lambda h: (h["function"], -h["before"])):
        if hook not in proven_reads:
            raise ValueError("Input consumer hook lacks a proven keyboard-cache byte origin")
        if hook["function"] in {profile["updateHook"]["function"], profile["renderHook"]["function"]}:
            raise ValueError("Consumer hooks must not overlap the configured update/render hook functions")
        r.insert_call({**hook, "interceptBranchTargets": False}, consume_fi,
                      [hook["offsetRegister"], hook["valueRegister"]])
    encoded = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    return {"manifest": r.manifest, "extensions": extension_state, "profileSha256": hashlib.sha256(encoded).hexdigest(),
            "sourceSha256": model["sha256"], "sessionDir": str(folder), "runToken": token,
            "protocol": {"controlState": ({"schema":"neyvia.hashlink.control-state/1",
                "request":"control-state.request containing exact run token",
                "buffers":["control-state-0.json","control-state-1.json"],
                "systems":control_names,"imagePaired":False,"maxUpdates":maximum,
                "publication":"alternating closed writers; busy buffer skipped, write failures counted"} if control_names else None),
                "samples": "samples/<sequence>.png then .json (closed writers)",
                "captureRequest": "capture.request containing the exact run token; captures until finite limit",
                "inputRequests": "input/<compiled sequence>.request containing the exact run token",
                "commands": commands, "maxSamples": limit, "maxUpdates": maximum,
                **({"captureBurstLimit": burst_limit} if burst_limit is not None else {}),
                **getattr(r, "protocol_extras", {}),
                "dynamicControls": dynamic_config,
                "limitations": ["First slice: JSON is written last; no game-authored cryptographic commit or atomic rename.",
                    "Input acknowledgement proves an actual read of the injected keyboard cache; gameplay effects need separate observation.",
                    "Update counts and elapsed engine time are not claimed to be fixed gameplay simulation steps.",
                    "Runtime launch, pixel inspection, save preservation and movement consequences remain required."]}}

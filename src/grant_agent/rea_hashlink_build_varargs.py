"""Conservative nominal checks for enum construction and virtual calls."""


def _type(code, index):
    if type(index) is not int or not 0 <= index < len(code.types):
        raise ValueError("Variadic instruction type index out of range")
    return code.types[index]


def _lineage(code, core, index):
    """Walk derived first, refusing malformed or cyclic superclass metadata."""
    seen = set()
    while True:
        if index in seen:
            raise ValueError("Variadic instruction object ancestry is cyclic")
        seen.add(index)
        typ = _type(code, index)
        if typ.kind.value not in {11, 21} or not isinstance(typ.definition, core.Obj):
            raise ValueError("Variadic instruction object ancestry is invalid")
        yield index, typ.definition
        index = typ.definition.super.value
        if index == -1:
            return


def _arguments(arguments, parameters, function, code, core, compatible, label):
    if len(arguments) != len(parameters):
        raise ValueError(label + " argument count must match signature")
    for argument, parameter in zip(arguments, parameters):
        source = function.regs[argument.value].value
        source_type = _type(code, source)
        _type(code, parameter.value)
        # The shared compatibility check walks object ancestors. Validate that
        # chain first so corrupt metadata cannot make that walk loop forever.
        if isinstance(source_type.definition, core.Obj):
            for _ in _lineage(code, core, source):
                pass
        if not compatible(source, parameter.value):
            raise ValueError(label + " argument types must match signature")


def make_enum(op, function, code, core, compatible):
    destination = _type(code, function.regs[op.df["dst"].value].value)
    construct = op.df["construct"].value
    if destination.kind.value != 18 or not isinstance(destination.definition, core.Enum):
        raise ValueError("MakeEnum requires a nominal enum destination")
    if type(construct) is not int or not 0 <= construct < len(destination.definition.constructs):
        raise ValueError("MakeEnum constructor index out of range")
    parameters = destination.definition.constructs[construct].params
    _arguments(op.df["args"].value, parameters, function, code, core, compatible, "MakeEnum")


def call_closure(op, function, code, core, compatible):
    closure = _type(code, function.regs[op.df["fun"].value].value)
    # HDYN calls use hl_dyn_call plus a result cast. Their runtime signature
    # cannot be established from register metadata, so they remain refused.
    if closure.kind.value != 10 or not isinstance(closure.definition, core.Fun):
        raise ValueError("CallClosure requires a statically typed function closure")
    arguments, signature = op.df["args"].value, closure.definition
    # The local x64 JIT's captured-value branch reserves one of 64 slots and
    # refuses nargs >= 63. A function type does not prove hasValue is false.
    if len(arguments) >= 63:
        raise ValueError("CallClosure exceeds the bounded captured-closure argument ABI")
    _arguments(arguments, signature.args, function, code, core, compatible, "CallClosure")
    destination = function.regs[op.df["dst"].value].value
    _type(code, destination)
    _type(code, signature.ret.value)
    if destination != signature.ret.value:
        raise ValueError("CallClosure destination must match closure return type")


def call_method(op, function, code, core, compatible):
    from .rea_hashlink_build_diagnostics import function_target

    arguments, slot = op.df["args"].value, op.df["field"].value
    if not arguments or type(slot) is not int or slot < 0:
        raise ValueError("CallMethod requires a receiver and nonnegative virtual slot")
    receiver = function.regs[arguments[0].value].value
    if _type(code, receiver).kind.value != 11:
        raise ValueError("CallMethod requires a nominal object receiver")
    selected = None
    # Do not use data-field order or the first global findex/name match. An
    # inherited slot is overridden by the nearest declaration on this chain.
    for owner, obj in _lineage(code, core, receiver):
        matches = [proto for proto in obj.protos if proto.pindex.value == slot]
        if len(matches) > 1:
            raise ValueError("CallMethod virtual slot has ambiguous declarations")
        if selected is None and matches:
            selected = owner, matches[0]
    if selected is None:
        raise ValueError("CallMethod virtual slot does not exist on receiver ancestry")
    owner, proto = selected
    findex = proto.findex.value
    count = 0
    for collection in (code.functions, code.natives):
        for target in collection:
            if target.findex.value == findex:
                count += 1
                if count > 1:
                    raise ValueError("CallMethod target function index is ambiguous")
    target = function_target(code, findex)
    if count != 1 or target is None:
        raise ValueError("CallMethod target function does not exist")
    signature_type = _type(code, target.type.value)
    signature = signature_type.definition
    if signature_type.kind.value != 10 or not isinstance(signature, core.Fun):
        raise ValueError("CallMethod target requires a function signature")
    if not signature.args or signature.args[0].value != owner:
        raise ValueError("CallMethod signature receiver must match declaring object")
    _arguments(arguments, signature.args, function, code, core, compatible, "CallMethod")
    destination = function.regs[op.df["dst"].value].value
    _type(code, destination)
    _type(code, signature.ret.value)
    if destination != signature.ret.value:
        raise ValueError("CallMethod destination must match target return type")

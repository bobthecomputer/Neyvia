"""Context for unchanged HashLink validators; no validation exemptions."""
import json
from contextvars import ContextVar

_FUNCTIONS = ContextVar("hashlink_validation_functions", default=None)


def function_target(code, findex):
    current = _FUNCTIONS.get()
    if current is not None and current[0] is code:
        return current[1].get(findex)
    return next((f for f in (*code.functions, *code.natives)
                 if f.findex.value == findex), None)


def validate(functions, code, core, validator):
    index = {}
    for function in (*code.functions, *code.natives):
        index.setdefault(function.findex.value, function)
    token = _FUNCTIONS.set((code, index))
    try:
        _validate(functions, code, core, validator)
    finally:
        _FUNCTIONS.reset(token)


def _validate(functions, code, core, validator):
    failures = []
    for function, instructions in functions:
        for pc, op in enumerate(instructions):
            try:
                validator(op, function, code, core)
            except ValueError as error:
                row = {"function": function.findex.value, "pc": pc,
                       "op": op.op, "error": str(error)}
                if op.op in {"Call0", "Call1", "Call2", "Call3", "Call4", "CallN"}:
                    target_id = op.df["fun"].value
                    target = function_target(code, target_id)
                    args = (op.df["args"].value if op.op == "CallN" else
                            [op.df["arg" + str(i)] for i in range(int(op.op[-1]))])
                    row.update(target=target_id,
                               actualArgs=[function.regs[a.value].value for a in args
                                           if 0 <= a.value < len(function.regs)],
                               destination=function.regs[op.df["dst"].value].value)
                    if target is not None:
                        signature = code.types[target.type.value].definition
                        row.update(expectedArgs=[t.value for t in signature.args],
                                   expectedReturn=signature.ret.value)
                failures.append(row)
                if len(failures) >= 16:
                    break
        if len(failures) >= 16:
            break
    if failures:
        raise ValueError("HashLink typed validation failed: " + json.dumps(failures, separators=(",", ":")))

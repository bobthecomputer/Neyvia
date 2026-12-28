"""Compile bounded observer goals into reusable operations. Plans hold no host state."""
from __future__ import annotations

import ast
import hashlib
import json
import operator
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable

from .goals import Draft202012Validator, qname


@dataclass(frozen=True, slots=True)
class Instruction:
    line: int
    column: int
    execute: Callable


@dataclass(frozen=True, slots=True)
class GoalPlan:
    root: Instruction
    calls: tuple[str, ...]
    names: frozenset[str]

    def evaluate(self, host):
        for name in self.calls:
            if not name or not host.readonly(name):
                raise ValueError('Goals may call only grounded read-only observers: ' + name)
        value = self.root.execute(host, dict(host.environment))
        return host.result(value)


_COMPARISONS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
                ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
                ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}


def lower(node):
    # Less common operators keep the bounded visitor. In particular it owns
    # dynamic observer argument checks and absent-field diagnostics.
    def retained(host, env):
        return host.visit(node, env)

    operation = retained
    if isinstance(node, ast.Constant):
        def operation(host, env):
            return node.value
    elif isinstance(node, ast.Name):
        key = node.id
        literals = {"true": True, "false": False, "null": None}

        def operation(host, env):
            if key in literals:
                return literals[key]
            if key in env:
                return env[key]
            if key in host.types:
                return host.types[key]
            raise ValueError('Unknown goal binding: ' + key)
    elif isinstance(node, (ast.Attribute, ast.Subscript)) and not isinstance(node.value, ast.Call):
        parent = lower(node.value).execute
        if isinstance(node, ast.Attribute):
            attr = node.attr

            def operation(host, env):
                if attr.startswith('_'):
                    raise ValueError('Private goal attributes are forbidden')
                value = parent(host, env)
                return value.get(attr) if isinstance(value, dict) else None
        else:
            index = lower(node.slice).execute

            def operation(host, env):
                value, key = parent(host, env), index(host, env)
                try:
                    return value[key] if value is not None else None
                except (KeyError, IndexError, TypeError):
                    return None
    elif isinstance(node, ast.BoolOp):
        operands = tuple(lower(item).execute for item in node.values)
        stop_on = isinstance(node.op, ast.Or)

        def operation(host, env):
            for operand in operands:
                value = operand(host, env)
                if bool(value) == stop_on:
                    break
            return value
    elif isinstance(node, ast.Compare) and all(type(op) in _COMPARISONS for op in node.ops):
        left_value = lower(node.left).execute
        chain = tuple((_COMPARISONS[type(op)], lower(item).execute)
                      for op, item in zip(node.ops, node.comparators))
        label = ast.unparse(node)
        concrete = not any(isinstance(item, ast.Constant) and item.value is None
                           or isinstance(item, ast.Name) and item.id == 'null'
                           for item in (node.left, *node.comparators))

        def operation(host, env):
            previous = host.concrete_comparison
            host.concrete_comparison = concrete
            try:
                left = left_value(host, env)
                passed = True
                for compare, right_value in chain:
                    right = right_value(host, env)
                    try:
                        result = compare(left, right)
                    except TypeError:
                        result = False
                    host.comparisons.append(dict(expression=label, left=left, right=right, passed=result))
                    passed = passed and result
                    left = right
                return passed
            finally:
                host.concrete_comparison = previous
    elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
          and node.func.id == 'matches' and len(node.args) == 2 and not node.keywords):
        subject, schema = (lower(item).execute for item in node.args)
        literal = node.args[1]
        # Only inert JSON literals qualify. Dynamic bindings, external
        # references and invalid schemas retain the ordinary evaluation order.
        validator = None
        nodes = tuple(ast.walk(literal))
        literal_schema = isinstance(literal, ast.Dict) and all(
            isinstance(n, (ast.Dict, ast.List, ast.Constant, ast.Load))
            and not (isinstance(n, ast.Dict) and None in n.keys)
            and not (isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith('$'))
            for n in nodes)
        if literal_schema:
            try:
                value = ast.literal_eval(literal)
                validator = Draft202012Validator(value)
            except (TypeError, ValueError, AttributeError):
                pass
        if validator is None:
            def operation(host, env):
                value = subject(host, env)
                return not list(Draft202012Validator(schema(host, env)).iter_errors(value))
        else:
            cost = sum(not isinstance(n, ast.Load) for n in nodes)

            def operation(host, env):
                value = subject(host, env)
                host.budget -= cost
                if host.budget < 0:
                    raise ValueError('Goal exceeded evaluation budget')
                return not list(validator.iter_errors(value))

    if operation is retained:
        execute = retained
    else:
        def execute(host, env):
            host.budget -= 1
            if host.budget < 0:
                raise ValueError('Goal exceeded evaluation budget')
            try:
                return operation(host, env)
            except Exception as error:
                if not getattr(error, '__notes__', None):
                    error.add_note(f"CL goal line {node.lineno}, column {node.col_offset + 1}")
                raise
    return Instruction(node.lineno, node.col_offset + 1, execute)


def _parse_goal(source):
    if len(source) > 12000:
        raise ValueError('Goal exceeds expression budget')
    tree = ast.parse(source, mode='eval')
    nodes = list(ast.walk(tree))
    if len(nodes) > 500:
        raise ValueError('Goal exceeds syntax budget')
    calls = []
    for node in nodes:
        if isinstance(node, ast.Call):
            try:
                name = qname(node.func)
            except ValueError:
                name = ''
            if name in {'len', 'base', 'count', 'matches'}:
                continue
            if isinstance(node.func, ast.Attribute) and node.func.attr in {'startswith', 'endswith', 'lower', 'strip', 'count'}:
                continue
            calls.append(name)
    return tree.body, calls, sorted({n.id for n in nodes if isinstance(n, ast.Name)})


def _pack(node):
    if isinstance(node, ast.AST):
        return [type(node).__name__, getattr(node, 'lineno', 0), getattr(node, 'col_offset', 0),
                *(_pack(value) for _, value in ast.iter_fields(node))]
    if isinstance(node, list):
        return ['*', *map(_pack, node)]
    return node


_AST_TYPES = {name: cls for name, cls in vars(ast).items()
              if isinstance(cls, type) and issubclass(cls, ast.AST)}


def _unpack(data):
    if not isinstance(data, list):
        return data
    if data[0] == '*':
        return list(map(_unpack, data[1:]))
    name, line, offset, *fields = data
    cls = _AST_TYPES[name]
    if len(fields) != len(cls._fields):
        raise ValueError('Incompatible goal IR fields')
    node = cls(**dict(zip(cls._fields, map(_unpack, fields))))
    if line:
        node.lineno, node.col_offset = line, offset
    return node


def encode_goal(source):
    """Emit data-only typed syntax, preflight call sites and required bindings."""
    try:
        body, calls, names = _parse_goal(source)
    except (SyntaxError, ValueError) as error:
        # Keep rejected historical definitions rejected, including Python's
        # exact filename, line, end offset and source fragment.
        return json.dumps({"error": type(error).__name__, "args": error.args})
    return json.dumps([_pack(body), calls, names], ensure_ascii=False, separators=(',', ':'))


def source_key(source):
    return hashlib.sha256(source.encode()).hexdigest()


_authored_images = {}


def install_images(images):
    """Install a locally attested compiler artifact. No bindings or evidence are loaded."""
    global _authored_images
    _authored_images = images


@lru_cache(maxsize=2048)
def compile_goal(source: str) -> GoalPlan:
    if len(source) > 12000:
        raise ValueError('Goal exceeds expression budget')
    encoded = _authored_images.get(source_key(source)) if _authored_images else None
    if encoded is None:
        body, calls, names = _parse_goal(source)
    else:
        program = json.loads(encoded)
        if isinstance(program, dict):
            kind = {"SyntaxError": SyntaxError, "IndentationError": IndentationError,
                    "TabError": TabError, "ValueError": ValueError}[program["error"]]
            args = program["args"]
            if issubclass(kind, SyntaxError) and len(args) == 2:
                args[1] = tuple(args[1])
            raise kind(*args)
        body, calls, names = program
        body = _unpack(body)
    return GoalPlan(lower(body), tuple(calls), frozenset(names))

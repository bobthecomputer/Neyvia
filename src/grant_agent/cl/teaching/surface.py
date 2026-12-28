"""Finite, disposable terminal surfaces. No imports, processes or live UI from data."""

from __future__ import annotations

import hashlib
import json
import re
from collections import deque
from dataclasses import dataclass
from typing import Callable

IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,31}")
KEY = re.compile(r"[A-Z][A-Z0-9_]{0,11}")
MAX_SCREENS = 256
MAX_KEYS = 16
MAX_DEPTH = 10


def digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_text(text, limit):
    if (
        not isinstance(text, str)
        or not text.strip()
        or len(text) > limit
        or not text.isprintable()
        or "<|" in text
        or "|>" in text
    ):
        raise ValueError("Expected bounded printable text, without chat markers")
    return text


@dataclass(frozen=True)
class Surface:
    """One private copy. Edges connect screen numbers, never tool names or code."""

    name: str
    docs: str
    keys: tuple[str, ...]
    screens: tuple[dict, ...]
    edges: tuple[dict, ...]

    def __post_init__(self):
        if not IDENTIFIER.fullmatch(self.name) or not 1 <= len(self.keys) <= MAX_KEYS:
            raise ValueError("Invalid name or key count")
        if len(set(self.keys)) != len(self.keys) or not all(KEY.fullmatch(k) for k in self.keys):
            raise ValueError("Expected unique terminal keys")
        if not 1 <= len(self.screens) == len(self.edges) <= MAX_SCREENS:
            raise ValueError("Expected one transition row per screen")
        if not 1 <= len(self.docs) <= 8192:
            raise ValueError("Missing or oversized local help")
        for line in self.docs.split("\n"):
            validate_text(line, 1024)
        if self.screens[0].get("phase") == "done":
            raise ValueError("Already complete")
        for screen, row in zip(self.screens, self.edges):
            if (
                "phase" not in screen
                or not 2 <= len(screen) <= 7
                or screen.keys() != self.screens[0].keys()
            ):
                raise ValueError("Screens need phase and the same output fields")
            for field, value in screen.items():
                if not IDENTIFIER.fullmatch(field):
                    raise ValueError("Bad field name")
                validate_text(value, 48)
            if screen["phase"] == "done" and row:
                raise ValueError("A completed screen cannot act")
            if not set(row).issubset(self.keys) or any(
                type(i) is not int or not 0 <= i < len(self.screens) for i in row.values()
            ):
                raise ValueError("Unknown control or destination")
        if len({digest(s) for s in self.screens}) != len(self.screens):
            raise ValueError("Ambiguous screens")

    @classmethod
    def from_data(cls, data):
        if set(data) != {"name", "docs", "keys", "screens", "edges"}:
            raise ValueError("Only offline surface data is supported")
        return cls(
            data["name"],
            data["docs"],
            tuple(data["keys"]),
            tuple(dict(s) for s in data["screens"]),
            tuple(dict(r) for r in data["edges"]),
        )

    @property
    def identity(self):
        return digest(vars(self))

    @property
    def fields(self):
        return tuple(k for k in self.screens[0] if k != "phase")

    def try_keys(self, keys):
        pos = 0
        for key in keys:
            pos = self.edges[pos].get(key, pos)
            if self.screens[pos]["phase"] == "done":
                break
        return dict(self.screens[pos])


def capture(
    name: str, docs: str, keys: tuple[str, ...], initial, observe: Callable, transition: Callable
) -> Surface:
    """For trusted, pure in-process adapters ONLY. Never bind a live action here.

    Enumerate branches on immutable values. Reject indistinguishable states,
    nondeterministic edges and truncated captures instead of guessing effects.
    """
    if not 1 <= len(keys) <= MAX_KEYS or not all(KEY.fullmatch(k) for k in keys):
        raise ValueError("Unsupported controls")
    states, positions, screens, edges = [initial], {initial: 0}, [], []
    for state in states:
        screen = dict(observe(state))
        row = {}
        if screen["phase"] != "done":
            for key in keys:
                nxt = transition(state, key)
                if nxt != transition(state, key) or dict(observe(state)) != screen:
                    raise ValueError("Adapter is not deterministic and disposable")
                if nxt is None:
                    continue
                if nxt not in positions:
                    if len(states) >= MAX_SCREENS:
                        raise ValueError("Capture too large")
                    positions[nxt] = len(states)
                    states.append(nxt)
                row[key] = positions[nxt]
        screens.append(screen)
        edges.append(row)
    return Surface(name, docs, keys, tuple(screens), tuple(edges))


def explore(surface):
    """Observe all reachable outputs, preferring the leftmost changed field on ties."""
    queue = deque([(0, ())])
    visited = {0}
    outputs = {}
    while queue:
        pos, path = queue.popleft()
        before = surface.screens[pos]
        if before["phase"] == "done":
            output = tuple(before[f] for f in surface.fields)
            outputs[output] = path
            continue

        def priority(item):
            key, dest = item
            after = surface.screens[dest]
            return next((i for i, f in enumerate(surface.fields) if before[f] != after[f]), 99), key

        for key, dest in sorted(surface.edges[pos].items(), key=priority):
            if dest not in visited:
                visited.add(dest)
                queue.append((dest, (*path, key)))
    if (
        len(visited) != len(surface.screens)
        or not outputs
        or max(map(len, outputs.values())) > MAX_DEPTH
    ):
        raise ValueError("Unreachable screens, no completed outputs or plan too long")
    return outputs


def self_explaining(surface: Surface) -> bool:
    """A literal form needs no extra instructions.

    Require visible field names in order, and a visible finish key. Check that
    *every* output really is produced just by pressing its labels then finish.
    A form with a mode switch, checksum or hidden confirmation is not exempt.
    """
    words = re.findall(r"[A-Za-z0-9_]+", surface.screens[0]["phase"].lower())
    fields = surface.fields
    if not all(name in words for name in fields):
        return False
    positions = [words.index(name) for name in fields]
    if positions != sorted(positions):
        return False
    if "then" not in words[positions[-1] + 1 :]:
        return False
    tail = words[words.index("then", positions[-1] + 1) + 1 :]
    for finish in surface.keys:
        if finish.lower() not in tail:
            continue
        outputs = explore(surface)
        if all(
            set(values).issubset(surface.keys)
            and surface.try_keys((*values, finish))
            == {"phase": "done", **dict(zip(fields, values))}
            and len(path) == len(fields) + 1
            for values, path in outputs.items()
        ):
            return True
    return False

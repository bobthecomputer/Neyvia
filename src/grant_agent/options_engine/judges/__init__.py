"""Frozen domain judge interface (shared by the three options-engine pieces).

    judge(option: dict, context: dict) -> dict
    # {"scores": {name: float}, "passed": bool, "evidence": [str]}

register(domain, judge_fn, feature_axes=...) installs a callable; get(domain)
returns that callable, or None for an unsupported domain. Scores are finite;
optional directions={score: 'min'|'max'} declares raw cost axes. Axis names
index option.artifact.features.
Built-ins are imported lazily, so sibling modules can drop in independently.
Candidate-supplied scores never replace these host-owned measurements.
"""
from __future__ import annotations

import importlib
import inspect
from math import isfinite
from pathlib import Path

from ...evolver_core import _hash

_REGISTRY = {}
_AXES = {}


def register(domain, judge_fn, feature_axes=()):
    if not isinstance(domain, str) or not domain or not callable(judge_fn):
        raise ValueError("A domain and callable judge are required")
    _REGISTRY[domain] = judge_fn
    _AXES[domain] = dict(feature_axes) if isinstance(feature_axes, dict) else tuple(feature_axes)
    return judge_fn


def get(domain):
    if domain not in _REGISTRY and domain in {"atlas-chronos", "atlas-spy"}:
        # Idea Atlas bot playtests: one module, two frozen judges.
        from . import game_sims
        for name, fn in game_sims.JUDGES.items():
            if name not in _REGISTRY:
                register(name, fn, game_sims.FEATURE_AXES)
    if domain not in _REGISTRY and domain in {"atlas-duel", "atlas-campaign", "atlas-pacing"}:
        # Idea Atlas bot playtests for reading-based combat, the layer between missions, and grind.
        from . import design_sims
        for name, fn in design_sims.JUDGES.items():
            if name not in _REGISTRY:
                register(name, fn, design_sims.FEATURE_AXES)
    if domain not in _REGISTRY and domain == "atlas-evidence":
        # Open Idea Atlases: the host reads the evidence file itself.
        from . import evidence
        register(domain, evidence.judge, evidence.FEATURE_AXES)
    if domain not in _REGISTRY and domain in {"design", "code", "math", "architecture"}:
        name = __name__ + "." + domain
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:
                raise
        else:
            if domain not in _REGISTRY:
                register(domain, module.judge, getattr(module, "FEATURE_AXES", ()))
    return _REGISTRY.get(domain)


def feature_axes(domain):
    get(domain)
    return _AXES.get(domain, ())


def identity(domain):
    fn = get(domain)
    if fn is None:
        return None
    return {"domain": domain, "callable": fn.__module__ + "." + fn.__name__,
            "sourceSha256": _hash(inspect.getsource(fn)),
            "moduleSha256": _hash(Path(inspect.getfile(fn)).read_text(encoding="utf-8"))}


def checked(result):
    if (not isinstance(result, dict) or type(result.get("passed")) is not bool
            or not isinstance(result.get("scores"), dict) or not result["scores"]
            or any(not isinstance(k, str) or type(v) not in (float, int) or not isfinite(v)
                   for k, v in result["scores"].items())
            or not isinstance(result.get("evidence"), list)
            or any(not isinstance(e, str) for e in result["evidence"])):
        raise ValueError("Invalid frozen judge result")
    return result

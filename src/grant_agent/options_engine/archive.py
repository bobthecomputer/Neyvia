"""Atomic quality-diversity cells; choices never masquerade as quality scores."""
from __future__ import annotations

from pathlib import Path
import time

from ..evolver_core import _hash, canonical_genome
from ..state_recovery import read_saved
from ..transition_memory import atomic_json, locked, read_json
from .judges import checked, feature_axes


def quality(result):
    scores = checked(result)["scores"]
    if "overall" in scores:
        return scores["overall"]
    directions = result.get("directions", {})
    def utility(name, value):
        if directions.get(name) == "min":
            return 1/(1+max(0., value))
        return value if 0 <= value <= 1 else value/(1+abs(value))
    return sum(utility(k, v) for k, v in scores.items())/len(scores)


class Archive:
    def __init__(self, root, *, directory=None):
        self.root = root
        self.path = Path(directory or Path(root)/".neyvia/options-engine")/"archive.json"

    def _read(self):
        """What is added to: a damaged one is kept as a copy first."""
        empty = {"cells": {}, "picks": {}}
        return read_saved(self.path, self.root, "The best ideas and your choices among them could not be read, so this list starts again.", instead=empty,
                          whole=lambda saved: all(isinstance(saved.get(key), dict) for key in empty)) or empty

    def cell(self, option, *, context=None, judge_identity=None, measured_features=None):
        axes = feature_axes(option["domain"])
        features = measured_features if measured_features is not None else (option.get("artifact") or {}).get("features", {})
        # Judgements from different goals/calibrations cannot compete in a cell.
        return _hash({"domain": option["domain"], "family": option.get("mechanismFamily") or option["lens"],
                      "features": {key: features.get(key, "unspecified") for key in axes},
                      "context": context, "judge": judge_identity})

    def offer(self, option, result, *, context=None, judge_identity=None):
        checked(result)
        key = self.cell(option, context=context, judge_identity=judge_identity, measured_features=result.get("features"))
        with locked(self.path):
            data = self._read()
            current = data["cells"].get(key)
            kept = result["passed"] and (not current or quality(result) > quality(current["judge"]))
            if kept:
                data["cells"][key] = {"option": option, "judge": result, "judgeIdentity": judge_identity,
                                       "context": context, "at": time.time()}
            atomic_json(self.path, data)
        return {"cell": key, "kept": bool(kept), "quality": quality(result)}

    def record_pick(self, option, event, *, context=None):
        key = _hash({"event": event, "option": option["id"]})
        with locked(self.path):
            data = self._read()
            data["picks"][key] = {"option": option, "event": event, "context": context}
            atomic_json(self.path, data)
        return key

    def elites(self):
        with locked(self.path):
            return list((read_json(self.path, {}).get("cells") or {}).values())

    def export(self, engine=None, domain_id=None):
        """Register elite text genomes in an established Evolver domain.

        Scores are diagnostic provenance. Evolver's own frozen evaluators must
        evaluate/promote; this never writes its Pareto table or sets incumbents.
        """
        rows = [{"genome": canonical_genome({"kind": "text", "text": row["option"]["text"]}),
                 "provenance": {"optionsEngine": row}} for row in self.elites()]
        if engine is not None:
            if not domain_id:
                raise ValueError("An established Evolver domain is required")
            return [engine.register_genome(domain_id, row["genome"], operator="options-engine-elite", provenance=row["provenance"]) for row in rows]
        return rows

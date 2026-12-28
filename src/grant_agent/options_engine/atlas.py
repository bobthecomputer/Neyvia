"""Idea Atlas: turn a domain into a map, find empty spots next to proven ideas,
generate candidates there, judge them with real tests and keep the best per
region.

Built on the options engine, not beside it:

* map placement uses the engine's frozen novelty encoder (``laya_bridge.Embedder``,
  MiniLM) when it is available; otherwise a declared word-hash encoder is used
  and the reason is shown, never silently substituted;
* empty-but-close spots come from ``novelty.gaps`` (density valleys between
  proven neighbourhoods) plus empty map cells beside acclaimed items;
* candidates are shaped by the engine's method ``LENSES``;
* judges are frozen options-engine judges (``judges.get('atlas-chronos')``...);
* the quality-diversity archive is the engine's ``Archive`` (best passing judge
  score per map cell).

Only the games domain is built. The other domains are declared with the
collector and judge they still need, so the UI can say exactly what is missing.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import time
import uuid

from ..evolver_core import _hash
from ..transition_memory import atomic_json, read_json
from .archive import Archive, quality
from .judges import checked, get as get_judge, identity as judge_identity
from .novelty import cosine, gap_check, gaps as density_gaps, nearest, novelty

VERSION = "idea-atlas-v1"
GRID = 10
DATA = Path(__file__).with_name("atlas_data")

# --------------------------------------------------------------------------
# Domains
# --------------------------------------------------------------------------

DOMAINS = {
    "games": {
        "title": "Game design lab",
        "status": "built",
        "plain": "Every game below is a dot. Games that play alike sit close together. Empty spots next to well-loved games are where new designs may be hiding.",
        "seed": "games.json",
        "itemNoun": "game",
        # Two invented examples, so the lab has something to show. Their ids name the judges and generators below.
        "briefs": {
            "chronos": {
                "title": "Example: the apprentice's duels", "example": True,
                "question": "A duelling game for phones where an apprentice studies a rival's spell until they can cast it too: easy to start, deep to master.",
                "judge": "atlas-chronos",
                "anchorNotes": ["chronos-brief", "chronos-perception", "chronos-impulse"],
                "test": "Bot playtest: a new player, a rule-following player and a planning expert play six duels on the same frozen seeds.",
            },
            "spy": {
                "title": "Example: the museum heist", "example": True,
                "question": "A break-in game seen from slightly above, where every level can be finished in several different ways.",
                "judge": "atlas-spy",
                "anchorNotes": ["spy-brief"],
                "test": "Planner and bot playtest on three fixed semi-overhead levels: how many separate approaches finish each level, and can a new player finish the tutorial.",
            },
        },
    },
    "power-systems": {
        "title": "Novel power systems", "status": "planned",
        "plain": "Power systems from novels, manga and games (concept skills, Nen, Allomancy, cursed techniques...) placed by how powers are gained, limited and countered.",
        "needs": ["A collector of written power-system descriptions with sources", "A rule-consistency judge plus the duel playtest reused as a balance test"],
    },
    "neyvia-features": {
        "title": "Neyvia vs the best apps", "status": "planned",
        "plain": "Neyvia's own features next to the best apps' features, so missing-but-adjacent features show up as empty spots.",
        "needs": ["Collector reading Neyvia's module map and saved app feature lists", "Judge: Neyvia CL contracts plus a user-path journey check for each candidate feature"],
    },
    "research-approaches": {
        "title": "Research approaches", "status": "planned",
        "plain": "Methods for a research question placed by assumptions and data needs; gaps are untried method combinations.",
        "needs": ["Collector of papers or method notes with citations", "Judge: reproduction on a held-out benchmark"],
    },
    "trading-strategies": {
        "title": "Trading strategy research", "status": "planned",
        "plain": "Strategy families placed by signal, horizon and risk. Research only: never advice, never live money.",
        "needs": ["Collector of strategy descriptions and price data", "Judge: out-of-sample (walk-forward) backtests only; in-sample results never count"],
        "guard": "Research only. Never investment advice, never connected to a broker or live money.",
    },
}

CATEGORICAL = ("camera", "pillar", "acquire", "time", "platform", "input", "session")
ORDINAL = ("onboarding", "depth", "systemic")
PLAIN_FEATURE = {
    "camera": "{} camera", "pillar": "{}", "acquire": "powers by {}", "time": "{} time",
    "platform": "{}", "input": "{} controls", "session": "{} sessions",
}
PLAIN_VALUE = {"fixed-kit": "a fixed kit", "progression": "levelling", "loot": "loot", "understanding": "understanding",
               "absorb": "absorbing", "craft": "crafting", "combine": "combining", "realtime": "real", "turn-based": "turn-based",
               "board": "board-like", "desktop": "PC or console", "mobile": "mobile", "both": "mobile and PC"}
ORDINAL_PLAIN = {"onboarding": ("hard to start", "easy to start"), "depth": ("shallow", "deep to master"),
                 "systemic": ("scripted", "systemic")}
ACCLAIM_WEIGHT = {0: .15, 1: .35, 2: .7, 3: 1.}


def _atlas_dir(root, domain):
    return Path(root) / ".neyvia" / "idea-atlas" / domain


def load_seed(domain):
    spec = DOMAINS.get(domain)
    if not spec or spec.get("status") != "built":
        raise ValueError("Domain is not built yet: " + str(domain))
    data = json.loads((DATA / spec["seed"]).read_text(encoding="utf-8"))
    items = [dict(row, kind=row.get("kind", "existing")) for row in data["items"]]
    items += [dict(row) for row in data.get("notes", [])]
    return data, items


# --------------------------------------------------------------------------
# Encoders and map vectors
# --------------------------------------------------------------------------

_STOP = set("the and with your you for that this from into are its their them they then when where which while what who all any can each every one two three only own out over than very just more most some such".split())
_ENCODER = {}


def _tokens(text):
    words = [w for w in re.findall(r"[a-z][a-z'-]{2,}", text.lower()) if w not in _STOP]
    return words + [a + "_" + b for a, b in zip(words, words[1:])]


def _hashed(tokens, dims, signed=True):
    vector = [0.] * dims
    for token in tokens:
        digest = hashlib.sha1(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "little") % dims
        vector[index] += (1. if digest[4] & 1 else -1.) if signed else 1.
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm else vector


def word_hash(texts):
    return [_hashed(_tokens(t), 256) for t in texts]


def encoder(cache_dir):
    """The engine's frozen semantic encoder, or a declared word-hash fallback."""
    key = str(cache_dir)
    if key in _ENCODER:
        return _ENCODER[key]
    forced = os.environ.get("NEYVIA_ATLAS_ENCODER", "").strip().lower()
    reason = "NEYVIA_ATLAS_ENCODER=words asked for the word-hash map" if forced == "words" else None
    if reason is None:
        try:
            from .laya_bridge import Embedder
            embed = Embedder(Path(cache_dir) / "encoder", laya_available=False)
            result = {"fn": embed, "name": embed.name, "identity": embed.identity, "semantic": True,
                      "duplicateThreshold": float(embed.calibration["duplicateThreshold"]),
                      "note": f"Placed with Neyvia's frozen {embed.name} encoder (the same one the options engine uses for novelty)."}
            _ENCODER[key] = result
            return result
        except Exception as exc:  # noqa: BLE001 - every cause is reported verbatim
            reason = f"{type(exc).__name__}: {exc}"
    result = {"fn": word_hash, "name": "word-hash", "identity": {"id": "atlas-word-hash", "dims": 256, "version": 1},
              "semantic": False, "unavailable": reason, "duplicateThreshold": .8,
              "note": "The semantic encoder is not available here, so the map uses tags plus a word-hash of each description. "
                      "Placement is coarser; nothing is pretending to be MiniLM. Reason: " + reason[:400]}
    _ENCODER[key] = result
    return result


def _unit(vector):
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm else vector


def vectorize(items, axes, text_vectors):
    """Tags, mechanics and description in one unit vector per item."""
    rows = []
    for item, text_vector in zip(items, text_vectors):
        cats = []
        for axis in CATEGORICAL:
            values = axes.get(axis, [])
            cats += [1. if item.get(axis) == v else 0. for v in values]
        shape = [(float(item.get(axis, 3)) - 3) / 2 for axis in ORDINAL]
        mechanics = _hashed(item.get("mechanics", []), 96, signed=False)
        blocks = [(_unit(cats), 1.), (shape, .6 / math.sqrt(len(ORDINAL))), (mechanics, .8), (_unit(text_vector), .8)]
        rows.append(_unit([x * w for block, w in blocks for x in block]))
    return rows


def _pca(vectors):
    import numpy as np
    matrix = np.asarray(vectors, dtype=float)
    mean = matrix.mean(0)
    _, _, vt = np.linalg.svd(matrix - mean, full_matrices=False)
    components = vt[:2]
    coords = (matrix - mean) @ components.T
    lo, hi = coords.min(0), coords.max(0)
    pad = (hi - lo) * .06
    return {"mean": mean.tolist(), "components": components.tolist(),
            "lo": (lo - pad).tolist(), "hi": (hi + pad).tolist()}


def project(basis, vector):
    import numpy as np
    raw = (np.asarray(vector) - np.asarray(basis["mean"])) @ np.asarray(basis["components"]).T
    lo, hi = np.asarray(basis["lo"]), np.asarray(basis["hi"])
    xy = (raw - lo) / np.where(hi - lo == 0, 1, hi - lo)
    return [float(min(1., max(0., v))) for v in xy]


def cell_of(xy):
    return [min(GRID - 1, int(xy[0] * GRID)), min(GRID - 1, int(xy[1] * GRID))]


def _axis_labels(items, coords, axes):
    """Explain each map direction by the tags that move with it."""
    import numpy as np
    features = []
    for axis in CATEGORICAL:
        for value in axes.get(axis, []):
            column = np.asarray([1. if it.get(axis) == value else 0. for it in items])
            if column.sum() >= 3:
                features.append((PLAIN_FEATURE[axis].format(PLAIN_VALUE.get(value, value)), column))
    for axis in ORDINAL:
        column = np.asarray([float(it.get(axis, 3)) for it in items])
        features.append((ORDINAL_PLAIN[axis][1], column))
        features.append((ORDINAL_PLAIN[axis][0], -column))
    labels = []
    for dim in range(2):
        coord = np.asarray([c[dim] for c in coords])
        scored = []
        for name, column in features:
            if column.std() == 0:
                continue
            scored.append((float(np.corrcoef(coord, column)[0, 1]), name))
        scored.sort()
        low = [n for r, n in scored[:3] if r < -.15]
        high = [n for r, n in scored[::-1][:3] if r > .15]
        labels.append({"low": ", ".join(low[:2]) or "-", "high": ", ".join(high[:2]) or "-"})
    return {"x": labels[0], "y": labels[1]}


def build_map(root, domain):
    data, items = load_seed(domain)
    directory = _atlas_dir(root, domain)
    enc = encoder(directory)
    key = _hash({"version": VERSION, "seed": data, "encoder": enc["identity"]})
    path = directory / "map.json"
    cached = read_json(path, None)
    if cached and cached.get("key") == key:
        cached["encoder"] = {k: v for k, v in enc.items() if k != "fn"}
        return cached
    texts = [it["title"] + ". " + it["text"] for it in items]
    vectors = vectorize(items, data["axes"], enc["fn"](texts))
    basis = _pca([v for v, it in zip(vectors, items) if it["kind"] == "existing"])
    coords = [project(basis, v) for v in vectors]
    for item, xy in zip(items, coords):
        item.update(x=round(xy[0], 4), y=round(xy[1], 4), cell=cell_of(xy))
    existing = [i for i, it in enumerate(items) if it["kind"] == "existing"]
    result = {"key": key, "version": VERSION, "domain": domain, "grid": GRID, "items": items, "vectors": vectors,
              "basis": basis, "axes": _axis_labels([items[i] for i in existing], [coords[i] for i in existing], data["axes"]),
              "featureAxes": data["axes"], "provenance": data["provenance"], "builtAt": time.time()}
    atomic_json(path, result)
    result["encoder"] = {k: v for k, v in enc.items() if k != "fn"}
    return result


# --------------------------------------------------------------------------
# Empty-but-close targets
# --------------------------------------------------------------------------

def _brief_vector(atlas, brief):
    if atlas.get("briefVector"):
        return atlas["briefVector"]  # open atlases: the question plus its goals
    ids = set(DOMAINS[atlas["domain"]]["briefs"][brief]["anchorNotes"])
    rows = [v for v, it in zip(atlas["vectors"], atlas["items"]) if it["id"] in ids]
    return _unit([sum(col) / len(rows) for col in zip(*rows)])


def _relevance(atlas, brief):
    target = _brief_vector(atlas, brief)
    return [max(0., cosine(v, target)) for v in atlas["vectors"]]


_TARGETS = {}


def targets(atlas, brief, limit=8):
    """Empty spots next to proven items, ranked by closeness to the brief.

    Two sources: the engine's density valleys between proven neighbourhoods,
    and empty map cells bordered by acclaimed items. The search is pure Python
    (about 2 s), so it is memoised per map version, brief and limit.
    """
    key = (atlas["key"], brief, limit)
    if key not in _TARGETS:
        _TARGETS.clear() if len(_TARGETS) > 16 else None
        _TARGETS[key] = _find_targets(atlas, brief, limit)
    return [dict(t) for t in _TARGETS[key]]


def _find_targets(atlas, brief, limit):
    items, vectors = atlas["items"], atlas["vectors"]
    relevance = _relevance(atlas, brief)
    existing = [i for i, it in enumerate(items) if it["kind"] == "existing"]
    found = []
    light = [{"index": i, "id": items[i]["id"]} for i in existing]
    for gap in density_gaps([vectors[i] for i in existing], light, max_gaps=12, neighbours=4):
        anchor_ids = [a["index"] for a in gap["anchors"]]
        proven = sum(ACCLAIM_WEIGHT[items[i]["acclaim"]] for i in anchor_ids) / len(anchor_ids)
        rel = sum(relevance[i] for i in anchor_ids) / len(anchor_ids)
        xy = project(atlas["basis"], gap["center"])
        found.append({"kind": "valley", "xy": xy, "cell": cell_of(xy), "anchors": anchor_ids,
                      "center": gap["center"], "radius": gap["radius"],
                      "score": gap["localKnnDistance"] * 4 * proven * rel ** 2,
                      "why": f"A sparse valley between two dense groups of {atlas.get('noun', 'games')}; both sides contain proven ones."})
    occupied = {}
    for i in existing:
        occupied.setdefault(tuple(items[i]["cell"]), []).append(i)
    for cx in range(GRID):
        for cy in range(GRID):
            if (cx, cy) in occupied:
                continue
            around = [i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in occupied.get((cx + dx, cy + dy), [])]
            if len(around) < 2:
                continue
            around.sort(key=lambda i: -(ACCLAIM_WEIGHT[items[i]["acclaim"]] * relevance[i]))
            proven = sum(ACCLAIM_WEIGHT[items[i]["acclaim"]] * relevance[i] ** 2 for i in around[:4])
            anchors = around[:3]
            center = _unit([sum(vectors[i][d] for i in anchors) / len(anchors) for d in range(len(vectors[0]))])
            found.append({"kind": "frontier", "xy": [(cx + .5) / GRID, (cy + .5) / GRID], "cell": [cx, cy],
                          "anchors": anchors, "center": center, "radius": None, "score": proven / 4,
                          "why": f"An empty square with {len(around)} {atlas.get('noun', 'games')} around it, including proven ones."})
    found.sort(key=lambda t: -t["score"])
    kept = []
    for target in found:
        if all(math.dist(target["xy"], k["xy"]) > .09 for k in kept):
            kept.append(target)
        if len(kept) >= limit:
            break
    for target in kept:
        target["id"] = _hash({"kind": target["kind"], "cell": target["cell"], "brief": brief})[:12]
        target["anchorTitles"] = [items[i]["title"] for i in target["anchors"]]
        target["anchorIds"] = [items[i]["id"] for i in target["anchors"]]
        target["relevance"] = round(sum(relevance[i] for i in target["anchors"]) / len(target["anchors"]), 3)
    return kept


# --------------------------------------------------------------------------
# Candidate generation (built-in recombination, no model call)
# --------------------------------------------------------------------------

MECH_TO_CONCEPT = {
    "slowmo-meter": "perception", "bullet-time": "perception", "witch-time": "perception", "reflex-slowmo": "perception",
    "time-moves-when-you-move": "perception", "perception": "perception", "time-bubble": "perception", "time-stop": "perception",
    "telekinesis-throw": "impulse", "gravity-gun": "impulse", "throw-anything": "impulse", "seize-enemy": "impulse",
    "copy-ability": "absorption", "swallow-enemy": "absorption", "boss-weapon-gain": "absorption", "consume-to-learn": "absorption",
    "absorb-power-source": "absorption", "memory-absorb": "absorption", "learn-by-defending": "absorption",
    "probability-manipulation": "probability", "hit-chance": "probability", "dice-allocation": "probability", "slot-synergy": "probability",
    "deflect-timing": "parry", "parry-timing": "parry", "freeflow-counter": "parry", "perfect-dodge": "parry", "swipe-parry": "parry",
    "posture-break": "parry", "parry": "parry", "deflect-bullets": "parry",
    "rewind": "rewind", "recall-rewind-object": "rewind", "timeline-reset": "rewind", "undo": "rewind",
    "enemy-adaptation": "adaptation", "nemesis-system": "adaptation", "learning-predator": "adaptation", "camouflage-index": "adaptation",
    "evolution-by-use": "evolution", "evolve-weapons": "evolution", "evolution-stages": "evolution", "craft-from-prey": "evolution",
    "infinite-scaling": "infinity", "item-stacking": "infinity", "multiplier-stacking": "infinity", "style-rank": "infinity",
    "combo-variety": "infinity", "proc-chains": "infinity",
}
BRIEF_CONCEPTS = ["adaptation", "evolution", "absorption", "probability", "infinity"]
CONCEPT_TITLE = {"perception": "Slow the moment", "impulse": "Throw what you understand", "absorption": "Drink their power",
                 "probability": "Bend the odds", "parry": "Read and return", "rewind": "Undo the wound",
                 "adaptation": "Grow resistant", "evolution": "Powers that grow", "infinity": "Never repeat, never stop"}
LEARN_SHORT = {"observe": "learned by watching", "endure": "learned by getting hit", "analyze": "learned by studying"}
MECH_TO_MOVE = {
    "disguise": "disguise", "shapeshift-disguise": "disguise", "social-stealth": "blend", "blend-in-crowd": "blend",
    "body-hiding": "hide-body", "stealth-kill": "knockout", "stealth-deathblow": "knockout", "cqc": "knockout", "pounce": "knockout",
    "assassination": "knockout", "stealth-assassination": "knockout", "nonlethal": "knockout", "tranquilizer": "knockout",
    "distraction": "distract", "noise-lure": "distract", "visible-sound-rings": "distract", "terror": "distract",
    "shadow-hiding": "hide", "hiding": "hide", "shadow-teleport": "hide", "invisibility": "hide",
    "lockpick": "lockpick", "hacking": "lockpick", "rewire-circuits": "lockpick", "camera-hacking": "lockpick",
    "verticality": "vent", "parkour": "vent", "grappling-hook": "vent", "blink-teleport": "vent", "rope-arrows": "vent",
    "pickpocket": "pickpocket", "loot-goal": "pickpocket",
    "time-stop": "focus", "freeze-to-plan": "focus", "pause-to-plan": "focus", "reflex-slowmo": "focus", "shadow-mode-queue": "focus",
    "showdown-pause": "focus", "slowmo-meter": "focus", "time-moves-when-you-move": "focus",
    "telekinesis-throw": "throw", "throw-anything": "throw", "gravity-gun": "throw", "accident-kill": "throw",
    "observation": "observe", "schedule-learning": "observe", "learn-enemy-pattern": "observe", "detective-vision": "observe",
    "patrol-timing": "observe", "peek": "observe", "tells": "observe",
}
METER_MECHANICS = {"light-meter", "sound-meter", "ki-meter-awareness", "camouflage-index", "alarm-clock", "suspicion"}
LENS_IDS = ["morphological-combination", "scamper", "boundary-inversion", "conservation-law", "temporal-reframe",
            "counterfactual", "cross-field-analogy", "visible-pain"]
LENS_PLAIN = {
    "morphological-combination": "Mixes one ingredient from each neighbour.",
    "scamper": "Combines two powers into a chain.",
    "boundary-inversion": "Flips a fixed rule into something you or your enemy control.",
    "conservation-law": "Treats power as a limited budget you must trade.",
    "temporal-reframe": "Changes when consequences land.",
    "counterfactual": "Removes one resource the neighbours rely on.",
    "cross-field-analogy": "Borrows a working mechanism from another field.",
    "visible-pain": "Removes the thing that makes new players quit.",
}


def _lenses():
    from .core import LENSES
    table = {row["id"]: row for row in LENSES}
    return [table[i] for i in LENS_IDS if i in table]


def _anchor_mechanics(items, anchors):
    return [m for i in anchors for m in items[i].get("mechanics", [])]


def chronos_candidate(items, anchors, lens, rng):
    mechs = _anchor_mechanics(items, anchors)
    from_anchors = []
    for m in mechs:
        concept = MECH_TO_CONCEPT.get(m)
        if concept and concept not in from_anchors:
            from_anchors.append(concept)
    rng.shuffle(from_anchors)
    brief = [c for c in BRIEF_CONCEPTS if c not in from_anchors]
    rng.shuffle(brief)
    signature = rng.choice(["perception", "impulse"])
    picks = (from_anchors[:2] if lens == "morphological-combination" else from_anchors[:1]) + brief[:1]
    if signature not in picks and len(picks) < 3:
        picks.append(signature)
    learn = "observe"
    if any(items[i].get("acquire") == "absorb" for i in anchors):
        learn = "endure"
    genome = {"concepts": [{"id": c, "need": rng.choice([2, 3])} for c in picks[:3]], "learn": learn,
              "resource": rng.choice(["focus", "focus", "heat"]), "combo": False, "enemyAdapts": False, "conserved": False}
    if lens == "scamper":
        genome["combo"] = True
    elif lens == "boundary-inversion":
        genome["enemyAdapts"] = True
    elif lens == "conservation-law":
        genome["conserved"], genome["slots"] = True, 2
        extra = next((c for c in BRIEF_CONCEPTS + ["parry"] if c not in picks), "parry")
        genome["concepts"].append({"id": extra, "need": 3})
    elif lens == "temporal-reframe":
        genome["learn"] = "endure"
        if all(c["id"] != "rewind" for c in genome["concepts"]):
            genome["concepts"].append({"id": "rewind", "need": 3})
    elif lens == "counterfactual":
        genome["resource"] = "cooldown"
    elif lens == "cross-field-analogy":
        genome["learn"] = "analyze"
    elif lens == "visible-pain":
        for c in genome["concepts"]:
            c["need"] = 2
        if all(c["id"] != "adaptation" for c in genome["concepts"]):
            genome["concepts"].append({"id": "adaptation", "need": 2})
    genome["concepts"] = genome["concepts"][:4]
    return genome


def chronos_describe(genome, anchors_titles, lens):
    from .judges.game_sims import CONCEPTS, LEARN_MODES
    ids = [c["id"] for c in genome["concepts"]]
    main = next((i for i in ids if CONCEPTS[i]["active"]), ids[0])
    second = next((i for i in ids if i != main), None)
    title = f"{CONCEPT_TITLE[main]}" + (f" + {second}" if second else "") + f", {LEARN_SHORT[genome['learn']]}"
    resource = {"focus": "a focus meter that refills each turn", "cooldown": "cooldowns (no meter)",
                "heat": "heat that builds up and stuns you if you overdo it"}[genome.get("resource", "focus")]
    lines = [f"You unlock powers by {LEARN_MODES[genome['learn']]}: " +
             "; ".join(f"{i} ({CONCEPTS[i]['plain']}, after {c['need']} lessons)" for i, c in zip(ids, genome["concepts"])) + "."]
    lines.append(f"Powers cost {resource}.")
    if genome.get("combo"):
        lines.append("Chaining two different powers back to back hits 50% harder.")
    if genome.get("enemyAdapts"):
        lines.append("Enemies learn you too: spam one action and it loses its bite.")
    if genome.get("conserved"):
        lines.append(f"You can hold only {genome.get('slots', 2)} understood powers; learning a new one pushes out the oldest.")
    lines.append(LENS_PLAIN[lens] + " Neighbours: " + ", ".join(anchors_titles[:2]) + ".")
    gestures = sorted({CONCEPTS[i]["gesture"] for i in ids if CONCEPTS[i]["gesture"]} | {"tap"})
    active = sum(1 for i in ids if CONCEPTS[i]["active"])
    features = {"camera": "third-person", "pillar": "combat",
                "acquire": "absorb" if "absorption" in ids and genome["learn"] == "endure" else "understanding",
                "time": "rewind" if "rewind" in ids else "slow-motion" if "perception" in ids else "realtime",
                "platform": "mobile", "input": "simple" if len(gestures) <= 2 else "medium", "session": "short",
                "onboarding": max(1, 5 - max(0, active - 2) - (genome["learn"] == "analyze")),
                "depth": min(5, 3 + bool(genome.get("combo")) + bool(genome.get("conserved")) + bool(genome.get("enemyAdapts"))),
                "systemic": min(5, 2 + len(ids) // 2 + bool(genome.get("combo"))),
                "mechanics": sorted({m for m, c in MECH_TO_CONCEPT.items() if c in ids})[:8] + ["understanding-unlock", lens]}
    return title, " ".join(lines), features


def spy_candidate(items, anchors, lens, rng):
    mechs = _anchor_mechanics(items, anchors)
    moves = []
    for m in mechs:
        move = MECH_TO_MOVE.get(m)
        if move and move not in moves:
            moves.append(move)
    rng.shuffle(moves)
    moves = moves[:4] or ["disguise", "distract"]
    if "knockout" in moves and "hide-body" not in moves and rng.random() < .5:
        moves.append("hide-body")
    detection = "meter2" if set(mechs) & METER_MECHANICS else "instant"
    rules = {"detection": detection, "bodiesAlert": True}
    if lens == "morphological-combination":
        pass
    elif lens == "scamper":
        moves.append("focus")
    elif lens == "boundary-inversion":
        rules["detection"] = "meter3"
    elif lens == "conservation-law":
        moves = moves[:3]
    elif lens == "temporal-reframe":
        moves += ["observe", "focus"]
    elif lens == "counterfactual":
        moves = [m for m in moves if m != "disguise"] or ["distract"]
        moves.append("blend")
    elif lens == "cross-field-analogy":
        moves += ["throw", "distract"]
    elif lens == "visible-pain":
        rules["detection"] = "meter2"
        moves.append("observe")
    seen = []
    for m in moves:
        if m not in seen:
            seen.append(m)
    return {"moves": seen[:7], "rules": rules}


def spy_describe(genome, anchors_titles, lens):
    from .judges.game_sims import SPY_MOVES
    moves = genome["moves"]
    detect = {"instant": "Guards spot you instantly.", "meter2": "A suspicion meter gives you one second of grace.",
              "meter3": "A suspicion meter gives you two seconds of grace."}[genome["rules"]["detection"]]
    lead = next((m for m in moves if m not in ("observe",)), moves[0])
    title = {"disguise": "Uniform infiltrator", "knockout": "Silent takedowns", "distract": "Coin and corner",
             "blend": "Face in the crowd", "hide": "Shadow and crate", "lockpick": "Locks and wires",
             "vent": "Through the walls", "pickpocket": "Light fingers", "focus": "Frozen-second spy",
             "throw": "Thrown-object spy", "hide-body": "Clean-up crew", "observe": "Watch first"}[lead]
    if "focus" in moves and lead != "focus":
        title += " with a frozen second"
    text = ("Semi-overhead spy kit: " + "; ".join(f"{m} ({SPY_MOVES[m]})" for m in moves) + ". " + detect + " "
            + LENS_PLAIN[lens] + " Neighbours: " + ", ".join(anchors_titles[:2]) + ".")
    n = len(moves)
    features = {"camera": "semi-overhead", "pillar": "stealth", "acquire": "fixed-kit",
                "time": "slow-motion" if "focus" in moves else "realtime", "platform": "both",
                "input": "simple" if n <= 3 else "medium" if n <= 6 else "complex", "session": "short",
                "onboarding": max(1, 5 - max(0, n - 4)), "depth": min(5, 2 + n // 2), "systemic": min(5, 2 + n // 2),
                "mechanics": sorted({k for k, v in MECH_TO_MOVE.items() if v in moves})[:8] + [lens]}
    return title, text, features


GENERATORS = {"chronos": (chronos_candidate, chronos_describe), "spy": (spy_candidate, spy_describe)}
# Tags the brief fixes; every other tag is inherited from the target's neighbours.
LOCKED = {"chronos": ("acquire", "platform", "input", "time"), "spy": ("camera", "pillar", "time", "input")}


def blend_features(items, anchors, own, brief):
    """Neighbour majority for free tags, brief values for locked tags."""
    out = dict(own)
    for axis in CATEGORICAL:
        if axis in LOCKED[brief]:
            continue
        values = [items[i].get(axis) for i in anchors if items[i].get(axis)]
        if values:
            out[axis] = max(set(values), key=values.count)
    for axis in ORDINAL:
        values = [items[i].get(axis, 3) for i in anchors]
        out[axis] = round((own.get(axis, 3) + sum(values) / len(values)) / 2)
    borrowed = [m for i in anchors for m in items[i].get("mechanics", [])
                if (MECH_TO_CONCEPT if brief == "chronos" else MECH_TO_MOVE).get(m)]
    out["mechanics"] = sorted(set(own.get("mechanics", [])) | set(borrowed[:6]))
    return out
REFERENCES = {
    "chronos": {"title": "Starting point: slow time and throw objects",
                "genome": {"concepts": [{"id": "perception", "need": 2}, {"id": "impulse", "need": 2}], "learn": "observe", "resource": "focus"}},
    "spy": {"title": "Starting point: disguise, takedown and distraction",
            "genome": {"moves": ["disguise", "knockout", "hide-body", "distract"], "rules": {"detection": "instant", "bodiesAlert": True}}},
}


# --------------------------------------------------------------------------
# Run: targets -> candidates -> placement -> judges -> archive
# --------------------------------------------------------------------------

def _placement(atlas, vector):
    existing = [i for i, it in enumerate(atlas["items"]) if it["kind"] == "existing"]
    seed_vectors = [atlas["vectors"][i] for i in existing]
    xy = project(atlas["basis"], vector)
    close = nearest(vector, seed_vectors, 3)
    return {"xy": [round(xy[0], 4), round(xy[1], 4)], "cell": cell_of(xy),
            "novelty": round(novelty(vector, seed_vectors, 5)["distance"], 4),
            "closest": [{"id": atlas["items"][existing[r["index"]]]["id"], "title": atlas["items"][existing[r["index"]]]["title"],
                         "distance": round(r["distance"], 4)} for r in close]}


def _landing(target, vector, cell):
    if target["kind"] == "valley" and target.get("radius"):
        check = gap_check(vector, target)
        return {"hit": bool(check["hit"]), "plain": "landed inside the gap" if check["hit"] else "landed outside the gap",
                "distance": round(check["distance"], 4), "radius": round(check["radius"], 4)}
    ring = max(abs(cell[0] - target["cell"][0]), abs(cell[1] - target["cell"][1]))
    return {"hit": ring == 0, "near": ring <= 1,
            "plain": "landed in the empty square" if ring == 0 else "landed next to it" if ring == 1 else f"landed {ring} squares away",
            "ring": ring}


def _context_hash(atlas, brief):
    return _hash({"version": VERSION, "map": atlas["key"], "brief": brief})


def reference(root, domain, brief):
    """The current baseline, judged by the same frozen judge, cached by judge identity."""
    spec = DOMAINS[domain]["briefs"][brief]
    frozen = judge_identity(spec["judge"])
    path = _atlas_dir(root, domain) / brief / "reference.json"
    cached = read_json(path, None)
    if cached and cached.get("judgeIdentity") == frozen:
        return cached
    ref = REFERENCES[brief]
    result = checked(get_judge(spec["judge"])({"artifact": {"genome": ref["genome"]}}, {}))
    row = {"title": ref["title"], "genome": ref["genome"], "judge": result, "judgeIdentity": frozen}
    atomic_json(path, row)
    return row


def run(root, domain="games", brief="chronos", *, target_ids=None, max_targets=4, per_target=3, seed=None):
    started = time.perf_counter()
    spec = DOMAINS.get(domain) or {}
    if spec.get("status") != "built":
        raise ValueError(f"{spec.get('title', domain)} is not built yet; it needs: " + "; ".join(spec.get("needs", [])))
    if brief not in spec["briefs"]:
        raise ValueError("Unknown brief: " + str(brief))
    if not 1 <= int(per_target) <= len(LENS_IDS) or not 1 <= int(max_targets) <= 8:
        raise ValueError("Ask for 1-8 targets and 1-8 candidates per target")
    brief_spec = spec["briefs"][brief]
    atlas = build_map(root, domain)
    enc = encoder(_atlas_dir(root, domain))
    all_targets = targets(atlas, brief)
    chosen = [t for t in all_targets if t["id"] in set(target_ids)] if target_ids else all_targets[:int(max_targets)]
    if not chosen:
        raise ValueError("No matching empty spot on the current map; reload the atlas")
    judge = get_judge(brief_spec["judge"])
    frozen = judge_identity(brief_spec["judge"])
    archive = Archive(root, directory=_atlas_dir(root, domain) / brief)
    context = _context_hash(atlas, brief)
    make, describe = GENERATORS[brief]
    rng = random.Random(seed if seed is not None else uuid.uuid4().int)
    lenses = _lenses()
    seen_genomes, candidates, rejected = set(), [], []
    items = atlas["items"]
    for target in chosen:
        order = lenses[:]
        rng.shuffle(order)
        made = 0
        for lens in order:
            if made >= int(per_target):
                break
            genome = make(items, target["anchors"], lens["id"], rng)
            key = _hash(genome)
            if key in seen_genomes:
                rejected.append({"lens": lens["id"], "targetId": target["id"], "reason": "same rules as an earlier candidate"})
                continue
            seen_genomes.add(key)
            title, text, features = describe(genome, target["anchorTitles"], lens["id"])
            features = blend_features(items, target["anchors"], features, brief)
            vector = vectorize([features], atlas["featureAxes"], enc["fn"]([title + ". " + text]))[0]
            place = _placement(atlas, vector)
            option = {"id": uuid.uuid4().hex, "domain": brief_spec["judge"], "lens": lens["id"], "mechanismFamily": "atlas",
                      "title": title, "text": text, "artifact": {"genome": genome, "features": features},
                      "targetId": target["id"], "targetKind": target["kind"], "anchors": target["anchorTitles"],
                      "lensInstruction": lens["instruction"], **place}
            result = checked(judge(option, {"cell": place["cell"]}))
            if judge_identity(brief_spec["judge"]) != frozen:
                raise ValueError("Frozen judge changed during the run")
            option["landing"] = _landing(target, vector, place["cell"])
            option["judge"] = result
            option["archive"] = archive.offer(option, result, context=context, judge_identity=frozen)
            candidates.append(option)
            made += 1
    candidates.sort(key=lambda o: (o["judge"]["passed"], quality(o["judge"])), reverse=True)
    record = {"id": uuid.uuid4().hex, "version": VERSION, "domain": domain, "brief": brief, "at": time.time(),
              "targets": [{k: v for k, v in t.items() if k != "center"} for t in chosen],
              "candidates": candidates, "rejected": rejected, "judgeIdentity": frozen, "context": context,
              "encoder": {k: v for k, v in enc.items() if k != "fn"}, "writer": "built-in recombination (no model call)",
              "passed": sum(o["judge"]["passed"] for o in candidates),
              "keptInArchive": sum(o["archive"]["kept"] for o in candidates),
              "durationMs": round((time.perf_counter() - started) * 1000)}
    atomic_json(_atlas_dir(root, domain) / brief / "runs" / (record["id"] + ".json"), record)
    return record


# --------------------------------------------------------------------------
# State for the chat panel
# --------------------------------------------------------------------------

def _item_view(item):
    keep = ("id", "title", "year", "kind", "x", "y", "cell", "acclaim", "onboarding", "depth", "text", "mechanics", "source",
            *CATEGORICAL, "systemic")
    return {k: item[k] for k in keep if k in item}


def _candidate_view(option):
    return {k: option.get(k) for k in ("id", "title", "text", "lens", "lensInstruction", "xy", "cell", "novelty", "closest",
                                       "landing", "judge", "archive", "anchors", "targetId", "targetKind")} | {
        "genome": option.get("artifact", {}).get("genome"), "features": option.get("artifact", {}).get("features")}


def domains():
    return [{"id": key, "title": spec["title"], "status": spec["status"], "plain": spec["plain"],
             "needs": spec.get("needs", []), "guard": spec.get("guard"),
             "briefs": [{"id": b, "title": s["title"], "question": s["question"], "test": s["test"], "example": bool(s.get("example"))}
                        for b, s in spec.get("briefs", {}).items()]} for key, spec in DOMAINS.items()]


def state(root, domain="games", brief="chronos"):
    spec = DOMAINS.get(domain)
    if not spec:
        raise ValueError("Unknown domain")
    from . import atlas_open
    base = {"version": VERSION, "domains": domains(), "domain": domain, "brief": brief, "openAtlases": atlas_open.list_atlases(root),
            "explain": {
                "what": "Idea Atlas puts everything that already exists in a field on one map. Things that work alike sit close together.",
                "how": "It looks for empty spots right next to proven work, invents candidates there, tests each one for real and keeps the best candidate in every square of the map.",
                "limits": "The tests are bot playtests of simplified rules. They catch broken or shallow rule sets; only people playing can say what is fun.",
            }}
    if spec["status"] != "built":
        return {**base, "built": False}
    if brief not in spec["briefs"]:
        raise ValueError("Unknown brief")
    atlas = build_map(root, domain)
    directory = _atlas_dir(root, domain) / brief
    context = _context_hash(atlas, brief)
    elites = [row for row in Archive(root, directory=directory).elites() if row.get("context") == context]
    runs = sorted((read_json(p, {}) for p in (directory / "runs").glob("*.json")), key=lambda r: r.get("at", 0), reverse=True)
    target_rows = targets(atlas, brief)
    return {**base, "built": True,
            "briefInfo": {"id": brief, **{k: v for k, v in spec["briefs"][brief].items() if k != "anchorNotes"}},
            "encoder": atlas["encoder"], "provenance": atlas["provenance"],
            "map": {"grid": GRID, "axes": atlas["axes"], "items": [_item_view(i) for i in atlas["items"]]},
            "targets": [{k: v for k, v in t.items() if k not in ("center", "anchors")} for t in target_rows],
            "archive": {"cells": len(elites), "elites": sorted(
                [{**_candidate_view(row["option"]), "judge": row["judge"], "at": row.get("at")} for row in elites],
                key=lambda r: -quality(r["judge"]))},
            "runs": [{"id": r["id"], "at": r["at"], "candidates": len(r.get("candidates", [])), "passed": r.get("passed", 0),
                      "kept": r.get("keptInArchive", 0), "durationMs": r.get("durationMs"), "writer": r.get("writer")} for r in runs[:8]],
            "latest": [_candidate_view(o) for o in (runs[0]["candidates"] if runs else [])],
            "reference": reference(root, domain, brief)}


def http(root, method, query, body):
    """GET -> state; POST {op: 'run'|'state', args} -> run receipt plus fresh state."""
    pick = lambda key, default: (query.get(key) or [default])[0]
    if method == "GET":
        return state(root, pick("domain", "games"), pick("brief", "chronos"))
    op, args = str(body.get("op") or "state"), body.get("args") or {}
    domain, brief = str(args.get("domain") or "games"), str(args.get("brief") or "chronos")
    if op == "open":
        # An agent-made atlas for any question (atlas_open), with the points for the panel.
        from . import atlas_open
        return {**atlas_open.look(root, atlas_id=str(args.get("atlas") or ""), full=True), "domains": domains(),
                "openAtlases": atlas_open.list_atlases(root)}
    if op == "list":
        # The screen's first page: the saved atlases and the labs, without building any map.
        from . import atlas_open
        return {"openAtlases": atlas_open.list_atlases(root), "domains": domains()}
    if op == "games":
        # The Game Studio shelf: the person's games that have a brief, in rank order.
        from . import atlas_open
        return atlas_open.games(root)
    if op == "state":
        return state(root, domain, brief)
    if op != "run":
        raise ValueError("Use op 'run' or 'state'")
    target_ids = args.get("targetIds")
    if target_ids is not None and (not isinstance(target_ids, list) or not all(isinstance(t, str) for t in target_ids)):
        raise ValueError("targetIds must be a list of target ids")
    record = run(root, domain, brief, target_ids=target_ids, max_targets=int(args.get("maxTargets") or 4),
                 per_target=int(args.get("perTarget") or 3))
    summary = {k: record[k] for k in ("id", "passed", "keptInArchive", "durationMs", "writer")} | {"candidates": len(record["candidates"])}
    return {"run": summary, "state": state(root, domain, brief)}

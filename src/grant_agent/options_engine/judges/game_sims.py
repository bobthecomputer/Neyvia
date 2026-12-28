"""Bot playtests for Idea Atlas game candidates (frozen options-engine judges).

Two small, deterministic simulations judge structured game-design genomes:

* ``atlas-chronos`` - a turn-based duel run where understanding a phenomenon
  (watching or enduring it) unlocks the matching concept skill. A random new
  player, a rule-following casual player and a rollout-planning expert play
  the same frozen seeds. Easy to start = the new player clears the opening
  fights; deep to master = planning beats both; variety = the expert spreads
  its play; understanding = the expert's damage really comes from unlocked
  concepts; mobile = few gestures and short fights.
* ``atlas-spy`` - three fixed semi-overhead grid levels with patrolling
  guards and vision cones. A breadth-first planner counts how many separate
  approach families (timing, disguise, takedown, distraction, crowd,
  infiltration, Chronos moves) can each finish a level on their own; a naive
  new-player bot measures onboarding.

Both return the options-engine judge shape ``{scores, passed, evidence,
features}``. They measure an abstract model of the candidate's rules, not the
finished game: a bot playtest is evidence about the rule set, never proof of
fun. Human playtests decide that.
"""
from __future__ import annotations

from collections import deque
from math import gcd, log
import random

SIM_VERSION = "game-sims-v1"
FEATURE_AXES = ("cellX", "cellY")

# --------------------------------------------------------------------------
# Chronos: understanding grants power
# --------------------------------------------------------------------------

CONCEPTS = {
    "perception": {"phenomenon": "speed", "cost": 3, "gesture": "hold", "active": True,
                   "plain": "slow time: hit once and a half and dodge this turn's attack"},
    "impulse": {"phenomenon": "force", "cost": 2, "gesture": "swipe", "active": True,
                "plain": "grab a nearby object and throw it"},
    "absorption": {"phenomenon": "energy", "cost": 1, "gesture": "hold", "active": True,
                   "plain": "soak an attack you understand and store it for your next strike"},
    "probability": {"phenomenon": "chance", "cost": 2, "gesture": "tap", "active": True,
                    "plain": "bend the odds for two turns: their attacks miss, your strikes crit"},
    "parry": {"phenomenon": "force", "cost": 1, "gesture": "tap", "active": True,
              "plain": "read a melee strike and send it back (punished if you misread)"},
    "rewind": {"phenomenon": "time", "cost": 5, "gesture": "draw", "active": True,
               "plain": "undo the last hit you took"},
    "adaptation": {"phenomenon": "any", "cost": 0, "gesture": None, "active": False,
                   "plain": "take less damage from anything you already understand"},
    "evolution": {"phenomenon": "growth", "cost": 0, "gesture": None, "active": False,
                  "plain": "each concept grows stronger the more you use it"},
    "infinity": {"phenomenon": "loop", "cost": 0, "gesture": None, "active": False,
                 "plain": "every different action in a row adds power until you are hit"},
}
LEARN_MODES = {"observe": "watching it happen near you", "endure": "getting hit by it",
               "analyze": "spending a turn to study it"}

# Enemy: hp, intents cycle of (phenomenon, damage, kind). Kinds: melee/ranged/heavy/heal/gamble.
ENEMIES = {
    "striker": {"hp": 52, "intents": [("speed", 11, "melee"), ("speed", 11, "melee"), ("force", 18, "melee")]},
    "pyre": {"hp": 60, "intents": [("energy", 14, "ranged"), ("energy", 14, "ranged"), ("speed", 10, "melee")]},
    "brute": {"hp": 91, "intents": [("force", 27, "heavy"), ("force", 0, "rest"), ("force", 13, "melee")], "armor": .6},
    "gambler": {"hp": 60, "intents": [("chance", 32, "gamble"), ("speed", 10, "melee"), ("chance", 32, "gamble")]},
    "hydra": {"hp": 78, "intents": [("growth", 14, "melee"), ("growth", 11, "heal"), ("energy", 16, "ranged")]},
    "clockwork": {"hp": 109, "intents": [("time", 19, "ranged"), ("loop", 14, "melee"), ("speed", 13, "melee"), ("force", 24, "heavy")]},
}
RUN = [("striker", .7), ("pyre", .85), ("brute", 1.), ("gambler", 1.), ("hydra", 1.), ("clockwork", 1.2)]
MAX_TURNS = 40
SEEDS = tuple(range(1503, 1503 + 8))


class _Duel:
    __slots__ = ("g", "rng", "hp", "focus", "heat", "understand", "unlocked", "uses", "enemy", "ehp",
                 "emax", "turn", "luck", "charge", "stack", "last", "lastConcept", "lastHit", "object",
                 "rewound", "dmgBySource", "fight", "adaptCount", "stunned")

    def clone(self):
        other = _Duel.__new__(_Duel)
        for key in self.__slots__:
            value = getattr(self, key)
            setattr(other, key, dict(value) if isinstance(value, dict) else list(value) if isinstance(value, list) else value)
        other.rng = random.Random(self.rng.random())
        return other


def _intent(d):
    intents = ENEMIES[d.enemy]["intents"]
    return intents[d.turn % len(intents)]


def _concept_list(g):
    return [c["id"] for c in g["concepts"]]


def _has(d, concept):
    return concept in d.unlocked


def _power(d, concept):
    level = min(5, d.uses.get(concept, 0)) if _has(d, "evolution") else 0
    return 1 + .12 * level


def _unlock(d):
    g = d.g
    for c in g["concepts"]:
        cid = c["id"]
        if cid in d.unlocked:
            continue
        need = c.get("need", 3)
        phen = CONCEPTS[cid]["phenomenon"]
        known = max(d.understand.values(), default=0) if phen == "any" else d.understand.get(phen, 0)
        if known >= need:
            d.unlocked.append(cid)
    if g.get("conserved") and len(d.unlocked) > g.get("slots", 2):
        d.unlocked = d.unlocked[-g.get("slots", 2):]


def _start(g, seed):
    d = _Duel()
    d.g, d.rng = g, random.Random(seed)
    d.hp, d.focus, d.heat = 100., 2, 0
    d.understand, d.unlocked, d.uses = {}, [c["id"] for c in g["concepts"] if c.get("need", 3) <= 0], {}
    d.dmgBySource = {}
    d.fight = -1
    d.stunned = False
    _next_fight(d)
    return d


def _next_fight(d):
    d.fight += 1
    if d.fight >= len(RUN):
        return False
    name, scale = RUN[d.fight]
    d.enemy, d.ehp = name, ENEMIES[name]["hp"] * scale
    d.emax = d.ehp
    d.turn, d.luck, d.charge, d.stack, d.last, d.lastConcept, d.lastHit = 0, 0, 0., 0, None, None, 0.
    d.object, d.rewound, d.adaptCount = False, False, {}
    if d.fight:
        d.hp = min(100., d.hp + 45)
    return True


def _actions(d):
    acts = ["strike", "guard"]
    if d.g.get("learn") == "analyze" or d.g.get("watchAction", True):
        acts.append("watch")
    for cid in d.unlocked:
        spec = CONCEPTS[cid]
        if not spec["active"]:
            continue
        if cid == "rewind" and (d.rewound or d.lastHit <= 0):
            continue
        if cid == "impulse" and not d.object:
            continue
        if d.g.get("resource") == "cooldown":
            if d.uses.get("cd:" + cid, -99) + spec["cost"] > d.turn:
                continue
        elif d.g.get("resource") == "heat":
            pass
        elif d.focus < spec["cost"]:
            continue
        acts.append(cid)
    return acts


def _deal(d, amount, source):
    if d.g.get("enemyAdapts"):
        count = d.adaptCount.get(source, 0)
        if count >= 3:
            amount *= .7
        d.adaptCount[source] = count + 1
    if source == "strike":
        amount *= ENEMIES[d.enemy].get("armor", 1.)
    d.ehp -= amount
    d.dmgBySource[source] = d.dmgBySource.get(source, 0.) + amount


def _prevent(d, amount, source):
    """Damage a concept kept off the player counts as that concept's impact."""
    if amount > 0 and source in CONCEPTS:
        d.dmgBySource["saved:" + source] = d.dmgBySource.get("saved:" + source, 0.) + amount


def _step(d, action):
    """Apply one player action and the enemy's telegraphed intent. Returns 'win'/'lose'/None."""
    g = d.g
    phen, dmg, kind = _intent(d)
    incoming_mult, dodge = 1., False
    if d.stunned:
        action, d.stunned = "guard", False
    understood = d.understand.get(phen, 0) >= max([c.get("need", 3) for c in g["concepts"]] or [3])
    if action in CONCEPTS:
        spec = CONCEPTS[action]
        if g.get("resource") == "cooldown":
            d.uses["cd:" + action] = d.turn
        elif g.get("resource") == "heat":
            d.heat += spec["cost"]
        else:
            d.focus -= spec["cost"]
        d.uses[action] = d.uses.get(action, 0) + 1
    combo = 1.5 if g.get("combo") and action in CONCEPTS and d.lastConcept and d.lastConcept != action else 1.
    stack_bonus = d.stack * 3 if _has(d, "infinity") else 0
    crit = 1.6 if d.luck > 0 else 1.
    if action == "strike":
        _deal(d, 10, "strike")
        if stack_bonus:
            _deal(d, stack_bonus, "infinity")
        if d.charge:
            _deal(d, d.charge * 1.5, "absorption")
        if crit > 1:
            _deal(d, (10 + stack_bonus + d.charge * 1.5) * (crit - 1), "probability")
        d.charge = 0.
    elif action == "guard":
        incoming_mult = .5
        d.focus = min(6, d.focus + 1)
    elif action == "watch":
        gain = 2 if g.get("learn") in ("observe", "analyze") else 1
        d.understand[phen] = d.understand.get(phen, 0) + gain
    elif action == "perception":
        _deal(d, (15 + stack_bonus) * crit * _power(d, action) * combo, action)
        dodge = True
    elif action == "impulse":
        bonus = 1.5 if phen == "force" else 1.
        _deal(d, 20 * bonus * _power(d, action) * combo, action)
        d.object = False
    elif action == "absorption":
        if d.understand.get(phen, 0) >= 1 and kind not in ("heal", "rest"):
            d.charge += dmg * _power(d, action) * combo
            dodge = True
    elif action == "probability":
        d.luck = 2
    elif action == "parry":
        if kind == "melee":
            _deal(d, dmg * 1.4 * _power(d, action) * combo, action)
            dodge = True
        else:
            incoming_mult = 1.3
    elif action == "rewind":
        healed = min(100. - d.hp, d.lastHit * _power(d, action))
        d.hp += healed
        _prevent(d, healed, "rewind")
        d.rewound = True
    if action in CONCEPTS:
        d.lastConcept = action
    elif action != "watch":
        d.lastConcept = None
    if action != d.last:
        d.stack = min(10, d.stack + 1)
    d.last = action
    if d.ehp <= 0:
        return "win"
    # Enemy acts on its telegraphed intent.
    taken = 0.
    if kind == "heal":
        d.ehp = min(d.emax, d.ehp + dmg)
    elif kind != "rest" and dodge:
        _prevent(d, dmg, action)
    elif kind != "rest":
        hit = dmg
        if kind == "gamble":
            hit = dmg if d.rng.random() < .5 else 0.
        if d.luck > 0 and hit and d.rng.random() < .6:
            _prevent(d, hit, "probability")
            hit = 0.
        if _has(d, "adaptation") and understood:
            _prevent(d, hit * .55, "adaptation")
            hit *= .45
        taken = hit * incoming_mult
    if kind not in ("rest",):
        if g.get("learn") == "observe" or (g.get("learn") == "endure" and taken > 0):
            d.understand[phen] = d.understand.get(phen, 0) + 1
    d.hp -= taken
    if taken > 0:
        d.lastHit, d.stack = taken, 0
    d.luck = max(0, d.luck - 1)
    if g.get("resource") == "heat":
        d.heat = max(0, d.heat - 1)
        if d.heat >= 6:
            d.stunned, d.heat = True, 3
    else:
        d.focus = min(6, d.focus + 1)
    d.object = d.object or d.rng.random() < .4
    _unlock(d)
    d.turn += 1
    if d.hp <= 0:
        return "lose"
    if d.turn >= MAX_TURNS:
        return "lose"
    return None


def _novice(d):
    acts = _actions(d)
    weights = [5 if a == "strike" else 2 if a == "guard" else .5 if a == "watch" else 2.5 for a in acts]
    return d.rng.choices(acts, weights)[0]


def _casual(d):
    """Rule-following player: reads the telegraph, uses the obvious strong move."""
    acts = _actions(d)
    phen, dmg, kind = _intent(d)
    if "parry" in acts and kind == "melee":
        return "parry"
    if "rewind" in acts and d.lastHit >= 14:
        return "rewind"
    if "absorption" in acts and dmg >= 9 and d.understand.get(phen, 0) >= 1:
        return "absorption"
    if "perception" in acts and dmg >= 10:
        return "perception"
    if "impulse" in acts:
        return "impulse"
    if "probability" in acts and kind == "gamble":
        return "probability"
    if kind == "heavy":
        return "guard"
    return "strike"


def _value(d, result):
    if result == "win":
        return 1. + d.hp / 200.
    if result == "lose":
        return -1.
    known = sum(min(v, 5) for v in d.understand.values())
    return (1 - d.ehp / d.emax) - .9 * (1 - d.hp / 100.) + .015 * known + .03 * len(d.unlocked)


def _expert(d, rollouts=3, depth=3):
    acts = _actions(d)
    best, best_value = acts[0], -9.
    for action in acts:
        total = 0.
        for _ in range(rollouts):
            sim = d.clone()
            result = _step(sim, action)
            for _ in range(depth - 1):
                if result:
                    break
                result = _step(sim, _casual(sim))
            total += _value(sim, result)
        if total / rollouts > best_value:
            best, best_value = action, total / rollouts
    return best


def _play(g, seed, policy):
    d = _start(g, seed)
    used, turns, fights_won, first_unlock = {}, [], 0, None
    total_turns = 0
    while True:
        action = policy(d)
        used[action] = used.get(action, 0) + 1
        result = _step(d, action)
        total_turns += 1
        if first_unlock is None and d.unlocked:
            first_unlock = total_turns
        if result == "win":
            fights_won += 1
            turns.append(d.turn + 1)
            if not _next_fight(d):
                break
        elif result == "lose":
            turns.append(d.turn)
            break
    progress = fights_won + (0 if fights_won >= len(RUN) else max(0., 1 - d.ehp / d.emax) * .9)
    return {"fightsWon": fights_won, "progress": progress / len(RUN), "used": used, "turns": turns,
            "firstUnlock": first_unlock, "dmg": dict(d.dmgBySource), "unlocked": list(d.unlocked)}


def _entropy(counts):
    total = sum(counts.values())
    if not total or len(counts) < 2:
        return 0.
    return -sum(v / total * log(v / total) for v in counts.values() if v) / log(len(counts))


def _clamp(value):
    return max(0., min(1., float(value)))


def chronos_validate(g):
    concepts = g.get("concepts")
    if not isinstance(concepts, list) or not 1 <= len(concepts) <= 5:
        raise ValueError("Duel rules need 1-5 powers")
    for c in concepts:
        if c.get("id") not in CONCEPTS or not isinstance(c.get("need", 3), int) or not 0 <= c.get("need", 3) <= 8:
            raise ValueError("Unknown concept or bad understanding threshold: " + str(c))
    if g.get("learn") not in LEARN_MODES or g.get("resource", "focus") not in ("focus", "cooldown", "heat"):
        raise ValueError("Duel rules need a way to learn powers and a cost for them")


def chronos_playtest(g):
    chronos_validate(g)
    novice = [_play(g, s, _novice) for s in SEEDS]
    casual = [_play(g, s, _casual) for s in SEEDS]
    expert = [_play(g, s, _expert) for s in SEEDS]
    mean = lambda rows, key: sum(r[key] for r in rows) / len(rows)
    opening = sum(min(r["fightsWon"], 2) for r in novice) / (2 * len(novice))
    gestures = sorted({CONCEPTS[c["id"]]["gesture"] for c in g["concepts"] if CONCEPTS[c["id"]]["gesture"]} | {"tap"})
    unlock_turns = [r["firstUnlock"] for r in novice if r["firstUnlock"]]
    novice_unlock = len(unlock_turns) / len(novice)
    e, c, n = mean(expert, "progress"), mean(casual, "progress"), mean(novice, "progress")
    active = sum(1 for x in g["concepts"] if CONCEPTS[x["id"]]["active"])
    # Opening fights, a free first unlock and how far a new player gets; extra powers and gestures cost.
    onboarding = _clamp(.4 * opening + .2 * novice_unlock + .4 * min(1., n / .75)
                        - .08 * max(0, active - 2) - .1 * max(0, len(gestures) - 2))
    depth = _clamp(.6 * (e - n) / .8 + .4 * (e - max(c, n)) / .5)
    expert_use = {}
    for r in expert:
        for k, v in r["used"].items():
            expert_use[k] = expert_use.get(k, 0) + v
    total_use = sum(expert_use.values())
    dominant = max(expert_use.values()) / total_use if total_use else 1.
    variety = _clamp(.6 * _entropy(expert_use) + .4 * (1 - max(0., dominant - .35) / .45))
    concept_dmg = sum(v for r in expert for k, v in r["dmg"].items() if k.removeprefix("saved:") in CONCEPTS)
    all_dmg = sum(v for r in expert for v in r["dmg"].values())
    understanding = _clamp((concept_dmg / all_dmg if all_dmg else 0.) / .7)
    fight_turns = [t for r in expert + novice for t in r["turns"]]
    mean_turns = sum(fight_turns) / len(fight_turns) if fight_turns else MAX_TURNS
    length_fit = 1. if 5 <= mean_turns <= 18 else _clamp(1 - (abs(mean_turns - 11.5) - 6.5) / 12)
    mobile = _clamp(.5 * (1. if len(gestures) <= 3 else .5 if len(gestures) == 4 else 0.) + .5 * length_fit)
    scores = {"easyToStart": onboarding, "deepToMaster": depth, "variety": variety,
              "understandingLoop": understanding, "mobileFit": mobile}
    floors = {"easyToStart": .5, "deepToMaster": .35, "variety": .45, "understandingLoop": .3, "mobileFit": .6}
    scores["overall"] = sum(scores.values()) / len(scores)
    passed = all(scores[k] >= v for k, v in floors.items())
    pct = lambda x: f"{round(100 * x)}%"
    evidence = [
        f"New-player bot cleared {pct(opening)} of the two opening fights; {pct(novice_unlock)} of its runs unlocked a concept without trying.",
        f"Run progress: expert planner {pct(e)}, rule-following player {pct(c)}, new player {pct(n)} (same {len(SEEDS)} frozen seeds).",
        f"Expert's most used action took {pct(dominant)} of its turns; action spread {round(_entropy(expert_use), 2)} (1 = perfectly even).",
        f"{pct(concept_dmg / all_dmg if all_dmg else 0.)} of the expert's impact (damage dealt plus damage avoided) came from concepts it unlocked by understanding.",
        f"Gestures needed: {', '.join(gestures)}; average fight {round(mean_turns, 1)} turns.",
        "Floors: " + ", ".join(f"{k} >= {v}" for k, v in floors.items()) + ".",
        "Bot playtest of an abstract turn model, not the real game: it can reject broken rule sets, it cannot prove fun.",
    ]
    return {"scores": {k: round(v, 4) for k, v in scores.items()}, "passed": bool(passed), "evidence": evidence,
            "metrics": {"novice": n, "casual": c, "expert": e, "opening": opening, "dominantShare": dominant,
                        "gestures": gestures, "meanFightTurns": mean_turns, "expertUse": expert_use,
                        "floors": floors, "seeds": list(SEEDS), "version": SIM_VERSION}}


# --------------------------------------------------------------------------
# Spy: semi-overhead stealth levels, many solutions
# --------------------------------------------------------------------------

SPY_MOVES = {
    "disguise": "take a uniform from a locker; ordinary guards ignore you",
    "knockout": "knock out a guard from behind",
    "hide-body": "drag a knocked-out guard out of sight",
    "distract": "throw a coin so one guard looks away for three seconds",
    "blend": "vanish into a crowd",
    "hide": "hide in a container",
    "lockpick": "open locked doors",
    "vent": "crawl through vents",
    "pickpocket": "lift a key from a guard's belt",
    "focus": "power: freeze every guard for two seconds, once per level",
    "throw": "power: throw a nearby object to knock out a guard from range",
    "observe": "watch a guard for a moment to learn its full route",
}
FAMILIES = {
    "timing": (), "disguise": ("disguise",), "takedown": ("knockout", "hide-body"),
    "distraction": ("distract",), "crowd": ("blend", "hide"), "infiltration": ("lockpick", "vent", "pickpocket"),
    "chronos": ("focus", "throw"),
}
FAMILY_PLAIN = {"timing": "walk the gaps in the patrols", "disguise": "walk in wearing a uniform",
                "takedown": "knock guards out", "distraction": "pull a guard away with a noise",
                "crowd": "hide in crowds and containers", "infiltration": "locks, vents and stolen keys",
                "chronos": "freeze time or throw objects"}

LEVELS = [
    {"id": "courtyard", "title": "Tutorial courtyard", "map": [
        "###########",
        "#S........#",
        "#.........#",
        "#..%%%....#",
        "#..%%%.U..#",
        "#.........#",
        "#.........#",
        "#.....o...#",
        "#.C.......#",
        "#....T...X#",
        "###########"],
     "guards": [{"route": [[2, 6], [3, 6], [4, 6], [5, 6], [6, 6], [7, 6], [8, 6], [7, 6], [6, 6], [5, 6], [4, 6], [3, 6]]}]},
    {"id": "embassy", "title": "Embassy wing", "map": [
        "###########",
        "#S.......U#",
        "#.........#",
        "###L###.###",
        "#v........#",
        "#v.%%%....#",
        "#v........#",
        "#v###.#####",
        "#v...o....#",
        "#vvT.....X#",
        "###########"],
     "guards": [{"route": [[2, 6], [3, 6], [4, 6], [5, 6], [6, 6], [7, 6], [8, 6], [7, 6], [6, 6], [5, 6], [4, 6], [3, 6]]},
                {"route": [[5, 9]], "face": [-1, 0]},
                {"route": [[1, 2], [2, 2], [3, 2], [2, 2]], "enforcer": True}]},
    {"id": "plaza", "title": "Crowded plaza", "map": [
        "###########",
        "#S........#",
        "#v.%%%%%..#",
        "#v###.#####",
        "#v..C.....#",
        "#.........#",
        "#....T..U.#",
        "##K##.##L##",
        "#....o....#",
        "#X........#",
        "###########"],
     "guards": [{"route": [[2, 5], [3, 5], [4, 5], [5, 5], [6, 5], [7, 5], [8, 5], [7, 5], [6, 5], [5, 5], [4, 5], [3, 5]], "keyholder": True},
                {"route": [[8, 1]], "face": [-1, 0]}]},
]
DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1))


def _lcm(values):
    out = 1
    for v in values:
        out = out * v // gcd(out, v)
    return out


class _Level:
    def __init__(self, spec, rules):
        self.spec, self.grid = spec, [list(row) for row in spec["map"]]
        self.h, self.w = len(self.grid), len(self.grid[0])
        self.find = {ch: (x, y) for y, row in enumerate(self.grid) for x, ch in enumerate(row) if ch in "STX"}
        self.guards = spec["guards"]
        self.period = min(24, _lcm([len(g["route"]) for g in self.guards]))
        self.view = 3
        self.enforcers_see = rules.get("enforcersSeeThrough", True)
        self.cones = [[self._cone(i, t) for t in range(self.period)] for i in range(len(self.guards))]

    def tile(self, x, y):
        return self.grid[y][x] if 0 <= x < self.w and 0 <= y < self.h else "#"

    def pos(self, i, t):
        route = self.guards[i]["route"]
        return tuple(route[t % len(route)][:2])

    def facing(self, i, t):
        g = self.guards[i]
        step = g["route"][t % len(g["route"])]
        if len(step) == 4:
            return tuple(step[2:])
        if g.get("face"):
            return tuple(g["face"])
        a, b = self.pos(i, t), self.pos(i, t + 1)
        if a == b:
            b = self.pos(i, t + 2)
        dx, dy = b[0] - a[0], b[1] - a[1]
        return (dx and dx // abs(dx), dy and dy // abs(dy)) if (dx or dy) else (0, 1)

    def _clear(self, a, b):
        steps = max(abs(b[0] - a[0]), abs(b[1] - a[1]))
        for s in range(1, steps):
            x = round(a[0] + (b[0] - a[0]) * s / steps)
            y = round(a[1] + (b[1] - a[1]) * s / steps)
            if self.tile(x, y) in "#LK":
                return False
        return True

    def _cone(self, i, t):
        gx, gy = self.pos(i, t)
        fx, fy = self.facing(i, t)
        seen = {(gx, gy)}
        for d in range(1, self.view + 1):
            cx, cy = gx + fx * d, gy + fy * d
            for side in ((0,) if d == 1 else (-1, 0, 1)):
                x, y = cx - fy * side, cy + fx * side
                if self.tile(x, y) not in "#LK" and self._clear((gx, gy), (x, y)):
                    seen.add((x, y))
        return frozenset(seen)


def _walkable(level, x, y, moves, key):
    ch = level.tile(x, y)
    if ch == "#":
        return False
    if ch == "v":
        return "vent" in moves
    if ch == "L":
        return "lockpick" in moves
    if ch == "K":
        return "pickpocket" in moves and key
    return True


def _hidden(level, x, y, moves, disguised, guard):
    ch = level.tile(x, y)
    if ch == "v" and "vent" in moves:
        return True
    if ch == "%" and "blend" in moves:
        return True
    if ch == "C" and "hide" in moves:
        return True
    if disguised and not (level.guards[guard].get("enforcer") and level.enforcers_see):
        return True
    return False


def _seen(level, state, x, y, t, moves):
    _, _, _, phase, disguised, ko, key, dguard, drem, frem, fused, meter, body = state[:13]
    if frem > 0:
        return False
    for i in range(len(level.guards)):
        if i == ko or (i == dguard and drem > 0):
            continue
        cone = level.cones[i][t % level.period]
        if (x, y) in cone and not _hidden(level, x, y, moves, disguised, i):
            return True
        if body is not None and body in cone:
            return True
    return False


def _bfs(level, moves, rules, require=(), limit=250000):
    """Shortest successful plan (reach target, then exit) or None.

    With ``require``, a plan only counts if it actually used one of those
    moves; the flag is part of the search state so no such plan is pruned.
    """
    require = set(require)
    sx, sy = level.find["S"]
    meter_limit = {"instant": 1, "meter2": 2, "meter3": 3}[rules.get("detection", "instant")]
    bodies_alert = rules.get("bodiesAlert", True)
    # state: x, y, t%P, phase, disguised, ko, key, distractGuard, distractRem, focusRem, focusUsed, meter, bodyTile
    start = (sx, sy, 0, 0, False, -1, False, -1, 0, 0, False, 0, None, not require)
    queue, seen = deque([(start, 0, ())]), {start}
    while queue:
        state, steps, used = queue.popleft()
        if steps > 160 or len(seen) > limit:
            return None
        x, y, t, phase, disguised, ko, key, dguard, drem, frem, fused, meter, body, req = state
        options = [((x, y), None)] + [((x + dx, y + dy), None) for dx, dy in DIRS]
        if "disguise" in moves and level.tile(x, y) == "U" and not disguised:
            options.append(((x, y), "disguise"))
        if "focus" in moves and not fused:
            options.append(((x, y), "focus"))
        for i in range(len(level.guards)):
            if i == ko:
                continue
            gx, gy = level.pos(i, t)
            behind = (x, y) not in level.cones[i][t % level.period] or frem > 0 or (i == dguard and drem > 0)
            adjacent = abs(gx - x) + abs(gy - y) == 1
            if "knockout" in moves and ko == -1 and adjacent and behind:
                options.append(((x, y), ("knockout", i)))
            if "pickpocket" in moves and not key and adjacent and behind and level.guards[i].get("keyholder"):
                options.append(((x, y), ("pickpocket", i)))
            if "distract" in moves and dguard == -1 and abs(gx - x) + abs(gy - y) <= 4:
                options.append(((x, y), ("distract", i)))
            if "throw" in moves and ko == -1 and abs(gx - x) + abs(gy - y) <= 3 and any(
                    level.tile(x + dx, y + dy) == "o" or level.tile(x, y) == "o" for dx, dy in DIRS):
                options.append(((x, y), ("throw", i)))
        for (nx, ny), act in options:
            if not _walkable(level, nx, ny, moves, key):
                continue
            n_dis, n_ko, n_key, n_dg, n_dr, n_fr, n_fu, n_body = disguised, ko, key, dguard, max(0, drem - 1), max(0, frem - 1), fused, body
            label = act if isinstance(act, str) else act[0] if act else None
            if act == "disguise":
                n_dis = True
            elif act == "focus":
                n_fr, n_fu = 3, True
            elif isinstance(act, tuple):
                kind, i = act
                if kind in ("knockout", "throw"):
                    n_ko = i
                    if bodies_alert and "hide-body" not in moves:
                        n_body = level.pos(i, t)
                elif kind == "pickpocket":
                    n_key = True
                elif kind == "distract":
                    n_dg, n_dr = i, 3
            n_phase = 1 if phase == 0 and level.tile(nx, ny) == "T" else phase
            nt = (t + 1) % level.period
            probe = (nx, ny, nt, n_phase, n_dis, n_ko, n_key, n_dg, n_dr, n_fr, n_fu, 0, n_body)
            n_meter = meter + 1 if _seen(level, probe, nx, ny, nt, moves) else 0
            ch = level.tile(nx, ny)
            if n_meter >= meter_limit or (ch == "T" and phase == 0 and n_meter):
                continue  # the target is only eliminated while nobody is watching
            entered = {"v": "vent", "L": "lockpick", "K": "pickpocket", "%": "blend", "C": "hide"}.get(ch)
            if ch in "%C" and not any((nx, ny) in level.cones[i][nt] for i in range(len(level.guards)) if i != n_ko):
                entered = None  # hiding only counts where a guard is actually looking
            label = label or (entered if entered in moves else None)
            n_req = req or label in require
            nxt = (nx, ny, nt, n_phase, n_dis, n_ko, n_key, n_dg, n_dr, n_fr, n_fu, n_meter, n_body, n_req)
            n_used = used + ((label,) if label and label not in used else ())
            if n_phase == 1 and ch == "X" and n_req:
                return {"steps": steps + 1, "used": list(n_used)}
            if nxt not in seen:
                seen.add(nxt)
                queue.append((nxt, steps + 1, n_used))
    return None


def _novice_spy(level, moves, rules, seed):
    """New player: walks the obvious shortest route, pauses at random, no patrol timing."""
    rng = random.Random(seed)
    meter_limit = {"instant": 1, "meter2": 2, "meter3": 3}[rules.get("detection", "instant")]
    goal_seq = [level.find["T"], level.find["X"]]
    x, y = level.find["S"]
    t, meter, disguised, fused, frem, known = 0, 0, False, False, 0, set()

    def path(a, b):
        prev, queue = {a: None}, deque([a])
        while queue:
            c = queue.popleft()
            if c == b:
                break
            for dx, dy in DIRS:
                n = (c[0] + dx, c[1] + dy)
                if n not in prev and _walkable(level, n[0], n[1], moves, False) and level.tile(*n) != "K":
                    prev[n] = c
                    queue.append(n)
        if b not in prev:
            return None
        out, c = [], b
        while c != a:
            out.append(c)
            c = prev[c]
        return out[::-1]

    for goal in goal_seq:
        route = path((x, y), goal)
        if route is None:
            return False
        while route:
            if t > 140:
                return False
            nxt = route[0]
            if "observe" in moves:
                for i in range(len(level.guards)):
                    gx, gy = level.pos(i, t)
                    if abs(gx - x) + abs(gy - y) <= 5:
                        known.add(i)
            danger = any((nxt in level.cones[i][(t + 1) % level.period]) and not _hidden(level, nxt[0], nxt[1], moves, disguised, i)
                         for i in known)
            if "disguise" in moves and level.tile(x, y) == "U" and not disguised:
                disguised = True
            elif "focus" in moves and not fused and any(
                    nxt in level.cones[i][(t + 1) % level.period] for i in range(len(level.guards))):
                fused, frem = True, 2
            elif danger and rng.random() < .85:
                pass  # waits: it learned this guard's route
            elif rng.random() < .25:
                pass  # hesitates
            else:
                x, y = route.pop(0)
            t += 1
            frem = max(0, frem - 1)
            visible = frem == 0 and any((x, y) in level.cones[i][t % level.period] and not _hidden(level, x, y, moves, disguised, i)
                                        for i in range(len(level.guards)))
            meter = meter + 1 if visible else 0
            if meter >= meter_limit:
                return False
    return True


def spy_validate(g):
    moves = g.get("moves")
    if not isinstance(moves, list) or not moves or any(m not in SPY_MOVES for m in moves):
        raise ValueError("Stealth rules need known moves")
    rules = g.get("rules") or {}
    if rules.get("detection", "instant") not in ("instant", "meter2", "meter3"):
        raise ValueError("Unknown detection rule")


def spy_playtest(g):
    spy_validate(g)
    moves, rules = set(g["moves"]), g.get("rules") or {}
    per_level, families_used, solvable, bridge_used = [], set(), True, set()
    for spec in LEVELS:
        level = _Level(spec, rules)
        solved = {}
        for family, members in FAMILIES.items():
            allowed = {m for m in members if m in moves}
            if members and not allowed:
                continue
            plan = _bfs(level, allowed, rules, require=allowed - {"hide-body"})
            if plan:
                solved[family] = plan
                families_used.add(family)
                bridge_used.update(set(plan["used"]) & {"focus", "throw"})
        combined = _bfs(level, moves, rules) if not solved else next(iter(solved.values()))
        if not combined:
            solvable = False
        per_level.append({"level": spec["id"], "title": spec["title"], "approaches": sorted(solved),
                          "solvable": bool(combined), "shortest": min([p["steps"] for p in solved.values()] or [combined["steps"]] if combined else [0])})
    tutorial = _Level(LEVELS[0], rules)
    novice_runs = [_novice_spy(tutorial, moves, rules, s) for s in SEEDS * 2]
    novice_rate = sum(novice_runs) / len(novice_runs)
    second = _Level(LEVELS[1], rules)
    novice_second = sum(_novice_spy(second, moves, rules, s) for s in SEEDS) / len(SEEDS)
    if "observe" in moves:
        without = moves - {"observe"}
        base_rate = sum(_novice_spy(tutorial, without, rules, s) for s in SEEDS * 2) / (2 * len(SEEDS))
        if novice_rate > base_rate:
            bridge_used.add("observe")
    controls = len(moves)
    onboarding = _clamp((.7 * novice_rate + .3 * novice_second) / .6 * (1. if controls <= 6 else max(.4, 1 - .08 * (controls - 6))))
    hard = [row for row in per_level if row["level"] != "courtyard"]
    depth = _clamp(sum(min(1., len(r["approaches"]) / 4) for r in hard) / len(hard))
    movable = [m for m in moves if m != "observe"]
    useful = {m for f in families_used for m in FAMILIES[f]} & moves
    move_use = _clamp(len(useful) / len(movable)) if movable else 0.
    bridge = _clamp(len(bridge_used) / 2)
    scores = {"easyToStart": onboarding, "manySolutions": depth, "movesThatMatter": move_use,
              "chronosBridge": bridge, "solvable": 1. if solvable else 0.}
    floors = {"easyToStart": .45, "manySolutions": .5, "movesThatMatter": .6, "solvable": 1.}
    scores["overall"] = sum(scores.values()) / len(scores)
    passed = all(scores[k] >= v for k, v in floors.items())
    pct = lambda x: f"{round(100 * x)}%"
    evidence = [f"{row['title']}: {len(row['approaches'])} separate approaches work on their own"
                + (f" ({', '.join(FAMILY_PLAIN[a] for a in row['approaches'])})" if row["approaches"] else "")
                + ("" if row["solvable"] else "; NOT solvable") for row in per_level]
    evidence += [f"New-player bot finished the tutorial {pct(novice_rate)} of the time and the embassy {pct(novice_second)}; {controls} moves to learn.",
                 f"{len(useful)} of {len(movable)} moves are part of some working approach.",
                 "Power and watching moves that mattered: " + (", ".join(sorted(bridge_used)) or "none") + ".",
                 "Floors: " + ", ".join(f"{k} >= {v}" for k, v in floors.items()) + ".",
                 "Planner and bot playtests on three fixed grid levels: they show which moves create real alternatives, not whether it feels good."]
    return {"scores": {k: round(v, 4) for k, v in scores.items()}, "passed": bool(passed), "evidence": evidence,
            "metrics": {"levels": per_level, "noviceTutorial": novice_rate, "noviceEmbassy": novice_second,
                        "bridgeUsed": sorted(bridge_used), "floors": floors, "version": SIM_VERSION}}


# --------------------------------------------------------------------------
# options-engine judge adapters
# --------------------------------------------------------------------------

def _with_features(result, context):
    cell = (context or {}).get("cell")
    if cell is not None:
        result["features"] = {"cellX": int(cell[0]), "cellY": int(cell[1])}
    return result


def chronos_judge(option: dict, context: dict) -> dict:
    genome = (option.get("artifact") or {}).get("genome")
    try:
        result = chronos_playtest(genome or {})
    except (ValueError, TypeError, KeyError) as exc:
        return _with_features({"scores": {"overall": 0.}, "passed": False,
                               "evidence": ["NOT RUN: the idea has no valid duel rules: " + str(exc)]}, context)
    return _with_features(result, context)


def spy_judge(option: dict, context: dict) -> dict:
    genome = (option.get("artifact") or {}).get("genome")
    try:
        result = spy_playtest(genome or {})
    except (ValueError, TypeError, KeyError) as exc:
        return _with_features({"scores": {"overall": 0.}, "passed": False,
                               "evidence": ["NOT RUN: the idea has no valid stealth rules: " + str(exc)]}, context)
    return _with_features(result, context)


JUDGES = {"atlas-chronos": chronos_judge, "atlas-spy": spy_judge}

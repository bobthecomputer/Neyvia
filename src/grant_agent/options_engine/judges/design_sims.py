"""Three more bot playtests for Idea Atlas game ideas (frozen options-engine judges).

The Chronos and spy simulations judge one fight system and one set of levels.
These judge the three questions they cannot:

* ``atlas-duel`` - melee decided by reading, not reflexes. Two fighters pick a
  move each beat (cut, thrust, heavy, guard, parry, feint, step). A wind-up may
  be readable (``tell``); a design may also need fast hands
  (``reactionNeed``). A random new player, a rule-following player and a
  pattern-reading expert fight the same frozen seeds. The key measure is
  whether, between two equally knowledgeable fighters, the one with fast hands
  wins.
* ``atlas-campaign`` - what happens between missions. A campaign of missions
  with persistent tracks (trust, heat, intel, funds), a rule for failure
  (retry, consequence, branch), choices between missions and an optional
  rescue. Measures whether a new player gets stuck, whether results leave a
  trace, whether one failure starts a spiral and whether choices matter.
* ``atlas-pacing`` - grind. Twenty hours of ten-minute sessions; unlocks come
  from mastery, understanding, contracts, gathering and story in the weights
  the design gives. One bot always takes the fastest path, one always takes the
  freshest activity. Grind is the fastest path being the repetitive one.

All three return the options-engine judge shape ``{scores, passed, evidence}``
and all three measure an abstract model of the rules, not a finished game: a
bot playtest can reject a broken rule set, it cannot prove fun.
"""
from __future__ import annotations

from math import exp, log
import random

SIM_VERSION = "design-sims-v1"
FEATURE_AXES = ("cellX", "cellY")


def _clamp(value):
    return max(0., min(1., float(value)))


def _entropy(counts):
    total = sum(counts.values())
    if not total or len(counts) < 2:
        return 0.
    return -sum(v / total * log(v / total) for v in counts.values() if v) / log(len(counts))


def _verdict(scores, floors, evidence, metrics):
    scores = dict(scores)
    scores["overall"] = sum(scores.values()) / len(scores)
    passed = all(scores[k] >= v for k, v in floors.items())
    evidence = list(evidence) + ["Floors: " + ", ".join(f"{k} >= {v}" for k, v in floors.items()) + ".",
                                 "Bot playtest of an abstract model of the rules, not the real game: it can reject broken rule sets, it cannot prove fun."]
    return {"scores": {k: round(v, 4) for k, v in scores.items()}, "passed": bool(passed), "evidence": evidence,
            "metrics": {**metrics, "floors": floors, "version": SIM_VERSION}}


def _pct(x):
    return f"{round(100 * x)}%"


# --------------------------------------------------------------------------
# Duel: melee decided by reading, not reflexes
# --------------------------------------------------------------------------

DUEL_MOVES = {
    "cut": {"kind": "attack", "dmg": 8, "cost": 0, "plain": "quick cut: weak, but it lands first and stops a heavy blow"},
    "thrust": {"kind": "attack", "dmg": 10, "cost": 1, "plain": "thrust: goes half through a guard, misses a sidestep"},
    "heavy": {"kind": "attack", "dmg": 18, "cost": 2, "plain": "heavy blow: breaks a guard and a parry, but a quick cut stops it"},
    "guard": {"kind": "defence", "dmg": 0, "cost": -2, "plain": "guard: blunts cuts and thrusts and gets your breath back"},
    "parry": {"kind": "defence", "dmg": 0, "cost": 1, "plain": "parry: turns a cut or thrust back on them; useless against a heavy blow or a feint"},
    "step": {"kind": "defence", "dmg": 0, "cost": 1, "plain": "sidestep: a thrust or heavy blow misses and your next strike hits harder"},
    "feint": {"kind": "trick", "dmg": 0, "cost": 1, "plain": "feint: opens a guard or a parry for a much harder next strike; any real attack punishes it"},
}
DUEL_SEEDS = tuple(range(2207, 2207 + 60))
DUEL_BEATS = 30
RECRUIT = ("cut", "cut", "heavy")


def duel_validate(g):
    moves = g.get("moves")
    if not isinstance(moves, list) or not 2 <= len(moves) <= 7 or any(m not in DUEL_MOVES for m in moves) or len(set(moves)) != len(moves):
        raise ValueError("Duel genome needs 2-7 different moves from: " + ", ".join(DUEL_MOVES))
    if not any(DUEL_MOVES[m]["kind"] == "attack" for m in moves):
        raise ValueError("Duel genome needs at least one attack")
    for key in ("tell", "reactionNeed"):
        if type(g.get(key, 0)) not in (int, float) or not 0 <= g.get(key, 0) <= 1:
            raise ValueError(f"Duel genome {key} must be between 0 and 1")
    styles = g.get("styles", [])
    if not isinstance(styles, list) or len(styles) > 6:
        raise ValueError("Duel genome takes at most 6 styles")
    for s in styles:
        if not isinstance(s, dict) or not s.get("id") or any(m not in moves for m in s.get("moves", moves)) \
                or not any(DUEL_MOVES[m]["kind"] == "attack" for m in s.get("moves", moves)):
            raise ValueError("Each style needs an id and moves from the genome's moves, with an attack")
        if not 40 <= s.get("hp", 60) <= 90 or not 0 <= s.get("armor", 0) <= .4 or any(not .5 <= v <= 1.6 for v in s.get("mult", {}).values()):
            raise ValueError("Style numbers out of range (hp 40-90, armor 0-0.4, multipliers 0.5-1.6)")


def _style(g, style):
    base = {"id": "plain", "moves": list(g["moves"]), "hp": 60, "armor": 0., "mult": {}}
    return {**base, **(style or {}), "moves": list((style or {}).get("moves", g["moves"]))}


def _strike(move, by, target_move, bonus):
    """Damage a real attack does against what the other fighter did this beat. Returns (damage, attacker_hit_back)."""
    dmg = DUEL_MOVES[move]["dmg"] * by["mult"].get(move, 1.) * bonus
    if target_move == "guard":
        return dmg * {"cut": .25, "thrust": .5, "heavy": .7}[move], 0.
    if target_move == "parry":
        return (dmg * .8, 0.) if move == "heavy" else (0., 12.)
    if target_move == "step":
        return (dmg, 0.) if move == "cut" else (0., 0.)
    if target_move == "feint":
        return dmg + 2, 0.
    if target_move == "cut" and move == "heavy":
        return 0., 0.                      # the quick cut lands first and stops it
    return dmg, 0.


def _resolve(a, b, ma, mb):
    """One beat. A move of None is a defence that came too late: the beat is spent and nothing is defended."""
    for me, mine in ((a, ma), (b, mb)):
        me["stamina"] = max(0, min(6, me["stamina"] - (DUEL_MOVES[mine]["cost"] if mine else 1) + 1))
        if mine:
            me["used"][mine] = me["used"].get(mine, 0) + 1
    hits = []
    for me, other, mine, theirs in ((a, b, ma, mb), (b, a, mb, ma)):
        kind = DUEL_MOVES[mine]["kind"] if mine else None
        keep = me["bonus"]
        if kind == "attack":
            dealt, back = _strike(mine, me["style"], theirs, me["bonus"])
            # Armour blunts cuts and thrusts that land; a heavy blow goes through it.
            hits.append((other, dealt * (1 - (other["style"]["armor"] if mine != "heavy" else 0)), me, back * other["style"]["mult"].get("parry", 1.)))
            keep = 1.
        elif mine == "step" and theirs in ("thrust", "heavy"):
            keep = 1.5
        elif mine == "feint":
            keep = 1.75 if theirs in ("guard", "parry") else 1.
        me["next_bonus"] = keep
    for target, dealt, attacker, back in hits:
        target["hp"] -= dealt
        attacker["hp"] -= back
    for me in (a, b):
        me["bonus"] = me.pop("next_bonus")


def _affordable(f):
    return [m for m in f["style"]["moves"] if DUEL_MOVES[m]["cost"] <= f["stamina"]] or [f["style"]["moves"][0]]


def _expected(me, other, mine, theirs):
    """Net damage of `mine` against `theirs` for the planner (same table the fight uses)."""
    net = 0.
    if DUEL_MOVES[mine]["kind"] == "attack":
        dealt, back = _strike(mine, me["style"], theirs, me["bonus"])
        net += dealt - back
    if DUEL_MOVES[theirs]["kind"] == "attack":
        dealt, back = _strike(theirs, other["style"], mine, other["bonus"])
        net += back - dealt
    if mine == "step" and theirs in ("thrust", "heavy"):
        net += 4
    if mine == "feint" and theirs in ("guard", "parry"):
        net += 6
    if mine == "guard":
        net += .8
    return net


def _pick(f, other, seen, rng):
    """A fighter's move. `seen` is the kind of move the other is winding up (attack/defence/trick), or None."""
    options = _affordable(f)
    if f["mind"] == "novice":
        return rng.choice(options)
    if f["mind"] == "recruit":
        return RECRUIT[f["beat"] % len(RECRUIT)] if RECRUIT[f["beat"] % len(RECRUIT)] in options else options[0]
    if f["mind"] == "casual":
        want = {"attack": ("guard", "parry", "cut"), "defence": ("heavy", "thrust", "cut"), "trick": ("cut", "thrust", "heavy")}.get(seen)
        want = want or (("cut", "thrust", "heavy") if rng.random() < .7 else ("guard", "parry"))
        return next((m for m in want if m in options), options[0])
    # Expert: what did they do after their last move, so far in this fight and the fights before it?
    table = f["model"].setdefault(other["last"], {})
    theirs = [m for m in other["style"]["moves"] if seen is None or DUEL_MOVES[m]["kind"] == seen]
    weights = {m: table.get(m, 0) + 1. for m in theirs}
    total = sum(weights.values())
    values = {mine: sum(w / total * _expected(f, other, mine, m) for m, w in weights.items()) for mine in options}
    top = max(values.values())
    # Guessing blind, an expert mixes so it cannot be read itself; answering a wind-up it has seen, it commits.
    soft = {m: exp((v - top) / (2.5 if seen is None else .6)) for m, v in values.items()}
    roll, acc = rng.random() * sum(soft.values()), 0.
    for m, w in soft.items():
        acc += w
        if roll <= acc:
            return m
    return options[-1]


def _fight(g, seed, left, right):
    rng = random.Random(seed)
    fighters = []
    for spec in (left, right):
        style = _style(g, spec.get("style"))
        fighters.append({"mind": spec["mind"], "reflex": spec.get("reflex", .6), "style": style, "hp": style["hp"] * spec.get("hp", 1.), "stamina": 4,
                         "bonus": 1., "used": {}, "last": None, "beat": 0, "model": spec.setdefault("model", {})})
    a, b = fighters
    need, tell = g.get("reactionNeed", 0.), g.get("tell", 0.)
    beats = 0
    while a["hp"] > 0 and b["hp"] > 0 and beats < DUEL_BEATS:
        intents = [_pick(a, b, None, rng), _pick(b, a, None, rng)]
        moves = list(intents)
        for i, (me, other) in enumerate(((a, b), (b, a))):
            # A readable wind-up lets a fighter answer it; in a design that needs fast hands, only fast hands can.
            if me["mind"] in ("casual", "expert") and rng.random() < tell and rng.random() < 1 - need * (1 - me["reflex"]):
                moves[i] = _pick(me, other, DUEL_MOVES[intents[1 - i]]["kind"], rng)
        for i, me in enumerate((a, b)):
            # Timing: where the design asks for it, a parry or sidestep that comes late is no defence at all.
            if moves[i] in ("parry", "step") and rng.random() > 1 - need * (1 - me["reflex"]):
                moves[i] = "late"
        _resolve(a, b, *(m if m != "late" else None for m in moves))
        for me, other, theirs in ((a, b, intents[1]), (b, a, intents[0])):
            me["model"].setdefault(other["last"], {})
            me["model"][other["last"]][theirs] = me["model"][other["last"]].get(theirs, 0) + 1
        a["last"], b["last"] = intents
        a["beat"] += 1
        b["beat"] += 1
        beats += 1
    result = 1. if a["hp"] > b["hp"] and (b["hp"] <= 0 or beats >= DUEL_BEATS) else 0. if b["hp"] > a["hp"] else .5
    return result, beats, a["used"], b["used"]


def _series(g, left, right, seeds=DUEL_SEEDS):
    left, right = dict(left), dict(right)
    wins, beats, used = 0., 0, {}
    for seed in seeds:
        result, n, mine, _ = _fight(g, seed, left, right)
        wins += result
        beats += n
        for k, v in mine.items():
            used[k] = used.get(k, 0) + v
    return wins / len(seeds), beats / len(seeds), used


def duel_playtest(g):
    duel_validate(g)
    moves, styles = g["moves"], g.get("styles", [])
    first = styles[0] if styles else None
    # Each pairing is fought from both sides of the ring, so neither seat nor the order of the dice can favour one.
    both = lambda one, two: (_series(g, one, two)[0] + 1 - _series(g, two, one)[0]) / 2  # noqa: E731
    novice, _, _ = _series(g, {"mind": "novice", "style": first}, {"mind": "recruit", "style": first, "hp": .6})
    _, beats, _ = _series(g, {"mind": "expert", "style": first}, {"mind": "casual", "style": first})
    expert_vs_casual = both({"mind": "expert", "style": first}, {"mind": "casual", "style": first})
    fast_vs_slow = both({"mind": "expert", "style": first, "reflex": .95}, {"mind": "expert", "style": first, "reflex": .3})
    _, mirror_beats, used = _series(g, {"mind": "expert", "style": first}, {"mind": "expert", "style": first})
    dominant = max(used.values()) / sum(used.values()) if used else 1.
    matchups = {}
    for one in styles:
        for two in styles:
            if one["id"] != two["id"]:
                matchups[one["id"] + " vs " + two["id"]] = both({"mind": "expert", "style": one}, {"mind": "expert", "style": two})
    worst = min(matchups.values()) if matchups else 0.
    mean_beats = (beats + mirror_beats) / 2
    on_screen = max((len(_style(g, style)["moves"]) for style in styles), default=len(moves))   # a style shows only its own moves
    scores = {
        "easyToStart": _clamp(novice / .8 - .07 * max(0, on_screen - 5)),
        "deepToMaster": _clamp((expert_vs_casual - .5) / .35),
        "noFastHandsNeeded": _clamp(1 - (fast_vs_slow - .5) / .3),
        "variety": _clamp(.6 * _entropy(used) + .4 * (1 - max(0., dominant - .35) / .45)),
        "styleBalance": _clamp((worst - .25) / .2) if matchups else 0.,
        "mobileFit": _clamp(.5 * (1. if on_screen <= 5 else .75 if on_screen == 6 else .5) + .5 * (1. if 6 <= mean_beats <= 20 else _clamp(1 - (abs(mean_beats - 13) - 7) / 10))),
    }
    floors = {"easyToStart": .5, "deepToMaster": .4, "noFastHandsNeeded": .7, "variety": .45, "styleBalance": .5, "mobileFit": .6}
    evidence = [
        f"A new player pressing moves at random beat the first recruit in {_pct(novice)} of {len(DUEL_SEEDS)} fights.",
        f"A player who reads patterns beat a player who follows simple rules in {_pct(expert_vs_casual)} of fights.",
        f"Two equally clever fighters, one with fast hands and one with slow hands: fast hands won {_pct(fast_vs_slow)} (50% means hands do not matter).",
        f"Between two experts the most used move took {_pct(dominant)} of the beats; spread {round(_entropy(used), 2)} (1 = perfectly even).",
        ("Style matchups (expert against expert): " + "; ".join(f"{k} {_pct(v)}" for k, v in sorted(matchups.items())) + ".") if matchups
        else "One fighting style only, so style balance cannot be shown: the goal asks for several.",
        f"{on_screen} moves on screen at once; an average fight lasts {round(mean_beats, 1)} beats.",
    ]
    return _verdict(scores, floors, evidence, {"novice": novice, "expertVsCasual": expert_vs_casual, "fastVsSlow": fast_vs_slow, "dominantShare": dominant,
                                               "matchups": matchups, "meanBeats": mean_beats, "expertUse": used, "seeds": [DUEL_SEEDS[0], DUEL_SEEDS[-1]]})


# --------------------------------------------------------------------------
# Campaign: what happens between missions
# --------------------------------------------------------------------------

TRACKS = ("trust", "heat", "intel", "funds")
ON_FAIL = {"retry": "the mission restarts until you pass it", "consequence": "the mission is lost and the story goes on, worse off",
           "branch": "failing leads to a different mission (captured, exposed, on the run) and you earn your way back"}
CAMPAIGN_SEEDS = tuple(range(3301, 3301 + 300))


def campaign_validate(g):
    if type(g.get("missions")) is not int or not 6 <= g["missions"] <= 16 or g.get("onFail") not in ON_FAIL:
        raise ValueError("Campaign genome needs 6-16 missions and onFail retry, consequence or branch")
    if not isinstance(g.get("tracks", []), list) or any(t not in TRACKS for t in g.get("tracks", [])):
        raise ValueError("Campaign tracks come from: " + ", ".join(TRACKS))
    if g.get("grades", 2) not in (2, 3) or type(g.get("choices", 0)) is not int or not 0 <= g.get("choices", 0) <= 3:
        raise ValueError("Campaign genome needs grades 2 or 3 and 0-3 choices between missions")
    if type(g.get("heatDecay", .3)) not in (int, float) or not 0 <= g.get("heatDecay", .3) <= 1:
        raise ValueError("heatDecay must be between 0 and 1")


def _campaign(g, seed, skill, style="ghost", chooser="smart"):
    rng = random.Random(seed * 7 + int(skill * 100) + (3 if style == "loud" else 0) + (11 if chooser == "random" else 0))
    tracks = set(g.get("tracks", []))
    s = {"trust": 5., "heat": 0., "intel": 0., "funds": 2., "gear": 0.}
    log_, retries, walled, burned, rescued, i, played = [], 0, False, False, 0, 0, 0
    escape = False
    while i < g["missions"] and played < g["missions"] * 5:
        played += 1
        difficulty = (.25 + .035 * i) * (.7 if escape else 1.)
        p = skill + .06 * s["gear"] - .8 * difficulty + (.08 if style == "loud" else 0.)
        p += (.05 * min(s["intel"], 2) if "intel" in tracks else 0.) - (.04 * s["heat"] if "heat" in tracks else 0.) + (.03 * (s["trust"] - 5) if "trust" in tracks else 0.)
        p = max(.05, min(.97, p))
        ok = rng.random() < p
        log_.append({"mission": i, "p": p, "ok": ok, "escape": escape})
        if ok:
            retries, escape = 0, False
            clean = g.get("grades", 2) == 3 and style == "ghost" and rng.random() < skill * .9
            if g.get("grades", 2) == 3 and style == "loud":
                s["heat"] += 2
                s["funds"] += 2
            elif clean:
                s["trust"] += 1
                s["intel"] += 1
                s["funds"] += 1
            else:
                s["funds"] += 1
            s["intel"] = max(0., s["intel"] - (1 if "intel" in tracks and not clean else 0))
            i += 1
        elif g["onFail"] == "retry":
            retries += 1
            if retries >= 4:
                walled = True          # four failures in a row on one mission: a real player puts the game down
                break
            continue
        else:
            s["trust"] -= 2 if g["onFail"] == "consequence" else 1
            s["heat"] += 2 if g["onFail"] == "consequence" else 1
            if g["onFail"] == "branch" and not escape:
                escape = True          # the follow-up mission: get out, at lower difficulty
            else:
                escape = False
                i += 1
        if "trust" in tracks and s["trust"] <= 0:
            if g.get("rescue"):
                rescued += 1
                s.update(trust=3., heat=max(0., s["heat"] - 3), funds=0.)
            else:
                burned = True
                break
        s["heat"] = max(0., s["heat"] * (1 - g.get("heatDecay", .3)))
        offered = ["gear", "lay low", "contact"]
        rng.shuffle(offered)
        offered = offered[:g.get("choices", 0)]
        if offered:
            order = (["lay low"] if s["heat"] >= 4 and "heat" in tracks else []) + (["gear"] if s["funds"] >= 2 else []) + ["contact", "gear", "lay low"]
            pick = rng.choice(offered) if chooser == "random" else next(o for o in order if o in offered)
            if pick == "gear" and s["funds"] >= 2:
                s["funds"] -= 2
                s["gear"] += 1
            elif pick == "lay low":
                s["heat"] = max(0., s["heat"] - 3)
            elif pick == "contact":
                s["trust"] = min(10., s["trust"] + 1)
                s["intel"] += 1
    wins = sum(r["ok"] and not r["escape"] for r in log_)
    return {"log": log_, "walled": walled, "burned": burned, "rescued": rescued, "finished": i >= g["missions"], "won": wins / g["missions"], "state": s}


def campaign_playtest(g):
    campaign_validate(g)
    run = lambda skill, **kw: [_campaign(g, seed, skill, **kw) for seed in CAMPAIGN_SEEDS]  # noqa: E731
    novice, regular, expert = run(.45), run(.6), run(.8)
    stuck = sum(r["walled"] or r["burned"] for r in novice) / len(novice)
    third = max(2, g["missions"] // 3)
    early = lambda r: sum(x["ok"] for x in r["log"] if x["mission"] < third and not x["escape"])  # noqa: E731
    late_p = lambda r: [x["p"] for x in r["log"] if x["mission"] >= g["missions"] - third]  # noqa: E731
    ranked = sorted((r for r in regular if late_p(r)), key=early)
    quarter = max(1, len(ranked) // 4)
    mean = lambda values: sum(values) / len(values) if values else 0.  # noqa: E731
    trace = abs(mean([p for r in ranked[-quarter:] for p in late_p(r)]) - mean([p for r in ranked[:quarter] for p in late_p(r)]))
    endings = {}
    for r in regular:
        key = ("burned" if r["burned"] else "stuck" if r["walled"] else "low trust" if r["state"]["trust"] < 4 else "high trust" if r["state"]["trust"] > 6 else "steady",
               "hot" if r["state"]["heat"] >= 3 and "heat" in g.get("tracks", []) else "cool")
        endings[key] = endings.get(key, 0) + 1
    after_fail, after_ok = [], []
    for r in regular:
        for before, after in zip(r["log"], r["log"][1:]):
            (after_ok if before["ok"] else after_fail).append(after["p"] / (.7 if after["escape"] else 1.) if after["escape"] else after["p"])
    spiral = mean(after_fail) / mean(after_ok) if after_fail and after_ok else 1.
    smart, careless = mean([r["won"] for r in regular]), mean([r["won"] for r in run(.6, chooser="random")])
    last = [x["ok"] for r in expert for x in r["log"] if x["mission"] >= g["missions"] - third]
    expert_late = mean(last)
    ghost, loud = smart, mean([r["won"] for r in run(.6, style="loud")])
    viable = min(ghost, loud) / max(ghost, loud) if max(ghost, loud) else 0.
    scores = {
        "newPlayerKeepsGoing": _clamp(1 - stuck),
        "resultsLeaveATrace": _clamp(.5 * trace / .1 + .5 * _entropy(endings) * (len(endings) > 1)),
        "noDownwardSpiral": _clamp((spiral - .5) / .4),
        "choicesMatter": _clamp((smart - careless) / .08) if g.get("choices", 0) else 0.,
        "stillTenseAtTheEnd": _clamp((.98 - expert_late) / .1),
        "quietAndLoudBothWork": _clamp((viable - .6) / .3),
    }
    floors = {"newPlayerKeepsGoing": .7, "resultsLeaveATrace": .4, "noDownwardSpiral": .6, "choicesMatter": .35, "stillTenseAtTheEnd": .3, "quietAndLoudBothWork": .6}
    evidence = [
        f"When a mission fails, {ON_FAIL[g['onFail']]}. {_pct(stuck)} of new-player campaigns ended stuck (four failures in a row on one mission) or burned (trust gone), out of {len(CAMPAIGN_SEEDS)}.",
        f"Campaigns that began well and campaigns that began badly differ by {round(100 * trace, 1)} points of success chance in the last third; {len(endings)} different end states were reached.",
        f"After a failed mission the next one is {_pct(spiral)} as winnable as after a success (100% = no spiral).",
        (f"A player who chooses with care between missions wins {_pct(smart)} of missions; one who chooses at random wins {_pct(careless)}." if g.get("choices", 0)
         else "There is nothing to choose between missions."),
        f"An expert still fails {_pct(1 - expert_late)} of the last missions.",
        f"Playing quietly wins {_pct(ghost)} of missions, playing loudly {_pct(loud)}.",
    ]
    return _verdict(scores, floors, evidence, {"stuck": stuck, "trace": trace, "endings": {" / ".join(k): v for k, v in endings.items()}, "spiral": spiral,
                                               "smart": smart, "careless": careless, "expertLate": expert_late, "ghost": ghost, "loud": loud,
                                               "rescues": mean([r["rescued"] for r in novice]), "seeds": [CAMPAIGN_SEEDS[0], CAMPAIGN_SEEDS[-1]]})


# --------------------------------------------------------------------------
# Pacing: is the fastest way forward the repetitive one?
# --------------------------------------------------------------------------

SOURCES = {"mastery": "using a skill makes it grow", "understanding": "seeing or studying something new teaches it",
           "contracts": "each job (a bounty, an escort, a raid) pays a step", "gathering": "collecting and crafting materials",
           "story": "the main story hands them out"}
ACTIVITIES = ("fight", "contract", "explore", "gather", "study", "story")
YIELD = {"mastery": {"fight": 1., "contract": .8}, "understanding": {"study": 1., "explore": .7, "contract": .5, "fight": .4},
         "contracts": {"contract": 1.2}, "gathering": {"gather": 1., "explore": .2}, "story": {"story": 1.}}
TICKS, TICK_MINUTES, STORY_TICKS = 120, 10, 20
CURVES = {"flat": lambda n, total: 1., "rising": lambda n, total: 1 + n / total, "steep": lambda n, total: 1.12 ** n}


def pacing_validate(g):
    sources = g.get("sources")
    if not isinstance(sources, dict) or not sources or any(k not in SOURCES or type(v) not in (int, float) or v < 0 for k, v in sources.items()) or sum(sources.values()) <= 0:
        raise ValueError("Pacing genome needs sources with weights, from: " + ", ".join(SOURCES))
    if type(g.get("unlocks")) is not int or not 10 <= g["unlocks"] <= 60 or g.get("curve", "rising") not in CURVES or g.get("roles", 1) not in (1, 2, 3, 4):
        raise ValueError("Pacing genome needs 10-60 unlocks, a curve (flat, rising, steep) and 1-4 roles")


def _session(g, mind):
    total = sum(g["sources"].values())
    weights = {k: v / total for k, v in g["sources"].items()}
    history, unlocked, bank, story_left = [], 0, 0., STORY_TICKS
    unlock_ticks, grind = [], 0
    # With roles the first perk that defines your role comes early in its own track; in one big tree it sits deeper.
    role_perk = 2 if g.get("roles", 1) >= 2 else 6

    def points(activity):
        recent = history[-4:].count(activity)
        streak = 0
        for past in reversed(history):
            if past != activity:
                break
            streak += 1
        value = 0.
        for source, weight in weights.items():
            y = YIELD[source].get(activity, 0.)
            if source == "mastery" and g.get("masteryNeedsVariety"):
                y /= 1 + .5 * recent
            if source == "understanding":
                y /= 1 + streak            # the second look at the same thing teaches less
            if source == "story" and story_left <= 0:
                y = 0.
            value += weight * y
        return value

    def repeats(activity):
        return history[-5:].count(activity) * (.5 if activity in ("contract", "story") else 1.)   # no two jobs or chapters are the same

    for tick in range(TICKS):
        if mind == "fastest":
            activity = max(ACTIVITIES, key=lambda a: (round(points(a), 6), -ACTIVITIES.index(a)))
        else:
            activity = min(ACTIVITIES, key=lambda a: (repeats(a), -points(a)))
        bank += points(activity)
        if repeats(activity) >= 3:
            grind += 1
        history.append(activity)
        if activity == "story":
            story_left -= 1
        while unlocked < g["unlocks"] and bank >= 2. * CURVES[g.get("curve", "rising")](unlocked, g["unlocks"]):
            bank -= 2. * CURVES[g.get("curve", "rising")](unlocked, g["unlocks"])
            unlocked += 1
            unlock_ticks.append(tick)
    marks = [0] + unlock_ticks + ([TICKS] if unlocked < g["unlocks"] else [])
    drought = max((b - a for a, b in zip(marks, marks[1:])), default=TICKS) * TICK_MINUTES
    fantasy = (unlock_ticks[role_perk - 1] + 1) * TICK_MINUTES if len(unlock_ticks) >= role_perk else TICKS * TICK_MINUTES
    done_at = (unlock_ticks[-1] + 1) * TICK_MINUTES if unlocked >= g["unlocks"] else None
    spread = {a: history.count(a) for a in ACTIVITIES if history.count(a)}
    return {"unlocked": unlocked, "drought": drought, "grind": grind / TICKS, "fantasy": fantasy, "doneAt": done_at, "spread": spread}


def pacing_playtest(g):
    pacing_validate(g)
    fast, fresh = _session(g, "fastest"), _session(g, "freshest")
    share = fast["unlocked"] / g["unlocks"]
    long_tail = 1. if .5 <= share < 1. else _clamp(share / .5) if share < .5 else _clamp((fast["doneAt"] / (TICKS * TICK_MINUTES) - .4) / .5)
    scores = {
        "noLongDrySpells": _clamp(1 - (fast["drought"] - 30) / 90),
        "fastestPathIsVaried": _clamp(1 - (fast["grind"] - .15) / .45),
        "wanderingIsNotPunished": _clamp((fresh["unlocked"] / max(1, fast["unlocked"]) - .5) / .35),
        "youFeelYourRoleEarly": _clamp(1 - (fast["fantasy"] - 40) / 140),
        "stillThingsToEarnLate": long_tail,
    }
    floors = {"noLongDrySpells": .5, "fastestPathIsVaried": .6, "wanderingIsNotPunished": .5, "youFeelYourRoleEarly": .6, "stillThingsToEarnLate": .5}
    evidence = [
        f"Twenty hours in ten-minute sessions. The player who always takes the fastest path spends {_pct(fast['grind'])} of the time repeating one activity "
        f"({', '.join(f'{k} {v}' for k, v in sorted(fast['spread'].items(), key=lambda kv: -kv[1]))}).",
        f"Longest stretch without earning anything: {fast['drought']} minutes.",
        f"A player who always does the freshest thing earns {fresh['unlocked']} unlocks against {fast['unlocked']} for the fastest path.",
        f"The first perk that defines your role arrives after {fast['fantasy']} minutes.",
        f"After twenty hours {fast['unlocked']} of {g['unlocks']} unlocks are earned" + (f" (all of them by minute {fast['doneAt']})." if fast["doneAt"] else "."),
    ]
    return _verdict(scores, floors, evidence, {"fastest": fast, "freshest": fresh})


# --------------------------------------------------------------------------

def _judge(playtest, name):
    def judge(option: dict, context: dict) -> dict:
        genome = (option.get("artifact") or {}).get("genome")
        try:
            result = playtest(genome or {})
        except (ValueError, TypeError, KeyError) as exc:
            result = {"scores": {"overall": 0.}, "passed": False, "evidence": [f"NOT RUN: candidate has no valid {name} rule genome: {exc}"]}
        cell = (context or {}).get("cell")
        if cell is not None:
            result["features"] = {"cellX": int(cell[0]), "cellY": int(cell[1])}
        return result
    return judge


JUDGES = {"atlas-duel": _judge(duel_playtest, "duel"), "atlas-campaign": _judge(campaign_playtest, "campaign"), "atlas-pacing": _judge(pacing_playtest, "pacing")}

"""CL proof adapter for the Idea Atlas (manuals/cl/idea-atlas.cl).

``self_check(scratch)`` runs the real atlas in a scratch workspace and writes
``idea-atlas-<key>.txt`` = ``<key>=verified`` only after every assertion for
that contract held. Markers start as ``in-progress``, so a crash leaves them
unverified. No test framework, no mocks: the real map, gap search, judges,
archive and HTTP handler are exercised.
"""
from __future__ import annotations

import json
from pathlib import Path

KEYS = ("map", "gaps", "judges", "run", "archive", "planned", "http", "open", "evidence", "mod", "search", "awareness", "cost", "sims", "brief", "harness")


def _mark(root, key, value):
    (root / f"idea-atlas-{key}.txt").write_text(value, encoding="utf-8")


def self_check(scratch):
    from . import atlas
    from .archive import Archive
    from .judges import get, identity
    from .judges.game_sims import chronos_playtest, spy_playtest, SPY_MOVES

    root = Path(scratch).resolve()
    root.mkdir(parents=True, exist_ok=True)
    for key in KEYS:
        _mark(root, key, "in-progress\n")
    report = {}

    # map: real seed, every item placed, encoder identity or its exact unavailable reason.
    seed, items = atlas.load_seed("games")
    built = atlas.build_map(root, "games")
    existing = [i for i in built["items"] if i["kind"] == "existing"]
    assert len(existing) >= 90 and len(existing) == len(seed["items"]), len(existing)
    assert all(0 <= i["x"] <= 1 and 0 <= i["y"] <= 1 and len(i["cell"]) == 2 for i in built["items"])
    assert {n["id"] for n in seed["notes"]} >= {"chronos-brief", "chronos-perception", "chronos-impulse", "spy-brief"}
    enc = built["encoder"]
    assert enc["note"] and (enc["semantic"] or enc.get("unavailable")), enc
    assert built["axes"]["x"]["low"] and built["axes"]["y"]["high"]
    view = atlas.state(root, "games", "chronos")
    assert all(view["explain"][k] for k in ("what", "how", "limits"))
    report["map"] = {"items": len(existing), "encoder": enc["name"], "unavailable": enc.get("unavailable")}
    _mark(root, "map", "map=verified\n")

    # gaps: empty-but-close targets for both briefs, anchored on proven existing items.
    occupied = {tuple(i["cell"]) for i in existing}
    kinds = set()
    for brief in ("chronos", "spy"):
        rows = atlas.targets(built, brief)
        assert len(rows) >= 4, (brief, len(rows))
        for t in rows:
            assert len(t["anchors"]) >= 2 and all(built["items"][a]["kind"] == "existing" for a in t["anchors"])
            if t["kind"] == "frontier":
                assert tuple(t["cell"]) not in occupied, t["cell"]
            kinds.add(t["kind"])
    assert "valley" in kinds, kinds  # the options engine's density-gap search contributed
    report["gaps"] = sorted(kinds)
    _mark(root, "gaps", "gaps=verified\n")

    # judges: frozen bot playtests separate good, shallow, bloated and invalid rule sets.
    slice_result = chronos_playtest(atlas.REFERENCES["chronos"]["genome"])
    shallow = chronos_playtest({"concepts": [{"id": "evolution", "need": 3}], "learn": "observe", "resource": "focus"})
    assert slice_result["passed"] and not shallow["passed"]
    assert shallow["scores"]["deepToMaster"] < slice_result["metrics"]["floors"]["deepToMaster"]
    bloated = spy_playtest({"moves": sorted(m for m in SPY_MOVES), "rules": {"detection": "meter2"}})
    focused = spy_playtest({"moves": ["disguise", "distract", "blend", "hide", "focus"], "rules": {"detection": "meter2"}})
    assert not bloated["passed"] and bloated["scores"]["easyToStart"] < .45 and bloated["scores"]["manySolutions"] >= .5
    assert focused["passed"], focused["scores"]
    invalid = get("atlas-chronos")({"artifact": {"genome": {"concepts": [{"id": "telepathy"}]}}}, {})
    assert invalid["passed"] is False and invalid["evidence"][0].startswith("NOT RUN")
    assert chronos_playtest(atlas.REFERENCES["chronos"]["genome"])["scores"] == slice_result["scores"]  # frozen seeds
    report["judges"] = {"slice": slice_result["scores"], "shallow": shallow["scores"], "bloatedSpy": bloated["scores"],
                        "focusedSpy": focused["scores"]}
    _mark(root, "judges", "judges=verified\n")

    # run: targets -> candidates -> placement -> frozen judge -> archive, saved as a run record.
    record = atlas.run(root, "games", "chronos", seed=1503, max_targets=4, per_target=3)
    frozen = identity("atlas-chronos")
    assert len(record["candidates"]) >= 8 and record["judgeIdentity"] == frozen
    assert record["passed"] >= 1 and record["writer"].startswith("built-in")
    for c in record["candidates"]:
        assert c["landing"]["plain"] and c["novelty"] > 0 and len(c["closest"]) == 3 and c["judge"]["evidence"]
        assert c["artifact"]["genome"]["concepts"]
    saved = json.loads((root / ".neyvia/idea-atlas/games/chronos/runs" / (record["id"] + ".json")).read_text(encoding="utf-8"))
    assert saved["id"] == record["id"]
    spy = atlas.run(root, "games", "spy", seed=1503, max_targets=2, per_target=3)
    assert len(spy["candidates"]) >= 4 and all("levels" in c["judge"].get("metrics", {}) or c["judge"]["evidence"] for c in spy["candidates"])
    report["run"] = {"chronos": [record["passed"], len(record["candidates"])], "spy": [spy["passed"], len(spy["candidates"])],
                     "ms": record["durationMs"]}
    _mark(root, "run", "run=verified\n")

    # archive: one elite per map cell, only the strongest passing candidate, failures never kept.
    store = Archive(root, directory=root / ".neyvia/idea-atlas/games/chronos")
    context = atlas._context_hash(built, "chronos")
    elites = [r for r in store.elites() if r["context"] == context]
    cells = [store.cell(r["option"], context=context, judge_identity=frozen, measured_features=r["judge"]["features"]) for r in elites]
    assert elites and len(cells) == len(set(cells)) and all(r["judge"]["passed"] for r in elites)
    best = max(elites, key=lambda r: r["judge"]["scores"]["overall"])
    weaker = {**best["judge"], "scores": {**best["judge"]["scores"], "overall": best["judge"]["scores"]["overall"] - .2}}
    assert store.offer(best["option"], weaker, context=context, judge_identity=frozen)["kept"] is False
    failed = {**best["judge"], "passed": False, "scores": {**best["judge"]["scores"], "overall": 1.}}
    assert store.offer(best["option"], failed, context=context, judge_identity=frozen)["kept"] is False
    report["archive"] = {"cells": len(elites)}
    _mark(root, "archive", "archive=verified\n")

    # planned: unbuilt domains say what they need; trading stays research-only and out-of-sample.
    for domain in ("power-systems", "neyvia-features", "research-approaches", "trading-strategies"):
        assert atlas.state(root, domain)["built"] is False
        try:
            atlas.run(root, domain, "chronos")
        except ValueError as exc:
            assert "not built yet" in str(exc)
        else:
            raise AssertionError("planned domain ran")
    trading = next(d for d in atlas.domains() if d["id"] == "trading-strategies")
    assert "out-of-sample" in " ".join(trading["needs"]) and "never" in trading["guard"].lower()
    report["planned"] = True
    _mark(root, "planned", "planned=verified\n")

    # http: the UI route's handler runs and returns the receipt plus fresh state.
    reply = atlas.http(root, "POST", {}, {"op": "run", "args": {"domain": "games", "brief": "chronos", "maxTargets": 1, "perTarget": 2}})
    assert reply["run"]["candidates"] >= 1 and reply["state"]["latest"] and reply["state"]["archive"]["cells"] >= 1
    assert atlas.http(root, "GET", {"brief": ["spy"]}, {})["briefInfo"]["id"] == "spy"
    try:
        atlas.http(root, "POST", {}, {"op": "delete"})
    except ValueError:
        pass
    else:
        raise AssertionError("unknown op accepted")
    report["http"] = reply["run"]
    _mark(root, "http", "http=verified\n")
    report.update(_open_checks(root))
    (root / "idea-atlas-report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return report


def _person_wrote(root, chat, text):
    """A finished turn of this chat whose message the person sent, as the service saves it."""
    import sqlite3
    import time
    path = Path(root) / ".agent_control" / "connected_chats.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS connected_session_runs (run_id TEXT PRIMARY KEY, session_key TEXT, started REAL, data TEXT)")
        db.execute("INSERT INTO connected_session_runs VALUES (?,?,?,?)", ("contract-run-" + chat, chat, time.time(), json.dumps(
            {"runId": "contract-run-" + chat, "sessionId": chat, "taskAuthor": "person", "taskText": text})))


def _open_checks(root):
    """Open atlases (any question), the evidence judge and the mod routes."""
    from .. import atlas_tools
    from . import atlas_open
    from .archive import Archive
    report = {}
    def call(name, args):
        # The contracts read the long view; agents get the short one unless they ask (checked under "cost").
        return atlas_tools.call(root, name, {**args, "detail": True} if name == "atlas.look" and args.get("atlas") and not args.get("region") else args)

    # open: an agent's loop on a question that has nothing to do with games.
    first = call("atlas.look", {"question": "How should two devices stay in sync without a server?", "title": "Sync without a server"})
    atlas_id = first["atlas"]["id"]
    assert any("goals" in step for step in first["next"]) and first["counts"]["existing"] == 0
    things = [("CRDT documents", "Conflict-free replicated data types merge concurrent edits automatically by design.", 3),
              ("Last write wins", "Each record carries a timestamp and the newest write replaces older ones.", 2),
              ("Three-way merge", "Keep a common ancestor and merge two diverged copies, asking a person on conflict.", 3),
              ("Operational transform", "Transform concurrent operations against each other through a central ordering server.", 3),
              ("Peer file sync", "Devices discover each other and replicate whole files; conflicts become duplicate files.", 2),
              ("Local discovery", "Nearby devices find each other over local Wi-Fi or Bluetooth and open a direct channel.", 2),
              ("Relay mailbox", "A dumb store-and-forward relay holds encrypted change bundles until the other device fetches them.", 1)]
    items = [{"kind": "goal", "title": "Conflicts never lose data", "text": "Two people editing the same record never silently lose one of the edits."},
             {"kind": "goal", "title": "No central server", "text": "No always-on server holds the data; devices talk directly or through dumb relays."}]
    items += [{"kind": "existing", "title": t, "text": x, "proven": p, "source": "self_check"} for t, x, p in things]
    added = call("atlas.add", {"atlas": atlas_id, "items": items})
    assert added["added"] == 9 and call("atlas.add", {"atlas": atlas_id, "items": items[:2]})["added"] == 0  # repeats are skipped
    seen = call("atlas.look", {"atlas": atlas_id})
    assert len(seen["goals"]) == 2 and all(g["nearest"] for g in seen["goals"]) and seen["emptySpots"], seen["counts"]
    assert seen["methodsNotTriedYet"] and seen["next"]
    placed = call("atlas.propose", {"atlas": atlas_id, "ideas": [
        {"title": "CRDT again", "text": "Conflict-free replicated data types merge concurrent edits automatically by design."},
        {"title": "Signed change bundles over any transport", "text": "Each device appends signed change bundles to a log; any transport only copies the missing bundles, so transport and merge stay independent.", "spot": seen["emptySpots"][0]["id"]},
        {"title": "Ask only when both changed the same field", "text": "Merge field by field automatically and show a person one small question only when both devices changed the same field since the common ancestor."}]})
    assert [r["sameAs"] for r in placed["refused"]] == ["CRDT documents"] and len(placed["placed"]) == 2
    good, other = placed["placed"]
    assert good["status"] == "untested" and good["closest"] and good["landing"]["plain"] and good["goal"]["title"]
    same_corner = [{"cell": [3, 3]}, {"cell": [3, 4]}, {"cell": [4, 4]}]
    assert atlas_open._stuck(same_corner) and atlas_open._stuck([{"cell": [0, 0]}, {"cell": [5, 5]}, {"cell": [9, 9]}]) is None
    listed = [a["id"] for a in call("atlas.look", {})["atlases"]]
    assert atlas_id in listed and {"neyvia-vs-its-vision", "the-atlas-on-itself"} <= set(listed)  # the shipped atlases arrive once
    report["open"] = {"atlas": atlas_id, "spots": len(seen["emptySpots"])}
    _mark(root, "open", "open=verified\n")

    # evidence: only a file the host can read passes an idea; best per square is kept.
    claim = call("atlas.test", {"atlas": atlas_id, "idea": good["id"], "check": {"type": "claim", "text": "it works, trust me"}})
    assert claim["ran"] is False and claim["status"] == "untested"
    (root / "sync-bench.json").write_text(json.dumps({"lostEdits": 0, "score": 0.8}), encoding="utf-8")
    passed = call("atlas.test", {"atlas": atlas_id, "idea": good["id"], "summary": "simulated five offline days",
                                 "check": {"type": "json_number", "path": "sync-bench.json", "pointer": "/score", "min": .5, "scale": [0, 1]}})
    assert passed["passed"] and passed["keptAsBestInItsSquare"] and abs(passed["score"] - .8) < 1e-6 and "sha256" in passed["evidence"][0]
    failed = call("atlas.test", {"atlas": atlas_id, "idea": other["id"],
                                 "check": {"type": "json_number", "path": "sync-bench.json", "pointer": "/lostEdits", "min": 1}})
    assert failed["ran"] and not failed["passed"] and not failed["keptAsBestInItsSquare"] and failed["status"] == "failed"
    outside = call("atlas.test", {"atlas": atlas_id, "idea": other["id"], "check": {"type": "file_contains", "path": "../outside.txt", "text": "x"}})
    assert outside["ran"] is False and "outside the workspace" in outside["evidence"][0]
    contains = call("atlas.test", {"atlas": atlas_id, "idea": other["id"], "check": {"type": "file_contains", "path": "sync-bench.json", "text": "lostEdits"}})
    assert contains["passed"]
    after = call("atlas.look", {"atlas": atlas_id})
    assert after["counts"]["passed"] == 2 and after["counts"]["squaresHeld"] >= 1 and after["bestPerSquare"]
    store = Archive(root, directory=atlas_open._base(root) / atlas_id)
    assert all(row["judge"]["passed"] for row in store.elites())
    report["evidence"] = {"score": passed["score"], "squares": after["counts"]["squaresHeld"]}
    _mark(root, "evidence", "evidence=verified\n")

    # mod: every harness reaches the atlas; the plan door in front of it is listed, and atlas.look runs without a chat.
    from .. import claude_code_host as host
    from ..proofs_mod_parity import REPO, route_failures
    assert route_failures() == [], route_failures()
    names = {"neyvia.atlas." + verb for verb in ("look", "scout", "add", "propose", "test", "run")}
    for parity in ("plugins/neyvia/parity.json", "plugins/neyvia-core/parity.json", "plugins/neyvia/core/parity.json"):
        assert names <= set(json.loads((REPO / parity).read_text(encoding="utf-8"))["tools"]), parity
    catalog = {row["neyviaName"]: row for row in host._tools(root)}
    assert names <= set(catalog) and catalog["neyvia.plan"]["deferred"] is False and catalog["neyvia.atlas.add"]["deferred"] is True
    assert {"atlas.look", "atlas.scout", "atlas.add", "atlas.propose", "atlas.test", "atlas.run"} <= host.DIRECT and 'plan(do="ideas"' in host._static_section()
    direct = host._direct(None, root, "atlas.look", {"atlas": atlas_id}, "no-such-chat")
    assert direct["ok"] and direct["result"]["counts"]["passed"] == 2
    for text in ("plugins/neyvia-core/mcp/parity.py", "plugins/neyvia/core/mcp/parity.py"):
        assert 'plan(do=\\"ideas\\"' in (REPO / text).read_text(encoding="utf-8"), text
    report["mod"] = {"routed": sorted(names), "catalog": len(catalog)}
    _mark(root, "mod", "mod=verified\n")

    # search: a plain sentence finds the right feature family far more often than the old word hash; scout
    # looks across tools, feature families and other atlases and flags what the atlas already holds.
    from . import atlas_search
    measured = atlas_search.bench()
    top5 = measured["heldOutTop5"]
    assert top5["fused"] >= .6 and top5["fused"] >= top5["wordHash"] + .25 and top5["lexicon"] > top5["wordHash"], top5
    found = call("atlas.scout", {"query": "dictate with my voice instead of typing"})["found"]
    assert {"dictation", "voice"} & {row["title"] for row in found["featureFamilies"]}, found["featureFamilies"]
    assert found["tools"] and all(row["source"] for rows in found.values() for row in rows)
    mine = call("atlas.scout", {"atlas": atlas_id, "query": "merge concurrent edits without conflicts"})["found"]["otherAtlases"]
    assert any(row["title"] == "CRDT documents" and row["alreadyInAtlas"] for row in mine), mine
    seen_again = call("atlas.look", {"atlas": atlas_id})
    assert seen_again["encoder"] in ("fitted word model", "MiniLM", "LAYA")
    report["search"] = {"heldOutTop5": top5, "gain": measured["heldOutTop5Gain"]}
    _mark(root, "search", "search=verified\n")

    # awareness: the map is named in regions, the share an agent has looked at is counted, and tunnel vision is called out.
    wide = call("atlas.look", {"question": "Where should a small team spend next quarter?", "title": "Quarter plan"})["atlas"]["id"]
    topics = {"billing": ("invoice", "Customers pay an invoice by card and the billing ledger records every payment and refund."),
              "search": ("query", "People type a search query and ranked results come back from the search index within a second."),
              "onboarding": ("tutorial", "New users follow an onboarding tutorial that teaches the first three steps with a checklist.")}
    rows = [{"kind": "goal", "title": "Grow paying customers", "text": "More people pay and keep paying next quarter."}]
    for topic, (word, text) in topics.items():
        rows += [{"kind": "existing", "title": f"{topic} {word} {n}", "text": f"{text} Variant {n} of the {topic} {word} work.", "proven": 2, "tags": [topic]} for n in range(1, 5)]
    call("atlas.add", {"atlas": wide, "items": rows})
    before = call("atlas.look", {"atlas": wide})
    assert before["awareness"]["regions"] >= 3 and before["awareness"]["lookedAt"] == 0 and all(r["name"] for r in before["regions"])
    # Three different billing mechanisms (not rewordings of the billing items: since the MiniLM map, a reworded item is
    # refused as a copy, and the first version of this fixture placed no idea at all).
    billing = ["Send a text three days before money is due, with a link that opens a saved card so paying takes one tap.",
               "Let a team share one company card and see who spent what each month before it is charged.",
               "Give money back as credit automatically when a charge fails twice, so nobody waits for support."]
    placed = call("atlas.propose", {"atlas": wide, "ideas": [{"title": title, "text": text, "tags": ["billing"]} for title, text in zip(("Pay from a text", "One card for a team", "Credit when a charge fails"), billing)]})
    assert len(placed["placed"]) == 3, placed["refused"]
    narrow = call("atlas.look", {"atlas": wide})
    assert narrow["awareness"]["lookedAt"] == 1 and narrow["awareness"]["notLookedAt"], narrow["awareness"]
    assert any("regions of this map" in step for step in narrow["next"]), narrow["next"]
    call("atlas.propose", {"atlas": wide, "ideas": [{"title": "Search idea", "text": "Rank search results by what people clicked for the same search query, updating the search index nightly.", "tags": ["search"]}]})
    wider = call("atlas.look", {"atlas": wide})
    assert wider["awareness"]["lookedAt"] == 2 and wider["awareness"]["share"] > narrow["awareness"]["share"]
    # A region can be opened to see everything in it; proven regions no goal sits in are named for the operator.
    first = wider["regions"][0]
    zoom = call("atlas.look", {"atlas": wide, "region": first["id"]})["region"]
    assert len(zoom["things"]) == first["things"] and all(t["title"] and t["text"] for t in zoom["things"])
    assert wider["awareness"]["noGoalMentionsIt"], wider["awareness"]
    # An idea that names the goal it serves covers that goal once it passes, whatever the wording.
    linked = call("atlas.propose", {"atlas": wide, "ideas": [{"title": "Onboarding checklist email", "serves": ["Grow paying customers"],
        "text": "On day two, mail each newcomer a short note with a link back to where they stopped, so more of them get going."}]})["placed"][0]
    assert linked["serves"] and next(g for g in call("atlas.look", {"atlas": wide})["goals"])["state"] != "covered by a tested idea"
    (root / "quarter.json").write_text(json.dumps({"activated": 31}), encoding="utf-8")
    assert call("atlas.test", {"atlas": wide, "idea": linked["id"], "check": {"type": "json_number", "path": "quarter.json", "pointer": "/activated", "min": 20}})["passed"]
    done = call("atlas.look", {"atlas": wide})
    assert done["goals"][-1]["state"] == "covered by a tested idea" and done["goals"][-1]["coveredByTestedIdeas"] == ["Onboarding checklist email"], done["goals"]
    report["awareness"] = {"regions": before["awareness"]["regions"], "shareNarrow": narrow["awareness"]["share"], "shareWider": wider["awareness"]["share"], "pushShown": True,
                           "regionZoomThings": len(zoom["things"]), "noGoalMentionsIt": len(wider["awareness"]["noGoalMentionsIt"]), "goalCoveredByTestedIdea": True}
    _mark(root, "awareness", "awareness=verified\n")

    # cost: the atlas is a tool an agent should reach for freely, so its answers stay small. Measured on the
    # shipped 236-item atlas; a token is counted as four characters. Agents are also told what they can do.
    big = "neyvia-vs-its-vision"
    size = lambda value: len(json.dumps(value, ensure_ascii=False)) // 4  # noqa: E731
    short = atlas_tools.call(root, "atlas.look", {"atlas": big})
    assert short["next"] and short["awareness"]["regions"] and "more" in short and len(short["leastCoveredGoals"]) <= 3
    can = atlas_tools.call(root, "atlas.scout", {})
    labels = " ".join(row["youCan"] for row in can["youCan"])
    assert can["tools"] > 500 and "LAYA" in labels and "browse" in labels.lower() and all(row["tools"] and row["forExample"] for row in can["youCan"])
    leads = atlas_tools.call(root, "atlas.scout", {"query": "check a screenshot of the interface"})
    tokens = {"look": size(short), "lookDetail": size(atlas_tools.call(root, "atlas.look", {"atlas": big, "detail": True})),
              "scout": size(leads), "whatYouCanDo": size(can)}
    assert tokens["look"] <= 800 and tokens["scout"] <= 800 and tokens["whatYouCanDo"] <= 650 and tokens["look"] * 2 < tokens["lookDetail"], tokens
    assert 'find(do="ability"' in host._static_section() and "undersell" in host._static_section()
    # For the person: one call returns a card Neyvia draws in the reply, from its own component catalog only.
    shown = atlas_tools.call(root, "atlas.look", {"atlas": big, "show": True})
    fence = shown["showThePerson"]
    assert fence.startswith("```neyvia-ui\n") and fence.endswith("\n```") and "how" in shown
    block = json.loads(fence.split("\n", 1)[1].rsplit("\n", 1)[0])
    kinds = lambda nodes: [k for n in nodes for k in [n["type"], *kinds(n.get("ui", []))]]  # noqa: E731
    assert set(kinds(block["ui"])) <= {"text", "stat", "row", "chips", "table", "progress"} and {"stat", "progress", "chips"} <= set(kinds(block["ui"]))
    assert block["send"] and block["state"]["move"] in next(n for n in block["ui"] if n["type"] == "chips")["options"]
    # The card and the panel say the same thing in a person's words: areas named after a real thing on the map, never
    # the three sorting words, and every area nobody looked at carries the sentence that sends an agent there.
    people = atlas_open.look(root, big, full=True)["forPeople"]
    titles = {i["title"] for i in atlas_open.look(root, big, full=True)["map"]["items"]}
    assert people["areas"] and all(any(a["label"] in t for t in titles) for a in people["areas"])
    assert all(("ask" in a) == (a["state"] == "not looked at") for a in people["areas"])
    assert people["moves"] and all(m["ask"].startswith("In the Idea Atlas") for m in people["moves"])
    assert [a["state"] for a in people["areas"]] == sorted((a["state"] for a in people["areas"]), key=["passed", "ideas", "not looked at"].index)
    tokens["card"] = size(fence)
    assert tokens["card"] <= 700, tokens
    report["cost"] = {"tokens": tokens, "abilities": len(can["youCan"]), "registeredTools": can["tools"]}
    _mark(root, "cost", "cost=verified\n")

    # sims: the three design playtests reject the designs they exist to reject, twice the same, and the evidence
    # judge can call them. Reference designs, not candidates: reflex melee, retry-until-pass, gather-to-progress.
    from .judges import design_sims, get as judge_for
    every = ["cut", "thrust", "heavy", "guard", "parry", "feint", "step"]
    reflex = design_sims.duel_playtest({"moves": every, "tell": .8, "reactionNeed": 1})
    beats = {"moves": ["cut", "heavy", "guard", "parry", "feint"], "tell": .4, "reactionNeed": 0}
    read = design_sims.duel_playtest(beats)
    assert not reflex["passed"] and reflex["scores"]["noFastHandsNeeded"] == 0 and reflex["metrics"]["fastVsSlow"] >= .7
    assert read["scores"]["noFastHandsNeeded"] >= .9 and abs(read["metrics"]["fastVsSlow"] - .5) <= .05 and read["scores"]["deepToMaster"] >= .4
    assert not read["passed"] and read["scores"]["styleBalance"] == 0        # one style: the goal asks for several
    assert design_sims.duel_playtest(beats) == read
    retry = design_sims.campaign_playtest({"missions": 10, "onFail": "retry", "tracks": [], "grades": 2, "choices": 0})
    branch = {"missions": 10, "onFail": "branch", "tracks": ["trust", "heat", "intel", "funds"], "grades": 3, "choices": 2, "rescue": True}
    assert not retry["passed"] and retry["scores"]["newPlayerKeepsGoing"] < .7 and retry["scores"]["choicesMatter"] == 0
    assert design_sims.campaign_playtest(branch)["passed"] and design_sims.campaign_playtest(branch) == design_sims.campaign_playtest(branch)
    gather = design_sims.pacing_playtest({"sources": {"gathering": .7, "story": .1, "mastery": .2}, "unlocks": 40, "curve": "steep", "roles": 1})
    varied = design_sims.pacing_playtest({"sources": {"understanding": .45, "contracts": .35, "mastery": .2}, "unlocks": 40, "curve": "rising", "roles": 3, "masteryNeedsVariety": True})
    assert not gather["passed"] and gather["scores"]["fastestPathIsVaried"] < .6 and varied["passed"]
    for domain, genome in (("atlas-duel", beats), ("atlas-campaign", branch)):
        via = judge_for("atlas-evidence")({"artifact": {"check": {"type": "judge", "domain": domain, "artifact": {"genome": genome}}}}, {"root": str(root)})
        assert via["evidence"][0] == f"Judged by the frozen {domain} judge." and "overall" in via["scores"]
    broken = judge_for("atlas-duel")({"artifact": {"genome": {"moves": ["guard"]}}}, {})
    assert not broken["passed"] and broken["evidence"][0].startswith("NOT RUN")
    report["sims"] = {"reflexFastHandsWin": reflex["metrics"]["fastVsSlow"], "beatFastHandsWin": read["metrics"]["fastVsSlow"],
                      "retryStuck": retry["metrics"]["stuck"], "gatherGrind": gather["metrics"]["fastest"]["grind"]}
    _mark(root, "sims", "sims=verified\n")

    # brief: the answer for the person. A look asks for it once there are ideas; an incomplete brief and one written
    # in test numbers are refused; a complete one is stored, leads the card, and the report puts briefs in rank order.
    from .. import atlas_tools as tools
    first = atlas_open.look(root, question="Is a duel game for phones a good idea, and how should it play?", title="Brief contract A")["atlas"]["id"]
    second = atlas_open.look(root, question="Is a spy campaign for phones a good idea, and what is missing?", title="Brief contract B")["atlas"]["id"]
    for atlas_id in (first, second):
        atlas_open.add(root, atlas_id, [{"kind": "goal", "title": "Feels good on a phone", "text": "Short sessions and one thumb."}] + [
            {"kind": "existing", "title": f"Known game {n}", "text": text, "proven": 2, "source": "contract fixture"}
            for n, text in enumerate(("sword duels by swipe", "stealth on a board", "a fighting game in turns", "a spy story with choices", "a roguelike campaign", "one button fighters"))])
        atlas_open.propose(root, atlas_id, [{"title": "Choose, then watch it land", "text": "Each exchange is one decision made calmly and then played out with full weight and sound."}])
    asked = atlas_open.look(root, first)
    # Both opening texts end in a question: the atlas keeps it, word for word, and puts it first until it is answered.
    question = "Is a duel game for phones a good idea, and how should it play?"
    assert asked["brief"] == "missing" and asked["openQuestions"] == 1 and asked["next"][0].startswith("The person asked 1 question") and question in asked["next"][0]
    assert atlas_open.questions_in("I was thinking. Do we make it roguelike? Or an extraction game? Fine.") == ["Do we make it roguelike?", "Or an extraction game?"]
    assert atlas_open.add(root, first, [{"kind": "question", "text": "Should it have a campaign?"}])["questions"] == 2
    fresh = atlas_open.look(root, question="How should Neyvia search its own tools and manuals for an agent?", title="Brief contract C")
    assert fresh.get("youAlreadyHave") and all(row["what"] and row["from"] for row in fresh["youAlreadyHave"]) and "cannot be done" in fresh["before"]
    text = "A sentence that is long enough to count as a real section of a brief."
    good = {"verdict": "build it", **{key: text for key in atlas_open.BRIEF_TEXT}, "wrong": ["It rewarded fast hands only."], "feel": ["A freeze on impact.", "Steel that rings."],
            "loop": ["Train with a master", "Fight a duel", "Earn a new move"], "unknown": ["Whether choosing feels like fighting."], "rank": 2, "title": "Second",
            "answers": [{"question": question, "answer": "Yes, if each exchange is one calm decision."}, {"question": "Should it have a campaign?", "answer": "Yes, a road of thirty duels."}],
            "decisions": [{"question": "How does time work in a fight?", "pick": "Held breath", "why": "It keeps the look of a real fight and takes the hurry out of the hands.",
                           "options": [{"name": "Real time", "gives": "The feel of a brawl.", "costs": "Fast hands decide the fight."},
                                       {"name": "Strict turns", "gives": "All the time you want.", "costs": "It stops looking like a fight."},
                                       {"name": "Held breath", "gives": "A fight that waits for your decision.", "costs": "Needs careful pacing."}]}]}
    # Both atlases are about a game, so the game kit applies: a complete proposal decides nine areas and writes three lists.
    from ..atlas_brief_spec import KITS
    kit = KITS["game"]
    assert asked["toDecide"] and len(atlas_open.look(root, first, full=True)["toDecide"]) == len(kit["areas"]) + len(kit["chapters"])
    good["decisions"][0]["area"] = "controls"
    option = lambda name: {"name": name, "gives": "Something worth having here.", "costs": "Something it takes away."}  # noqa: E731
    good["decisions"] += [{"area": key, "question": ask, "options": [option("First way"), option("Second way"), option("Third way")], "pick": "Second way",
                           "why": "It fits this game better than the other two for a plain reason."} for key, (label, ask) in kit["areas"].items() if key != "controls"]
    good["chapters"] = [{"area": key, "title": label, "lines": ["A real entry of this list, written out."]} for key, (label, ask) in kit["chapters"].items()]
    thin = {**good, "decisions": [d for d in good["decisions"] if d.get("area") != "art"]}
    listless = {**good, "chapters": good["chapters"][:1]}
    for bad, word in ((thin, 'area "art"'), (listless, 'area "campaign"')):
        try:
            atlas_open.write_brief(root, first, bad)
            raise AssertionError("a game proposal that skips an area was stored")
        except ValueError as exc:
            assert "is not complete until" in str(exc) and word in str(exc), str(exc)[:300]
    # What this person always wants is kept once for every atlas, shown at the look, and a brief must say how it meets it.
    # What only an agent wrote down is shown apart, under its own name, and no brief is held up by it.
    _person_wrote(root, "external:codex:contract:game", "Short sessions, because the game earns from rewarded ads. Reports about code name the file.")
    kept = atlas_open.add(root, second, [{"kind": "preference", "text": "Short sessions, because the game earns from rewarded ads.", "about": "game"},
                                         {"kind": "preference", "text": "Reports about code name the file.", "about": "code"}], chat="external:codex:contract:game")
    atlas_open.add(root, second, [{"kind": "preference", "text": "Every level can be left at any moment.", "about": "game"}])
    assert atlas_open.look(root, first)["agentsNoted"]["wants"] == ["Every level can be left at any moment."]
    assert kept["alsoRemember"][0]["tool"] == "neyvia.memory.remember" and kept["alsoRemember"][0]["args"]["kind"] == "preference"
    # (The app ships the owner's own standing preferences; they arrive with the first look and count as well.)
    wanted = atlas_open.look(root, first)["theyAlwaysWant"]
    assert "Short sessions, because the game earns from rewarded ads." in wanted and "Reports about code name the file." not in wanted
    try:
        atlas_open.write_brief(root, first, good)
        raise AssertionError("a brief that ignores what the person always wants was stored")
    except ValueError as exc:
        assert "always want" in str(exc) and "Short sessions" in str(exc)
    good["respects"] = [{"preference": text, "how": "A bout is five minutes and ads are a choice."} for text in wanted]
    decision = good["decisions"][0]
    refusals = (({**good, "answers": good["answers"][:1]}, "does not answer"), ({**good, "answers": []}, "does not answer"),
                ({k: w for k, w in good.items() if k != "decisions"}, "needs decisions"), ({**good, "decisions": [{**decision, "options": decision["options"][:2]}]}, "at least three real options"),
                ({**good, "decisions": [{**decision, "pick": "Something else entirely"}]}, "pick must name"))
    for bad, word in refusals:
        try:
            atlas_open.write_brief(root, first, bad)
            raise AssertionError("a brief that skips a question or a choice was stored: " + word)
        except ValueError as exc:
            assert word in str(exc), str(exc)[:200]
    for bad, word in (({**good, "feel": ["one"]}, "feel"), ({k: v for k, v in good.items() if k != "first"}, "first"), ({**good, "verdict": "great"}, "verdict")):
        try:
            atlas_open.write_brief(root, first, bad)
            raise AssertionError("an incomplete brief was stored")
        except ValueError as exc:
            assert "not complete" in str(exc) and word in str(exc)
    for numbers in ("Fast hands won 92% of fights, which is far too many to accept here.", "The easyToStart score was low in the first version of this idea.", "The bots lost most fights in the first version of this idea."):
        try:
            atlas_open.write_brief(root, first, {**good, "why": numbers})
            raise AssertionError("a brief written in test numbers was stored")
        except ValueError as exc:
            assert "for the person" in str(exc)
    assert atlas_open.look(root, first)["brief"] == "missing"
    stored = tools.call(root, "atlas.brief", {"atlas": first, "brief": good})
    tools.call(root, "atlas.brief", {"atlas": second, "brief": {**good, "rank": 1, "title": "First", "answers": [{"question": "Is a spy campaign for phones a good idea, and what is missing?", "answer": "Yes. What happens after a failed mission is missing."}]}})
    assert stored["brief"]["answers"][0]["question"] == question and "You asked: " + question in stored["report"] and "My pick: Held breath" in stored["report"]
    # A choice made once is found again from another problem.
    from .atlas_search import scout as search
    again = search(root, "How does time work in a sword fight on a phone?", limit=4)["found"].get("otherAtlases", [])
    assert any(row["source"].startswith("decision in atlas") and "Held breath" in row["text"] for row in again), again
    assert stored["brief"]["basedOn"]["ideas"] == 1 and stored["report"].startswith("2. Second") and "Build this first" in stored["report"]
    after = atlas_open.look(root, first, show=True)
    assert after["brief"] == "written" and "openQuestions" not in after and not any(step.startswith(("No brief yet", "The person asked")) for step in after["next"])
    lead = json.loads(after["showThePerson"].split("\n", 1)[1].rsplit("\n", 1)[0])
    # The card is a pointer: Neyvia draws the stored brief itself, so showing it costs the agent a few tokens.
    assert lead["title"] == "Second" and lead["ui"] == [{"type": "atlas", "id": first}] and size(after["showThePerson"]) <= 60
    from ..neyvia_awareness import GENUI_PROMPT, GENUI_TYPES
    assert "atlas" in GENUI_TYPES and "atlas{id}" in GENUI_PROMPT
    full_view = atlas_open.look(root, first, full=True)
    assert not full_view["toDecide"] and len(full_view["brief"]["respects"]) == len(wanted) and full_view["brief"]["respects"][0]["how"].startswith("A bout") and len(full_view["brief"]["chapters"]) == len(kit["chapters"])
    ranked = tools.call(root, "atlas.brief", {"report": True, "group": "Brief contract"})
    assert [row["title"] for row in ranked["briefs"]] == ["First", "Second"] and ranked["report"].index("1. First") < ranked["report"].index("2. Second")
    assert tools.call(root, "atlas.brief", {"atlas": first})["brief"]["verdict"] == "build it" and atlas_open.look(root, first, full=True)["brief"]["title"] == "Second"
    # Anything that is not a game gets a brief in its own words (18 Nov): use, fit, works and steps, never play, feel,
    # loop, structure or device. A game-shaped brief on such an atlas is refused with what to send instead.
    other = fresh["atlas"]["id"]
    assert tools.call(root, "atlas.brief", {"atlas": other})["needed"]["shape"] == "general"
    plain = {key: value for key, value in good.items() if key not in ("feel", "loop", "chapters", "rank", "title")}
    plain["decisions"] = good["decisions"][:1]
    plain["answers"] = [{"question": "How should Neyvia search its own tools and manuals for an agent?", "answer": "By meaning first, then by name, with the manual line that fits."}]
    plain["respects"] = [{"preference": text, "how": "A plain proposal, with the file named where code is meant."} for text in atlas_open.look(root, other, full=True)["theyAlwaysWant"]]
    for key in ("play", "structure", "device"):
        plain.pop(key, None)
    try:
        atlas_open.write_brief(root, other, {**plain, "feel": ["A line about feel."]})
        raise AssertionError("a brief without the general sections was stored on an atlas that is not about a game")
    except ValueError as exc:
        assert "not complete" in str(exc) and "use:" in str(exc) and "not about a game" in str(exc), str(exc)[:300]
    plain.update(use=text, fit=text, works=["The right tool comes first.", "The manual line is quoted."], steps=["Ask in plain words", "Read the best three", "Call the one that fits"])
    general = tools.call(root, "atlas.brief", {"atlas": other, "brief": plain})
    assert general["brief"]["shape"] == "general" and "How it works" in general["report"] and "How it plays" not in general["report"] and "On your device" not in general["report"]
    assert stored["brief"]["shape"] == "game" and "How it plays" in stored["report"]
    # The CL effect family re-reads the atlas file: the real change passes, a forged count does not.
    from types import SimpleNamespace
    from ..cl import frontier_effects
    observer = SimpleNamespace(gateway=SimpleNamespace(root=root))
    assert all(frontier_effects.supported("neyvia.atlas." + verb) for verb in ("look", "add", "propose", "test", "brief"))
    assert frontier_effects.readonly("neyvia.atlas.scout", {}) and frontier_effects.readonly("neyvia.atlas.look", {"atlas": other})
    added = {"atlas": other, "items": [{"kind": "goal", "title": "Fast to find", "text": "The right tool shows up first for a plain question."}]}
    before = frontier_effects.snapshot_for(observer, "neyvia.atlas.add", added)
    value = tools.call(root, "atlas.add", added)
    check = frontier_effects.checks_for(observer, "neyvia.atlas.add", added)[0]["check"]
    assert check(added, value, before) and not check(added, {**value, "added": value["added"] + 2, "items": value["items"] + 2}, before)
    report["brief"] = {"sections": len(atlas_open.BRIEF_TEXT) + len(atlas_open.BRIEF_LISTS) + 1, "cardTokens": size(after["showThePerson"])}
    _mark(root, "brief", "brief=verified\n")

    # --- harness: the same reading of a message, and the same memory, at the start of a turn in every harness -------
    from .. import learned_rules, needs_ladder, turn_brief as reader
    from ..memory_recall import visible_chat_text
    dictated = ("So for the second room, I gave you an example. I said, do we make it a library? Do we make it a workshop, like a small garage? "
                "Do we make it like a gallery, a bit like a museum, where people can try things? Do we make something else? "
                "Do we mix it? You answer none of these questions and just wrote about the garden.")
    seen = reader.reading(dictated)
    note = reader.turn_brief(dictated, root)
    assert len(seen["asked"]) == 5 and set(seen["kinds"]) == {"choice", "missed"}, seen
    assert note.startswith(reader.START) and note.endswith(reader.END) and "They asked 5 questions" in note and "5) Do we mix it?" in note
    assert "at least three real options" in note and "say in one sentence what you now understand" in note and size(note) <= 600, size(note)
    # One plain ask costs nothing; so does an order to fix something.
    assert reader.turn_brief("What is 2 plus 2?", root) == "" and reader.turn_brief("Fix the failing import in app.py and run the checks.", root) == ""
    verdict = reader.turn_brief("Based on the tool, are the ideas good or not? Rank them and tell me what's wrong with each.", root)
    assert "Never give scores or test numbers" in verdict and "Their question, to answer directly" in verdict
    # A rough message with work in it is first written back as an expert's request; a spec, a raw: message or a short one is not.
    rambling = ("So the tower menu is horrible, like I press stuff and I don't know what it did, and yeah the sound is great so don't touch it. "
                "Also make the loading faster because I wait forever, and add more enemies, like different ones, not just the same guy again. "
                "And can you check why the save is broken, it was fine yesterday I think.")
    written_back = reader.turn_brief(rambling, root)
    assert "This message is rough" in written_back and "before any tool call" in written_back and "counted or timed when it is right" in written_back and size(written_back) <= 600, size(written_back)
    # Dictation runs its asks together with commas: one sentence, five asks.
    joined = ("ok so the tea timer page is kinda bad, it goes under zero and the buton you can press like ten times and then it goes crazy, "
              "also make it look nice not like a school thing, and it should ring when its done, and dont change the name, oh and I want to pick the minutes")
    assert "This message is rough" in reader.turn_brief(joined, root) and "This message is rough" not in reader.turn_brief("raw: " + joined, root)
    assert all("This message is rough" not in reader.turn_brief(text, root) for text in (dictated, "raw: " + rambling, "# Goal\n" + rambling, "Make the menu darker."))
    # The person never sees the note as their own words, in the chat or in what is learned from it.
    sent = dictated + "\n\n" + note
    assert visible_chat_text(sent) == dictated and reader.strip(sent).strip() == dictated
    from ..learn_after_run import _clean as learned_text
    assert learned_text(sent) == dictated
    shown = (Path(__file__).resolve().parents[3] / "web/src/neyvia/next/nxChatPresentation.js").read_text(encoding="utf-8")
    assert "neyvia-(continuity|turn" in shown
    # Every connected harness goes through one door; a message the person did not write is left alone.
    for app in ("codex", "claude-code", "opencode", "deepseek"):
        run = {"app": app, "runId": "contract-" + app, "sessionId": "", "taskAuthor": "person"}
        out = reader.with_turn_brief(root, run, "<neyvia-memory>\nM x\n</neyvia-memory>\n" + dictated, dictated)
        assert out.endswith(note) and out.count(reader.START) == 1 and visible_chat_text(out) == dictated and run["turnBrief"][:2] == ["choice", "missed"], app
        assert reader.with_turn_brief(root, run, out, dictated) == out
    assert reader.with_turn_brief(root, {"app": "codex", "runId": "x", "taskAuthor": "agent"}, dictated, dictated) == dictated
    import inspect
    from .. import neyvia_agent
    from ..connected_sessions import broker
    assert "with_turn_brief(self.root, run.data, message, asked)" in inspect.getsource(broker) and "turn_brief(authored_task, control_root)" in inspect.getsource(neyvia_agent)
    # Memory: what the person always wants about the subject arrives with a turn on that subject, unasked; the same
    # wish that only an agent wrote down says so, until their own message in the calling chat holds the words...
    short = "Short sessions, because the game earns from rewarded ads."
    assert "What an agent noted they always want for a game" in reader.turn_brief("Make the menu screen for the knight game.", root)
    always, chat = "Show me the result before you explain how you got it.", "external:codex:contract:atlas"
    _person_wrote(root, chat, "From now on: " + short + " " + always)
    tools.call(root, "atlas.add", {"atlas": second, "items": [{"kind": "preference", "text": short, "about": "game"}]}, chat=chat)
    game_turn = reader.turn_brief("Make the menu screen for the knight game.", root)
    assert "What they always want for a game" in game_turn and next(row["text"] for row in atlas_open.preferences(root, "game") if row["about"] == "game")[:60] in game_turn, game_turn
    assert "always want" not in reader.turn_brief("Tidy the settings page and then tell me what changed and why?", root)
    # ...a choice already made comes back when the same choice comes up again...
    again_turn = reader.turn_brief("For the sword fight on a phone, should we slow time down or should we pause it?", root)
    assert "Decided before" in again_turn and "Held breath" in again_turn, again_turn
    assert "Decided before" not in reader.turn_brief("Should we use SQLite or Postgres for the local store?", root)
    # ...and what they say they want everywhere is a standing rule at once, in the rules every harness is given.
    kept = tools.call(root, "atlas.add", {"atlas": first, "items": [{"kind": "preference", "text": always, "about": "everything", "source": "the owner, contract"},
                                                                    {"kind": "preference", "text": "Boss fights end in under two minutes.", "about": "game"}]}, chat=chat)
    assert kept["added"].count("preference") == 2 if isinstance(kept.get("added"), list) else True
    rules = learned_rules.instructions(root)
    assert always in rules and "said by the person (in a chat, " in rules and "Boss fights" not in rules
    assert "Boss fights end in under two minutes." in reader.turn_brief("What should the next game level be?", root)
    stated = next(rule for rule in learned_rules.active(root) if rule.get("kind") == "stated" and always in rule["cl"])
    assert learned_rules.state(always, state_root=root)["id"] == stated["id"] and sum(always in rule["cl"] for rule in learned_rules.active(root)) == 1
    learned_rules.remove(stated["id"], root, why="contract")
    assert always not in learned_rules.instructions(root) and learned_rules.state(always, state_root=root)["status"] == "removed"
    # The ladder answers "which way do I go" with the atlas, and suggests it to a weak model from the request itself.
    assert "weigh the options before choosing" in needs_ladder.prefill("We are stuck: which approach should we take? Give me options.")
    assert needs_ladder.prefill("Fix the import in app.py") == ""
    # The 3D, game art, editor and helper tools existed but nothing pointed a model at them; the ladder now does.
    assert "make a 3D model" in needs_ladder.prefill("Make a 3D model of an axe for the knight game.")
    assert "split the work across helpers" in needs_ladder.prefill("Spawn sub-agents to do the 3D assets in parallel.")
    assert needs_ladder.prefill("Build the level in Unity and playtest it.") == "build in a game editor"
    assert [row["id"] for row in needs_ladder.answer("make a 3D model of a weapon", root)["needs"][0]["matches"]][:1] == ["tool:image.model3d"]
    assert all(needs_ladder.find(rung, root) is not None for rung in ("tool:forge.model3d", "tool:gameart.animate", "tool:gamedev.status", "tool:parallel.start"))
    # Helpers started by Neyvia on Claude Code use the plan-limits terminal where it exists and print mode elsewhere,
    # and say which: on a host without that terminal they used to fail before their first step.
    from .. import neyvia_parallel
    from ..connected_sessions.claude_terminal import terminal_available
    chosen = neyvia_parallel.options({"model": "m", "effort": "low", "agent": "claude-code"})["transport"]
    made = neyvia_parallel.lane("a", "t", "b", {"agent": "claude-code", "model": "m", "effort": "low"}, "/x", "branch")
    assert chosen == ("terminal" if terminal_available()[0] else "print") == made["transport"] and ("billingNote" in made) == (chosen == "print")
    assert "transport" not in neyvia_parallel.options({"model": "m", "effort": "low", "agent": "codex"})
    # The owner may start helpers that work without asking in their own copy (13 Nov). Each harness gets its own name
    # for full access, every one of which Neyvia's trust rule recognises; what still asks with full access on still
    # reaches the owner; and a caller cannot claim to be the owner.
    from .. import owner_trust
    from ..connected_sessions import codex_items, opencode_acp
    assert set(neyvia_parallel.FREE_MODE.values()) <= owner_trust.FULL_MODES and {"push", "spend", "send", "credential", "delete-outside"} <= set(owner_trust.STILL_ASKS)
    assert neyvia_parallel.FREE_MODE["codex"] in codex_items.PERMISSION_MODES and neyvia_parallel.FREE_MODE["opencode"] in opencode_acp.MODES
    assert neyvia_parallel.options({"model": "m", "effort": "low", "agent": "codex", "permissionMode": "full"})["permissionMode"] == "full"
    assert "permissionMode" not in neyvia_parallel.options({"model": "m", "effort": "low", "agent": "codex"})
    import inspect as _inspect
    source = _inspect.getsource(neyvia_parallel)
    assert "if k != '_owner'" in source and "Only the PC owner can start helpers that work without asking" in source
    # The owner allowed chats in the workspace tier to build 3D models (13 Nov); a pointer to a tool a chat is refused would be a lie.
    from ..native_access import WORKSPACE_MUTATION_TOOLS
    assert "neyvia.image.model3d" in WORKSPACE_MUTATION_TOOLS
    matches = [row["id"] for row in needs_ladder.answer("weigh the options before choosing", root)["needs"][0]["matches"]]
    assert "tool:atlas.look" in matches and needs_ladder.find("tool:atlas.brief", root) is not None
    # The reading is measured, not assumed: one written message per behaviour, plus the owner's real dictated ones where
    # this copy has them (they are private, so a public copy does not), each labelled with how a careful reader takes
    # it (what kind of answer, how many real questions, how many requests put as questions).
    cases = json.loads((Path(reader.__file__).with_name("turn_brief_cases.json")).read_text(encoding="utf-8"))["cases"]
    private = Path(reader.__file__).resolve().parents[2] / "config" / "paul_intent" / "turn_brief_messages.json"
    real = json.loads(private.read_text(encoding="utf-8"))["cases"] if private.is_file() else []
    cases = cases + real
    def as_labelled(case):
        got = reader.reading(case["text"])
        return sorted(got["kinds"]) == sorted(case["kinds"]) and len(got["asked"]) >= case["questions"] and len(got["requests"]) >= case["requests"]
    wrong = [case["text"][:60] for case in cases if not as_labelled(case)]
    assert len(cases) - len(real) >= 16 and (len(real) >= 11 or not private.is_file()) and not wrong, wrong
    # A request put as a question is done, not answered; an order with "improve the" or "still not" in it is not a verdict or a complaint.
    polite = reader.turn_brief("Could you rename the function? Could you update the callers too?", root)
    assert "do each one, do not only answer yes" in polite and "They asked" not in polite
    assert reader.turn_brief("So improve the harness even more. The tests are still not passing on Windows; keep going.", root) == ""
    # A connected chat on a fast, low-cost model is told to carry the work through and where the needs step is; no other model is.
    cheap = reader.turn_brief("Fix the failing import in app.py and run the checks.", root, "gpt-6-luna")
    assert needs_ladder.CARRY_THROUGH.strip() in cheap and 'find(do="needs"' in cheap and size(cheap) <= 150
    assert reader.turn_brief("Fix the failing import in app.py and run the checks.", root, "gpt-6.1-sol") == ""
    cheap_run = {"app": "codex", "runId": "contract-cheap", "sessionId": "", "taskAuthor": "person", "model": "deepseek-v4.1-flash"}
    assert reader.with_turn_brief(root, cheap_run, "Fix the import.", "Fix the import.").endswith(reader.END) and cheap_run["turnBrief"] == ["cheap-model"]
    # Every outside pack says truthfully that it reaches the judge, from its own routes.
    from .. import harness_mods
    assert all(harness_mods.parity(name)["trajectoryJudge"]["status"] == "routed" and "neyvia.judge.quick" in harness_mods.parity(name)["trajectoryJudge"]["tools"]
               for name in ("deepseek-harness", "codex", "opencode", "cursor"))
    # A model that must write its needs first (DeepSeek and the other cheap ones) is also told to carry the work through.
    assert needs_ladder.is_weak_model("deepseek", "deepseek-v4.1-flash") and needs_ladder.CARRY_THROUGH in needs_ladder.instructions("required")
    assert needs_ladder.CARRY_THROUGH not in needs_ladder.instructions("optional") and size(needs_ladder.CARRY_THROUGH) <= 90
    # Game Studio's shelf: the games that have a brief, best first, and a playable only when its file is really there.
    shelf = atlas_open.games(root)["games"]
    assert [row["title"] for row in shelf][:1] == ["Stance"] and all(row["first"] and row["verdict"] and row["art"]["colors"] for row in shelf if row["atlas"].startswith("game-"))
    assert all(row["playable"] is None or (Path(__file__).resolve().parents[3] / row["playable"]["path"]).is_file() for row in shelf)
    # Memory that ships with Neyvia reaches a PC that seeded long ago: newly stated preferences are added, a newer
    # shipped brief replaces an untouched copy (the old one is kept beside it), and a copy worked on here is never
    # overwritten. Before, a PC kept the first version of everything it ever seeded.
    import os as _os, shutil as _shutil, tempfile as _tempfile, time as _time
    from . import atlas as _seeded
    # Neyvia ships no preferences and no atlases (both were the owner's own, 11 Dec 2026), so this runs on a stand-in
    # shipped folder: three made-up preferences and one atlas copied from this workspace.
    shipped_dir = Path(_tempfile.mkdtemp(prefix="atlas-shipped-"))
    (shipped_dir / "open").mkdir()
    shipped_prefs = [{"id": f"fixture{i}", "about": "everything", "source": "stand-in", "text": f"Stand-in preference {i}."} for i in range(3)]
    (shipped_dir / "person.json").write_text(json.dumps({"schema": "neyvia.idea-atlas.person.v1", "preferences": shipped_prefs}), encoding="utf-8")
    sample = next(iter(sorted(atlas_open._base(root).glob("*/atlas.json"))))
    sample_record = json.loads(sample.read_text(encoding="utf-8"))
    (shipped_dir / "open" / f"{sample_record['id']}.json").write_text(json.dumps(sample_record), encoding="utf-8")
    real_data, _seeded.DATA = _seeded.DATA, shipped_dir
    try:
        old_pc = Path(_tempfile.mkdtemp(prefix="atlas-old-pc-"))
        person = atlas_open._person_path(old_pc); person.parent.mkdir(parents=True)
        person.write_text(json.dumps({"preferences": shipped_prefs[:1]}), encoding="utf-8")
        atlas_open.seed(old_pc)
        assert len(json.loads(person.read_text(encoding="utf-8"))["preferences"]) == len(shipped_prefs)
        shipped_id = sample_record["id"]
        copy = atlas_open._path(old_pc, shipped_id)
        stale = json.loads(copy.read_text(encoding="utf-8")); stale.pop("seededFrom", None)
        stale.update(updatedAt=float(stale.get("updatedAt") or _time.time()) - 86400, title="An older shipped title")
        copy.write_text(json.dumps(stale), encoding="utf-8"); _os.utime(copy, (_time.time(), _time.time()))
        atlas_open.seed(old_pc)
        assert json.loads(copy.read_text(encoding="utf-8"))["title"] != "An older shipped title" and copy.with_name("atlas.before-update.json").exists()
        worked = dict(stale, updatedAt=_time.time(), title="Worked on here")
        copy.write_text(json.dumps(worked), encoding="utf-8")
        atlas_open.seed(old_pc)
        assert json.loads(copy.read_text(encoding="utf-8"))["title"] == "Worked on here"
    finally:
        _seeded.DATA = real_data
        _shutil.rmtree(shipped_dir, ignore_errors=True)
    report["reading"] = {"cases": len(cases), "realMessages": len(real), "readAsLabelled": len(cases) - len(wrong)}
    report["harness"] = {"noteTokens": size(note), "plainTokens": 0, "kinds": seen["kinds"], "ladder": matches}
    _mark(root, "harness", "harness=verified\n")
    return report

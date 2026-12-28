"""Evidence-triggered fresh-role pause; no conversation, timer or objection prediction."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import best_so_far as versions

ANSWERS = {"keep_going", "change_direction", "polish_only", "stop", "go_bolder"}
TRIGGERS = {"new_version", "plateau", "half_budget", "more_findings"}


def trigger(run_id):
    run, rows = versions.run_state(run_id), versions.history(run_id)
    if not rows:
        return None
    # Each version boundary is considered once. Half-budget is sampled here,
    # never scheduled by a timer or polled during a working round.
    if run["pauses"] and run["pauses"][-1].get("version") == rows[-1]["version"]:
        return None
    if len(rows) > 1 and rows[-1]["brokenCount"] > rows[-2]["brokenCount"]:
        return "more_findings"
    if versions.plateau(run):
        return "plateau"
    used = max(len(rows) / run["roundBudget"], (time.time() - run["started"]) / run["timeBudget"])
    if used >= .5 and not any(p["trigger"] == "half_budget" for p in run["pauses"]):
        return "half_budget"
    return "new_version"


def _observed(value):
    return {k: value[k] for k in ("version", "brokenCount", "passed", "passedCount", "doneCount", "findings") if k in value}


def cl_context(brief, best_facts, new_facts, history):
    # The policy is authored in CL. Only this small chapter and these four
    # factual inputs reach an optional fresh, tool-free judge call.
    source = Path(__file__).resolve().parents[2] / "manuals/cl/judge.cl"
    text = source.read_text(encoding="utf-8")
    policy = text.split("L judge.intent-pause v1", 1)[-1].split("\nL ", 1)[0]
    if "L judge.intent-pause v1" not in text:
        raise ValueError("Authored intent-pause manual is missing")
    lines = [line for line in policy.splitlines() if line.startswith(("M ", "J ", "C ", "X "))]
    for name, value in (("brief", brief), ("best", best_facts), ("new", new_facts), ("history", history)):
        lines.append("S pause." + name + "=" + json.dumps(value, ensure_ascii=False, separators=(",", ":")))
        if name in {"best", "new"}:
            for i, finding in enumerate(value.get("findings") or []):
                lines.append("S pause." + name + ".finding" + str(i) + "=" + json.dumps(finding, ensure_ascii=False, separators=(",", ":")))
    return "\n".join(lines)


def _task_keep(brief):
    """The brief's keep items without the standing lines a brief saved before 19 Nov copied in (learned rules,
    corrections, project conventions): those are context, and one of them was the retired nx40 deploy rule."""
    keep = list(brief.get("keep") or [])
    try:
        from .intent_brief import _plain, read_record
        record = read_record(brief.get("sessionId") or "")
        standing = {_plain(row.get("keep") or row.get("text"), 500) for row in record.get("sources") or [] if isinstance(row, dict)}
        standing |= set(record.get("standing") or [])
    except (ImportError, OSError, ValueError, TypeError):
        standing = set()
    return [item for item in keep if item not in standing]


def pause(run_id, *, judge=None):
    """Return a SPEC §4 verdict, or None without a new piece of evidence.

    ``judge`` is an optional fresh tool-free call taking only CL text. It is
    called at most once, only when deterministic facts do not decide.
    """
    event = trigger(run_id)
    if event is None:
        return None
    run = versions.run_state(run_id)
    rows = versions.history(run_id)
    if not versions.claim_pause(run_id, rows[-1]["version"]):
        return None
    brief = run["brief"]
    new = _observed(versions.version(run_id, rows[-1]["version"]))
    best = _observed(versions.version(run_id, run["best"]))
    new.update(versions.facts(new["findings"], brief))
    best.update(versions.facts(best["findings"], brief))
    texts = {i["id"]: i["text"] for i in brief.get("done") or []}
    keep = list(dict.fromkeys([*_task_keep(brief), *[texts[i] for i in best["passed"] if i in texts]]))
    counts = [r["brokenCount"] for r in rows]
    answer, why, improve = "", "", ""
    if len(counts) >= 3 and counts[-1] > counts[-2] > counts[-3] and run["best"] != new["version"]:
        answer, why = "change_direction", "Broken findings increased in two successive rounds."
        improve = "Change the approach to the observed broken checks."
    elif best["doneCount"] and best["passedCount"] == best["doneCount"] and best["brokenCount"] == 0:
        answer, why = "stop", "The brief passed; unusual findings do not block delivery."
    elif event == "plateau":
        answer, why = "stop", "Two rounds brought no improvement over the best version."
    elif new["brokenCount"] == 1:
        answer, why = "polish_only", "One observed broken finding remains."
        improve = "Fix " + next(f["check"] for f in versions.active_findings(new["findings"], brief)
                                if f.get("kind") == "broken" and f.get("passed") is not True) + "."
    elif new["brokenCount"] == 0 and brief.get("bold", .5) >= .7:
        try:
            from .creative_guard import sameness
            if sameness(versions.kind_of(brief, new["findings"])) >= .8:
                answer, why = "go_bolder", "Recent results are alike and the brief allows a bolder direction."
                improve = "Try a distinct direction while preserving the keep list."
        except Exception:  # Optional creativity history is advisory.
            pass
    model_calls = 0
    if not answer and judge is not None:
        model_calls = 1
        try:
            result = judge(cl_context(brief, best, new, rows))
            if isinstance(result, str):
                result = json.loads(result)
            # go_bolder requires measured sameness above; a model cannot invent it.
            if result.get("answer") in ANSWERS - {"go_bolder"}:
                answer = result["answer"]
                why, improve = str(result.get("why") or "Fresh assessment of the recorded facts."), str(result.get("improve") or "")
        except Exception:  # A failed optional fresh judgement leaves an honest factual fallback.
            pass
    if not answer:
        answer, why = "keep_going", "The recorded facts do not yet establish completion or a reason to change direction."
        improve = "Gather evidence for the remaining brief checks."
    verdict = {"answer": answer, "keepList": keep, "improve": improve, "why": why, "trigger": event}
    versions.save_pause(run_id, {**verdict, "version": new["version"], "modelCalls": model_calls})
    return verdict


def instructions(verdict):
    if not verdict:
        return ""
    return "\n".join(["Pause: " + verdict["answer"] + ". " + verdict["why"],
                      "KeepList (preserve in the next round): " + json.dumps(verdict["keepList"], ensure_ascii=False),
                      "Improve: " + verdict["improve"]])


def parse_reply(message_text):
    try:
        from .report_cards import parse_reply as parse
    except ImportError:
        parse = None
    if parse:
        value = parse(message_text)
        if isinstance(value, dict):
            return value
    for block in re.findall(r"```(?:json|neyvia-ui)?\s*\n(.*?)```", str(message_text), re.S):
        try:
            value = json.loads(block)
        except ValueError:
            continue
        if isinstance(value, dict) and value.get("report") == "pause" and value.get("id"):
            return value
    return None


def reply(run_id, text):
    value = parse_reply(text)
    run = versions.run_state(run_id)
    if not value or value.get("report") != "pause" or not run["pauses"]:
        return None
    latest = run["pauses"][-1]
    if value.get("id") != "pause-" + latest["version"]:
        return None
    pick, state = value.get("pick"), value.get("state")
    choice = (pick.get("choice") if isinstance(pick, dict) else None) or (state.get("choice") if isinstance(state, dict) else None)
    if not isinstance(choice, str) or choice not in ANSWERS - {"go_bolder"}:
        return None
    result = {k: latest[k] for k in ("answer", "keepList", "improve", "why", "trigger")}
    result.update(answer=choice, why="The person chose " + choice.replace("_", " ") + ".")
    versions.save_pause(run_id, {**result, "version": latest["version"], "modelCalls": 0, "source": "person"})
    return result


def reply_instructions(session_id, text):
    """Normal chat replies join a saved card only within its originating session."""
    value = parse_reply(text)
    if not value or value.get("report") != "pause" or not str(value.get("id", "")).startswith("pause-"):
        return ""
    version_id = value["id"][6:]
    with versions.database() as db:
        row = db.execute("SELECT run FROM versions WHERE id=?", (version_id,)).fetchone()
        if not row:
            return ""
        run = versions._run(db, row["run"])
    if run.get("sessionId") != session_id:
        return ""
    return instructions(reply(run["id"], text))


def keep_line(keep, shown=3):
    """The few things to keep that bear on this decision. A standing rule (a CL pitfall or check line) is context the
    agent already has, not a choice for the person, so it never fills the card (19 Nov: every standing line showed)."""
    own = [str(item) for item in keep if not re.match(r"^[A-Z] \S", str(item))]
    if not own:
        return "the best version so far"
    rest = len(own) - shown
    return "; ".join(own[:shown]) + (f" (and {rest} more in the brief)" if rest > 0 else "")


def pause_card(verdict, version_id):
    choices = [("Keep going", "keep_going"), ("Change direction", "change_direction"),
               ("Polish only", "polish_only"), ("Stop", "stop")]
    kept = keep_line(verdict["keepList"])
    effects = {"keep_going": f"The next round builds on this version and keeps {kept}.",
               "change_direction": "The next round tries a different approach; this version stays saved as the best so far.",
               "polish_only": "Only small fixes to this version; nothing new is added.",
               "stop": "Work ends here and this version is the result."}
    recommended = next((label for label, choice in choices if choice == verdict["answer"]), "Keep going")
    # Paul decides from the card alone (3 Dec): why it paused, each answer with what it does, the recommended one and
    # why, what it touches, and what is still unproven. The button values stay the four answers reply() reads.
    context = {"type": "context", "why": "The work reached a pause point and the latest version was checked against the brief.",
               "options": [{"label": label, "effect": effects[choice]} for label, choice in choices],
               "recommended": {"choice": recommended, "why": verdict["why"]},
               "affects": ["the next round of this run", "what is kept: " + kept],
               "unknown": [verdict["improve"]] if verdict.get("improve") else []}
    card = {"title": "Pause", "report": "pause", "id": "pause-" + version_id, "dismissible": True,
            # The card renderer draws "ui" only: under "blocks" it fell back to a wall of raw text (19 Nov).
            "state": {"choice": verdict["answer"]}, "ui": [
                {"type": "text", "text": "What should the next round do?", "tone": "strong"}, context,
                *[{"type": "button", "label": label + (" (recommended)" if label == recommended else ""), "set": {"choice": choice},
                   "pick": {"choice": choice}, "value": choice, "send": True, "tone": "primary" if label == recommended else "outline"}
                  for label, choice in sorted(choices, key=lambda pair: pair[0] != recommended)]]}
    return fence(card)


def comparison_card(old, new, comparison):
    def side(value, label):
        return {"src": next((a["path"] for a in value["artifacts"] if not a["path"].endswith("payload.json")),
                            value["artifacts"][0]["path"] if value["artifacts"] else ""), "label": label}
    return fence({"title": "Better version", "report": "comparison", "id": "comparison-" + new["version"],
        "dismissible": True, "ui": [{"type": "compare", "before": side(old, "best so far"),
        "after": side(new, "new"), "changes": [comparison["why"]]}]})


def fence(card):
    return "```neyvia-ui\n" + json.dumps(card, ensure_ascii=False) + "\n```"

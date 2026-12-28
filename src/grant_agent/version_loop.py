"""Adapters for existing loops: snapshot, pause, preserve keepList, deliver best."""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from . import best_so_far as store
from . import pause_step


class VersionLoop:
    def __init__(self, run_id, *, brief=None, session_id=None, rounds=8, seconds=1200):
        self.run_id = run_id
        store.configure(run_id, brief=brief, session_id=session_id, round_budget=rounds, time_budget=seconds)
        self.last_pause = None
        self.cards = []
        self.pause_cards = set()

    def record(self, value, *, findings=(), paths=(), note="", verification=False):
        # Structured results are artifacts too, kept under runtime state, never the workspace.
        path = store.folder() / (uuid.uuid4().hex + "-payload.json")
        path.write_text(json.dumps(value, ensure_ascii=False, default=str), encoding="utf-8")
        old_id = store.best(self.run_id)
        try:
            version_id = store.record(self.run_id, [*map(str, paths), str(path)], list(findings), note,
                                      verification=verification)
        finally:
            path.unlink(missing_ok=True)
        result = store.compare(self.run_id, version_id)
        if old_id and result["winner"] == version_id and result["by"] != "tie":
            self.cards.append(pause_step.comparison_card(store.version(self.run_id, old_id),
                                                        store.version(self.run_id, version_id), result))
        self.last_pause = pause_step.pause(self.run_id)
        if self.last_pause:
            card = pause_step.pause_card(self.last_pause, version_id)
            self.pause_cards.add(card)
            self.cards.append(card)
        return version_id

    def continuation(self):
        return pause_step.instructions(self.last_pause)

    def stopped(self):
        decision = store.stop_rule(self.run_id)
        if self.last_pause and self.last_pause["answer"] == "stop":
            return {**decision, "stop": True, "why": self.last_pause["why"]}
        return decision

    def best_value(self):
        version_id = store.best(self.run_id)
        return loop_value(self.run_id, version_id) if version_id else None

    def deliver(self, reason="", *, on_disk=None):
        """Hand over the best version; ``on_disk`` names the version whose files the person's folder holds instead."""
        decision = self.stopped()
        delivered = store.deliver(self.run_id, decision["why"] or reason, on_disk=on_disk)
        value = loop_value(self.run_id, delivered["version"]) if delivered["version"] else None
        return {**delivered, "value": value, "cards": self.delivery_cards(delivered.get("version"))}

    def delivery_cards(self, version_id):
        """Cards to show with a delivered result. A pause card asks what the next round should do; at delivery the
        loop has ended, so it shows only while the delivered version still has a broken finding to act on. A one-shot
        task that finished clean got "Pause … Keep going" under Done (11 Dec)."""
        broken = 0
        if version_id:
            run = store.run_state(self.run_id)
            broken = store.facts(store.version(self.run_id, version_id)["findings"], run["brief"])["brokenCount"]
        # Only the newest pause card can be answered (pause_step.reply takes the latest version's card).
        last_pause = next((card for card in reversed(self.cards) if card in self.pause_cards), None)
        return [card for card in self.cards if card not in self.pause_cards or (broken and card == last_pause)]


def is_payload(artifact):
    return artifact.get("role") == "payload" or (Path(artifact["source"]).parent == store.folder() and Path(artifact["source"]).name.endswith("-payload.json"))


def turn_round(loop, answer, receipt, continuation):
    """Keep a copy of the round's changed files. The person's folder is only read here: whatever the last round left,
    and whatever the person or another chat saved meanwhile, stays (delivery_note says so when that matters)."""
    if not hasattr(loop, "versions"):
        # The turn loop's existing cap is one send-back. Do not widen it.
        loop.versions = VersionLoop(loop.run_id, session_id=loop.session_id, rounds=loop.version_rounds)
    paths, missing = [], []
    skipped = getattr(loop, "not_snapshotted", None)
    if skipped is None:
        skipped = loop.not_snapshotted = []
    for name in receipt.get("changedFiles") or {}:
        path = (loop.root / name).resolve()
        if not path.is_relative_to(loop.root):
            raise ValueError("Changed artifact escaped workspace")
        if path.is_file() and store.credential_like(path):
            # 18 Nov (robot24): a changed dashboard/auth.py made the store refuse the whole round, and that refusal
            # failed a turn whose final reply had already arrived. A file whose name says it may hold a secret is
            # left out of the saved copies instead, and the receipt names it.
            if name not in skipped:
                skipped.append(name)
        elif path.is_file():
            if not store.rebuildable(name):
                paths.append(str(path))
        else:
            missing.append(str(path))
    if skipped:
        receipt["notSnapshotted"] = list(skipped)
    findings = [{"check": i["code"], "kind": "broken", "where": ",".join(i.get("files") or []),
                 "value": i.get("evidence") or i.get("reason") or i["code"], "limit": None,
                 "medium": "screen", "at": None} for i in receipt.get("issues") or []]
    if loop.check and loop.check.get("verdict") == "missing":
        findings.append({"check": "proof-missing", "kind": "broken", "value": loop.check.get("reason"), "medium": "screen"})
    payload = {"answer": answer, "receipt": receipt.copy(), "missing": missing}
    newest = loop.versions.record(payload, paths=paths, findings=findings, verification=True)
    decision = loop.versions.stopped()
    receipt["versionRunId"] = loop.run_id
    receipt["versionHistory"] = store.history(loop.run_id)
    if decision["stop"]:
        continuation = None
    if continuation:
        # A measured correction already says exactly what to change. Keep
        # the pause decision and any actual constraints, skip an empty recap.
        pause = loop.versions.last_pause or {}
        if (pause.get("answer") == "polish_only" and not pause.get("keepList")
                and [item["check"] for item in findings] == ["output-mismatch"]):
            return continuation, receipt
        return continuation + "\n" + loop.versions.continuation(), receipt
    delivery = loop.versions.deliver("The turn ended.", on_disk=newest)
    artifacts = [a for a in store.version(loop.run_id, newest)["artifacts"] if not is_payload(a)]
    history, cards = receipt["versionHistory"], delivery["cards"]
    answer, note = turn_answer(loop, delivery, history, cut_short=getattr(loop, "cut_short", False))
    # A person can save between assessment and snapshot. Check the digests
    # already read by the two steps, without another pass over large files.
    saved = {Path(a["source"]).relative_to(loop.root).as_posix(): a["sha256"] for a in artifacts}
    saved.update({Path(p).relative_to(loop.root).as_posix(): "deleted" for p in missing})
    moved = [name for name, digest in saved.items()
             if (seen := receipt["changedFiles"].get(name)) and seen != "unreadable" and seen != digest]
    if moved:
        warning = CHANGED_AFTER_CHECK + " " + named(moved) + ". The checks above may no longer apply."
        note = "\n\n".join(filter(None, (note, warning)))
        receipt["issues"] = [*receipt.get("issues", []), {"code": "changed-after-check", "evidence": warning}]
        if receipt.get("verifiedOutcome") != "failed":
            receipt.update(verifiedOutcome="unverified", doneStatus="unverified")
    if len(history) < 3 and not store.run_state(loop.run_id)["brief"].get("done"):
        # An ordinary message: the work, and at most the one time it was sent back. There is no next round to ask about, and
        # the finish card already says what failed or was not checked.
        cards = [card for card in cards if card not in loop.versions.pause_cards]
    receipt.update(deliveryAnswer=answer, bestVersion=delivery["best"], filesVersion=newest, stopReason=delivery["why"],
                   versionHistory=history, reportCards=cards, deliveryPaths=[a["path"] for a in artifacts])
    if note:
        receipt["deliveryNote"] = note
    return None, receipt


WENT_ON_AFTER = "The work went on after this answer and ended without a new one."
EARLIER_ROUND_BETTER = "The files in the folder are from the last round of work."
CHANGED_AFTER_CHECK = "Files changed after the check."


def turn_answer(loop, delivery, history, *, cut_short=False):
    """The answer to show for a finished turn, and what the person has to know about the files in their folder.

    The files are always the newest ones. Until 25 Dec a last round that did not beat an earlier one was undone in the
    folder: its new files were deleted and its edits overwritten, with whatever the person had saved there meanwhile."""
    newest, best = delivery["version"], delivery["best"]
    current = delivery["value"]
    def answered(value):
        return str(value["answer"] or "").strip() and (value["receipt"].get("reportedOutcome") or "completed") == "completed"
    source, notes = current, []
    if cut_short or not answered(current):
        # Stopped, failed or ended without a word: the last real answer is from an earlier round.
        prior = (loop_value(loop.run_id, row["version"]) for row in reversed(history[:-1]))
        source = next(filter(answered, prior), current)
        if source is not current:
            note = WENT_ON_AFTER
            if any(issue["code"] in store.FAILED_CHECKS for issue in current["receipt"].get("issues") or []):
                note += " A check in the last round failed."
            elif current["receipt"].get("reportedOutcome") == "failed":
                note += " The last round failed."
            changed = changed_between(source, current)
            if changed:
                note += " " + named(changed) + " changed since then. These files were left as they are."
            notes.append(note)
    if best != newest:
        copies = [a for a in store.version(loop.run_id, best)["artifacts"] if not is_payload(a) and Path(a["path"]).is_file()]
        earlier = loop_value(loop.run_id, best)
        if copies and changed_between(earlier, current):
            left_out = earlier["receipt"].get("notSnapshotted") or []
            notes.append(EARLIER_ROUND_BETTER + " An earlier round checked better and nothing was put back. "
                         "You can keep working here or choose the earlier files. For comparison, they are saved in "
                         + str(Path(copies[0]["path"]).parent) + " (" + named([Path(a["source"]).relative_to(loop.root).as_posix() for a in copies]) + ")."
                         + (" Not saved there, because the name says it may hold a secret: " + named(left_out) + "." if left_out else ""))
    return source["answer"], "\n\n".join(notes)


def named(names):
    return ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")


def changed_between(old, new):
    """The files that differ between two recorded rounds, by their names in the folder."""
    before, after = old["receipt"].get("changedFiles") or {}, new["receipt"].get("changedFiles") or {}
    return sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name) and not store.rebuildable(name))


def native_round_checkpoint(loop, answer, continuation):
    """Goal/CL batches that continue also constitute versions, before the next request."""
    loop.settle()
    if not loop.ready() or loop.gate is None or not loop.touched:
        return continuation, None
    try:
        receipt = loop.gate.assess(answer, reported="completed")
        text, receipt = turn_round(loop, answer, receipt, continuation)
    except Exception:  # noqa: BLE001 - a saved copy is after-round work; the turn continues without it (18 Nov)
        return continuation, None
    return text, receipt if text is None else None


def hill_climb_record(args, result, evidence):
    """The executable hill-climb workflow carries baseline and candidate receipts."""
    if args["manual"] != "hill-climb":
        return None
    events = {e["stage"]: e.get("data", {}) for e in args["report"].get("events", [])}
    baseline = evidence.get(events.get("baseline", {}).get("receipt"), {})
    measured = evidence.get(events.get("measure", {}).get("receipt"), {})
    loop = VersionLoop("hill-climb:" + uuid.uuid4().hex, rounds=2, brief={"done": [
        {"id": "frozen", "check": "frozen", "text": "Use the identical frozen check"},
        {"id": "gain", "check": "gain", "text": "The measurement improves beyond frozen noise"}], "keep": ["Keep the frozen check"]})
    loop.record({"candidate": "baseline", "measurement": baseline}, findings=[
        {"check": "frozen", "kind": "unusual", "passed": True}])
    same = bool(baseline.get("checkHash") and baseline.get("checkHash") == measured.get("checkHash"))
    gain = same and result["accepted"] and measured["value"] > baseline["value"] + baseline.get("noise", 0)
    # A valid report may reject the candidate. A measurement inside the
    # frozen noise band fails this workflow's explicit acceptance condition.
    findings = [{"check": "frozen", "kind": "unusual" if same else "broken", "passed": same},
                {"check": "gain", "kind": "unusual", "passed": bool(gain)}]
    if not gain:
        findings.append({"check": "acceptance", "kind": "broken", "value": "No gain beyond frozen noise."})
    loop.record({"candidate": events.get("change", {}).get("candidate"), "measurement": measured}, findings=findings)
    return {"runId": loop.run_id, **loop.deliver("The measured hill-climb decision ended.")}


def delivery_text(receipt, original=""):
    """The answer as the person reads it: the chosen answer and its cards. Why the loop stopped stays in the receipt
    (stopReason); it is harness bookkeeping, and every final answer ended with it (11 Dec)."""
    if receipt.get("deliveryAnswer") is None:
        return original
    note = [receipt["deliveryNote"]] if receipt.get("deliveryNote") else []
    return "\n\n".join([receipt["deliveryAnswer"], *note, *(receipt.get("reportCards") or [])])


def publish_codex_delivery(run, receipt):
    if receipt.get("deliveryAnswer") is not None and run.stream:
        run.stream.handle("item/completed", {"item": {"id": "best-delivery:" + run.run_id, "type": "agentMessage",
            "text": delivery_text(receipt), "phase": "final_answer"}})


def publish_claude_delivery(run, message, receipt):
    if receipt.get("deliveryAnswer") is not None:
        message["result"] = delivery_text(receipt)
        run._add_item("best-delivery:" + run.run_id, "assistant", {"text": message["result"],
            "attachments": [], "messageKind": "final_answer"})


def request_stop_first(live, *, pause=False):
    """Stop continuation immediately, before lineage cleanup or provider I/O."""
    if live is None:
        return
    # Publish the reason before waking a worker waiting for admission.
    if pause and not live.terminal:
        import time
        live.data.update(paused=True, pausedAt=time.time())
    live.data["stopSource"] = "person"
    live.stop_requested = True
    adapter_runs = getattr(live.adapter, "_runs", {})
    adapter_run = adapter_runs.get(live.data["runId"])
    loop = getattr(adapter_run, "turn_loop", None)
    if loop is not None:
        loop.cancelled = True
    checker = getattr(loop, "checker", None)
    if checker is not None:
        import threading
        threading.Thread(target=checker.close, name="intent-stop-checker", daemon=True).start()


_STOP_UNPROVEN = re.compile(r"not confirm the stop|not be confirmed|unconfirmed", re.I)
# It begins as every Stop of the person does: Night Shift knows by these words not to start the task again (PERSON_STOPS).
KEPT_BACK = "Stopped by you before the agent got your message. Your message was kept."


def confirm_stop_event(broker, run, event):
    """Only a provider's terminal event clears an unconfirmed user stop."""
    if not run.stop_requested or run.data.get("stopSource") != "person" or event.get("type") != "run.state":
        return False
    if event.get("stopUnproven"):  # also a turn that failed: Neyvia lost track of it, and it may still work
        run.stop_unproven = True
        return True
    if event.get("state") not in {"interrupted", "cancelled", "completed"}:
        return False
    if event.get("state") != "completed" and _STOP_UNPROVEN.search(str(event.get("error") or "")):
        run.stop_unproven = True  # the program itself says that it could not see the stop: "Stopped" would be a guess
        return True
    stop_is_confirmed(broker, run)
    return True


def stop_is_confirmed(broker, run):
    """Nothing of this turn goes on any more: only now does the chat say that it is stopped."""
    import time
    with broker._lock:
        run.stop_unproven = False
        run.data["stopConfirmedAt"] = time.time()
        if not run.terminal or run.data["state"] == "cancelled":  # a turn that ended by itself just before keeps its own end
            run.data["error"] = stop_notice(run, bool(run.data.get("paused")), True)
    broker._persist(run)
    broker._publish_run_state(run)


def task_stop(run):
    """What a list of tasks says of a turn that the person stopped in its chat: true now and later, unlike the chat's own
    sentence, which first says that the program may still work. "" when they did not stop it."""
    return {"stop": "Stopped by you.", "pause": "Stopped by you when you paused its chat."}.get(run.get("personStop"), "")


def person_stopped_it(run):
    """How a turn that the person stopped stands at this moment, as it is saved as ended. The caller holds the broker's lock."""
    import time
    begun = run.data.get("adapterStarted", True) or run.at_work > 0 or bool(run.data.get("stopConfirmedAt"))
    if begun and not run.at_work and not run.stop_unproven and not run.data.get("stopConfirmedAt"):
        run.data["stopConfirmedAt"] = time.time()  # no program works on it, and none starts any more
    return stop_notice(run, bool(run.data.get("paused")), begun)


def stop_notice(live, pause, invoked):
    if invoked and live.data.get("stopConfirmedAt") and live.data.get("handedOver") is False:
        return KEPT_BACK  # its program had begun to start, but never got the message
    if pause:
        return ("Pause requested by you. Runtime process termination is still unconfirmed." if invoked and not live.data.get("stopConfirmedAt")
                else "Paused by you. Resume continues from here.")
    if not invoked:
        return "Stopped before the app started. Your message was kept."
    return "Stopped by you." if live.data.get("stopConfirmedAt") else "Stopped by you. Runtime process termination is still unconfirmed."


def task_round(row, status, answer):
    loop = VersionLoop("task:" + row["id"], session_id=row["session"])
    if not answer.strip():
        # A silent follow-up has no new answer. Delivering without a version
        # here would mark an older answer as handed over again.
        stop = loop.stopped()
        return {"version": None, "best": stop["version"], "why": stop["why"] or "No new reply.",
                "value": {"answer": "", "status": status}, "cards": [], "stop": stop}
    findings = [] if status == "completed" else [
        {"check": "task-result", "kind": "broken", "value": status, "medium": "screen"}]
    newest = loop.record({"answer": answer, "status": status}, findings=findings, verification=True)
    delivery = loop.deliver("The task turn ended.", on_disk=newest)
    return {**delivery, "stop": loop.stopped()}


def nightshift_run_id(task):
    """The kept rounds of one task; each time the person has it done over after its rounds ended, new ones begin."""
    return "nightshift:" + task["id"] + (f":again-{task['again']}" if task.get("again") else "")


def nightshift_rounds_ended(task):
    """Whether another run of this task would be refused: its rounds or their time are used up."""
    return bool(store.run_state(nightshift_run_id(task))["versions"]) and nightshift_loop(task).stopped()["stop"]


def nightshift_loop(task):
    return VersionLoop(nightshift_run_id(task), brief={"done": [{"id": "outcome", "text": task["prompt"],
        "check": "outcome"}], "keep": [], "bold": .5}, session_id=(task.get("resume") or {}).get("sessionId"),
        rounds=8, seconds=(task.get("limits") or {}).get("maxTaskSeconds", 1200))


def nightshift_instructions(task):
    loop = nightshift_loop(task)
    run = store.run_state(nightshift_run_id(task))
    if not run["versions"]:
        return ""
    decision = loop.stopped()
    if decision["stop"]:
        raise ValueError(decision["why"] + " Best version: " + str(decision["version"]))
    return "\n" + pause_step.instructions(run["pauses"][-1]) if run["pauses"] else ""


def nightshift_record(task, run, *, checked=None):
    loop = nightshift_loop(task)
    evidence = checked or {}
    passed = evidence.get("verified") is True
    # Replayed completion events are idempotent.
    previous = store.run_state(loop.run_id)
    def same_attempt(version_id):
        value = loop_value(loop.run_id, version_id)
        return value.get("runId") == run["runId"] and bool(value.get("evidence", {}).get("verified")) == passed
    if previous["versions"] and any(same_attempt(v) for v in previous["versions"]):
        return loop.deliver(on_disk=previous["versions"][-1])
    findings = [{"check": "outcome", "kind": "unusual" if passed else "broken", "passed": passed,
                 "value": "passed" if passed else run.get("error") or "Completion is not verified.", "medium": "screen"}]
    paths = []
    if (task.get("completionEvidence") or {}).get("type") in {"file", "receipt"}:
        from .nightshift_evidence import evidence_path
        from types import SimpleNamespace
        path = evidence_path(SimpleNamespace(root=store.runtime_root()), task, task["completionEvidence"])
        if path.is_file():
            paths.append(str(path))
    if not passed and not paths and not str(run.get("output") or "").strip():
        return None  # A capacity refusal with no artifact is not a new version.
    newest = loop.record({"runId": run["runId"], "run": run, "evidence": evidence}, paths=paths, findings=findings,
                         verification=True)
    return loop.deliver("The Night Shift attempt ended.", on_disk=newest)


def loop_value(run_id, version_id):
    entry = store.version(run_id, version_id)
    artifact = next(a for a in entry["artifacts"] if is_payload(a))
    return json.loads(Path(artifact["path"]).read_text(encoding="utf-8"))


def option_set_loop(problem, requested, rounds):
    brief = problem.get("brief") or {"done": [{"id": "option-" + str(i), "text": "Option " + str(i + 1) + " exists",
        "check": "option-" + str(i)} for i in range(requested)], "keep": [], "bold": problem.get("bold", .5)}
    return VersionLoop("options:" + uuid.uuid4().hex, brief=brief, rounds=rounds)


def option_set_record(loop, options):
    findings = [{"check": "option-" + str(i), "kind": "unusual", "passed": True,
                 "value": "present", "medium": "screen"} for i in range(len(options))]
    loop.record(options, findings=findings)
    return loop.stopped()["stop"]


def gap_loop(problem, target, rounds):
    return VersionLoop("options-gap:" + uuid.uuid4().hex, rounds=rounds, brief={"done": [
        {"id": "gap-hit", "check": "gap-hit", "text": "The requested semantic gap is filled"}],
        "keep": list((problem.get("brief") or {}).get("keep") or []), "bold": problem.get("bold", .5)})


def gap_record(loop, attempt):
    passed = attempt["check"]["hit"]
    loop.record(attempt, findings=[{"check": "gap-hit", "kind": "unusual", "passed": bool(passed),
                                  "value": attempt["check"]["distance"], "medium": "screen"}])
    return loop.best_value()

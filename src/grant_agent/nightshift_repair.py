"""Repair tasks: Night Shift workers that fix Neyvia's own source, verified by the manuals' CL contracts.

``create`` stores one dormant Night Shift task for a proof area and the contracts that must pass when it is done:
the worker (Claude Code or Codex, workspace-write) runs in a Neyvia checkout (the live tree, which Night Shift may
work on, or an isolated worktree the RSI loop prepared), its prompt carries each contract's claim and the files it
is checked at, the rules of the house (no commits, no credential files, no gate, every save loadable) and the exact
focused command the worker can run itself. Completion evidence is ``{"type": "contracts"}``, so Night Shift runs
those contracts in a disposable proof root when the harness finishes (nightshift_contracts) and the task is done
only when they pass; otherwise it needs review with the failing contract named.

Nothing runs until the owner starts the task (the board's Start, ``nightshift.start`` with approval, or
``start: true`` on the owner's own command).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .nightshift_contracts import REPO, checkout_for, contract_rows, validate

HARNESSES = {"claude-code", "codex", "neyvia", "opencode"}
RULES = (
    "Rules: work only inside this checkout. Never read credential files, ~/.codex/auth.json, .env files or the NAS "
    "runbook. No git commit, stash, reset or checkout of other people's files; never revert edits you did not make. "
    "Do not run scripts/gate.py or the updater; run only the focused contract command below. Keep every file "
    "complete and loadable at every save (another process may build this tree at any time); preserve CRLF line "
    "endings where a file has them. Never add test files: verification is the CL contract named here. "
    "Nothing may appear on the owner's screen: headless checks only."
)


def _prompt(area, rows, repo, goal=None, notes=None) -> str:
    ids = [row["id"] for row in rows]
    lines = ["You are a Night Shift repair worker in the Neyvia checkout at " + str(repo) + ".",
             "Goal: " + (goal.strip() if isinstance(goal, str) and goal.strip() else
                         "make the following CL contracts of proof area '" + area + "' pass for real, by fixing the product code they describe."),
             ""]
    for row in rows:
        lines.append("Contract " + row["id"] + " (" + str(row.get("phase") or "post") + "):")
        lines.append("  Claim: " + str(row.get("claim") or "").strip())
        checked = [str(value) for value in (row.get("checkedAt") or [])][:10]
        if checked:
            lines.append("  Checked at: " + ", ".join(checked))
        impact = [str(value) for value in (row.get("impact") or [])][:6]
        if impact:
            lines.append("  Impact: " + ", ".join(impact))
        lines.append("")
    manifest = "config/proofs/" + area + ".json"
    lines += ["Where the check lives: " + manifest + " names the proof module or runner; read it and the proof code it names "
              "to see exactly what is observed. Fix the product, not the proof, unless the proof itself is wrong and you say why.",
              "",
              "Verify yourself before you finish (focused, headless):",
              "  NEYVIA_GATE_CONTRACTS='" + json.dumps(ids) + "' python -B scripts/verify_proofs.py --root \"" + str(repo)
              + "\" --area-worker " + area + " --area-root \"" + str(repo) + "/.agent_control/proofs/repair-check\"",
              "  (create the --area-root folder first; the last stdout line is a JSON receipt whose cases must all be ok).",
              "",
              RULES,
              "",
              "When done, state in one short paragraph what was wrong, which files you changed and the contract receipt's result. "
              "Night Shift runs the same contracts again on its own: the task counts as done only when they pass."]
    if notes:
        lines += ["", "Owner's notes:"] + ["- " + str(note)[:400] for note in notes[:8]]
    return "\n".join(lines)


def task_id(area, ids) -> str:
    digest = hashlib.sha256((area + "\0" + "\0".join(sorted(ids))).encode("utf-8")).hexdigest()[:10]
    return "repair-" + area.replace(" ", "-")[:40] + "-" + digest


def task_args(args) -> dict:
    """The Night Shift task a repair request becomes (also used by the RSI loop for its isolated builds)."""
    if not isinstance(args, dict):
        raise ValueError("Arguments must be an object")
    unknown = set(args) - {"area", "contracts", "folder", "harness", "model", "effort", "permissionMode", "goal", "notes",
                           "id", "title", "limits", "start", "missionId", "needs"}
    if unknown:
        raise ValueError("Unknown repair field: " + ", ".join(sorted(unknown)))
    expected = validate({"type": "contracts", "area": args.get("area"), "contracts": args.get("contracts")}, REPO)
    folder = str(args.get("folder") or REPO)
    repo = checkout_for(folder)
    if repo != Path(folder).resolve():
        raise ValueError("A repair task's folder must be a Neyvia checkout (its scripts/verify_proofs.py is what verifies it)")
    from .chat_sharing import agent_of_model
    harness = args.get("harness") or agent_of_model(args.get("model")) or "claude-code"
    if harness not in HARNESSES:
        raise ValueError("Unknown harness")
    mode = args.get("permissionMode") or "workspace-write"
    from .neyvia_workspace_tools import harness_mode
    try:
        effective = harness_mode(harness, mode)
    except ValueError as exc:
        raise ValueError("Unsupported permission mode for " + harness) from exc
    if mode == "read-only" or effective in {"read-only", "plan", "ask", "readOnly"}:
        raise ValueError("A repair worker must be able to edit its checkout; choose workspace-write")
    rows = contract_rows(expected["area"], expected["contracts"], REPO)
    notes = args.get("notes")
    if notes is not None and (not isinstance(notes, list) or not all(isinstance(note, str) for note in notes)):
        raise ValueError("notes must be a list of strings")
    identity = str(args.get("id") or task_id(expected["area"], expected["contracts"]))
    title = str(args.get("title") or ("Repair " + expected["area"] + ": " + ", ".join(expected["contracts"][:3])
                                      + (" +%d" % (len(expected["contracts"]) - 3) if len(expected["contracts"]) > 3 else "")))[:100]
    owner = {"codex": "Codex", "claude-code": "Claude", "neyvia": "Neyvia", "opencode": "OpenCode"}[harness]
    task = {"id": identity, "title": title, "prompt": _prompt(expected["area"], rows, repo, args.get("goal"), notes),
            "folder": str(repo), "owner": owner, "harness": harness, "permissionMode": mode,
            "model": args.get("model"), "effort": args.get("effort"), "completionEvidence": expected,
            "limits": args.get("limits") or {}, "needs": args.get("needs") or []}
    if args.get("missionId"):
        task["missionId"] = str(args["missionId"])
    return task


def create(service, args, *, start=False) -> dict:
    """Store the repair task (idempotent by id); ``start`` arms it, which only the owner's own request may ask."""
    if isinstance(args, dict) and not args.get("harness") and not args.get("model"):
        from .connected_sessions.neyvia_options import task_agent
        args = {**args, "harness": task_agent(service.root)}
    task = task_args(args)
    existing = service.get(task["id"])
    if existing is None:
        stored = service.create(task)
    elif existing["status"] in {"waiting", "blocked"} and not existing.get("runId"):
        stored = existing
    else:
        stored = existing  # a finished or running repair is reported, never replaced
    result = {"ok": True, "task": stored, "repo": task["folder"], "contracts": task["completionEvidence"]["contracts"], "started": False}
    if start and stored["status"] in {"waiting", "blocked"} and not stored.get("runId"):
        service.start([stored["id"]])
        result.update(task=service.get(stored["id"]), started=True)
    return result


def request(service, body, method="POST") -> dict:
    """nightshift_repair_command: the owner's side. ``op`` list shows proof areas; create stores (and may start) a task."""
    body = body if isinstance(body, dict) else {}
    op = str(body.get("op") or "create")
    if op == "areas":
        from .nightshift_contracts import areas
        found = areas(REPO)
        return {"areas": [{"id": area, "module": row["module"], "runner": row["runner"], "contracts": len(row["contracts"])}
                          for area, row in found.items()]}
    if op == "contracts":
        from .nightshift_contracts import areas
        area = str(body.get("area") or "")
        found = areas(REPO).get(area)
        if not found:
            raise ValueError("Unknown proof area: " + area)
        return {"area": area, "contracts": [{"id": row["id"], "claim": row.get("claim"), "phase": row.get("phase")} for row in found["contracts"]]}
    if op == "create":
        args = {key: value for key, value in body.items() if key != "op"}
        start = bool(args.pop("start", False))
        return create(service, args, start=start)
    raise ValueError("Use op areas, contracts or create")

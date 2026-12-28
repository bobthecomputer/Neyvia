"""Morning card projection from persisted evidence and measured run receipts."""
from __future__ import annotations

from .nightshift_ledger import summary as ledger_summary
from .nightshift import OWNER, folder_lock_key
from .nightshift_board import all_verified, page


def summary(service, *, brief=False):
    """The unfinished tasks and the newest finished ones, each with its whole prompt and evidence: today's window opens a task
    from this answer. ``brief``: finished ones shortened, for a window that asks nightshift.task for the one it opens."""
    board = page(service, whole=not brief)
    tasks = board["tasks"]
    by_id = {task["id"]: task for task in tasks}
    projected, links = [], []
    running = [task for task in tasks if task["status"] == "running"]
    locked_folders = {folder_lock_key(task["folder"]) for task in running}
    for task in tasks:
        row = dict(task)
        if task["status"] == "waiting":
            needs = [identity for identity in task["needs"] if identity not in by_id or by_id[identity]["status"] != "done"]
            if task["owner"] == OWNER:
                row["reason"] = "Waiting on the owner"
            elif needs:
                row["reason"] = "Waiting for prerequisites: " + ", ".join(needs)
            elif not task["armed"]:
                row["reason"] = "Not started"
            else:
                row["reason"] = service.resources.wait_reason(task, running)
                if not row["reason"] and folder_lock_key(task["folder"]) in locked_folders:
                    row["reason"] = "Waits its turn: another task is working in the same folder."
        projected.append(row)
        if task.get("evidence"):
            links.append({"taskId": task["id"], **task["evidence"]})
    return {"tasks": projected,
            "counts": board["counts"], "finished": board["finished"], "earlier": board["earlier"],
            **ledger_summary(service), "waitingOnPerson": [row for row in projected if row["owner"] == OWNER and row["status"] != "done"],
            "blocked": [row for row in projected if row["status"] == "blocked"], "evidenceLinks": links,
            "needsReview": [row for row in projected if row["status"] == "needs_review"],
            "completionVerified": all_verified(service),
            "scope": "Verified saved evidence and transport-reported usage; quality and unreported token cost require review"}

"""Bounded attention facts shared by sidebar observations and Task history."""


def task_history_facts(rows):
    pending = {}
    report = None
    for index, row in enumerate(rows):
        candidate = {key: row[key] for key in ("id", "at", "kind", "title", "status") if key in row}
        candidate.update(text=row.get("text", "")[:400], offset=index)
        # A reply or answer resolves only its own question, never another open one.
        pending.pop(row.get("replyTo"), None)
        if row["kind"] == "question" or row["title"] == "Needs you":
            if row.get("answer"):
                pending.pop(row["id"], None)
            else:
                pending[row["id"]] = candidate
        if row["kind"] in ("intent", "progress", "blocker") or row.get("status") in ("failed", "passed"):
            report = candidate
    return {"firstAt": rows[0].get("at") if rows else None,
            "lastAt": rows[-1].get("at") if rows else None,
            "pending": next(iter(pending.values()), None), "pendingCount": len(pending), "report": report}

"""Earned defaults from durable, idempotent host outcomes; never an authority grant."""
from __future__ import annotations

from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import time

from .state_recovery import in_order

LEVELS = ("New", "Practised", "Reliable", "Established")
WEIGHTS = {"completed": 1, "refused": -2, "failed": -10, "rollback": -10, "correction": -5}
THRESHOLDS = (0, 5, 20, 50)


def _all_new(_, fresh):
    """Points that are missing could be the ones that took trust away, so every agent starts at the lowest level."""
    with closing(sqlite3.connect(fresh)) as db:
        db.execute("DROP TABLE IF EXISTS outcomes")
        db.commit()


@in_order(lambda root: (Path(root) / ".agent_control" / "agent_maturity.sqlite3", root),
          "The record of how reliable each agent has been was damaged, so every agent starts again as new.", fill=_all_new)
@contextmanager
def _connect(root):
    path = Path(root) / ".agent_control" / "agent_maturity.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS outcomes (subject TEXT, event TEXT, kind TEXT, reason TEXT, at REAL, "
               "points INTEGER, level INTEGER, previous INTEGER, PRIMARY KEY(subject,event))")
    try:
        with db:
            yield db
    finally:
        db.close()


def record(root, subject, event, kind, reason):
    """Only host code / authenticated owner reports call this, never model arguments."""
    if kind not in WEIGHTS or not all(isinstance(v, str) and 0 < len(v) <= 2000 for v in (subject, event, reason)):
        raise ValueError("A measured outcome needs an identity, unique source and reason")
    with _connect(root) as db:
        db.execute("BEGIN IMMEDIATE")
        prior_event = db.execute("SELECT * FROM outcomes WHERE subject=? AND event=?", (subject, event)).fetchone()
        if prior_event:
            if prior_event["kind"] != kind or prior_event["reason"] != reason:
                raise ValueError("Outcome identity already records different evidence")
            return dict(prior_event)
        prior = db.execute("SELECT * FROM outcomes WHERE subject=? ORDER BY rowid DESC LIMIT 1", (subject,)).fetchone()
        points = max(0, (prior["points"] if prior else 0) + WEIGHTS[kind])
        previous = prior["level"] if prior else 0
        level = max(i for i, threshold in enumerate(THRESHOLDS) if points >= threshold)
        # A regression always demotes at least one level, including a high-score agent.
        if kind != "completed":
            level = min(level, max(0, previous - 1))
            points = min(points, THRESHOLDS[level + 1] - 1) if level < 3 else points
        db.execute("INSERT INTO outcomes VALUES (?,?,?,?,?,?,?,?)",
                   (subject, event, kind, reason, time.time(), points, level, previous))
        return dict(db.execute("SELECT * FROM outcomes WHERE subject=? AND event=?", (subject, event)).fetchone())


def status(root, subject=None):
    with _connect(root) as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM outcomes " + ("WHERE subject=? " if subject else "") +
                                           "ORDER BY rowid", (subject,) if subject else ())]
    agents = {}
    for row in rows:
        agent = agents.setdefault(row["subject"], {"subject": row["subject"], "counts": {k: 0 for k in WEIGHTS}})
        agent["counts"][row["kind"]] += 1
        agent.update(level=row["level"], label=LEVELS[row["level"]], points=row["points"], reason=row["reason"])
    if subject and subject not in agents:
        agents[subject] = {"subject": subject, "level": 0, "label": LEVELS[0], "points": 0,
                           "counts": {k: 0 for k in WEIGHTS}, "reason": "No measured tasks yet"}
    return {"agents": list(agents.values()), "history": rows[-200:], "thresholds": list(THRESHOLDS), "weights": WEIGHTS}


def defaults(root, subject, project, model=None):
    level = status(root, subject)["agents"][0]["level"]
    if model:
        level = min(level, status(root, "model:" + model)["agents"][0]["level"])
    return {"folders": [str(Path(project).resolve())], "commands": [],
            "network": ["localhost", "127.0.0.1", "::1"] if level >= 2 else [],
            "apps": [], "tools": ["workspace.read", "workspace.search"] +
            (["workspace.write", "workspace.patch", "workspace.edit"] if level >= 1 else []) +
            (["web.fetch"] if level >= 2 else []),
            "durationMinutes": (5, 15, 30, 60)[level]}


def observe_run(root, run):
    """Persisted terminal runs are tasks; repeated polling/recovery cannot earn points twice."""
    kind = {"completed": "completed", "failed": "failed"}.get(run.get("state"))
    if run.get("state") not in {"completed", "failed", "cancelled", "interrupted"} or run.get("delivery") or not run.get("runId"):
        return
    from .permission_scopes import subject_key
    subjects = ["agent:" + subject_key(str(run.get("sessionId") or run["runId"]))]
    if run.get("model"):
        subjects.append("model:" + str(run.get("model")))
    if kind:
        for subject in subjects:
            record(root, subject, "run:" + run["runId"], kind,
                   "Task " + run["runId"] + " " + run["state"])
    feedback = None
    if (Path(root) / ".neyvia" / "task-feedback.sqlite3").exists():
        from .task_feedback import FeedbackStore
        feedback = FeedbackStore(root).get(run["runId"])
    if feedback and feedback.get("verdict") in {"not_quite", "wrong"}:
        for subject in subjects:
            record(root, subject, "feedback:" + str(feedback["id"]), "correction",
                   "Owner corrected task " + run["runId"] + ": " + str(feedback.get("reason") or feedback["verdict"])[:1000])


def record_refusal(root, run, identity, reason):
    from .permission_scopes import subject_key
    subjects = ["agent:" + subject_key(str(run.get("sessionId") or run["runId"]))]
    if run.get("model"):
        subjects.append("model:" + str(run["model"]))
    for subject in subjects:
        record(root, subject, "refusal:" + str(run["runId"]) + ":" + identity, "refused", reason)

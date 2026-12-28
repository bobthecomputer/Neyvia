"""One piece of prove work: the project, its change, a check, and the copies it runs in, cleaned up whatever happens."""
from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field

from .change import Change, Unit, read_change
from .checks import Check, Runner
from .copies import Copies, Project


@dataclass
class Session:
    project: Project
    change: Change
    check: Check
    runner: Runner
    began: float
    noticed: list[Unit] = field(default_factory=list)  # the pieces bite saw the check need

    def finish(self, **result) -> dict:
        if said := self.runner.reached():
            result["notes"] = [*(result.get("notes") or []), *said]
        return {"ok": True, **result, "check": self.check.command,
                "cost": {"seconds": round(time.perf_counter() - self.began, 1), **self.runner.cost()}}


@contextmanager
def session(folder, command: str, *, cwd: str = "", shell: str = "auto", since: str = "", paths=None, limit_s: float | None = None,
            seconds: float | None = None, before=None, cancelled=None, unasked: bool = False):
    began = time.perf_counter()
    project = Project(folder)
    check = Check.read(project, command, cwd=cwd, shell=shell, limit_s=limit_s)
    change = read_change(project, since=since, paths=paths, command=check.command, before=before)
    with Copies(project, near=[*change.paths(), *([check.folder + "/"] if check.folder else [])], hint=check.command) as copies:
        yield Session(project, change, check, Runner(project, check, change.paths(), copies, seconds=seconds, cancelled=cancelled, unasked=unasked), began)

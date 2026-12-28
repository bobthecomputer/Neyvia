"""Merge desk: when a plan's workers finish, bring their folders together, check the result, offer one change.

Each writing worker works in its own Git folder on its own branch (chat_work_team.folder). When every worker
has ended, the desk:
1. commits what each finished worker left in its folder (workers are told not to commit);
2. merges the workers' branches one by one into a desk folder started from the same commit;
3. resolves an easy conflict by itself: both sides made the same change, the sides differ only in spacing, or
   both only added lines at the same place of an existing file (it keeps both, first worker first);
4. stops on a real conflict and says plainly what to choose: keep the first worker's version, keep the second
   one's, or leave the second worker's work out;
5. runs the fast checks: verify2's change-check runner when the project has it (scripts/change_check.py),
   else the project's own commands in .neyvia/checks.json, plus a syntax check of every changed file;
6. shows one result. Accept applies it to the project as one commit; Reject leaves the project untouched.
Off: NEYVIA_CHAT_WORK_DESK=0 (worker branches stay as they are; nothing is merged).
"""
from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import git_look
from .chat_work_team import on
from .project_commands import WAITING, approved, refusal, saved

AUTHOR = ["-c", "user.name=Neyvia worker", "-c", "user.email=worker@neyvia.local"]
_running: set[str] = set()
_again: set[str] = set()  # asked for while it was running: it goes round once more
_guard = threading.Lock()
WORKING = ("merging", "checking")
TAKE_UPS = 3  # how often a desk that ended with Neyvia goes on by itself: a check that takes Neyvia down must not do so forever
_LOCK_SECONDS = 30  # a Git program that Neyvia left behind has let go of its lock by then


def _git(folder, *args, check=True, timeout=120, given=None):
    result = git_look.either(folder, *AUTHOR, *args, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=timeout, input=given)
    if check and result.returncode:
        raise ValueError(result.stderr.strip() or result.stdout.strip() or "Git command failed")
    return result


def _names(folder, *args) -> list[str]:
    """Rows of a Git command run with -z. Without -z Git writes an accented file name quoted and escaped."""
    return [name for name in _git(folder, *args).stdout.split("\0") if name]


# Options for commits in Neyvia's own worker and desk folders: the project's hooks and commit signing stay out. Those
# folders have no node_modules and their author has no key, so a lint hook or a signer could only fail there. Both still
# apply to the one commit that Accept makes in the project.
OWN_COMMIT = ["-c", "core.hooksPath=" + os.devnull, "-c", "commit.gpgSign=false"]


def writers(row) -> list[dict]:
    return [w for w in sorted(row["workers"], key=lambda w: int(w["id"])) if w.get("branch")]


def _title(row, worker) -> str:
    from .orchestration_planner import contract
    try:
        return contract(worker, row["cwd"])["title"] or "worker " + worker["id"]
    except ValueError:
        return "worker " + worker["id"]


def wanted(row) -> bool:
    """A plan whose workers had their own folders, with at least one writer, all ended."""
    ended = {"completed", "failed", "cancelled", "interrupted"}
    return bool(row.get("team")) and bool(writers(row)) and all(w["status"] in ended for w in row["workers"])


def start(work, row) -> None:
    """Queue the desk for a finished plan (once) and prepare it in the background."""
    if not on("NEYVIA_CHAT_WORK_DESK"):
        row["desk"] = {"status": "off", "message": "The merge desk is switched off. Each worker's changes stay on its own branch: "
                       + ", ".join(w["branch"] for w in writers(row))}
        return
    if row.get("desk") and row["desk"].get("status") not in {None, "failed"}:
        if left_behind(row):
            row["desk"]["owner"] = _this_process()
            launch(work, row["id"])
        return
    row["desk"] = {"status": "merging", "message": "Bringing the workers' changes together…", "startedAt": time.time(),
                   "merged": [], "skipped": [], "easy": [], "decisions": {}, "owner": _this_process()}
    launch(work, row["id"])


def _this_process() -> dict:
    from .chat_run_control import process_started_at
    return {"pid": os.getpid(), "startedAt": process_started_at(os.getpid())}


def left_behind(row) -> bool:
    """The saved desk says it works, but the Neyvia that worked on it has ended (it was closed, updated or crashed)."""
    from .chat_run_control import process_replaced, process_started_at
    desk = row.get("desk") or {}
    if desk.get("status") not in WORKING:
        return False
    with _guard:
        if row["id"] in _running:
            return False
    owner = desk.get("owner") or {}  # a desk of an earlier version names none; that version is not running any more
    return (owner.get("pid") in (None, os.getpid()) or process_started_at(owner["pid"]) is None
            or process_replaced(owner["pid"], owner.get("startedAt")) is True)


def take_up(work, identity) -> None:
    """Go on with a desk that ended with Neyvia, from the workers it had already merged."""
    with work.lock:
        row = work.load(identity)
        if not left_behind(row):
            return
        desk = row["desk"]
        _end_check(desk.get("owner"))
        desk.update(owner=_this_process(), takenUp=desk.get("takenUp", 0) + 1)
        again = desk["takenUp"] <= TAKE_UPS
        if not again:
            desk.update(status="failed", message="Neyvia ended " + str(desk["takenUp"]) + " times while it prepared this change, so it "
                        "stopped trying by itself. Nothing was applied to your project. Prepare it again, or reject it.")
        work.save(row)
        if again:
            launch(work, identity)


def _end_check(owner) -> None:
    """A check goes on without the Neyvia that started it, and would run beside the next one."""
    from .chat_run_control import _stop_orphaned_runtime_processes
    if check := (owner or {}).get("check"):
        _stop_orphaned_runtime_processes({"runtimeProcesses": [{"processId": check["pid"], "processStartedAt": check["startedAt"]}]})


def set_aside(row) -> None:
    """Work that was already accepted was sent back: what the desk made of it is not the plan's change any more. The desk
    opens again when every hand-in is accepted; a change that is already in the project stays."""
    if (row.get("desk") or {}).get("status") not in {None, "off", "accepted", "rejected"}:
        row.pop("desk")


class _SetAside(Exception):
    """The plan went on without the desk that this thread works for."""


def launch(work, identity) -> None:
    with _guard:
        if identity in _running:
            _again.add(identity)
            return
        _running.add(identity)
    threading.Thread(target=_prepare_safely, args=(work, identity), name="merge-desk-" + identity[:8], daemon=True).start()


def resume(work) -> None:
    """Go on with the desks that were at work when Neyvia closed: such a plan can be neither accepted nor rejected. A change
    that was half in the project then is taken out again, or is in."""
    from .chat_work import LOG
    with work.bus.connect() as db:
        stopped = [json.loads(row[0])["id"] for row in db.execute(
            "SELECT value FROM state WHERE key LIKE 'chat-work:%' AND (json_extract(value,'$.desk.status') IN ('merging','checking')"
            " OR json_extract(value,'$.desk.applying') IS NOT NULL)")]
    for identity in stopped:
        try:
            with work.lock:
                row = work.load(identity)
                if (row.get("desk") or {}).get("applying"):
                    _after_cut_off(work, row)
                    continue
            take_up(work, identity)
        except Exception:  # noqa: BLE001 - one plan never keeps the others waiting
            LOG.exception("The merge desk of plan %s could not go on", identity)


def _prepare_safely(work, identity):
    more = True
    while more:
        more, began = False, None
        try:
            with work.lock:
                began = (work.load(identity).get("desk") or {}).get("startedAt")
            prepare(work, identity)
        except _SetAside:
            pass
        except Exception as exc:  # noqa: BLE001 - the desk says what failed; nothing is applied
            with work.lock:
                row = work.load(identity)
                if (row.get("desk") or {}).get("startedAt") == began:
                    row["desk"] = {**(row.get("desk") or {}), "status": "failed",
                                   "message": "The merge desk stopped: " + str(exc)[:400] + ". Nothing was applied to your project."}
                    work.save(row)
        finally:
            with _guard:
                more = identity in _again
                _again.discard(identity)
                if not more:
                    _running.discard(identity)


def _check_again(work, row) -> None:
    """Run the checks of a ready change once more; what was merged stays as it is."""
    row["desk"].update(status="checking", message="Running the fast checks…", owner=_this_process(), takenUp=0)
    work.save(row)
    launch(work, row["id"])


def _allowed_now(work, row) -> bool:
    """Whether a check that did not run has the person's yes by now."""
    return any(c.get("notRun") and c.get("command") and approved(work.service, row["team"]["repo"], c["command"]) for c in row["desk"].get("checks", []))


def answered(service) -> None:
    """The person said yes to a project's own command: the plans whose result waits for it run their checks now."""
    from .chat_work import LOG, service_for

    def look():
        try:
            with service.bus.connect() as db:
                waiting = [json.loads(row[0])["id"] for row in db.execute(
                    "SELECT value FROM state WHERE key LIKE 'chat-work:%' AND json_extract(value,'$.desk.status')='ready'")]
            work = service_for(service) if waiting else None
            for identity in waiting:
                with work.lock:
                    row = work.load(identity)
                    if (row.get("desk") or {}).get("status") == "ready" and _allowed_now(work, row):
                        _check_again(work, row)
        except Exception:  # noqa: BLE001 - the yes itself is saved, and "prepare" runs the checks as well
            LOG.exception("The checks of a waiting plan did not start after an approval")
    # Not in the click itself: a plan that is busy starting workers would keep the button waiting.
    threading.Thread(target=look, name="merge-desk-answer", daemon=True).start()


def _commit_worker(row, worker) -> str:
    """Commit what a finished worker left in its folder; returns 'changes', 'none' or why it is left out."""
    from .neyvia_parallel_git import Astray, follow_head
    folder, branch, since = Path(worker["folder"]), worker.get("branch"), row["team"]["commit"]
    if not folder.exists():
        found = _git(row["team"]["repo"], "rev-list", "--count", since + "..refs/heads/" + branch, check=False)
        return "changes" if found.returncode == 0 and int(found.stdout.strip() or 0) else "its folder is missing"
    _unlock(folder)
    if left := git_look.unsettled(folder):
        return "it stopped in the middle of a merge, and " + ", ".join(left[:6]) + (" still holds" if len(left) == 1 else " still hold") + " both versions"
    # Naming ignored paths in an exclude pathspec makes git refuse the add (2 Nov), so stage all and unstage the guard files.
    _git(folder, "add", "-A", "--", ".")
    _git(folder, "reset", "-q", "HEAD", "--", ".claude/settings.local.json", ".agent_control", ".neyvia")  # a tracked one keeps its own version
    if _git(folder, "diff", "--cached", "--quiet", check=False).returncode:
        title = _title(row, worker)
        _git(folder, *OWN_COMMIT, "commit", "-q", "-m", "Worker " + worker["id"] + ": " + title)
    try:  # it is the worker's own branch that is merged and kept, wherever the worker committed
        tip = follow_head(folder, branch, since) if branch else "HEAD"
    except Astray as why:
        return "its commits do not follow each other. " + str(why).rstrip(".")
    return "changes" if int(_git(folder, "rev-list", "--count", since + ".." + tip).stdout.strip() or 0) else "none"


def _marker(contents) -> int:
    """A conflict marker longer than any run of these characters in the file, so a ===== underline is never read as one."""
    return max([7] + [len(run) for content in contents for run in re.findall(rb"<+|\|+|=+|>+", content)]) + 1


def _hunks(merged: bytes, mark: int):
    """Split a diff3 merge-file result into plain lines and conflict hunks (ours, base, theirs)."""
    out, state, ours, base, theirs = [], None, [], [], []
    for line in merged.splitlines(keepends=True):
        if line.startswith(b"<" * mark + b" "):
            state, ours, base, theirs = "ours", [], [], []
        elif line.startswith(b"|" * mark + b" ") and state == "ours":
            state = "base"
        elif line.startswith(b"=" * mark) and state == "base":
            state = "theirs"
        elif line.startswith(b">" * mark + b" ") and state == "theirs":
            out.append((ours, base, theirs))
            state = None
        elif state == "ours":
            ours.append(line)
        elif state == "base":
            base.append(line)
        elif state == "theirs":
            theirs.append(line)
        else:
            out.append(line)
    return out


def _squash(lines):
    return b"".join(b"".join(line.split()) for line in lines)


# One whole import statement at the left margin (not the first line of a longer one).
_IMPORT = re.compile(rb"(?:(?:import|use|using|#\s*include)\s+[^\s(]|from\s+\S+\s+import\s|(?:const|let|var)\s.*\brequire\().*[^\s({,\\]\s*$")
# A heading, a [section], a key that opens a block, or a blank line between them.
_OPENING = re.compile(rb"\s*$|#{1,6} |\[[^\]]+\]\s*$|\s*(?!(?:try|else|finally|default)\b)[\w.-]+:\s*$")


def _both(ours, theirs):
    """Both additions, first worker first. Every line stays, because a line left out can be the body or the decorator of
    the second worker's function. Only two things are written once: an import at the top of both, and a shared opening
    such as a heading, when the rest has no line in common."""
    def imports(lines):
        return list(itertools.takewhile(lambda line: not line.strip() or _IMPORT.match(line), lines))
    known, top = {line for line in imports(ours) if line.strip()}, imports(theirs)
    theirs = [line for line in top if line not in known] + theirs[len(top):]
    shared = 0
    while shared < min(len(ours), len(theirs)) and ours[shared] == theirs[shared] and _OPENING.match(ours[shared]):
        shared += 1
    text = {line for line in ours[shared:] if line.strip()}
    once = any(line.strip() for line in ours[:shared]) and not any(line in text for line in theirs[shared:])
    return ours + (theirs[shared:] if once else theirs)


def _stage(folder, number, name) -> bytes | None:
    """One side of a conflict exactly as Git holds it; None when that side has no such file."""
    shown = git_look.run(folder, "show", ":" + number + ":" + name, capture_output=True, timeout=120)
    return None if shown.returncode else shown.stdout


def _mergeable(content: bytes) -> bool:
    """Plain UTF-8 text. A picture, a document or a file in an older encoding is never merged line by line."""
    try:
        return "\0" not in content.decode("utf-8")
    except UnicodeDecodeError:
        return False


def easy_resolve(folder, name, choice=None):
    """(content, how) for an easy conflict in ``name``, or (None, why) for a real one. With the person's ``choice``
    ("first"/"second") only the hunks that really clash take that side; easy hunks are still settled by themselves
    (a global "-X ours" once dropped the second worker's added CHANGES.md line, 2 Nov). Content stays bytes from end to
    end, so accents and Windows line endings come out as they went in."""
    stages = {n: _stage(folder, n, name) for n in ("1", "2", "3")}
    if stages["2"] is None or stages["3"] is None:
        return None, "one worker deleted it and another changed it"
    if "120000" in {row.split(" ")[0] for row in _names(folder, "--literal-pathspecs", "ls-files", "-s", "-z", "--", name)}:
        return None, "both workers changed this link"
    if stages["2"] == stages["3"]:
        return stages["2"], "both workers made the same change"
    if stages["1"] is None:
        return None, "both workers created it with different contents"
    if not all(map(_mergeable, stages.values())):
        return None, "both workers changed it, and this kind of file cannot be merged line by line"
    mark = _marker(stages.values())
    with tempfile.TemporaryDirectory(prefix="neyvia-desk-") as temp:
        paths = []
        for label, n in (("ours", "2"), ("base", "1"), ("theirs", "3")):
            path = Path(temp) / label
            path.write_bytes(stages[n])
            paths.append(str(path))
        merged = subprocess.run(["git", "merge-file", "-p", "--diff3", "--marker-size=" + str(mark),
                                 "-L", "first", "-L", "base", "-L", "second", *paths], capture_output=True, timeout=60)
    if not 0 <= merged.returncode < 128:  # up to 127 it counts the conflicts; above that Git could not merge at all
        return None, "both workers changed it, and Git could not merge it line by line"
    result, hows = [], set()
    for part in _hunks(merged.stdout, mark):
        if isinstance(part, bytes):
            result.append(part)
            continue
        ours, base, theirs = part
        if ours == theirs:
            result.extend(ours); hows.add("the same change on both sides")
        elif _squash(ours) == _squash(theirs):
            result.extend(ours); hows.add("only spacing differed")
        elif not base:
            result.extend(_both(ours, theirs)); hows.add("both added lines at the same place; kept both")
        elif choice in {"first", "second"}:
            result.extend(ours if choice == "first" else theirs)
            hows.add("you chose the " + ("first" if choice == "first" else "second") + " version where they clashed")
        else:
            return None, "both workers changed the same lines differently"
    return b"".join(result), "; ".join(sorted(hows)) or "merged"


def _excerpt(folder, name):
    raw = {label: _stage(folder, n, name) for label, n in (("first", "2"), ("second", "3"), ("base", "1"))}
    if not all(_mergeable(content) for content in raw.values() if content is not None):
        return {label: "Deleted" if raw[label] is None else "Not shown as text (" + format(len(raw[label]), ",") + " bytes)"
                for label in ("first", "second")}
    text = {label: (content or b"").decode("utf-8") for label, content in raw.items()}
    # Show only the clashing region: the first differing line of each side, a few lines around it.
    import difflib
    out = {}
    for label in ("first", "second"):
        lines = text[label][-1500:].splitlines()
        diff = [l for l in difflib.unified_diff(text["base"].splitlines(), lines, lineterm="", n=1) if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]
        out[label] = "\n".join(diff[:12])
    return out


def _unlock(folder) -> None:
    """Remove the lock of a Git program that ended with Neyvia. Every later Git call in this folder would fail on it."""
    if not (Path(folder) / ".git").is_file():
        return  # not a folder of a plan: Git would answer for the project around it
    named = _git(folder, "rev-parse", "--git-path", "index.lock", check=False)
    if named.returncode or not named.stdout.strip():
        return
    lock, deadline = Path(folder) / named.stdout.strip(), time.monotonic() + _LOCK_SECONDS
    try:
        while time.time() - lock.stat().st_mtime < _LOCK_SECONDS and time.monotonic() < deadline:
            time.sleep(0.5)  # that program may still be at it
        lock.unlink()
    except FileNotFoundError:
        pass


def _clear_folder(folder, commit, branch, *, keep) -> bool:
    """The desk's own folder without a merge that was cut off: at its last finished merge (``keep``) or where the workers
    began. False when there is no whole folder yet."""
    if not (folder / ".git").is_file() or _git(folder, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode:
        return False
    _unlock(folder)
    _git(folder, "worktree", "unlock", str(folder), check=False)  # Git keeps a folder locked until it is whole
    if _git(folder, "reset", "-q", "--hard", check=False).returncode or not keep and _git(
            folder, *OWN_COMMIT, "checkout", "-q", "--force", "-B", branch, commit, check=False).returncode:
        return False
    _git(folder, "clean", "-q", "-f", "-d", check=False)  # new files of the cut-off merge: Git would not write over them
    return True


def _follow_project(work, row) -> None:
    """The project was renamed or moved, and the workers' folders inside it with it."""
    from .neyvia_parallel_git import moved_to
    team = row.get("team") or {}
    if not team.get("container") or Path(team["container"]).is_dir():
        return
    before, place = team["repo"], moved_to(work.bus.root, team["repo"], team["run"]) if hasattr(work, "bus") else None
    if not place:
        return
    for holder, key in [(team, "container"), *((worker, "folder") for worker in row["workers"] if worker.get("folder")), (row, "cwd")]:
        if Path(holder[key]).is_relative_to(before):
            holder[key] = str(place / Path(holder[key]).relative_to(before))
    team["repo"] = str(place)
    work.save(row)


def prepare(work, identity):
    with work.lock:
        row = work.load(identity)
        _follow_project(work, row)
        desk = dict(row.get("desk") or {})
        team = row["team"]
    if desk.get("status") not in WORKING:
        raise _SetAside  # sent back or rejected before this thread began
    repo, container = Path(team["repo"]), Path(team["container"])
    folder = container / "desk"
    result_branch = "chat-work/" + row["id"][:10] + "/result"
    if not _clear_folder(folder, team["commit"], result_branch, keep=bool(desk["merged"])):
        from .neyvia_parallel_git import add_worktree, forget_worktree, remove_worktree
        if folder.exists():  # only half made when Neyvia ended
            _git(repo, "worktree", "unlock", str(folder), check=False)
            remove_worktree(repo, team["run"], str(folder), uninitialized=True)
        else:
            forget_worktree(repo, folder)
        add_worktree(repo, folder, team["commit"], "-B", result_branch)
        desk.update(merged=[], skipped=[], easy=[], steps=[])
        desk.pop("commit", None)
    elif desk.get("commit"):  # only its checks run again: on the merged files, not on what an Accept or a check left here
        _git(folder, *OWN_COMMIT, "checkout", "-q", "--force", "-B", result_branch, desk["commit"])
    steps = list(desk.get("steps") or [])
    for worker in writers(row):
        wid = worker["id"]
        if wid in desk["merged"] or wid in desk["skipped"]:
            continue
        title = _title(row, worker)
        if worker["status"] != "completed":
            desk["skipped"].append(wid)
            steps.append({"worker": wid, "title": title, "result": "left out: it " + {"failed": "failed", "cancelled": "was stopped",
                          "interrupted": "was interrupted"}.get(worker["status"], "did not finish")})
            continue
        state = _commit_worker(row, worker)
        if state != "changes":
            desk["skipped"].append(wid)
            steps.append({"worker": wid, "title": title, "result": "no changes" if state == "none" else "left out: " + state})
            continue
        decision = desk["decisions"].get(wid)
        if decision == "skip":
            desk["skipped"].append(wid)
            steps.append({"worker": wid, "title": title, "result": "left out, as you chose"})
            continue
        # What is shown to the person: a no is for this commit, not for what the worker's chat adds to the branch later.
        shown = desk.setdefault("tips", {})[wid] = _git(folder, "rev-parse", "--verify", "refs/heads/" + worker["branch"]).stdout.strip()
        merged = _git(folder, *OWN_COMMIT, "merge", "--no-ff", "--no-edit", "-m", "Merge worker " + wid + ": " + title, shown, check=False)
        if merged.returncode:
            files = _names(folder, "diff", "--name-only", "--diff-filter=U", "-z")
            if not files:
                _git(folder, "merge", "--abort", check=False)
                raise ValueError("Git could not merge worker " + wid + ": " + (merged.stderr or merged.stdout)[:300])
            easy, hard = [], []
            for name in files:
                content, how = easy_resolve(folder, name)
                chosen = content is None and decision in {"first", "second"}
                if chosen:
                    content, how = easy_resolve(folder, name, decision)
                    if content is None:  # a deleted, twice-created or non-text file takes the chosen side whole
                        stage = "2" if decision == "first" else "3"
                        if _stage(folder, stage, name) is None:
                            _git(folder, "--literal-pathspecs", "rm", "-q", "--", name)
                        else:
                            _git(folder, "--literal-pathspecs", "checkout", "--ours" if decision == "first" else "--theirs", "--", name)
                            _git(folder, "--literal-pathspecs", "add", "--", name)
                        easy.append({"file": name, "how": "you chose " + ("the first version" if decision == "first" else "worker " + wid + "'s"), "worker": wid, "chosen": True})
                        continue
                if content is None:
                    hard.append({"file": name, "why": how, "sides": _excerpt(folder, name)})
                    continue
                (folder / name).write_bytes(content)
                _git(folder, "--literal-pathspecs", "add", "--", name)  # "[id].js" is a name here, not a pattern
                easy.append({"file": name, "how": how, "worker": wid, **({"chosen": True} if chosen else {})})
            if hard:
                _git(folder, "merge", "--abort", check=False)
                earlier = [w for w in writers(row) if w["id"] in desk["merged"]]
                touching = []
                for w in earlier:
                    changed = _names(folder, "diff", "--name-only", "-z", team["commit"], w["branch"])
                    if any(h["file"] in changed for h in hard):
                        touching.append(w)
                first = touching[0] if touching else (earlier[0] if earlier else None)
                first_name = ("Worker " + first["id"] + " (" + _title(row, first) + ")") if first else "The earlier workers"
                first_short = ("worker " + first["id"] + "'s") if first else "the earlier version"
                desk.update(status="conflict", steps=steps, conflict={
                    "worker": wid, "title": title, "first": first["id"] if first else None, "files": hard,
                    "question": first_name + " and worker " + wid + " (" + title + ") both changed " +
                                ", ".join(h["file"] for h in hard) + " in different ways. Where they clash, keep " +
                                first_short + " version, keep worker " + wid + "'s, or leave worker " + wid + "'s work out?",
                    "easy": easy},
                            message="The desk stopped on a real conflict. Choose below; nothing has been applied." +
                                    (" Settled by itself: " + "; ".join(e["file"] + " (" + e["how"] + ")" for e in easy) + "." if easy else ""))
                return _save(work, identity, desk, notice="The merge desk needs a choice: " + desk["conflict"]["question"])
            _git(folder, *OWN_COMMIT, "commit", "--no-edit", "-q")
            desk["easy"].extend(easy)
            steps.append({"worker": wid, "title": title, "result": "merged; resolved: " +
                          "; ".join(e["file"] + " (" + e["how"] + ")" for e in easy)})
        else:
            steps.append({"worker": wid, "title": title, "result": "merged" + (" (you chose: keep " +
                          ("the first version" if decision == "first" else "worker " + wid + "'s version") + ")" if decision else "")})
        desk["merged"].append(wid)
        desk.pop("conflict", None)
        desk.update(steps=steps, message="Merged worker " + wid + "…")
        _save(work, identity, desk)
    head = _git(folder, "rev-parse", "HEAD").stdout.strip()
    changed = _names(folder, "diff", "--name-only", "-z", team["commit"], head)
    stat = _git(folder, "diff", "--shortstat", team["commit"], head).stdout.strip()
    if not changed:
        unfinished = [s["worker"] for s in steps if s["result"].startswith("left out")]
        desk.update(status="nothing", steps=steps, commit=head, files=[], checks=[],
                    message="The workers made no changes to merge. Nothing to accept." +
                            (" What worker " + " and ".join(unfinished) + " wrote before it ended is not merged; it is in " + str(container) +
                             ". Reject clears the folders away and keeps it on a branch." if unfinished else "") + _own_new_commits(row))
        return _save(work, identity, desk, notice="The workers finished without file changes; there is nothing to accept.")
    desk.update(status="checking", steps=steps, message="Running the fast checks…")
    _save(work, identity, desk)
    checks = run_checks(folder, team["commit"], head, changed, allowed=lambda command: refusal(work.service, repo, command),
                        started=lambda process: _checking(work, identity, desk, process))
    passed = all(c["ok"] for c in checks)
    waiting = sum(bool(c.get("notRun")) for c in checks)
    resolved = sum(not e.get("chosen") for e in desk["easy"])
    line = (str(len(desk["merged"])) + (" worker" if len(desk["merged"]) == 1 else " workers") + " merged" +
            (", " + str(resolved) + " easy conflict" + ("s" if resolved != 1 else "") + " resolved" if resolved else "") +
            (", " + str(len(desk["skipped"])) + " left out" if desk["skipped"] else "") + ". " +
            ("Checks passed (" + str(len(checks)) + ")." if passed else
             ", ".join(filter(None, [
                 str(failed) + " of " + str(len(checks)) + " checks failed" if (failed := sum(not c["ok"] for c in checks) - waiting) else "",
                 str(waiting) + (" check was" if waiting == 1 else " checks were") + " not run" if waiting else ""])) + "."))
    desk.update(status="ready", commit=head, files=changed, stat=stat, checks=checks, passed=passed, line=line,
                branch=result_branch, message=line + " Accept applies it to your project as one change.")
    _save(work, identity, desk, notice="One change is ready to accept: " + line)
    with work.lock:  # a yes that came while the checks ran
        row = work.load(identity)
        if (row.get("desk") or {}).get("status") == "ready" and _allowed_now(work, row):
            _check_again(work, row)
    return desk


def _own_new_commits(row) -> str:
    """Said when no worker handed anything in: one may have committed in the project itself instead of in its own folder."""
    since = _git(row["team"]["repo"], "rev-list", "--count", row["team"]["commit"] + "..HEAD", check=False)
    count = int(since.stdout.strip() or 0) if since.returncode == 0 else 0
    return (" Your project itself got " + ("a new commit" if count == 1 else str(count) + " new commits") + " since the workers began. If you "
            "did not make " + ("it" if count == 1 else "them") + ", a worker wrote there instead of in its own folder.") if count else ""


def _checking(work, identity, desk, process) -> None:
    """Note the check that runs now, for the next Neyvia in case this one ends."""
    from .chat_run_control import process_started_at
    desk["owner"] = {**_this_process(), "check": {"pid": process.pid, "startedAt": process_started_at(process.pid)}}
    _save(work, identity, desk)


def _save(work, identity, desk, *, notice=None):
    with work.lock:
        row = work.load(identity)
        if (row.get("desk") or {}).get("startedAt") != desk.get("startedAt"):
            raise _SetAside
        row["desk"] = desk
        work.save(row)
    if notice:
        try:
            work.notice(row, notice)
        except Exception:  # noqa: BLE001 - the card shows the desk either way
            pass
    return desk


def _run(command, cwd, timeout=300, keep=2000, started=None):
    from .subprocess_utils import capture_bounded_process  # a check that hangs is stopped with everything it started
    from .worker_wall import strip_live
    began = time.perf_counter()
    try:
        done = capture_bounded_process(command, cwd=cwd, env=strip_live(site="merge-desk-check", log=False, credentials=True), input_text=None,
                                       timeout=timeout, shell=isinstance(command, str), started=started)
    except OSError as exc:
        return False, str(exc), round(time.perf_counter() - began, 2)
    if done["timedOut"]:
        return False, "Stopped after " + str(timeout) + " s", round(time.perf_counter() - began, 2)
    return done["returncode"] == 0, (done["stdout"] + done["stderr"])[-keep:], round(time.perf_counter() - began, 2)


def _runner_words(output: str) -> str:
    """The runner's plain line and the checks that failed, from its indented --json report among other output (the
    desk once showed only "}", 2 Nov)."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"(?m)^\{", output):
        try:
            report, _ = decoder.raw_decode(output[match.start():])
        except ValueError:
            continue
        if isinstance(report, dict) and "line" in report:
            failed = [str(row.get("check")) + (": " + "; ".join(map(str, row.get("problems") or []))[:200] if row.get("problems") else "")
                      for row in report.get("results") or [] if isinstance(row, dict) and row.get("ok") is False]
            return str(report.get("line") or "") + (" Failed: " + " | ".join(failed) if failed else "")
    return ""


def run_checks(folder: Path, base: str, head: str, changed: list[str], allowed, started=None) -> list[dict]:
    """The fast checks, in the desk folder, never against a live service.

    The project's own commands are read as they stood before the workers began, and each one runs only when ``allowed``
    has no reason against it: the folder now holds the workers' files, and the project itself can be a stranger's."""
    checks = []

    def refused(name, command) -> bool:
        why = allowed(command)
        if why:
            checks.append({"name": name, "ok": False, "notRun": True, "command": command, "seconds": 0,
                           "output": why + (" After your yes it runs by itself and this result is updated." if why == WAITING else "")})
        return bool(why)
    runner = folder / "scripts" / "change_check.py"
    if runner.is_file() and (folder / "src" / "grant_agent" / "change_checks.py").is_file():
        if not refused("Change check (verify2's runner)", "python scripts/change_check.py"):
            # The whole report: its opening brace is far above the tail kept for other checks.
            ok, output, seconds = _run([sys.executable, str(runner), base + ".." + head, "--json"], folder, timeout=900, keep=400000, started=started)
            checks.append({"name": "Change check (verify2's runner)", "ok": ok, "seconds": seconds, "output": _runner_words(output) or output[-600:]})
    config = _git(folder, "show", base + ":.neyvia/checks.json", check=False)
    commands = saved(config.stdout).get("commands") if config.returncode == 0 else None
    for entry in commands[:6] if isinstance(commands, list) else []:
        name, command = (entry.get("name"), entry.get("command")) if isinstance(entry, dict) else (entry, entry)
        command = str(command or "").strip()
        if not command or refused(str(name or command)[:60], command):
            continue
        ok, output, seconds = _run(command, folder, started=started)
        checks.append({"name": str(name or command[:60]), "ok": ok, "seconds": seconds, "output": output[-600:]})
    counted, failures, unread = 0, [], []
    started, node = time.perf_counter(), shutil.which("node")
    for name in changed:
        path = folder / name
        if not path.is_file():
            continue
        if name.endswith(".py"):
            ok, output, _ = _run([sys.executable, "-P", "-m", "py_compile", str(path)], folder, timeout=60)
        elif name.endswith((".js", ".mjs", ".cjs")):
            if not node:
                unread.append(name)
                continue
            ok, output, _ = _run([node, "--check", str(path)], folder, timeout=60)
        elif name.endswith(".json"):
            try:
                json.loads(path.read_text(encoding="utf-8"))
                ok, output = True, ""
            except ValueError as exc:
                ok, output = False, str(exc)
        else:
            continue
        counted += 1
        if not ok:
            failures.append(name + ": " + (output.strip().splitlines()[-1] if output.strip() else "failed"))
    if counted:
        checks.append({"name": "Syntax of " + str(counted) + " changed file" + ("s" if counted != 1 else ""), "ok": not failures,
                       "seconds": round(time.perf_counter() - started, 2), "output": "; ".join(failures)[:600]})
    if unread:
        checks.append({"name": "Syntax of " + str(len(unread)) + " JavaScript file" + ("s" if len(unread) != 1 else ""), "ok": False, "notRun": True,
                       "seconds": 0, "output": "Not checked, because this computer has no Node: get it from nodejs.org, then prepare the change "
                                               "again. Nothing is known to be wrong in " + ", ".join(unread)[:400] + "."})
    if not checks:
        checks.append({"name": "No checks found", "ok": True, "seconds": 0,
                       "output": "This project declares no checks (.neyvia/checks.json) and no changed file has a syntax check."})
    return checks


def _only_in_folder(folder) -> bool:
    """Whether a worker's folder holds work that its branch does not: a project with a Git of its own inside (Git notes only
    its commit), or ignored files that no tool makes again."""
    from .agent_cleanup import _ignored_ok
    if any(row.startswith("160000 ") and os.path.lexists(folder / row.split("\t", 1)[1] / ".git") for row in _names(folder, "ls-files", "-s", "-z")):
        return True
    ignored = _names(folder, "status", "--porcelain", "-z", "--no-renames", "--ignored=matching")
    return any(row.startswith("!! ") and row[3:].split("/")[0] not in {".agent_control", ".neyvia", ".claude"}  # Neyvia's own
               and not _ignored_ok(str(folder), row[3:]) for row in ignored)


def _at_work(work, row) -> list[dict]:
    """The workers whose own chat works again: the person or another chat wrote to it, or it goes on after a restart."""
    broker = getattr(getattr(work, "service", None), "broker", None)
    return [w for w in row["workers"] if w.get("sessionId") and w.get("folder") and broker().at_work(w["sessionId"])] if broker else []


def _wait_for_workers(work, row, answer) -> None:
    """An answer takes the workers' folders away, so nobody may be writing in one."""
    if busy := _at_work(work, row):
        raise ValueError(("Worker " if len(busy) == 1 else "Workers ") + " and ".join(w["id"] for w in busy) + (" is" if len(busy) == 1 else " are") +
                         " working again in " + ("its" if len(busy) == 1 else "their") + " own chat. Wait until that is finished, or stop it there, then " +
                         answer + " again. Nothing was changed.")


def _reader_wrote(row, worker) -> bool:
    """Whether a worker that was only to read has files or commits in its folder now, because its chat was later told to write."""
    from .neyvia_parallel_git import only_there
    folder = Path(worker["folder"])
    return (folder / ".git").is_file() and bool(only_there(folder) or _git(folder, "rev-list", "--max-count=1", "HEAD", "--not", row["team"]["commit"], "--branches").stdout.strip())


def _left_out(row, desk, dropped=(), busy=()) -> tuple[list[str], list[str], str]:
    """What the workers wrote that is not in the accepted change (a worker that was stopped, interrupted or failed, or whose
    work the person left out): (branches to keep, folders to keep, a sentence for the person). Unsaved files are committed
    to the worker's own branch first; a folder stays only when that did not work or the branch cannot hold all of it.
    ``dropped``: the workers whose work the person saw and rejected, which is what ``desk["tips"]`` names, not what they did
    after that. ``busy``: the workers that write in their folders right now."""
    repo, branches, folders, where, start = row["team"]["repo"], [], [], [], row["team"]["commit"]
    tips, busy = desk.get("tips") or {}, {worker["id"] for worker in busy}
    for worker in row["workers"]:
        if not worker.get("branch") and worker.get("folder"):
            try:
                stays = worker["id"] in busy or _reader_wrote(row, worker)
            except (ValueError, OSError, subprocess.TimeoutExpired):
                stays = True
            if stays:
                folders.append(str(Path(worker["folder"])))
                where.append("worker " + worker["id"] + "'s work, in the folder " + worker["folder"])
    for worker in writers(row):
        folder, branch = Path(worker["folder"]), "refs/heads/" + worker["branch"]
        seen = worker["id"] in dropped and tips.get(worker["id"]) or desk.get("commit") or start
        if worker["id"] in busy:
            branches.append(worker["branch"])
            folders.append(str(folder))
            where.append("worker " + worker["id"] + "'s work, in the folder " + str(folder) + ", where it is working again")
            continue
        try:
            if (folder / ".git").is_file():
                if (state := _commit_worker(row, worker)) not in {"changes", "none"}:
                    raise ValueError(state)
                if _only_in_folder(folder):
                    branches.append(worker["branch"])
                    folders.append(str(folder))
                    where.append("worker " + worker["id"] + "'s folder " + str(folder) + ", which has files that Git does not hold")
                    continue
            if _git(repo, "rev-parse", "--verify", "-q", branch, check=False).returncode or not _git(
                    repo, "merge-base", "--is-ancestor", branch, seen, check=False).returncode:
                continue  # the change holds all of it, or it was rejected
            where.append("worker " + worker["id"] + "'s work, on the branch " + worker["branch"])
        except (ValueError, OSError, subprocess.TimeoutExpired):
            folders.append(str(folder))
            where.append("worker " + worker["id"] + "'s work, in the folder " + str(folder))
        branches.append(worker["branch"])
    return branches, folders, " Not in this change, but kept: " + "; ".join(where) + "." if where else ""


def _cleanup(row, branches=(), folders=()) -> list[str]:
    """Remove this plan's worker and desk folders and branches, except the ones named; the project itself is left as it is."""
    from .neyvia_parallel_git import remove_worktree
    team, removed = row["team"], []
    container = Path(team["container"])
    for path in sorted(container.glob("*")) if container.exists() else []:
        if str(path) in folders:
            continue
        try:
            remove_worktree(team["repo"], team["run"], str(path), uninitialized=True)
            removed.append(path.name)
        except ValueError:
            pass
    for name in _git(team["repo"], "branch", "--list", "chat-work/" + row["id"][:10] + "/*", "--format=%(refname:short)").stdout.split():
        if name in branches:
            continue
        _git(team["repo"], "branch", "-D", name, check=False)
    try:
        container.rmdir()
    except OSError:
        pass
    return removed


def _staged(repo) -> bool:
    found = _git(repo, "diff", "--cached", "--quiet", check=False)
    if found.returncode > 1:
        raise ValueError("Git could not read your project, so nothing was applied: " + found.stderr.strip()[:300])
    return bool(found.returncode)


_COMMIT_SECONDS = 300  # a project's commit check may lint or test the whole project


def _onto(row, desk, head) -> tuple[str, str]:
    """The workers' own difference as one commit on top of ``head``, the commit the person's project is on now: (its branch,
    the commit). The project can be on another branch than when the plan started. Merging the desk's branch would bring that
    other branch's commits along, so only what changed since the workers' first commit is applied, in the desk's folder."""
    from .neyvia_parallel_git import add_worktree, conflicted, forget_worktree
    team, branch = row["team"], "chat-work/" + row["id"][:10] + "/accept"
    folder = Path(team["container"]) / "desk"
    if (folder / ".git").is_file():
        _git(folder, *OWN_COMMIT, "checkout", "-q", "--force", "-B", branch, head)
    else:
        forget_worktree(team["repo"], folder)
        add_worktree(team["repo"], folder, head, "-B", branch)
    one = _git(folder, "commit-tree", desk["commit"] + "^{tree}", "-p", team["commit"], "-m", "Neyvia plan").stdout.strip()
    picked = _git(folder, *OWN_COMMIT, "cherry-pick", "--no-commit", one, check=False)
    if picked.returncode:
        files = conflicted(folder)
        _git(folder, "reset", "-q", "--hard", check=False)
        raise ValueError("Your project changed since the workers started, or is on another branch, and the change no longer applies "
                         "cleanly" + (" to " + ", ".join(files[:6]) if files else ": " + (picked.stderr or picked.stdout)[:300]) +
                         ". Nothing was applied.")
    if not _staged(folder):
        raise ValueError("Your project already holds this change, so there is nothing to apply. Reject closes it.")
    _git(folder, *OWN_COMMIT, "commit", "-q", "-m", "Neyvia plan")
    return branch, _git(folder, "rev-parse", "HEAD").stdout.strip()


def _keep_edits(repo, before, applied, files) -> str:
    """Copy applied files that no longer hold what was applied (the person typed in one while the commit check ran, or the
    check rewrote it) and say where the copies are."""
    changed = set(_names(repo, "diff", "--name-only", "--no-renames", "-z", applied))
    changed |= set(_names(repo, "diff", "--name-only", "--no-renames", "--diff-filter=D", "-z", before, applied))  # written again
    kept, folder = [], repo / ".agent_control" / ("kept-" + time.strftime("%Y%m%d-%H%M%S"))
    for name in files:
        if name in changed and os.path.lexists(repo / name) and not (repo / name).is_dir():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(repo / name, folder / name, follow_symlinks=False)
            kept.append(name)
    if not kept:
        return ""
    return (", ".join(kept[:4]) + (" and others" if len(kept) > 4 else "") + " changed while the check ran; a copy with those edits is in " +
            str(folder) + ". ")


def _commit_applied(repo, before, applied, files, message, branch, started=None) -> str:
    """Commit the applied change with the project's own commit checks. When it is refused, exactly these files go back to
    the last commit: nothing of the person's was staged and none of these files had an edit of theirs before."""
    from .subprocess_utils import capture_bounded_process  # a check that hangs is stopped with everything it started
    made = capture_bounded_process(["git", "-C", str(repo), *AUTHOR, "commit", "-q", "-m", message], cwd=repo, env=None,
                                   input_text=None, timeout=_COMMIT_SECONDS, started=started)
    said = (made["stderr"].strip() + "\n" + made["stdout"].strip()).strip() or "it gave no reason"
    if made["timedOut"]:
        said = "it did not finish within " + str(_COMMIT_SECONDS // 60) + " minutes"
    commit = _git(repo, "rev-parse", "HEAD").stdout.strip()
    if commit != before:
        return commit
    try:
        edits = _keep_edits(repo, before, applied, files)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Git refused the commit. Files of the change were edited meanwhile and could not be copied (" + str(error)[:200] +
                         "), so they were left as they are: " + ", ".join(files[:6]) + (" and others" if len(files) > 6 else "") +
                         ". The change is staged but not committed. Git said: " + said[-600:]) from None
    back = _git(repo, "--literal-pathspecs", "restore", "--source=HEAD", "--staged", "--worktree", "--pathspec-from-file=-",
                "--pathspec-file-nul", check=False, given="\0".join(files))
    if back.returncode:
        raise ValueError("Git refused the commit, and the change could not be taken out of your project again. It is not committed, "
                         "but these files still hold it: " + ", ".join(files[:6]) + (" and others" if len(files) > 6 else "") +
                         ". Git said: " + said[-600:])
    _git(repo, "reset", "-q", "--soft", "HEAD", check=False)  # drops the prepared message, or the person's next commit starts with it
    raise ValueError("Git refused the commit, so nothing was applied. This is usually a commit check (hook) of your project. "
                     "Fix what it names and accept again, or merge the branch " + branch + " yourself. " + edits + "It said: " + said[-600:])


def accept(work, row, seen="") -> dict:
    """Apply the desk's one change to the project as a single commit on the branch it is on; refuse over the person's own
    unsaved edits and over files of theirs that Git does not track. ``seen``: the change (desk.commit) that was on the screen."""
    from .neyvia_parallel_git import branch_of, named, shown
    _follow_project(work, row)
    if (row.get("desk") or {}).get("applying"):
        _after_cut_off(work, row)
        if row["desk"]["status"] == "accepted":
            return work.view(row)
    desk = row.get("desk") or {}
    if desk.get("status") != "ready":
        raise ValueError("There is no change ready to accept yet.")
    if seen and seen != desk["commit"]:
        raise ValueError("The helpers' change was made again since you saw it. Look at it, then accept again; nothing was applied.")
    _wait_for_workers(work, row, "accept")
    repo = Path(row["team"]["repo"])
    began_on = branch_of(repo)
    if not began_on:  # the commit would belong to nothing and be lost at the next switch
        raise ValueError("Your project is on no branch right now. Switch it to a branch, then accept again; nothing was applied.")
    if _staged(repo):  # they would go into Neyvia's commit, or be lost when the change does not apply
        raise ValueError("You have staged changes in your project. Commit or unstage them first; nothing was applied.")
    before = _git(repo, "rev-parse", "HEAD").stdout.strip()
    branch, change = _onto(row, desk, before)
    files = _names(repo, "diff", "--name-only", "--no-renames", "-z", before, change)  # what Git really writes here
    dirty = _names(repo, "status", "--porcelain", "-z", "--no-renames", "--", ".", ":(exclude).neyvia-worktrees")
    clash = [line[3:] for line in dirty if line[3:] in set(files)]
    if clash:
        raise ValueError("Your project has unsaved changes in " + named(clash) + ". Commit or move them first; nothing was applied.")
    # Git replaces a file it ignores without a word: the person's own settings file, when the plan adds one of that name.
    tracked = set(_names(repo, "ls-files", "-z"))
    present = [name for name in files if name not in tracked and os.path.lexists(repo / name)][:200]
    own = _names(repo, "--literal-pathspecs", "ls-files", "--others", "-z", "--", *present) if present else []
    if own:
        raise ValueError("The change adds " + named(own) + ", and your project already has its own, which Git does not track. "
                         "Move or rename yours first; nothing was applied.")
    _check_together(work, row, before, change, files)
    if _git(repo, "rev-parse", "HEAD").stdout.strip() != before:
        raise ValueError("Your project got new commits at this moment, so nothing was applied. Accept it again.")
    if (on_now := branch_of(repo)) != began_on:  # the checks can take many minutes, and the person went on meanwhile
        raise ValueError("Your project was switched to " + (shown(on_now, "another branch") if on_now else "no branch") + " while this was checked, so "
                         "nothing was applied. Switch it to the branch you want, then accept again.")
    if _staged(repo):
        raise ValueError("You staged changes in your project while this was checked. Commit or unstage them first; nothing was applied.")
    desk["applying"] = {**_this_process(), "before": before, "change": change}
    work.save(row)
    # --ff: a project set to merge.ff=false refuses --squash. merge.autoStash would move the person's edits into the stash.
    # --no-overwrite-ignore: also a file that stands where the change needs a folder, or has the name in other capitals, stays.
    squash = _git(repo, "-c", "merge.autoStash=false", "merge", "--ff", "--squash", "--no-overwrite-ignore", change, check=False)
    if squash.returncode:
        if _staged(repo):  # nothing was staged before, so this is only the half-applied change
            _git(repo, "reset", "--merge", check=False)
        _not_applying(work, row)
        raise ValueError("Something of yours in the project is in the way of the change. Move or rename it, then accept again; "
                         "nothing was applied. Git said: " + (squash.stderr or squash.stdout)[:300])
    applied = _names(repo, "diff", "--cached", "--name-only", "--no-renames", "-z")
    if not applied:
        _not_applying(work, row)
        raise ValueError("Your project already holds this change, so there is nothing to apply. Reject closes it.")
    message = "Neyvia plan: " + " ".join(row["goal"].split())[:150] + "\n\n" + "\n".join(
        "- " + s["title"] + ": " + s["result"] for s in desk.get("steps", [])) + "\n\nChecks: " + desk.get("line", "")

    def began(process):
        from .chat_run_control import process_started_at
        desk["applying"]["check"] = {"pid": process.pid, "startedAt": process_started_at(process.pid)}
        work.save(row)
    try:
        commit = _commit_applied(repo, before, change, applied, message, branch, began)
    except Exception:
        _not_applying(work, row)
        raise
    return _accepted(work, row, before, commit)


def _not_applying(work, row) -> None:
    row["desk"].pop("applying", None)
    work.save(row)


def _check_together(work, row, before, change, files) -> None:
    """The project went on since the checks ran, so they saw other files than Accept would make. They run again on both
    together; what passed before and fails now stops the change once, and the person decides with that in view."""
    from .neyvia_parallel_git import named
    desk, folder = row["desk"], Path(row["team"]["container"]) / "desk"
    if before in {row["team"]["commit"], desk.get("checkedOn")}:
        return
    _end_check(desk.get("owner"))  # of an Accept that Neyvia was stopped in

    def began(process):
        from .chat_run_control import process_started_at
        desk["owner"] = {**_this_process(), "check": {"pid": process.pid, "startedAt": process_started_at(process.pid)}}
        work.save(row)
    checks = run_checks(folder, before, change, files, allowed=lambda command: refusal(work.service, row["team"]["repo"], command), started=began)
    _git(folder, "reset", "-q", "--hard", check=False)  # what a check wrote there
    worse = [c["name"] for c in checks if not c["ok"] and not c.get("notRun") and next((o["ok"] for o in desk["checks"] if o["name"] == c["name"]), True)]
    desk.update(checks=checks, checkedOn=before, passed=all(c["ok"] for c in checks))
    if worse:
        desk["line"] = str(len(worse)) + " of " + str(len(checks)) + " checks failed together with the new commits of your project."
        desk["message"] = desk["line"] + " Accept applies it all the same."
        work.save(row)
        raise ValueError("Your project has new commits, and together with them this change fails a check: " + named(worse) + ". Nothing was applied. "
                         "Look at it, then accept again or reject.")
    work.save(row)


def _after_cut_off(work, row) -> None:
    """Neyvia ended while it applied an accepted change: the commit is made, or the prepared change goes out of the project again."""
    from .chat_run_control import worker_place
    desk, repo = row["desk"], Path(row["team"]["repo"])
    applying = desk["applying"]
    if worker_place(applying) == "elsewhere" or not repo.is_dir():  # whoever holds the lock here is not at it any more
        return
    if applying.get("check") and worker_place(applying["check"]) != "gone":
        raise ValueError("The commit check of your project is still running from before. Try it again in a moment.")
    tree, head = applying["change"] + "^{tree}", _git(repo, "rev-parse", "HEAD").stdout.strip()
    if head != applying["before"]:
        made = [line.split("\t", 2) for line in _git(repo, "log", "--format=%H%x09%P%x09%s", applying["before"] + "..HEAD", check=False).stdout.splitlines()]
        mine = next((line[0] for line in made if line[1] == applying["before"] and line[2].startswith("Neyvia plan: ")), "")
        if mine:
            _accepted(work, row, applying["before"], mine)
            return
    elif _staged(repo) and not _git(repo, "diff", "--cached", "--quiet", tree, check=False).returncode:
        if set(_names(repo, "diff", "--name-only", "-z")) & set(_names(repo, "diff", "--name-only", "--no-renames", "-z", applying["before"], applying["change"])):
            desk["message"] = ("Neyvia ended while it applied this change. It is staged in your project but not committed, and you changed those "
                               "files since: commit them yourself.")
        else:
            _git(repo, "reset", "--merge")
            desk["message"] = "Neyvia ended while it applied this change, so it was taken out of your project again. Accept applies it."
    _not_applying(work, row)


def _accepted(work, row, before, commit) -> dict:
    """The change is in the project as this commit: note it, and clear the workers' copies away."""
    from . import learning_results as results
    from .chat_work_team import shape
    from .neyvia_parallel_git import named
    desk, repo = row["desk"], Path(row["team"]["repo"])
    # What was staged while the project's own commit check ran goes into the commit as well: by the person, or by that check.
    more = _names(repo, "diff", "--name-only", "--no-renames", "-z", desk["applying"]["change"], commit)
    desk["applying"]["commit"] = commit
    evidence = {"shape": shape(row), "commit": commit, "files": desk["files"], "checks": [c["name"] + (" passed" if c["ok"] else " not run" if c.get("notRun") else " failed") for c in desk["checks"]],
                "conflicts": [{"file": e["file"], "resolved": True} for e in desk.get("easy", []) if not e.get("chosen")] +
                             [{"file": f, "resolved": False, "decision": d} for f, d in desk.get("decisionFiles", {}).items()]}
    if row.get("decisionId"):
        results.advisory(results.observe, row["cwd"], row["decisionId"], "user-kept", evidence)
    moved = _git(repo, "merge-base", "--is-ancestor", row["team"]["commit"], before, check=False).returncode
    branches, folders, kept = _left_out(row, desk, busy=_at_work(work, row))  # one may have begun while the commit was checked
    removed = _cleanup(row, branches, folders)
    desk.update(status="accepted", appliedCommit=commit, acceptedAt=time.time(), cleaned=removed, keptBranches=branches,
                message="Applied to your project as one change (" + commit[:8] + ")." +
                        (" The commit the plan started from is not part of your project now (it is on another branch, or its history was "
                         "rewritten); only the workers' own changes were added here." if moved else "") +
                        (" The commit also holds " + named(more) + " as it was staged in your project meanwhile, by you or by a commit check." if more else "") + kept)
    desk.pop("applying", None)
    row["desk"] = desk
    work.save(row)
    work.notice(row, "You accepted the plan's change. It is in your project as commit " + commit[:8] + "." + kept)
    # Idea 57: the landing records its demo clip in a hidden browser, in the background; it never blocks the Accept.
    from .landing_clips import on_landing
    on_landing(kind="merge-desk", session_id=row.get("mainChatId"), cwd=repo, commit=commit, files=list(desk.get("files") or []))
    return work.view(row)


def reject(work, row) -> dict:
    from . import learning_results as results
    from .chat_work_team import shape
    _follow_project(work, row)
    if (row.get("desk") or {}).get("applying"):
        _after_cut_off(work, row)
    desk = row.get("desk") or {}
    if desk.get("status") == "accepted":
        raise ValueError("This change is already in your project as one commit, so there is nothing to reject.")
    if desk.get("status") not in {"ready", "conflict", "nothing", "failed"} and not left_behind(row):
        raise ValueError("There is no change to reject.")
    _wait_for_workers(work, row, "reject")
    if row.get("decisionId"):
        results.advisory(results.observe, row["cwd"], row["decisionId"], "rejected", {
            "shape": shape(row), "desk": desk.get("status"), "files": desk.get("files", [])})
    _end_check(desk.get("owner"))
    # The no is for what was shown. Work the person never saw in the change is kept and named.
    shown = {"ready": desk.get("merged", []), "conflict": [*desk.get("merged", []), (desk.get("conflict") or {}).get("worker")]}.get(desk.get("status"), [])
    branches, folders, kept, removed = [], [], "", []
    if here := Path(row["team"]["repo"]).is_dir():
        branches, folders, kept = _left_out(row, desk, shown, _at_work(work, row))  # one may have begun this moment
        removed = _cleanup(row, branches, folders)
    desk.update(status="rejected", cleaned=removed, keptBranches=branches, message="Rejected. " + (
        "The folder of your project is not where it was, so the workers' copies in it were left as they are." if not here else
        "Your project is unchanged; the workers' copies were removed." if not kept else
        "Your project is unchanged; the workers' copies of this change were removed." + kept))
    row["desk"] = desk
    work.save(row)
    return work.view(row)


def resolve(work, row, decision) -> dict:
    desk = row.get("desk") or {}
    conflict = desk.get("conflict")
    if desk.get("status") != "conflict" or not conflict:
        raise ValueError("The desk is not waiting for a choice.")
    desk.setdefault("decisions", {})[conflict["worker"]] = decision
    desk.setdefault("decisionFiles", {}).update({h["file"]: decision for h in conflict["files"]})
    desk.update(status="merging", message="Merging with your choice…", owner=_this_process())
    row["desk"] = desk
    work.save(row)
    launch(work, row["id"])
    return work.view(row)


def control(work, row, args):
    action = args.get("action")
    if action == "prepare":
        if not wanted(row):
            raise ValueError("The desk opens when every worker has ended and at least one worked in its own folder.")
        if (row.get("desk") or {}).get("status") == "ready" and any(c.get("notRun") for c in row["desk"].get("checks", [])):
            _check_again(work, row)
            return work.view(row)
        row.pop("desk", None) if (row.get("desk") or {}).get("status") == "failed" else None
        start(work, row)
        work.save(row)
        return work.view(row)
    if action == "accept":
        return accept(work, row, args.get("commit") or "")
    if action == "reject":
        return reject(work, row)
    if action == "resolve":
        if args.get("decision") not in {"first", "second", "skip"}:
            raise ValueError("Choose first, second or skip.")
        return resolve(work, row, args["decision"])
    return None

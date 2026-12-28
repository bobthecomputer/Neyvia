"""This chat's git changes for agents: workspace.git.status (read) and workspace.git.commit (writes a commit).

The Changes tab in a chat shows the same picture (connected_sessions.workspace). Both tools work on the git repository
that holds the chat's folder (the workspace root, or a folder inside it named by `path`). A commit is checked by
re-reading git afterwards (cl/workspace_git_effects.py): HEAD moved to the answered commit, its parent is the HEAD from
before, its subject is the message's first line, and every file it claims is no longer listed as changed.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

MAX_PATHS = 200


def _folder(registry, args: dict[str, Any]) -> str:
    from .file_links import own_spelling

    root = Path(registry.root).resolve()
    raw = str(args.get("path") or ".").strip() or "."
    folder = (root / own_spelling(root, raw)).resolve()
    try:
        folder.relative_to(root)
    except ValueError as exc:
        raise ValueError("path must stay inside the workspace") from exc
    if not folder.is_dir():
        raise ValueError("No folder at " + raw)
    return str(folder)


def scope(root, repo: str) -> str:
    """The chat's folder inside a larger repository ("apps/site"), or "" when the repository is the chat's own. Git says it,
    so another spelling of the same folder (letter case, a link, a short Windows name) makes no difference."""
    from .connected_sessions.workspace import _git

    found = _git(root, "rev-parse", "--show-toplevel", "--show-prefix")
    top, _, inside = found["out"].partition("\n")
    if found["code"] != 0 or not os.path.samefile(top, repo):
        return ""  # the repository lies inside the chat's folder
    return inside.rstrip("\n").rstrip("/")


def in_scope(path: str, inside: str) -> bool:
    return not inside or path == inside or path.startswith(inside + "/")


def read_status(folder: str) -> dict[str, Any]:
    """A fresh (uncached) git reading of the repository that holds ``folder``."""
    from .connected_sessions.workspace import _git, _parse_status, _repo_root, _status_word

    root, problem = _repo_root(folder)
    if root is None:
        return {"ok": True, "repo": None, "folder": folder, "clean": None, "changes": [],
                "note": problem or "This folder is not in a git repository."}
    status = _git(root, "status", "--porcelain=v2", "--branch", "-z")
    if status["code"] != 0:
        raise ValueError("git status failed: " + (status["err"] or status["out"]).strip()[:400])
    parsed = _parse_status(status["out"])
    head = parsed["branch"].get("oid")
    head = None if head in (None, "(initial)") else head
    branch = parsed["branch"].get("head")
    changes = [{"path": entry["path"].replace("\\", "/"), "status": _status_word(entry["xy"]),
                "staged": entry["xy"][:1] not in (".", "?"), "tracked": entry["xy"] != "??"}
               for entry in parsed["entries"]]
    last = None
    if head:
        log = _git(root, "log", "-1", "--format=%H%x00%P%x00%s")
        if log["code"] == 0 and log["out"].count("\0") >= 2:
            commit, parents, subject = log["out"].rstrip("\n").split("\0", 2)
            last = {"id": commit, "parents": parents.split(), "subject": subject}
    return {"ok": True, "repo": root.replace("\\", "/"), "folder": folder.replace("\\", "/"),
            "branch": None if branch in (None, "(detached)") else branch, "head": head, "lastCommit": last,
            "clean": not changes, "changes": changes,
            **({"innerProjects": parsed["inner"]} if parsed.get("inner") else {})}


def status(registry, args: dict[str, Any]) -> dict[str, Any]:
    return read_status(_folder(registry, args))


def status_of_project(project: Path, copy: Path, args: dict[str, Any]) -> dict[str, Any]:
    """The same reading for a chat that works in a read-only ``copy`` of ``project``. The copy holds no .git, so the project
    itself is read. Nothing outside it is shown: in a larger repository only what changed below the project's folder."""
    from types import SimpleNamespace

    from .read_only_workspace import same_file_in
    folder = _folder(SimpleNamespace(root=project), {**args, "path": same_file_in(project, args.get("path"), copy, project)})
    found = read_status(folder)
    inside = scope(str(project), found["repo"]) if found["repo"] else ""
    if inside:
        # A new folder is one row, also when it is a folder above this one.
        found["changes"] = [row for row in found["changes"]
                            if in_scope(row["path"], inside) or (inside + "/").startswith(row["path"].rstrip("/") + "/")]
        found["clean"] = not found["changes"]
        found["note"] = "Only the changes in this chat's folder are listed; the repository around it may have others."
    return found


def commit(registry, args: dict[str, Any]) -> dict[str, Any]:
    from .connected_sessions.workspace import WorkspaceError, _git, _settled, git_action

    folder = _folder(registry, args)
    message = str(args.get("message") or "").strip()
    if not message:
        raise ValueError("Write a commit message")
    before = read_status(folder)
    if not before["repo"]:
        raise ValueError(before["note"])
    inside = scope(registry.root, before["repo"])
    targets: list[str] = []
    paths = [str(p) for p in args.get("paths") or []]
    if len(paths) > MAX_PATHS:
        raise ValueError("Name at most %d files to add" % MAX_PATHS)
    if paths:
        # New files are only committed when named: stage exactly these, inside the repository.
        root = Path(before["repo"]).resolve()
        for raw in paths:
            named = Path(folder) / raw
            # A link that was named is itself the new file, so only the folders on the way to it are followed.
            target = named.parent.resolve() / named.name if named.is_symlink() else named.resolve()
            try:
                targets.append(target.relative_to(root).as_posix())
            except ValueError as exc:
                raise ValueError(raw + " is outside the repository") from exc
        try:
            _settled(before["repo"], [inside, *targets] if inside else None)  # before "git add", which calls a conflict settled
        except WorkspaceError as exc:
            raise ValueError(str(exc)) from exc
        added = _git(before["repo"], "--literal-pathspecs", "add", "--", *targets, read_only=False)
        if added["code"] != 0:
            raise ValueError("git add failed: " + (added["err"] or added["out"]).strip()[:400])
    tracked = [row for row in read_status(folder)["changes"] if row["tracked"]]
    # In a larger repository (a home folder kept in Git) only this chat's folder is committed; the rest stays as it is.
    only = [part for part in [inside, *targets] if any(in_scope(row["path"], part) for row in tracked)] if inside else None
    if not (tracked if only is None else only):
        raise ValueError("Nothing to commit: no tracked file changed" + (" in this chat's folder" if tracked else "") +
                         ". Name new files in paths to include them.")
    try:
        result = git_action(folder, "commit", message=message, confirm=True, only=only)
    except WorkspaceError as exc:
        raise ValueError(str(exc)) from exc
    if not result["ok"]:
        raise ValueError("git commit failed: " + result["output"][:600])
    after = read_status(folder)
    remaining = {row["path"] for row in after["changes"]}
    return {"ok": True, "repo": after["repo"], "branch": after["branch"], "commit": after["head"],
            "previousHead": before["head"], "subject": message.splitlines()[0],
            "committed": sorted(row["path"] for row in tracked if row["path"] not in remaining),
            "remaining": after["changes"], "output": result["output"]}


_FOLDER = {"type": "string", "description": "A folder inside the workspace; the workspace root when left out."}


def tool_specs(spec):
    return [
        spec(name="workspace.git.status",
             description="This chat's git changes: the repository holding the chat's folder, its branch, HEAD, last commit and every changed or new file. Read only.",
             category="files", aliases=("git status", "changes", "what changed", "uncommitted"),
             capabilities=("workspace.read", "git.read"),
             input_schema={"type": "object", "properties": {"path": _FOLDER}, "additionalProperties": False}),
        spec(name="workspace.git.commit",
             description=("Commit this chat's changes in the repository holding its folder: every changed tracked file in the chat's folder, plus the new files named in paths. "
                          "Re-reads git afterwards; never pushes."),
             category="files", risk_level="medium", requires_approval=True, mutability_class="file_write",
             capabilities=("workspace.write", "git.write"), parallel_safe=False,
             aliases=("git commit", "commit changes", "save changes to git"),
             input_schema={"type": "object", "properties": {
                 "message": {"type": "string", "minLength": 1, "maxLength": 5000},
                 "paths": {"type": "array", "items": {"type": "string", "minLength": 1}, "maxItems": MAX_PATHS},
                 "path": _FOLDER}, "required": ["message"], "additionalProperties": False}),
    ]


def handlers(registry):
    return {"workspace.git.status": lambda args: status(registry, args),
            "workspace.git.commit": lambda args: commit(registry, args)}

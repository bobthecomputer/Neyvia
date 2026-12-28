"""Fresh CL witnesses for creating a project from the current private chat."""
from pathlib import Path
import hashlib

SUPPORTED = {"neyvia.chat.make_project"}


def _workspace(protocol):
    from ..neyvia_workspace_tools import workspace_for
    return workspace_for(protocol.gateway.root)


def _files(folder):
    result = {}
    for path in Path(folder).rglob("*"):
        relative = path.relative_to(folder)
        if relative.parts[0] in {".neyvia", ".agent_control"}:
            continue
        if path.is_symlink():
            raise ValueError("A file link cannot be verified as a copied chat file")
        if path.is_file():
            result[str(relative)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def snapshot_for(protocol, name, args):
    from ..chat_projects import current_chat, target_for
    workspace = _workspace(protocol)
    identity = current_chat(workspace, protocol.gateway.work_scope)
    summary = workspace.broker().require_summary(identity)
    target = target_for(workspace, args)
    return {"id": identity, "source": summary.cwd, "target": str(target), "existed": target.exists(), "files": _files(summary.cwd)}


def checks_for(protocol, name, args):
    if name not in SUPPORTED or protocol.scope is not None and "neyvia.state" not in protocol.scope:
        return []
    from ..chat_projects import current_chat, target_for
    workspace = _workspace(protocol)
    identity = current_chat(workspace, protocol.gateway.work_scope)
    target = str(target_for(workspace, args))
    def verify(arguments, value, before):
        saved = workspace.bus.get("sessions", {}).get(identity, {})
        summary = workspace.broker().require_summary(identity)
        project = workspace.bus.get("projects", {}).get(target)
        if not (value.get("ok") and value.get("id") == identity and value.get("path") == target
                and saved.get("executionFolder") == target and saved.get("project") == target
                and summary.cwd == target and project and Path(target).is_dir()):
            return False
        if before["existed"] and not value.get("replayed"):
            return False
        copied = _files(target)
        return (all(copied.get(path) == digest for path, digest in before["files"].items())
                and (not arguments.get("git") or (Path(target) / ".git").is_dir()))
    return [{"name": "effect-chat-make-project", "observer": True, "effect": True,
             "subjectKey": "chat-project:" + identity, "observerTool": "neyvia.state",
             "subject": {"id": identity, "path": target},
             "expectation": "The same chat works in the registered project and copied file bytes match its private files",
             "check": verify}]

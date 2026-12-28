"""Request approval before an image effect enters the durable mutation ledger."""
import hashlib
import json


def preflight(service, name, args):
    if name == "image.export":
        from .neyvia_image_tools import inside
        path = inside(service, args["path"])
        if path.exists():
            raise ValueError("Export never overwrites an existing file")
        return service.require_approval("image-export:" + str(path.parent), "Approve new image exports under " + str(path.parent), {"path": str(path)})
    if name != "image.generate":
        raise ValueError("Unknown image approval preflight")
    identity, payload = args.get("requestId"), args.get("request")
    if not isinstance(identity, str) or not identity.strip() or not isinstance(payload, dict):
        raise ValueError("Use a stable requestId and provider request object")
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    project = project_key(service, payload)
    if service.owner_bus().get("grant:" + project, False):
        return None  # the owner approved image generation for this whole project once
    refusal = service.require_approval("image-generate:" + hashlib.sha256(identity.encode()).hexdigest() + ":" + fingerprint,
        "Approve image generation via the configured Codex subscription route", {"requestId": identity, "request": payload, "intentSha256": fingerprint})
    if refusal and refusal.get("status") == "approval_required":
        # Offered beside every exact request, raised once: approving it covers every later request in the project.
        offer = service.require_approval(project, "Approve image generation for every request in " + project.split(":", 1)[1] +
                                         " (Codex subscription route, no paid fallback)", {"project": project.split(":", 1)[1], "scope": "project"})
        if offer and offer.get("approvalId"):
            refusal = {**refusal, "projectApprovalId": offer["approvalId"],
                       "projectApproval": "Approve projectApprovalId once to allow every image generation in this project"}
    return refusal


def project_key(service, payload):
    """The approval scope for a whole project: the request's project folder (inside the workspace) or the workspace."""
    import os
    from pathlib import Path
    folder = Path(service.bus.root)
    if isinstance(payload.get("project"), str) and payload["project"].strip():
        from .neyvia_image_tools import inside
        folder = inside(service, payload["project"])
    return "image-generate-project:" + os.path.normcase(str(folder.resolve()))


def for_gateway(root, tool_id, args):
    import os
    from .neyvia_workspace_tools import workspace_for
    service = workspace_for(root)
    if service.backend is None and os.environ.get("NEYVIA_UI_BACKEND_URL"):
        from .neyvia_ui_client import call_tool
        result = call_tool(tool_id.removeprefix("neyvia."), args, preflight=True)
        return result if result.get("ok") is False else None
    return preflight(service, tool_id.removeprefix("neyvia."), args)

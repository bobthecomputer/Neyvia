"""Observe HashLink build artifacts with fresh output and original-source hashes."""
from pathlib import Path
import re

from .effects import _call

SUPPORTED = {"neyvia.rea.hashlink_build"}


def readonly(name, args):
    return True if name == "neyvia.rea.hashlink_build_status" else None


def snapshot_for(protocol, name, args):
    from ..neyvia_rea import guard_path, workspace_for
    from ..rea_hashlink_tools import _sha

    root = workspace_for(protocol.gateway.root)
    source = guard_path(args["path"])
    output = Path(args["outputPath"])
    if not output.is_absolute():
        output = root / output
    if not output.resolve().is_relative_to(root):
        raise ValueError("HashLink build output must remain in the selected workspace")
    return {"workspace": str(root), "inputPath": str(source), "inputSha256": _sha(source),
            "outputPath": str(output.resolve()), "outputExisted": output.exists()}


def checks_for(protocol, name, args):
    if protocol.scope is not None and "neyvia.rea.hashlink_build_status" not in protocol.scope:
        return []

    def verify(arguments, value, previous):
        if not previous or previous["outputExisted"] or not value.get("ok"):
            return False
        digest = arguments.get("expectedSha256")
        if (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest)
                or not isinstance(arguments.get("path"), str)
                or not isinstance(arguments.get("outputPath"), str)):
            return False
        requested_output = Path(arguments["outputPath"])
        if not requested_output.is_absolute():
            requested_output = Path(previous["workspace"]) / requested_output
        if (str(Path(arguments["path"]).resolve()) != previous["inputPath"]
                or str(requested_output.resolve()) != previous["outputPath"]):
            return False
        if (previous["inputSha256"] != digest.lower()
                or value.get("inputSha256") != previous["inputSha256"]
                or value.get("inputPath") != previous["inputPath"]
                or value.get("outputPath") != previous["outputPath"]):
            return False
        try:
            fresh = _call(protocol, "neyvia.rea.hashlink_build_status", {
                "path": value["outputPath"], "expectedSha256": value["outputSha256"],
                "sourcePath": previous["inputPath"], "sourceSha256": previous["inputSha256"]})
        except (RuntimeError, ValueError, OSError):
            return False
        return (fresh.get("verified") is True and fresh.get("originalUnchanged") is True
                and fresh.get("outputBytes") == value.get("outputBytes"))

    return [{"name": "hashlink-workspace-artifact", "observer": True, "effect": True, "deferred": False,
             "subjectKey": "hashlink-build:" + args["outputPath"], "subject": dict(args),
             "observerTool": "neyvia.rea.hashlink_build_status",
             "expectation": "A new workspace artifact has the returned SHA-256 and its original retains the required SHA-256",
             "check": verify}]

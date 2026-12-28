"""Native schemas and handlers for guarded, general HashLink build artifacts."""
from __future__ import annotations

import hashlib
import re
import tempfile
from pathlib import Path

TEXT = {"type": "string"}
SHA = {"type": "string", "pattern": "^[0-9a-fA-F]{64}$"}
BUILD_PROPERTIES = {"path": TEXT, "expectedSha256": SHA, "outputPath": TEXT,
                    "manifest": {"type": "object"}, "toolchainRoot": TEXT}
BUILD_REQUIRED = ["path", "expectedSha256", "outputPath", "manifest"]
STATUS_PROPERTIES = {"path": TEXT, "expectedSha256": SHA, "sourcePath": TEXT, "sourceSha256": SHA}
STATUS_REQUIRED = list(STATUS_PROPERTIES)
BUILD_SECONDS, BUILD_MEMORY = 1800, 8 * 1024 ** 3  # a large game's code, read twice into Python objects
DEFINITIONS = [
    ("rea.hashlink_build", "Build a new workspace-only bare HLB or embedded PE HashLink patch using pinned MIT crashlink. Requires original SHA-256 and exact instruction preconditions; never installs or runs the target.",
     BUILD_PROPERTIES, BUILD_REQUIRED),
    ("rea.hashlink_build_status", "Read back a built HashLink artifact and its original source; independently check both expected SHA-256 values and the emitted bytecode header. Does not prove VM loading or gameplay.",
     STATUS_PROPERTIES, STATUS_REQUIRED),
]


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def tool_build(root, ledger, args):
    from .neyvia_rea import _finish, guard_path, workspace_for
    from .rea_formats import subject_for
    from .read_apart import read_apart

    source = guard_path(args["path"])
    workspace = workspace_for(root)
    with tempfile.TemporaryDirectory(prefix="neyvia-hashlink-", ignore_cleanup_errors=True) as staging:
        # The game's code is read and written back in a process of its own: a damaged one stops there, not Neyvia.
        body = read_apart("rea_hashlink_pe", "build_from", {
            "input_path": str(source), "expected_sha256": args["expectedSha256"], "workspace": str(workspace),
            "output_path": args["outputPath"], "manifest": args["manifest"], "toolchain_root": args.get("toolchainRoot"),
            "staging": staging}, seconds=BUILD_SECONDS, memory=BUILD_MEMORY, lane="hashlink-build")
    body["summary"] = "HashLink build emitted and reopened; runtime loading unverified"
    return _finish(ledger, "rea.hashlink_build", args, subject_for(source, with_hash=True), body,
                   provider="neyvia-rea+crashlink", confidence="derived")


def tool_status(root, ledger, args):
    from .neyvia_rea import _finish, guard_path, workspace_for
    from .rea_formats import subject_for
    from .rea_hashlink import probe_apart

    workspace = workspace_for(root)
    candidate = Path(args["path"])
    if not candidate.is_absolute():
        candidate = workspace / candidate
    output = guard_path(str(candidate))
    source = guard_path(args["sourcePath"])
    if not output.is_relative_to(workspace) or not output.is_file() or not source.is_file() or output == source:
        raise ValueError("Status requires a separate workspace output and an existing original source")
    if any(not isinstance(args.get(key), str) or not re.fullmatch(r"[0-9a-fA-F]{64}", args[key])
           for key in ("expectedSha256", "sourceSha256")):
        raise ValueError("Both expected SHA-256 values are required")
    output_sha, source_sha = _sha(output), _sha(source)
    header = probe_apart(output)
    verified = (output_sha == args["expectedSha256"].lower() and source_sha == args["sourceSha256"].lower()
                and header is not None)
    body = {"ok": verified, "verified": verified, "outputPath": str(output), "outputSha256": output_sha,
            "outputBytes": output.stat().st_size, "inputPath": str(source), "inputSha256": source_sha,
            "originalUnchanged": source_sha == args["sourceSha256"].lower(), "hashlink": header,
            "summary": "HashLink output/source hash readback " + ("matches" if verified else "differs"),
            "limitations": ["Artifact identity and header readback are not a VM boot or gameplay check"]}
    return _finish(ledger, "rea.hashlink_build_status", args, subject_for(output, with_hash=True), body,
                   confidence="observed")

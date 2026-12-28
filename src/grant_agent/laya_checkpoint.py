"""Read the frozen CPU checkpoint's complete, hash-bound file closure."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def checkpoint_files(directory):
    directory = Path(directory).resolve(strict=True)
    manifest = directory / "manifest.json"
    artifacts = json.loads(manifest.read_text(encoding="utf-8")).get("artifact_sha256")
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError("LAYA checkpoint has no frozen artifact list")
    for required in ("embedding.npy", "head.npz", "tokenizer.json"):
        if required not in artifacts:
            raise ValueError("LAYA checkpoint artifact list is incomplete: " + required)
    files = [manifest]
    payloads = []
    for name, expected in artifacts.items():
        if not isinstance(name, str) or not name or "/" in name or "\\" in name:
            raise ValueError("LAYA checkpoint artifact must stay in its folder")
        path = (directory / name).resolve()
        if path.parent != directory:
            raise ValueError("LAYA checkpoint artifact must stay in its folder")
        payloads.append((name, path, expected))
    missing = sorted(name for name, path, _ in payloads if not path.is_file())
    if missing:
        noun = "artifact is" if len(missing) == 1 else "artifacts are"
        raise ValueError(f"LAYA checkpoint {noun} missing: " + ", ".join(missing))
    for name, path, expected in payloads:
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("LAYA checkpoint artifact checksum failed: " + name)
        files.append(path)
    return files

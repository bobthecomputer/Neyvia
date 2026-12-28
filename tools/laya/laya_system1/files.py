"""The files of a small LAYA model: find them, and prove they are the recorded ones.

Needs nothing but Python, so any Python 3 can check or install a pack.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

NEEDED = ("embedding.npy", "head.npz", "tokenizer.json")


def file_sha256(path):
    hasher = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def describe(directory, name=None):
    """Find the model in a folder of either layout: (folder, settings, checksums, manifest path)."""
    directory = Path(directory).resolve(strict=True)
    path = directory / "model.json"
    if path.is_file():
        try:
            spec = json.loads(path.read_text(encoding="utf-8"))
        except RecursionError as exc:
            raise ValueError("model.json is not a LAYA model description") from exc
        if not isinstance(spec, dict) or not all(isinstance(spec.get(key), dict) for key in ("settings", "artifact_sha256")) \
                or not isinstance(spec.get("name"), str):
            raise ValueError("model.json is not a LAYA model description")
        if spec.get("schema") != "neyvia.laya-small@1":
            raise ValueError("Unknown LAYA model format; update Neyvia")
        if name and spec["name"] != name:
            raise ValueError(f"This folder holds the LAYA model {spec['name']}, not {name}")
        return directory, spec["name"], spec["settings"], spec["artifact_sha256"], path
    candidates = json.loads((directory / "evidence/r5/candidates.json").read_text(encoding="utf-8"))
    selected = [row for row in candidates.values() if row["label"] == (name or "g3-c2")]
    if len(selected) != 1:
        raise ValueError("Select one existing LAYA model")
    genes = selected[0]["architecture"]["execution_genes"]
    used = ("lexical_mix", "early_exit_margin", "chunk_cap")  # in this order, so a pack is always built the same
    extra = {key: value for key, value in genes.items() if key not in {*used, "teacher_weight"} and value}
    if extra:
        raise ValueError("This LAYA model uses parts Neyvia no longer runs: " + ", ".join(sorted(extra)))
    folder = (directory / selected[0]["model"]).resolve(strict=True)
    if not folder.is_relative_to(directory):
        raise ValueError("The selected checkpoint must remain inside the LAYA project")
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("source_split") != "train" or not manifest.get("fitting_case_ids"):
        raise ValueError("A completed train-only model manifest is required")
    return folder, selected[0]["label"], {key: genes[key] for key in used}, manifest["artifact_sha256"], path


def verify(folder, checksums):
    """Every file the model reads must be present and unchanged."""
    missing = [name for name in NEEDED if not (folder / name).is_file()]
    if missing:
        raise FileNotFoundError("LAYA model files are missing: " + ", ".join(missing))
    for name in NEEDED:
        if file_sha256(folder / name) != checksums.get(name):
            raise ValueError("LAYA model checksum failed: " + name)

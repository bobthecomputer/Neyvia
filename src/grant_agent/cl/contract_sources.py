"""Compile proof declarations independently, retaining their original order and data."""
from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import lru_cache


@lru_cache(maxsize=512)
def _definitions(text: str):
    # The cache is indexed by the exact source content (Python caches the
    # string hash). Equality guards collisions, including deliberate ones.
    return tuple(json.loads(line[10:]) for line in text.splitlines() if line.startswith("-- @proof "))


@lru_cache(maxsize=512)
def _decode_image(text: str):
    return json.loads(text)


def _read(path, sealed):
    if path.suffix == ".cl":
        raw = path.read_bytes()
        if sealed:
            image = sealed.get(hashlib.sha256(raw).hexdigest())
            if image is not None:
                return deepcopy(_decode_image(image))
        return deepcopy(_definitions(raw.decode("utf-8")))
    return deepcopy(_decode_image(path.read_text(encoding="utf-8")))


def inventory(root):
    manuals = sorted((root / "manuals/cl").glob("*.cl"))
    files = [p for p in sorted((root / "config/proofs").glob("*.json")) if p.name != "test-inventory.json"]
    from ..neyvia_manuals import REPO, verified_local_seal
    sealed = verified_local_seal().get("proofDeclarations", {}) if root.resolve() == REPO else {}
    contracts, manifests = {}, {}
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="cl-declarations") as pool:
        for path, data in zip(manuals + files, pool.map(lambda path: _read(path, sealed), manuals + files)):
            source = path.relative_to(root).as_posix()
            if path.suffix == ".cl":
                for row in data:
                    if row["id"] in contracts:
                        raise ValueError("Duplicate authored proof: " + row["id"])
                    contracts[row["id"]] = {**row, "source": source}
            elif data.get("area"):
                manifests[data["area"]] = {**data, "_source": source}
                for row in data.get("contracts", []):
                    if row["id"] in contracts:
                        contracts[row["id"]].setdefault("areas", []).append(data["area"])
    return contracts, manifests

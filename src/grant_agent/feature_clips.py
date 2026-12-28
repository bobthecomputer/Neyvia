"""One manifest for the demo clips of the plan 40 features (idea 57): every feature ID has a clip, evidence links or
an explicit missing status.

A clip counts only with its recording receipt (project_preview.record_clip or a proof driver writing the same
schema): the file must exist, its bytes must hash to the receipt, it must have recorded steps and a non-blank last
frame. A file on its own, or a receipt whose file changed, is not a clip.

  python -m grant_agent.feature_clips --tally <sixty-tally.md> --clips <dir> [--clips <dir>...] --evidence <json> --out <json>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

ROW = re.compile(r"^\|\s*(\d{1,2})\s*\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|")


def features(tally: Path) -> list[dict]:
    rows = []
    for line in Path(tally).read_text(encoding="utf-8").splitlines():
        match = ROW.match(line)
        if match:
            rows.append({"id": int(match.group(1)), "idea": match.group(2).strip(), "tallyState": match.group(3).replace("*", "").strip()})
    return sorted({row["id"]: row for row in rows}.values(), key=lambda row: row["id"])


def verified_clip(receipt_path: Path) -> tuple[dict | None, str]:
    """The receipt if its clip is real and unchanged, else None with the reason."""
    try:
        receipt = json.loads(Path(receipt_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return None, f"unreadable receipt: {error}"
    if receipt.get("schema") != "neyvia.demo-clip.v1":
        return None, "not a demo clip receipt"
    media = Path(receipt_path).with_name(str(receipt.get("file") or ""))
    if not receipt.get("file") or not media.is_file():
        return None, "the clip file is missing"
    if hashlib.sha256(media.read_bytes()).hexdigest() != receipt.get("sha256"):
        return None, "the clip file no longer matches its receipt"
    if not receipt.get("steps"):
        return None, "the receipt records no interaction steps"
    if receipt.get("posterBlank"):
        return None, "the clip ends on a blank frame"
    return {**receipt, "path": str(media), "receiptPath": str(receipt_path)}, ""


def evidence_link(link: str, base: Path | None = None) -> dict:
    """An evidence link ("<path>[#part] (what it is)") resolved to a file that exists now, with its hash; else broken."""
    text = str(link).split(" (", 1)[0].strip()
    path = Path(text.split("#", 1)[0])
    if not path.is_absolute() and base is not None:
        path = Path(base) / path
    if path.is_file():
        return {"link": link, "path": str(path), "present": True, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    return {"link": link, "path": str(path), "present": False}


def build(tally: Path, clip_dirs: list[Path], evidence: dict, base: Path | None = None) -> dict:
    clips, refused = {}, []
    for folder in clip_dirs:
        for receipt_path in sorted(Path(folder).glob("clip-*.json")) if Path(folder).exists() else []:
            receipt, why = verified_clip(receipt_path)
            if receipt is None:
                refused.append({"receipt": str(receipt_path), "why": why})
                continue
            for feature in re.findall(r"\d{1,2}", str(receipt.get("featureId") or "")):
                clips.setdefault(int(feature), []).append(receipt)
    rows = []
    for feature in features(tally):
        own = clips.get(feature["id"], [])
        checked = [evidence_link(link, base) for link in evidence.get(str(feature["id"]), []) if link]
        links = [row for row in checked if row["present"]]
        broken = [row["link"] for row in checked if not row["present"]]
        status = "clip" if own else "evidence-only" if links else "missing"
        rows.append({**feature, "status": status,
                     "clips": [{"id": clip["id"], "path": clip["path"], "receipt": clip["receiptPath"], "sha256": clip["sha256"],
                                "seconds": clip.get("seconds"), "label": clip.get("label"), "build": clip.get("build"),
                                "recordedAt": clip.get("recordedAt")} for clip in own],
                     "evidence": links, "brokenEvidence": broken,
                     "missing": None if status == "clip" else ("No clip recorded yet; evidence links only." if links
                                                                else "No clip, and the evidence links do not resolve: " + "; ".join(broken) if broken
                                                                else "No clip and no evidence link supplied yet.")})
    counts = {state: sum(row["status"] == state for row in rows) for state in ("clip", "evidence-only", "missing")}
    return {"schema": "neyvia.feature-clips.v1", "builtAt": time.time(), "features": len(rows), "counts": counts,
            "rows": rows, "refusedReceipts": refused}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tally", type=Path, required=True)
    parser.add_argument("--clips", type=Path, action="append", default=[])
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    evidence = json.loads(args.evidence.read_text(encoding="utf-8")) if args.evidence else {}
    manifest = build(args.tally, args.clips, evidence, base=Path.cwd())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(json.dumps(manifest["counts"]), "of", manifest["features"], "->", args.out)


if __name__ == "__main__":
    main()

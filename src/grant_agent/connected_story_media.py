"""Remember the immutable image/clip version first observed at each Story step.

A screenshot filename may be overwritten as work progresses. Older moments must
not silently become the newest picture. The snapshots already belong to run view;
this small index preserves their association across polls and service restarts.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import threading

from .state_recovery import read_saved

_indexes = {}
_lock = threading.Lock()


def bind(root: Path, session_id: str, assets: list[dict], grants: dict[str, str], *, item_ids: set | None = None) -> list[dict]:
    root = Path(root).resolve()
    key = (str(root), session_id)
    target = root / ".agent_control/run-view/story-media" / (hashlib.sha256(session_id.encode()).hexdigest() + ".json")
    media_root = root / ".agent_control/run-view/media"
    def snapshot_of(known):
        if (isinstance(known, dict) and isinstance(known.get("asset"), dict)
                and re.fullmatch(r"[a-f0-9]{64}", str(known["asset"].get("mediaRef") or ""))
                and re.fullmatch(r"[a-f0-9]{64}\.(?:png|jpe?g|webp|gif|bmp|mp4|webm|mov|m4v)", str(known.get("snapshot") or ""))):
            path = media_root / known["snapshot"]
            if path.is_file():
                return path
        return None
    with _lock:
        index, held = _indexes.get(key), False
        if index is None:
            try:
                index = read_saved(target, root, "Some earlier pictures in one chat may be missing from its story. The chat itself is kept.") or {}
                _indexes[key] = index
            except OSError:
                index, item_ids, held = {}, None, True  # cannot be read right now: show what is there and save nothing
        changed, result, emitted = False, [], set()
        for asset in assets:
            ref = asset.get("mediaRef")
            if not ref or ref not in grants:
                continue
            for item_id in asset.get("itemIds") or [asset.get("itemId")]:
                identity = json.dumps([item_id, asset.get("path")], ensure_ascii=False)
                emitted.add(identity)
                known = index.get(identity)
                snapshot = snapshot_of(known)
                if snapshot:
                    grants[known["asset"]["mediaRef"]] = str(snapshot)
                    result.append({**known["asset"], "itemIds": [item_id]})
                    continue
                # A stale thumbnail must not be paired with a preserved full image.
                saved = {k: v for k, v in asset.items() if k not in ("itemIds", "_stat", "thumbRef")}
                saved["thumbRef"] = None
                index[identity] = {"snapshot": Path(grants[ref]).name, "asset": saved}
                result.append({**saved, "itemIds": [item_id]})
                changed = True
        # A temporary screenshot can be removed after inspection. Its recorded
        # bytes still belong to the moment as long as that step is in this chat.
        if item_ids is not None:
            for identity, known in index.items():
                if identity in emitted:
                    continue
                try:
                    item_id, _ = json.loads(identity)
                except (ValueError, TypeError):
                    continue
                snapshot = snapshot_of(known) if item_id in item_ids else None
                if snapshot:
                    grants[known["asset"]["mediaRef"]] = str(snapshot)
                    result.append({**known["asset"], "itemIds": [item_id]})
        if changed and not held:
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(f".{threading.get_ident()}.tmp")
            temporary.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, target)
        return result

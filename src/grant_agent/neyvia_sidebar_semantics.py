"""Local CPU sentence embeddings with explicit availability and bounded caches."""
from __future__ import annotations
import hashlib
import importlib.util
import json
import threading
from functools import lru_cache
from pathlib import Path

from .sidebar_model_assets import MODEL_ID, ensure_model, model_path, validate
_lock = threading.Lock()
_models = {}

def _source_stamp(path):
    from .sidebar_model_assets import FILES
    return tuple((name, (path / name).stat().st_size, (path / name).stat().st_mtime_ns,
                  (path / name).stat().st_ctime_ns) for name in ('receipt.json', *FILES))


@lru_cache(maxsize=4)
def _validated_identity(directory, stamp):
    path = Path(directory)
    receipt = validate(path)
    receipt_bytes = (path / 'receipt.json').read_bytes()
    identities = [(row['file'], row['size'], row['sha256']) for row in receipt['files']]
    identity = hashlib.sha256(json.dumps([str(path), hashlib.sha256(receipt_bytes).hexdigest(), identities],
                                         sort_keys=True).encode()).hexdigest()
    if _source_stamp(path) != stamp:
        raise ValueError('Sidebar model changed while validating')
    return path, receipt, identity


def source_identity():
    """Validate pinned bytes once per size/mtime/ctime snapshot; changes rehash."""
    path = model_path()
    return _validated_identity(str(path), _source_stamp(path))


def can_run():
    """Whether this PC has the two libraries the model runs on. Neyvia does not install them itself."""
    return all(importlib.util.find_spec(name) is not None for name in ('torch', 'transformers'))


def encode(service, texts):
    if not can_run():  # before the model is fetched: 92 MB it could not use
        raise RuntimeError('Grouping chats by subject needs PyTorch and Transformers, which are not on this PC')
    if not (model_path() / 'receipt.json').is_file():
        ensure_model()
    path, receipt, identity = source_identity()
    cache_key = (str(path), identity)
    with _lock:
        if cache_key not in _models:
            # No remote code or download. Source bytes are bound to this cache entry.
            import torch
            from transformers import AutoModel, AutoTokenizer
            torch.set_num_threads(min(4, torch.get_num_threads()))
            _models[cache_key] = (AutoTokenizer.from_pretrained(path, local_files_only=True, token=False),
                                  AutoModel.from_pretrained(path, local_files_only=True, token=False, trust_remote_code=False).cpu().eval())
        tokenizer, model = _models[cache_key]
        import torch
        vectors = []
        for start in range(0, len(texts), 16):
            batch = tokenizer(texts[start:start + 16], padding=True, truncation=True, max_length=256, return_tensors='pt')
            with torch.inference_mode():
                output = model(**batch).last_hidden_state
                mask = batch['attention_mask'].unsqueeze(-1).float()
                pooled = (output * mask).sum(1) / mask.sum(1).clamp(min=1)
                vectors.extend(torch.nn.functional.normalize(pooled, p=2, dim=1).tolist())
    if source_identity()[2] != identity:
        raise ValueError('Sidebar model changed while encoding')
    return vectors, {'id': receipt['id'], 'revision': receipt['revision'], 'device': 'cpu',
                     'sourceDigest': identity}

def similarity(a, b):
    return sum(x*y for x, y in zip(a, b))

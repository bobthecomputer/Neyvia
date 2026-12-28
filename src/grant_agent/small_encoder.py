"""Sentence meaning vectors without Torch (plan 41, idea 25).

The sidebar already ships a pinned MiniLM model (sidebar_model_assets.py) and runs it through Torch, which costs about
a gigabyte and several seconds the first time. Tool search runs on every "which tool?" question, so it needs the same
vectors cheaply: this runs the same six-layer model with numpy only (about 90 MB of weights, a few milliseconds per
short sentence). It never downloads anything; when the pinned files are missing it says so and callers fall back to
word matching.
"""

from __future__ import annotations

import hashlib
import json
import struct
import threading
from pathlib import Path

import numpy as np

_LOCK = threading.Lock()
_MODEL: dict | None = None
_ERROR: str | None = None


def _weights(path: Path) -> dict[str, np.ndarray]:
    with open(path, "rb") as handle:
        size = struct.unpack("<Q", handle.read(8))[0]
        header = json.loads(handle.read(size))
        data = handle.read()
    out = {}
    for name, info in header.items():
        if name == "__metadata__" or info.get("dtype") != "F32":
            continue
        start, end = info["data_offsets"]
        out[name] = np.frombuffer(data[start:end], dtype=np.float32).reshape(info["shape"])
    return out


def load() -> dict | None:
    """The model, loaded once. None when the pinned files are not on this PC."""
    global _MODEL, _ERROR
    if _MODEL is not None or _ERROR is not None:
        return _MODEL
    with _LOCK:
        if _MODEL is not None or _ERROR is not None:
            return _MODEL
        try:
            from tokenizers import Tokenizer
            from .sidebar_model_assets import model_path
            folder = model_path()
            if not (folder / "receipt.json").is_file():
                raise FileNotFoundError("the pinned sentence model is not installed")
            config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
            tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
            tokenizer.no_padding()
            tokenizer.enable_truncation(max_length=128)
            weights = _weights(folder / "model.safetensors")
            stamp = hashlib.sha256((folder / "receipt.json").read_bytes()).hexdigest()[:16]
            _MODEL = {"tok": tokenizer, "w": weights, "layers": int(config["num_hidden_layers"]),
                      "heads": int(config["num_attention_heads"]), "eps": float(config["layer_norm_eps"]), "id": stamp}
        except (OSError, ValueError, KeyError, ImportError) as exc:
            _ERROR = f"{type(exc).__name__}: {exc}"
    return _MODEL


def unavailable_reason() -> str | None:
    load()
    return _ERROR


def _norm(x: np.ndarray, gamma: np.ndarray, beta: np.ndarray, eps: float) -> np.ndarray:
    mean = x.mean(-1, keepdims=True)
    var = ((x - mean) ** 2).mean(-1, keepdims=True)
    return (x - mean) / np.sqrt(var + eps) * gamma + beta


def _gelu(x: np.ndarray) -> np.ndarray:
    from math import sqrt
    # Exact GELU through erf, as BERT uses; numpy has no erf, so use the standard high-accuracy approximation.
    z = x / sqrt(2.0)
    t = 1.0 / (1.0 + 0.3275911 * np.abs(z))
    poly = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))))
    erf = np.sign(z) * (1.0 - poly * np.exp(-z * z))
    return 0.5 * x * (1.0 + erf)


def _one(model: dict, text: str) -> np.ndarray:
    w, eps, heads = model["w"], model["eps"], model["heads"]
    ids = model["tok"].encode(text).ids
    n = len(ids)
    x = (w["embeddings.word_embeddings.weight"][ids] + w["embeddings.position_embeddings.weight"][:n]
         + w["embeddings.token_type_embeddings.weight"][0])
    x = _norm(x, w["embeddings.LayerNorm.weight"], w["embeddings.LayerNorm.bias"], eps)
    width = x.shape[1]
    step = width // heads
    for layer in range(model["layers"]):
        p = f"encoder.layer.{layer}."
        q = x @ w[p + "attention.self.query.weight"].T + w[p + "attention.self.query.bias"]
        k = x @ w[p + "attention.self.key.weight"].T + w[p + "attention.self.key.bias"]
        v = x @ w[p + "attention.self.value.weight"].T + w[p + "attention.self.value.bias"]
        q = q.reshape(n, heads, step).transpose(1, 0, 2)
        k = k.reshape(n, heads, step).transpose(1, 0, 2)
        v = v.reshape(n, heads, step).transpose(1, 0, 2)
        scores = q @ k.transpose(0, 2, 1) / np.sqrt(step)
        scores = np.exp(scores - scores.max(-1, keepdims=True))
        scores /= scores.sum(-1, keepdims=True)
        attended = (scores @ v).transpose(1, 0, 2).reshape(n, width)
        attended = attended @ w[p + "attention.output.dense.weight"].T + w[p + "attention.output.dense.bias"]
        x = _norm(x + attended, w[p + "attention.output.LayerNorm.weight"], w[p + "attention.output.LayerNorm.bias"], eps)
        hidden = _gelu(x @ w[p + "intermediate.dense.weight"].T + w[p + "intermediate.dense.bias"])
        hidden = hidden @ w[p + "output.dense.weight"].T + w[p + "output.dense.bias"]
        x = _norm(x + hidden, w[p + "output.LayerNorm.weight"], w[p + "output.LayerNorm.bias"], eps)
    pooled = x.mean(0)
    return pooled / max(float(np.linalg.norm(pooled)), 1e-9)


def encode(texts: list[str]) -> np.ndarray | None:
    """Unit-length meaning vectors, one row per text; None when the model is not available."""
    model = load()
    if model is None:
        return None
    return np.stack([_one(model, str(text)) for text in texts]) if texts else np.zeros((0, 384), dtype=np.float32)


def identity() -> str | None:
    model = load()
    return model["id"] if model else None

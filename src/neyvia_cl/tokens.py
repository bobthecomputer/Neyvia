"""CL token measurements. Claude estimates are never reported as exact counts."""
from __future__ import annotations

import hashlib
import os
import tempfile
from base64 import b64decode
from functools import lru_cache
from math import ceil
from pathlib import Path
from typing import Any

# OpenAI's public token table, shipped beside this file. tiktoken names its own copies by the hash of the download address.
_TABLE = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
_CACHED = hashlib.sha1(b"https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken").hexdigest()
_PATTERN = "|".join((
    r"[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]*[\p{Ll}\p{Lm}\p{Lo}\p{M}]+(?i:'s|'t|'re|'ve|'m|'ll|'d)?",
    r"[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]+[\p{Ll}\p{Lm}\p{Lo}\p{M}]*(?i:'s|'t|'re|'ve|'m|'ll|'d)?",
    r"\p{N}{1,3}", r" ?[^\s\p{L}\p{N}]+[\r\n/]*", r"\s*[\r\n]+", r"\s+(?!\S)", r"\s+"))
_SPECIAL = {"<|endoftext|>": 199999, "<|endofprompt|>": 200018}


def _table() -> bytes | None:
    """The table from this PC, or None. Never from the network: a chat with a model on this PC works offline too."""
    folders = (os.environ.get("TIKTOKEN_CACHE_DIR"), os.environ.get("DATA_GYM_CACHE_DIR"), os.path.join(tempfile.gettempdir(), "data-gym-cache"))
    for path in (Path(__file__).with_name("o200k_base.tiktoken"), *(Path(folder) / _CACHED for folder in folders if folder)):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if hashlib.sha256(data).hexdigest() == _TABLE:
            return data
    return None


@lru_cache(maxsize=1)
def _o200k():
    """The exact counter, or None where this PC has no table or no tiktoken: counts are then estimates, never a failed chat."""
    data = _table()
    if data is None:
        return None
    try:
        import tiktoken
    except ImportError:
        return None
    ranks = {b64decode(token): int(rank) for token, rank in (line.split() for line in data.splitlines() if line)}
    return tiktoken.Encoding(name="o200k_base", pat_str=_PATTERN, mergeable_ranks=ranks, special_tokens=dict(_SPECIAL))


def exact() -> bool:
    """Whether o200k counts are exact here. A limit that refuses must not refuse on an estimate."""
    return _o200k() is not None


def count_tokens(text: str, tokenizer: str = "o200k") -> int:
    """Count text only, excluding provider message wrappers and hidden context.

    Claude's tokenizer is not publicly available locally. Its deliberately
    labelled estimate uses UTF-8 bytes / 3.5; provider usage is authoritative.
    o200k uses the same estimate, which runs a little high, where exact() is False.
    """
    if not text and tokenizer in {"o200k", "o200k_base", "claude", "claude_approx"}:
        return 0
    if tokenizer in {"o200k", "o200k_base"}:
        encoding = _o200k()
        if encoding is not None:
            return len(encoding.encode(text, disallowed_special=()))
        tokenizer = "claude_approx"
    if tokenizer in {"claude", "claude_approx"}:
        return ceil(len(text.encode("utf-8")) / 3.5)
    raise ValueError(f"Unknown tokenizer: {tokenizer}")


def measure_tokens(text: str) -> dict[str, Any]:
    return {
        "characters": len(text),
        "utf8_bytes": len(text.encode("utf-8")),
        "o200k_tokens": count_tokens(text),
        "o200k_method": "tiktoken o200k_base; exact text encoding" if exact() else
                        "approximation: ceil(UTF-8 bytes / 3.5); the o200k table is not on this PC",
        "claude_approx_tokens": count_tokens(text, "claude_approx"),
        "claude_method": "approximation: ceil(UTF-8 bytes / 3.5); not a Claude tokenizer or billing count",
        "scope": "text only; excludes provider wrappers and hidden context",
    }

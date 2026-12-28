"""What fills a chat's context window, split only the ways an app reports it or Neyvia can count it.

Each part is {"group", "id", "tokens", "estimated"}:

  group "cache"    how the provider served the latest request: re-read from its cache ("cached"), written to
                   its cache this request ("cache_write"), read fresh ("fresh"), and, where the app counts the
                   reply inside its context figure (Codex), the latest reply ("output"). Provider-reported.
  group "content"  what the prompt is made of: Neyvia's instructions, its manuals, tool definitions and the
                   conversation. Only Neyvia's own runs know this; the first three are Neyvia's text estimate
                   (estimated=True) and the conversation is the provider's total minus them.

A group is kept only when its parts add up exactly to the reported total, so a client never draws a split
the numbers do not support. The UI (nxChatCardsModel.contextRing) names the parts.
"""
from __future__ import annotations

from typing import Any

CACHE_IDS = ("cached", "cache_write", "fresh", "output")
CONTENT_IDS = ("instructions", "manuals", "tools", "conversation")


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _group(group: str, used: int | None, pairs: list[tuple[str, int | None]], *, estimated: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """The group's non-empty parts, or [] when any is missing or they do not sum to used."""
    if _count(used) is None or used <= 0 or any(_count(tokens) is None for _, tokens in pairs):
        return []
    if sum(tokens for _, tokens in pairs) != used:
        return []
    return [{"group": group, "id": key, "tokens": tokens, "estimated": key in estimated} for key, tokens in pairs if tokens]


def claude_parts(usage: Any) -> list[dict[str, Any]] | None:
    """Anthropic usage: context = input (fresh) + cache reads + cache writes (claude_items.context_used)."""
    if not isinstance(usage, dict) or _count(usage.get("input_tokens")) is None:
        return None
    read, write = _count(usage.get("cache_read_input_tokens")) or 0, _count(usage.get("cache_creation_input_tokens")) or 0
    fresh = usage["input_tokens"]
    return _group("cache", fresh + read + write, [("cached", read), ("cache_write", write), ("fresh", fresh)]) or None


def codex_parts(last: Any, used: int | None) -> list[dict[str, Any]] | None:
    """Codex app-server tokenUsage.last: totalTokens = inputTokens (cachedInputTokens inside it) + outputTokens."""
    if not isinstance(last, dict):
        return None
    input_tokens, cached, output = _count(last.get("inputTokens")), _count(last.get("cachedInputTokens")), _count(last.get("outputTokens"))
    if input_tokens is None or output is None or cached is None or cached > input_tokens:
        return None
    return _group("cache", used, [("cached", cached), ("fresh", input_tokens - cached), ("output", output)]) or None


def opencode_parts(tokens: Any) -> tuple[int | None, list[dict[str, Any]] | None]:
    """OpenCode's step-finish tokens: the next request carries cache reads + cache writes + fresh input + the reply.
    Reasoning is not resent, so it is left out. Returns (used, parts)."""
    if not isinstance(tokens, dict):
        return None, None
    cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
    pairs = [("cached", _count(cache.get("read")) or 0), ("cache_write", _count(cache.get("write")) or 0),
             ("fresh", _count(tokens.get("input"))), ("output", _count(tokens.get("output")) or 0)]
    if pairs[2][1] is None:
        return None, None
    used = sum(value for _, value in pairs)
    return (used or None), (_group("cache", used, pairs) or None)


def native_parts(input_tokens: Any, cached: Any, *, instructions: int | None = None, manuals: int | None = None,
                 tools: int | None = None) -> list[dict[str, Any]] | None:
    """A Neyvia run: the provider's cached/fresh split, plus what the prompt holds as Neyvia counted it.
    The content group is dropped when Neyvia's estimate of its fixed parts exceeds the provider's total."""
    if _count(input_tokens) is None or input_tokens <= 0:
        return None
    parts: list[dict[str, Any]] = []
    if _count(cached) is not None and cached <= input_tokens:
        parts += _group("cache", input_tokens, [("cached", cached), ("fresh", input_tokens - cached)])
    fixed = [("instructions", instructions), ("manuals", manuals), ("tools", tools)]
    if all(_count(tokens) is not None for _, tokens in fixed):
        rest = input_tokens - sum(tokens for _, tokens in fixed)
        if rest >= 0:
            parts += _group("content", input_tokens, [*fixed, ("conversation", rest)],
                            estimated=("instructions", "manuals", "tools"))
    return parts or None


def clean_parts(raw: Any, used: Any) -> list[dict[str, Any]] | None:
    """Parts read back from a stored event: each group kept only if it still sums to used."""
    if not isinstance(raw, list) or _count(used) is None:
        return None
    kept: list[dict[str, Any]] = []
    for group, ids in (("cache", CACHE_IDS), ("content", CONTENT_IDS)):
        rows = [row for row in raw if isinstance(row, dict) and row.get("group") == group and row.get("id") in ids]
        if rows and sum(_count(row.get("tokens")) or 0 for row in rows) == used and all(_count(row.get("tokens")) for row in rows):
            kept += [{"group": group, "id": row["id"], "tokens": row["tokens"], "estimated": row.get("estimated") is True} for row in rows]
    return kept or None

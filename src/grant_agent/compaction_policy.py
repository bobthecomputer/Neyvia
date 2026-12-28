"""Route-specific context admission. Pricing never silently becomes a stop budget."""
from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass
from pathlib import Path


def estimate_tokens(value):
    """Conservative text estimate, explicitly not a model tokenizer.

    Non-ASCII bytes are counted separately so a CJK/emoji payload cannot inherit
    an English characters-per-token assumption. Provider usage replaces the
    estimate for an unchanged prefix once it is available.
    """
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    ascii_count = sum(ord(c) < 128 for c in text)
    return math.ceil(ascii_count / 3) + len(text.encode("utf-8")) - ascii_count + 8


def _positive(value):
    return value if type(value) is int and value > 0 else None


def _read(path):
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def price_threshold(cost):
    """Use explicit tier sizes, never infer 200K from a legacy alias key."""
    thresholds = []
    for row in cost.get("tiers", []):
        if not isinstance(row, dict):
            continue
        tier = row.get("tier", {})
        size = _positive(tier.get("size")) if isinstance(tier, dict) else None
        if not size or tier.get("type") != "context":
            continue
        if any(type(row.get(key)) in (int, float) and type(cost.get(key)) in (int, float)
               and row[key] > cost[key] for key in ("input", "output", "cache_read", "cache_write")):
            thresholds.append(size)
    return min(thresholds, default=None)


# Window sizes Neyvia can stand behind: an owner's explicit route override or the models.dev catalog entry. The
# DeepSeek bootstrap and the 32,768 fallback still steer compaction, but the window they assume is not known.
KNOWN_WINDOW_SOURCES = frozenset({"route-override", "models.dev-cache"})


# What Neyvia knows of the offered models without asking anyone: context, input limit, most output tokens, and whether that is
# the model's whole window. A model that is not here keeps the careful 32,768.
_OPENAI = {"context": 400_000, "input": 272_000, "output": 128_000}
_DEEPSEEK = {"context": 1_000_000, "output": 384_000}
DOCUMENTED_WINDOWS = {
    # Published on OpenAI's model pages.
    **{("openai", model): (_OPENAI, True) for model in (
        "gpt-5", "gpt-5-mini", "gpt-5.1", "gpt-5.2", "gpt-5.2-codex", "gpt-5.3-codex")},
    # At least this much: OpenAI's price list (config/model_prices.json) has a price for requests over 272,000 input tokens of
    # these. Their window is larger, but from there on a person's key pays about twice as much for every token.
    **{(company, model): (_OPENAI, False) for company, models in (
        ("openai", ("gpt-5.4", "gpt-5.5", "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-6-sol", "gpt-6-luna", "gpt-6-astra", "gpt-6.1-sol")),
        ("opencode-go", ("gpt-5.6-luna",))) for model in models},
    # Published on Google's model pages; for every listed model Google's own list on this computer says it too, and counts first.
    **{("google", model): ({"context": 1_048_576, "output": 65_536}, True) for model in (
        "gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.1-pro-preview")},
    # config/model_prices.json, from Moonshot's price page.
    ("opencode-go", "kimi-k3"): ({"context": 1_048_576}, True),
    ("opencode-go", "kimi-k2.7-code"): ({"context": 262_144}, True),
    ("opencode-go", "kimi-k2.6"): ({"context": 262_144}, True),  # published by Moonshot
    ("opencode-go", "glm-5.1"): ({"context": 200_000, "output": 128_000}, True),  # published by Z.ai
    # config/model_prices.json: DeepSeek serves this name with V4.1 Flash, whose size stands below.
    ("opencode-go", "deepseek-v4-flash"): (_DEEPSEEK, False),
}
_CATALOG_NAMES = {"openai-codex": "openai", "gemini": "google"}  # Neyvia's provider names, as the public lists call them


def _listed_by_google(roots, model):
    """The sizes in Google's own model list, read when the key was saved or the account signed in."""
    for root in roots:
        for row in _read(root / ".agent_control/google_gemini/models.json").get("models") or []:
            if isinstance(row, dict) and row.get("model") == model and _positive(row.get("input")):
                return {"context": row["input"], "output": row.get("output")}
    return None


COMPACT_AT_TOKENS = 400_000


@dataclass
class CompactionPolicy:
    route: str
    context_tokens: int
    input_limit: int
    output_reserve: int
    mode: str = "capacity"
    price_tier: int | None = None
    source: str = "unknown-model-conservative-fallback"
    fetched_at: str = ""
    compact_at: int | None = COMPACT_AT_TOKENS  # None: no ceiling (a chat's config "compactAtTokens": null)

    @property
    def window_known(self):
        return self.source in KNOWN_WINDOW_SOURCES or self.source.startswith("documented-window")

    @property
    def capacity_trigger(self):
        # 11 Nov (Paul): compact at about 400k tokens even on 1M-token routes. Past that, turns get slow and costly,
        # and a fold of 850k tokens is too much for a small model to summarise correctly in one go.
        return max(1, min(int(self.context_tokens * .85), self.input_limit,
                          self.context_tokens - self.output_reserve, self.compact_at or 10**12))

    @property
    def trigger(self):
        if self.mode == "avoid-price-increase" and self.price_tier:
            return min(self.capacity_trigger, int(self.price_tier * .90))
        return self.capacity_trigger

    @property
    def target(self):
        # Leave useful room for further tool rounds instead of compacting again
        # after the very next result. This is a token target, not a record count.
        return int(self.trigger * .65)

    @property
    def keep_limit(self):
        """Verbatim budget of the portable MCP keep-list (native compaction no longer pins records)."""
        return max(1, min(16_000, self.target // 3))

    @property
    def tail_tokens(self):
        # 11 Nov redo: a pass keeps only a small verbatim tail (Codex keeps ~20k of user turns, OpenCode ~40k of tool
        # output). Keeping 65% of the trigger verbatim meant a 400k pass could never go below ~190k.
        return max(8_000, min(64_000, int(self.trigger * .15)))

    @property
    def fold_every(self):
        """Faded-but-unfolded history (estimated tokens) that earns one more model fold, never a call per turn."""
        return max(24_000, min(160_000, int(self.trigger * .4)))

    @property
    def fold_chunk(self):
        """Largest single fold request (estimated tokens of clipped records), well inside the route's input."""
        return max(8_000, min(160_000, min(self.trigger, self.input_limit, self.context_tokens - 8192) - 40_000))

    def receipt(self):
        return {"route": self.route, "mode": self.mode, "contextTokens": self.context_tokens,
                "inputLimitTokens": self.input_limit, "outputReserveTokens": self.output_reserve,
                "triggerTokens": self.trigger, "targetTokens": self.target,
                "verbatimKeepLimitTokens": self.keep_limit, "tailTokens": self.tail_tokens,
                "foldEveryTokens": self.fold_every, "foldChunkTokens": self.fold_chunk,
                "priceTierTokens": self.price_tier, "metadataSource": self.source, "windowKnown": self.window_known,
                "metadataFetchedAt": self.fetched_at,
                "reason": ("price_tier" if self.trigger < self.capacity_trigger else
                           "compact_at_ceiling" if self.compact_at and self.capacity_trigger == self.compact_at else "context_capacity"),
                "tokenMeasurement": "estimated; provider-measured unchanged prefix when available"}


def resolve_policy(root: Path, provider: str, model: str, max_output_tokens=None):
    route = f"{provider}/{model}"
    cache = _read(root / ".agent_control/provider_model_catalog.modelsdev.json")
    listed = _CATALOG_NAMES.get(provider, provider)
    raw = cache.get("catalog", {}).get(listed, {}).get("models", {}).get(model, {})
    catalog_root = Path(os.environ.get("NEYVIA_CONTEXT_CATALOG_ROOT") or root)
    if not raw and catalog_root != root:
        cache = _read(catalog_root / ".agent_control/provider_model_catalog.modelsdev.json")
        raw = cache.get("catalog", {}).get(listed, {}).get("models", {}).get(model, {})
    source = "models.dev-cache" if raw else "unknown-model-conservative-fallback"
    # A documented bootstrap for the current route; no cross-provider pricing
    # inference. Other routes use discovered metadata or an explicit override.
    if not raw and provider in {"opencode-go", "deepseek"} and model in {"deepseek-v4.1-flash", "deepseek-flash", "deepseek-v4-pro"}:
        raw = {"limit": {"context": 1_000_000, "output": 384_000}}
        source = "documented-deepseek-context-2026-09-28"
    if not raw and provider == "gemini" and (limit := _listed_by_google((catalog_root, root), model)):
        raw, source = {"limit": limit}, "documented-window-google-list"
    if not raw and (listed, model) in DOCUMENTED_WINDOWS:
        limit, whole = DOCUMENTED_WINDOWS[listed, model]
        raw, source = {"limit": limit}, "documented-window" if whole else "at-least-documented"
    limits = raw.get("limit") if isinstance(raw.get("limit"), dict) else {}
    cost = raw.get("cost") if isinstance(raw.get("cost"), dict) else {}
    settings = _read(catalog_root / "config/neyvia_context_policy.json")
    if catalog_root != root:
        local = _read(root / "config/neyvia_context_policy.json")
        settings = {**settings, **local, "routes": {**settings.get("routes", {}), **local.get("routes", {})}}
    overrides = settings.get("routes", {}).get(route, {})
    local_window = os.environ.get("NEYVIA_LOCAL_CONTEXT_TOKENS", "").strip()
    if provider == "local" and not _positive(overrides.get("contextTokens")) and local_window.isdigit() and int(local_window) > 0:
        # The window the local server reported for this model (local_models.py), not a guess from a public catalog.
        overrides = {**overrides, "contextTokens": int(local_window)}
    if _positive(overrides.get("contextTokens")):
        source = "route-override"
    elif not _positive(limits.get("context")):
        # A catalog entry without a context size is no better than no entry: the window below is a guess.
        source = "unknown-model-conservative-fallback"
    context = _positive(overrides.get("contextTokens")) or _positive(limits.get("context")) or 32_768
    input_limit = min(context, _positive(overrides.get("inputLimitTokens")) or _positive(limits.get("input")) or context)
    # When the caller did not select an output budget, reserve and actually
    # send this maximum to the SDK. Reservation must match the request.
    # 21 Nov: was context // 10 with a 4096 floor, so long file writes were cut off. A quarter of the window,
    # 4096 at least and 64k at most, within the model's own output limit.
    reserve = max_output_tokens or min(_positive(limits.get("output")) or 32_000,
                                      max(4096, min(64_000, context // 4)))
    mode = overrides.get("mode", settings.get("mode", "capacity"))
    if mode not in {"capacity", "avoid-price-increase"}:
        raise ValueError("Compaction mode must be capacity or avoid-price-increase")
    if reserve >= context:
        raise ValueError("Output reservation must be smaller than the model context")
    # Per chat (its own config/neyvia_context_policy.json) or global: "compactAtTokens": a number, or null for none.
    ceiling = settings.get("compactAtTokens", COMPACT_AT_TOKENS)
    if ceiling is not None and not _positive(ceiling):
        ceiling = COMPACT_AT_TOKENS
    return CompactionPolicy(route, context, input_limit, reserve, mode,
                            price_threshold(cost), source, str(cache.get("fetchedAt", "")), ceiling)


class ContextMeter:
    """Measure the full prompt, with usage-backed prefix reuse and no text saved."""
    def __init__(self, instructions, tools):
        self.overhead = estimate_tokens({"instructions": instructions, "tools": tools})
        self.last = None
        self.pending = None

    def measure(self, items):
        rows = [json.dumps(x, ensure_ascii=False, sort_keys=True) for x in items]
        result = self.overhead + sum(estimate_tokens(x) for x in rows)
        if self.last and len(rows) >= self.last[0]:
            count, digest, actual = self.last
            if hashlib.sha256("\n".join(rows[:count]).encode()).hexdigest() == digest:
                result = actual + sum(estimate_tokens(x) for x in rows[count:])
        return result

    def sent(self, items):
        rows = [json.dumps(x, ensure_ascii=False, sort_keys=True) for x in items]
        self.pending = (len(rows), hashlib.sha256("\n".join(rows).encode()).hexdigest())

    def observe(self, input_tokens):
        if self.pending and _positive(input_tokens):
            self.last = (*self.pending, input_tokens)
        self.pending = None

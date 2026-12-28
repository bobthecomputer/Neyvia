"""Token and plan-usage analytics for the Usage pane (GET /api/ui/usage).

Nothing here is a new meter. Plan windows come from the limits readers that already exist
(connected_sessions.live_limits / plan_limits). Tokens come from the records the apps already keep:
Claude Code transcripts (usage block per message), Codex rollouts (token_usage_record per model response),
OpenCode's local database (one row per assistant message) and Neyvia's own agent turns in the conversation store.
Only usage numbers, model names and timestamps are read, never message text. Per-file results are cached by
(size, mtime) so a warm call is a dictionary slice.

Counting method (checked against the sources on this PC, 19 Oct):
- Claude Code: one count per message id across all files (a streamed message repeats; a resumed session repeats
  earlier messages in its own file). A message is one API response, so it is one priced request. Output includes
  thinking tokens, as the API bills them.
- Codex: one count per model response, from token_usage_record rows (response_id, turn_id, usage), deduplicated by
  response_id across files. They also cover remote compaction requests, which get no token_count event (25 of 7,659
  responses in the 19 Oct check). Each response is attributed to its own turn's model through turn_id. A token_count
  whose usage matches no record (logs written before Codex kept records) is counted from last_token_usage and
  attributed to the turn_context in effect. Cache writes come from cache_write_input_tokens. Forked threads start
  their own count: 28 forks in the 19 Oct check repeated none of their parents' records.
- OpenCode: one count per assistant message, which is one model step (672 of 672 checked); its input excludes cache,
  so cache reads and writes are added back. Reasoning tokens count as output.
- Neyvia agent: each request in a reconciled turn receipt usage.requestUsage is priced separately. Legacy or partial
  ledgers keep the summed-turn range. A receipt without cachedInputTokens has an unknown cache split, never a zero one. Turns
  that reported no usage are counted and listed, not silently dropped.

Money: every request is priced on its own with config/model_prices.json. The long-context tier is chosen by that
request's prompt size, DeepSeek's peak or off-peak rate by its timestamp, Claude's fast mode by the speed the message
reports. Where the price depends on something the record does not report (each request's size inside a summed turn,
the speed in Codex logs, Chinese public holidays for DeepSeek, an unreported cache split), the request carries a low
and a high price, both computed from list prices, instead of a guess. A rate the price file does not hold leaves the
request unpriced and says why. Plan traffic is only ever API-equivalent; only API-key rows are billed, using recorded OpenCode cost where present,
otherwise list price. Go recorded dollars also measure local allowance consumption, never known Console-balance charges.

Billing: read from how each app is signed in now, never assumed from the model name. Codex: auth.json auth_mode and
whether an API key is set (nothing else from that file is kept), config.toml model_provider and base URL; behind a
local router, the router's own native-model list decides which models still go to chatgpt.com on the Codex sign-in.
Claude Code: ~/.claude.json oauthAccount against an API key or base URL in settings or this process's environment.
OpenCode: auth.json type per provider. Anything that cannot be read is "unknown".
"""
from __future__ import annotations

import glob
import json
import math
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .state_recovery import database_address

WINDOW_DAYS = 31
RANGES = {"day": 1, "week": 7, "month": 30}
BILLINGS = ("plan", "api", "free", "unknown")
_PRICES = Path(__file__).resolve().parents[2] / "config" / "model_prices.json"
_lock = threading.Lock()
_state: dict[str, Any] = {}
_minute_days: dict[str, str] = {}
# [input incl. cache, cache read, output, cache write 5m, cache write 1h]
_ZERO = (0, 0, 0, 0, 0)
_KINDS = ("input", "cached", "cacheWrite", "cacheWrite1h", "output")
_KIND_NAMES = {"input": "input", "cached": "cache-read", "cacheWrite": "cache-write", "cacheWrite1h": "1h cache-write", "output": "output"}
_UNKNOWN = "not on file"  # a rate a price variant changes but the price file does not hold


def _prices() -> dict[str, Any]:
    try:
        return json.loads(_PRICES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"providers": {}, "opencodeBilling": {}, "routerBilling": {}, "models": {}, "_provenance": {}}


def _day(stamp: str) -> str | None:
    """Local calendar day of an ISO timestamp, memoised per minute: midnight in India or Nepal is not on a full UTC hour."""
    key = stamp[:16]
    day = _minute_days.get(key)
    if day is None:
        try:
            day = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().date().isoformat()
        except ValueError:
            return None
        _minute_days[key] = day
    return day


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _reported(value: Any) -> int | None:
    """A count the source reported (zero included), or None when the field is absent: unknown is not zero."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


# ---------------------------------------------------------------- sources

def _scan_claude(path: str, *, timestamps: bool = False) -> dict[str, list]:
    """message id -> [day, model, input incl. cache, cache read, output, write 5m, write 1h(, stamp, extras)]; the last line of a streamed message wins."""
    with open(path, "rb") as handle:
        return _claude_rows(handle, {}, timestamps)


def _claude_rows(handle, found, timestamps):
    for line in handle:
        if b'"usage"' not in line or b'"assistant"' not in line:
            continue
        try:
            entry = json.loads(line.decode("utf-8", errors="ignore"))
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        parsed = claude_usage_entry(entry, fallback_id=len(found), timestamps=timestamps, extras=timestamps)
        if parsed:
            identity, row = parsed
            found[identity] = row
    return found


def claude_usage_entry(entry: dict, *, fallback_id=0, timestamps=False, extras=False):
    """Shared Usage/Night Shift interpretation of a real Claude assistant usage record. ``extras`` (with timestamps)
    appends what decides the price tier: {speed, tier (service_tier), geo (inference_geo)} as the message reports them."""
    message = entry.get("message")
    if entry.get("type") != "assistant" or not isinstance(message, dict) or not isinstance(message.get("usage"), dict):
        return None
    model, usage, stamp = message.get("model"), message["usage"], entry.get("timestamp")
    if not isinstance(model, str) or model.startswith("<") or not isinstance(stamp, str):
        return None
    day = _day(stamp)
    if not day:
        return None
    read, write = _int(usage.get("cache_read_input_tokens")), _int(usage.get("cache_creation_input_tokens"))
    split = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
    write_1h = min(write, _int(split.get("ephemeral_1h_input_tokens")))
    identity = str(message.get("id") or entry.get("uuid") or fallback_id)
    row = [day, model, _int(usage.get("input_tokens")) + read + write, read,
           _int(usage.get("output_tokens")), write - write_1h, write_1h]
    if not timestamps:
        return identity, row
    row.append(stamp)
    if extras:
        row.append({key: usage.get(field) if isinstance(usage.get(field), str) else None
                    for key, field in (("speed", "speed"), ("tier", "service_tier"), ("geo", "inference_geo"))})
    return identity, row


def _codex_counts(usage: dict) -> tuple[int, int, int, int]:
    inp, cached, write, out = (_int(usage.get(key)) for key in ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens"))
    # Codex reports cache reads and writes inside input_tokens; a record that says otherwise still keeps the subset rule.
    return max(inp, cached + write), cached, write, out


def _scan_codex(path: str, *, timestamps: bool = False) -> dict[str, Any]:
    """{"provider": session model_provider or None, "rows": [[day, model, input incl. cached, cached, output, cache write, 0,
    stamp, response id or None], ...]}: one row per model response (see the module notes)."""
    with open(path, "rb") as handle:
        return _codex_summary(_codex_history(handle, {}), timestamps)


def _codex_history(handle, state):
    """Keep usage events, their ordering and late turn-model bindings, never message text."""
    records = state.setdefault("records", [])
    counts = state.setdefault("counts", [])
    turn_models = state.setdefault("models", {})
    provider = state.get("provider")
    current = state.get("current", "unknown")
    previous = state.get("previous")
    for line in handle:
        if not (b'"token_usage_record"' in line or b'"token_count"' in line or b'"turn_context"' in line
                or (provider is None and b'"session_meta"' in line)):
            continue
        try:
            entry = json.loads(line.decode("utf-8", errors="ignore"))
        except ValueError:
            continue
        kind, payload = entry.get("type"), entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
        stamp = entry.get("timestamp") if isinstance(entry.get("timestamp"), str) else None
        if kind == "token_usage_record" and isinstance(payload.get("usage"), dict):
            records.append((stamp, payload.get("turn_id"), payload.get("response_id"), _codex_counts(payload["usage"]), current))
        elif kind == "event_msg" and payload.get("type") == "token_count" and isinstance(payload.get("info"), dict):
            info = payload["info"]
            total = (info.get("total_token_usage") or {}).get("total_tokens")
            if total is not None and total == previous:
                continue  # the same count re-announced
            previous = total
            if isinstance(info.get("last_token_usage"), dict):
                counts.append((stamp, _codex_counts(info["last_token_usage"]), current))
        elif kind == "turn_context":
            model = payload.get("model")
            if isinstance(model, str) and model:
                current = model
                if payload.get("turn_id"):
                    turn_models[payload["turn_id"]] = model
        elif kind == "session_meta" and provider is None:
            provider = payload.get("model_provider") if isinstance(payload.get("model_provider"), str) else None
    state.update(provider=provider, current=current, previous=previous)
    return state


def _codex_summary(state, timestamps):
    rows = []

    def emit(stamp, model, usage, response_id):
        inp, cached, write, out = usage
        day = _day(stamp) if stamp else None
        if day and (inp or out):
            rows.append([day, model, inp, cached, out, write, 0] + ([stamp, response_id] if timestamps else []))

    recorded: dict[tuple, int] = {}
    for stamp, turn_id, response_id, usage, in_effect in state["records"]:
        emit(stamp, state["models"].get(turn_id) or in_effect, usage, response_id)
        key = tuple(usage)
        recorded[key] = recorded.get(key, 0) + 1
    for stamp, usage, in_effect in state["counts"]:
        key = tuple(usage)
        if recorded.get(key):
            recorded[key] -= 1  # the same response, already counted from its record
            continue
        emit(stamp, in_effect, usage, None)
    return {"provider": state["provider"], "rows": rows}


def _opencode_rows(database: Path, since_ms: int, *, timestamps: bool = False) -> list[list]:
    """OpenCode's assistant messages: [day, provider, model, input incl. cache, cache read, output, write, 0]. Read-only; the
    credential and account tables are never touched."""
    if not database.is_file():
        return []
    rows = []
    try:
        db = sqlite3.connect(database_address(database), uri=True, timeout=2)
        try:
            query = ("SELECT time_created, json_extract(data,'$.providerID'), json_extract(data,'$.modelID'), json_extract(data,'$.tokens.input'), "
                     "json_extract(data,'$.tokens.output'), json_extract(data,'$.tokens.reasoning'), json_extract(data,'$.tokens.cache.read'), "
                     "json_extract(data,'$.tokens.cache.write'), json_extract(data,'$.cost') FROM message WHERE time_created >= ? AND json_extract(data,'$.role')='assistant'")
            for created, provider, model, inp, out, reasoning, read, write, cost in db.execute(query, (since_ms,)):
                read, write = _int(read), _int(write)
                total_in, total_out = _int(inp) + read + write, _int(out) + _int(reasoning)
                if not (total_in or total_out or _reported_cost(cost) is not None) or not model:
                    continue
                day = datetime.fromtimestamp(created / 1000, timezone.utc).astimezone().date().isoformat()
                rows.append([day, str(provider or "opencode"), str(model), total_in, read, total_out, write, 0])
                if timestamps:
                    rows[-1].extend([datetime.fromtimestamp(created / 1000, timezone.utc).isoformat(), _reported_cost(cost)])
        finally:
            db.close()
    except (sqlite3.Error, OSError, ValueError):
        return []
    return rows


def _reported_cost(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else None


# Checked on opencode 1.19.3 (20 Oct): `opencode stats`, the `opencode serve` API (162 paths) and the local database expose no
# remaining Go quota. The only thing the provider itself says is a refusal when a limit is hit, which OpenCode stores on the
# failed assistant message (error text, status, response headers). Those refusals override the local sums; nothing else does.
GO_PROVIDER_CHECK = "OpenCode shows no remaining Go quota (checked: opencode stats, its server API, its database)."
_GO_LIMIT_TEXT = re.compile(r"limit|quota|usage exceeded|account_rate_limit|free_tier_limit", re.I)
_GO_WINDOW_TEXT = (("5h", re.compile(r"5[ -]?h|five[ -]?hour|hourly", re.I)), ("7d", re.compile(r"week|7[ -]?d", re.I)),
                   ("30d", re.compile(r"month|30[ -]?d", re.I)))


def go_refusals(database: Path, since_ms: int) -> list[dict]:
    """OpenCode Go's own limit refusals stored on failed assistant messages: model, time, status, the provider's message,
    the window it names and its reset time when the headers carry one. Read-only; only the message table's error is read."""
    if not database.is_file():
        return []
    found = []
    try:
        db = sqlite3.connect(database_address(database), uri=True, timeout=2)
        try:
            query = ("SELECT time_created, json_extract(data,'$.modelID'), json_extract(data,'$.error') FROM message "
                     "WHERE time_created >= ? AND json_extract(data,'$.providerID')='opencode-go' AND json_extract(data,'$.error') IS NOT NULL")
            for created, model, error in db.execute(query, (since_ms,)):
                item = go_refusal(created, model, error)
                if item:
                    found.append(item)
        finally:
            db.close()
    except (sqlite3.Error, OSError, ValueError):
        return []
    return found


def go_refusal(created_ms: Any, model: Any, error: Any) -> dict | None:
    """One stored OpenCode error -> a provider limit refusal, or None when it is not one (aborts, auth failures, parse errors)."""
    try:
        error = json.loads(error) if isinstance(error, str) else error
    except ValueError:
        return None
    if not isinstance(error, dict) or error.get("name") == "MessageAbortedError" or not model:
        return None
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    message, status = str(data.get("message") or ""), data.get("statusCode")
    if status not in (402, 429) and not _GO_LIMIT_TEXT.search(message):
        return None
    at = datetime.fromtimestamp(created_ms / 1000, timezone.utc)
    headers = {str(k).lower(): str(v) for k, v in (data.get("responseHeaders") or {}).items()} if isinstance(data.get("responseHeaders"), dict) else {}
    window = next((name for name, pattern in _GO_WINDOW_TEXT if pattern.search(message)), None)
    return {"model": str(model), "at": at.isoformat(timespec="seconds"), "status": status if isinstance(status, int) else None,
            "message": message[:240], "window": window, "resetsAt": _go_reset(headers, at)}


def _go_reset(headers: dict[str, str], at: datetime) -> str | None:
    for key in ("retry-after", "x-ratelimit-reset", "ratelimit-reset"):
        value = headers.get(key, "").strip()
        if not value:
            continue
        try:
            number = float(value)
        except ValueError:
            try:
                return parsedate_to_datetime(value).astimezone(timezone.utc).isoformat(timespec="seconds")
            except (TypeError, ValueError):
                continue
        reset = datetime.fromtimestamp(number, timezone.utc) if number > 1e9 else at + timedelta(seconds=number)
        return reset.isoformat(timespec="seconds")
    return None


def go_refusal_active(refusal: dict, now: datetime) -> bool:
    """A refusal still describes the window until its reset time; with no reset time given, for one hour only."""
    try:
        reset = refusal.get("resetsAt")
        if reset:
            return datetime.fromisoformat(reset.replace("Z", "+00:00")) > now
        return 0 <= (now - datetime.fromisoformat(refusal["at"].replace("Z", "+00:00"))).total_seconds() <= 3600
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def go_windows(rows: list[list], prices: dict, tier: str | None = None, *, now: datetime | None = None,
               refusals: list[dict] | None = None, read_at: str | None = None) -> dict:
    """Per model and window: the provider's own word when OpenCode Go refused a request for a limit that has not reset yet,
    otherwise rolling dollars OpenCode recorded on this PC. Each window says which one it is."""
    now = now or datetime.now(timezone.utc)
    config = prices.get("opencodeGo", {})
    tiers = config.get("tiers", {})
    tier = tier if tier in tiers else None
    models = {}
    for row in rows:
        if row[1] != "opencode-go":
            continue
        model, stamp = row[2], row[8]
        try:
            age = (now - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).total_seconds()
        except (ValueError, TypeError):
            continue
        if not 0 <= age <= 30 * 86400:
            continue
        item = models.setdefault(model, {"model": model, "windows": [
            {"window": name, "fraction": config.get("windowFractions", {}).get(name), "usedUsd": 0.0, "missingCosts": 0, "limitUsd": None,
             "source": "local", "provider": None}
            for name in ("5h", "7d", "30d")]})
        cost = _reported_cost(row[9]) if len(row) > 9 else None
        for window, seconds in zip(item["windows"], (5 * 3600, 7 * 86400, 30 * 86400)):
            monthly = (tiers.get(tier, {}).get("monthlyLimits") or {}).get(model)
            window["limitUsd"] = monthly * window["fraction"] if isinstance(monthly, (int, float)) and isinstance(window["fraction"], (int, float)) else None
            if age <= seconds:
                if cost is None:
                    window["missingCosts"] += 1
                else:
                    window["usedUsd"] += cost
    for item in models.values():
        item.setdefault("providerLimit", None)
        for window in item["windows"]:
            window["usedUsd"] = round(window["usedUsd"], 8)
    for refusal in sorted(refusals or [], key=lambda r: r["at"]):
        item = models.get(refusal["model"])
        if item is None:
            continue
        active = go_refusal_active(refusal, now)
        item["providerLimit"] = {**refusal, "active": active}
        if active and refusal.get("window"):
            window = next(w for w in item["windows"] if w["window"] == refusal["window"])
            window.update(source="provider", provider={"state": "limit reached", "at": refusal["at"], "resetsAt": refusal.get("resetsAt"),
                                                      "message": refusal["message"]})
    any_provider = any(w["source"] == "provider" for m in models.values() for w in m["windows"])
    return {"tier": tier, "models": sorted(models.values(), key=lambda m: m["model"]), "tiers": tiers,
            "sourceUrl": config.get("sourceUrl"), "checked": config.get("checked"), "observedAt": now.isoformat(),
            "source": {"kind": "provider" if any_provider else "local", "readAt": read_at or now.isoformat(timespec="seconds"),
                       "label": ("OpenCode Go's own limit refusal, plus cost recorded on this PC" if any_provider
                                 else "Computed on this PC from the cost OpenCode recorded"),
                       "where": "~/.local/share/opencode/opencode.db (read-only)", "providerCheck": GO_PROVIDER_CHECK},
            "scope": "Rolling local recorded cost; other devices and provider reset times are not visible.",
            "balance": 'Spending beyond the limits bills your Console balance only if "Use balance" is on. This setting and balance charges cannot be seen locally.'}


def native_request_rows(stamp, provider, model, usage):
    """Split a receipt only when its request ledger reconciles; legacy/partial coverage stays a range."""
    requests = usage.get("requestUsage") if isinstance(usage, dict) else None
    if isinstance(requests, list) and requests:
        rows = [native_usage_row(item.get("at") or stamp, provider, item.get("model") or model,
                                 {**item, "requests": 1}) for item in requests if isinstance(item, dict)]
        if len(rows) == len(requests) and all(rows) and all(
                sum(row[index] for row in rows) == usage.get(key)
                for index, key in ((3, "inputTokens"), (5, "outputTokens"))):
            return rows
    row = native_usage_row(stamp, provider, model, usage)
    return [row] if row else []


_NATIVE_USAGE = ("COALESCE(json_extract(metadata_json,'$.runtimeResult.raw.usage'), "
                 "json_extract(metadata_json,'$.runtimeResult.compartment.turnReceipt.usage'), "
                 "json_extract(metadata_json,'$.turnReceipt.usage'))")


def native_usage_row(stamp: Any, provider: Any, model: Any, usage: Any) -> list | None:
    """One Neyvia agent turn receipt -> [day, provider, model, input, cached or None, output, requests or None, stamp].
    None when the turn reported no token counts. A missing cachedInputTokens stays None (unknown), never 0."""
    day = _day(stamp) if isinstance(stamp, str) else None
    if not day or not isinstance(usage, dict):
        return None
    inp, out = _reported(usage.get("inputTokens")), _reported(usage.get("outputTokens"))
    if inp is None or out is None or not (inp or out):
        return None
    cached = _reported(usage.get("cachedInputTokens"))
    requests = _reported(usage.get("requests"))
    return [day, str(provider or "neyvia"), str(model or "unknown"), inp, min(inp, cached) if cached is not None else None, out,
            requests if requests else None, stamp]


def _native_turns(root: Path, since: str) -> tuple[list[list], list[list]]:
    """Neyvia's own agent turns: (counted rows, [day, provider, model] per turn that reported no usage). A missing store is simply empty.
    A ChatGPT model that answered over OpenAI's own Responses API ran on the person's OpenAI key, which OpenAI bills: its rows are
    "openai". Over Codex, or where the turn did not record the way, they stay "openai-codex" and follow the Codex sign-in."""
    path = root / ".agent_control" / "crashproof.sqlite3"
    if not path.exists():
        return [], []
    rows, silent = [], []
    try:
        db = sqlite3.connect(database_address(path), uri=True, timeout=2)
        try:
            query = ("SELECT created_at, CASE WHEN json_extract(metadata_json,'$.runtimeResult.route.provider')='openai-codex' "
                     "AND json_extract(metadata_json,'$.runtimeResult.route.transport')='responses' THEN 'openai' "
                     "ELSE json_extract(metadata_json,'$.runtimeResult.route.provider') END, "
                     f"json_extract(metadata_json,'$.runtimeResult.route.model'), {_NATIVE_USAGE} "
                     "FROM conversation_turns WHERE created_at >= ? AND json_extract(metadata_json,'$.runtimeResult.runtime')='neyvia-agent'")
            for stamp, provider, model, usage in db.execute(query, (since,)):
                try:
                    usage = json.loads(usage) if isinstance(usage, str) else None
                except ValueError:
                    usage = None
                request_rows = native_request_rows(stamp, provider, model, usage)
                if request_rows:
                    rows.extend(request_rows)
                elif isinstance(stamp, str) and _day(stamp):
                    silent.append([_day(stamp), str(provider or "neyvia"), str(model or "unknown")])
        finally:
            db.close()
    except sqlite3.Error:
        return [], []
    return rows, silent


# ---------------------------------------------------------------- sign-in (billing)

def _read_json(path: Path) -> dict | None:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _read_toml(path: Path) -> dict | None:
    import tomllib
    try:
        return tomllib.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


_OFFICIAL = {"openai": ("api.openai.com", "chatgpt.com"), "anthropic": ("api.anthropic.com",)}


def _host(url: Any) -> str | None:
    if not isinstance(url, str) or not url.strip():
        return None
    return (urlparse(url.strip()).hostname or "").lower() or None


def codex_auth(codex_home: Path, env: dict | None = None) -> dict[str, Any]:
    """How Codex is signed in now: auth_mode, whether an API key is present, the default provider, the base URL and, behind
    a local router, the router's list of native models (those still go to chatgpt.com on the Codex sign-in)."""
    env = os.environ if env is None else env
    codex_home = Path(codex_home)
    auth = _read_json(codex_home / "auth.json")
    config = _read_toml(codex_home / "config.toml")
    mode = auth.get("auth_mode") if auth and isinstance(auth.get("auth_mode"), str) else None
    key = bool(auth and auth.get("OPENAI_API_KEY")) or bool(env.get("OPENAI_API_KEY"))
    if mode == "chatgpt":
        login, how = "plan", "ChatGPT sign-in (auth.json auth_mode chatgpt)"
    elif mode and "key" in mode.lower():
        login, how = "api", f"API key (auth.json auth_mode {mode})"
    elif mode is None and auth is None and key:
        login, how = "api", "OPENAI_API_KEY, no auth.json"
    else:
        login, how = "unknown", "auth.json not readable" if auth is None else f"auth.json auth_mode {mode or 'missing'}"
    config = config or {}
    providers = {str(name): value for name, value in (config.get("model_providers") or {}).items() if isinstance(value, dict)}
    base = config.get("openai_base_url") or (providers.get("openai") or {}).get("base_url") or env.get("OPENAI_BASE_URL")
    host = _host(base)
    native, router = None, bool(host and host not in _OFFICIAL["openai"])
    if router:
        catalog = config.get("model_catalog_json")
        for candidate in ([Path(catalog).parent / "native-models.json"] if isinstance(catalog, str) else []) + [codex_home / "codex-router" / "native-models.json"]:
            listing = _read_json(candidate)
            if listing and isinstance(listing.get("models"), list):
                native = sorted({str(item.get("slug")) for item in listing["models"] if isinstance(item, dict) and item.get("slug")})
                break
    return {"readable": auth is not None, "authMode": mode, "apiKey": key, "login": login, "how": how,
            "defaultProvider": str(config.get("model_provider") or "openai"), "router": router, "routerHost": host if router else None,
            "nativeModels": native, "providers": {name: {"name": value.get("name"), "host": _host(value.get("base_url"))} for name, value in providers.items()}}


def codex_billing(model: str, session_provider: str | None, auth: dict, prices: dict) -> tuple[str, str, str]:
    """(provider, billing, where it was read) for one Codex model in a session."""
    provider = session_provider or auth.get("defaultProvider") or "openai"
    if provider != "openai":
        known = (prices.get("providers") or {}).get(provider.replace("_", "-"), {}).get("billing")
        host = (auth.get("providers") or {}).get(provider, {}).get("host")
        return (provider.replace("_", "-"), known or "unknown",
                f"Codex config.toml provider {provider}" + (f" ({host})" if host else "") + ("" if known else "; its billing is not on file"))
    if not auth.get("router"):
        return "openai", auth["login"], f"Codex {auth['how']}"
    route = model.split("/", 1)[0] if "/" in model else None
    if route is None and auth.get("nativeModels") is not None and model in auth["nativeModels"]:
        return "openai", auth["login"], f"Codex {auth['how']}; the local router ({auth['routerHost']}) sends native models to chatgpt.com"
    if route:
        name = re.sub(r"-(messages|responses)$", "", route)
        known = (prices.get("routerBilling") or {}).get(name)
        return name, known or "unknown", f"Codex router route {name}" + ("" if known else "; its billing is not on file")
    return "openai", "unknown", f"Codex sends requests to a router ({auth['routerHost']}) whose native-model list could not be read"


def claude_auth(claude_home: Path, env: dict | None = None) -> dict[str, Any]:
    """How Claude Code is signed in now: the oauthAccount in .claude.json against an API key or a non-Anthropic base URL."""
    env = os.environ if env is None else env
    claude_home = Path(claude_home)
    # Claude Code keeps its global config in ~/.claude.json, or in CLAUDE_CONFIG_DIR/.claude.json when that is set.
    data = _read_json(claude_home / ".claude.json") if env.get("CLAUDE_CONFIG_DIR") else _read_json(claude_home.parent / ".claude.json")
    settings = _read_json(claude_home / "settings.json") or {}
    senv = settings.get("env") if isinstance(settings.get("env"), dict) else {}
    account = data.get("oauthAccount") if data and isinstance(data.get("oauthAccount"), dict) else None
    keys = [name for name, present in (("API key in .claude.json", bool(data and data.get("primaryApiKey"))),
                                       ("ANTHROPIC_API_KEY in settings", bool(senv.get("ANTHROPIC_API_KEY") or senv.get("ANTHROPIC_AUTH_TOKEN"))),
                                       ("apiKeyHelper in settings", bool(settings.get("apiKeyHelper"))),
                                       ("ANTHROPIC_API_KEY in the environment", bool(env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN"))))
            if present]
    host = _host(senv.get("ANTHROPIC_BASE_URL") or env.get("ANTHROPIC_BASE_URL"))
    plan = str(account.get("organizationType") or "").replace("_", " ").title() if account else ""  # claude_max -> Claude Max
    if host and host not in _OFFICIAL["anthropic"]:
        login, how = "unknown", f"ANTHROPIC_BASE_URL points at {host}"
    elif account and not keys:
        login, how = "plan", f"{plan or 'Claude'} sign-in (.claude.json oauthAccount)"
    elif keys and not account:
        login, how = "api", keys[0]
    elif keys and account:
        login, how = "unknown", f"both a Claude sign-in and {keys[0]}; which one each session used is not logged"
    else:
        login, how = "unknown", ".claude.json not readable" if data is None else "no Claude sign-in or API key found"
    return {"readable": data is not None, "login": login, "how": how, "plan": plan or None,
            "extraUsage": bool(account and account.get("hasExtraUsageEnabled"))}


def opencode_auth(data_dir: Path) -> dict[str, str]:
    """provider -> sign-in type ("oauth", "api", ...) from OpenCode's auth.json; only the type is kept."""
    data = _read_json(Path(data_dir) / "auth.json") or {}
    return {name: str(value.get("type")) for name, value in data.items() if isinstance(value, dict) and value.get("type")}


def opencode_billing(provider: str, model: str, kinds: dict[str, str], prices: dict) -> tuple[str, str]:
    kind = kinds.get(provider)
    table = (prices.get("opencodeBilling") or {}).get(provider)
    if kind == "oauth":
        return "plan", f"OpenCode auth.json: {provider} is a sign-in"
    if table == "free":
        price = price_for(model, prices)
        if (price and not price["input"] and not price["output"]) or re.search(r"[-:]free$", model):
            return "free", f"OpenCode {provider}: free model"
        return "unknown", f"OpenCode {provider}: a paid model on a provider whose billing is not on file"
    if table:
        return table, f"OpenCode {provider}: " + {"plan": "a plan", "api": "billed per token"}.get(table, table) + " (price file)"
    if kind == "api":
        return "api", f"OpenCode auth.json: {provider} is an API key"
    return "unknown", f"OpenCode {provider}: sign-in not found"


def billing_context(stores: dict[str, Path], env: dict | None = None) -> dict[str, Any]:
    return {"codex": codex_auth(stores["codex"].parent, env), "claude": claude_auth(stores["claude-code"].parent, env),
            "opencode": opencode_auth(stores["opencode"].parent), "readAt": datetime.now(timezone.utc).isoformat(timespec="seconds")}


# ---------------------------------------------------------------- prices

_DATE = re.compile(r"-\d{8}$")


def base_model(model: str, table: dict[str, Any] | None = None) -> str:
    """Spelling-independent id: vendor prefix, [1m], a date suffix and a -free tier suffix are dropped; aliases resolve through the price file."""
    name = model.lower().split("[", 1)[0].lstrip("~").rsplit("/", 1)[-1]
    name = _DATE.sub("", name)
    name = name.removesuffix(":free").removesuffix("-free")
    if table:
        for ident, record in table.items():
            if name == ident or name in [alias.lower() for alias in record.get("aliases", [])]:
                return ident
    return name


def price_for(model: str, prices: dict[str, Any]) -> dict[str, Any] | None:
    record = prices.get("models", {}).get(base_model(model, prices.get("models", {})))
    if not record or record.get("input") is None or record.get("output") is None:
        return None
    return record


def api_equivalent(model: str, inp: int, cached: int, out: int, write5: int, write1: int, prices: dict[str, Any]) -> dict[str, float] | None:
    """Base-rate price of a token total, each kind priced separately; None when the model has no price on file. The pane prices
    each request with price_request instead; this stays for totals that were never split into requests."""
    price = price_for(model, prices)
    if price is None:
        return None
    parts, _missing, _saved = _cost({key: price.get(key) for key in _KINDS}, inp, cached, out, write5, write1)
    if parts is None:
        return None
    parts["total"] = sum(parts.values())
    return {key: round(value, 4) for key, value in parts.items()}


def _merge(rates: dict, block: dict | None) -> dict:
    """A price variant replaces the rates it lists; a rate it does not list that the base charges separately is not on file."""
    if not block:
        return rates
    out = dict(rates)
    for kind in _KINDS:
        if kind in block:
            out[kind] = block[kind]
        elif out.get(kind) is not None:
            out[kind] = _UNKNOWN
    return out


def _rate(rates: dict, kind: str):
    value = rates.get(kind)
    if value is None:  # no separate charge: cache reads and writes bill as input, a 1h write as a 5m write
        if kind in ("input", "output"):
            return _UNKNOWN
        return _rate(rates, "cacheWrite" if kind == "cacheWrite1h" else "input")
    return value


def _cost(rates: dict, inp: int, cached: int, out: int, write5: int, write1: int):
    """(parts in USD, missing kind or None, USD saved by cache reads against sending them as input)."""
    parts = {"input": 0.0, "cached": 0.0, "cacheWrite": 0.0, "output": 0.0}
    for kind, count in (("input", max(0, inp - cached - write5 - write1)), ("cached", cached), ("cacheWrite", write5),
                        ("cacheWrite1h", write1), ("output", out)):
        if not count:
            continue
        rate = _rate(rates, kind)
        if rate == _UNKNOWN:
            return None, kind, 0.0
        parts["cacheWrite" if kind == "cacheWrite1h" else kind] += count * rate / 1e6
    full, read = _rate(rates, "input"), _rate(rates, "cached")
    saved = cached * (full - read) / 1e6 if cached and full != _UNKNOWN and read != _UNKNOWN else 0.0
    return parts, None, saved


def _clock(text: str) -> float:
    hours, _, minutes = str(text).partition(":")
    return int(hours) + int(minutes or 0) / 60


def _in_peak(stamp: str | None, rule: dict) -> bool | None:
    """True/False when the request time falls in/outside the peak windows (UTC); None when the time is unknown."""
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    moment = (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    if moment.weekday() not in rule.get("peakDays", [0, 1, 2, 3, 4]):
        return False
    hour = moment.hour + moment.minute / 60 + moment.second / 3600
    return any(_clock(start) <= hour < _clock(end) for start, end in rule.get("peakUtc", []))


def price_request(model: str, inp: int, cached: int | None, out: int, write5: int, write1: int, prices: dict[str, Any], *,
                  stamp: str | None = None, speed: str | None = None, service_tier: str | None = None, geo: str | None = None,
                  single: bool = True, record: dict | None = None) -> dict[str, Any] | None:
    """Price one model request (``single``) or a summed group whose request sizes are unknown. ``cached`` None means the cache
    split was not reported; ``speed`` None means the source does not record it. None when the model has no list price.
    Returns {parts, total, high, saved, savedHigh, reasons, unpriced, long, offPeak}: total/high are the lowest and highest
    list price the reported facts allow (equal when nothing is unknown); unpriced names the missing rate, if any."""
    record = record or price_for(model, prices)
    if record is None:
        return None
    result = {"parts": None, "total": 0.0, "high": 0.0, "saved": 0.0, "savedHigh": 0.0, "reasons": [], "unpriced": None,
              "long": False, "offPeak": False}
    if service_tier not in (None, "", "standard"):
        result["unpriced"] = f"{service_tier} service tier: no price on file"
        return result
    factor = 1.0
    if geo not in (None, "", "global", "not_available"):
        factor = (record.get("geo") or {}).get(geo)
        if not isinstance(factor, (int, float)):
            result["unpriced"] = f"{geo} data-residency inference: no price on file"
            return result
    options: list[list[tuple[str, dict | None]]] = []
    tiers = sorted((tier for tier in record.get("tiers") or [] if isinstance(tier.get("above"), int)), key=lambda tier: tier["above"])
    over = [tier for tier in tiers if inp > tier["above"]]
    if single:
        options.append([(f"above {over[-1]['above'] // 1000}K tokens", over[-1])] if over else [("", None)])
        result["long"] = bool(over)
    else:
        options.append([("", None)] + [(f"above {tier['above'] // 1000}K tokens", tier) for tier in over])
        if over:
            result["reasons"].append(f"the size of each request in a summed turn is not reported (rates change above {over[0]['above'] // 1000}K)")
    rule = record.get("timeOfDay")
    if isinstance(rule, dict) and isinstance(rule.get("offPeak"), dict):
        peak = _in_peak(stamp, rule)
        if peak is False:
            options.append([("off-peak", rule["offPeak"])])
            result["offPeak"] = True
        else:
            options.append([("", None), ("off-peak", rule["offPeak"])])
            result["reasons"].append(rule.get("unknownNote") or "peak-hour request: holidays are off-peak and no holiday calendar is on file"
                                     if peak else "the request time is not reported (peak or off-peak)")
    fast = record.get("fast") if isinstance(record.get("fast"), dict) else None
    if speed == "fast":
        if not fast:
            result["unpriced"] = "fast mode: no price on file"
            return result
        options.append([("fast mode", fast)])
    elif fast and speed is None:
        options.append([("", None), ("fast mode", fast)])
        result["reasons"].append("fast or standard speed is not recorded")
    if cached is None:
        caches = [0, max(0, inp - write5 - write1)]
        result["reasons"].append("the cache split is not reported")
    else:
        caches = [cached]
    base = {key: record.get(key) for key in _KINDS}
    scenarios = [[]]
    for choice in options:
        scenarios = [path + [item] for path in scenarios for item in choice]
    found = []
    for path in scenarios:
        rates = base
        for _label, block in path:
            rates = _merge(rates, block)
        if factor != 1.0:  # data residency multiplies every category, on top of every other variant
            rates = {kind: rate * factor if isinstance(rate, (int, float)) else rate for kind, rate in rates.items()}
        label = ", ".join(name for name, _block in path if name)
        for cache in caches:
            parts, missing, saved = _cost(rates, inp, cache, out, write5, write1)
            if parts is None:
                result["unpriced"] = f"{_KIND_NAMES[missing]} price{' ' + label if label else ''} is not on file"
                return result
            found.append((sum(parts.values()), parts, saved))
    low, high = min(found, key=lambda item: item[0]), max(found, key=lambda item: item[0])
    result.update(parts=low[1], total=low[0], high=high[0], saved=min(item[2] for item in found), savedHigh=max(item[2] for item in found))
    if high[0] - low[0] < 1e-12:
        result["reasons"] = []
    return result


def _money() -> dict[str, Any]:
    return {"input": 0.0, "cached": 0.0, "cacheWrite": 0.0, "output": 0.0, "high": 0.0, "saved": 0.0, "savedHigh": 0.0,
            "requests": 0, "priced": 0, "pricedTokens": 0, "ranged": 0, "unpriced": 0, "unpricedTokens": 0, "long": 0, "offPeak": 0,
            "rangeReasons": {}, "unpricedReasons": {}, "cachedUnknownInput": 0, "perRequest": True,
            "reportedUsd": 0.0, "reportedRequests": 0, "listBilledUsd": 0.0, "listBilledHighUsd": 0.0,
            "listRequests": 0, "billedUnknownRequests": 0}


def _book(money: dict, priced: dict | None, inp: int, out: int, requests: int = 1) -> None:
    money["requests"] += requests
    if priced is None:
        return
    if priced["unpriced"]:
        money["unpriced"] += requests
        money["unpricedTokens"] += inp + out
        money["unpricedReasons"][priced["unpriced"]] = money["unpricedReasons"].get(priced["unpriced"], 0) + requests
        return
    money["priced"] += requests
    money["pricedTokens"] += inp + out
    for key in ("input", "cached", "cacheWrite", "output"):
        money[key] += priced["parts"][key]
    for key, value in (("high", priced["high"]), ("saved", priced["saved"]), ("savedHigh", priced["savedHigh"])):
        money[key] += value
    money["long"] += requests if priced["long"] else 0
    money["offPeak"] += requests if priced["offPeak"] else 0
    if priced["reasons"]:
        money["ranged"] += requests
        for reason in priced["reasons"]:
            money["rangeReasons"][reason] = money["rangeReasons"].get(reason, 0) + requests


def _bill(money, priced, reported=None):
    if reported is not None:
        money["reportedUsd"] += reported
        money["reportedRequests"] += 1
    elif priced is not None and not priced["unpriced"]:
        money["listBilledUsd"] += sum(priced["parts"].values())
        money["listBilledHighUsd"] += priced["high"]
        money["listRequests"] += 1
    else:
        money["billedUnknownRequests"] += 1


def _merge_money(into: dict, money: dict) -> None:
    for key, value in money.items():
        if isinstance(value, dict):
            for reason, count in value.items():
                into[key][reason] = into[key].get(reason, 0) + count
        elif isinstance(value, bool):
            into[key] = into[key] and value
        else:
            into[key] += value


# ---------------------------------------------------------------- scan

def _files(pattern: str, cutoff: float) -> list[tuple[str, int, tuple[int, int, int]]]:
    out = []
    for path in glob.glob(pattern):
        try:
            stat = os.stat(path)
        except OSError:
            continue
        if stat.st_mtime >= cutoff:
            out.append((path, stat.st_size, (stat.st_mtime_ns, stat.st_dev, stat.st_ino)))
    return out


def _stores(home: Path | None) -> dict[str, Path]:
    from .external_chat_inventory import _paths
    return _paths(home)


def _scan_progress(progress):
    with _lock:
        _state["scan"] = {"active": True, **progress}


def _scan(root: Path, home: Path | None) -> None:
    """Refresh per-file caches, then rebuild the aggregate. Runs on a background thread; the report never waits for it."""
    cutoff = time.time() - WINDOW_DAYS * 86400
    stores = _stores(home)
    claude = _files(str(stores["claude-code"] / "*" / "*.jsonl"), cutoff) + _files(str(stores["claude-code"] / "*" / "*" / "subagents" / "*.jsonl"), cutoff)
    codex = _files(str(stores["codex"] / "*" / "*" / "*" / "*.jsonl"), cutoff)
    progress = {"done": 0, "total": len(claude) + len(codex)}
    with _lock:
        _state["scan"] = {"active": True, **progress}
        files = _state.setdefault("files", {})
    from .usage_scan_cache import scan_files
    scan_files(root, files, claude, codex, progress, _scan_progress)
    live = {item[0] for item in claude + codex}
    for path in [p for p in files if p not in live]:
        files.pop(path, None)
    since = (datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%dT00:00:00")
    auth = billing_context(stores)
    native, silent = _native_turns(root, since)
    opencode_since = int((time.time() - WINDOW_DAYS * 86400) * 1000)
    from .external_chat_inventory import _databases_at
    opencode, refusals = [], []
    for database in _databases_at(stores["opencode"]) if home is None else [stores["opencode"]]:
        # A folder can be a copy of another one: what is in both counts once.
        for rows, more in ((opencode, _opencode_rows(database, opencode_since, timestamps=True)), (refusals, go_refusals(database, opencode_since))):
            there = set(map(repr, rows))
            rows += [row for row in more if repr(row) not in there]
    built = aggregate(files, opencode, native, silent, _prices(), auth)
    with _lock:
        _state.update(**built, opencodeRows=opencode, opencodeRefusals=refusals, billing=_billing_summary(auth), built=time.time(),
                      scan={"active": False, **progress})


def aggregate(files: dict[str, tuple], opencode: list[list], native: list[list], silent: list[list], prices: dict[str, Any],
              auth: dict[str, Any]) -> dict[str, Any]:
    """Per-file scan results and database rows -> (day, provider, agent, model, billing) cells, each request priced on its own.
    Pure: the contracts feed it fixture files. Claude messages and Codex responses count once across all files."""
    totals: dict[tuple, list] = {}
    sources: dict[tuple, str] = {}
    timed = []
    session_tokens = {}
    records: dict[str, dict | None] = {}

    def record(stamp, inp, cached, out):
        timed.append((stamp, max(0, inp - (cached or 0)) + out))

    def price(model, *args, **kwargs):
        if model not in records:
            records[model] = price_for(model, prices)
        return price_request(model, *args, prices, record=records[model], **kwargs) if records[model] else None

    def add(day, provider, agent, model, billing, source, inp, cached, out, write5, write1, priced, requests=1, reported=None):
        cell = totals.setdefault((day, provider, agent, model, billing), [0, 0, 0, 0, 0, _money()])
        cell[0] += inp
        cell[1] += cached or 0
        cell[2] += out
        cell[3] += write5
        cell[4] += write1
        if cached is None:
            cell[5]["cachedUnknownInput"] += inp
        _book(cell[5], priced, inp, out, requests)
        if billing == "api":
            _bill(cell[5], priced, reported)
        sources[(agent, provider, billing)] = source

    claude_login = auth["claude"]
    seen: set[str] = set()
    for _path, (_s, _m, kind, data) in sorted(files.items()):
        if kind == "claude":
            for ident, (day, model, inp, cached, out, write5, write1, stamp, extra) in data.items():
                if ident in seen:
                    continue
                seen.add(ident)
                record(stamp, inp, cached, out)
                priced = price(model, inp, cached, out, write5, write1, stamp=stamp, speed=extra.get("speed"), service_tier=extra.get("tier"), geo=extra.get("geo"))
                if model.startswith("claude"):
                    add(day, "anthropic", "claude-code", model, claude_login["login"], f"Claude Code {claude_login['how']}", inp, cached, out, write5, write1, priced)
                else:  # another vendor's model: Claude Code was pointed at something else, which the transcript does not name
                    add(day, "other", "claude-code", model, "unknown", "Claude Code ran a non-Claude model; the endpoint it used is not logged",
                        inp, cached, out, write5, write1, priced)
            values = list(data.values())
        else:
            for day, model, inp, cached, out, write5, write1, stamp, response_id in data["rows"]:
                if response_id:
                    if response_id in seen:
                        continue  # the same response in another file (a fork or a copied log)
                    seen.add(response_id)
                record(stamp, inp, cached, out)
                provider, billing, source = codex_billing(model, data.get("provider"), auth["codex"], prices)
                add(day, provider, "codex", model, billing, source, inp, cached, out, write5, write1,
                    price(model, inp, cached, out, write5, write1, stamp=stamp))
            values = data["rows"]
        session_tokens[Path(_path).stem] = sum(max(0, r[2] - r[3]) + r[4] for r in values)
    for raw in opencode:
        day, provider, model, inp, cached, out, write, _, stamp = raw[:9]
        reported = _reported_cost(raw[9]) if len(raw) > 9 else None
        record(stamp, inp, cached, out)
        billing, source = opencode_billing(provider, model, auth["opencode"], prices)
        add(day, provider, "opencode", model, billing, source, inp, cached, out, write, 0,
            price(model, inp, cached, out, write, 0, stamp=stamp), reported=reported)
    unreported: dict[tuple, int] = {}
    for day, provider, model in silent:
        unreported[(day, "neyvia-agent", provider, model)] = unreported.get((day, "neyvia-agent", provider, model), 0) + 1
    for day, provider, model, inp, cached, out, requests, stamp in native:
        record(stamp, inp, cached, out)
        billing, source = native_billing(provider, model, auth, prices)
        add(day, provider, "neyvia-agent", model, billing, source, inp, cached, out, 0, 0,
            price(model, inp, cached, out, 0, 0, stamp=stamp, single=requests == 1))
    return {"totals": totals, "timed": timed, "sessionTokens": session_tokens, "sources": sources, "unreported": unreported}


def native_billing(provider: str, model: str, auth: dict, prices: dict) -> tuple[str, str]:
    """Neyvia agent routes: the Codex login and Claude Code login are read like the apps themselves; other routes from the price file."""
    if provider == "openai-codex":
        _provider, billing, source = codex_billing(model, "openai", {**auth["codex"], "router": False}, prices)
        return billing, source.replace("Codex ", "Neyvia agent through the Codex CLI: ", 1)
    if provider == "claude-code":
        return auth["claude"]["login"], f"Neyvia agent through Claude Code: {auth['claude']['how']}"
    known = (prices.get("providers") or {}).get(provider, {})
    if known.get("billing"):
        return known["billing"], f"Neyvia agent route {provider}: {known.get('label') or known['billing']} (price file)"
    return "unknown", f"Neyvia agent route {provider}: billing not on file"


def _billing_summary(auth: dict) -> dict[str, Any]:
    codex, claude = auth["codex"], auth["claude"]
    return {"readAt": auth["readAt"],
            "codex": {"login": codex["login"], "how": codex["how"], "router": codex["routerHost"],
                      "nativeModels": len(codex["nativeModels"]) if codex["nativeModels"] is not None else None},
            "claude-code": {"login": claude["login"], "how": claude["how"], "extraUsage": claude["extraUsage"]},
            "opencode": dict(sorted(auth["opencode"].items()))}


def overview_usage(root: Path) -> dict[str, Any]:
    """Last-hour new tokens from Usage's existing file caches and shared scan."""
    _ensure(Path(root), None, 0)
    with _lock:
        timed, built = list(_state.get("timed") or []), _state.get("built")
        session_tokens = dict(_state.get("sessionTokens") or {})
    cutoff, total = time.time() - 3600, 0
    for stamp, tokens in timed:
        try:
            if cutoff <= datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() <= time.time():
                total += tokens
        except (TypeError, ValueError):
            continue
    return {"newTokensLastHour": total if built else None, "usageObservedAt": built, "sessionNewTokens": session_tokens,
            "usageScope": "This PC; the same transcript and receipt scan as Usage"}


def _ensure(root: Path, home: Path | None, wait: float) -> None:
    with _lock:
        thread = _state.get("thread")
        running = thread is not None and thread.is_alive()
        if not running and time.time() - _state.get("started", 0) > 120:
            thread = threading.Thread(target=_scan, args=(root, home), name="usage-scan", daemon=True)
            _state.update(thread=thread, started=time.time())
            thread.start()
        have = "totals" in _state
    if wait and thread is not None and not have:
        thread.join(wait)


def _plans(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    from .connected_sessions.live_limits import existing_service
    from .connected_sessions.plan_limits import all_limits
    live = existing_service(root)
    if live is not None:
        snap = live.snapshot()
        rows, providers = snap["limits"], snap["providers"]
    else:
        rows, providers = all_limits(root), []
    from .reading_freshness import limit_rows
    return limit_rows(rows), providers


_TOP = ("ok", "range", "days", "generatedAt", "scan", "plans", "providers", "totals", "byDay", "rows", "cost", "savings", "windowDays")
_ROW = ("agent", "provider", "model", "billing", "input", "cached", "cacheWrite", "output", "cacheShare", "apiEquivUsd", "billedUsd",
        "apiEquivHighUsd", "billedHighUsd", "pricing", "billingSource", "cachedUnknownInput")


def check_report(value: dict[str, Any]) -> None:
    """Contracts usage.endpoint.shape, usage.plan.api-equivalent-only and usage.price.per-request. Raises ``ValueError`` naming the first breach."""
    missing = [key for key in _TOP if key not in value]
    if missing:
        raise ValueError(f"usage report is missing {', '.join(missing)}")
    if value["range"] not in RANGES or len(value["byDay"]) != RANGES[value["range"]]:
        raise ValueError("usage report: byDay must hold one entry per day of the range")
    cost = value["cost"]
    if cost.get("estimate") is not True or not cost.get("pricesChecked"):
        raise ValueError("usage report: cost must be flagged as an estimate with the date the prices were taken")
    api_rows = [row for row in value["rows"] if row["billing"] == "api"]
    for row in value["rows"]:
        if any(key not in row for key in _ROW):
            raise ValueError("usage report: a model row lacks a field")
        if row["billing"] not in BILLINGS:
            raise ValueError(f"usage report: {row['agent']} {row['model']} has billing {row['billing']!r}, not plan, api, free or unknown")
        if row["billing"] != "api" and (row["billedUsd"] is not None or row["billedHighUsd"] is not None):
            raise ValueError(f"usage report: {row['agent']} {row['model']} is {row['billing']} traffic and must never be shown as billed")
        if row["billing"] == "api" and not row.get("billedPricing") and (row["billedUsd"] != row["apiEquivUsd"] or row["billedHighUsd"] != row["apiEquivHighUsd"]):
            raise ValueError(f"usage report: {row['agent']} {row['model']} is billed to a key and must identify its reported cost or list price")
        detail = row.get("billedPricing")
        if detail:
            if row["billing"] != "api":
                raise ValueError("usage report: reported billing is only legal on API rows")
            counts = [detail.get(key) for key in ("reportedRequests", "listRequests", "unknownRequests")]
            if any(_reported(n) is None for n in counts) or sum(counts) != row["pricing"]["requests"]:
                raise ValueError("usage report: billed requests must reconcile with counted requests")
            if any(_reported_cost(detail.get(key)) is None for key in ("reportedUsd", "listUsd", "listHighUsd")):
                raise ValueError("usage report: billing amounts must be finite nonnegative dollars")
            if detail["reportedRequests"] and row["agent"] != "opencode":
                raise ValueError("usage report: only OpenCode records provide OpenCode-reported cost")
            for key, fallback in (("billedUsd", "listUsd"), ("billedHighUsd", "listHighUsd")):
                expected = round(detail["reportedUsd"] + detail[fallback], 4) if detail["reportedRequests"] + detail["listRequests"] else None
                if row[key] != expected:
                    raise ValueError("usage report: billed cost must reconcile reported and list-price requests")
            if row.get("billedSource") not in ("reported by OpenCode", "list price", "reported by OpenCode + list price", "not priced"):
                raise ValueError("usage report: billed source is missing")
        if row["cached"] + row["cacheWrite"] > row["input"]:
            raise ValueError("usage report: cached and cache-write tokens are subsets of input tokens")
        if (row["apiEquivUsd"] is None) != (row["apiEquivHighUsd"] is None) or (
                row["apiEquivUsd"] is not None and row["apiEquivHighUsd"] < row["apiEquivUsd"] - 1e-6):
            raise ValueError(f"usage report: {row['agent']} {row['model']} has a price range whose high end is below its low end")
        pricing = row["pricing"]
        if pricing["pricedRequests"] + pricing["unpricedRequests"] > pricing["requests"] or pricing["rangedRequests"] > pricing["pricedRequests"]:
            raise ValueError(f"usage report: {row['agent']} {row['model']} prices more requests than it counted")
        if pricing["rangedRequests"] and not pricing["rangeReasons"] or pricing["unpricedRequests"] and not pricing["unpricedReasons"]:
            raise ValueError(f"usage report: {row['agent']} {row['model']} has a price range or unpriced requests without saying why")
        if row["cachedUnknownInput"] > row["input"] or (row["cacheShare"] is not None and row["input"] == row["cachedUnknownInput"]):
            raise ValueError(f"usage report: {row['agent']} {row['model']} shows a cache share for input whose cache split was not reported")
    if cost.get("billedTotalUsd") is not None and not api_rows:
        raise ValueError("usage report: a billed total with no API-key traffic")
    billed = round(sum(row["billedUsd"] or 0 for row in api_rows), 4)
    if cost.get("billedTotalUsd") is not None and abs(cost["billedTotalUsd"] - billed) > 0.01:
        raise ValueError("usage report: the billed total is not the sum of the API-key rows")
    equivalent = round(sum(row["apiEquivUsd"] or 0 for row in value["rows"]), 4)
    if cost.get("apiEquivalentTotalUsd") is not None and abs(cost["apiEquivalentTotalUsd"] - equivalent) > 0.01:
        raise ValueError("usage report: the API-equivalent total is not the sum of the rows")
    high = round(sum(row["apiEquivHighUsd"] or 0 for row in value["rows"]), 4)
    if cost.get("apiEquivalentHighTotalUsd") is not None and abs(cost["apiEquivalentHighTotalUsd"] - high) > 0.01:
        raise ValueError("usage report: the API-equivalent high total is not the sum of the rows")
    for plan in value["plans"]:
        percent = plan.get("usedPercent")
        if percent is not None and not 0 <= percent <= 100:
            raise ValueError("usage report: a plan window percentage outside 0 to 100")


def report(root: Any, range_name: str = "week", *, home: Path | None = None, wait: float = 0.0) -> dict[str, Any]:
    root = Path(root)
    range_name = range_name if range_name in RANGES else "week"
    _ensure(root, home, wait)
    plans, provider_status = _plans(root)
    with _lock:
        totals = dict(_state.get("totals") or {})
        scan = dict(_state.get("scan") or {"active": True, "done": 0, "total": 0})
        built = _state.get("built")
        sources = dict(_state.get("sources") or {})
        unreported = dict(_state.get("unreported") or {})
        billing = _state.get("billing")
        go = go_windows(_state.get("opencodeRows") or [], _prices(), refusals=_state.get("opencodeRefusals") or [],
                        read_at=datetime.fromtimestamp(built, timezone.utc).isoformat(timespec="seconds") if built else None)
    return assemble(totals, plans, provider_status, range_name, scan, built, sources=sources, unreported=unreported, billing=billing, opencode_go=go)


def _reasons(counts: dict[str, int]) -> list[dict[str, Any]]:
    return [{"reason": reason, "requests": count} for reason, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]


def assemble(totals: dict[tuple, list], plans: list[dict[str, Any]], provider_status: list[dict[str, Any]], range_name: str,
             scan: dict[str, Any], built: float | None, *, sources: dict[tuple, str] | None = None,
             unreported: dict[tuple, int] | None = None, billing: dict[str, Any] | None = None,
             opencode_go: dict | None = None) -> dict[str, Any]:
    """Turn (day, provider, agent, model, billing) -> token counts (+ per-request prices) into the endpoint reply and check it.
    The capture scripts use it with injected counts; a cell without per-request prices (five numbers) is priced as one summed
    group (pricing.perRequest false), with the tier range that leaves. The product only ever feeds it what the scans found."""
    range_name = range_name if range_name in RANGES else "week"
    days = RANGES[range_name]
    prices = _prices()
    sources = sources or {}
    today = datetime.now().astimezone().date()
    by_day: dict[str, dict[str, list[int]]] = {(today - timedelta(days=i)).isoformat(): {} for i in range(days)}
    rows: dict[tuple, dict[str, Any]] = {}
    for (day, provider, agent, model, billing_kind), cell in totals.items():
        if day not in by_day:
            continue
        inp, cached, out, write5, write1 = cell[:5]
        money = cell[5] if len(cell) > 5 and isinstance(cell[5], dict) else None
        unknown = money["cachedUnknownInput"] if money else 0
        day_cell = by_day[day].setdefault(agent, [0, 0, 0, 0])
        for index, amount in enumerate((inp, cached, out, unknown)):
            day_cell[index] += amount
        row = rows.setdefault((agent, provider, model, billing_kind), {"tokens": [0, 0, 0, 0, 0], "money": _money(), "loose": [0, 0, 0, 0, 0]})
        for index, amount in enumerate((inp, cached, out, write5, write1)):
            row["tokens"][index] += amount
            if money is None:
                row["loose"][index] += amount
        if money is not None:
            _merge_money(row["money"], money)
    table, unpriced = [], set()
    for (agent, provider, model, billing_kind), item in rows.items():
        inp, cached, out, write5, write1 = item["tokens"]
        money, price = item["money"], price_for(model, prices)
        if any(item["loose"]):  # never split into requests: one base-rate total, flagged
            loose = item["loose"]
            money["perRequest"] = False
            _book(money, price_request(model, loose[0], loose[1], loose[2], loose[3], loose[4], prices, single=False, record=price) if price else None,
                  loose[0], loose[2])
        if any(item["loose"]) and billing_kind == "api":
            _bill(money, price_request(model, *item["loose"][:3], *item["loose"][3:], prices, single=False, record=price) if price else None)
        if price is None:
            unpriced.add(model)
        priced_any = price is not None and money["priced"] > 0
        low = round(sum(money[key] for key in ("input", "cached", "cacheWrite", "output")), 4) if priced_any else None
        high = round(money["high"], 4) if priced_any else None
        if high is not None and high < low:
            high = low
        known_input = inp - money["cachedUnknownInput"]
        first_tier = min((tier["above"] for tier in (price or {}).get("tiers") or [] if isinstance(tier.get("above"), int)), default=None)
        billed_detail = {"reportedUsd": money["reportedUsd"], "reportedRequests": money["reportedRequests"],
                         "listUsd": money["listBilledUsd"], "listHighUsd": money["listBilledHighUsd"],
                         "listRequests": money["listRequests"], "unknownRequests": money["billedUnknownRequests"]} if billing_kind == "api" else None
        billed = round(money["reportedUsd"] + money["listBilledUsd"], 4) if billed_detail and money["reportedRequests"] + money["listRequests"] else None
        billed_high = round(money["reportedUsd"] + money["listBilledHighUsd"], 4) if billed is not None else None
        billed_source = " + ".join(label for label, count in (("reported by OpenCode", money["reportedRequests"]), ("list price", money["listRequests"])) if count) or "not priced"
        table.append({
            "agent": agent, "provider": provider, "model": model, "billing": billing_kind, "billingSource": sources.get((agent, provider, billing_kind)),
            "input": inp, "cached": cached, "cacheWrite": write5 + write1, "output": out, "cachedUnknownInput": money["cachedUnknownInput"],
            "cacheShare": round(cached / known_input, 4) if known_input > 0 else None,
            "apiEquivUsd": low, "apiEquivHighUsd": high,
            "apiEquivParts": {key: round(money[key], 4) for key in ("input", "cached", "cacheWrite", "output")} | {"total": low} if priced_any else None,
            "billedUsd": billed, "billedHighUsd": billed_high, "billedPricing": billed_detail,
            "billedSource": billed_source if billing_kind == "api" else None,
            "billedDeltaUsd": round(billed - low, 4) if billed is not None and low is not None and not money["billedUnknownRequests"] and money["priced"] == money["requests"] else None,
            "billedDeltaHighUsd": round(billed_high - high, 4) if billed_high is not None and high is not None and not money["billedUnknownRequests"] and money["priced"] == money["requests"] else None,
            "savedUsd": round(money["saved"], 4) if priced_any else None, "savedHighUsd": round(money["savedHigh"], 4) if priced_any else None,
            "pricing": {"perRequest": money["perRequest"], "requests": money["requests"], "pricedRequests": money["priced"],
                        "rangedRequests": money["ranged"], "unpricedRequests": money["unpriced"], "unpricedTokens": money["unpricedTokens"],
                        "pricedTokens": money["pricedTokens"], "longContextRequests": money["long"], "longContextAbove": first_tier,
                        "offPeakRequests": money["offPeak"], "rangeReasons": _reasons(money["rangeReasons"]),
                        "unpricedReasons": _reasons(money["unpricedReasons"]), "notCounted": list((price or {}).get("notCounted") or [])},
            "price": {key: price.get(key) for key in ("input", "cached", "cacheWrite", "cacheWrite1h", "output", "sourceUrl", "checked")} if price else None})
    table.sort(key=lambda row: (-(row["apiEquivHighUsd"] or 0), -(row["input"] + row["output"])))
    inp_sum, cached_sum, out_sum, unknown_sum = (sum(row[key] for row in table) for key in ("input", "cached", "output", "cachedUnknownInput"))
    priced_tokens = sum(row["pricing"]["pricedTokens"] for row in table if row["apiEquivUsd"] is not None)
    all_tokens = inp_sum + out_sum
    api_rows = [row for row in table if row["billing"] == "api"]
    meta = prices.get("_provenance", {})
    share = round(cached_sum / (inp_sum - unknown_sum), 4) if inp_sum - unknown_sum > 0 else None
    priced = [row for row in table if row["apiEquivUsd"] is not None]
    range_reasons: dict[str, int] = {}
    unpriced_reasons: dict[str, int] = {}
    for row in table:
        for source, into in (("rangeReasons", range_reasons), ("unpricedReasons", unpriced_reasons)):
            for entry in row["pricing"][source]:
                into[entry["reason"]] = into.get(entry["reason"], 0) + entry["requests"]
    silent = {}
    for (day, agent, provider, model), count in (unreported or {}).items():
        if day in by_day:
            silent[(agent, provider, model)] = silent.get((agent, provider, model), 0) + count
    result = {
        "ok": True, "range": range_name, "days": days, "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scan": {**scan, "builtAt": built}, "plans": plans, "providers": provider_status, "opencodeGo": opencode_go or go_windows([], prices),
        "totals": {"input": inp_sum, "cached": cached_sum, "output": out_sum, "cacheShare": share, "cachedUnknownInput": unknown_sum},
        "byDay": [{"day": day, "agents": {name: {"input": v[0], "cached": v[1], "output": v[2], "cachedUnknownInput": v[3]} for name, v in sorted(cells.items())}}
                  for day, cells in sorted(by_day.items())],
        "rows": table,
        "cost": {"estimate": True, "currency": "USD", "unit": "USD per million tokens, public API list price", "pricesChecked": meta.get("checked"),
                 "method": "per request", "apiEquivalentTotalUsd": round(sum(row["apiEquivUsd"] for row in priced), 4) if priced else None,
                 "apiEquivalentHighTotalUsd": round(sum(row["apiEquivHighUsd"] for row in priced), 4) if priced else None,
                 "apiEquivalentParts": {key: round(sum(row["apiEquivParts"][key] for row in priced), 4) for key in ("input", "cached", "cacheWrite", "output")} if priced else None,
                 "billedTotalUsd": round(sum(row["billedUsd"] or 0 for row in api_rows), 4) if any(row["billedUsd"] is not None for row in api_rows) else None,
                 "billedHighTotalUsd": round(sum(row["billedHighUsd"] or 0 for row in api_rows), 4) if any(row["billedHighUsd"] is not None for row in api_rows) else None, "apiRows": len(api_rows),
                 "pricedShare": round(priced_tokens / all_tokens, 4) if all_tokens else None,
                 "requests": sum(row["pricing"]["requests"] for row in table),
                 "longContextRequests": sum(row["pricing"]["longContextRequests"] for row in table),
                 "rangedRequests": sum(row["pricing"]["rangedRequests"] for row in table),
                 "unpricedRequests": sum(row["pricing"]["unpricedRequests"] for row in table),
                 "billedUnknownRequests": sum((row.get("billedPricing") or {}).get("unknownRequests", 0) for row in api_rows),
                 "rangeReasons": _reasons(range_reasons), "unpricedReasons": _reasons(unpriced_reasons),
                 "unpricedModels": sorted(unpriced), "note": meta.get("note")},
        "savings": {"cacheShare": share, "cachedTokens": cached_sum,
                    "apiEquivalentSavedUsd": round(sum(row["savedUsd"] for row in priced), 4) if priced else None,
                    "apiEquivalentSavedHighUsd": round(sum(row["savedHighUsd"] for row in priced), 4) if priced else None,
                    "billedSavedUsd": None},
        "billing": billing,
        "unreported": [{"agent": agent, "provider": provider, "model": model, "turns": count}
                       for (agent, provider, model), count in sorted(silent.items(), key=lambda item: -item[1])],
        "windowDays": WINDOW_DAYS,
        "notes": ["Tokens come from Claude Code transcripts, Codex session logs, OpenCode's local database and Neyvia agent turns on this PC (last 31 days).",
                  "Every request is priced on its own at public API list prices; where the price depends on something the logs do not record, a low and high price are shown instead of a guess.",
                  "Plan traffic is only ever API-equivalent: what the same tokens would cost at public API list prices. It is not billed to you.",
                  "Billing is read from how each app is signed in now; the logs do not record earlier sign-in changes."],
    }
    check_report(result)
    return result


# The same report as an agent tool (plan 37): agents, routines and Night Shift can answer "how much did I use" and watch
# a budget without opening the pane. Read-only; byDay is left out to keep the answer small.
DEFINITIONS = [
    ("usage.read", "Read token usage on this PC for the last day, week or month: plan windows (% used and when they reset), "
                     "totals, one row per agent and model (input, cached, output tokens, API-equivalent estimate priced per request with a "
                     "low and high end where a price tier is not recorded, billed only for API-key use, and where the billing was read) and "
                     "whether the scan has finished. Read-only; the same numbers as the Usage pane.",
     {"range": {"type": "string", "enum": sorted(RANGES)}}, []),
]


def tool_report(service, args: dict[str, Any]) -> dict[str, Any]:
    range_name = args.get("range") or "week"
    if range_name not in RANGES:
        raise ValueError("range is day, week or month")
    value = report(Path(service.bus.root), range_name, wait=10.0)
    check_report(value)  # the pane's own contract: totals add up, plan % within 0..100, estimates flagged
    keep = ("ok", "range", "days", "generatedAt", "scan", "plans", "totals", "rows", "cost", "savings", "billing", "unreported", "notes")
    return {**{key: value[key] for key in keep if key in value},
            "rows": [{key: row[key] for key in ("agent", "model", "billing", "billingSource", "input", "cached", "output",
                                                "apiEquivUsd", "apiEquivHighUsd", "billedUsd", "billedHighUsd")}
                     for row in value.get("rows") or []]}

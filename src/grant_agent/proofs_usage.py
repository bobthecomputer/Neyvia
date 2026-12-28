"""Pure cases for the Usage endpoint contracts: no live scan, process or network. Fixture rollouts, sign-in files and a
receipt store are written into the scratch folder and read through the same functions the pane uses."""
from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .usage_report import (_PRICES, _native_turns, _scan_codex, aggregate, api_equivalent, assemble, base_model, check_report, claude_auth,
                           codex_auth, codex_billing, native_usage_row, native_request_rows, go_windows, go_refusals, _opencode_rows, price_request)

CONTRACT = "usage.endpoint.shape"
RULE = "usage.plan.api-equivalent-only"
PER_REQUEST = "usage.price.per-request"
CODEX = "usage.codex.per-response"
SIGN_IN = "usage.billing.read-sign-in"
NATIVE = "usage.native.unknown-cache"
REPORTED = "usage.opencode.reported-cost"
PLAN_BILL = "usage.plan.never-billed"
GO = "usage.opencode.go-windows"
NATIVE_REQUEST = "usage.native.per-request"
GO_SOURCE = "usage.opencode.go-source"


def _good() -> dict:
    days = [{"day": f"2026-10-0{n}", "agents": {"claude-code": {"input": 10, "cached": 8, "output": 2}}} for n in range(1, 8)]
    pricing = {"perRequest": True, "requests": 3, "pricedRequests": 3, "rangedRequests": 1, "unpricedRequests": 0, "unpricedTokens": 0,
               "pricedTokens": 48, "longContextRequests": 0, "longContextAbove": None, "offPeakRequests": 0,
               "rangeReasons": [{"reason": "fast or standard speed is not recorded", "requests": 1}], "unpricedReasons": [], "notCounted": []}
    return {
        "ok": True, "range": "week", "days": 7, "generatedAt": "2026-10-08T10:00:00+00:00", "scan": {"active": False}, "windowDays": 31,
        "plans": [{"app": "codex", "window": "weekly", "usedPercent": 52.0, "resetsAt": "2026-10-14T03:29:06Z"}], "providers": [],
        "totals": {"input": 70, "cached": 56, "output": 14, "cacheShare": 0.8}, "byDay": days,
        "rows": [
            {"agent": "claude-code", "provider": "anthropic", "model": "claude-opus-5-5", "billing": "plan", "input": 40, "cached": 30, "cacheWrite": 5, "output": 8,
             "cacheShare": 0.75, "apiEquivUsd": 2.0, "apiEquivHighUsd": 2.5, "billedUsd": None, "billedHighUsd": None, "pricing": copy.deepcopy(pricing),
             "billingSource": "Claude Code Claude Max sign-in (.claude.json oauthAccount)", "cachedUnknownInput": 0},
            {"agent": "opencode", "provider": "openrouter", "model": "deepseek/deepseek-v4-flash", "billing": "api", "input": 30, "cached": 26, "cacheWrite": 0, "output": 6,
             "cacheShare": 0.87, "apiEquivUsd": 0.5, "apiEquivHighUsd": 0.5, "billedUsd": 0.5, "billedHighUsd": 0.5,
             "pricing": {**copy.deepcopy(pricing), "rangedRequests": 0, "rangeReasons": []}, "billingSource": "OpenCode auth.json: openrouter is an API key",
             "cachedUnknownInput": 0},
        ],
        "cost": {"estimate": True, "pricesChecked": "2026-10-08", "apiEquivalentTotalUsd": 2.5, "apiEquivalentHighTotalUsd": 3.0, "billedTotalUsd": 0.5},
        "savings": {"cacheShare": 0.8},
    }


def _refused(mutate) -> bool:
    report = copy.deepcopy(_good())
    mutate(report)
    try:
        check_report(report)
    except ValueError:
        return True
    return False


def _check_report_outcomes() -> dict:
    check_report(_good())
    cases = {
        "plan traffic shown as billed": lambda r: r["rows"][0].update(billedUsd=2.0),
        "plan traffic shown as billed at the high end": lambda r: r["rows"][0].update(billedHighUsd=2.5),
        "unknown billing shown as billed": lambda r: r["rows"][0].update(billing="unknown", billedUsd=2.0),
        "a billing that is not plan, api, free or unknown": lambda r: r["rows"][0].update(billing="subscription"),
        "key traffic billed at another price": lambda r: r["rows"][1].update(billedUsd=9.0),
        "key traffic billed at another high end": lambda r: r["rows"][1].update(billedHighUsd=9.0),
        "billed total without key traffic": lambda r: r["rows"].pop(1),
        "billed total that is not the sum of key rows": lambda r: r["cost"].update(billedTotalUsd=7.0),
        "equivalent total that is not the sum of rows": lambda r: r["cost"].update(apiEquivalentTotalUsd=90.0),
        "high total that is not the sum of rows": lambda r: r["cost"].update(apiEquivalentHighTotalUsd=90.0),
        "a range whose high end is below its low end": lambda r: r["rows"][0].update(apiEquivHighUsd=1.0),
        "a range without a reason": lambda r: r["rows"][0]["pricing"].update(rangeReasons=[]),
        "unpriced requests without a reason": lambda r: r["rows"][0]["pricing"].update(pricedRequests=2, unpricedRequests=1),
        "more requests priced than counted": lambda r: r["rows"][0]["pricing"].update(pricedRequests=4),
        "a cache share for input whose split was not reported": lambda r: r["rows"][0].update(cachedUnknownInput=40),
        "a row without its billing source": lambda r: r["rows"][0].pop("billingSource"),
        "cost not flagged as estimate": lambda r: r["cost"].update(estimate=False),
        "cost without a price date": lambda r: r["cost"].update(pricesChecked=None),
        "missing section": lambda r: r.pop("byDay"),
        "days not matching the range": lambda r: r["byDay"].pop(),
        "cached and written above input": lambda r: r["rows"][1].update(cached=99),
        "plan percent over 100": lambda r: r["plans"][0].update(usedPercent=130),
    }
    missed = [name for name, mutate in cases.items() if not _refused(mutate)]
    if missed:
        raise AssertionError(f"{CONTRACT}: the report check let through: {', '.join(missed)}")
    # Pricing arithmetic: each kind of token at its own rate, an unknown model stays unpriced, spelling does not matter.
    prices = {"models": {"m": {"input": 10.0, "cached": 1.0, "cacheWrite": 12.5, "cacheWrite1h": 20.0, "output": 50.0, "aliases": ["m-alias"]}}}
    parts = api_equivalent("vendor/M-alias-20260101", 1_000_000, 400_000, 100_000, 100_000, 100_000, prices)
    expected = {"input": 4.0 * 1.0 + 0.0, "cached": 0.4, "cacheWrite": 1.25 + 2.0, "output": 5.0}
    # fresh = 1,000,000 - 400,000 - 100,000 - 100,000 = 400,000 tokens at 10 per million = 4.0
    if parts is None or any(abs(parts[key] - value) > 1e-9 for key, value in expected.items()) or abs(parts["total"] - 12.65) > 1e-9:
        raise AssertionError(f"{RULE}: API-equivalent arithmetic changed: {parts}")
    if api_equivalent("no-such-model", 1, 0, 1, 0, 0, prices) is not None or base_model("~anthropic/Claude-Opus-5-5-20260101[1m]") != "claude-opus-5-5":
        raise AssertionError(f"{RULE}: an unknown model must stay unpriced and spellings must normalise")
    return {"contract": [CONTRACT, RULE], "refused": sorted(cases)}


def _near(value, expected) -> bool:
    return value is not None and abs(value - expected) < 1e-9


def _per_request_outcomes() -> dict:
    """Tiers by each request's own prompt size, DeepSeek by request time, fast mode and data residency as reported, a range only
    where the record does not say, and a missing rate left unpriced with its reason."""
    prices = {"models": {
        "gpt-x": {"input": 2.0, "cached": 0.1, "cacheWrite": None, "output": 10.0, "tiers": [{"above": 272000, "input": 4.0, "cached": 0.2, "output": 15.0}]},
        "haiku-x": {"input": 0.1, "cached": 0.01, "cacheWrite": 0.125, "cacheWrite1h": 0.2, "output": 0.5,
                    "tiers": [{"above": 100000, "input": 0.5, "cached": 0.05, "cacheWrite": 0.625, "output": 2.5}]},
        "deep-x": {"input": 0.3, "cached": 0.006, "output": 1.2, "timeOfDay": {"peakUtc": [["01:00", "04:00"]], "peakDays": [0, 1, 2, 3, 4],
                                                                             "offPeak": {"input": 0.15, "cached": 0.003, "output": 0.6}}},
        "opus-x": {"input": 4.0, "cached": 0.2, "cacheWrite": 5.0, "cacheWrite1h": 8.0, "output": 20.0, "geo": {"us": 1.1},
                   "fast": {"input": 8.0, "cached": 0.4, "cacheWrite": 10.0, "cacheWrite1h": 16.0, "output": 40.0}},
    }}
    seen = {}
    # Two GPT requests, 300K and 100K prompts: the first at the long-context rate, the second at base. A per-day total (400K) would
    # have priced both at base (the old aggregate) or both at the long rate; neither is what was billed.
    big = price_request("gpt-x", 300_000, 200_000, 1_000, 0, 0, prices)
    small = price_request("gpt-x", 100_000, 50_000, 1_000, 0, 0, prices)
    want_big = (100_000 * 4.0 + 200_000 * 0.2 + 1_000 * 15.0) / 1e6
    want_small = (50_000 * 2.0 + 50_000 * 0.1 + 1_000 * 10.0) / 1e6
    if not (_near(big["total"], want_big) and big["long"] and not big["reasons"] and _near(small["total"], want_small) and not small["long"]):
        raise AssertionError(f"{PER_REQUEST}: GPT requests are not priced at their own tier: {big}, {small}")
    aggregate_base = api_equivalent("gpt-x", 400_000, 250_000, 2_000, 0, 0, prices)["total"]
    if abs((big["total"] + small["total"]) - aggregate_base) < 1e-6:
        raise AssertionError(f"{PER_REQUEST}: per-request pricing equals the per-day base aggregate; the tier was not applied")
    seen["gpt"] = [round(big["total"], 6), round(small["total"], 6), round(aggregate_base, 6)]
    # A summed turn of 400K whose request sizes are unknown: a range from all-base to all-long, with the reason.
    summed = price_request("gpt-x", 400_000, 250_000, 2_000, 0, 0, prices, single=False)
    if not (summed["high"] > summed["total"] and any("summed turn" in reason for reason in summed["reasons"])):
        raise AssertionError(f"{PER_REQUEST}: a summed turn over the threshold must be a range with a reason: {summed}")
    # Haiku over 100K with a 1h cache write: the 1h rate for that tier is not in this fixture, so the request is unpriced, named.
    haiku = price_request("haiku-x", 150_000, 100_000, 500, 0, 20_000, prices)
    if not (haiku["unpriced"] and "1h cache-write" in haiku["unpriced"] and "100K" in haiku["unpriced"]):
        raise AssertionError(f"{PER_REQUEST}: a rate missing from a tier must leave the request unpriced, with the reason: {haiku}")
    under = price_request("haiku-x", 90_000, 80_000, 500, 0, 5_000, prices)
    if under["unpriced"] or not _near(under["total"], (5_000 * 0.1 + 80_000 * 0.01 + 5_000 * 0.2 + 500 * 0.5) / 1e6):
        raise AssertionError(f"{PER_REQUEST}: a Haiku request under 100K is not at the base rates: {under}")
    # DeepSeek: Saturday is off-peak (known), a weekday at 02:00 UTC is peak unless a holiday (range), a weekday at 12:00 is off-peak.
    saturday = price_request("deep-x", 10_000, 0, 1_000, 0, 0, prices, stamp="2026-10-17T02:00:00Z")
    weekday_peak = price_request("deep-x", 10_000, 0, 1_000, 0, 0, prices, stamp="2026-10-19T02:30:00Z")
    weekday_off = price_request("deep-x", 10_000, 0, 1_000, 0, 0, prices, stamp="2026-10-19T12:00:00Z")
    off, peak = (10_000 * 0.15 + 1_000 * 0.6) / 1e6, (10_000 * 0.3 + 1_000 * 1.2) / 1e6
    if not (_near(saturday["total"], off) and saturday["offPeak"] and _near(weekday_off["total"], off)
            and _near(weekday_peak["total"], off) and _near(weekday_peak["high"], peak) and weekday_peak["reasons"]):
        raise AssertionError(f"{PER_REQUEST}: DeepSeek is not priced by request time: {saturday}, {weekday_peak}, {weekday_off}")
    # Fast mode as reported, standard as reported, unrecorded speed as a range; US-only inference at 1.1x.
    fast = price_request("opus-x", 10_000, 5_000, 1_000, 0, 0, prices, speed="fast")
    standard = price_request("opus-x", 10_000, 5_000, 1_000, 0, 0, prices, speed="standard")
    unrecorded = price_request("opus-x", 10_000, 5_000, 1_000, 0, 0, prices)
    us = price_request("opus-x", 10_000, 5_000, 1_000, 0, 0, prices, speed="standard", geo="us")
    eu = price_request("opus-x", 10_000, 5_000, 1_000, 0, 0, prices, speed="standard", geo="eu")
    want_std, want_fast = (5_000 * 4.0 + 5_000 * 0.2 + 1_000 * 20.0) / 1e6, (5_000 * 8.0 + 5_000 * 0.4 + 1_000 * 40.0) / 1e6
    if not (_near(fast["total"], want_fast) and _near(standard["total"], want_std) and not standard["reasons"]
            and _near(unrecorded["total"], want_std) and _near(unrecorded["high"], want_fast) and _near(us["total"], want_std * 1.1)
            and eu["unpriced"]):
        raise AssertionError(f"{PER_REQUEST}: speed and data residency are not priced as reported: {fast}, {standard}, {unrecorded}, {us}, {eu}")
    # The shipped price file carries every tier its notes describe, so no note-only tier is silently ignored.
    shipped = json.loads(Path(_PRICES).read_text(encoding="utf-8"))["models"]
    thresholds = {"gpt-6.1-sol": 272000, "gpt-6-sol": 272000, "gpt-6-luna": 272000, "gpt-6-astra": 272000, "gpt-5.6-sol": 272000,
                  "gpt-5.5": 272000, "gpt-5.4": 272000, "claude-haiku-5-5": 100000, "gemini-3.1-pro-preview": 200000, "gemini-2.5-pro": 200000,
                  "minimax-m3": 512000}
    wrong = [name for name, above in thresholds.items() if [tier.get("above") for tier in shipped[name].get("tiers") or []] != [above]]
    wrong += [name for name in ("deepseek-v4.1-flash", "deepseek-v4-flash", "deepseek-v4-pro") if "offPeak" not in (shipped[name].get("timeOfDay") or {})]
    wrong += [name for name in ("claude-opus-5-5", "claude-opus-5", "claude-opus-4-8", "gpt-5.3-codex") if not shipped[name].get("fast")]
    if wrong:
        raise AssertionError(f"{PER_REQUEST}: the price file lacks the tiers its notes describe for {', '.join(wrong)}")
    seen["deepseek"] = [round(off, 6), round(peak, 6)]
    return {"contract": PER_REQUEST, "observed": seen}


def _line(kind, stamp, payload, **extra) -> str:
    return json.dumps({"timestamp": stamp, "type": kind, "payload": payload, **extra})


def _usage(inp, cached, out, write=0) -> dict:
    return {"input_tokens": inp, "cached_input_tokens": cached, "cache_write_input_tokens": write, "output_tokens": out,
            "reasoning_output_tokens": 0, "total_tokens": inp + out}


def _codex_fixture(folder: Path) -> tuple[Path, Path]:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    stamp = lambda minutes: (now - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
    count = lambda usage, total: _line("event_msg", stamp(1), {"type": "token_count", "info": {"last_token_usage": usage, "total_token_usage": {"total_tokens": total}}})
    a1, a2, b1, compaction = _usage(300_000, 200_000, 1_000), _usage(50_000, 40_000, 500, write=2_000), _usage(20_000, 0, 200), _usage(250_000, 240_000, 6_000)
    parent = folder / "rollout-parent.jsonl"
    parent.write_text("\n".join([
        _line("session_meta", stamp(30), {"id": "p", "model_provider": "openai"}),
        _line("turn_context", stamp(29), {"turn_id": "t1", "model": "gpt-6.1-sol"}),
        _line("token_usage_record", stamp(28), {"turn_id": "t1", "response_id": "resp_a1", "usage": a1}), count(a1, 301_000),
        count(a1, 301_000),  # the same count re-announced
        _line("token_usage_record", stamp(27), {"turn_id": "t1", "response_id": "resp_a2", "usage": a2}), count(a2, 351_500),
        _line("token_usage_record", stamp(26), {"turn_id": "t1", "response_id": "resp_cmp", "usage": compaction}),  # compaction: no token_count
        _line("compacted", stamp(26), {"latest_token_usage_record": {"type": "token_usage_record", "usage": compaction}}),
        _line("turn_context", stamp(25), {"turn_id": "t2", "model": "gpt-6-luna"}),
        _line("token_usage_record", stamp(24), {"turn_id": "t2", "response_id": "resp_b1", "usage": b1}), count(b1, 371_700),
    ]) + "\n", encoding="utf-8")
    # A fork: its own session, a copied record of the parent's response (same response_id) and one response of its own.
    fork = folder / "rollout-fork.jsonl"
    own = _usage(10_000, 9_000, 100)
    fork.write_text("\n".join([
        _line("session_meta", stamp(20), {"id": "f", "forked_from_id": "p", "model_provider": "openai"}),
        _line("turn_context", stamp(20), {"turn_id": "t1", "model": "gpt-6.1-sol"}),
        _line("token_usage_record", stamp(28), {"turn_id": "t1", "response_id": "resp_a1", "usage": a1}),
        _line("turn_context", stamp(19), {"turn_id": "t3", "model": "gpt-6.1-sol"}),
        _line("token_usage_record", stamp(18), {"turn_id": "t3", "response_id": "resp_f1", "usage": own}), count(own, 10_100),
    ]) + "\n", encoding="utf-8")
    # An older log: token_count only, attributed to the turn_context in effect.
    old = folder / "rollout-old.jsonl"
    legacy = _usage(5_000, 1_000, 50)
    old.write_text("\n".join([_line("session_meta", stamp(40), {"id": "o", "model_provider": "openai"}),
                              _line("turn_context", stamp(40), {"turn_id": "t9", "model": "gpt-6-sol"}), count(legacy, 5_050)]) + "\n", encoding="utf-8")
    return parent, fork


def _auth_plan() -> dict:
    return {"codex": {"login": "plan", "how": "ChatGPT sign-in (auth.json auth_mode chatgpt)", "router": False, "routerHost": None,
                      "nativeModels": None, "defaultProvider": "openai", "providers": {}},
            "claude": {"login": "plan", "how": "Claude Max sign-in"}, "opencode": {}, "readAt": "2026-10-19T00:00:00+00:00"}


def _codex_outcomes(scratch: Path) -> dict:
    folder = scratch / "codex"
    folder.mkdir(parents=True, exist_ok=True)
    parent, fork = _codex_fixture(folder)
    files = {str(path): (0, 0, "codex", _scan_codex(str(path), timestamps=True)) for path in (parent, fork, folder / "rollout-old.jsonl")}
    rows = files[str(parent)][3]["rows"]
    by_response = {row[8]: row for row in rows}
    if set(by_response) != {"resp_a1", "resp_a2", "resp_cmp", "resp_b1"} or len(rows) != 4:
        raise AssertionError(f"{CODEX}: the parent log must give one row per response (compaction included, repeated counts once): {rows}")
    if by_response["resp_b1"][1] != "gpt-6-luna" or by_response["resp_a1"][1] != "gpt-6.1-sol":
        raise AssertionError(f"{CODEX}: responses are not attributed to their own turn's model: {rows}")
    if by_response["resp_a2"][5] != 2_000:
        raise AssertionError(f"{CODEX}: cache_write_input_tokens was not read: {by_response['resp_a2']}")
    legacy = files[str(folder / "rollout-old.jsonl")][3]["rows"]
    if len(legacy) != 1 or legacy[0][1] != "gpt-6-sol" or legacy[0][8] is not None:
        raise AssertionError(f"{CODEX}: a token_count-only log must count from last_token_usage on the model in effect: {legacy}")
    built = aggregate(files, [], [], [], json.loads(Path(_PRICES).read_text(encoding="utf-8")), _auth_plan())
    cells = {key[3]: cell for key, cell in built["totals"].items() if key[2] == "codex"}
    sol = cells["gpt-6.1-sol"]
    # a1 + a2 + compaction + the fork's own response; the fork's copy of resp_a1 counts once.
    want_input = 300_000 + 50_000 + 250_000 + 10_000
    if sol[0] != want_input or sol[5]["requests"] != 4 or sol[5]["long"] != 1 or sol[3] != 2_000:
        raise AssertionError(f"{CODEX}: the fork's copied response was double-counted or the tier/cache write was lost: {sol[:5]}, {sol[5]}")
    return {"contract": CODEX, "observed": {"responses": sorted(by_response), "gpt-6.1-sol input": sol[0], "longContext": sol[5]["long"]}}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _sign_in_outcomes(scratch: Path) -> dict:
    prices = json.loads(Path(_PRICES).read_text(encoding="utf-8"))
    base = scratch / "signin"
    seen = {}

    def codex(name, auth=None, config="", native=None):
        home = base / name / ".codex"
        if auth is not None:
            _write(home / "auth.json", json.dumps(auth))
        _write(home / "config.toml", config)
        if native is not None:
            _write(home / "codex-router" / "native-models.json", json.dumps({"models": [{"slug": slug} for slug in native]}))
        return codex_auth(home, env={})

    direct = codex("direct", {"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": {"secret": "x"}})
    keyed = codex("keyed", {"auth_mode": "apikey", "OPENAI_API_KEY": "sk-test"})
    router = codex("router", {"auth_mode": "chatgpt"}, 'openai_base_url = "http://127.0.0.1:4202/v1"\n', native=["gpt-6.1-sol"])
    blind = codex("blind", {"auth_mode": "chatgpt"}, 'openai_base_url = "http://127.0.0.1:4202/v1"\n')
    missing = codex("missing")
    other = codex("other", {"auth_mode": "chatgpt"}, 'model_provider = "opencode_go"\n[model_providers.opencode_go]\nbase_url = "http://127.0.0.1:4142/v1"\n')
    if "tokens" in json.dumps(direct) or "sk-test" in json.dumps(keyed):
        raise AssertionError(f"{SIGN_IN}: a credential value was kept from auth.json")
    outcomes = {
        "chatgpt sign-in": (codex_billing("gpt-6.1-sol", "openai", direct, prices)[1], "plan"),
        "api key": (codex_billing("gpt-6.1-sol", "openai", keyed, prices)[1], "api"),
        "router, native model": (codex_billing("gpt-6.1-sol", "openai", router, prices)[1], "plan"),
        "router, plan route": (codex_billing("opencode-go/deepseek-v4-flash", "openai", router, prices)[:2], ("opencode-go", "plan")),
        "router, route not on file": (codex_billing("commandcode/claude-opus-5", "openai", router, prices)[1], "unknown"),
        "router, native list unreadable": (codex_billing("gpt-6.1-sol", "openai", blind, prices)[1], "unknown"),
        "auth.json missing": (codex_billing("gpt-6.1-sol", "openai", missing, prices)[1], "unknown"),
        "non-OpenAI provider": (codex_billing("deepseek-v4-flash", "opencode_go", other, prices)[:2], ("opencode-go", "plan")),
    }

    def claude(name, account=True, key=False, settings=None, env=None):
        home = base / name
        data = {"oauthAccount": {"organizationType": "claude_max", "billingType": "stripe_subscription"}} if account else {"userID": "u"}
        if key:
            data["primaryApiKey"] = "sk-ant-test"
        _write(home / ".claude.json", json.dumps(data))
        _write(home / ".claude" / "settings.json", json.dumps(settings or {}))
        return claude_auth(home / ".claude", env=env or {})["login"]

    outcomes.update({
        "claude sign-in only": (claude("c-plan"), "plan"),
        "claude API key only": (claude("c-key", account=False, key=True), "api"),
        "claude sign-in and key": (claude("c-both", key=True), "unknown"),
        "claude through a proxy": (claude("c-proxy", settings={"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:3456"}}), "unknown"),
        "claude key in the environment": (claude("c-env", account=False, env={"ANTHROPIC_API_KEY": "sk"}), "api"),
        "claude nothing readable": (claude_auth(base / "c-none" / ".claude", env={})["login"], "unknown"),
    })
    wrong = {name: got for name, (got, want) in outcomes.items() if got != want}
    if wrong:
        raise AssertionError(f"{SIGN_IN}: billing not read from the sign-in: {wrong}")
    seen = {name: got for name, (got, _want) in outcomes.items()}
    return {"contract": SIGN_IN, "observed": seen}


def _native_outcomes(scratch: Path) -> dict:
    root = scratch / "native"
    store = root / ".agent_control" / "crashproof.sqlite3"
    store.parent.mkdir(parents=True, exist_ok=True)
    if store.exists():
        store.unlink()
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    db = sqlite3.connect(store)
    db.execute("CREATE TABLE conversation_turns (created_at TEXT, metadata_json TEXT)")

    def turn(usage, provider="openai-codex", model="gpt-6.1-sol"):
        result = {"runtime": "neyvia-agent", "route": {"provider": provider, "model": model}, "compartment": {"turnReceipt": {"usage": usage}}}
        db.execute("INSERT INTO conversation_turns VALUES (?, ?)", (now, json.dumps({"runtimeResult": result})))

    turn({"inputTokens": 120_000, "outputTokens": 900, "cachedInputTokens": 100_000, "requests": None})
    turn({"inputTokens": 40_000, "outputTokens": 300})  # cache split not reported
    turn({"inputTokens": None, "outputTokens": None, "coverage": "thread_total_only"})
    turn(None, provider="opencode-go", model="deepseek-v4.1-flash")
    db.commit()
    db.close()
    rows, silent = _native_turns(root, "2000-01-01T00:00:00")
    if len(rows) != 2 or len(silent) != 2:
        raise AssertionError(f"{NATIVE}: receipts under runtimeResult.compartment.turnReceipt must be read and silent turns listed: {rows}, {silent}")
    unknown = next(row for row in rows if row[3] == 40_000)
    if unknown[4] is not None or native_usage_row(now, "x", "m", {"inputTokens": 5, "outputTokens": 1, "cachedInputTokens": 0})[4] != 0:
        raise AssertionError(f"{NATIVE}: a missing cachedInputTokens must stay unknown and a reported 0 must stay 0: {unknown}")
    built = aggregate({}, [], rows, silent, json.loads(Path(_PRICES).read_text(encoding="utf-8")), _auth_plan())
    report = assemble(built["totals"], [], [], "day", {"active": False}, 1.0, sources=built["sources"], unreported=built["unreported"])
    row = next(item for item in report["rows"] if item["agent"] == "neyvia-agent")
    if row["cachedUnknownInput"] != 40_000 or abs(row["cacheShare"] - 100_000 / 120_000) > 1e-4 or row["apiEquivHighUsd"] <= row["apiEquivUsd"]:
        raise AssertionError(f"{NATIVE}: the unknown cache split was counted as 0% or priced as a guess: {row}")
    reasons = {entry["reason"] for entry in row["pricing"]["rangeReasons"]}
    if "the cache split is not reported" not in reasons or not report["unreported"] or report["unreported"][0]["turns"] != 1:
        raise AssertionError(f"{NATIVE}: the range must say why and the silent turns must be listed: {row['pricing']}, {report['unreported']}")
    return {"contract": NATIVE, "observed": {"cacheShare": row["cacheShare"], "cachedUnknownInput": row["cachedUnknownInput"],
                                             "range": [row["apiEquivUsd"], row["apiEquivHighUsd"]], "unreported": report["unreported"]}}


def _spend_outcomes(scratch):
    prices = json.loads(Path(_PRICES).read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc)
    path = scratch / "recorded-cost.sqlite3"
    if path.exists():
        path.unlink()
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE message (time_created INTEGER, data TEXT)")
    entries = [("openrouter", "gpt-6.1-sol", 1, .42), ("openrouter", "gpt-6.1-sol", 2, None),
               ("opencode-go", "glm-5.2", 1, .5), ("opencode-go", "glm-5.2", 6, 1.25),
               ("opencode-go", "glm-5.2", 8*24, 2.5), ("opencode-go", "glm-5.2", 31*24, 9),
               ("opencode-go", "kimi-k3", 2, .75), ("opencode-go", "kimi-k3", 24, None),
               ("opencode", "beam-free", 1, 0), ("openrouter", "unlisted-model", 1, .17),
               ("openrouter", "unlisted-zero", 1, 0), ("openrouter", "unlisted-missing", 1, None)]
    for provider, model, hours, cost in entries:
        data = {"role": "assistant", "providerID": provider, "modelID": model,
                "tokens": {"input": 800, "output": 100, "reasoning": 20, "cache": {"read": 100, "write": 50}}}
        if cost is not None:
            data["cost"] = cost
        db.execute("INSERT INTO message VALUES (?, ?)", (int((now-timedelta(hours=hours)).timestamp()*1000), json.dumps(data)))
    db.commit(); db.close()
    rows = _opencode_rows(path, 0, timestamps=True)
    assert rows[0][3:8] == [950, 100, 120, 50, 0], rows[0]
    auth = _auth_plan(); auth["opencode"] = {"openrouter": "api", "opencode-go": "api"}
    built = aggregate({}, rows, [], [], prices, auth)
    report = assemble(built["totals"], [], [], "month", {"active": False}, 1, sources=built["sources"])
    api = next(row for row in report["rows"] if row["provider"] == "openrouter" and row["model"] == "gpt-6.1-sol")
    fallback = price_request("gpt-6.1-sol", 950, 100, 120, 50, 0, prices)["total"]
    assert api["billedUsd"] == round(.42 + fallback, 4), api
    assert api["billedSource"] == "reported by OpenCode + list price", api
    assert api["billedDeltaUsd"] == round(api["billedUsd"] - api["apiEquivUsd"], 4)
    unknown = next(row for row in report["rows"] if row["model"] == "unlisted-model")
    assert unknown["billedUsd"] == .17 and unknown["apiEquivUsd"] is None, unknown
    assert next(row for row in report["rows"] if row["model"] == "unlisted-zero")["billedUsd"] == 0
    assert next(row for row in report["rows"] if row["model"] == "unlisted-missing")["billedUsd"] is None
    assert report["cost"]["billedUnknownRequests"] == 1
    assert all(row["billedUsd"] is None and row["billedHighUsd"] is None and row["billedPricing"] is None
               for row in report["rows"] if row["billing"] != "api")
    broken = copy.deepcopy(report); plan = next(row for row in broken["rows"] if row["billing"] == "plan"); plan["billedUsd"] = .5
    try:
        check_report(broken)
    except ValueError:
        pass
    else:
        raise AssertionError("plan cost was accepted as billed")
    broken = copy.deepcopy(report); next(row for row in broken["rows"] if row["billing"] == "api")["billedUsd"] = 200
    try:
        check_report(broken)
    except ValueError:
        pass
    else:
        raise AssertionError("unreconciled reported billing accepted")
    return {"billed": api["billedUsd"], "list": api["apiEquivUsd"], "unlistedReported": unknown["billedUsd"], "planBilled": None}


def _go_outcomes():
    prices = json.loads(Path(_PRICES).read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc)
    def row(model, hours, cost, provider="opencode-go"):
        stamp = now - timedelta(hours=hours)
        return [stamp.date().isoformat(), provider, model, 1, 0, 1, 0, 0, stamp.isoformat(), cost]
    rows = [row("glm-5.2", h, cost) for h, cost in ((1,.5),(5,1),(6,2),(7*24,3),(8*24,4),(30*24,5),(31*24,99),(-1,99))]
    rows += [row("kimi-k3", 1, .25), row("glm-5.2", 1, None), row("glm-5.2", 1, 99, "openrouter")]
    unset = go_windows(rows, prices, now=now)
    glm = next(item for item in unset["models"] if item["model"] == "glm-5.2")
    assert [w["usedUsd"] for w in glm["windows"]] == [1.5,6.5,15.5], glm
    assert all(w["limitUsd"] is None for m in unset["models"] for w in m["windows"])
    assert [w["missingCosts"] for w in glm["windows"]] == [1,1,1]
    for tier, expected in (("go",[12,30,60]),("go-plus",[36,90,180])):
        card = go_windows(rows, prices, tier, now=now)
        assert [w["limitUsd"] for w in card["models"][0]["windows"]] == expected
    assert go_windows(rows, prices, "invalid", now=now)["tier"] is None
    return {"glmUsed": [w["usedUsd"] for w in glm["windows"]], "unsetLimits": [w["limitUsd"] for w in glm["windows"]]}


def _go_source_outcomes(scratch: Path) -> dict:
    """A fixture OpenCode database with one Go limit refusal among errors that are not refusals, read the way the pane reads it."""
    prices = json.loads(Path(_PRICES).read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc)
    database = scratch / "opencode-go-source.db"
    database.unlink(missing_ok=True)
    db = sqlite3.connect(database)
    db.execute("CREATE TABLE message (id TEXT PRIMARY KEY, time_created INTEGER, data TEXT)")
    db.execute("CREATE TABLE credential (id TEXT, value TEXT)")
    def message(key, hours, provider, error=None, cost=None):
        data = {"role": "assistant", "providerID": provider, "modelID": "glm-5.2", "tokens": {"input": 10, "output": 5, "cache": {"read": 0, "write": 0}}}
        if cost is not None:
            data["cost"] = cost
        if error is not None:
            data["error"] = error
        db.execute("INSERT INTO message VALUES (?,?,?)", (key, int((now - timedelta(hours=hours)).timestamp() * 1000), json.dumps(data)))
    message("spent", 1, "opencode-go", cost=0.75)
    message("limit", 0.5, "opencode-go", {"name": "APIError", "data": {"message": "5-hour usage limit reached for this model", "statusCode": 429,
            "responseHeaders": {"Retry-After": "7200"}}})
    message("aborted", 0.4, "opencode-go", {"name": "MessageAbortedError", "data": {"message": "The operation was aborted."}})
    message("auth", 0.3, "opencode-go", {"name": "UnknownError", "data": {"message": "Token refresh failed: 401"}})
    message("other", 0.2, "openrouter", {"name": "APIError", "data": {"message": "rate limit", "statusCode": 429}})
    db.commit(); db.close()
    before = database.stat().st_mtime_ns
    since = int((now - timedelta(days=31)).timestamp() * 1000)
    rows, refusals = _opencode_rows(database, since, timestamps=True), go_refusals(database, since)
    assert database.stat().st_mtime_ns == before, "the OpenCode database was written"
    assert [(r["status"], r["window"]) for r in refusals] == [(429, "5h")], refusals
    reset = datetime.fromisoformat(refusals[0]["resetsAt"])
    assert abs((reset - (now + timedelta(hours=1.5))).total_seconds()) < 5, refusals
    read_at = (now - timedelta(minutes=3)).isoformat(timespec="seconds")
    live = go_windows(rows, prices, "go", now=now, refusals=refusals, read_at=read_at)
    windows = {w["window"]: w for w in live["models"][0]["windows"]}
    assert live["source"]["kind"] == "provider" and live["source"]["readAt"] == read_at, live["source"]
    assert windows["5h"]["source"] == "provider" and windows["5h"]["provider"]["state"] == "limit reached", windows["5h"]
    assert windows["5h"]["usedUsd"] == 0.75 and windows["7d"]["source"] == "local" and windows["30d"]["source"] == "local"
    expired = go_windows(rows, prices, "go", now=now + timedelta(hours=2), refusals=refusals, read_at=read_at)
    assert expired["source"]["kind"] == "local" and expired["models"][0]["providerLimit"]["active"] is False, expired["models"][0]
    no_reset = [{**refusals[0], "resetsAt": None}]
    assert go_windows(rows, prices, now=now, refusals=no_reset)["source"]["kind"] == "provider"
    assert go_windows(rows, prices, now=now + timedelta(hours=2), refusals=no_reset)["source"]["kind"] == "local"
    local = go_windows(rows, prices, "go", now=now, read_at=read_at)
    assert local["source"]["kind"] == "local" and local["source"]["label"].startswith("Computed on this PC"), local["source"]
    assert local["source"]["readAt"] == read_at and "no remaining Go quota" in local["source"]["providerCheck"]
    assert all(w["source"] == "local" and w["provider"] is None for w in local["models"][0]["windows"])
    card = (Path(__file__).resolve().parents[2] / "web/src/neyvia/next/NxUsageGo.jsx").read_text(encoding="utf-8")
    for needle in ("data?.source?.label", "data?.source?.readAt", "data?.source?.providerCheck", 'window.source === "provider"', "OpenCode Go said so"):
        assert needle in card, f"Go card does not show {needle}"
    return {"refusal": refusals[0]["message"], "live": live["source"]["label"], "fallback": local["source"]["label"],
            "fiveHour": windows["5h"]["provider"]["state"]}


def _native_request_outcomes():
    from types import SimpleNamespace
    from .neyvia_agent import request_usage_receipt, request_usage_receipts
    prices = json.loads(Path(_PRICES).read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc).isoformat()
    def request(inp, cached, out, model="gpt-6.1-sol"):
        return request_usage_receipt(SimpleNamespace(input_tokens=inp, output_tokens=out, total_tokens=inp+out,
                                    requests=1, input_tokens_details=SimpleNamespace(cached_tokens=cached)), model)
    requests = [request(100_000, 10_000, 1_000), request(300_000, 20_000, 2_000)]
    usage = {"inputTokens":400_000,"cachedInputTokens":30_000,"outputTokens":3_000,"requests":2,"requestUsage":requests}
    rows = native_request_rows(now,"openai-codex","gpt-6.1-sol", usage)
    assert len(rows) == 2 and all(row[6] == 1 for row in rows), rows
    built = aggregate({},[],rows,[],prices,_auth_plan())
    report = assemble(built["totals"],[],[],"day",{"active":False},1,sources=built["sources"])
    result = report["rows"][0]
    expected = sum(price_request(r[2],r[3],r[4],r[5],0,0,prices,stamp=r[7])["total"] for r in rows)
    assert result["apiEquivUsd"] == round(expected,4) and result["apiEquivHighUsd"] == result["apiEquivUsd"], result
    assert result["pricing"]["longContextRequests"] == 1 and result["pricing"]["requests"] == 2
    legacy = native_request_rows(now,"openai-codex","gpt-6.1-sol", {k:v for k,v in usage.items() if k != "requestUsage"})
    assert len(legacy) == 1 and legacy[0][6] == 2
    packed = SimpleNamespace(request_usage_entries=[SimpleNamespace(input_tokens=20,output_tokens=1,total_tokens=21,input_tokens_details=None),
                                                     SimpleNamespace(input_tokens=30,output_tokens=2,total_tokens=32,input_tokens_details=None)])
    assert len(request_usage_receipts(packed,"gpt-6.1-sol")) == 2
    from agents.usage import Usage
    normalized_missing = request_usage_receipt(Usage(input_tokens=40, output_tokens=2, total_tokens=42, requests=1), "gpt-6.1-sol")
    assert normalized_missing["cachedInputTokens"] is None, normalized_missing
    absent = request(40, None, 2)
    assert absent["cachedInputTokens"] is None and request(40,0,2)["cachedInputTokens"] == 0
    assert native_request_rows(now,"p","m", {**usage,"requestUsage":[requests[0]]})[0][6] == 2
    return {"exactUsd": result["apiEquivUsd"], "requests":2,"longContextRequests":1,"missingCache":absent["cachedInputTokens"]}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    work = Path(scratch) if scratch else Path(tempfile.mkdtemp(prefix="usage-proof-"))
    work.mkdir(parents=True, exist_ok=True)
    checks = {CONTRACT: _check_report_outcomes, RULE: _check_report_outcomes, PER_REQUEST: _per_request_outcomes,
              CODEX: lambda: _codex_outcomes(work), SIGN_IN: lambda: _sign_in_outcomes(work), NATIVE: lambda: _native_outcomes(work),
              REPORTED: lambda: _spend_outcomes(work), PLAN_BILL: lambda: _spend_outcomes(work),
              GO: _go_outcomes, NATIVE_REQUEST: _native_request_outcomes, GO_SOURCE: lambda: _go_source_outcomes(work)}
    cases, done = [], {}
    for identity, check in checks.items():
        if not wants(identity):
            continue
        if check not in done:
            done[check] = check()
        cases.append({"id": identity, "contracts": [identity], "ok": True, "observed": done[check]})
    return {"ok": bool(cases), "cases": cases, "contracts": [row["id"] for row in cases]}

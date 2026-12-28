"""Contracts: plural search merges several engines with grades and a counter-search; field methods change behaviour.

Run through neyvia.field-methods.contracts (manuals/cl/research-assistant.cl). Every check drives the real code:
public_web_search.search with stand-in engines (no network), the real differential table, the real pre-registration
store in a disposable folder, and the judge's real quick check and pre-registration hook. No model calls, no live state.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace


def _rows(*urls):
    return [{"title": f"Result {index}", "url": url, "snippet": f"snippet about coffee and heart {index}"} for index, url in enumerate(urls, 1)]


def _stub_search(args, engines, ddg=None, wiki=None):
    """Run the real search with stand-in transports. engines: ddgs name -> rows | Exception | ('sleep', seconds)."""
    from . import public_web_search as search_module
    saved = {name: getattr(search_module, name) for name in ("_engine_results", "_duckduckgo", "_wikipedia", "_load_engines")}

    def fake_engine(name, query, limit, region="us-en", timeout=8):
        value = engines.get(name, [])
        if isinstance(value, tuple) and value[0] == "sleep":
            time.sleep(value[1])
            return _rows("https://slow.example.org/" + name)
        if isinstance(value, BaseException):
            raise value
        return [dict(row, query=query, region=region) for row in value][:limit]

    def fake_ddg(query, limit, request, parser_type, region="wt-wt"):
        if isinstance(ddg, BaseException):
            raise ddg
        return list(ddg or [])[:limit]

    def fake_wiki(query, limit, request, language="en"):
        if isinstance(wiki, BaseException):
            raise wiki
        return list(wiki or [])[:limit]

    search_module._engine_results, search_module._duckduckgo, search_module._wikipedia = fake_engine, fake_ddg, fake_wiki
    search_module._load_engines = lambda: {}
    try:
        return search_module.search(args, request=lambda *a, **k: (b"", None), parser_type=object)
    finally:
        for name, value in saved.items():
            setattr(search_module, name, value)


def search_checks():
    from .public_web_search import grade_source, counter_query, detect_language, search
    checks = {}
    shared = "https://www.health.harvard.edu/heart-health/does-coffee-help-or-harm-your-heart"
    result = _stub_search({"query": "coffee heart health", "limit": 8, "timeoutSeconds": 3},
                          {"yandex": _rows(shared, "https://www.reddit.com/r/Coffee/comments/abc/heart/"),
                           "yahoo": _rows(shared + "?utm_source=x", "https://best-coffee-heart-tips.xyz/top-10"),
                           "startpage": RuntimeError("parser broke"), "brave": [], "mojeek": ("sleep", 5), "google": [], "bing": []},
                          ddg=_rows("https://en.wikipedia.org/wiki/Coffee", shared), wiki=_rows("https://en.wikipedia.org/wiki/Caffeine"))
    top = result["results"][0]
    checks["plural_search_merges_engines"] = (result["provider"].startswith("plural:") and result["enginesAnswered"] >= 4
                                              and top["url"].startswith(shared) and top["engineCount"] == 3
                                              and {hit["engine"] for hit in top["foundBy"]} == {"ddgs-yandex", "ddgs-yahoo", "duckduckgo-html"})
    statuses = {row["provider"]: row["status"] for row in result["transportAttempts"]}
    checks["plural_search_reports_every_engine"] = (statuses.get("ddgs-startpage") == "failed" and statuses.get("ddgs-brave") == "empty"
                                                    and statuses.get("ddgs-mojeek") == "timed_out" and statuses.get("searxng") == "not_configured"
                                                    and any("parser broke" in reason for reason in result["transportFailures"]))
    checks["plural_search_time_boxed"] = result["elapsedMs"] < 4500
    grades = {row["url"]: row["grade"] for row in result["results"]}
    checks["plural_search_grades_sources"] = (grades.get(shared) == "primary" and grades.get("https://en.wikipedia.org/wiki/Coffee") == "reputable"
                                              and grades.get("https://www.reddit.com/r/Coffee/comments/abc/heart/") == "forum"
                                              and grades.get("https://best-coffee-heart-tips.xyz/top-10") == "seo-farm"
                                              and all(row.get("gradeReason") for row in result["results"])
                                              and sum(result["grades"].values()) == len(result["results"]))
    farm = next(index for index, row in enumerate(result["results"]) if row["grade"] == "seo-farm")
    forum = next(index for index, row in enumerate(result["results"]) if row["grade"] == "forum")
    checks["plural_search_farms_rank_below_forums"] = farm > forum  # same rank and engine count: grade decides
    examples = {"https://github.com/godotengine/godot": "primary", "https://www.cdc.gov/x": "primary", "https://stackoverflow.com/questions/1": "forum",
                "https://www.reuters.com/a": "reputable", "https://godotengine.org/releases/4.5/": "primary", "https://example-site.net/page": "unknown"}
    checks["grade_rules_hold"] = all(grade_source(url, "", "", "Godot 4.5 release")[0] == grade for url, grade in examples.items())

    asked = _stub_search({"query": "Is coffee bad for your heart?", "limit": 6, "timeoutSeconds": 3},
                         {"yandex": _rows(shared), "yahoo": _rows("https://www.heart.org/coffee-myth"), "startpage": []},
                         ddg=_rows(shared), wiki=[])
    counter = asked["counterSearch"]
    checks["counter_search_runs_for_yes_no"] = (counter.get("query") == "coffee is not bad for your heart"
                                                and "ddgs-yandex" in counter.get("answeredBy", [])
                                                and "results" in counter and "note" in counter
                                                and counter_query("Does coffee cause cancer?") == "coffee does not cause cancer")
    plain = _stub_search({"query": "Godot 4.5 release date", "limit": 6, "timeoutSeconds": 3}, {"yandex": _rows("https://godotengine.org/releases/4.5/")})
    checks["counter_search_skipped_for_lookups"] = "skipped" in plain["counterSearch"] and not any(
        row["provider"].startswith("counter:") for row in plain["transportAttempts"])
    french = _stub_search({"query": "date de sortie de Godot 4.5", "limit": 6, "timeoutSeconds": 3}, {"yandex": _rows("https://godotengine.org/releases/4.5/")})
    checks["second_language_searched"] = (detect_language("date de sortie de Godot 4.5") == "fr" and french["languages"] == ["fr", "en"]
                                          and any(row["provider"] == "ddgs-yandex@en" for row in french["transportAttempts"])
                                          and french["results"][0]["engineCount"] == 1 and len(french["results"][0]["foundBy"]) == 2)
    try:
        _stub_search({"query": "anything", "timeoutSeconds": 2}, {name: RuntimeError("down") for name in
                     ("yandex", "yahoo", "startpage", "brave", "mojeek", "google", "bing")}, ddg=PermissionError("verification page, not bypassed"),
                     wiki=RuntimeError("down"))
        checks["all_engines_down_says_so"] = False
    except RuntimeError as exc:
        checks["all_engines_down_says_so"] = "unavailable" in str(exc) and "verification page" in str(exc)
    challenged = _stub_search({"query": "coffee heart", "timeoutSeconds": 2}, {"yandex": _rows(shared)}, ddg=PermissionError("DuckDuckGo served a human-verification page; not solved or bypassed"))
    checks["challenge_reported_not_bypassed"] = any(row["provider"] == "duckduckgo-html" and row["status"] == "challenge"
                                                    for row in challenged["transportAttempts"])
    checks["results_keep_title_url_snippet"] = all(row.get("url") and "title" in row and "snippet" in row for row in result["results"])
    return checks, search


def differential_checks():
    from .field_methods import differential
    from .trajectory_judge.quick import quick_check
    checks = {}
    look = differential("Traceback (most recent call last):\n  File \"a.py\", line 1\nModuleNotFoundError: No module named 'requests'", "python a.py", 3)
    costs = [rival["cost"] for rival in look["rivals"]]
    checks["differential_lists_rival_causes"] = look["families"] == ["missing-module"] and len(look["rivals"]) >= 3 and look["recognized"]
    checks["differential_cheapest_check_first"] = costs == sorted(costs) and "pip show requests" in look["firstCheck"]
    unknown = differential("something odd happened", "make")
    checks["differential_unknown_failure_still_plans"] = (unknown["families"] == ["unrecognized"] and not unknown["recognized"]
                                                         and any("first error line" in rival["check"] for rival in unknown["rivals"]))
    steps = [{"kind": "user", "id": "u1", "data": {"author": "person"}}]
    for index in range(3):
        steps.append({"kind": "tool", "id": f"t{index}", "data": {"category": "command", "command": "python app.py", "exitCode": 1,
                      "output": "Error: listen EADDRINUSE: address already in use :::5173"}})
    quick = quick_check(steps, "")
    loop = next((row for row in quick["findings"] if row["kind"] == "same-failure"), {})
    checks["judge_quick_attaches_differential"] = (loop.get("differential", {}).get("families") == ["port-in-use"]
                                                   and ":5173" in loop["differential"]["firstCheck"]
                                                   and loop["differential"]["firstCheck"] in loop["nextAction"])
    return checks


def preregistration_checks():
    from .field_methods import preregister, check, unmet_for_claim
    from .trajectory_judge import JudgeService
    checks = {}
    base = Path(tempfile.mkdtemp(prefix="field-methods-"))
    try:
        criteria = [{"id": "fast", "text": "Search answers in under 5 seconds"}, {"id": "plural", "text": "At least three engines merged"}]
        first = preregister("plural-search", criteria, hypothesis="Fan-out finds more primary sources", session_id="claude:abc", root=base)
        again = preregister("plural-search", criteria, hypothesis="Fan-out finds more primary sources", root=base)
        moved = preregister("plural-search", [{"id": "fast", "text": "Search answers in under 9 seconds"}, criteria[1]], root=base)
        checks["preregistration_freezes_criteria"] = (first["status"] == "frozen" and len(first["original"]["sha256"]) == 64
                                                      and again["status"] == "unchanged" and moved["status"] == "refused")
        partial = check("plural-search", {"plural": "4 engines answered in the 18 Nov receipt"}, root=base)
        checks["preregistration_check_needs_evidence"] = partial["status"] == "not_met" and partial["met"] == 1 and partial["of"] == 2
        record = SimpleNamespace(root=base)
        look = {"findings": [], "clean": True, "signals": {}}
        held = JudgeService._preregistered(record, look, {"sessionId": "claude:abc"}, "claude:abc", "The search work is done.")
        checks["judge_names_unmet_criteria_on_done"] = (not held["clean"] and held["findings"][0]["kind"] == "preregistered-unmet"
                                                        and "under 5 seconds" in held["findings"][0]["nextAction"])
        quiet = JudgeService._preregistered(record, look, {"sessionId": "claude:abc"}, "claude:abc", "Still reading the code.")
        checks["judge_silent_without_done_claim"] = quiet["clean"]
        amended = preregister("plural-search", [{"id": "fast", "text": "Search answers in under 9 seconds"}, criteria[1]],
                              amend_reason="Home connection is slower than measured", root=base)
        full = check("plural-search", {"fast": "6.1 s measured live", "plural": "4 engines answered in the 18 Nov receipt"}, root=base)
        checks["moved_goalposts_stay_visible"] = (amended["status"] == "amended" and amended["amendments"][0]["reworded"] == ["fast"]
                                                  and amended["amendments"][0]["afterEvidence"] is True
                                                  and full["status"] == "met" and full["goalpostsMoved"] is True
                                                  and full["originalSha256"] != full["currentSha256"] and bool(full["notes"]))
        cleared = JudgeService._preregistered(record, look, {"sessionId": "claude:abc"}, "claude:abc", "The search work is done.")
        checks["judge_clears_after_met_check"] = cleared["clean"] and not unmet_for_claim("claude:abc", base)
        saved = json.loads((base / ".agent_control" / "preregistrations" / "plural-search.json").read_text(encoding="utf-8"))
        checks["preregistration_receipt_on_disk"] = saved["original"]["criteria"][0]["text"] == "Search answers in under 5 seconds" and len(saved["checks"]) == 2
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return checks


def self_check():
    checks, _ = search_checks()
    checks.update(differential_checks())
    checks.update(preregistration_checks())
    return {"passed": all(checks.values()), "count": len(checks), "contracts": checks}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))

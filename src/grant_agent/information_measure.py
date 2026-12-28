"""One-command T4 measurements over recorded requests, answers and tool events.

Run with PYTHONPATH=src python -m grant_agent.information_measure --help.
The default memory/use panels are explicitly scripted mechanism replays; they
are never presented as observations of Paul's live chats or semantic recall.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import statistics
import tempfile
import time
import re
from types import SimpleNamespace

from . import use_count
from .web_answer import answer, _date_key

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "docs/research/intent"


def load(path):
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()] if str(path).endswith(".jsonl") else json.loads(text)


def memory_found(panel, *, store=None, owner=None, project=None, meaning=False):
    """Public read-only automatic projection; never a model-issued recall call."""
    from .memory_recall import packet_from_rows, packet_from_store
    panel = load(panel)
    results = []
    for row in panel["requests"]:
        started = time.monotonic()
        try:
            if store:
                packet = packet_from_store(row["request"], store, owner=owner, project=project,
                                           destination="provider", meaning=meaning)
            else:
                packet = packet_from_rows(row["request"], panel["memories"], destination="provider", meaning=meaning,
                                          as_of=panel.get("asOf"))
            arrived = {r["id"] for r in packet["selected"]}
            expected = set(row["expected"])
            results.append({"id": row["id"], "expected": sorted(expected), "arrived": sorted(arrived),
                            "found": len(expected & arrived), "shouldArrive": len(expected),
                            "missed": sorted(expected - arrived), "unexpected": sorted(arrived - expected),
                            "seconds": time.monotonic() - started})
        except Exception as exc:
            results.append({"id": row["id"], "expected": row["expected"], "arrived": [], "found": 0,
                            "shouldArrive": len(set(row["expected"])), "error": str(exc)[:300],
                            "seconds": time.monotonic() - started})
    expected = sum(r["shouldArrive"] for r in results)
    found = sum(r["found"] for r in results)
    return {"metric": "memory-found", "value": found / expected if expected else None, "found": found,
            "shouldArrive": expected, "sampleSize": len(results), "cases": results,
            "method": "Automatic public memory packet projection before a model; expected id coverage, index-only ids do not count; " + ("existing meaning encoder enabled" if meaning else "lexical path, meaning disabled"),
            "evidence_status": panel.get("evidence_status", "recorded-request replay") + ("; real read-only store" if store else "; supplied memory snapshot"),
            "failures": [r for r in results if r.get("error") or r["found"] < r["shouldArrive"]],
            "medianSeconds": statistics.median(r["seconds"] for r in results) if results else None,
            "cost": {"modelUsd": 0, "totalUsd": None, "basis": "Deterministic local replay; CPU/optional installed encoder cost not priced"}}


def info_used(panel=None, *, root=None):
    if panel is None:
        result = use_count.report(root)
        return {**result, "value": result["share"], "sampleSize": result["handed"],
                "evidence_status": "runtime literal-use ledger", "failures": result.get("failures", []),
                "cost": {"modelUsd": 0, "totalUsd": None, "basis": "Local counters; CPU unpriced"}}
    records = load(panel)
    with tempfile.TemporaryDirectory(prefix="neyvia-info-used-") as temp:
        for row in records:
            turn = row["turn"]
            use_count.start_turn(temp, row.get("session", turn), turn)
            for event in row["events"]:
                if event["kind"] == "handed":
                    use_count.hand(temp, turn, event["source"], event["facts"])
                else:
                    use_count.consume(temp, turn, event["text"], via=event["kind"])
        result = use_count.report(temp)
    return {**result, "value": result["share"], "sampleSize": result["handed"],
            "evidence_status": "scripted ordered delivery/action replay" if Path(panel).name == "T4-use-requests.json" else "supplied recorded delivery/action replay",
            "failures": [], "cost": {"modelUsd": 0, "totalUsd": None, "basis": "Local counters; CPU unpriced"}}


def research_right(panel, *, saved_pages=None, timeout=20, workers=4, limit=None):
    """Gold is held here; only the public question reaches web.answer."""
    frozen = load(panel)
    questions = frozen["questions"][:limit] if limit else frozen["questions"]
    pages = load(saved_pages) if saved_pages else None
    from .native_tools import NativeToolRegistry
    with tempfile.TemporaryDirectory(prefix="neyvia-research-right-") as temp:
        registry = NativeToolRegistry(Path(temp))
        def run(row):
            started = time.monotonic()
            try:
                result = answer(row["question"], registry=registry, saved_pages=pages, timeout_seconds=timeout)
                # Exact normalized whole answer only, with date equivalence.
                # No substring-of-passage credit and no gold supplied to retrieval.
                allowed = [row["reference_answer"], *row.get("acceptedAnswers", [])]
                expected_not_found = row.get("notKnowable", False)
                correct = result["status"] == "not_found" if expected_not_found else (
                    result["status"] == "found" and any(_date_key(result["fact"]) == _date_key(a) for a in allowed)
                    and bool(result["passage"] and result["link"]))
                return {"id": row["id"], "correct": correct, "status": result["status"], "answer": result["fact"],
                        "seconds": round(time.monotonic() - started, 4), "evidence": result["evidence"],
                        "tried": result["tried"], "cost": result["cost"]}
            except Exception as exc:
                return {"id": row["id"], "correct": False, "status": "failed", "error": str(exc)[:300],
                        "seconds": round(time.monotonic() - started, 4)}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(run, questions))
    return {"metric": "research-right", "value": sum(r["correct"] for r in results) / len(results) if results else None,
            "correct": sum(r["correct"] for r in results), "sampleSize": len(results),
            "medianSeconds": statistics.median(r["seconds"] for r in results) if results else None,
            "method": ("Frozen C10 question panel; " if frozen.get("revision") else "Supplied frozen question panel; ") + "exact whole-answer/date-equivalent match, a conservative correctness lower bound; failures/abstentions stay in denominator. No semantic judge; no gold URLs or answers enter retrieval.",
            "evidence_status": "saved public pages replay" if pages is not None else "live public search and HTTP; no model calls",
            "panelSha256": hashlib.sha256(Path(panel).read_bytes()).hexdigest(),
            "configuration": {"timeoutSeconds": timeout, "workers": workers, "savedPages": bool(saved_pages)},
            "sourceBindings": {name: hashlib.sha256((Path(__file__).parent / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                               for name in ("web_answer.py", "information_measure.py", "public_web_search.py", "web_documents.py", "research_journey.py")},
            "cost": {"modelUsd": 0, "totalUsd": None, "basis": "No model calls; any configured search, network/CPU costs unmetered"},
            "failures": [r["id"] for r in results if not r["correct"]], "cases": results}


def row(result, tag):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", tag):
        raise ValueError("Measurement tag must be a short lowercase name")
    at = datetime.now(timezone.utc)
    metric = result["metric"]
    pairs = {"memory-found": ("found", "shouldArrive"), "info-used": ("used", "handed"), "research-right": ("correct", "sampleSize")}
    numerator, denominator = pairs[metric]
    ci = {"method": "not-estimable", "reason": "Fixed replay panel; not a random sample"}
    pointer = lambda name: {"receipt": "measurement", "pointer": "/" + name}
    metrics = [{"name": metric, "unit": "fraction", "value": result["value"], "ci_request": ci, "ci": ci,
                "calculation": {"op": "divide", "args": [pointer(numerator), pointer(denominator)]}}] if result["value"] is not None else []
    if result.get("medianSeconds") is not None:
        metrics.append({"name": metric + "-median-seconds", "unit": "seconds", "value": result["medianSeconds"],
                        "calculation": {"op": "median", "args": [{"receipt": "measurement", "pointer": "/cases", "field": "/seconds"}]},
                        "ci_request": ci, "ci": ci})
    for index, source in enumerate(result.get("sources", [])):
        metrics.append({"name": "info-used:" + source["source"], "unit": "fraction", "value": source["share"],
                        "used": source["used"], "handed": source["handed"], "ci_request": ci, "ci": ci,
                        "calculation": {"op": "divide", "args": [pointer(f"sources/{index}/used"), pointer(f"sources/{index}/handed")]}})
    encoded = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    digest = hashlib.sha256(encoded).hexdigest()
    identity = metric + "-" + at.strftime("%Y%m%d") + "-" + tag + "-" + digest[:8]
    path = DATA / "T4" / (identity + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded)
    return {"schema": "neyvia.efficiency-result.v1", "id": identity,
            "metric_id": metric, "study": "T4 information", "at": at.isoformat(),
            "evidence_status": "raw-verified" if metrics else "unverified", "evidence_basis": result["evidence_status"],
            "receipts": [{"id": "measurement", "path": path.relative_to(REPO).as_posix(), "sha256": digest, "kind": "raw"}],
            "method": result["method"], "models": ["none; deterministic code"],
            "tasks": {"description": metric + " recorded inputs", "count": result["sampleSize"], "repetitions": 1, "independent_unit": "request"},
            "metrics": metrics, "cost": result["cost"], "failures": result["failures"],
            "limitations": ["Literal reuse is not causal or semantic use; names/numbers can coincide and paraphrases can be missed."] if metric == "info-used" else
                           ["Scripted/snapshot memory replay is not the live automatic-recall rate."] if metric == "memory-found" else
                           ["Quick extractive lookup is not the multi-hop model research arm behind C10; strict match can reject a correct paraphrase. No general accuracy or speed superiority claim."],
            "sample_size": result["sampleSize"]}


def verify():
    """Executable manual contract checks with bounded planted inputs, no test files."""
    from .result_stamp import page_metadata, stamp
    from .turn_clock import line, start
    from .web_documents import WebDocuments
    checks = []
    def require(ok, name):
        checks.append({"check": "information." + name, "kind": "broken", "passed": bool(ok)})
        if not ok:
            raise ValueError("information." + name)
    pages = [
        {"url": "https://archive.example.org/aster", "title": "Aster mission", "text": "Aster mission launched on 12 March 2022. Its instruments record solar weather every hour.", "pageDate": "2022-03-13", "fetchedAt": "2026-11-13T10:00:00Z"},
        {"url": "https://space.example.net/aster", "title": "Aster mission", "text": "Independent mission archive. Aster mission launched on 12 March 2022. It studies solar weather.", "pageDate": "2023-04-05", "fetchedAt": "2026-11-13T11:00:00Z"},
    ]
    result = answer("When did Aster mission launch?", saved_pages=pages)
    require(result["status"] == "found" and result["fact"] == "12 March 2022" and result["agreement"], "independent-agreement")
    require(all(e["passage"] == next(p["text"] for p in pages if p["url"] == e["link"])[e["start"]:e["end"]] for e in result["evidence"]), "exact-passages")
    conflict = [pages[0], {**pages[1], "text": pages[1]["text"].replace("12 March", "13 March")}]
    result = answer("When did Aster mission launch?", saved_pages=conflict)
    require(result["status"] == "disagreement" and len(result["evidence"]) == 2 and all(e["pageDate"] for e in result["evidence"]), "dated-disagreement")
    result = answer("Who will win the Aster mission award tomorrow?", saved_pages=pages)
    require(result["status"] == "not_found" and result["tried"], "unknowable-abstention")
    from .web_answer import _extract
    require(_extract("How old was Stephen Baldwin when Hailey and Justin got married?", "September 2018: Alec Baldwin reveals Justin Bieber and Hailey Bieber got married") is None, "age-is-not-event-year")
    require(_extract("Of the four main characters on Seinfeld, which actor is the oldest?", "Michael Richards was born on July 24, 1949, and is the oldest of the four main cast members.") == "Michael Richards", "named-comparison")
    require(page_metadata(b'<meta property="article:published_time" content="2024-04-09">')["pageDate"] == "2024-04-09", "page-date")
    require(page_metadata(b'<p>The mission began in 1972.</p>')["pageDate"] is None, "no-invented-page-date")
    require('via="remembered"' in stamp("web.read", payload={"fetchedAt": "2024-01-01T00:00:00Z"}) and 'true="unknown"' in stamp("web.search"), "cache-and-search-stamps")
    require("since=3600s" in line(1794528000, now=datetime.fromtimestamp(1794531600, timezone.utc), zone="Europe/Paris"), "turn-elapsed")
    with tempfile.TemporaryDirectory(prefix="neyvia-information-contract-") as temp:
        root = Path(temp)
        use_count.start_turn(root, "chat", "first", 100)
        use_count.hand(root, "first", "memory", ["Ada Lovelace chose AX_314.", "The limit is 42 units."])
        use_count.consume(root, "first", "The limit is 142 units.")
        require(use_count.report(root, "first")["used"] == 0, "numeric-boundaries")
        use_count.consume(root, "first", {"content": "Ada Lovelace chose AX_314."}, via="written.files")
        require(use_count.report(root, "first")["used"] == 1, "used-over-handed")
        require(use_count.start_turn(root, "chat", "second", 3700) == 100, "chat-local-clock")
        require(use_count.start_turn(root, "other-chat", "third", 4000) is None, "clock-chat-isolation")
        run = SimpleNamespace(data={"sessionId": "chat", "runId": "fourth"}, memory_packet={})
        message = start(root, run, "What time is it?")
        require("M clock today=" in message and "local=" in message and "since=" in message, "turn-injection")
        # The real native registry, immutable document store and MCP/CL renderers.
        from .native_tools import NativeToolRegistry
        registry = NativeToolRegistry(root)
        (root / "fact.txt").write_text("Ada Lovelace chose AX_314.", encoding="utf-8")
        observed = registry.call("workspace.read", {"path": "fact.txt"})
        require(observed["ok"] and observed["result"]["resultStamp"].startswith("M stamp "), "real-file-result-stamp")
        registry._handlers["web.answer"] = lambda args: answer(args["question"], registry=registry, saved_pages=pages)
        observed = registry.call("web.answer", {"question": "When did Aster mission launch?"})
        require(observed["ok"] and observed["result"]["fact"] == "12 March 2022", "native-answer-tool")
        from .ui_visibility import join_mcp
        mcp = join_mcp(root, "web.answer", {}, {"content": [{"type": "text", "text": observed["result"]["cl"]}], "structuredContent": observed}, session_id="chat")
        require(mcp["content"][0]["text"].startswith("M stamp "), "mcp-result-stamp")
        from .cl.host import HostContext
        host = HostContext({}, lambda *a, **k: {}, root=root)
        state = host._state("web", observed["result"], observer="web.answer", args={})
        require(state.startswith("M stamp "), "cl-result-stamp")
        docs = WebDocuments(root)
        text, metadata = docs.save("https://archive.example.org/dated", "Aster mission launched on 12 March 2022.", {"url": "https://archive.example.org/dated", "finalUrl": "https://archive.example.org/dated", "title": "Aster"}, b'<meta name="date" content="2022-03-13">Aster mission launched on 12 March 2022.')
        quote = docs.cite({"document": metadata["document"], "start": 0, "end": len(text)})["citation"]
        require(quote["quote"] == text and quote["pageDate"] == "2022-03-13" and quote["fetchedAt"], "dated-document-citation")
    return {"ok": True, "checks": checks, "boundary": "Scripted sources/turns, real production extraction/store/renderers; no provider, Windows screen or live-chat proof"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metric", choices=["memory-found", "info-used", "research-right", "verify"])
    parser.add_argument("--panel", type=Path)
    parser.add_argument("--store", type=Path, help="Explicit read-only memory SQLite store")
    parser.add_argument("--owner")
    parser.add_argument("--project")
    parser.add_argument("--meaning", action="store_true", help="Use the existing memory meaning encoder; never download/train one here")
    parser.add_argument("--root", type=Path, help="Read info-used from this runtime state root")
    parser.add_argument("--saved-pages", type=Path)
    parser.add_argument("--timeout", type=float, default=20)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--append", type=Path, help="Append a neyvia.efficiency-result.v1 row")
    parser.add_argument("--tag", default="container")
    args = parser.parse_args(argv)
    if args.metric == "verify":
        result = verify()
    elif args.metric == "memory-found":
        result = memory_found(args.panel or DATA / "T4-memory-requests.json", store=args.store, owner=args.owner, project=args.project, meaning=args.meaning)
    elif args.metric == "info-used":
        result = info_used(args.panel or (None if args.root else DATA / "T4-use-requests.json"), root=args.root)
    else:
        result = research_right(args.panel or DATA / "T4-questions.json", saved_pages=args.saved_pages, timeout=args.timeout, workers=args.workers, limit=args.limit)
    if args.append:
        if args.metric == "verify":
            parser.error("Contract checks are not a scoreboard measurement")
        if args.append.resolve() != (DATA / "T4.jsonl").resolve():
            parser.error("Only docs/research/intent/T4.jsonl may be appended by T4")
        args.append.parent.mkdir(parents=True, exist_ok=True)
        with args.append.open("a", encoding="utf-8") as out:
            out.write(json.dumps(row(result, args.tag), ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

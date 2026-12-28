#!/usr/bin/env python
"""Measure how Neyvia chats use tools: calls, failures by cause, durations, and how much shell time was really file work.

Reads chat streams (`chat-turn-*.jsonl`, one event per line) that a Neyvia service wrote. Point it at a read-only copy
of them (the night-40 tools lane keeps one in `.neyvia/replay/chat_streams`); it never writes to the folder it reads.

    python scripts/tool_stats.py --streams .neyvia/replay/chat_streams
    python scripts/tool_stats.py --streams DIR --json out.json --label before
    python scripts/tool_stats.py --compare before.json after.json
    python scripts/tool_stats.py --streams DIR --replay --limit 300     # re-run servable read commands both ways

A call is "failed" when the stream marks it failed or its exit code is not zero. Failures are sorted by cause with
plain regular expressions on the output; `avoidable` causes are the ones a quiet repair can remove (wrong path,
shell quoting, a search with no match reported as a failure, a command a shell does not know).
"""

from __future__ import annotations

import argparse
import collections
import datetime
import glob
import json
import os
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from grant_agent.tool_repair import classify, unwrap  # noqa: E402

# (cause, regex, avoidable). First match wins; order matters.
CAUSES = [
    ("quoting-or-syntax", re.compile(r"SyntaxError|ParserError|ParseException|IndentationError|unexpected token|unterminated|"
                                     r"Missing (?:closing|terminator)|is not a valid statement separator|UnexpectedToken|"
                                     r"unexpected EOF|Unexpected end of", re.I), True),
    ("path-not-found", re.compile(r"Cannot find path|does not exist|No such file|os error 2|introuvable|ItemNotFound|"
                                  r"FileNotFoundError|cannot find the (?:path|file)|n'existe pas|PathNotFound", re.I), True),
    ("command-not-found", re.compile(r"is not recognized|CommandNotFoundException|n'est pas reconnu|command not found|"
                                     r"ObjectNotFound: \(\w+:String\)", re.I), True),
    ("parameter-error", re.compile(r"A parameter cannot be found|ParameterBindingException|Cannot bind argument|"
                                   r"unrecognized (?:arguments|option)", re.I), True),
    ("file-in-use", re.compile(r"being used by another process|en cours d'utilisation|PermissionError|Access (?:to the path )?is denied|"
                               r"accès refusé|EBUSY|EPERM", re.I), False),
    ("timeout", re.compile(r"timed out|timeout|Timed out", re.I), False),
    ("git-identity", re.compile(r"Author identity unknown|unable to auto-detect email", re.I), False),
    ("python-error", re.compile(r"Traceback \(most recent call last\)|Error:|Exception", re.I), False),
]
NO_MATCH_TOOLS = {"search"}
# Codex's own shell and Neyvia's command tool (codexshell lane, 1 Nov): both are shell calls.
SHELL_TOOLS = {"commandExecution", "neyvia.terminal.exec"}
FAST = {"in-process", "direct", "mixed"}
PLAIN_FILE_KINDS = ("read", "search", "list")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--streams", nargs="+", default=[str(ROOT / ".neyvia" / "replay" / "chat_streams")],
                        help="folders or files of chat-turn-*.jsonl streams (read only)")
    parser.add_argument("--since", help="only events at or after this date (YYYY-MM-DD or ISO time, local)")
    parser.add_argument("--until", help="only events before this date")
    parser.add_argument("--json", help="write the full report as JSON to this path")
    parser.add_argument("--label", default="", help="a name stored in the JSON report")
    parser.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"), help="print before/after of two JSON reports")
    parser.add_argument("--replay", action="store_true", help="re-run recorded read-only commands through the fast path and the shell")
    parser.add_argument("--limit", type=int, default=200, help="most commands to replay")
    parser.add_argument("--top", type=int, default=8)
    return parser.parse_args()


def to_epoch(value):
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(value).timestamp()
    except ValueError:
        raise SystemExit(f"cannot read date {value!r}")


def stream_files(paths):
    found = []
    for path in paths:
        if os.path.isdir(path):
            found += sorted(glob.glob(os.path.join(path, "*.jsonl")))
        elif os.path.isfile(path):
            found.append(path)
    return found


def load_calls(files, since=None, until=None):
    """Pair item/started with item/completed by callId; return one dict per tool call."""
    calls = []
    for path in files:
        started = {}
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("kind") != "runtime.tool":
                    continue
                data = event.get("data") or {}
                at = event.get("at") or 0
                if since and at < since or until and at >= until:
                    continue
                call_id = data.get("callId") or data.get("itemId")
                if data.get("eventType") == "item/started":
                    started[call_id] = (at, data)
                elif data.get("eventType") == "item/completed":
                    began, first = started.pop(call_id, (None, {}))
                    calls.append({
                        "chat": os.path.basename(path), "tool": data.get("tool") or "?", "at": at,
                        "seconds": round(at - began, 3) if began else None,
                        "command": data.get("command") or first.get("command") or "",
                        "input": data.get("input") or first.get("input") or "",
                        "output": data.get("output") or "", "error": data.get("error") or "",
                        "status": data.get("toolStatus") or data.get("status") or "",
                        "exitCode": data.get("exitCode"),
                        "servedBy": data.get("servedBy") or ("shell" if data.get("tool") == "commandExecution" else None),
                    })
    return calls


def failure_cause(call, kind):
    text = (call["error"] + "\n" + call["output"])[:6000]
    if call["tool"] in SHELL_TOOLS:
        if kind in NO_MATCH_TOOLS and call["exitCode"] == 1 and not call["output"].strip():
            return "search-no-match", True
        if kind == "search" and call["exitCode"] == 1:
            return "search-no-match", True
    for name, pattern, avoidable in CAUSES:
        if pattern.search(text):
            return name, avoidable
    if call["tool"].startswith("neyvia."):
        return "neyvia-tool-error", False
    return "command-exit-nonzero", False


def is_failed(call):
    if call["status"] == "failed":
        return True
    code = call["exitCode"]
    return call["tool"] in SHELL_TOOLS and isinstance(code, int) and code != 0


def pct(part, whole):
    return round(100.0 * part / whole, 1) if whole else 0.0


def median(values):
    values = [v for v in values if v is not None]
    return round(statistics.median(values), 2) if values else None


def percentile(values, q):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    return round(values[min(len(values) - 1, int(q * len(values)))], 2)


def build_report(calls, label=""):
    per_tool = collections.defaultdict(lambda: {"calls": 0, "failed": 0, "seconds": []})
    shell_kinds = collections.defaultdict(lambda: {"calls": 0, "failed": 0, "seconds": []})
    causes = collections.Counter()
    avoidable = 0
    failed_total = 0
    for call in calls:
        tool = call["tool"]
        failed = is_failed(call)
        bucket = per_tool[tool]
        bucket["calls"] += 1
        bucket["seconds"].append(call["seconds"])
        kind = None
        if tool in SHELL_TOOLS:
            shell, inner = unwrap(call["command"])
            kind = classify(inner)["kind"]
            sk = shell_kinds[kind]
            sk["calls"] += 1
            sk["seconds"].append(call["seconds"])
        if failed:
            failed_total += 1
            bucket["failed"] += 1
            cause, fixable = failure_cause(call, kind)
            causes[(tool if tool not in SHELL_TOOLS else f"shell:{kind}", cause)] += 1
            avoidable += 1 if fixable else 0
            if kind:
                shell_kinds[kind]["failed"] += 1
    total = len(calls)
    shell_calls = sum(per_tool[t]["calls"] for t in SHELL_TOOLS if t in per_tool)
    file_kinds = ("read", "search", "list", "write")
    shell_file = sum(shell_kinds[k]["calls"] for k in file_kinds)
    shell_seconds = sum(s for t in SHELL_TOOLS if t in per_tool for s in per_tool[t]["seconds"] if s)
    # Gate 1 of the codexshell lane: plain file reads, listings and searches, and how many the fast layer served.
    plain = [c for c in calls if c["tool"] in SHELL_TOOLS and classify(unwrap(c["command"])[1])["kind"] in PLAIN_FILE_KINDS]
    plain_fast = [c for c in plain if c.get("servedBy") in FAST]
    file_seconds = sum(s for k in file_kinds for s in shell_kinds[k]["seconds"] if s)
    all_seconds = [c["seconds"] for c in calls]
    # Neyvia-side tools are the ones the harness can speed up; Codex's own item types are not.
    report = {
        "label": label,
        "chats": len({c["chat"] for c in calls}),
        "toolCalls": total,
        "failed": failed_total,
        "failedPct": pct(failed_total, total),
        "avoidableFailed": avoidable,
        "avoidableFailedPct": pct(avoidable, total),
        "shellCalls": shell_calls,
        "shellSharePct": pct(shell_calls, total),
        "shellFileWorkCalls": shell_file,
        "shellFileWorkSharePct": pct(shell_file, shell_calls),
        "shellFileWorkOfAllCallsPct": pct(shell_file, total),
        "shellSecondsTotal": round(shell_seconds),
        "shellFileWorkSeconds": round(file_seconds),
        "medianToolSeconds": median(all_seconds),
        "p90ToolSeconds": percentile(all_seconds, 0.9),
        "medianShellSeconds": median([s for t in SHELL_TOOLS if t in per_tool for s in per_tool[t]["seconds"]]),
        "plainFileCalls": len(plain),
        "plainFileServedFast": len(plain_fast),
        "plainFileServedFastPct": pct(len(plain_fast), len(plain)),
        "medianPlainFileSeconds": median([c["seconds"] for c in plain]),
        "medianPlainFileFastSeconds": median([c["seconds"] for c in plain_fast]),
        "neyviaShellCalls": per_tool["neyvia.terminal.exec"]["calls"] if "neyvia.terminal.exec" in per_tool else 0,
        "medianShellFileWorkSeconds": median([s for k in file_kinds for s in shell_kinds[k]["seconds"]]),
        "perTool": {
            tool: {"calls": v["calls"], "failed": v["failed"], "failedPct": pct(v["failed"], v["calls"]),
                   "medianSeconds": median(v["seconds"]), "p90Seconds": percentile(v["seconds"], 0.9)}
            for tool, v in sorted(per_tool.items(), key=lambda item: -item[1]["calls"])
        },
        "shellByKind": {
            kind: {"calls": v["calls"], "failed": v["failed"], "medianSeconds": median(v["seconds"]),
                   "totalSeconds": round(sum(s for s in v["seconds"] if s))}
            for kind, v in sorted(shell_kinds.items(), key=lambda item: -item[1]["calls"])
        },
        "failureCauses": [{"tool": tool, "cause": cause, "calls": count}
                          for (tool, cause), count in causes.most_common()],
    }
    return report


def print_report(report, top):
    print(f"== tool stats {report.get('label') or ''}: {report['chats']} chats, {report['toolCalls']} tool calls")
    print(f"failed: {report['failed']} ({report['failedPct']} %); avoidable by quiet repair: "
          f"{report['avoidableFailed']} ({report['avoidableFailedPct']} %)")
    print(f"shell: {report['shellCalls']} calls = {report['shellSharePct']} % of all calls, "
          f"{report['shellSecondsTotal']} s in total, median {report['medianShellSeconds']} s")
    print(f"shell calls that were plain file work (read/search/list/write): {report['shellFileWorkCalls']} = "
          f"{report['shellFileWorkSharePct']} % of shell calls, {report['shellFileWorkOfAllCallsPct']} % of all calls, "
          f"{report['shellFileWorkSeconds']} s, median {report['medianShellFileWorkSeconds']} s")
    print(f"plain reads, listings and searches: {report['plainFileCalls']}, served by the fast layer "
          f"{report['plainFileServedFast']} ({report['plainFileServedFastPct']} %), median {report['medianPlainFileSeconds']} s "
          f"(fast ones {report['medianPlainFileFastSeconds']} s); Neyvia command tool calls: {report['neyviaShellCalls']}")
    print(f"all tools: median {report['medianToolSeconds']} s, p90 {report['p90ToolSeconds']} s")
    print("\nper tool                      calls  failed  fail%  median s   p90 s")
    for tool, v in list(report["perTool"].items())[:top + 6]:
        print(f"  {tool:<26} {v['calls']:>6} {v['failed']:>7} {v['failedPct']:>6} {str(v['medianSeconds']):>9} {str(v['p90Seconds']):>8}")
    print("\nshell by what the command really was     calls  failed  median s  total s")
    for kind, v in report["shellByKind"].items():
        print(f"  {kind:<34} {v['calls']:>6} {v['failed']:>7} {str(v['medianSeconds']):>9} {v['totalSeconds']:>8}")
    print("\nfailure causes")
    for row in report["failureCauses"][:top * 2]:
        print(f"  {row['calls']:>5}  {row['tool']:<22} {row['cause']}")


def print_compare(before, after):
    rows = [("tool calls", "toolCalls"), ("failed %", "failedPct"), ("avoidable failed %", "avoidableFailedPct"),
            ("shell share of calls %", "shellSharePct"), ("shell calls that were file work %", "shellFileWorkSharePct"),
            ("shell seconds total", "shellSecondsTotal"), ("median shell s", "medianShellSeconds"),
            ("median shell file-work s", "medianShellFileWorkSeconds"), ("median tool s (all)", "medianToolSeconds"),
            ("p90 tool s (all)", "p90ToolSeconds")]
    print(f"{'':<36}{before.get('label') or 'before':>14}{after.get('label') or 'after':>14}")
    for name, key in rows:
        print(f"{name:<36}{str(before.get(key)):>14}{str(after.get(key)):>14}")


def replay(calls, limit):
    """Re-run recorded read-only commands both ways on this PC: through the shell, and through the fast path.
    Only commands the fast path claims are run, and those are read-only by construction."""
    from grant_agent import tool_fastpath
    from grant_agent.native_commands import execute_local_command
    picked = []
    seen = set()
    for call in calls:
        if call["tool"] not in SHELL_TOOLS:
            continue
        shell, inner = unwrap(call["command"])
        if not shell or inner in seen:
            continue
        info = classify(inner)
        if not info["readOnly"]:
            continue
        seen.add(inner)
        picked.append((call, inner))
    results = []
    for call, inner in picked:
        cwd = tool_fastpath.guess_cwd(inner) or str(ROOT)
        arguments = {"command": inner, "cwd": cwd}
        served = tool_fastpath.route(arguments, default_cwd=cwd)
        if served is None:
            results.append({"command": inner[:160], "served": False})
            continue
        if len([r for r in results if r["served"]]) >= limit:
            break
        try:
            shelled = execute_local_command({**arguments, "shell": "powershell", "timeoutMs": 60000}, default_cwd=cwd)
        except (OSError, RuntimeError, ValueError) as error:
            results.append({"command": inner[:160], "served": True, "shellError": str(error)})
            continue
        same_code = (served["exitCode"] == 0) == (shelled["exitCode"] == 0)
        norm = lambda text: ("".join(sorted(line.strip() for line in (text or "").splitlines())) if re.search(r"(^|;)\s*rg\b", inner) else re.sub(r"\s+", "", text or ""))
        same_text = lambda a, b, cut: a == b or bool(cut) and (a.startswith(b[:-8] or b) or b.startswith(a[:-8] or a))
        results.append({
            "command": inner[:160], "served": True, "by": served.get("servedBy"), "fastMs": served["durationMs"],
            "shellMs": shelled["durationMs"], "sameOutcome": same_code,
            "sameOutput": served["exitCode"] != 0 or same_text(norm(served["stdout"]), norm(shelled["stdout"]),
                                                               served.get("truncated") or shelled.get("truncated")),
        })
    ran = [r for r in results if r["served"] and "fastMs" in r]
    print(f"replay: {len(results)} read-only commands looked at, {len(ran)} served by the fast path")
    if ran:
        print(f"  fast median {median([r['fastMs'] for r in ran])} ms, shell median {median([r['shellMs'] for r in ran])} ms")
        print(f"  same success/failure: {pct(sum(r['sameOutcome'] for r in ran), len(ran))} %, "
              f"same output text: {pct(sum(r['sameOutput'] for r in ran), len(ran))} %")
        for row in [r for r in ran if not (r["sameOutcome"] and r["sameOutput"])][:12]:
            print("  differs:", row["command"])
    return {"looked": len(results), "served": len(ran), "rows": ran}


def main():
    args = parse_args()
    if args.compare:
        print_compare(*(json.loads(Path(p).read_text(encoding="utf-8")) for p in args.compare))
        return 0
    calls = load_calls(stream_files(args.streams), to_epoch(args.since), to_epoch(args.until))
    report = build_report(calls, args.label)
    print_report(report, args.top)
    if args.replay:
        report["replay"] = replay(calls, args.limit)
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

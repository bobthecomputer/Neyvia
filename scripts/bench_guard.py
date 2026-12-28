"""PreToolUse hook for benchmark chats: refuse stopping processes by name.

A model under test once ran `taskkill //F //IM python.exe` to stop its own slow script, which stopped every Python
program on the PC (Paul's live Neyvia included). Stopping a process you started, by its PID, stays allowed.
Claude Code passes the tool call as JSON on stdin; exit code 2 blocks it and stderr goes back to the model.
Self-check: python scripts/bench_guard.py --check
"""
from __future__ import annotations

import json
import re
import sys

_SEGMENT = re.compile(r"[;&|\n]+")
_RULES = (
    (re.compile(r"\btaskkill\b[^;&|\n]*[/-]+im\b", re.I), "taskkill by image name"),
    (re.compile(r"\b(stop-process|spps)\b", re.I), "Stop-Process"),
    (re.compile(r"\|\s*(stop-process|spps|kill)\b", re.I), "a process list piped into a kill"),
    (re.compile(r"(^|[\s;&|(])kill\s+-(name|processname)\b", re.I), "kill by name"),
    (re.compile(r"\b(pkill|killall|tskill)\b", re.I), "pkill/killall/tskill"),
    (re.compile(r"\bpgrep\b[^\n]*\bkill\b|\bkill\b[^\n]*\$\(\s*pgrep", re.I), "kill fed by pgrep"),
    (re.compile(r"\bwmic\b[^\n]*\bprocess\b[^\n]*\b(delete|terminate)\b", re.I), "wmic process delete"),
    (re.compile(r"\b(invoke-cimmethod|invoke-wmimethod)\b[^\n]*terminate|\.terminate\(\s*\)", re.I), "WMI Terminate"),
    (re.compile(r"get-process[^\n]*\.kill\(|process_iter|\bos\.kill\b[^\n]*\bpid\s*for\b", re.I), "killing a process list"),
)


def _pid_only(command: str) -> bool:
    """`taskkill /PID 123` or `Stop-Process -Id 123` with no name: a process the model started."""
    segments = [s for s in _SEGMENT.split(command) if re.search(r"taskkill|stop-process|spps", s, re.I)]
    return bool(segments) and all(re.search(r"[/-]+(pid|id)\b", s, re.I) and not re.search(r"[/-]+(im|name|processname)\b", s, re.I)
                                  for s in segments) and "|" not in command


def verdict(command: str) -> str | None:
    if not command:
        return None
    for pattern, what in _RULES:
        if pattern.search(command):
            if what in ("Stop-Process",) and _pid_only(command):
                continue
            return what
    if re.search(r"\btaskkill\b", command, re.I) and not _pid_only(command):
        return "taskkill without /PID"
    return None


def main() -> int:
    if "--check" in sys.argv:
        blocked = ["taskkill //F //IM python.exe", "taskkill /F /IM python.exe", "cmd /c taskkill /im node.exe /f",
                   "Get-Process python | Stop-Process -Force", "Stop-Process -Name python", "spps -n python",
                   "pkill -f python", "killall python", "kill $(pgrep python)", "wmic process where name='python.exe' delete",
                   "powershell -Command \"Get-Process python | Stop-Process -Force\"", "(Get-Process python).Kill()",
                   "python -c \"import psutil; [p.kill() for p in psutil.process_iter() if 'python' in p.name()]\""]
        allowed = ["taskkill /PID 4242 /T /F", "Stop-Process -Id 4242", "python aggregate.py access.log",
                   "git status", "echo kill the bug", "Get-Process -Id $PID"]
        bad = [c for c in blocked if not verdict(c)] + [c for c in allowed if verdict(c)]
        print(json.dumps({"ok": not bad, "blocked": len(blocked), "allowed": len(allowed), "wrong": bad}))
        return 0 if not bad else 1
    try:
        call = json.load(sys.stdin)
    except ValueError:
        return 0
    data = call.get("tool_input") if isinstance(call.get("tool_input"), dict) else {}
    command = str(data.get("command") or data.get("cmd") or "")
    what = verdict(command)
    if what:
        sys.stderr.write(f"Blocked by the benchmark guard: {what}. Never stop processes by name; other programs on this PC "
                         "use the same names. Stop only a process you started, by its PID (taskkill /PID <pid> /T /F), "
                         "or run slow commands with a time limit.\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

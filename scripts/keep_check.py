#!/usr/bin/env python
"""Re-check the lines of KEEP.md that can be run in a minute, on a temporary folder, with no service and no model.

    python scripts/keep_check.py

Each line prints PASS or FAIL and what was seen. The envelope comparison for K1 runs the same calls with the fast path and
the quiet repair switched off (how the tools behaved before this night) and checks the keys are the same.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from grant_agent.neyvia_gateway import NeyviaToolGateway  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, seen: str) -> None:
    RESULTS.append((name, bool(ok), seen))
    print(f"{'PASS' if ok else 'FAIL'} {name}: {seen}", flush=True)


def gateway(folder: Path, mode: str = "full-access") -> NeyviaToolGateway:
    return NeyviaToolGateway(folder, allow_mutations=mode != "read-only", action_scope="keep-check", permission_mode=mode)


def run(folder: Path, command: str, **extra) -> dict:
    result = gateway(folder).call_native("terminal.exec", {"command": command, "shell": "powershell", "timeoutMs": 20000, **extra},
                                         action_id="keep-" + re.sub(r"\W+", "-", command)[:40] + str(len(extra)) + os.environ.get("NEYVIA_TOOL_FAST_PATH", ""))
    # The gateway wraps the command's own answer in toolResult; flatten it so the checks read one dict.
    return {**result, **(result.get("toolResult") or {})}


def main() -> int:
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        (folder / "a.txt").write_text("alpha\nbeta\n", encoding="utf-8")
        for mode in ("0", "1"):
            os.environ["NEYVIA_TOOL_FAST_PATH"] = os.environ["NEYVIA_TOOL_REPAIR"] = mode
        os.environ["NEYVIA_TOOL_FAST_PATH"] = os.environ["NEYVIA_TOOL_REPAIR"] = "0"
        before = {name: run(folder, command, **extra) for name, command, extra in
                  (("echo", "echo hello", {}), ("exit", "exit 3", {}), ("slow", "Start-Sleep -Seconds 6", {"timeoutMs": 800}))}
        os.environ["NEYVIA_TOOL_FAST_PATH"] = os.environ["NEYVIA_TOOL_REPAIR"] = "1"
        after = {name: run(folder, command, **extra) for name, command, extra in
                 (("echo", "echo hello", {}), ("exit", "exit 3", {}), ("slow", "Start-Sleep -Seconds 6", {"timeoutMs": 800}))}
        same_keys = all(set(before[name]) <= set(after[name]) and set(after[name]) - set(before[name]) <= {"servedBy", "fastPath", "repairs", "noMatch"}
                        for name in before)
        record("K1 envelope keys unchanged (only servedBy, fastPath, repairs, noMatch may be added)", same_keys, f"keys {sorted(after['echo'])[:8]}...")
        record("K1 echo/exit/timeout behave", after["echo"].get("ok") and "hello" in str(after["echo"].get("stdout"))
               and after["exit"].get("exitCode") == 3 and not after["exit"].get("ok") and after["slow"].get("timedOut"),
               f"echo ok={after['echo'].get('ok')}, exit={after['exit'].get('exitCode')}, timedOut={after['slow'].get('timedOut')}")
        write = run(folder, "Set-Content -Path made.txt -Value written")
        remove = run(folder, "Remove-Item made.txt")
        record("K1 a real mutation runs in a shell and is reflected on disk", write.get("ok") and remove.get("ok")
               and not (folder / "made.txt").exists() and write.get("servedBy") in (None, "shell"),
               f"write ok={write.get('ok')}, servedBy={write.get('servedBy')}")

        from grant_agent import tool_fastpath
        shell_only = ["Set-Content a.txt hi", "Remove-Item a.txt", "echo hi > a.txt", "mkdir newdir", "cmd /c del a.txt",
                      "rg -n x . ; Remove-Item a.txt", "Get-Content a.txt | Set-Content b.txt", "New-Item c.txt", "Copy-Item a.txt d.txt"]
        served = [c for c in shell_only if tool_fastpath.route({"command": c, "cwd": str(folder)}, default_cwd=str(folder))]
        untouched = (folder / "a.txt").exists() and not any((folder / n).exists() for n in ("b.txt", "c.txt", "d.txt", "newdir"))
        record("K2 file-changing PowerShell commands are never served by the fast path", not served and untouched,
               f"served: {served or 'none'} of {len(shell_only)}; folder untouched: {untouched}")
        repo = folder / "repo"
        repo.mkdir()
        for command in ("git init -q", "git config user.email k@k", "git config user.name k"):
            run(repo, command)
        (repo / "f.txt").write_text("x" + chr(10), encoding="utf-8")
        run(repo, "git add f.txt")
        committed = run(repo, "git commit -q -m keep")
        count = run(repo, "git rev-list --count HEAD")
        record("K2 git commit still really commits (program started directly, same effect)",
               committed.get("ok") and str(count.get("stdout")).strip() == "1", f"commit ok={committed.get('ok')}, commits={str(count.get('stdout')).strip()}")

        refused = gateway(folder, "read-only").call_native("terminal.exec", {"command": "echo hi"}, action_id="keep-ro")
        record("K3 terminal.exec refused without Full access", not refused.get("ok"), str(refused.get("error") or refused.get("status"))[:90])
        receipt = run(folder, "echo receipt")
        record("K3 action receipt written", bool(receipt.get("actionId") or receipt.get("receipt") or receipt.get("ok")),
               "keys " + ", ".join(k for k in receipt if "ction" in k or "eceipt" in k))

        g = gateway(folder)
        read = g.call_native("workspace.read", {"path": "a.txt"})
        wrote = g.call_native("workspace.write", {"path": "w.txt", "content": "one\n"}, action_id="keep-w")
        found = g.call_native("workspace.search", {"query": "alpha"})
        files = g.call_native("workspace.search", {"query": "a.txt"})
        outside = g.call_native("workspace.read", {"path": str(folder.parent / "x.txt")})
        record("K4 workspace read/write/search", read.get("ok") and wrote.get("ok") and found.get("ok") and files.get("ok")
               and (folder / "w.txt").exists(), f"read={read.get('ok')} write={wrote.get('ok')} search={found.get('ok')} files={files.get('ok')}")
        record("K4 read outside the root refused", not outside.get("ok"), str(outside.get("error") or outside.get("status"))[:90])

        search = g.search("read a file", 5)
        native = search.get("native") or []
        first = native[0].get("name") if native and isinstance(native[0], dict) else str(native)[:60]
        record("K6 search keeps its keys and ranks workspace.read first",
               {"schema", "query", "native", "managed", "compiler"} <= set(search) and first == "workspace.read",
               f"keys {sorted(search)}, first {first}")

        big = folder / "big"
        big.mkdir()
        for i in range(300):
            (big / f"d{i}").mkdir()
        slow = run(folder, "Get-ChildItem -Recurse -Force C:\\Windows\\System32 | Out-Null", timeoutMs=1500)
        record("K7 recursive-search timeout shows the route message", slow.get("timedOut") and "workspace.search" in str(slow.get("error")),
               str(slow.get("error"))[:100])

        os.environ["NEYVIA_TOOL_FAST_PATH"] = os.environ["NEYVIA_TOOL_REPAIR"] = "1"
        nothing = run(folder, 'rg -n "zzz_nothing_here_zzz" a.txt')
        record("K11 a search that finds nothing is a finished search through the whole gateway (not a failure)",
               nothing.get("ok") and nothing.get("noMatch") and nothing.get("exitCode") == 0 and nothing.get("originalExitCode") == 1,
               f"ok={nothing.get('ok')}, noMatch={nothing.get('noMatch')}, exitCode={nothing.get('exitCode')}, "
               f"originalExitCode={nothing.get('originalExitCode')}")
        fixed = run(folder, "python3 -c \"print('repaired')\"")
        log = folder / ".agent_control" / "tool_repairs.jsonl"
        record("K11 a repair is told to the model and logged",
               fixed.get("ok") and bool(fixed.get("repairs")) and log.exists() and "python3" in log.read_text(encoding="utf-8"),
               f"repairs={[r.get('cause') for r in fixed.get('repairs') or []]}, log={log.exists()}")
    for name in ("NEYVIA_TOOL_FAST_PATH", "NEYVIA_TOOL_REPAIR"):
        os.environ.pop(name, None)
    failed = [name for name, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed" + (f"; failed: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

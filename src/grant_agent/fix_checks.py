"""Fixed bugs become contracts (plan 41, idea 43).

Each check below holds one bug fix from the git log: it returns True only with the fixed behaviour. It is written
against names that exist both before and after the fix, so scripts/fix_contract.py can run the same check on the
parent commit's code (it must fail) and on the fixed commit (it must pass), and keep both runs as the receipt.
The CL contract lines live in manuals/cl/memory.cl (ids fix.<name>); proofs_learning runs them on the current code.

To add one for a new fix: write a check here (FIXES[<name>] = (commit, claim, function)), then run
    python scripts/fix_contract.py <name>
which shows it failing on <commit>^ and passing on <commit>, and add its @proof line (the script prints it).
This file imports nothing from the package at module level, so it loads against any older tree.
"""

from __future__ import annotations

import tempfile
from pathlib import Path


def summary_negation_and_exit_code() -> bool:
    from grant_agent.summary_meaning import blocked, unfinished
    return (not blocked("None of the tests failed")
            and blocked("None of the tests failed, but the build failed.")
            and blocked("Process exited with code 1")
            and not blocked("Process exited with code 0")
            and not unfinished("None of the tests failed"))


def fuzzy_glance_rule() -> bool:
    from grant_agent import laya_glance
    with tempfile.TemporaryDirectory() as folder:
        try:
            result = laya_glance.glance(scene={"nodes": []}, fuzzy=True, root=folder, record=False)
        except ValueError:
            return False
        return isinstance(result, dict) and result.get("broken") is None


def claude_full_access_mode() -> bool:
    from grant_agent.connected_sessions.claude_stream import build_argv
    from grant_agent.connected_sessions.model import TurnOptions

    def mode(name):
        argv = build_argv("claude", None, TurnOptions(permission_mode=name))
        return argv[argv.index("--permission-mode") + 1]
    return mode("full") == "bypassPermissions" and mode("danger-full-access") == "bypassPermissions" and mode("default") == "manual"


def claude_rejected_argument_named() -> bool:
    try:
        from grant_agent.connected_sessions.claude_stream import argument_error
    except ImportError:
        return False
    return (argument_error("error: option '--permission-mode <mode>' argument 'full' is invalid. Allowed choices are x")
            == "it does not accept full for --permission-mode."
            and argument_error("error: unknown option '--bogus'") == "it does not know the option --bogus."
            and argument_error("Traceback: secret prompt") is None)


def search_no_match_exit_code() -> bool:
    import os
    from grant_agent.tool_repair import repair
    saved = os.environ.pop("NEYVIA_TOOL_REPAIR", None), os.environ.get("NEYVIA_UI_STATE_ROOT")
    with tempfile.TemporaryDirectory() as folder:
        os.environ["NEYVIA_UI_STATE_ROOT"] = folder
        try:
            out = repair({"command": "rg -n zzz ."}, {"ok": False, "exitCode": 1, "stdout": "", "stderr": ""},
                         default_cwd=folder, attempt=lambda arguments: {"ok": False})
        finally:
            if saved[0] is not None:
                os.environ["NEYVIA_TOOL_REPAIR"] = saved[0]
            if saved[1] is None:
                os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
            else:
                os.environ["NEYVIA_UI_STATE_ROOT"] = saved[1]
    return bool(out) and out.get("noMatch") is True and out.get("exitCode") == 0 and out.get("originalExitCode") == 1


def stopping_plan_settles_stopped() -> bool:
    from grant_agent.orchestration_planner import settle
    stopping = {"status": "stopping", "workers": [{"status": "completed"}, {"status": "failed"}]}
    settle(stopping)
    running = {"status": "running", "workers": [{"status": "completed"}, {"status": "failed"}]}
    settle(running)
    return stopping["status"] == "stopped" and running["status"] == "needs_attention"


def walled_worker_root_marked() -> bool:
    from grant_agent.worker_wall import walled_env
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "child"
        walled_env({}, state_root=root)
        return (root / ".neyvia" / "walled-root").is_file()


def media_tickets_revoked_on_logout() -> bool:
    from grant_agent import connected_media_tickets as tickets
    if not hasattr(tickets, "revoke_account"):
        return False
    with tempfile.TemporaryDirectory() as folder:
        root, origin = Path(folder), "http://x"
        mine = tickets.mint(root, "s", "m", "owner", origin)
        other = tickets.mint(root, "s", "m", "other", origin)
        if not tickets.lookup(root, "s", "m", mine, origin):
            return False
        tickets.revoke_account(root, "owner")
        return tickets.lookup(root, "s", "m", mine, origin) is None and tickets.lookup(root, "s", "m", other, origin) is not None


FIXES = {
    "summary-negation": ("e3ea9e715", "A report saying 'None of the tests failed' is not read as blocked, and 'Process exited with code 1' is.",
                         summary_negation_and_exit_code),
    "fuzzy-glance": ("9c9a3ea9d", "An empty fuzzy LAYA glance admits its quality rule with a valid condition instead of raising.",
                     fuzzy_glance_rule),
    "claude-full-access": ("1bf4655eb", "Claude Code chats map Neyvia's full access to --permission-mode bypassPermissions, never 'full'.",
                           claude_full_access_mode),
    "claude-argument-named": ("1bf4655eb", "A Claude Code argument the CLI rejects is named in one plain line, and nothing else leaks.",
                              claude_rejected_argument_named),
    "search-no-match": ("09631972a", "A search with no match is repaired to exit code 0 and keeps the original exit code.",
                        search_no_match_exit_code),
    "plan-stopping": ("c3cdf8cb0", "A stopping plan whose workers finished or failed settles as stopped; a running one still needs attention.",
                      stopping_plan_settles_stopped),
    "walled-root": ("4b8edbe49", "A walled worker's state folder carries the walled-root marker, so it is never redirected to the live one.",
                    walled_worker_root_marked),
    "media-logout": ("f2ed650c0", "Logging out revokes that account's media tickets and leaves other accounts' tickets valid.",
                     media_tickets_revoked_on_logout),
}


def run(name: str) -> dict:
    commit, claim, check = FIXES[name]
    try:
        ok = bool(check())
        error = None
    except Exception as exc:  # noqa: BLE001 - an old tree may lack the names; that is a failing run
        ok, error = False, f"{type(exc).__name__}: {str(exc)[:200]}"
    return {"id": "fix." + name, "commit": commit, "claim": claim, "ok": ok, "error": error}

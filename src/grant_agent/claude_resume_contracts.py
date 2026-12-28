"""Contracts for resuming a Claude Code chat after a failed turn (web_backend_chat.claude_session_exists).

21 Nov 2026: the director chat hit Claude's turn limit; that failed turn never saved its session id, so every later
turn sent --session-id for a session Claude already kept and Claude refused it in about a second ("exit code 1").
A turn now resumes when Claude already has the transcript. No model call, no live state.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import uuid
from pathlib import Path


def checks() -> dict[str, bool]:
    from .web_backend_chat import claude_session_exists

    out: dict[str, bool] = {}
    base = Path(tempfile.mkdtemp(prefix="neyvia-claude-resume-"))
    try:
        env = {"CLAUDE_CONFIG_DIR": str(base)}
        kept = str(uuid.uuid5(uuid.NAMESPACE_URL, "fluxio:claude-code:chat:conversation_kept"))
        fresh = str(uuid.uuid5(uuid.NAMESPACE_URL, "fluxio:claude-code:chat:conversation_fresh"))
        out["new_chat_creates"] = claude_session_exists(fresh, env) is False  # no projects folder at all yet
        folder = base / "projects" / "C--Users-user-Projects-trailers"
        folder.mkdir(parents=True)
        (folder / f"{kept}.jsonl").write_text(json.dumps({"type": "last-prompt", "sessionId": kept}) + "\n", encoding="utf-8")
        out["failed_turn_session_resumes"] = claude_session_exists(kept, env) is True
        out["other_session_still_creates"] = claude_session_exists(fresh, env) is False
        out["any_project_folder"] = claude_session_exists(kept, {"CLAUDE_CONFIG_DIR": str(base)}) and not claude_session_exists(
            kept, {"CLAUDE_CONFIG_DIR": str(base / "elsewhere")})
        # The failed turn says why in plain words, not just "exit code 1".
        from .external_cli_bridge import failure_line
        limit = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True})
        # No step cap in any mode, like the Claude app (Paul, 21 Nov: the 24-step cap stopped long jobs mid-way).
        from .external_cli_bridge import build_cli_args
        runs = [build_cli_args(runtime="claude-code", command="claude", prompt="Build it", mode=mode, permission_mode=perm,
                               session_id=kept, resume_session=True) for mode, perm in
                (("mission", "full-access"), ("mission", "workspace"), ("chat", "read-only"))]
        out["no_step_cap_any_mode"] = all("--max-turns" not in args and args[args.index("--resume") + 1] == kept for args in runs)
        out["turn_limit_said_plainly"] ="step limit" in failure_line("claude-code", 1, [limit]) \
            and failure_line("claude-code", 1, ["boom"]) == "claude-code headless run failed with exit code 1."
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return out


def self_check() -> dict:
    contracts = checks()
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts, "modelCalls": 0}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))

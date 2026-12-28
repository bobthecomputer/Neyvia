"""Contracts: a chat in Neyvia is not cut shorter than the same chat in the Claude or Codex app.

21 Nov 2026: the arbitrary caps that Claude or Codex sessions had added are gone.
Each contract reads the real constant or builds the real arguments; no model call, no live state. Safety and owner
controls (permission modes, approvals, sandboxes, the 10 Nov post-answer check bound) are out of scope and unchanged.
"""
from __future__ import annotations

import json
from pathlib import Path


def checks() -> dict[str, bool]:
    out: dict[str, bool] = {}

    from . import native_commands as nc
    out["native_shell_hour_and_200k"] = nc.DEFAULT_TIMEOUT_MS >= 120_000 and nc.MAX_TIMEOUT_MS >= 3_600_000 \
        and nc.DEFAULT_OUTPUT_CHARS >= 30_000 and nc.MAX_OUTPUT_CHARS >= 200_000
    schema_ok = True
    for name in ("manual_first.py", "native_tools.py"):
        text = (Path(__file__).with_name(name)).read_text(encoding="utf-8", errors="replace")
        schema_ok = schema_ok and '"maximum":120000}' not in text and '"maximum":3600000}' in text
    out["native_shell_schema_matches"] = schema_ok

    from .compaction_policy import resolve_policy
    big = resolve_policy(Path("."), "anthropic", "claude-opus-5-5")
    unknown = resolve_policy(Path("."), "x", "no-such-model-21nov")
    out["output_budget_not_tenth"] = big.output_reserve >= 32_000 and unknown.output_reserve >= 8_000 \
        and big.output_reserve < big.context_tokens
    from .neyvia_agent import NeyviaAgentConfig
    import inspect
    out["caller_output_up_to_128k"] = "128_000" in inspect.getsource(NeyviaAgentConfig)

    from .connected_sessions import claude_stream as cs
    out["claude_live_quiet_turn_kept"] = cs.ALIVE_IDLE_SECONDS >= 6 * 3600 and cs.BACKGROUND_WAIT_SECONDS >= 8 * 3600 \
        and "ALIVE_IDLE_SECONDS" in inspect.getsource(cs.ClaudeRun._check_deadlines)

    from .connected_sessions import broker, claude
    out["messages_up_to_1m"] = broker.MAX_MESSAGE_CHARS >= 1_000_000 and claude.MAX_MESSAGE_CHARS >= 1_000_000

    from . import neyvia_helpers as nh
    long = "x" * (nh.RESULT_CHARS + 5)
    out["helper_answer_whole_or_marked"] = nh._clip_result("short") == "short" and "[Cut here" in nh._clip_result(long) \
        and nh.RESULT_CHARS >= 200_000

    from . import connected_claude_chats as ccc
    out["claude_send_path_a_day"] = inspect.signature(ccc.send_message).parameters["timeout_seconds"].default >= 24 * 3600 \
        and "1800.0" not in inspect.getsource(ccc.send_message)

    from .web_backend import _agent_chat_max_turns as turns  # type: ignore[attr-defined]
    out["no_default_step_cap_any_runtime"] = turns({"runtime": "opencode"}) is None and turns({"runtime": "codex"}) is None \
        and turns({"runtime": "opencode", "maxTurns": 500}) == 500
    from .runtimes import neyvia as native_runtime
    out["missions_unlimited_steps"] = '"unlimited",' in inspect.getsource(native_runtime) and '"12",' not in inspect.getsource(native_runtime)

    from . import model_capacity as mc
    out["network_retry_fifteen_minutes"] = mc.TRANSPORT_MAX_ATTEMPTS >= 12 and mc.TRANSPORT_MAX_WAIT_SECONDS >= 900
    return out


def self_check() -> dict:
    contracts = checks()
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts, "modelCalls": 0}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))

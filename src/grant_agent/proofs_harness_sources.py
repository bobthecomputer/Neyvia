"""Catalog/source invariants; live reply proof is a separate product journey."""
from __future__ import annotations

CONTRACT = "conn.harness.catalog-sources"


def check_registration():
    from .harness_registry import HARNESS_SPECS
    from .connected_sessions.registry import APPS, APP_LABELS, HARNESS_APPS, make_session_id, parse_session_id
    from .connected_sessions.neyvia_options import parse_route_id, route_id
    from .harness_connections import extend_specs

    planned = {spec.harness_id for spec in HARNESS_SPECS
               if not spec.security_only and spec.harness_id not in {"neyvia-agent", "fluxio-hybrid"}}
    assert set(APPS) == planned | {"neyvia"}, "A planned chat source is missing or a campaign became a chat."
    assert set(APP_LABELS) == set(APPS)
    assert {row["id"] for row in extend_specs(())} == {spec.harness_id for spec in HARNESS_SPECS}
    for app, spec in HARNESS_APPS.items():
        sid = make_session_id(app, "local", "native/session")
        assert parse_session_id(sid) == (app, "local", "native/session")
        assert spec.default_model and parse_route_id(route_id(app, app, spec.default_model))[2]
    assert parse_session_id("external:unknown:local:session") is None
    from .external_cli_bridge import build_cli_args, _assistant_text, _tool_labels
    current_kimi = build_cli_args(runtime="kimi-code", command="kimi", prompt="Inspect", kimi_legacy=False)
    assert "--print" not in current_kimi and "--prompt" in current_kimi
    legacy_kimi = build_cli_args(runtime="kimi-code", command="kimi", prompt="Inspect")
    assert "--print" in legacy_kimi
    dsh = build_cli_args(runtime="deepseek-harness", command="dsh", prompt="Inspect", session_id="saved")
    assert "--json" in dsh and dsh[dsh.index("--permission-mode") + 1] == "read-only"
    assert dsh[dsh.index("--session-id") + 1] == "saved"
    assert _assistant_text({"type": "text", "text": "A real stream chunk"}) == ("A real stream chunk", False)
    assert _assistant_text({"type": "text", "data": "Grok stream chunk"}) == ("Grok stream chunk", False)
    assert _assistant_text({"type": "text", "data": " a spaced token "}) == (" a spaced token ", False)
    assert _tool_labels({"type": "tool_call", "tool": "read_file", "callId": "one"}) == ["read_file"]
    from .web_backend_chat import WebBackendChatMixin
    backend = WebBackendChatMixin()
    for runtime in ("cursor", "hermes"):
        assert backend._chat_route({"runtime": runtime, "route": {"provider": runtime, "model": ""}})["model"] == ""
    from types import SimpleNamespace
    from .connected_sessions.harness import HarnessAdapter
    from .warm_sessions import context_adapter_matches
    from .connected_sessions.harness_history import _safe, _matches
    from pathlib import Path
    adapter = HarnessAdapter(None, HARNESS_APPS["pi"])
    from .connected_sessions.model import TurnOptions
    from .connected_sessions.registry import ConnectedError
    try:
        adapter.start_turn(None, "Inspect", TurnOptions(images=[{"data": "fixture", "mime": "image/png"}]))
    except ConnectedError as error:
        assert error.code == "images_unsupported"
    else:
        raise AssertionError("An unsupported image reached the source runtime")
    from unittest.mock import patch
    with patch.object(adapter, "last_reply", return_value=None):
        assert adapter.options()["capabilities"]["images"] is False
    assert context_adapter_matches(SimpleNamespace(adapter=adapter, data={"app": "pi"}))
    assert not context_adapter_matches(SimpleNamespace(adapter=adapter, data={"app": "neyvia"}))
    assert not context_adapter_matches(SimpleNamespace(adapter=SimpleNamespace(app="pi"), data={"app": "pi"}))
    row = adapter._native_summary({"nativeId": "workspace/session.jsonl", "title": "Native history"})
    assert not row.capabilities.continue_session and not row.capabilities.stop and row.capabilities.reason
    assert _matches("pi", "workspace/session.jsonl") and not _matches("pi", "auth.json")
    from .neyvia_connections import reply_preview
    assert reply_preview("A password was refused") == "A real reply is saved. Open the chat to read it."
    from .connections_install import update_label
    assert update_label(Path.cwd(), "kimi-code", "2.5.2").startswith("Native Kimi")
    assert update_label(Path.cwd(), "kimi-code", "1.51.0").startswith("Legacy Kimi")
    assert update_label(Path.cwd(), "kimi-code", "").startswith("Kimi's version could not be read")
    grok_new = build_cli_args(runtime="grok-build", command="grok", prompt="Inspect", session_id="saved")
    grok_resume = build_cli_args(runtime="grok-build", command="grok", prompt="Inspect", session_id="saved", resume_session=True)
    assert "--session-id" in grok_new and "--resume" in grok_resume and "--session-id" not in grok_resume
    gptme_new = build_cli_args(runtime="gptme", command="gptme", prompt="Inspect", session_id="saved")
    gptme_resume = build_cli_args(runtime="gptme", command="gptme", prompt="Inspect", session_id="saved", resume_session=True)
    assert "--resume" not in gptme_new and "--resume" in gptme_resume
    import json
    from copy import deepcopy
    from .agent_call_binding import _snapshot
    source_id = make_session_id("pi", "local", "fixture")
    record = {"state": "running", "app": "pi", "sessionId": source_id, "workspaceRoot": str(Path.cwd()),
              "permissionMode": "read-only", "nativeAuthority": {"source": "native-launch-v1",
                  "permissionMode": "read-only", "allowMutations": False, "mutationTools": [], "executionRoot": str(Path.cwd())}}
    assert _snapshot(("running", json.dumps(record)), source_id, Path.cwd())
    for field, value in (("app", "gptme"), ("permissionMode", "workspace"), ("stopSource", "user")):
        invalid = {**record, field: value}
        try:
            _snapshot(("running", json.dumps(invalid)), source_id, Path.cwd())
        except ValueError:
            pass
        else:
            raise AssertionError("A different or widened source received a read-only host binding")
    invalid = deepcopy(record)
    invalid["nativeAuthority"]["allowMutations"] = True
    try:
        _snapshot(("running", json.dumps(invalid)), source_id, Path.cwd())
    except ValueError:
        pass
    else:
        raise AssertionError("Native mutations escaped the read-only source binding")
    import tempfile
    from .harness_mcp import self_check as check_mcp
    with tempfile.TemporaryDirectory(prefix="n6-harness-contract-") as scratch:
        assert check_mcp(scratch)["ok"]
        from .connected_sessions.broker import ConnectedBroker
        delayed = HarnessAdapter(None, HARNESS_APPS["pi"])
        delayed.available = lambda: (True, None)
        broker = ConnectedBroker(Path(scratch) / "history-delay", adapters={"pi": delayed},
                                 load_defaults=False, autostart=False)
        broker._fetch_lists = lambda *args, **kwargs: ({}, {"pi": {"state": "loading", "reason": "History inventory delayed"}})
        try:
            source = next(row for row in broker.list_sessions(observe=False)["sources"] if row["app"] == "pi")
            # A slow chat list never keeps an agent from starting (24 Nov); one that could not be read does.
            assert source["canStart"] and source["available"] and source["reason"]
            broker._fetch_lists = lambda *args, **kwargs: ({}, {"pi": {"state": "offline", "reason": "History could not be read"}})
            source = next(row for row in broker.list_sessions(observe=False, force=True)["sources"] if row["app"] == "pi")
            assert not source["canStart"] and not source["available"] and source["reason"]
        finally:
            broker.close()
    from .harness_acp import self_check as check_acp
    assert check_acp()["ok"]
    from .harness_mcp_stdio import self_check as check_aliases
    assert check_aliases()["ok"]
    for relative in ("../escape.jsonl", "C:/escape.jsonl", "workspace\\escape.jsonl"):
        try:
            _safe(Path.cwd(), relative)
        except ValueError:
            pass
        else:
            raise AssertionError("Native transcript path escaped its history root")
    return {"sources": list(APPS), "catalogEntries": len(HARNESS_SPECS), "liveRepliesProven": False}

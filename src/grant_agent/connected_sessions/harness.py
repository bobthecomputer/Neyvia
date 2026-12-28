"""Catalog-backed chat sources using the existing supervised runtime bridge.

The conversation store owns Neyvia-started history, tool events, cancellation and
receipts. Public native transcripts are a separate, read-only projection.
No executable or credential-presence check is treated as a successful reply.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace
from typing import Any

from ..external_chat_inventory import _host
from ..runtimes.base import runtime_which
from .model import Capabilities, ContextUsage, Item, ItemsPage, SessionSummary, TurnOptions
from .neyvia import NeyviaAdapter
from .neyvia_options import DEFAULT_PERMISSION_MODE, model_label, parse_route_id, permission_mode_rows, route_id, runtime_permission_modes, runtime_rows
from .registry import ConnectedError, make_session_id, parse_session_id
from . import harness_history


LOG = logging.getLogger("neyvia.connected_sessions")
_SAVED_LOCK = threading.Lock()
_SAVED: dict[str, tuple[float, list[dict[str, Any]]]] = {}


def _harness_rows(store: Any, root: Any) -> dict[str, list[dict[str, Any]]]:
    """Saved conversations grouped by sourceHarness, read once for every harness adapter in a listing.

    8 Dec: each of the outside-harness adapters (Kimi, Grok, Pi, ...) read all saved conversations and built a
    full listing context, even with no chat of its own: the largest remaining cost of a live chat listing. One read
    serves every adapter for a second; the broker's own list cache is 3 s, so nothing shows staler than before."""
    key = str(root)
    with _SAVED_LOCK:
        at, groups = _SAVED.get(key, (0.0, None))
        if groups is None or time.monotonic() - at > 1.0:
            groups = {}
            for row in store.list_conversations(include_archived=True, with_metadata="sourceHarness", limit=None):
                harness = (row.get("metadata") or {}).get("sourceHarness")
                if harness:
                    groups.setdefault(harness, []).append(row)
            _SAVED[key] = (time.monotonic(), groups)
        return groups


class HarnessAdapter(NeyviaAdapter):
    supports_steering = False
    _native_trouble = ""

    def __init__(self, backend: Any, spec: Any):
        super().__init__(backend)
        self.spec, self.app = spec, spec.harness_id

    def available(self):
        ok, reason = super().available()
        if not ok:
            return ok, reason
        if not runtime_which(self.spec.command_name, self._root()):
            return False, f"Install {self.spec.label} first. See {self.spec.docs_url}"
        return True, None

    def _sid(self, conversation_id):
        return make_session_id(self.app, _host()["deviceId"], conversation_id)

    def _conversation_id(self, session_id):
        parsed = parse_session_id(session_id)
        if parsed and parsed[0] == self.app:
            cid = parsed[2]
            row = self._row(cid)
            if (row.get("metadata") or {}).get("sourceHarness") == self.app:
                return cid
        raise FileNotFoundError(str(session_id))

    def _dispatch(self, command, payload):
        if command == "create_neyvia_conversation_command":
            with _SAVED_LOCK:
                _SAVED.pop(str(self._root()), None)  # the new chat shows in the next listing
            payload = {**payload, "metadata": {**payload.get("metadata", {}),
                       "sourceHarness": self.app, "runtimeId": self.app}}
        return super()._dispatch(command, payload)

    def _summary(self, row, context, node_runtime=""):
        return replace(super()._summary(row, context, node_runtime), app=self.app)

    def _capabilities(self, row, category, runtime):
        capabilities = super()._capabilities(row, category, runtime)
        return replace(capabilities, images=False, steer=False, effort_choice=self.app in {"kimi-code", "grok-build", "prime-agent", "pi"})

    def start_turn(self, session_id, message, options, **kwargs):
        if options.images:
            raise ConnectedError("images_unsupported", f"{self.spec.label} chats from Neyvia cannot carry images yet.")
        return super().start_turn(session_id, message, options, **kwargs)

    def _saved_sessions(self, *, include_archived=False):
        rows = [row for row in _harness_rows(self._store(), self._root()).get(self.app, [])
                if include_archived or not row.get("archivedAt")]
        if not rows:
            return []
        context = self._context()
        return [self._summary(row, context) for row in rows]

    def list_sessions(self, *, include_archived=False):
        return self._saved_sessions(include_archived=include_archived) + self._native_sessions()

    def _native_sessions(self):
        """The program's own chats. Whatever is wrong with them hides neither the chats started here nor each other."""
        result, trouble = [], ""
        self.older_chats = ""
        try:
            rows = harness_history.list_sessions(self.app)
            if len(rows) >= harness_history.MAX_FILES:
                self.older_chats = "not-listed"
        except Exception as error:
            rows, trouble = [], str(error) or type(error).__name__
        for row in rows:
            try:
                result.append(self._native_summary(row))
            except Exception as error:
                trouble = type(error).__name__
        if trouble != self._native_trouble:  # listings come every few seconds: say it once
            self._native_trouble = trouble
            if trouble:
                LOG.warning("%s: some of its own chats are not listed: %s", self.spec.label, trouble)
        return result

    def _native_summary(self, row):
        from .claude_items import session_origin
        host = _host()
        cwd, created, updated = (value if isinstance(value, str) else None for value in (row.get(key) for key in ("cwd", "createdAt", "updatedAt")))
        return SessionSummary(id=self._sid("native-history:" + row["nativeId"]), app=self.app,
            title=row["title"], cwd=cwd, created_at=created, updated_at=updated,
            status="unknown", category="connected", runtime=self.app, origin=session_origin(cwd),
            host_device_id=host["deviceId"], host_device_name=host["deviceName"],
            capabilities=Capabilities(new_session=True, reason=harness_history.history_note(self.app)))

    def _native_id(self, session_id):
        parsed = parse_session_id(session_id)
        return parsed[2].removeprefix("native-history:") if parsed and parsed[0] == self.app and parsed[2].startswith("native-history:") else None

    def session_summary(self, session_id):
        native_id = self._native_id(session_id)
        if native_id is None:
            return super().session_summary(session_id)
        row = next((row for row in harness_history.list_sessions(self.app) if row["nativeId"] == native_id), None)
        if row is None:
            raise FileNotFoundError(session_id)
        return self._native_summary(row)

    def read(self, session_id, *, cursor=None, before_seq=None, limit=200):
        native_id = self._native_id(session_id)
        if native_id is None:
            return super().read(session_id, cursor=cursor, before_seq=before_seq, limit=limit)
        rows = harness_history.read_session(self.app, native_id)
        after = max(0, int(cursor or 0))
        rows = [row for row in rows if row["seq"] > after and (before_seq is None or row["seq"] < int(before_seq))]
        selected = rows[-max(1, min(int(limit), 200)):]
        return ItemsPage(session=self.session_summary(session_id), items=[Item(**row) for row in selected],
                         context=ContextUsage(), cursor=str(max([after, *(row["seq"] for row in selected)])),
                         has_earlier=len(rows) > len(selected))

    def _read_dialogue_for_search(self, session_id, *, before_seq=None, limit=200):
        if self._native_id(session_id) is not None:
            return self.read_for_search(session_id, before_seq=before_seq, limit=limit)
        return super()._read_dialogue_for_search(session_id, before_seq=before_seq, limit=limit)

    def running_sessions(self):
        return [row for row in self._saved_sessions() if row.status in {"working", "waiting_input", "waiting_approval"}]

    def live_status(self):
        return {row.id: (row.status, row.live_owner) for row in self.running_sessions()}

    def _route(self, conversation_id, options: TurnOptions):
        picked = parse_route_id(options.model)
        if picked and picked[0] != self.app:
            raise ConnectedError("wrong_harness", "Choose a model from this chat's harness.")
        last = self._last_route(conversation_id) if conversation_id else None
        if picked:
            runtime, provider, model = picked
        else:
            runtime, provider, model = self.app, self.app, options.model or (last[2] if last else "")
        if model in {"provider-selected", "profile-selected"}:
            model = ""
        return runtime, provider, model, options.effort or "default"

    def options(self, session_id=None):
        # A source's own default needs no discovery of unrelated Codex/API
        # models. Prefetching nine copies of the whole catalog delayed every
        # picker and made a working installed CLI look permanently loading.
        rows = [{"id": route_id(self.app, self.app, "provider-selected"), "label": "Configured default model",
                 "runtime": self.app, "provider": self.app, "model": "provider-selected", "group": self.spec.label,
                 "efforts": [], "defaultEffort": None, "default": True}]
        selected = None
        if session_id and self._native_id(session_id) is None:
            selected = self._last_route(self._conversation_id(session_id))
        if self.app == "antigravity":
            from ..antigravity_acp import model_rows as antigravity_models
            catalog = antigravity_models(self._root())
            current = next((item["label"] for item in catalog if item["current"]), None)
            rows[0]["label"] = f"Google's default · {current}" if current else "Google's default"
            for item in catalog:
                rows.append({**rows[0], "id": route_id(self.app, self.app, item["model"]), "model": item["model"],
                             "label": item["label"], "default": bool(selected and selected[2] == item["model"])})
        else:
            models = [self.spec.default_model, selected[2] if selected else ""]
            for model in dict.fromkeys(models):
                if any(row["model"] == model for row in rows):
                    continue
                if model and model not in {"provider-selected", "profile-selected", "route-selected", "auto"}:
                    rows.append({**rows[0], "id": route_id(self.app, self.app, model), "model": model,
                                 "label": model_label(model), "default": bool(selected and selected[2] == model)})
        if any(row["default"] for row in rows[1:]):
            rows[0]["default"] = False
        modes = runtime_permission_modes(self.app)
        return {"models": rows, "runtimes": [row for row in runtime_rows() if row["id"] == self.app],
                "capabilities": {"images": False},
                "defaultPermissionMode": DEFAULT_PERMISSION_MODE, "skills": [], "plugins": [], "mcpServers": [],
                "lastReply": self.last_reply(),
                "permissionModes": [row for row in permission_mode_rows() if row["id"] in modes],
                "historyScope": "Chats started here. " + harness_history.history_note(self.app),
                "integration": {"transport": self.spec.headless_transport or self.spec.transports[0],
                    "liveSteer": False, "memory": "Neyvia context is included in each turn.",
                    "tools": ("Neyvia's read-only CL server is supplied to supervised turns. Test it to verify the provider."
                              if self.app in {"antigravity", "grok-build", "prime-agent", "kimi-code", "pi", "deepseek-harness", "gptme"}
                              else "Native CLI tools. This adapter does not supply a scoped Neyvia CL server.")}}

    def last_reply(self):
        from ..neyvia_connections import reply_preview
        rows = self._query(
            "SELECT t.created_at, substr(t.content, 1, 300), t.conversation_id FROM conversation_turns t "
            "JOIN conversations c ON c.conversation_id = t.conversation_id "
            "WHERE json_extract(c.metadata_json, '$.sourceHarness') = ? "
            "AND t.role = 'assistant' AND t.meaningful = 1 AND c.deleted_at IS NULL "
            "AND json_extract(t.metadata_json, '$.runtimeResult.status') = 'completed' "
            "ORDER BY t.created_at DESC LIMIT 1", (self.app,))
        return {"at": rows[0][0], "text": reply_preview(rows[0][1]), "sessionId": self._sid(rows[0][2])} if rows else None

    def steer(self, run_id, message, images=None):
        raise ConnectedError("not_supported",
            f"{self.spec.label}'s CLI transport cannot take live steering. Use Stop & send to continue with your correction.", 409)

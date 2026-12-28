"""Compact native gateway shared by agent and CL transports."""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
from functools import cached_property
import os
import time
import uuid
from pathlib import Path
from typing import Any


# T6 (15 Oct): tools that run arbitrary local code; only Full access may call them.
FULL_ACCESS_ONLY = {"terminal.exec", "python.kernel", "neyvia.prove"}


def _verify_preview_capture(context: dict[str, Any]) -> dict[str, Any]:
    """Verify the captured PNG against its independently checked artifact."""
    effect = context.get("effect") or {}
    result = effect.get("result") if isinstance(effect, dict) else None
    result = result if isinstance(result, dict) else {}
    artifacts = context.get("artifacts") or []
    valid = (isinstance(effect, dict) and effect.get("ok") is True and len(artifacts) == 1
             and bool(result.get("path")) and Path(result["path"]).resolve() == Path(artifacts[0]["path"]).resolve()
             and bool(result.get("sha256")) and result.get("sha256") == artifacts[0].get("sha256")
             and isinstance(result.get("width"), int) and result["width"] > 0
             and isinstance(result.get("height"), int) and result["height"] > 0)
    return {"verified": bool(valid), "reason": "Captured PNG and its workspace artifact were checked." if valid
            else "Capture output, dimensions, or artifact digest did not match."}


def canonical_hash(value):
    from .capability_contracts import canonical_hash as implementation
    return implementation(value)


def safe_tool_display(value):
    from .chat_stream import safe_tool_display as implementation
    return implementation(value)


class _LazyUiBrowserRuntime:
    """Resolve the shared UI browser only when a browser action uses it."""

    def __init__(self, root: Path):
        self.root = root

    def __getattr__(self, name):
        from .ui_tools import default_ui_surface
        return getattr(default_ui_surface(self.root).observer.browser_runtime, name)


from .manual_versions import version_context
from .native_access import changes_when_read_only


class NeyviaToolGateway:
    """Compact bridge over native and verified managed tool surfaces."""

    def __init__(self, root: Path, *, allow_mutations: bool = False, action_scope: str = "", action_root: Path | None = None,
                 allowed_mutation_tools: set[str] | None = None, permission_mode: str = "",
                 managed_capabilities: bool = True, defer_local_catalog: bool = False) -> None:
        self.root = root.resolve()
        self._capabilities_loaded = not managed_capabilities
        self._capabilities = None
        self.allow_mutations = allow_mutations
        self.only_reads = False  # a tool session started read-only: see native_access.READ_ONLY_KEEPS
        self.permission_mode = (permission_mode if allow_mutations else "read-only") or (
            "full-access" if allow_mutations and allowed_mutation_tools and "terminal.exec" in allowed_mutation_tools
            else "workspace" if allow_mutations else "read-only"
        )
        self.work_scope = action_scope
        self.work_root = Path(action_root or self.root).resolve()
        self._pending_catalog = None
        self.catalog_error = self.catalog_timing = None
        if (defer_local_catalog and self.permission_mode in ("read-only", "workspace")
                and root == self.root and (action_root is None or action_root == self.work_root)):
            from threading import Lock
            try:
                self._pending_catalog = (Lock(), self._catalog_identity(), action_root, action_scope)
            except (OSError, RuntimeError):
                pass  # An unstable root takes the original synchronous path.
        if self._pending_catalog is None:
            self.native = self._build_registry(action_root, action_scope)
        from .native_access import FULL_ACCESS_DENIED, mutation_tools_for_mode
        if allowed_mutation_tools is None:
            self.allowed_mutation_tools = (set(self.native._specs) - FULL_ACCESS_DENIED
                if self.permission_mode == "full-access" else set(mutation_tools_for_mode(self.permission_mode)))
        elif self.permission_mode == "full-access":
            self.allowed_mutation_tools = set(allowed_mutation_tools) & set(self.native._specs) - FULL_ACCESS_DENIED
        else:
            self.allowed_mutation_tools = set(allowed_mutation_tools) & set(mutation_tools_for_mode(self.permission_mode))
        from .action_receipts import NativeActionStore
        self.actions = NativeActionStore(action_root or self.root, action_scope or str(self.root))
        self._operations = None
        self._recoveries = None
        self._compiled_tool_belt: dict[str, Any] | None = None
        self._compiled_tool_maps = None
        self._tool_loop_receipts: list[str] = []
        self.call_authorizer = None  # Optional host-owned live/grant check, never tool arguments.

    def _build_registry(self, action_root, action_scope):
        from .native_tools import NativeToolRegistry

        native = NativeToolRegistry(
            self.root,
            browser_runtime=_LazyUiBrowserRuntime(self.root),
        )
        if action_root is not None:
            from .creative_tools import CreativeToolRuntime, creative_tool_definitions
            saved_work = CreativeToolRuntime(action_root)
            for name, *_ in creative_tool_definitions():
                if name.startswith(("work.","intelligence.","quality.","taste.","attention.","execution.","situation.","experience.")):
                    native._handlers[name] = lambda args, tool=name: saved_work.call(tool, args)
            scoped_experiments = CreativeToolRuntime(self.root, collaboration_root=action_root, work_scope=action_scope)
            for name, *_ in creative_tool_definitions():
                if name.startswith(("lab.", "behavior.")):
                    native._handlers[name] = lambda args, tool=name: scoped_experiments.call(tool, args)
        return native

    def working_in(self, folder):
        """This gateway with the same rights in the folder of the chat that a job belongs to (caller_paths.work_folder):
        its file tools act there, Neyvia's own tools and saved work stay with the service. A chat that works in a copy of its
        project stays in that copy: a read-only one leaves out keys and sign-ins, and the job may see no more than its chat."""
        folder = Path(folder).resolve()
        if folder in (self.root, Path(getattr(self, "project_folder", self.root)).resolve()):
            return self
        from .neyvia_manuals import share_service_tools
        placed = type(self)(folder, allow_mutations=self.allow_mutations, permission_mode=self.permission_mode,
                            allowed_mutation_tools=self.allowed_mutation_tools, managed_capabilities=False,
                            action_root=self.work_root, action_scope=self.work_scope or str(self.work_root))
        share_service_tools(placed.native, self.native)
        placed.allowed_mutation_tools, placed.work_scope = set(self.allowed_mutation_tools), self.work_scope
        for name in ("permission_root", "judge_root", "memory_context", "calling_chat", "call_authorizer", "only_reads"):
            if hasattr(self, name):
                setattr(placed, name, getattr(self, name))
        placed.service_root = getattr(self, "service_root", self.root)
        return placed

    def _catalog_identity(self):
        def identity(path):
            if path.resolve(strict=True) != path:
                raise RuntimeError("The native workspace path changed")
            state = path.stat()
            return path, state.st_dev, state.st_ino
        return identity(self.root), identity(self.work_root), self.work_scope

    @cached_property
    def native(self):
        # Discovery, permission lookups or a tool can always demand it first.
        return self.bind_catalog("lookup")

    def bind_catalog(self, source):
        pending = self._pending_catalog
        if pending is None:
            return vars(self)["native"]
        lock, identity, action_root, action_scope = pending
        with lock:
            if "native" in vars(self):
                return vars(self)["native"]
            if self.catalog_error is not None:
                raise self.catalog_error
            started = time.perf_counter()
            try:
                if identity != self._catalog_identity():
                    raise RuntimeError("The native workspace changed before tool setup")
                native = self._build_registry(action_root, action_scope)
                if native.root != self.root or identity != self._catalog_identity():
                    raise RuntimeError("The native workspace changed during tool setup")
            except BaseException as exc:
                self.catalog_error = exc
                raise
            self.catalog_timing = {"phase": source, "elapsedMs": round((time.perf_counter() - started) * 1000, 3)}
            self.native = native
            self._pending_catalog = None
            return native

    def authorize_call(self, tool_id, arguments=None):
        if self.call_authorizer is not None:
            self.call_authorizer(tool_id, arguments or {})
        from .permission_scopes import gateway_check
        gateway_check(self, tool_id, arguments or {})

    @property
    def capabilities(self):
        if not self._capabilities_loaded:
            from .capability_service import CapabilityService
            try:
                self._capabilities = CapabilityService(self.root)
            except FileNotFoundError:
                self._capabilities = None
            self._capabilities_loaded = True
        return self._capabilities

    @property
    def operations(self):
        if self._operations is None:
            from .verified_operations import VerifiedOperationStore
            self._operations = VerifiedOperationStore(self.work_root, self.work_scope or str(self.root))
        return self._operations

    @property
    def recoveries(self):
        if self._recoveries is None:
            from .recovery_objects import RecoveryObjectStore
            self._recoveries = RecoveryObjectStore(self.work_root, self.work_scope or str(self.root))
        return self._recoveries

    @property
    def compiled_tool_maps(self):
        if self._compiled_tool_maps is None:
            from .compiled_tool_maps import CompiledToolMapStore
            self._compiled_tool_maps = CompiledToolMapStore()
        return self._compiled_tool_maps

    @contextmanager
    def _calling_access(self, access):
        """Tell routines and manuals the access of this chat (neyvia_workflows.CALLING_ACCESS)."""
        from .neyvia_workflows import CALLING_ACCESS
        token = CALLING_ACCESS.set(access)
        try:
            yield
        finally:
            CALLING_ACCESS.reset(token)

    @contextmanager
    def _as_caller(self):
        """Tell the full catalogue whether the owner gave this run Full access (progressive_tools.CALLER_APPROVES)."""
        from .progressive_tools import CALLER_APPROVES
        token = CALLER_APPROVES.set(self.permission_mode == "full-access" and "terminal.exec" in (self.allowed_mutation_tools or ()))
        try:
            yield
        finally:
            CALLER_APPROVES.reset(token)

    @version_context
    def compile(self, task: str, limit: int = 12) -> dict[str, Any]:
        """Compile one task-scoped provider belt and retain its immutable call map."""

        if self.capabilities is None:
            return {
                "schema": "neyvia.production-tool-compiler.v1",
                "status": "not_configured",
                "providerCalls": [],
            }
        with self._as_caller():
            compiled = self.capabilities.compile_openai_tool_belt(
                {
                    "task": str(task or "").strip(),
                    "limit": max(1, min(int(limit), 20)),
                    "deferLoading": True,
                }
            )
        self._compiled_tool_belt = compiled
        version = self.compiled_tool_maps.retain(compiled)
        provider_calls = []
        for namespace_row in compiled.get("tools") or []:
            if not isinstance(namespace_row, dict) or namespace_row.get("type") != "namespace":
                continue
            namespace = str(namespace_row.get("name") or "")
            for tool in namespace_row.get("tools") or []:
                if not isinstance(tool, dict):
                    continue
                provider_calls.append(
                    {
                        "providerCall": f"{namespace}.{tool.get('name')}@{version}",
                        "description": str(tool.get("description") or ""),
                        "deferred": bool(tool.get("defer_loading")),
                    }
                )
        return {
            "schema": "neyvia.production-tool-compiler.v1",
            "status": "ready",
            "catalogHash": str((compiled.get("belt") or {}).get("catalogHash") or ""),
            "callMapHash": version,
            "providerCalls": provider_calls,
            "warnings": list(compiled.get("warnings") or []),
            "policy": dict((compiled.get("belt") or {}).get("policy") or {}),
        }

    @version_context
    def call_compiled(
        self,
        provider_call: str,
        arguments: dict[str, Any] | None = None,
        *, action_id: str = "",
    ) -> dict[str, Any]:
        """Resolve one provider call through the retained map and run one bounded step."""

        if self.capabilities is None or self._compiled_tool_belt is None:
            return {
                "ok": False,
                "status": "compiler_not_ready",
                "message": "Search tools for the current task before calling a compiled tool.",
            }
        normalized = str(provider_call or "").strip()
        resolved = self.compiled_tool_maps.resolve(normalized, arguments or {})
        self.authorize_call("compiled:" + normalized, resolved["arguments"])
        if resolved.get("requiresApproval") and not self.allow_mutations:
            return {
                "ok": False,
                "status": "approval_required", "approvalRequested": False, "executionStatus": "not_started",
                "providerCall": normalized,
                "callTarget": resolved["callTarget"],
                "message": (
                    "This compiled call changes browser, workspace, artifact, or external state. "
                    "This chat is read-only, so nothing was done. The person can give this chat more access and ask again."
                ),
            }
        if resolved.get("requiresApproval") and self.allowed_mutation_tools is not None:
            return {"ok": False, "status": "mutation_outside_contract",
                    "message": "This run grants named native tools only. Use neyvia_native_call for a granted tool.",
                    "allowedNativeMutationTools": sorted(self.allowed_mutation_tools)}
        plan = {
                "goal": f"Execute compiled provider call {normalized}",
                "calls": [
                    {
                        "callTarget": resolved["callTarget"],
                        "arguments": resolved["arguments"],
                        "route": resolved.get("route") or "direct",
                        "approved": self.allow_mutations,
                        "idempotent": bool(
                            (resolved.get("provenance") or {}).get("readOnlyHint")
                        ),
                    }
                ],
                "maxCalls": 1,
                "maxRetries": 0,
                "maxWallTimeMs": 120000,
                "maxContextBytes": 131072,
                "minimumEvidence": 0,
                "approved": self.allow_mutations,
        }
        def invoke():
            from .progressive_tools import NATIVE_CALL
            token = NATIVE_CALL.set(lambda tool, args, call_id: self.call_native(tool, args, action_id=call_id))
            try:
                with self._as_caller():
                    loop = self.capabilities.run_model_tool_plan(plan)
            finally:
                NATIVE_CALL.reset(token)
            receipt_path = str(loop.get("receiptPath") or "")
            if receipt_path and receipt_path not in self._tool_loop_receipts:
                self._tool_loop_receipts.append(receipt_path)
            return {"ok": loop.get("status") == "completed", "status": loop.get("status"),
                    "providerCall": normalized, "callMapHash": resolved["callMapHash"],
                    "callTarget": resolved["callTarget"], "run": loop}
        if resolved.get("requiresApproval"):
            return self._record_managed_action(action_id, f"compiled:{normalized}",
                {"callTarget": resolved["callTarget"], "arguments": resolved["arguments"]}, invoke)
        return invoke()

    def compiler_snapshot(self) -> dict[str, Any]:
        if self._compiled_tool_belt is None:
            return {"status": "not_compiled", "providerCalls": 0, "callMapHash": ""}
        call_map = self._compiled_tool_belt.get("callMap") or {}
        return {
            "status": "ready",
            "providerCalls": len(call_map),
            "callMapHash": canonical_hash(call_map),
            "retainedVersions": self.compiled_tool_maps.version_count,
            "catalogHash": str(
                (self._compiled_tool_belt.get("belt") or {}).get("catalogHash") or ""
            ),
        }

    @property
    def tool_loop_receipts(self) -> list[str]:
        return list(self._tool_loop_receipts)

    @version_context
    def search(self, query: str, limit: int = 10) -> dict[str, Any]:
        bounded = max(1, min(int(limit), 20))
        compiler = (
            self.compile(query, bounded)
            if str(query or "").strip() and self.capabilities is not None
            else {
                "schema": "neyvia.production-tool-compiler.v1",
                "status": "query_required",
                "providerCalls": [],
            }
        )
        managed = (
            self.capabilities.search_tool_suite(
                {
                    "query": query,
                    "limit": bounded,
                    "agentReadyOnly": True,
                    "executionReadyOnly": True,
                }
            )
            if self.capabilities is not None
            else {
                "schema": "neyvia.tool_suite_lock.v1",
                "query": query,
                "results": [],
                "summary": {
                    "matches": 0,
                    "returned": 0,
                    "agentReadyOnly": True,
                    "executionReadyOnly": True,
                    "operationsDeferred": True,
                    "status": "not_configured",
                },
            }
        )
        from .tool_map import found, when
        native = [{**self._native_discovery(tool), **({"when": when(tool["name"])} if when(tool["name"]) else {})}
                  for tool in self.native.search(query, limit=bounded)]
        # Plan 41 (idea 25): the tool called next from these results becomes an example for the next search.
        self._last_tool_search = (str(query or ""), {str(row.get("name")) for row in native}, time.monotonic())
        return {
            "schema": "neyvia.agent-tool-search/v1",
            "query": query,
            "doors": found(native, query).get("doors", []),
            "native": native,
            "managed": managed,
            "compiler": compiler,
            "flow": ["search", "describe", "call", "receipt"],
            "compilerFlow": ["compile", "resolve", "bounded-call", "receipt"],
        }

    def _native_discovery(self, tool: dict[str, Any]) -> dict[str, Any]:
        from .workspace_intelligence import COLLABORATION_NOTE_TOOLS
        name = str(tool.get("name") or "")
        from .tool_doors import door_of
        # A door holds no grant of its own: the exact tool it calls is checked under its own name and gets its action id.
        mutation = tool.get("mutability_class") not in {"read", "none"} and not door_of(name)
        scoped_note = name in COLLABORATION_NOTE_TOOLS and bool(self.work_scope)
        observation = name in {"preview.screenshot", "preview.taste"}
        allowed = (not mutation or scoped_note or observation or self._project_screen_grant(name) or
                   (self.allow_mutations and (self.allowed_mutation_tools is None or name in self.allowed_mutation_tools)))
        if name in FULL_ACCESS_ONLY and self.permission_mode != "full-access":
            allowed = False
        if self.only_reads and tool.get("mutability_class") == "none" and changes_when_read_only(name):
            allowed = False
        call_instructions = "Pass this exact name as tool_id and its schema fields as arguments_json. Use a stable action_id for mutations."
        if name in FULL_ACCESS_ONLY and not allowed:
            call_instructions += " Local commands require Full access in the composer to bypass local approvals."
        return {**{key:value for key,value in tool.items() if key != "core"},
                "catalogCore": bool(tool.get("core")), "allowedInRun": allowed,
                "callTarget": "neyvia_native_call", "actionIdRequired": mutation and not observation,
                "callInstructions": call_instructions,
                **({"capturePolicy": "Read-only capture is allowed; a journey requires a preview.taste mutation grant."} if name == "preview.taste" else {})}

    def _project_screen_grant(self, tool_id):
        """The owner's project choice "Allowed on the agent desktop" covers screen control there, whatever the chat's mode
        (cua_policy); file, shell and outbound rules stay as they are."""
        from .cua_policy import project_grant
        from .native_access import state_from_project
        from .neyvia_cua import canonical_client
        from .ui_command_bus import state_root
        if state_from_project(state_root(self.work_root)):
            return False  # what a project's own files say is not the owner's choice
        return project_grant(self.work_root, canonical_client({"chatId": self.work_scope, "app": "neyvia"}), tool_id)

    @version_context
    def describe(self, tool_id: str) -> dict[str, Any]:
        from .tool_doors import resolve_name
        tool_id = resolve_name(tool_id, self.native._specs) or tool_id
        try:
            return {"kind": "native", "tool": self._native_discovery(self.native.describe(tool_id))}
        except KeyError:
            if self.capabilities is None:
                raise KeyError(
                    "Managed tool catalog is not configured for this workspace."
                )
            return {
                "kind": "managed",
                "tool": self.capabilities.describe_tool_suite({"toolId": tool_id}),
            }

    def _call_bound_native(self, tool_id, arguments):
        self.authorize_call(tool_id, arguments)
        from .connected_sessions.authors import automation, sender_scope
        scope = str(self.work_scope or "")
        sender = automation("mcp", scope)
        from .native_spawn_contracts import SPAWN_PARENT
        token = SPAWN_PARENT.set(self.work_scope)
        try:
            from .execution_ownership import WRITER
            from .cl.craft_effects import CHAT
            from .permission_scopes import resource_context
            writer_token = WRITER.set(CHAT.get() or scope or f"gateway:{id(self)}")
            try:
                with sender_scope(sender, replace=False), resource_context(self):
                    return self._call_native_with_context(tool_id, arguments)
            finally:
                WRITER.reset(writer_token)
        finally:
            SPAWN_PARENT.reset(token)

    def _page_places(self) -> dict[str, Any]:
        """Which files a page may come from and show below Full access. An agent program of the person's own has its own rules."""
        return {"folders": (getattr(self, "project_folder", self.root),),
                "own_files": not str(self.work_scope or "").startswith(("http-owner:", "claude-"))}

    def _show_page(self, tool_id, arguments):
        """A page tool below Full access: what the page embeds, leads on to or opens follows the rule for its own address."""
        from .native_access import shown_by_rule
        return shown_by_rule(self.root, tool_id, lambda: self.native.call(tool_id, arguments), **self._page_places())

    def _call_native_with_context(self, tool_id, arguments):
        from .native_access import OPENS_PAGE
        if tool_id in OPENS_PAGE and self.permission_mode != "full-access":
            return self._show_page(tool_id, arguments)
        if tool_id.startswith("neyvia.judge."):
            from .trajectory_judge_tools import host_context
            with host_context(getattr(self, "judge_root", getattr(self, "permission_root", self.work_root)), self.work_scope):
                return self.native.call(tool_id, arguments)
        if tool_id.startswith('neyvia.agents.work_'):
            from .chat_work import CALLER
            token = CALLER.set({'permissionMode': self.permission_mode, 'scope': self.work_scope,
                                'ownerChannel': str(self.work_scope).startswith(('http-owner:', 'claude-')),
                                'memory': getattr(self, 'memory_context', None)})
            try:
                if tool_id == 'neyvia.agents.work_board' and getattr(self, 'board_context', None):
                    with self.board_context(arguments.get('workId')):
                        return self.native.call(tool_id, arguments)
                return self.native.call(tool_id, arguments)
            finally:
                CALLER.reset(token)
        if tool_id.startswith("neyvia.workflow."):
            # A routine this chat runs, schedules or resumes never has more access than the chat itself.
            from .neyvia_outputs import caller_chat
            from .neyvia_workflows import CALLING_CHAT
            token = CALLING_CHAT.set(getattr(self, "calling_chat", "") or caller_chat())
            try:
                with self._calling_access(self.permission_mode):
                    return self.native.call(tool_id, arguments)
            finally:
                CALLING_CHAT.reset(token)
        if tool_id in {"neyvia.manual.patch.apply", "neyvia.manual.recovery.bind"}:
            # Nor does a procedure this chat changes: the change is kept with the access the person gave the chat.
            exact = self.permission_mode == "full-access" and "terminal.exec" not in (self.allowed_mutation_tools or ())
            with self._calling_access("workspace" if exact else self.permission_mode):
                return self.native.call(tool_id, arguments)
        if tool_id in {"history.zoom", "history.recall"}:
            # The catalog may be shared. The live chat belongs to this call only.
            from .fading_tools import CURRENT_HISTORY
            token = CURRENT_HISTORY.set(getattr(self, "chat_history", None))
            try:
                return self.native.call(tool_id, arguments)
            finally:
                CURRENT_HISTORY.reset(token)
        if tool_id.startswith('neyvia.memory.'):
            if (getattr(self, 'memory_context', None) is None and os.environ.get("NEYVIA_BOARD_STATE_ROOT")
                    and os.environ.get("NEYVIA_UI_BACKEND_URL")):
                # A Codex or OpenCode chat that asks first has no credential, and its memory is the service's: looked up there
                # for this chat's folder, as for a Claude Code chat's plugin. What it may do was decided before this line.
                # Not its own history: over that way the chat is only a label, and a label may not open a chat's history.
                from .chat_work_team import BOARD_CALLER
                if tool_id.startswith("neyvia.memory.history.") and BOARD_CALLER.get():
                    from .connected_recall import launched_history
                    found = launched_history(BOARD_CALLER.get(), tool_id, self.native.prepare_arguments(tool_id, arguments))
                    return {"tool": tool_id, "ok": True, "status": "completed", "result": found}
                from .neyvia_ui_client import call_tool
                found = call_tool(tool_id.removeprefix("neyvia."), arguments or {}, project=str(self.root))
                return {"tool": tool_id, "ok": found.get("ok", True), "status": "completed" if found.get("ok", True) else "failed", "result": found}
            from .cue_memory import BOUND_MEMORY, require_context
            token = BOUND_MEMORY.set(require_context(getattr(self, 'memory_context', None)))
            try:
                return self.native.call(tool_id, arguments)
            finally:
                BOUND_MEMORY.reset(token)
        # Browser tools carry the chat too, so Paul's Browsing setting can read his words for
        # this chat (browser_site_policy). An owner HTTP channel scope is not a chat: there the
        # forwarded agent identity (if any) stays in charge.
        browser = tool_id.startswith("neyvia.browser.") and not str(self.work_scope or "").startswith("http-owner:")
        private_window = tool_id.startswith("neyvia.cua.") or tool_id in {
            "neyvia.atlas.add", "neyvia.live.offer", "neyvia.perception.surface", "neyvia.perception.act", "neyvia.perception.until", "neyvia.perception.watch", "neyvia.perception.watch_read", "neyvia.perception.watch_rules"}
        if not (private_window or browser):
            return self.native.call(tool_id, arguments)
        from .neyvia_cua import NATIVE_CLIENT
        client = {"chatId": self.work_scope or "native", "app": "neyvia"}
        if private_window and str(self.work_scope or "").startswith("claude-"):
            # An outside Claude Code chat (claude_code_host hashes its scope): name the chat itself, so the agent
            # desktop reads that chat's own recorded mode and folder (cua_policy.access), never an argument.
            from .chat_work import CALLER_CHAT
            if CALLER_CHAT.get():
                client = {"chatId": CALLER_CHAT.get(), "app": "claude-code"}
        if private_window and str(self.work_scope or "").startswith("http-owner:"):
            # An owner channel is not a chat. A chat's tool process forwards here with its chat as the agent label
            # (neyvia_ui_client sends it, as the cua bridge does): its agent-desktop session belongs to that chat, so
            # perception.surface/act/until and watches run as it, not as http-owner (which refused with session_pending).
            from .neyvia_agentview import AGENT_CLIENT
            agent = AGENT_CLIENT.get() or {}
            if agent.get("chatId"):
                client = {"chatId": str(agent["chatId"]), "app": "neyvia"}
        token = NATIVE_CLIENT.set(client)
        try:
            return self.native.call(tool_id, arguments)
        finally:
            NATIVE_CLIENT.reset(token)

    def _runs_as(self):
        """This chat's access for a procedure: without a list of grants nothing holds it back."""
        return self.permission_mode if self.allowed_mutation_tools is not None or not self.allow_mutations else "full-access"

    def _recipe_step(self, tool_id: str, arguments: dict[str, Any] | None = None, *, action_id: str = "") -> dict[str, Any]:
        """One step or check of a saved recipe, refused exactly when this caller's own CL line for that tool is refused.

        Tools registered with the legacy class "none" (Night Shift, sessions, missions, schedules) pass call_native's
        mutability gate, so manual.run did what the same chat may not do itself. Checks are held to it too: a chat can
        apply its own patch to a recipe, and a check may name any tool of that class."""
        from .cl.protocol import Protocol
        spec = self.native._specs.get(tool_id)
        if spec is not None and str(spec.mutability_class or "none") == "none":
            from types import SimpleNamespace
            caller = SimpleNamespace(gateway=self, contracts={tool_id: {"recipe": True}})  # the recipe is its contract
            refusal = Protocol.grant_refusal(caller, tool_id, arguments) if Protocol._mutating(caller, tool_id, arguments or {}) else None
            if refusal:
                raise PermissionError(refusal)
        return self.call_native(tool_id, arguments, action_id=action_id)

    @version_context
    def call_native(
        self,
        tool_id: str,
        arguments: dict[str, Any] | None = None,
        *, action_id: str = "",
    ) -> dict[str, Any]:
        from .caller_paths import CALLER_FOLDER, calling_from, elsewhere_refusal, full_access_call
        from .tool_doors import door_of, entering, resolve_name, through
        from .ui_visibility import invoke
        tool_id = resolve_name(tool_id, self.native._specs) or tool_id  # before any grant is read: every check sees the exact name
        if door_of(tool_id):
            return through(tool_id, arguments, lambda tool, args: self._door_call(tool, args, action_id), self.native._specs,
                           folder=CALLER_FOLDER.get() or str(self.root), search=self._door_search)
        # A worker's neyvia.* calls run in the service, whose folder is another one: its chat's workspace is the caller's.
        folder = CALLER_FOLDER.get() or (str(self.root) if os.environ.get("NEYVIA_UI_BACKEND_URL") and tool_id.startswith("neyvia.") else None)
        arguments, notes = entering(self.native._specs.get(tool_id), arguments, folder, self.root)
        with calling_from(folder), full_access_call(self.permission_mode == "full-access"):
            refusal = elsewhere_refusal(self.root, tool_id, arguments, folders=(getattr(self, "project_folder", None),))
            if refusal:
                return {"ok": False, "status": "outside_project", "executionStatus": "not_started", "toolId": tool_id, "message": refusal}
            from .chat_changes import watched
            answer = watched(self.root, tool_id, arguments, lambda: invoke(
                self.root, tool_id, arguments or {},
                lambda: self._answered(tool_id, self._call_native(tool_id, arguments, action_id=action_id)),
                session_id=self.work_scope))
        return {**answer, "readAs": notes} if notes and isinstance(answer, dict) else answer

    def _answered(self, tool_id, answer):
        """A completed change with what the tool said. The durable action record keeps only receipt fields, so without this
        a caller of the exact name or of a door read "completed" and nothing else; CL reads the same saved receipt."""
        if not isinstance(answer, dict) or not answer.get("actionId") or "toolResult" in answer:
            return answer
        from .neyvia_manuals import checked_action_output
        try:
            return checked_action_output(self.native, tool_id, answer)
        except (OSError, ValueError, KeyError):
            return answer  # the change happened and is recorded; only its saved words are unavailable

    def _door_call(self, tool_id, arguments, action_id):
        """An exact call made by a door: the same gateway, grants and approvals. One call is one intent, so a change that was
        allowed and only lacks an action id gets its own."""
        from .cl_repair import needs_action_id
        answer = self.call_native(tool_id, arguments, action_id=action_id)
        if not action_id and needs_action_id(answer):
            answer = self.call_native(tool_id, arguments, action_id="door-" + uuid.uuid4().hex)
        return answer

    def _door_search(self, query, limit):
        from .tool_map import found
        return {"ok": True, **found(self.native.search(query, limit=limit), query)}

    def _call_native(self, tool_id: str, arguments: dict[str, Any] | None = None, *, action_id: str = "") -> dict[str, Any]:
        self.authorize_call(tool_id, arguments)
        # Connected workers use the host's observer/goal state. An asserted
        # _dispatch label is not an authorization or a substitute for that host.
        if self.call_authorizer is None:
            from .agent_call_binding import current_credential
            if current_credential() is not None:
                from .neyvia_ui_client import call_tool
                if tool_id in {"neyvia.cl", "neyvia.cl.describe", "neyvia.program.run"}:
                    return call_tool(tool_id.removeprefix("neyvia."), arguments or {},
                                     expected_root=os.environ.get("NEYVIA_PROOF_ROOT"))
                return call_tool("native.call", {"toolId": tool_id, "arguments": arguments if arguments is not None else {},
                                                 "actionId": action_id},
                                 expected_root=os.environ.get("NEYVIA_PROOF_ROOT"))
        if tool_id == "neyvia.judge.contest":
            from .trajectory_judge_tools import SCHEMAS, call, host_context
            from jsonschema import Draft202012Validator
            if not Draft202012Validator(SCHEMAS[tool_id]).is_valid(arguments):
                # Keep refused debate in the same run ledger. Schema failure
                # must never become a goal gate, owner question, or free-text debate.
                supplied = arguments if isinstance(arguments, dict) else {}
                with host_context(getattr(self, "judge_root", getattr(self, "permission_root", self.work_root)), self.work_scope):
                    return call(tool_id, {"verdictId": supplied.get("verdictId", ""), "stepIds": None})
        description = self.native.describe(tool_id)
        searched = getattr(self, "_last_tool_search", None)
        if searched and tool_id in searched[1] and time.monotonic() - searched[2] < 600:
            from .tool_intent import remember_example
            remember_example(searched[0], tool_id)
            self._last_tool_search = None
        from .native_arguments import normalize
        arguments = normalize(description["inputSchema"], dict(arguments or {}))
        if tool_id == "neyvia.program.journey":
            from .program_tools import journey
            return journey(self, self.native.prepare_arguments(tool_id, arguments))
        if tool_id == "neyvia.program.journey.status":
            from .program_tools import journey_status
            return journey_status(self, self.native.prepare_arguments(tool_id, arguments))
        from .permission_scopes import CONTROL_TOOLS, model_call
        if tool_id in CONTROL_TOOLS:
            return model_call(self, tool_id, self.native.prepare_arguments(tool_id, arguments))
        if tool_id == "neyvia.program.run":
            from .program_tools import run
            return run(self, self.native.prepare_arguments(tool_id, arguments))
        if tool_id in {"neyvia.cl", "neyvia.cl.describe"}:
            from .neyvia_cl import prepared
            arguments, refused = prepared(tool_id, arguments)
            if refused:
                return refused
            arguments = self.native.prepare_arguments(tool_id, arguments)
            from .cl.protocol import Protocol
            if not hasattr(self, "_cl_protocol"):
                self._cl_protocol = Protocol(self, lazy_manuals=True)
            if tool_id == "neyvia.cl.describe":
                return {"ok": True, "text": self._cl_protocol.describe(**arguments)}
            return self._cl_protocol.run(arguments["lines"], action_id=arguments.get("actionId", action_id),
                                         scope_tools=arguments.get("scopeTools"))
        protocol = getattr(self, "_cl_protocol", None)
        if protocol is not None and protocol.host is not None and protocol.host.task_active and protocol._mutating(tool_id, arguments):
            protocol.host.invalidate_done()
            protocol._save_completion()
        # Those that change LAYA's memory need the same grant as any other change; without it the check below refuses them.
        if tool_id.startswith("neyvia.efficiency.") and (
                description.get("mutability_class") in {"read", "none"} or self.allow_mutations and (
                    self.allowed_mutation_tools is None or tool_id in self.allowed_mutation_tools)):
            from .neyvia_efficiency import call
            from .neyvia_workspace_tools import workspace_for
            arguments = self.native.prepare_arguments(tool_id, arguments)
            return call(workspace_for(self.root), tool_id.removeprefix("neyvia."), arguments,
                        dispatcher=self.call_native)
        if tool_id.startswith("neyvia.autopilot."):
            from .neyvia_autopilot import call
            from .neyvia_workspace_tools import workspace_for
            arguments = self.native.prepare_arguments(tool_id, arguments)
            scope = arguments.get("scopeTools", [])
            if tool_id.endswith(".resume"):
                from .neyvia_autopilot import load
                scope = load(workspace_for(self.root), arguments["runId"])["scopeTools"]
            for nested in scope:
                mutating = self.native.describe(nested).get("mutability_class") not in {"read", "none"}
                if mutating and (not self.allow_mutations or self.allowed_mutation_tools is not None and nested not in self.allowed_mutation_tools):
                    raise PermissionError("Autopilot scope exceeds this caller's mutation authority: " + nested)
            if arguments.get("background"):
                raise ValueError("Background autopilot belongs to the persistent owner HTTP service; native calls run synchronously")
            from .neyvia_autopilot import run_folder
            place = run_folder(workspace_for(self.root), tool_id, arguments)
            placed = self.working_in(place)
            with self._calling_access(self._runs_as()):
                return call(workspace_for(self.root), tool_id.removeprefix("neyvia."), arguments,
                            registry=placed.native, dispatcher=placed._recipe_step, folder=place)
        if tool_id in {"neyvia.manual.run", "neyvia.manual.observe", "neyvia.manual.script.run", "neyvia.manual.recover"}:
            arguments = self.native.prepare_arguments(tool_id, arguments)
            if tool_id == "neyvia.manual.observe" and self.work_scope:
                arguments.setdefault("stream", self.work_scope)
            from .neyvia_manuals import call
            from .neyvia_workspace_tools import workspace_for
            with self._calling_access(self._runs_as()):
                return call(workspace_for(self.root), tool_id.removeprefix("neyvia."), arguments,
                            dispatcher=self._recipe_step, registry=self.native)
        if tool_id in {"host.launch", "host.launch_file", "host.stop", "lab.rehearse"}:
            arguments = {**(arguments or {}), "_actor": "agent"}
        from .workspace_intelligence import COLLABORATION_FEATURE_TOOLS, COLLABORATION_NOTE_TOOLS
        managed_note = tool_id in COLLABORATION_NOTE_TOOLS and bool(self.work_scope)
        if (tool_id.startswith(("options.","work.","intelligence.","quality.","taste.","attention.","execution.","situation.","experience.")) or tool_id in COLLABORATION_FEATURE_TOOLS) and self.work_scope:
            arguments = dict(arguments or {})
            from .workspace_intelligence import _safe
            work_id = _safe(self.work_scope)
            if arguments.get("workId") and arguments["workId"] not in {self.work_scope, work_id}:
                return {"ok":False,"status":"work_scope_mismatch","workId":work_id,
                        "message":"Use the durable work identity bound to this run."}
            arguments["workId"] = work_id
        mutability = str(description.get("mutability_class") or "read")
        if mutability not in {"read", "none"}:
            from .cl.frontier_effects import only_looks
            if only_looks(tool_id, arguments):
                mutability = "read"
        screen_grant = self._project_screen_grant(tool_id)
        if tool_id in FULL_ACCESS_ONLY and self.permission_mode != "full-access":
            return {"ok": False, "status": "approval_required", "approvalRequested": False, "executionStatus": "not_started", "toolId": tool_id,
                    "message": "Local commands require Full access in the composer to bypass local approvals."}
        self.native.page_folders = ()
        from .native_access import inner_call
        from .tool_doors import read_arguments
        calls = [(tool_id, arguments)]
        while inner := inner_call(*calls[-1]):  # what a chat may not call, it may not have read for it either, however deep
            calls.append((inner[0], read_arguments(self.native._specs.get(inner[0]), inner[1])[0]))  # its inputs as that tool reads them
            self.authorize_call(*calls[-1])
        if self.permission_mode != "full-access":
            from .native_access import argument_refusal, control_path_refusal, page_and_picture_refusal, project_addon_refusal
            own_files = not str(self.work_scope or "").startswith(("http-owner:", "claude-"))
            folders = (self.root, getattr(self, "project_folder", self.root))
            self.native.page_folders = folders if own_files else ()
            refusal = next((why for name, given in calls
                            if (why := project_addon_refusal(getattr(self, "service_root", self.root), name) or page_and_picture_refusal(
                                self.root, name, given, **self._page_places()) or self.allow_mutations and (
                                argument_refusal(name, given) or control_path_refusal(self.root, name, given)))), "")
            if refusal:
                return {"ok": False, "status": "approval_required", "approvalRequested": False, "executionStatus": "not_started",
                        "toolId": tool_id, "message": refusal}
        if tool_id in {"python.kernel", "python.kernel.status"} and self.work_scope:
            arguments = {**(arguments or {}), "session": str(self.work_scope)}  # T6: one kernel per chat (and its status)
        if tool_id == "neyvia.prove" and self.work_scope:
            arguments = {**(arguments or {}), "chat": str(self.work_scope)}  # whose promise it is
        if tool_id == "preview.screenshot" and not self.allow_mutations:
            # Observational capture may write only its managed proof artifact.
            arguments = {**(arguments or {}), "outputPath": ""}
            return self._call_bound_native(tool_id, arguments)
        if tool_id == "preview.taste" and not self.allow_mutations:
            # Looking is observational; a journey operates the page.
            if (arguments or {}).get("journey"):
                return {"ok": False, "status": "approval_required", "approvalRequested": False, "executionStatus": "not_started", "toolId": tool_id,
                        "message": "A journey clicks and types in the page. Review without a journey stays read-only; "
                                   "for a journey the person has to give this chat more access."}
            arguments = {**(arguments or {}), "outputDir": ""}
            return self._call_bound_native(tool_id, arguments)
        if tool_id == "video.digest" and not self.allow_mutations:
            arguments = {**(arguments or {}), "outputDir": ""}  # its pictures go to Neyvia's own folder, as captures do
        if self.only_reads and mutability == "none" and changes_when_read_only(tool_id, arguments):
            mutability = "artifact_write"
        if not self.allow_mutations and not managed_note and not screen_grant and mutability not in {"read", "none"}:
            if tool_id in FULL_ACCESS_ONLY:
                return {"ok": False, "status": "approval_required", "approvalRequested": False, "executionStatus": "not_started", "toolId": tool_id,
                        "message": "Local commands require Full access in the composer to bypass local approvals."}
            return {
                "ok": False,
                "status": "approval_required", "approvalRequested": False, "executionStatus": "not_started",
                "toolId": tool_id,
                "mutability": mutability,
                "message": (
                    "This chat is read-only: it may look but not change anything, so nothing was done. Tell the person what is left to do; "
                    "they can give this chat more access and ask again."
                ),
            }
        if mutability not in {"read", "none"}:
            from .native_access import allowed_without_grant
            if (not managed_note and not screen_grant and self.allowed_mutation_tools is not None
                    and tool_id not in self.allowed_mutation_tools
                    and not allowed_without_grant(self, tool_id, arguments)):
                return {"ok": False, "status": "mutation_outside_contract", "toolId": tool_id,
                        "message": ("Local commands require Full access in the composer to bypass local approvals."
                                    if tool_id in FULL_ACCESS_ONLY else "This native mutation is outside the run's tool grants."),
                        "allowedNativeMutationTools": sorted(self.allowed_mutation_tools)}
            if not action_id:
                return {"ok": False, "status": "action_id_required", "toolId": tool_id,
                        "message": "Provide a stable actionId for this intended mutation and reuse it after interruption or compaction. Inspect saved actions before repeating work."}
            # Invalid declared inputs have no effects and must not poison an action ID.
            arguments = self.native.prepare_arguments(tool_id, arguments)
            if tool_id in {'neyvia.memory.remember', 'neyvia.memory.correct', 'neyvia.memory.forget'}:
                # The private store commits request identity and effect atomically.
                # Generic journals would retain forgotten bodies; CL observes the
                # current private store instead of a plaintext action archive.
                return self._call_bound_native(tool_id, arguments)
            if tool_id in {"neyvia.image.export", "neyvia.image.generate"} and self.actions.inspect(action_id).get("status") == "not_started":
                from .neyvia_image_approval import for_gateway
                approval = for_gateway(self.root, tool_id, arguments or {})
                if approval:
                    return approval
            from .workspace_intelligence import require_collaboration_feature
            try:
                require_collaboration_feature(self.work_root, self.work_scope or (arguments or {}).get("workId"), tool_id)
            except PermissionError as exc:
                return {"ok": False, "status": "experience_disabled", "toolId": tool_id,
                        "message": str(exc)}
            binding = {"workspace": str(self.root), "arguments": arguments or {}}
            authority = {"granted": True, "grant": "project_agent_desktop" if screen_grant else "scoped_collaboration_record" if managed_note else "native_mutation", "toolId": tool_id}
            def invoke() -> dict[str, Any]:
                operation_id = f"{action_id}:{tool_id}"
                recovery_id = "recovery_" + hashlib.sha256(operation_id.encode("utf-8")).hexdigest()[:32]
                from .operation_adapters import adapter_for
                from .verified_operations import waits_for_person
                adapter = adapter_for(self.operations.root if tool_id.startswith("work.") else self.root, tool_id, arguments or {})
                operation = self.operations.execute(
                    operation_id, tool_id, authority=authority,
                    request=binding,
                    before=adapter.before if adapter else None,
                    effect=lambda: self._call_bound_native(tool_id, arguments or {}),
                    after=adapter.after if adapter else None,
                    verify=adapter.verify if adapter else _verify_preview_capture if tool_id == "preview.screenshot" else None,
                    recovery_ref=recovery_id,
                    artifact_root=self.root if tool_id in {"preview.screenshot", "preview.taste", "preview.annotate"} else None,
                )
                native = dict(operation.get("result", {}).get("effect") or {}) if isinstance(operation.get("result"), dict) else {}
                native.setdefault("ok", bool(native.get("ok", False)))
                if tool_id in {"workspace.write", "workspace.patch", "workspace.edit", "terminal.exec", "python.kernel", "neyvia.prove", "neyvia.ears.capture", "neyvia.media.review", "neyvia.artifact.publish", "neyvia.connections.tool_server"} or tool_id.startswith(("neyvia.cua.","neyvia.scene.","neyvia.laya.","neyvia.image.","preview.","intelligence.","quality.","taste.","attention.","host.","lab.","situation.","neyvia.mod.soundcraft.","neyvia.video.")):
                    native["toolResult"] = native.get("result", {})
                if tool_id in {"workspace.write", "workspace.patch", "workspace.edit"}:
                    native["filesChanged"] = list((native.get("result") or {}).get("filesChanged") or [])
                if operation.get("status") == "unknown_side_effects":
                    native["ok"] = False
                    native["status"] = "action_uncertain"
                native["operationStatus"] = operation.get("status")
                if waits_for_person(native):
                    # Nothing went wrong, so there is nothing to recover: the same call may come again after the person's yes.
                    native["failure"] = {"kind": "approval_required", "message": safe_tool_display(
                        native.get("error") or (native.get("failure") or {}).get("message")
                        or (native["result"].get("message") if isinstance(native.get("result"), dict) else "")
                        or "The person was asked to allow this. Nothing was done yet."),
                        "recovery": "Wait for their answer. After a yes, make the same call again."}
                elif operation.get("status") == "refused":
                    native["ok"] = False
                    native["status"] = "refused_before_effect"  # nothing happened; the same actionId may run again
                if tool_id.startswith("neyvia.image."):
                    native["verification"] = (operation.get("result") or {}).get("verification")
                native["operationReceiptPath"] = operation.get("operationReceiptPath")
                if operation.get("status") in {"unknown_side_effects", "failed"}:
                    native["failure"] = {
                        "kind": str(operation.get("status")),
                        "message": safe_tool_display(
                            operation.get("error") or native.get("error")
                            or (native.get("failure") or {}).get("message")
                            or operation.get("message") or "Tool verification failed."
                        ),
                        "recovery": "Inspect the saved operation and target before any retry.",
                    }
                    recovery = self.recoveries.create(
                        {"operationId": operation_id, "toolId": tool_id, "arguments": binding},
                        recovery_id=recovery_id,
                        uncertain_effects=[{"operationStatus": operation.get("status"), "message": operation.get("message", "") }],
                        retry_safety="requires_reconciliation",
                        required_authority=["native_mutation"],
                        available_recovery_paths=[{"kind": "inspect_operation", "operationId": operation_id}],
                        operation_id=operation_id,
                    )
                    native["recoveryRef"] = recovery.recovery_id
                return native
            return self.actions.execute(action_id, tool_id, binding, invoke)
        return self._call_bound_native(tool_id, arguments or {})

    @version_context
    def call_managed(
        self,
        tool_id: str,
        operation_id: str,
        arguments: dict[str, Any] | None = None,
        *, action_id: str = "",
    ) -> dict[str, Any]:
        self.authorize_call("managed:" + tool_id + ":" + operation_id, arguments)
        if self.capabilities is None:
            return {
                "ok": False,
                "status": "managed_catalog_not_configured",
                "toolId": tool_id,
                "operationId": operation_id,
            }
        description = self.capabilities.describe_tool_suite({"toolId": tool_id})
        if not description.get("executionReady"):
            return {
                "ok": False,
                "status": "tool_execution_not_ready",
                "toolId": tool_id,
                "operationId": operation_id,
                "blockedPrerequisites": description.get("blockedPrerequisites") or [],
                "message": (
                    "This package is catalogued but has no verified executable "
                    "adapter on the current host."
                ),
            }
        operations = description.get("operations") or []
        selected = next(
            (
                row
                for row in operations
                if isinstance(row, dict)
                and str(row.get("operationId") or "") == operation_id
            ),
            None,
        )
        if selected is None:
            raise KeyError(f"{tool_id} does not expose {operation_id}.")
        permissions = [str(item) for item in selected.get("permissions") or ()]
        mutating = any(
            token in permission
            for permission in permissions
            for token in ("write", "delete", "execute", "network")
        )
        if mutating and not self.allow_mutations:
            return {
                "ok": False,
                "status": "approval_required", "approvalRequested": False, "executionStatus": "not_started",
                "toolId": tool_id,
                "operationId": operation_id,
                "permissions": permissions,
            }
        if mutating and self.allowed_mutation_tools is not None:
            return {"ok": False, "status": "mutation_outside_contract",
                    "toolId": tool_id, "operationId": operation_id,
                    "message": "This run grants named native tools only; managed package mutations are not granted."}
        request = {
            "toolId": tool_id,
            "operationId": operation_id,
            "arguments": arguments or {},
            "permissionMode": "operator_approved" if self.allow_mutations else "workspace_safe",
            "approvedPermissions": permissions if self.allow_mutations else [],
        }
        if not mutating:
            return self.capabilities.execute_tool_operation(request)
        return self._record_managed_action(
            action_id, f"managed:{tool_id}:{operation_id}", request,
            lambda: self.capabilities.execute_tool_operation(request),
        )

    def _record_managed_action(self, action_id, tool_id, request, effect):
        """Use the same durable attempt boundary without inventing a verifier."""
        if not action_id:
            return {"ok": False, "status": "action_id_required", "toolId": tool_id,
                    "message": "Use one stable action_id for this intent. Inspect it before recovery; do not rename a retry."}
        binding = {"workspace": str(self.root), "request": request}
        def invoke():
            operation_id = f"{action_id}:{tool_id}"
            recovery_id = "recovery_" + hashlib.sha256(operation_id.encode()).hexdigest()[:32]
            operation = self.operations.execute(operation_id, tool_id,
                authority={"granted": self.allow_mutations, "grant": "managed_mutation", "toolId": tool_id},
                request=binding, effect=effect, recovery_ref=recovery_id)
            result = dict((operation.get("result") or {}).get("effect") or {})
            output = {"ok": result.get("ok") is True, "status": result.get("status") or "failed",
                      "toolResult": result, "operationStatus": operation.get("status"),
                      "operationReceiptPath": operation.get("operationReceiptPath")}
            if operation.get("status") in {"unknown_side_effects", "failed"}:
                output.update(ok=False, status="action_uncertain" if operation["status"] == "unknown_side_effects" else "failed")
                self.recoveries.create({"operationId": operation_id, "toolId": tool_id},
                    recovery_id=recovery_id, operation_id=operation_id,
                    uncertain_effects=[{"operationStatus": operation["status"]}],
                    retry_safety="requires_reconciliation", required_authority=["managed_mutation"],
                    available_recovery_paths=[{"kind": "inspect_operation", "operationId": operation_id}])
                output["recoveryRef"] = recovery_id
            return output
        return self.actions.execute(action_id, tool_id, binding, invoke)

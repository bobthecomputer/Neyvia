"""Workflows: reusable one-click pipelines a person or agent drafts in plain words, runs with live per-step
status, retries, resumes after a failure, keeps in a library, schedules, hands to Night Shift and lets improve
itself from its run history (plan 33 T8).

A workflow (``neyvia.workflow.v1``) is a title, typed inputs and an ordered list of steps. A step is one of:

- ``tool``       one Neyvia tool (``neyvia.image.assets``, ``neyvia.rea.inspect``, ``workspace.read`` ...) with args;
- ``procedure``  one CL manual procedure, run by the manual runner with its own checks;
- ``agent``      one harness turn (Codex, Claude Code, OpenCode or Neyvia's own agent) on a folder with a prompt,
                 waited for; the connected-sessions broker's capacity hold applies to it;
- ``check``      an assertion on an earlier result.

Every step carries a check (``exists``, ``eq``, ``contains``, ``truthy``, ``gte``, ``file``) that must pass before
the next step starts, a retry budget and a ``save`` name under which later steps and the outputs can read its
result through ``{{results.<name>.<path>}}`` templates (``{{inputs.<name>}}`` reads an input, ``{{run.folder}}`` the
run's receipt folder, ``{{workspace}}`` the workspace root).

A run (``neyvia.workflow-run.v1``) is durable JSON under ``.neyvia/workflows/runs/<runId>.json`` with the full step
results beside it; every change is pushed on the bus as ``workflow.state`` so the chat shows it at once. A model
at capacity (``model_capacity.is_capacity``) does not fail a run: the step waits with a visible countdown and goes
again, until the shared capacity wait budget (``model_capacity.capacity_budget``, 4 h) is spent; then the run is held
as ``stopped`` at that step, so Resume continues it with every earlier result kept. Any other failure retries within the step's budget, then the run stops as ``failed`` with ``resumeFrom``;
``resume`` continues from that step with every completed result kept; ``stop`` ends the run before its next step.

Drafting asks gpt-6.1-sol (through the same bounded Codex judgement function Autopilot uses) with the live tool
catalogue and a strict schema; the draft is checked against the catalogue (unknown tools, invalid args, a step
without a check) and corrected once. Starter workflows in ``config/workflows`` are matched first.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from difflib import get_close_matches
from pathlib import Path
from typing import Any, Callable

from jsonschema import Draft202012Validator

from .chat_run_control import this_worker, worker_place
from .durability import atomic_write_json, file_transaction
from .state_recovery import in_order, read_quietly, read_saved, read_to_replace, use_wal
from .model_capacity import CapacityBudgetExhausted, attempt_record, capacity_wait, is_capacity, progress_text, wait_seconds, wait_until
from .plain_names import plain_name, same_text

log = logging.getLogger(__name__)
SCHEMA = "neyvia.workflow.v1"
GRANT_SCHEMA = "neyvia.workflow-grant.v1"
RUN_SCHEMA = "neyvia.workflow-run.v1"
REPO = Path(__file__).resolve().parents[2]
STARTERS = REPO / "config" / "workflows"
STEP_KINDS = ("tool", "procedure", "agent", "check")
CHECK_OPS = ("exists", "eq", "contains", "truthy", "gte", "file")
AGENT_APPS = ("neyvia", "codex", "claude-code", "opencode")
LIVE_STATES = frozenset({"queued", "running", "waiting_capacity"})
FINAL_STATES = frozenset({"completed", "failed", "stopped"})
RESULT_CHARS = 6000          # a step result kept inside the run document; the full result is beside it
RESTART_STOP = "Neyvia restarted while this routine was running"
AGENT_POLL_SECONDS = 2.0
AGENT_MAX_SECONDS = 4 * 3600
AGENT_CHAT_SECONDS = 60.0  # how long a step that goes on waits for its agent's chat to be free
TEMPLATE = re.compile(r"\{\{\s*([a-zA-Z_][\w.\-]*)\s*\}\}")
SLUG = re.compile(r"[^a-z0-9]+")
TEXT = {"type": "string"}
BOOL = {"type": "boolean"}
INPUTS = {"type": "object"}
_LOCK = threading.RLock()
_ACTIVE: dict[tuple[str, str], threading.Thread] = {}
_STOPS: set[tuple[str, str]] = set()
_BEGUN: set[str] = set()  # the data folders whose waiting routines this program has begun again or stopped, as it started

DEFINITIONS = [
    ("workflow.draft", "Draft a reusable workflow from a plain-words description of a multi-step job: steps are Neyvia tools, CL procedures and agent turns with inputs passed between them and a check per step. The draft is validated against the live tool catalogue and saved to the library when save is true. Nothing runs.",
     {"text": {"type": "string", "minLength": 3, "maxLength": 20000}, "sessionId": TEXT, "save": BOOL, "title": TEXT}, ["text"]),
    ("workflow.save", "Save a workflow document to the library (a new version when the id exists). Refuses an invalid workflow with the reasons.",
     {"workflow": {"type": "object"}}, ["workflow"]),
    ("workflow.list", "List the workflow library: starters and saved workflows with their versions and last run.", {"limit": {"type": "integer", "minimum": 1, "maximum": 200}}, []),
    ("workflow.get", "Read one workflow document by id (its current version) with its run history summary.", {"id": TEXT, "version": {"type": "integer", "minimum": 1}}, ["id"]),
    ("workflow.run", "Run a workflow (by id, or an inline document) with inputs; returns the durable run at once (wait=true waits for it). Each step runs with its check, capacity waits and retries; a failure stops the run where it can be resumed.",
     {"id": TEXT, "workflow": {"type": "object"}, "inputs": INPUTS, "sessionId": TEXT, "wait": BOOL, "requestId": TEXT, "maxSeconds": {"type": "integer", "minimum": 30, "maximum": 86400}}, []),
    ("workflow.runs", "List workflow runs (newest first), optionally for one workflow or one chat.", {"id": TEXT, "sessionId": TEXT, "limit": {"type": "integer", "minimum": 1, "maximum": 200}}, []),
    ("workflow.run_get", "Read one workflow run: every step's status, attempts, check, bounded result and receipt path.", {"runId": TEXT}, ["runId"]),
    ("workflow.stop", "Stop a running workflow before its next step (a waiting capacity retry ends at once).", {"runId": TEXT}, ["runId"]),
    ("workflow.resume", "Resume a failed or stopped workflow run from the step that did not complete; completed results are kept, nothing is replayed.", {"runId": TEXT, "wait": BOOL}, ["runId"]),
    ("workflow.schedule", "Schedule a saved workflow to run later (when: ISO timestamp with timezone, or afterSeconds). Reuse requestId for retries.",
     {"id": TEXT, "when": TEXT, "afterSeconds": {"type": "number", "minimum": 1}, "inputs": INPUTS, "requestId": TEXT, "sessionId": TEXT}, ["id", "requestId"]),
    ("workflow.nightshift", "Hand a saved workflow to work on its own (mode autonomous; night is retired: while the owner is away a waiting question is decided on the safe path with an evaluator's OK). Stores a dormant task; start explicitly on the board.",
     {"id": TEXT, "mode": {"type": "string", "enum": ["autonomous", "night"]}, "inputs": INPUTS, "folder": TEXT, "harness": TEXT, "model": TEXT, "effort": TEXT, "title": TEXT, "sessionId": TEXT}, ["id"]),
    ("workflow.evolve", "Let a saved workflow improve itself from its run history: propose a smaller version (unused read-only steps dropped, duplicate checks merged, retry budgets fitted), run it when apply is true, compare before/after (steps, tokens, time, the same checks passing) and let LAYA decide keep or hold. A kept candidate becomes the next version.",
     {"id": TEXT, "apply": BOOL, "inputs": INPUTS, "sessionId": TEXT}, ["id"]),
]
TOOLS = frozenset(row[0] for row in DEFINITIONS)
READS = frozenset({"workflow.list", "workflow.get", "workflow.runs", "workflow.run_get"})
WRITES = frozenset({"workflow.save", "workflow.schedule", "workflow.nightshift", "workflow.evolve"})
# Tools a drafted workflow may call. The catalogue the model sees is built from these names and the live registry.
DRAFT_TOOLS = (
    "neyvia.image.generate", "neyvia.image.edit", "neyvia.image.inpaint", "neyvia.image.variations", "neyvia.image.upscale",
    "neyvia.image.hillclimb", "neyvia.image.directions", "neyvia.image.assets", "neyvia.image.model3d", "neyvia.image.export", "neyvia.image.readiness",
    "neyvia.image.job", "neyvia.image.library",
    "neyvia.rea.inspect", "neyvia.rea.binary", "neyvia.rea.strings", "neyvia.rea.managed", "neyvia.rea.managed_calls",
    "neyvia.rea.javascript", "neyvia.rea.archive", "neyvia.rea.sqlite", "neyvia.rea.game", "neyvia.rea.hashlink", "neyvia.rea.compare",
    "neyvia.rea.security_scan", "neyvia.rea.vuln_lookup", "neyvia.rea.evidence", "neyvia.rea.evidence_export",
    "neyvia.rea.unknowns", "neyvia.rea.unknown_record", "neyvia.rea.providers",
    "neyvia.gamedev.mod_target", "neyvia.gamedev.mod_create", "neyvia.gamedev.mod_inspect", "neyvia.gamedev.mod_pack",
    "neyvia.gamedev.mod_verify", "neyvia.gamedev.mod_sandbox", "neyvia.gamedev.mod_run", "neyvia.gamedev.mod_film",
    "neyvia.attention.wait", "neyvia.attention.feed", "neyvia.mission.list",
    "neyvia.nightshift.repair", "neyvia.nightshift.create", "neyvia.nightshift.tasks", "neyvia.nightshift.task", "neyvia.nightshift.recap",
    "neyvia.rsi.observe", "neyvia.rsi.propose", "neyvia.rsi.status", "neyvia.nightshift.summary",
    # Read-only observers of the rest of the harness, so a routine can check a proof area, what is running, a parallel
    # run or a mission before it acts. Starting Parallel runs, browser tasks, desktop tasks and the Python kernel are
    # FULL_TOOLS (Full access only); publishing is never a routine step.
    "neyvia.verify.area", "neyvia.agents.overview", "neyvia.agents.deliveries", "neyvia.parallel.state", "neyvia.mission.timeline",
    "neyvia.research.answer", "neyvia.research.receipt",
    # The apps (Unity, Roblox, Security tools, Reverse engineering): what is on this PC, LAYA's verdict on it, and one
    # hidden Unity change, observed by re-reading the project's runs.
    "neyvia.gamedev.unity_status", "neyvia.gamedev.unity_change", "neyvia.gamedev.unity_judge", "neyvia.roblox.status",
    "neyvia.roblox.check", "neyvia.roblox.read", "neyvia.roblox.receipt", "neyvia.roblox.judge", "neyvia.security.status",
    "neyvia.security.judge", "neyvia.decompile.status", "neyvia.decompile.judge",
    # Craft apps (the user's own ArtCraft copies, linked through apps/craft): every write is observed by Neyvia's readers.
    *(f"neyvia.mod.{app}.{verb}" for app in ("filmcraft", "photocraft", "wordcraft", "pdfcraft", "vectorcraft", "lightcraft", "designcraft",
                                           "effectcraft", "gridcraft", "cadcraft", "deckcraft", "soundcraft", "figcraft")
      for verb in ("status", "info", "run", "convert", "verify", "judge")),
    # Each app's own verbs (grant_agent.craft_verbs), judged by LAYA with mod.<app>.judge.
    "neyvia.mod.wordcraft.compose", "neyvia.mod.wordcraft.revise", "neyvia.mod.deckcraft.slides", "neyvia.mod.designcraft.layout",
    "neyvia.mod.pdfcraft.pack", "neyvia.mod.vectorcraft.draw", "neyvia.mod.figcraft.components", "neyvia.mod.cadcraft.part",
    "neyvia.mod.gridcraft.table", "neyvia.mod.filmcraft.cut", "neyvia.mod.soundcraft.master", "neyvia.mod.effectcraft.title",
    "neyvia.mod.lightcraft.develop",
    "neyvia.mod.filmcraft.assemble", "neyvia.mod.filmcraft.export", "neyvia.mod.filmcraft.inspect", "neyvia.mod.filmcraft.frames",
    "neyvia.mod.photocraft.layered_edit", "neyvia.mod.craft.status",
    # Game art for mods (textures, icons, animated sprite sheets) and LAYA's video judging of trailers.
    "neyvia.mod.photocraft.texture", "neyvia.mod.vectorcraft.icon", "neyvia.mod.effectcraft.sprite", "neyvia.video.contracts", "neyvia.video.judge",
    "neyvia.notes.list", "neyvia.notes.read", "neyvia.files.list", "neyvia.files.read", "neyvia.files.stat",
    # Notes, PDF and dictation (plan 37 B5): "transcribe then note", "summarise this PDF daily". The two notes writers are
    # observed by re-reading the note (cl/workflow_effects.ROUTINE_OBSERVERS); the PDF reads act on the PDF the person
    # has open in Neyvia.
    "neyvia.notes.write", "neyvia.notes.pin", "neyvia.pdf.extract_text", "neyvia.pdf.search", "neyvia.dictation.transcribe",
    "neyvia.documents.list", "neyvia.memory.recall", "neyvia.memory.remember",
    # More of the harness's reads and receipts (plan 36 round 2): policy, recaps, missions, agent threads, native-app
    # sessions, a fetched page body, the kernel's status, chat history, waits and the browser/agent-view receipts.
    "neyvia.rsi.policy", "neyvia.mission.list", "neyvia.agents.thread", "neyvia.nativeapp.sessions", "web.body",
    "python.kernel.status", "history.recall", "history.zoom", "neyvia.gamedev.wait", "neyvia.agentview.frames",
    "neyvia.browser.wait", "neyvia.browser.receipt", "neyvia.autopilot.get", "neyvia.conductor.get", "neyvia.artifact.get",
    # Writers under the chat's own authority: marking a recap seen, messaging an agent thread.
    "neyvia.nightshift.recap_seen", "neyvia.agents.message",
    "neyvia.notify", "neyvia.attention.raise", "neyvia.time.now", "neyvia.verify", "neyvia.verify.status",
    "workspace.read", "workspace.search", "workspace.write", "runtime.environment",
)
JOB_TOOLS = frozenset({"neyvia.image.edit", "neyvia.image.inpaint", "neyvia.image.variations", "neyvia.image.hillclimb", "neyvia.image.directions",
                       "neyvia.image.assets", "neyvia.image.model3d"})
# Read-only tools whose results carry no effect: the evolver may drop such a step when nothing reads its result.
INFORMATIONAL = frozenset({"neyvia.attention.wait", "neyvia.attention.feed", "neyvia.image.readiness", "neyvia.image.library", "neyvia.image.job", "neyvia.rea.providers",
                           "neyvia.rea.evidence", "neyvia.rea.unknowns", "neyvia.nightshift.tasks", "neyvia.nightshift.recap",
                           "neyvia.rsi.observe", "neyvia.notes.list", "neyvia.files.list", "neyvia.files.stat", "neyvia.files.read",
                           "neyvia.notes.read", "neyvia.documents.list", "neyvia.memory.recall", "neyvia.time.now",
                           "neyvia.verify.status", "workspace.read", "workspace.search", "runtime.environment", "neyvia.research.receipt",
                           "neyvia.rsi.status", "neyvia.nightshift.summary", "neyvia.verify.area", "neyvia.agents.overview",
                           "neyvia.agents.deliveries", "neyvia.parallel.state", "neyvia.mission.timeline",
                           "neyvia.pdf.extract_text", "neyvia.pdf.search", "neyvia.dictation.transcribe", "neyvia.workflow.receipt",
                           "neyvia.rsi.policy", "neyvia.mission.list", "neyvia.agents.thread", "neyvia.nativeapp.sessions", "web.body",
                           "python.kernel.status", "history.recall", "history.zoom", "neyvia.gamedev.wait", "neyvia.agentview.frames",
                           "neyvia.browser.wait", "neyvia.browser.receipt", "neyvia.autopilot.get", "neyvia.conductor.get", "neyvia.artifact.get",
                           "neyvia.gamedev.unity_status", "neyvia.roblox.status", "neyvia.roblox.read", "neyvia.roblox.receipt",
                           "neyvia.security.status", "neyvia.decompile.status"})

# ---------------------------------------------------------------- authority (plan 36 B23)
# A routine has the same authority as the chat that runs it: a Read-only chat's routine runs reads only, a Workspace
# chat's routine may also write files, notes, memory and its own library, and only under Full access may a routine
# start Parallel runs, drive a browser task or a desktop (CUA) task, or run the Python kernel; each of those is observed
# after its effect (cl/workflow_effects.ROUTINE_OBSERVERS). Publishing is never a routine step: it stays the owner's
# click. Scheduled runs and Night Shift hand-offs keep the authority of the chat (or owner) that created them.
ACCESS = ("read-only", "workspace", "full-access")
ACCESS_LABELS = {"read-only": "Read-only", "workspace": "Workspace", "full-access": "Full access"}
FULL_TOOLS = ("neyvia.parallel.start", "neyvia.parallel.stop", "neyvia.browser.task.run", "neyvia.browser.action", "neyvia.cua.task.run", "python.kernel",
              "neyvia.roblox.studio_test", "neyvia.roblox.tune")  # run a place's scripts in a hidden Studio; change a place
NEVER_TOOLS = frozenset({"neyvia.artifact.publish"})
READ_TIER = frozenset({"neyvia.notify"})  # a toast for the owner: how a read-only routine reports what it found
# Every harness's permission vocabulary, mapped to Neyvia's three levels; anything unknown counts as Read-only.
HARNESS_ACCESS = {"read-only": "read-only", "plan": "read-only", "ask": "read-only", "manual": "read-only", "default": "read-only",
                  "dontAsk": "read-only", "workspace": "workspace", "workspace-write": "workspace", "auto": "workspace",
                  "acceptEdits": "workspace", "full-access": "full-access", "full": "full-access", "bypassPermissions": "full-access",
                  "danger-full-access": "full-access"}
_CALLER: ContextVar[dict | None] = ContextVar("neyvia_workflow_caller", default=None)
# The permission mode of the chat whose tool call this is, set by its gateway (never read from arguments), or the access
# of the routine whose step it is.
CALLING_ACCESS: ContextVar[str | None] = ContextVar("neyvia_workflow_calling_access", default=None)
# That chat itself, as this PC knows it (never read from arguments); "" when it does not.
CALLING_CHAT: ContextVar[str] = ContextVar("neyvia_workflow_calling_chat", default="")
# The running step's own access check, for a tool of that step which runs other tools (manual_call).
_NESTED: ContextVar[Callable[[str, dict], None] | None] = ContextVar("neyvia_workflow_nested", default=None)
_MUTABILITY: dict[str, str] = {}


class StepRefused(RuntimeError):
    """A step that must not be retried: its access is refused, or its effect may have happened but was not observed."""


class StepCutOff(RuntimeError):
    """A step whose agent was stopped, or whose program ended, before it was done. What it did is not known, so nothing goes on
    by itself: the person looks, and lets the routine go on. ``person``: they stopped that agent themselves."""

    def __init__(self, message: str, *, person: bool = False):
        super().__init__(message)
        self.person = person


# ---------------------------------------------------------------- storage

def storage(service) -> Path:
    folder = service.bus.root / ".neyvia" / "workflows"
    (folder / "library").mkdir(parents=True, exist_ok=True)
    (folder / "runs").mkdir(parents=True, exist_ok=True)
    (folder / "candidates").mkdir(parents=True, exist_ok=True)
    return folder


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _letters(value: str) -> str:
    return SLUG.sub("-", str(value or "").strip().lower()).strip("-")


def _slug(value: str, fallback: str = "workflow", limit: int = 64) -> str:
    return plain_name(value, lambda text: _letters(text)[:limit], fallback=fallback, limit=limit)


def routine_id(service, identity: str, title: str = "") -> str:
    """The id this routine is kept under. A name that is not in plain letters used to lose them ("workflow" for a Chinese
    title), so a routine saved then is still found under that id, by its own title."""
    new, old = _slug(identity), _letters(identity)[:64] or "workflow"
    if new != old and not _library_path(service, new).exists():
        kept = _read(_library_path(service, old))
        if isinstance(kept, dict) and same_text(kept.get("title")) in {same_text(identity), same_text(title or identity)}:
            return old
    return new


def _read(path: Path, default=None):
    for attempt in range(6):  # a reader that meets an atomic replace on Windows gets a sharing violation for a moment
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            if not path.exists() or attempt == 5:
                return default
            time.sleep(0.02 * (attempt + 1))
    return default


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


# ---------------------------------------------------------------- workflow documents

def _step_schema() -> dict:
    return {"type": "object", "required": ["id", "kind", "title"], "additionalProperties": False,
            "properties": {"id": {"type": "string", "pattern": r"^[a-z][a-z0-9_-]{0,39}$"}, "title": {"type": "string", "minLength": 1, "maxLength": 200},
                           "kind": {"type": "string", "enum": list(STEP_KINDS)}, "tool": TEXT, "args": {"type": "object"},
                           "manual": TEXT, "chapter": TEXT, "procedure": TEXT, "inputs": {"type": "object"},
                           "app": {"type": "string", "enum": list(AGENT_APPS)}, "folder": TEXT, "prompt": TEXT, "model": TEXT,
                           "permissionMode": TEXT, "path": TEXT,
                           "check": {"type": "object", "required": ["op"], "properties": {"op": {"type": "string", "enum": list(CHECK_OPS)}, "path": TEXT, "value": {}},
                                     "additionalProperties": False},
                           "retry": {"type": "object", "properties": {"max": {"type": "integer", "minimum": 0, "maximum": 10}}, "additionalProperties": False},
                           "save": {"type": "string", "pattern": r"^[a-zA-Z][\w-]{0,39}$"}, "optional": BOOL, "why": TEXT}}


WORKFLOW_SCHEMA = {"type": "object", "required": ["id", "title", "steps"], "additionalProperties": True,
                   "properties": {"schema": TEXT, "id": {"type": "string", "pattern": r"^[a-z][a-z0-9-]{0,63}$"}, "title": {"type": "string", "minLength": 1, "maxLength": 160},
                                  "description": {"type": "string", "maxLength": 4000}, "version": {"type": "integer", "minimum": 1},
                                  "inputs": {"type": "object", "additionalProperties": {"type": "object", "properties": {
                                      "type": {"type": "string", "enum": ["string", "number", "integer", "boolean", "object", "array"]},
                                      "description": TEXT, "default": {}, "required": BOOL}, "additionalProperties": False}},
                                  "steps": {"type": "array", "minItems": 1, "maxItems": 40, "items": _step_schema()},
                                  "outputs": {"type": "object", "additionalProperties": TEXT},
                                  "tags": {"type": "array", "items": TEXT}, "triggers": {"type": "array", "items": TEXT},
                                  "source": TEXT, "history": {"type": "object"}, "createdAt": TEXT, "updatedAt": TEXT}}


def _tool_schemas(registry) -> dict[str, dict]:
    """Tool name -> input schema, from the live registry and the workspace tool definitions."""
    schemas = {name: (getattr(spec, "input_schema", None) or {}) for name, spec in (getattr(registry, "_specs", {}) or {}).items()}
    try:
        from .neyvia_workspace_tools import tool_specs
        from .native_tools import NativeToolSpec
        for spec in tool_specs(NativeToolSpec):
            schemas.setdefault(spec.name, spec.input_schema or {})
    except Exception:  # noqa: BLE001 - a half-loaded registry still lets a workflow with known tools validate
        pass
    return schemas


ALLOWED_PREFIXES = ("workspace.", "neyvia.workspace.", "neyvia.manual.", "neyvia.workflow.check", "neyvia.workflow.record", "neyvia.workflow.details",
                    "neyvia.workflow.receipt")
NATIVE_PREFIXES = ("neyvia.", "workspace.", "runtime.", "python.", "web.", "history.")  # tool names a document may write without the neyvia. prefix


def _never(tool: str) -> bool:
    return tool in NEVER_TOOLS or tool.endswith(".publish") or _asks_person(tool)


def _asks_person(tool: str) -> bool:
    """What a chat may not do on its own even with Full access (installs, sign-ins, sending, commits ...). A routine does not
    either, except for the few its own catalogue names."""
    from .native_access import FULL_ACCESS_DENIED
    return tool in FULL_ACCESS_DENIED and tool not in DRAFT_TOOLS and tool not in FULL_TOOLS


def _never_reason(tool: str) -> str:
    return "a chat asks the person for it each time" if _asks_person(tool) else "publishing stays the owner's own click"


def _allowed_tool(tool: str) -> bool:
    """A workflow's own catalogue: the drafting catalogue, the Full-access tools and workspace and manual natives; never
    terminal or shell tools, never publishing. Whether this run may call it is the access check (tool_access)."""
    name = tool if tool.startswith(NATIVE_PREFIXES) else "neyvia." + tool
    if _never(name) or _never(tool):
        return False
    return (name in DRAFT_TOOLS or tool in DRAFT_TOOLS or name in FULL_TOOLS or tool in FULL_TOOLS
            or name.startswith(ALLOWED_PREFIXES) or tool.startswith(ALLOWED_PREFIXES))


def _mutability(tool: str, registry=None) -> str:
    """The registered mutability class of a tool (read, none, artifact_write, external_action ...), cached by name."""
    if tool not in _MUTABILITY:
        specs = dict(getattr(registry, "_specs", {}) or {})
        if tool not in specs:
            try:
                from .native_tools import NativeToolSpec
                from .neyvia_workspace_tools import tool_specs
                specs.update({spec.name: spec for spec in tool_specs(NativeToolSpec)})
            except Exception:  # noqa: BLE001 - an unknown class is classified as a writer below
                pass
        for name, spec in specs.items():
            _MUTABILITY.setdefault(name, str(getattr(spec, "mutability_class", "") or ""))
    return _MUTABILITY.get(tool, "")


def tool_access(tool: str, args: dict | None = None, registry=None) -> str:
    """The access a routine needs to call this tool: read-only, workspace, full-access, or never.

    A procedure reaches tools outside the routine's own catalogue. Those need what a chat needs to call them itself: a tool
    that changes something and is not a Workspace grant needs Full access (starting a program, a helper, an install ...)."""
    whole = not tool.startswith(NATIVE_PREFIXES) and tool in (getattr(registry, "_specs", None) or {})  # host.launch, lab.status
    if not tool.startswith(NATIVE_PREFIXES) and not whole:
        tool = "neyvia." + tool
    if _never(tool):
        return "never"
    if tool in FULL_TOOLS:
        return "full-access"
    from .native_access import FULL_ACCESS_MUTATION_TOOLS, WORKSPACE_MUTATION_TOOLS
    if tool in FULL_ACCESS_MUTATION_TOOLS and tool not in WORKSPACE_MUTATION_TOOLS:
        return "full-access"  # the same tools a chat needs Full access for (image generation, running routines ...)
    if tool in INFORMATIONAL or tool in READ_TIER:
        return "read-only"
    if tool in WORKSPACE_MUTATION_TOOLS:
        return "workspace"
    try:  # the CL host's own audited read/write split for this tool and these arguments
        from .cl.frontier_effects import readonly
        observed = readonly(tool, dict(args or {}))
    except Exception:  # noqa: BLE001
        observed = None
    mutability = _mutability(tool, registry)
    if observed or (observed is None and mutability == "read"):
        return "workspace" if whole else "read-only"  # these reads have always needed Workspace access in a routine
    return "workspace" if mutability in {"read", "none"} or _allowed_tool(tool) else "full-access"


def access_problems(workflow: dict, access: str, registry=None, service=None) -> list[str]:
    """Every step this access level may not run, in plain words (an agent step's own permission counts too)."""
    problems = []
    for index, step in enumerate(workflow.get("steps") or []):
        label = f"step {index + 1} ({step.get('id')})"
        if step.get("kind") == "tool" and step.get("tool"):
            args = step.get("args") or {}
            problems.extend(_access_problem(label, step["tool"], args, access, registry))
            if step["tool"].removeprefix("neyvia.") == "manual.run" and service is not None:
                named = {"manual": args.get("id"), "chapter": args.get("chapter"), "procedure": args.get("procedure")}
                for tool in _procedure_tools(service, named):
                    problems.extend(_access_problem(f"{label} via {named['manual']}/{named['procedure']}", tool, {}, access, registry))
        elif step.get("kind") == "agent":
            wanted = HARNESS_ACCESS.get(str(step.get("permissionMode") or "read-only"))
            if wanted is None:
                problems.append(f"{label}: its agent asks for an unknown permission {step.get('permissionMode')!r}")
            elif ACCESS.index(wanted) > ACCESS.index(access):
                problems.append(f"{label}: its {step.get('app')} agent asks for {needs(wanted)}")
        elif step.get("kind") == "procedure" and service is not None:
            for tool in _procedure_tools(service, step):
                problems.extend(_access_problem(f"{label} via {step.get('manual')}/{step.get('procedure')}", tool, {}, access, registry))
    return problems


def _access_problem(label: str, tool: str, args: dict, access: str, registry=None, folder: str = "") -> list[str]:
    """Why this access may not make this call, or []. ``folder`` is the run's own receipt folder, which its steps may write."""
    needed = tool_access(tool, args, registry)
    if needed == "never":
        return [f"{label}: {tool} is never run by a routine; {_never_reason(tool)}"]
    if ACCESS.index(needed) > ACCESS.index(access):
        return [f"{label}: {tool} needs {needs(needed)}"]
    from .native_access import inner_call
    if inner := inner_call(tool, args):  # an observation reads with another tool: that one is judged as well
        if problems := _access_problem(label, *inner, access, registry, folder):
            return problems
    if access != "full-access":  # the inputs of a granted tool that a chat below Full access is refused too
        from .native_access import argument_refusal, control_path_refusal, page_and_picture_refusal, project_addon_refusal
        root = getattr(_serving(registry, tool, args), "root", None)
        refused = argument_refusal(tool, args)
        if not refused and root is not None:
            refused = project_addon_refusal(getattr(getattr(registry, "service", None), "root", root), tool) or page_and_picture_refusal(
                root, tool, args, folders=(folder,) if folder else ())
        if not refused and root is not None and not _in_folder(root, args.get("path"), folder):
            refused = control_path_refusal(root, tool, args)
        if refused:
            return [f"{label}: {tool} did not run. {refused.rstrip('.')}"]
    return []


def _serving(registry, tool: str, args: dict | None):
    """The registry that answers this call of a routine that works in a chat's folder: that folder's own (a manuals
    .folder_registry), or the service's for a file the run keeps in Neyvia's data folder: anything in its receipt folder,
    and reading what an earlier step made there."""
    service = getattr(registry, "service", None)
    path = (args or {}).get("path")
    if service is None or not tool.startswith("workspace.") or not isinstance(path, str) or not Path(path.strip()).expanduser().is_absolute():
        return registry
    from .native_access import _in_folder as inside
    if inside(registry.root, path) is None and (found := inside(service.root, path)) is not None:
        runs = Path(service.root) / ".neyvia" / "workflows" / "runs"
        if tool in {"workspace.read", "workspace.search"} or found.is_relative_to(runs):
            return service
    return registry


def _in_folder(root, path, folder: str) -> bool:
    if not folder or not isinstance(path, str) or not path.strip():
        return False
    return (Path(root) / Path(path.strip()).expanduser()).resolve().is_relative_to(Path(folder).resolve())


def needs(level: str) -> str:
    """How a refusal names an access level: "Full access", "Workspace access"."""
    return "Full access" if level == "full-access" else f"{ACCESS_LABELS[level]} access"


def _procedure_tools(service, step: dict) -> list[str]:
    """The tools a procedure step's actions call, from its manual (empty when the manual cannot be read)."""
    try:
        from . import neyvia_manuals as manuals
        _, _, data = manuals.get_manual(step["manual"], service.bus.root / ".neyvia")
        found = []
        for chapter_id, chapter in data.get("chapters", {}).items():
            if step.get("chapter") and chapter_id != step["chapter"]:
                continue
            procedure = (chapter.get("procedures") or {}).get(step["procedure"])
            for row in (procedure or {}).get("steps", []):
                if "action" in row:
                    found.append(chapter["actions"][row["action"]]["tool"])
        return sorted(set(found))
    except Exception:  # noqa: BLE001 - the step-time guard still refuses each call
        return []


def refusal(problems: list[str], authority: dict) -> str:
    """One plain refusal naming the access the routine has, where it came from, and what each step needs."""
    access = authority.get("access") or "read-only"
    needed = max((level for level in ACCESS[1:] if any(needs(level) in p for p in problems)), key=ACCESS.index, default=None)
    how = {"chat": f"Switch the chat to {ACCESS_LABELS[needed]} in the composer and run it again." if needed else "",
           "caller": f"Run it from a chat that has {needs(needed)}." if needed else "",
           "schedule": "A scheduled run keeps the access of the chat that scheduled it; schedule it again from a chat with that access.",
           "nightshift": "A Night Shift hand-off keeps the access of the chat that handed it over; hand it over again from a chat with that access."}.get(authority.get("via") or authority.get("by"), "")
    text = (f"This routine has {ACCESS_LABELS[access]} access ({authority.get('reason') or 'its chat'}), so it cannot run: "
            + "; ".join(problems[:8]) + ".")
    return (text + " " + how).strip()


def validate_workflow(workflow: dict, registry=None, *, access: str | None = None, service=None) -> list[str]:
    """Every reason a document cannot run, in plain words; an empty list means it is sound. With an access level, also
    every step that level may not run."""
    problems = []
    if isinstance(workflow, dict) and isinstance(workflow.get("steps"), list):
        workflow = normalize_workflow(workflow)
    # A field no step has was ignored, so a step with its inputs under a wrong name ran without them and passed.
    allowed = _step_schema()["properties"]
    for index, step in enumerate(workflow.get("steps") or [] if isinstance(workflow, dict) else []):
        for key in (key for key in step if key not in allowed) if isinstance(step, dict) else ():
            near = get_close_matches(key, allowed, n=1, cutoff=0.6)
            problems.append(f"step {index + 1} ({step.get('id')}): a step has no field {key}"
                            + (f"; did you mean {near[0]}?" if near else "; its fields are " + ", ".join(allowed)))
    if problems:
        return problems
    for error in sorted(Draft202012Validator(WORKFLOW_SCHEMA).iter_errors(workflow), key=lambda e: list(e.path)):
        where = "/".join(str(p) for p in error.path) or "workflow"
        problems.append(f"{where}: {error.message[:160]}")
    if problems:
        return problems
    schemas = _tool_schemas(registry) if registry is not None else None
    known = set(schemas) if schemas is not None else None
    seen, saves = set(), {}
    for index, step in enumerate(workflow["steps"]):
        label = f"step {index + 1} ({step['id']})"
        if step["id"] in seen:
            problems.append(f"{label}: duplicate step id")
        seen.add(step["id"])
        kind = step["kind"]
        if kind == "tool":
            tool = str(step.get("tool") or "")
            if not tool:
                problems.append(f"{label}: a tool step names its tool")
            elif _never(tool):
                problems.append(f"{label}: {tool} is never run by a routine; {_never_reason(tool)}")
            elif known is not None and tool not in known and ("neyvia." + tool) not in known:
                problems.append(f"{label}: unknown tool {tool}")
            elif not _allowed_tool(tool):
                problems.append(f"{label}: {tool} is not a workflow tool (workflows run the drafting catalogue, workspace.* and manual.* only)")
            if tool == "neyvia.browser.task.run" and not (isinstance(step.get("args"), dict) and step["args"].get("checks")):
                problems.append(f"{label}: a browser task in a routine names the checks its page must pass (args.checks), so its effect can be observed")
            if "args" in step and not isinstance(step["args"], dict):
                problems.append(f"{label}: args must be an object")
            elif schemas is not None and tool in schemas:
                schema = schemas[tool] or {}
                args = step.get("args") or {}
                missing = [key for key in (schema.get("required") or []) if key not in args]
                unknown = [key for key in args if schema.get("properties") and key not in schema["properties"] and schema.get("additionalProperties") is False]
                if missing:
                    problems.append(f"{label}: {tool} needs args " + ", ".join(missing))
                if unknown:
                    problems.append(f"{label}: {tool} has no args " + ", ".join(unknown))
        elif kind == "procedure":
            if not step.get("manual") or not step.get("procedure"):
                problems.append(f"{label}: a procedure step names its manual and procedure")
        elif kind == "agent":
            if step.get("app") not in AGENT_APPS or not str(step.get("prompt") or "").strip():
                problems.append(f"{label}: an agent step names its app ({', '.join(AGENT_APPS)}) and a prompt")
        elif kind == "check":
            if not step.get("path"):
                problems.append(f"{label}: a check step names the path it reads (results.<name>.<field>)")
        check = step.get("check")
        if not isinstance(check, dict):
            problems.append(f"{label}: every step carries a check")
        elif check["op"] in {"eq", "contains", "gte"} and "value" not in check:
            problems.append(f"{label}: check {check['op']} needs a value")
        name = step.get("save") or step["id"]
        saves[name] = index
        for reference in _references(step):
            if reference.startswith("results."):
                target = reference.split(".")[1]
                if target not in saves or saves[target] >= index:
                    problems.append(f"{label}: reads {{{{{reference}}}}} before any earlier step saves {target}")
            elif reference.startswith("inputs."):
                if reference.split(".")[1] not in (workflow.get("inputs") or {}):
                    problems.append(f"{label}: reads input {reference.split('.')[1]} that the workflow does not declare")
    for name, template in (workflow.get("outputs") or {}).items():
        for reference in TEMPLATE.findall(template):
            if reference.startswith("results.") and reference.split(".")[1] not in saves:
                problems.append(f"output {name}: reads {{{{{reference}}}}} that no step saves")
    if access is not None and not problems:
        problems.extend(access_problems(workflow, access, registry, service))
    return problems


def _references(value) -> list[str]:
    found = []
    if isinstance(value, str):
        found.extend(TEMPLATE.findall(value))
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_references(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_references(item))
    return found


def normalize_workflow(workflow: dict, service=None) -> dict:
    """Fill the defaults a hand- or model-written document may leave out. With ``service``, it gets the id it is kept under."""
    document = deepcopy(workflow)
    document.setdefault("schema", SCHEMA)
    named = document.get("id") or document.get("title") or "workflow"
    document["id"] = routine_id(service, named, document.get("title") or "") if service is not None else _slug(named)
    document.setdefault("version", 1)
    document.setdefault("description", "")
    document.setdefault("inputs", {})
    document.setdefault("outputs", {})
    document.setdefault("tags", [])
    for index, step in enumerate(document.get("steps") or []):
        if "arguments" in step and "args" not in step:
            step["args"] = step.pop("arguments")  # the name every tool call uses
        step.setdefault("id", f"step-{index + 1}")
        step["id"] = _slug(step["id"], "step", 40)
        step.setdefault("title", step["id"])
        if step.get("kind") == "tool" and isinstance(step.get("tool"), str) and step["tool"] and not step["tool"].startswith(NATIVE_PREFIXES):
            step["tool"] = "neyvia." + step["tool"]
        step.setdefault("retry", {"max": 1})
        if "check" not in step:
            step["check"] = {"op": "truthy", "path": "ok"} if step.get("kind") in {"tool", "procedure"} else {"op": "eq", "path": "state", "value": "completed"} if step.get("kind") == "agent" else {"op": "exists", "path": "value"}
    return document


# ---------------------------------------------------------------- library

def _library_path(service, identity: str, version: int | None = None) -> Path:
    folder = storage(service) / "library"
    return folder / (f"{identity}.v{version}.json" if version else f"{identity}.json")


_DELETED_DAMAGED = "The list of routines you deleted could not be read, so the ones that come with Neyvia are back. Delete them again."


def _routine_damaged(identity: str) -> str:
    return f"The saved routine {identity} could not be read, so a new one takes its place."


def seed_starters(service) -> list[str]:
    """Copy the repository's starter workflows into the library once; a person's own edits are never overwritten."""
    seeded = []
    if not STARTERS.is_dir():
        return seeded
    deleted = deleted_workflows(service)
    for path in sorted(STARTERS.glob("*.json")):
        starter = _read(path)
        if not isinstance(starter, dict) or not starter.get("id") or starter["id"] in deleted:
            continue
        target = _library_path(service, starter["id"])
        try:
            current = read_to_replace(target, service.bus.root, _routine_damaged(starter["id"]))
        except OSError:  # it may hold the person's own edit
            continue
        if current and (current.get("source") != "starter" or current.get("starterSha256") == _digest(starter)):
            continue
        document = normalize_workflow(starter)
        document.update(source="starter", starterSha256=_digest(starter), updatedAt=_now())
        document.setdefault("createdAt", document["updatedAt"])
        if current and current.get("source") == "starter":
            document["version"] = int(current.get("version", 1)) + 1
            atomic_write_json(_library_path(service, starter["id"], current.get("version", 1)), current)
        atomic_write_json(target, document)
        if current:
            _keep_steps(service, document, current, _set_for_later(service, starter["id"]), person=True)
        seeded.append(starter["id"])
    return seeded


def save_workflow(service, workflow: dict, *, registry=None, source: str | None = None) -> dict:
    document = normalize_workflow(workflow, service)
    problems = validate_workflow(document, registry)
    if problems:
        raise ValueError("The workflow cannot be saved: " + "; ".join(problems[:6]))
    calling, waiting = CALLING_ACCESS.get(), _waiting_access(service, document["id"])
    if calling in ACCESS and waiting and ACCESS.index(waiting) > ACCESS.index(calling):
        # The run set for later keeps its access, and its own steps too (_keep_steps); it is said here and not at 3 a.m.
        beyond = access_problems(document, calling, registry if registry is not None else _dispatcher(service).registry, service)
        if beyond:
            raise PermissionError(f"This routine was set to run later with {needs(waiting)}, and this chat has {needs(calling)}, so it cannot give "
                                  "the routine these steps: " + "; ".join(beyond[:6]) + ". Nothing was changed. Save them under another name, or ask the "
                                  "person to make the change.")
    target, before = _library_path(service, document["id"]), _record_name(document)
    if document.get("createdAt") and not target.exists():  # a copy under another name goes on with the files of the one it was made from
        copied = [row for path in target.parent.glob("*.json") if ".v" not in path.name and (row := _read(path, {}) or {}).get("createdAt") == document["createdAt"]]
        if len(copied) > 1:  # two that were saved in the same moment
            copied = [row for row in copied if row.get("steps") == document["steps"]]
        before = _record_name(copied[0]) if len(copied) == 1 else before
    document.pop("filesFrom", None)
    later = _set_for_later(service, document["id"])
    with _LOCK:
        current = read_to_replace(target, service.bus.root, _routine_damaged(document["id"]))
        if current:
            document["version"] = int(current.get("version", 1)) + 1
            document["createdAt"] = current.get("createdAt") or _now()
            atomic_write_json(_library_path(service, document["id"], current.get("version", 1)), current)
        else:
            document["version"] = 1
            document["createdAt"] = _now()
        # The names under which the routine that is saved here, or copied from another one, noted the files it wrote.
        files = [name for name in dict.fromkeys([*((current or {}).get("filesFrom") or []), before]) if name != _record_name(document)]
        if files:
            document["filesFrom"] = files[-20:]
        document["updatedAt"] = _now()
        if source:
            document["source"] = source
        elif current and current.get("source") == "starter":
            document["source"] = "saved"  # the person's edit; a later repository starter must not overwrite it
            document["starter"] = current.get("starter") or current["id"]
        document.setdefault("source", "saved")
        person = (_CALLER.get() or {}).get("by") != "agent"
        if not person:  # before others can read the new steps
            _keep_steps(service, document, current, later, person=False)
        atomic_write_json(target, document)
        if person:
            _keep_steps(service, document, current, later, person=True, seen=source is None)
        deleted = read_saved(_deleted_path(service), service.bus.root, _DELETED_DAMAGED) or {}
        if deleted.pop(document["id"], None) is not None:
            atomic_write_json(_deleted_path(service), deleted)
    return document


def _deleted_path(service) -> Path:
    return storage(service) / "library-deleted.json"


def deleted_workflows(service) -> dict:
    return read_quietly(_deleted_path(service), service.bus.root, _DELETED_DAMAGED) or {}


def _waiting_by_routine(service) -> dict[str, list[dict]]:
    """The scheduled runs that have not started, the next one first, for each routine that has any."""
    from .follow_ups import waiting
    found: dict[str, list[dict]] = {}
    for row in sorted(waiting(service.bus).values(), key=lambda row: float(row.get("due") or 0)):
        found.setdefault((row.get("scope") or {}).get("workflow") or "", []).append(row)
    return found


def _waiting_schedules(service, identity: str) -> list[dict]:
    return _waiting_by_routine(service).get(identity, [])


def _set_for_later(service, identity: str) -> list[dict]:
    """The grants of this routine's runs that have not started: a schedule or a Night Shift hand-off."""
    found = []
    for row in _waiting_schedules(service, identity):
        request_id, scope = "schedule-" + str(row["id"]), row.get("scope") or {}
        found.append(_grant(service, request_id) or {  # one set before its grant was kept: what its row says
            "schema": GRANT_SCHEMA, "requestId": request_id, "workflowId": identity, "inputs": scope.get("inputs") or {}, "authority": scope.get("authority")})
    for path in (storage(service) / "grants").glob("*.json"):
        grant = _read(path, {})
        if grant.get("workflowId") == identity and str(grant.get("requestId") or "").startswith("nightshift-") \
                and not _run_path(service, path.stem).is_file():  # a grant is named after the run it is for
            found.append(grant)
    return found


def _waiting_access(service, identity: str) -> str | None:
    """The highest access already given to a run of this routine that has not started."""
    given = [(grant.get("authority") or {}).get("access") or ("full-access" if grant["requestId"].startswith("schedule-") else None)
             for grant in _set_for_later(service, identity)]
    return max((access for access in given if access in ACCESS), key=ACCESS.index, default=None)


def _same_steps(one: dict | None, other: dict | None) -> bool:
    return all((one or {}).get(key) == (other or {}).get(key) for key in ("inputs", "steps", "outputs"))


def _keep_steps(service, document: dict, current: dict | None, later: list[dict], *, person: bool, seen: bool = True) -> None:
    """The routine is saved again while runs of it wait. A run set for later has the steps it was set with; only a change the
    person makes reaches it. ``seen`` false: a model wrote this version for them, so it only takes the place of the steps it
    was made from. So does a save that changes nothing: their Schedule, Put on the list and Improve save the steps on the card
    first, and an agent may have written those. One set before its steps were kept has those that were saved until now."""
    seen = seen and not _same_steps(document, current)
    for grant in later:
        kept = grant.get("workflow")
        if person and (seen or not kept or _same_steps(kept, current)):
            kept = document
        elif kept or not current:
            continue
        else:
            kept = current
        row = {**grant, "workflow": kept}
        if "inputs" in grant:
            try:
                row["inputsSha256"] = _digest(input_values(normalize_workflow(kept), grant["inputs"]))
            except ValueError:  # the new version needs an input this run does not have: the run says so
                pass
        atomic_write_json(_grant_path(service, grant["requestId"]), row)


def delete_workflow(service, identity: str) -> dict:
    """The owner's Delete in Saved routines: the routine leaves the library (every version), its pending scheduled runs
    are cancelled, and a starter stays deleted. Nothing is destroyed: the files move to library-trash and past runs
    keep their records. Saving a routine with the same id later brings it back."""
    identity = routine_id(service, identity)
    library = storage(service) / "library"
    target = _library_path(service, identity)
    with _LOCK:
        document = _read(target)
        if not isinstance(document, dict):
            raise ValueError(f"There is no saved routine called {identity}")
        trash = storage(service) / "library-trash" / f"{identity}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
        trash.mkdir(parents=True, exist_ok=True)
        for path in [target, *sorted(library.glob(f"{identity}.v*.json"))]:
            path.replace(trash / path.name)
        deleted = read_saved(_deleted_path(service), service.bus.root, _DELETED_DAMAGED) or {}
        deleted[identity] = {"deletedAt": _now(), "title": document.get("title") or identity, "source": document.get("source", "saved"),
                             "trash": str(trash)}
        atomic_write_json(_deleted_path(service), deleted)
    later, cancelled = _set_for_later(service, identity), []
    for row in _waiting_schedules(service, identity):
        service.schedule("schedule.cancel", {"id": row["id"]})
        cancelled.append(str(row["id"]))
    for grant in later:  # a routine saved under this name later is another one
        _grant_path(service, grant["requestId"]).unlink(missing_ok=True)
    return {"ok": True, "deleted": identity, "title": document.get("title") or identity, "cancelledSchedules": cancelled,
            "kept": "Past runs keep their records; the saved file is in the routine trash folder."}


def load_workflow(service, identity: str, version: int | None = None) -> dict:
    seed_starters(service)
    kept = routine_id(service, identity)
    document = _read(_library_path(service, kept, version))
    if not document and version is not None:
        current = _read(_library_path(service, kept))
        if current and int(current.get("version") or 0) == int(version):
            document = current
    if not document:
        raise ValueError(f"Unknown workflow: {identity}")
    if "needsPaul" in document:  # the key of routines saved before 15 Dec
        document["needsPerson"] = document.pop("needsPaul")
    return document


def list_workflows(service, limit: int = 200) -> list[dict]:
    seed_starters(service)
    rows = []
    ran: dict[str, list[dict]] = {}  # each routine's runs, newest first
    for run in _run_rows(service):
        if run["status"] in LIVE_STATES:
            run = _settled(service, _read(storage(service) / "runs" / run["file"]) or run)
        ran.setdefault(run["workflowId"], []).append(run)
    planned = _waiting_by_routine(service)
    for path in sorted((storage(service) / "library").glob("*.json")):
        if ".v" in path.stem:
            continue
        document = _read(path)
        if not isinstance(document, dict):
            continue
        mine = ran.get(document["id"], [])
        rows.append({"id": document["id"], "title": document.get("title"), "description": document.get("description", ""),
                     "version": document.get("version", 1), "source": document.get("source", "saved"), "tags": document.get("tags", []),
                     "steps": len(document.get("steps") or []), "inputs": document.get("inputs") or {},
                     "updatedAt": document.get("updatedAt"), "runs": len(mine),
                     "scheduled": [{"id": str(row["id"]), "due": row.get("due"), "when": row.get("when")} for row in planned.get(document["id"], [])],
                     "lastRun": {key: mine[0].get(key) for key in ("runId", "status", "startedAt", "endedAt", "totals")} if mine else None})
    rows.sort(key=lambda row: (row["source"] != "starter", row["title"] or ""))
    return rows[:limit]


# ---------------------------------------------------------------- runs

RUN_ID = re.compile(r"[0-9a-f]{32}")


def _run_path(service, run_id: str) -> Path:
    if not RUN_ID.fullmatch(str(run_id)):  # run ids are generated hex; anything else would be a path, not a run
        raise ValueError("Unknown workflow run")
    return storage(service) / "runs" / (run_id + ".json")


def load_run(service, run_id: str) -> dict:
    run = _read(_run_path(service, str(run_id)))
    if not run:
        raise ValueError("Unknown workflow run")
    return run


@contextmanager
def _held(service, run_id: str):
    """The run's file is this thread's for a moment: another program of this PC (an agent's own tools, the service) may work
    on the run or stop it, and a change that loads, marks and saves in here never loses what the other one saved."""
    with _LOCK, file_transaction(_run_path(service, run_id)):
        yield


def save_run(service, run: dict, *, again: bool = False) -> None:
    """Save the run. A Stop that is in the file stays there until the run is completed, whatever the program at work still
    had in its hand; only ``again`` (the person's Resume) ends it."""
    run["updatedAt"] = _now()
    run["totals"] = _totals(run)
    with _held(service, run["runId"]):
        path = _run_path(service, run["runId"])
        if not again and run["status"] != "completed" and (_read(path) or {}).get("stopRequested"):
            run["stopRequested"] = True
        atomic_write_json(path, run)
    try:
        service.bus.emit("workflow.state", {"run": event_run(run)})
        from .neyvia_notify import raise_attention, route
        raise_attention(service.bus.root, "workflow", "workflow:" + run["runId"], run["status"],
                        run.get("workflowTitle") or "Workflow", run.get("error") or (str(run["totals"]["completed"]) + " steps completed"),
                        route("workflow", workflowRunId=run["runId"], chatSessionId=run.get("sessionId") or ""))
    except Exception:  # noqa: BLE001 - a bus hiccup must not end a run; the file is the truth and polls read it
        pass


EVENT_RESULT_CHARS = 400      # of a finished step's result while the run goes on; the window reads the run itself meanwhile
EVENT_OUTPUT_CHARS = 100_000  # of one output in the last event of a run


def _cut(value, chars: int, receipt=None):
    encoded = json.dumps(value, ensure_ascii=False, default=str)
    return value if len(encoded) <= chars else {"truncated": True, "chars": len(encoded), "head": encoded[:chars], "receiptPath": receipt}


def event_run(run: dict) -> dict:
    """What a window needs of a run that changed; the run file keeps the rest. A run is saved at least twice a step, so an
    event with every result so far made one run of eight steps 13 MB. Once a run is over the window reads it no more: the
    last event carries what stays on the screen and what "Run again" and "Keep it" start from."""
    told = {key: value for key, value in run.items() if key != "results"}
    if run["status"] in FINAL_STATES:
        return {**told, "outputs": {name: _cut(value, EVENT_OUTPUT_CHARS, run.get("folder")) for name, value in (run.get("outputs") or {}).items()}}
    document = run.get("workflow") or {}
    shown = ("id", "title", "kind", "tool", "manual", "procedure", "app", "model", "path", "why", "optional", "check")
    return {**{key: value for key, value in told.items() if key != "inputs"},
            "workflow": {**{key: document[key] for key in ("id", "title", "evolving") if key in document},
                         "steps": [{key: step[key] for key in shown if key in step} for step in document.get("steps") or []]},
            "steps": [{**step, "result": _cut(step.get("result"), EVENT_RESULT_CHARS, step.get("receiptPath"))} for step in run.get("steps") or []]}


def _totals(run: dict) -> dict:
    steps = run.get("steps") or []
    tokens = sum(int(step.get("tokens") or 0) for step in steps)
    elapsed = sum(int(step.get("elapsedMs") or 0) for step in steps)
    return {"steps": len(steps), "completed": sum(1 for s in steps if s["status"] == "completed"),
            "failed": sum(1 for s in steps if s["status"] == "failed"), "skipped": sum(1 for s in steps if s["status"] == "skipped"),
            "attempts": sum(len(s.get("attempts") or []) + (1 if s["status"] in {"completed", "failed"} else 0) for s in steps),
            "capacityWaits": sum(1 for s in steps for a in (s.get("attempts") or []) if a.get("kind") == "capacity"),
            "tokens": tokens, "elapsedMs": elapsed}


# Runs folder -> {file name: (its time, size and number, what a list needs of it)}. Runs are kept for good and nearly all
# of them are over, so only a file that changed since the last list is read again.
_RUN_ROWS: dict[str, dict[str, tuple]] = {}
_RUN_FACTS = ("workflowId", "sessionId", "runId", "status", "startedAt", "endedAt", "totals")
_ROWS_AT_ONCE = 5000  # new rows saved together, so a first look that is cut off goes on where it was


def _rows_path(service) -> Path:
    return storage(service) / "run-rows.sqlite3"


@in_order(lambda service: (_rows_path(service), service.bus.root))
@contextmanager
def _saved_rows(service):
    """The same rows on disk, for the first list after a start: the run files stay the truth. A row counts only while its
    file has the same time, size and number, so after a kill at most the runs of that moment are read again."""
    with closing(sqlite3.connect(_rows_path(service), timeout=5)) as db:
        use_wal(db, 5)
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("CREATE TABLE IF NOT EXISTS rows(name TEXT PRIMARY KEY, stamp TEXT NOT NULL, form TEXT NOT NULL, row TEXT NOT NULL) WITHOUT ROWID")
        yield db


_ROWS_FORM = " ".join((RUN_SCHEMA, *_RUN_FACTS))  # rows that a version with other facts saved are read again


def _load_rows(service) -> dict[str, tuple]:
    if not _rows_path(service).is_file():
        return {}
    try:
        with _saved_rows(service) as db:
            return {name: (tuple(json.loads(stamp)), json.loads(row))
                    for name, stamp, row in db.execute("SELECT name,stamp,row FROM rows WHERE form=?", (_ROWS_FORM,))}
    except (OSError, sqlite3.Error, ValueError, TypeError) as error:
        log.warning("The saved list of routine runs could not be read, so the runs are read again: %s", error)
        return {}


def _keep_rows(service, new: dict[str, tuple], gone=()) -> None:
    if not new and not gone:
        return
    try:
        with _saved_rows(service) as db, db:
            db.executemany("DELETE FROM rows WHERE name=?", [(name,) for name in gone])
            db.executemany("INSERT OR REPLACE INTO rows VALUES(?,?,?,?)",
                           [(name, json.dumps(stamp), _ROWS_FORM, json.dumps(row)) for name, (stamp, row) in new.items()])
    except (OSError, sqlite3.Error) as error:
        log.warning("The list of routine runs could not be saved: %s", error)  # only the next start is slower


def _run_rows(service) -> list[dict]:
    """The few facts a list needs of every run, newest first."""
    folder = storage(service) / "runs"
    known, seen, new = _RUN_ROWS.get(str(folder)), {}, {}
    if known is None:
        known = _load_rows(service)
    for path in folder.glob("*.json"):
        try:
            info = path.stat()
        except OSError:
            continue
        stamp = (info.st_mtime_ns, info.st_size, info.st_ino)
        before = known.get(path.name)
        if before is None or before[0] != stamp:
            run = _read(path)
            if run is None:  # it could not be read right now: the next list tries again
                continue
            before = (stamp, {"file": path.name, **{key: run.get(key) for key in _RUN_FACTS}}
                      if isinstance(run, dict) and run.get("schema") == RUN_SCHEMA else None)
            new[path.name] = before
            if len(new) >= _ROWS_AT_ONCE:
                _keep_rows(service, new)
                new = {}
        seen[path.name] = before
    _keep_rows(service, new, [name for name in known if name not in seen])
    if len(_RUN_ROWS) > 3:
        _RUN_ROWS.clear()
    _RUN_ROWS[str(folder)] = seen
    return sorted((row for _, row in seen.values() if row), key=lambda row: row["startedAt"] or "", reverse=True)


def list_runs(service, *, workflow_id: str | None = None, session_id: str | None = None, limit: int = 50) -> list[dict]:
    folder, runs = storage(service) / "runs", []
    for row in _run_rows(service):
        if len(runs) >= limit:
            break
        if workflow_id and row["workflowId"] != workflow_id or session_id and row["sessionId"] != session_id:
            continue
        run = _read(folder / row["file"])
        if isinstance(run, dict) and run.get("schema") == RUN_SCHEMA:  # gone since the look at the folder: left out
            runs.append(run)
    return runs


def chat_access(service, session_id: str) -> str | None:
    """The access level a chat last ran with: the permission mode of its newest run in the connected-sessions store
    (every harness's vocabulary mapped to read-only / workspace / full-access), or None when it has not run yet."""
    if not session_id:
        return None
    try:
        latest = service.broker().latest_run(str(session_id))
        from .danger_access import mode_now
        mode = mode_now(service.bus.root, _marked(service, latest))  # Danger mode's full access ends with Danger mode
    except Exception:  # noqa: BLE001 - no broker (a bare service) or an unknown chat: nothing is known about its access
        return None
    return HARNESS_ACCESS.get(str(mode)) if latest and mode else None


def _marked(service, run: dict | None) -> dict:
    """This turn of a chat with what says whose full access it had."""
    marked = getattr(service.broker(), "_marked", None)
    return (marked(run) if callable(marked) and run else run) or {}


def _lent(service, session_id: str, access: str) -> dict:
    """What an authority keeps beside a Full access that is there only because Danger mode is on: work that is set for later
    has it no longer than that (danger_access.still)."""
    from .danger_access import chat_mode, on, record
    if access != "full-access" or not on(service.bus.root):
        return {}
    try:
        own = HARNESS_ACCESS.get(str(chat_mode(_marked(service, service.broker().latest_run(session_id)))))
    except Exception:  # noqa: BLE001 - as chat_access
        own = None
    return {} if own == "full-access" else {"lent": {"since": record(service.bus.root).get("changedAt"), "own": own or "read-only"}}


def authority_now(root, authority: dict | None) -> dict:
    """The authority a run has by now: Full access from Danger mode is gone once that is off."""
    from .danger_access import still
    authority = authority or {}
    access = still(root, authority.get("access"), authority.get("lent"))
    if access == authority.get("access"):
        return authority
    return {**{key: value for key, value in authority.items() if key != "lent"}, "access": access,
            "reason": "its Full access came from Danger mode, which is off now"}


def _gate(operation: str) -> str:
    """The access a chat needed to call workflow.<operation> at all (native_access grants)."""
    from .native_access import FULL_ACCESS_MUTATION_TOOLS, WORKSPACE_MUTATION_TOOLS
    name = "neyvia.workflow." + operation
    return "workspace" if name in WORKSPACE_MUTATION_TOOLS else "full-access" if name in FULL_ACCESS_MUTATION_TOOLS else "read-only"


def _grant_path(service, request_id: str) -> Path:
    return storage(service) / "grants" / (hashlib.sha256(str(request_id).encode()).hexdigest()[:32] + ".json")


def _grant(service, request_id: str) -> dict | None:
    grant = _read(_grant_path(service, request_id))
    return grant if isinstance(grant, dict) and grant.get("requestId") == request_id else None


def store_grant(service, request_id: str, document: dict, inputs: dict, authority: dict, *, task: str = "", listed: str = "", folder: str = "") -> dict:
    """What the one run this request id names was given: the authority of the chat that handed the routine on, its folder, its
    inputs and its steps. The id is no secret, so it only finds this; nothing is taken from who says it (``_from_the_list``).
    ``listed``: the task of the list it waits in. ``task``: the person put it there themselves, so the worker of that task
    may start this run (``handed_over``)."""
    row = {"schema": GRANT_SCHEMA, "requestId": request_id, "workflowId": document["id"], "workflow": document, "inputs": inputs or {},
           "inputsSha256": _digest(input_values(normalize_workflow(document), inputs)), "authority": authority, **({"task": task} if task else {}),
           **({"listed": listed} if listed else {}), **({"workFolder": folder} if folder else {}), "createdAt": _now()}
    path = _grant_path(service, request_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, row)
    return row


def _works_on(service, grant: dict, chat: str) -> bool:
    """Whether this chat is the one that works on the task of the list this grant is for, now."""
    from .nightshift import _services
    from .ui_command_bus import state_root
    board = _services.get(str(state_root(service.bus.root)))  # asking never opens a board
    request_id = str(grant.get("requestId") or "")
    listed = grant.get("task") or grant.get("listed")
    if not listed and request_id.startswith("nightshift-"):  # before "listed" was kept: the id is nightshift-<task>-<time>
        listed = request_id.removeprefix("nightshift-").rpartition("-")[0]
    task = board.get(listed) if board is not None and chat and listed else None
    return bool(task and request_id in task["prompt"] and task["status"] == "running" and task["armed"] and (board.broker.latest_run(chat) or {}).get("runId") == task["runId"])


def _callers_access(service, session_id: str = "") -> str | None:
    """What the agent or program that calls may do itself; None for the person, and for a step of Neyvia's own."""
    if (_CALLER.get() or {}).get("by") == "owner":
        return None
    if CALLING_ACCESS.get() in ACCESS:
        return CALLING_ACCESS.get()
    from .local_caller import ASKED_BY_PERSON
    return None if ASKED_BY_PERSON.get() is not False else session_id and chat_access(service, session_id) or "read-only"


def _from_the_list(service, args: dict) -> dict:
    """The run a routine on the list is waiting for, started by its task: exactly what was put there. The id alone starts
    nothing, and nothing else runs under it, or the task would count as done."""
    grant = _grant(service, str(args["requestId"]))
    if grant is None:
        if args.get("workflow"):
            raise ValueError("A requestId that begins with nightshift- belongs to a routine on the list of work, and runs no steps of your own. "
                             "Nothing was started. To run them, use a requestId of your own.")
        return {}
    if _callers_access(service) not in {None, "full-access"} and not _works_on(service, grant, CALLING_CHAT.get()):
        raise PermissionError("This id belongs to a routine that waits on the list of work, and only the task it was put there for can start it. "
                              "Nothing was started. To run the routine now, use a requestId of your own.")
    saved = load_workflow(service, grant["workflowId"])  # one that was deleted since does not run
    document = normalize_workflow(grant.get("workflow") or saved)
    if args.get("workflow") or args.get("id") != grant["workflowId"] or _digest(input_values(document, args.get("inputs"))) != grant.get("inputsSha256"):
        raise ValueError("This id belongs to a routine that waits on the list of work. It starts only with exactly the id and inputs the task "
                         "names, and without steps of your own. Nothing was started. For another run, use a requestId of your own.")
    return {"workflow": document, "authority": grant["authority"], "folder": grant.get("workFolder") or ""}


def handed_over(gateway, name: str, args: dict) -> bool:
    """Whether this call is a worker running, or resuming, exactly the routine run the person put on the list for its task.

    The hand-over saved the run's id, routine, inputs and task. The caller is the chat this PC itself knows is calling, and the
    task must be running in that chat now. Any other argument (a document of its own, above all) is not that call."""
    operation = name.removeprefix("neyvia.").removeprefix("workflow.")
    if operation == "run" and set(args) <= {"id", "inputs", "wait", "requestId"} and args.get("requestId"):
        run_id = hashlib.sha256(str(args["requestId"]).encode()).hexdigest()[:32]
    elif operation == "resume" and set(args) <= {"runId", "wait"} and RUN_ID.fullmatch(str(args.get("runId") or "")):
        run_id = args["runId"]
    else:
        return False
    from .neyvia_outputs import caller_chat
    from .neyvia_workspace_tools import workspace_for
    from .nightshift import _services
    from .ui_command_bus import state_root
    board = _services.get(str(state_root(getattr(gateway, "service_root", gateway.root))))  # asking never opens a board
    chat = getattr(gateway, "calling_chat", "") or caller_chat()
    if board is None or not chat:
        return False
    service = workspace_for(board.root, board.backend)
    grant = _read(storage(service) / "grants" / (run_id + ".json"), {})
    if not isinstance(grant, dict) or not grant.get("task") or not _works_on(service, grant, chat):
        return False
    if operation == "resume":
        run = _read(_run_path(service, run_id), {})  # one that somebody stopped has no error of its own, and stays stopped
        return not run.get("stopRequested") and not (run.get("status") == "stopped" and not run.get("error"))
    try:
        saved = load_workflow(service, str(args.get("id") or ""))
        inputs = input_values(normalize_workflow(grant.get("workflow") or saved), args.get("inputs"))
    except (ValueError, TypeError):
        return False
    return (grant.get("requestId") == args["requestId"] and grant.get("workflowId") == args["id"]
            and grant.get("inputsSha256") == _digest(inputs))


def resolve_authority(service, *, operation: str = "run", session_id: str = "") -> dict:
    """The authority a routine runs with: the chat that runs it, decided here and never taken from tool arguments.

    1. With a chat: the access the owner chose for it in the composer (owner calls only), else the permission mode the chat
       last ran with; a chat that never ran is Full access under Danger mode, otherwise Read-only. An agent never gets more
       than the grant it needed to make this call, nor more than the mode its own chat runs in.
    2. Without a chat: the owner's own click is Full access; an agent has the grant it needed to make this call, within the
       mode its own chat runs in (an outside chat may schedule a routine, but not with an access it does not have).

    A run set for later has the authority that was decided then: who starts it hands that over with its steps (``run_scheduled``,
    ``_from_the_list``). It is never looked up here by the request id a caller gives.
    """
    caller = _CALLER.get() or {}
    owner = caller.get("by") == "owner"
    chosen = HARNESS_ACCESS.get(str(caller.get("access") or "")) if owner else None
    gate = _gate(operation)
    limit = f"the {ACCESS_LABELS[gate]} grant the calling chat needed for workflow.{operation}"
    calling = CALLING_ACCESS.get()
    if calling in ACCESS and ACCESS.index(calling) < ACCESS.index(gate):
        gate, limit = calling, "the access of the chat that called"
    if session_id:
        access = chosen or chat_access(service, session_id)
        reason = "the access chosen for this chat" if chosen else "the access this chat runs with"
        if access is None:
            from .neyvia_workspace_tools import danger_mode
            access, reason = ("full-access", "Danger mode, and this chat has not chosen an access level") if danger_mode(service.bus.root) \
                else ("read-only", "this chat has not run with Workspace or Full access yet")
        if not owner and ACCESS.index(access) > ACCESS.index(gate):
            access, reason = gate, limit
        return {"access": access, "by": "chat", "sessionId": str(session_id), "reason": reason, "at": _now(), **_lent(service, str(session_id), access)}
    if owner:
        return {"access": chosen or "full-access", "by": "owner", "sessionId": "", "reason": "the owner's own click outside a chat", "at": _now()}
    return {"access": gate, "by": "caller", "sessionId": "", "at": _now(), "reason": limit, **_lent(service, CALLING_CHAT.get(), gate)}


def input_values(document: dict, inputs: dict | None) -> dict:
    """The inputs a run of this document gets: the given ones, then the defaults; a missing required or unknown input is refused."""
    values = {}
    for name, field in (document.get("inputs") or {}).items():
        if inputs and name in inputs:
            values[name] = inputs[name]
        elif "default" in field:
            values[name] = deepcopy(field["default"])
        elif field.get("required", True):
            raise ValueError(f"Input {name} is required: {field.get('description') or 'no description'}")
    for name in (inputs or {}):
        if name not in (document.get("inputs") or {}):
            raise ValueError(f"Unknown input {name}; this workflow takes " + (", ".join(document.get("inputs") or {}) or "no inputs"))
    return values


def new_run(service, workflow: dict, inputs: dict | None, *, session_id: str = "", request_id: str = "", max_seconds: int = 7200,
            authority: dict | None = None, registry=None, folder: str = "") -> dict:
    """``folder``: where it works, decided when it was scheduled or put on the list; else that of the chat it starts from."""
    document = normalize_workflow(workflow)
    problems = validate_workflow(document)
    if problems:
        raise ValueError("The workflow cannot run: " + "; ".join(problems[:6]))
    values = input_values(document, inputs)
    identity = hashlib.sha256((request_id or f"{document['id']}:{time.time_ns()}:{os.getpid()}").encode()).hexdigest()[:32]
    existing = _read(_run_path(service, identity))
    if existing:
        return existing
    authority = authority_now(service.bus.root, authority) or resolve_authority(service, session_id=session_id)
    refused = access_problems(document, authority["access"], registry, service)
    if refused:
        raise PermissionError(refusal(refused, authority))  # before any step: a routine never half-runs past its access
    from .caller_paths import standing_folder, work_folder
    place = standing_folder(folder) if folder else work_folder(service, session_id, person=(_CALLER.get() or {}).get("by") == "owner")
    from .chat_sharing import chat_of
    run = {"schema": RUN_SCHEMA, "runId": identity, "requestId": request_id or None, "workflowId": document["id"], "authority": authority,
           "workflowTitle": document.get("title"), "workflowVersion": document.get("version", 1), "workflowSha256": _digest(document),
           "workflow": document, "inputs": values, "sessionId": session_id or "", "askedFor": chat_of(service.bus.root, session_id), "status": "queued", "startedAt": _now(), "endedAt": None,
           "current": None, "resumeFrom": None, "error": None, "stopRequested": False, "maxSeconds": int(max_seconds),
           "steps": [{"id": step["id"], "title": step["title"], "kind": step["kind"], "tool": step.get("tool") or (step.get("manual") + "/" + step.get("procedure") if step["kind"] == "procedure" else step.get("app")),
                      "status": "pending", "attempts": [], "startedAt": None, "endedAt": None, "elapsedMs": 0, "tokens": 0,
                      "result": None, "receiptPath": None, "check": None, "save": step.get("save") or step["id"], "error": None, "waiting": None}
                     for step in document["steps"]],
           "results": {}, "outputs": {}, "workFolder": str(place), "folder": str(storage(service) / "runs" / identity), "worker": this_worker()}
    Path(run["folder"]).mkdir(parents=True, exist_ok=True)
    save_run(service, run)
    return run


# ---------------------------------------------------------------- templates and checks

def _select(value, path: str):
    for key in [part for part in str(path or "").split(".") if part]:
        if isinstance(value, list):
            value = value[int(key)]
        elif isinstance(value, dict):
            value = value[key]
        else:
            raise KeyError(key)
    return value


def _context(service, run: dict) -> dict:
    return {"inputs": run["inputs"], "results": run["results"], "run": {"folder": run["folder"], "id": run["runId"], "workflowId": run["workflowId"]},
            "workspace": _work_folder(service, run)}


def _work_folder(service, run: dict) -> str:
    """Where this run works; one from before that was kept worked in Neyvia's data folder (Resume moves it to its chat's)."""
    return str(run.get("workFolder") or service.bus.root)


def resolve(value, context: dict):
    """Replace ``{{...}}`` templates. A string that is exactly one template keeps the referenced value's type."""
    if isinstance(value, str):
        whole = TEMPLATE.fullmatch(value.strip())
        if whole:
            return _lookup(whole.group(1), context)
        return TEMPLATE.sub(lambda match: _text(_lookup(match.group(1), context)), value)
    if isinstance(value, dict):
        return {key: resolve(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, context) for item in value]
    return value


def _lookup(reference: str, context: dict):
    head, _, rest = reference.partition(".")
    if head not in context:
        raise KeyError(f"Unknown template root {head}; use inputs, results, run or workspace")
    try:
        return _select(context[head], rest)
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        raise KeyError(f"Template {{{{{reference}}}}} has no value yet ({exc})") from None


def _text(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


# Answers that say themselves whether the tool did its work. A check on one of these reads that answer on purpose.
OUTCOMES = frozenset({"ok", "status", "error", "state", "failure", "passed", "verdict"})


def _not_done(result, check: dict) -> str:
    """Why a tool did not do its step ("" when it did): it said ok false. Such a step is not done, whatever else its answer
    holds; only a check that asks for that very answer (eq or contains on ok, status, error ...) decides for itself."""
    if not isinstance(result, dict) or result.get("ok") is not False:
        return ""
    if check.get("op") in {"eq", "contains"} and str(check.get("path") or "").split(".")[0] in OUTCOMES:
        return ""
    if result.get("status") == "approval_required":
        return "it needs your yes first. Allow it, then resume this run"
    if isinstance(result.get("error"), str) and result["error"].strip():
        return "the tool did not do this step"  # its own words follow
    inner = result.get("result") if isinstance(result.get("result"), dict) else {}
    said = next((text for text in (inner.get("error"), result.get("message"), inner.get("message"), result.get("reason"))
                 if isinstance(text, str) and text.strip()), "")
    return "the tool did not do this step" + (": " + " ".join(said.split())[:400] if said else " and gave no reason")


def evaluate_check(check: dict, result, context: dict, root: Path) -> dict:
    """Apply one check to a step result; the observation is kept with the verdict."""
    op = check.get("op", "exists")
    refused = _not_done(result, check)
    if refused:
        return {"op": op, "path": check.get("path"), "passed": False, "observed": False, "reason": refused}
    try:
        selected = _select(result, resolve(check.get("path", ""), context)) if check.get("path") else result
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        return {"op": op, "path": check.get("path"), "passed": False, "observed": None, "reason": f"path not found: {exc}"}
    wanted = resolve(check.get("value"), context) if "value" in check else None
    if op == "exists":
        passed = True
    elif op == "truthy":
        passed = bool(selected)
    elif op == "eq":
        passed = selected == wanted
    elif op == "contains":
        try:
            passed = wanted in selected
        except TypeError:
            passed = False
    elif op == "gte":
        try:
            passed = float(selected) >= float(wanted)
        except (TypeError, ValueError):
            passed = False
    elif op == "file":
        try:
            # A relative name is read in the folder the run works in; Neyvia's own tools may name a file in its data folder.
            own_tool = not (isinstance(result, dict) and str(result.get("tool") or "").startswith("workspace."))
            candidate, here = Path(str(selected)).expanduser(), Path(str(context.get("workspace") or root))
            passed = bool(str(selected).strip()) and ((here / candidate).exists() or own_tool and (root / candidate).exists())
        except (TypeError, ValueError, OSError):
            passed = False
    else:
        passed = False
    observed = selected if isinstance(selected, (int, float, bool, str)) and len(str(selected)) <= 300 else _text(selected)[:300]
    return {"op": op, "path": check.get("path"), "value": wanted, "passed": bool(passed), "observed": observed}


# ---------------------------------------------------------------- execution

def _stop_key(service, run_id: str) -> tuple[str, str]:
    return (str(service.bus.root), run_id)


def _stopped(service, run: dict) -> bool:
    return _stop_key(service, run["runId"]) in _STOPS or bool(_read(_run_path(service, run["runId"]), {}).get("stopRequested"))


def _tokens_of(result) -> int:
    if not isinstance(result, dict):
        return 0
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    for key in ("totalTokens", "total_tokens", "total"):
        value = usage.get(key)
        if isinstance(value, (int, float)):
            return int(value)
    tokens = result.get("tokens")
    if isinstance(tokens, dict):
        value = tokens.get("total")
        return int(value) if isinstance(value, (int, float)) else 0
    if isinstance(tokens, (int, float)):
        return int(tokens)
    job = result.get("job") if isinstance(result.get("job"), dict) else {}
    for key in ("tokens", "totalTokens"):
        value = job.get(key)
        if isinstance(value, (int, float)):
            return int(value)
    return 0


def _dispatcher(service, registry=None) -> Callable[[str, dict], dict]:
    from . import neyvia_manuals as manuals
    from .caller_paths import calling_from
    registry, _ = manuals.context(service, None, registry)
    folder = registry.root if getattr(registry, "service", None) is not None else None  # the chat's folder this run works in

    def call(tool: str, args: dict) -> dict:
        if folder is None:
            return answer(tool, args)
        with calling_from(folder):
            return answer(tool, _from_folder(registry, tool, args))

    def answer(tool: str, args: dict) -> dict:
        # neyvia.* tools run on this service (it owns the bus, the broker and the image lock); the rest
        # (workspace.*, runtime.*, python.kernel, neyvia.manual.*, the notes, files and PDF tools and other registry-native
        # tools) go through the registry. The service refuses a name it does not own before any effect.
        short = tool.removeprefix("neyvia.")
        if tool.startswith("neyvia.") and not short.startswith(REGISTRY_ONLY):
            if short == "parallel.start":  # decided by the routine's own Full access; a chat's call would ask the person here
                from .neyvia_parallel import call as parallel
                return parallel(service, short, args)
            try:
                return service.call(short, args)
            except ValueError as error:
                if str(error) != "Unknown Neyvia action":
                    raise
        return _serving(registry, tool, args).call(tool, args)
    call.registry = registry  # type: ignore[attr-defined]
    return call


def _from_folder(registry, tool: str, args: dict) -> dict:
    """The arguments with each relative path of one of Neyvia's own tools read in the folder the run works in."""
    from .caller_paths import full_paths
    spec = registry._specs.get(tool)
    return full_paths(tool, spec.input_schema, args, registry.root)[0] if spec is not None and tool.startswith("neyvia.") else args


def _run_registry(service, run: dict):
    """The registry of the folder this run works in."""
    from . import neyvia_manuals as manuals
    return manuals.folder_registry(service.bus.root, _work_folder(service, run))


REGISTRY_ONLY = ("manual.", "workflow.check", "workflow.record", "workflow.details", "workflow.receipt", "notes.", "files.", "pdf.")
# Registry answers come in an envelope ({tool, ok, status, result}); a routine step and an observer read the tool's own
# result, except for the natives whose envelope existing routines and manual procedures already read.
ENVELOPE_KEPT = ("workspace.", "runtime.", "neyvia.manual.", "neyvia.workflow.check", "neyvia.workflow.record", "neyvia.workflow.details")


def _own_result(tool: str, value):
    """The tool's own answer inside a registry envelope; a refused envelope (ok false) is kept so its error is read."""
    if tool.startswith(ENVELOPE_KEPT):
        return value
    while isinstance(value, dict) and value.get("ok") is not False and (
            isinstance(value.get("toolResult"), dict) or "tool" in value and isinstance(value.get("result"), dict)):
        value = value["toolResult"] if isinstance(value.get("toolResult"), dict) else value["result"]
    return value


def _kernel_session(run: dict) -> str:
    """The Python kernel a routine's python.kernel steps share; it is stopped when the run ends."""
    return "routine-" + str(run["runId"])[:16]


def _stop_kernel(dispatch, run: dict) -> None:
    if not any(step.get("kind") == "tool" and step.get("tool") == "python.kernel" for step in run["workflow"]["steps"]):
        return
    try:
        dispatch("python.kernel", {"session": _kernel_session(run), "reset": True})
    except Exception:  # noqa: BLE001 - a kernel that never started has nothing to stop
        pass


def _guarded(dispatch, run: dict, label: str, state_root=None):
    """The step-time authority check: every tool a step reaches (a tool step, each action of a procedure step or of a
    procedure that a neyvia.manual.* tool runs, an image job's polling) is refused, before it runs, when the run's access
    does not cover it."""
    authority = run.get("authority") or {"access": "read-only", "reason": "no authority was recorded for this run"}
    access = authority.get("access") if authority.get("access") in ACCESS else "read-only"
    registry = getattr(dispatch, "registry", None)
    refused: list[StepRefused] = []

    def check(tool: str, args: dict) -> None:
        nonlocal access, authority
        if state_root is not None:
            authority = authority_now(state_root, authority)
            access = authority.get("access") if authority.get("access") in ACCESS else "read-only"
        problems = _access_problem(label, tool, args or {}, access, registry, str(run.get("folder") or ""))
        if problems:
            refused.append(StepRefused(refusal(problems, authority)))
            raise refused[-1]

    def ruled(tool: str, run_it):
        """Below Full access, a page this step opens shows no more than it would to the chat itself."""
        root = getattr(registry, "root", None)
        if access == "full-access" or root is None:
            return run_it()
        from .native_access import shown_by_rule
        return shown_by_rule(root, tool, run_it, folders=(run["folder"],) if run.get("folder") else ())

    def call(tool: str, args: dict) -> dict:
        check(tool, args)
        before = len(refused)
        nested, calling = _NESTED.set(check), CALLING_ACCESS.set(access)
        try:
            result = ruled(tool, lambda: dispatch(tool, args))
        finally:
            _NESTED.reset(nested)
            CALLING_ACCESS.reset(calling)
        if len(refused) > before:  # the manual runner answers with a failed run; the step itself is refused, never retried
            raise refused[before]
        return result
    call.registry = check.registry = registry  # type: ignore[attr-defined]
    check.ruled = ruled  # type: ignore[attr-defined]
    call.refused = refused  # type: ignore[attr-defined]
    return call


def manual_call(service, name: str, args: dict) -> dict:
    """A manual operation called by its tool name. Called by a routine's step, each action of the procedure it runs passes
    that step's access check first, as the actions of a procedure step do; the answer keeps the same shape."""
    from . import neyvia_manuals as manuals
    check = _NESTED.get()
    if check is None:
        return manuals.call(service, name, args)
    registry = getattr(check, "registry", None) or manuals.live_registry(service.bus.root)

    def dispatch(tool: str, arguments: dict, action_id: str = "") -> dict:
        check(tool, arguments)
        if getattr(registry, "service", None) is not None:
            arguments = _from_folder(registry, tool, arguments)
        return check.ruled(tool, lambda: _serving(registry, tool, arguments).call(tool, arguments))
    return manuals.call(service, name, args, dispatcher=dispatch, registry=registry)


def _ask_for_folder(service, run: dict, folder: str, wanted: str, app: str) -> None:
    """An agent that may change files in a folder other than the one the run works in asks first, as a chat that starts
    another chat there does (neyvia_workspace_tools.launch). A run with Full access has that yes already."""
    from .folder_rights import ask, outside
    if wanted == "read-only" or (run.get("authority") or {}).get("access") == "full-access" or not outside(
            service.bus.root, folder, _work_folder(service, run), run["folder"]):
        return
    from .neyvia_agentview import AGENT_CLIENT
    from .neyvia_workspace_tools import WorkspaceTools
    place = WorkspaceTools.safe_path(folder)
    token = AGENT_CLIENT.set({"chatId": run["sessionId"]}) if run.get("sessionId") else None  # the question shows in its chat
    try:
        refused = ask(service, place, wanted, {"app": app, "workflow": run["workflowId"], "runId": run["runId"]})
    finally:
        if token is not None:
            AGENT_CLIENT.reset(token)
    if refused:
        raise StepRefused(f"its {app} agent would change files in {place}, which is not the folder this routine works in. " + (
            "You said no to that before" if refused.get("status") == "denied" else "It needs your yes first. Allow it, then resume this run"))


def _agent_request(run: dict, step: dict, attempt: int) -> str:
    return f"workflow-{run['runId']}-{step['id']}-{attempt}"


# What the agent of a step reads when the step goes on after a stop. Neyvia cannot know what already went out.
NOT_TWICE = ("Anything that may already have gone out (a message, a post, a push, an order, a payment) is not done again: say that it "
             "may have gone out, and leave it to the person.")


def _earlier_turn(broker, run: dict, step: dict, state: dict, attempt: int) -> dict | None:
    """The turn that an agent already had for this attempt of the step, as it stands now: the routine was stopped, or cut off by
    a restart, before it had its answer."""
    if getattr(broker, "store", None) is None:
        return None
    noted, base = state.get("agentRun") or {}, _agent_request(run, step, attempt)
    named = [noted["id"]] if noted.get("attempt") == attempt else []
    for name in [*named, *(base + "-again" * more for more in range(4, -1, -1))]:
        if broker.store.load(name) is not None:
            broker.recover(run_id=name)
            return broker.store.load(name)
    return None


def _newest_turn(broker, turn: dict) -> dict:
    """The last turn in the chat of that agent: the person may have gone on there, or an earlier Neyvia did."""
    return (broker.store.latest(turn["sessionId"]) if turn.get("sessionId") else None) or turn


def _joins(broker, turn: dict) -> str | None:
    """The turn to wait for instead of starting an agent: this one, or the one that went on with it, when it is still at work or
    has done the step. An answer to anything else that was asked in that chat since is not this step's work."""
    from .connected_sessions.runs import ACTIVE_STATES
    if turn["state"] == "completed":
        return turn["runId"]
    newest = _newest_turn(broker, turn)
    return newest["runId"] if newest["state"] in {*ACTIVE_STATES, "completed"} and _went_on(newest, turn) else None


def _went_on(newest: dict, turn: dict) -> bool:
    """Whether the last turn of that chat is this one, or goes on with its work."""
    from .connected_sessions.runs import RESUME_NOTE
    return newest["runId"] == turn["runId"] or str(newest.get("taskText") or "").startswith((RESUME_NOTE, "Resume: ", "Restart: "))


def _was_cut_off(turn: dict) -> bool:
    """Whether a turn ended before its agent was done, and not by the agent itself."""
    from .connected_sessions.runs import agent_exited, never_sent
    if never_sent(turn) or turn.get("limitReached") or is_capacity(str(turn.get("error") or "")):
        return False
    return turn["state"] in {"interrupted", "cancelled"} or agent_exited(turn)


def _let_go(service, run: dict) -> None:
    """A routine that is shown as stopped has no agent at work any more: end one that a restart left working on its step."""
    index = next((i for i, state in enumerate(run["steps"]) if state["status"] != "completed"), None)
    if index is None or run["workflow"]["steps"][index].get("kind") != "agent":
        return
    state = run["steps"][index]

    def end() -> None:
        try:
            broker = service.broker()
            turn = _earlier_turn(broker, run, run["workflow"]["steps"][index], state, len(state["attempts"]) + 1)
            for _ in range(10):  # one that Neyvia is still finding again after its start can be stopped a little later
                if turn is None or broker.end_left_turn(turn["runId"]):
                    return
        except Exception:  # noqa: BLE001 - Go on looks again, and starts no second agent beside it
            log.warning("The agent of routine run %s could not be stopped", run["runId"], exc_info=True)

    threading.Thread(target=end, name="workflow-end-" + run["runId"][:8], daemon=True).start()


def _agent_goes_on(broker, run: dict, turn: dict, prompt: str, request_id: str, options: dict, sender) -> dict | None:
    """The step goes on in the chat of the agent that was cut off, which knows what it did. None: that chat is not there."""
    from .connected_sessions.registry import ConnectedError, parse_session_id
    from .connected_sessions.runs import RESUME_NOTE
    session = turn.get("sessionId")
    if not session or not parse_session_id(session):
        return None
    message = RESUME_NOTE + " " + NOT_TWICE + "\n\nThe task:\n" + prompt
    chosen = {key: value for key, value in options.items() if key != "parentSessionId"}
    until = time.monotonic() + AGENT_CHAT_SECONDS
    while True:
        try:
            return broker.send(session, message, request_id, chosen, sender=sender)
        except ConnectedError as exc:
            if exc.code in {"session_not_found", "session_unavailable"}:
                return None
            if exc.code not in {"session_busy", "adapter_unavailable", "adapter_busy"} or time.monotonic() > until:
                raise StepRefused("its agent is still busy with another message in its chat. Press Go on once it has answered that."
                                  if exc.code == "session_busy" else "its agent cannot go on in its chat now: " + exc.message) from exc
        time.sleep(AGENT_POLL_SECONDS)


def _agent_turn(service, run: dict, step: dict, context: dict, attempt: int) -> dict:
    from .connected_sessions.runs import TERMINAL_STATES, never_sent
    from .neyvia_workspace_tools import harness_mode
    from .turn_brief import host_note
    broker = service.broker()
    app = step["app"]
    folder = str(Path(context["workspace"]) / Path(str(resolve(step.get("folder") or "{{workspace}}", context))).expanduser())
    prompt = str(resolve(step["prompt"], context))
    wanted = HARNESS_ACCESS.get(str(step.get("permissionMode", "read-only")))
    authority = run.get("authority") or {"access": "read-only"}
    if wanted is None or ACCESS.index(wanted) > ACCESS.index(authority.get("access") or "read-only"):
        raise StepRefused(refusal([f"its {app} agent asks for " + (needs(wanted) if wanted else "an unknown access")], authority))
    mode = harness_mode(app, step.get("permissionMode", "read-only"))
    _ask_for_folder(service, run, folder, wanted, app)
    from .connected_sessions.authors import automation
    options = {"permissionMode": mode, "parentSessionId": run.get("sessionId"), **({} if authority.get("lent") else {"accessFrom": "person"})}
    if step.get("model"):
        options["model"] = step["model"]
    from .chat_sharing import asking_chat, held_back_from
    chat = asking_chat(service.bus.root)
    if chat and (held := held_back_from(service.bus.root, chat, app, step.get("model") or "")):
        raise StepRefused(held)
    sender, state = automation("workflow", run["runId"]), next((s for s in run["steps"] if s["id"] == step["id"]), {})
    request_id = _agent_request(run, step, attempt)
    earlier = _earlier_turn(broker, run, step, state, attempt)
    joined = _joins(broker, earlier) if earlier is not None else None
    if earlier is not None and never_sent(earlier) and (state.get("agentRun") or {}).get("after"):
        earlier = broker.store.load(state["agentRun"]["after"]) or earlier  # it was to go on after this one, and got no word yet
    cut = earlier if earlier is not None and not joined and _was_cut_off(earlier) else None
    if cut is not None:
        newest = _newest_turn(broker, cut)  # one that answers something else is the person's, and is waited for, not stopped
        if not all(broker.end_left_turn(turn["runId"]) for turn in ((cut, newest) if _went_on(newest, cut) else (cut,))):
            raise StepRefused("its agent from before is still working and could not be stopped, so no second one was started. Stop it in "
                              "its chat or restart the computer, then press Go on")
        request_id += f"-more-{int(run.get('resumes') or 0)}"
    from .resource_admission import works_for
    for _ in range(5):
        if joined:
            started = broker.get_run(joined)
            break
        works_for(broker, request_id, run.get("sessionId") or (run.get("askedFor") or {}).get("session_id"))
        state["agentRun"] = {"id": request_id, "attempt": attempt, **({"after": cut["runId"]} if cut is not None else {})}  # saved first: whatever ends Neyvia now, Go on finds this turn
        save_run(service, run)
        started = _agent_goes_on(broker, run, cut, prompt, request_id, options, sender) if cut is not None else None
        if started is None:
            begun = [prompt, host_note("An earlier agent began this and was stopped before it finished. Check first what is already done, and "
                                       "do not repeat it. " + NOT_TWICE)] if cut is not None else [prompt]
            started = broker.new(app, folder, "\n\n".join(begun), request_id, options, sender=sender)
        if not started.get("neverSent"):
            break
        request_id += "-again"  # a restart ended that turn before its agent got it; the same id would only be told so again
    run_id = started.get("runId")
    if not run_id:
        raise RuntimeError(started.get("error") or "The harness did not start a run")
    deadline = time.monotonic() + min(AGENT_MAX_SECONDS, run.get("maxSeconds") or AGENT_MAX_SECONDS)
    record = started
    while record.get("state") not in TERMINAL_STATES:
        if _stopped(service, run):
            try:
                broker.stop(run_id)
            except Exception:  # noqa: BLE001
                pass
            raise RuntimeError("Stopped while the agent was working")
        if time.monotonic() > deadline:
            try:
                broker.stop(run_id)
            except Exception:  # noqa: BLE001
                pass
            raise StepCutOff("its agent worked longer than this routine may take, so it was stopped, and it may have done part of the "
                             "work. Look at what is there, then press Go on.")
        time.sleep(AGENT_POLL_SECONDS)
        record = broker.get_run(run_id)
        hold = record.get("capacityRetry") or record.get("waiting")
        state = next((s for s in run["steps"] if s["id"] == step["id"]), None)
        if isinstance(hold, dict) and hold and state is not None:
            _mark_waiting(service, run, state, hold)
        elif state is not None and state.get("waiting"):
            state["waiting"] = None
            run["status"] = "running"
            save_run(service, run)
    text = ""
    try:
        page = broker.read(record["sessionId"], limit=200)
        for item in page.get("items", []):
            data = item.get("data") or {}
            if item.get("kind") == "assistant" and str(data.get("text") or "").strip():
                text = str(data["text"]).strip()
    except Exception:  # noqa: BLE001 - the run record is still a result; the text is a convenience
        pass
    result = {"ok": record.get("state") == "completed", "state": record.get("state"), "runId": run_id, "sessionId": record.get("sessionId"),
              "app": app, "folder": folder, "usage": record.get("usage") or {}, "error": record.get("error"), "text": text[-8000:]}
    if record.get("state") != "completed":
        turn = broker.store.load(run_id) if getattr(broker, "store", None) is not None else None
        if turn is not None and _was_cut_off(turn):
            person = bool(record.get("personStop"))
            raise StepCutOff(("you stopped its agent" if person else "its agent ended") + " before it was done, and it may have done part of "
                             "the work. Look at what is there, then press Go on.", person=person)
        raise RuntimeError(str(record.get("error") or f"The agent run ended {record.get('state')}"))
    return result


def _image_job(service, run: dict, tool: str, args: dict, dispatch) -> dict:
    """Start an Image Studio job and poll it: the service holds its image lock for the whole of a wait=true call, and a
    job thread that registers an image takes that same lock, so waiting inside the call would never return. Stop
    asks the job to stop after its current step. The result has the shape a wait=true call returns."""
    started = dispatch(tool, {**args, "wait": False})
    job_id = started.get("jobId") if isinstance(started, dict) else None
    if not job_id:
        return started
    deadline = time.monotonic() + float(run.get("maxSeconds") or 7200)
    asked_stop = False
    while True:
        job = dispatch("neyvia.image.job", {"id": job_id})
        job = job.get("job") if isinstance(job, dict) and isinstance(job.get("job"), dict) else job
        status = (job or {}).get("status")
        if status in {"done", "failed", "cancelled"}:
            return {"ok": status == "done", **(job or {})}
        if _stopped(service, run) and not asked_stop:
            asked_stop = True
            try:
                dispatch("neyvia.image.job_cancel", {"id": job_id})
            except Exception:  # noqa: BLE001 - the stop still lands when the job settles
                pass
        if time.monotonic() > deadline:
            try:
                dispatch("neyvia.image.job_cancel", {"id": job_id})
            except Exception:  # noqa: BLE001
                pass
            raise RuntimeError(f"{tool} job {job_id} did not finish within the run's time budget; it was asked to stop")
        time.sleep(2.0)


def _placed_args(tool: str, args: dict, folder: str) -> dict:
    """A file named without its folder is one in the folder the run works in, for every part that looks at the step."""
    path = args.get("path") if tool in {"workspace.read", "workspace.write", "workspace.edit", "workspace.patch"} else None
    if not isinstance(path, str) or not path.strip() or Path(path.strip()).expanduser().is_absolute():
        return args
    return {**args, "path": str(Path(folder) / path.strip())}


def _mark_waiting(service, run: dict, step_state: dict, hold) -> None:
    step_state["waiting"] = hold if isinstance(hold, dict) else {"reason": str(hold)}
    save_run(service, run)


def _said(result) -> str:
    """Why a tool did not do its step, in its own words: its error, else what it answered with instead. Empty when it
    did not refuse or gave no reason."""
    if not isinstance(result, dict) or result.get("ok") is not False:
        return ""
    inner = result.get("result") if isinstance(result.get("result"), dict) else {}
    for answer in (inner, result):
        for key in ("error", "plain", "message", "reason"):
            said = answer.get(key)
            if isinstance(said, dict):  # the Python kernel's error is the exception itself
                said = said.get("message") or ": ".join(str(said[part]) for part in ("ename", "evalue") if said.get(part))
            if isinstance(said, str) and said.strip():
                return " ".join(said.split())
    if "approval" in str(result.get("status") or ""):
        return "it needs your approval first. Approve it, then resume this run"
    return ""


# A routine runs again and again. What its own last run wrote is its own to replace; a file the person (or anything else)
# wrote, or changed since, is kept, and the run says so.
REPLACE_BYTES = 4 * 1024 * 1024  # more than either tool can write


def _record_name(document: dict) -> str:
    """A routine is its id and the day it was first saved, so a new one under an old name does not take over the old one's
    files; one that was never saved is its steps."""
    return _digest([document["id"], document.get("createdAt") or document["steps"]])


def _written_files(service, run: dict) -> Path:
    """Where this routine keeps the digest of every file it wrote."""
    return storage(service) / "written" / (_record_name(run["workflow"]) + ".json")


def _written_before(service, run: dict, key: str) -> list[str]:
    """The digests this file had when this routine last wrote it, also under the names its record had before: it is often run
    once, and only then kept, set for a time or put on the night list, which gives it the day it was first saved."""
    document, identity = run["workflow"], run["workflow"]["id"]
    names, saved = [_record_name(document)], _read(_library_path(service, identity), {}) or {}
    drafts = [{"id": identity, "steps": document["steps"]}]
    # Changed or renamed in its chat (or in the list, by the person) between two runs, before it was saved.
    chat = str(run.get("sessionId") or "")
    earlier = [*list_runs(service, session_id=chat, limit=20), *([] if chat else list_runs(service, workflow_id=identity, limit=20))]
    drafts += [row["workflow"] for row in earlier if str(row.get("sessionId") or "") == chat and not row["workflow"].get("createdAt")
               and (row["workflow"]["id"] == identity or row["workflow"]["steps"] == document["steps"])]
    mine = [_record_name(draft) for draft in drafts]
    if saved.get("steps"):
        versions = [version for path in sorted((storage(service) / "library").glob(f"{identity}.v*.json"))
                    if (version := _read(path, {}) or {}).get("createdAt") == saved.get("createdAt") and version.get("steps")]
        kept = [_record_name(saved), *(_record_name({"id": identity, "steps": version["steps"]}) for version in [saved, *versions]),
                *(saved.get("filesFrom") or [])]
        if document.get("createdAt") == saved.get("createdAt") or not document.get("createdAt") and set(mine) & set(kept):
            mine += kept
    elif document.get("createdAt"):
        mine = []  # it was deleted since; what it wrote is in its own record
    found = [((_read(storage(service) / "written" / (name + ".json"), {}) or {}).get("files") or {}).get(key) for name in dict.fromkeys(names + mine)]
    return [digest for digest in found if digest]


def _repeated_write(service, run: dict, tool: str, args: dict) -> tuple[dict, Path | None, bool, str]:
    """(args, file, whole, kept) for a step that writes a note or a workspace file: args that may replace the file when
    its text is still this routine's own; whole: all the text the file holds afterwards is this routine's; kept: why the
    file is left alone, for when the tool then refuses to replace it."""
    path = None
    try:
        if tool == "neyvia.notes.write" and args.get("path"):
            from .neyvia_notes_tools import _note_path
            path = _note_path(service.bus.root, args["path"])[1]
        elif tool == "workspace.write" and str(args.get("path") or "").strip():
            from .file_links import own_spelling
            root = _serving(_run_registry(service, run), tool, args).root  # the project it works in, or the run's own folder
            path = root / Path(str(own_spelling(root, args["path"])).strip()).expanduser()
            path.relative_to(root)  # nothing outside the workspace is opened, not even looked at: the tool refuses it
            path = path.resolve()
            path.relative_to(root)
        if path is None or not path.exists():
            return args, path, True, ""
        if not path.is_file() or path.stat().st_size > REPLACE_BYTES:
            return args, None, False, ""
        modified, data = str(path.stat().st_mtime_ns), path.read_bytes()
    except (OSError, ValueError, RuntimeError):
        return args, None, False, ""  # the tool says itself what is wrong with this path
    digest = hashlib.sha256(data).hexdigest()
    last = _written_before(service, run, os.path.normcase(str(path))) if data else []
    own = not data or digest in last
    if args.get("mode") == "append" or args.get("expectedModified") or args.get("expectedSha256"):
        return args, path, own, ""
    if own:
        return {**args, **({"expectedSha256": digest} if tool == "workspace.write" else {"expectedModified": modified})}, path, True, ""
    return args, path, False, (
        f"{path.name} " + ("was changed after this routine last wrote it" if last else "already has text that this routine did not write")
        + ", so it was left as it is. Rename or move it and press Go on, or let this step "
        + ("add to the note." if tool == "neyvia.notes.write" else "write elsewhere."))


def _remember_write(service, run: dict, path: Path, whole: bool, result: dict) -> None:
    """Note what this routine just wrote, so its next run may replace it; a file with anyone else's text is not its own."""
    answer = result.get("result") if isinstance(result.get("result"), dict) else result
    key, store = os.path.normcase(str(path)), _written_files(service, run)
    try:
        modified, digest = str(path.stat().st_mtime_ns), hashlib.sha256(path.read_bytes()).hexdigest()
        same = digest == answer["sha256"] if answer.get("sha256") else modified == answer.get("modified")
        with _LOCK:
            files = dict((_read(store, {}) or {}).get("files") or {})
            files.pop(key, None)
            if whole and same:  # not when somebody saved it again in between
                files[key] = digest
            store.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(store, {"workflowId": run["workflowId"], "files": dict(list(files.items())[-500:])})
    except OSError:
        pass  # the step is done; the next run then keeps this file and says so


def _execute_step(service, run: dict, index: int, dispatch) -> None:
    from . import neyvia_manuals as manuals
    step = run["workflow"]["steps"][index]
    state = run["steps"][index]
    context = _context(service, run)
    attempt = len(state["attempts"]) + 1
    started = time.monotonic()
    run["authority"] = authority_now(service.bus.root, run.get("authority"))  # Danger mode may have been switched off since the last step
    guarded = _guarded(dispatch, run, f"step {index + 1} ({step['id']})", service.bus.root)
    observation, written, whole, kept = None, None, False, ""
    if step["kind"] == "tool":
        if not _allowed_tool(step["tool"]):
            raise StepRefused(f"{step['tool']} is not a workflow tool" + (f"; {_never_reason(step['tool'])}" if _never(step["tool"]) else ""))
        args = _placed_args(step["tool"], resolve(step.get("args") or {}, context), context["workspace"])
        if step["tool"] == "python.kernel" and not args.get("session"):
            args["session"] = _kernel_session(run)  # the routine's own kernel, stopped when the run ends
        if step["tool"] in JOB_TOOLS:
            result = _image_job(service, run, step["tool"], args, guarded)
        else:
            if step["tool"].removeprefix("neyvia.") == "workspace.write" and "content" in args and not isinstance(args["content"], str):
                args["content"] = json.dumps(args["content"], indent=2, ensure_ascii=False, default=str) + "\n"  # an object resolves to a JSON file
            if step["tool"] in {"neyvia.notes.write", "workspace.write"}:
                args, written, whole, kept = _repeated_write(service, run, step["tool"], args)
            from .cl.workflow_effects import ROUTINE_OBSERVERS, routine_snapshot, routine_verify
            observed = step["tool"] in ROUTINE_OBSERVERS
            read = lambda tool, arguments: _own_result(tool, dispatch(tool, arguments))  # noqa: E731 - the observer's own reads
            if observed:
                try:
                    before = routine_snapshot(service.bus.root, read, step["tool"], args)
                except Exception as error:  # noqa: BLE001 - an effect that cannot be observed does not run
                    raise StepRefused(f"{step['tool']} did not run: its effect could not be observed ({str(error)[:300]})") from error
            result = _own_result(step["tool"], guarded(step["tool"], args))
            if observed:
                observation = routine_verify(service.bus.root, read, step["tool"], args, result, before)
    elif step["kind"] == "procedure":
        arguments = {"id": step["manual"], "procedure": step["procedure"], "inputs": resolve(step.get("inputs") or {}, context)}
        if step.get("chapter"):
            arguments["chapter"] = step["chapter"]
        authority = (run.get("authority") or {}).get("access")
        calling = CALLING_ACCESS.set(authority if authority in ACCESS else "read-only")
        try:
            result = manuals.call(service, "manual.run", arguments, dispatcher=lambda tool, a, action_id="": guarded(tool, a), registry=dispatch.registry)
        finally:
            CALLING_ACCESS.reset(calling)
        if guarded.refused:
            raise guarded.refused[0]  # the runner caught it and answered with a failed run
        if isinstance(result, dict) and result.get("status") == "judge":
            raise RuntimeError("The procedure stopped at a judgement that needs a decision; workflows run decision-free procedures")
        if isinstance(result, dict) and result.get("ok") is False:
            raise RuntimeError(str(result.get("error") or "The procedure did not complete"))
    elif step["kind"] == "agent":
        result = _agent_turn(service, run, step, context, attempt)
    else:
        result = {"value": _lookup(step["path"], context) if not step["path"].startswith("{{") else resolve(step["path"], context)}
    if isinstance(result, dict) and result.get("ok") is False and isinstance(result.get("error"), str) and result["error"].strip():
        from .model_capacity import is_capacity
        if is_capacity(result["error"]):
            raise RuntimeError(result["error"])  # the capacity branch waits instead of spending the retry budget
    elapsed = int((time.monotonic() - started) * 1000)
    state["elapsedMs"] = int(state.get("elapsedMs") or 0) + elapsed
    state["tokens"] = int(state.get("tokens") or 0) + _tokens_of(result)
    receipt = Path(run["folder"]) / f"{index + 1:02d}-{step['id']}.json"
    try:
        atomic_write_json(receipt, {"step": step, "attempt": attempt, "result": result, "elapsedMs": elapsed, "at": _now(), "workFolder": context["workspace"],
                                    **({"observer": observation} if observation is not None else {})})
        state["receiptPath"] = str(receipt)
    except (OSError, TypeError, ValueError):
        state["receiptPath"] = None
    encoded = json.dumps(result, ensure_ascii=False, default=str)
    state["result"] = result if len(encoded) <= RESULT_CHARS else {"truncated": True, "chars": len(encoded), "head": encoded[:RESULT_CHARS], "receiptPath": state["receiptPath"]}
    said = _said(result)
    if said and kept and (result.get("status") == "conflict" or (result.get("failure") or {}).get("exceptionType") == "FileExistsError"):
        said = kept  # the same refusal, told to a person instead of to the program that called the tool
    if observation is not None:
        state["observer"] = observation
        if not observation["passed"] and said:  # the tool says itself what went wrong; part of it may have happened: never retried
            raise StepRefused(said if said == kept else f"{step['tool']} did not complete: {said}")
        if not observation["passed"]:  # the effect may have happened: never retried, the owner reads the observation
            raise StepRefused(f"{step['tool']} ran but its effect was not observed: {observation['expectation']}"
                              + (f" ({observation['observerTool']}: {observation['reason']})" if observation.get("reason") else f" ({observation['observerTool']})"))
    if written is not None and isinstance(result, dict) and result.get("ok") is True:
        _remember_write(service, run, written, whole, result)
    verdict = evaluate_check(step["check"], result, context, service.bus.root)
    state["check"] = verdict
    if not verdict["passed"] and isinstance(result, dict) and result.get("status") == "approval_required":
        raise StepRefused(f"{step.get('tool') or step['id']} has not run: {verdict.get('reason') or _not_done(result, {})}")  # a retry only asks again
    if not verdict["passed"]:
        tool_error = said or (result.get("error") if isinstance(result, dict) and isinstance(result.get("error"), str) else "")
        if tool_error and tool_error == kept:
            raise RuntimeError(kept)
        if refused := _not_done(result, step["check"]):  # the step's own check was never reached, so nothing is said about it
            raise RuntimeError("The tool did not do this step" + (": " + " ".join(tool_error.split())[:450] if tool_error else refused.removeprefix("the tool did not do this step")))
        raise RuntimeError(f"Check failed: {verdict['op']} {verdict.get('path') or ''} (observed {verdict.get('observed')!r}" + (f", wanted {verdict.get('value')!r})" if "value" in step["check"] else ")") + (f"; {verdict['reason']}" if verdict.get("reason") else "") + (f"; the tool said: {tool_error[:450]}" if tool_error else ""))
    run["results"][state["save"]] = result


def _execute(service, run_id: str, dispatch) -> dict:
    run = load_run(service, run_id)
    key = _stop_key(service, run_id)
    try:
        run.update(status="running", error=None, worker=this_worker())
        save_run(service, run)
        deadline = time.monotonic() + (run.get("maxSeconds") or 7200)
        for index, step in enumerate(run["workflow"]["steps"]):
            state = run["steps"][index]
            if state["status"] == "completed":
                continue
            with _held(service, run_id):  # a Stop comes before this step or while it runs, and is seen either way
                if _stopped(service, run):
                    run.update(status="stopped", resumeFrom=index, current=None, endedAt=_now())
                    save_run(service, run)
                    return run
                state.update(status="running", startedAt=state.get("startedAt") or _now(), error=None, waiting=None)
                run["current"] = index
                save_run(service, run)
            while True:
                try:
                    _execute_step(service, run, index, dispatch)
                    state.update(status="completed", endedAt=_now(), waiting=None)
                    save_run(service, run)
                    break
                except Exception as exc:  # noqa: BLE001 - every failure is classified below
                    message = str(exc)[:600] or type(exc).__name__
                    if isinstance(exc, StepCutOff) and step.get("optional") and not exc.person and not _stopped(service, run):
                        state.update(status="skipped", error=message.removesuffix(" Look at what is there, then press Go on."), waiting=None, endedAt=_now())
                        save_run(service, run)
                        break
                    if isinstance(exc, StepCutOff) and not _stopped(service, run):  # a retry would be a second agent on half-done work
                        state.update(status="pending", error=message, waiting=None, cutOff=True)
                        run.update(status="stopped", error=f"Step {index + 1} ({step.get('title') or step['id']}): {message}", resumeFrom=index,
                                   current=None, endedAt=_now(), stopRequested=exc.person)
                        save_run(service, run)
                        return run
                    if isinstance(exc, StepRefused):  # beyond the run's access, or an effect not observed: never retried
                        state["attempts"].append({**attempt_record(1, 0, message), "kind": "refused"})
                        state.update(status="failed", error=message, endedAt=_now())
                        run.update(status="failed", error=f"Step {index + 1} ({step.get('title') or step['id']}): {message}", resumeFrom=index, current=None, endedAt=_now())
                        save_run(service, run)
                        return run
                    if _stopped(service, run):
                        state.update(status="pending", error=message, waiting=None)
                        run.update(status="stopped", resumeFrom=index, current=None, endedAt=_now())
                        save_run(service, run)
                        return run
                    capacity = is_capacity(message) or (hasattr(exc, "status_code") and is_capacity(message, status=getattr(exc, "status_code", None)))
                    if capacity:
                        waits = sum(1 for a in state["attempts"] if a.get("kind") == "capacity") + 1
                        waited = sum(float(a.get("delaySeconds") or 0) for a in state["attempts"] if a.get("kind") == "capacity")
                        delay = capacity_wait(waits, waited)
                        if delay is None:  # the shared wait budget is spent: hold the run where Resume continues it
                            held = str(CapacityBudgetExhausted(message, attempts=waits, waited=waited)).replace("this chat", "this run")
                            state.update(status="pending", waiting=None, error=held)
                            run.update(status="stopped", resumeFrom=index, current=None, endedAt=_now(), error=f"Step {index + 1} ({step['title']}): {held}")
                            save_run(service, run)
                            return run
                        state["attempts"].append({**attempt_record(waits, delay, message), "kind": "capacity"})
                        state["waiting"] = {"kind": "capacity", "until": time.time() + delay, "seconds": delay, "attempt": waits,
                                            "text": progress_text(delay, waits, model=str(step.get("model") or ""))}
                        run["status"] = "waiting_capacity"
                        save_run(service, run)
                        if not wait_until(delay, lambda: _stopped(service, run)):
                            state.update(status="pending", waiting=None)
                            run.update(status="stopped", resumeFrom=index, current=None, endedAt=_now())
                            save_run(service, run)
                            return run
                        state["waiting"] = None
                        run["status"] = "running"
                        save_run(service, run)
                        continue
                    budget = int((step.get("retry") or {}).get("max", 1))
                    failures = sum(1 for a in state["attempts"] if a.get("kind") == "failure")
                    state["attempts"].append({**attempt_record(failures + 1, 0, message), "kind": "failure"})
                    if failures < budget and time.monotonic() < deadline:
                        state.update(status="retrying", error=message)
                        save_run(service, run)
                        if not wait_until(min(2.0 * (failures + 1), 10.0), lambda: _stopped(service, run)):
                            state.update(status="pending")
                            run.update(status="stopped", resumeFrom=index, current=None, endedAt=_now())
                            save_run(service, run)
                            return run
                        state["status"] = "running"
                        continue
                    if step.get("optional"):
                        state.update(status="skipped", error=message, endedAt=_now())
                        save_run(service, run)
                        break
                    state.update(status="failed", error=message, endedAt=_now())
                    run.update(status="failed", error=f"Step {index + 1} ({step['title']}): {message}", resumeFrom=index, current=None, endedAt=_now())
                    save_run(service, run)
                    return run
            if time.monotonic() > deadline and index + 1 < len(run["workflow"]["steps"]):
                run.update(status="failed", error="The run's time budget ended before the next step", resumeFrom=index + 1, current=None, endedAt=_now())
                save_run(service, run)
                return run
        context = _context(service, run)
        outputs = {}
        for name, template in (run["workflow"].get("outputs") or {}).items():
            try:
                outputs[name] = resolve(template, context)
            except KeyError as exc:
                outputs[name] = {"error": str(exc)}
        run.update(status="completed", outputs=outputs, resumeFrom=None, current=None, endedAt=_now())
        save_run(service, run)
        return run
    finally:
        if run.get("status") in FINAL_STATES:
            _stop_kernel(dispatch, run)
        with _LOCK:
            _ACTIVE.pop(key, None)
            _STOPS.discard(key)


def launch(service, run: dict, *, background: bool, registry=None) -> dict:
    key = _stop_key(service, run["runId"])
    dispatch = _dispatcher(service, registry if registry is not None else _run_registry(service, run))
    from .chat_sharing import chat_of, for_this_chat
    work = for_this_chat(service.bus.root, _execute, run.get("askedFor") or chat_of(service.bus.root, run.get("sessionId")))
    with _LOCK:
        existing = _ACTIVE.get(key)
        if existing is not None and existing.is_alive():
            thread, reattached = existing, True
        else:
            thread, reattached = threading.Thread(target=work, args=(service, run["runId"], dispatch), daemon=True, name="workflow-" + run["runId"][:8]), False
            _ACTIVE[key] = thread
            thread.start()  # claimed and started under the lock: two launches of one run never get two workers
    if background:
        return {"ok": True, "run": load_run(service, run["runId"]), **({"reattached": True} if reattached else {})}
    thread.join()
    finished = load_run(service, run["runId"])
    return {"ok": finished["status"] == "completed", "run": finished, **({"error": finished.get("error")} if finished.get("error") else {})}


def start(service, *, workflow: dict | None = None, identity: str | None = None, inputs: dict | None = None, session_id: str = "",
          request_id: str = "", wait: bool = False, max_seconds: int = 7200, registry=None, authority: dict | None = None, folder: str = "") -> dict:
    document = workflow if isinstance(workflow, dict) and workflow.get("steps") else load_workflow(service, identity or "")
    run = new_run(service, document, inputs, session_id=session_id, request_id=request_id, max_seconds=max_seconds, authority=authority, folder=folder,
                  registry=registry if registry is not None else _dispatcher(service).registry)
    if run["status"] in FINAL_STATES:
        return {"ok": run["status"] == "completed", "run": run, "replayed": True}
    if worker_place(run.get("worker")) == "elsewhere":  # asked again while another program of this PC works on it
        return {"ok": True, "run": run, "reattached": True}
    # Asked again after a restart cut it off (a schedule, a Night Shift worker): a step that had begun may have done its work
    # already, so it is not done again by itself. One that had not begun anything starts now.
    if cut := _cut_off(service, run["runId"], begun=True):
        return {"ok": False, "run": cut, "replayed": True, **({"error": cut["error"]} if cut.get("error") else {})}
    return launch(service, run, background=not wait, registry=registry)


def _stranded(service, run: dict) -> bool:
    """Live on disk but nothing works on it, in this process or another: the service restarted while it ran."""
    with _LOCK:
        thread = _ACTIVE.get(_stop_key(service, run["runId"]))
    return run["status"] in LIVE_STATES and (thread is None or not thread.is_alive()) and worker_place(run.get("worker")) != "elsewhere"


def _cut_off(service, run_id: str, *, begun: bool = False) -> dict | None:
    """Show a run that a restart cut off as stopped, with Resume; the run, or None when it was not cut off. ``begun``: only
    one of which a step had begun."""
    with _held(service, run_id):
        run = load_run(service, run_id)
        if not _stranded(service, run) or begun and not any(state.get("startedAt") for state in run["steps"]):
            return None
        at = lambda found: next((f"step {i + 1} ({state['title']})" for i, state in enumerate(run["steps"]) if found(state)), "")  # noqa: E731
        if working := at(lambda state: state["status"] in {"running", "retrying"} and not state.get("waiting")):
            rest = (f", and {working} may have done part of its work. Look at what is there, then press Go on: the routine goes "
                    "on with that step.")
        else:
            rest = ". Press Go on, and it goes on" + (f" with {left}." if (left := at(lambda state: state["status"] != "completed")) else ".")
        asked, worked = run.get("stopRequested"), run.get("updatedAt")
        _interrupt(run, RESTART_STOP + rest)
        run["endedAt"] = worked or run["endedAt"]
        if asked:  # the person had pressed Stop: it is their stop, and nobody else resumes it
            run.update(stopRequested=True, error=None)
        save_run(service, run)
    _let_go(service, run)
    return run


def settle_cut_off(service) -> int:
    """After a restart: every routine that was at work when Neyvia stopped is shown as stopped, and waits for the person's
    Resume. Answers how many another program of this PC still works on (an old service that is ending): look again later."""
    elsewhere = 0
    for row in _run_rows(service):
        if row["status"] not in LIVE_STATES:
            continue
        try:
            place = worker_place(load_run(service, row["runId"]).get("worker"))
            elsewhere += place == "elsewhere"
            if place == "gone":  # one of this process is at work, or about to be
                _cut_off(service, row["runId"])
        except Exception:  # noqa: BLE001 - one damaged run never holds up the others
            log.exception("Routine run %s could not be shown as stopped", row.get("runId"))
    _BEGUN.add(str(service.bus.root))
    return elsewhere


def _settled(service, run: dict) -> dict:
    """A run as somebody who looks at it gets it: the program that worked on it may have ended since Neyvia started (an
    agent's own tools end with their chat), and then it is stopped, with Resume. While Neyvia starts, one that waited with
    an agent's step is left alone: ``begin_waiting`` may go on with it. An agent's own program never sees that start, so
    there it is left alone for as long as ``begin_waiting`` would still take it."""
    if run.get("status") not in LIVE_STATES or worker_place(run.get("worker")) != "gone":
        return run
    try:
        from .connected_sessions.runs import RESUME_WINDOW_SECONDS
        step = next((step for step, state in zip(run["workflow"]["steps"], run["steps"]) if state["status"] != "completed"), {})
        left = datetime.fromisoformat(str(run["updatedAt"]).replace("Z", "+00:00")).timestamp()
        if step.get("kind") == "agent" and str(service.bus.root) not in _BEGUN and time.time() - left <= RESUME_WINDOW_SECONDS:
            return run
        return _cut_off(service, run["runId"]) or load_run(service, run["runId"])
    except Exception:  # noqa: BLE001 - a run that cannot be settled now is shown as it is
        log.exception("Routine run %s could not be shown as stopped", run.get("runId"))
        return run


def _interrupt(run: dict, reason: str) -> None:
    index = next((i for i, s in enumerate(run["steps"]) if s["status"] != "completed"), None)
    for state in run["steps"]:
        if state["status"] in {"running", "retrying"}:
            state.update(status="pending", cutOff=not state.get("waiting") or None, waiting=None, endedAt=None)
    run.update(status="stopped", resumeFrom=index, current=None, endedAt=_now(), error=reason, stopRequested=False)


def stop(service, run_id: str) -> dict:
    with _held(service, run_id):
        _STOPS.add(_stop_key(service, run_id))
        run = load_run(service, run_id)
        if _stranded(service, run):
            _interrupt(run, "The service restarted while this run was working; Resume continues from the step that did not finish")
            save_run(service, run)
            _let_go(service, run)
        elif run["status"] in LIVE_STATES:
            run["stopRequested"] = True
            save_run(service, run)
    return {"ok": True, "run": run}


def begin_waiting(service) -> list[str]:
    """After a restart: the routines whose agent step still waited for room go on with that step, once each. Its agent
    certainly got nothing, and nothing else of the step ran. One whose agent works on without Neyvia (Codex's own server)
    follows that same turn again. Any other cut-off routine waits for the person's Go on."""
    from .connected_sessions.runs import ACTIVE_STATES, RESUME_WINDOW_SECONDS, never_sent, restart_interrupted
    broker, begun = service.broker(), []
    for run in list_runs(service, limit=100):
        try:
            if run.get("stopRequested") or not _stranded(service, run):
                continue
            index = next((i for i, state in enumerate(run["steps"]) if state["status"] != "completed"), None)
            step = run["workflow"]["steps"][index] if index is not None else {}
            if step.get("kind") != "agent" or run["steps"][index]["status"] not in {"running", "retrying"}:
                continue
            turn = _earlier_turn(broker, run, step, run["steps"][index], len(run["steps"][index]["attempts"]) + 1)
            at_work = turn is not None and bool(turn.get("detachedHost")) and turn["state"] in {*ACTIVE_STATES, "completed"} and not never_sent(turn)
            if turn is None or not at_work and (run.get("begunAgain") or not broker.get_run(turn["runId"]).get("neverSent")):
                continue
            broker._host_check(turn.get("sessionId") or turn.get("pendingSessionId"))  # another PC's data: it may be working on it
            left = datetime.fromisoformat(str(run["updatedAt"]).replace("Z", "+00:00")).timestamp()
            access = authority_now(service.bus.root, run.get("authority")).get("access")
            now = None if (run.get("authority") or {}).get("via") else chat_access(service, run.get("sessionId") or "")
            if (not at_work and (not restart_interrupted(turn) or time.time() - left > RESUME_WINDOW_SECONDS) or access not in ACCESS
                    or now is not None and ACCESS.index(now) < ACCESS.index(access)  # the chat may do less by now: the person decides
                    or access_problems(run["workflow"], access, _dispatcher(service).registry, service)):
                continue
            run["steps"][index].update(status="pending", waiting=None, error=None)
            run.update(status="queued", error=None, worker=this_worker(), **({} if at_work else {"begunAgain": _now()}))
            save_run(service, run)
            launch(service, run, background=True)
            begun.append(run["runId"])
        except Exception:  # noqa: BLE001 - one routine that cannot go on keeps its Resume and never holds up the others
            import logging
            logging.getLogger(__name__).exception("Routine %s could not begin its step again", run.get("runId"))
    return begun


STILL_WORKING = "This routine is still working, so it was not started a second time. You can go on with it once it has stopped."


def _may_have_gone_out(run: dict) -> str:
    """Why an agent may not let a routine go on by itself: the step that was cut off may have sent or changed something already,
    and would do it once more. "": the person asks, or that step only reads, or replaces nothing but what it wrote itself."""
    if (_CALLER.get() or {}).get("by") != "agent":
        return ""
    index = next((i for i, state in enumerate(run["steps"]) if state["status"] != "completed"), None)
    step = run["workflow"]["steps"][index] if index is not None else {}
    if index is None or not run["steps"][index].get("cutOff") or step.get("kind") not in {"tool", "procedure"} or (
            step["kind"] == "tool" and (step["tool"] in {"neyvia.notes.write", "workspace.write"} or tool_access(step["tool"], step.get("args")) == "read-only")):
        return ""
    return (f"Step {index + 1} ({step.get('title') or step['id']}) was cut off and may already have done its work, so only the person can let "
            "this routine go on. They look at what is there, then press Go on.")


def resume(service, run_id: str, *, wait: bool = False, registry=None) -> dict:
    run = load_run(service, run_id)
    key = _stop_key(service, run_id)
    with _LOCK:
        thread = _ACTIVE.get(key)
    if thread is not None and thread.is_alive():
        if run["status"] in FINAL_STATES:  # it saved its final state and is about to exit; Resume right after Stop waits for that
            thread.join(5)
        if thread.is_alive():
            return {"ok": False, "run": run, "error": STILL_WORKING}
    run = load_run(service, run_id)  # what its worker saved last
    with _LOCK:
        _STOPS.discard(key)
    if _stranded(service, run):
        _interrupt(run, "The service restarted while this run was working")
    if run["status"] == "completed":
        return {"ok": True, "run": run, "replayed": True}
    if run["status"] not in {"failed", "stopped"}:
        return {"ok": False, "run": run, "error": "Only a failed or stopped run can be resumed"}
    if unsure := _may_have_gone_out(run):
        return {"ok": False, "run": run, "error": unsure}
    # Resume runs with the authority its schedule or Night Shift hand-off pinned, else with that of the run's own chat, read
    # again now: a chat switched to Read-only since does not resume writers, whoever presses Resume.
    recorded = authority_now(service.bus.root, run.get("authority"))
    pinned = recorded.get("via") and recorded.get("access") in ACCESS
    if pinned:
        access = _callers_access(service, run.get("sessionId") or "")
        if access and ACCESS.index(access) < ACCESS.index(recorded["access"]) and not _works_on(service, _grant(service, run.get("requestId") or "") or {}, CALLING_CHAT.get()):
            return {"ok": False, "run": run, "error": f"This routine was set to run with {needs(recorded['access'])}, and you have {needs(access)}, so only the "
                    "person can let it go on. Nothing was started. They press Go on in the routine."}
    authority = dict(recorded) if pinned else resolve_authority(service, operation="resume", session_id=run.get("sessionId") or "")
    refused = access_problems(run["workflow"], authority["access"], registry if registry is not None else _dispatcher(service).registry, service)
    if refused:
        return {"ok": False, "run": run, "error": refusal(refused, authority), "authority": authority}
    from .caller_paths import standing_folder, work_folder
    # A run from before its folder was kept goes on in the project of its chat, where the person looks for it.
    run["workFolder"] = str(standing_folder(run["workFolder"]) if run.get("workFolder") else work_folder(service, run.get("sessionId"), person=True))
    run["authority"] = authority
    for state in run["steps"]:
        state.pop("cutOff", None)
        if state["status"] in {"failed", "running", "retrying", "skipped"}:
            state.update(status="pending", error=None, waiting=None, endedAt=None)
    run.update(status="queued", stopRequested=False, error=None, endedAt=None, resumedAt=_now(), resumes=int(run.get("resumes") or 0) + 1,
               worker=this_worker())
    with _held(service, run_id):
        now = load_run(service, run_id)  # another program of this PC may have resumed it since the look above
        if now["status"] in LIVE_STATES and worker_place(now.get("worker")) == "elsewhere":
            return {"ok": False, "run": now, "error": STILL_WORKING}
        save_run(service, run, again=True)
    return launch(service, run, background=not wait, registry=registry)


# ---------------------------------------------------------------- drafting

DRAFT_SCHEMA = {"type": "object", "additionalProperties": False,
                "required": ["id", "title", "description", "inputs", "steps", "outputs", "needsPerson"],
                "properties": {"id": TEXT, "title": TEXT, "description": TEXT,
                               "inputs": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["name", "type", "description", "defaultJson"],
                                                                       "properties": {"name": TEXT, "type": {"type": "string", "enum": ["string", "number", "integer", "boolean"]}, "description": TEXT, "defaultJson": TEXT}}},
                               "steps": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                                      "required": ["id", "title", "kind", "tool", "argsJson", "manual", "procedure", "app", "prompt", "checkOp", "checkPath", "checkValueJson", "save", "retryMax", "why"],
                                                                      "properties": {"id": TEXT, "title": TEXT, "kind": {"type": "string", "enum": list(STEP_KINDS)}, "tool": TEXT, "argsJson": TEXT,
                                                                                     "manual": TEXT, "procedure": TEXT, "app": TEXT, "prompt": TEXT,
                                                                                     "checkOp": {"type": "string", "enum": list(CHECK_OPS)}, "checkPath": TEXT, "checkValueJson": TEXT,
                                                                                     "save": TEXT, "retryMax": {"type": "integer"}, "why": TEXT}}},
                               "outputs": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["name", "template"], "properties": {"name": TEXT, "template": TEXT}}},
                               "needsPerson": {"type": "array", "items": TEXT}}}


def tool_catalog(service, registry=None, *, names=DRAFT_TOOLS, access: str | None = None) -> list[dict]:
    """The tools a drafted workflow may call: name, what it does, its arguments (compact), from the live registry. With an
    access level, only the tools a routine with that access may run (the Full-access tools join under Full access)."""
    if access is not None:
        names = tuple(name for name in (*names, *(FULL_TOOLS if access == "full-access" else ()))
                      if tool_access(name) != "never" and ACCESS.index(tool_access(name)) <= ACCESS.index(access))
    from .native_tools import NativeToolSpec
    from .neyvia_workspace_tools import tool_specs
    specs = {spec.name: spec for spec in tool_specs(NativeToolSpec, service.bus.root)}
    if registry is None:  # the registry's own natives (notes, files, PDF, history, kernel ...) are routine tools too
        registry = _dispatcher(service).registry
    if registry is not None:
        for name, spec in (getattr(registry, "_specs", {}) or {}).items():
            specs.setdefault(name, spec)
    rows = []
    for name in names:
        spec = specs.get(name)
        if spec is None:
            continue
        schema = getattr(spec, "input_schema", None) or {}
        properties = schema.get("properties") or {}
        rows.append({"tool": name, "does": str(getattr(spec, "description", ""))[:220],
                     "args": {key: _compact_type(value) for key, value in list(properties.items())[:14]},
                     "required": list(schema.get("required") or [])})
    return rows


def _compact_type(schema) -> str:
    if not isinstance(schema, dict):
        return "any"
    if "enum" in schema:
        return "|".join(str(v) for v in schema["enum"][:8])
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = "/".join(str(k) for k in kind)
    if kind == "array":
        return "[" + _compact_type(schema.get("items") or {}) + "]"
    return str(kind or "any")


def match_starter(service, text: str) -> dict | None:
    words = set(re.findall(r"[a-z0-9]+", str(text or "").lower()))
    best, score = None, 0
    for row in list_workflows(service):
        document = load_workflow(service, row["id"])
        triggers = [t.lower() for t in (document.get("triggers") or [])]
        hits = sum(1 for trigger in triggers if set(trigger.split()) <= words)
        if hits > score:
            best, score = document, hits
    return best if score else None


def _draft_prompt(text: str, catalog: list[dict], procedures: list[dict], problems: list[str] | None, previous: dict | None) -> str:
    lines = ["Design a reusable Neyvia workflow for this job, as JSON for the schema.",
             "A workflow is an ordered list of steps. Step kinds: tool (one Neyvia tool with args), procedure (a CL manual procedure), agent (one harness turn: app codex|claude-code|opencode|neyvia with a prompt; use it only for open-ended work a tool cannot do), check (an assertion on an earlier result).",
             "Pass data between steps with templates inside strings: {{inputs.<name>}} for a declared input, {{results.<save>.<path>}} for a field of an earlier step's result (save names the step's result; a tool result is the tool's JSON), {{run.folder}} for this run's receipt folder, {{workspace}} for the folder the run works in: the project of the chat it is started from. A relative path means that folder too; never write out a full path of it. A step whose tool answers ok false is not done and stops the run.",
             "Every step has a check on its own result: checkOp exists|truthy|eq|contains|gte|file with checkPath (dotted path into the result, empty for the whole result) and checkValueJson (JSON value for eq/contains/gte, else \"\").",
             "argsJson is the JSON object of the tool's arguments (\"{}\" when none); unused fields are \"\". retryMax is 0-3. why says in one line what the step contributes.",
             "Prefer tools over agents, few steps over many, real checks (a file exists, a count is at least N, ok is true) over trivial ones. Declare every value the person should choose as an input with a sensible default (defaultJson is the JSON default, \"\" when none).",
             "The workflow runs again and again. A step that writes a note or file under the same path replaces only what this workflow wrote itself; a file the person wrote or changed is kept and the step fails. To add to a note on every run use mode \"append\"; to keep one per run, put the date or another changing value in the path.",
             "Do not invent tools or arguments: use only the catalogue below with its argument names. List in needsPerson anything the job needs that no tool here can do.",
             "", "JOB: " + text.strip(), "", "TOOL CATALOGUE:"]
    for row in catalog:
        args = ", ".join(f"{key}:{kind}" + ("*" if key in row["required"] else "") for key, kind in row["args"].items())
        lines.append(f"- {row['tool']} — {row['does']} Args: {args or 'none'}")
    if procedures:
        lines.append("")
        lines.append("CL PROCEDURES (kind procedure; manual and procedure fields):")
        for row in procedures[:40]:
            lines.append(f"- {row['manual']} / {row['procedure']} — {row['goal'][:160]} Inputs: {', '.join(row['inputs']) or 'none'}")
    if problems:
        lines.append("")
        lines.append("YOUR PREVIOUS DRAFT WAS REFUSED FOR THESE REASONS; fix every one and return the whole corrected workflow:")
        lines.extend("- " + problem for problem in problems)
        lines.append("PREVIOUS DRAFT: " + json.dumps(previous, ensure_ascii=False)[:12000])
    return "\n".join(lines)


def _procedure_catalog(service, registry=None, *, access: str | None = None) -> list[dict]:
    """The manual procedures a draft may use; with an access level, only those whose tools that access covers."""
    rows, covered = [], {}
    try:
        from . import neyvia_manuals as manuals
        for record in manuals.records():
            try:
                _, _, data = manuals.get_manual(record["id"], service.bus.root / ".neyvia")
            except Exception:  # noqa: BLE001
                continue
            if data.get("id") in {"remote", "manuals-next"}:
                continue
            for chapter_id, chapter in data.get("chapters", {}).items():
                for name, procedure in (chapter.get("procedures") or {}).items():
                    if any("judge" in step for step in procedure.get("steps", [])):
                        continue
                    tools = {chapter["actions"][step["action"]]["tool"] for step in procedure.get("steps", []) if "action" in step}
                    for tool in tools - covered.keys() if access is not None else ():
                        covered[tool] = not _access_problem(name, tool, {}, access, registry)
                    if not all(covered.get(tool, True) for tool in tools):
                        continue
                    rows.append({"manual": data["id"], "chapter": chapter_id, "procedure": name, "goal": procedure.get("goal", ""),
                                 "inputs": list((procedure.get("inputs") or {}).get("properties", {}))})
    except Exception:  # noqa: BLE001 - drafting works without the manual catalogue
        return rows
    return rows


def _name(value: str) -> str:
    """An input, save or output name as written (camelCase kept), with only word characters."""
    return (re.sub(r"[^\w]", "_", str(value or "")).strip("_") or "value")[:40]


BARE_TEMPLATE = re.compile(r"(?<=[:\[,])(\s*)(\{\{[^}]+\}\})(?=\s*[,}\]])")


def _from_draft(answer: dict) -> dict:
    def loads(raw, default):
        if not isinstance(raw, str) or not raw.strip():
            return default
        try:
            return json.loads(raw)
        except ValueError:
            try:  # a model often writes "offline": {{inputs.offline}}; the template is a string until it resolves
                return json.loads(BARE_TEMPLATE.sub(lambda m: m.group(1) + '"' + m.group(2) + '"', raw))
            except ValueError:
                return default
    inputs = {}
    for row in answer.get("inputs") or []:
        field = {"type": row["type"], "description": row.get("description", "")}
        default = loads(row.get("defaultJson"), None)
        if default is not None:
            field["default"] = default
        inputs[_name(row["name"])] = field
    steps = []
    for row in answer.get("steps") or []:
        step = {"id": _slug(row["id"], "step", 40), "title": row["title"], "kind": row["kind"], "why": row.get("why", ""),
                "retry": {"max": max(0, min(3, int(row.get("retryMax") or 0)))}}
        if row.get("save"):
            step["save"] = _name(row["save"])
        check = {"op": row.get("checkOp") or "exists"}
        if row.get("checkPath"):
            check["path"] = row["checkPath"]
        if check["op"] in {"eq", "contains", "gte"}:
            check["value"] = loads(row.get("checkValueJson"), row.get("checkValueJson"))
        step["check"] = check
        if row["kind"] == "tool":
            step["tool"] = row.get("tool", "")
            step["args"] = loads(row.get("argsJson"), {}) or {}
            if not isinstance(step["args"], dict):
                step["args"] = {}
        elif row["kind"] == "procedure":
            step["manual"], step["procedure"] = row.get("manual", ""), row.get("procedure", "")
            step["inputs"] = loads(row.get("argsJson"), {}) or {}
        elif row["kind"] == "agent":
            step["app"] = row.get("app") or "neyvia"
            step["prompt"] = row.get("prompt", "")
            args = loads(row.get("argsJson"), {}) or {}
            for key in ("folder", "model", "permissionMode"):
                if isinstance(args, dict) and args.get(key):
                    step[key] = args[key]
        else:
            step["path"] = row.get("checkPath") or row.get("argsJson") or ""
            if step["path"]:
                step["check"] = {**check, "path": "value"}  # the source is step.path; the check reads the value it produced
        steps.append(step)
    return normalize_workflow({"id": answer.get("id") or answer.get("title"), "title": answer.get("title") or "Routine", "description": answer.get("description", ""),
                               "inputs": inputs, "steps": steps, "outputs": {_name(o["name"]): o["template"] for o in (answer.get("outputs") or []) if o.get("name")},
                               "needsPerson": [item for item in (answer.get("needsPerson") or []) if isinstance(item, str) and item.strip()]})


def _decide_with_capacity(root: Path, prompt: str, schema: dict, *, model: str, timeout: float, cancelled: Callable[[], bool] | None = None, max_wait: float = 300.0) -> dict:
    """Autopilot's bounded judgement function, waiting out a model at capacity instead of failing the draft."""
    from .autopilot_model import decide
    waited, attempt = 0.0, 0
    while True:
        try:
            return decide(prompt, schema, root, model=model, timeout=timeout, reasoning_effort="medium")
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            if not is_capacity(message) or waited >= max_wait:
                raise
            attempt += 1
            delay = min(wait_seconds(attempt), max_wait - waited)
            waited += delay
            if not wait_until(delay, cancelled or (lambda: False)):
                raise


def draft(service, text: str, *, registry=None, save: bool = False, title: str | None = None, session_id: str = "") -> dict:
    text = str(text or "").strip()
    if len(text) < 3:
        raise ValueError("Describe the job in a few words")
    starter = match_starter(service, text)
    if starter is not None and not title:
        return {"ok": True, "workflow": starter, "source": "starter", "problems": [], "needsPerson": starter.get("needsPerson") or [], "models": []}
    # The draft is written for the chat that asks: its catalogue holds only what that chat's routines may run.
    access = resolve_authority(service, operation="draft", session_id=session_id)["access"]
    catalog = tool_catalog(service, registry, access=access)
    procedures = _procedure_catalog(service, registry if registry is not None else _dispatcher(service).registry, access=access)
    models, problems, previous, workflow = [], None, None, None
    for round_index in range(2):
        prompt = _draft_prompt(text, catalog, procedures, problems, previous)
        model = "gpt-6.1-sol" if round_index or len(text) > 240 else "gpt-6-luna"
        result = _decide_with_capacity(service.bus.root, prompt, DRAFT_SCHEMA, model=model, timeout=240)
        models.append({key: result.get(key) for key in ("model", "tokens", "elapsedMs", "receiptPath")})
        workflow = _from_draft(result["answer"])
        if title:
            workflow["title"] = title
            workflow["id"] = routine_id(service, title)
        problems = validate_workflow(workflow, registry if registry is not None else _dispatcher(service).registry, access=access, service=service)
        previous = result["answer"]
        if not problems:
            break
    if problems:
        return {"ok": False, "workflow": workflow, "problems": problems, "needsPerson": workflow.get("needsPerson") or [], "models": models,
                "error": "The draft still has problems: " + "; ".join(problems[:4])}
    workflow["source"] = "drafted"
    workflow["draftedFrom"] = text[:2000]
    if session_id:
        workflow["sessionId"] = session_id
    if save:
        workflow = save_workflow(service, workflow, registry=registry, source="drafted")
    return {"ok": True, "workflow": workflow, "source": "model", "problems": [], "needsPerson": workflow.get("needsPerson") or [], "models": models}


# ---------------------------------------------------------------- schedule and Night Shift

def schedule(service, args: dict) -> dict:
    document = load_workflow(service, args["id"])
    inputs = args.get("inputs") or {}
    new_run_check = normalize_workflow(document)
    for name, field in (new_run_check.get("inputs") or {}).items():
        if name not in inputs and "default" not in field and field.get("required", True):
            raise ValueError(f"Input {name} is required to schedule this workflow")
    asked = {"inputs": inputs, "sessionId": str(args.get("sessionId") or ""), "afterSeconds": args.get("afterSeconds") or None, "when": str(args.get("when") or "") or None}
    from .follow_ups import find
    previous = find(service.bus, str(args.get("requestId") or "").strip())
    if previous and (previous.get("scope") or {}).get("workflow") == document["id"]:
        # A retry with the same requestId replays the stored row (Codex #16): recomputing afterSeconds would name a
        # different absolute time and schedule.create would refuse it as a different request. A changed request is refused.
        stored = {key: (previous.get("scope") or {}).get(key) for key in asked}
        if stored != asked:
            raise ValueError("requestId was already used to schedule this workflow with a different request (inputs, time or chat)")
        return {"ok": True, "schedule": previous, "workflow": {"id": document["id"], "title": document["title"]}, "when": previous.get("when"), "replayed": True}
    if args.get("afterSeconds"):
        when = (datetime.now(timezone.utc) + timedelta(seconds=float(args["afterSeconds"]))).isoformat()
    else:
        when = str(args.get("when") or "")
        if not when:
            raise ValueError("when (ISO timestamp with timezone) or afterSeconds is required")
    # The scheduled run keeps the authority of the chat (or owner) that scheduled it, decided now and pinned to the one
    # run the schedule starts; a routine that authority cannot run is refused here, not at 3 a.m.
    authority = {**resolve_authority(service, operation="schedule", session_id=asked["sessionId"]), "via": "schedule"}
    refused = access_problems(new_run_check, authority["access"], _dispatcher(service).registry, service)
    if refused:
        raise PermissionError(refusal(refused, authority))
    from .chat_sharing import chat_of
    from .caller_paths import work_folder
    place = work_folder(service, asked["sessionId"], person=(_CALLER.get() or {}).get("by") == "owner")
    scope = {"workflow": document["id"], "workflowSha256": _digest(document), **asked, "authority": authority, "workFolder": str(place), "askedFor": chat_of(service.bus.root, asked["sessionId"])}
    created = service.schedule("schedule.create", {"requestId": str(args["requestId"]), "when": when, "scope": scope,
                                                   "prompt": f"Run workflow {document['title']} ({document['id']})"}, routine=True)
    # After the row exists: a requestId that belongs to another schedule is refused above and must not replace its grant.
    store_grant(service, "schedule-" + str((created.get("schedule") or {}).get("id") or args["requestId"]), document, inputs, authority, folder=str(place))
    return {"ok": True, "schedule": created.get("schedule"), "workflow": {"id": document["id"], "title": document["title"]}, "when": when, "workFolder": str(place)}


def works_in(service, identity: str, folder: str, request_id: str) -> bool:
    """Whether another run of this routine is at work in this folder now. The run this request started itself is not another."""
    own = hashlib.sha256(request_id.encode()).hexdigest()[:32]
    return any(run["runId"] != own and str(run.get("workFolder") or "") == folder and _settled(service, run)["status"] in LIVE_STATES
               for run in list_runs(service, workflow_id=identity, limit=20) if run["status"] in LIVE_STATES)


def run_scheduled(service, row: dict) -> dict:
    """Called by the follow-up timer when a scheduled row carries scope.workflow. It runs the steps that were kept for this row."""
    scope, request_id = row.get("scope") or {}, "schedule-" + str(row.get("id"))
    # The row carries the authority schedule() decided, whatever the routine's steps or inputs became since; a row from before
    # authority was recorded is read as the owner's (its chat's access, or the owner's own when it names no chat).
    authority = authority_now(service.bus.root, scope["authority"]) if (scope.get("authority") or {}).get("access") in ACCESS else None
    saved = load_workflow(service, scope["workflow"])
    grant = _grant(service, request_id) or {}
    kept = grant.get("workflow") if grant.get("workflowId") == saved["id"] else None
    if kept is None and scope.get("workflowSha256") not in {None, _digest(saved)}:
        raise ValueError(f"The steps {saved['title']} was set with could not be read, and the routine has changed since, so it was not run. Set it for later again.")
    from .chat_sharing import for_this_chat
    token = _CALLER.set({"by": "owner"})
    try:
        if kept is not None and authority and not _same_steps(kept, saved):
            # Changed since by somebody else than the person. Steps this run may not do are said, not passed over in silence.
            refused = access_problems(normalize_workflow(saved), authority["access"], _dispatcher(service).registry, service)
            if refused:
                raise PermissionError(refusal(refused, authority))
        started = for_this_chat(service.bus.root, start, scope.get("askedFor"))(
                        service, workflow=kept or saved, inputs=scope.get("inputs") or {}, session_id=scope.get("sessionId") or "",
                        request_id=request_id, wait=False, authority=authority, folder=scope.get("workFolder") or "")
    finally:
        _CALLER.reset(token)
    run = started.get("run") or {}
    return {"ok": bool(started.get("ok")), "runId": run.get("runId"), "status": run.get("status"), "workflowId": run.get("workflowId")}


def nightshift_task(service, args: dict) -> dict:
    from .chat_sharing import app_of
    from .nightshift import nightshift_for
    document = load_workflow(service, args["id"])
    inputs = args.get("inputs") or {}
    session = str(args.get("sessionId") or "")
    # The person's own window: its "for tonight" waits for the night (19 Nov ended that only for agents), and the task it makes
    # may start the run it names (handed_over).
    person = (_CALLER.get() or {}).get("by") == "owner"
    from .caller_paths import work_folder
    folder = str(args.get("folder") or work_folder(service, session, person=person))
    if folder == str(Path(service.bus.root).resolve()) and not session and not args.get("folder"):
        folder = ""  # for no chat: the task gets a private folder of its own below
    mode = "night" if person and args.get("mode") == "night" else "autonomous"
    # Who works on it: the agent asked for, else the one the chat is with, on the chat's own model.
    harness, model = str(args.get("harness") or ""), args.get("model")
    if not harness and app_of(session) in AGENT_APPS:
        harness = app_of(session)
        model = model or (service.broker().latest_run(session) or {}).get("model")
    harness = harness or "neyvia"
    identity = "workflow-" + document["id"] + "-" + _digest({"inputs": inputs, "folder": folder, "version": document.get("version"), "mode": mode,
                                                             **({"by": "person"} if person else {})})[:10]
    night = nightshift_for(service.bus.root, service.backend)
    # The worker's run carries the authority of the chat (or owner) that handed the routine over, pinned to this one run;
    # a routine that authority cannot run is refused here, before a task exists.
    authority = {**resolve_authority(service, operation="nightshift", session_id=str(args.get("sessionId") or "")), "via": "nightshift"}
    refused = access_problems(normalize_workflow(document), authority["access"], _dispatcher(service).registry, service)
    if refused:
        raise PermissionError(refusal(refused, authority))

    def task_for(identity: str, request_id: str) -> dict:
        run_id = hashlib.sha256(request_id.encode()).hexdigest()[:32]
        call_line = json.dumps({"id": document["id"], "inputs": inputs, "wait": True, "requestId": request_id}, ensure_ascii=False)
        prompt = "\n".join([
            f"Run the saved Neyvia workflow \"{document['title']}\" (id {document['id']}) with the tool neyvia.workflow.run and exactly these arguments: {call_line}",
            f"Keep that requestId: it makes the run id {run_id}, which the task engine reads back to confirm the routine completed.",
            *(["The person put this routine on the list themselves, so this task may make exactly this call without Full access. Add no other argument."] if person else []),
            f"Wait for the run to finish (wait is true). If it ends failed or stopped, read it with neyvia.workflow.run_get (runId {run_id}), fix what a workflow step reported when it is within this folder, and resume that same run with neyvia.workflow.resume (runId {run_id}, wait true) at most twice. If the person stopped it, leave it stopped.",
            "Report: the run id, its status, every step with its check verdict, and the run's receipt folder. Do not commit, do not read credential files, do not change the workflow's own steps.",
            "Steps: " + "; ".join(f"{index + 1}. {step['title']} ({step['kind']}{': ' + step.get('tool', '') if step.get('tool') else ''})" for index, step in enumerate(document["steps"])),
        ])
        from .connected_sessions.projectless import home
        return {"id": identity, "title": str(args.get("title") or f"Routine: {document['title']}"), "prompt": prompt,
                "folder": folder or home(service.bus.root, harness, "task:" + identity), "harness": harness, "mode": mode,
                # Full access when the handing chat had it, Workspace otherwise; the routine itself runs with the pinned authority
                # either way. The worker may make the one call that starts this run (handed_over). Headless: nothing on screen.
                "permissionMode": "full-access" if authority["access"] == "full-access" else "workspace", "transport": "print",
                "completionEvidence": {"type": "result", "condition": f'workflow.run_get(runId="{run_id}").run.status == "completed"', "contains": run_id,
                                       "description": f"Workflow run {run_id} of {document['id']} reads back with status completed"}}

    def handed_before(there: dict, identity: str) -> bool:
        """Whether this waiting task is this same hand-over. Its name can be worked out by anyone, so its content decides."""
        named = re.search(r'"requestId": "(nightshift-[^"]+)"', str(there.get("prompt") or ""))
        grant = _grant(service, named[1]) if named else None
        if grant is None or grant.get("workflowId") != document["id"] or (grant.get("task") or "") != (identity if person else "") \
                or (grant.get("authority") or {}).get("access") != authority["access"] or not _same_steps(grant.get("workflow") or document, document):
            return False
        same = task_for(identity, named[1])
        return Path(there["folder"]) == Path(same["folder"]).resolve() and all(
            there.get(key) == same[key] for key in ("prompt", "harness", "permissionMode", "completionEvidence"))

    # On the list before and it ran, or something else has that name: this is another one.
    first, times, existing = identity, 1, night.get(identity)
    while existing and (existing.get("status") == "done" or not handed_before(existing, identity)):
        times += 1
        identity = f"{first}-{times}"
        existing = night.get(identity)
    if existing is None:
        # The hand-off names one exact run: a run's id derives from its requestId, so Night Shift confirms that this run
        # completed (a read-only CL goal over neyvia.workflow.run_get) instead of trusting the worker's report. A fresh
        # requestId per hand-off: a completed run replays when its requestId comes back, so reusing one would skip the work.
        request_id = "nightshift-" + identity + "-" + str(time.time_ns())
        task = task_for(identity, request_id)
        if model:
            task["model"] = model
        if args.get("effort"):
            task["effort"] = args["effort"]
        if authority.get("lent"):
            task["lent"] = authority["lent"]
        store_grant(service, request_id, document, inputs, authority, task=identity if person else "", listed=identity, folder=task["folder"])
        stored = night.create(task)
    else:
        stored = existing
    return {"ok": True, "task": stored, "started": False, "authority": authority, "workflow": {"id": document["id"], "title": document["title"]},
            "note": "Dormant until the owner starts it on the Work on its own board"}


# ---------------------------------------------------------------- evolve

def _consumers(document: dict) -> dict[str, set[str]]:
    """Which saved results each later step or output reads."""
    reads: dict[str, set[str]] = {}
    for index, step in enumerate(document["steps"]):
        references = _references({k: v for k, v in step.items() if k != "check"}) + _references(step.get("check") or {})
        if step.get("kind") == "check" and isinstance(step.get("path"), str) and not step["path"].startswith("{{"):
            references.append(step["path"])
        for reference in references:
            if reference.startswith("results."):
                reads.setdefault(reference.split(".")[1], set()).add(step["id"])
    for name, template in (document.get("outputs") or {}).items():
        for reference in TEMPLATE.findall(template):
            if reference.startswith("results."):
                reads.setdefault(reference.split(".")[1], set()).add("output:" + name)
    return reads


def propose_candidate(document: dict, runs: list[dict]) -> dict:
    """A smaller version of the workflow that the run history says keeps the same checks: unused read-only
    steps are dropped, a check step that repeats the previous step's own check is merged, retry budgets are
    fitted to the attempts the history needed. Returns the candidate and its changes (empty when nothing to do)."""
    candidate = deepcopy(document)
    reads = _consumers(document)
    completed = [run for run in runs if run.get("status") == "completed"]
    changes, keep = [], []
    previous = None
    for step in candidate["steps"]:
        save = step.get("save") or step["id"]
        consumers = reads.get(save, set())
        informational = step["kind"] == "tool" and step.get("tool") in INFORMATIONAL
        if informational and not consumers and completed and not step.get("keep"):
            changes.append({"kind": "drop-unused-read", "step": step["id"], "why": f"{step['tool']} result is read by nothing and its check passed in every completed run"})
            continue
        previous_check = dict(previous.get("check") or {}) if previous is not None else {}
        own_check = dict(step.get("check") or {})
        source = f"results.{previous.get('save') or previous['id']}" if previous is not None else None
        same_field = previous is not None and step.get("path", "") == (source + ("." + previous_check["path"] if previous_check.get("path") else "")) and own_check.get("path") in (None, "", "value")
        if step["kind"] == "check" and same_field and previous_check.get("op") == own_check.get("op") and previous_check.get("value") == own_check.get("value") and not consumers:
            changes.append({"kind": "merge-duplicate-check", "step": step["id"], "why": f"repeats the check of {previous['id']}"})
            continue
        budget = int((step.get("retry") or {}).get("max", 1))
        needed = 0
        for run in completed:
            for state in run.get("steps", []):
                if state["id"] == step["id"]:
                    needed = max(needed, sum(1 for a in state.get("attempts") or [] if a.get("kind") == "failure"))
        if completed and budget > max(needed, 0) and budget > 0 and len(completed) >= 2:
            step["retry"] = {"max": max(needed, 0)}
            changes.append({"kind": "fit-retry-budget", "step": step["id"], "why": f"{len(completed)} runs never needed more than {needed} retries (was {budget})"})
        keep.append(step)
        previous = step
    candidate["steps"] = keep
    return {"candidate": candidate, "changes": changes}


def _run_numbers(run: dict | None) -> dict | None:
    if not run:
        return None
    totals = run.get("totals") or _totals(run)
    checks = [{"step": s["id"], "passed": bool((s.get("check") or {}).get("passed"))} for s in run.get("steps", []) if s.get("check")]
    return {"runId": run["runId"], "status": run["status"], "steps": totals["steps"], "tokens": totals["tokens"], "elapsedMs": totals["elapsedMs"],
            "attempts": totals["attempts"], "checksPassed": sum(1 for c in checks if c["passed"]), "checks": checks}


def evolve(service, identity: str, *, apply: bool = False, inputs: dict | None = None, session_id: str = "", registry=None, decide=None) -> dict:
    document = load_workflow(service, identity)
    history = [run for run in list_runs(service, workflow_id=document["id"], limit=50)]
    proposal = propose_candidate(document, history)
    candidate, changes = proposal["candidate"], proposal["changes"]
    before_run = next((run for run in history if run.get("status") == "completed" and run.get("workflowVersion") == document.get("version")), None) \
        or next((run for run in history if run.get("status") == "completed"), None)
    before = _run_numbers(before_run)
    receipt = {"ok": True, "workflow": {"id": document["id"], "version": document.get("version")}, "changes": changes, "before": before,
               "after": None, "decision": None, "candidate": candidate if changes else None, "runsSeen": len(history)}
    material = [change for change in changes if change["kind"] != "fit-retry-budget"]
    if not material:
        receipt.update(decision={"outcome": "nothing", "reason": "The run history shows nothing to remove: every step's result is read or has an effect"
                                 + ("; retry budgets could be fitted (" + "; ".join(c["why"] for c in changes)[:300] + ")" if changes else "")})
        return receipt
    if not before:
        receipt.update(decision={"outcome": "hold", "reason": "No completed run to compare against; run the workflow once first"})
        _save_candidate(service, document, candidate, receipt)
        return receipt
    if not apply:
        receipt.update(decision={"outcome": "proposed", "reason": "Run with apply=true to measure the candidate and let LAYA decide"})
        _save_candidate(service, document, candidate, receipt)
        return receipt
    trial_inputs = inputs if inputs is not None else dict(before_run.get("inputs") or {})
    trial = start(service, workflow={**candidate, "id": candidate["id"], "evolving": True}, inputs=trial_inputs, session_id=session_id,
                  request_id=f"evolve-{document['id']}-v{document.get('version')}-{_digest(candidate)[:8]}-{time.time_ns()}", wait=True, registry=registry,
                  # Your own click outside a chat: measured where the run it is compared with worked.
                  folder="" if session_id or (_CALLER.get() or {}).get("by") != "owner" else before_run.get("workFolder") or "")
    after = _run_numbers(trial["run"])
    receipt["after"] = after
    same_checks = after["status"] == "completed" and {c["step"] for c in before["checks"] if c["passed"]} - {s["id"] for s in document["steps"] if s["id"] in {c["step"] for c in changes}} <= {c["step"] for c in after["checks"] if c["passed"]}
    smaller = after["steps"] < before["steps"] or after["tokens"] < before["tokens"]
    measured = {"sameChecks": same_checks, "fewerStepsOrTokens": smaller, "stepsBefore": before["steps"], "stepsAfter": after["steps"],
                "tokensBefore": before["tokens"], "tokensAfter": after["tokens"], "elapsedBefore": before["elapsedMs"], "elapsedAfter": after["elapsedMs"]}
    receipt["measured"] = measured
    if not (same_checks and smaller):
        receipt["decision"] = {"outcome": "hold", "by": "measurement", "reason": "The candidate did not keep every check with fewer steps or tokens"}
        _save_candidate(service, document, candidate, receipt)
        return receipt
    question = (f"Workflow {document['id']} v{document.get('version')}: a candidate with {len(changes)} change(s) ({'; '.join(c['why'] for c in changes)[:400]}) "
                f"ran {after['steps']} steps instead of {before['steps']}, {after['tokens']} tokens instead of {before['tokens']}, {after['elapsedMs']} ms instead of {before['elapsedMs']} ms, "
                f"and every kept check passed. Keep it as the next version, or hold it for the owner?")
    verdict = (decide or _laya)(service.bus.root, question, measured)
    receipt["decision"] = verdict
    if verdict.get("outcome") == "keep":
        kept = save_workflow(service, {**candidate, "history": {**(document.get("history") or {}), "evolvedFrom": document.get("version"), "changes": changes, "measured": measured,
                                                                "decidedBy": verdict.get("by"), "at": _now()}}, registry=registry, source="evolved")
        receipt["workflow"] = {"id": kept["id"], "version": kept["version"]}
        receipt["kept"] = True
    else:
        _save_candidate(service, document, candidate, receipt)
    return receipt


def _laya(root: Path, question: str, measured: dict) -> dict:
    try:
        from .laya_service import triage
        answer = triage(root, "workflow-evolve", question, ["keep", "hold"], context=measured)
    except Exception as exc:  # noqa: BLE001
        return {"outcome": "hold", "by": "laya", "reason": "LAYA unavailable: " + str(exc)[:200]}
    if answer.get("route") == "laya" and answer.get("decision") in {"keep", "hold"}:
        return {"outcome": answer["decision"], "by": "laya", "confidence": answer.get("confidence"), "reason": "LAYA decided with confidence " + str(answer.get("confidence"))}
    return {"outcome": "hold", "by": "laya", "reason": "LAYA was not confident (" + str(answer.get("route")) + "); held for the owner", "confidence": answer.get("confidence")}


def _save_candidate(service, document: dict, candidate: dict, receipt: dict) -> None:
    path = storage(service) / "candidates" / f"{document['id']}.v{document.get('version')}.json"
    atomic_write_json(path, {"schema": "neyvia.workflow-candidate.v1", "workflowId": document["id"], "fromVersion": document.get("version"),
                             "candidate": candidate, "receipt": {k: v for k, v in receipt.items() if k != "candidate"}, "at": _now()})
    receipt["candidatePath"] = str(path)


# ---------------------------------------------------------------- tool and owner entry points

def call(service, name: str, args: dict, *, registry=None, owner: bool = False) -> dict:
    """Agent calls (owner false) and the owner's own clicks (owner true). Who calls decides authority, never an argument:
    only the owner's call may name the access chosen for a chat in the composer (access / permissionMode)."""
    args = args if isinstance(args, dict) else {}
    chosen = (args.get("access") or args.get("permissionMode")) if owner else None
    token = _CALLER.set({"by": "owner", **({"access": str(chosen)} if chosen else {})} if owner else {"by": "agent"})
    try:
        return _call(service, name, {key: value for key, value in args.items() if not (owner and key in {"access", "permissionMode"})},
                     registry=registry, owner=owner)
    finally:
        _CALLER.reset(token)


def _call(service, name: str, args: dict, *, registry=None, owner: bool = False) -> dict:
    operation = name.removeprefix("neyvia.").removeprefix("workflow.")
    if operation == "delete":
        if not owner:
            raise PermissionError("Only you can delete a saved routine, from Saved routines in the chat")
        return delete_workflow(service, str(args.get("id") or ""))
    if operation == "draft":
        return draft(service, args.get("text", ""), registry=registry, save=bool(args.get("save")), title=args.get("title"), session_id=str(args.get("sessionId") or ""))
    if operation == "save":
        saved = save_workflow(service, args.get("workflow") or {}, registry=registry)
        waits = [] if owner else _set_for_later(service, saved["id"])
        # run_scheduled says it when the routine now has steps its planned run may not do, and does not run.
        beyond = any(access_problems(saved, grant["authority"]["access"], _dispatcher(service).registry, service) for grant in waits
                     if grant["requestId"].startswith("schedule-") and (grant.get("authority") or {}).get("access") in ACCESS)
        return {"ok": True, "workflow": saved, **({"waiting": "A run of this routine is set for later. It keeps the steps it was set with; only a "
                                                               "change the person makes reaches it." + (
                                                                   " While the saved routine has steps that need more access than a planned run was "
                                                                   "given, that run does not start and the person is told why." if beyond else "")} if waits else {})}
    if operation == "list":
        return {"ok": True, "workflows": list_workflows(service, int(args.get("limit") or 200))}
    if operation == "get":
        document = load_workflow(service, args["id"], args.get("version"))
        runs = [_settled(service, run) for run in list_runs(service, workflow_id=document["id"], limit=10)]
        return {"ok": True, "workflow": document, "runs": [{key: run.get(key) for key in ("runId", "status", "startedAt", "endedAt", "totals", "error", "sessionId")} for run in runs]}
    if operation == "run":
        if not args.get("id") and not args.get("workflow"):
            raise ValueError("Name a saved workflow id or pass an inline workflow document")
        request_id = str(args.get("requestId") or "")
        if request_id.startswith("schedule-"):
            raise PermissionError("A requestId that begins with schedule- belongs to a run set for later, which only its time starts. Nothing was started. "
                                  "To run a routine now, use a requestId of your own.")
        given = _from_the_list(service, args) if request_id.startswith("nightshift-") else {"workflow": args.get("workflow")}
        return start(service, **{"workflow": None, **given}, identity=args.get("id"), inputs=args.get("inputs") or {}, session_id=str(args.get("sessionId") or ""),
                     request_id=request_id, wait=bool(args.get("wait")), max_seconds=int(args.get("maxSeconds") or 7200), registry=registry)
    if operation == "runs":
        runs = list_runs(service, workflow_id=args.get("id"), session_id=args.get("sessionId"), limit=int(args.get("limit") or 50))
        return {"ok": True, "runs": [_settled(service, run) for run in runs]}
    if operation == "run_get":
        return {"ok": True, "run": _settled(service, load_run(service, args["runId"]))}
    if operation == "stop":
        return stop(service, args["runId"])
    if operation == "resume":
        return resume(service, args["runId"], wait=bool(args.get("wait")), registry=registry)
    if operation == "schedule":
        return schedule(service, args)
    if operation == "nightshift":
        return nightshift_task(service, args)
    if operation == "evolve":
        return evolve(service, args["id"], apply=bool(args.get("apply")), inputs=args.get("inputs"), session_id=str(args.get("sessionId") or ""), registry=registry)
    raise ValueError("Unknown workflow operation")


def request(backend, operation: str, args: dict, *, owner: bool = True) -> dict:
    """The owner's side (/api/ui/workflows): the same operations on the service's workspace tools. ``owner`` false: a
    program asks, which gets what an agent's own call gets."""
    from .neyvia_workspace_tools import workspace_for
    service = workspace_for(backend.root, backend)
    if owner:
        return call(service, "workflow." + operation, args, owner=True)
    # An agent's tool call was allowed by its chat; this program has none, so a routine it starts beside every chat only reads.
    # One it starts in a chat gets what that chat has. A chat that has nothing to do with the call adds nothing to it.
    args = args if isinstance(args, dict) else {}
    chat = str(args.get("sessionId") or "")
    if operation == "resume" and chat:
        run = _read(_run_path(service, str(args.get("runId") or "")), {})
        chat = chat if run.get("sessionId") == chat else ""
    elif operation not in {"run", "schedule", "nightshift", "draft", "evolve"}:
        chat = ""
    token = CALLING_ACCESS.set(None if chat else "read-only")
    try:
        return call(service, "workflow." + operation, args, owner=False)
    finally:
        CALLING_ACCESS.reset(token)

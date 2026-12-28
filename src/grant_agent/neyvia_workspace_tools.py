"""Model tools for Neyvia's own workspace; changes and commands share one bus."""
from __future__ import annotations

import json
import atexit
import os
import sqlite3
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from .runtime_diagnostics import WAITS_FOR_ANSWER
from .shown_text import shown, shown_all
from .ui_command_bus import bus_for, state_root


TEXT = {"type": "string"}
BOOL = {"type": "boolean"}
PANE_KINDS = ("diff", "file", "artifact", "terminal", "browser", "mission", "replay", "builder", "accounts", "runtime", "settings", "preview", "outputs", "perception", "agentview", "sessions", "usage", "parallel", "agents", "question", "team")
DEFINITIONS = [
    ("folder.create", "Create a project folder; first use of each root needs user approval.", {"path": TEXT, "name": TEXT, "git": BOOL}, ["path", "name"]),
    ("folder.list", "List registered project folders.", {}, []),
    ("folder.open", "Open a registered project folder.", {"path": TEXT}, ["path"]),
    ("project.create", "Create a named project in a user-approved root.", {"name": TEXT, "path": TEXT, "template": {"type": "string", "enum": ["empty", "git"]}}, ["name"]),
    ("session.new", "Start a native Neyvia child chat by default. Omit folder to use the owner's When I don't choose a folder setting (No folder by default). folderMode optionally chooses none, match or new for this chat. folder.resolve previews the same destination. Set app only for an explicitly chosen external harness. Reuse requestId for retries. Write permission needs approval.", {"app": TEXT, "folder": TEXT, "folderMode": {"type": "string", "enum": ["none", "match", "new"]}, "prompt": TEXT, "model": TEXT, "effort": TEXT, "permissionMode": TEXT, "requestId": TEXT}, ["prompt", "requestId"]),
    ("folder.resolve", "Preview where session.new will run, without creating any files. Use the same app, prompt, requestId and optional folderMode when starting.", {"app": TEXT, "folder": TEXT, "folderMode": {"type": "string", "enum": ["none", "match", "new"]}, "prompt": TEXT, "requestId": TEXT}, ["prompt", "requestId"]),
    ("folder.observe", "Read a started chat's actual working folder, run state and provider reply by requestId. Optional waitSeconds waits for that same run only, never resends.", {"requestId": TEXT, "waitSeconds": {"type": "integer", "minimum": 0, "maximum": 120}}, ["requestId"]),
    ("session.change_folder", "Change this chat's next working folder and sidebar placement. Existing files stay put. Omit folder for private chat files. Refuses while a turn is active.", {"id": TEXT, "folder": TEXT}, ["id"]),
    ("chat.make_project", "When the owner asks to make a project, put this project-less chat and a copy of its files in a new folder; the same conversation continues there next turn. name is a single folder name; path optionally selects its parent. Refuses existing destinations and never overwrites files. git optionally starts a repository. No folder picker needed.", {"name": TEXT, "path": TEXT, "git": BOOL}, ["name"]),
    ("session.move", "Reversibly move a chat to a project or No folder.", {"id": TEXT, "project": {"type": ["string", "null"]}}, ["id"]),
    ("session.rename", "Reversibly rename a chat.", {"id": TEXT, "title": TEXT}, ["id", "title"]),
    ("session.pin", "Pin or unpin a chat.", {"id": TEXT, "pinned": BOOL}, ["id"]),
    ("session.archive", "Archive or restore a chat without deleting provider data.", {"id": TEXT, "archived": BOOL}, ["id"]),
    ("sidebar.tidy", "Preview the cleanup summary, then pass confirmed=true after the user confirms. Fresh worktree and job checks protect every archive. undoLast=true restores everything the last tidy archived.", {"dryRun": BOOL, "confirmed": BOOL, "undoLast": BOOL}, []),
    ("sidebar.policy", "Read or save workspace-local cleanup settings; automatic archiving is off until enabled.", {"policy": {"type": "object", "properties": {"noFolderDays": {"type": "integer"}, "projectDays": {"type": "integer"}, "tidyThreshold": {"type": "integer"}, "autoArchive": BOOL}}}, []),
    ("files.cleanup", "Remove what Neyvia itself made on this PC and no longer needs (its own finished worktrees, temp folders, browser caches, dead Codex host logs, old records). action=preview (default) lists what would go, what is kept and why, and under yours what looks finished but was made by the person or another program; run removes Neyvia's own now; report reads the last sweep. Work that is not saved, running programs and pins are always kept. items (paths from yours) go only on the person's own click in Settings. oldVersions=true with run also removes the files of beaten saved versions, which can be the only copy of an earlier page, game or document: only when the person asked for that; preview names how many and how much.", {"action": {"type": "string", "enum": ["preview", "run", "report"]}, "oldVersions": BOOL, "items": {"type": "array", "items": TEXT, "maxItems": 200}}, []),
    ("pane.show", "Request a workspace pane through the UI bus. outputs is the shared output panel; perception takes a text target: image:<path>, file:<path>, browser:<url> or window:<session>:<id> (a bare path or URL is typed for you). preview uses an owner-allowed CUA session id. A rendered UI acknowledgement proves opening.", {"kind": {"type": "string", "enum": list(PANE_KINDS)}, "target": TEXT}, ["kind", "target"]),
    ("view.layout", "Choose Calm, Workshop or Grove density.", {"level": {"type": "string", "enum": ["calm", "workshop", "grove"]}}, ["level"]),
    ("schedule.create", "Persist a follow-up; reuse requestId for retries. when is an ISO timestamp with timezone.", {"when": TEXT, "prompt": TEXT, "scope": {"type": "object", "x-empty-text-is-empty-object": True, "description": "Empty scope means notification only, including an empty text transport wrapper."}, "requestId": TEXT}, ["when", "prompt", "scope", "requestId"]),
    ("schedule.list", "List persistent follow-ups and their outcomes: all that wait, then the newest that are over. nextCursor, given back as cursor, reads the ones before.",
     {"cursor": {"type": "integer"}, "limit": {"type": "integer", "minimum": 1, "maximum": 500}}, []),
    ("schedule.cancel", "Cancel a pending follow-up.", {"id": TEXT}, ["id"]),
    ("notify", "Record an update in notification history without interrupting the owner. For a choice, use neyvia.ask_user; approvals use their structured request; a concrete result, failure or owner question goes through neyvia.attention.raise.", {"message": TEXT, "msg": TEXT, "level": {"type": "string", "enum": ["info", "success", "warning", "error"]}}, []),
]
from .neyvia_session_clustering import DEFINITIONS as CLUSTER_DEFINITIONS
DEFINITIONS.extend(CLUSTER_DEFINITIONS)
from .live_view import OFFER_TOOL as LIVE_OFFER_TOOL
DEFINITIONS.append(LIVE_OFFER_TOOL)
from .neyvia_sidebar import DEFINITIONS as SIDEBAR_DEFINITIONS
DEFINITIONS.extend(SIDEBAR_DEFINITIONS)
from .neyvia_manuals import DEFINITIONS as MANUAL_DEFINITIONS
DEFINITIONS.extend(MANUAL_DEFINITIONS)
from .neyvia_cl import DEFINITIONS as CL_DEFINITIONS
DEFINITIONS.extend(CL_DEFINITIONS)
from .neyvia_modules import DEFINITIONS as MODULE_DEFINITIONS
from .module_plugins import definitions as mod_definitions
DEFINITIONS.extend(MODULE_DEFINITIONS)
DEFINITIONS.extend(mod_definitions())
from .source_marketplace import DEFINITIONS as SOURCE_MARKETPLACE_DEFINITIONS
DEFINITIONS.extend(SOURCE_MARKETPLACE_DEFINITIONS)
from .neyvia_missions import DEFINITIONS as MISSION_DEFINITIONS
DEFINITIONS.extend(MISSION_DEFINITIONS)
from .mission_timeline import DEFINITIONS as MISSION_TIMELINE_DEFINITIONS
DEFINITIONS.extend(MISSION_TIMELINE_DEFINITIONS)
from .neyvia_image_tools import DEFINITIONS as IMAGE_DEFINITIONS
from .neyvia_helpers import DEFINITIONS as HELPER_DEFINITIONS
DEFINITIONS.extend(HELPER_DEFINITIONS)
from .team_tools import DEFINITIONS as TEAM_DEFINITIONS, MUTABILITY as TEAM_MUTABILITY  # live teams in roles (19 Nov)
DEFINITIONS.extend(TEAM_DEFINITIONS)
# 20 Nov families (Gemini through Google, per-model toolbelts, morning brief, cards that learn, Roblox Studio): each
# module owns DEFINITIONS, MUTABILITY and call(service, name, args); FAMILY_MODULES routes a name to its owner.
from .nov20_families import DEFINITIONS as FAMILY_DEFINITIONS, MUTABILITY as FAMILY_MUTABILITY, call as family_call
DEFINITIONS.extend(FAMILY_DEFINITIONS)
DEFINITIONS.extend(IMAGE_DEFINITIONS)
from .neyvia_lab_board import DEFINITIONS as LAB_DEFINITIONS
DEFINITIONS.extend(LAB_DEFINITIONS)
from .neyvia_evolver import DEFINITIONS as EVOLVER_DEFINITIONS
DEFINITIONS.extend(EVOLVER_DEFINITIONS)
from .neyvia_runtime import DEFINITIONS as RUNTIME_DEFINITIONS
DEFINITIONS.extend(RUNTIME_DEFINITIONS)
from .neyvia_view_tools import DEFINITIONS as VIEW_DEFINITIONS
DEFINITIONS.extend(VIEW_DEFINITIONS)
from .neyvia_time_tools import DEFINITIONS as TIME_DEFINITIONS
DEFINITIONS.extend(TIME_DEFINITIONS)
from .neyvia_run_watches import DEFINITIONS as WATCH_DEFINITIONS
DEFINITIONS.extend(WATCH_DEFINITIONS)
from .connected_sessions.jobs import DEFINITIONS as JOB_DEFINITIONS
DEFINITIONS.extend(JOB_DEFINITIONS)
from .neyvia_notify import DEFINITIONS as NOTIFY_DEFINITIONS
DEFINITIONS.extend(NOTIFY_DEFINITIONS)
from .task_loop import DEFINITIONS as TASK_LOOP_DEFINITIONS, READS as TASK_LOOP_READS
DEFINITIONS.extend(TASK_LOOP_DEFINITIONS)
from .neyvia_attention import DEFINITIONS as ATTENTION_DEFINITIONS
DEFINITIONS.extend(ATTENTION_DEFINITIONS)
from .neyvia_awareness import DEFINITIONS as AWARENESS_DEFINITIONS
DEFINITIONS.extend(AWARENESS_DEFINITIONS)
from .prompt_amplifier import DEFINITIONS as PROMPT_DEFINITIONS
DEFINITIONS.extend(PROMPT_DEFINITIONS)
from .system_prompt_favourites import DEFINITIONS as SYSTEM_PROMPT_DEFINITIONS
DEFINITIONS.extend(SYSTEM_PROMPT_DEFINITIONS)
from .claude_code_mods import DEFINITIONS as CLAUDE_MOD_DEFINITIONS
DEFINITIONS.extend(CLAUDE_MOD_DEFINITIONS)
from .harness_mod_sessions import DEFINITIONS as HARNESS_MOD_DEFINITIONS
DEFINITIONS.extend(HARNESS_MOD_DEFINITIONS)
from .neyvia_mobile_studio import DEFINITIONS as MOBILE_DEFINITIONS
DEFINITIONS.extend(MOBILE_DEFINITIONS)
from .neyvia_connections import DEFINITIONS as CONNECTION_DEFINITIONS
DEFINITIONS.extend(CONNECTION_DEFINITIONS)
from .neyvia_app_sdk import DEFINITIONS as APP_SDK_DEFINITIONS
DEFINITIONS.extend(APP_SDK_DEFINITIONS)
from .neyvia_forge import DEFINITIONS as FORGE_DEFINITIONS  # Forge: make and test games, mods, sites ... (CL answers)
DEFINITIONS.extend(FORGE_DEFINITIONS)
from .neyvia_redteam import DEFINITIONS as REDTEAM_DEFINITIONS, READS as REDTEAM_READS
DEFINITIONS.extend(REDTEAM_DEFINITIONS)
from .neyvia_jbheaven import DEFINITIONS as JBHEAVEN_DEFINITIONS, READS as JBHEAVEN_READS
DEFINITIONS.extend(JBHEAVEN_DEFINITIONS)
from .neyvia_game_art import DEFINITIONS as GAMEART_DEFINITIONS  # 2D game art: pixel art, sprite sheets, cut-outs, scans (LAYA 2D)
DEFINITIONS.extend(GAMEART_DEFINITIONS)
from .neyvia_vfx import DEFINITIONS as VFX_DEFINITIONS  # anime VFX flipbooks drawn by code (rust/vfx-forge)
DEFINITIONS.extend(VFX_DEFINITIONS)
from .neyvia_texture import DEFINITIONS as TEXTURE_DEFINITIONS  # 4K PBR materials aged by weather (rust/texture-forge)
DEFINITIONS.extend(TEXTURE_DEFINITIONS)
from .neyvia_art import DEFINITIONS as ART_DEFINITIONS  # measured art-direction lenses on any frame (rust/art-judge)
DEFINITIONS.extend(ART_DEFINITIONS)
from .neyvia_agents_tools import DEFINITIONS as AGENTS_DEFINITIONS
DEFINITIONS.extend(AGENTS_DEFINITIONS)
from .agents_message import DEFINITIONS as ORCHESTRA_DEFINITIONS  # agents.message / agents.thread (orchestra manual)
DEFINITIONS.extend(ORCHESTRA_DEFINITIONS)
from .chat_work import DEFINITIONS as CHAT_WORK_DEFINITIONS
DEFINITIONS.extend(CHAT_WORK_DEFINITIONS)
from .scoreboard.tools import DEFINITIONS as SCOREBOARD_DEFINITIONS
DEFINITIONS.extend(SCOREBOARD_DEFINITIONS)
from .neyvia_conductor import DEFINITIONS as CONDUCTOR_DEFINITIONS
DEFINITIONS.extend(CONDUCTOR_DEFINITIONS)
from .neyvia_parallel import DEFINITIONS as PARALLEL_DEFINITIONS
DEFINITIONS.extend(PARALLEL_DEFINITIONS)
from .neyvia_comments import DEFINITIONS as COMMENTS_DEFINITIONS
DEFINITIONS.extend(COMMENTS_DEFINITIONS)
from .neyvia_dictation import DEFINITIONS as DICTATION_DEFINITIONS
DEFINITIONS.extend(DICTATION_DEFINITIONS)
from .neyvia_panes import DEFINITIONS as PANE_DEFINITIONS
DEFINITIONS.extend(PANE_DEFINITIONS)
from .neyvia_voice import DEFINITIONS as VOICE_DEFINITIONS
DEFINITIONS.extend(VOICE_DEFINITIONS)
from .neyvia_nightshift import DEFINITIONS as NIGHTSHIFT_DEFINITIONS
DEFINITIONS.extend(NIGHTSHIFT_DEFINITIONS)
from .rsi_loop import DEFINITIONS as RSI_LOOP_DEFINITIONS  # the self-improvement loop (plan 33 T4)
DEFINITIONS.extend(RSI_LOOP_DEFINITIONS)
from .neyvia_autopilot import DEFINITIONS as AUTOPILOT_DEFINITIONS
DEFINITIONS.extend(AUTOPILOT_DEFINITIONS)
from .neyvia_efficiency import DEFINITIONS as EFFICIENCY_DEFINITIONS
DEFINITIONS.extend(EFFICIENCY_DEFINITIONS)
from .neyvia_laya_capabilities import DEFINITIONS as LAYA_CAPABILITY_DEFINITIONS
DEFINITIONS.extend(LAYA_CAPABILITY_DEFINITIONS)
from .neyvia_scroll import DEFINITIONS as SCROLL_DEFINITIONS
DEFINITIONS.extend(SCROLL_DEFINITIONS)
from .neyvia_documents import DEFINITIONS as DOCUMENT_DEFINITIONS, READ as DOCUMENT_READS
DEFINITIONS.extend(DOCUMENT_DEFINITIONS)
from .media_review import DEFINITIONS as MEDIA_DEFINITIONS, READ as MEDIA_READS
DEFINITIONS.extend(MEDIA_DEFINITIONS)
from .motion_review import DEFINITIONS as MOTION_DEFINITIONS, READ as MOTION_READS
DEFINITIONS.extend(MOTION_DEFINITIONS)
from .motion_tools import DEFINITIONS as EDIT_DEFINITIONS, NAMES as EDIT_NAMES
DEFINITIONS.extend(EDIT_DEFINITIONS)
from .sfx_review import DEFINITIONS as EARS_DEFINITIONS, READ as EARS_READS
DEFINITIONS.extend(EARS_DEFINITIONS)
from .neyvia_outputs import DEFINITIONS as OUTPUT_DEFINITIONS
DEFINITIONS.extend(OUTPUT_DEFINITIONS)
from .neyvia_perception import DEFINITIONS as PERCEPTION_DEFINITIONS
DEFINITIONS.extend(PERCEPTION_DEFINITIONS)
from .neyvia_browser import DEFINITIONS as BROWSER_DEFINITIONS
DEFINITIONS.extend(BROWSER_DEFINITIONS)
from .view_sides import DEFINITIONS as SIDES_DEFINITIONS
DEFINITIONS.extend(SIDES_DEFINITIONS)
from .view_marks import DEFINITIONS as MARKS_DEFINITIONS
DEFINITIONS.extend(MARKS_DEFINITIONS)
from .neyvia_video import DEFINITIONS as VIDEO_DEFINITIONS, mutability as video_mutability
DEFINITIONS.extend(VIDEO_DEFINITIONS)
from .neyvia_gamedev import DEFINITIONS as GAMEDEV_DEFINITIONS
DEFINITIONS.extend(GAMEDEV_DEFINITIONS)
from .neyvia_cua import DEFINITIONS as CUA_DEFINITIONS
DEFINITIONS.extend(CUA_DEFINITIONS)
from .neyvia_settings import DEFINITIONS as SETTINGS_DEFINITIONS
DEFINITIONS.extend(SETTINGS_DEFINITIONS)
from .neyvia_remote import DEFINITIONS as REMOTE_DEFINITIONS
DEFINITIONS.extend(REMOTE_DEFINITIONS)
from .neyvia_inception import DEFINITIONS as INCEPTION_DEFINITIONS
DEFINITIONS.extend(INCEPTION_DEFINITIONS)
from .neyvia_language import DEFINITIONS as LANGUAGE_DEFINITIONS
DEFINITIONS.extend(LANGUAGE_DEFINITIONS)
from .task_feedback import DEFINITIONS as FEEDBACK_DEFINITIONS
DEFINITIONS.extend(FEEDBACK_DEFINITIONS)
from .neyvia_memory_tools import DEFINITIONS as MEMORY_DEFINITIONS
DEFINITIONS.extend(MEMORY_DEFINITIONS)
from .neyvia_agentview import DEFINITIONS as AGENTVIEW_DEFINITIONS
DEFINITIONS.extend(AGENTVIEW_DEFINITIONS)
from .neyvia_suggest import DEFINITIONS as SUGGEST_DEFINITIONS
DEFINITIONS.extend(SUGGEST_DEFINITIONS)
from .neyvia_rea import DEFINITIONS as REA_DEFINITIONS, READ_TOOLS as REA_READ_TOOLS, WRITE_TOOLS as REA_WRITE_TOOLS
DEFINITIONS.extend(REA_DEFINITIONS)
from .neyvia_design_taste import DEFINITIONS as DESIGN_TASTE_DEFINITIONS, MUTABILITY as DESIGN_TASTE_MUTABILITY
DEFINITIONS.extend(DESIGN_TASTE_DEFINITIONS)
from .neyvia_workflows import DEFINITIONS as WORKFLOW_DEFINITIONS, READS as WORKFLOW_READS, WRITES as WORKFLOW_WRITES
DEFINITIONS.extend(WORKFLOW_DEFINITIONS)
from .neyvia_apply import DEFINITIONS as UPDATE_DEFINITIONS, MUTABILITY as UPDATE_MUTABILITY
DEFINITIONS.extend(UPDATE_DEFINITIONS)
DEFINITIONS.extend([
    ("research.answer", "Use deep research when a question needs multiple factual hops, derived comparisons or a sourced report and the extra minutes are worthwhile; use web.answer for a quick fact. Research with Sol: live web searches with cited sources, each source captured through non-stealth Obscura and judged by LAYA, then the grounded answer; save source and model receipts in the selected workspace.",
     {"question": {"type": "string", "minLength": 1}, "obscuraPort": {"type": "integer", "minimum": 1024, "maximum": 65535},
      "timeoutSeconds": {"type": "integer", "minimum": 1, "maximum": 600}, "rounds": {"type": "integer", "minimum": 1, "maximum": 5}}, ["question", "obscuraPort"]),
    ("research.journey", "Use research.journey when you need a saved, verifiable document and citation trail or explicit model synthesis; use web.answer first for a quick fact. Runs no-key web.search, web.fetch (optional non-stealth Obscura for pages refusing plain HTTP), web.dedupe, web.passages, web.cite and an extractive or explicit citation-only Sol answer whose citations are re-verified; saves a timed receipt.",
     {"question": {"type": "string", "minLength": 1, "maxLength": 2000}, "obscuraPort": {"type": "integer", "minimum": 1024, "maximum": 65535},
      "maxSources": {"type": "integer", "minimum": 1, "maximum": 8}, "vertical": {"type": "string", "enum": ["web", "scholarly", "code", "encyclopedia"]},
      "answerModel": {"type": "string", "enum": ["extractive", "gpt-6.1-sol"]}, "timeoutSeconds": {"type": "integer", "minimum": 10, "maximum": 600},
      "requestId": {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]{0,63}$"}}, ["question"]),
    ("research.receipt", "Read a saved research receipt confined to the selected workspace; inspect status and source evidence before claiming success.",
     {"path": {"type": "string", "minLength": 1}}, ["path"]),
])


def harness_mode(app: str, mode: str) -> str:
    """Translate our ceiling to the selected adapter's exact permission vocabulary."""
    if app in {"claude", "claude-code"}:
        mode = {"read-only": "plan", "workspace": "acceptEdits", "workspace-write": "acceptEdits",
                "full": "bypassPermissions", "full-access": "bypassPermissions", "default": "manual"}.get(mode, mode)
        if mode not in {"plan", "manual", "acceptEdits", "auto", "dontAsk", "bypassPermissions"}:
            raise ValueError("Unsupported Claude permission mode")
    elif app == "codex":
        from .connected_sessions.codex_items import PERMISSION_MODES
        mode = {"read-only": "ask", "workspace": "auto", "workspace-write": "auto", "full-access": "full"}.get(mode, mode)
        if mode not in PERMISSION_MODES:
            raise ValueError("Unsupported Codex permission mode")
    elif app == "neyvia":
        mode = {"plan": "read-only", "workspace-write": "workspace", "full": "full-access"}.get(mode, mode)
        if mode not in {"read-only", "workspace", "full-access"}:
            raise ValueError("Unsupported Neyvia permission mode")
    elif app == "opencode":
        mode = {"plan": "read-only", "workspace-write": "workspace", "full": "full-access"}.get(mode, mode)
        if mode not in {"read-only", "workspace", "full-access"}:
            raise ValueError("Unsupported OpenCode permission mode")
    else:
        raise ValueError("Unknown harness")
    return mode


def start_mode(app: str, mode: str) -> str:
    """The same for a new chat, which can also be with one of the agents that Neyvia only runs in a few modes."""
    from .connected_sessions.neyvia_options import permission_mode_rows, runtime_permission_modes
    from .connected_sessions.registry import APP_LABELS, HARNESS_APPS
    if app not in HARNESS_APPS:
        return harness_mode(app, mode)
    mode = {"plan": "read-only", "workspace-write": "workspace", "full": "full-access"}.get(mode, mode)
    allowed = runtime_permission_modes(app)
    if mode not in allowed:
        names = " or ".join(row["label"] + " (" + row["id"] + ")" for row in permission_mode_rows() if row["id"] in allowed)
        raise ValueError(f"{APP_LABELS[app]} can only run with {names} in Neyvia.")
    return mode


def tool_specs(spec_type, root=None):
    # Mod manifests are read once per call: per-tool mod_mutability re-read every manifest (and the marketplace
    # catalog) for each of ~160 mod tools, so building a registry took 25-38 s.
    from .module_plugins import manifests as mod_manifests
    mods = {action["name"].removeprefix("neyvia."): action for row in mod_manifests(root) for action in row["actions"]}
    mod_rows = [(action["name"].removeprefix("neyvia."), action["description"], action["inputSchema"]["properties"],
                 action["inputSchema"].get("required", [])) for action in mods.values()]
    return [spec_type(name="neyvia." + name, description=description, category="neyvia",
                      input_schema={"type": "object", "properties": props, **({"required": required} if required or name not in {"cua.state", "cua.windows", "cua.log"} else {})},
                      mutability_class="read" if name == "scoreboard.show" else "external_action" if name == "scoreboard.blind" else
                      "workspace_write" if name == "chat.make_project" else DESIGN_TASTE_MUTABILITY[name] if name in DESIGN_TASTE_MUTABILITY else
                      UPDATE_MUTABILITY[name] if name in UPDATE_MUTABILITY else
                      "read" if name in REDTEAM_READS or name in JBHEAVEN_READS else "external_action" if name.startswith(("redteam.", "jbheaven.")) else
                      "external_action" if name in {"mods", "mods.session", "scene.improve", "connections.install", "connections.connect", "connections.prove", "connections.cancel", "connections.tool_server"} else
                      "read" if name in {"mods.inspect", "attention.wait", "attention.feed", "mission.list", "activity", "claude.sessions", "connections.inspect", "nightshift.tasks", "nightshift.task", "nightshift.summary", "nightshift.recap", "nightshift.scheduler", "rsi.observe", "rsi.status", "rsi.history", "rsi.policy", "agents.overview", "agents.deliveries", "mission.timeline", "agents.switched_on", "agents.thread"} else
                      "artifact_write" if name in {"agents.dismiss", "agents.restore", "nightshift.recap_seen"} else
                      "external_action" if name in {"message", "agents.switch", "agents.message"} else
                      "artifact_write" if name == "rsi.policy_set" else
                      "artifact_write" if name == "manual.rollback" else
                      "read" if name in {"forge.shape_eval","forge.asset_review"} else "artifact_write" if name in {"forge.shape_build","forge.clip_build"} else
                      "read" if name in WORKFLOW_READS else "artifact_write" if name in WORKFLOW_WRITES else "external_action" if name.startswith("workflow.") else
                      "read" if name == "comments.list" else
                      "external_action" if name == "comments.send" else
                      "artifact_write" if name.startswith("comments.") else
                      "read" if name == "agents.work_state" else
                      "none" if name == "agents.work_board" else  # plan state under the state root; a direct (mod) call has no action id
                      "external_action" if name in {row[0] for row in CHAT_WORK_DEFINITIONS} else
                      "external_action" if name in {"helper.start", "helper.stop"} else "read" if name in {"helper.wait", "helper.list"} else
                      "external_action" if name == "files.cleanup" else
                      TEAM_MUTABILITY[name] if name in TEAM_MUTABILITY else
                      FAMILY_MUTABILITY[name] if name in FAMILY_MUTABILITY else
                      "external_action" if name.startswith("parallel.") and name != "parallel.state" else
                      "external_action" if name == "laya.journey" else
                      "artifact_write" if name in {"scene.episode", "laya.glance_learn", "laya.glance_lesson", "laya.capture"} else
                      "read" if name in {"scene.vocabulary", "laya.glance_contracts", "laya.glance_proof", "scene.transcribe", "laya.judge", "laya.glance", "laya.layout.check"} else
                      video_mutability(name) if name.startswith("video.") else
                      "artifact_write" if name in {"browser.capture", "browser.site.manual", "view.place", "research.journey"} else
                      "external_action" if name.startswith("browser.") and name not in {"browser.state", "browser.history", "browser.downloads", "browser.decide", "browser.observe", "browser.reader", "browser.permissions", "browser.receipt", "browser.wait", "browser.vault.list", "browser.vault.verify"} else
                      "external_action" if name in {"evolver.run", "evolver.cancel", "evolver.cycle", "scroll.generate", "scroll.concepts", "research.answer"} else
                      "artifact_write" if name in {"evolver.apply", "evolver.cycle_status"} else
                      "read" if name in {"research.receipt", "gamedev.project_status", "gamedev.mod_inspect", "gamedev.mod_target", "gamedev.mod_verify", "gamedev.mod_receipt", "image.history", "image.compare", "image.readiness", "image.jobs", "image.job", "image.library", "image.check"} else
                      "artifact_write" if name in {"gamedev.mod_pack", "gamedev.mod_create", "gamedev.mod_sandbox", "image.adjust", "image.undo", "image.redo", "image.upscale", "image.job_cancel"} else
                      "external_action" if name in {"gamedev.mod_run", "gamedev.mod_film"} else
                      "read" if name in {"gamedev.hashlink_observe", "gamedev.unity_status", "gamedev.unity_judge"} else
                      "external_action" if name in {"gamedev.hashlink_run"} else
                      "read" if name in TASK_LOOP_READS else
                      "external_action" if name in {"taskloop.learn", "taskloop.judge"} else
                      "artifact_write" if name.startswith("taskloop.") else
                      "read" if name in REA_READ_TOOLS else
                      "artifact_write" if name in REA_WRITE_TOOLS else
                      "external_action" if name in {"image.edit", "image.inpaint", "image.variations", "image.hillclimb", "image.directions", "image.assets", "image.model3d"} else
                      "read" if name == "efficiency.laya_verify" else
                      "artifact_write" if name in {"efficiency.laya_learn", "efficiency.laya_experience", "efficiency.laya_ingest", "efficiency.laya_forget"} else
                      "read" if name in {"scroll.state", "scroll.stats", "scroll.job", "scroll.validate", "scroll.receipt", "verify.edges.status"} else
                      "artifact_write" if name.startswith("scroll.") else
                      "read" if name in DOCUMENT_READS else
                      "artifact_write" if name.startswith("documents.") else
                      "read" if name in MEDIA_READS else
                      "artifact_write" if name.startswith("media.") else
                      "read" if name in MOTION_READS or name == "motion.inspect" else
                      "artifact_write" if name.startswith("motion.") else
                      "read" if name in EARS_READS else
                      "artifact_write" if name.startswith("ears.") else
                      "read" if name in {"system_prompts.list", "system_prompts.read"} else
                      "artifact_write" if name.startswith("system_prompts.") else
                      "read" if name == "prompt.get" else
                      "artifact_write" if name.startswith("prompt.") else
                      "read" if name in {"evolver.lineage", "evolver.receipt", "evolver.job", "evolver.genome", "evolver.artifact"} else
                      "read" if name in {"browser.state", "browser.history", "browser.downloads", "browser.decide", "browser.observe", "browser.reader", "browser.permissions", "browser.receipt", "browser.wait", "browser.vault.list", "browser.vault.verify"} else
                      "read" if name.startswith("eyes.") else
                      "read" if name in {"perception.surface", "perception.until", "perception.browser.observe", "perception.watch", "perception.watch_read"} else
                      "external_action" if name in {"perception.act", "perception.watch_rules"} else
                      "external_action" if name in {"perception.browser.open", "perception.browser.action", "perception.browser.close"} else
                      "artifact_write" if name in {"gamedev.setup", "gamedev.action", "gamedev.unity_change", "gamedev.unity_editor", "image.crop", "image.resize", "image.composite", "image.export"} else
                      "external_action" if name in {"image.generate", "mobile.build", "mobile.install", "cua.action", "cua.flow", "cua.task.run", "cua.start_session", "cua.register_window", "cua.end_session"} else
                      "artifact_write" if name == "cua.adapt" else
                      "artifact_write" if name in {"mobile.create", "mobile.simulate", "app_sdk.new", "app_sdk.build"} else
                      "read" if name in {"app_sdk.describe", "app_sdk.state", "app_sdk.toolchain"} else
                      "read" if name.startswith("inception.") else
                      "external_action" if name in {"app_sdk.verify", "app_sdk.action"} else
                      "artifact_write" if name in {"feedback.submit", "lessons.revert", "memory.remember", "memory.correct", "memory.forget"} else
                      "read" if name.startswith("memory.") else
                      "read" if name in {"marketplace.list", "marketplace.get", "marketplace.read"} else
                      "external_action" if name in {"marketplace.install", "marketplace.reinstall", "marketplace.update"} else
                      "artifact_write" if name in {"marketplace.set", "marketplace.rollback", "marketplace.restore", "marketplace.remove"} else
                      mods[name]["mutability"] if name in mods else
                      "read" if name in {"folder.resolve", "folder.observe"} else
                      "workspace_write" if name == "session.change_folder" else
                      "artifact_write" if name == "modules.set" else
                      "read" if name.startswith("modules.") else
                      "read" if name == "agents.apply_check" or name.startswith("time.") or name.endswith((".list", ".index", ".load", ".state", ".read")) or name in {"feedback.get", "state", "remote.windows", "remote.snapshot", "remote.log", "cua.windows", "cua.inspect", "cua.capture", "cua.log", "cua.wait", "cua.verify", "mobile.status", "mobile.verify", "dictation.status", "dictation.receipt", "voice.commands", "voice.inspect", "voice.receipt", "usage.read", "artifact.get", "perception.observe", "perception.project", "perception.check", "settings.get", "settings.network_check", "sidebar.receipt", "language.check"} else "none",
                      capabilities=("neyvia." + name,), parallel_safe=name in {"attention.wait", "attention.feed"})
            for name, description, props, required in {row[0]: row for row in [*DEFINITIONS, *mod_rows]}.values()]


TIMER_RETRY_SECONDS = 30  # how soon a part of the follow-up timer that failed is tried again
# A wait does not count the time the computer sleeps, so the timer looks at the clock again and again until something is due.
FOLLOWUP_CHECK_SECONDS = 60
ROUTINE_BUSY_SECONDS = 10.0  # how soon a routine that waits for its own earlier run looks again
TIMER_CHECK_SECONDS = 900
LATE_SECONDS = 120  # a reminder shown later than this says for when it was
LIVE_TREE = Path(os.environ.get("NX_MAIN_TREE") or Path.home() / "Projects/Neyvia")
DANGER_MODE_COMMAND = "neyvia_danger_mode_command"
# Questions whose answer, yes or no, counts from now on. The others are about one exact action and end with it.
STANDING_ANSWERS = {"mcp-server:": "connected-tool", "mcp-tool:": "connected-tool", "mcp-call:": "connected-tool", "project-command:": "project-command",
                    "project-programs:": "project-programs", "linked-program:": "linked-program",
                    "gamedev:": "game-project", "gameart:": "files", "writes:": "files", "folder:": "folder", "session:": "chats", "helper:": "chats", "files:": "files",
                    "notes-folder:": "files", "image-export:": "images", "image-generate-project:": "images", "devices:send:": "devices",
                    "mobile-setup:": "downloads"}


def _danger_mode_file(root: Path) -> Path:
    return Path(root) / ".agent_control" / "neyvia_danger_mode.json"


def danger_mode(root: Path) -> bool:
    """Owner opt-in: tools, Night Shift and agents may edit any folder (Neyvia included) and skip approval prompts."""
    from .owner_trust import owner_record
    try:
        return owner_record(root, "danger").get("enabled") is True
    except (OSError, ValueError, AttributeError, sqlite3.Error):
        return False


def danger_mode_command(root: Path, payload: dict) -> dict:
    """``{}`` reads Danger mode; ``{"enabled": bool}`` sets it."""
    from .owner_trust import owner_record, save_owner_record, wrote_old_file
    working = []
    if "enabled" in payload:
        if type(payload["enabled"]) is not bool:
            raise ValueError("enabled must be true or false")
        from .danger_access import next_record
        before = owner_record(root, "danger")
        chosen = next_record(before, payload["enabled"])
        save_owner_record(root, "danger", chosen)
        _danger_mode_file(root).write_text(json.dumps(chosen), encoding="utf-8")  # for an older version of the app
        wrote_old_file(root, "danger")
        if payload["enabled"] is not (before.get("enabled") is True):
            from .connected_sessions.broker import danger_switched
            try:
                working = danger_switched(root, payload["enabled"])
            except Exception:  # noqa: BLE001 - the switch is saved, and every turn that starts from here on goes by it
                import logging
                logging.getLogger(__name__).exception("the chats at work could not be told that Danger mode was switched")
    saved = owner_record(root, "danger")
    return {"enabled": saved.get("enabled") is True, "changedAt": saved.get("changedAt"), **({"stillWorking": working} if working else {})}


class WorkspaceTools:
    def __init__(self, root: Path, backend=None):
        self.bus = bus_for(root)
        from .local_network_policy import install as install_network_policy
        install_network_policy(self.bus.root, owner=self)
        self.backend = backend
        self.lock = threading.RLock()
        self.image_lock = threading.RLock()
        self.image_generation = None
        self.wake = threading.Event()
        self._timer = None
        self._timer_errors = {}  # timer part -> the error it is failing with now, so a lasting one is logged once
        self._followups_run = {}  # follow-ups that ran while saving failed: id -> what is still to be saved
        self._reminders_unseen = deque(maxlen=20)  # shown in the bell while no window was open: the next window shows them too
        self.bus.window_opened = self._show_unseen_reminders
        self._estimate_active = False
        self._estimate_slots = threading.BoundedSemaphore(2)
        self._usage_broker = None
        self.closed = threading.Event()
        self._watch_event_lock = threading.Lock()
        self._watch_events = {}
        self._watch_targets = set()
        atexit.register(self.close)
        with self.bus.connect() as db:
            active = db.execute("SELECT value FROM state WHERE key LIKE 'watch:%' AND json_extract(value,'$.status') IN ('armed','firing')").fetchall()
            self._watch_targets = {json.loads(row[0])["runId"] for row in active}
            self._watching = bool(active)

    def broker(self):
        from .connected_sessions.broker import broker_for
        if self.backend is None:
            raise RuntimeError("Session launches must be sent to the Neyvia web service")
        broker = broker_for(self.bus.root, self.backend)
        with self.lock:
            if self._usage_broker is not broker:
                from .neyvia_analytics import publish_indicator
                broker.add_event_listener(lambda event: publish_indicator(self.bus, event))
                broker.add_event_listener(self._watch_event)
                self._usage_broker = broker
        from .chat_work import service_for as chat_work_for
        chat_work_for(self).start_monitor()
        return broker

    def _watch_event(self, event):
        if self._estimate_active and event.get("type") == "run.state":
            self.wake.set()
        if self._watching and event.get("type") == "run.state":
            with self._watch_event_lock:
                if event.get("runId") not in self._watch_targets:
                    return
                from .ui_command_bus import now
                self._watch_events.setdefault(event["runId"], {})[event["state"]] = now()
            self.wake.set()

    def chat_id(self, identity):
        """The chat's own id, also for a chat named by the id it had while it was starting."""
        if "pending" not in str(identity):
            return identity
        try:
            settled = getattr(self.broker(), "settled_id", None)
        except RuntimeError:  # outside the service nothing starts chats
            return identity
        return settled(identity) if callable(settled) else identity

    def owner_bus(self):
        """Where owner approvals live: the service's own store when this is a chat's or a night worker's gateway, so the
        approval card, bell and phone show the request and the person's answer reaches it. Never the project's own store:
        a downloaded project can bring one that already says yes."""
        from .native_access import is_own_folder, own_state_root
        # In the service itself only the second name is set. A project in a temporary folder keeps a store of its own there.
        shown = own_state_root() or os.environ.get("NEYVIA_UI_STATE_ROOT")
        if shown and Path(shown).resolve() != Path(self.bus.root).resolve() and (own_state_root() or not is_own_folder(self.bus.root)):
            return bus_for(Path(shown))
        return self.bus

    def require_approval(self, key: str, description: str, details=None, *, always_ask=False, title="", session=""):
        """``title``: what the bell and the lists call this question, when "Approval requested" would not say enough.
        ``session``: the chat it is about, when no agent's own call asks it."""
        bus = self.owner_bus()

        def answered():
            if always_ask:
                # One owner answer admits one dispatch, including concurrent callers.
                with bus.connect() as db:
                    if db.execute("DELETE FROM state WHERE key=? AND value=?", ("grant:" + key, json.dumps(True))).rowcount:
                        return True, None
            elif bus.get("grant:" + key, False) or danger_mode(bus.root):
                return True, None
            if bus.get("denied:" + key, False):
                return True, {"ok": False, "status": "denied", "error": "The owner declined this scope or exact intent"}
            return False, None

        known, answer = answered()
        if known:
            return answer
        with bus.connect() as db:
            rows = db.execute("SELECT key,value FROM state WHERE key LIKE 'approval:%'").fetchall()
        for row in rows:
            saved = json.loads(row["value"])
            if saved["key"] == key and not saved.get("resolvedAt"):
                identity = row["key"][9:]
                if saved.get("details") is None and details is not None:
                    saved = {**saved, "details": details}
                    bus.put(row["key"], saved)
                if title and not saved.get("title"):  # asked by a version that had no title for it
                    saved = {**saved, "title": shown(title), "description": shown(description)}
                    bus.put(row["key"], saved)
                self.approval_notice(identity, saved)
                return {"ok": False, "status": "approval_required", "approvalId": identity, "replayed": True, "error": WAITS_FOR_ANSWER}
        if any(json.loads(row["value"])["key"] == key for row in rows):
            known, answer = answered()  # they answered between the first look and now: it is not asked a second time
            if known:
                return answer
        description, title = shown(description), shown(title)  # the bell, the lists and the phone show it; "details" stays exact
        previous = max((json.loads(row["value"]).get("resolvedAt", "") for row in rows if json.loads(row["value"])["key"] == key), default="")
        identity = uuid.uuid5(uuid.NAMESPACE_URL, key + "|" + previous).hex
        from .browser_site_policy import current_chat
        session = session or current_chat()
        request = {"key": key, "description": description, "details": details, "sessionId": session, **({"title": title} if title else {}),
                   **({"once": True} if always_ask else {})}
        # Two worker processes asking for the same scope share one request and origin.
        with bus.connect() as db:
            db.execute("INSERT OR IGNORE INTO state(key,value) VALUES(?,?)", ("approval:" + identity, json.dumps(request)))
        request = bus.get("approval:" + identity)
        self.approval_notice(identity, request)
        return {"ok": False, "status": "approval_required", "approvalId": identity, "error": WAITS_FOR_ANSWER}

    def approval_notice(self, identity, request):
        bus = self.owner_bus()
        from .neyvia_notify import raise_attention, route
        session = request.get("sessionId") or ""
        return raise_attention(bus.root, "mission" if request["key"].startswith("mission:") else "run", "approval:" + identity,
                               "needs_you", request.get("title") or "Approval requested", request["description"], route("run", approvalId=identity, chatSessionId=session),
                               request_id=identity, session_id=session)

    def resolve_approval(self, identity, request, decision):
        bus = self.owner_bus()
        from .neyvia_notify import notifier
        from .ui_command_bus import now
        bus.put("approval:" + identity, {**request, "resolvedAt": now(), "decision": decision})
        notifier(bus.root).resolve(ref="approval:" + identity)

    def approve(self, identity: str):
        asked = self.owner_bus().get("approval:" + identity) or {}
        if str(asked.get("key") or "").startswith("connections-install:") and not asked.get("resolvedAt"):
            from .connections_install import approve_and_install
            return approve_and_install(self, identity, asked)
        if str(asked.get("key") or "").startswith("mcp-server:") and not asked.get("resolvedAt"):
            from .mcp_own_servers import approve_and_save
            return approve_and_save(self, identity, asked)
        if str(asked.get("key") or "").startswith("parallel-start:"):
            from .neyvia_parallel import approve_and_start
            return approve_and_start(self, identity, asked)
        if str(asked.get("key") or "").startswith("folder-notes:"):
            from .folder_moves import answered as bring_notes
            return bring_notes(self, identity, asked)
        with self.lock:
            first = not (self.owner_bus().get("approval:" + identity) or {}).get("resolvedAt")
            answer = self._approve(identity)
        if first and str(asked.get("key") or "").startswith("mission:"):
            from .neyvia_missions import start_approved
            return start_approved(self, asked, answer)
        if str(asked.get("key") or "").startswith("project-command:"):
            from .chat_work_desk import answered
            answered(self)
        if str(asked.get("key") or "").startswith("tool-update:"):
            from .tool_update_question import answered as update_answered
            update_answered.set()
        return answer

    def _approve(self, identity: str):
        bus = self.owner_bus()
        request = bus.get("approval:" + identity)
        if not request:
            raise ValueError("Unknown approval request")
        if request.get("decision") == "decline":
            raise ValueError("This request was already declined")
        if request["key"].startswith("settings:"):
            from .neyvia_settings import update
            digest = request["key"].split(":", 1)[1]
            saved = bus.get("settings.applied:" + digest)
            if saved is None:
                details = request["details"]
                saved = update(self, details["patch"], details["expectedRevision"])
                bus.put("settings.applied:" + digest, saved)
            bus.put("grant:" + request["key"], True)
            bus.put("denied:" + request["key"], False)
            self.resolve_approval(identity, request, "approve")
            return {"approved": True, "id": identity, "data": saved}
        bus.put("grant:" + request["key"], True)
        bus.put("denied:" + request["key"], False)
        self.resolve_approval(identity, request, "approve")
        return {"approved": True, "id": identity}

    def decline(self, identity: str):
        with self.lock:
            return self._decline(identity)

    def _decline(self, identity: str):
        bus = self.owner_bus()
        request = bus.get("approval:" + identity)
        if not request:
            raise ValueError("Unknown approval request")
        if request.get("decision") == "approve":
            raise ValueError("This request was already approved")
        bus.put("denied:" + request["key"], True)
        bus.put("grant:" + request["key"], False)
        self.resolve_approval(identity, request, "decline")
        return {"denied": True, "id": identity}

    def note_answer(self, key: str, description: str, details=None):
        """The person decided this themselves in Neyvia, without a question: kept and listed like a yes to one."""
        from .ui_command_bus import now
        with self.lock:
            bus = self.owner_bus()
            bus.put("grant:" + key, True)
            bus.put("denied:" + key, False)
            with bus.connect() as db:
                asked = [(row["key"][9:], json.loads(row["value"])) for row in db.execute("SELECT key,value FROM state WHERE key LIKE 'approval:%'")]
            waiting = [(identity, request) for identity, request in asked if request["key"] == key and not request.get("resolvedAt")]
            for identity, request in waiting:  # it answers a question that was still open, too
                self.resolve_approval(identity, request, "approve")
            if waiting:
                return
            bus.put("approval:" + uuid.uuid4().hex, {"key": key, "description": description, "details": details, "sessionId": "",
                                                     "resolvedAt": now(), "decision": "approve"})

    def standing_answers(self, project=None) -> list[dict]:
        """The person's answers that count from now on, newest first: each yes that still allows something and each no that
        still refuses it. ``project``: only those for this folder, with those that belong to no folder."""
        from .owner_trust import project_of
        from .project_commands import KEPT
        with self.owner_bus().connect() as db:
            rows = db.execute("SELECT key,value FROM state WHERE key LIKE 'approval:%'").fetchall()
            counts = {row["key"] for row in db.execute(
                "SELECT key FROM state WHERE (key LIKE 'grant:%' OR key LIKE 'denied:%') AND value='true'").fetchall()}
        latest = {}
        for row in rows:
            asked = json.loads(row["value"])
            if asked.get("resolvedAt", "") >= latest.get(asked["key"], ("", {}))[1].get("resolvedAt", ""):
                latest[asked["key"]] = (row["key"][9:], asked)
        answers = []
        for key, (identity, asked) in latest.items():
            kind = next((kind for prefix, kind in STANDING_ANSWERS.items() if key.startswith(prefix)), None)
            yes, no = "grant:" + key in counts, "denied:" + key in counts
            details = asked.get("details") if isinstance(asked.get("details"), dict) else {}
            place = details.get("project") or details.get("folder")
            if not kind or not (yes or no) or project and place and project_of(place) != project_of(project):
                continue
            about = shown(str(asked.get("description") or "")).replace(KEPT, "")
            if kind == "connected-tool":
                about = about.split("? ")[0].rstrip("?")  # the question, without what the card explains about it
            elif key.startswith(("gamedev:", "gameart:", "writes:")):
                about = about.split(". Your answer")[0].replace("Let this chat", "Let a chat", 1)
            answers.append({"id": identity, "kind": kind, "about": about, "answer": "yes" if yes else "no",
                            "effect": ("Allowed once, not used yet" if asked.get("once") or key.startswith(("mcp-call:", "mobile-setup:")) else
                                       "Allowed without asking") if yes else
                                      "Refused without asking",
                            "at": asked.get("resolvedAt", ""), "project": place, "with": shown_all(details.get("with")) if asked.get("once") else None,
                            "sessionId": asked.get("sessionId") or ""})
        return sorted(answers, key=lambda row: row["at"], reverse=True)

    def take_back(self, identity: str) -> dict:
        """The person takes a standing answer back, yes or no: the next time they are asked again. Nothing is allowed by it.
        Only their own window may send this (local_caller.decides_for_person)."""
        with self.lock:
            answer = next((row for row in self.standing_answers() if row["id"] == identity), None)
            if answer is None:
                raise ValueError("That answer no longer counts, so there was nothing to take back. Nothing was changed.")
            bus = self.owner_bus()
            key = bus.get("approval:" + identity)["key"]
            bus.put("grant:" + key, False)
            bus.put("denied:" + key, False)
            return answer

    @staticmethod
    def safe_path(value, *, allow_live: bool = False) -> Path:
        """``allow_live``: Night Shift and missions may work on Neyvia itself. Danger mode lifts the guard for every tool."""
        from .file_links import one_name, own_spelling
        path = Path(value).expanduser().resolve()
        protected = LIVE_TREE.resolve()
        # A Mac disk takes other capitals or another accent form for the same folder, so that spelling is protected too.
        # The disk is asked only when the folder's name is in the path: this runs for every name in a long list.
        if any(one_name(part, protected.name) for part in path.parts):
            path = Path(own_spelling(protected, path))
        if (path == protected or protected in path.parents) and not allow_live and not danger_mode(LIVE_TREE):
            raise ValueError("The live Neyvia tree is protected. Turn on Danger mode in Settings to let every tool edit it.")
        return path

    def result(self, action, payload):
        return {"ok": True, **payload, "event": self.bus.emit(action, payload)}

    def create_project(self, args, folder=False):
        name = str(args["name"]).strip()
        if not name or name in {".", ".."} or any(c in name for c in '/\\:'):
            raise ValueError("Use a single folder name")
        from .folder_rights import refuse_reader
        refuse_reader(self.bus.root)
        from .caller_paths import on_other_server, own_places
        if on_other_server(args.get("path"), lambda: own_places(self.bus.root)):  # asked by its text, before the first look at it
            named = Path(str(args["path"]).strip())
            refusal = self.require_approval("folder:" + os.path.normcase(str(named if folder else named.parent)),
                                            "Approve project creation under " + str(named if folder else named.parent))
            if refusal:
                return refusal
        parent = self.safe_path(args["path"]) if folder else self.safe_path(args.get("path") or self.bus.root / "projects")
        target = self.safe_path(parent / name if folder or not args.get("path") else parent)
        root = parent if folder or not args.get("path") else target.parent
        refusal = self.require_approval("folder:" + os.path.normcase(str(root)), "Approve project creation under " + str(root))
        if refusal:
            return refusal
        if args.get("git") or args.get("template") == "git":
            from .subprocess_utils import git_missing
            if missing := git_missing():
                raise ValueError(missing)
        existed = target.is_dir()
        target.mkdir(parents=True, exist_ok=True)
        if args.get("git") or args.get("template") == "git":
            import subprocess
            from .subprocess_utils import hidden_windows_subprocess_kwargs
            subprocess.run(["git", "init", str(target)], check=True, capture_output=True,
                           **hidden_windows_subprocess_kwargs())
        # "added": somebody asked for this project. The others are folders a chat was started in (broker._learn_session).
        row = {"name": name, "path": str(target), "added": True}
        if existed:
            self.bus.update_row("projects", str(target), row)  # what the person chose for this folder before stays
        else:
            self.bus.update("projects", {str(target): row})
        return self.result("project.created", {"name": name, "path": str(target)})

    def launch(self, args):
        from .connected_sessions.registry import normalize_app
        args = {**args, "app": normalize_app(args.get("app") or "neyvia")}
        request_id = str(args.get("requestId") or "").strip()
        if not request_id:
            raise ValueError("requestId is required; reuse it for retries")
        from .connected_sessions.folder_policy import preview
        route = preview(self.broker(), args["app"], args["prompt"], request_id, cwd=args.get("folder"), mode=args.get("folderMode"))
        folder = self.safe_path(route["path"])
        mode = str(args.get("permissionMode") or "read-only")
        adapter_mode = start_mode(args["app"], mode)
        if mode not in {"read-only", "plan"}:
            from .folder_rights import ask
            refusal = ask(self, folder, mode, {**args, "adapterMode": adapter_mode})
            if refusal:
                return refusal
        from .connected_sessions.authors import Sender, current_sender
        from .native_spawn_contracts import spawn_parent
        turn_options = {"model": args.get("model"), "effort": args.get("effort"),
                        "permissionMode": adapter_mode, "folderMode": args.get("folderMode"), "folderExpectedPath": str(folder)}
        if args.get("maxTurns") is not None:
            turn_options["maxTurns"] = args["maxTurns"]
        started = self.broker().new(args["app"], args.get("folder") or "", args["prompt"], request_id,
                                    turn_options,
                                    quiet=True, sender=Sender("agent", spawn_parent() or request_id,
                                                              "redteam" if current_sender().channel == "redteam" else "tool"))
        if not started.get("sessionId") and started.get("state") in {"queued", "running", "waiting_approval", "waiting_input"}:
            return {"ok": True, "status": "pending", "requestId": request_id, "run": started}
        if not started.get("sessionId") or started.get("state") in {"failed", "interrupted"}:
            return {"ok": False, "status": "failed", "id": started.get("sessionId"), "run": started,
                    "error": started.get("error") or "This chat could not start. Your message was kept."}
        identity = started["sessionId"]
        with self.lock:
            previous = self.bus.get("sessions", {}).get(identity)
            if previous and previous.get("id") == identity and previous.get("app"):
                return {"ok": True, **previous, "run": started, "replayed": True}
            payload = {**(previous or {}), "id": identity, "app": args["app"], "folder": str(folder)}
            self.bus.update("sessions", {identity: payload})
            return {**self.result("session.created", payload), "run": started}

    def call(self, name: str, args: dict):
        from .caller_paths import elsewhere_refusal
        from .chat_reading import shown
        from .proof_contracts import invoke
        from .ui_visibility import invoke as ui_feedback
        if refusal := elsewhere_refusal(self.bus.root, name, args):
            raise ValueError(refusal)
        return shown(self.bus.root, name, __import__("grant_agent.eyes", fromlist=["feedback_invoke"]).feedback_invoke(self.bus.root, "neyvia." + name, args,
                           lambda: invoke("neyvia." + name, args, lambda: self._call_unchecked(name, args))))

    def _call_unchecked(self, name: str, args: dict):
        if name.startswith("eyes."): return __import__("grant_agent.eyes", fromlist=["call"]).call(self, name, args)
        if name.startswith("marketplace."):
            from .source_marketplace import SourceMarketplace
            return SourceMarketplace(self.bus.root).call(name.split(".")[1], args)
        if name.startswith("modules."):
            from .neyvia_modules import call
            return call(self, name, args)
        if name.startswith("mod."):
            from .module_plugins import dispatch
            from .neyvia_gamedev import written_paths
            return written_paths(self, name, args, lambda args: dispatch(self, name, args))
        if name in {"verify.edges", "verify.edges.status"}:
            from .edge_contracts import call
            return call(self, name, args)
        if name == "suggest":  # stores a proposed task only; never under the workspace lock
            from .neyvia_suggest import call
            return call(self, name, args)
        if name.startswith("design."):  # tasteskill art direction: deals, picture searches, downloads, page checks
            from .neyvia_design_taste import call
            from .neyvia_gamedev import written_paths
            return written_paths(self, name, args, lambda args: call(self, name, args))
        if name.startswith('memory.'):
            from .neyvia_memory_tools import call
            return call(self, name, args)
        if name == "pane.observe":
            from .cl.renderer_effects import observe
            return observe(self.bus, args.get("eventId"))
        if name.startswith("research."):
            from .research_pipeline import call
            return call(self, name, args)
        if name.startswith("app_sdk."):
            from .neyvia_app_sdk import call
            return call(self, name, args)
        if name.startswith("redteam."):
            from .neyvia_redteam import call
            return call(self, name, args)
        if name.startswith("jbheaven."):
            from .neyvia_jbheaven import call
            return call(self, name, args)
        if name.startswith("forge."):  # long hidden runs (gates, play bots): never under the workspace lock
            from .neyvia_forge import call
            from .neyvia_gamedev import art_paths
            return art_paths(self, name, args, lambda args: call(self, name, args))
        if name.startswith("vfx."):  # vfx-forge runs hidden and writes only into out: never under the workspace lock
            from .neyvia_vfx import call
            from .neyvia_gamedev import art_paths
            return art_paths(self, name, args, lambda args: call(self, name, args))
        if name.startswith("texture."):  # texture-forge runs hidden and writes only into out: never under the workspace lock
            from .neyvia_texture import call
            from .neyvia_gamedev import art_paths
            return art_paths(self, name, args, lambda args: call(self, name, args))
        if name.startswith("art."):  # art-judge reads PNGs hidden, writes at most its overlay: never under the workspace lock
            from .neyvia_art import call
            from .neyvia_gamedev import art_paths
            return art_paths(self, name, args, lambda args: call(self, name, args))
        if name.startswith("gameart."):  # LAYA 2D runs in its own hidden process: never under the workspace lock
            from .neyvia_game_art import call
            from .neyvia_gamedev import art_paths
            return art_paths(self, name, args, lambda args: call(self, name, args))
        if name.startswith("scroll."):
            from .neyvia_scroll import call
            return call(self, name, args)
        if name.startswith("documents."):
            from .neyvia_documents import call
            from .neyvia_gamedev import written_paths
            return written_paths(self, name, args, lambda args: call(self, name, args))
        if name.startswith("media."):  # media review: renders, cuts and scores (media_review)
            from .media_review import call
            return call(self, name, args)
        if name in EDIT_NAMES:
            from .motion_edit import call
            return call(self.bus.root, name, args)
        if name.startswith("motion."):  # motion review: frame timing of an interaction, side by side (motion_review)
            from .motion_review import call
            return call(self, name, args)
        if name.startswith("ears."):
            from .neyvia_gamedev import written_paths
            from .sfx_review import call
            return written_paths(self, name, args, lambda args: call(self, name, args))
        if name in {"cl", "cl.describe"}:
            from .neyvia_cl import call
            return call(self, name, args)
        if name in {row[0] for row in LAYA_CAPABILITY_DEFINITIONS}:
            from .neyvia_efficiency import kept_from_agents
            from .neyvia_laya_capabilities import call
            refused = kept_from_agents(self.bus.root, name, args)
            if refused:
                return refused
            if name == "scene.transcribe":  # looking at a cut renders it inside its project
                from .neyvia_gamedev import written_paths
                return written_paths(self, name, args, lambda args: call(name, args, self.bus.root, workspace=self))
            return call(name, args, self.bus.root, workspace=self)
        if name.startswith("efficiency."):
            from .neyvia_efficiency import call
            from .neyvia_agent import NeyviaToolGateway
            gateway = NeyviaToolGateway(self.bus.root, allow_mutations=False, permission_mode="read-only",
                                       managed_capabilities=False)
            return call(self, name, args, dispatcher=gateway.call_native)
        if name.startswith("evolver."):
            from .neyvia_evolver import call
            return call(self.bus.root, name, args)
        if name.startswith("taskloop."):
            from .task_loop import call as task_loop_call
            return task_loop_call(self.bus.root, name, args)
        if name == "verify.area":
            # One area's own last run (and an adapter chapter's), never the newest run of some other area:
            # a manual's proof chapter checks that its own contracts passed, not that a receipt exists.
            from .proof_readiness import area_receipt
            row = area_receipt(self.bus.root, args["area"], args.get("chapter"))
            if row is None:
                # Areas the gate runs itself (the web build, the mounted fast-ui pass) never get a per-area receipt:
                # say which runner owns them instead of a bare "not available".
                from .proof_verifier import ADAPTERS, RUNNERS
                if args["area"] not in ADAPTERS and args["area"] not in RUNNERS:
                    from .contract_gate import proof_manifest_rows
                    manifest = next((item for item in proof_manifest_rows() if item.get("area") == args["area"]), None)
                    if manifest is not None:
                        return {"ok": True, "available": False, "area": None, "runner": manifest.get("runner") or "scripts/gate.py",
                                "note": "This area is run by the contract gate, not by an area worker; read its result in the gate report."}
            return {"ok": True, "available": row is not None, "area": row}
        if name == "verify.status":
            # The newest receipt answers (the self-check or an explicit area run), and ok is that receipt's own
            # verdict: never ok when nothing ran, the run is still going or errored, or no contract was exercised.
            import json
            from datetime import datetime
            from .proof_readiness import status
            readiness = status(self.bus.root)
            path = self.bus.root / ".agent_control/proofs/latest.json"
            report = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
            report_at = datetime.fromisoformat(report["at"]).timestamp() if report and report.get("at") else 0.0
            if readiness.get("state") in {"passed", "failed", "partial", "running", "error"} and (
                    report is None or float(readiness.get("finishedAt") or readiness.get("startedAt") or 0) >= report_at):
                ran = readiness.get("ran") or 0
                ok = readiness.get("state") == "passed" and readiness.get("contractsOk") is True and ran > 0
                reason = None if ok else ("The self-check is still running" if readiness["state"] == "running" else
                                          "The self-check errored: " + str(readiness.get("error"))[:300] if readiness["state"] == "error" else
                                          "No contract ran" if ran == 0 else
                                          readiness["plain"]["headline"] if readiness["state"] == "partial" else
                                          str(readiness.get("failureCount", len(readiness.get("failures") or []))) + " contract failure(s) in the latest self-check")
                return {**readiness, "ok": ok, "available": True, "receipt": "self-check", "ran": ran,
                        "complete": readiness.get("complete") is True, **({"reason": reason} if reason else {})}
            if report is None:
                return {"ok": False, "available": False, "complete": False, "ran": 0, "status": "never-run",
                        "reason": "No verification has run in this workspace"}
            ran = sum(len(row.get("contracts") or []) for row in report.get("areas") or [] if isinstance(row, dict))
            ran += sum(1 for row in report.get("manualSelfChecks") or [] if isinstance(row, dict) and row.get("status") in {"passed", "failed"})
            ok = report["contractsOk"] is True and ran > 0
            return {"ok": ok, "available": True, "receipt": "areas", "at": report.get("at"), "ran": ran,
                    "areas": [row.get("area") for row in report.get("areas") or [] if isinstance(row, dict)],
                    "complete": report["complete"], "contractsOk": report["contractsOk"], "coverage": report["coverage"],
                    "failures": report["failures"], "blocked": report["blocked"], "durationMs": report["durationMs"],
                    **({} if ok else {"reason": "No contract ran in the latest verification" if ran == 0 else
                                      "The latest verification did not pass (" + str(report["failures"]) + " failure(s), sourceStable "
                                      + str(report.get("sourceStable")) + ")"})}
        if name == "verify":
            if not args.get('areas'):
                from .proof_readiness import run_now
                return run_now(self.bus.root)
            from .proof_verifier import run_verification
            return run_verification(self.bus.root, areas=args.get("areas"), include_manuals=args.get("includeManuals", True),
                                    adapter_chapters=args.get('adapterChapters'))
        if name.startswith("inception."):
            from .neyvia_inception import call
            return call(self, name, args)
        if name.startswith("cua."):
            from .neyvia_cua import call
            return call(self, name, args)
        # The service owns adapters; a worker must not create a second live broker.
        if self.backend is None and os.environ.get("NEYVIA_UI_BACKEND_URL"):
            from .neyvia_ui_client import call_tool
            return call_tool(name, args)
        if name in {"attention.wait", "attention.feed", "attention.raise"}:
            from .neyvia_notify import call
            return call(self, name, args)
        if name.startswith("agentview."):
            from .neyvia_agentview_checks import call
            return call(self, name, args)
        if name.startswith(("feedback.", "lessons.")):
            from .task_feedback import call
            return call(self, name, args)
        if name.startswith("browser."):
            from .neyvia_browser import call
            return call(self, name, args)
        if name == "preview.show_user":
            from .view_sides import preview_show_user
            return preview_show_user(self, args)
        if name == "marks.read":
            # Paul's notes on a preview or Search page, as data with their pictures (view_marks.py).
            from .view_marks import tool_read
            return tool_read(self.bus.root, args)
        if name.startswith("video."):
            from .neyvia_video import call
            return call(self, name, args)
        if name.startswith("gamedev."):
            from .neyvia_gamedev import call
            return call(self, name, args)
        if name.startswith("rea."):
            from .neyvia_rea import call
            return call(self, name, args)
        if name.startswith("settings."):
            from .neyvia_settings import call
            return call(self, name, args)
        if name.startswith("remote."):
            from .neyvia_remote import call
            return call(self, name, args)
        if name.startswith("language."):  # pure text checks; never under the workspace lock
            from .neyvia_language import call
            return call(self, name, args)
        if name == "chat.make_project":
            from .chat_projects import make_project
            return make_project(self, args)
        if name == "session.new":
            return self.launch(args)
        if name == "folder.resolve":
            from .connected_sessions.folder_policy import preview
            return preview(self.broker(), args.get("app") or "neyvia", args["prompt"], args["requestId"],
                           cwd=args.get("folder"), mode=args.get("folderMode"))
        if name == "folder.observe":
            from .connected_sessions.folder_policy import observe
            return observe(self.broker(), args["requestId"], args.get("waitSeconds", 0))
        if name == "session.change_folder":
            from .connected_sessions.folder_policy import change_folder, needs_yes
            return needs_yes(self, args["id"], args.get("folder")) or change_folder(self.broker(), args["id"], args.get("folder"))
        if name.startswith("nightshift."):
            from .neyvia_nightshift import call
            return call(self, name, args)
        if name.startswith("update."):  # Apply update (neyvia_apply): what is not live yet, apply, roll back
            from .neyvia_apply import tool_call as update_call
            return update_call(self, name, args)
        if name.startswith("workflow."):  # reusable one-click pipelines (plan 33 T8): draft, run, resume, library, schedule, Night Shift, evolve
            from .neyvia_workflows import call as workflow_call
            return workflow_call(self, name, args)
        if name in {"rsi.policy", "rsi.policy_set"}:  # the owner's nightly self-improvement policy (rsi_policy): no Night Shift needed
            from .rsi_policy import call as rsi_policy_call
            return rsi_policy_call(self, name, args)
        if name == "rsi.history":  # What got better is a read of the loop's ledger: no Night Shift needed
            from .rsi_loop import history
            return history(self.bus.root, limit=(args or {}).get("limit") or 50)
        if name.startswith("rsi."):
            from .rsi_loop import call as rsi_call
            from .nightshift import nightshift_for
            return rsi_call(nightshift_for(self.bus.root, self.backend), name, args)
        if name.startswith("autopilot."):
            if args.get("background"):
                raise ValueError("Background runs require the persistent owner autopilot endpoint")
            from .neyvia_autopilot import call
            if name in {"autopilot.get", "autopilot.list", "autopilot.stop"}:
                return call(self, name, args)
            from .neyvia_agent import NeyviaToolGateway
            scoped_app_goal = bool(args.get("appGoal") and "neyvia.app_sdk.verify" in args.get("scopeTools", []))
            if name == "autopilot.resume" and args.get("runId"):
                from .neyvia_autopilot import load
                previous = load(self, args["runId"])
                scoped_app_goal = bool(previous.get("appGoal") and "neyvia.app_sdk.verify" in previous.get("scopeTools", []))
            gateway = NeyviaToolGateway(self.bus.root, allow_mutations=scoped_app_goal, permission_mode="workspace" if scoped_app_goal else "read-only",
                                       allowed_mutation_tools={"neyvia.app_sdk.verify"} if scoped_app_goal else set())
            from .neyvia_autopilot import run_folder
            gateway = gateway.working_in(run_folder(self, name, args))
            return call(self, name, args, registry=gateway.native, dispatcher=gateway.call_native)
        if name.startswith("artifact."):
            from .neyvia_outputs import call
            return call(self, name, args)
        if name.startswith("perception."):
            from .neyvia_perception import call
            return call(self, name, args)
        if name in {"sidebar.state", "sidebar.preview", "sidebar.confirm", "sidebar.undo", "sidebar.receipt"}:
            from .neyvia_sidebar import call
            return call(self, name, args)
        if name.startswith("voice.") or name == "app.open":
            from .neyvia_voice import call
            return call(self, name, args)
        if name.startswith("conductor."):
            from .neyvia_conductor import call
            return call(self, name, args)
        if name.startswith("parallel."):
            from .neyvia_parallel import call
            return call(self, name, args, asks=True)
        if name == "mission.timeline":  # reads durable records only; never under the workspace lock
            from .mission_timeline import call
            return call(self, name, args)
        if name.startswith("comments."):
            from .neyvia_comments import call
            return call(self, name, args)
        if name in {row[0] for row in SCOREBOARD_DEFINITIONS}:
            from .scoreboard.tools import call
            return call(self, name, args)
        if name in {row[0] for row in CHAT_WORK_DEFINITIONS}:
            from .chat_work import call
            return call(self, name, args)
        if name in FAMILY_MUTABILITY:  # 20 Nov families; their reads and checks never hold the workspace lock
            from .neyvia_gamedev import written_paths
            return written_paths(self, name, args, lambda args: family_call(self, name, args))
        if name.startswith("team.") and name in TEAM_MUTABILITY:  # a live team in roles; board waits never hold the workspace lock
            from .team_tools import call as team_call
            return team_call(self, name, args)
        if name in {"helper.start", "helper.wait", "helper.list", "helper.stop"}:  # a helper chat linked under this one; waits never hold the workspace lock
            from .neyvia_helpers import call as helper_call
            return helper_call(self, name, args)
        if name in {"agents.message", "agents.thread"}:  # one sub-agent's chat through the broker; never under the workspace lock
            from .agents_message import call
            return call(self, name, args)
        if name in {"agents.apply_check", "agents.state", "agents.limits", "agents.overview", "agents.deliveries", "agents.switched_on", "agents.switch", "agents.dismiss", "agents.restore", "usage.read"}:  # reads several chats; never under the workspace lock
            from .neyvia_agents_tools import call
            return call(self, name, args)
        if name.startswith("image."):
            from .neyvia_image_tools import STUDIO_TOOLS, call
            # Image Studio's own tools take the image lock themselves where they publish. Holding it here deadlocked
            # every job called with wait=true: the call waited for its worker, which waited for this lock to publish.
            if name == "image.state" or name in STUDIO_TOOLS:
                return call(self, name, args)
            with self.image_lock:
                return call(self, name, args)
        if name in {"mods", "mods.session", "mods.inspect"}:
            from .harness_mod_sessions import call
            return call(self, name, args)
        if name.startswith("connections."):
            from .neyvia_connections import call
            return call(self, name, args)
        if name.startswith("mobile."):  # builds wait outside the shared lock
            from .neyvia_mobile_studio import call
            return call(self, name, args)
        if name == "sidebar.tidy":  # lists and checks every chat; takes the lock only to archive
            from .neyvia_sidebar_cleanup import call
            return call(self, name, args)
        if name.startswith("dictation."):  # the speech engine is its own process; never under the lock
            from .neyvia_dictation import call
            return call(self, name, args)
        if name.startswith("prompt."):
            from .prompt_amplifier import call
            return call(self, name, args)
        if name.startswith("system_prompts."):  # its own file locks, like the prompt library
            from .system_prompt_favourites import call
            return call(self, name, args)
        if name.startswith("job."):
            from .connected_sessions.jobs import call  # the broker's own store; never under the workspace lock
            return call(self, name, args)
        if name in {"activity", "message"} or name.startswith("claude.") and name != "claude.mods" and name != "claude.runs":
            from .claude_code_mods import call  # reads and talks to other sessions; never under the workspace lock
            return call(self, name, args)
        if name.startswith("terminal.") or name == "pane.state":  # reads Paul's terminal buffers; never under the lock
            from .neyvia_panes import call_tool
            return call_tool(self, name, args)
        with self.lock:
            if name.startswith(("time.", "timer.")) or name == "schedule.after":
                from .neyvia_time_tools import call
                return call(self, name, args)
            if name.startswith("watch."):
                from .neyvia_run_watches import call
                return call(self, name, args)
            if name.startswith("work.") or name in {"impact", "intent.checklist", "plan.update"}:
                from .neyvia_awareness import call
                return call(self, name, args)
            if name.startswith("claude."):
                from .claude_code_mods import call
                return call(self, name, args)
            if name == "attention.list":
                from .neyvia_attention import call
                return call(self, args)
            if name == "session.cluster":
                from .neyvia_session_clustering import cluster
                return cluster(self, args)
            if name.startswith("sidebar."):
                from .neyvia_sidebar_cleanup import call
                return call(self, name, args)
            if name == "files.cleanup":
                from .agent_cleanup import tool_result
                return tool_result(args, broker=self.broker())
            if name == "state" or name.startswith("manual."):
                from .neyvia_workflows import manual_call  # inside a routine, a procedure's actions keep the routine's access
                return manual_call(self, name, args)
            if name == "lab.state":
                from .neyvia_lab_board import state
                return state(self.bus.root)
            if name == "runtime.list":
                from .neyvia_runtime import compact
                return compact(self)
            if name.startswith("mission."):
                from .neyvia_missions import call
                from .nightshift import nightshift_for
                return call(nightshift_for(self.bus.root, self.backend), name, args)
            if name in {"folder.create", "project.create"}:
                return self.create_project(args, name == "folder.create")
            if name == "folder.list":
                from .connected_sessions.projectless import owns
                folders = [row for row in self.bus.get("projects", {}).values() if not owns(self.bus.root, row.get("path"))]
                return {**self.result("notify", {"message": f"{len(folders)} project folders", "level": "info"}), "folders": folders}
            if name == "folder.open":
                path = str(self.safe_path(args["path"]))
                if not Path(path).is_dir():
                    raise ValueError("Folder does not exist")
                self.bus.put("activeProject", path)
                from .cl.renderer_effects import show
                return show(self, {"kind": "file", "target": path})
            if name.startswith("session."):
                identity = self.chat_id(args["id"])
                if identity not in self.bus.get("sessions", {}) and self.broker().find_summary(identity) is None:
                    raise ValueError("Unknown session")
                verb, seen = name.split(".")[1], {}
                if verb == "archive" and args.get("archived", True):
                    from .neyvia_sidebar_cleanup import guard_archive
                    refusal = guard_archive(self, identity, seen)
                    if refusal:
                        return refusal
                patch = {"move": {"project": args.get("project")}, "rename": {"title": args.get("title")},
                         "pin": {"pinned": args.get("pinned", True)}, "archive": {"archived": args.get("archived", True)}}[verb]
                if verb == "move" and patch["project"] is not None and patch["project"] not in self.bus.get("projects", {}):
                    raise ValueError("Unknown project")
                self.bus.update_row("sessions", identity, patch)
                if self.chat_id(identity) != identity:  # it got its own id in this moment
                    identity = self.chat_id(identity)
                    self.bus.update_row("sessions", identity, patch)
                if verb == "archive" and patch["archived"] and seen.get("has_uncommitted") is False:
                    # An archived chat no longer holds its folder: clean what it left once the checks pass. With work
                    # that is not committed, or a folder that could not be read, archiving starts nothing there.
                    from .agent_cleanup import schedule as schedule_cleanup
                    schedule_cleanup(self.bus.root, "chat-archived", broker=self.broker(), delay=30)
                return self.result("session." + {"move": "moved", "rename": "renamed", "pin": "pinned", "archive": "archived"}[verb], {"id": identity, **patch})
            if name == "live.offer":
                from .live_view import LiveError, offer_target
                try:
                    return {"ok": True, **offer_target(self.bus.root, self.backend, args, by="Neyvia")}
                except LiveError as exc:
                    raise ValueError(exc.message) from exc
            if name in {"pane.show", "view.layout"}:
                if name == "view.layout":
                    from .neyvia_settings import update
                    result = update(self, {"density": args.get("level")})
                    event = next((row for row in result["events"] if row["action"] == "view.layout"), None)
                    return {"ok": True, **result, "level": args["level"], **({"event": event} if event else {})}
                if args.get("kind") == "browser":
                    from .neyvia_browser import service_for
                    browser = service_for(self.bus.root)
                    tab = browser.tab({"tabId": args.get("target")})
                    if tab.get("engine") != "obscura" or not tab.get("live"):
                        raise ValueError("Browser panes require a live owned headless tab id")
                    args = {**args, "runtimeSessionId": browser.headless.status()["sessionId"], "status": "queued"}
                from .cl.renderer_effects import show
                return show(self, args)
            if name.startswith("view.") and name != "view.layout":
                from .neyvia_view_tools import call
                return call(self, name, args)
            if name.startswith("schedule."):
                return self.schedule(name, args)
            if name == "notify":
                message = args.get("message") or args.get("msg")
                if not message:
                    raise ValueError("message is required")
                from .neyvia_notify import raise_attention, route
                from .browser_site_policy import current_chat
                # History only: concrete owner updates go through neyvia.attention.raise.
                event = raise_attention(self.bus.root, "job", "job:note:" + uuid.uuid4().hex,
                                        "failed" if args.get("level") == "error" else "done", "Update", message,
                                        route("job", chatSessionId=current_chat()), interrupt=False)
                return {**self.result("notify", {"message": message, "level": args.get("level", "info")}), "attention": event}
            raise ValueError("Unknown Neyvia action")

    def schedule(self, name, args, *, routine=False):
        """``routine``: neyvia_workflows.schedule calls, after it decided and recorded the access of the scheduled run."""
        # Every follow-up is in one saved record: the timer keeps this lock while it starts one and writes the record back.
        with self.lock:
            return self._schedule(name, args, routine)

    def _schedule(self, name, args, routine):
        from . import follow_ups
        if name == "schedule.create":
            if not routine and isinstance(args.get("scope"), dict) and args["scope"].get("workflow"):
                raise ValueError("A follow-up cannot start a routine. neyvia.workflow.schedule does that, with the access of the chat that asks. "
                                 "Nothing was scheduled.")
            identity = str(args.get("requestId") or "").strip()
            if not identity:
                raise ValueError("requestId is required; reuse it for retries")
            if isinstance(args.get("scope"), dict) and args["scope"].get("app") and not args["scope"].get("folder"):
                # A chat that is started later works in the project of the chat that asked for it (caller_paths.work_folder).
                from .caller_paths import work_folder
                place = work_folder(self)
                if place == Path(self.bus.root).resolve():
                    raise ValueError("Name the folder the later chat works in (scope.folder). Nothing was scheduled.")
                args = {**args, "scope": {**args["scope"], "folder": str(place)}}
            previous = follow_ups.find(self.bus, identity)
            if previous:
                if any(previous.get(key) != args.get(key) for key in ("when", "prompt", "scope")):
                    raise ValueError("requestId was already used for a different follow-up")
                return {"ok": True, "schedule": previous, "replayed": True}
            when = datetime.fromisoformat(args["when"].replace("Z", "+00:00"))
            if when.tzinfo is None or when.timestamp() <= datetime.now(timezone.utc).timestamp():
                raise ValueError("when must be a future timestamp with timezone")
            scope = args["scope"]
            if scope.get("app"):
                self.safe_path(scope["folder"])
                start_mode(scope["app"], scope.get("permissionMode", "read-only"))
            if scope.get("app") and scope.get("permissionMode", "read-only") not in {"read-only", "plan"}:
                raise ValueError("Scheduled chats are read-only; use Night Shift for approved write tasks")
            from .chat_reading import made_in
            owner = made_in(self.bus.root)  # its words are told only to models that may read this chat
            row = {"id": identity, **args, "status": "waiting", "due": when.timestamp(), **({"ownerChat": owner} if owner else {})}
            follow_ups.add(self.bus, row)
            self.start_timers()
            self.wake.set()
            return {**self.result("notify", {"message": "Follow-up scheduled", "level": "info", "scheduleId": identity}), "schedule": row}
        if name == "schedule.cancel":
            row = follow_ups.finish(self.bus, args["id"], {"status": "cancelled"})
            if not row:
                raise ValueError("Pending schedule not found")
            self.wake.set()
            return self.result("notify", {"message": "Follow-up cancelled", "level": "info", "scheduleId": row["id"]})
        listed = follow_ups.listing(self.bus, args)
        return {**self.result("notify", {"message": f"{listed['total']} follow-ups", "level": "info"}), **listed}

    def start_timers(self):
        with self.lock:
            if self.backend and not self.closed.is_set() and not (self._timer and self._timer.is_alive()):
                self._timer = threading.Thread(target=self._timers, name="neyvia-follow-ups", daemon=True)
                self._timer.start()

    def close(self):
        if hasattr(self, "_chat_work"):
            self._chat_work.closed.set()
        if hasattr(self, "_perception_browser"):
            self._perception_browser.close()
        self.closed.set()
        self.wake.set()
        if self._usage_broker:
            self._usage_broker.remove_event_listener(self._watch_event)
        if self._timer and self._timer is not threading.current_thread():
            self._timer.join(2)
        if not self._timer or not self._timer.is_alive():
            self._retire_network_policy()

    def _retire_network_policy(self):
        from .local_network_policy import release
        release(self)
        self.backend = None
        atexit.unregister(self.close)

    def _timers(self):
        while not self.closed.is_set():
            self.wake.clear()
            delay = self._timer_round()
            self.wake.wait(min(delay, TIMER_CHECK_SECONDS) if delay is not None else None)
        self._retire_network_policy()

    def _timer_round(self):
        """One round of everything that runs on time; returns the seconds until the next one. A part that fails (a full
        disk, a locked database) is tried again soon and never takes the reminders or this thread down with it."""
        from .timer_reassessment import evaluate as evaluate_estimates
        delays = [self._timer_part("estimates", evaluate_estimates)]
        with self.lock:
            from .neyvia_sidebar_cleanup import automatic_tick
            delays.append(self._timer_part("sidebar", automatic_tick))
            from .agent_cleanup import tick as cleanup_tick
            delays.append(self._timer_part("clean-up", cleanup_tick))  # PC-wide clean-up of what finished chats left: None while it is off
            from .neyvia_owner_digest import tick as digest_tick
            delays.append(self._timer_part("digest", digest_tick))  # the optional progress digest: None while it is off
            from .rsi_policy import tick as rsi_tick
            delays.append(self._timer_part("nightly", rsi_tick))  # the owner's nightly self-improvement: None (nothing runs) while it is off
            from .neyvia_run_watches import evaluate
            if self._watching:
                delays.append(self._timer_part("run watches", evaluate))
            delays.append(self._timer_part("follow-ups", WorkspaceTools._run_followups))
        from .overseer import tick as overseer_tick  # outside the lock: starting a held session takes a while
        delays.append(self._timer_part("overseer", overseer_tick))
        return min((delay for delay in delays if delay is not None), default=None)

    def _timer_part(self, name, work):
        """Do one part of a round: the seconds until it is due again, or a short wait when it failed."""
        try:
            delay = work(self)
        except Exception as exc:  # noqa: BLE001 - logged; the other parts go on and this one is tried again
            if self._timer_errors.get(name) != str(exc):
                self._timer_errors[name] = str(exc)
                import logging
                logging.getLogger(__name__).warning("Timed work (%s) failed; trying again in %s s", name, TIMER_RETRY_SECONDS, exc_info=True)
            return TIMER_RETRY_SECONDS
        self._timer_errors.pop(name, None)
        return delay

    def _run_followups(self):
        """Run the reminders and scheduled work that are due; returns the seconds until the clock is looked at again."""
        from . import follow_ups
        delay, unsaved = None, None
        rows = follow_ups.waiting(self.bus)
        missed = self._missed_routines(rows.values())
        for row in rows.values():
            if row["id"] in self._followups_run:  # it ran, only saving that failed: never run it a second time
                unsaved = self._followup_over(row) or unsaved
                continue
            remaining = row["due"] - datetime.now(timezone.utc).timestamp()
            if remaining > 0:
                remaining = min(remaining, FOLLOWUP_CHECK_SECONDS)
                delay = remaining if delay is None else min(delay, remaining)
                continue
            scope = row.get("scope") or {}
            if once := missed.get(row["id"]):  # over before the one that runs starts: a stop in between leaves that one waiting
                self._followups_run[row["id"]] = {"status": "done", "result": {"ok": True, "ranOnceAs": once["id"], "message": once["said"]}}
                unsaved = self._followup_over(row) or unsaved
                continue
            if scope.get("workflow"):
                from .neyvia_workflows import works_in
                if works_in(self, scope["workflow"], scope.get("workFolder") or "", "schedule-" + row["id"]):
                    delay = ROUTINE_BUSY_SECONDS if delay is None else min(delay, ROUTINE_BUSY_SECONDS)  # never beside itself in one folder
                    continue
            if not scope.get("workflow") and not scope.get("app"):
                # Showing a reminder fails only when storage does. It then stays waiting for the next round, not lost.
                outcome = {"status": "done", "result": self._remind(row, -remaining)}
            else:
                try:
                    if scope.get("workflow"):  # a scheduled workflow run (neyvia_workflows.schedule)
                        from .neyvia_workflows import run_scheduled
                        result = run_scheduled(self, row)
                    else:
                        result = self.launch({**scope, "prompt": row["prompt"], "requestId": "schedule-" + row["id"]})
                        if not result.get("ok"):
                            raise RuntimeError(result.get("error") or "This chat could not start.")
                    outcome = {"status": "done", "result": result}
                except Exception as exc:
                    outcome = {"status": "blocked", "reason": str(exc)}
                    self._followup_failed(row, str(exc))
            self._followups_run[row["id"]] = outcome
            unsaved = self._followup_over(row) or unsaved  # each at once: a stop during the next one does not run this one again
        if unsaved:
            raise unsaved
        return delay

    def _missed_routines(self, rows):
        """A routine that was due more than once while this computer was off or asleep runs once now, not once for each time:
        {the follow-ups that are not run: the one that runs for them}."""
        now, due = datetime.now(timezone.utc).timestamp(), {}
        for row in rows:
            scope = row.get("scope") or {}
            if scope.get("workflow") and row["due"] <= now and row["id"] not in self._followups_run:
                due.setdefault(json.dumps([scope["workflow"], scope.get("inputs") or {}, scope.get("workFolder") or "", scope.get("sessionId") or ""],
                                          sort_keys=True, default=str), []).append(row)
        missed = {}
        for same in due.values():
            if len(same) < 2:
                continue
            last = max(same, key=lambda row: row["due"])
            said = f"It was due {len(same)} times before Neyvia could run it, so it runs once now."
            missed |= {row["id"]: {"id": last["id"], "said": said} for row in same if row is not last}
            from .neyvia_notify import raise_attention, route
            try:
                raise_attention(self.bus.root, "job", "job:follow-up:" + last["id"], "done", "A routine you missed runs once",
                                f"{last['prompt'].removeprefix('Run workflow ').removesuffix(' (' + last['scope']['workflow'] + ')')}: {said}",
                                route("job"), phase="follow-up")
            except Exception:  # noqa: BLE001 - it runs either way, and the list says the same
                import logging
                logging.getLogger(__name__).warning("Could not tell that follow-up %s runs once", last["id"], exc_info=True)
        return missed

    def _followup_over(self, row):
        """Save what came of a follow-up that ran; answers the error when that failed, and the next round tries again."""
        from . import follow_ups
        try:
            follow_ups.finish(self.bus, row["id"], self._followups_run[row["id"]], ran=row)
        except sqlite3.Error as exc:
            return exc
        del self._followups_run[row["id"]]
        return None

    def _remind(self, row, late):
        """Put a reminder in the bell and on the phone, where it stays when no window is open to show it. One that comes
        late (the computer was off or asleep) says for when it was."""
        from .neyvia_notify import raise_attention, route
        title = "Reminder"
        if late > LATE_SECONDS:
            due = datetime.fromtimestamp(row["due"])
            title = "Late reminder, due " + due.strftime("at %H:%M" if due.date() == datetime.now().date() else "on %a %d %b at %H:%M")
        event = raise_attention(self.bus.root, "job", "job:reminder:" + row["id"], "needs_you", title, row["prompt"],
                                route("job"), phase="reminder")
        if event and not self.bus.has_window():
            self._reminders_unseen.append({"message": f"{title}: {row['prompt']}", "source": "reminder"})
        return {"ok": True, "message": row["prompt"], "late": late > LATE_SECONDS}

    def _show_unseen_reminders(self):
        """A window opened: it only lists what the bell got before, so say the reminders nobody saw once more."""
        while self._reminders_unseen:
            try:
                self.bus.emit("notify", self._reminders_unseen.popleft())
            except (IndexError, sqlite3.Error):  # another window took it in the same moment, or it cannot be saved: the bell has it
                return

    def _followup_failed(self, row, reason):
        """Tell the person that scheduled work did not start. The follow-up itself keeps the reason, so this never fails."""
        from .neyvia_notify import raise_attention, route
        kind = "routine" if (row.get("scope") or {}).get("workflow") else "chat"
        try:
            raise_attention(self.bus.root, "job", "job:follow-up:" + row["id"], "failed", f"The scheduled {kind} did not start",
                            f"{reason.rstrip(' .')}. It was: {row['prompt']}", route("job"), phase="follow-up")
        except Exception:  # noqa: BLE001 - logged
            import logging
            logging.getLogger(__name__).warning("Could not tell that follow-up %s failed", row["id"], exc_info=True)


_services = {}
_lock = threading.Lock()


def workspace_for(root: Path, backend=None) -> WorkspaceTools:
    key = str(state_root(root))
    with _lock:
        if key not in _services or _services[key].closed.is_set():
            _services[key] = WorkspaceTools(Path(key))
        service = _services[key]
        if backend is not None:
            service.backend = backend
        return service

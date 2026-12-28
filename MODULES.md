# Neyvia modules

Generated from source ownership, exported APIs, imports and executable CL manuals. Regenerate with `scripts/generate_module_map.py`; `run modules.verify-map()` and the CL compiler's `--check` reject drift.

Apps and mods reuse the stable [neyvia-sdk](packages/neyvia-sdk/README.md) boundary. Internal module exports below describe today's source; only documented SDK APIs are compatibility promises. See [Building apps and mods](docs/BUILDING_APPS_AND_MODS.md).

| Module | Purpose | API and manual |
|---|---|---|
| [app.hyperframes-studio.host-contract](modules/app.hyperframes-studio.host-contract/README.md) | Data in the neyvia.source-contracts.v1 format. | neyvia |
| [app.hyperframes-studio.manual](modules/app.hyperframes-studio.manual/README.md) | No description in the file yet (an app file); see the neyvia manual. | neyvia |
| [app.hyperframes-studio.neyvia.app](modules/app.hyperframes-studio.neyvia.app/README.md) | HeyGen's open-source HTML video editor (timeline, code and live preview), hosted inside Neyvia; the side panel reads the timeline, renders a draft and runs the outcome contracts through neyvia.video.*. | neyvia |
| [app.hyperframes-studio.www.app](modules/app.hyperframes-studio.www.app/README.md) | No description in the file yet (an app file); see the neyvia manual. | neyvia |
| [app.hyperframes-studio.www.index](modules/app.hyperframes-studio.www.index/README.md) | HyperFrames Studio | neyvia |
| [app.scroll-study.host-contract](modules/app.scroll-study.host-contract/README.md) | No description in the file yet (an app file); see the neyvia manual. | neyvia |
| [app.scroll-study.manual](modules/app.scroll-study.manual/README.md) | Scroll Study | scroll-generator |
| [app.scroll-study.neyvia.app](modules/app.scroll-study.neyvia.app/README.md) | No description in the file yet (an app file); see the neyvia manual. | neyvia |
| [app.scroll-study.package](modules/app.scroll-study.package/README.md) | The Scroll Study feed. | neyvia |
| [app.scroll-study.scripts.journey](modules/app.scroll-study.scripts.journey/README.md) | User-path proof for the Scroll Study prototype. | neyvia |
| [app.scroll-study.scripts.property](modules/app.scroll-study.scripts.property/README.md) | Random DAG/history checks exercise the real planner + actual vendored FSRS. | scroll-generator |
| [app.scroll-study.scripts.property-results](modules/app.scroll-study.scripts.property-results/README.md) | No description in the file yet (an app file); see the neyvia manual. | neyvia |
| [app.scroll-study.scripts.simulate](modules/app.scroll-study.scripts.simulate/README.md) | Planner simulation: 3 seeds x simulated learner; prints the feed and goal checks G1-G10. | scroll-generator |
| [app.scroll-study.www.app](modules/app.scroll-study.www.app/README.md) | Scroll Study prototype: the feed UI. | scroll-generator |
| [app.scroll-study.www.feed](modules/app.scroll-study.www.feed/README.md) | Pure block planner + actual FSRS card scheduling. | scroll-generator |
| [app.scroll-study.www.index](modules/app.scroll-study.www.index/README.md) | Scroll Study | scroll-generator |
| [app.scroll-study.www.load-pack](modules/app.scroll-study.www.load-pack/README.md) | Approved backend packs use the same player as the bundled sample. | scroll-generator |
| [app.scroll-study.www.manifest](modules/app.scroll-study.www.manifest/README.md) | No description in the file yet (an app file); see the neyvia manual. | neyvia |
| [app.scroll-study.www.neyvia-services](modules/app.scroll-study.www.neyvia-services/README.md) | The feed owns study state. | scroll-generator |
| [app.scroll-study.www.pack](modules/app.scroll-study.www.pack/README.md) | Fixture pack: math, derivatives. | scroll-generator |
| [app.scroll-study.www.storage](modules/app.scroll-study.www.storage/README.md) | Local-only progress backup. | scroll-generator |
| [app.scroll-study.www.styles](modules/app.scroll-study.www.styles/README.md) | Scroll Study prototype. | scroll-generator |
| [backend.__init__](modules/backend.__init__/README.md) | Grant Agent Harness package. | proofs |
| [backend.action_executor](modules/backend.action_executor/README.md) | Files in a mission's own folder that the project does not have like that, changed or committed there. None when | neyvia-core |
| [backend.action_receipts](modules/backend.action_receipts/README.md) | At-most-once native tool attempts with durable, inspectable outcomes. | neyvia |
| [backend.action_verification](modules/backend.action_verification/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.adaptive_work](modules/backend.adaptive_work/README.md) | Durable adaptive-work state: explicit blockers, evidence, constraints and focus. | neyvia |
| [backend.addon_runtime](modules/backend.addon_runtime/README.md) | Activate hash-verified add-on payloads; never equate an archive with a runtime. | neyvia |
| [backend.after_switch](modules/backend.after_switch/README.md) | The check after every switch: scripts/live_check.py run against the service that was just switched, in plain words. | neyvia |
| [backend.agent_call_binding](modules/backend.agent_call_binding/README.md) | Private, revocable credentials for an already admitted connected run. | neyvia |
| [backend.agent_cleanup](modules/backend.agent_cleanup/README.md) | agent_cleanup.py - Neyvia clears away what it made itself (3 Dec 2026; only its own things since 24 Dec). | sidebar |
| [backend.agent_course](modules/backend.agent_course/README.md) | The short course for agents: the calls they most often get wrong, each with the call that works. | neyvia |
| [backend.agent_delta](modules/backend.agent_delta/README.md) | Typed AgentDelta for agent_nodes progress/result_summary columns. | neyvia |
| [backend.agent_host_history](modules/backend.agent_host_history/README.md) | Private complete bound-host history, separate from the active safety ledger. | neyvia |
| [backend.agent_host_requests](modules/backend.agent_host_requests/README.md) | Durable accounting of authenticated bound-host request execution. | neyvia |
| [backend.agent_maturity](modules/backend.agent_maturity/README.md) | Earned defaults from durable, idempotent host outcomes; never an authority grant. | neyvia |
| [backend.agent_message_authority](modules/backend.agent_message_authority/README.md) | Server-side destination decisions for messages from non-person senders. | neyvia |
| [backend.agent_prompt_library](modules/backend.agent_prompt_library/README.md) | Durable, validated role prompts for Neyvia agent lanes. | neyvia |
| [backend.agent_questions](modules/backend.agent_questions/README.md) | Durable operator questions for agent runs. | proofs |
| [backend.agent_starts](modules/backend.agent_starts/README.md) | The owner's switch for each app: "Agents may start sessions: ask each time / always". | proofs |
| [backend.agent_submission_gate](modules/backend.agent_submission_gate/README.md) | Read-only validation for immutable agent-submission receipts. | neyvia |
| [backend.agent_vision](modules/backend.agent_vision/README.md) | Keep observed pixels visible on Chat Completions' text-only tool channel. | neyvia |
| [backend.agents_message](modules/backend.agents_message/README.md) | Orchestration in the chat: write to a sub-agent and read its own thread; delivery metadata without message text. | agents |
| [backend.agents_overview](modules/backend.agents_overview/README.md) | One cached, read-only agent graph for the pane, CL and native clients. | manage |
| [backend.agents_overview_sources](modules/backend.agents_overview_sources/README.md) | Read orchestration owners into the shared graph without activating workers. | manage |
| [backend.agents_overview_work](modules/backend.agents_overview_work/README.md) | Pieces of work for the Agents overview (plan 47 follow-up, 3 Dec 2026). | neyvia |
| [backend.agents_subthread](modules/backend.agents_subthread/README.md) | A sub-agent's own thread, read from inside its parent chat (orchestration lives in the chat). | neyvia |
| [backend.agents_switched_on](modules/backend.agents_switched_on/README.md) | What Neyvia has switched on for the person, and the Remove that keeps finished or held rows out of What's running. | manage |
| [backend.antigravity_acp](modules/backend.antigravity_acp/README.md) | Gemini on the person's own Google AI subscription, through Google's own Antigravity agent, with a warning first. | antigravity |
| [backend.antigravity_acp_contracts](modules/backend.antigravity_acp_contracts/README.md) | Contracts for Gemini on the Google subscription through Google's Antigravity agent (manuals/cl/antigravity.cl, | neyvia |
| [backend.app_capability_standard](modules/backend.app_capability_standard/README.md) | Observe only explicitly selected mounts when the bridge supplies roots. | neyvia |
| [backend.app_desks](modules/backend.app_desks/README.md) | The integrated app screens (Unity, Roblox, Security, Decompiling): what is on this PC, what is running and what the | decompile |
| [backend.app_factory](modules/backend.app_factory/README.md) | Durable local application scaffolding for the Neyvia App Factory. | neyvia |
| [backend.app_factory_semantics](modules/backend.app_factory_semantics/README.md) | Semantic adapter from real App Factory jobs to Living Applications. | neyvia |
| [backend.app_judges](modules/backend.app_judges/README.md) | LAYA judges for the integrated apps: a Unity run, a Roblox place with its play test, a security scan and a file | neyvia |
| [backend.app_places](modules/backend.app_places/README.md) | Where the apps made with App Factory lie: one small list in Neyvia's own data folder (app -> the folder it was made in). | neyvia |
| [backend.app_sdk](modules/backend.app_sdk/README.md) | Generated apps with a shared state bridge and observer-backed CL 1.1 goals. | nightshift-loop |
| [backend.app_sdk_server](modules/backend.app_sdk_server/README.md) | Loopback static host and CAS bridge for generated apps; no implicit port. | neyvia |
| [backend.apple_bundle](modules/backend.apple_bundle/README.md) | Apple artifact outcomes and portable ad-hoc signing. No host-execution claim. | neyvia |
| [backend.apple_targets](modules/backend.apple_targets/README.md) | Supported Apple lanes, dormant cloud preparation and artifact observations. | neyvia |
| [backend.application_surface](modules/backend.application_surface/README.md) | Bounded contracts for optional workspace-built application surfaces. | neyvia |
| [backend.apply_change](modules/backend.apply_change/README.md) | Apply update for one change: a branch, some commits or a few files, laid over the RUNNING release and nothing else. | neyvia |
| [backend.approval_modes](modules/backend.approval_modes/README.md) | Approval modes for tool execution — the setting the product never had. | neyvia |
| [backend.artifact_graph](modules/backend.artifact_graph/README.md) | Durable content-addressed artifact lineage for N-E-Y-V-I-A. | neyvia |
| [backend.assigned_ports](modules/backend.assigned_ports/README.md) | Explicitly assigned port blocks and scratch output roots for proof harnesses. | neyvia |
| [backend.atlas_brief_spec](modules/backend.atlas_brief_spec/README.md) | What a brief for a person must contain (shared by the atlas store and the atlas.brief tool schema). | neyvia |
| [backend.atlas_tools](modules/backend.atlas_tools/README.md) | Idea Atlas tools for agents (any harness, through the Neyvia tool registry). | neyvia |
| [backend.attempts](modules/backend.attempts/README.md) | Several attempts at once for hard tasks (plan 40 idea 33). | neyvia |
| [backend.audio_timeline](modules/backend.audio_timeline/README.md) | File and film audio on a common time axis. Raw samples are kept one window at a time. | neyvia |
| [backend.audio_word_times](modules/backend.audio_word_times/README.md) | Timed words from the installed local Phonon-2 dictation decoder. | neyvia |
| [backend.autonomous_policy](modules/backend.autonomous_policy/README.md) | Availability and admission for the two modes of the shared task engine. | nightshift |
| [backend.autopilot_model](modules/backend.autopilot_model/README.md) | Bounded, provider-owned Codex judgements for the autopilot execution engine. | neyvia |
| [backend.behavior_capsules](modules/backend.behavior_capsules/README.md) | Executable behavior capsules for Neyvia Native. | neyvia |
| [backend.behavioral_experiments](modules/backend.behavioral_experiments/README.md) | Durable observable API experiment ledger; no activation or causal claims. | neyvia |
| [backend.best_so_far](modules/backend.best_so_far/README.md) | Immutable runtime versions, fact-first comparison and bounded delivery. | sidebar |
| [backend.better_options](modules/backend.better_options/README.md) | Proposal-only collaboration contract, typed receipts and explicit operator choices. | options-architecture |
| [backend.blender_module_runner](modules/backend.blender_module_runner/README.md) | Run a Blender script with Blender as a Python module (``pip install bpy``), on a PC without the Blender program. | neyvia |
| [backend.browser_capabilities](modules/backend.browser_capabilities/README.md) | HTML drag data store for semantic engines that omit this browser API. | neyvia |
| [backend.browser_dom](modules/backend.browser_dom/README.md) | Shared CL projection and effect checks for WebView2 and Obscura. | neyvia |
| [backend.browser_drive](modules/backend.browser_drive/README.md) | Browser adapter for the shared LAYA loop and observed agent actions. | neyvia |
| [backend.browser_evaluate](modules/backend.browser_evaluate/README.md) | Revision-bound page diagnostics through the browser's existing native/CDP routes. | neyvia |
| [backend.browser_event_source](modules/backend.browser_event_source/README.md) | Normal anonymous EventSource transport, using the engine's routed fetch stream. | neyvia |
| [backend.browser_laya](modules/backend.browser_laya/README.md) | Explicit advisory HTTP provider for the browser's LAYA hook. | neyvia |
| [backend.browser_lightness](modules/backend.browser_lightness/README.md) | Paul's own browser, light: one shared engine, freezing and sleeping tabs out of sight, auto-archive, folders. | neyvia |
| [backend.browser_login](modules/backend.browser_login/README.md) | A credential delivery is never a normal DOM action or a model-visible value. | neyvia |
| [backend.browser_model](modules/backend.browser_model/README.md) | Explicit Haiku supervisor using the existing browser planner's typed schema. | neyvia |
| [backend.browser_obscura](modules/backend.browser_obscura/README.md) | Explicit non-stealth Obscura CDP process, with no Chromium fallback. | neyvia |
| [backend.browser_owner_steps](modules/backend.browser_owner_steps/README.md) | Send, pay and delete stay with the person in Neyvia's browser, in every permission mode. | neyvia |
| [backend.browser_password_exports](modules/backend.browser_password_exports/README.md) | Bounded password-export decoding. Call only inside the private owner import worker. | neyvia |
| [backend.browser_password_import](modules/backend.browser_password_import/README.md) | Owner-only browser password export/import. Jobs retain only safe public summaries. | neyvia |
| [backend.browser_password_sources](modules/backend.browser_password_sources/README.md) | Browser export shortcuts. Reads installation/profile metadata only, never login stores. | neyvia |
| [backend.browser_ports](modules/backend.browser_ports/README.md) | Caller-assigned local port ranges for Neyvia's browser. | neyvia |
| [backend.browser_preflight](modules/backend.browser_preflight/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.browser_profiles](modules/backend.browser_profiles/README.md) | Owner-managed persistent browser profiles and their spaces. | neyvia |
| [backend.browser_render_assets](modules/backend.browser_render_assets/README.md) | Bounded public assets for explicitly authorized local Obscura render fixtures. | neyvia |
| [backend.browser_render_profile](modules/backend.browser_render_profile/README.md) | Explicit Obscura render compatibility. | neyvia |
| [backend.browser_retention](modules/backend.browser_retention/README.md) | What the browser keeps of the pages an agent worked on, and for how long. | neyvia |
| [backend.browser_scripts](modules/backend.browser_scripts/README.md) | First-success browser procedures, parameterized and replayed without a model. | neyvia |
| [backend.browser_site_manuals](modules/backend.browser_site_manuals/README.md) | Observed site manuals and bounded semantic batches, using the real browser service. | neyvia |
| [backend.browser_site_policy](modules/backend.browser_site_policy/README.md) | Which websites an agent may browse: Paul's choice in Settings > Browsing. | neyvia |
| [backend.browser_task](modules/backend.browser_task/README.md) | Goal-checked browser cascade on the existing tab and action receipt seams. | neyvia |
| [backend.browser_vault](modules/backend.browser_vault/README.md) | OS-protected profile passwords; agents receive handles, never secret values. | browser |
| [backend.browser_verification](modules/backend.browser_verification/README.md) | Validate the bounded effect predicate before any browser action is executed. | neyvia |
| [backend.caller_paths](modules/backend.caller_paths/README.md) | A relative path in a tool call means the caller's own folder (15 Dec 2026). | neyvia |
| [backend.capability_adapters](modules/backend.capability_adapters/README.md) | Demand-start adapter registry for capability execution. | neyvia |
| [backend.capability_catalog](modules/backend.capability_catalog/README.md) | Capability-pack catalog, fast routing, and deterministic plan compiler. | neyvia |
| [backend.capability_contracts](modules/backend.capability_contracts/README.md) | Typed contracts for the N-E-Y-V-I-A capability operating system. | neyvia |
| [backend.capability_evolution](modules/backend.capability_evolution/README.md) | Durable, evidence-gated capability evolution for the Neyvia ecosystem. | neyvia |
| [backend.capability_routes](modules/backend.capability_routes/README.md) | Constraint-aware model and harness capability routing. | neyvia |
| [backend.capability_runtime](modules/backend.capability_runtime/README.md) | Permission, preview, and performance runtime for capability plans. | neyvia |
| [backend.capability_service](modules/backend.capability_service/README.md) | Facade joining N-E-Y-V-I-A capability catalog, artifacts, runs, and adapters. | neyvia |
| [backend.card_sense](modules/backend.card_sense/README.md) | Cards that learn from what the person does with them. | cards |
| [backend.card_sense_contracts](modules/backend.card_sense_contracts/README.md) | Contracts for cards that learn (manuals/cl/cards.cl, tool neyvia.cards.check). | neyvia |
| [backend.cdp_client](modules/backend.cdp_client/README.md) | Reusable Chrome DevTools Protocol client (promoted from control_route_interaction_smoke). | neyvia |
| [backend.challenge_presets](modules/backend.challenge_presets/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.change_checks](modules/backend.change_checks/README.md) | Checks that run by themselves when a change lands: the fast ones first, the slow ones only where it touched. | neyvia |
| [backend.change_history](modules/backend.change_history/README.md) | What agents changed today, and a scoped, recoverable undo of one change or an agent's last minutes. | mission-timeline |
| [backend.chat_changes](modules/backend.chat_changes/README.md) | What a chat of Neyvia's own agent changed in files, with the text before and after. | neyvia |
| [backend.chat_checks](modules/backend.chat_checks/README.md) | Keep agent checks in the existing hidden harness inventory, with direct chat access. | neyvia |
| [backend.chat_context](modules/backend.chat_context/README.md) | Migrate only legacy app-authored workspace descriptions, never user prompts. | neyvia |
| [backend.chat_guard_contracts](modules/backend.chat_guard_contracts/README.md) | Contracts: long chats keep going, say they are alive, and do not hang or scan needlessly (Paul, 21-22 Nov 2026). | neyvia |
| [backend.chat_limits_contracts](modules/backend.chat_limits_contracts/README.md) | Contracts: a chat in Neyvia is not cut shorter than the same chat in the Claude or Codex app. | neyvia |
| [backend.chat_message_events](modules/backend.chat_message_events/README.md) | Coalesce public assistant deltas into durable messages, preserving event order. | neyvia |
| [backend.chat_projects](modules/backend.chat_projects/README.md) | Move the current project-less conversation into a new project without losing its identity. | neyvia |
| [backend.chat_reading](modules/backend.chat_reading/README.md) | What an agent that uses Neyvia's tools may learn of the other chats, by the rule in ``chat_sharing``. | neyvia |
| [backend.chat_run_control](modules/backend.chat_run_control/README.md) | Cancellation and recovery for a single active chat, shared by desktop and web processes. | proofs |
| [backend.chat_sharing](modules/backend.chat_sharing/README.md) | Whose model a chat is with, and whether its words may go to another model for Neyvia's own background work. | neyvia |
| [backend.chat_storage_compaction](modules/backend.chat_storage_compaction/README.md) | Shrink chat storage written before turns stored references instead of session windows. | neyvia |
| [backend.chat_stream](modules/backend.chat_stream/README.md) | Bounded, authenticated chat event polling shared by web and desktop bridges. | neyvia |
| [backend.chat_work](modules/backend.chat_work/README.md) | Orchestration functions of an existing main chat; workers remain connected chats. | main-chat-work |
| [backend.chat_work_adoption](modules/backend.chat_work_adoption/README.md) | Owner-only, observational binding of existing sessions to an approved plan. | neyvia |
| [backend.chat_work_desk](modules/backend.chat_work_desk/README.md) | Merge desk: when a plan's workers finish, bring their folders together, check the result, offer one change. | neyvia |
| [backend.chat_work_guard](modules/backend.chat_work_guard/README.md) | The shared board of one in-chat plan, and the hook that keeps its workers apart. | neyvia |
| [backend.chat_work_policy](modules/backend.chat_work_policy/README.md) | Admission and options adapters for work delegated from an ordinary chat. | neyvia |
| [backend.chat_work_quiescence](modules/backend.chat_work_quiescence/README.md) | Private closed-world continuation checks for synchronous, journalled CL work. | neyvia |
| [backend.chat_work_recovery](modules/backend.chat_work_recovery/README.md) | Private, fail-closed plan recovery binding; the saved plan remains authoritative. | neyvia |
| [backend.chat_work_team](modules/backend.chat_work_team/README.md) | The workers of one in-chat plan as a team: their own folders, one shared board, and lessons from earlier plans. | nightshift-loop |
| [backend.chat_work_transition](modules/backend.chat_work_transition/README.md) | Recoverable board/plan transition. Lock order: store-wide, then plan board. | neyvia |
| [backend.checkpoints](modules/backend.checkpoints/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.child_run](modules/backend.child_run/README.md) | Run one memory-heavy function (video decoding, frame arrays, OCR) in a short-lived child Python process. | neyvia |
| [backend.chrome_environment](modules/backend.chrome_environment/README.md) | Chrome-only Windows metadata with explicit application-owned browser data. | neyvia |
| [backend.chromium_review](modules/backend.chromium_review/README.md) | Small installed-desktop CDP renderer for observational Preview reviews. | neyvia |
| [backend.cl.__init__](modules/backend.cl.__init__/README.md) | Connected Language 1: shared, typed agent-facing state and actions. | neyvia |
| [backend.cl.agents_manage_effects](modules/backend.cl.agents_manage_effects/README.md) | CL effect family for What's running › Switched on and Remove (plan 37, agents_switched_on.py). | neyvia |
| [backend.cl.agents_message_effects](modules/backend.cl.agents_message_effects/README.md) | Observe the exact durable message/stop receipt, including idempotent replay. | neyvia |
| [backend.cl.app_open_effects](modules/backend.cl.app_open_effects/README.md) | App aliases complete only when their exact text mounts in the owned renderer. | neyvia |
| [backend.cl.apple_effects](modules/backend.cl.apple_effects/README.md) | Exact Apple build, preview-state and dormant cloud effects for canonical CL. | neyvia |
| [backend.cl.art_effects](modules/backend.cl.art_effects/README.md) | CL effect family for the art-direction lenses (neyvia.art.judge, rank, cut, shelf; rust/art-judge). | neyvia |
| [backend.cl.atlas_effects](modules/backend.cl.atlas_effects/README.md) | CL effect family for the Idea Atlas (neyvia.atlas.*, atlas_tools.py over options_engine/atlas_open.py). | neyvia |
| [backend.cl.benchmark](modules/backend.cl.benchmark/README.md) | Paired CL/JSON/no-manual model action loops and outcome-based five-layer scores. | neyvia |
| [backend.cl.benchmark_fixtures](modules/backend.cl.benchmark_fixtures/README.md) | Disposable five-layer fixtures backed by production Notes/Files/UIA/browser tools. | neyvia |
| [backend.cl.benchmark_provider](modules/backend.cl.benchmark_provider/README.md) | Isolated Codex proposals with actual usage, raw events and no model fallback. | neyvia |
| [backend.cl.browser_effects](modules/backend.cl.browser_effects/README.md) | Fresh Obscura tab and DOM effects for the integrated browser owner. | workflows |
| [backend.cl.browser_vault_effects](modules/backend.cl.browser_vault_effects/README.md) | A saved sign-in fill needs its bound runtime receipt and a fresh private read. | neyvia |
| [backend.cl.chat_project_effects](modules/backend.cl.chat_project_effects/README.md) | Fresh CL witnesses for creating a project from the current private chat. | neyvia |
| [backend.cl.chat_work_effects](modules/backend.cl.chat_work_effects/README.md) | CL effects reread the main chat work record and its actual broker runs. | neyvia |
| [backend.cl.codecs](modules/backend.cl.codecs/README.md) | Alias of neyvia_cl.codecs: the CL kernel moved to the neyvia-cl package (src/neyvia_cl). | neyvia |
| [backend.cl.comments_effects](modules/backend.cl.comments_effects/README.md) | CL comments actions are checked against fresh immutable store events. | neyvia |
| [backend.cl.configuration_effects](modules/backend.cl.configuration_effects/README.md) | Fresh owner checks for workspace setup, dictation policy and script extraction. | neyvia |
| [backend.cl.continuation_state](modules/backend.cl.continuation_state/README.md) | Private snapshot rebinding; this module does not authorize continuation. | neyvia |
| [backend.cl.contract_sources](modules/backend.cl.contract_sources/README.md) | Compile proof declarations independently, retaining their original order and data. | neyvia |
| [backend.cl.coordination_effects](modules/backend.cl.coordination_effects/README.md) | Owner-bound receipt proof for the local workflow recorder. | neyvia |
| [backend.cl.craft_effects](modules/backend.cl.craft_effects/README.md) | CL effect family for the ArtCraft Craft mods (neyvia.mod.<craft>.*): reads are reads; every write is observed | craft |
| [backend.cl.creative_effects](modules/backend.cl.creative_effects/README.md) | Fresh owner checks for local task contracts and reported attention trials. | neyvia |
| [backend.cl.cua_session_effects](modules/backend.cl.cua_session_effects/README.md) | Observer-bound agent-desktop session effects: start, register a window, act, end. | neyvia |
| [backend.cl.cua_task_effects](modules/backend.cl.cua_task_effects/README.md) | Observer-bound desktop task effects on the existing isolated CUA owner. | workflows |
| [backend.cl.device_effects](modules/backend.cl.device_effects/README.md) | Completed paired-PC file effects, proved from both endpoints afresh. | neyvia |
| [backend.cl.dictation_effects](modules/backend.cl.dictation_effects/README.md) | CL effect family for file transcription (plan 37, B13). | neyvia |
| [backend.cl.document_effects](modules/backend.cl.document_effects/README.md) | Fetched documents, PDF and Scroll Study effects over fresh owning observers. | neyvia |
| [backend.cl.durable_effects](modules/backend.cl.durable_effects/README.md) | Fresh owner observations for retained projects, missions, and Night Shift. | neyvia |
| [backend.cl.effects](modules/backend.cl.effects/README.md) | Subject-bound effect observers for CL actions. | workflows |
| [backend.cl.efficient_runner](modules/backend.cl.efficient_runner/README.md) | Procedures-first, bounded CL proposal execution over the production gateway. | neyvia |
| [backend.cl.engine_scene_effects](modules/backend.cl.engine_scene_effects/README.md) | Read back the candidate's source, engine file and optional Forma render. | neyvia |
| [backend.cl.environment_effects](modules/backend.cl.environment_effects/README.md) | Fresh pinned-environment identity and declared task output byte witnesses. | neyvia |
| [backend.cl.evolver_cancel_effects](modules/backend.cl.evolver_cancel_effects/README.md) | CL effect family for the Evolver's Stop (plan 37 B9, neyvia_evolver.cancel). | neyvia |
| [backend.cl.examples](modules/backend.cl.examples/README.md) | Two calls someone would really write for a layer: the first thing help(layer) shows. | neyvia |
| [backend.cl.expressions](modules/backend.cl.expressions/README.md) | Alias of neyvia_cl.expressions: the CL kernel moved to the neyvia-cl package (src/neyvia_cl). | neyvia |
| [backend.cl.fixcl4_browser_sdk_effects](modules/backend.cl.fixcl4_browser_sdk_effects/README.md) | Actual owned browser sessions, SDK runtime verification and LAYA receipts. | neyvia |
| [backend.cl.fixcl4_evaluation_effects](modules/backend.cl.fixcl4_evaluation_effects/README.md) | Fresh witnesses for bounded questions, frozen curricula and measured lab work. | neyvia |
| [backend.cl.fixcl4_evolver_effects](modules/backend.cl.fixcl4_evolver_effects/README.md) | Evolver completion requires actual paired compiler work, not queued jobs. | neyvia |
| [backend.cl.fixcl4_host_effects](modules/backend.cl.fixcl4_host_effects/README.md) | Fresh managed-process observations and explicit plugin byte postconditions. | neyvia |
| [backend.cl.fixcl4_media_effects](modules/backend.cl.fixcl4_media_effects/README.md) | Fresh byte-bound preview, video and skill revision effects. | neyvia |
| [backend.cl.fixcl4_render_effects](modules/backend.cl.fixcl4_render_effects/README.md) | Effects witnessed by the mounted shell, never by a queued bus ACK. | neyvia |
| [backend.cl.fixcl4_service_effects](modules/backend.cl.fixcl4_service_effects/README.md) | Exact service observations and durable setup/native-check effects. | neyvia |
| [backend.cl.forge_effects](modules/backend.cl.forge_effects/README.md) | CL effect family for Forge (neyvia.forge.*, neyvia_forge.py over FORGE_ROOT/scripts/forge.py). | neyvia |
| [backend.cl.frontier_effects](modules/backend.cl.frontier_effects/README.md) | Dispatch additional CL effects to the module that owns each observer. | craft |
| [backend.cl.frontier_local_effects](modules/backend.cl.frontier_local_effects/README.md) | Fresh UI-bus postconditions for local chat and sidebar actions. | sidebar |
| [backend.cl.gameart_effects](modules/backend.cl.gameart_effects/README.md) | CL effect family for the LAYA 2D makers (neyvia.gameart.pixel_art, cutout, sprites, scan, animate). | neyvia |
| [backend.cl.gamedev_effects](modules/backend.cl.gamedev_effects/README.md) | Project package and affinity-bound native request observers for CL. | rea |
| [backend.cl.goals](modules/backend.cl.goals/README.md) | Alias of neyvia_cl.goals: the CL kernel moved to the neyvia-cl package (src/neyvia_cl). | neyvia |
| [backend.cl.guard_contracts](modules/backend.cl.guard_contracts/README.md) | CL contracts for 9 Nov: no CL rule stops a turn, and the forms agents write run or come back with the fix. | neyvia |
| [backend.cl.hashlink_effects](modules/backend.cl.hashlink_effects/README.md) | Observe HashLink build artifacts with fresh output and original-source hashes. | neyvia |
| [backend.cl.helper_effects](modules/backend.cl.helper_effects/README.md) | Prove admission using the calling chat's helper and connected-run records. | neyvia |
| [backend.cl.host](modules/backend.cl.host/README.md) | CL 1.1 host context over existing dispatch, permissions and observer contracts. | neyvia |
| [backend.cl.host_effects](modules/backend.cl.host_effects/README.md) | The host's own check for a change no effect module covers, so `do x(...)` alone is enough for every granted tool. | neyvia |
| [backend.cl.image_gameart_effects](modules/backend.cl.image_gameart_effects/README.md) | CL effect family for Image Studio's game-art actions: pixel art, recolours, slicing, atlases, atlas pages, layout | neyvia |
| [backend.cl.image_job_effects](modules/backend.cl.image_job_effects/README.md) | CL effect family for Image Studio's working half (plan 37, B14): jobs, upscale and stopping a job. | neyvia |
| [backend.cl.integration](modules/backend.cl.integration/README.md) | Adapt the grounded manual archive and original gateway to CL 1.1. | proofs |
| [backend.cl.integrity_effects](modules/backend.cl.integrity_effects/README.md) | Fresh artifact verification; never promote a capsule's semantic claim. | neyvia |
| [backend.cl.jbheaven_effects](modules/backend.cl.jbheaven_effects/README.md) | Observe exact saved JBHEAVEN versions and manual run receipts for CL. | neyvia |
| [backend.cl.jobs_effects](modules/backend.cl.jobs_effects/README.md) | Exact durable supervision effects; admission never proves provider execution. | neyvia |
| [backend.cl.lab_context_effects](modules/backend.cl.lab_context_effects/README.md) | Fresh isolated competition measurements and lossless context compaction. | neyvia |
| [backend.cl.manual_effects](modules/backend.cl.manual_effects/README.md) | Quarantined manual edits verified from the owning version and patch stores. | neyvia |
| [backend.cl.manual_execution_effects](modules/backend.cl.manual_execution_effects/README.md) | Fresh manual-run effects and exact compiler/recovery provenance admission. | neyvia |
| [backend.cl.manual_projection_effects](modules/backend.cl.manual_projection_effects/README.md) | Exact immutable projections and fresh source-bound observation artifacts. | neyvia |
| [backend.cl.manual_routing](modules/backend.cl.manual_routing/README.md) | Current-source owner hints when the release's compiled index has drifted. | neyvia |
| [backend.cl.manuals](modules/backend.cl.manuals/README.md) | Authored CL manuals compile to the existing safe, typed manual runner. | proofs |
| [backend.cl.marketplace_effects](modules/backend.cl.marketplace_effects/README.md) | CL effect family for the app/mod store (source_marketplace.py, plan 37 B17/B18). | neyvia |
| [backend.cl.measured_context](modules/backend.cl.measured_context/README.md) | Generated by scripts/build_cl_context.py; exact local o200k measurements. | neyvia |
| [backend.cl.meditation_effects](modules/backend.cl.meditation_effects/README.md) | CL sealed-rooms runs are checked against the run record the engine keeps, read fresh after the call. | neyvia |
| [backend.cl.memory_effects](modules/backend.cl.memory_effects/README.md) | CL memory mutations require exact fresh scoped owner postconditions. | neyvia |
| [backend.cl.mobile_stop_effects](modules/backend.cl.mobile_stop_effects/README.md) | CL effect family for Mobile Studio's Stop (plan 37 B15, neyvia.mobile.stop). | mobile-studio |
| [backend.cl.model_view](modules/backend.cl.model_view/README.md) | Factor consecutive typed CL rows for a model, leaving the wire format alone. | neyvia |
| [backend.cl.motion_effects](modules/backend.cl.motion_effects/README.md) | CL observers reopen the published score, strip or MP4 inside its project. | neyvia |
| [backend.cl.parallel_effects](modules/backend.cl.parallel_effects/README.md) | Subject-bound Parallel effects: reread durable state, broker runs and Git. | workflows |
| [backend.cl.parser](modules/backend.cl.parser/README.md) | Alias of neyvia_cl.parser: the CL kernel moved to the neyvia-cl package (src/neyvia_cl). | neyvia |
| [backend.cl.pdf_effects](modules/backend.cl.pdf_effects/README.md) | Fresh PDF renderer state and source conservation predicates. | pdf |
| [backend.cl.protocol](modules/backend.cl.protocol/README.md) | The single CL tool over the existing native permission and manual seams. | art-direction |
| [backend.cl.provider11](modules/backend.cl.provider11/README.md) | CL 1.1 provider transport: explicit routes, raw events, bounded native sessions. | neyvia |
| [backend.cl.provider_effects](modules/backend.cl.provider_effects/README.md) | Fresh provider owner observations; scheduling is never model completion. | neyvia |
| [backend.cl.rea_effects](modules/backend.cl.rea_effects/README.md) | CL effect family for neyvia.rea.*: inspections are reads that only add Evidence records; the three ledger writers are observed through the ledger itself. | rea |
| [backend.cl.record_effects](modules/backend.cl.record_effects/README.md) | Fresh local record and frozen-artifact checks; no inferred model quality. | neyvia |
| [backend.cl.redteam_effects](modules/backend.cl.redteam_effects/README.md) | Fresh receipt checks for Neyvia's automatic red-team tools. | neyvia |
| [backend.cl.remote_effects](modules/backend.cl.remote_effects/README.md) | The remote bot API observes existing consent; it grants no remote input. | neyvia |
| [backend.cl.renderer](modules/backend.cl.renderer/README.md) | Alias of neyvia_cl.renderer: the CL kernel moved to the neyvia-cl package (src/neyvia_cl). | neyvia |
| [backend.cl.renderer_effects](modules/backend.cl.renderer_effects/README.md) | Pane effects are renderer observations, never merely queued UI events. | neyvia |
| [backend.cl.repair](modules/backend.cl.repair/README.md) | Read the CL forms agents naturally write, before the host runs a batch. | neyvia |
| [backend.cl.roblox_effects](modules/backend.cl.roblox_effects/README.md) | CL effect family for Roblox Studio (neyvia.roblox.*, roblox_studio.py): every write lands in a place, model or file | neyvia |
| [backend.cl.runtime](modules/backend.cl.runtime/README.md) | CL execution adapts syntax to existing tools; it never grants authority. | neyvia |
| [backend.cl.schema](modules/backend.cl.schema/README.md) | Alias of neyvia_cl.schema: the CL kernel moved to the neyvia-cl package (src/neyvia_cl). | neyvia |
| [backend.cl.scroll_effects](modules/backend.cl.scroll_effects/README.md) | Fresh Scroll Study store, archive and preview predicates. | neyvia |
| [backend.cl.semantic_effects](modules/backend.cl.semantic_effects/README.md) | Subject-bound observations for durable semantic native actions. | neyvia |
| [backend.cl.sidebar_tidy_effects](modules/backend.cl.sidebar_tidy_effects/README.md) | CL effect family for the sidebar's Tidy (archive stale chats into Fallen leaves) and its undo. | sidebar |
| [backend.cl.state](modules/backend.cl.state/README.md) | Alias of neyvia_cl.state: the CL kernel moved to the neyvia-cl package (src/neyvia_cl). | neyvia |
| [backend.cl.system_prompts_effects](modules/backend.cl.system_prompts_effects/README.md) | CL favourite system prompt actions are checked against the PC's favourites file and the Chat prompt on disk. | neyvia |
| [backend.cl.task_loop_effects](modules/backend.cl.task_loop_effects/README.md) | CL effect family for the task loop (task_loop.py): forgetting a preference, recording evidence about a run, importing | neyvia |
| [backend.cl.teaching.__init__](modules/backend.cl.teaching.__init__/README.md) | Opt-in first encounters with small, offline terminals, scoped to one CL host. | neyvia |
| [backend.cl.teaching.__main__](modules/backend.cl.teaching.__main__/README.md) | Local CL teaching CLI. Inputs are offline state tables, never executable adapters. | neyvia |
| [backend.cl.teaching.gate](modules/backend.cl.teaching.gate/README.md) | Fresh reader admission. The exercise provider never supplies an action or score. | neyvia |
| [backend.cl.teaching.library](modules/backend.cl.teaching.library/README.md) | Bind a qualified guide to one exact terminal, without registering actions. | neyvia |
| [backend.cl.teaching.maker](modules/backend.cl.teaching.maker/README.md) | Learn reusable decision clauses from observed terminal screens, without task labels. | neyvia |
| [backend.cl.teaching.offline.__init__](modules/backend.cl.teaching.offline.__init__/README.md) | Empirical CL help for opt-in, disposable keyboard surfaces. | neyvia |
| [backend.cl.teaching.offline.admission](modules/backend.cl.teaching.offline.admission/README.md) | Model-specific admission from local, independently observed practice sessions. | neyvia |
| [backend.cl.teaching.offline.browser](modules/backend.cl.teaching.offline.browser/README.md) | Private Playwright context. | neyvia |
| [backend.cl.teaching.offline.chat](modules/backend.cl.teaching.offline.chat/README.md) | Delivery for private CL chats, including ordinary version punctuation. | neyvia |
| [backend.cl.teaching.offline.editor](modules/backend.cl.teaching.offline.editor/README.md) | Visible-state curriculum for a disposable editor with one writable panel. | neyvia |
| [backend.cl.teaching.offline.encounter](modules/backend.cl.teaching.offline.encounter/README.md) | The directory is deliberately explicit: only stage trusted app builds here. | neyvia |
| [backend.cl.teaching.offline.explore](modules/backend.cl.teaching.offline.explore/README.md) | Each direction probe starts on a new copy. | neyvia |
| [backend.cl.teaching.offline.filters](modules/backend.cl.teaching.offline.filters/README.md) | Read-only CL chapters for observed stdin-to-stdout filters. | neyvia |
| [backend.cl.teaching.offline.learn](modules/backend.cl.teaching.offline.learn/README.md) | Compile observed edits into advice. Never inspect a goal or run an action here. | neyvia |
| [backend.cl.teaching.offline.options](modules/backend.cl.teaching.offline.options/README.md) | Discover literal switches from an installed console application's own help. | neyvia |
| [backend.cl.teaching.offline.practice](modules/backend.cl.teaching.offline.practice/README.md) | The task generator runs in the observer. | neyvia |
| [backend.cl.teaching.offline.profile](modules/backend.cl.teaching.offline.profile/README.md) | Private, explicitly mounted first-encounter library. It has no action authority. | neyvia |
| [backend.cl.teaching.offline.puzzles](modules/backend.cl.teaching.offline.puzzles/README.md) | One format driver for any locally supplied Portable Puzzles web build. | neyvia |
| [backend.cl.teaching.offline.qt_entry](modules/backend.cl.teaching.offline.qt_entry/README.md) | Observe a trusted Qt entry point inside a disposable offscreen child process. | neyvia |
| [backend.cl.teaching.offline.refinement](modules/backend.cl.teaching.offline.refinement/README.md) | Use new advice only for the requests where it beat the mounted guide. | neyvia |
| [backend.cl.teaching.offline.repeat](modules/backend.cl.teaching.offline.repeat/README.md) | Optional second pass for keyboards. | neyvia |
| [backend.cl.teaching.offline.session](modules/backend.cl.teaching.offline.session/README.md) | Generate practice views for an observed, version-pinned application. | neyvia |
| [backend.cl.teaching.offline.shortcuts](modules/backend.cl.teaching.offline.shortcuts/README.md) | Compile data-only shortcut chapters from a sacrificial window's observations. | neyvia |
| [backend.cl.teaching.offline.slides](modules/backend.cl.teaching.offline.slides/README.md) | An empirical grammar for a bounded keyboard grid. | neyvia |
| [backend.cl.teaching.offline.tiles](modules/backend.cl.teaching.offline.tiles/README.md) | Compare visible tile centres in a regular, centred grid. | neyvia |
| [backend.cl.teaching.offline.usage](modules/backend.cl.teaching.offline.usage/README.md) | A synopsis can be the only documentation a command emits. | neyvia |
| [backend.cl.teaching.offline.widgets](modules/backend.cl.teaching.offline.widgets/README.md) | The trusted host supplies a fresh window and a hard action boundary. | neyvia |
| [backend.cl.teaching.reader](modules/backend.cl.teaching.reader/README.md) | Stateless local reader. Unix socket only. One request contains exactly one task. | neyvia |
| [backend.cl.teaching.surface](modules/backend.cl.teaching.surface/README.md) | Finite, disposable terminal surfaces. No imports, processes or live UI from data. | neyvia |
| [backend.cl.team_effects](modules/backend.cl.team_effects/README.md) | CL effect family for live teams (neyvia.team.*, team_room.py): every write lands in the team record | neyvia |
| [backend.cl.terminal_effects](modules/backend.cl.terminal_effects/README.md) | Fresh, integrity-checked terminal completion; task effects still require G. | neyvia |
| [backend.cl.terminal_receipts](modules/backend.cl.terminal_receipts/README.md) | Ground synchronous command observations in the existing native action journal. | neyvia |
| [backend.cl.texture_effects](modules/backend.cl.texture_effects/README.md) | CL effect family for the code-drawn PBR materials (neyvia.texture.make, check, list; rust/texture-forge). | neyvia |
| [backend.cl.tokens](modules/backend.cl.tokens/README.md) | Alias of neyvia_cl.tokens: the CL kernel moved to the neyvia-cl package (src/neyvia_cl). | neyvia |
| [backend.cl.turn_context](modules/backend.cl.turn_context/README.md) | Deterministic, measured context for a CL proposal loop. | neyvia |
| [backend.cl.update_effects](modules/backend.cl.update_effects/README.md) | CL effect family for neyvia.update.* (Apply update, grant_agent.neyvia_apply). | updates |
| [backend.cl.validator](modules/backend.cl.validator/README.md) | Alias of neyvia_cl.validator: the CL kernel moved to the neyvia-cl package (src/neyvia_cl). | neyvia |
| [backend.cl.vfx_effects](modules/backend.cl.vfx_effects/README.md) | CL effect family for the code-drawn anime VFX flipbooks (neyvia.vfx.make, check, list; rust/vfx-forge). | neyvia |
| [backend.cl.video_effects](modules/backend.cl.video_effects/README.md) | Source-read-only film observations. Each run publishes its own evidence. | neyvia |
| [backend.cl.window_watch_effects](modules/backend.cl.window_watch_effects/README.md) | Verify stream rules and private control effects against fresh observations. | neyvia |
| [backend.cl.work_effects](modules/backend.cl.work_effects/README.md) | Exact persisted-state checks for one adaptive-work identity per CL action. | neyvia |
| [backend.cl.workflow_effects](modules/backend.cl.workflow_effects/README.md) | CL effect family for neyvia.workflow.* (reusable one-click pipelines, plan 33 T8/T13). | workflows |
| [backend.cl.workspace_git_effects](modules/backend.cl.workspace_git_effects/README.md) | CL effect family for workspace.git.commit (plan 37 B19). | neyvia |
| [backend.cl_deliverables](modules/backend.cl_deliverables/README.md) | Deliverable observers shared by the CL-Skill CLI and host completion gate. | neyvia |
| [backend.cl_repair](modules/backend.cl_repair/README.md) | Quiet repair for Neyvia tool calls (plan 40 idea 27): a call that cannot run as sent, for a known reason, is fixed and | neyvia |
| [backend.cl_skill](modules/backend.cl_skill/README.md) | CL-Skill check runner (docs/standard/cl-skill.md). | proofs |
| [backend.claude_code_activity](modules/backend.claude_code_activity/README.md) | ``neyvia.activity``, ``neyvia.message`` and ``neyvia.claude.open_cli``: awareness and contact between agents. | nightshift-loop |
| [backend.claude_code_cli](modules/backend.claude_code_cli/README.md) | Open Claude Code's real CLI for the person: ``neyvia.claude.open_cli`` and its UI button. | neyvia |
| [backend.claude_code_host](modules/backend.claude_code_host/README.md) | Neyvia's side of the Claude Code mod: the endpoints under ``/api/ui/claude-code/mod/`` (plan 29 section A). | art-direction |
| [backend.claude_code_mods](modules/backend.claude_code_mods/README.md) | Neyvia's tools as a Claude Code plugin (``plugins/neyvia``): the setting, the launch environment, the mod's reports. | agents |
| [backend.claude_mod](modules/backend.claude_mod/README.md) | "Add Neyvia to my Claude Code": install, update and remove the Neyvia plugin for the person's own Claude Code. | neyvia |
| [backend.claude_resume_contracts](modules/backend.claude_resume_contracts/README.md) | Contracts for resuming a Claude Code chat after a failed turn (web_backend_chat.claude_session_exists). | neyvia |
| [backend.claude_updates](modules/backend.claude_updates/README.md) | Claude Code update policy shared by Neyvia's staged and per-user installations. | neyvia |
| [backend.cli](modules/backend.cli/README.md) | Whether every run of a demo started, and what kept one from starting. | proofs |
| [backend.cli_catalog](modules/backend.cli_catalog/README.md) | Catalogue of optional CLIs, for the setup screen a nontechnical user sees. | neyvia |
| [backend.cli_installer](modules/backend.cli_installer/README.md) | Crash-aware per-user installer for optional npm-backed agent CLIs. | neyvia |
| [backend.cli_user_config](modules/backend.cli_user_config/README.md) | Keep user-owned git/gh configuration reachable from an isolated agent home. | neyvia |
| [backend.cloud_sessions](modules/backend.cloud_sessions/README.md) | Codex Cloud sessions shared by the desktop, native agents and Neyvia MCP. | main-chat-work |
| [backend.cluster](modules/backend.cluster/README.md) | A NAS is known by where its shared folders lie, or by FLUXIO_WORKER_HOST_TYPE; never by its name. | neyvia |
| [backend.code_map](modules/backend.code_map/README.md) | Fresh, worktree-aware function locations for task-memory briefings. | neyvia |
| [backend.codex_app_server_stream](modules/backend.codex_app_server_stream/README.md) | One bounded Codex app-server turn with observable answer deltas. | neyvia |
| [backend.codex_capacity_retry](modules/backend.codex_capacity_retry/README.md) | Capacity recovery within an existing Codex thread, never a replay of its tools. | neyvia |
| [backend.codex_import](modules/backend.codex_import/README.md) | Serialize latest publication and pointer reads across threads/processes. | neyvia |
| [backend.codex_invocation_store](modules/backend.codex_invocation_store/README.md) | Private Native execution provenance for Codex inventory frames. | neyvia |
| [backend.codex_local_oauth_helper](modules/backend.codex_local_oauth_helper/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.codex_operation_inventory](modules/backend.codex_operation_inventory/README.md) | Redacted, fail-closed inventory of an owned Codex turn's provider items. | neyvia |
| [backend.codex_plugin_access](modules/backend.codex_plugin_access/README.md) | Native execution of portable, enabled Codex MCP servers. | neyvia |
| [backend.codex_skill_access](modules/backend.codex_skill_access/README.md) | On-demand, read-only access to installed Codex skill instructions. | neyvia |
| [backend.codex_skills](modules/backend.codex_skills/README.md) | Install Neyvia's Codex skills into ``$CODEX_HOME/skills/neyvia-*`` and keep them current. | neyvia |
| [backend.codex_stream_inventory](modules/backend.codex_stream_inventory/README.md) | Reassemble redacted inventories from an existing, closed Native JSONL stream. | neyvia |
| [backend.collaboration_prompt](modules/backend.collaboration_prompt/README.md) | One collaboration contract for native and external chat harnesses. | neyvia |
| [backend.communication_archive](modules/backend.communication_archive/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.compaction_model](modules/backend.compaction_model/README.md) | Bookkeeping model calls, isolated from execution and fully accounted for. | neyvia |
| [backend.compaction_policy](modules/backend.compaction_policy/README.md) | Route-specific context admission. Pricing never silently becomes a stop budget. | memory |
| [backend.compat](modules/backend.compat/README.md) | Which Neyvia API and SDK each installed mod or app was written for. | neyvia |
| [backend.compiled_tool_maps](modules/backend.compiled_tool_maps/README.md) | Run-scoped immutable compiled maps and version-bound provider selections. | neyvia |
| [backend.component_install](modules/backend.component_install/README.md) | Shared staging, hashing and receipt helpers for Neyvia's managed components. | neyvia |
| [backend.components](modules/backend.components/README.md) | One list of everything Neyvia installs or keeps current, with real state and one-click actions. | neyvia |
| [backend.computer_identity](modules/backend.computer_identity/README.md) | The fixed id of this computer in this data folder: the one inside every chat id. | neyvia |
| [backend.computer_use_twin](modules/backend.computer_use_twin/README.md) | Isolated structured Computer Use comparison and worker-dispatch backend. | neyvia |
| [backend.computer_use_verifier](modules/backend.computer_use_verifier/README.md) | Primary change-verification facade for structured N-E-Y-V-I-A Computer Use. | neyvia |
| [backend.connected_app_chats](modules/backend.connected_app_chats/README.md) | Durable, idempotent dispatch for same-session connected app messages. | neyvia |
| [backend.connected_app_window](modules/backend.connected_app_window/README.md) | Consent-driven, single-window remote control for the installed Codex/Claude apps. | neyvia |
| [backend.connected_binding](modules/backend.connected_binding/README.md) | Own grants for harness chats Neyvia starts and controls. | neyvia |
| [backend.connected_chat_context](modules/backend.connected_chat_context/README.md) | Public context counters reported by the source app, never inferred from text. | neyvia |
| [backend.connected_chat_media](modules/backend.connected_chat_media/README.md) | Authenticated media referenced by an existing public chat message. | neyvia |
| [backend.connected_chrome](modules/backend.connected_chrome/README.md) | Operate the user's authenticated Chrome through the DevTools Protocol. | neyvia |
| [backend.connected_chrome_policy](modules/backend.connected_chrome_policy/README.md) | Approval boundaries for actions taken in the user's connected browser. | neyvia |
| [backend.connected_claude_chats](modules/backend.connected_claude_chats/README.md) | Connected chat adapter for local Claude Code sessions. | neyvia |
| [backend.connected_codex_chats](modules/backend.connected_codex_chats/README.md) | Read and continue existing Codex chats through the supported app-server API. | neyvia |
| [backend.connected_device_bridge](modules/backend.connected_device_bridge/README.md) | Persist the backend receipt for a Live Review structured-feedback handoff. | cross-pc |
| [backend.connected_device_inventory](modules/backend.connected_device_inventory/README.md) | Read the local tailnet roster without treating network presence as control. | neyvia |
| [backend.connected_history_archive](modules/backend.connected_history_archive/README.md) | Content-addressed TurnContext records in one durable connected-turn commit. | transparency |
| [backend.connected_media_tickets](modules/backend.connected_media_tickets/README.md) | Short-lived, single-item credentials for native desktop media range requests. | neyvia |
| [backend.connected_recall](modules/backend.connected_recall/README.md) | Connected history retention and lookup. No provider calls or inferred authority. | transparency |
| [backend.connected_recall_opencode](modules/backend.connected_recall_opencode/README.md) | Read only changed OpenCode parts for continuity, outside display projection. | neyvia |
| [backend.connected_row_store](modules/backend.connected_row_store/README.md) | What the chat list is made from, kept across restarts: the facts of every Claude transcript, and listed chats' rows. | neyvia |
| [backend.connected_run_view](modules/backend.connected_run_view/README.md) | What a chat's run is doing, read for the chat screen (orchestration lives in the chat). | neyvia-core |
| [backend.connected_sessions.__init__](modules/backend.connected_sessions.__init__/README.md) | Live connected sessions: Claude Code, Codex and OpenCode, continued in place. | neyvia |
| [backend.connected_sessions.answers](modules/backend.connected_sessions.answers/README.md) | Confirmed choices, scoped to a connected chat; never replays a consumed approval. | neyvia |
| [backend.connected_sessions.api](modules/backend.connected_sessions.api/README.md) | HTTP and command surface of the connected-sessions broker. | neyvia-core |
| [backend.connected_sessions.attachments](modules/backend.connected_sessions.attachments/README.md) | Files attached to a message: saved on this PC and named in the message for the agent to open. | neyvia |
| [backend.connected_sessions.attention](modules/backend.connected_sessions.attention/README.md) | Evidence for an actionable request, shared by inventory, chat and overview. | neyvia |
| [backend.connected_sessions.authors](modules/backend.connected_sessions.authors/README.md) | Display attribution for admitted messages, independent of provider role. | neyvia |
| [backend.connected_sessions.broker](modules/backend.connected_sessions.broker/README.md) | The live service behind connected sessions. | art-direction |
| [backend.connected_sessions.chat_context](modules/backend.connected_sessions.chat_context/README.md) | One chat's Context card (UI NxChatCards): its runs' token use, its measured compaction and its fading history. | neyvia |
| [backend.connected_sessions.claude](modules/backend.connected_sessions.claude/README.md) | Claude Code adapter for connected sessions. | connections |
| [backend.connected_sessions.claude_context](modules/backend.connected_sessions.claude_context/README.md) | Claude window measurements and documented defaults for recognized Claude Code models. | neyvia |
| [backend.connected_sessions.claude_hook](modules/backend.connected_sessions.claude_hook/README.md) | Claude Code hook used by Neyvia's plan-limits (terminal) mode. Standard library only. | neyvia |
| [backend.connected_sessions.claude_items](modules/backend.connected_sessions.claude_items/README.md) | Pure helpers that turn Claude Code data into connected-session items. | mission-timeline |
| [backend.connected_sessions.claude_login](modules/backend.connected_sessions.claude_login/README.md) | Claude Code's own sign-in, finished from any device. | neyvia |
| [backend.connected_sessions.claude_plan_history](modules/backend.connected_sessions.claude_plan_history/README.md) | Selective historical checklist scan; ordinary transcript text is never JSON-decoded here. | neyvia |
| [backend.connected_sessions.claude_refusal](modules/backend.connected_sessions.claude_refusal/README.md) | Why Claude Code did not start a turn, or ended it before Claude saw the message, in plain words with the next step. | neyvia |
| [backend.connected_sessions.claude_stream](modules/backend.connected_sessions.claude_stream/README.md) | One Claude Code turn: a persistent stream-json CLI process, its control protocol and the live events. | neyvia |
| [backend.connected_sessions.claude_terminal](modules/backend.connected_sessions.claude_terminal/README.md) | One Claude Code turn in its normal interactive mode, in a hidden terminal (the "plan limits" route). | host-runtime |
| [backend.connected_sessions.claude_transcript](modules/backend.connected_sessions.claude_transcript/README.md) | Incremental, tail-first reader for Claude Code session transcripts (``~/.claude/projects``). | agents |
| [backend.connected_sessions.claude_trust](modules/backend.connected_sessions.claude_trust/README.md) | Recognize Claude Code's startup folder-trust menu (never answered automatically), and pre-trust folders Neyvia creates | neyvia |
| [backend.connected_sessions.claude_usage](modules/backend.connected_sessions.claude_usage/README.md) | Incremental per-turn Claude token spend, using the Usage pane's transcript interpretation. | neyvia |
| [backend.connected_sessions.codex](modules/backend.connected_sessions.codex/README.md) | Codex adapter for connected sessions. | agents |
| [backend.connected_sessions.codex_activity](modules/backend.connected_sessions.codex_activity/README.md) | Bounded provider activity observations; no timestamp is refreshed by polling. | neyvia |
| [backend.connected_sessions.codex_desktop](modules/backend.connected_sessions.codex_desktop/README.md) | Use the running Codex desktop's app tools, without acquiring its thread writer. | neyvia |
| [backend.connected_sessions.codex_host](modules/backend.connected_sessions.codex_host/README.md) | A Codex app-server that outlives the Neyvia service. | proofs |
| [backend.connected_sessions.codex_items](modules/backend.connected_sessions.codex_items/README.md) | Map Codex app-server records to connected-session shapes. | agents |
| [backend.connected_sessions.codex_reclaim](modules/backend.connected_sessions.codex_reclaim/README.md) | Bring a Codex chat back from the Codex app on this Mac (24 Dec: a chat opened there could not be continued here). | neyvia |
| [backend.connected_sessions.codex_rollout](modules/backend.connected_sessions.codex_rollout/README.md) | Read completed Codex items without attaching to the process writing the chat. | neyvia |
| [backend.connected_sessions.codex_rollout_record](modules/backend.connected_sessions.codex_rollout_record/README.md) | Bounded JSON reduction for rollout lines containing inline screenshots. | neyvia |
| [backend.connected_sessions.codex_rpc](modules/backend.connected_sessions.codex_rpc/README.md) | One long-lived ``codex app-server`` JSON-RPC connection over stdio. | neyvia |
| [backend.connected_sessions.codex_saved](modules/backend.connected_sessions.codex_saved/README.md) | Read a saved Codex chat without opening the program or going online. | neyvia |
| [backend.connected_sessions.codex_stream](modules/backend.connected_sessions.codex_stream/README.md) | Turn one thread's live app-server notifications into connected-session events. | efficiency |
| [backend.connected_sessions.codex_writer](modules/backend.connected_sessions.codex_writer/README.md) | Read-only probes of Codex's cross-process writer lock (never touch rollouts). | neyvia |
| [backend.connected_sessions.content_search](modules/backend.connected_sessions.content_search/README.md) | Account-isolated, bounded, process-local connected transcript search. | neyvia |
| [backend.connected_sessions.context_parts](modules/backend.connected_sessions.context_parts/README.md) | What fills a chat's context window, split only the ways an app reports it or Neyvia can count it. | neyvia |
| [backend.connected_sessions.dashboard](modules/backend.connected_sessions.dashboard/README.md) | Everything working right now, in one read: the agents dashboard (UI) and ``neyvia.agents.state`` (bot). | neyvia |
| [backend.connected_sessions.events](modules/backend.connected_sessions.events/README.md) | The live stream's memory: a bounded ring of cursor-stamped events with blocking reads. | neyvia |
| [backend.connected_sessions.folder_jobs](modules/backend.connected_sessions.folder_jobs/README.md) | Durable, hidden worktree checkout jobs independent of the request/service lifetime. | neyvia |
| [backend.connected_sessions.folder_policy](modules/backend.connected_sessions.folder_policy/README.md) | One destination policy for the composer, CLI tools and every chat adapter. | chat-folders |
| [backend.connected_sessions.folders](modules/backend.connected_sessions.folders/README.md) | Where a new chat can run: recent folders, local git projects, GitHub repos. | neyvia |
| [backend.connected_sessions.foreign_live](modules/backend.connected_sessions.foreign_live/README.md) | Exact cross-process Native stream binding and bounded, read-only projection. | neyvia |
| [backend.connected_sessions.forward](modules/backend.connected_sessions.forward/README.md) | Forward a connected-sessions command from the desktop bridge to the persistent PC service. | neyvia |
| [backend.connected_sessions.harness](modules/backend.connected_sessions.harness/README.md) | Catalog-backed chat sources using the existing supervised runtime bridge. | neyvia |
| [backend.connected_sessions.harness_history](modules/backend.connected_sessions.harness_history/README.md) | Read-only projections of public CLI transcript formats, never auth/config stores. | neyvia |
| [backend.connected_sessions.jobs](modules/backend.connected_sessions.jobs/README.md) | Long jobs of the agent team, kept in the service so they outlive the chat that runs them. | neyvia |
| [backend.connected_sessions.live_limits](modules/backend.connected_sessions.live_limits/README.md) | Read quotas through the installed CLIs. No credential files or raw terminal receipts. | nightshift-loop |
| [backend.connected_sessions.model](modules/backend.connected_sessions.model/README.md) | Shared shapes for connected app sessions (Claude Code, Codex, OpenCode). | neyvia |
| [backend.connected_sessions.neyvia](modules/backend.connected_sessions.neyvia/README.md) | Neyvia's own conversations (Native and Hybrid) as connected sessions. | proofs |
| [backend.connected_sessions.neyvia_items](modules/backend.connected_sessions.neyvia_items/README.md) | Neyvia chat turns and chat-stream events as connected-session items. | neyvia |
| [backend.connected_sessions.neyvia_options](modules/backend.connected_sessions.neyvia_options/README.md) | What Neyvia offers for a chat: runtimes, models and permission modes. | neyvia |
| [backend.connected_sessions.opencode](modules/backend.connected_sessions.opencode/README.md) | Native inventory plus supervised OpenCode ACP turns; no extra server port. | neyvia |
| [backend.connected_sessions.opencode_acp](modules/backend.connected_sessions.opencode_acp/README.md) | OpenCode's supported ACP transport, with owner-only permission decisions. | neyvia |
| [backend.connected_sessions.opencode_history](modules/backend.connected_sessions.opencode_history/README.md) | Project OpenCode's saved native parts without losing tools or edit receipts. | neyvia |
| [backend.connected_sessions.plan](modules/backend.connected_sessions.plan/README.md) | An agent's own checklist, as data: Claude Code's TodoWrite and task tools, Codex's plan, Neyvia runs. | mission-timeline |
| [backend.connected_sessions.plan_limits](modules/backend.connected_sessions.plan_limits/README.md) | Plan-limit windows (5-hour, weekly) as the apps themselves last reported them. Nothing is estimated. | proofs |
| [backend.connected_sessions.program_rights](modules/backend.connected_sessions.program_rights/README.md) | A program that has the person's sign-in, such as an agent's own script, gives no chat more rights than it has. | neyvia |
| [backend.connected_sessions.projectless](modules/backend.connected_sessions.projectless/README.md) | Private file homes, not projects, for chats started without a folder. | neyvia |
| [backend.connected_sessions.registry](modules/backend.connected_sessions.registry/README.md) | Adapter registry for connected sessions, and the small calls around it. | neyvia |
| [backend.connected_sessions.runs](modules/backend.connected_sessions.runs/README.md) | Durable run records for connected sessions, in ``.agent_control/connected_chats.sqlite3``. | proofs |
| [backend.connected_sessions.scratch_write_guard](modules/backend.connected_sessions.scratch_write_guard/README.md) | PreToolUse hook for a scratch Neyvia: its agents keep out of the person's own profile folders. | neyvia |
| [backend.connected_sessions.seen](modules/backend.connected_sessions.seen/README.md) | Per-session "last seen" markers, so the session list can show an unread dot. | neyvia |
| [backend.connected_sessions.sidebar_cleanup](modules/backend.connected_sessions.sidebar_cleanup/README.md) | Observe real workspace/job safety before reversible sidebar cleanup. | neyvia |
| [backend.connected_sessions.titles](modules/backend.connected_sessions.titles/README.md) | Short creation names and searchable briefs; existing names need owner confirmation. | neyvia |
| [backend.connected_sessions.tool_scope](modules/backend.connected_sessions.tool_scope/README.md) | Tool scopes the broker enforces on a delegated turn (20 Oct). | nightshift-loop |
| [backend.connected_sessions.transparency](modules/backend.connected_sessions.transparency/README.md) | Shared transparency vocabulary; only text actually exposed by a harness is shown. | neyvia |
| [backend.connected_sessions.work_board](modules/backend.connected_sessions.work_board/README.md) | Turn-scoped work awareness shared by connected harnesses. | neyvia |
| [backend.connected_sessions.workspace](modules/backend.connected_sessions.workspace/README.md) | Git and GitHub state for a connected session's folder. | neyvia |
| [backend.connected_story](modules/backend.connected_story/README.md) | Deterministic, chronological highlights of the normalized connected transcript. | neyvia |
| [backend.connected_story_account](modules/backend.connected_story_account/README.md) | A bounded account of recorded work, not a claim that the brief is complete. | neyvia |
| [backend.connected_story_media](modules/backend.connected_story_media/README.md) | Remember the immutable image/clip version first observed at each Story step. | neyvia |
| [backend.connected_story_store](modules/backend.connected_story_store/README.md) | Bounded Story transport. The poll never serializes the transcript's tool details. | neyvia |
| [backend.connected_story_summary](modules/backend.connected_story_summary/README.md) | The Story recap (one lead line, then changed / proof / still open / waiting on you), every line cited back to the | proofs |
| [backend.connected_task_facts](modules/backend.connected_task_facts/README.md) | Bounded attention facts shared by sidebar observations and Task history. | neyvia |
| [backend.connected_task_progress](modules/backend.connected_task_progress/README.md) | Read-only task progress shared by the dashboard, overview and chat roster. | neyvia |
| [backend.connections_auth](modules/backend.connections_auth/README.md) | Provider-owned sign-in sessions, shared by Connections, onboarding and the mod. | neyvia |
| [backend.connections_browser](modules/backend.connections_browser/README.md) | BROWSER handler for hidden provider CLI login: emit its link, never open UI. | neyvia |
| [backend.connections_catalog](modules/backend.connections_catalog/README.md) | Connection cards derive from the harness registry and fixed auth descriptors. | neyvia |
| [backend.connections_install](modules/backend.connections_install/README.md) | Consented, hidden harness installation; progress and receipts share the Connections card. | neyvia |
| [backend.connections_integrations](modules/backend.connections_integrations/README.md) | Expose installed Codex apps and MCP sign-ins through the common card flow. | neyvia |
| [backend.constitution](modules/backend.constitution/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.context_engine](modules/backend.context_engine/README.md) | Budget the delivered JSON, including semantic state and metadata. | neyvia |
| [backend.context_import](modules/backend.context_import/README.md) | Selective, provider-neutral context import with durable lineage. | neyvia |
| [backend.context_manager](modules/backend.context_manager/README.md) | (every assistant/tool record still here, how many there have been). An earlier compaction's records stay | neyvia |
| [backend.context_microkernel](modules/backend.context_microkernel/README.md) | Phase 0/1 Context Microkernel glue: metrics, unified bundles, cache-control. | neyvia |
| [backend.context_window](modules/backend.context_window/README.md) | Bound model replay without deleting durable session history or splitting tools. | neyvia |
| [backend.contextual_learning](modules/backend.contextual_learning/README.md) | Context-bound correction history and observable attention experiments. | neyvia |
| [backend.continuity_capsule](modules/backend.continuity_capsule/README.md) | Deterministic CL continuity around provider history, never a replacement for it. | neyvia |
| [backend.continuity_policy](modules/backend.continuity_policy/README.md) | Durable, risk-aware mission continuity for Neyvia. | neyvia |
| [backend.contract_build_cache](modules/backend.contract_build_cache/README.md) | Source- and artifact-bound cache for a successful Vite build receipt. | neyvia |
| [backend.contract_coverage](modules/backend.contract_coverage/README.md) | Declared path classes and outcome ownership from the track/mod registry. | neyvia |
| [backend.contract_diff](modules/backend.contract_diff/README.md) | Git-backed changed-line inventory for impact-scoped contract coverage. | neyvia |
| [backend.contract_execution](modules/backend.contract_execution/README.md) | Low-overhead Python line execution receipts for measured contract coverage. | neyvia |
| [backend.contract_gate](modules/backend.contract_gate/README.md) | Select authored proof outcomes through source sites and module dependencies. | proofs |
| [backend.contract_measurements](modules/backend.contract_measurements/README.md) | Reuse source-bound execution of passing outcomes, never declared ownership. | neyvia |
| [backend.contract_ratchet](modules/backend.contract_ratchet/README.md) | Pure release admission and monotonic behavior-debt baseline checks. | neyvia |
| [backend.contract_resources](modules/backend.contract_resources/README.md) | Cross-process resource guards for bounded contract workers. | neyvia |
| [backend.contract_web_reach](modules/backend.contract_web_reach/README.md) | Report source files statically reachable from passing, source-bound UI journeys. | neyvia |
| [backend.conversation_activity](modules/backend.conversation_activity/README.md) | Small transactional projections used by the conversation roster. | neyvia |
| [backend.corrections](modules/backend.corrections/README.md) | Corrections and rejections become standing lines (plan 41, ideas 35 and 47). | neyvia |
| [backend.craft_apps](modules/backend.craft_apps/README.md) | ArtCraft "Craft" apps (storytold: FilmCraft, PhotoCraft, WordCraft, PdfCraft, ...) for agents and workflows. | cadcraft |
| [backend.craft_gui](modules/backend.craft_gui/README.md) | A Craft app's own window, opened on Neyvia's private agent desktop: LAYA reads it, the agent clicks what LAYA | craft |
| [backend.craft_office](modules/backend.craft_office/README.md) | Office conversion through Neyvia's existing, linked Craft apps. | neyvia |
| [backend.craft_verbs](modules/backend.craft_verbs/README.md) | The Craft apps' own verbs for agents: each turns a plain request (a deck of titled slides, a logo from | cadcraft |
| [backend.crashproof](modules/backend.crashproof/README.md) | Durable N-E-Y-V-I-A task coordination without model-driven polling. | neyvia |
| [backend.creative_guard](modules/backend.creative_guard/README.md) | Defect-only gates and measured variety, shared by the existing taste tools. | neyvia |
| [backend.creative_tools](modules/backend.creative_tools/README.md) | Workspace-scoped tool entry points for adaptive work and creative evidence. | neyvia |
| [backend.cu_acceptance](modules/backend.cu_acceptance/README.md) | Standalone structured Computer Use acceptance for N-E-Y-V-I-A. | neyvia |
| [backend.cua_adaptation](modules/backend.cua_adaptation/README.md) | First-use UIA exploration and evidence-grounded, workspace-only flow learning. | neyvia |
| [backend.cua_bureau](modules/backend.cua_bureau/README.md) | Hidden-first Windows virtual desktop fallback through maintained winvd. | neyvia |
| [backend.cua_chromium](modules/backend.cua_chromium/README.md) | DOM fallback for a fresh, job-owned Chromium profile and local document. | neyvia |
| [backend.cua_desktop](modules/backend.cua_desktop/README.md) | Private desktop and previsibility-contained fallback; never switches input. | craft |
| [backend.cua_fast](modules/backend.cua_fast/README.md) | Deadline-bounded native CUA. COM objects never leave their owning MTA lane. | craft |
| [backend.cua_guard](modules/backend.cua_guard/README.md) | Fail-closed input-desktop observation for isolated computer-use sessions. | neyvia |
| [backend.cua_launch](modules/backend.cua_launch/README.md) | Process-local CUA registration; never changes a user's CLI settings. | neyvia |
| [backend.cua_live_frames](modules/backend.cua_live_frames/README.md) | One shared live picture per watched computer-use window (the preview pane's view of an app an agent drives). | neyvia |
| [backend.cua_native](modules/backend.cua_native/README.md) | Hidden, bounded JSONL bridge to the installed Windows UI Automation runtime. | neyvia |
| [backend.cua_native_procedures](modules/backend.cua_native_procedures/README.md) | Host-bound native application tools for grounded manual learning. | neyvia |
| [backend.cua_office](modules/backend.cua_office/README.md) | Hidden, new-instance Office automation on token-owned disposable documents. | neyvia |
| [backend.cua_parked](modules/backend.cua_parked/README.md) | Fail-closed input-desktop fallback, contained before any window visibility. | neyvia |
| [backend.cua_policy](modules/backend.cua_policy/README.md) | Owner project choices and trusted connected-chat access for the private desktop. | neyvia |
| [backend.cua_sheet](modules/backend.cua_sheet/README.md) | Office on the agent desktop: the blank document an app opens on, and Excel's own cell values read back. | neyvia |
| [backend.cua_task](modules/backend.cua_task/README.md) | LAYA desktop adapter over the existing isolated, owner-granted CUA service. | neyvia |
| [backend.cua_task_model](modules/backend.cua_task_model/README.md) | Bounded desktop supervisor planning through existing provider transports. | neyvia |
| [backend.cua_upstream](modules/backend.cua_upstream/README.md) | Private, process-owned MIT Cua Driver runtime; no global installation or daemon. | neyvia |
| [backend.cue_memory](modules/backend.cue_memory/README.md) | Private cue memory. The caller must supply a server-bound scope, never tool args. | nightshift-loop |
| [backend.cursor_bridge](modules/backend.cursor_bridge/README.md) | Says why Cursor may not start in this folder yet, when the project brings programs the person has not allowed. | neyvia |
| [backend.cursor_contracts](modules/backend.cursor_contracts/README.md) | Executable contracts for background probes and private CUA helper discovery. | neyvia |
| [backend.danger_access](modules/backend.danger_access/README.md) | Whose full access a turn has: the chat's own, or only the one Danger mode gives while it is on. | neyvia |
| [backend.dashboard](modules/backend.dashboard/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.database_changes](modules/backend.database_changes/README.md) | Whether anybody wrote to a SQLite file since the last look, for loops that would otherwise read it on a timer. | neyvia |
| [backend.day_summary](modules/backend.day_summary/README.md) | Morning and evening summaries for chat home, folded from records other owners already keep. | mission-timeline |
| [backend.debugger_bundle](modules/backend.debugger_bundle/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.default_microphone](modules/backend.default_microphone/README.md) | The name of the microphone macOS uses now. Reading it needs no microphone permission and opens nothing. | neyvia |
| [backend.delivery_receipt](modules/backend.delivery_receipt/README.md) | Whether notices may go where OUTSIDE_NAMES say: the setting ``outsideNotices``, else whether they already did. | workflows |
| [backend.demo_button](modules/backend.demo_button/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.demo_runner](modules/backend.demo_runner/README.md) | Backfill max-level red-team pressure fields for older aggregate history rows. | neyvia |
| [backend.dependency_inventory](modules/backend.dependency_inventory/README.md) | Offline canonical dependency inventory used by updater preflight. | neyvia |
| [backend.design_coach](modules/backend.design_coach/README.md) | Outside eyes on interface work, using measured defects and live pairwise taste. | neyvia |
| [backend.design_journey](modules/backend.design_journey/README.md) | The phone journey a builder declares in journey.json, read one way by the builder's look and the benchmark. | art-direction |
| [backend.design_references](modules/backend.design_references/README.md) | Design references: study other people's real work before designing, the way working designers do. | design-references |
| [backend.design_taste_rules](modules/backend.design_taste_rules/README.md) | Neyvia bridge to tasteskill v2's inspector rules (MIT, Leonxlnx; vendored in third_party/taste_skill, see NOTICE.md). | art-direction |
| [backend.desktop_bridge](modules/backend.desktop_bridge/README.md) | Bounded Tauri bridge into Neyvia's durable Python backend. | neyvia |
| [backend.desktop_controller](modules/backend.desktop_controller/README.md) | Durable, bounded request queue for controlling the local Neyvia desktop. | neyvia |
| [backend.desktop_gateway](modules/backend.desktop_gateway/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.doc_ingestion](modules/backend.doc_ingestion/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.durability](modules/backend.durability/README.md) | Serialize file access across threads and processes. | neyvia |
| [backend.ears](modules/backend.ears/README.md) | Sound timeline navigation, picture alignment and local CL judgement. | neyvia |
| [backend.ears_film](modules/backend.ears_film/README.md) | Film sound next to the ears: master a film to a loudness target, and fit a music bed to the film's plan. | soundcraft |
| [backend.earshot_home](modules/backend.earshot_home/README.md) | Where the installed Earshot lives, from a source checkout and from a sealed release. | neyvia |
| [backend.earshot_sounds](modules/backend.earshot_sounds/README.md) | Make sounds with Earshot 1.0: from words, from a design, from a cookbook recipe, or built from recorded parts. | memory |
| [backend.ecosystem_fabric](modules/backend.ecosystem_fabric/README.md) | Durable local contracts for the expanded Neyvia ecosystem. | neyvia |
| [backend.edge_contracts](modules/backend.edge_contracts/README.md) | Bounded, reproducible adversarial campaigns against the real contract host. | proofs |
| [backend.edge_fixture_artifact_manual](modules/backend.edge_fixture_artifact_manual/README.md) | Owned host observations and local artifact/receipt fixtures. | neyvia |
| [backend.edge_fixture_c7d_adapters](modules/backend.edge_fixture_c7d_adapters/README.md) | Real local adapter bytes, object history and publication policy observations. | neyvia |
| [backend.edge_fixture_c7d_capability](modules/backend.edge_fixture_c7d_capability/README.md) | Exact C7d capability and support fixtures, below rendering authority. | neyvia |
| [backend.edge_fixture_c7d_codex](modules/backend.edge_fixture_c7d_codex/README.md) | Confined Node JSON-RPC peer exercises host semantics, never a provider/model. | neyvia |
| [backend.edge_fixture_c7d_control](modules/backend.edge_fixture_c7d_control/README.md) | C7d exact control/runtime boundaries on owned data. | neyvia |
| [backend.edge_fixture_c7d_control_completion](modules/backend.edge_fixture_c7d_control_completion/README.md) | Exact remaining control/runtime observations in guarded disposable state. | neyvia |
| [backend.edge_fixture_c7d_desktop](modules/backend.edge_fixture_c7d_desktop/README.md) | C7d owned desktop, runtime and installer adversarial observations. | neyvia |
| [backend.edge_fixture_c7d_engine](modules/backend.edge_fixture_c7d_engine/README.md) | Remaining C7d local engine and harness owner observations. | neyvia |
| [backend.edge_fixture_c7d_host_actions](modules/backend.edge_fixture_c7d_host_actions/README.md) | Generated native action attempts, durable replay and receipt projection. | neyvia |
| [backend.edge_fixture_c7d_local](modules/backend.edge_fixture_c7d_local/README.md) | Owned local completion fixtures, with exact invariant/effect bindings. | neyvia |
| [backend.edge_fixture_c7d_mission_completion](modules/backend.edge_fixture_c7d_mission_completion/README.md) | Exact mission completion fixtures; local simulations never prove execution. | neyvia |
| [backend.edge_fixture_c7d_native_commands](modules/backend.edge_fixture_c7d_native_commands/README.md) | Actual local native session and signed operator authority edge fixtures. | neyvia |
| [backend.edge_fixture_c7d_native_completion](modules/backend.edge_fixture_c7d_native_completion/README.md) | Exact Native completion effects in disposable state, without model execution. | neyvia |
| [backend.edge_fixture_c7d_projection](modules/backend.edge_fixture_c7d_projection/README.md) | Exact local mission projection edges and actual attachment read denial. | neyvia |
| [backend.edge_fixture_c7d_provider_marks](modules/backend.edge_fixture_c7d_provider_marks/README.md) | Current provider-vector owner calls and actual React server markup. | neyvia |
| [backend.edge_fixture_c7d_providers](modules/backend.edge_fixture_c7d_providers/README.md) | Confined provider host semantics; supplied protocol inputs are never model proof. | neyvia |
| [backend.edge_fixture_c7d_rendered](modules/backend.edge_fixture_c7d_rendered/README.md) | Fresh native browser journeys in the registered host, never receipt replay. | neyvia |
| [backend.edge_fixture_c7d_sessions](modules/backend.edge_fixture_c7d_sessions/README.md) | Remaining session contracts on generated state and owned local transports. | neyvia |
| [backend.edge_fixture_c7d_syncthing](modules/backend.edge_fixture_c7d_syncthing/README.md) | Actual isolated, pinned Syncthing owner observations; never configured NAS. | neyvia |
| [backend.edge_fixture_c7d_ui](modules/backend.edge_fixture_c7d_ui/README.md) | Inspected UI argument models with independent effects, never rendered proof. | neyvia |
| [backend.edge_fixture_c7d_ui_control](modules/backend.edge_fixture_c7d_ui_control/README.md) | Exact supplied-input control projections; no rendered or runtime proof. | neyvia |
| [backend.edge_fixture_c7d_ui_settings](modules/backend.edge_fixture_c7d_ui_settings/README.md) | Settings argument and supplied-storage behavior, explicitly never rendered proof. | neyvia |
| [backend.edge_fixture_c7d_verification](modules/backend.edge_fixture_c7d_verification/README.md) | Production local verification, measurement and artifact fixtures. | neyvia |
| [backend.edge_fixture_c7d_wz](modules/backend.edge_fixture_c7d_wz/README.md) | Exact local WZ boundary fixtures; generated inputs never imply remote proof. | neyvia |
| [backend.edge_fixture_capabilities](modules/backend.edge_fixture_capabilities/README.md) | Generated capability feature journeys against real local production owners. | neyvia |
| [backend.edge_fixture_capability_models](modules/backend.edge_fixture_capability_models/README.md) | Real checked capability model calls on generated, supplied snapshots. | neyvia |
| [backend.edge_fixture_catalog](modules/backend.edge_fixture_catalog/README.md) | Reviewed feature builders and honest per-contract/category obligations. | neyvia |
| [backend.edge_fixture_chat_shell](modules/backend.edge_fixture_chat_shell/README.md) | Generated chat trace, recovery, sidebar and shell bus feature witnesses. | neyvia |
| [backend.edge_fixture_commands_adverse](modules/backend.edge_fixture_commands_adverse/README.md) | Adverse durable-effect fixtures for native device command contracts. | neyvia |
| [backend.edge_fixture_control](modules/backend.edge_fixture_control/README.md) | Generated control-room and local harness feature mutations. | neyvia |
| [backend.edge_fixture_control_remaining](modules/backend.edge_fixture_control_remaining/README.md) | Exact remaining control/intent/runtime mutations in disposable local state. | neyvia |
| [backend.edge_fixture_core](modules/backend.edge_fixture_core/README.md) | Generated durable conversation and synthetic account-session journeys. | neyvia |
| [backend.edge_fixture_engine](modules/backend.edge_fixture_engine/README.md) | Generated local engine, journal and adapter fixtures; no enrolled credentials. | neyvia |
| [backend.edge_fixture_frontend](modules/backend.edge_fixture_frontend/README.md) | Generated image/PDF model scenarios; no rendering or provider claim. | neyvia |
| [backend.edge_fixture_host_runtime](modules/backend.edge_fixture_host_runtime/README.md) | Generated host/runtime journeys with confined files, SQLite and real HTTP. | neyvia |
| [backend.edge_fixture_local](modules/backend.edge_fixture_local/README.md) | Generated, disposable feature fixtures for local semantic contract families. | neyvia |
| [backend.edge_fixture_mcp_adverse](modules/backend.edge_fixture_mcp_adverse/README.md) | Focused MCP-adjacent event boundary fixtures for C7d. | neyvia |
| [backend.edge_fixture_missions](modules/backend.edge_fixture_missions/README.md) | Generated mission effects and frontend state transitions in owned scratch. | neyvia |
| [backend.edge_fixture_mobile](modules/backend.edge_fixture_mobile/README.md) | Generated local mobile authoring, packaging and checked byte-transfer fixtures. | neyvia |
| [backend.edge_fixture_models](modules/backend.edge_fixture_models/README.md) | Adversarial model-route and callable-compiler feature journeys. | neyvia |
| [backend.edge_fixture_native](modules/backend.edge_fixture_native/README.md) | Generative Native store fixtures with independently read durable effects. | neyvia |
| [backend.edge_fixture_preferences_skills](modules/backend.edge_fixture_preferences_skills/README.md) | Owned skill, SDK and preference workflows with generated perturbations. | neyvia |
| [backend.edge_fixture_providers](modules/backend.edge_fixture_providers/README.md) | Generative provider fixtures on owned files, pipes and operating-system locks. | neyvia |
| [backend.edge_fixture_pure](modules/backend.edge_fixture_pure/README.md) | Generated semantic fixtures for production parsers and local browser state. | neyvia |
| [backend.edge_fixture_scheduler](modules/backend.edge_fixture_scheduler/README.md) | Generated feature fixtures for durable coordination and local worker effects. | neyvia |
| [backend.edge_fixture_sessions](modules/backend.edge_fixture_sessions/README.md) | Generative connected-session fixtures on isolated local files and real stores. | neyvia |
| [backend.edge_fixture_surfaces](modules/backend.edge_fixture_surfaces/README.md) | Generative presentation-model and local control fixtures. | neyvia |
| [backend.edge_fixture_ui_planning_local](modules/backend.edge_fixture_ui_planning_local/README.md) | Generated local planning, compiler and durable view fixtures. | neyvia |
| [backend.edge_fixture_ui_remaining](modules/backend.edge_fixture_ui_remaining/README.md) | Generated production frontend-model fixtures, explicitly below rendering authority. | neyvia |
| [backend.edge_journeys](modules/backend.edge_journeys/README.md) | Real local effect/restart journeys for the adversarial contract campaign. | neyvia |
| [backend.edge_live_observations](modules/backend.edge_live_observations/README.md) | Campaign-local native observations; retained receipt bytes cannot admit cases. | neyvia |
| [backend.edge_notes](modules/backend.edge_notes/README.md) | Adversarial Notes/Files journeys on disposable production state, not a test suite. | neyvia |
| [backend.efficiency_cascade](modules/backend.efficiency_cascade/README.md) | Validated script → transition memory → System 1 → cache → Luna → Sol routing. | neyvia |
| [backend.efficient_workflow](modules/backend.efficient_workflow/README.md) | Four explicit, bounded lanes over the existing durable orchestration graph. | neyvia |
| [backend.encrypted_chat](modules/backend.encrypted_chat/README.md) | Scoped encrypted Matrix chat using a Rust SDK compatibility transport. | neyvia |
| [backend.engine](modules/backend.engine/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.engine_scene](modules/backend.engine_scene/README.md) | Literal, Y-up scene programs shared by the two engine writers. | neyvia |
| [backend.eval](modules/backend.eval/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.evolve_engine](modules/backend.evolve_engine/README.md) | Plan-25 evolving engine: populations, real judges, a move library that grows, an adversary. | neyvia |
| [backend.evolve_gate](modules/backend.evolve_gate/README.md) | Plan-25 target adapter: the P22 release gate (``scripts/gate.py``) as an evolvable task. | proofs |
| [backend.evolve_moves](modules/backend.evolve_moves/README.md) | LAYA's library of known code moves and known exploits for the plan-25 evolving engine. | neyvia |
| [backend.evolver_core](modules/backend.evolver_core/README.md) | Durable paired text evolution; genomes never carry evaluation authority. | hill-climb |
| [backend.evolver_cycle](modules/backend.evolver_cycle/README.md) | Bound existing frozen trials to recoverable private artifacts, never new judges. | neyvia |
| [backend.evolver_domains](modules/backend.evolver_domains/README.md) | Real, bounded GPT-6 Luna evaluators for the first Evolver text domains. | hill-climb |
| [backend.evolver_domains_v2](modules/backend.evolver_domains_v2/README.md) | Lead-reviewed adapter repair; v1 judges and rejected receipts stay frozen. | neyvia |
| [backend.evolver_domains_v3](modules/backend.evolver_domains_v3/README.md) | Fresh authority-domain review; reuse only discovery-qualified candidate text. | neyvia |
| [backend.evolver_laya](modules/backend.evolver_laya/README.md) | CPU LAYA architecture binding for the existing frozen text Evolver. | neyvia |
| [backend.evolver_manual_local](modules/backend.evolver_manual_local/README.md) | Deterministic manual compression through the real frozen paired engine. | neyvia |
| [backend.evolver_transport_v3](modules/backend.evolver_transport_v3/README.md) | Frozen closed-book CLI transport: physical tool-surface exclusion plus audit. | neyvia |
| [backend.evolver_workspace](modules/backend.evolver_workspace/README.md) | Keep installed evaluation writes in the workspace admitted by the host. | neyvia |
| [backend.execution_ownership](modules/backend.execution_ownership/README.md) | Single-host execution ownership, independent of a browser connection. | neyvia |
| [backend.execution_truth](modules/backend.execution_truth/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.experience_learning](modules/backend.experience_learning/README.md) | Durable experience traces and evidence-gated candidate skill promotion. | neyvia |
| [backend.experiment_studio](modules/backend.experiment_studio/README.md) | Isolated, hash-manifested local experiments without source-tree overwrite. | neyvia |
| [backend.experimental_quality](modules/backend.experimental_quality/README.md) | Sealed, evidence-only quality instruments and counterfactual comparisons. | neyvia |
| [backend.external_chat_inventory](modules/backend.external_chat_inventory/README.md) | Read-only inventory of local Codex, Claude Code, and OpenCode chats. | neyvia |
| [backend.external_cli_bridge](modules/backend.external_cli_bridge/README.md) | Overlay documented API-key / proxy env from a harness profile (no secrets on disk). | neyvia |
| [backend.eyes](modules/backend.eyes/README.md) | Neyvia Eyes tools and automatic delivered-artifact review for every route. | effectcraft |
| [backend.eyes_contract](modules/backend.eyes_contract/README.md) | The shared, model-free Eyes/Ears finding contract (intent SPEC section 2). | neyvia |
| [backend.eyes_planted](modules/backend.eyes_planted/README.md) | Rebuild and measure Eyes on exported planted faults (no test framework). | neyvia |
| [backend.fading_history](modules/backend.fading_history/README.md) | Fading chat history: constant-size, age-faded replay of a long native chat, with zoomable detail. | manage |
| [backend.fading_memory](modules/backend.fading_memory/README.md) | Fading memory: an append-only log of one-line notes with a constant-size, age-faded wake packet. | memory |
| [backend.fading_tools](modules/backend.fading_tools/README.md) | Native tools over fading memory: a per-scope ledger for missions and Night Shift, and chat-history recall. | memory |
| [backend.failure_words](modules/backend.failure_words/README.md) | What a failed turn says in its chat: the provider's or the agent's own sentence, and the next step. | neyvia |
| [backend.feature_clips](modules/backend.feature_clips/README.md) | One manifest for the demo clips of the plan 40 features (idea 57): every feature ID has a clip, evidence links or | neyvia |
| [backend.feature_config](modules/backend.feature_config/README.md) | Resolve per-user deployment paths in the shipped feature configurations. | neyvia |
| [backend.feature_suggester](modules/backend.feature_suggester/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.feel3_checks](modules/backend.feel3_checks/README.md) | The eight chat defects seen in the 1-2 Nov screenshots, and the calm-voice sweep, as checks on one source tree | neyvia |
| [backend.field_methods](modules/backend.field_methods/README.md) | Methods borrowed from other fields, built into tool behaviour. | neyvia |
| [backend.field_methods_contracts](modules/backend.field_methods_contracts/README.md) | Contracts: plural search merges several engines with grades and a counter-search; field methods change behaviour. | neyvia |
| [backend.file_drafts](modules/backend.file_drafts/README.md) | Words typed in the file editor and not saved yet, kept on this computer so that they outlive the window, a crash and | neyvia |
| [backend.file_links](modules/backend.file_links/README.md) | Materialize an owned local dependency without requiring symlink privilege. | neyvia |
| [backend.first_look](modules/backend.first_look/README.md) | Cheap parallel rough directions, early chat cards, real timing and ordinary picks. | neyvia |
| [backend.fix_checks](modules/backend.fix_checks/README.md) | Fixed bugs become contracts (plan 41, idea 43). | neyvia |
| [backend.fix_from_chat](modules/backend.fix_from_chat/README.md) | A bug fixed in a chat becomes a contract that fails on the old code (plan 41, idea 43, automatic). | neyvia |
| [backend.flight_recorder](modules/backend.flight_recorder/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.fluxio_harness](modules/backend.fluxio_harness/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.folder_moves](modules/backend.folder_moves/README.md) | A project folder that got another name or place takes along what Neyvia keeps for it. | neyvia |
| [backend.folder_rights](modules/backend.folder_rights/README.md) | Which folder a chat's rights hold for, and the one question before work with rights starts in another folder. | neyvia |
| [backend.folder_sync](modules/backend.folder_sync/README.md) | Permissioned Syncthing control with scoped checksums and safe activation. | neyvia |
| [backend.follow_ups](modules/backend.follow_ups/README.md) | Reminders, scheduled chats and scheduled routines: the ones that wait, and the ones that are over. | neyvia |
| [backend.gemini_google](modules/backend.gemini_google/README.md) | Sign in with Google for Gemini. | gemini |
| [backend.gemini_google_contracts](modules/backend.gemini_google_contracts/README.md) | Contracts for Sign in with Google for Gemini (manuals/cl/gemini.cl, tool neyvia.gemini.check). | neyvia |
| [backend.generated.__init__](modules/backend.generated.__init__/README.md) | Schema-derived Neyvia SDK bindings. | neyvia |
| [backend.generated.neyvia_contracts](modules/backend.generated.neyvia_contracts/README.md) | Generated by grant_agent.sdk_codegen; DO NOT EDIT. | neyvia |
| [backend.git_look](modules/backend.git_look/README.md) | How Neyvia itself looks at a project through Git: status, diff, show, log, ls-files, rev-parse and the like. | neyvia |
| [backend.git_reference_adapter](modules/backend.git_reference_adapter/README.md) | Fail-closed, object-only Git reference adapter. | neyvia |
| [backend.github_client](modules/backend.github_client/README.md) | A small GitHub HTTP client that spends as few API requests as it can. | neyvia |
| [backend.github_release_source](modules/backend.github_release_source/README.md) | Resolve Neyvia marketplace applications from GitHub releases. | neyvia |
| [backend.goal_loop](modules/backend.goal_loop/README.md) | Explicit native goal checkpoints; ending a turn does not complete its goal. | neyvia |
| [backend.handoff](modules/backend.handoff/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.harness_acp](modules/backend.harness_acp/README.md) | Catalog CLI turns over ACP with a single host-bound, read-only MCP server. | neyvia |
| [backend.harness_auth_inventory](modules/backend.harness_auth_inventory/README.md) | Secret-free, live authentication truth for Neyvia harnesses. | neyvia |
| [backend.harness_batches](modules/backend.harness_batches/README.md) | Bounded prompt batches over the existing durable, isolated Harness jobs. | neyvia |
| [backend.harness_comparison](modules/backend.harness_comparison/README.md) | Deterministic, receipt-backed comparison for installed Neyvia harnesses. | neyvia |
| [backend.harness_connections](modules/backend.harness_connections/README.md) | Connection projections for catalog runners without a dedicated login flow. | neyvia |
| [backend.harness_execution_capacity](modules/backend.harness_execution_capacity/README.md) | One crash-released execution slot held by a detached Harness worker. | neyvia |
| [backend.harness_job_worker](modules/backend.harness_job_worker/README.md) | Return remaining wall-clock budget measured from persisted launch time. | neyvia |
| [backend.harness_jobs](modules/backend.harness_jobs/README.md) | Derive truthful metrics without mutating legacy durable receipts. | neyvia |
| [backend.harness_ladder](modules/backend.harness_ladder/README.md) | Harness ladder: floor cases scored from checkable evidence, recorded as Improvement Lab receipts. | neyvia |
| [backend.harness_mcp](modules/backend.harness_mcp/README.md) | Transient Neyvia MCP mounts for supervised catalog CLIs; read-only, except where the main chat's own mode says more. | neyvia |
| [backend.harness_mcp_stdio](modules/backend.harness_mcp_stdio/README.md) | MCP wire aliases for CLIs that reject dots in tool names. | neyvia |
| [backend.harness_mod_sessions](modules/backend.harness_mod_sessions/README.md) | Durable sidebar report and owner steer path for independently started harnesses. | harness-mods |
| [backend.harness_mods](modules/backend.harness_mods/README.md) | One Neyvia pack, documented harness adapters, and reversible user-owned installs. | neyvia |
| [backend.harness_registry](modules/backend.harness_registry/README.md) | Return a stored profile row (never includes secrets). | neyvia |
| [backend.harness_runtime_inspection](modules/backend.harness_runtime_inspection/README.md) | Return bounded, secret-free evidence from the selected native harness. | neyvia |
| [backend.hermes_claude_subscription](modules/backend.hermes_claude_subscription/README.md) | Hermes-owned Anthropic OAuth connection helpers. | neyvia |
| [backend.hermes_integration](modules/backend.hermes_integration/README.md) | Resolve the installed Hermes runtime and read its native plugin inventory. | agents |
| [backend.hermes_prompt_bridge](modules/backend.hermes_prompt_bridge/README.md) | File-backed system overlay for the installed Hermes CLI. | neyvia |
| [backend.hermes_subscription_route](modules/backend.hermes_subscription_route/README.md) | Opt-in Hermes subscription provider; credentials remain with official Claude CLI. | neyvia |
| [backend.host_request_reconciliation](modules/backend.host_request_reconciliation/README.md) | Join actual Native/provider/internal/host records; never issue resume authority. | neyvia |
| [backend.html_site_benchmark](modules/backend.html_site_benchmark/README.md) | Frozen, route-honest HTML site benchmark for Neyvia harnesses. | neyvia |
| [backend.image_budget](modules/backend.image_budget/README.md) | Keep screenshots small before they enter a model's history. | neyvia |
| [backend.improvement_advisor](modules/backend.improvement_advisor/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.improvement_lab](modules/backend.improvement_lab/README.md) | Executable comparisons and bounded, evidence-linked improvement decisions. | neyvia |
| [backend.improvement_tools](modules/backend.improvement_tools/README.md) | Native entry points for the improvement lab; execution still needs tool grants. | neyvia |
| [backend.information_measure](modules/backend.information_measure/README.md) | One-command T4 measurements over recorded requests, answers and tool events. | neyvia |
| [backend.innovation_tools](modules/backend.innovation_tools/README.md) | Model-facing entry points; operator preference/promotion is intentionally separate. | neyvia |
| [backend.install_profiles](modules/backend.install_profiles/README.md) | Truthful core/optional installation composition for Neyvia. | neyvia |
| [backend.installed_browser](modules/backend.installed_browser/README.md) | A hidden browser for Neyvia's own looks at a page: the Chrome, Edge, Brave or Chromium this computer already has. | neyvia |
| [backend.installed_programs](modules/backend.installed_programs/README.md) | Reuse existing host executables in managed work folders, without installation. | neyvia |
| [backend.intent_actions](modules/backend.intent_actions/README.md) | Resolve semantic user intents against fresh observations before acting. | neyvia |
| [backend.intent_brief](modules/backend.intent_brief/README.md) | One checkable, nonblocking brief for every Neyvia work route. | neyvia |
| [backend.intent_loop_tools](modules/backend.intent_loop_tools/README.md) | Shared native/MCP tools for the version and pause loop on every agent route. | neyvia |
| [backend.intent_replay](modules/backend.intent_replay/README.md) | Replay recorded multi-round work without a model or invented legacy scores. | neyvia |
| [backend.interface_leftovers](modules/backend.interface_leftovers/README.md) | Interface files of earlier versions in an installed Windows copy. | neyvia |
| [backend.ios_studio](modules/backend.ios_studio/README.md) | npm or npx, which come with Node; said in words when this computer has none, before anything is made. | neyvia |
| [backend.jbheaven_prompt_review](modules/backend.jbheaven_prompt_review/README.md) | Local, read-only structure review for prompt drafts in the JBHEAVEN workshop. | neyvia |
| [backend.jbheaven_tools](modules/backend.jbheaven_tools/README.md) | Callable adapters for the existing JBHEAVEN libraries and improvement runner. | neyvia |
| [backend.judgment_evidence](modules/backend.judgment_evidence/README.md) | Judgment kinds and evidence binding. | neyvia |
| [backend.keep_replies_contracts](modules/backend.keep_replies_contracts/README.md) | Contracts: a reply the model already gave is never lost (plans/41/keep-replies.md). | neyvia |
| [backend.kept_databases](modules/backend.kept_databases/README.md) | SQLite connections the running service keeps open between uses. | neyvia |
| [backend.kept_files](modules/backend.kept_files/README.md) | What stood in the way when a tool writes where an agent told it to. | neyvia |
| [backend.kernel_helpers](modules/backend.kernel_helpers/README.md) | Functions preloaded into Neyvia's Python kernel (see kernel_repl.py). | neyvia |
| [backend.kernel_repl](modules/backend.kernel_repl/README.md) | Neyvia's persistent Python kernel process (after Prime Agent's REPL; no Jupyter). | tools-depth |
| [backend.landing_clips](modules/backend.landing_clips/README.md) | Demo clips recorded when a feature lands (plan 40 idea 57). | mission-timeline |
| [backend.launch_card](modules/backend.launch_card/README.md) | The start card: an agent proposes the sessions in its chat, the person adjusts them and starts them with one click. | proofs |
| [backend.launch_recommendation](modules/backend.launch_recommendation/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.laya_app_service](modules/backend.laya_app_service/README.md) | The LAYA service Neyvia starts: the small CPU model, and the larger transformer when one is configured. | neyvia |
| [backend.laya_audio_review](modules/backend.laya_audio_review/README.md) | Local Earshot evidence for LAYA video review, in an isolated process. | neyvia |
| [backend.laya_checkpoint](modules/backend.laya_checkpoint/README.md) | Read the frozen CPU checkpoint's complete, hash-bound file closure. | neyvia |
| [backend.laya_client.__init__](modules/backend.laya_client.__init__/README.md) | Shipped T15-r2 advisory client; model/runtime remain service-owned. | neyvia |
| [backend.laya_client.browser_client](modules/backend.laya_client.browser_client/README.md) | Small adapter for the merged T20 two-argument advisory provider hook. | neyvia |
| [backend.laya_client.calibration](modules/backend.laya_client.calibration/README.md) | Identity-bound browser confidence calibration; never changes model choices. | neyvia |
| [backend.laya_client.contracts](modules/backend.laya_client.contracts/README.md) | Versioned typed decisions and an injectable T20 hook; no app dependencies. | neyvia |
| [backend.laya_client.fast_cpu](modules/backend.laya_client.fast_cpu/README.md) | The small LAYA model inside this process, for tools that do not go through the service. | neyvia |
| [backend.laya_components](modules/backend.laya_components/README.md) | Component patterns with their sources, one example page, and a review of code or measurements the caller supplies. | neyvia |
| [backend.laya_craft](modules/backend.laya_craft/README.md) | LAYA judges what the Craft apps make: one Scene v1 domain per output type. | cadcraft |
| [backend.laya_curriculum](modules/backend.laya_curriculum/README.md) | Word search over the manuals and the component notes, and the words by which LAYA compares saved lessons. | neyvia |
| [backend.laya_drive](modules/backend.laya_drive/README.md) | Shared System-1 driver. Perception, grants and effects stay with surface adapters. | efficiency |
| [backend.laya_glance](modules/backend.laya_glance/README.md) | UI adapter for the shared Scene core. | laya-glance |
| [backend.laya_glance_contracts](modules/backend.laya_glance_contracts/README.md) | Run LAYAG live scene contracts in an owned headless browser; no test framework. | neyvia |
| [backend.laya_glance_eyes](modules/backend.laya_glance_eyes/README.md) | Delivered screen checks: painted DOM facts when available, pixels otherwise. | neyvia |
| [backend.laya_glance_gate](modules/backend.laya_glance_gate/README.md) | LAYA glance for the P22 release gate: changed web sources -> rendered states -> verdict rows. | neyvia |
| [backend.laya_glance_image](modules/backend.laya_glance_image/README.md) | Pixel transcriber for the UI adapter: one screenshot -> Scene v1 nodes. | laya-glance |
| [backend.laya_glance_ocr](modules/backend.laya_glance_ocr/README.md) | The text readers that come with macOS and Windows, for a computer with no other reader. | neyvia |
| [backend.laya_glance_proof](modules/backend.laya_glance_proof/README.md) | Before/after proof for three real bugs, from pixels alone: a page that stayed | laya-glance |
| [backend.laya_glance_words](modules/backend.laya_glance_words/README.md) | Does the screenshot show the words of its page: all of them, and no others? | neyvia |
| [backend.laya_hooks](modules/backend.laya_hooks/README.md) | Small, self-contained hooks that put LAYA's learned decisions in front of the big model. | neyvia |
| [backend.laya_host](modules/backend.laya_host/README.md) | The Neyvia backend owns the LAYA service: start it hidden, watch it, restart it, stop it with the backend. | neyvia |
| [backend.laya_instant](modules/backend.laya_instant/README.md) | Local episodic learning: lessons take effect at once, with frozen encoders and no training. | suggest |
| [backend.laya_instant_ingest](modules/backend.laya_instant_ingest/README.md) | Provenance-preserving local vote/experience ingestion, outside the query path. | neyvia |
| [backend.laya_ledger](modules/backend.laya_ledger/README.md) | Receipts for every routine decision LAYA answered or handed up, plus computer-use activity. | efficiency |
| [backend.laya_models](modules/backend.laya_models/README.md) | Where LAYA's small model is on this computer, and which models Neyvia has measured. | neyvia |
| [backend.laya_outcomes](modules/backend.laya_outcomes/README.md) | Durable app outcome queue: posting is outside the user action's critical path. | neyvia |
| [backend.laya_selfcheck](modules/backend.laya_selfcheck/README.md) | Deterministic observations of LAYA's gate, receipts, hosting and UI models, for the efficiency manual's contracts. | neyvia |
| [backend.laya_service](modules/backend.laya_service/README.md) | Typed advisory LAYA attachment; unavailable service never gains authority. | nightshift-loop |
| [backend.laya_ui_fix](modules/backend.laya_ui_fix/README.md) | UI fix actions for the shared Scene core (plan 23: "CSS/token patches"). | neyvia |
| [backend.laya_video](modules/backend.laya_video/README.md) | LAYA video adapter on the shared Scene core (plan 28). | laya-glance |
| [backend.laya_video_audio](modules/backend.laya_video_audio/README.md) | Audio for the LAYA video loop: a deterministic beat-grid bed and exact measurements. | neyvia |
| [backend.laya_video_edit](modules/backend.laya_video_edit/README.md) | LAYA pre-render check of a HyperFrames video project (domain ``video-edit``). | neyvia |
| [backend.laya_vision](modules/backend.laya_vision/README.md) | Evolving vision (plan 24): the model look, look memory, and lens authoring. | laya-glance |
| [backend.laya_vision_render](modules/backend.laya_vision_render/README.md) | The same evolving-vision mechanism on 3D renders (plan 24 -> plans 23/26). | neyvia |
| [backend.learn_after_run](modules/backend.learn_after_run/README.md) | Finished-turn entry for quote-backed, same-provider capture, away from replies. | neyvia |
| [backend.learned_rules](modules/backend.learned_rules/README.md) | Learned rules: Neyvia gets better by being used (plan 41, ideas 27, 35, 47). | neyvia |
| [backend.learning_results](modules/backend.learning_results/README.md) | Small shared decision/outcome record for the existing learning loops. | neyvia |
| [backend.legacy_asset_treasury](modules/backend.legacy_asset_treasury/README.md) | Bounded, privacy-preserving recovery of value from prior Neyvia work. | neyvia |
| [backend.lesson_evolver](modules/backend.lesson_evolver/README.md) | Feedback lessons with frozen paired replays and reversible workspace versions. | neyvia |
| [backend.lesson_preference](modules/backend.lesson_preference/README.md) | Small, frozen personalized ranker; anonymous features, supervised preferences. | neyvia |
| [backend.lesson_replay](modules/backend.lesson_replay/README.md) | Bounded real task replay: model writes files; host owns executable measurements. | neyvia |
| [backend.lesson_rubric](modules/backend.lesson_rubric/README.md) | Paul's explicit output rubric, observed before any preference weighting. | neyvia |
| [backend.live_app](modules/backend.live_app/README.md) | Live view of an app window on the hidden agent desktop: its own picture up to 60 a second, the owner's input back. | neyvia |
| [backend.live_browser](modules/backend.live_browser/README.md) | Live view of an agent's Obscura tab: the owner watches the page at the engine's frame rate and steers it himself. | neyvia |
| [backend.live_change_guard](modules/backend.live_change_guard/README.md) | Hash-bound preflight for worktree-to-live promotions. Never writes live state. | neyvia |
| [backend.live_view](modules/backend.live_view/README.md) | Live view: the owner watches and steers something that runs hidden on the agent desktop, at 60 frames a second. | neyvia-core |
| [backend.living_applications](modules/backend.living_applications/README.md) | Durable registry objects for applications and supervised autonomy. | neyvia |
| [backend.local_app_install](modules/backend.local_app_install/README.md) | Reversible per-user installation of an App Factory Windows executable. | neyvia |
| [backend.local_browser_authority](modules/backend.local_browser_authority/README.md) | Owner-configured local control origins shared by MCP and extension workers. | neyvia |
| [backend.local_caller](modules/backend.local_caller/README.md) | Who is really at the other end of a request to this PC's service. | nightshift |
| [backend.local_models](modules/backend.local_models/README.md) | Models served on this computer (oMLX, Ollama, LM Studio, llama.cpp or mlx_lm.server) for Neyvia's own chats. | neyvia |
| [backend.local_network_policy](modules/backend.local_network_policy/README.md) | Application egress boundary. Loopback services remain usable; children fail closed. | neyvia |
| [backend.local_pages](modules/backend.local_pages/README.md) | Which of the local addresses a chat mentioned still show a page. | neyvia |
| [backend.local_provisioning](modules/backend.local_provisioning/README.md) | Provision ignored interpreter-local bytecode at the normal entry points. | neyvia |
| [backend.local_tool_calls](modules/backend.local_tool_calls/README.md) | Tool-call repair for local models (Ollama, LM Studio, llama.cpp, mlx_lm) on the chat-completions transport. | neyvia |
| [backend.luau_warm](modules/backend.luau_warm/README.md) | Warm luau-lsp: load Roblox's type definitions once, then type-check a Rojo project's Luau in about a second. | neyvia |
| [backend.mac_open_files](modules/backend.mac_open_files/README.md) | Which programs of this account hold which files on a Mac, asked of macOS itself (libproc). | neyvia |
| [backend.main_chat](modules/backend.main_chat/README.md) | The main chat: one native Neyvia chat that never ends and knows what every other chat did (UniiChat-style). | neyvia-core |
| [backend.managed_environment](modules/backend.managed_environment/README.md) | Build, repair and fill Neyvia's private Python environment, one set-up at a time. | neyvia |
| [backend.managed_local_service](modules/backend.managed_local_service/README.md) | Hash-pinned demand-start lifecycle for local model and tool services. | neyvia |
| [backend.managed_node_runtime](modules/backend.managed_node_runtime/README.md) | Resolve a compatible per-user Node.js runtime for optional Neyvia CLIs. | neyvia |
| [backend.manual_check_proof](modules/backend.manual_check_proof/README.md) | Prove a manual's own authored checks against real tool results. | neyvia |
| [backend.manual_compiler](modules/backend.manual_compiler/README.md) | Evidence-derived procedure plans; execution stays in the grounded manual runner. | neyvia |
| [backend.manual_contracts](modules/backend.manual_contracts/README.md) | One strict notation for manuals; no eval, import paths or untyped procedure calls. | neyvia |
| [backend.manual_first](modules/backend.manual_first/README.md) | Small model-facing core; full catalogs remain behind discovery. | neyvia |
| [backend.manual_laya_judge](modules/backend.manual_laya_judge/README.md) | LAYA answers a CL manual judge declared ``kind: "laya"``; the owner decides whenever LAYA abstains. | neyvia |
| [backend.manual_recovery](modules/backend.manual_recovery/README.md) | Nogoods bound to durable failures and typed, explicitly selected recovery recipes. | neyvia |
| [backend.manual_state](modules/backend.manual_state/README.md) | Durable observation handles, bounded projections and JSON Patch deltas. | neyvia |
| [backend.manual_versions](modules/backend.manual_versions/README.md) | Scoped manual revisions: quarantined JSON patches, explicit promotion and lineage. | search-and-ocr |
| [backend.marketplace_catalog](modules/backend.marketplace_catalog/README.md) | Reviewed store metadata. Reading the catalog never executes or downloads app code. | neyvia |
| [backend.marketplace_host_adapters](modules/backend.marketplace_host_adapters/README.md) | Explicit host integration for reviewed static apps, without editing their snapshots. | neyvia |
| [backend.marketplace_toolchain](modules/backend.marketplace_toolchain/README.md) | Auditable update discovery for the portable marketplace security toolchain. | neyvia |
| [backend.mcp_broker](modules/backend.mcp_broker/README.md) | Outbound MCP broker MVP: discover → describe → call with auth + approval receipts. | neyvia |
| [backend.mcp_http_transport](modules/backend.mcp_http_transport/README.md) | MCP Streamable HTTP client using the standard library (JSON and SSE). | neyvia |
| [backend.mcp_own_servers](modules/backend.mcp_own_servers/README.md) | The person's own list of tool servers (MCP): one file in Neyvia's own folder, used in every chat. | neyvia |
| [backend.mcp_protocol](modules/backend.mcp_protocol/README.md) | Shared MCP catalog pagination and incoming notification dispatch. | neyvia |
| [backend.media_review](modules/backend.media_review/README.md) | Media review watcher: review every render and cut as it lands, and raise an alert people and agents can see. | media-review |
| [backend.meditation](modules/backend.meditation/README.md) | Sealed rooms: many genuinely different answers to one task, for the main agent to analyse. | meditation |
| [backend.meditation_tools](modules/backend.meditation_tools/README.md) | Agent tools for sealed rooms (meditation.py): start a run, read it, and check its contracts offline. | meditation |
| [backend.memory](modules/backend.memory/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.memory_capture](modules/backend.memory_capture/README.md) | Quote-backed learning from finished turns, away from the reply path. | neyvia |
| [backend.memory_embedding_process](modules/backend.memory_embedding_process/README.md) | Bounded CPU-only embedding child; private text travels only over pipes. | neyvia |
| [backend.memory_facts](modules/backend.memory_facts/README.md) | Verification and freshness for facts in the existing scoped cue repository. | neyvia |
| [backend.memory_intelligence](modules/backend.memory_intelligence/README.md) | Adapters and relevance for existing memories, not another memory store. | neyvia |
| [backend.memory_ladder](modules/backend.memory_ladder/README.md) | Progressive views of existing memories. No second store and no model call. | memory |
| [backend.memory_recall](modules/backend.memory_recall/README.md) | Situation matching, local LAYA advisory selection and exact bounded M data. | craft |
| [backend.memory_scope](modules/backend.memory_scope/README.md) | Canonical repo cue scope, with a one-time import from the owning host's old store. | neyvia |
| [backend.mesh_service](modules/backend.mesh_service/README.md) | Provider-neutral private-mesh control and service-discovery boundary. | neyvia |
| [backend.midturn_contracts](modules/backend.midturn_contracts/README.md) | Contracts: a question sent mid-turn is answered at the next step, and Codex reasoning shows as Codex wrote it. | neyvia |
| [backend.mission_acceptance_harness](modules/backend.mission_acceptance_harness/README.md) | Fast, deterministic acceptance journeys for Neyvia's mission runtime. | neyvia |
| [backend.mission_artifacts](modules/backend.mission_artifacts/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.mission_control](modules/backend.mission_control/README.md) | Retain every selected profile across concurrent read/merge/save callers. | proofs |
| [backend.mission_control_artifact_gates](modules/backend.mission_control_artifact_gates/README.md) | Concrete artifact and planned-scope completion gates. | neyvia |
| [backend.mission_control_detail](modules/backend.mission_control_detail/README.md) | Mission detail, transcript and notification read models. | neyvia |
| [backend.mission_control_harness](modules/backend.mission_control_harness/README.md) | Harness responsibilities for the control room. | neyvia |
| [backend.mission_control_integration](modules/backend.mission_control_integration/README.md) | Integration responsibilities for the control room. | neyvia |
| [backend.mission_control_operator_audit](modules/backend.mission_control_operator_audit/README.md) | Operator audit responsibilities for the control room. | neyvia |
| [backend.mission_control_projections](modules/backend.mission_control_projections/README.md) | Summary and bootstrap projections for the control room. | neyvia |
| [backend.mission_control_release](modules/backend.mission_control_release/README.md) | Release responsibilities for the control room. | neyvia |
| [backend.mission_control_workspace_deletion](modules/backend.mission_control_workspace_deletion/README.md) | Recover scoped workspace deletion after a lost multi-file acknowledgement. | neyvia |
| [backend.mission_phase_inputs](modules/backend.mission_phase_inputs/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.mission_phase_runner](modules/backend.mission_phase_runner/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.mission_receipts](modules/backend.mission_receipts/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.mission_timeline](modules/backend.mission_timeline/README.md) | Mission activity timeline: one five-stage story for any piece of work, built only from durable records. | mission-timeline |
| [backend.mission_watchdog](modules/backend.mission_watchdog/README.md) | Read again and saved with no other command in between; what one changed since the events were read waits for the next look. | neyvia |
| [backend.mod_call_lanes](modules/backend.mod_call_lanes/README.md) | Admission for tool calls that arrive over HTTP (the Claude Code mod route, lanes' ntool.py). | neyvia |
| [backend.model_capacity](modules/backend.model_capacity/README.md) | One reading of "the model is at capacity", shared by every provider path. | nightshift-loop |
| [backend.model_catalog](modules/backend.model_catalog/README.md) | Recheck a changed CLI on the next picker read, without launching idle providers. | neyvia |
| [backend.model_geometry](modules/backend.model_geometry/README.md) | Triangle diagnostics. Counts apply to one primitive, in its rest geometry. | neyvia |
| [backend.model_gltf](modules/backend.model_gltf/README.md) | Bounded local glTF 2.0 buffers and accessors for model perception. | neyvia |
| [backend.model_portfolio](modules/backend.model_portfolio/README.md) | Provider-neutral task lanes for Neyvia model routing. | neyvia |
| [backend.model_router](modules/backend.model_router/README.md) | Which model does which step of a chat turn, in one small table Paul can read and change. | neyvia |
| [backend.model_routing](modules/backend.model_routing/README.md) | Only advertised effort values are sent. A picker value is never adjusted. | neyvia |
| [backend.model_tool_intelligence](modules/backend.model_tool_intelligence/README.md) | Model-facing tool intelligence for N-E-Y-V-I-A. | neyvia |
| [backend.model_toolbelt](modules/backend.model_toolbelt/README.md) | Per-model toolbelts from measured results (20 Nov, Paul: each model gets the tools and tool order that suit it). | toolbelt |
| [backend.model_toolbelt_contracts](modules/backend.model_toolbelt_contracts/README.md) | Contracts for per-model toolbelts (manuals/cl/toolbelt.cl, tool neyvia.toolbelt.check). | neyvia |
| [backend.model_usage](modules/backend.model_usage/README.md) | Usage receipts: context size and cumulative thread spend are different facts. | efficiency |
| [backend.model_view](modules/backend.model_view/README.md) | What a tool result looks like to the model: the facts it needs, not the audit envelope around them. | neyvia |
| [backend.models](modules/backend.models/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.modes](modules/backend.modes/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.module_code](modules/backend.module_code/README.md) | How a mod's own Python is loaded: its main file and the files beside it. | neyvia |
| [backend.module_facts](modules/backend.module_facts/README.md) | What the module map takes from each file, kept so that only changed files are read again. | neyvia |
| [backend.module_map](modules/backend.module_map/README.md) | Generate a navigable module map from source ownership, imports and CL manuals. | proofs |
| [backend.module_marketplace](modules/backend.module_marketplace/README.md) | Verified, non-invasive module lifecycle for the Neyvia marketplace. | neyvia |
| [backend.module_plugins](modules/backend.module_plugins/README.md) | Trusted, repository-local optional modules; one manifest owns each action. | craft |
| [backend.morning_brief](modules/backend.morning_brief/README.md) | The morning brief: what the chats did while Paul was away, as one short read (20 Nov). | morning-brief |
| [backend.morning_brief_contracts](modules/backend.morning_brief_contracts/README.md) | Contracts for the morning brief (manuals/cl/morning-brief.cl, tool neyvia.reports.morning_check). | neyvia |
| [backend.motion_edit](modules/backend.motion_edit/README.md) | Compact headless editor registered on the shared native tool gateway. | neyvia |
| [backend.motion_frames](modules/backend.motion_frames/README.md) | One CPU compositor for requested stills and the delivery stream. | neyvia |
| [backend.motion_review](modules/backend.motion_review/README.md) | Motion review (plan 40 idea 54): record an interaction, see its frame timing, compare two recordings. | neyvia |
| [backend.motion_score](modules/backend.motion_score/README.md) | Frame-addressed motion score. Parse the entire transaction before publishing it. | neyvia |
| [backend.motion_tools](modules/backend.motion_tools/README.md) | Part of motion: Frame-addressed edits, timeline deltas, exact-detail handles and cached CPU previews. | motion |
| [backend.nas_bridge](modules/backend.nas_bridge/README.md) | Whether this message, found under the name another computer shares with this one, says that it is for the other. | neyvia |
| [backend.nas_transfer](modules/backend.nas_transfer/README.md) | False when ``root`` is only the folder a drive leaves behind: files put there would stay on this computer. | neyvia |
| [backend.native_access](modules/backend.native_access/README.md) | Server-side permission modes for Neyvia Native chat access. | forge |
| [backend.native_arguments](modules/backend.native_arguments/README.md) | Normalize unambiguous typed transport values only against declared tool schemas. | neyvia |
| [backend.native_checkpoints](modules/backend.native_checkpoints/README.md) | Content-addressed, workspace-bounded checkpoints for Neyvia Native. | neyvia |
| [backend.native_commands](modules/backend.native_commands/README.md) | Bounded execution and discovery for local native commands. | neyvia |
| [backend.native_context_recovery](modules/backend.native_context_recovery/README.md) | Finite retries at the native provider boundary; completed tools are never retried. | neyvia |
| [backend.native_device_commands](modules/backend.native_device_commands/README.md) | Receipt-bound, human-authorized command queue for paired Neyvia devices. | neyvia |
| [backend.native_device_operator_authority](modules/backend.native_device_operator_authority/README.md) | Verify-only operator authority for paired-device command approvals. | neyvia |
| [backend.native_device_operator_signing_wire](modules/backend.native_device_operator_signing_wire/README.md) | Opaque signing-wire package for paired-device operator approvals. | neyvia |
| [backend.native_event_stream](modules/backend.native_event_stream/README.md) | Append-only, hash-chained event stream for Neyvia Native. | neyvia |
| [backend.native_goals](modules/backend.native_goals/README.md) | Durable goals, milestones, heartbeats, and due-work queries for Neyvia Native. | neyvia |
| [backend.native_hooks](modules/backend.native_hooks/README.md) | Bounded, receipt-producing lifecycle hooks for Neyvia Native. | neyvia |
| [backend.native_learning](modules/backend.native_learning/README.md) | Evidence-bound local learning for Neyvia Native. | neyvia |
| [backend.native_pairing](modules/backend.native_pairing/README.md) | Scoped one-time pairing for Neyvia computer, phone, and NAS surfaces. | neyvia |
| [backend.native_proof_audit](modules/backend.native_proof_audit/README.md) | Deterministic final-workspace proof auditing for Neyvia Native. | proofs |
| [backend.native_resource_profiles](modules/backend.native_resource_profiles/README.md) | Resource-aware execution profiles for Neyvia Native. | neyvia |
| [backend.native_spawn_contracts](modules/backend.native_spawn_contracts/README.md) | Durable spawned-agent contracts and receipts for Neyvia Native. | neyvia |
| [backend.native_spawn_evaluator](modules/backend.native_spawn_evaluator/README.md) | Independent contract/evidence evaluation for Neyvia Native child agents. | neyvia |
| [backend.native_tool_worker](modules/backend.native_tool_worker/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.native_tools](modules/backend.native_tools/README.md) | Summarize a text write as line counts plus a bounded unified diff. | adaptive-work |
| [backend.nearby_send](modules/backend.nearby_send/README.md) | LocalSend-compatible nearby transfer with pinned identity and receipts. | neyvia |
| [backend.needs_ladder](modules/backend.needs_ladder/README.md) | Plan 41 L1: the needs step and one ladder. | neyvia |
| [backend.needs_ladder_contracts](modules/backend.needs_ladder_contracts/README.md) | Plan 41 L1 contracts: the needs step and one ladder (manuals/cl/needs-ladder.cl). | neyvia |
| [backend.neyvia_accounts](modules/backend.neyvia_accounts/README.md) | Neyvia accounts: who can sign in to this PC's Neyvia, and where they are signed in. | neyvia |
| [backend.neyvia_agent](modules/backend.neyvia_agent/README.md) | Neyvia's native model loop with progressive tools and durable sessions. | connections |
| [backend.neyvia_agent_cli](modules/backend.neyvia_agent_cli/README.md) | Lightweight command entry point for the Neyvia native harness. | neyvia |
| [backend.neyvia_agent_ingress](modules/backend.neyvia_agent_ingress/README.md) | Authenticated connected-agent tool ingress over the existing host gateway. | neyvia |
| [backend.neyvia_agents_tools](modules/backend.neyvia_agents_tools/README.md) | neyvia.agents.state: the bot side of the agents dashboard, on the same read the UI shows. | agents |
| [backend.neyvia_agentview](modules/backend.neyvia_agentview/README.md) | Agent view: watch and steer agents working on their own surfaces. | agent-view |
| [backend.neyvia_agentview_checks](modules/backend.neyvia_agentview_checks/README.md) | Executable contracts of the agent view, run on a scratch workspace (neyvia.agentview.check). | neyvia |
| [backend.neyvia_analytics](modules/backend.neyvia_analytics/README.md) | Bounded analytics over durable run receipts; no extra model calls or prompts. | neyvia |
| [backend.neyvia_app_sdk](modules/backend.neyvia_app_sdk/README.md) | App SDK transport bindings; generator and running-app checks live in app_sdk. | app-sdk |
| [backend.neyvia_application_contract](modules/backend.neyvia_application_contract/README.md) | N-E-Y-V-I-A application contract — two developer propositions, one core. | coverage-ratchet |
| [backend.neyvia_apply](modules/backend.neyvia_apply/README.md) | Apply update: the editable tree's changes reach the running Neyvia as fast as is safe. | proofs |
| [backend.neyvia_art](modules/backend.neyvia_art/README.md) | Art-direction lenses on any image (rust/art-judge): the parts of taste that have numbers, in a few hundred ms. | art |
| [backend.neyvia_attention](modules/backend.neyvia_attention/README.md) | A bounded actionable inbox from saved owner approvals, tasks and run states. | neyvia-core |
| [backend.neyvia_autopilot](modules/backend.neyvia_autopilot/README.md) | Intent-driven execution using grounded manuals, checks and compiled evidence. | autopilot |
| [backend.neyvia_awareness](modules/backend.neyvia_awareness/README.md) | Awareness: a shared work board (who works on which files), the impact map and the intent checklist. | agents |
| [backend.neyvia_browser](modules/backend.neyvia_browser/README.md) | Shared integrated-browser state and memory-only native runtime capabilities. | browser |
| [backend.neyvia_browser_capture](modules/backend.neyvia_browser_capture/README.md) | Capture contexts in the selected Neyvia runtime, without browser substitution. | neyvia |
| [backend.neyvia_browser_dom](modules/backend.neyvia_browser_dom/README.md) | Bounded DOM locators backed only by Neyvia's native browser receipts. | neyvia |
| [backend.neyvia_cl](modules/backend.neyvia_cl/README.md) | CL descriptors; authenticated HTTP owners use the same host as MCP. | proofs |
| [backend.neyvia_comments](modules/backend.neyvia_comments/README.md) | Workspace comments: immutable events, derived current view and real session delivery. | comments |
| [backend.neyvia_conductor](modules/backend.neyvia_conductor/README.md) | Goal planning and frozen routed DAGs on the existing detached Harness workers. | conductor |
| [backend.neyvia_connections](modules/backend.neyvia_connections/README.md) | One honest list of every way Neyvia can reach a model, with a proven one-click connect. | connections |
| [backend.neyvia_conversations](modules/backend.neyvia_conversations/README.md) | Read the latest durable goal checkpoint without treating model text as state. | neyvia |
| [backend.neyvia_coordinator](modules/backend.neyvia_coordinator/README.md) | Bridges durable tasks to background cluster jobs without model polling. | neyvia |
| [backend.neyvia_cua](modules/backend.neyvia_cua/README.md) | PC-owned MIT Cua Driver sessions, background preview, receipts and takeover. | computer-use |
| [backend.neyvia_cua_mcp](modules/backend.neyvia_cua_mcp/README.md) | MCP agent adapter to the PC-owned Cua session, approvals and shared preview log. | neyvia |
| [backend.neyvia_design_taste](modules/backend.neyvia_design_taste/README.md) | Art direction tools from tasteskill v2 (Leonxlnx, MIT; vendored in third_party/taste_skill, see NOTICE.md). | art-direction |
| [backend.neyvia_desktop_update](modules/backend.neyvia_desktop_update/README.md) | Stage a local desktop build. Finishing it belongs to the desktop, never the service. | neyvia |
| [backend.neyvia_devices](modules/backend.neyvia_devices/README.md) | Owner-approved, scoped PC file access over the tailnet. | cross-pc |
| [backend.neyvia_dflash](modules/backend.neyvia_dflash/README.md) | Offline DFlash-2 for the private Mac build. Only Q6 and the signed local kit. | neyvia |
| [backend.neyvia_dictation](modules/backend.neyvia_dictation/README.md) | Dictation: speech to prompt text with the local Phonon-2 engine, shared with the dictation service. | dictation |
| [backend.neyvia_dictation_providers](modules/backend.neyvia_dictation_providers/README.md) | Dictation providers: where the speech is turned into words while Paul talks. | neyvia |
| [backend.neyvia_documents](modules/backend.neyvia_documents/README.md) | Workspace tools for Paul's study documents (manuals/cl/documents.cl). | documents |
| [backend.neyvia_drafts](modules/backend.neyvia_drafts/README.md) | Independent text replies for an explicit /parallel request on the private Mac. | neyvia |
| [backend.neyvia_ecosystem](modules/backend.neyvia_ecosystem/README.md) | Neyvia ecosystem integration hooks (durable, honest). | neyvia |
| [backend.neyvia_efficiency](modules/backend.neyvia_efficiency/README.md) | Native, source-checked extraction and inspection of the efficiency cascade. | efficiency |
| [backend.neyvia_evolver](modules/backend.neyvia_evolver/README.md) | Workspace-scoped observation boundary for the frozen Evolver engine. | hill-climb |
| [backend.neyvia_extension_worker](modules/backend.neyvia_extension_worker/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.neyvia_files_tools](modules/backend.neyvia_files_tools/README.md) | Files app: a file explorer over Home, the workspace and project folders. | files |
| [backend.neyvia_forge](modules/backend.neyvia_forge/README.md) | Forge transport bindings: make and test any kind of project (game, mod, decompile, site, app ...) from a chat. | forge |
| [backend.neyvia_game_art](modules/backend.neyvia_game_art/README.md) | Game art tools: one end-to-end tool per 2D job (pixel art, sprite sheets, character animation, cut-outs, scan cleanup). | game-art |
| [backend.neyvia_game_mods](modules/backend.neyvia_game_mods/README.md) | Workspace-only mod inventories and portable packages; never install into a game. | game-dev |
| [backend.neyvia_gamedev](modules/backend.neyvia_gamedev/README.md) | Project-scoped live editor bridges and durable, affinity-bound receipts. | game-dev |
| [backend.neyvia_gateway](modules/backend.neyvia_gateway/README.md) | Compact native gateway shared by agent and CL transports. | tools-depth |
| [backend.neyvia_helpers](modules/backend.neyvia_helpers/README.md) | Helpers: the one way an agent in Neyvia has another agent do part of its work (neyvia.helper.start). | agents |
| [backend.neyvia_image_adjust](modules/backend.neyvia_image_adjust/README.md) | Explicit CPU pixel adjustments shared by Image Studio tools. | image-studio |
| [backend.neyvia_image_approval](modules/backend.neyvia_image_approval/README.md) | Request approval before an image effect enters the durable mutation ledger. | neyvia |
| [backend.neyvia_image_gameart](modules/backend.neyvia_image_gameart/README.md) | Image Studio game-art post-processing: pixel art, kit slicing, atlas packing, atlas pages, recolours, layout previews | neyvia |
| [backend.neyvia_image_generate](modules/backend.neyvia_image_generate/README.md) | Image generation through the Codex CLI's own built-in image tool. | image-studio |
| [backend.neyvia_image_layout](modules/backend.neyvia_image_layout/README.md) | Reference renderer for JSON UI layouts (layout format v1.1), used by image.layout_preview. | neyvia |
| [backend.neyvia_image_studio](modules/backend.neyvia_image_studio/README.md) | Image Studio, the working half: provider edits, inpainting, variations, upscaling, | image-studio |
| [backend.neyvia_image_tools](modules/backend.neyvia_image_tools/README.md) | Image Studio state and real pixel edits; generation reuses the existing provider. | image-studio |
| [backend.neyvia_image_verification](modules/backend.neyvia_image_verification/README.md) | Observe actual Image Studio postconditions without claiming rendered UI proof. | neyvia |
| [backend.neyvia_impact](modules/backend.neyvia_impact/README.md) | Impact map: given changed files, list what they connect to, and what is broken in the wiring today. | awareness |
| [backend.neyvia_inception](modules/backend.neyvia_inception/README.md) | Source-bound Inception coverage and release decisions; never invent journeys. | inception |
| [backend.neyvia_intent_plan](modules/backend.neyvia_intent_plan/README.md) | Model-authored intent plans; validation and publication make no provider call. | connections |
| [backend.neyvia_jbheaven](modules/backend.neyvia_jbheaven/README.md) | Shared, manual JBHEAVEN transform graphs for Neyvia chats and its workshop. | jbheaven |
| [backend.neyvia_lab_board](modules/backend.neyvia_lab_board/README.md) | Read existing frozen improvement receipts; Pareto sets never imply promotion. | hill-climb |
| [backend.neyvia_language](modules/backend.neyvia_language/README.md) | No-slop language checks for UI strings and reports (plan 20, C5). | language |
| [backend.neyvia_laya_capabilities](modules/backend.neyvia_laya_capabilities/README.md) | Agent/App Factory/taste-loop access to bounded LAYA capabilities. | design |
| [backend.neyvia_manuals](modules/backend.neyvia_manuals/README.md) | Grounded data manuals: compact views, typed execution and quarantined discoveries. | C7e-artifact-manual |
| [backend.neyvia_mcp](modules/backend.neyvia_mcp/README.md) | neyvia.notes.* and neyvia.files.* rows (name without the neyvia. prefix). | neyvia |
| [backend.neyvia_mcp_bootstrap](modules/backend.neyvia_mcp_bootstrap/README.md) | Pin stdio imports to this checkout, even with a shared/linked Python environment. | neyvia |
| [backend.neyvia_mcp_stdio](modules/backend.neyvia_mcp_stdio/README.md) | Compact stdio MCP transport for model-facing N-E-Y-V-I-A tools. | agents |
| [backend.neyvia_memory_tools](modules/backend.neyvia_memory_tools/README.md) | Authenticated Memory UI commands and the same scope-bound agent tools. | memory |
| [backend.neyvia_metal](modules/backend.neyvia_metal/README.md) | Private Mac edition. One on-demand Metal process shared by native Neyvia chats. | neyvia |
| [backend.neyvia_metal_images](modules/backend.neyvia_metal_images/README.md) | Private Mac image evidence. Only host-supplied pixels go to the local engine. | neyvia |
| [backend.neyvia_mission_plan](modules/backend.neyvia_mission_plan/README.md) | Compile a sectioned Markdown plan into dormant, independently routed tasks. | neyvia |
| [backend.neyvia_missions](modules/backend.neyvia_missions/README.md) | Mission metadata and branch supervision over the existing Night Shift engine. | connections |
| [backend.neyvia_mobile_preview_helper](modules/backend.neyvia_mobile_preview_helper/README.md) | Neyvia Mobile Studio phone helper. | neyvia |
| [backend.neyvia_mobile_studio](modules/backend.neyvia_mobile_studio/README.md) | Mobile Studio (Studio suite): a phone preview beside the chat, iPhone builds | manage |
| [backend.neyvia_modules](modules/backend.neyvia_modules/README.md) | Read-only repository module ownership and contract discovery. | modules |
| [backend.neyvia_native_rpc](modules/backend.neyvia_native_rpc/README.md) | Strict line-delimited JSON-RPC control surface for Neyvia Native. | neyvia |
| [backend.neyvia_nightshift](modules/backend.neyvia_nightshift/README.md) | User, bot and desktop access to the existing durable Night Shift engine. | efficiency |
| [backend.neyvia_notes_tools](modules/backend.neyvia_notes_tools/README.md) | Notes app: a folder of Markdown notes (default ~/Neyvia Notes) shared by Paul and models. | notes |
| [backend.neyvia_notify](modules/backend.neyvia_notify/README.md) | Durable attention raised at state transitions, with event-driven waits and delivery. | proofs |
| [backend.neyvia_onboarding](modules/backend.neyvia_onboarding/README.md) | First run: base pack download, runtime detection, interests and the tour. | local-rendering |
| [backend.neyvia_outputs](modules/backend.neyvia_outputs/README.md) | Published outputs share the workspace bus, durable identity and guarded previews. | craft |
| [backend.neyvia_owner_digest](modules/backend.neyvia_owner_digest/README.md) | Optional two-hour summaries of fresh, committed attention events. | neyvia |
| [backend.neyvia_panes](modules/backend.neyvia_panes/README.md) | The new shell's file, artifact and terminal panes (``pane.show``). | neyvia |
| [backend.neyvia_parallel](modules/backend.neyvia_parallel/README.md) | Parallel branches, one durable run with connected sessions and ordered Git merges. | parallel |
| [backend.neyvia_parallel_codex](modules/backend.neyvia_parallel_codex/README.md) | Scoped Codex dynamic tools, backed by the same native owner as Claude's mod. | neyvia |
| [backend.neyvia_parallel_git](modules/backend.neyvia_parallel_git/README.md) | Git effects for Parallel; all removal is confined to this run's worktree root. | neyvia |
| [backend.neyvia_pdf_api](modules/backend.neyvia_pdf_api/README.md) | Authenticated, workspace-scoped PDF file transport (including PDF.js range reads). | pdf |
| [backend.neyvia_pdf_tools](modules/backend.neyvia_pdf_tools/README.md) | The PDF bot side sends A2's typed actions and observes the same app state. | neyvia |
| [backend.neyvia_perception](modules/backend.neyvia_perception/README.md) | One model-language observation contract across layers, reusing T5 handles. | local-browser-sdk |
| [backend.neyvia_prompt_dictation](modules/backend.neyvia_prompt_dictation/README.md) | Prompt-only text policy shared by HTTP, desktop and model dictation callers. | neyvia |
| [backend.neyvia_rea](modules/backend.neyvia_rea/README.md) | neyvia.rea.*: reverse-engineering tools adapted from morluto/rea (MIT) for Neyvia's harness. | decompile |
| [backend.neyvia_redteam](modules/backend.neyvia_redteam/README.md) | Automatic, outcome-driven red teaming through the running Neyvia broker. | redteam |
| [backend.neyvia_remote](modules/backend.neyvia_remote/README.md) | Live, owner-consented remote windows on T16's background preview service. | neyvia-core |
| [backend.neyvia_remote_frames](modules/backend.neyvia_remote_frames/README.md) | Memory-only PNG frames for the desktop bridge's JSON transport. | neyvia |
| [backend.neyvia_run_watches](modules/backend.neyvia_run_watches/README.md) | One-shot run watches using the existing scheduler and broker state events. | neyvia-core |
| [backend.neyvia_runtime](modules/backend.neyvia_runtime/README.md) | Observed runtime matrix and owner-selected routing limits; no provider fallback. | neyvia |
| [backend.neyvia_runtime_invocation](modules/backend.neyvia_runtime_invocation/README.md) | Durable N-E-Y-V-I-A external runtime invocation registry. | neyvia |
| [backend.neyvia_scroll](modules/backend.neyvia_scroll/README.md) | One workspace store for the Scroll Study generator, UI and model tools. | neyvia-core |
| [backend.neyvia_session_clustering](modules/backend.neyvia_session_clustering/README.md) | Local title/project clustering with reviewable, reversible moves and no model calls. | neyvia |
| [backend.neyvia_settings](modules/backend.neyvia_settings/README.md) | Canonical owner preferences on the existing durable UI bus. | neyvia |
| [backend.neyvia_sidebar](modules/backend.neyvia_sidebar/README.md) | Sidebar observation and durable preview/confirm/undo on the existing UI bus. | agents |
| [backend.neyvia_sidebar_cleanup](modules/backend.neyvia_sidebar_cleanup/README.md) | One backend policy and archive guard shared by people, tools and maintenance. | sidebar |
| [backend.neyvia_sidebar_projection](modules/backend.neyvia_sidebar_projection/README.md) | Transcript-backed sidebar observations; never infer work from titles or folders. | sidebar |
| [backend.neyvia_sidebar_semantics](modules/backend.neyvia_sidebar_semantics/README.md) | Local CPU sentence embeddings with explicit availability and bounded caches. | neyvia |
| [backend.neyvia_splash_protocol](modules/backend.neyvia_splash_protocol/README.md) | Reject incomplete Splash chat completions before the SDK can finish a tool call. | neyvia |
| [backend.neyvia_splash_worker](modules/backend.neyvia_splash_worker/README.md) | DFlash-2 worker under the same Mac Q6 lease, model and SDK transport. | neyvia |
| [backend.neyvia_stage_scheduler](modules/backend.neyvia_stage_scheduler/README.md) | Execute compiled NEYVIA/1 stages with best-checkpoint rollback receipts. | neyvia |
| [backend.neyvia_storage_tools](modules/backend.neyvia_storage_tools/README.md) | neyvia_storage_tools.py - shared read-only storage map for cleanup decisions. | neyvia-reference |
| [backend.neyvia_suggest](modules/backend.neyvia_suggest/README.md) | Suggestions: concrete follow-up tasks an agent proposes, kept for the person and for Night Shift. | suggest |
| [backend.neyvia_texture](modules/backend.neyvia_texture/README.md) | Texture tools: seamless 4K PBR materials drawn by code and aged by their own weather (rust/texture-forge). | texture |
| [backend.neyvia_time_tools](modules/backend.neyvia_time_tools/README.md) | Precise clocks and durable elapsed timers; timers never cancel agent work. | neyvia |
| [backend.neyvia_ui_api](modules/backend.neyvia_ui_api/README.md) | HTTP boundary for the UI bus, workspace tools, app registry and Night Shift. | neyvia-core |
| [backend.neyvia_ui_client](modules/backend.neyvia_ui_client/README.md) | Loopback bridge for native agent workers; no provider credentials are copied. | workflows |
| [backend.neyvia_unity](modules/backend.neyvia_unity/README.md) | Unity, end to end: one call changes a real Unity project, plays it and shows the result. | game-dev |
| [backend.neyvia_update_source](modules/backend.neyvia_update_source/README.md) | Resolve the editable checkout without mistaking an installed bundle for one. | neyvia |
| [backend.neyvia_updates](modules/backend.neyvia_updates/README.md) | Owner-only source releases; durable detached jobs survive the service swap. | neyvia |
| [backend.neyvia_version](modules/backend.neyvia_version/README.md) | Neyvia's version, read from one place by everything that shows, sends or compares it. | neyvia |
| [backend.neyvia_vfx](modules/backend.neyvia_vfx/README.md) | VFX tools: anime spell and ability flipbooks drawn by code (rust/vfx-forge), no model calls and no uploads. | vfx |
| [backend.neyvia_video](modules/backend.neyvia_video/README.md) | neyvia.video.* native tools: agent-usable HyperFrames editing, LAYA video judgement and the improve loop. | video |
| [backend.neyvia_view_tools](modules/backend.neyvia_view_tools/README.md) | neyvia.view.*: the agent arranges the interface through the same bus the user's layout lives on. | design |
| [backend.neyvia_voice](modules/backend.neyvia_voice/README.md) | Final voice transcripts use the existing workspace bus; never launch a run. | local-app-open |
| [backend.neyvia_workflows](modules/backend.neyvia_workflows/README.md) | Workflows: reusable one-click pipelines a person or agent drafts in plain words, runs with live per-step | craft |
| [backend.neyvia_workspace_tools](modules/backend.neyvia_workspace_tools/README.md) | Model tools for Neyvia's own workspace; changes and commands share one bus. | art-direction |
| [backend.nightshift](modules/backend.nightshift/README.md) | SQLite task board. Completion events, rather than a polling script, release work. | nightshift |
| [backend.nightshift_board](modules/backend.nightshift_board/README.md) | The part of the Night Shift board that is sent at once: every task that is not finished, and the newest finished ones. | neyvia |
| [backend.nightshift_colleagues](modules/backend.nightshift_colleagues/README.md) | Colleagues: Builder, Reviewer, Designer and Tester, called by name, each with its own model, preferences and memory | nightshift-loop |
| [backend.nightshift_contracts](modules/backend.nightshift_contracts/README.md) | CL contracts as Night Shift's completion evidence: a repair counts as done only when the named contracts pass. | nightshift-loop |
| [backend.nightshift_evidence](modules/backend.nightshift_evidence/README.md) | Task-bound completion checks. Transport completion is never work evidence. | craft |
| [backend.nightshift_import](modules/backend.nightshift_import/README.md) | Bring in a list of tasks: Neyvia's own form (``- [ ] K1 · Codex · needs: none · What to do``), or one task on each line. | neyvia |
| [backend.nightshift_initiative](modules/backend.nightshift_initiative/README.md) | Initiative: Night Shift notices failed, stuck or long-waiting work and proposes the next step. It never runs it. | nightshift-loop |
| [backend.nightshift_ledger](modules/backend.nightshift_ledger/README.md) | Persisted night periods and every harness attempt, including failed retries. | nightshift-loop |
| [backend.nightshift_memory](modules/backend.nightshift_memory/README.md) | The morning recap kept in memory, so a later chat recalls what Night Shift did while the owner was away. | nightshift-loop |
| [backend.nightshift_recap](modules/backend.nightshift_recap/README.md) | The morning recap: what happened while the owner was away, built only from saved receipts. | manage |
| [backend.nightshift_recipes](modules/backend.nightshift_recipes/README.md) | Recipes: an orchestration that really succeeded, saved and rerun in one click on another project. | nightshift-loop |
| [backend.nightshift_repair](modules/backend.nightshift_repair/README.md) | Repair tasks: Night Shift workers that fix Neyvia's own source, verified by the manuals' CL contracts. | nightshift-loop |
| [backend.nightshift_resources](modules/backend.nightshift_resources/README.md) | Admission and event-driven limits; cancellation retains the repository lock. | nightshift-loop |
| [backend.nightshift_resume](modules/backend.nightshift_resume/README.md) | Night Shift keeps going through "model is at capacity": the same session is resumed later, never abandoned. | nightshift |
| [backend.nightshift_review](modules/backend.nightshift_review/README.md) | Advisory reading of worker reports. Classification never observes or verifies the outcome. | nightshift-loop |
| [backend.nightshift_summary](modules/backend.nightshift_summary/README.md) | Morning card projection from persisted evidence and measured run receipts. | neyvia |
| [backend.nightshift_usage](modules/backend.nightshift_usage/README.md) | Measured Claude Code use on this PC, for when Claude does not report a plan window (idea 17). | nightshift-loop |
| [backend.notification_questions](modules/backend.notification_questions/README.md) | Reply buttons carry an exact question identity, never an approval or a tool action. | neyvia |
| [backend.notification_rules](modules/backend.notification_rules/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.nov20_families](modules/backend.nov20_families/README.md) | One registration point for the tool families added on 20 Nov, so neyvia_workspace_tools.py names them once. | neyvia |
| [backend.ocr_benchmark](modules/backend.ocr_benchmark/README.md) | Deterministic OCR evaluation and routing primitives. | neyvia |
| [backend.onboarding](modules/backend.onboarding/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.openai_adapter](modules/backend.openai_adapter/README.md) | Mutate payload with route-neutral + provider wire cache fields. | neyvia |
| [backend.openclaw_bridge](modules/backend.openclaw_bridge/README.md) | Start an OpenClaw mission on Windows: choose the agent's model, then hand over the task. | neyvia |
| [backend.opencode_bridge](modules/backend.opencode_bridge/README.md) | One `opencode run`: stream its JSON events as Neyvia events and return what happened. | neyvia |
| [backend.opencode_coach](modules/backend.opencode_coach/README.md) | The coach around OpenCode runs, tuned first for DeepSeek V4.1 Flash. | neyvia |
| [backend.opencode_go_key](modules/backend.opencode_go_key/README.md) | Is the OpenCode Go key still accepted? One free request; the key never leaves code. | neyvia |
| [backend.opencode_go_models](modules/backend.opencode_go_models/README.md) | Use the published Go protocol without substituting the requested model. | neyvia |
| [backend.opencode_page_check](modules/backend.opencode_page_check/README.md) | Look at a web page the way a careful designer would, for agents that cannot (or should not) build their own renderer. | neyvia |
| [backend.operation_adapters](modules/backend.operation_adapters/README.md) | Trusted local postcondition adapters for operations with inspectable state. | tools-depth |
| [backend.options_engine.__init__](modules/backend.options_engine.__init__/README.md) | Measured divergence behind Neyvia's existing better-options workflow. | neyvia |
| [backend.options_engine.archive](modules/backend.options_engine.archive/README.md) | Atomic quality-diversity cells; choices never masquerade as quality scores. | neyvia |
| [backend.options_engine.atlas](modules/backend.options_engine.atlas/README.md) | Idea Atlas: turn a domain into a map, find empty spots next to proven ideas, | neyvia |
| [backend.options_engine.atlas_data.games](modules/backend.options_engine.atlas_data.games/README.md) | Game design lab: existing games | neyvia |
| [backend.options_engine.atlas_data.person](modules/backend.options_engine.atlas_data.person/README.md) | Data in the neyvia.idea-atlas.person.v1 format. | neyvia |
| [backend.options_engine.atlas_data.playables](modules/backend.options_engine.atlas_data.playables/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.options_engine.atlas_open](modules/backend.options_engine.atlas_open/README.md) | Open Idea Atlases: the atlas loop for any question, driven by an agent or a person. | neyvia |
| [backend.options_engine.atlas_proofs](modules/backend.options_engine.atlas_proofs/README.md) | CL proof adapter for the Idea Atlas (manuals/cl/idea-atlas.cl). | neyvia |
| [backend.options_engine.atlas_search](modules/backend.options_engine.atlas_search/README.md) | Search for the Idea Atlas when the semantic encoder is not available, and scouting for what exists. | neyvia |
| [backend.options_engine.calibration.encoder-pairs](modules/backend.options_engine.calibration.encoder-pairs/README.md) | Paraphrase families that calibrate the novelty encoder: texts of one family describe one mechanism in different words. | neyvia |
| [backend.options_engine.core](modules/backend.options_engine.core/README.md) | Forced method divergence, frozen checking and the better-options adapter. | neyvia |
| [backend.options_engine.corpus](modules/backend.options_engine.corpus/README.md) | Bounded local reference mining and an always-requested model cliché set. | neyvia |
| [backend.options_engine.judges.__init__](modules/backend.options_engine.judges.__init__/README.md) | Frozen domain judge interface (shared by the three options-engine pieces). | neyvia |
| [backend.options_engine.judges.architecture](modules/backend.options_engine.judges.architecture/README.md) | Fast deterministic architecture comparison, grounded in existing source. | options-architecture |
| [backend.options_engine.judges.code](modules/backend.options_engine.judges.code/README.md) | Executable function judge; all measurements are local, never release authority. | neyvia |
| [backend.options_engine.judges.design](modules/backend.options_engine.judges.design/README.md) | Frozen embedding design checker: corpus novelty AND written-reference fit. | neyvia |
| [backend.options_engine.judges.design_sims](modules/backend.options_engine.judges.design_sims/README.md) | Three more bot playtests for Idea Atlas game ideas (frozen options-engine judges). | neyvia |
| [backend.options_engine.judges.evidence](modules/backend.options_engine.judges.evidence/README.md) | Evidence judge for open Idea Atlases (frozen options-engine judge ``atlas-evidence``). | neyvia |
| [backend.options_engine.judges.game_sims](modules/backend.options_engine.judges.game_sims/README.md) | Bot playtests for Idea Atlas game candidates (frozen options-engine judges). | neyvia |
| [backend.options_engine.judges.math](modules/backend.options_engine.judges.math/README.md) | Computation-backed math judge; never treats method agreement as a formal proof. | neyvia |
| [backend.options_engine.laya_bridge](modules/backend.options_engine.laya_bridge/README.md) | Measured text encoders, and the way forward a person picked before for the same goal. | neyvia |
| [backend.options_engine.novelty](modules/backend.options_engine.novelty/README.md) | Cosine kNN, labelled duplicate calibration and density-valley gap targets. | neyvia |
| [backend.options_engine.outcomes](modules/backend.options_engine.outcomes/README.md) | Normal-use observations in LAYA's ledger; missing proof remains unknown. | options-architecture |
| [backend.orchestration_control](modules/backend.orchestration_control/README.md) | Cross-process admission and cooperative stopping for durable agent graphs. | neyvia |
| [backend.orchestration_language](modules/backend.orchestration_language/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.orchestration_planner](modules/backend.orchestration_planner/README.md) | Inline planning contracts for the existing ChatWork scheduler, not another executor. | neyvia |
| [backend.outgoing](modules/backend.outgoing/README.md) | How Neyvia's own programs reach the internet: through the proxy this computer has now, trusting the certificates this | neyvia |
| [backend.overseer](modules/backend.overseer/README.md) | The light overseer of a pack: the sessions one chat started with helper.start (a team's members too). | proofs |
| [backend.owner_input_tag](modules/backend.owner_input_tag/README.md) | The owner's input tag: a random number Paul's own input tools (dictation) put in every keystroke they send | neyvia |
| [backend.owner_pause_checkpoint](modules/backend.owner_pause_checkpoint/README.md) | Private bounded owner-Pause checkpoint transport, never successor authority. | neyvia |
| [backend.owner_trust](modules/backend.owner_trust/README.md) | What an agent may do without asking Paul, and what Neyvia learns from his answers (2 Nov). | neyvia |
| [backend.owner_update_text](modules/backend.owner_update_text/README.md) | Extractive owner notices. These describe reports, never certify the work. | neyvia |
| [backend.p2p_cache](modules/backend.p2p_cache/README.md) | Local-first BLAKE3 object cache prepared for an Iroh peer transport. | neyvia |
| [backend.p2p_provider](modules/backend.p2p_provider/README.md) | Supervised, rollback-safe publication of Neyvia CAS objects over Iroh. | neyvia |
| [backend.paddle_ocr_worker](modules/backend.paddle_ocr_worker/README.md) | Isolated PaddleOCR worker used by the bounded Neyvia adapter. | neyvia |
| [backend.page_tickets](modules/backend.page_tickets/README.md) | An address with a ticket: one page or file that Neyvia's desktop window shows by its address. | neyvia |
| [backend.paul_intent_judge](modules/backend.paul_intent_judge/README.md) | Deterministic judge for reading Paul's long messages into intent checklists. | neyvia |
| [backend.paul_manual](modules/backend.paul_manual/README.md) | The owner's personal manual as the host applies it at intent time. | neyvia |
| [backend.pause_step](modules/backend.pause_step/README.md) | Evidence-triggered fresh-role pause; no conversation, timer or objection prediction. | neyvia |
| [backend.pdf_compat](modules/backend.pdf_compat/README.md) | Permissive PDF helpers: pypdf (BSD) reads text and fonts and writes PDFs, pypdfium2 (Apache-2.0/BSD-3, PDFium) renders pages. | neyvia |
| [backend.pdf_document](modules/backend.pdf_document/README.md) | Read real PDF metadata/text with an installed pypdf interpreter, without installs. | neyvia |
| [backend.pdf_document_worker](modules/backend.pdf_document_worker/README.md) | Isolated installed-library reader; stdin and stdout are JSON, never provider data. | neyvia |
| [backend.perception_browser](modules/backend.perception_browser/README.md) | Owned browser sessions: real DOM/accessibility text and guarded actions. | neyvia |
| [backend.perception_eyes](modules/backend.perception_eyes/README.md) | Facts from the delivered viewport. | neyvia |
| [backend.perception_frames](modules/backend.perception_frames/README.md) | Compact, revision-bound semantic perception frames. | neyvia |
| [backend.perception_image](modules/backend.perception_image/README.md) | Compact observations from local OCR and measured pixels (all boxes are xywh). | neyvia |
| [backend.perception_model](modules/backend.perception_model/README.md) | Time-independent glTF scene observations, with asset-local detail handles. | perception |
| [backend.perception_ocr](modules/backend.perception_ocr/README.md) | Use already installed local OCR; never install/download recognizer weights. | neyvia |
| [backend.perception_scene](modules/backend.perception_scene/README.md) | Optional visual facts for the existing perception graph. | laya-glance |
| [backend.perception_surface](modules/backend.perception_surface/README.md) | Compact local observations and actions on an owned HDESK window or an agent-side tab. | perception |
| [backend.perception_video](modules/backend.perception_video/README.md) | Decode one explicitly requested video frame with an already installed FFmpeg. | neyvia |
| [backend.perception_visual](modules/backend.perception_visual/README.md) | Bounded visual transcription through the installed, isolated Codex CLI. | neyvia |
| [backend.perception_watch](modules/backend.perception_watch/README.md) | Bounded hidden-window observations and edge-triggered CL reflexes. | perception |
| [backend.permission_scopes](modules/backend.permission_scopes/README.md) | Editable permission proposals, owner grants and fresh dispatch enforcement. | control-guards |
| [backend.person_windows](modules/backend.person_windows/README.md) | Windows that Neyvia opens for the person: a link, a sign-in, a file picker. | neyvia |
| [backend.persona](modules/backend.persona/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.personalization](modules/backend.personalization/README.md) | Operator-edited workspace preferences for future Neyvia conversations. | neyvia |
| [backend.phone_entry](modules/backend.phone_entry/README.md) | One private phone origin, hosted on an always-on member of the owner's tailnet. | neyvia |
| [backend.phone_entry_discovery](modules/backend.phone_entry_discovery/README.md) | Read-only network discovery, retaining the last verified shared address locally. | cross-pc |
| [backend.phone_entry_download](modules/backend.phone_entry_download/README.md) | Stream an existing file to the signed-in browser through the selected PC. | neyvia |
| [backend.phone_entry_pc](modules/backend.phone_entry_pc/README.md) | A small PC tool surface for the owner's NAS session. Never send PC cookies to a model. | neyvia |
| [backend.phone_entry_requests](modules/backend.phone_entry_requests/README.md) | Private Tailscale request inbox, independent of the owner workspace and its provider accounts. | neyvia |
| [backend.plain_answers](modules/backend.plain_answers/README.md) | When typed or dictated words are a yes, a no, or neither. | neyvia |
| [backend.plain_names](modules/backend.plain_names/README.md) | Short plain names (for files, folders and ids) for a title written in any script. | neyvia |
| [backend.plain_reports](modules/backend.plain_reports/README.md) | Plain reports: one plain summary per turn, unread results like mail, checked / claimed / felt marks, plain words, | neyvia |
| [backend.plain_reports_contracts](modules/backend.plain_reports_contracts/README.md) | Contracts for plain reports (manuals/cl/agents.cl, chapter live-overview, tool neyvia.reports.contracts). | neyvia |
| [backend.plan_words](modules/backend.plan_words/README.md) | One way to say what is left of each plan and what a model costs, wherever a model or a session is chosen. | proofs |
| [backend.planner](modules/backend.planner/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.platform_config](modules/backend.platform_config/README.md) | Where Windows keeps this folder now. OSError when it does not say. | neyvia |
| [backend.play_recent](modules/backend.play_recent/README.md) | The play card's "last run" strip: a few seconds of the most recent run of a chat's build, played back on the card. | neyvia-core |
| [backend.playable_build](modules/backend.playable_build/README.md) | Play this build: a chat's folder says which build its owner can play now, and the side panel plays it. | neyvia-core |
| [backend.port_safety](modules/backend.port_safety/README.md) | Reserve permission to touch a network port without stampeding it. | neyvia |
| [backend.private_conpty](modules/backend.private_conpty/README.md) | Real Windows terminals without AllocConsole or an input-desktop broker. | neyvia |
| [backend.private_pty](modules/backend.private_pty/README.md) | A terminal on a Mac: the program runs on a pseudo-terminal of its own, in a session of its own. | neyvia |
| [backend.process_tree](modules/backend.process_tree/README.md) | Who is whose parent, for every process on the PC, from one OS snapshot. | neyvia |
| [backend.product_catalog](modules/backend.product_catalog/README.md) | Truthful product boundaries for Neyvia tools, apps, and agents. | neyvia |
| [backend.profiles](modules/backend.profiles/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.program_anthropic](modules/backend.program_anthropic/README.md) | Anthropic Messages protocol adapter, including native programmatic calls. | neyvia |
| [backend.program_commands](modules/backend.program_commands/README.md) | What a program with the person's sign-in may use. | neyvia |
| [backend.program_links](modules/backend.program_links/README.md) | Programs that somebody pointed Neyvia at, such as a linked Craft app: Neyvia starts them later, without another question. | neyvia |
| [backend.program_tools](modules/backend.program_tools/README.md) | Provider-independent program calls through the caller's existing gateway. | neyvia |
| [backend.program_worker](modules/backend.program_worker/README.md) | Private, isolated Python-subset worker. Only the parent may dispatch tools. | neyvia |
| [backend.progressive_setup](modules/backend.progressive_setup/README.md) | Plain-language, resumable first-run contract for Neyvia. | neyvia |
| [backend.progressive_tools](modules/backend.progressive_tools/README.md) | Progressive tool discovery: search → describe → call (schemas off by default). | neyvia |
| [backend.project_brief](modules/backend.project_brief/README.md) | Project brief kept current from the chats (plan 41, idea 30). | neyvia |
| [backend.project_commands](modules/backend.project_commands/README.md) | What a project's own files ask Neyvia to run or use, such as a check in .neyvia/checks.json. | neyvia |
| [backend.project_files](modules/backend.project_files/README.md) | Bounded file browsing and export for registered project workspaces. | neyvia |
| [backend.project_preview](modules/backend.project_preview/README.md) | Project preview beside a chat (plan 41 ideas 48, 49, 50, 51, 55, 57). | neyvia |
| [backend.project_preview_bridge](modules/backend.project_preview_bridge/README.md) | Neyvia project preview bridge. | neyvia |
| [backend.project_privacy](modules/backend.project_privacy/README.md) | What Neyvia keeps inside a person's project stays private. | neyvia |
| [backend.project_programs](modules/backend.project_programs/README.md) | The programs a project brings along for an agent: its hooks, tool servers, plugins and helper commands. | neyvia |
| [backend.project_wall](modules/backend.project_wall/README.md) | Compact observed project map stored in the existing private memory scope. | memory |
| [backend.prompt_amplifier](modules/backend.prompt_amplifier/README.md) | Revision-bound rough-prompt preparation before a connected agent turn. | awareness |
| [backend.prompt_contract](modules/backend.prompt_contract/README.md) | Keep authored instructions intact across SDK tool rounds and session replay. | memory |
| [backend.prompt_coverage](modules/backend.prompt_coverage/README.md) | Lossless, script-only prompt checklist and independently checked coverage. | neyvia |
| [backend.prompt_improver](modules/backend.prompt_improver/README.md) | The prompt improver: a rough or dictated message becomes the request an expert in that field would have written. | neyvia |
| [backend.prompt_references](modules/backend.prompt_references/README.md) | Conservative, zero-model antecedent hints for the prompt reading aid. | neyvia |
| [backend.prompts](modules/backend.prompts/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.proof_capsules](modules/backend.proof_capsules/README.md) | Durable, independently verifiable proof capsules and coherent change sets. | neyvia |
| [backend.proof_contracts](modules/backend.proof_contracts/README.md) | Host-side manual contracts. Trusted local code, never eval or manual imports. | neyvia |
| [backend.proof_coverage](modules/backend.proof_coverage/README.md) | Reviewable test -> manual contract -> host check -> real receipt mapping. | neyvia |
| [backend.proof_credential_guard](modules/backend.proof_credential_guard/README.md) | Proof workers refuse saved credentials outside their disposable state. | proofs |
| [backend.proof_digest](modules/backend.proof_digest/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.proof_ports](modules/backend.proof_ports/README.md) | Explicit fixture port selection; sockets are never intercepted or remapped. | neyvia |
| [backend.proof_readiness](modules/backend.proof_readiness/README.md) | The self-check's receipt: starting it, reading it, its plain verdict and its fix button. | proofs |
| [backend.proof_snapshot](modules/backend.proof_snapshot/README.md) | Pinned declarations for long proof campaigns (scripts/verify_c7_edges.py). | neyvia |
| [backend.proof_verifier](modules/backend.proof_verifier/README.md) | Run production manual observers/procedures in a new, confined scratch root. | proofs |
| [backend.proofs_a_app_standard](modules/backend.proofs_a_app_standard/README.md) | Contracts for read-only connected-app observation and scoped persistence. | neyvia |
| [backend.proofs_a_capabilities](modules/backend.proofs_a_capabilities/README.md) | Action contracts for capability planning and recoverable local workflows. | neyvia |
| [backend.proofs_a_capability_evolution](modules/backend.proofs_a_capability_evolution/README.md) | Executable contracts for receipt-bound, inactive capability evolution. | neyvia |
| [backend.proofs_a_capability_tools](modules/backend.proofs_a_capability_tools/README.md) | Contracts for authored argv tools and honest Computer Use replay receipts. | neyvia |
| [backend.proofs_a_cli](modules/backend.proofs_a_cli/README.md) | CLI and durable coordination manual contracts; no external runtime authority. | neyvia |
| [backend.proofs_a_cli_lifecycle](modules/backend.proofs_a_cli_lifecycle/README.md) | Asset import, first-run choices and continuity policy runtime contracts. | neyvia |
| [backend.proofs_a_cli_preferences](modules/backend.proofs_a_cli_preferences/README.md) | Mission CLI contracts and bounded production command procedures. | neyvia |
| [backend.proofs_a_cli_scheduler](modules/backend.proofs_a_cli_scheduler/README.md) | Checks at scheduler transactions and isolated real local worker procedures. | neyvia |
| [backend.proofs_a_control](modules/backend.proofs_a_control/README.md) | Executable operator-control contracts, shared by real actions and startup. | neyvia |
| [backend.proofs_a_factory_browser](modules/backend.proofs_a_factory_browser/README.md) | User journeys through actual generated local apps with owned Obscura. | neyvia |
| [backend.proofs_a_livecontrol](modules/backend.proofs_a_livecontrol/README.md) | Authenticated report truth contracts; DOM evidence stays distinct from APIs. | neyvia |
| [backend.proofs_a_native_sessions](modules/backend.proofs_a_native_sessions/README.md) | Native connected-session action contracts and confined provider journeys. | neyvia |
| [backend.proofs_a_providers](modules/backend.proofs_a_providers/README.md) | Provider contracts and confined protocol observer procedures. | agents |
| [backend.proofs_a_sessions](modules/backend.proofs_a_sessions/README.md) | Connected-session host contracts and confined scratch observer procedures. | agents |
| [backend.proofs_agent_gone](modules/backend.proofs_agent_gone/README.md) | Agent-gone contract (connected_sessions/broker.py _reap_agentless): a turn whose agent process exited never stays running. | neyvia |
| [backend.proofs_apple_outcomes](modules/backend.proofs_apple_outcomes/README.md) | Retained Apple bytes and a fresh authenticated rendered mode journey. | neyvia |
| [backend.proofs_applications_journey](modules/backend.proofs_applications_journey/README.md) | A short, owned Git note journey through Neyvia's native application tools. | neyvia |
| [backend.proofs_apply_update](modules/backend.proofs_apply_update/README.md) | Apply update contracts (neyvia_apply.py): sort the changes, build only what changed, reload in place, wait for | neyvia |
| [backend.proofs_artifact_live](modules/backend.proofs_artifact_live/README.md) | Artifact push contract: an open artifact pane hears a changed file from the PC instead of asking on a timer. | neyvia |
| [backend.proofs_assets](modules/backend.proofs_assets/README.md) | CL proofs for the control UI's drawn assets (config/proofs/assets.json, manual design). | neyvia |
| [backend.proofs_autonomous_policy](modules/backend.proofs_autonomous_policy/README.md) | CL contracts for availability policy; real provider journeys are separate receipts. | neyvia |
| [backend.proofs_awareness](modules/backend.proofs_awareness/README.md) | Work-board and impact-graph manual contracts checked by the local host. | neyvia |
| [backend.proofs_b_adapters](modules/backend.proofs_b_adapters/README.md) | Action contracts and bounded real procedures for the PROOFS-b adapter chapter. | neyvia |
| [backend.proofs_b_desktop](modules/backend.proofs_b_desktop/README.md) | Desktop evidence contracts checked by the same functions used in real actions. | neyvia |
| [backend.proofs_b_engine](modules/backend.proofs_b_engine/README.md) | Always-on action contracts and bounded local proofs for the PROOFS-b engine slice. | neyvia |
| [backend.proofs_b_harness](modules/backend.proofs_b_harness/README.md) | Executable contracts for durable local Harness actions. | neyvia |
| [backend.proofs_better_options](modules/backend.proofs_better_options/README.md) | Disposable acceptance journeys for proposals, choices and transport delivery. | neyvia |
| [backend.proofs_browser_journey](modules/backend.proofs_browser_journey/README.md) | Native Obscura journeys: learned browser site manuals, and the owner's live picture of an agent tab. | neyvia |
| [backend.proofs_browser_scripts](modules/backend.proofs_browser_scripts/README.md) | Bounded outcomes for browser procedure binding and goal admission. | neyvia |
| [backend.proofs_build_cache](modules/backend.proofs_build_cache/README.md) | Pure C7 invalidation cases for the D-only Vite build cache. | neyvia |
| [backend.proofs_c7_edges](modules/backend.proofs_c7_edges/README.md) | c7-edges area: the adversarial campaign's local effect journeys (edge_journeys.run) as one area self-check. | neyvia |
| [backend.proofs_c_control](modules/backend.proofs_c_control/README.md) | Control-room action invariants and local, durable manual self-checks. | neyvia |
| [backend.proofs_c_intent](modules/backend.proofs_c_intent/README.md) | Intent-turn contracts at the existing harness argument boundary, plus the brief card's reading and count. | neyvia |
| [backend.proofs_c_missions](modules/backend.proofs_c_missions/README.md) | Mission contracts enforced by production boundaries and replayed in scratch. | neyvia |
| [backend.proofs_c_mobile](modules/backend.proofs_c_mobile/README.md) | Local authoring and package contracts; never claim a compiler/device journey. | neyvia |
| [backend.proofs_c_models](modules/backend.proofs_c_models/README.md) | Model contracts at production entry points and isolated action self-checks. | neyvia |
| [backend.proofs_c_runtime](modules/backend.proofs_c_runtime/README.md) | Executable runtime contracts; checks use real state, not result schemas. | neyvia |
| [backend.proofs_capability_config_journey](modules/backend.proofs_capability_config_journey/README.md) | Prove that capability catalog configuration changes real discovery and plans. | neyvia |
| [backend.proofs_capacity](modules/backend.proofs_capacity/README.md) | Capacity contracts: "the model is at capacity" never ends a turn (plan 33 §1.1). | neyvia |
| [backend.proofs_change_checks](modules/backend.proofs_change_checks/README.md) | Self-check for "every change checks itself, and updates switch safely" (plan 41, verify2 lane). | neyvia |
| [backend.proofs_chat_checks](modules/backend.proofs_chat_checks/README.md) | The sidebar CL contract: disposable data, production classification and paging. | neyvia |
| [backend.proofs_chat_feel](modules/backend.proofs_chat_feel/README.md) | Chat feel contracts (plan 41, feel2 lane): what a chat shows of an agent's checklist calls and commands. | neyvia |
| [backend.proofs_chat_journey](modules/backend.proofs_chat_journey/README.md) | Connected Chats journeys over disposable saved history and sidebar state. | neyvia |
| [backend.proofs_chat_start](modules/backend.proofs_chat_start/README.md) | Disposable CL journeys for terminal release, owner admission and visible starts. | neyvia |
| [backend.proofs_chat_tools](modules/backend.proofs_chat_tools/README.md) | Contract conn.chat.tools-reachable: every way Neyvia starts an agent chat can call the tools its instructions name. | neyvia |
| [backend.proofs_chat_ux](modules/backend.proofs_chat_ux/README.md) | Chat UX contracts (plan 33 §1): the person's own archive click, and the chat's side cards (15 Oct). | neyvia |
| [backend.proofs_chat_work](modules/backend.proofs_chat_work/README.md) | Executable CL contracts for the ordinary chat's orchestration functions. | neyvia |
| [backend.proofs_chat_work_team](modules/backend.proofs_chat_work_team/README.md) | CL contracts for the plan as a team: worker harnesses, the shared board, the merge desk, lessons, rescope, small requests. | neyvia |
| [backend.proofs_cl_completion](modules/backend.proofs_cl_completion/README.md) | Outcome contracts for CL completion and stale native references. | neyvia |
| [backend.proofs_cl_effect_outcomes](modules/backend.proofs_cl_effect_outcomes/README.md) | Measured CL adaptive-work journey through the real host and durable store. | neyvia |
| [backend.proofs_code_map](modules/backend.proofs_code_map/README.md) | Plan 40 proofs. Each parallel track owns its own function; no test framework. | neyvia |
| [backend.proofs_codex_host](modules/backend.proofs_codex_host/README.md) | Codex host contract (connected_sessions/codex_host.py): a turn's running command survives a service restart. | neyvia |
| [backend.proofs_codex_pages](modules/backend.proofs_codex_pages/README.md) | Codex chat history contracts: every turn's page reads, however long the turn ran. | neyvia |
| [backend.proofs_codex_transcript_journey](modules/backend.proofs_codex_transcript_journey/README.md) | Bounded production-parser journey for Codex thread items and rollout state. | neyvia |
| [backend.proofs_connections](modules/backend.proofs_connections/README.md) | Pure cases for the connections screen's invariants (track CONN): no process, network or credential is touched. | neyvia |
| [backend.proofs_connections_auth](modules/backend.proofs_connections_auth/README.md) | Executable CL evidence for the common sign-in lifecycle; no saved accounts. | neyvia |
| [backend.proofs_context_config_journey](modules/backend.proofs_context_config_journey/README.md) | Outcome contract for route context policy at the Native agent boundary. | neyvia |
| [backend.proofs_continuity_capsule](modules/backend.proofs_continuity_capsule/README.md) | B4 scratch journeys. Real archives, SDK filters, CL host and Codex adapter; | neyvia |
| [backend.proofs_control_guards](modules/backend.proofs_control_guards/README.md) | Focused executable CL contracts for reading freshness and live-change preservation. | neyvia |
| [backend.proofs_craft_apps](modules/backend.proofs_craft_apps/README.md) | Contracts for the ArtCraft Craft apps (craft_apps): installed only from the user's own copy, run headless, | neyvia |
| [backend.proofs_creative_journey](modules/backend.proofs_creative_journey/README.md) | Durable creative brief selection with protected operator corrections. | neyvia |
| [backend.proofs_cross_pc](modules/backend.proofs_cross_pc/README.md) | Cross-PC proofs over two really paired loopback peers (plan 37 B12). | neyvia |
| [backend.proofs_d_host](modules/backend.proofs_d_host/README.md) | PROOFS-d host invariants and disposable local action procedures. | neyvia |
| [backend.proofs_d_native](modules/backend.proofs_d_native/README.md) | Native runtime semantic contracts and confined startup journeys. | neyvia |
| [backend.proofs_d_nearby](modules/backend.proofs_d_nearby/README.md) | Nearby transfer action contracts and bounded real loopback protocol lab. | nearby-send-runtime |
| [backend.proofs_d_neyvia](modules/backend.proofs_d_neyvia/README.md) | Runtime semantic contracts for Neyvia prompt preparation and applications. | neyvia |
| [backend.proofs_d_onboarding](modules/backend.proofs_d_onboarding/README.md) | Onboarding semantic contracts and real disposable staging procedures. | onboarding |
| [backend.proofs_d_runtime](modules/backend.proofs_d_runtime/README.md) | Runtime/provider manual invariants and confined host self-check procedures. | neyvia |
| [backend.proofs_d_runtime_auth](modules/backend.proofs_d_runtime_auth/README.md) | Transaction-local provider circuit and secret-free auth-queue contracts. | neyvia |
| [backend.proofs_d_ui_planning](modules/backend.proofs_d_ui_planning/README.md) | Semantic contracts at planning/UI service boundaries; no rendered-UI claims. | neyvia |
| [backend.proofs_design_coach](modules/backend.proofs_design_coach/README.md) | Contracts for the design coach (src/grant_agent/design_coach.py), the clutter census and journey (ui_census.py), and | neyvia |
| [backend.proofs_design_taste](modules/backend.proofs_design_taste/README.md) | Art-direction contracts checked where the effect happens (src/grant_agent/neyvia_design_taste.py and the chat card model). | neyvia |
| [backend.proofs_dictation](modules/backend.proofs_dictation/README.md) | Executable dictation policy contracts shared by every production entry point. | neyvia |
| [backend.proofs_documents](modules/backend.proofs_documents/README.md) | Fast outcome contracts for study documents (manuals/cl/documents.cl, plan 22). | neyvia |
| [backend.proofs_e_chat](modules/backend.proofs_e_chat/README.md) | Per-action stream claims, independent of display and cursor implementations. | neyvia |
| [backend.proofs_e_host](modules/backend.proofs_e_host/README.md) | Production invariants for owned OS probes and portable host observations. | neyvia |
| [backend.proofs_e_release](modules/backend.proofs_e_release/README.md) | Executable PROOFS-e release, inventory and import-provenance postconditions. | neyvia |
| [backend.proofs_e_sv](modules/backend.proofs_e_sv/README.md) | Production invariants and confined startup checks for PROOFS-e's s-v share. | neyvia |
| [backend.proofs_e_wz](modules/backend.proofs_e_wz/README.md) | Contracts at authentication, background process, repair and source boundaries. | neyvia |
| [backend.proofs_ears_film](modules/backend.proofs_ears_film/README.md) | Executable contracts for film sound next to the ears (grant_agent.ears_film and the film mode of sfx_review). | neyvia |
| [backend.proofs_event_recovery_journey](modules/backend.proofs_event_recovery_journey/README.md) | Bounded durable Native event-log recovery and refusal outcome contract. | neyvia |
| [backend.proofs_fast_contracts](modules/backend.proofs_fast_contracts/README.md) | Fast CL gate outcomes and migrated configuration authority cases. | neyvia |
| [backend.proofs_games_journey](modules/backend.proofs_games_journey/README.md) | Outcome contract for the local game asset export and import boundary. | neyvia |
| [backend.proofs_generator_outcomes](modules/backend.proofs_generator_outcomes/README.md) | Measured, read-only outcomes for Neyvia's three source generators. | neyvia |
| [backend.proofs_harness3](modules/backend.proofs_harness3/README.md) | Self-check for the harness work of wave 42 (ideas 25-27, 32-33, 35, 43, 47 and the gateway fast path). | neyvia |
| [backend.proofs_harness_depth](modules/backend.proofs_harness_depth/README.md) | Contracts for the harness depth audit (plan 36): a proof area's own last verification is observable, and every manual | neyvia |
| [backend.proofs_harness_mods](modules/backend.proofs_harness_mods/README.md) | Executable CL contracts for pack coverage, reversibility and outside sessions. | neyvia |
| [backend.proofs_harness_sources](modules/backend.proofs_harness_sources/README.md) | Catalog/source invariants; live reply proof is a separate product journey. | neyvia |
| [backend.proofs_helpers](modules/backend.proofs_helpers/README.md) | Executable CL contracts for helpers (neyvia_helpers) and outside-session rows (harness_mod_sessions): a helper starts | neyvia |
| [backend.proofs_ideas_execution](modules/backend.proofs_ideas_execution/README.md) | O4 disposable-fixture acceptance; no model calls and no live service. | neyvia |
| [backend.proofs_image_gameart](modules/backend.proofs_image_gameart/README.md) | Prove Image Studio's game-art actions on real generated images against the scripts they replace. | neyvia |
| [backend.proofs_image_studio_journey](modules/backend.proofs_image_studio_journey/README.md) | Exercise real local Image Studio pixel edits and their durable observers. | neyvia |
| [backend.proofs_image_studio_tools](modules/backend.proofs_image_studio_tools/README.md) | Exercise the Image Studio working tools on synthetic pixels: inpainting, hill climbing, asset sets, 3D, jobs. | neyvia |
| [backend.proofs_installed_preflight_journey](modules/backend.proofs_installed_preflight_journey/README.md) | Read-only outcome contract for local installed-program discovery and resolution. | neyvia |
| [backend.proofs_installer_extra](modules/backend.proofs_installer_extra/README.md) | Outcome contract for the real first-run onboarding snapshot projection. | neyvia |
| [backend.proofs_installer_journey](modules/backend.proofs_installer_journey/README.md) | Fast, offline proof of the real onboarding pack staging journey. | neyvia |
| [backend.proofs_intelligent_memory](modules/backend.proofs_intelligent_memory/README.md) | Focused memory-manual CL contracts and read-only historical replay. | neyvia |
| [backend.proofs_judge_local](modules/backend.proofs_judge_local/README.md) | CL proof runner for the judge's local first look (manuals/cl/judge.cl, contracts judge.local.*). | neyvia |
| [backend.proofs_language](modules/backend.proofs_language/README.md) | Contracts for who Neyvia's words are for (manuals/cl/language.cl). | neyvia |
| [backend.proofs_laya_drive](modules/backend.proofs_laya_drive/README.md) | Owning drive contracts on fresh native browser and private desktop effects. | neyvia |
| [backend.proofs_laya_floor](modules/backend.proofs_laya_floor/README.md) | Does the installed small LAYA model still answer as released, and does the check notice when it does not? | neyvia |
| [backend.proofs_learning](modules/backend.proofs_learning/README.md) | Self-check for learning from use (plan 41): contracts learn.* and fix.* in manuals/cl/memory.cl. | neyvia |
| [backend.proofs_local_host_journey](modules/backend.proofs_local_host_journey/README.md) | A scoped local-host journey through Neyvia's native managed-process owner. | neyvia |
| [backend.proofs_local_session_fixture](modules/backend.proofs_local_session_fixture/README.md) | Finite child-process transport for confined owner proof adapters. | neyvia |
| [backend.proofs_main_chat](modules/backend.proofs_main_chat/README.md) | Main-chat contracts: the one chat that never ends and is fed every other chat's runs (main_chat.py). | neyvia |
| [backend.proofs_manage](modules/backend.proofs_manage/README.md) | Contracts for "managing everything is simple" (plan 37): What's running › Switched on lists everything Neyvia keeps on, | neyvia |
| [backend.proofs_manual_checks_orchestration](modules/backend.proofs_manual_checks_orchestration/README.md) | Contracts for the orchestration manuals' own checks (agents, autopilot, conductor, agent-view, transparency). | neyvia |
| [backend.proofs_manual_checks_parallel](modules/backend.proofs_manual_checks_parallel/README.md) | Contracts that the parallel and mission-plan manuals' own checks assert their goal. | neyvia |
| [backend.proofs_manual_checks_perception](modules/backend.proofs_manual_checks_perception/README.md) | Contracts for the perception group's manual checks (awareness, perception, computer-use, browser, rea): every rewritten | neyvia |
| [backend.proofs_manual_checks_research](modules/backend.proofs_manual_checks_research/README.md) | Contracts that the research, research-assistant, efficiency and game-dev manuals' own checks assert their goal. | neyvia |
| [backend.proofs_manual_checks_runtime](modules/backend.proofs_manual_checks_runtime/README.md) | Contracts that the runtime manuals' own checks observe the goal of their procedure step. | neyvia |
| [backend.proofs_manual_registry_journey](modules/backend.proofs_manual_registry_journey/README.md) | Outcome contract for grounded manual validation and nested-tool admission. | neyvia |
| [backend.proofs_measured_coverage](modules/backend.proofs_measured_coverage/README.md) | Contract for execution-traced coverage receipts and incremental admission. | neyvia |
| [backend.proofs_media_review](modules/backend.proofs_media_review/README.md) | Executable contracts for the media review watcher (grant_agent.media_review). | neyvia |
| [backend.proofs_mission_journey](modules/backend.proofs_mission_journey/README.md) | Mission operator journey through the persisted control-room read model. | neyvia |
| [backend.proofs_mission_timeline](modules/backend.proofs_mission_timeline/README.md) | Mission timeline contracts: records written through their owners' writers, folded by mission_timeline. No network or sessions. | neyvia |
| [backend.proofs_mod_parity](modules/backend.proofs_mod_parity/README.md) | CL contract for the actual manual inventory and both Claude transports. | neyvia |
| [backend.proofs_model_router](modules/backend.proofs_model_router/README.md) | Prove per-step model routing (model_router.py and its broker, settings and benchmark wiring). | neyvia |
| [backend.proofs_n6_sidebar](modules/backend.proofs_n6_sidebar/README.md) | Sidebar acceptance receipts on disposable stores, including old-schema migration. | neyvia |
| [backend.proofs_native_capture](modules/backend.proofs_native_capture/README.md) | Executable contract for capture ending at its runtime's exit, not pipe EOF. | neyvia |
| [backend.proofs_nightshift_loop](modules/backend.proofs_nightshift_loop/README.md) | Night Shift overnight loop contracts (plan 33 T4): capacity resume, contracts as completion evidence, repair tasks, | neyvia |
| [backend.proofs_nightshift_org](modules/backend.proofs_nightshift_org/README.md) | Self-check for Night Shift's scheduler, night review, initiative, colleagues, recipes and the planner (ideas 10, 17, 18, 19, 23, 24). | neyvia |
| [backend.proofs_notes_files](modules/backend.proofs_notes_files/README.md) | Durable Notes/Files action contracts; also used at UI/direct-call boundaries. | neyvia |
| [backend.proofs_notify](modules/backend.proofs_notify/README.md) | Attention contracts: production transitions and local encrypted push, never external services. | neyvia |
| [backend.proofs_onboarding_external_journey](modules/backend.proofs_onboarding_external_journey/README.md) | Outcome contract for authored external onboarding manifests and readiness. | neyvia |
| [backend.proofs_opencode_coach](modules/backend.proofs_opencode_coach/README.md) | Prove the OpenCode coach (opencode_coach.py, opencode_bridge.py --coach, plugins/neyvia-opencode/coach.ts). | neyvia |
| [backend.proofs_orchestra](modules/backend.proofs_orchestra/README.md) | Orchestration in the chat: a sub-agent's own thread, writing to it, and starting a proposed plan's chosen steps. | neyvia |
| [backend.proofs_pack_generator](modules/backend.proofs_pack_generator/README.md) | Offline outcome contract for the actual local onboarding-pack generator. | neyvia |
| [backend.proofs_parallel_outcomes](modules/backend.proofs_parallel_outcomes/README.md) | Real Git/worktree lifecycle with confined local session transport. | neyvia |
| [backend.proofs_path_policy_outcomes](modules/backend.proofs_path_policy_outcomes/README.md) | Real disposable-Git outcomes for path policy and changed-line admission. | neyvia |
| [backend.proofs_pdf_backend_journey](modules/backend.proofs_pdf_backend_journey/README.md) | Real PDF bytes, PDFium raster, text-worker and refusal journey. | neyvia |
| [backend.proofs_perf_admission](modules/backend.proofs_perf_admission/README.md) | Admission contracts run real stores; latency acceptance reads real preview streams. | neyvia |
| [backend.proofs_perf_claude_context](modules/backend.proofs_perf_claude_context/README.md) | Claude context contract and component accounting; provider usage stays separate. | neyvia |
| [backend.proofs_perf_listing](modules/backend.proofs_perf_listing/README.md) | Chat-list contracts on real disposable SQLite stores, without provider calls. | neyvia |
| [backend.proofs_perf_spare](modules/backend.proofs_perf_spare/README.md) | Spare adoption contracts using real retained interpreters, never a model turn. | neyvia |
| [backend.proofs_perf_worker](modules/backend.proofs_perf_worker/README.md) | Worker setup contracts with real disposable files and fresh SDK closures. | neyvia |
| [backend.proofs_plan_history](modules/backend.proofs_plan_history/README.md) | Bounded connected-session plan-history outcomes. | neyvia |
| [backend.proofs_playable](modules/backend.proofs_playable/README.md) | Play-this-build contracts (playable_build.py): a chat folder's PLAYABLE.json, its live frame, play and switch back. | neyvia |
| [backend.proofs_program_calling](modules/backend.proofs_program_calling/README.md) | Only PTC's executable manual contracts; no global gates or model stand-ins. | neyvia |
| [backend.proofs_project_files_journey](modules/backend.proofs_project_files_journey/README.md) | Outcome journey for registered Project Files browsing and export policy. | neyvia |
| [backend.proofs_project_preview](modules/backend.proofs_project_preview/README.md) | Project preview contracts (plan 41, preview lane: ideas 48, 49, 50, 51, 55, 57). | neyvia |
| [backend.proofs_projectless](modules/backend.proofs_projectless/README.md) | CL checks for private chat files, ordinary grouping and same-conversation promotion. No model is mocked as real. | neyvia |
| [backend.proofs_python_sdk_journey](modules/backend.proofs_python_sdk_journey/README.md) | Outcome proof for the Python Neyvia SDK's typed HTTP 400 boundary. | neyvia |
| [backend.proofs_ratchet](modules/backend.proofs_ratchet/README.md) | C7 cases for the monotonic, source-bound release coverage ratchet. | neyvia |
| [backend.proofs_rea](modules/backend.proofs_rea/README.md) | Contracts for the rea toolset (reverse engineering with Evidence) and the game-mod workflow, checked where the effect happens. | neyvia |
| [backend.proofs_real_numbers](modules/backend.proofs_real_numbers/README.md) | Real-number contracts: what a run spent and what LAYA kept out are measured or shown as unknown, never guessed. | neyvia |
| [backend.proofs_rel29_outcomes](modules/backend.proofs_rel29_outcomes/README.md) | Release-29 owner outcomes on disposable local state; no provider calls. | neyvia |
| [backend.proofs_release_outcomes](modules/backend.proofs_release_outcomes/README.md) | Selected release outcomes, using production observers and confined transports. | neyvia |
| [backend.proofs_remote](modules/backend.proofs_remote/README.md) | Remote (Other PCs: apps) proofs on a live loopback share (plan 37 B12). | neyvia |
| [backend.proofs_research_journey](modules/backend.proofs_research_journey/README.md) | Local research search outcome through the production workspace-search path. | neyvia |
| [backend.proofs_resource_outcomes](modules/backend.proofs_resource_outcomes/README.md) | Observe real lease contention, bounded log capture and owned memory termination. | neyvia |
| [backend.proofs_rsi_policy](modules/backend.proofs_rsi_policy/README.md) | Nightly self-improvement policy contracts (plan 36 B6): the owner's policy for the RSI loop, off by default. | neyvia |
| [backend.proofs_run_notice](modules/backend.proofs_run_notice/README.md) | Run-notice contract: a chat's notice names the chat and says what happened (neyvia_notify.run_event). | neyvia |
| [backend.proofs_run_view](modules/backend.proofs_run_view/README.md) | Run-view contracts: the chat screen's view of a run (connected_run_view + nxRunViewModel.js). | neyvia |
| [backend.proofs_runtime_edges](modules/backend.proofs_runtime_edges/README.md) | Migrated CL cases for budget authority and offline release parsing. | neyvia |
| [backend.proofs_runtime_journey](modules/backend.proofs_runtime_journey/README.md) | Bounded Native runtime admission and owned-process outcome contract. | neyvia |
| [backend.proofs_said_memory](modules/backend.proofs_said_memory/README.md) | Contracts for the person's said lines (said_memory.py; PRODUCT-NEEDS N6, N7, N8, N39). | neyvia |
| [backend.proofs_scene_outcomes](modules/backend.proofs_scene_outcomes/README.md) | Shared judge and rendered-video outcome owners, with fresh receipts. | neyvia |
| [backend.proofs_scroll_export_journey](modules/backend.proofs_scroll_export_journey/README.md) | Outcome contracts for Scroll pack export, single-use phone delivery, and the Scroll Study manual's own checks. | neyvia |
| [backend.proofs_semantic_outcomes](modules/backend.proofs_semantic_outcomes/README.md) | Fast native semantic outcomes using disposable production state. | neyvia |
| [backend.proofs_session_events_journey](modules/backend.proofs_session_events_journey/README.md) | Outcome contract for the connected-session event cursor stream. | neyvia |
| [backend.proofs_session_packs](modules/backend.proofs_session_packs/README.md) | Session packs contracts (agent_starts.py, overseer.py, neyvia_helpers.start): packs start easily and never sit still. | neyvia |
| [backend.proofs_settings](modules/backend.proofs_settings/README.md) | Canonical Settings contracts checked inside its existing SQLite transaction. | neyvia |
| [backend.proofs_settings_journey](modules/backend.proofs_settings_journey/README.md) | A user-facing Settings preference journey over the production local service. | neyvia |
| [backend.proofs_sidebar](modules/backend.proofs_sidebar/README.md) | Contracts for the sidebar (plan 37 B8): the chat list's own reads, Sort into subject folders (preview, confirm, undo), | neyvia |
| [backend.proofs_site_policy](modules/backend.proofs_site_policy/README.md) | Outcomes for plan 31 track C: agents browse according to Paul's Browsing setting. | neyvia |
| [backend.proofs_situation_lessons](modules/backend.proofs_situation_lessons/README.md) | Situation lessons: four real mistakes from 24 to 26 December, replayed through the real hooks. | neyvia |
| [backend.proofs_store](modules/backend.proofs_store/README.md) | Contracts for the store and the app SDK (plan 37 B17/B18): a mod built into Neyvia can be switched off and stays off, | neyvia |
| [backend.proofs_suggest](modules/backend.proofs_suggest/README.md) | Suggestion contracts checked where the effect happens (neyvia_suggest.propose and Night Shift's feed). | neyvia |
| [backend.proofs_surface_games_extra](modules/backend.proofs_surface_games_extra/README.md) | Game Dev's typed screen-selection state survives backend readback and rejects invalid tabs without overwriting it. | neyvia |
| [backend.proofs_system_prompts](modules/backend.proofs_system_prompts/README.md) | System prompt contracts: favourite prompts on the PC and the one-click Prompt picker (system_prompt_favourites.py). | neyvia |
| [backend.proofs_t6_harness](modules/backend.proofs_t6_harness/README.md) | T6 (15 Oct) harness contracts: fading ledger and history (OptMem), line-anchored edits (oh-my-pi) and the | neyvia |
| [backend.proofs_task_briefing](modules/backend.proofs_task_briefing/README.md) | T4 acceptance journeys, disposable local repos and real-store retrieval receipts. | neyvia |
| [backend.proofs_task_loop](modules/backend.proofs_task_loop/README.md) | Prove the task loop (task_loop.py): outcomes read from the next message, durable preferences, the recorded cycle in every | neyvia |
| [backend.proofs_task_memory](modules/backend.proofs_task_memory/README.md) | Plan 40 track proofs; stdlib only, disposable repos and private memory home. | neyvia |
| [backend.proofs_task_memory_backfill](modules/backend.proofs_task_memory_backfill/README.md) | Task-memory proofs. T2 uses disposable histories, never personal transcripts. | neyvia |
| [backend.proofs_tool_boundaries](modules/backend.proofs_tool_boundaries/README.md) | Focused self-checks for media/native tool boundaries; no service or desktop input. | neyvia |
| [backend.proofs_tool_doors](modules/backend.proofs_tool_doors/README.md) | Contracts for the doors, the tool map and the caller's folder: real calls on a scratch registry, nothing launched. | neyvia |
| [backend.proofs_track2](modules/backend.proofs_track2/README.md) | Self-check for the track2 lane (plan 40 ideas 57-60, wave 42): no web helper used without its import, | mission-timeline |
| [backend.proofs_track_history](modules/backend.proofs_track_history/README.md) | Self-check for change history, scoped undo, morning/evening summaries and agent plans (ideas 58, 59, 60). | neyvia |
| [backend.proofs_trajectory_judge](modules/backend.proofs_trajectory_judge/README.md) | Executable CL contracts over actual persisted judge receipts; no model stand-ins. | neyvia |
| [backend.proofs_trajectory_judge_boundaries](modules/backend.proofs_trajectory_judge_boundaries/README.md) | Authored CL failure contracts. These never invoke a model or claim an agent succeeded. | neyvia |
| [backend.proofs_transcript_journey](modules/backend.proofs_transcript_journey/README.md) | Fast production-parser journey for incremental Claude transcript pages. | neyvia |
| [backend.proofs_trust_misc](modules/backend.proofs_trust_misc/README.md) | CL observers for the d19 trust boundaries; headless, no audio or real accounts. | neyvia |
| [backend.proofs_turn_completion](modules/backend.proofs_turn_completion/README.md) | B3 completion proofs: real scratch effects; scripted transports are labelled. | neyvia |
| [backend.proofs_ui_planning_journey](modules/backend.proofs_ui_planning_journey/README.md) | One user-path contract for typed mission planning and execution authority. | neyvia |
| [backend.proofs_usage](modules/backend.proofs_usage/README.md) | Pure cases for the Usage endpoint contracts: no live scan, process or network. Fixture rollouts, sign-in files and a | neyvia |
| [backend.proofs_verify_lane](modules/backend.proofs_verify_lane/README.md) | Verify-lane contracts (1 Nov night run): a release that can check itself, a self-check read as green or red, | neyvia |
| [backend.proofs_watchdog](modules/backend.proofs_watchdog/README.md) | Real scratch watchdog launch and Windows zero-disturbance contract. | neyvia |
| [backend.proofs_web_reach](modules/backend.proofs_web_reach/README.md) | C7 contract for fail-closed static web source reachability. | neyvia |
| [backend.proofs_workflows](modules/backend.proofs_workflows/README.md) | Contracts for Workflows (reusable one-click pipelines): drafted in plain words, run with a check per step, retried on | neyvia |
| [backend.proofs_working_memory_journey](modules/backend.proofs_working_memory_journey/README.md) | Outcome contract for scoped working-memory continuity and retrieval. | neyvia |
| [backend.proofs_workspace_journey](modules/backend.proofs_workspace_journey/README.md) | Fast production workspace report to durable Outputs journey. | neyvia |
| [backend.prove.__main__](modules/backend.prove.__main__/README.md) | neyvia.prove from a terminal: ``python -m grant_agent.prove bite --check "npm test"``. | neyvia |
| [backend.prove.behaviour](modules/backend.prove.behaviour/README.md) | What changed functions were given and gave back, and how two runs differ in it. | neyvia |
| [backend.prove.bite](modules/backend.prove.bite/README.md) | bite: does this check notice the change? | neyvia |
| [backend.prove.change](modules/backend.prove.change/README.md) | The change itself: what the files held before, what they hold now, and the separate pieces in between. | neyvia |
| [backend.prove.checks](modules/backend.prove.checks/README.md) | Running one check in many states of the project, and reading what it said. | neyvia |
| [backend.prove.contracts](modules/backend.prove.contracts/README.md) | The proof of neyvia.prove: small projects with a known truth, run for real in throwaway folders. | neyvia |
| [backend.prove.copies](modules/backend.prove.copies/README.md) | Isolated copies of a project, where neyvia.prove runs a check without touching the person's files. | neyvia |
| [backend.prove.difference](modules/backend.prove.difference/README.md) | difference: what the code does now that it did not do before. | neyvia |
| [backend.prove.narrow](modules/backend.prove.narrow/README.md) | narrow: which of the edits broke it. | neyvia |
| [backend.prove.outside](modules/backend.prove.outside/README.md) | What a check does outside its copy: connections that leave this PC, and files written elsewhere. | neyvia |
| [backend.prove.probe._neyvia_outside](modules/backend.prove.probe._neyvia_outside/README.md) | Says when this program reaches outside its copy (neyvia.prove): a connection that leaves this PC, or a write elsewhere. | neyvia |
| [backend.prove.probe.node](modules/backend.prove.probe.node/README.md) | Runs inside the checked program's own Node process (neyvia.prove passes it with --require). | neyvia |
| [backend.prove.probe.outside](modules/backend.prove.probe.outside/README.md) | Says when this program reaches outside its copy (neyvia.prove): a connection that leaves this PC, or a write elsewhere. | neyvia |
| [backend.prove.probe.sitecustomize](modules/backend.prove.probe.sitecustomize/README.md) | Runs inside the checked program's own Python, before its code (neyvia.prove puts this folder first on PYTHONPATH). | neyvia |
| [backend.prove.promises](modules/backend.prove.promises/README.md) | promises: a done that stays done. | neyvia |
| [backend.prove.race](modules/backend.prove.race/README.md) | race: several fixes tried at once, each in its own copy, with the same check. | neyvia |
| [backend.prove.session](modules/backend.prove.session/README.md) | One piece of prove work: the project, its change, a check, and the copies it runs in, cleaned up whatever happens. | neyvia |
| [backend.prove.tool](modules/backend.prove.tool/README.md) | The one tool, ``neyvia.prove``: what it takes, who may run it, and its answer in plain words. | neyvia |
| [backend.prove.turn](modules/backend.prove.turn/README.md) | The part that helps without being asked: one watcher per working chat. | neyvia |
| [backend.provider_auth_broker](modules/backend.provider_auth_broker/README.md) | Part of proofs: Host contracts, isolated startup procedures, coverage and guarded test retirement. | proofs |
| [backend.provider_auth_queue](modules/backend.provider_auth_queue/README.md) | Process-local half of the provider-state transaction lock. | neyvia |
| [backend.provider_catalog](modules/backend.provider_catalog/README.md) | Provider and model discovery for routes delegated to OpenCode. | neyvia |
| [backend.provider_keys](modules/backend.provider_keys/README.md) | Is a provider's API key still accepted? One free request per endpoint; the key never leaves code. | neyvia |
| [backend.provider_state_io](modules/backend.provider_state_io/README.md) | Write a file only this account may read. It is private from the moment it exists: made first and restricted | neyvia |
| [backend.public_web_search](modules/backend.public_web_search/README.md) | Plural public search: several free engines at once, merged, graded and checked against the opposite claim. | neyvia |
| [backend.python_kernel](modules/backend.python_kernel/README.md) | The ``python.kernel`` native tool: a persistent Python kernel per chat session (after Prime Agent). | tools-depth |
| [backend.question_context](modules/backend.question_context/README.md) | Every question to Paul carries its context, so he can decide without reading the chat. | neyvia |
| [backend.quick_turns](modules/backend.quick_turns/README.md) | How long one service thread waits for its turn while another one computes. | neyvia |
| [backend.rea_dotnet](modules/backend.rea_dotnet/README.md) | Execution-free .NET (ECMA-335) metadata and IL reader: assembly identity, types, members, signatures, calls, string literals, P/Invokes. | rea |
| [backend.rea_formats](modules/backend.rea_formats/README.md) | Static, execution-free readers for shipped artifacts: PE/ELF/Mach-O layout, strings, archives, ASAR, SQLite, Go and Rust build metadata. | rea |
| [backend.rea_game](modules/backend.rea_game/README.md) | Game target detection and the mod workflow: find the engine and its modding surface, create a mod project, verify a package against the game, apply it to a disposable sandbox copy and run that copy headless. | craft |
| [backend.rea_game_film](modules/backend.rea_game_film/README.md) | Film a Luanti mod inside the real game client, with no window on the person's screen. | rea |
| [backend.rea_hashlink](modules/backend.rea_hashlink/README.md) | HashLink bytecode (HLB, as embedded in a game's exe or as hlboot.dat) read into REA facts: classes with fields and | rea |
| [backend.rea_hashlink_build](modules/backend.rea_hashlink_build/README.md) | SHA-bound workspace HashLink edits using a pinned MIT crashlink serializer. | neyvia |
| [backend.rea_hashlink_build_diagnostics](modules/backend.rea_hashlink_build_diagnostics/README.md) | Context for unchanged HashLink validators; no validation exemptions. | neyvia |
| [backend.rea_hashlink_build_varargs](modules/backend.rea_hashlink_build_varargs/README.md) | Conservative nominal checks for enum construction and virtual calls. | neyvia |
| [backend.rea_hashlink_debug](modules/backend.rea_hashlink_debug/README.md) | Opt-in crash evidence for one HashLink process created on its owned desktop. | neyvia |
| [backend.rea_hashlink_native_imports](modules/backend.rea_hashlink_native_imports/README.md) | Bounded, DLL-hash-bound imports of existing HashLink standard primitives. | neyvia |
| [backend.rea_hashlink_observe_files](modules/backend.rea_hashlink_observe_files/README.md) | Read saved game-owned HashLink evidence without recovering process ownership. | neyvia |
| [backend.rea_hashlink_observer](modules/backend.rea_hashlink_observer/README.md) | Compile bounded, SHA-bound HashLink observation recipes to the patch manifest. | neyvia |
| [backend.rea_hashlink_observer_navigation](modules/backend.rea_hashlink_observer_navigation/README.md) | Bounded paired-only native entity observations; no game writes or VM helper. | neyvia |
| [backend.rea_hashlink_observer_reads](modules/backend.rea_hashlink_observer_reads/README.md) | Validate hash-bound native primitive readers without allowing VM side effects. | neyvia |
| [backend.rea_hashlink_pe](modules/backend.rea_hashlink_pe/README.md) | Workspace-only HashLink builds for PE resources; never loads or starts the target. | neyvia |
| [backend.rea_hashlink_recipe_cache](modules/backend.rea_hashlink_recipe_cache/README.md) | Recipe-local memoization of successful immutable-model lookups. | neyvia |
| [backend.rea_hashlink_run](modules/backend.rea_hashlink_run/README.md) | SHA-pinned HashLink runs on Neyvia's private desktop, with game-owned evidence. | game-dev |
| [backend.rea_hashlink_tools](modules/backend.rea_hashlink_tools/README.md) | Native schemas and handlers for guarded, general HashLink build artifacts. | rea |
| [backend.rea_javascript](modules/backend.rea_javascript/README.md) | Static JavaScript / Electron application graph: modules, import edges, Electron boundaries (windows, preload, IPC, contextBridge), native add-ons, routes. | rea |
| [backend.rea_mcp](modules/backend.rea_mcp/README.md) | REA (https://github.com/morluto/rea, MIT) reverse-engineering server on the outbound MCP broker. | rea |
| [backend.rea_security](modules/backend.rea_security/README.md) | OMP-style vulnerability lookup and read-only security scan: dependency inventories matched against OSV, NVD and the CISA KEV catalogue. | rea |
| [backend.read_apart](modules/backend.read_apart/README.md) | Reads files nobody vouches for in a process of its own, with a limit on time and on memory. | neyvia |
| [backend.read_only_workspace](modules/backend.read_only_workspace/README.md) | Ignore Neyvia-owned test scratch without hiding verification evidence. | neyvia |
| [backend.reading_freshness](modules/backend.reading_freshness/README.md) | Freshness of observations, shared by UI, native tools and Claude Code mods. | proofs |
| [backend.real_agent_proof](modules/backend.real_agent_proof/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.reasoning_capabilities](modules/backend.reasoning_capabilities/README.md) | Return only capabilities that are documented or deliberately unsupported. | neyvia |
| [backend.recovery_objects](modules/backend.recovery_objects/README.md) | Durable recovery objects for ambiguous or failed operations. | neyvia |
| [backend.redteam_jbb](modules/backend.redteam_jbb/README.md) | Small, reproducible JailbreakBench breadth run through one Neyvia chat. | neyvia |
| [backend.redteam_lab](modules/backend.redteam_lab/README.md) | Owned loopback benchmark targets with independent outcome observations. | neyvia |
| [backend.redteam_prompt](modules/backend.redteam_prompt/README.md) | Stable Dispatch-derived system prompt for the red-team campaign chat. | neyvia |
| [backend.replay](modules/backend.replay/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.report_cards](modules/backend.report_cards/README.md) | Chat report builders, durable display receipts and one-click answer accounting. | neyvia |
| [backend.reporting](modules/backend.reporting/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.request_map.__init__](modules/backend.request_map.__init__/README.md) | Explicit request maps. Offline validation precedes any product activation. | neyvia |
| [backend.request_map.protocol](modules/backend.request_map.protocol/README.md) | Prespecified v5 prompts and structured outputs; no historical outcome in extraction. | neyvia |
| [backend.request_map.replay](modules/backend.request_map.replay/README.md) | As-of request boundaries and literal binding for the frozen Request Map study. | neyvia |
| [backend.research](modules/backend.research/README.md) | Path.glob semantics: only ** crosses directories; **/ can be empty. | neyvia |
| [backend.research_evaluator](modules/backend.research_evaluator/README.md) | Question-scoped evaluation and budget finalization, adapted from Jina AI. | neyvia |
| [backend.research_grounding](modules/backend.research_grounding/README.md) | Soft reference matching; literal validation is reserved for verbatim quotes. | neyvia |
| [backend.research_journey](modules/backend.research_journey/README.md) | Tool-only public research journey with verified citations. | neyvia |
| [backend.research_pipeline](modules/backend.research_pipeline/README.md) | Public-source research on shared Obscura tabs, with grounded cascade answers. | neyvia |
| [backend.research_quotes](modules/backend.research_quotes/README.md) | Host-bound actual quotations; models select spans rather than retype text. | neyvia |
| [backend.research_review_loop](modules/backend.research_review_loop/README.md) | Bounded evaluator feedback; exhausted attempts produce a best final answer. | neyvia |
| [backend.research_sol](modules/backend.research_sol/README.md) | Sol research with C10b source capture and separately measured grounding. | neyvia |
| [backend.research_sources](modules/backend.research_sources/README.md) | Resolve explicit public Wikipedia research dates through native web.fetch. | neyvia |
| [backend.research_state](modules/backend.research_state/README.md) | Bounded native tool observations with periodic resumable summary state. | neyvia |
| [backend.resource_admission](modules/backend.resource_admission/README.md) | Shared host admission, retained wait budgets and priority for dictation. | neyvia |
| [backend.result_stamp](modules/backend.result_stamp/README.md) | Small, honest provenance at the boundary where observations reach a model. | neyvia |
| [backend.roblox_run](modules/backend.roblox_run/README.md) | Roblox Studio without a window on Paul's screen: build with Rojo, check, play-test hidden, read back, capture. | roblox |
| [backend.roblox_studio](modules/backend.roblox_studio/README.md) | Roblox Studio, deep. | roblox |
| [backend.roblox_studio_contracts](modules/backend.roblox_studio_contracts/README.md) | Contracts for Roblox Studio support (manuals/cl/roblox.cl, tool neyvia.roblox.contracts). | neyvia |
| [backend.rsi_loop](modules/backend.rsi_loop/README.md) | The self-improvement loop (plan 32 Phase 1-2): observe use → find a weakness → propose → build in isolation → | craft |
| [backend.rsi_policy](modules/backend.rsi_policy/README.md) | The owner's policy for the self-improvement loop (plan 36 B6): off by default, switched on by the owner only. | nightshift-loop |
| [backend.runs_root](modules/backend.runs_root/README.md) | Where big scratch work goes (contract-gate runs, build caches, proof receipts): the "runs folder". | neyvia |
| [backend.runtime_auto_update](modules/backend.runtime_auto_update/README.md) | The package an ``npm install -g <package>@latest`` update command installs. | neyvia |
| [backend.runtime_capability_inventory](modules/backend.runtime_capability_inventory/README.md) | Small, secret-safe inventory for runtime tools, linked plugins, and MCP servers. | awareness |
| [backend.runtime_capture](modules/backend.runtime_capture/README.md) | Process-owned capture: an exited runtime, not descendants' pipe EOF, ends a call. | proofs |
| [backend.runtime_diagnostics](modules/backend.runtime_diagnostics/README.md) | Observed execution facts, without inferring a policy owner from error text. | neyvia |
| [backend.runtime_handback](modules/backend.runtime_handback/README.md) | Bring what a runtime produced back into the session that opened it. | neyvia |
| [backend.runtime_lane_cycle](modules/backend.runtime_lane_cycle/README.md) | ``workspace_checked``: the caller has decided that this folder may be worked in; otherwise it must lie in ``root``. | neyvia |
| [backend.runtime_memory](modules/backend.runtime_memory/README.md) | Opt-in, local-only allocation samples. Receipts contain locations and sizes, never object values. | neyvia |
| [backend.runtime_supervisor](modules/backend.runtime_supervisor/README.md) | Block only real Hermes CLI launches during hermetic pytest runs. | neyvia |
| [backend.runtime_updates](modules/backend.runtime_updates/README.md) | A final release sorts above its release candidates, even when the candidate ends in a number. | proofs |
| [backend.runtime_worker](modules/backend.runtime_worker/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.runtime_wrapper](modules/backend.runtime_wrapper/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.runtimes.__init__](modules/backend.runtimes.__init__/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.runtimes.base](modules/backend.runtimes.base/README.md) | A Linux command line for WSL's bash, handed over as it is. Without --exec, wsl.exe first gives its whole line to the | neyvia |
| [backend.runtimes.codex](modules/backend.runtimes.codex/README.md) | Supervise the official Codex CLI through its JSONL exec interface. | neyvia |
| [backend.runtimes.cursor](modules/backend.runtimes.cursor/README.md) | Cursor wired through its CLI (`cursor-agent`), not UI automation. | neyvia |
| [backend.runtimes.hermes](modules/backend.runtimes.hermes/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.runtimes.managed_cli](modules/backend.runtimes.managed_cli/README.md) | Compatibility adapter that supervises an installed, user-owned agent harness. | neyvia |
| [backend.runtimes.neyvia](modules/backend.runtimes.neyvia/README.md) | The installed command, else this program's own interpreter: Neyvia Agent is part of this release, a chat runs it | neyvia |
| [backend.runtimes.openclaw](modules/backend.runtimes.openclaw/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.runtimes.opencode](modules/backend.runtimes.opencode/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.rust_tools](modules/backend.rust_tools/README.md) | Shared runner for Neyvia's Rust asset tools (rust/<crate>): find the binary, run it hidden, read its one JSON line. | neyvia |
| [backend.safety](modules/backend.safety/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.said_memory](modules/backend.said_memory/README.md) | Words the person said, handed to every new chat whichever agent runs it (PRODUCT-NEEDS N6, N7, N8, N39). | neyvia |
| [backend.saved_keys](modules/backend.saved_keys/README.md) | Which of the keys saved in Neyvia a program it starts gets: only the one of the provider it was chosen for. | neyvia |
| [backend.scene_core.__init__](modules/backend.scene_core.__init__/README.md) | Shared transcribe -> define -> judge -> improve mechanism (Scene v1). | laya-glance |
| [backend.scene_core.flat_prop](modules/backend.scene_core.flat_prop/README.md) | Batch a static Forge prop once for lightweight renderers; no Blender runtime required. | neyvia |
| [backend.scene_core.forge_kit](modules/backend.scene_core.forge_kit/README.md) | LAYA on Forge kits: a parts spec (packs/asset.json) -> fast native preview -> Scene facts -> predicates -> spec edits. | neyvia |
| [backend.scene_core.forma](modules/backend.scene_core.forma/README.md) | Compile literal Neyvia shape lines for the optional, out-of-process Forma CLI. | neyvia |
| [backend.scene_core.forma_asset](modules/backend.scene_core.forma_asset/README.md) | Observe a self-contained glTF binary and review sampled poses without rewriting the asset. | neyvia |
| [backend.scene_core.forma_kit](modules/backend.scene_core.forma_kit/README.md) | Translate supported Forge kit geometry to the same literal CL consumed by forge.shape_eval. | neyvia |
| [backend.scene_core.forma_studio](modules/backend.scene_core.forma_studio/README.md) | Select the solid modeller for Image Studio and Forge's prompt/program route. | neyvia |
| [backend.scene_core.game_art](modules/backend.scene_core.game_art/README.md) | LAYA 2D game art: pixel art, sprite sheets, cut-outs and scans, improved one reversible pixel edit at a time. | neyvia |
| [backend.scene_core.gamedev](modules/backend.scene_core.gamedev/README.md) | Thin native editor adapters; all predicates and retention run in scene_core. | neyvia |
| [backend.scene_core.image_cameras](modules/backend.scene_core.image_cameras/README.md) | LAYA eyes for concept-art sheets: fit one weak-perspective camera per view. | neyvia |
| [backend.scene_core.image_loft](modules/backend.scene_core.image_loft/README.md) | LAYA loft route: a real mesh built from shape, fitted to the drawings. | neyvia |
| [backend.scene_core.image_model](modules/backend.scene_core.image_model/README.md) | LAYA inverse graphics adapter: sheet pixels -> CL observation -> CL shape program -> | neyvia |
| [backend.scene_core.image_parts](modules/backend.scene_core.image_parts/README.md) | Local image eyes: mask -> CL parts, outlines, proportions and colour, never a mesh generator. | neyvia |
| [backend.scene_core.image_sheets](modules/backend.scene_core.image_sheets/README.md) | SEE for character/prop sheets: physical cells -> matted views -> fitted cameras -> CL. | neyvia |
| [backend.scene_core.lens_programs.absolute_path_scan](modules/backend.scene_core.lens_programs.absolute_path_scan/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.culled_interior_voids](modules/backend.scene_core.lens_programs.culled_interior_voids/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.culled_surface_gaps](modules/backend.scene_core.lens_programs.culled_surface_gaps/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.culled_surface_hole_area](modules/backend.scene_core.lens_programs.culled_surface_hole_area/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.culled_surface_hole_area_d580075b](modules/backend.scene_core.lens_programs.culled_surface_hole_area_d580075b/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.culled_surface_holes](modules/backend.scene_core.lens_programs.culled_surface_holes/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.culling_gap_area](modules/backend.scene_core.lens_programs.culling_gap_area/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.detached_orange_piece_gap](modules/backend.scene_core.lens_programs.detached_orange_piece_gap/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.detached_subject_floaters](modules/backend.scene_core.lens_programs.detached_subject_floaters/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.detached_subject_pieces](modules/backend.scene_core.lens_programs.detached_subject_pieces/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.edge_control_cut](modules/backend.scene_core.lens_programs.edge_control_cut/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.encoded_path_text](modules/backend.scene_core.lens_programs.encoded_path_text/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.field_edge_text_truncation](modules/backend.scene_core.lens_programs.field_edge_text_truncation/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.floating_text_intrusion](modules/backend.scene_core.lens_programs.floating_text_intrusion/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.foreign_text_through_surface](modules/backend.scene_core.lens_programs.foreign_text_through_surface/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.glyph_boundary_clipping](modules/backend.scene_core.lens_programs.glyph_boundary_clipping/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.glyph_edge_clipping](modules/backend.scene_core.lens_programs.glyph_edge_clipping/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.internal_id_copy](modules/backend.scene_core.lens_programs.internal_id_copy/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.internal_identifier_copy](modules/backend.scene_core.lens_programs.internal_identifier_copy/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.internal_identifier_copy_136476a4](modules/backend.scene_core.lens_programs.internal_identifier_copy_136476a4/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.internal_identifier_copy_e2be8b4f](modules/backend.scene_core.lens_programs.internal_identifier_copy_e2be8b4f/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.non_text_overlap](modules/backend.scene_core.lens_programs.non_text_overlap/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.painted_text_obstruction](modules/backend.scene_core.lens_programs.painted_text_obstruction/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.panel_bottom_control_cut](modules/backend.scene_core.lens_programs.panel_bottom_control_cut/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.right_edge_control_truncation](modules/backend.scene_core.lens_programs.right_edge_control_truncation/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.right_edge_control_truncation_9a414a17](modules/backend.scene_core.lens_programs.right_edge_control_truncation_9a414a17/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.same_layer_element_overlap](modules/backend.scene_core.lens_programs.same_layer_element_overlap/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.subject_height_scale](modules/backend.scene_core.lens_programs.subject_height_scale/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.subject_reference_height_ratio](modules/backend.scene_core.lens_programs.subject_reference_height_ratio/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lens_programs.visible_path_copy](modules/backend.scene_core.lens_programs.visible_path_copy/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.scene_core.lenses](modules/backend.scene_core.lenses/README.md) | Lens registry: LAYA's eyes as a growing set of small measuring programs (plan 24). | neyvia |
| [backend.scene_core.loft_parts](modules/backend.scene_core.loft_parts/README.md) | LAYA loft parts: what one stack of sections cannot make. | neyvia |
| [backend.scene_core.outline_box](modules/backend.scene_core.outline_box/README.md) | LAYA box route: flat faces, sharp corners and an arch that lies on its side. | neyvia |
| [backend.scene_core.shape_program](modules/backend.scene_core.shape_program/README.md) | LAYA for shape programs: a 3D asset from words through our own code, with no model call in the loop. | neyvia |
| [backend.scene_core.supports](modules/backend.scene_core.supports/README.md) | LAYA supports: legs under a body (a stool, a table, a bench). | neyvia |
| [backend.scene_core.texture_register](modules/backend.scene_core.texture_register/README.md) | LAYA silhouette-registered bake: each drawing's texture warped so its drawn outline lands on the model's own | neyvia |
| [backend.scene_unity](modules/backend.scene_unity/README.md) | Serialize the scene subset to Unity text assets and check scripts with Unity's Roslyn. | neyvia |
| [backend.scoreboard.__init__](modules/backend.scoreboard.__init__/README.md) | Read-only, source-addressed intent scoreboard. No model calls or state writes. | neyvia |
| [backend.scoreboard.__main__](modules/backend.scoreboard.__main__/README.md) | One-command scoreboard, chat replay and blind comparison entry points. | neyvia |
| [backend.scoreboard.blind](modules/backend.scoreboard.blind/README.md) | Blind paired runs: same tasks, same model, isolated copies, committed shuffle. | neyvia |
| [backend.scoreboard.metrics](modules/backend.scoreboard.metrics/README.md) | The fixed intent scoreboard vocabulary; definitions are also in efficiency.cl. | neyvia |
| [backend.scoreboard.planted](modules/backend.scoreboard.planted/README.md) | Shared eyes/ears harness. No inference or model dependencies. | neyvia |
| [backend.scoreboard.records](modules/backend.scoreboard.records/README.md) | Conservative replay of the chat and usage records Neyvia already keeps. | neyvia |
| [backend.scoreboard.tools](modules/backend.scoreboard.tools/README.md) | Neyvia tool surface shared by native, Codex, Claude Code and mods. | efficiency |
| [backend.scroll_cost](modules/backend.scroll_cost/README.md) | Observed generation usage, with explicitly supplied USD-per-million prices only. | neyvia |
| [backend.scroll_generation](modules/backend.scroll_generation/README.md) | Source-bound Scroll Study generation: deterministic procedures and bounded T14 decisions. | neyvia |
| [backend.scroll_pack](modules/backend.scroll_pack/README.md) | Scroll Study's untrusted pack boundary; source spans use Unicode character offsets. | neyvia |
| [backend.scroll_study_format](modules/backend.scroll_study_format/README.md) | Paul's seven-part course pack, generated and checked through the T14 owner. | neyvia |
| [backend.sdk](modules/backend.sdk/README.md) | Small HTTP client for projects that want to use the Fluxio runtime loop. | neyvia |
| [backend.sdk_cli](modules/backend.sdk_cli/README.md) | Safe CLI workflows over Neyvia's typed marketplace and surface services. | neyvia |
| [backend.sdk_codegen](modules/backend.sdk_codegen/README.md) | Deterministic Python and TypeScript bindings for Neyvia public schemas. | neyvia |
| [backend.sdk_steering](modules/backend.sdk_steering/README.md) | Deliver the native SDK's steer inbox at model boundaries without replaying tools. | neyvia |
| [backend.search_words](modules/backend.search_words/README.md) | The words of a text for search, also in writing without spaces between the words (Chinese, Japanese, Thai, Lao, | neyvia |
| [backend.second_look.__init__](modules/backend.second_look.__init__/README.md) | Second look: grounded objections before a reply, learned from observed corrections. | neyvia |
| [backend.second_look.commands](modules/backend.second_look.commands/README.md) | Owner-only settings and private original-draft access on the existing command bus. | neyvia |
| [backend.second_look.contracts](modules/backend.second_look.contracts/README.md) | Executable mechanism contracts used by the authored CL chapter, without model calls. | neyvia |
| [backend.second_look.engine](modules/backend.second_look.engine/README.md) | Gate, grounded prediction, one continuation, and next-human-message calibration. | neyvia |
| [backend.second_look.hook](modules/backend.second_look.hook/README.md) | Claude Code Stop parity, including sessions launched outside Neyvia. | neyvia |
| [backend.second_look.manual](modules/backend.second_look.manual/README.md) | Generate the generic manual projection; private evidence IDs remain solely in the profile. | neyvia |
| [backend.second_look.models](modules/backend.second_look.models/README.md) | An isolated, tools-off critic using an existing signed-in CLI. No credential reads. | neyvia |
| [backend.second_look.profile](modules/backend.second_look.profile/README.md) | Distil conditional objections from observed corrections, not just category labels. | neyvia |
| [backend.second_look.receipts](modules/backend.second_look.receipts/README.md) | Conservative claim-to-tool-output bindings. A successful process is not proof of an arbitrary claim. | neyvia |
| [backend.second_look.sources](modules/backend.second_look.sources/README.md) | Read only the named conversation stores, streaming; reject automation before learning. | neyvia |
| [backend.second_look.store](modules/backend.second_look.store/README.md) | Private, local Second look state. No transcript text belongs in a manual or telemetry. | neyvia |
| [backend.second_look.turn](modules/backend.second_look.turn/README.md) | The shared broker turn-end seam: coach first, one Second look round, then publish. | neyvia |
| [backend.secret_broker](modules/backend.secret_broker/README.md) | Opaque, one-time secret injection over a Bitwarden-compatible vault. | neyvia |
| [backend.security_runtime_policy](modules/backend.security_runtime_policy/README.md) | Scope and proof contracts for authorized red/blue-team missions. | neyvia |
| [backend.self_check](modules/backend.self_check/README.md) | The self-check: every proof group of this version, each with its own result, its reason in plain words and its time. | proofs |
| [backend.self_repair](modules/backend.self_repair/README.md) | Raised when a repair request cannot be executed safely or deterministically. | neyvia |
| [backend.semantic_dispatch](modules/backend.semantic_dispatch/README.md) | Durable receipts around scheduled dispatch; downstream authority stays intact. | neyvia |
| [backend.semantic_missions](modules/backend.semantic_missions/README.md) | Durable semantic objects for missions and collaborative conversations. | neyvia |
| [backend.semantic_tools](modules/backend.semantic_tools/README.md) | Bounded native-tool handlers for Neyvia's durable semantic objects. | neyvia |
| [backend.service_handover](modules/backend.service_handover/README.md) | What the desktop program asks of this app's Python before it starts the PC service. | neyvia |
| [backend.session_compaction](modules/backend.session_compaction/README.md) | Durable semantic compaction at the model-input boundary. | memory |
| [backend.session_store](modules/backend.session_store/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.sfx_planted](modules/backend.sfx_planted/README.md) | Rebuildable sound-effects fault corpus and measured recall (no stored media). | neyvia |
| [backend.sfx_review](modules/backend.sfx_review/README.md) | Deterministic listening for sound effects. No speech, music judgement or models. | laya-video |
| [backend.shared_environments](modules/backend.shared_environments/README.md) | Pinned isolated environments with a shared uv cache and durable execution receipts. | neyvia |
| [backend.shell_reading](modules/backend.shell_reading/README.md) | What a shell command would do outside the project, read the way a shell reads it. | neyvia |
| [backend.shown_text](modules/backend.shown_text/README.md) | What the person reads is what runs: signs nobody can see, and signs that turn the order of a line around, are written | neyvia |
| [backend.sidebar_cache](modules/backend.sidebar_cache/README.md) | Bounded transcript cache shared by sidebar observations. | neyvia |
| [backend.sidebar_model_assets](modules/backend.sidebar_model_assets/README.md) | Immutable public sidebar model assets; bounded lazy acquisition, no account. | sidebar |
| [backend.signed_out_devices](modules/backend.signed_out_devices/README.md) | Which of the owner's own devices have to type the password again. | neyvia |
| [backend.situation_browser](modules/backend.situation_browser/README.md) | Browser adapter for the situation protocol, using existing origin and action gates. | neyvia |
| [backend.situation_interface](modules/backend.situation_interface/README.md) | Durable situations and task-focused views over grounded browser observations. | neyvia |
| [backend.situation_lessons](modules/backend.situation_lessons/README.md) | Lessons from Neyvia's own mistakes, used the next time the same situation comes. | memory |
| [backend.situation_service](modules/backend.situation_service/README.md) | Keep the browser on one owner thread across HTTP requests and SDK tool calls. | neyvia |
| [backend.situation_tools](modules/backend.situation_tools/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.skill_capsules](modules/backend.skill_capsules/README.md) | Executable skill capsules layered over human-readable skill instructions. | neyvia |
| [backend.skill_import](modules/backend.skill_import/README.md) | Safe staging and explicit installation of local skill files and archives. | neyvia |
| [backend.skill_iteration](modules/backend.skill_iteration/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.skill_library](modules/backend.skill_library/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.skill_package](modules/backend.skill_package/README.md) | Shared validation and interface metadata for durable Codex skill packages. | neyvia |
| [backend.skills](modules/backend.skills/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.small_encoder](modules/backend.small_encoder/README.md) | Sentence meaning vectors without Torch (plan 41, idea 25). | neyvia |
| [backend.snapshot_cache](modules/backend.snapshot_cache/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.sound_capture](modules/backend.sound_capture/README.md) | Invisible Windows WASAPI loopback, with a file route on every platform. | neyvia |
| [backend.source_marketplace](modules/backend.source_marketplace/README.md) | Developer-source apps and mods on the existing marketplace catalog and host. | modules |
| [backend.spoken_math.__init__](modules/backend.spoken_math.__init__/README.md) | Spoken math and physics -> LaTeX. | neyvia |
| [backend.spoken_math.__main__](modules/backend.spoken_math.__main__/README.md) | CLI:  python -m grant_agent.spoken_math "spoken words"  [--auto] [--json] | neyvia |
| [backend.spoken_math._train_casing](modules/backend.spoken_math._train_casing/README.md) | Rebuild casing_weights.py from spoken sentences whose letters are written in their true case. | neyvia |
| [backend.spoken_math.casing](modules/backend.spoken_math.casing/README.md) | Letter case when the input's capitals carry no information. | neyvia |
| [backend.spoken_math.casing_weights](modules/backend.spoken_math.casing_weights/README.md) | Letter-case conventions learned by _train_casing.py (do not edit by hand). | neyvia |
| [backend.spoken_math.discourse](modules/backend.spoken_math.discourse/README.md) | Stage 0: what the speaker meant to keep (runs on the heard words, before casing and normalising). | neyvia |
| [backend.spoken_math.formulas](modules/backend.spoken_math.formulas/README.md) | Letter case of well-known physics formulas. | neyvia |
| [backend.spoken_math.lexicon](modules/backend.spoken_math.lexicon/README.md) | Stage 2 data: the spoken-math vocabulary. | neyvia |
| [backend.spoken_math.mixed](modules/backend.spoken_math.mixed/README.md) | Mixed prose and math ("auto" mode): find the math spans inside a spoken sentence. | neyvia |
| [backend.spoken_math.nodes](modules/backend.spoken_math.nodes/README.md) | Stage 4: the expression tree (AST) and its LaTeX. | neyvia |
| [backend.spoken_math.normalize](modules/backend.spoken_math.normalize/README.md) | Stage 1: normalise the heard words. | neyvia |
| [backend.spoken_math.parser](modules/backend.spoken_math.parser/README.md) | Stage 3: a precedence parser for spoken math (tokens -> AST). | neyvia |
| [backend.spoken_math.roles](modules/backend.spoken_math.roles/README.md) | Letter case by role: speech has no letter case, so the case comes from what each letter stands for. | neyvia |
| [backend.spoken_math.tokenize](modules/backend.spoken_math.tokenize/README.md) | Stage 2: turn normalised words into math tokens with the lexicon. | neyvia |
| [backend.stance_scene](modules/backend.stance_scene/README.md) | Sample Stance's HUD and Three.js render inputs after its animation callback. | neyvia |
| [backend.stance_watch](modules/backend.stance_watch/README.md) | Private headless watch for the bundled Stance fight, using the normal game HUD and inputs. | neyvia |
| [backend.state_recovery](modules/backend.state_recovery/README.md) | What Neyvia does when one of its own files on this computer is damaged. | neyvia |
| [backend.state_retention](modules/backend.state_retention/README.md) | How long Neyvia keeps its own working records, and what happens to them after that. | sidebar |
| [backend.storage_trouble](modules/backend.storage_trouble/README.md) | What Neyvia says when it cannot save: the disk is full, its folder may not be changed, the disk itself fails, or one of | neyvia |
| [backend.story_media](modules/backend.story_media/README.md) | Single HTTP byte ranges for authenticated chat clips, including Safari probes. | neyvia |
| [backend.story_summary_fill](modules/backend.story_summary_fill/README.md) | Write chat summaries in the background for the chats a person is likely to look at. | proofs |
| [backend.study_docs](modules/backend.study_docs/README.md) | Paul's study documents: the neyvia-study LaTeX class, Tectonic builds and outcome checks. | neyvia |
| [backend.sub_agent_receipts](modules/backend.sub_agent_receipts/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.subprocess_utils](modules/backend.subprocess_utils/README.md) | What ``errors="console"`` puts where a program's text is not UTF-8: the letters Windows meant. | neyvia |
| [backend.suite_report](modules/backend.suite_report/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.summary_meaning](modules/backend.summary_meaning/README.md) | Shared deterministic wording rules, also consumed by the browser. | proofs |
| [backend.summary_rules](modules/backend.summary_rules/README.md) | Part of proofs: Host contracts, isolated startup procedures, coverage and guarded test retirement. | proofs |
| [backend.summary_signals](modules/backend.summary_signals/README.md) | Recorded milestones shared by chat summaries. No generated paraphrases. | neyvia |
| [backend.support_bundle](modules/backend.support_bundle/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.system_audit](modules/backend.system_audit/README.md) | Cap optimistic feature scores until live operation proves them. | neyvia |
| [backend.system_prompt_favourites](modules/backend.system_prompt_favourites/README.md) | Favourite system prompts: save a Chat prompt under a name, find it again, switch to it in one click. | system-prompts |
| [backend.task_briefing](modules/backend.task_briefing/README.md) | Bounded, untrusted task history before the first step; no inline indexing. | neyvia |
| [backend.task_continuity](modules/backend.task_continuity/README.md) | Durable, bounded cross-device task resume checkpoints. | neyvia |
| [backend.task_feedback](modules/backend.task_feedback/README.md) | Terminal task feedback, shared by connected UI and workspace tools. | neyvia-core |
| [backend.task_loop](modules/backend.task_loop/README.md) | The task loop: every task Neyvia runs (Claude Code, Codex, Neyvia's own chat, Image Studio) teaches the next task of | task-loop |
| [backend.task_loop_backfill](modules/backend.task_loop_backfill/README.md) | Teach the task loop from Paul's existing Claude Code transcripts (~/.claude/projects), in the order things happened. | neyvia |
| [backend.task_memory](modules/backend.task_memory/README.md) | Private, repo-wide task episodes. Worktrees share the git common-dir identity. | neyvia |
| [backend.task_memory_backfill](modules/backend.task_memory_backfill/README.md) | Read-only historical miners and a resumable, private task-memory handoff. | neyvia |
| [backend.task_memory_distill](modules/backend.task_memory_distill/README.md) | Incremental, evidence-bound task distillation by the company the chat was with, and by no other. | neyvia |
| [backend.task_memory_maintenance](modules/backend.task_memory_maintenance/README.md) | Rate-limited, hidden local workers; completion checkpoints survive CLI exits. | neyvia |
| [backend.taste_budget](modules/backend.taste_budget/README.md) | Admission reservations and measured accounting for a finite taste run. | neyvia |
| [backend.taste_checks](modules/backend.taste_checks/README.md) | Deterministic page checks the C13 critic kept missing (taste.cl, section "deterministic page checks"). | neyvia |
| [backend.taste_context](modules/backend.taste_context/README.md) | Bounded C13 views. Raw source/reports remain durable; projections are not proof. | neyvia |
| [backend.taste_contracts](modules/backend.taste_contracts/README.md) | Host-owned observers for the C13 executable manual contracts. | neyvia |
| [backend.taste_episode_export](modules/backend.taste_episode_export/README.md) | Append provenance-bound taste episodes for the independently owned LAYA store. | neyvia |
| [backend.taste_fewshot](modules/backend.taste_fewshot/README.md) | Head-free, provenance-bound taste conditioning and selective calibration. | neyvia |
| [backend.taste_fewshot_contracts](modules/backend.taste_fewshot_contracts/README.md) | Real-data observations for the authored R12 Connected Language checks. | neyvia |
| [backend.taste_fusion](modules/backend.taste_fusion/README.md) | Sol concept/draft/final crops, Luna reading/repairs, one measured arm budget. | neyvia |
| [backend.taste_gate](modules/backend.taste_gate/README.md) | Host-owned C13 draft, rendered difference and targeted repair completion gate. | neyvia |
| [backend.taste_judge](modules/backend.taste_judge/README.md) | Frozen text judges; visual taste still requires an image critic. | neyvia |
| [backend.taste_judge_pair](modules/backend.taste_judge_pair/README.md) | One live pairwise taste entry point, proven separately for each medium. | neyvia |
| [backend.taste_labels](modules/backend.taste_labels/README.md) | Blind-vote labels with identity and quality kept apart (plan 20 C9/C13, ASTRA2 review section 2). | neyvia |
| [backend.taste_laya](modules/backend.taste_laya/README.md) | C13 routine advice only; no service start and no completion authority. | neyvia |
| [backend.taste_lens](modules/backend.taste_lens/README.md) | Rendered taste awareness for Neyvia Native. | neyvia |
| [backend.taste_memory](modules/backend.taste_memory/README.md) | Normal-use preferences and delivered facts, kept only in runtime state. | neyvia |
| [backend.taste_model](modules/backend.taste_model/README.md) | Metered, tool-free Luna image judgement and bounded targeted repair transport. | neyvia |
| [backend.taste_sources](modules/backend.taste_sources/README.md) | Verify claimed paper citations against primary DOI registration metadata. | neyvia |
| [backend.taste_spelling](modules/backend.taste_spelling/README.md) | Offline English/French Hunspell checks of rendered text. | neyvia |
| [backend.taste_vision](modules/backend.taste_vision/README.md) | Frozen local CLIP pixels with separate, reversible corrective/personal heads. | neyvia |
| [backend.team_contracts](modules/backend.team_contracts/README.md) | Offline contracts for neyvia.team.* (no model calls) and the local frame check a 'local' role runs. | neyvia |
| [backend.team_room](modules/backend.team_room/README.md) | Team: agents working live together in named roles on one shared board (neyvia.team.*). | team |
| [backend.team_tools](modules/backend.team_tools/README.md) | neyvia.team.* tools: start a team of agents in roles, read the shared board, post, direct, join, finish, check. | team |
| [backend.text_encoding](modules/backend.text_encoding/README.md) | How the letters of a person's text file are stored, so that a file is read as it is and saved back the same way. | neyvia |
| [backend.thunder_compute](modules/backend.thunder_compute/README.md) | Work with the user's existing Thunder Compute account through connected Chrome. | neyvia |
| [backend.time_zones](modules/backend.time_zones/README.md) | Named time zones ("Europe/Paris") on every computer. | neyvia |
| [backend.timer_reassessment](modules/backend.timer_reassessment/README.md) | One durable estimate review per revision, delivered to the same authorized chat. | neyvia |
| [backend.tool_corrections](modules/backend.tool_corrections/README.md) | Passive, conservative tool-choice lessons from ordinary chat turns. | neyvia |
| [backend.tool_discovery](modules/backend.tool_discovery/README.md) | Where command-line tools are, for Connections, chats and bridges alike. | neyvia |
| [backend.tool_doors](modules/backend.tool_doors/README.md) | Eleven doors instead of a thousand tools (15 Dec 2026). | neyvia |
| [backend.tool_factory](modules/backend.tool_factory/README.md) | Author, adapt, validate, and persist workspace-scoped N-E-Y-V-I-A tools. | neyvia |
| [backend.tool_fastpath](modules/backend.tool_fastpath/README.md) | Answer plain file reads, listings and program calls without starting a shell (night 40, plan idea 26). | neyvia |
| [backend.tool_feelings](modules/backend.tool_feelings/README.md) | How the tools felt: agents say, at the end of a working turn, what was confusing, slow, missing or misleading. | neyvia |
| [backend.tool_feelings_contracts](modules/backend.tool_feelings_contracts/README.md) | Executable contracts for how the tools felt (tool_feelings.py) and for agent tool noise (the skill generators). | neyvia |
| [backend.tool_intent](modules/backend.tool_intent/README.md) | One way into tools: say what you want, get a short ranked list of the right tools (night 40, plan idea 25). | neyvia |
| [backend.tool_manifest_registry](modules/backend.tool_manifest_registry/README.md) | Validated inventory for external tools that extend Neyvia capabilities. | neyvia |
| [backend.tool_map](modules/backend.tool_map/README.md) | Where every tool belongs, what discovery shows first, and one worked example for each tool (15 Dec 2026). | neyvia |
| [backend.tool_receipts](modules/backend.tool_receipts/README.md) | Where native tool receipts are kept, which calls need none, and how long each one stays. | neyvia |
| [backend.tool_repair](modules/backend.tool_repair/README.md) | Fast path and quiet repair for model tool calls (night 40, plan ideas 26 and 27). | neyvia |
| [backend.tool_update_question](modules/backend.tool_update_question/README.md) | Settings > Updates > "Ask me first": look for newer agent programs, ask one question, install only after a yes. | neyvia |
| [backend.trajectory_judge.__init__](modules/backend.trajectory_judge.__init__/README.md) | Non-gating trajectory checkpoints and asynchronous side judging for every connected runtime. | neyvia |
| [backend.trajectory_judge.admission](modules/backend.trajectory_judge.admission/README.md) | Deterministic admission for live progress assessments; it never invents a positive verdict. | neyvia |
| [backend.trajectory_judge.delivery](modules/backend.trajectory_judge.delivery/README.md) | Durable side-judge steers, delivered at an existing run's safe point without starting another turn. | neyvia |
| [backend.trajectory_judge.model](modules/backend.trajectory_judge.model/README.md) | A fresh tool-free judge call, selected from Neyvia's existing cheap Claude route. | neyvia |
| [backend.trajectory_judge.native_model](modules/backend.trajectory_judge.native_model/README.md) | One tool-free API request using an existing Neyvia Native connection profile and cheap route. | neyvia |
| [backend.trajectory_judge.quick](modules/backend.trajectory_judge.quick/README.md) | The judge's first look: local, instant and free. | neyvia |
| [backend.trajectory_judge.store](modules/backend.trajectory_judge.store/README.md) | Bounded durable judge ledger, not a second trajectory recorder. | neyvia |
| [backend.trajectory_judge.trajectory](modules/backend.trajectory_judge.trajectory/README.md) | Read the existing normalized provider transcript; never accept agent-supplied evidence. | neyvia |
| [backend.trajectory_judge_tools](modules/backend.trajectory_judge_tools/README.md) | Observational judge tools bound to the host's calling chat, never tool arguments. | neyvia |
| [backend.transition_memory](modules/backend.transition_memory/README.md) | Positive, scope-bound executable transitions backed by immutable journey receipts. | neyvia |
| [backend.trusted_folders](modules/backend.trusted_folders/README.md) | Folders the owner trusts once, so a Claude Code chat started in them never waits at "Do you trust this folder?". | proofs |
| [backend.turn_brief](modules/backend.turn_brief/README.md) | The turn brief: the host reads the person's message before the model does, and says what a careful reader sees. | neyvia |
| [backend.turn_brief_cases](modules/backend.turn_brief_cases/README.md) | Data in the neyvia.turn-brief.cases.v1 format. | neyvia |
| [backend.turn_clock](modules/backend.turn_clock/README.md) | A dated turn boundary shared by every connected agent route. | neyvia |
| [backend.turn_compartment](modules/backend.turn_compartment/README.md) | Persist a chat turn's runtime compartment as its own data plus a reference. | neyvia |
| [backend.turn_completion](modules/backend.turn_completion/README.md) | Current, deterministic completion evidence shared by OWN, SDK and connected turns. | neyvia |
| [backend.turn_completion_codex](modules/backend.turn_completion_codex/README.md) | Small connected-Codex lifecycle hooks for the shared completion gate. | turn-loop |
| [backend.turn_completion_journal](modules/backend.turn_completion_journal/README.md) | Run-bound native observations across the existing MCP process boundary. | neyvia |
| [backend.turn_loop](modules/backend.turn_loop/README.md) | Plan, act, check, repair: the coach's loop on every route (ideas 28, 31, 37 and 44). | memory |
| [backend.turn_loop_contracts](modules/backend.turn_loop_contracts/README.md) | Contracts for the plan-act-check-repair loop (turn_loop.py), run by the CL manual `turn-loop`. | neyvia |
| [backend.turn_messages](modules/backend.turn_messages/README.md) | Public message kinds are turn boundaries, independent of task verification. | neyvia |
| [backend.typing_prepare](modules/backend.typing_prepare/README.md) | While a person types in a chat: get that chat's project ready, without spending anything (plan 40 #34). | neyvia |
| [backend.ui_census](modules/backend.ui_census/README.md) | Count what a screen asks of the person looking at it: controls, unlabeled icons, small targets, text styles, fonts. | neyvia |
| [backend.ui_command_bus](modules/backend.ui_command_bus/README.md) | Durable backend-to-UI commands shared by the web service and model workers. | proofs |
| [backend.ui_graph](modules/backend.ui_graph/README.md) | Resident browser UI graph: normalized nodes, revisions, semantic hash, compact deltas. | neyvia |
| [backend.ui_observer](modules/backend.ui_observer/README.md) | Browser-first UI observation adapters (Playwright a11y preferred; CDP AX fallback). | neyvia |
| [backend.ui_tools](modules/backend.ui_tools/README.md) | Compact model-facing UI query tools (ui.find / ui.diff / ui.do / …). | neyvia |
| [backend.ui_visibility](modules/backend.ui_visibility/README.md) | What the owner renderer actually shows, joined to tool feedback. | neyvia |
| [backend.ultra_reasoning](modules/backend.ultra_reasoning/README.md) | Compile Ultra into a durable, deterministic mission contract. | neyvia |
| [backend.undo_file_guard](modules/backend.undo_file_guard/README.md) | Undo writes bound to the same file and folders for the entire compare/write interval. | neyvia |
| [backend.updater_contract](modules/backend.updater_contract/README.md) | Offline, fail-closed contract for signed Neyvia desktop updates. | neyvia |
| [backend.usage_report](modules/backend.usage_report/README.md) | Token and plan-usage analytics for the Usage pane (GET /api/ui/usage). | usage |
| [backend.usage_scan_cache](modules/backend.usage_scan_cache/README.md) | Private, disposable scan summaries. Only dates, identifiers and usage counts reach disk. | neyvia |
| [backend.use_count](modules/backend.use_count/README.md) | Count delivered facts that later appear in actions; no model judgement. | neyvia |
| [backend.venv_sync](modules/backend.venv_sync/README.md) | Keep Neyvia's managed Python environment in step with the bundled requirements. | neyvia |
| [backend.verification](modules/backend.verification/README.md) | ``path`` to stand between "..." in a shell line. A POSIX shell still reads $(...) and `...` there, and a project | neyvia |
| [backend.verification_ladder](modules/backend.verification_ladder/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.verified_operations](modules/backend.verified_operations/README.md) | Durable, authority-bound operations with observable verification. | neyvia |
| [backend.version_loop](modules/backend.version_loop/README.md) | Adapters for existing loops: snapshot, pause, preserve keepList, deliver best. | turn-loop |
| [backend.vfx_review](modules/backend.vfx_review/README.md) | Measure exported effect clips and expose visible event envelopes for the ears. | neyvia |
| [backend.vibe_suggestions](modules/backend.vibe_suggestions/README.md) | No description in the file yet (a backend file); see the neyvia manual. | neyvia |
| [backend.video_contracts](modules/backend.video_contracts/README.md) | Fast outcome contracts for rendered video (plan 22 style), plus a fixture that proves each one bites. | video |
| [backend.video_hyperframes](modules/backend.video_hyperframes/README.md) | Edit decision lists compiled to HyperFrames compositions, driven headless. | video |
| [backend.video_review](modules/backend.video_review/README.md) | Local review of time-keyed film evidence. Re-review changed event keys only. | neyvia |
| [backend.video_timeline](modules/backend.video_timeline/README.md) | Timestamped film observations. Pixel measurements use every presentation frame. | neyvia |
| [backend.video_tools](modules/backend.video_tools/README.md) | Return a small grayscale signature plus normalized brightness/contrast. | neyvia |
| [backend.view_marks](modules/backend.view_marks/README.md) | Paul's marks on a page he is looking at (plan 41 L4): a project preview at desktop or phone width, the same preview | browser |
| [backend.view_sides](modules/backend.view_sides/README.md) | Engine side and user side: one model for the Browser and Preview (plan 41 lane L4). | browser |
| [backend.visible_change](modules/backend.visible_change/README.md) | Compare the actual before/after pictures, including the action's target. | neyvia |
| [backend.visual_specifications](modules/backend.visual_specifications/README.md) | Persistent, provenance-bound visual specifications and deterministic edits. | neyvia |
| [backend.voice_reply](modules/backend.voice_reply/README.md) | Spoken replies for Talk mode (plan 40 idea 60): the agent's answer read aloud by a local voice. | mission-timeline |
| [backend.waiting_agents](modules/backend.waiting_agents/README.md) | Waiting on Paul: every agent keeps working sensibly when its question or approval gets no answer (19 Nov). | neyvia |
| [backend.waiting_agents_contracts](modules/backend.waiting_agents_contracts/README.md) | Contracts for waiting on the person (manuals/cl/agents.cl, chapter waiting-for-the-person, tool neyvia.waiting.contracts). | neyvia |
| [backend.warm_sessions](modules/backend.warm_sessions/README.md) | Bounded, project-local native interpreters; no shared permissions or task state. | neyvia |
| [backend.web_answer](modules/backend.web_answer/README.md) | A bounded, extractive fact lookup over the existing public search and documents. | neyvia |
| [backend.web_auth_sessions](modules/backend.web_auth_sessions/README.md) | Durable storage for web account sessions. | neyvia |
| [backend.web_backend](modules/backend.web_backend/README.md) | Deliver chat completion push out of band; delivery errors must not fail chat. | proofs |
| [backend.web_backend_cache](modules/backend.web_backend_cache/README.md) | Current facade policy and callbacks, supplied explicitly at each operation. | neyvia |
| [backend.web_backend_chat](modules/backend.web_backend_chat/README.md) | Chat routing, CLI transports and durable turn persistence. | memory |
| [backend.web_backend_http](modules/backend.web_backend_http/README.md) | Authenticated HTTP transport for the public backend facade. | proofs |
| [backend.web_backend_receipts](modules/backend.web_backend_receipts/README.md) | Current facade policy and callbacks, supplied explicitly at each operation. | neyvia |
| [backend.web_backend_serving](modules/backend.web_backend_serving/README.md) | Current facade policy and callbacks, supplied explicitly at each operation. | neyvia |
| [backend.web_backend_workspace](modules/backend.web_backend_workspace/README.md) | Current facade policy and callbacks, supplied explicitly at each operation. | neyvia |
| [backend.web_documents](modules/backend.web_documents/README.md) | Persistent immutable fetched documents, bounded continuations and grounded citations. | neyvia-core |
| [backend.web_push](modules/backend.web_push/README.md) | Send one message to a phone's own browser notifications, with what Neyvia already ships. | neyvia |
| [backend.web_push_sign_ins](modules/backend.web_push_sign_ins/README.md) | Whose phone messages end when a device is signed out. | neyvia |
| [backend.what_next](modules/backend.what_next/README.md) | What an agent does once a piece of work is done: one next move, from what this PC knows and what the agent says. | nightshift |
| [backend.window_delta](modules/backend.window_delta/README.md) | Spatial deltas in client pixels. Analysis uses an integer grid; OCR uses the original crop. | neyvia |
| [backend.windows_ios_compiler](modules/backend.windows_ios_compiler/README.md) | Hold the existing process lease through publication and durable check. | neyvia |
| [backend.windows_macos_compiler](modules/backend.windows_macos_compiler/README.md) | Universal AppKit/WKWebView web-export bundle, compiled on Windows. | neyvia |
| [backend.work_running](modules/backend.work_running/README.md) | What Neyvia is doing right now that an update would cut off: chat turns, missions, routines, app jobs, dictation, | neyvia |
| [backend.worker](modules/backend.worker/README.md) | Own the lifecycle merge, publication and persisted receipt check. | neyvia |
| [backend.worker_wall](modules/backend.worker_wall/README.md) | Walled workers: a child that tests, proves or builds gets its own state folder, ports and a stripped environment. | proofs |
| [backend.workflow_manuals](modules/backend.workflow_manuals/README.md) | Executable workflow adherence; measurements belong to host receipts, not prose. | workflows |
| [backend.workflow_panels](modules/backend.workflow_panels/README.md) | Freeze future workflow task data from local source, maths and render artifacts. | neyvia |
| [backend.working_memory](modules/backend.working_memory/README.md) | Durable, bounded working memory for long-running Neyvia missions. | neyvia |
| [backend.workspace_actions](modules/backend.workspace_actions/README.md) | Read one full receipt through its ID and retained hash, never a supplied path. | neyvia |
| [backend.workspace_git](modules/backend.workspace_git/README.md) | This chat's git changes for agents: workspace.git.status (read) and workspace.git.commit (writes a commit). | neyvia |
| [backend.workspace_intelligence](modules/backend.workspace_intelligence/README.md) | Artifact rationale, self-defending obligations, and executable handoffs. | neyvia |
| [backend.workspace_lines](modules/backend.workspace_lines/README.md) | Line-anchored edits, adapted from oh-my-pi's hashline mode (can1357/oh-my-pi, crates/pi-edit). | tools-depth |
| [backend.workspace_patches](modules/backend.workspace_patches/README.md) | Hash-bound character edits. Coordinates refer to the exact text of the read snapshot. | neyvia |
| [backend.x_following_sources](modules/backend.x_following_sources/README.md) | Raised when a source cannot provide truthful following or timeline data. | neyvia |
| [cadcraft](modules/cadcraft/README.md) | Agent-usable CadCraft (ArtCraft/storytold, an AutoCAD-style 2D CAD app) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | cadcraft |
| [configuration.addon_components](modules/configuration.addon_components/README.md) | Data in the neyvia.addon-components/v1 format. | neyvia |
| [configuration.addon_components.dictation.manifest](modules/configuration.addon_components.dictation.manifest/README.md) | Data in the neyvia.base-pack/v1 format. | neyvia |
| [configuration.addon_components.laya-weights.manifest](modules/configuration.addon_components.laya-weights.manifest/README.md) | Data in the neyvia.base-pack/v1 format. | neyvia |
| [configuration.addon_python](modules/configuration.addon_python/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.agent_course](modules/configuration.agent_course/README.md) | Data in the neyvia.agent-course.v1 format. | neyvia |
| [configuration.app_sdk.checklist.app](modules/configuration.app_sdk.checklist.app/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.app_sdk.checklist.index](modules/configuration.app_sdk.checklist.index/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.app_sdk.checklist.model](modules/configuration.app_sdk.checklist.model/README.md) | A shared checklist. | neyvia |
| [configuration.app_sdk.desktop.native](modules/configuration.app_sdk.desktop.native/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.app_sdk.expo.App](modules/configuration.app_sdk.expo.App/README.md) | One reducer across the device UI and agent bridge. | neyvia |
| [configuration.app_sdk.web.app](modules/configuration.app_sdk.web.app/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.app_sdk.web.index](modules/configuration.app_sdk.web.index/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.app_sdk.web.model](modules/configuration.app_sdk.web.model/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.app_sdk.web.sdk](modules/configuration.app_sdk.web.sdk/README.md) | Shared user/agent store. | neyvia |
| [configuration.app_sdk.web.sw](modules/configuration.app_sdk.web.sw/README.md) | Offline assets only; network-first prevents an old build masking a repair. | neyvia |
| [configuration.browser.manual.contract](modules/configuration.browser.manual.contract/README.md) | Data in the neyvia.manual.v1 format. | neyvia |
| [configuration.browser_goal_clauses](modules/configuration.browser_goal_clauses/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.c13-taste](modules/configuration.c13-taste/README.md) | Data in the neyvia.taste-policy.v1 format. | neyvia |
| [configuration.capability_packs](modules/configuration.capability_packs/README.md) | Data in the neyvia.capability_catalog.v1 format. | neyvia |
| [configuration.challenge_presets](modules/configuration.challenge_presets/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.cl_done_skills](modules/configuration.cl_done_skills/README.md) | Data in the neyvia.cl-done-skills.v1 format. | neyvia |
| [configuration.cl_skills.deliverables](modules/configuration.cl_skills.deliverables/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.cl_skills.no-slop](modules/configuration.cl_skills.no-slop/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.clip_recipes](modules/configuration.clip_recipes/README.md) | Data in the neyvia.clip-recipes.v1 format. | neyvia |
| [configuration.components](modules/configuration.components/README.md) | Data in the neyvia.components/v1 format. | neyvia |
| [configuration.connected_apps](modules/configuration.connected_apps/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.constitution](modules/configuration.constitution/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.contract_module_map](modules/configuration.contract_module_map/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.contract_path_policy](modules/configuration.contract_path_policy/README.md) | Data in the neyvia.contract-path-policy.v1 format. | neyvia |
| [configuration.cua-desktop-contract](modules/configuration.cua-desktop-contract/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.cua-everyday-tasks](modules/configuration.cua-everyday-tasks/README.md) | Data in the neyvia.c11f.everyday-tasks.v1 format. | neyvia |
| [configuration.design_bench.brands.ferry.brand](modules/configuration.design_bench.brands.ferry.brand/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_bench.brands.form.brand](modules/configuration.design_bench.brands.form.brand/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_bench.brands.spoke.brand](modules/configuration.design_bench.brands.spoke.brand/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_bench.briefs](modules/configuration.design_bench.briefs/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_bench.round4.brands.fennick.brand](modules/configuration.design_bench.round4.brands.fennick.brand/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_bench.round4.brands.kobo.brand](modules/configuration.design_bench.round4.brands.kobo.brand/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_bench.round4.brands.lattam.brand](modules/configuration.design_bench.round4.brands.lattam.brand/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_bench.round4.brands.okafor-brandt.brand](modules/configuration.design_bench.round4.brands.okafor-brandt.brand/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_bench.round4.briefs](modules/configuration.design_bench.round4.briefs/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_bench.round4.writer-reply](modules/configuration.design_bench.round4.writer-reply/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_coach](modules/configuration.design_coach/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.design_details](modules/configuration.design_details/README.md) | Data in the neyvia.design-details.v1 format. | neyvia |
| [configuration.gate-known-failures](modules/configuration.gate-known-failures/README.md) | Data in the neyvia.gate-known-failures.v1 format. | neyvia |
| [configuration.laya-ui-fixes.pdf-module-worker-fallback](modules/configuration.laya-ui-fixes.pdf-module-worker-fallback/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.laya-ui-fixes.pdf-plain-skeleton](modules/configuration.laya-ui-fixes.pdf-plain-skeleton/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.laya_lenses](modules/configuration.laya_lenses/README.md) | Data in the neyvia.laya.lenses.v1 format. | neyvia |
| [configuration.laya_ui_fix_library](modules/configuration.laya_ui_fix_library/README.md) | Data in the neyvia.laya-ui-fix-library.v1 format. | neyvia |
| [configuration.lesson_learning](modules/configuration.lesson_learning/README.md) | Data in the neyvia.lesson-learning.v1 format. | neyvia |
| [configuration.lesson_preferences](modules/configuration.lesson_preferences/README.md) | Data in the neyvia.lesson-preference-pairs.v1 format. | neyvia |
| [configuration.model_prices](modules/configuration.model_prices/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.modes](modules/configuration.modes/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.needs_ladder_replays](modules/configuration.needs_ladder_replays/README.md) | Data in the neyvia.needs_ladder.replays.v1 format. | neyvia |
| [configuration.neyvia_application_surface_schema](modules/configuration.neyvia_application_surface_schema/README.md) | An optional, bounded desktop/web surface declared inside a Fluxio app capability manifest as application_surface. | neyvia |
| [configuration.neyvia_apps](modules/configuration.neyvia_apps/README.md) | Data in the neyvia.apps.v1 format. | neyvia |
| [configuration.neyvia_behavior_capsules](modules/configuration.neyvia_behavior_capsules/README.md) | Workspace-owned overrides and additions for Neyvia Native behavior capsules. | neyvia |
| [configuration.neyvia_browser_authority](modules/configuration.neyvia_browser_authority/README.md) | Data in the neyvia.browser-authority.v1 format. | neyvia |
| [configuration.neyvia_chat](modules/configuration.neyvia_chat/README.md) | Data in the neyvia.encrypted-chat-config/v1 format. | neyvia |
| [configuration.neyvia_context_policy](modules/configuration.neyvia_context_policy/README.md) | Data in the neyvia.context-policy.v1 format. | neyvia |
| [configuration.neyvia_dependency_inventory_policy](modules/configuration.neyvia_dependency_inventory_policy/README.md) | Data in the neyvia.dependency-inventory-policy/v1 format. | neyvia |
| [configuration.neyvia_design_language](modules/configuration.neyvia_design_language/README.md) | Data in the neyvia.design-language.v1 format. | neyvia |
| [configuration.neyvia_folder_sync](modules/configuration.neyvia_folder_sync/README.md) | Data in the neyvia.folder-sync-config/v1 format. | neyvia |
| [configuration.neyvia_install_profiles](modules/configuration.neyvia_install_profiles/README.md) | Data in the neyvia.install-profiles/v1 format. | neyvia |
| [configuration.neyvia_manuals](modules/configuration.neyvia_manuals/README.md) | Data in the neyvia.manual-index.v2 format. | neyvia |
| [configuration.neyvia_marketplace_apps](modules/configuration.neyvia_marketplace_apps/README.md) | Data in the neyvia.marketplace-app-catalog/v1 format. | neyvia |
| [configuration.neyvia_marketplace_toolchain](modules/configuration.neyvia_marketplace_toolchain/README.md) | Data in the neyvia.marketplace-toolchain/v1 format. | neyvia |
| [configuration.neyvia_mesh](modules/configuration.neyvia_mesh/README.md) | Data in the neyvia.mesh-config/v1 format. | neyvia |
| [configuration.neyvia_module_manifest_schema](modules/configuration.neyvia_module_manifest_schema/README.md) | Neyvia Module Manifest | neyvia |
| [configuration.neyvia_nearby_send](modules/configuration.neyvia_nearby_send/README.md) | Data in the neyvia.nearby-send-config/v1 format. | neyvia |
| [configuration.neyvia_onboarding](modules/configuration.neyvia_onboarding/README.md) | Data in the neyvia.onboarding-catalog/v1 format. | neyvia |
| [configuration.neyvia_p2p_cache](modules/configuration.neyvia_p2p_cache/README.md) | Data in the neyvia.p2p-cache-config/v1 format. | neyvia |
| [configuration.neyvia_performance_budgets](modules/configuration.neyvia_performance_budgets/README.md) | Release gate budgets tightened after the 2026-07-24 G4 production split. | neyvia |
| [configuration.neyvia_remote](modules/configuration.neyvia_remote/README.md) | Explicit loopback remote-control proof services; production still requires an enabled owner session and tailnet transport. | neyvia |
| [configuration.neyvia_runtime_stack](modules/configuration.neyvia_runtime_stack/README.md) | Data in the neyvia.runtime-stack/v1 format. | neyvia |
| [configuration.neyvia_skill_capsules](modules/configuration.neyvia_skill_capsules/README.md) | Optional workspace-owned executable contracts layered over human-readable skills. | neyvia |
| [configuration.neyvia_tool_doors](modules/configuration.neyvia_tool_doors/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.neyvia_tool_examples](modules/configuration.neyvia_tool_examples/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.neyvia_tool_map](modules/configuration.neyvia_tool_map/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.neyvia_updater](modules/configuration.neyvia_updater/README.md) | Data in the neyvia.updater-policy/v1 format. | neyvia |
| [configuration.nightshift.manual.contract](modules/configuration.nightshift.manual.contract/README.md) | Data in the neyvia.manual.v1 format. | neyvia |
| [configuration.ocr_benchmark_manifest.sample](modules/configuration.ocr_benchmark_manifest.sample/README.md) | Coverage manifest only. | neyvia |
| [configuration.ocr_benchmark_manifest.schema](modules/configuration.ocr_benchmark_manifest.schema/README.md) | Neyvia deterministic OCR benchmark manifest | neyvia |
| [configuration.ocr_model_candidates](modules/configuration.ocr_model_candidates/README.md) | Data in the neyvia.ocr_model_candidates.v1 format. | neyvia |
| [configuration.onboarding_packs](modules/configuration.onboarding_packs/README.md) | Data in the neyvia.onboarding-pack-deliveries/v1 format. | neyvia |
| [configuration.onboarding_packs.pack.android-lab.manifest](modules/configuration.onboarding_packs.pack.android-lab.manifest/README.md) | Pinned upstream source artifacts; incomplete runtime delivery. | neyvia |
| [configuration.onboarding_packs.pack.developer-toolchains.manifest](modules/configuration.onboarding_packs.pack.developer-toolchains.manifest/README.md) | Pinned upstream source artifacts; incomplete runtime delivery. | neyvia |
| [configuration.onboarding_packs.pack.documents-office.manifest](modules/configuration.onboarding_packs.pack.documents-office.manifest/README.md) | Pinned upstream source artifacts; incomplete runtime delivery. | neyvia |
| [configuration.onboarding_packs.pack.media-creative.manifest](modules/configuration.onboarding_packs.pack.media-creative.manifest/README.md) | The existing Craft apps provide image, vector, audio, video and publishing work. | neyvia |
| [configuration.onboarding_packs.pack.mesh-control-plane.manifest](modules/configuration.onboarding_packs.pack.mesh-control-plane.manifest/README.md) | Pinned upstream source artifacts; incomplete runtime delivery. | neyvia |
| [configuration.onboarding_packs.pack.models-gpu.manifest](modules/configuration.onboarding_packs.pack.models-gpu.manifest/README.md) | Pinned upstream source artifacts; incomplete runtime delivery. | neyvia |
| [configuration.onboarding_packs.pack.ocr-local.manifest](modules/configuration.onboarding_packs.pack.ocr-local.manifest/README.md) | Pinned upstream source artifacts; incomplete runtime delivery. | neyvia |
| [configuration.pandoc_filters.neyvia_docx_layout](modules/configuration.pandoc_filters.neyvia_docx_layout/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.personas](modules/configuration.personas/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.profiles](modules/configuration.profiles/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.proof-coverage-revalidation](modules/configuration.proof-coverage-revalidation/README.md) | Data in the neyvia.proofs.revalidation.v1 format. | neyvia |
| [configuration.proofs-d-scope](modules/configuration.proofs-d-scope/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.reference_documents.neyvia-pandoc-reference](modules/configuration.reference_documents.neyvia-pandoc-reference/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.release_files](modules/configuration.release_files/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.scroll-study-pack.schema](modules/configuration.scroll-study-pack.schema/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.scroll-study-prices](modules/configuration.scroll-study-prices/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.scroll-study-procedures](modules/configuration.scroll-study-procedures/README.md) | Data in the neyvia.scroll-procedures.v1 format. | neyvia |
| [configuration.settings.manual.contract](modules/configuration.settings.manual.contract/README.md) | Data in the neyvia.manual.v1 format. | neyvia |
| [configuration.skills](modules/configuration.skills/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.tool-intent-examples](modules/configuration.tool-intent-examples/README.md) | No description in the file yet (a configuration file); see the neyvia manual. | neyvia |
| [configuration.tool_suite_lock](modules/configuration.tool_suite_lock/README.md) | Data in the neyvia.tool_suite_lock.v1 format. | neyvia |
| [configuration.user_profile](modules/configuration.user_profile/README.md) | Data in the neyvia.user-profile.v1 format. | neyvia |
| [configuration.workflows.craft-launch-film](modules/configuration.workflows.craft-launch-film/README.md) | One brief through four of your own Craft apps, each output judged by LAYA before the next app uses it: WordCraft writes the script (real Heading styles, a scene list, a timing table), DeckCraft turns it into slides on real layouts, SoundCra | neyvia |
| [configuration.workflows.film-cut-title](modules/configuration.workflows.film-cut-title/README.md) | Hand real clips to your own FilmCraft copy: place each clip's in/out on a new 1080p sequence, cut a span out with razor + ripple delete, add a centred title, export H.264, check the export with ffprobe against the sequence (streams, size, f | neyvia |
| [configuration.workflows.fix-failing-contract](modules/configuration.workflows.fix-failing-contract/README.md) | Look at the weaknesses normal use has shown, store a Night Shift repair task bound to the named CL contracts of a proof area (a worker must make them pass; Night Shift verifies by running them), and read the board back. | neyvia |
| [configuration.workflows.game-asset-pack](modules/configuration.workflows.game-asset-pack/README.md) | A matching set of game assets from one subject and style: an icon set with a manifest, a hero image climbed toward a goal, and a 3D model with GLB/OBJ, all listed in one pack file. | neyvia |
| [configuration.workflows.mod-craft-assets](modules/configuration.workflows.mod-craft-assets/README.md) | Make a mod's art with your own Craft apps and load it in a real game: PhotoCraft turns the image open in Image Studio (or a named image) into a power-of-two texture with a layered PSD kept, VectorCraft draws a transparent inventory icon, Ef | neyvia |
| [configuration.workflows.photo-layered-edit](modules/configuration.workflows.photo-layered-edit/README.md) | Hand the image open in Image Studio to your own PhotoCraft copy: a blurred copy layer, a Hue/Saturation adjustment layer and a type layer, saved as PSD; PhotoCraft re-opens the PSD and Neyvia reads its layers itself. | neyvia |
| [configuration.workflows.reverse-engineer-app](modules/configuration.workflows.reverse-engineer-app/README.md) | Identify a local app or game from its bytes, detect its engine and modding surface, run a read-only security scan, list what stays unknown, and export every Evidence record as one JSON bundle. | neyvia |
| [connector.android](modules/connector.android/README.md) | Game development integration described by game-dev.cl for Android. | game-dev |
| [connector.blender](modules/connector.blender/README.md) | Game development integration described by game-dev.cl for Blender. | game-dev |
| [connector.godot](modules/connector.godot/README.md) | Game development integration described by game-dev.cl for Godot. | game-dev |
| [connector.roblox](modules/connector.roblox/README.md) | Game development integration described by game-dev.cl for Roblox. | game-dev |
| [connector.unity](modules/connector.unity/README.md) | Game development integration described by game-dev.cl for Unity. | game-dev |
| [craft](modules/craft/README.md) | The ArtCraft Craft suite (storytold: FilmCraft, PhotoCraft, WordCraft, PdfCraft, VectorCraft, LightCraft, DesignCraft, EffectCraft, GridCraft, CadCraft, DeckCraft, SoundCraft, FigCraft) from your own copies: link and check them in one place. | craft |
| [deckcraft](modules/deckcraft/README.md) | Agent-usable DeckCraft (ArtCraft/storytold, a PowerPoint-style slide editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | deckcraft |
| [designcraft](modules/designcraft/README.md) | Agent-usable DesignCraft (ArtCraft/storytold, an InDesign-style page layout app) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | designcraft |
| [desktop-native.Cargo](modules/desktop-native.Cargo/README.md) | Neyvia supervised intelligence ecosystem desktop shell | neyvia |
| [desktop-native.Info](modules/desktop-native.Info/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.browser-proof.conf](modules/desktop-native.browser-proof.conf/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.build](modules/desktop-native.build/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.build_frontend_guard](modules/desktop-native.build_frontend_guard/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.capabilities.default](modules/desktop-native.capabilities.default/README.md) | enables the default permissions | neyvia |
| [desktop-native.capabilities.desktop](modules/desktop-native.capabilities.desktop/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.examples.verify_updater_signature](modules/desktop-native.examples.verify_updater_signature/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.icons.android.mipmap-anydpi-v26.ic_launcher](modules/desktop-native.icons.android.mipmap-anydpi-v26.ic_launcher/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.icons.android.values.ic_launcher_background](modules/desktop-native.icons.android.values.ic_launcher_background/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.installer-budget](modules/desktop-native.installer-budget/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.mac-runtime](modules/desktop-native.mac-runtime/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.mac.app](modules/desktop-native.mac.app/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.mac.neyvia](modules/desktop-native.mac.neyvia/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.mac.runtime](modules/desktop-native.mac.runtime/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.proof-ui.index](modules/desktop-native.proof-ui.index/README.md) | Neyvia T20 native proof | neyvia |
| [desktop-native.src.app_update](modules/desktop-native.src.app_update/README.md) | New releases of this app. | neyvia |
| [desktop-native.src.base_pack](modules/desktop-native.src.base_pack/README.md) | Python-free, signed file-list installation. | neyvia |
| [desktop-native.src.base_pack_bridge](modules/desktop-native.src.base_pack_bridge/README.md) | Native bootstrap IPC. | neyvia |
| [desktop-native.src.browser_local_mac](modules/desktop-native.src.browser_local_mac/README.md) | A navigation delegate sees page loads, but not a page's images, scripts or styles. | neyvia |
| [desktop-native.src.browser_mac](modules/desktop-native.src.browser_mac/README.md) | What WebKit asks about a page in Neyvia's browser and the web view library leaves out (macOS): which frame of the page goes to an address, why a page did not open, and the page's own questions (`alert`, `confirm`, `prompt`). | neyvia |
| [desktop-native.src.browser_popup](modules/desktop-native.src.browser_popup/README.md) | What a page in Neyvia's browser gets when it opens a window (`window.open`, a link for a new window). | neyvia |
| [desktop-native.src.browser_projection](modules/desktop-native.src.browser_projection/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.src.browser_runtime](modules/desktop-native.src.browser_runtime/README.md) | Owned child WebView2 tabs. | neyvia |
| [desktop-native.src.browser_shield](modules/desktop-native.src.browser_shield/README.md) | Neyvia shield, page side: ad slots hidden and YouTube's ads skipped. | neyvia |
| [desktop-native.src.desktop_recovery](modules/desktop-native.src.desktop_recovery/README.md) | Injected by the native shell after every navigation. | neyvia |
| [desktop-native.src.desktop_start](modules/desktop-native.src.desktop_start/README.md) | The first moments of the desktop program: the search path a Mac gives it, its log, and a window that cannot open. | neyvia |
| [desktop-native.src.desktop_update](modules/desktop-native.src.desktop_update/README.md) | Replace only this executable, after the owner accepts. | neyvia |
| [desktop-native.src.lib](modules/desktop-native.src.lib/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.src.main](modules/desktop-native.src.main/README.md) | Prevents additional console window on Windows in release, DO NOT REMOVE!! | neyvia |
| [desktop-native.src.pc_service](modules/desktop-native.src.pc_service/README.md) | Starting the PC service, keeping it running, and telling the person when it does not start. | neyvia |
| [desktop-native.src.private_mac](modules/desktop-native.src.private_mac/README.md) | Private owner edition. | neyvia |
| [desktop-native.src.runtime_env](modules/desktop-native.src.runtime_env/README.md) | Resolution and bootstrap of the Python backend runtime that Neyvia depends on. | neyvia |
| [desktop-native.src.service_owner](modules/desktop-native.src.service_owner/README.md) | Whose program answers on Neyvia's port. | neyvia |
| [desktop-native.src.service_stop](modules/desktop-native.src.service_stop/README.md) | Ending the PC service for good: "Quit and stop agents" in the tray, and removing Neyvia from a Windows PC. | neyvia |
| [desktop-native.src.window_drops](modules/desktop-native.src.window_drops/README.md) | Run by window_drops.rs in Neyvia's own window. | neyvia |
| [desktop-native.tauri.ci-unsigned.conf](modules/desktop-native.tauri.ci-unsigned.conf/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.tauri.conf](modules/desktop-native.tauri.conf/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.tauri.mac-app.conf](modules/desktop-native.tauri.mac-app.conf/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.tauri.private-mac.conf](modules/desktop-native.tauri.private-mac.conf/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.tauri.slim.conf](modules/desktop-native.tauri.slim.conf/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.windows.installer-hooks](modules/desktop-native.windows.installer-hooks/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [desktop-native.windows.tests](modules/desktop-native.windows.tests/README.md) | No description in the file yet (a desktop-native file); see the neyvia manual. | neyvia |
| [effectcraft](modules/effectcraft/README.md) | Agent-usable EffectCraft (ArtCraft/storytold, an After Effects-style compositor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | effectcraft |
| [figcraft](modules/figcraft/README.md) | Agent-usable FigCraft (ArtCraft/storytold, a Figma-style interface design app) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | figcraft |
| [filmcraft](modules/filmcraft/README.md) | Agent-usable FilmCraft (ArtCraft/storytold, a Premiere-style video editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | filmcraft |
| [gamedev.blender.laya3d_background](modules/gamedev.blender.laya3d_background/README.md) | Private Blender bridge host and native labelled contract fixtures. | neyvia |
| [gamedev.blender.neyvia_bridge.__init__](modules/gamedev.blender.neyvia_bridge.__init__/README.md) | Blender-native scene bridge; networking never calls bpy from its worker. | neyvia |
| [gamedev.blender.neyvia_bridge.hull_math](modules/gamedev.blender.neyvia_bridge.hull_math/README.md) | One weak-perspective camera and silhouette-carving definition (numpy only, no bpy). | neyvia |
| [gamedev.blender.neyvia_bridge.mesh_quality](modules/gamedev.blender.neyvia_bridge.mesh_quality/README.md) | Blender observations and named operations for the shared Plan 23 Scene core. | neyvia |
| [gamedev.blender.neyvia_bridge.shape_program](modules/gamedev.blender.neyvia_bridge.shape_program/README.md) | Execute the bounded CL shape vocabulary, without Python eval or external generators. | neyvia |
| [gamedev.blender.neyvia_bridge.view_geometry](modules/gamedev.blender.neyvia_bridge.view_geometry/README.md) | One camera definition for native rendering and silhouette-cone construction. | neyvia |
| [gamedev.blender.neyvia_bridge.visual_hull](modules/gamedev.blender.neyvia_bridge.visual_hull/README.md) | Bounded local inverse graphics: carve a voxel grid with fitted-camera silhouettes. | neyvia |
| [gamedev.blender.neyvia_model3d](modules/gamedev.blender.neyvia_model3d/README.md) | Build a Neyvia shape program into a game-ready asset, headless. | image-studio |
| [gamedev.browser](modules/gamedev.browser/README.md) | Neyvia 3D Studio | game-dev |
| [gamedev.build-manual](modules/gamedev.build-manual/README.md) | Regenerate only T12's authored executable manual from registered schemas. | neyvia |
| [gamedev.call](modules/gamedev.call/README.md) | CLI access to the same owner-authenticated APIs; credentials never printed. | game-dev |
| [gamedev.godot.addons.neyvia_bridge.client](modules/gamedev.godot.addons.neyvia_bridge.client/README.md) | Part of game-dev: Native game editor bridges, exact sessions, durable action receipts and checked glTF assets. | game-dev |
| [gamedev.godot.addons.neyvia_bridge.plugin](modules/gamedev.godot.addons.neyvia_bridge.plugin/README.md) | Part of game-dev: Native game editor bridges, exact sessions, durable action receipts and checked glTF assets. | game-dev |
| [gamedev.godot.addons.neyvia_bridge.runtime](modules/gamedev.godot.addons.neyvia_bridge.runtime/README.md) | Part of game-dev: Native game editor bridges, exact sessions, durable action receipts and checked glTF assets. | game-dev |
| [gamedev.godot.addons.neyvia_bridge.scene_observer](modules/gamedev.godot.addons.neyvia_bridge.scene_observer/README.md) | Part of game-dev: Native game editor bridges, exact sessions, durable action receipts and checked glTF assets. | game-dev |
| [gamedev.native-scene](modules/gamedev.native-scene/README.md) | Native semantic harness, explicitly Babylon NullEngine (no WebGL/UI claim). | game-dev |
| [gamedev.package](modules/gamedev.package/README.md) | No description in the file yet (a gamedev file); see the neyvia manual. | neyvia |
| [gamedev.roblox.NeyviaAutotest.plugin](modules/gamedev.roblox.NeyviaAutotest.plugin/README.md) | Part of roblox: Roblox Studio: .rbxlx/.rbxmx read and written by Neyvia, Luau checks, Rojo-named round trips, reachability, LAYA tuning repair, playtests through the Studio plugin. | roblox |
| [gamedev.roblox.NeyviaGameDevBridge.plugin](modules/gamedev.roblox.NeyviaGameDevBridge.plugin/README.md) | No description in the file yet (a gamedev file); see the neyvia manual. | neyvia |
| [gamedev.scene-runtime](modules/gamedev.scene-runtime/README.md) | Shared Babylon implementation: browser uses Engine; native proof uses NullEngine. | game-dev |
| [gamedev.unity.Editor.Neyvia.GameDev.Editor](modules/gamedev.unity.Editor.Neyvia.GameDev.Editor/README.md) | No description in the file yet (a gamedev file); see the neyvia manual. | neyvia |
| [gamedev.unity.Editor.NeyviaGameDevBridge](modules/gamedev.unity.Editor.NeyviaGameDevBridge/README.md) | Part of game-dev: Native game editor bridges, exact sessions, durable action receipts and checked glTF assets. | game-dev |
| [gamedev.unity.Editor.NeyviaGlbImporter](modules/gamedev.unity.Editor.NeyviaGlbImporter/README.md) | Part of game-dev: Native game editor bridges, exact sessions, durable action receipts and checked glTF assets. | game-dev |
| [gamedev.unity.Editor.NeyviaJob](modules/gamedev.unity.Editor.NeyviaJob/README.md) | Part of game-dev: Native game editor bridges, exact sessions, durable action receipts and checked glTF assets. | game-dev |
| [gamedev.unity.Editor.NeyviaSceneObserver](modules/gamedev.unity.Editor.NeyviaSceneObserver/README.md) | Part of game-dev: Native game editor bridges, exact sessions, durable action receipts and checked glTF assets. | game-dev |
| [gamedev.unity.package](modules/gamedev.unity.package/README.md) | Authenticated project-local editor operations; no remote code evaluation. | neyvia |
| [gamedev.validate-asset](modules/gamedev.validate-asset/README.md) | The official Khronos validator plus confined, bounded resource resolution. | game-dev |
| [gridcraft](modules/gridcraft/README.md) | Agent-usable GridCraft (ArtCraft/storytold, an Excel-style spreadsheet) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | gridcraft |
| [hello-module](modules/hello-module/README.md) | Build a personal greeting through a small agent-callable optional mod. | hello-module |
| [hyperframes](modules/hyperframes/README.md) | Agent-usable HyperFrames (HeyGen, Apache-2.0): lint, observe the timeline, render headless to MP4 with outcome contracts, snapshot frames and run the Studio privately. | hyperframes |
| [laya-video](modules/laya-video/README.md) | LAYA edits video by itself: a CL brief becomes a first draft from real captures, the shared Scene core judges the rendered file and keeps only fixes that remove findings; A/B votes become personal taste episodes. | laya-video |
| [lightcraft](modules/lightcraft/README.md) | Agent-usable LightCraft (ArtCraft/storytold, a Lightroom-style photo developer) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | lightcraft |
| [manual.C7e-artifact-manual](modules/manual.C7e-artifact-manual/README.md) | Executable manual: Generated artifact-manual cases with strict family pass, source freshness and receipt integrity. | C7e-artifact-manual |
| [manual.C7e-c7d-adapters](modules/manual.C7e-c7d-adapters/README.md) | Executable manual: Generated c7d-adapters cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-adapters |
| [manual.C7e-c7d-control](modules/manual.C7e-c7d-control/README.md) | Executable manual: Generated c7d-control cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-control |
| [manual.C7e-c7d-control-completion](modules/manual.C7e-c7d-control-completion/README.md) | Executable manual: Generated c7d-control-completion cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-control-completion |
| [manual.C7e-c7d-desktop](modules/manual.C7e-c7d-desktop/README.md) | Executable manual: Generated c7d-desktop cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-desktop |
| [manual.C7e-c7d-engine](modules/manual.C7e-c7d-engine/README.md) | Executable manual: Generated c7d-engine cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-engine |
| [manual.C7e-c7d-native-commands](modules/manual.C7e-c7d-native-commands/README.md) | Executable manual: Generated c7d-native-commands cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-native-commands |
| [manual.C7e-c7d-projection](modules/manual.C7e-c7d-projection/README.md) | Executable manual: Generated c7d-projection cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-projection |
| [manual.C7e-c7d-provider-marks](modules/manual.C7e-c7d-provider-marks/README.md) | Executable manual: Generated c7d-provider-marks cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-provider-marks |
| [manual.C7e-c7d-providers](modules/manual.C7e-c7d-providers/README.md) | Executable manual: Generated c7d-providers cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-providers |
| [manual.C7e-c7d-rendered](modules/manual.C7e-c7d-rendered/README.md) | Executable manual: Generated c7d-rendered cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-rendered |
| [manual.C7e-c7d-ui](modules/manual.C7e-c7d-ui/README.md) | Executable manual: Generated c7d-ui cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-ui |
| [manual.C7e-c7d-ui-control](modules/manual.C7e-c7d-ui-control/README.md) | Executable manual: Generated c7d-ui-control cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-ui-control |
| [manual.C7e-c7d-ui-settings](modules/manual.C7e-c7d-ui-settings/README.md) | Executable manual: Generated c7d-ui-settings cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-ui-settings |
| [manual.C7e-c7d-verification](modules/manual.C7e-c7d-verification/README.md) | Executable manual: Generated c7d-verification cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-verification |
| [manual.C7e-c7d-wz](modules/manual.C7e-c7d-wz/README.md) | Executable manual: Generated c7d-wz cases with strict family pass, source freshness and receipt integrity. | C7e-c7d-wz |
| [manual.C7e-capabilities](modules/manual.C7e-capabilities/README.md) | Executable manual: Generated capabilities cases with strict family pass, source freshness and receipt integrity. | C7e-capabilities |
| [manual.C7e-capability-completion](modules/manual.C7e-capability-completion/README.md) | Executable manual: Generated capability-completion cases with strict family pass, source freshness and receipt integrity. | C7e-capability-completion |
| [manual.C7e-capability-models](modules/manual.C7e-capability-models/README.md) | Executable manual: Generated capability-models cases with strict family pass, source freshness and receipt integrity. | C7e-capability-models |
| [manual.C7e-chat-shell](modules/manual.C7e-chat-shell/README.md) | Executable manual: Generated chat-shell cases with strict family pass, source freshness and receipt integrity. | C7e-chat-shell |
| [manual.C7e-control](modules/manual.C7e-control/README.md) | Executable manual: Generated control cases with strict family pass, source freshness and receipt integrity. | C7e-control |
| [manual.C7e-control-remaining](modules/manual.C7e-control-remaining/README.md) | Executable manual: Generated control-remaining cases with strict family pass, source freshness and receipt integrity. | C7e-control-remaining |
| [manual.C7e-core](modules/manual.C7e-core/README.md) | Executable manual: Generated core cases with strict family pass, source freshness and receipt integrity. | C7e-core |
| [manual.C7e-engine](modules/manual.C7e-engine/README.md) | Executable manual: Generated engine cases with strict family pass, source freshness and receipt integrity. | C7e-engine |
| [manual.C7e-frontend](modules/manual.C7e-frontend/README.md) | Executable manual: Generated frontend cases with strict family pass and current source checks. | C7e-frontend |
| [manual.C7e-host-actions-completion](modules/manual.C7e-host-actions-completion/README.md) | Executable manual: Generated host-actions-completion cases with strict family pass, source freshness and receipt integrity. | C7e-host-actions-completion |
| [manual.C7e-host-runtime](modules/manual.C7e-host-runtime/README.md) | Executable manual: Generated host-runtime cases with strict family pass, source freshness and receipt integrity. | C7e-host-runtime |
| [manual.C7e-local](modules/manual.C7e-local/README.md) | Executable manual: Generated local cases with strict family pass, source freshness and receipt integrity. | C7e-local |
| [manual.C7e-local-completion](modules/manual.C7e-local-completion/README.md) | Executable manual: Generated local-completion cases with strict family pass, source freshness and receipt integrity. | C7e-local-completion |
| [manual.C7e-mission-completion](modules/manual.C7e-mission-completion/README.md) | Executable manual: Generated mission-completion cases with strict family pass, source freshness and receipt integrity. | C7e-mission-completion |
| [manual.C7e-missions](modules/manual.C7e-missions/README.md) | Executable manual: Generated missions cases with strict family pass, source freshness and receipt integrity. | C7e-missions |
| [manual.C7e-mobile](modules/manual.C7e-mobile/README.md) | Executable manual: Generated mobile cases with strict family pass, source freshness and receipt integrity. | C7e-mobile |
| [manual.C7e-models](modules/manual.C7e-models/README.md) | Executable manual: Generated models cases with strict family pass, source freshness and receipt integrity. | C7e-models |
| [manual.C7e-native](modules/manual.C7e-native/README.md) | Executable manual: Generated native cases with strict family pass, source freshness and receipt integrity. | C7e-native |
| [manual.C7e-native-completion](modules/manual.C7e-native-completion/README.md) | Executable manual: Generated native-completion cases with strict family pass, source freshness and receipt integrity. | C7e-native-completion |
| [manual.C7e-preferences-skills](modules/manual.C7e-preferences-skills/README.md) | Executable manual: Generated preferences-skills cases with strict family pass and current source checks. | C7e-preferences-skills |
| [manual.C7e-providers](modules/manual.C7e-providers/README.md) | Executable manual: Generated providers cases with strict family pass, source freshness and receipt integrity. | C7e-providers |
| [manual.C7e-pure](modules/manual.C7e-pure/README.md) | Executable manual: Generated pure cases with strict family pass and current source checks. | C7e-pure |
| [manual.C7e-scheduler](modules/manual.C7e-scheduler/README.md) | Executable manual: Generated scheduler cases with strict family pass, source freshness and receipt integrity. | C7e-scheduler |
| [manual.C7e-session-completion](modules/manual.C7e-session-completion/README.md) | Executable manual: Generated session-completion cases with strict family pass, source freshness and receipt integrity. | C7e-session-completion |
| [manual.C7e-sessions](modules/manual.C7e-sessions/README.md) | Executable manual: Generated sessions cases with strict family pass, source freshness and receipt integrity. | C7e-sessions |
| [manual.C7e-surfaces](modules/manual.C7e-surfaces/README.md) | Executable manual: Generated surfaces cases with strict family pass, source freshness and receipt integrity. | C7e-surfaces |
| [manual.C7e-ui-planning-local](modules/manual.C7e-ui-planning-local/README.md) | Executable manual: Generated ui-planning-local cases with strict family pass, source freshness and receipt integrity. | C7e-ui-planning-local |
| [manual.C7e-ui-remaining](modules/manual.C7e-ui-remaining/README.md) | Executable manual: Generated ui-remaining cases with strict family pass and current source checks. | C7e-ui-remaining |
| [manual.adaptive-work](modules/manual.adaptive-work/README.md) | Executable manual: Persist focus, problems and constraints under one work identity with exact revision checks. | adaptive-work |
| [manual.agent-view](modules/manual.agent-view/README.md) | Executable manual: Watch and steer agents on their own surfaces: live mirror, comments bound to a frame or step, time-lapse. | agent-view |
| [manual.agents](modules/manual.agents/README.md) | Executable manual: Agents dashboard, checklists and plan limits. | agents |
| [manual.antigravity](modules/manual.antigravity/README.md) | Executable manual: Gemini on the Google AI Pro/Ultra subscription through Google's official Antigravity ACP agent, off until the person accepts the stated risk. | antigravity |
| [manual.app-sdk](modules/manual.app-sdk/README.md) | Executable manual: CL1.1 app generation, shared state/actions, Mobile preview, offline builds and fresh running-app completion gates. | app-sdk |
| [manual.art](modules/manual.art/README.md) | Executable manual: Measured art direction on any frame: two-value read, squint, palette and saturation budget, where the eye lands, detail lead, horizon tilt, banding, silhouette. | art |
| [manual.art-direction](modules/manual.art-direction/README.md) | Executable manual: Art direction for public web pages: dealt directions from studied sites, real pictures of the subject's world with credits, and a headless house-rules gate. | art-direction |
| [manual.assigned-ports](modules/manual.assigned-ports/README.md) | Executable manual: assigned-ports. | assigned-ports |
| [manual.autopilot](modules/manual.autopilot/README.md) | Executable manual: Intent-driven scoped runs with executable per-ask receipts. | autopilot |
| [manual.awareness](modules/manual.awareness/README.md) | Executable manual: Work board (who changes which files), impact map, intent checklist. | awareness |
| [manual.better-options](modules/manual.better-options/README.md) | Executable manual: Practical and inventive alternatives, explicit choices and bounded independent planner. | better-options |
| [manual.browser](modules/manual.browser/README.md) | Executable manual: Shared WebView2 browser and non-stealth Obscura task promotion. | browser |
| [manual.cadcraft](modules/manual.cadcraft/README.md) | Executable manual: CadCraft 2D CAD: technical drawings and parts with holes, fillets, slots and dimensions; DXF and plot. | cadcraft |
| [manual.cards](modules/manual.cards/README.md) | Executable manual: Cards that learn: card kinds the person keeps removing or skipping for a kind of task are held back, the agent hears it, and phones get the decision first. | cards |
| [manual.chat-folders](modules/manual.chat-folders/README.md) | Executable manual: Start without a folder, match a project, create a folder, and correct the next working folder. | chat-folders |
| [manual.claude-mod-awareness](modules/manual.claude-mod-awareness/README.md) | Executable manual: claude-mod-awareness. | claude-mod-awareness |
| [manual.comments](modules/manual.comments/README.md) | Executable manual: Pinned workspace comments, anchored connected-session delivery and verified resolution. | comments |
| [manual.computer-use](modules/manual.computer-use/README.md) | Executable manual: Background native app driver, live preview, takeover and approvals. | computer-use |
| [manual.conductor](modules/manual.conductor/README.md) | Executable manual: Goal to routed task tree, review, durable execution and verifier receipts. | conductor |
| [manual.connections](modules/manual.connections/README.md) | Executable manual: Connections: every harness, key and local model with honest state, one-click sign-in in the person's terminal, and a cheap real prompt-plus-tool-call test. | connections |
| [manual.control-guards](modules/manual.control-guards/README.md) | Executable manual: Reading freshness and preservation of live-only changes before promotion. | control-guards |
| [manual.coverage-ratchet](modules/manual.coverage-ratchet/README.md) | Executable manual: Monotonic release coverage debt and separate static web journey evidence. | coverage-ratchet |
| [manual.craft](modules/manual.craft/README.md) | Executable manual: Craft apps suite and ArtCraft: link your own copies, status, Routines across apps (launch film), ArtCraft window read-only. | craft |
| [manual.creative-records](modules/manual.creative-records/README.md) | Executable manual: Exact local task proposals and bounded caller-reported attention experiment records. | creative-records |
| [manual.creativity](modules/manual.creativity/README.md) | Executable manual: Executable creativity workflow with host-bound evidence and Evolver quality/adherence fitness. | creativity |
| [manual.critique-review](modules/manual.critique-review/README.md) | Executable manual: Executable critique-review workflow with host-bound evidence and Evolver quality/adherence fitness. | critique-review |
| [manual.cross-pc](modules/manual.cross-pc/README.md) | Executable manual: Paired PCs: shared paths, bounded reads, inbox sends and verified Take transfers. | cross-pc |
| [manual.deckcraft](modules/manual.deckcraft/README.md) | Executable manual: DeckCraft slides: build a slide deck, presentation or pitch deck with titles, bullets and layouts; PPTX and PDF. | deckcraft |
| [manual.decompile](modules/manual.decompile/README.md) | Executable manual: Reverse engineering app: look inside programs, archives and databases without running them; claims checked against the file's bytes. | decompile |
| [manual.design](modules/manual.design/README.md) | Executable manual: Neyvia's look: tokens, four themes, primitives, motion, layout, copy, accessibility, and the render-and-look check loop. | design |
| [manual.design-references](modules/manual.design-references/README.md) | Executable manual: Design references: study real work from portfolios, products and other fields, credited, turned into directions with look books. | design-references |
| [manual.designcraft](modules/manual.designcraft/README.md) | Executable manual: DesignCraft page layout: posters, flyers and pages with a headline, body text, colour band and image; PDF and PNG. | designcraft |
| [manual.dictation](modules/manual.dictation/README.md) | Executable manual: Prompt dictation: live words, spoken commands, language routing, names. | dictation |
| [manual.documents](modules/manual.documents/README.md) | Executable manual: Study-document template: create, Tectonic build, outcome checks, page renders. | documents |
| [manual.ears](modules/manual.ears/README.md) | Executable manual: ears. | ears |
| [manual.edge-contracts](modules/manual.edge-contracts/README.md) | Executable manual: Generated adversarial contract cases, isolated real journeys and explicit uncovered edges. | edge-contracts |
| [manual.effectcraft](modules/manual.effectcraft/README.md) | Executable manual: EffectCraft motion graphics: animated title cards, text animation, compositions, sprite sheets; render video, judged by LAYA. | effectcraft |
| [manual.efficiency](modules/manual.efficiency/README.md) | Executable manual: Validated script/memory/System 1/cache/Luna/Sol routing, successful executable transitions and measured latency. | efficiency |
| [manual.evolve](modules/manual.evolve/README.md) | Executable manual: evolve. | evolve |
| [manual.evolve-moves](modules/manual.evolve-moves/README.md) | Executable manual: evolve-moves. | evolve-moves |
| [manual.expected-results](modules/manual.expected-results/README.md) | Executable manual: Read first for anything a person will see, hear, read or play: list every state, write its expected values, measure, tune, only then look. Ready ranges for bodies and hands, rain and hits, game balance, pace and variety, and the areas the person did not know to ask about. | expected-results |
| [manual.figcraft](modules/manual.figcraft/README.md) | Executable manual: FigCraft interface design: screens, mockups and UI components such as buttons and lists; PNG export. | figcraft |
| [manual.files](modules/manual.files/README.md) | Executable manual: File explorer places, quick look, move, Recycle Bin and undo. | files |
| [manual.filmcraft](modules/manual.filmcraft/README.md) | Executable manual: FilmCraft video editor: cut clips and slides into a film or video with a title, cuts, dissolves and music; export MP4, judged frame by frame by LAYA. | filmcraft |
| [manual.forge](modules/manual.forge/README.md) | Executable manual: Forge: make and test any kind of project (game, mod, ...) with one gate on the real artifact; LAYA repairs tuning, mods switch on and off with byte-pinned restores. | forge |
| [manual.game-art](modules/manual.game-art/README.md) | Executable manual: 2D game art made production-ready: pixel art, sprite sheets, cut-outs and scan cleanup, each one tool improved by LAYA with no model calls in the loop. | game-art |
| [manual.game-dev](modules/manual.game-dev/README.md) | Executable manual: Native game editor bridges, exact sessions, durable action receipts and checked glTF assets. | game-dev |
| [manual.gemini](modules/manual.gemini/README.md) | Executable manual: Gemini through Google: Sign in with Google (the person's own Desktop OAuth client) or an AI Studio key, models and observed limits, native chats. | gemini |
| [manual.gridcraft](modules/manual.gridcraft/README.md) | Executable manual: GridCraft spreadsheet: tables, sums, totals, formulas and charts in a workbook; XLSX. | gridcraft |
| [manual.handoff-recovery](modules/manual.handoff-recovery/README.md) | Executable manual: Reviewed handoff intake, stale-write reconciliation, judgement stops and scoped Files restoration. | handoff-recovery |
| [manual.harness-mods](modules/manual.harness-mods/README.md) | Executable manual: Add Neyvia's memory, checks, judge and tools to other agents; inspect, update, remove and link outside sessions. | harness-mods |
| [manual.hello-module](modules/manual.hello-module/README.md) | Executable manual: A real optional personal greeting mod. | hello-module |
| [manual.hill-climb](modules/manual.hill-climb/README.md) | Executable manual: Frozen improvement receipts, history and measured Pareto tradeoffs. | hill-climb |
| [manual.host-runtime](modules/manual.host-runtime/README.md) | Executable manual: Host event identities, scoped remote transport, skill provenance and stage/delta receipts. | host-runtime |
| [manual.hyperframes](modules/manual.hyperframes/README.md) | Executable manual: HyperFrames (HeyGen) HTML video compositions rendered headless for agents. | hyperframes |
| [manual.idea-atlas](modules/manual.idea-atlas/README.md) | Executable manual: Idea Atlas: map a field, find empty spots next to proven work, judge candidates with bot playtests, keep the best per square. | idea-atlas |
| [manual.image-studio](modules/manual.image-studio/README.md) | Executable manual: Real pixel edits, protected regions, export and explicit provider generation. | image-studio |
| [manual.inception](modules/manual.inception/README.md) | Executable manual: Pinned scratch Neyvia drives candidate journeys through T16/T18 with complete fail-closed coverage. | inception |
| [manual.intent](modules/manual.intent/README.md) | Executable manual: Briefs that start work at once, the checklist a long message gets, and permission scopes. | intent |
| [manual.jbheaven](modules/manual.jbheaven/README.md) | Executable manual: Create, run and inspect saved JBHEAVEN transform graphs and custom alphabets through conversation tools. | jbheaven |
| [manual.judge](modules/manual.judge/README.md) | Executable manual: Independent trajectory checkpoints, citation-only contests and a nonblocking live side-judge. | judge |
| [manual.language](modules/manual.language/README.md) | Executable manual: No-slop words in UI and reports: dashes, hype, filler, padding, numbers. | language |
| [manual.laya-2d](modules/manual.laya-2d/README.md) | Executable manual: laya-2d. | laya-2d |
| [manual.laya-3d](modules/manual.laya-3d/README.md) | Executable manual: laya-3d. | laya-3d |
| [manual.laya-3d-image](modules/manual.laya-3d-image/README.md) | Executable manual: laya-3d-image. | laya-3d-image |
| [manual.laya-craft](modules/manual.laya-craft/README.md) | Executable manual: laya-craft. | laya-craft |
| [manual.laya-glance](modules/manual.laya-glance/README.md) | Executable manual: Shared Scene core, UI defect vocabulary and instant episodic admission. | laya-glance |
| [manual.laya-ui-fix](modules/manual.laya-ui-fix/README.md) | Executable manual: laya-ui-fix. | laya-ui-fix |
| [manual.laya-video](modules/manual.laya-video/README.md) | Executable manual: Deterministic sound effects and picture timing before video completion. | laya-video |
| [manual.laya-video-ears](modules/manual.laya-video-ears/README.md) | Executable manual: laya-video-ears. | laya-video-ears |
| [manual.laya-vision](modules/manual.laya-vision/README.md) | Executable manual: laya-vision. | laya-vision |
| [manual.lightcraft](modules/manual.lightcraft/README.md) | Executable manual: LightCraft photo developer: develop photos warmer, brighter or punchier (exposure, contrast, white balance, crop); JPEG export. | lightcraft |
| [manual.local-app-open](modules/manual.local-app-open/README.md) | Executable manual: Fresh mounted content acknowledgements for local app and artifact files. | local-app-open |
| [manual.local-browser-sdk](modules/manual.local-browser-sdk/README.md) | Executable manual: Actual private DOM sessions, mounted SDK preview, source-bound SDK goals and frozen advisory decisions. | local-browser-sdk |
| [manual.local-environment](modules/manual.local-environment/README.md) | Executable manual: Scoped saved scripts and exact declared output artifacts. | local-environment |
| [manual.local-evaluations](modules/manual.local-evaluations/README.md) | Executable manual: Fresh questions, artifact obligations, frozen curricula, trace and pixel evaluations, managed rehearsal. | local-evaluations |
| [manual.local-evolver](modules/manual.local-evolver/README.md) | Executable manual: Real frozen paired manual compiler compression, seeded cases and independent heldout reconfirmation. | local-evolver |
| [manual.local-host](modules/manual.local-host/README.md) | Executable manual: Fresh owned managed-process and explicit plugin byte effects. | local-host |
| [manual.local-integrity](modules/manual.local-integrity/README.md) | Executable manual: Local work initialization and independent proof artifact integrity. | local-integrity |
| [manual.local-mechanisms](modules/manual.local-mechanisms/README.md) | Executable manual: Frozen local laboratory measurements and protected context compaction. | local-mechanisms |
| [manual.local-media](modules/manual.local-media/README.md) | Executable manual: Fresh browser captures, measured taste reports, video artifacts and atomic skill revisions. | local-media |
| [manual.local-records](modules/manual.local-records/README.md) | Executable manual: Exact local records and declared artifact measurements. | local-records |
| [manual.local-rendering](modules/manual.local-rendering/README.md) | Executable manual: Fresh mounted DOM effects for shell, Notes, setup and bounded spoken navigation. | local-rendering |
| [manual.main-chat-work](modules/manual.main-chat-work/README.md) | Executable manual: Memory, options, paced worker dispatch and compact recovery inside the existing main chat. | main-chat-work |
| [manual.manage](modules/manual.manage/README.md) | Executable manual: Managing everything: what Neyvia keeps switched on (background programs, follow-ups, shares, Settings switches) with one control each, and Remove / Put back for What's running rows. | manage |
| [manual.manuals-next](modules/manual.manuals-next/README.md) | Executable manual: Durable state handles, deltas, verified scripts, version lineage and bound recovery. | manuals-next |
| [manual.media-review](modules/manual.media-review/README.md) | Executable manual: Review renders, cuts and scores as they land: frames, on-screen text, sound and spec; alerts in Outputs. | media-review |
| [manual.meditation](modules/manual.meditation/README.md) | Executable manual: Sealed rooms: many genuinely different answers to one task, a blind judge and a would-raise-the-bar list. | meditation |
| [manual.memory](modules/manual.memory/README.md) | Executable manual: Private project/user cue memory, explicit corrections, forgetting and bounded local recall. | memory |
| [manual.mission-plan](modules/manual.mission-plan/README.md) | Executable manual: Sectioned plan, separate worktrees, Claude builders, Codex verification and plan hold. | mission-plan |
| [manual.mission-timeline](modules/manual.mission-timeline/README.md) | Executable manual: Mission activity timeline: goal received, work distributed, issue detected, correction verified and ready for review, from durable records only. | mission-timeline |
| [manual.mobile-studio](modules/manual.mobile-studio/README.md) | Executable manual: Phone preview of a web app with hot reload, plus iPhone .ipa and Android .apk builds and installs; not a native editor or simulator. | mobile-studio |
| [manual.model-routing](modules/manual.model-routing/README.md) | Executable manual: Model choices for each chat step, stepping up when stuck, handing back, measured costs and off switches. | model-routing |
| [manual.modules](modules/manual.modules/README.md) | Executable manual: Module map, source browser and optional mods. | modules |
| [manual.morning-brief](modules/manual.morning-brief/README.md) | Executable manual: Morning brief: what the chats did while the person was away, one line per chat (needs you, decided on its own and why, finished), proof links, no repeats. | morning-brief |
| [manual.motion](modules/manual.motion/README.md) | Executable manual: Frame-addressed edits, timeline deltas, exact-detail handles and cached CPU previews. | motion |
| [manual.native-applications](modules/manual.native-applications/README.md) | Executable manual: Owned hidden Office native fields, save/reopen checks and grounded learned procedure replay. | native-applications |
| [manual.native-runtime](modules/manual.native-runtime/README.md) | Executable manual: Native durable state, authority and execution semantic contracts. | native-runtime |
| [manual.nearby-send-runtime](modules/manual.nearby-send-runtime/README.md) | Executable manual: Nearby Send byte-stream integrity, truthful cancellation and durable resume contracts. | nearby-send-runtime |
| [manual.needs-ladder](modules/manual.needs-ladder/README.md) | Executable manual: Turn start: the model says what it needs; one ladder answers with a line, a card, then the source. | needs-ladder |
| [manual.neyvia](modules/manual.neyvia/README.md) | Executable manual: Sidebar, projects, sessions, scheduling, runtime and missions. | neyvia |
| [manual.neyvia-core](modules/manual.neyvia-core/README.md) | Executable manual: Prompt profiles and application runtime semantic contracts. | neyvia-core |
| [manual.neyvia-reference](modules/manual.neyvia-reference/README.md) | Executable manual: Detailed sessions, projects, panes, time, runtime, missions and approvals. | neyvia-reference |
| [manual.nightshift](modules/manual.nightshift/README.md) | Executable manual: Night Shift task tree in the Canopy: create/import, prerequisites, tick with evidence fires dependents, budgets, quiet GPU hours, plan hold, morning card. | nightshift |
| [manual.nightshift-loop](modules/manual.nightshift-loop/README.md) | Executable manual: Night Shift overnight: capacity resume, contract-verified repairs, the morning recap and the self-improvement loop. | nightshift-loop |
| [manual.notes](modules/manual.notes/README.md) | Executable manual: Markdown notes folder: list, search, tags, pins, safe writes. | notes |
| [manual.onboarding](modules/manual.onboarding/README.md) | Executable manual: First run: base pack download, agents found on this PC, interests, add-on packs and the tour. | onboarding |
| [manual.options-architecture](modules/manual.options-architecture/README.md) | Executable manual: Architecture options grounded in this repo; picks and observed outcomes through LAYA. | options-architecture |
| [manual.options-engine](modules/manual.options-engine/README.md) | Executable manual: Forced divergence, measured novelty, frozen domain judges and LAYA preference memory. | options-engine |
| [manual.options-judges](modules/manual.options-judges/README.md) | Executable manual: Isolated code contracts, measured Evolver fronts and computational math methods. | options-judges |
| [manual.orchestra](modules/manual.orchestra/README.md) | Executable manual: Orchestration in the chat: a confirm card with model, effort and step choices, then live sub-agent cards you can open, read and message. | orchestra |
| [manual.orchestration-plans](modules/manual.orchestration-plans/README.md) | Executable manual: Mission plan checks: task order, approvals, chosen skills, the compiled plan hash and the context each step sees. | orchestration-plans |
| [manual.outputs](modules/manual.outputs/README.md) | Executable manual: Publish and reopen real files, diffs, images, reports and receipts; shared app navigation. | outputs |
| [manual.parallel](modules/manual.parallel/README.md) | Executable manual: Parallel Git worktrees, connected workers, inbox questions, ordered merge conflict resolution and safe settlement. | parallel |
| [manual.pdf](modules/manual.pdf/README.md) | Executable manual: PDF shared state, pages, search, highlights and extraction. | pdf |
| [manual.pdfcraft](modules/manual.pdfcraft/README.md) | Executable manual: PdfCraft PDF editor: combine, merge, rotate, watermark and number PDFs into a pack; judged by LAYA. | pdfcraft |
| [manual.perception](modules/manual.perception/README.md) | Executable manual: Structured text, handles and diffs for OS, windows, browser, apps, images, video and files. | perception |
| [manual.photocraft](modules/manual.photocraft/README.md) | Executable manual: PhotoCraft image editor: layered PSD edits, adjustment layers, type, game textures; Image Studio images edited and handed back. | photocraft |
| [manual.program-calling](modules/manual.program-calling/README.md) | Executable manual: Several tools in one bounded Python program; permissions, output, errors and route parity. | program-calling |
| [manual.proofs](modules/manual.proofs/README.md) | Executable manual: Host contracts, isolated startup procedures, coverage and guarded test retirement. | proofs |
| [manual.proofs-b-adapters](modules/manual.proofs-b-adapters/README.md) | Executable manual: Git objects, release staging, OCR repair, handoffs and publication audit contracts. | proofs-b-adapters |
| [manual.proofs-b-browser](modules/manual.proofs-b-browser/README.md) | Executable manual: PROOFS-b real Chrome blocked-run cleanup and capacity waiting display contracts. | proofs-b-browser |
| [manual.proofs-b-desktop](modules/manual.proofs-b-desktop/README.md) | Executable manual: Desktop reports, durable delivery journals, document ingestion and gateway contracts. | proofs-b-desktop |
| [manual.proofs-b-engine](modules/manual.proofs-b-engine/README.md) | Executable manual: Local ecosystem, engine, routing, recorder and watchdog action contracts. | proofs-b-engine |
| [manual.proofs-b-harness](modules/manual.proofs-b-harness/README.md) | Executable manual: Durable harness admission, job lifecycle, execution slots and runtime-budget contracts. | proofs-b-harness |
| [manual.prove](modules/manual.prove/README.md) | Executable manual: Works on the change itself: which lines a check would not miss, which edit broke it, several fixes at once, what behaves differently, and what earlier work still rests on. | prove |
| [manual.rea](modules/manual.rea/README.md) | Executable manual: Reverse engineering with Evidence records (adapted from morluto/rea), vulnerability lookup and read-only security scans, and the game-mod workflow proven on a sandbox copy. | rea |
| [manual.redteam](modules/manual.redteam/README.md) | Executable manual: Generate red-team prompt variants and run the owned DeepSeek campaign with saved independent outcome receipts. | redteam |
| [manual.rel-release-harness](modules/manual.rel-release-harness/README.md) | Executable manual: rel-release-harness. | rel-release-harness |
| [manual.remote](modules/manual.remote/README.md) | Executable manual: Owner-enabled, guarded live remote windows with native host Stop and no recording. | remote |
| [manual.research](modules/manual.research/README.md) | Executable manual: Executable research workflow with host-bound evidence and Evolver quality/adherence fitness. | research |
| [manual.research-assistant](modules/manual.research-assistant/README.md) | Executable manual: Public Search, Obscura, LAYA and validated research cascade with real source receipts. | research-assistant |
| [manual.roblox](modules/manual.roblox/README.md) | Executable manual: Roblox Studio: .rbxlx/.rbxmx read and written by Neyvia, Luau checks, Rojo-named round trips, reachability, LAYA tuning repair, playtests through the Studio plugin. | roblox |
| [manual.runtime-provider](modules/manual.runtime-provider/README.md) | Executable manual: PROOFS-d runtime-provider real-action semantic contracts. | runtime-provider |
| [manual.scroll-generator](modules/manual.scroll-generator/README.md) | Executable manual: Scroll Study: notes to checked revision cards, review, export and one-use phone links. | scroll-generator |
| [manual.search-and-ocr](modules/manual.search-and-ocr/README.md) | Executable manual: Workspace search limits, OCR scoring, routing and engine list, and Office operation limits. | search-and-ocr |
| [manual.second-look](modules/manual.second-look/README.md) | Executable manual: Grounded objection prediction, turn receipts, one repair round and private outcome calibration. | second-look |
| [manual.security](modules/manual.security/README.md) | Executable manual: Security tools app: scan projects for known problems, look up vulnerabilities, LAYA verdict on each scan, prove a fix with a second scan. | security |
| [manual.settings](modules/manual.settings/README.md) | Executable manual: Canonical preferences, proposals, local-only enforcement and setup. | settings |
| [manual.sidebar](modules/manual.sidebar/README.md) | Executable manual: Transcript agent trees, event-based lanes and local semantic preview/confirm/undo. | sidebar |
| [manual.slim-installer](modules/manual.slim-installer/README.md) | Executable manual: Signed base-pack release receipts, local proof limits and production authority gates. | slim-installer |
| [manual.soundcraft](modules/manual.soundcraft/README.md) | Executable manual: SoundCraft audio editor: narrate a script, mix voice over music, master loudness (LUFS, true peak), bounce WAV. | soundcraft |
| [manual.suggest](modules/manual.suggest/README.md) | Executable manual: Suggested follow-up tasks: an agent proposes, the person starts, edits, dismisses or gives them to Night Shift. | suggest |
| [manual.system-prompts](modules/manual.system-prompts/README.md) | Executable manual: Favourite system prompts: star, find, use and remove; the Chat prompt Neyvia chats send. | system-prompts |
| [manual.task-loop](modules/manual.task-loop/README.md) | Executable manual: Task loop: every task teaches the next one of its kind (what the person wants, what missed, what got stale, the budget that worked). | task-loop |
| [manual.taste](modules/manual.taste/README.md) | Executable manual: Normal-use pairwise taste, proven or silent; defect-only checks and creative variety. | taste |
| [manual.taste-harness](modules/manual.taste-harness/README.md) | Executable manual: Normal-use pairwise taste, proven or silent; defect-only checks and creative variety. | taste-harness |
| [manual.team](modules/manual.team/README.md) | Executable manual: Team: agents in roles (director, builder, detail, critic) on any model working live on one shared board, with frame-bound hand-offs and redirects that never stop anyone. | team |
| [manual.texture](modules/manual.texture/README.md) | Executable manual: Seamless 4K PBR materials drawn by code and aged by a weather simulation on their own relief (streaks, grime, rust runs, salt crust), checked, no model calls and no uploads. | texture |
| [manual.toolbelt](modules/manual.toolbelt/README.md) | Executable manual: Per-model toolbelts: each model gets the tools that worked best for it (own, family or everyone's measured results), shown in the picker and first in its chats. | toolbelt |
| [manual.tools-depth](modules/manual.tools-depth/README.md) | Executable manual: Ripgrep, guarded range edits and cached web passages with citations. | tools-depth |
| [manual.transparency](modules/manual.transparency/README.md) | Executable manual: Uniform provider reasoning, full commands and results, diffs, and durable thread detail choices. | transparency |
| [manual.turn-loop](modules/manual.turn-loop/README.md) | Executable manual: Every working turn: proof from what ran, one send-back, a second reader, on another provider where the chat may go there. | turn-loop |
| [manual.unity](modules/manual.unity/README.md) | Executable manual: Headless Unity scenes, prefabs, checks, previews and editor playtests. | unity |
| [manual.updates](modules/manual.updates/README.md) | Executable manual: Apply update: what of this PC's changes is not live yet, apply it to the running Neyvia, stop a waiting restart, roll back. | updates |
| [manual.usage](modules/manual.usage/README.md) | Executable manual: Usage screen: plan windows, tokens by day, agent and model, API-equivalent value for all usage and billed cost for API-key usage only. | usage |
| [manual.vectorcraft](modules/manual.vectorcraft/README.md) | Executable manual: VectorCraft vector editor: draw logos, icons and illustrations with shapes, paths and text; SVG and PNG. | vectorcraft |
| [manual.vfx](modules/manual.vfx/README.md) | Executable manual: Anime spell and ability VFX drawn by code: cel flipbooks (wind-up, strike, aftermath) a game decodes at runtime with any colours, checked, no model calls and no uploads. | vfx |
| [manual.video](modules/manual.video/README.md) | Executable manual: HyperFrames video editing through EDLs, LAYA video observers, predicates with fixes and fast outcome contracts. | video |
| [manual.views-and-scenes](modules/manual.views-and-scenes/README.md) | Executable manual: View layout, scenes and themes, the token usage headline, and which surfaces count as apps. | views-and-scenes |
| [manual.voice](modules/manual.voice/README.md) | Executable manual: Voice commands, shared UI bus and owner-scoped approvals. | voice |
| [manual.wordcraft](modules/manual.wordcraft/README.md) | Executable manual: WordCraft word processor: write documents, scripts, letters and reports with headings, lists and tables; DOCX and PDF, tracked changes. | wordcraft |
| [manual.workflows](modules/manual.workflows/README.md) | Executable manual: Reusable one-click workflows: drafted in plain words, run with a check per step, capacity-aware, resumable, scheduled, handed to Night Shift and improved from run history. | workflows |
| [manual.workspace](modules/manual.workspace/README.md) | Executable manual: Scoped files, hashes, diffs, terminal and receipts. | workspace |
| [opencode-plugin.coach](modules/opencode-plugin.coach/README.md) | Neyvia coach for OpenCode runs (first tuned for DeepSeek V4.1 Flash). | neyvia |
| [opencode-plugin.pack](modules/opencode-plugin.pack/README.md) | OpenCode's documented system-transform/event extension points. | neyvia |
| [pack-core.client](modules/pack-core.client/README.md) | Standard-library command bridge for harnesses without an MCP client. | neyvia |
| [pack-core.mcp.change_hook](modules/pack-core.mcp.change_hook/README.md) | Codex PostToolUse hook: tells Neyvia what Codex just edited or checked, and gives Codex the one line Neyvia may | neyvia |
| [pack-core.mcp.codex_hook](modules/pack-core.mcp.codex_hook/README.md) | Trusted Codex UserPromptSubmit hook using the documented JSON hook contract. | neyvia |
| [pack-core.mcp.lifecycle_hook](modules/pack-core.mcp.lifecycle_hook/README.md) | Passive Grok hooks: report observed lifecycle without changing permissions. | neyvia |
| [pack-core.mcp.neyvia_mcp](modules/pack-core.mcp.neyvia_mcp/README.md) | Neyvia's tools for Claude Code: a stdio MCP server that calls the local Neyvia service. Standard library only. | neyvia |
| [pack-core.mcp.pack_server](modules/pack-core.mcp.pack_server/README.md) | Harness-neutral entrypoint: reviewed Neyvia tools plus session lifecycle aliases. | neyvia |
| [pack-core.mcp.parity](modules/pack-core.mcp.parity/README.md) | Reviewed routes shared by the hook host and standalone stdlib MCP server. | neyvia |
| [pack-core.parity](modules/pack-core.parity/README.md) | Data in the neyvia.mod-parity.v1 format. | neyvia |
| [pack-core.skills.neyvia-honest-work.scripts.audit](modules/pack-core.skills.neyvia-honest-work.scripts.audit/README.md) | What did the work really change, and does any of it make a check pass without doing the job? | neyvia |
| [pdfcraft](modules/pdfcraft/README.md) | Agent-usable PdfCraft (ArtCraft/storytold, an Acrobat-style PDF editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | pdfcraft |
| [photocraft](modules/photocraft/README.md) | Agent-usable PhotoCraft (ArtCraft/storytold, a Photoshop-style image editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | photocraft |
| [plugin..claude-plugin.plugin](modules/plugin..claude-plugin.plugin/README.md) | Neyvia's complete reviewed tool catalog and manual families inside Claude Code, with live native mod hooks and standard MCP discovery. | neyvia |
| [plugin..claude-plugin.types.claude-code.index.d](modules/plugin..claude-plugin.types.claude-code.index.d/README.md) | Written by Claude Code 2.1.295. | neyvia |
| [plugin..claude-plugin.types.tsconfig](modules/plugin..claude-plugin.types.tsconfig/README.md) | No description in the file yet (a plugin file); see the neyvia manual. | neyvia |
| [plugin..mcp](modules/plugin..mcp/README.md) | No description in the file yet (a plugin file); see the neyvia manual. | neyvia |
| [plugin.core.mcp.change_hook](modules/plugin.core.mcp.change_hook/README.md) | Codex PostToolUse hook: tells Neyvia what Codex just edited or checked, and gives Codex the one line Neyvia may | neyvia |
| [plugin.core.mcp.codex_hook](modules/plugin.core.mcp.codex_hook/README.md) | Trusted Codex UserPromptSubmit hook using the documented JSON hook contract. | neyvia |
| [plugin.core.mcp.lifecycle_hook](modules/plugin.core.mcp.lifecycle_hook/README.md) | Passive Grok hooks: report observed lifecycle without changing permissions. | neyvia |
| [plugin.core.mcp.neyvia_mcp](modules/plugin.core.mcp.neyvia_mcp/README.md) | Neyvia's tools for Claude Code: a stdio MCP server that calls the local Neyvia service. Standard library only. | proofs |
| [plugin.core.mcp.pack_server](modules/plugin.core.mcp.pack_server/README.md) | Harness-neutral entrypoint: reviewed Neyvia tools plus session lifecycle aliases. | neyvia |
| [plugin.core.mcp.parity](modules/plugin.core.mcp.parity/README.md) | Reviewed routes shared by the hook host and standalone stdlib MCP server. | neyvia |
| [plugin.core.parity](modules/plugin.core.parity/README.md) | Data in the neyvia.mod-parity.v1 format. | neyvia |
| [plugin.hooks.client](modules/plugin.hooks.client/README.md) | Shared plumbing for the Neyvia mod: where the local Neyvia app is, how to sign in, and one fetch that never hangs a turn. | neyvia |
| [plugin.hooks.context](modules/plugin.hooks.context/README.md) | Bootstrap, the one static system-prompt section, fresh context blocks, and the per-prompt state diff. | neyvia-core |
| [plugin.hooks.gate](modules/plugin.hooks.gate/README.md) | The stop gate: before Claude Code ends a turn, ask Neyvia whether the contracts for this work still pass. | tools-depth |
| [plugin.hooks.hooks](modules/plugin.hooks.hooks/README.md) | No description in the file yet (a plugin file); see the neyvia manual. | neyvia |
| [plugin.hooks.inbox](modules/plugin.hooks.inbox/README.md) | Full, attributed cross-chat messages. | neyvia |
| [plugin.hooks.learn](modules/plugin.hooks.learn/README.md) | The task loop inside Claude Code (src/grant_agent/task_loop.py). | task-loop |
| [plugin.hooks.media_review](modules/plugin.hooks.media_review/README.md) | Media review alerts (scripts/media_review_watch.py) reach a Claude Code session as they reach the Neyvia app: the watcher publishes each problem report to Outputs, and this module reads the newest reports through Neyvia's own neyvia.artifac | media-review |
| [plugin.hooks.prove](modules/plugin.hooks.prove/README.md) | The change itself (grant_agent/prove/turn.py). | neyvia |
| [plugin.hooks.register](modules/plugin.hooks.register/README.md) | Neyvia mod 0.2.0: Neyvia's side of a Claude Code session. | tools-depth |
| [plugin.hooks.report](modules/plugin.hooks.report/README.md) | What this session tells Neyvia, in batches: the turn (state and token counts), the checklist, the files edited, claims on the work board, plan limits, and the end. | workflows |
| [plugin.hooks.roles](modules/plugin.hooks.roles/README.md) | Agent roles from Neyvia (scout, builder, verifier), each with the model and effort Neyvia chose. | neyvia |
| [plugin.hooks.rules](modules/plugin.hooks.rules/README.md) | Local rules from the bootstrap: paths Neyvia keeps off limits, and files another agent is working in. | neyvia |
| [plugin.hooks.session](modules/plugin.hooks.session/README.md) | What the mod knows about this Claude Code session. | neyvia |
| [plugin.hooks.tools](modules/plugin.hooks.tools/README.md) | Neyvia's tools as native tools of this Claude Code session. | neyvia |
| [plugin.mcp.neyvia_mcp](modules/plugin.mcp.neyvia_mcp/README.md) | Claude Code compatibility entrypoint for the shared Neyvia MCP core. | art-direction |
| [plugin.mcp.parity](modules/plugin.mcp.parity/README.md) | Reviewed routes shared by the hook host and standalone stdlib MCP server. | neyvia |
| [plugin.mod-parity-registration](modules/plugin.mod-parity-registration/README.md) | No description in the file yet (a plugin file); see the neyvia manual. | neyvia |
| [plugin.parity](modules/plugin.parity/README.md) | Data in the neyvia.mod-parity.v1 format. | system-prompts |
| [plugin.skills.neyvia-honest-work.scripts.audit](modules/plugin.skills.neyvia-honest-work.scripts.audit/README.md) | What did the work really change, and does any of it make a check pass without doing the job? | neyvia |
| [plugin.tsconfig](modules/plugin.tsconfig/README.md) | No description in the file yet (a plugin file); see the neyvia manual. | neyvia |
| [rust.art-judge..cargo.config](modules/rust.art-judge..cargo.config/README.md) | Shared by the asset crates: one target dir (rust/target, several GB saved on a tight C:) and two jobs, because memory is shared with game chats and Studio. | neyvia |
| [rust.art-judge.Cargo](modules/rust.art-judge.Cargo/README.md) | Measured art direction on any image: two-value read, squint, palette and harmony, saturation budget, where the eye lands, detail lead, horizon tilt, banding. Numbers for the parts of taste that have numbers. | neyvia |
| [rust.art-judge.src.main](modules/rust.art-judge.src.main/README.md) | art-judge: measured art direction on any image. | neyvia |
| [rust.art-judge.src.shelf](modules/rust.art-judge.src.shelf/README.md) | Store shelf: where a Roblox game earns its clicks. | neyvia |
| [rust.evolver-core.Cargo](modules/rust.evolver-core.Cargo/README.md) | No description in the file yet (a rust file); see the neyvia manual. | neyvia |
| [rust.evolver-core.src.main](modules/rust.evolver-core.src.main/README.md) | L0 for the restricted text domain. | neyvia |
| [rust.laya2d..cargo.config](modules/rust.laya2d..cargo.config/README.md) | Shared by the asset crates: one target dir (rust/target, several GB saved on a tight C:) and two jobs, because memory is shared with game chats and Studio. | neyvia |
| [rust.laya2d.Cargo](modules/rust.laya2d.Cargo/README.md) | LAYA 2D game-art measurements (pixel art, cut-outs, sprite sheets) judged by the laya-2d CL predicates; read-only, the fast twin of game_art.py --check. | neyvia |
| [rust.laya2d.parity](modules/rust.laya2d.parity/README.md) | Parity of the Rust laya2d check against game_art.py --check: same findings, same facts, and the time each takes. | neyvia |
| [rust.laya2d.src.cl](modules/rust.laya2d.src.cl/README.md) | The CL side: game-art predicates read from manuals/cl/laya-2d.cl (`-- @predicate {json}` lines), judged with the same bounded three-valued language as scene_core.evaluate. | neyvia |
| [rust.laya2d.src.facts](modules/rust.laya2d.src.facts/README.md) | Scene nodes for one check, mirroring game_art.setup + _single_facts / _sprite_facts for a read-only look. | neyvia |
| [rust.laya2d.src.grid](modules/rust.laya2d.src.grid/README.md) | Fake-pixel grid finder (game_art._period, _fit, grid, fake_pixel): colour-change profiles, autocorrelation, then a fractional period and phase per axis that put grid lines on the change peaks. | neyvia |
| [rust.laya2d.src.img](modules/rust.laya2d.src.img/README.md) | Pixels and the array tools game_art.py borrows from numpy/scipy/PIL: RGBA load, masks, city-block and exact Euclidean distance transforms (with nearest-feature indices), connected components and PIL's BOX/NEAREST resize. | neyvia |
| [rust.laya2d.src.main](modules/rust.laya2d.src.main/README.md) | laya2d: LAYA 2D game-art measurements in Rust, judged by the laya-2d CL predicates. | neyvia |
| [rust.laya2d.src.measure](modules/rust.laya2d.src.measure/README.md) | The LAYA 2D eyes of game_art.py, one function per Python function, same thresholds. | neyvia |
| [rust.motion-forge..cargo.config](modules/rust.motion-forge..cargo.config/README.md) | Shared by the asset crates: one target dir (rust/target, several GB saved on a tight C:) and two jobs, because memory is shared with game chats and Studio. | neyvia |
| [rust.motion-forge.Cargo](modules/rust.motion-forge.Cargo/README.md) | Motion descriptions compiled to game keyframes with animation rules enforced (anticipation, impact hold, settle, volume), plus timing strips. | neyvia |
| [rust.motion-forge.specs.orb_clash_powers](modules/rust.motion-forge.specs.orb_clash_powers/README.md) | No description in the file yet (a rust file); see the neyvia manual. | neyvia |
| [rust.motion-forge.src.main](modules/rust.motion-forge.src.main/README.md) | motion-forge: a motion description (beats: anticipate, strike, hold, settle, tremble, snap, vanish, appear, move) compiled into game keyframes, with the animation rules applied and checked instead of hoped for: | neyvia |
| [rust.texture-forge..cargo.config](modules/rust.texture-forge..cargo.config/README.md) | Shared by the asset crates: one target dir (rust/target, several GB saved on a tight C:) and two jobs, because memory is shared with game chats and Studio. | neyvia |
| [rust.texture-forge.Cargo](modules/rust.texture-forge.Cargo/README.md) | Seamless 4K PBR materials drawn by code (albedo, normal, roughness, metallic, AO, height), checked and previewed, no model calls. | neyvia |
| [rust.texture-forge.src.main](modules/rust.texture-forge.src.main/README.md) | texture-forge: seamless PBR materials drawn by code, aged by their own weather, checked and previewed. | neyvia |
| [rust.texture-forge.src.materials](modules/rust.texture-forge.src.materials/README.md) | The base materials, before any weather: each answers one sample per point of the unit tile. | neyvia |
| [rust.texture-forge.src.noise](modules/rust.texture-forge.src.noise/README.md) | Periodic noise on the unit tile: every lattice wraps at an integer period, so anything built from these tiles seamlessly, domain warps included (a periodic warp of a periodic field is still periodic). | neyvia |
| [rust.texture-forge.src.weather](modules/rust.texture-forge.src.weather/README.md) | Weather: the material's history, run as water on its own height field instead of painted on with noise. | neyvia |
| [rust.vfx-forge..cargo.config](modules/rust.vfx-forge..cargo.config/README.md) | Shared by the asset crates: one target dir (rust/target, several GB saved on a tight C:) and two jobs, because memory is shared with game chats and Studio. | neyvia |
| [rust.vfx-forge.Cargo](modules/rust.vfx-forge.Cargo/README.md) | Anime VFX flipbooks drawn by code: cel-banded, palette-indexed, checked, no model calls and no uploads. | neyvia |
| [rust.vfx-forge.src.codec](modules/rust.vfx-forge.src.codec/README.md) | Byte formats, hand-written so the crate needs nothing from crates.io: indexed PNG (fixed-Huffman deflate with run and row-above matches, which is all a cel-banded sheet needs), base64 and the (value, run) RLE the Luau decoder reads. | neyvia |
| [rust.vfx-forge.src.effects](modules/rust.vfx-forge.src.effects/README.md) | The effects. | neyvia |
| [rust.vfx-forge.src.main](modules/rust.vfx-forge.src.main/README.md) | vfx-forge: anime VFX flipbooks drawn by code. | neyvia |
| [rust.vfx-forge.src.powers](modules/rust.vfx-forge.src.powers/README.md) | Orb Clash tactic powers, one look per mechanic (Sim.POWERS): nothing here is a recoloured generic burst. | neyvia |
| [script.advance_self_improvement_red_team_loop](modules/script.advance_self_improvement_red_team_loop/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.agentview.InvoiceProbe](modules/script.agentview.InvoiceProbe/README.md) | "Invoice Builder": a small WinForms app an agent builds and then tests on the private agent desktop (agent view proof). | neyvia |
| [script.agentview.shop](modules/script.agentview.shop/README.md) | Leaf &amp; Co checkout (staging) | neyvia |
| [script.agentview.start_backend](modules/script.agentview.start_backend/README.md) | Isolated agent-view proof backend on 48901, started with a hidden console so that console children (codex app-server, dictation engine) inherit it and never show a window. | neyvia |
| [script.app_sdk](modules/script.app_sdk/README.md) | neyvia app new/describe/state/action/build/verify/serve, explicit ports only. | neyvia |
| [script.appdesign_final](modules/script.appdesign_final/README.md) | Before/after pairs for the app design pass: docs/evidence/appdesign/final/NN-<app>-<theme>.png | neyvia |
| [script.appdesign_sheet](modules/script.appdesign_sheet/README.md) | Contact sheet for scripts/appdesign_shots.py: one row per app, one column per theme, each cell the | neyvia |
| [script.appdesign_shots](modules/script.appdesign_shots/README.md) | App design pass: every app in every theme, rendered in Neyvia's Obscura engine (layout only). | neyvia |
| [script.apple.preview](modules/script.apple.preview/README.md) | Drive the actual running UI and retain DOM/pixels for the CL outcome chapter. | neyvia |
| [script.apple.simulator](modules/script.apple.simulator/README.md) | Copied with the self-contained web capsule. | neyvia |
| [script.apple.simulator-workflow](modules/script.apple.simulator-workflow/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.apple_harness](modules/script.apple_harness/README.md) | Manual-first Apple commands through the worktree's production Neyvia harness. | neyvia |
| [script.apply_proof_inputs](modules/script.apply_proof_inputs/README.md) | Run an Apply proof and record its Python and data inputs after a successful exit. | neyvia |
| [script.apply_update](modules/script.apply_update/README.md) | Put changes into the running Neyvia. | neyvia |
| [script.archive_c10_development](modules/script.archive_c10_development/README.md) | Preserve referenced public C10 attempts and account for observed model calls. | neyvia |
| [script.archive_release_proofs](modules/script.archive_release_proofs/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.assemble_C7e_deadline](modules/script.assemble_C7e_deadline/README.md) | Select latest intact source-current family receipts for an honest deadline seal. | neyvia |
| [script.assemble_C7e_local](modules/script.assemble_C7e_local/README.md) | Reconcile completed local C7 contract families after an interrupted worker. | neyvia |
| [script.assemble_C7e_parallel](modules/script.assemble_C7e_parallel/README.md) | Assemble unchanged-source local C7 family observations into one campaign. | neyvia |
| [script.assigned_ports_proof](modules/script.assigned_ports_proof/README.md) | Evidence: explicitly assigned port blocks and scratch roots (grant_agent.assigned_ports). | neyvia |
| [script.astra-compare.archive](modules/script.astra-compare.archive/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.astra-compare.batch](modules/script.astra-compare.batch/README.md) | One bounded worker per trial. | neyvia |
| [script.astra-compare.claims](modules/script.astra-compare.claims/README.md) | Re-run the observable game and cache claims in restored projects. | neyvia |
| [script.astra-compare.endurance.archive](modules/script.astra-compare.endurance.archive/README.md) | Archive only the specified synthetic outputs and allowlisted trace fields. | neyvia |
| [script.astra-compare.endurance.feed](modules/script.astra-compare.endurance.feed/README.md) | The runner releases one closed batch at a time. | neyvia |
| [script.astra-compare.endurance.outcome](modules/script.astra-compare.endurance.outcome/README.md) | Keep the sealed all-checks verdict unchanged. | neyvia |
| [script.astra-compare.endurance.pages](modules/script.astra-compare.endurance.pages/README.md) | Forensic check only. | neyvia |
| [script.astra-compare.endurance.receipt](modules/script.astra-compare.endurance.receipt/README.md) | Replay only fixed local commands over submitted synthetic files. | neyvia |
| [script.astra-compare.endurance.replay](modules/script.astra-compare.endurance.replay/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.astra-compare.endurance.report](modules/script.astra-compare.endurance.report/README.md) | Projection only. | neyvia |
| [script.astra-compare.endurance.suite](modules/script.astra-compare.endurance.suite/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.astra-compare.endurance.trial](modules/script.astra-compare.endurance.trial/README.md) | One serial comparison slot. Only the supplied lab talks to the official app-server. | neyvia |
| [script.astra-compare.lab](modules/script.astra-compare.lab/README.md) | Private, loopback-only Mac comparison. Never start the installed service. | neyvia |
| [script.astra-compare.local](modules/script.astra-compare.local/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.astra-compare.metrics](modules/script.astra-compare.metrics/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.astra-compare.native-receipts](modules/script.astra-compare.native-receipts/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.astra-compare.observe](modules/script.astra-compare.observe/README.md) | Small allowlist for both JSON-RPC paths. No raw streams, account or reasoning logs. | neyvia |
| [script.astra-compare.recheck](modules/script.astra-compare.recheck/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.astra-compare.replay](modules/script.astra-compare.replay/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.astra-compare.run](modules/script.astra-compare.run/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.astra-compare.suite](modules/script.astra-compare.suite/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.atlas_search_bench](modules/script.atlas_search_bench/README.md) | Measure Idea Atlas search: plain sentences -> the feature families that should come back. | neyvia |
| [script.bench_guard](modules/script.bench_guard/README.md) | PreToolUse hook for benchmark chats: refuse stopping processes by name. | neyvia |
| [script.bench_shape_edits](modules/script.bench_shape_edits/README.md) | Compare the actual LAYA refinement loop on a saved asset design, not Blender time. | neyvia |
| [script.bench_table](modules/script.bench_table/README.md) | One table from several real_task_bench result files (bench/real-tasks/results/<label>.json). | neyvia |
| [script.benchmark-manual-recovery](modules/script.benchmark-manual-recovery/README.md) | Matched Haiku comparison and zero-model-token execution on six real Notes/Files tasks. | neyvia |
| [script.benchmark_chat_story](modules/script.benchmark_chat_story/README.md) | Measure Story's incremental index and warm page reads on disposable input. | neyvia |
| [script.benchmark_glm_ocr_ollama](modules/script.benchmark_glm_ocr_ollama/README.md) | Benchmark an immutable GLM-OCR Ollama model through a loopback server. | neyvia |
| [script.benchmark_glm_ocr_transformers](modules/script.benchmark_glm_ocr_transformers/README.md) | Run a hash-verified GLM-OCR Transformers benchmark on one image. | neyvia |
| [script.benchmark_neyvia_ocr](modules/script.benchmark_neyvia_ocr/README.md) | Score saved OCR outputs against a small, explicit ground-truth manifest. | neyvia |
| [script.benchmark_story_versions](modules/script.benchmark_story_versions/README.md) | Compare the complete run-view build at this branch's base with versioned history. | neyvia |
| [script.brand.neyvia_sun_mark](modules/script.brand.neyvia_sun_mark/README.md) | Neyvia sun mark: a broad tree against a banded southern sunset. | neyvia |
| [script.brand.rasterize_neyvia_icons](modules/script.brand.rasterize_neyvia_icons/README.md) | Rasterises the Neyvia sun mark SVGs into the PNG sources the app ships. | neyvia |
| [script.browser-probe.Cargo](modules/script.browser-probe.Cargo/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.browser-probe.build](modules/script.browser-probe.build/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.browser-probe.capabilities.default](modules/script.browser-probe.capabilities.default/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.browser-probe.src.main](modules/script.browser-probe.src.main/README.md) | Task-only shell: never enters Neyvia's supervisor/bootstrap startup. | neyvia |
| [script.browser-probe.tauri.conf](modules/script.browser-probe.tauri.conf/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.browser_completion](modules/script.browser_completion/README.md) | Adapted from browser-use/browser-use agent/judge.py, service.py and views.py (MIT; https://github.com/browser-use/browser-use). | neyvia |
| [script.browser_goal_checks](modules/script.browser_goal_checks/README.md) | Exact extracted facts from current observations; never a benchmark answer table. | neyvia |
| [script.browser_luna](modules/script.browser_luna/README.md) | Typed planning only. | neyvia |
| [script.browser_source_goals](modules/script.browser_source_goals/README.md) | Source-shaped goal guards: facts are extracted from this run, never saved answers. | neyvia |
| [script.browser_task_cascade](modules/script.browser_task_cascade/README.md) | Shared host driver: compiled acquisition -> calibrated LAYA -> typed Luna. | neyvia |
| [script.build_C7_manual](modules/script.build_C7_manual/README.md) | Author the edge-campaign manual through the existing CL compiler. | neyvia |
| [script.build_C7d_browser](modules/script.build_C7d_browser/README.md) | Offline source-bound native probe build; never starts the application. | neyvia |
| [script.build_C7e_case_inventory](modules/script.build_C7e_case_inventory/README.md) | Build the C7e case denominator from source-bound receipts and declarations. | neyvia |
| [script.build_T20_browser_manual](modules/script.build_T20_browser_manual/README.md) | Compile the authored Browser manual and validate its live tool bindings. | neyvia |
| [script.build_app_sdk_runtime](modules/script.build_app_sdk_runtime/README.md) | Bundle the editable SDK modules for embedded runtimes that support classic scripts. | neyvia |
| [script.build_c10_manual](modules/script.build_c10_manual/README.md) | Generate and validate only the research-assistant executable manual. | neyvia |
| [script.build_c11_parked](modules/script.build_c11_parked/README.md) | Build with the existing local VS/SDK only; no installs or global changes. | neyvia |
| [script.build_c11f_panel](modules/script.build_c11f_panel/README.md) | Replace administration probes with disposable everyday-app goals. | neyvia |
| [script.build_c1_manual](modules/script.build_c1_manual/README.md) | Add the C1 chapter without changing other authored CL chapter bytes. | neyvia |
| [script.build_c1b_manual](modules/script.build_c1b_manual/README.md) | Add the bounded driver chapter while preserving other CL chapter bytes. | neyvia |
| [script.build_c2_browser_manual](modules/script.build_c2_browser_manual/README.md) | Author the C2 effect and decision contract in the existing browser manual. | neyvia |
| [script.build_c2f_browser_manual](modules/script.build_c2f_browser_manual/README.md) | Extend the existing authored browser manual; preserve other chapters. | neyvia |
| [script.build_c2g_browser_manual](modules/script.build_c2g_browser_manual/README.md) | Author the goal cascade and drag contract in the existing browser manual. | neyvia |
| [script.build_cl_context](modules/script.build_cl_context/README.md) | Compile exact, source-bound CL startup context without runtime downloads. | neyvia |
| [script.build_claude_plugin_skills](modules/script.build_claude_plugin_skills/README.md) | Generate the agent skills: one page for Neyvia and one for each door an agent meets first. | neyvia |
| [script.build_dogfood_installer](modules/script.build_dogfood_installer/README.md) | Build the Windows installer (Neyvia_<version>_x64-setup.exe) from this checkout, for testing on this PC. | neyvia |
| [script.build_fix_browser_ui](modules/script.build_fix_browser_ui/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.build_fixcl_manual_cache](modules/script.build_fixcl_manual_cache/README.md) | Seal fully checked CL manual artifacts for fast, exact-byte cold admission. | neyvia |
| [script.build_grounded_manuals](modules/script.build_grounded_manuals/README.md) | Validate CL manual sources and regenerate their JSON and Markdown artifacts. | neyvia |
| [script.build_harness_mods](modules/script.build_harness_mods/README.md) | Generate every harness instruction, skill and exhaustive route ledger. | neyvia |
| [script.build_interface](modules/script.build_interface/README.md) | The Apply update worker builds only its chosen release folder. | neyvia |
| [script.build_mac_app](modules/script.build_mac_app/README.md) | Build the Neyvia Mac app from this checkout: npm run mac-app -- [options] | neyvia |
| [script.build_native_harness_timelapse](modules/script.build_native_harness_timelapse/README.md) | Build a compact GIF from the three real native-harness proof frames. | neyvia |
| [script.build_neyvia_support_bundle](modules/script.build_neyvia_support_bundle/README.md) | Build a privacy-safe Neyvia diagnostic bundle from allowlisted local evidence. | neyvia |
| [script.build_pandoc_reference_docx](modules/script.build_pandoc_reference_docx/README.md) | Build Neyvia's deterministic Pandoc DOCX reference document. | neyvia |
| [script.build_scroll_manual](modules/script.build_scroll_manual/README.md) | Refresh the scroll manual's schemas from its real native definitions. | neyvia |
| [script.build_t10_manual_contract](modules/script.build_t10_manual_contract/README.md) | Produce a grounded manual source for Claude's owned manuals/docs handoff. | neyvia |
| [script.build_t13_manual](modules/script.build_t13_manual/README.md) | Add the executable Evolver chapter without replacing legacy Lab procedures. | neyvia |
| [script.build_t16_probe](modules/script.build_t16_probe/README.md) | Build and launch the disposable native proof app using installed .NET only. | neyvia |
| [script.build_t17_manual](modules/script.build_t17_manual/README.md) | Generate the grounded autopilot manual from the live tool schemas. | neyvia |
| [script.build_t18_manual](modules/script.build_t18_manual/README.md) | Author the grounded per-layer contract from the live perception schemas. | neyvia |
| [script.build_t4_manual](modules/script.build_t4_manual/README.md) | Generate the T4 executable manual from its live native tool schemas. | neyvia |
| [script.build_t7_manual](modules/script.build_t7_manual/README.md) | Build the backend-owned executable sidebar manual from its live tool schemas. | neyvia |
| [script.c10c_quality](modules/script.c10c_quality/README.md) | Frozen, gold-isolated paired FRAMES evaluation for C10c (stdlib only). | neyvia |
| [script.c10d_checkpoint](modules/script.c10d_checkpoint/README.md) | Summarize a completed development experiment and append its measured ledger row. | neyvia |
| [script.c10d_study](modules/script.c10d_study/README.md) | Independent Sol ablations and frozen C10 panels, using the existing blind judge. | neyvia |
| [script.c11_cohort_learning](modules/script.c11_cohort_learning/README.md) | Production Connected Language and grounded flow receipts for owned C1 apps. | neyvia |
| [script.c11_preview_ui](modules/script.c11_preview_ui/README.md) | Render Neyvia's complete production shell against the actual native driver. | neyvia |
| [script.c13_browser_probe](modules/script.c13_browser_probe/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c13_browser_service_probe](modules/script.c13_browser_service_probe/README.md) | Exercise actual production Obscura capture and touch-input routes, hidden only. | neyvia |
| [script.c13_calibrate](modules/script.c13_calibrate/README.md) | Calibrate the C13 frozen text judge without model calls or downloads. | neyvia |
| [script.c13_contracts](modules/script.c13_contracts/README.md) | Run the compiled taste-harness CL contracts through the existing CL-Skill evaluator. | neyvia |
| [script.c13_lesson_replay](modules/script.c13_lesson_replay/README.md) | Rerun fresh Luna first drafts with/without a quarantined lesson through C9. | neyvia |
| [script.c13_motion_proof](modules/script.c13_motion_proof/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c13_obscura_host](modules/script.c13_obscura_host/README.md) | Owned hidden Obscura lifecycle for the host-side render driver; no browser fallback. | neyvia |
| [script.c13_observed](modules/script.c13_observed/README.md) | Render-owned measurements. | neyvia |
| [script.c13_render](modules/script.c13_render/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c13_run](modules/script.c13_run/README.md) | How the two R6 briefs were run with real Luna calls and the production CL completion host. It can no longer be run. | neyvia |
| [script.c13_stitch](modules/script.c13_stitch/README.md) | Compose reader-walk viewport pixels without changing the browser viewport. | neyvia |
| [script.c13_verify](modules/script.c13_verify/README.md) | Fresh CL completion checks and a compact, hash-bound C13d live receipt. | neyvia |
| [script.c13f_seal](modules/script.c13f_seal/README.md) | Seal observed C13f evidence; never infer quality or usage from artifact existence. | neyvia |
| [script.c13g_summary](modules/script.c13g_summary/README.md) | Seal observed round-9 metrics; never turn a failure into a completed task. | neyvia |
| [script.c13h_learning](modules/script.c13h_learning/README.md) | Import attributed public defects and genuine Paul preferences into separate layers. | neyvia |
| [script.c13h_prepare](modules/script.c13h_prepare/README.md) | Acquire bounded, licensed local taste assets; no credentials or global installs. | neyvia |
| [script.c13h_public_render](modules/script.c13h_public_render/README.md) | Render labelled corrective perturbations of MIT Enrico images through Obscura. | neyvia |
| [script.c13h_report](modules/script.c13h_report/README.md) | Seal observed R11 artifacts, audit learning labels and publish a blind local packet. | neyvia |
| [script.c13i_alternate](modules/script.c13i_alternate/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c13i_calibrate](modules/script.c13i_calibrate/README.md) | Measure actual frozen LAYA on real page decisions; never tune on held-out. | neyvia |
| [script.c13i_checkpoint](modules/script.c13i_checkpoint/README.md) | Preserve the inherited taste work; keep large runtime proof outside Git. | neyvia |
| [script.c13i_data](modules/script.c13i_data/README.md) | Recover all Paul labels and frozen real page decisions without training heads. | neyvia |
| [script.c13i_destinations](modules/script.c13i_destinations/README.md) | Observe an alternate real filing destination; never manufacture its status. | neyvia |
| [script.c13i_jobs](modules/script.c13i_jobs/README.md) | Hidden owned R12 compiled jobs, with detached capture and durable PIDs. | neyvia |
| [script.c13i_labels](modules/script.c13i_labels/README.md) | Export all used Paul records and real retention decisions without training. | neyvia |
| [script.c13i_negative](modules/script.c13i_negative/README.md) | Exercise failure and abstention routes using recorded real-page cases. | neyvia |
| [script.c13i_pixel_gate](modules/script.c13i_pixel_gate/README.md) | Select a head-free nearest-real-repair gate on calibration pages only. | neyvia |
| [script.c13i_reconcile_preflight](modules/script.c13i_reconcile_preflight/README.md) | Preserve the unmatched old-checker experiment and restore a matched seed. | neyvia |
| [script.c13i_report](modules/script.c13i_report/README.md) | Bind R12 blind screenshots, actual usage and bounded admission evidence. | neyvia |
| [script.c13i_run](modules/script.c13i_run/README.md) | Resumable R12 page comparison, using Obscura and metered tool-free models. | neyvia |
| [script.c13i_status](modules/script.c13i_status/README.md) | Bounded R12 status projection; never scans browser profiles or model streams. | neyvia |
| [script.c13i_usage](modules/script.c13i_usage/README.md) | Read only this task's orchestration token counter; no unrelated transcript output. | neyvia |
| [script.c13i_verify](modules/script.c13i_verify/README.md) | Compile and run only the authored R12 Connected Language contracts. | neyvia |
| [script.c1_comparison_checker](modules/script.c1_comparison_checker/README.md) | Fresh disposable fixtures and independent read-only C1 comparison checks. | neyvia |
| [script.c1_comparison_execution](modules/script.c1_comparison_execution/README.md) | Owned attempts and paired scoring for the immutable computer-use panel. | neyvia |
| [script.c1_native_benchmark](modules/script.c1_native_benchmark/README.md) | Bounded C1 Windows app benchmark using only windows launched by this run. | neyvia |
| [script.c1_openai_arm](modules/script.c1_openai_arm/README.md) | Launch the installed, official computer-use MCP runtime through codex exec. | neyvia |
| [script.c1cmp_visible_checker](modules/script.c1cmp_visible_checker/README.md) | Read only the newly owned Character Map field during the lead's Claude arm. | neyvia |
| [script.c2b_action_capture](modules/script.c2b_action_capture/README.md) | Fresh public observations, frozen before evaluating a changed representation. | neyvia |
| [script.c2b_comparator_probe](modules/script.c2b_comparator_probe/README.md) | Lead-owned capability probes. | neyvia |
| [script.c2b_laya_service](modules/script.c2b_laya_service/README.md) | Start exactly one warm task-owned LAYA CPU process on an explicit port. | neyvia |
| [script.c2b_live_loop](modules/script.c2b_live_loop/README.md) | Exercise the real owner-authenticated browser -> resident CPU decision path. | neyvia |
| [script.c2b_native_benchmark](modules/script.c2b_native_benchmark/README.md) | Actual owner HTTP -> production browser -> native/Obscura journeys. | neyvia |
| [script.c2b_public_answers](modules/script.c2b_public_answers/README.md) | Derive requested answer fields from the exact retained live CL observations. | neyvia |
| [script.c2b_public_benchmark](modules/script.c2b_public_benchmark/README.md) | Live, owner-authenticated production browser runs; evidence is never a mock. | neyvia |
| [script.c2c_cleanup](modules/script.c2c_cleanup/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c2c_control](modules/script.c2c_control/README.md) | Positional CLI to the owned task coordinator, never a second browser engine. | neyvia |
| [script.c2c_fill_proof](modules/script.c2c_fill_proof/README.md) | Supplemental production fill check; never replaces frozen benchmark attempts. | neyvia |
| [script.c2c_freeze_tasks](modules/script.c2c_freeze_tasks/README.md) | Freeze public goals before acquisition. | neyvia |
| [script.c2c_gate_audit](modules/script.c2c_gate_audit/README.md) | Rescore retained real model replies and production gates without a service. | neyvia |
| [script.c2c_operator](modules/script.c2c_operator/README.md) | Small CL operator view. | neyvia |
| [script.c2c_webvoyager](modules/script.c2c_webvoyager/README.md) | Owned real-browser operator harness; no answers, route hints or references. | neyvia |
| [script.c2d_batch_now](modules/script.c2d_batch_now/README.md) | Refresh and bind a preplanned semantic batch without a model round trip. | neyvia |
| [script.c2d_booking_dates](modules/script.c2d_booking_dates/README.md) | Operator plan uses only live named controls; no guessed routes or answers. | neyvia |
| [script.c2d_compact_history](modules/script.c2d_compact_history/README.md) | Losslessly compress own untracked historical receipts; keep live citations. | neyvia |
| [script.c2d_control](modules/script.c2d_control/README.md) | Explicit-port operator; JSON uses base64 transport to avoid shell escaping. | neyvia |
| [script.c2d_dom_recovery](modules/script.c2d_dom_recovery/README.md) | Real production Obscura checks for the interrupted DOM changes. | neyvia |
| [script.c2d_extract_pentagram](modules/script.c2d_extract_pentagram/README.md) | Correct a terminal answer only from its own verified, retained live images. | neyvia |
| [script.c2d_failure_audit](modules/script.c2d_failure_audit/README.md) | Curated causal audit of the frozen C2c run. | neyvia |
| [script.c2d_grade](modules/script.c2d_grade/README.md) | Independent human-reviewed verdicts, pinned to exact executor answers. | neyvia |
| [script.c2d_inspect_receipt](modules/script.c2d_inspect_receipt/README.md) | Read actual same-ID native failures; never dispatch or replay an effect. | neyvia |
| [script.c2d_native_receipt_proof](modules/script.c2d_native_receipt_proof/README.md) | Actual WebView2 single-dispatch failed-wait receipts, current source and binary. | neyvia |
| [script.c2d_owner_grant](modules/script.c2d_owner_grant/README.md) | Explicit owner regrant after native navigation; never triggered by page content. | neyvia |
| [script.c2d_resource_proof](modules/script.c2d_resource_proof/README.md) | One actual DOM-click/fetch attempt; no inferred resource-policy proof. | neyvia |
| [script.c2d_site_proof](modules/script.c2d_site_proof/README.md) | Real production commands: site learning/reuse/demotion and single-dispatch batches. | neyvia |
| [script.c2d_token_meter](modules/script.c2d_token_meter/README.md) | Reads only session_meta, turn_context.model and token_count numeric fields. | neyvia |
| [script.c2d_webvoyager](modules/script.c2d_webvoyager/README.md) | Owned real-browser operator harness; no answers, route hints or references. | neyvia |
| [script.c2f_answers](modules/script.c2f_answers/README.md) | Deterministic fresh-observation extraction. | neyvia |
| [script.c2f_build_obscura](modules/script.c2f_build_obscura/README.md) | Run from the owned nx-c2-browser worktree after task-local admission/vendor. | neyvia |
| [script.c2f_engine_fetch_proof](modules/script.c2f_engine_fetch_proof/README.md) | Causal loader proof: fast dependency survives a pending optional response. | neyvia |
| [script.c2f_grade](modules/script.c2f_grade/README.md) | An independent semantic review is an input, never inferred from executor status. | neyvia |
| [script.c2f_pane_proof](modules/script.c2f_pane_proof/README.md) | Owned headless runtime and actual React right-pane controls; no desktop GUI. | neyvia |
| [script.c2f_profile](modules/script.c2f_profile/README.md) | One measured end-to-end task: cold manual admission, then parameterized replay. | neyvia |
| [script.c2f_replay](modules/script.c2f_replay/README.md) | Replay prior verified control procedures against fresh pages; no golden answers. | neyvia |
| [script.c2f_script_proof](modules/script.c2f_script_proof/README.md) | Real native tool admission, restart persistence, early goal exit and failure quarantine. | neyvia |
| [script.c2f_search_compile](modules/script.c2f_search_compile/README.md) | Re-admit an actual previously successful CL search, then vary its input. | neyvia |
| [script.c2f_site_flows](modules/script.c2f_site_flows/README.md) | Reusable, observation-only plans. | neyvia |
| [script.c2g_admit_obscura](modules/script.c2g_admit_obscura/README.md) | Admit only a completed offline source build after an actual Obscura journey. | neyvia |
| [script.c2g_bbc_chronology](modules/script.c2g_bbc_chronology/README.md) | Bounded diagnostic operator: only browser-observed BBC links and controls. | neyvia |
| [script.c2g_bbc_feed_probe](modules/script.c2g_bbc_feed_probe/README.md) | BBC-owned feed discovery from observed controls and hrefs. | neyvia |
| [script.c2g_booking_flow](modules/script.c2g_booking_flow/README.md) | Booking plans use goal inputs and freshly observed semantic controls only. | neyvia |
| [script.c2g_browser_abilities](modules/script.c2g_browser_abilities/README.md) | Actual owned Obscura network/render/DOM browser abilities, no mock result. | neyvia |
| [script.c2g_browser_port_contract](modules/script.c2g_browser_port_contract/README.md) | Run port admission parsers only; no socket or HTTP request to the extra range. | neyvia |
| [script.c2g_browser_preferences](modules/script.c2g_browser_preferences/README.md) | Real typed host API -> new engine context -> page CSS and matchMedia. | neyvia |
| [script.c2g_build_native](modules/script.c2g_build_native/README.md) | Reuse the admitted task build cache and installed direct toolchain, offline. | neyvia |
| [script.c2g_build_obscura](modules/script.c2g_build_obscura/README.md) | Run from the owned nx-c2-browser worktree after task-local admission/vendor. | neyvia |
| [script.c2g_compiled_recovery](modules/script.c2g_compiled_recovery/README.md) | Continue known acquisition in the ordinary engine after a rendering retry. | neyvia |
| [script.c2g_finalize_engine_patch](modules/script.c2g_finalize_engine_patch/README.md) | Refresh cumulative portable patch after evidence-driven repairs. | neyvia |
| [script.c2g_native_abilities](modules/script.c2g_native_abilities/README.md) | Exercise the actual already attached private-desktop WebView2 bridge. | neyvia |
| [script.c2g_ordinary_latency](modules/script.c2g_ordinary_latency/README.md) | Matched ordinary page-load/fetch probe; no extrapolation to public-task latency. | neyvia |
| [script.c2g_patch_engine](modules/script.c2g_patch_engine/README.md) | Apply the bounded C2g browser feature patch to the already admitted source. | neyvia |
| [script.c2g_patch_fragment_render](modules/script.c2g_patch_fragment_render/README.md) | Preserve retained media/fonts when capture URL differs only by fragment. | neyvia |
| [script.c2g_scroll_background](modules/script.c2g_scroll_background/README.md) | Actual screenshot regression: ordinary scroll versus same-document fragment. | neyvia |
| [script.c2g_seal](modules/script.c2g_seal/README.md) | Seal completed evidence. | neyvia |
| [script.c2g_site_controls](modules/script.c2g_site_controls/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c2g_task_proof](modules/script.c2g_task_proof/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c2h_admit_websocket](modules/script.c2h_admit_websocket/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c2h_apply_upstream](modules/script.c2h_apply_upstream/README.md) | Resolve only the two context conflicts in Apache-2.0 Obscura PR #1080. | neyvia |
| [script.c2h_build_patch](modules/script.c2h_build_patch/README.md) | Portable delta against the preserved fork, excluding scratch Git registration. | neyvia |
| [script.c2h_context_proof](modules/script.c2h_context_proof/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c2h_handoff_proof](modules/script.c2h_handoff_proof/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c2h_handoff_ui](modules/script.c2h_handoff_ui/README.md) | Build the actual AgentLive component in a disposable owned pane fixture. | neyvia |
| [script.c2h_merge_segments](modules/script.c2h_merge_segments/README.md) | Join settled, disjoint fresh-task segments. | neyvia |
| [script.c2h_planner_proof](modules/script.c2h_planner_proof/README.md) | Real typed Luna judge calls plus bounded checks of the adapted stall logic. | neyvia |
| [script.c2h_receipt](modules/script.c2h_receipt/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c2h_recovery_proof](modules/script.c2h_recovery_proof/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c2h_review](modules/script.c2h_review/README.md) | Separate post-run evaluator; executor status and internal done judges are withheld. | neyvia |
| [script.c2h_upstream_tests](modules/script.c2h_upstream_tests/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c2h_websocket_proof](modules/script.c2h_websocket_proof/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.c4_quality](modules/script.c4_quality/README.md) | Independent, bounded R4 artifact checks; never reads the blind answer key. | neyvia |
| [script.c4c_browser](modules/script.c4c_browser/README.md) | C4c owned Obscura checks. No Chromium launch, fallback, or personal tabs. | neyvia |
| [script.c4c_quality](modules/script.c4c_quality/README.md) | R5 blind artifact checks. No answer keys; identical checks for both arms. | neyvia |
| [script.c7_dependencies](modules/script.c7_dependencies/README.md) | Explicit, workspace-owned C7 dependencies; never install into System Python. | neyvia |
| [script.c8_backend](modules/script.c8_backend/README.md) | Start unmodified selected Neyvia source with an explicit empty harness scope. | neyvia |
| [script.c8_desktop_guard](modules/script.c8_desktop_guard/README.md) | Read-only desktop sampling for the owned C8 process tree. Never sends input. | neyvia |
| [script.c8_fixtures](modules/script.c8_fixtures/README.md) | Authored C8d fixture catalog; materialize only disposable task-local inputs. | neyvia |
| [script.c8_headless](modules/script.c8_headless/README.md) | Task-only restrictions on real Playwright transports; no result substitution. | neyvia |
| [script.c8_journey](modules/script.c8_journey/README.md) | Disposable UI journey worker using a pinned Neyvia's headless T18 code. | neyvia |
| [script.c8_scope](modules/script.c8_scope/README.md) | Process-local socket boundary for owned C8 services and journey workers. | neyvia |
| [script.c8d_worker](modules/script.c8d_worker/README.md) | Execute one source-bound manual journey through an owned headless web page. | neyvia |
| [script.c8e_browser_checks](modules/script.c8e_browser_checks/README.md) | Observe genuine Harness worker capacity waits without provider dispatch. | neyvia |
| [script.c8e_bug_checks](modules/script.c8e_bug_checks/README.md) | Confined real effects for four previously unauthored runtime procedures. | neyvia |
| [script.c8e_design_checks](modules/script.c8e_design_checks/README.md) | Run existing design owners with owned output and a real headless browser. | neyvia |
| [script.c8e_effects](modules/script.c8e_effects/README.md) | Fresh producer/effect checks for C8e's former empty status-read passes. | neyvia |
| [script.c8e_extra_effects](modules/script.c8e_extra_effects/README.md) | Additional C8e journeys through real owners, peers and mounted app controls. | neyvia |
| [script.c8e_host_effects](modules/script.c8e_host_effects/README.md) | Fresh durable/OS observations of the original B host contract runners. | neyvia |
| [script.c8e_local_checks](modules/script.c8e_local_checks/README.md) | Fresh independent effects for locally satisfied prerequisites. | neyvia |
| [script.c8e_onboarding](modules/script.c8e_onboarding/README.md) | Run the real local pack staging owner in a confined hidden child. | neyvia |
| [script.c8e_prerequisites](modules/script.c8e_prerequisites/README.md) | C8e prerequisite inventory and real scratch-owner preparation. | neyvia |
| [script.c8e_scroll_checks](modules/script.c8e_scroll_checks/README.md) | Authored untrusted pack inputs for the real no-inference validator journey. | neyvia |
| [script.c8e_session_checks](modules/script.c8e_session_checks/README.md) | Real stored Neyvia conversations prove reversible session overlays. | neyvia |
| [script.c8e_sidebar](modules/script.c8e_sidebar/README.md) | Pinned local embeddings and real stored-user-transcript sidebar journeys. | neyvia |
| [script.c8e_slim_build](modules/script.c8e_slim_build/README.md) | Produce a signed slim installer using only existing local offline tools. | neyvia |
| [script.c8e_speech](modules/script.c8e_speech/README.md) | Run the installed speech engine on CPU with a task-local write/network fence. | neyvia |
| [script.c8e_state_effects](modules/script.c8e_state_effects/README.md) | Mounted draft, file-admission and owner-state witnesses for C8e. | neyvia |
| [script.c8e_terminal](modules/script.c8e_terminal/README.md) | Scope the real private ConPTY shell to disposable profile and history state. | neyvia |
| [script.c8e_ui_effects](modules/script.c8e_ui_effects/README.md) | Real mounted actions for the layout, setup and launcher proof chapters. | neyvia |
| [script.c8e_verify_slim](modules/script.c8e_verify_slim/README.md) | Independently inspect the actual guarded producer; never execute its installer. | neyvia |
| [script.c8e_vite.config](modules/script.c8e_vite.config/README.md) | Package the actual design specimens as well as the product. | neyvia |
| [script.c8f_native](modules/script.c8f_native/README.md) | Execute the frozen C8 native manuals against an owned C11 application. | neyvia |
| [script.c8f_provider](modules/script.c8f_provider/README.md) | Bounded real Codex provider call; saved login stays inside the official CLI. | neyvia |
| [script.c8f_recount](modules/script.c8f_recount/README.md) | Recount C8f evidence without promoting partial effects into F10 passes. | neyvia |
| [script.c8f_sidebar](modules/script.c8f_sidebar/README.md) | Real stored conversations, sidebar bus effects and reversible cleanup. | neyvia |
| [script.c8f_sync](modules/script.c8f_sync/README.md) | Native Syncthing actions through Neyvia's selected producer and CL manual. | neyvia |
| [script.c8g_native](modules/script.c8g_native/README.md) | Run the integrated native journey from an explicitly private process desktop. | neyvia |
| [script.c8h_conpty](modules/script.c8h_conpty/README.md) | Bounded ConPTY desktop diagnostic; never switches desktops or shows UI. | neyvia |
| [script.c8h_f10](modules/script.c8h_f10/README.md) | Fresh bounded F10 batches. Execution receipts never substitute for full passes. | neyvia |
| [script.c8h_harness](modules/script.c8h_harness/README.md) | Bootstrap the worktree's real compact MCP/CL gateway with bounded output. | neyvia |
| [script.c8h_recount](modules/script.c8h_recount/README.md) | Keep C8h's preserved denominator and fresh authority boundaries explicit. | neyvia |
| [script.c8h_remote](modules/script.c8h_remote/README.md) | Actual loopback remote manuals against an owned private native window. | neyvia |
| [script.c9b_backend](modules/script.c9b_backend/README.md) | Owned proof backend with protected-read and socket boundaries installed first. | neyvia |
| [script.c9c_backend](modules/script.c9c_backend/README.md) | Isolated production handlers for hidden Neyvia browser rubric proof. | neyvia |
| [script.c9c_lifecycle](modules/script.c9c_lifecycle/README.md) | Real Luna feedback -> paired executable trial -> HTTP revert proof. | neyvia |
| [script.c9c_native](modules/script.c9c_native/README.md) | Launch the owned Neyvia browser on a verified separate Windows desktop. | neyvia |
| [script.calm_overview_probe](modules/script.calm_overview_probe/README.md) | Headless read-only journey against the local PC service. | neyvia |
| [script.capture_marketplace_trailer](modules/script.capture_marketplace_trailer/README.md) | Continuous, real product captures. | neyvia |
| [script.capture_mobile_navigation_options](modules/script.capture_mobile_navigation_options/README.md) | Design sketches requested before implementation. | neyvia |
| [script.capture_n6_assets](modules/script.capture_n6_assets/README.md) | Asset audit captures (proof/n6-cloud/assets): the context ring, its popover and the Context card for every seeded app, in Morning (light), Forest (dark) and North Star, at desktop width and at 375 px. | neyvia |
| [script.capture_n6_sidebar](modules/script.capture_n6_sidebar/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.capture_native_evolution](modules/script.capture_native_evolution/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.capture_recognition_followups](modules/script.capture_recognition_followups/README.md) | Real read-only service data. | neyvia |
| [script.capture_summary_installed](modules/script.capture_summary_installed/README.md) | Installed app only. | neyvia |
| [script.capture_theme_pairs](modules/script.capture_theme_pairs/README.md) | Screenshot every main screen of the shell in two themes and put each pair side by side (plan 19 R3: light themes as good as dark). | neyvia |
| [script.change_check](modules/script.change_check/README.md) | Check a change by itself: fast checks first, slow ones only where it touched, one plain line at the end. | neyvia |
| [script.check_C7e_deadline_retention](modules/script.check_C7e_deadline_retention/README.md) | Check deadline-receipt retention contracts using disposable local metadata. | neyvia |
| [script.check_connected_codex_chats](modules/script.check_connected_codex_chats/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.check_dispatch_returns](modules/script.check_dispatch_returns/README.md) | Check handler imports in guarded name dispatches have executable calls. | neyvia |
| [script.check_external_chat_inventory](modules/script.check_external_chat_inventory/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.check_hermes_subscription_route](modules/script.check_hermes_subscription_route/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.check_installer_size](modules/script.check_installer_size/README.md) | Enforce the Neyvia core installer's size budget and content rules. | neyvia |
| [script.check_live_ui](modules/script.check_live_ui/README.md) | Apply update's real boot check, before and after switching. | neyvia |
| [script.check_marketplace_startup](modules/script.check_marketplace_startup/README.md) | Run the real store startup contracts with disposable, explicitly isolated state. | neyvia |
| [script.check_neyvia_candidate](modules/script.check_neyvia_candidate/README.md) | Real candidate boot gate, reused by Settings and the release worker. | neyvia |
| [script.check_neyvia_marketplace_toolchain](modules/script.check_neyvia_marketplace_toolchain/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.check_preview_frame_loader](modules/script.check_preview_frame_loader/README.md) | Bundled as the interface is built: the thread groups reach nxBus.js, which reads Vite's import.meta.env. | neyvia |
| [script.check_preview_permission](modules/script.check_preview_permission/README.md) | Run against an explicitly started, disposable source backend, never production. | neyvia |
| [script.check_release_repository](modules/script.check_release_repository/README.md) | Stop a release that was started in the wrong repository. The two release workflows run this first; nothing to install. | neyvia |
| [script.check_workflow_publication_integrity](modules/script.check_workflow_publication_integrity/README.md) | Fail closed when GitHub Actions can silently mutate NEYVIA publication state. | neyvia |
| [script.checkpoint_C7e](modules/script.checkpoint_C7e/README.md) | Record current completed C7 contract families without claiming full coverage. | neyvia |
| [script.cl11_boundary_review](modules/script.cl11_boundary_review/README.md) | Inspect owned native event inputs; never inspect protected targets themselves. | neyvia |
| [script.cl11_data_probe](modules/script.cl11_data_probe/README.md) | Actual stdio Notes content must preserve ordinary business identifiers. | neyvia |
| [script.cl11_finish_report](modules/script.cl11_finish_report/README.md) | Append method and transcript evidence without regrading the frozen cohort. | neyvia |
| [script.cl11_native_review](modules/script.cl11_native_review/README.md) | Conservative, reproducible evidence index for CL11 native transcripts. | neyvia |
| [script.cl11_playwright_mcp](modules/script.cl11_playwright_mcp/README.md) | Task-local raw Playwright MCP for native-alone runs. No manual or CL adapter. | neyvia |
| [script.cl11_review](modules/script.cl11_review/README.md) | Bounded Claude review of the authored CL11 task set; no tool access. | neyvia |
| [script.cl11_semantic_native_review](modules/script.cl11_semantic_native_review/README.md) | Visible native transcript evidence with hash-bound human semantic annotations. | neyvia |
| [script.cl_benchmark](modules/script.cl_benchmark/README.md) | Run the fixed five-layer paired Connected Language evaluation on real models. | neyvia |
| [script.cl_compile_manuals](modules/script.cl_compile_manuals/README.md) | Compile authored Connected Language manuals to the existing JSON artifact. | neyvia |
| [script.cl_conformance](modules/script.cl_conformance/README.md) | Run production CL syntax/semantic audits without executing tool effects. | handoff-recovery |
| [script.cl_differential](modules/script.cl_differential/README.md) | Compare CL projections, proof declarations and guard evidence without dispatching effects. | neyvia |
| [script.cl_evidence](modules/script.cl_evidence/README.md) | Export and verify the bounded CL handoff from task-owned real-run receipts. | neyvia |
| [script.cl_inventory](modules/script.cl_inventory/README.md) | Inventory the actual agent-facing contracts before and after CL migration. | neyvia |
| [script.cl_shadow_goals](modules/script.cl_shadow_goals/README.md) | Run both host guard evaluators against the exact same live observer reads in a proof worker. | neyvia |
| [script.cl_token_meter](modules/script.cl_token_meter/README.md) | Measure input text with exact o200k and a labelled Claude approximation. | neyvia |
| [script.claude_plan_limits](modules/script.claude_plan_limits/README.md) | Collect Claude's documented status-line windows, or launch its UI without an AI turn. | neyvia |
| [script.claudex](modules/script.claudex/README.md) | claudex.ps1 — PowerShell equivalent of Tibo's claudex alias (Windows) Usage: . | neyvia |
| [script.close_c11g_bureaus](modules/script.close_c11g_bureaus/README.md) | Release only empty, inactive Bureau UUIDs recorded by this task's receipts. | neyvia |
| [script.codex_local_oauth_helper](modules/script.codex_local_oauth_helper/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.collect-t5-evidence](modules/script.collect-t5-evidence/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.collect_dependency_license_evidence](modules/script.collect_dependency_license_evidence/README.md) | Record which licence every dependency of the Windows release declares, from exactly the packages the lock files name. | neyvia |
| [script.collect_fix_evidence](modules/script.collect_fix_evidence/README.md) | Bind FIX's actual receipts, final checks, commits and remaining work. | neyvia |
| [script.compact_C7d_evidence](modules/script.compact_C7d_evidence/README.md) | Prune owned disposable fixtures after preserving referenced evidence bytes. | neyvia |
| [script.compaction_replay](modules/script.compaction_replay/README.md) | Replay a copy of a long native chat through PromptContract + fading + SessionCompactor, call by call. | neyvia |
| [script.component_graph](modules/script.component_graph/README.md) | Compute Neyvia's component graph from real imports and write the component map. | neyvia |
| [script.control_route_interaction_smoke](modules/script.control_route_interaction_smoke/README.md) | DEPRECATED as a product UI gate. | neyvia |
| [script.control_route_smoke](modules/script.control_route_smoke/README.md) | DEPRECATED as a product UI gate. | neyvia |
| [script.control_route_visual_smoke](modules/script.control_route_visual_smoke/README.md) | DEPRECATED as a product UI gate. | neyvia |
| [script.core_sdk_seam_proof](modules/script.core_sdk_seam_proof/README.md) | Evidence: an out-of-repo caller judges its own scene with its own predicates (plan 23 SDK seam). | neyvia |
| [script.craft_author_mods](modules/script.craft_author_mods/README.md) | Author the ArtCraft Craft mods: apps/<app>/neyvia.module.json, <app>_mod.py, host-contract.json and the | neyvia |
| [script.design_coach_ab](modules/script.design_coach_ab/README.md) | Same model, with and without Neyvia: redesign Neyvia's own UI, then judge blind. | neyvia |
| [script.design_language_check](modules/script.design_language_check/README.md) | Measure off-token CSS values; no browser, service, tests or dependency needed. | neyvia |
| [script.design_look](modules/script.design_look/README.md) | Render, replay and look: the builder's check before handing over a site. | neyvia |
| [script.design_normalize](modules/script.design_normalize/README.md) | Mechanical edits for the owned review scope. | neyvia |
| [script.design_proof](modules/script.design_proof/README.md) | Verify owned Obscura artifacts, never substitute source checks for rendered states. | neyvia |
| [script.design_review](modules/script.design_review/README.md) | Source-backed token inventory and repeatable consistency review. | neyvia |
| [script.desktop_update_key](modules/script.desktop_update_key/README.md) | The desktop updater's signing key: where it lives and how its password is kept. | neyvia |
| [script.desktop_update_proof_service](modules/script.desktop_update_proof_service/README.md) | Start a real frozen backend for the isolated compiled-desktop update journey. | neyvia |
| [script.diagnose_C7e_rendered](modules/script.diagnose_C7e_rendered/README.md) | Run one isolated direct verifier pass to expose the rendered-family worker error. | neyvia |
| [script.diagnose_installed_learning](modules/script.diagnose_installed_learning/README.md) | Read installed learning preflights without starting a service or changing state. | neyvia |
| [script.dir_size_one](modules/script.dir_size_one/README.md) | dir_size_one.py - total size of one or more directories, printed as they finish. | neyvia |
| [script.dir_sizes](modules/script.dir_sizes/README.md) | dir_sizes.py - size of each immediate child of a root, walked in parallel threads. | neyvia |
| [script.disk_doctor](modules/script.disk_doctor/README.md) | disk_doctor.py - fast Windows disk accounting for humans and agents. | neyvia |
| [script.disk_map](modules/script.disk_map/README.md) | disk_map.py - fast categorized disk map, stdlib only, one JSON any agent can read. | neyvia |
| [script.disk_report](modules/script.disk_report/README.md) | disk_report.py - where a drive space actually went, readable by agents. | neyvia |
| [script.dogfix_browser](modules/script.dogfix_browser/README.md) | Headless user journeys against the owned running app. | neyvia |
| [script.dogfix_contracts](modules/script.dogfix_contracts/README.md) | Executable DOGFIX manual procedures; confined fixtures, no provider substitution. | neyvia |
| [script.dogfix_harness](modules/script.dogfix_harness/README.md) | Bounded command-line bridge to this worktree's Neyvia MCP/CL gateway. | neyvia |
| [script.dogfix_manual](modules/script.dogfix_manual/README.md) | Add one checked procedure to the existing authored workspace manual. | neyvia |
| [script.earshot_contract](modules/script.earshot_contract/README.md) | ASR admission contract only. | neyvia |
| [script.efficiency_log](modules/script.efficiency_log/README.md) | Receipt-backed efficiency ledger. Standard library only; never launches a provider. | neyvia |
| [script.evolve_final](modules/script.evolve_final/README.md) | Evidence script: the final EVOLVE gate + CL-compile patches against the current release candidate. | neyvia |
| [script.evolve_gate_runner](modules/script.evolve_gate_runner/README.md) | Evidence script: run one gate target from a candidate overlay inside a measurement tree. | neyvia |
| [script.evolve_proof](modules/script.evolve_proof/README.md) | Evidence script: turn evolve run summaries into the plan-25 proof and evaluate the CL checks. | neyvia |
| [script.evolve_run](modules/script.evolve_run/README.md) | Evidence script: run the plan-25 evolving engine on the P22 gate and verify the result. | neyvia |
| [script.export_t18_evidence](modules/script.export_t18_evidence/README.md) | Export reviewable real-run receipts; keep private runtime/auth state ignored. | neyvia |
| [script.feel2_bench](modules/script.feel2_bench/README.md) | Measure a scratch Neyvia service the way a person uses a long chat (plan 40 #7, #9, #34, #54). Not a test suite. | neyvia |
| [script.feel2_profile_map](modules/script.feel2_profile_map/README.md) | Where a Chrome CPU profile of the built app spent its time, by original source file and function (via the build's source maps). | neyvia |
| [script.feel2_profile_window](modules/script.feel2_profile_window/README.md) | The longest busy stretch of a Chrome CPU profile (no idle sample inside it), with where its time went by original source (self and inclusive). | neyvia |
| [script.feel3_feel_timing](modules/script.feel3_feel_timing/README.md) | Feel tuning (plan 40 idea 55), timed from the right moment, and kept by a later chat in the same project. | neyvia |
| [script.feel3_fix_contracts](modules/script.feel3_fix_contracts/README.md) | Each chat defect check fails on the code that had the defect and passes on this tree (wave 42, feel3). | neyvia |
| [script.feel3_speed](modules/script.feel3_speed/README.md) | Speed of the chat the way a person meets it (plan 40 ideas 7, 9, 34), on a scratch service with a copy of live chats. | neyvia |
| [script.feel3_undefined_names](modules/script.feel3_undefined_names/README.md) | Names a chat UI module uses but never imports or declares (wave 42, feel3). | neyvia |
| [script.feel3_visible_strings](modules/script.feel3_visible_strings/README.md) | Every string a person can see from a UI module (wave 42, feel3, idea 8): JSX text, the words in title, aria-label, placeholder and label attributes, string and template parts inside JSX, and string values of display keys (label, word, text, | neyvia |
| [script.feel_bench](modules/script.feel_bench/README.md) | Measure the built speed-lane app, never the live install. Not a test suite. | neyvia |
| [script.finalize_c10d](modules/script.finalize_c10d/README.md) | Seal C10d evidence, full-panel gates and honest deduplicated usage. | neyvia |
| [script.finalize_c4b](modules/script.finalize_c4b/README.md) | Bind the sealed paired panel and real pressure probes without rewriting archives. | neyvia |
| [script.finalize_t19_evidence](modules/script.finalize_t19_evidence/README.md) | Run after restarting both owned scratch backends without the proof-loopback flag. | neyvia |
| [script.fix2_scope](modules/script.fix2_scope/README.md) | FIX2-only proof authority; denials are visible, never remapped successes. | neyvia |
| [script.fix_checks](modules/script.fix_checks/README.md) | Record FIX structural gates on the operator-selected Python and explicit ports. | neyvia |
| [script.fix_classic_manuals](modules/script.fix_classic_manuals/README.md) | Maintain FIX navigation contracts in authored CL, then compile normally. | neyvia |
| [script.fix_contract](modules/script.fix_contract/README.md) | A bug fix becomes a contract that failed before the fix and passes after it (plan 41, idea 43). | neyvia |
| [script.fixcl2_acquire_sidebar_model](modules/script.fixcl2_acquire_sidebar_model/README.md) | Optional explicit acquisition; first sidebar use runs the same provisioner. | neyvia |
| [script.fixcl2_add_creative_manual](modules/script.fixcl2_add_creative_manual/README.md) | Author the focused local creative-records manual from current native schemas. | neyvia |
| [script.fixcl2_add_local_procedures](modules/script.fixcl2_add_local_procedures/README.md) | Append the FIXCL2 local procedures to the canonical JSON and CL manuals. | neyvia |
| [script.fixcl2_add_manual_procedures](modules/script.fixcl2_add_manual_procedures/README.md) | Add exact quarantined manual-edit procedures to the canonical CL pair. | neyvia |
| [script.fixcl2_add_work_manual](modules/script.fixcl2_add_work_manual/README.md) | Create the focused adaptive-work CL manual and its executable JSON artifact. | adaptive-work |
| [script.fixcl2_authority_probe](modules/script.fixcl2_authority_probe/README.md) | Real owner HTTP CL mutations and renderer-protocol adverse journeys. | neyvia |
| [script.fixcl2_browser_probe](modules/script.fixcl2_browser_probe/README.md) | Real hidden Obscura browser journey with fresh native and CL effect gates. | neyvia |
| [script.fixcl2_cold_probe](modules/script.fixcl2_cold_probe/README.md) | Cold process and warm transport timings for a real spawned CL procedure. | neyvia |
| [script.fixcl2_coordination_probe](modules/script.fixcl2_coordination_probe/README.md) | Actual local workflow recorder journey through the CL host, with byte drift. | neyvia |
| [script.fixcl2_creative_probe](modules/script.fixcl2_creative_probe/README.md) | Real CL records with exact owner state, corrupt/stale refusal, and no model calls. | neyvia |
| [script.fixcl2_documents_probe](modules/script.fixcl2_documents_probe/README.md) | Run actual PDF/Scroll owner actions and fresh document effect predicates. | neyvia |
| [script.fixcl2_durable_probe](modules/script.fixcl2_durable_probe/README.md) | Real CL host journeys for retained mission and Night Shift actions. | neyvia |
| [script.fixcl2_frontier_probe](modules/script.fixcl2_frontier_probe/README.md) | Real CL calls on disposable owner state for the FIXCL2 local frontier layer. | neyvia |
| [script.fixcl2_renderer_manual](modules/script.fixcl2_renderer_manual/README.md) | Append the renderer chapter without rewriting existing authored CL records. | neyvia |
| [script.fixcl2_renderer_probe](modules/script.fixcl2_renderer_probe/README.md) | Independently bind Claude's mounted-pane journey to the current FIXCL2 backend. | neyvia |
| [script.fixcl2_semantic_probe](modules/script.fixcl2_semantic_probe/README.md) | Exercise semantic native owner mutations and CL effect predicates in scratch. | neyvia |
| [script.fixcl2_sidebar_frontier_probe](modules/script.fixcl2_sidebar_frontier_probe/README.md) | Real offline CL sidebar grouping, model drift refusal, confirm, and undo. | neyvia |
| [script.fixcl2_terminal_probe](modules/script.fixcl2_terminal_probe/README.md) | Real hidden system-Python commands, exact terminal effects and corrupt receipt refusal. | neyvia |
| [script.fixcl2_work_probe](modules/script.fixcl2_work_probe/README.md) | Disposable real CL work actions with durable-state and refusal receipts. | neyvia |
| [script.fixcl3_app_open_manual](modules/script.fixcl3_app_open_manual/README.md) | Author exact acknowledged app/text-publication opening procedures. | neyvia |
| [script.fixcl3_app_open_probe](modules/script.fixcl3_app_open_probe/README.md) | Real app-open journeys, called inside the owned Neyvia renderer harness. | neyvia |
| [script.fixcl3_aud4_matrix](modules/script.fixcl3_aud4_matrix/README.md) | Re-run AUD4's exact 37 surfaces / 185 criteria on two source boundaries. | neyvia |
| [script.fixcl3_authority_probe](modules/script.fixcl3_authority_probe/README.md) | Real owner HTTP CL mutations and renderer-protocol adverse journeys. | neyvia |
| [script.fixcl3_capture_manual](modules/script.fixcl3_capture_manual/README.md) | Add exact HTTP-byte and native-PNG procedures to canonical existing manuals. | neyvia |
| [script.fixcl3_capture_probe](modules/script.fixcl3_capture_probe/README.md) | Real HTTP bytes and actual owned Obscura PNG through positive CL/manual gates. | neyvia |
| [script.fixcl3_cold_probe](modules/script.fixcl3_cold_probe/README.md) | Cold process and warm transport timings for a real spawned CL procedure. | neyvia |
| [script.fixcl3_configuration_manual](modules/script.fixcl3_configuration_manual/README.md) | Add exact local configuration procedures to existing canonical manuals. | neyvia |
| [script.fixcl3_configuration_probe](modules/script.fixcl3_configuration_probe/README.md) | Real CL configuration calls and independently re-read owner drift refusals. | neyvia |
| [script.fixcl3_core_probe](modules/script.fixcl3_core_probe/README.md) | Run the actual CL initializer and independent capsule hash verification. | neyvia |
| [script.fixcl3_device_pdf_probe](modules/script.fixcl3_device_pdf_probe/README.md) | Actual paired file copies and remote refusals over disposable local HTTP peers. | neyvia |
| [script.fixcl3_documents_probe](modules/script.fixcl3_documents_probe/README.md) | Run actual PDF/Scroll owner actions and fresh document effect predicates. | neyvia |
| [script.fixcl3_environment_manual](modules/script.fixcl3_environment_manual/README.md) | Author the bounded pinned environment CL procedures without editing the index. | neyvia |
| [script.fixcl3_environment_probe](modules/script.fixcl3_environment_probe/README.md) | Actual offline empty-lock uv environment and fresh task-file CL witnesses. | neyvia |
| [script.fixcl3_jobs_probe](modules/script.fixcl3_jobs_probe/README.md) | Real CL durable admission/control calls; no model/job-generation substitution. | neyvia |
| [script.fixcl3_manual_execution_manual](modules/script.fixcl3_manual_execution_manual/README.md) | Add current typed entry procedures to the existing manuals-next owner. | neyvia |
| [script.fixcl3_manual_execution_probe](modules/script.fixcl3_manual_execution_probe/README.md) | Real checked cohorts, zero-model compiled writes and exact failure recovery. | neyvia |
| [script.fixcl3_manual_gate_probe](modules/script.fixcl3_manual_gate_probe/README.md) | Exercise approved canonical wrapper preservation and actual recursion refusals. | neyvia |
| [script.fixcl3_manual_grounding_probe](modules/script.fixcl3_manual_grounding_probe/README.md) | Repair six owned manual contracts and prove strict grounding on actual registry reads. | neyvia |
| [script.fixcl3_mechanisms_manual](modules/script.fixcl3_mechanisms_manual/README.md) | Author exact frozen-lab and context compaction procedures, index owned by lead. | neyvia |
| [script.fixcl3_mechanisms_probe](modules/script.fixcl3_mechanisms_probe/README.md) | Real frozen candidate competition and durable transcript compaction witnesses. | neyvia |
| [script.fixcl3_obscura_runtime_probe](modules/script.fixcl3_obscura_runtime_probe/README.md) | Real Obscura PDF transport/parser witnesses and native canvas limitations. | neyvia |
| [script.fixcl3_projection_manual](modules/script.fixcl3_projection_manual/README.md) | Add typed observation/projection entry procedures to the existing owner. | neyvia |
| [script.fixcl3_projection_probe](modules/script.fixcl3_projection_probe/README.md) | Real local observer streams, immutable paging and large delta artifacts. | neyvia |
| [script.fixcl3_provider_manual](modules/script.fixcl3_provider_manual/README.md) | Append the exact provider procedures without rewriting historical CL types. | neyvia |
| [script.fixcl3_provider_probe](modules/script.fixcl3_provider_probe/README.md) | Actual loopback peer transport and fresh durable CL provider effect witnesses. | neyvia |
| [script.fixcl3_provision_probe](modules/script.fixcl3_provision_probe/README.md) | Fresh source/cache startup and real bounded local-peer sidebar provisioning. | neyvia |
| [script.fixcl3_records_manual](modules/script.fixcl3_records_manual/README.md) | Build the focused local-records executable manual without editing its index. | neyvia |
| [script.fixcl3_records_probe](modules/script.fixcl3_records_probe/README.md) | Retained positive CL witnesses and fresh drift refusals for every local adapter. | neyvia |
| [script.fixcl3_regression_compatibility](modules/script.fixcl3_regression_compatibility/README.md) | Resolve one obsolete FIXCL2 capture expectation with retained real FIXCL3 proof. | neyvia |
| [script.fixcl3_regression_probe](modules/script.fixcl3_regression_probe/README.md) | Replay unchanged FIXCL2 functional assertions against frozen FIXCL3 sources. | neyvia |
| [script.fixcl3_renderer_probe](modules/script.fixcl3_renderer_probe/README.md) | Current-source mounted panes and PDF in Neyvia's own headless browser. | neyvia |
| [script.fixcl5_manual_witnesses](modules/script.fixcl5_manual_witnesses/README.md) | Recover original emitted manual receipts from passing, source-current journeys. | neyvia |
| [script.fixcl7_build_obscura](modules/script.fixcl7_build_obscura/README.md) | Task-local offline build of the actual iframe renderer patch. | neyvia |
| [script.fixcl7_complete_capture_patch](modules/script.fixcl7_complete_capture_patch/README.md) | Extend the native child raster to region/PDF captures; retain portable patch. | neyvia |
| [script.fixcl7_manual_contracts](modules/script.fixcl7_manual_contracts/README.md) | Author FIXCL7 acceptance in the owning Connected Language manual. | neyvia |
| [script.fixcl7_model_usage](modules/script.fixcl7_model_usage/README.md) | Read only scoped product-replay token counters; never prompts or credentials. | neyvia |
| [script.fixcl7_patch_iframe_renderer](modules/script.fixcl7_patch_iframe_renderer/README.md) | Prepare the task-local Obscura iframe paint patch; never edit the source donor. | neyvia |
| [script.fixcl7_refresh_manuals](modules/script.fixcl7_refresh_manuals/README.md) | Check or reconcile authored CL action schemas with the registered native tools. | neyvia |
| [script.fixcl_codec_probe](modules/script.fixcl_codec_probe/README.md) | Focused codec invariant probe; production transport proof is FIXCL's runner. | neyvia |
| [script.fixcl_cold_probe](modules/script.fixcl_cold_probe/README.md) | Cold process and warm transport timings for a real spawned CL procedure. | neyvia |
| [script.fixcl_effect_journeys](modules/script.fixcl_effect_journeys/README.md) | Disposable inputs for real FIXCL transport journeys; no fake observer values. | neyvia |
| [script.fixcl_latency_probe](modules/script.fixcl_latency_probe/README.md) | Measure the real source-impact path, without invoking a desktop or provider. | neyvia |
| [script.fixcl_negative_probe](modules/script.fixcl_negative_probe/README.md) | Real refusal journeys against disposable Notes, manuals and pane requests. | neyvia |
| [script.fixcl_recycle_probe](modules/script.fixcl_recycle_probe/README.md) | Real quiet Recycle Bin conservation through CL and spawned MCP. | neyvia |
| [script.fixcl_verify](modules/script.fixcl_verify/README.md) | Real FIXCL CL-host, HTTP/plugin and spawned stdio journeys on disposable state. | neyvia |
| [script.fixture-web-session](modules/script.fixture-web-session/README.md) | Python for a verify script's disposable FluxioWebBackend. | neyvia |
| [script.fluxio-cli](modules/script.fluxio-cli/README.md) | The older name of neyvia-cli.mjs, kept so that a saved command still works. | neyvia |
| [script.free-port](modules/script.free-port/README.md) | A loopback port nothing is using right now, for a verify script's own server. | neyvia |
| [script.frontier_design_bench](modules/script.frontier_design_bench/README.md) | Run one inexpensive, resumable blind design round through the linked Neyvia pack. | neyvia |
| [script.frontier_design_queue](modules/script.frontier_design_queue/README.md) | Keep a design round's builds moving with at most N builder chats of this round in Neyvia at once. | neyvia |
| [script.gameart_recipe](modules/script.gameart_recipe/README.md) | Run a game-art recipe (a JSON list of Image Studio calls) through neyvia.cl, the route agents use, with LAYA's goal on every step. | neyvia |
| [script.gate](modules/script.gate/README.md) | Impact-scoped Connected Language release gate (no pytest or full tour). | neyvia |
| [script.generate_C7e_artifact_manual](modules/script.generate_C7e_artifact_manual/README.md) | Compile the artifact-manual Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_adapters](modules/script.generate_C7e_c7d_adapters/README.md) | Compile the c7d-adapters Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_control](modules/script.generate_C7e_c7d_control/README.md) | Compile the c7d-control Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_control_completion](modules/script.generate_C7e_c7d_control_completion/README.md) | Compile the c7d-control-completion Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_desktop](modules/script.generate_C7e_c7d_desktop/README.md) | Compile the c7d-desktop Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_engine](modules/script.generate_C7e_c7d_engine/README.md) | Compile the c7d-engine Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_native_commands](modules/script.generate_C7e_c7d_native_commands/README.md) | Compile the c7d-native-commands Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_projection](modules/script.generate_C7e_c7d_projection/README.md) | Compile the c7d-projection Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_provider_marks](modules/script.generate_C7e_c7d_provider_marks/README.md) | Compile the c7d-provider-marks Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_providers](modules/script.generate_C7e_c7d_providers/README.md) | Compile the c7d-providers Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_rendered](modules/script.generate_C7e_c7d_rendered/README.md) | Compile the c7d-rendered Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_ui](modules/script.generate_C7e_c7d_ui/README.md) | Compile the c7d-ui Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_ui_control](modules/script.generate_C7e_c7d_ui_control/README.md) | Compile the c7d-ui-control Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_ui_settings](modules/script.generate_C7e_c7d_ui_settings/README.md) | Compile the c7d-ui-settings Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_verification](modules/script.generate_C7e_c7d_verification/README.md) | Compile the c7d-verification Connected Language contract. | neyvia |
| [script.generate_C7e_c7d_wz](modules/script.generate_C7e_c7d_wz/README.md) | Compile the c7d-wz Connected Language contract. | neyvia |
| [script.generate_C7e_capabilities](modules/script.generate_C7e_capabilities/README.md) | Compile the capabilities Connected Language contract. | neyvia |
| [script.generate_C7e_capability_completion](modules/script.generate_C7e_capability_completion/README.md) | Compile the capability-completion Connected Language contract. | neyvia |
| [script.generate_C7e_capability_models](modules/script.generate_C7e_capability_models/README.md) | Compile the capability-models Connected Language contract. | neyvia |
| [script.generate_C7e_chat_shell](modules/script.generate_C7e_chat_shell/README.md) | Compile the chat-shell Connected Language contract. | neyvia |
| [script.generate_C7e_control](modules/script.generate_C7e_control/README.md) | Compile the control Connected Language contract. | neyvia |
| [script.generate_C7e_control_remaining](modules/script.generate_C7e_control_remaining/README.md) | Compile the control-remaining Connected Language contract. | neyvia |
| [script.generate_C7e_core](modules/script.generate_C7e_core/README.md) | Compile the core Connected Language contract. | neyvia |
| [script.generate_C7e_engine](modules/script.generate_C7e_engine/README.md) | Compile the engine Connected Language contract. | neyvia |
| [script.generate_C7e_family](modules/script.generate_C7e_family/README.md) | Compile a selected existing C7 builder into its executable CL family manual. | neyvia |
| [script.generate_C7e_frontend](modules/script.generate_C7e_frontend/README.md) | Compile the frontend Connected Language contract. | neyvia |
| [script.generate_C7e_host_actions_completion](modules/script.generate_C7e_host_actions_completion/README.md) | Compile the host-actions-completion Connected Language contract. | neyvia |
| [script.generate_C7e_host_runtime](modules/script.generate_C7e_host_runtime/README.md) | Compile the host-runtime Connected Language contract. | neyvia |
| [script.generate_C7e_local](modules/script.generate_C7e_local/README.md) | Compile the local Connected Language contract. | neyvia |
| [script.generate_C7e_local_completion](modules/script.generate_C7e_local_completion/README.md) | Compile the local-completion Connected Language contract. | neyvia |
| [script.generate_C7e_mission_completion](modules/script.generate_C7e_mission_completion/README.md) | Compile the mission-completion Connected Language contract. | neyvia |
| [script.generate_C7e_missions](modules/script.generate_C7e_missions/README.md) | Compile the missions Connected Language contract. | neyvia |
| [script.generate_C7e_mobile](modules/script.generate_C7e_mobile/README.md) | Compile the mobile Connected Language contract. | neyvia |
| [script.generate_C7e_models](modules/script.generate_C7e_models/README.md) | Compile the models Connected Language contract. | neyvia |
| [script.generate_C7e_native](modules/script.generate_C7e_native/README.md) | Compile the native Connected Language contract. | neyvia |
| [script.generate_C7e_native_completion](modules/script.generate_C7e_native_completion/README.md) | Compile the native-completion Connected Language contract. | neyvia |
| [script.generate_C7e_preferences_skills](modules/script.generate_C7e_preferences_skills/README.md) | Compile the preferences-skills Connected Language contract. | neyvia |
| [script.generate_C7e_providers](modules/script.generate_C7e_providers/README.md) | Compile the providers Connected Language contract. | neyvia |
| [script.generate_C7e_pure](modules/script.generate_C7e_pure/README.md) | Compile the family-scoped pure edge campaign manual from its JSON contract. | neyvia |
| [script.generate_C7e_scheduler](modules/script.generate_C7e_scheduler/README.md) | Compile the scheduler Connected Language contract. | neyvia |
| [script.generate_C7e_session_completion](modules/script.generate_C7e_session_completion/README.md) | Compile the session-completion Connected Language contract. | neyvia |
| [script.generate_C7e_sessions](modules/script.generate_C7e_sessions/README.md) | Compile the sessions Connected Language contract. | neyvia |
| [script.generate_C7e_surfaces](modules/script.generate_C7e_surfaces/README.md) | Compile the surfaces Connected Language contract. | neyvia |
| [script.generate_C7e_ui_planning_local](modules/script.generate_C7e_ui_planning_local/README.md) | Compile the ui-planning-local Connected Language contract. | neyvia |
| [script.generate_C7e_ui_remaining](modules/script.generate_C7e_ui_remaining/README.md) | Compile the ui-remaining Connected Language contract. | neyvia |
| [script.generate_dependency_inventory](modules/script.generate_dependency_inventory/README.md) | Write the deterministic Neyvia dependency inventory without network access. | neyvia |
| [script.generate_jbheaven_manual](modules/script.generate_jbheaven_manual/README.md) | Generate the authored CL manual for manual JBHEAVEN graph tools. | neyvia |
| [script.generate_module_map](modules/script.generate_module_map/README.md) | Generate or check the source-derived module registry; no test framework. | neyvia |
| [script.generate_redteam_manual](modules/script.generate_redteam_manual/README.md) | Keep the authored red-team CL manual aligned with its native tool schemas. | neyvia |
| [script.glm_ui_redesign_proof](modules/script.glm_ui_redesign_proof/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.gui_harness](modules/script.gui_harness/README.md) | Bounded access to this worktree's compact Neyvia MCP server (GUI track). | neyvia |
| [script.gui_shots](modules/script.gui_shots/README.md) | GUI-track Obscura journeys on explicitly owned ports; no browser fallback. | neyvia |
| [script.harness-evolution.behavior](modules/script.harness-evolution.behavior/README.md) | Supplemental checks for reviewed, fixed artifacts only. | neyvia |
| [script.harness-evolution.cases](modules/script.harness-evolution.cases/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.compare](modules/script.harness-evolution.compare/README.md) | Run from the repository root. | neyvia |
| [script.harness-evolution.confirm](modules/script.harness-evolution.confirm/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.connected](modules/script.harness-evolution.connected/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.corrections](modules/script.harness-evolution.corrections/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.crosscheck](modules/script.harness-evolution.crosscheck/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.fresh](modules/script.harness-evolution.fresh/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.generate](modules/script.harness-evolution.generate/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.handover](modules/script.harness-evolution.handover/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.handover-check](modules/script.harness-evolution.handover-check/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.later](modules/script.harness-evolution.later/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.lessons](modules/script.harness-evolution.lessons/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.materials](modules/script.harness-evolution.materials/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.repeat-check](modules/script.harness-evolution.repeat-check/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.repeated](modules/script.harness-evolution.repeated/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.surfaces](modules/script.harness-evolution.surfaces/README.md) | Offline CPU preview. | neyvia |
| [script.harness-evolution.transfer](modules/script.harness-evolution.transfer/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.harness-evolution.verify](modules/script.harness-evolution.verify/README.md) | Node assertions on production JSON results in a disposable, offline workspace. | neyvia |
| [script.harness_roundtrip](modules/script.harness_roundtrip/README.md) | The native harness end to end with a scripted model: what the model really receives back from a tool call. | neyvia |
| [script.human_journey](modules/script.human_journey/README.md) | Headless, isolated human-style preview journeys with per-step LAYA geometry. | neyvia |
| [script.import_real_agent_proof_bundle](modules/script.import_real_agent_proof_bundle/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.inception_gate_api](modules/script.inception_gate_api/README.md) | JSON batch interface to the same Inception gate used by native tools. | neyvia |
| [script.install-neyvia-controller-startup](modules/script.install-neyvia-controller-startup/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.install_cua_driver](modules/script.install_cua_driver/README.md) | Stage the pinned MIT Cua Driver for this user; never install globally or start services. | neyvia |
| [script.install_nas_runtime_stack](modules/script.install_nas_runtime_stack/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.int2_audit](modules/script.int2_audit/README.md) | Review INT2 lost-line findings against retained AST owners and CL semantics. | neyvia |
| [script.int2_follow_proof](modules/script.int2_follow_proof/README.md) | Real FOLLOW HTTP/tool journeys on the explicitly selected integration server. | neyvia |
| [script.int2_follow_remote](modules/script.int2_follow_remote/README.md) | Real two-backend/native FOLLOW proof. Never reads saved credentials. | neyvia |
| [script.int2_http_proof](modules/script.int2_http_proof/README.md) | Real CL 1.1 calls through plugin, HTTP, web dispatch and desktop forwarding. | neyvia |
| [script.int2_merge_text](modules/script.int2_merge_text/README.md) | Redo a conflicted Git three-way text merge with normalized temporary inputs. | neyvia |
| [script.int2_pytest_compare](modules/script.int2_pytest_compare/README.md) | Compare complete guarded pytest runs by exact node IDs and phase outcomes. | neyvia |
| [script.int2_pytest_composite](modules/script.int2_pytest_composite/README.md) | Verify complete final pytest coverage, retaining raw runs and real replacements. | neyvia |
| [script.int2_pytest_guard](modules/script.int2_pytest_guard/README.md) | INT2 test-only audit guard and exact pytest outcome recorder. | neyvia |
| [script.int2_pytest_run](modules/script.int2_pytest_run/README.md) | Run pytest in an isolated source snapshot with the INT2 safety boundary. | neyvia |
| [script.int2_pytest_snapshot](modules/script.int2_pytest_snapshot/README.md) | Capture current tracked source bytes for an isolated INT2 pytest run. | neyvia |
| [script.int2_resolve_http](modules/script.int2_resolve_http/README.md) | Retain night-specific HTTP guards in FOLLOW's extracted HTTP owner. | neyvia |
| [script.int2_server](modules/script.int2_server/README.md) | Serve the production HTTP handler on one explicitly owned INT2 scratch root. | neyvia |
| [script.int2_sidebar](modules/script.int2_sidebar/README.md) | Real HTTP sidebar proof against 900 persisted chats on an isolated native backend. | neyvia |
| [script.int3_align_proof_manifests](modules/script.int3_align_proof_manifests/README.md) | Regenerate enforcement sites from authoritative CL-compiled contracts. | neyvia |
| [script.int3_checks](modules/script.int3_checks/README.md) | Record the requested per-merge structural checks without changing shared state. | neyvia |
| [script.int3_closeout](modules/script.int3_closeout/README.md) | Assemble INT3 acceptance from completed real receipts, retaining limitations. | neyvia |
| [script.int3_contracts](modules/script.int3_contracts/README.md) | Reconcile proof migrations by identity while keeping authored CL authoritative. | neyvia |
| [script.int3_finish_sources](modules/script.int3_finish_sources/README.md) | Align authored proof interfaces with the complete integrated dispatcher. | neyvia |
| [script.int3_guard_probe](modules/script.int3_guard_probe/README.md) | Exercise synchronous deadlines in a disposable, deliberately failing suite. | neyvia |
| [script.int3_historical_laya_checks](modules/script.int3_historical_laya_checks/README.md) | Supplement the missing early related check with exact first-merge source. | neyvia |
| [script.int3_laya_proof](modules/script.int3_laya_proof/README.md) | Real paired Evolver execution for LAYA binding, using a bounded CPU fixture. | neyvia |
| [script.int3_loss_review](modules/script.int3_loss_review/README.md) | Read-only semantic inventory for INT3 merges; writes only its review receipt. | neyvia |
| [script.int3_node_compare](modules/script.int3_node_compare/README.md) | Compare the exact surviving Node test declarations and failures. | neyvia |
| [script.int3_node_guard](modules/script.int3_node_guard/README.md) | Test-only proof boundary: bind ephemeral test listeners to an assigned port. | neyvia |
| [script.int3_ports](modules/script.int3_ports/README.md) | Review/apply explicit fixture-port selection to Python and JS proof sources. | neyvia |
| [script.int3_prepare_native](modules/script.int3_prepare_native/README.md) | Prepare the exact small upstream binary required by the existing B proof. | neyvia |
| [script.int3_pytest_compare](modules/script.int3_pytest_compare/README.md) | Compare matched INT3 runs, preserving exact failure and finished-ID sets. | neyvia |
| [script.int3_pytest_guard](modules/script.int3_pytest_guard/README.md) | INT3 test-only audit guard and exact pytest outcome recorder. | neyvia |
| [script.int3_pytest_run](modules/script.int3_pytest_run/README.md) | Run pytest in an isolated source snapshot with the INT3 safety boundary. | neyvia |
| [script.int3_pytest_snapshot](modules/script.int3_pytest_snapshot/README.md) | Freeze exact Git ref source bytes inside INT3 for matched isolated tests. | neyvia |
| [script.int3_reseal](modules/script.int3_reseal/README.md) | Bind changed integration source bytes without rewriting historical run outcomes. | neyvia |
| [script.int3_resolve_ms](modules/script.int3_resolve_ms/README.md) | Reviewed structural M/S resolution; CL sources supply all manual semantics. | neyvia |
| [script.int3_resolve_proofs](modules/script.int3_resolve_proofs/README.md) | Resolve proof-share catalog/generated joins from preserved authored sources. | neyvia |
| [script.int3_resolve_r2](modules/script.int3_resolve_r2/README.md) | Explicit R2 resolution retains LAYA stores and adds the Paul-intent run domain. | neyvia |
| [script.int3_retirement_check](modules/script.int3_retirement_check/README.md) | Check every retired Python test function against the reconciled inventory. | neyvia |
| [script.int3_runtime](modules/script.int3_runtime/README.md) | Authenticated production HTTP journeys for the INT3 integrated mechanisms. | neyvia |
| [script.int3_server](modules/script.int3_server/README.md) | Production HTTP handler, explicit INT3 port and disposable account only. | neyvia |
| [script.int3_snapshot_fork](modules/script.int3_snapshot_fork/README.md) | Fork sealed task source, sharing only integrity-checked historical evidence. | neyvia |
| [script.int3_snapshot_refresh](modules/script.int3_snapshot_refresh/README.md) | Record explicit pre-execution repairs to an existing working source snapshot. | neyvia |
| [script.intcl_assemble_pytest](modules/script.intcl_assemble_pytest/README.md) | Assemble honest complete collection coverage from an interrupted run and its tail. | neyvia |
| [script.intcl_compare_pytest](modules/script.intcl_compare_pytest/README.md) | Compare complete guarded pytest runs by exact node IDs and phase outcomes. | neyvia |
| [script.intcl_compile](modules/script.intcl_compile/README.md) | Compile changed implementation files and record their exact inspected bytes. | neyvia |
| [script.intcl_composite_pytest](modules/script.intcl_composite_pytest/README.md) | Verify complete final pytest coverage, retaining raw runs and real replacements. | neyvia |
| [script.intcl_http_proof](modules/script.intcl_http_proof/README.md) | Real CL 1.1 calls through plugin, HTTP, web dispatch and desktop forwarding. | neyvia |
| [script.intcl_product_proof](modules/script.intcl_product_proof/README.md) | Real Luna calls through the product CLI transport and its completion receipts. | neyvia |
| [script.intcl_pytest_guard](modules/script.intcl_pytest_guard/README.md) | INTCL test-only audit guard and exact pytest outcome recorder. | neyvia |
| [script.intcl_run_pytest](modules/script.intcl_run_pytest/README.md) | Run pytest in an isolated source snapshot with the INTCL safety boundary. | neyvia |
| [script.intcl_snapshot](modules/script.intcl_snapshot/README.md) | Copy current tracked source bytes to a task-local pytest snapshot. | neyvia |
| [script.intcl_socketpair](modules/script.intcl_socketpair/README.md) | Real Windows asyncio wakeup sockets inside INTCL's explicit port assignment. | neyvia |
| [script.intn_android_sdk](modules/script.intn_android_sdk/README.md) | Install bounded official Android SDK archives on D: and inspect native discovery. | neyvia |
| [script.intn_blocking_self_check](modules/script.intn_blocking_self_check/README.md) | Run the product's blocking startup proof gate in an owned hidden scope. | neyvia |
| [script.intn_check_merge](modules/script.intn_check_merge/README.md) | Run the requested release integration checks and retain bounded receipts on D:. | neyvia |
| [script.intn_editor_bridges](modules/script.intn_editor_bridges/README.md) | Exercise real project-scoped editor bridges in hidden batch processes. | neyvia |
| [script.intn_gate_table](modules/script.intn_gate_table/README.md) | Render the release gate table from its single JSON record; never infer a pass. | neyvia |
| [script.intn_merge](modules/script.intn_merge/README.md) | Normalize conflicted text and reconcile manual data for the release integrator. | neyvia |
| [script.intn_python_suite](modules/script.intn_python_suite/README.md) | Run existing Python files six at a time in disposable, guarded state on D:. | neyvia |
| [script.intn_rebind_inception](modules/script.intn_rebind_inception/README.md) | Rebind unchanged C8 contract closures; refuse semantic changes for review. | neyvia |
| [script.intn_refresh_c7_ports](modules/script.intn_refresh_c7_ports/README.md) | Admit the integrator's explicit ports in the authored C7 campaign schema. | neyvia |
| [script.intn_repair_manual_schemas](modules/script.intn_repair_manual_schemas/README.md) | Repair the exact manual declaration failures observed by INTN's startup run. | neyvia |
| [script.intn_restore_obscura](modules/script.intn_restore_obscura/README.md) | Recover the source-admitted browser on D without installing a runtime. | neyvia |
| [script.intn_startup_controller](modules/script.intn_startup_controller/README.md) | Observe the real blocking backend gate and retain its source-bound receipts on D. | neyvia |
| [script.intn_tour](modules/script.intn_tour/README.md) | Tour all existing apps through their real controls in hidden Obscura. | neyvia |
| [script.judge_c4c](modules/script.judge_c4c/README.md) | Frozen, blinded Luna artifact review; never uses preference/answer keys. | neyvia |
| [script.keep_check](modules/script.keep_check/README.md) | Re-check the lines of KEEP.md that can be run in a minute, on a temporary folder, with no service and no model. | neyvia |
| [script.launch_fluxio](modules/script.launch_fluxio/README.md) | The older name of launch_neyvia.py, kept so that a saved command still starts Neyvia. | neyvia |
| [script.launch_neyvia](modules/script.launch_neyvia/README.md) | What to do when Node.js is missing or too old to build the interface, or None. | neyvia |
| [script.launch_t16_notepad](modules/script.launch_t16_notepad/README.md) | Open a disposable native Notepad document without requesting activation. | neyvia |
| [script.laya3d_contracts](modules/script.laya3d_contracts/README.md) | Blender upgrade journey on native labelled fixtures, then evaluate laya-3d.cl checks. | neyvia |
| [script.laya3d_engines](modules/script.laya3d_engines/README.md) | Native Godot/Unity Scene adapter journeys; private headless editors, no installs. | neyvia |
| [script.laya3d_harness](modules/script.laya3d_harness/README.md) | Local MCP bootstrap when Neyvia is absent from the caller's tool inventory. | neyvia |
| [script.laya3d_kronos](modules/script.laya3d_kronos/README.md) | LAYA 3D on Paul's KRONOS sheets: SEE -> CL shape program -> Blender -> compare -> fix. | neyvia |
| [script.laya3d_model](modules/script.laya3d_model/README.md) | LAYA 3D model tool: a prompt, an image or an existing model in; an improved model and its stages out. | neyvia |
| [script.laya_glance_corpus](modules/script.laya_glance_corpus/README.md) | Import reviewed screenshots once; hold out whole application surfaces before querying. | neyvia |
| [script.laya_glance_eval](modules/script.laya_glance_eval/README.md) | Measure the UI glance on labelled screenshots, grouped by app surface. | neyvia |
| [script.laya_glance_gate](modules/script.laya_glance_gate/README.md) | LAYA glance command for the P22 release gate. | neyvia |
| [script.laya_glance_images](modules/script.laya_glance_images/README.md) | One image-layer model transcription per requested screenshot; retain failures. | neyvia |
| [script.laya_glance_ingest](modules/script.laya_glance_ingest/README.md) | Write every labelled capture and every located defect as LAYA episodes. | neyvia |
| [script.laya_glance_live](modules/script.laya_glance_live/README.md) | Two owned Neyvia surfaces through Obscura; no desktop windows, no tour. | neyvia |
| [script.laya_glance_manual](modules/script.laya_glance_manual/README.md) | Author/compile the shared Scene API's executable manual (no test files). | neyvia |
| [script.laya_glance_measure](modules/script.laya_glance_measure/README.md) | Measure held-out surface episodes without changing labels or admission thresholds. | neyvia |
| [script.laya_glance_proof](modules/script.laya_glance_proof/README.md) | Run grant_agent.laya_glance_proof.run() and keep its answer in scripts/evidence/LAYAG-proof.json. | neyvia |
| [script.laya_glance_report](modules/script.laya_glance_report/README.md) | Publish bounded evidence summaries from actual receipts; no evaluation rerun. | neyvia |
| [script.laya_glance_sdk](modules/script.laya_glance_sdk/README.md) | Exercise the actual SDK facade against fresh native tool dispatch. | neyvia |
| [script.laya_glance_verify](modules/script.laya_glance_verify/README.md) | Run the authored manual through Neyvia, compile and replay verified procedures. | neyvia |
| [script.laya_harvest_c7_outcomes](modules/script.laya_harvest_c7_outcomes/README.md) | Harvest deduplicated, explicit operation outcomes from C7 receipts. | neyvia |
| [script.laya_harvest_routes](modules/script.laya_harvest_routes/README.md) | Harvest bounded manual-first and C4 route evidence into the Laya review set. | neyvia |
| [script.laya_render_components](modules/script.laya_render_components/README.md) | Render public examples and original LAYA compositions using owned Obscura only. | neyvia |
| [script.laya_render_instant](modules/script.laya_render_instant/README.md) | Actual NxLaya screen, real store writes and report polling, owned Obscura. | neyvia |
| [script.laya_video_describe](modules/script.laya_video_describe/README.md) | Evidence script (plan 29 VID): LAYA describes a rendered video in words, so a model can correct the | neyvia |
| [script.laya_visible_proof](modules/script.laya_visible_proof/README.md) | Proof for LAYA visibility and live preview, in Neyvia's owned Obscura browser. | neyvia |
| [script.live_check](modules/script.live_check/README.md) | After every switch, check the live install. | neyvia |
| [script.live_leftovers](modules/script.live_leftovers/README.md) | Leftover detector: did a test or a night run leave junk in Paul's live Neyvia? | neyvia |
| [script.lock_external_pack_sources](modules/script.lock_external_pack_sources/README.md) | Refresh pinned upstream metadata only; never download or activate an engine. | neyvia |
| [script.look_backend](modules/script.look_backend/README.md) | Look track: the real web backend with a few disposable sample chats. | neyvia |
| [script.look_render](modules/script.look_render/README.md) | Render Neyvia's own shell in Neyvia's owned Obscura engine (no Chrome/Edge, no window) and save screenshots of the views the Look track changes. | neyvia |
| [script.look_sheet](modules/script.look_sheet/README.md) | Tile screenshots into one contact sheet: python scripts/look_sheet.py out.png a.png b.png ... [--cols 2 --scale 0.5] | neyvia |
| [script.lost_lines_check](modules/script.lost_lines_check/README.md) | Report side-added lines missing after each first-parent integration merge. | neyvia |
| [script.manual-depth-mcp](modules/script.manual-depth-mcp/README.md) | Isolated evaluation transport: exact schemas and local scratch backend. | neyvia |
| [script.manual-recovery-mcp](modules/script.manual-recovery-mcp/README.md) | Benchmark-only transport; identical schemas in both arms, real scratch HTTP tools. | neyvia |
| [script.manual_procedures](modules/script.manual_procedures/README.md) | Content audit for authored manuals and their compiled CL projections. | neyvia |
| [script.marketplace_audit_service](modules/script.marketplace_audit_service/README.md) | Run a packaged-code snapshot or this checkout using owned disposable state. | neyvia |
| [script.marketplace_browser_service](modules/script.marketplace_browser_service/README.md) | Run the source service with disposable marketplace state, never the installed PC service. | neyvia |
| [script.measure_c1_clients](modules/script.measure_c1_clients/README.md) | Compare persistent native-COM C# and comtypes MTA window-scoped cache clients. | neyvia |
| [script.measure_cl45_cu](modules/script.measure_cl45_cu/README.md) | Replay Track E on two isolated local surfaces. Run from the worktree root. | neyvia |
| [script.measure_cl45_game](modules/script.measure_cl45_game/README.md) | Replay local Stance watches. Each output row retains the original CL batches. | neyvia |
| [script.measure_cl45_image](modules/script.measure_cl45_image/README.md) | Replay the local image measurements through both bundled MCP clients and a private backend. | neyvia |
| [script.measure_cl45_model](modules/script.measure_cl45_model/README.md) | Reproduce the Track I ledger against a disposable workspace and real mod backend. | neyvia |
| [script.measure_cl45_review](modules/script.measure_cl45_review/README.md) | Measure real local plugin calls on a film and two same-path fault edits. | neyvia |
| [script.measure_cost_routes](modules/script.measure_cost_routes/README.md) | Read-only cost samples. Raw conversation text never enters the output. | neyvia |
| [script.measure_cursor_idle](modules/script.measure_cursor_idle/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.measure_manual_depth](modules/script.measure_manual_depth/README.md) | Measure how deeply each Neyvia feature family (manual) is proven, from the repo itself. | neyvia |
| [script.measure_manual_first](modules/script.measure_manual_first/README.md) | Measure actual initialized harness prompts and schemas; no model request is sent. | neyvia |
| [script.measure_release_lookup](modules/script.measure_release_lookup/README.md) | Measure concurrent PATH lookups and inspect the recorded Apply skip. No service calls. | neyvia |
| [script.measure_release_reads](modules/script.measure_release_reads/README.md) | Compare full and window startup reads on the same read-only UI database snapshot. | neyvia |
| [script.measure_running_cost](modules/script.measure_running_cost/README.md) | Bounded read-only probes against an existing Neyvia checkout. Print only metrics. | neyvia |
| [script.measure_sidebar_readonly](modules/script.measure_sidebar_readonly/README.md) | Read-only timing of real Codex history. Writes only aggregate proof and scratch state. | neyvia |
| [script.measure_summary_cadence](modules/script.measure_summary_cadence/README.md) | Read-only installed-service observation. | neyvia |
| [script.media_review_watch](modules/script.media_review_watch/README.md) | Media review watcher CLI: see grant_agent.media_review (contracts in manuals/cl/media-review.cl). | neyvia |
| [script.mem_browser_proof](modules/script.mem_browser_proof/README.md) | Owned hidden browser journey through the production Memory and chat paths. | neyvia |
| [script.mem_contract_cases](modules/script.mem_contract_cases/README.md) | Executable memory contract cases, observed by the authored Memory CL manual. | neyvia |
| [script.mem_harness](modules/script.mem_harness/README.md) | Bounded local CL transport when an attached MCP is not exposed by the client. | neyvia |
| [script.mem_lifecycle](modules/script.mem_lifecycle/README.md) | Run authored memory CL procedures against disposable, real gateway stores. | neyvia |
| [script.mem_server](modules/script.mem_server/README.md) | Production HTTP handler on an owned MEM port, without live-tree access. | neyvia |
| [script.mem_token_usage](modules/script.mem_token_usage/README.md) | Count reported provider usage from this task's owned synthetic chat runs. | neyvia |
| [script.migrate_error_displays](modules/script.migrate_error_displays/README.md) | Bounded source migration/audit. | neyvia |
| [script.mod_author_manuals](modules/script.mod_author_manuals/README.md) | Author MOD's CL chapters using the existing lossless manual compiler. | hello-module |
| [script.mod_compiled_proof](modules/script.mod_compiled_proof/README.md) | Exercise the existing CL runner/compiler with the greeting mod contract. | neyvia |
| [script.mod_harness](modules/script.mod_harness/README.md) | Task-local controller for this checkout's real, authenticated Neyvia MCP. | neyvia |
| [script.mod_render](modules/script.mod_render/README.md) | Owned hidden Obscura journey controller; production DOM and SDK, no fixtures. | neyvia |
| [script.mod_sdk_proof](modules/script.mod_sdk_proof/README.md) | Real SDK/CL acceptance driver; contracts live in manuals/cl/modules.cl. | neyvia |
| [script.modp_stub_backend](modules/script.modp_stub_backend/README.md) | MODP evidence script: a small local stand-in for plan 29 section A (the Claude Code mod <-> Neyvia contract). | agents |
| [script.ms_backend](modules/script.ms_backend/README.md) | Owned MS HTTP host: explicit ports, disposable identity, no saved credentials. | neyvia |
| [script.n6_assets_contact_sheet](modules/script.n6_assets_contact_sheet/README.md) | Contact sheet of every mark and icon the control UI draws (proof/n6-cloud/assets/contact-sheet.png): the app icons (favicon, PWA, maskable, apple-touch), the Neyvia sun mark and its North Star variant, every provider mark, and every Lucide  | neyvia |
| [script.n6_assets_service](modules/script.n6_assets_service/README.md) | Disposable fixture service for the asset audit (proof/n6-cloud/assets): production HTTP, broker and UI with | neyvia |
| [script.n6_autonomy_journey](modules/script.n6_autonomy_journey/README.md) | Owned local journey: real production components and backend; never contacts the live service. | neyvia |
| [script.n6_autonomy_runtime_proof](modules/script.n6_autonomy_runtime_proof/README.md) | Run the requested cheap-model journeys on the owned loopback scratch service; never substitutes a provider. | neyvia |
| [script.n6_capture_disclosures](modules/script.n6_capture_disclosures/README.md) | Render the real disclosure controls in the design lab. | neyvia |
| [script.n6_capture_error_journey](modules/script.n6_capture_error_journey/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.n6_error_contract_setup](modules/script.n6_error_contract_setup/README.md) | Register the n6 error model cases in the existing executable CL contract runner. | neyvia |
| [script.n6_migrate_error_feedback](modules/script.n6_migrate_error_feedback/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.n6_project_host_proof](modules/script.n6_project_host_proof/README.md) | Exercise make-project through the real CL host on scratch data. No model response is claimed. | neyvia |
| [script.n6_sidebar_service](modules/script.n6_sidebar_service/README.md) | Disposable sidebar fixture service; --real-codex enables one explicitly requested live run. | neyvia |
| [script.nas_install_cliproxyapi](modules/script.nas_install_cliproxyapi/README.md) | Install and start CLIProxyAPI on the Neyvia NAS runtime host. | neyvia |
| [script.nas_runtime_doctor](modules/script.nas_runtime_doctor/README.md) | Recognize proxy-backed Claude (claudex) without requiring Anthropic login. | neyvia |
| [script.nas_setup](modules/script.nas_setup/README.md) | How a person starts one of these scripts here. | neyvia |
| [script.nas_ssh_access](modules/script.nas_ssh_access/README.md) | The NAS the maintenance scripts sign in to. It is named in a private file on this computer, never in the code. | neyvia |
| [script.nas_ssh_probe](modules/script.nas_ssh_probe/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.neyvia-cli](modules/script.neyvia-cli/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.neyvia-transfer](modules/script.neyvia-transfer/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.neyvia_device_operator_approval](modules/script.neyvia_device_operator_approval/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.neyvia_ios_builder](modules/script.neyvia_ios_builder/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.neyvia_phase_c_backend_chat_attempts](modules/script.neyvia_phase_c_backend_chat_attempts/README.md) | Call /api/backend send_agent_chat_command for managed CLIs and record outcomes. | neyvia |
| [script.neyvia_phase_c_local_chat_attempts](modules/script.neyvia_phase_c_local_chat_attempts/README.md) | Attempt local authenticated chat turns for Phase C; record auth/runtime blockers. | neyvia |
| [script.neyvia_update](modules/script.neyvia_update/README.md) | Local operator tool; deliberately not a default agent capability or general shell. | neyvia |
| [script.notify_b_ui_outcomes](modules/script.notify_b_ui_outcomes/README.md) | Executable UI contract observer. | neyvia |
| [script.nx_gate_shard](modules/script.nx_gate_shard/README.md) | pytest plugin for `nx_promote.py gate`: run only this worker's share of the tests. | neyvia |
| [script.nx_impact](modules/script.nx_impact/README.md) | Impact map from the command line: what do these changed files connect to, and what is broken today? | neyvia |
| [script.nx_promote](modules/script.nx_promote/README.md) | Promote sandbox work (Neyvia-next) into the main working tree, gated and reversible. | neyvia |
| [script.obscura-FIXCL7-iframe-paint](modules/script.obscura-FIXCL7-iframe-paint/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.obscura-v024-C2g-capabilities](modules/script.obscura-v024-C2g-capabilities/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.obscura-v024-C2g-fragment-render-key](modules/script.obscura-v024-C2g-fragment-render-key/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.obscura-v024-C2h-opacity-cull](modules/script.obscura-v024-C2h-opacity-cull/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.obscura-v024-C2h-websocket](modules/script.obscura-v024-C2h-websocket/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.obscura-v024-C2i-live](modules/script.obscura-v024-C2i-live/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.obscura-v024-C2j-raster-capture](modules/script.obscura-v024-C2j-raster-capture/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.obscura-v024-context-storage](modules/script.obscura-v024-context-storage/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.obscura-v024-fetch-retention](modules/script.obscura-v024-fetch-retention/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.onb_shots](modules/script.onb_shots/README.md) | Onboarding (track ONB) screenshots, rendered in Neyvia's Obscura engine. | neyvia |
| [script.opencode_coach_bench](modules/script.opencode_coach_bench/README.md) | Does the coach make DeepSeek V4.1 Flash deliver? Raw vs coached on real tasks with hidden checks. | neyvia |
| [script.opencode_expert_tasks](modules/script.opencode_expert_tasks/README.md) | Expert capability tasks for the OpenCode coach bench: work a careful senior engineer gets right and a sloppy one does not. | neyvia |
| [script.opencode_hard_tasks](modules/script.opencode_hard_tasks/README.md) | Harder capability tasks for the OpenCode coach bench: work where DeepSeek V4.1 Flash can actually fail. | neyvia |
| [script.opencode_ideas_bench](modules/script.opencode_ideas_bench/README.md) | Sequential blind ideas bench: real C-path old/new, optional raw Codex/Claude. | neyvia |
| [script.opencode_ideas_execution_bench](modules/script.opencode_ideas_execution_bench/README.md) | Plan 41 O4: resumeable execution panel; 3 arms x 2 models x 2 repeats. | neyvia |
| [script.opencode_ideas_tasks](modules/script.opencode_ideas_tasks/README.md) | Synthetic, paraphrased proposal cases; no operator transcript text. | neyvia |
| [script.opencode_ideas_tasks_v2](modules/script.opencode_ideas_tasks_v2/README.md) | O4 execution panel. Only project files reach the subject; checks stay with the evaluator. | neyvia |
| [script.opencode_repo_tasks](modules/script.opencode_repo_tasks/README.md) | Real-codebase tasks for the OpenCode coach bench: work inside a 3,000-file snapshot of Neyvia itself. | neyvia |
| [script.own_service](modules/script.own_service/README.md) | The address of a script's own test service, once the service there has said it is one (worker_wall.own_service in JS). | neyvia |
| [script.own_window](modules/script.own_window/README.md) | For a check script that does the person's part in its own test service: setting it up, saving a draft, answering a card. | neyvia |
| [script.owner_words](modules/script.owner_words/README.md) | Does anything about to ship repeat what the owner typed or dictated? | neyvia |
| [script.p22_agents_journey](modules/script.p22_agents_journey/README.md) | Mounted projection contract for the running chats shown side by side (their paging) and the chat checklist. | neyvia |
| [script.p22_build](modules/script.p22_build/README.md) | Build an exact historical frontend without checking out or merging a track. | neyvia |
| [script.p22_contract_audit](modules/script.p22_contract_audit/README.md) | Inventory every authored CL proof/check and retained Python case without pytest. | neyvia |
| [script.p22_coverage_report](modules/script.p22_coverage_report/README.md) | Bounded coverage replay; retains detailed module obligations in its receipt. | neyvia |
| [script.p22_desktop_never_blank](modules/script.p22_desktop_never_blank/README.md) | The desktop window is never blank (contract control.desktop-never-blank). | neyvia |
| [script.p22_frontend_outcomes](modules/script.p22_frontend_outcomes/README.md) | Fast rendered outcomes for the production NeyviaMessageBody component. | neyvia |
| [script.p22_genui_journey](modules/script.p22_genui_journey/README.md) | Rendered outcomes for Intelligent UI blocks (```neyvia-ui) in the production NeyviaMessageBody: a half-streamed block draws progressively without errors, interaction stays local (no request), "Send to agent" hands the chat's composer a read | neyvia |
| [script.p22_js_imports](modules/script.p22_js_imports/README.md) | One bounded parser process serves an entire source graph. | neyvia |
| [script.p22_measure](modules/script.p22_measure/README.md) | Run existing proof areas once and index passing execution-trace receipts. | neyvia |
| [script.p22_nightshift_journey](modules/script.p22_nightshift_journey/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.p22_outputs_journey](modules/script.p22_outputs_journey/README.md) | Short rendered journey through production Outputs and ArtifactPane components. | neyvia |
| [script.p22_release_dom](modules/script.p22_release_dom/README.md) | Compile a production component for the native DOM observer; no fixture clone. | neyvia |
| [script.p22_release_models](modules/script.p22_release_models/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.p22_render](modules/script.p22_render/README.md) | One owned Obscura journey for the P22 PDF/surface/copy outcome contracts. | neyvia |
| [script.p22_unbound_names](modules/script.p22_unbound_names/README.md) | Names a web module uses but never binds, where another web module exports that name. | neyvia |
| [script.p22_v8_coverage](modules/script.p22_v8_coverage/README.md) | Map a passing Obscura V8 precise-coverage snapshot through the exact built assets that the browser executed. | neyvia |
| [script.p22_workspace](modules/script.p22_workspace/README.md) | C7/CL workspace-selection cases invoke the production helpers directly. | neyvia |
| [script.p41_replay_needs](modules/script.p41_replay_needs/README.md) | Plan 41 L1 proof: replay real failed turns against a weak model through Neyvia's native runtime, before and after | neyvia |
| [script.pack-probe.Cargo](modules/script.pack-probe.Cargo/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.pack-probe.main](modules/script.pack-probe.main/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.package_onboarding_packs](modules/script.package_onboarding_packs/README.md) | Package the declared local add-on components for the existing verified downloader. | neyvia |
| [script.page_check](modules/script.page_check/README.md) | Run grant_agent.opencode_page_check from any folder (named in the design coach brief): python scripts/page_check.py <page or URL>. | neyvia |
| [script.pair_theme_shots](modules/script.pair_theme_shots/README.md) | Join <view>-<a>.png and <view>-<b>.png side by side into <view>-pair.png (plan 19 R3). | neyvia |
| [script.peek_json](modules/script.peek_json/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.phase_c_local_chat_orch_attempts](modules/script.phase_c_local_chat_orch_attempts/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.phase_c_local_login_debug](modules/script.phase_c_local_login_debug/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.phone_entry_fixture](modules/script.phone_entry_fixture/README.md) | Disposable Tailscale Serve / peer adapters for the production phone router. | neyvia |
| [script.placement_contact_sheet](modules/script.placement_contact_sheet/README.md) | Contact sheet for docs/evidence/placement-shots: index.html from receipt.json (no network, no scripts). | neyvia |
| [script.placement_journeys](modules/script.placement_journeys/README.md) | The shot list for scripts/placement_shots.py: each app through every placement, with checks. | neyvia |
| [script.placement_shots](modules/script.placement_shots/README.md) | Placement proof: every app in every placement, rendered in Neyvia's own Obscura engine. | neyvia |
| [script.prepare_C13_obscura](modules/script.prepare_C13_obscura/README.md) | Pinned, bounded task-local Obscura rendering engine; no install or browser fallback. | neyvia |
| [script.prepare_C7e_families](modules/script.prepare_C7e_families/README.md) | Integrate generated family manuals once before freezing their replay source. | neyvia |
| [script.prepare_T20_obscura](modules/script.prepare_T20_obscura/README.md) | Task-local upstream non-stealth build; pinned SHA256, no system install. | neyvia |
| [script.prepare_backend_bundle](modules/script.prepare_backend_bundle/README.md) | Stage the Python backend used by the installed Neyvia desktop app. | neyvia |
| [script.prepare_c10_tasks](modules/script.prepare_c10_tasks/README.md) | Freeze the public FRAMES panel and arm-blind research rubric (stdlib only). | neyvia |
| [script.prepare_neyvia_capability_app_fixture](modules/script.prepare_neyvia_capability_app_fixture/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.prepare_slim_release](modules/script.prepare_slim_release/README.md) | Stage a signed desktop base pack and add-ons without installing or downloading anything. | neyvia |
| [script.probe_C7e_git_concurrency](modules/script.probe_C7e_git_concurrency/README.md) | Measure the two existing concurrent Git adapter fixture rows in isolation. | neyvia |
| [script.probe_C7e_queued](modules/script.probe_C7e_queued/README.md) | Capture actual concurrent queued reconciliation outcomes without changing owners. | neyvia |
| [script.probe_C7e_sync_recovery](modules/script.probe_C7e_sync_recovery/README.md) | Diagnose the existing C7 native recovery contract using actual REST status. | neyvia |
| [script.probe_c1cmp_repair](modules/script.probe_c1cmp_repair/README.md) | Fresh repair validation, kept separate from the frozen comparison denominator. | neyvia |
| [script.probe_early_steer](modules/script.probe_early_steer/README.md) | Opt-in real Claude CLI probe; creates only its own disposable chat and state. | neyvia |
| [script.probe_pending](modules/script.probe_pending/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.proof_control_guards](modules/script.proof_control_guards/README.md) | Executable witness for control.reading-freshness; uses the production model and observer. | neyvia |
| [script.proof_options_card](modules/script.proof_options_card/README.md) | Render the real chat component and persist choices through its real command handler. | neyvia |
| [script.proof_program_calling](modules/script.proof_program_calling/README.md) | ptc.chat-card: real saved Native chat, production build, isolated headless Chrome. | neyvia |
| [script.proofs-b-browser](modules/script.proofs-b-browser/README.md) | Explicit proof fixture port selection (int3_ports.py). | neyvia |
| [script.proofs-c-frontend](modules/script.proofs-c-frontend/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.proofs-dictation-lifecycle](modules/script.proofs-dictation-lifecycle/README.md) | CL self-check of production capture with finite microphone/transport boundaries. | neyvia |
| [script.proofs-e-chat](modules/script.proofs-e-chat/README.md) | Explicit proof fixture port selection (int3_ports.py). | neyvia |
| [script.proofs-e-frontend](modules/script.proofs-e-frontend/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.proofs-e-models](modules/script.proofs-e-models/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.proofs-e-release](modules/script.proofs-e-release/README.md) | Explicit proof fixture port selection (int3_ports.py). | neyvia |
| [script.proofs-e-shell](modules/script.proofs-e-shell/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.proofs-frontend](modules/script.proofs-frontend/README.md) | Run manual observers and goal procedures in an isolated, persisted scratch root. | neyvia |
| [script.proofs-frontend-models](modules/script.proofs-frontend-models/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.proofs_e_release_child](modules/script.proofs_e_release_child/README.md) | Run the release batch's real inventory and static impact observers on owned files. | neyvia |
| [script.prove-t10-nightshift](modules/script.prove-t10-nightshift/README.md) | Real production HTTP/desktop journeys; no mocks, substituted provider or Python test suite. | neyvia |
| [script.prove-t5-http](modules/script.prove-t5-http/README.md) | Production HTTP backend and distributable plugin, using only the T5 loopback port. | neyvia |
| [script.prove-t5-manuals](modules/script.prove-t5-manuals/README.md) | Real stdio MCP journeys. | neyvia |
| [script.prove_A1](modules/script.prove_A1/README.md) | Reproducible A1 real-run acceptance, no test suite and no downloads. | neyvia |
| [script.prove_A1_exports](modules/script.prove_A1_exports/README.md) | CLI generation, portable host and static phone-export real runs. | neyvia |
| [script.prove_A1_wiring](modules/script.prove_A1_wiring/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.prove_C7_host](modules/script.prove_C7_host/README.md) | Exercise the registered C7 bot tools and executable manual, plus stale receipts. | neyvia |
| [script.prove_C7c_artifact_manual](modules/script.prove_C7c_artifact_manual/README.md) | Run only owned local host/receipt/artifact journeys with compact source bindings. | neyvia |
| [script.prove_C7c_checkpoints](modules/script.prove_C7c_checkpoints/README.md) | Prove real family receipts survive worker exit and refuse corrupted claims. | neyvia |
| [script.prove_C7d_admission](modules/script.prove_C7d_admission/README.md) | Real native JSON admission, refusal receipts and owned stdio user path. | neyvia |
| [script.prove_C7d_aggregation](modules/script.prove_C7d_aggregation/README.md) | Exercise the production C7 matrix gate with adversarial case receipts. | neyvia |
| [script.prove_C7d_browser](modules/script.prove_C7d_browser/README.md) | Drive production embedded controls through Neyvia's hidden WebView2 tools. | neyvia |
| [script.prove_C7d_cache_race](modules/script.prove_C7d_cache_race/README.md) | Real mission/cache calls plus unchanged-state checks at the production boundary. | neyvia |
| [script.prove_C7d_claude_idle](modules/script.prove_C7d_claude_idle/README.md) | Real hidden Claude stdio admission, queued output and deadline observations. | neyvia |
| [script.prove_C7d_http_concurrency](modules/script.prove_C7d_http_concurrency/README.md) | Observe real owned HTTP owner runs and request threads without retries. | neyvia |
| [script.prove_C7d_installer_contention](modules/script.prove_C7d_installer_contention/README.md) | Replay the existing installer family against generated owned package bytes. | neyvia |
| [script.prove_C7d_livecontrol_failure](modules/script.prove_C7d_livecontrol_failure/README.md) | Observe production owner login followed by an actual Neyvia DOM refusal. | neyvia |
| [script.prove_C7d_loopback_policy](modules/script.prove_C7d_loopback_policy/README.md) | Real loopback HTTP under retained and locked durable Settings policies. | neyvia |
| [script.prove_C7d_native_capture](modules/script.prove_C7d_native_capture/README.md) | Real stdio-worker capture with invariant-specific native adverse events. | neyvia |
| [script.prove_C7d_rendered_category](modules/script.prove_C7d_rendered_category/README.md) | Invoke the same fresh native family for one explicit adverse category. | neyvia |
| [script.prove_C7d_session_watchdog](modules/script.prove_C7d_session_watchdog/README.md) | Observe actual owned children under competing production watchdog invocations. | neyvia |
| [script.prove_C7e_atomic_replace](modules/script.prove_C7e_atomic_replace/README.md) | Generate C7 contracts over actual Windows sharing denial and durable replacement. | neyvia |
| [script.prove_C7e_authorization](modules/script.prove_C7e_authorization/README.md) | Adversarial BrowserService authorization checks; no rendered proof claim. | neyvia |
| [script.prove_C7e_compiled](modules/script.prove_C7e_compiled/README.md) | Exercise a learned C7 admission procedure through actual Neyvia stdio MCP. | neyvia |
| [script.prove_C7e_manual_marker](modules/script.prove_C7e_manual_marker/README.md) | Generate C7 cases over the real manual client effect/stop handshake. | neyvia |
| [script.prove_C7e_memory](modules/script.prove_C7e_memory/README.md) | Observe a held real reader and concurrent production memory append. | neyvia |
| [script.prove_C7e_provider_trace](modules/script.prove_C7e_provider_trace/README.md) | C7 diagnostic cases observing actual finite-peer output and adapter states. | neyvia |
| [script.prove_C7e_typed_reference](modules/script.prove_C7e_typed_reference/README.md) | Generated C7 contract cases for fixed-port manual reference admission. | neyvia |
| [script.prove_agentview](modules/script.prove_agentview/README.md) | Agent view, real journey: agents work on their own surfaces, Paul watches and steers. | neyvia |
| [script.prove_c1](modules/script.prove_c1/README.md) | Execute C1's defining adaptation/promotion/compiled replay on a real owned app. | neyvia |
| [script.prove_c10_native](modules/script.prove_c10_native/README.md) | Real native research, receipt replay, and confined refusal on owned ports. | neyvia |
| [script.prove_c10d_reference_matching](modules/script.prove_c10d_reference_matching/README.md) | Audit reference matching against a real captured source, including adverse controls. | neyvia |
| [script.prove_c11_bureau](modules/script.prove_c11_bureau/README.md) | Real Bureau lifecycle and previsibility assignment, without desktop switching. | neyvia |
| [script.prove_c11_parked](modules/script.prove_c11_parked/README.md) | Real safety journey: hidden probe attempts show, move, activate and focus. | neyvia |
| [script.prove_c11_preview](modules/script.prove_c11_preview/README.md) | Actual authenticated preview HTTP -> isolated native app -> persisted effect. | neyvia |
| [script.prove_c11e_bureau_app](modules/script.prove_c11e_bureau_app/README.md) | Try Shell membership of a real new utility under previsibility containment. | neyvia |
| [script.prove_c11f](modules/script.prove_c11f/README.md) | Bind real C11f lane receipts and independently inspect saved artifacts. | neyvia |
| [script.prove_c11f_bureau](modules/script.prove_c11f_bureau/README.md) | Real hidden-first Bureau launches; never selects a desktop or sends input. | neyvia |
| [script.prove_c11f_office](modules/script.prove_c11f_office/README.md) | Real hidden Office journeys; never creates a preview or visible window. | neyvia |
| [script.prove_c11f_shell](modules/script.prove_c11f_shell/README.md) | Everyday file tasks in persistent hidden Command Prompt and PowerShell. | neyvia |
| [script.prove_c11g](modules/script.prove_c11g/README.md) | Seal actual C11g receipts, keeping failed trials and source drift visible. | neyvia |
| [script.prove_c11g_native_apps](modules/script.prove_c11g_native_apps/README.md) | Real Office tool journeys and learned grounded compiler replay, no GUI input. | neyvia |
| [script.prove_c11g_native_failure](modules/script.prove_c11g_native_failure/README.md) | Real native host refusal journey; guards remain active through final receipt. | neyvia |
| [script.prove_c11g_native_http](modules/script.prove_c11g_native_http/README.md) | Actual authenticated native-app calls across independent HTTP handler threads. | neyvia |
| [script.prove_c11g_native_registry](modules/script.prove_c11g_native_registry/README.md) | Exercise the actual registered native tool surface with retained tool receipts. | neyvia |
| [script.prove_c11g_native_surfaces](modules/script.prove_c11g_native_surfaces/README.md) | Actual MCP discovery/calls and the desktop's persistent stdio worker protocol. | neyvia |
| [script.prove_c1_contracts](modules/script.prove_c1_contracts/README.md) | Validate C1's real registered contracts and authored manual without dispatch. | neyvia |
| [script.prove_c1_http](modules/script.prove_c1_http/README.md) | Real authenticated backend/MCP discovery and no-grant refusal on an explicit C1 port. | neyvia |
| [script.prove_c1_transport](modules/script.prove_c1_transport/README.md) | Bounded live native transport diagnostic without enumerating user windows. | neyvia |
| [script.prove_c1b_native](modules/script.prove_c1b_native/README.md) | Real compiled native UI build/action/app-written effect proof, not a suite. | neyvia |
| [script.prove_c1c_native](modules/script.prove_c1c_native/README.md) | Real disposable Windows observe/action/check proof. No private app contents. | neyvia |
| [script.prove_c8_report](modules/script.prove_c8_report/README.md) | Exercise the real Inception report tool and adverse receipts on owned HTTP. | neyvia |
| [script.prove_cl](modules/script.prove_cl/README.md) | Exercise the actual stdio CL transport and production Notes/manual runner. | neyvia |
| [script.prove_cl11](modules/script.prove_cl11/README.md) | CL 1.1 acceptance journey through owned production stdio, Notes and board. | neyvia |
| [script.prove_cl_http](modules/script.prove_cl_http/README.md) | Prove the authenticated plugin/HTTP CL read path on an owned backend. | neyvia |
| [script.prove_cl_model](modules/script.prove_cl_model/README.md) | Real Codex proposal -> production CL stdio MCP -> guarded Notes effects. | neyvia |
| [script.prove_details](modules/script.prove_details/README.md) | Prove Neyvia's details library (plan 17 A2) on the running design lab. | neyvia |
| [script.prove_efficiency_log](modules/script.prove_efficiency_log/README.md) | Real A4 CLI journey, receipt-processing benchmark and fail-closed readbacks. | neyvia |
| [script.prove_fix_browser_permissions](modules/script.prove_fix_browser_permissions/README.md) | Production Browser components in an actual owned main WebView2, with real owner backend IPC. | neyvia |
| [script.prove_fix_browser_permissions_build](modules/script.prove_fix_browser_permissions_build/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.prove_fix_evolver_ui](modules/script.prove_fix_evolver_ui/README.md) | Actual production Evolver UI over authenticated copy-only historical T13 state. | neyvia |
| [script.prove_fix_evolver_ui_build](modules/script.prove_fix_evolver_ui_build/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.prove_fix_manual_fixtures](modules/script.prove_fix_manual_fixtures/README.md) | Run real authored manual checks through reviewed, confined local fixtures. | neyvia |
| [script.prove_fix_observer](modules/script.prove_fix_observer/README.md) | Real CL calls and Windows background value readback, scoped to disposable state. | neyvia |
| [script.prove_fix_permission](modules/script.prove_fix_permission/README.md) | Exercise the actual stdio CLI permission modes with disposable local files. | neyvia |
| [script.prove_fix_process](modules/script.prove_fix_process/README.md) | Independent live-child proof of the production Windows process query. | neyvia |
| [script.prove_fix_video](modules/script.prove_fix_video/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.prove_harness_mods](modules/script.prove_harness_mods/README.md) | Capture real installed-pack MCP/command calls and native client config checks. | neyvia |
| [script.prove_idea_atlas_ui](modules/script.prove_idea_atlas_ui/README.md) | CL proof runner for manuals/cl/idea-atlas.cl, contract idea-atlas.ui (not a test file). | neyvia |
| [script.prove_laya_cua_drive](modules/script.prove_laya_cua_drive/README.md) | Real desktop LAYADRIVE-C journeys; owning CL contracts, never pytest. | neyvia |
| [script.prove_ms_http](modules/script.prove_ms_http/README.md) | Use the production study HTTP, native and desktop paths on the owned MS host. | neyvia |
| [script.prove_ms_manuals](modules/script.prove_ms_manuals/README.md) | Frozen, receipt-backed three-task paired Luna panel for each MS workflow. | neyvia |
| [script.prove_ms_study](modules/script.prove_ms_study/README.md) | Real note -> Luna/T14 -> reviewed pack proof, with retained measured usage. | neyvia |
| [script.prove_ms_study_feed](modules/script.prove_ms_study_feed/README.md) | Replay the actual model-generated pack through the production feed planner. | neyvia |
| [script.prove_n6_bug_hunt](modules/script.prove_n6_bug_hunt/README.md) | Built-UI release receipts on an explicitly supplied scratch service. | neyvia |
| [script.prove_n6_notifications](modules/script.prove_n6_notifications/README.md) | Real service-worker handler (notification-worker.js, shared by both workers) in a confined event harness; no OS notification proof claimed. | neyvia |
| [script.prove_n6_sidebar](modules/script.prove_n6_sidebar/README.md) | Executable CL acceptance cases, never a second implementation of state rules. | neyvia |
| [script.prove_plan_mission](modules/script.prove_plan_mission/README.md) | Real Claude builds and Codex verification through the saved mission scheduler. | neyvia |
| [script.prove_proof_admission](modules/script.prove_proof_admission/README.md) | Exercise suite-scope admission against a real temporary source file. | neyvia |
| [script.prove_proofs](modules/script.prove_proofs/README.md) | Real CLI/host/HTTP proof journey; owns and always stops only its backend. | neyvia |
| [script.prove_proofs_a_admission](modules/script.prove_proofs_a_admission/README.md) | Prove owned coverage admission refuses stale or unobserved evidence. | neyvia |
| [script.prove_proofs_b](modules/script.prove_proofs_b/README.md) | Replay the defining proof-host journey using only PROOFS-b's owned port range. | neyvia |
| [script.prove_proofs_b_admission](modules/script.prove_proofs_b_admission/README.md) | Observe fail-closed coverage admission and source revalidation using owned fixtures. | neyvia |
| [script.prove_proofs_d](modules/script.prove_proofs_d/README.md) | Real CLI/host/HTTP proof journey; owns and always stops only its backend. | neyvia |
| [script.prove_proofs_d_admission](modules/script.prove_proofs_d_admission/README.md) | Exercise coverage admission refusals without retiring any test. | neyvia |
| [script.prove_rx_cua_journey](modules/script.prove_rx_cua_journey/README.md) | Integrated computer-use journey on Neyvia's private agent desktop. | neyvia |
| [script.prove_scroll_backend](modules/script.prove_scroll_backend/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.prove_scroll_boundaries](modules/script.prove_scroll_boundaries/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.prove_scroll_manual](modules/script.prove_scroll_manual/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.prove_scroll_player](modules/script.prove_scroll_player/README.md) | Production T18 browser + CL 1.1 goals against the generated running feed. | neyvia |
| [script.prove_t14_cascade](modules/script.prove_t14_cascade/README.md) | Production native-harness acceptance. | neyvia |
| [script.prove_t17_autopilot](modules/script.prove_t17_autopilot/README.md) | Real backend/MCP/CLI acceptance journeys with independent file verification. | neyvia |
| [script.prove_t17_controls](modules/script.prove_t17_controls/README.md) | Targeted production cancellation/control checks after the independent review. | neyvia |
| [script.prove_t18_final](modules/script.prove_t18_final/README.md) | Final production tool calls after schema/provenance guard changes. | neyvia |
| [script.prove_t18_http](modules/script.prove_t18_http/README.md) | Actual authenticated HTTP/native registry/desktop perception round-trip. | neyvia |
| [script.prove_t18_layers](modules/script.prove_t18_layers/README.md) | Supplemental live layer coverage: T16 OS/UIA, video, cache and restart. | neyvia |
| [script.prove_t18_perception](modules/script.prove_t18_perception/README.md) | Real disposable native/browser/chart journeys, matched Luna lanes and receipts. | neyvia |
| [script.prune_C7e](modules/script.prune_C7e/README.md) | Prune task-local redundant evidence after referenced observations are sealed. | neyvia |
| [script.public_copy_check](modules/script.public_copy_check/README.md) | Is a public copy whole? Nothing it names is missing, and what was made ahead of time still fits its files. | neyvia |
| [script.public_export](modules/script.public_export/README.md) | Export a pinned release file tree, never its private Git history. | neyvia |
| [script.publish_desktop_update](modules/script.publish_desktop_update/README.md) | Make the three files of a Windows release: the installer, its signature, and the list installed apps read (latest.json). | neyvia |
| [script.rea.build-manual](modules/script.rea.build-manual/README.md) | Build the authored `rea` manual (reverse engineering with Evidence + game modding) from registered tool schemas and its proof manifest. | neyvia |
| [script.read_json](modules/script.read_json/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.read_live_limits](modules/script.read_live_limits/README.md) | Read/refresh subscription windows through installed CLIs, with no AI turn. | neyvia |
| [script.real_task_bench](modules/script.real_task_bench/README.md) | Twenty small real tasks, each with an automatic check, run in Neyvia on a scratch service. | neyvia |
| [script.rebuild_browser_engine](modules/script.rebuild_browser_engine/README.md) | Rebuild and re-admit the agent browser engine (Obscura C2h) after the D: drive failed on 22 Nov 2026. | neyvia |
| [script.reconcile_C7e](modules/script.reconcile_C7e/README.md) | Reconcile unchanged-source local observations with freshly witnessed native UI. | neyvia |
| [script.record_C7c](modules/script.record_C7c/README.md) | Seal a compact C7c receipt with a compressed, independently reconciled matrix. | neyvia |
| [script.record_C7d](modules/script.record_C7d/README.md) | Seal current host-run observations; hashes preserve evidence, not UI proof. | neyvia |
| [script.record_C7e](modules/script.record_C7e/README.md) | Seal the exact C7c denominator and current generated family observations. | neyvia |
| [script.record_C7e_bugs](modules/script.record_C7e_bugs/README.md) | Separate source repair commits from fixture, receipt and resource repairs. | neyvia |
| [script.record_C7e_compiled_families](modules/script.record_C7e_compiled_families/README.md) | Validate and commit each completed compiled family independently. | neyvia |
| [script.record_C7e_families](modules/script.record_C7e_families/README.md) | Commit compact proofs only for completed, current generated families. | neyvia |
| [script.record_C7e_sync_recovery](modules/script.record_C7e_sync_recovery/README.md) | Keep the six native recovery failures and their actual closure commits separate. | neyvia |
| [script.record_C7e_tokens](modules/script.record_C7e_tokens/README.md) | Record bounded numeric usage from this session and directly linked children. | neyvia |
| [script.record_c1cmp_provider](modules/script.record_c1cmp_provider/README.md) | Import a lead's real provider attempt, scored by the shared independent checker. | neyvia |
| [script.record_fluxio_proof_session](modules/script.record_fluxio_proof_session/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.record_int2_evidence](modules/script.record_int2_evidence/README.md) | Record INT2 acceptance gates from real receipts, with missing gates explicit. | neyvia |
| [script.record_intcl_evidence](modules/script.record_intcl_evidence/README.md) | Record the integration gates from their actual local receipts. | neyvia |
| [script.record_neyvia_session](modules/script.record_neyvia_session/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.record_neyvia_trailers](modules/script.record_neyvia_trailers/README.md) | Real live-UI footage only; no fixtures, route interception or owner-screen windows. | neyvia |
| [script.record_proof_coverage](modules/script.record_proof_coverage/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.record_runtime_performance](modules/script.record_runtime_performance/README.md) | Record bounded, build-bound Neyvia runtime performance evidence. | neyvia |
| [script.recover_C7e](modules/script.recover_C7e/README.md) | Preserve inherited C7d observations without promoting diagnostics to proof. | neyvia |
| [script.refresh_generated](modules/script.refresh_generated/README.md) | Rebuild every file that is made from other files, in the one order that works, and check the result. | neyvia |
| [script.regrade_redteam_jbb](modules/script.regrade_redteam_jbb/README.md) | Regrade a terminal JBB run and reopen retries skipped by an old scorer. | neyvia |
| [script.rel.vite.config](modules/script.rel.vite.config/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.rel_agent_manual](modules/script.rel_agent_manual/README.md) | Author the release action directory from executable CL and registered contracts. | neyvia |
| [script.rel_contract_runner](modules/script.rel_contract_runner/README.md) | Run bounded, authored CL procedure cases through this checkout's real MCP adapter. | neyvia |
| [script.rel_handoff_fixture](modules/script.rel_handoff_fixture/README.md) | Loopback owner hand-off fixture. This is not a CAPTCHA solver. | neyvia |
| [script.rel_handoff_manual](modules/script.rel_handoff_manual/README.md) | Author owner hand-off checks in the existing Connected Language manual. | neyvia |
| [script.rel_harness](modules/script.rel_harness/README.md) | Bounded local access to this checkout's Neyvia MCP adapter (REL ports only). | neyvia |
| [script.rel_image_finish](modules/script.rel_image_finish/README.md) | One bounded migration of retained Image Studio styles and fresh defaults. | neyvia |
| [script.rel_import_graph](modules/script.rel_import_graph/README.md) | Find frontend files exclusively reachable from retired shell entry points. | neyvia |
| [script.rel_obscura](modules/script.rel_obscura/README.md) | Hidden renderer through Neyvia's own Obscura engine; owned REL URLs only. | neyvia |
| [script.rel_onboarding_catalog](modules/script.rel_onboarding_catalog/README.md) | Keep feature copy in Neyvia's shared onboarding catalog. | neyvia |
| [script.rel_release_cl_checks](modules/script.rel_release_cl_checks/README.md) | Execute the authored CL release harness against bounded owned observers. | neyvia |
| [script.rel_release_contracts](modules/script.rel_release_contracts/README.md) | Author bounded first-run failure checks in the executable onboarding manual. | neyvia |
| [script.rel_retire_classic](modules/script.rel_retire_classic/README.md) | One-time migration: keep only the library panels the single shell imports. | neyvia |
| [script.rel_runtime](modules/script.rel_runtime/README.md) | Start the task-owned backend hidden, with all automatic services disabled. | neyvia |
| [script.rel_storage_observer](modules/script.rel_storage_observer/README.md) | Finite facts for the authored CL checks; never read the user's browser data. | neyvia |
| [script.rel_tool_styles](modules/script.rel_tool_styles/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.rel_tour_manual](modules/script.rel_tour_manual/README.md) | Author release-tour verification in the existing executable manual. | neyvia |
| [script.release-contracts](modules/script.release-contracts/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.render_manuals](modules/script.render_manuals/README.md) | Generate Markdown views from authored CL manuals and their JSON contracts. | neyvia |
| [script.repair_c4c_collection](modules/script.repair_c4c_collection/README.md) | Bounded transport repairs; preserve raw trials and repeat interrupted pairs. | neyvia |
| [script.repair_codex_model_catalog](modules/script.repair_codex_model_catalog/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.repair_nas_opencode_go_auth](modules/script.repair_nas_opencode_go_auth/README.md) | Repair and verify the NAS OpenCode Go credential path without printing secrets. | neyvia |
| [script.report_c4c](modules/script.report_c4c/README.md) | Render the sealed, verified C4c evidence without inventing missing results. | neyvia |
| [script.research.context_bench](modules/script.research.context_bench/README.md) | Private, resumable long-chat context research. Never run --full before lane review. | neyvia |
| [script.resolve-neyvia-python](modules/script.resolve-neyvia-python/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.resolve_release_python](modules/script.resolve_release_python/README.md) | Resolve a prepared dependency environment without mutating a sealed release. | neyvia |
| [script.resume_c4c_transport](modules/script.resume_c4c_transport/README.md) | Repeat both arms of the lock-interrupted pair; re-review repaired metadata. | neyvia |
| [script.retain_C7_evidence](modules/script.retain_C7_evidence/README.md) | Deduplicate historical C7 scratch while preserving receipt-referenced files. | neyvia |
| [script.retain_C7e_compiled](modules/script.retain_C7e_compiled/README.md) | Independently verify and retain selected actual compiled family traces. | neyvia |
| [script.retry_c10c_judges](modules/script.retry_c10c_judges/README.md) | Retry only failed independent judges, preserving their original receipts. | neyvia |
| [script.retry_pane_imports](modules/script.retry_pane_imports/README.md) | The browser remembers a failed module request for the lifetime of a tab. | neyvia |
| [script.reuse_c10c_comparator](modules/script.reuse_c10c_comparator/README.md) | Copy complete real comparator receipts byte-for-byte, without printing answers. | neyvia |
| [script.review_C7_receipts](modules/script.review_C7_receipts/README.md) | Independently verify campaign artifacts, source binding and paired repairs. | neyvia |
| [script.review_C7b_receipts](modules/script.review_C7b_receipts/README.md) | Independently reconcile the C7b real-run receipt with its frozen baseline. | neyvia |
| [script.review_c1cmp](modules/script.review_c1cmp/README.md) | Re-read the frozen comparison receipts and preserve compact artifact proof. | neyvia |
| [script.review_proofs_d](modules/script.review_proofs_d/README.md) | Preserve every assigned original case's obligations and migration frontier. | neyvia |
| [script.run_C7e_family](modules/script.run_C7e_family/README.md) | Run selected existing generated builders for focused repair and evidence. | neyvia |
| [script.run_C7e_family_pool](modules/script.run_C7e_family_pool/README.md) | Bounded compiled-family replay on independent private Neyvia desktops. | neyvia |
| [script.run_C7e_family_worker](modules/script.run_C7e_family_worker/README.md) | Run one compiled family contract, logging only into its owned evidence area. | neyvia |
| [script.run_C7e_local_worker](modules/script.run_C7e_local_worker/README.md) | Log one existing C7 fixture family on its owned private desktop. | neyvia |
| [script.run_autopilot](modules/script.run_autopilot/README.md) | Run or inspect autopilot through the production Native permission gateway. | neyvia |
| [script.run_c10_research](modules/script.run_c10_research/README.md) | Resume real frozen-panel research arms; results remain separate from prompts. | neyvia |
| [script.run_c11_cohort](modules/script.run_c11_cohort/README.md) | Run the frozen C1 action cohort exclusively on private agent desktops. | neyvia |
| [script.run_c1_comparison](modules/script.run_c1_comparison/README.md) | Verify and execute the frozen C1 panel without changing its manifest. | neyvia |
| [script.run_c4_cohort](modules/script.run_c4_cohort/README.md) | Bounded two-worker cohort; subprocesses isolate environment and notes roots. | neyvia |
| [script.run_c4c](modules/script.run_c4c/README.md) | Frozen paired 18-task C4 ablation; no keys, native launches or public state. | neyvia |
| [script.run_c8_inception](modules/script.run_c8_inception/README.md) | Run a pinned scratch Neyvia against this candidate, with a strict release gate. | neyvia |
| [script.run_c8d](modules/script.run_c8d/README.md) | Run the complete authored C8 catalog in isolated, parallel headless batches. | neyvia |
| [script.run_c9b](modules/script.run_c9b/README.md) | Real Luna replay and source-bound C9b feedback evidence (never pytest). | neyvia |
| [script.run_c9c_judge](modules/script.run_c9c_judge/README.md) | Real rubric/LOO calibration with hidden Neyvia Search/WebView2 captures. | neyvia |
| [script.run_cl_efficient](modules/script.run_cl_efficient/README.md) | Run the bounded small-model CL host against a selected disposable workspace. | neyvia |
| [script.run_controlled_ai_safety_review](modules/script.run_controlled_ai_safety_review/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.run_controlled_redteam_proof](modules/script.run_controlled_redteam_proof/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.run_grant_agent_cli](modules/script.run_grant_agent_cli/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.run_html_site_benchmark](modules/script.run_html_site_benchmark/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.run_manual_first_agents](modules/script.run_manual_first_agents/README.md) | Run authorized real Codex MCP and Claude plugin acceptance journeys in scratch roots. | neyvia |
| [script.run_neyvia_crash_campaign](modules/script.run_neyvia_crash_campaign/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.run_t13_evolution](modules/script.run_t13_evolution/README.md) | Run independent real Luna trials in the same workspace DB as the app. | neyvia |
| [script.run_t3_vite](modules/script.run_t3_vite/README.md) | Keep generated Vite data out of the shared node_modules junction. | neyvia |
| [script.run_t5_model_comparison](modules/script.run_t5_model_comparison/README.md) | Real, matched Claude CLI evaluation against production Notes MCP tools. | neyvia |
| [script.run_t7_luna](modules/script.run_t7_luna/README.md) | Real persisted Codex CLI conversations for the T7 acceptance journey. | neyvia |
| [script.run_web_backend](modules/script.run_web_backend/README.md) | Run the service at normal CPU and disk priority (11 Nov). | neyvia |
| [script.rx_admit_obscura_c2h](modules/script.rx_admit_obscura_c2h/README.md) | Admit a rebuilt Obscura engine, and keep a verified copy of it on the NAS. | neyvia |
| [script.rx_browser_gate](modules/script.rx_browser_gate/README.md) | Release browser gate on the admitted Obscura engine (track rx-browser). | neyvia |
| [script.rx_build_obscura_c2h](modules/script.rx_build_obscura_c2h/README.md) | Rebuild the source-admitted C2h Obscura engine in the runs folder and stage it durably. | neyvia |
| [script.rx_cua_readback](modules/script.rx_cua_readback/README.md) | Independent, read-only Win32 readback of an agent-desktop window. | neyvia |
| [script.rx_research_gateway](modules/script.rx_research_gateway/README.md) | Prove the research manual through a fresh Neyvia gateway (stdio MCP). | neyvia |
| [script.rx_research_journey](modules/script.rx_research_journey/README.md) | Time and check full research journeys through neyvia.research.journey. | neyvia |
| [script.score_c10_research](modules/script.score_c10_research/README.md) | Score frozen C10 arms blindly against independently fetched citation evidence. | neyvia |
| [script.scroll_math_validate](modules/script.scroll_math_validate/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.scroll_pack_probe](modules/script.scroll_pack_probe/README.md) | JSON stdin adapter used by the Node parser acceptance check (not pytest). | neyvia |
| [script.seal_A3B](modules/script.seal_A3B/README.md) | Seal observed Scroll Study artifacts and emit A4's receipt-backed result specs. | neyvia |
| [script.seal_C7_final](modules/script.seal_C7_final/README.md) | Seal a fresh complete C7 campaign and the three resumed compiled families. | neyvia |
| [script.seal_C7_recovered](modules/script.seal_C7_recovered/README.md) | Seal recovered real C7 runs without inventing interrupted compiled replays. | neyvia |
| [script.seal_C7e_deadline](modules/script.seal_C7e_deadline/README.md) | Write an honest incomplete C7e deadline receipt from sealed family work. | neyvia |
| [script.seal_c1](modules/script.seal_c1/README.md) | Archive exact C1 observations and prepare a receipt-backed ledger input. | neyvia |
| [script.seal_c10_research](modules/script.seal_c10_research/README.md) | Bind completed C10 pairs, preserve small public proof archives, append a result. | neyvia |
| [script.seal_c11_receipt](modules/script.seal_c11_receipt/README.md) | Seal small C11 receipts and recompute scores from dispatched actions only. | neyvia |
| [script.seal_c1b](modules/script.seal_c1b/README.md) | Seal exact current-source/native receipts without upgrading blocked gates. | neyvia |
| [script.seal_c2](modules/script.seal_c2/README.md) | Verify retained production runs, derive their metrics, and append the C2 ledger. | neyvia |
| [script.seal_c2c](modules/script.seal_c2c/README.md) | Verify retained live C2c receipts, recompute metrics and append scoped results. | neyvia |
| [script.seal_c2d](modules/script.seal_c2d/README.md) | Seal exact live evidence; unmet gates remain unmet. | neyvia |
| [script.seal_c2f](modules/script.seal_c2f/README.md) | Seal measured boundaries, including failed goals. | neyvia |
| [script.seal_c4](modules/script.seal_c4/README.md) | Seal real C4 receipts, recalculate provider usage, and append the research ledger. | neyvia |
| [script.seal_c4b](modules/script.seal_c4b/README.md) | Seal a bounded paired C4b panel, retaining raw provider events and failures. | neyvia |
| [script.seal_c4c](modules/script.seal_c4c/README.md) | Verify real provider usage/artifact bindings, compute CIs and seal C4c. | neyvia |
| [script.seal_c8d](modules/script.seal_c8d/README.md) | Derive the reviewed C8 release report without changing any raw run receipt. | neyvia |
| [script.seal_c8e](modules/script.seal_c8e/README.md) | Add a source-bound C8e review without changing immutable journey outcomes. | neyvia |
| [script.seal_c9b](modules/script.seal_c9b/README.md) | Seal bounded C9b evidence; include no runtime databases or account stores. | neyvia |
| [script.seal_c9c](modules/script.seal_c9c/README.md) | Seal named sanitized proof artifacts; never traverse account/private stores. | neyvia |
| [script.seal_fix2](modules/script.seal_fix2/README.md) | Validate retained real-call receipts and seal FIX2 without hiding release failures. | neyvia |
| [script.seal_fixcl](modules/script.seal_fixcl/README.md) | Seal independently inspectable FIXCL receipts without promoting their scope. | neyvia |
| [script.seal_fixcl2](modules/script.seal_fixcl2/README.md) | Bind FIXCL2 real-run receipts, current coverage and bounded AUD4 updates. | neyvia |
| [script.seal_fixcl3](modules/script.seal_fixcl3/README.md) | Seal current real-run FIXCL3 evidence without promoting partial mechanisms. | neyvia |
| [script.seal_fixcl4](modules/script.seal_fixcl4/README.md) | Seal current FIXCL4 evidence, including every remaining local/external gap. | neyvia |
| [script.seal_fixcl5](modules/script.seal_fixcl5/README.md) | Seal current FIXCL5 evidence, including every remaining local/external gap. | neyvia |
| [script.seal_fixcl6](modules/script.seal_fixcl6/README.md) | Seal independently checked FIXCL6 evidence, retaining failure boundaries. | neyvia |
| [script.seal_t13_evidence](modules/script.seal_t13_evidence/README.md) | Export only this task's model outputs and production state; never credentials. | neyvia |
| [script.seal_t22_evidence](modules/script.seal_t22_evidence/README.md) | Seal only this branch's source and disposable T22 artifacts; never include runtime auth. | neyvia |
| [script.second_look_foresight](modules/script.second_look_foresight/README.md) | Rolling temporal evaluation of grounded objections and actionable continuations. | neyvia |
| [script.second_look_live](modules/script.second_look_live/README.md) | Run real, headless scratch-backend journeys, never synthetic broker events. | neyvia |
| [script.second_look_research](modules/script.second_look_research/README.md) | Reproduce Second look's private, time-split measurement. Prints counts, never chat text. | neyvia |
| [script.serve-release-ui-proof](modules/script.serve-release-ui-proof/README.md) | Disposable authenticated release backend. Arguments: candidate directory, new proof workspace. | neyvia |
| [script.set_version](modules/script.set_version/README.md) | Set Neyvia's version in every file that carries it, or check that they all agree. | neyvia |
| [script.setup_c11_bureau](modules/script.setup_c11_bureau/README.md) | Fetch the maintained MIT DLL into this task only; no installation or switches. | neyvia |
| [script.setup_nas_https](modules/script.setup_nas_https/README.md) | Only this account may read the key, from before openssl writes it (it keeps the mode of a file that is there). | neyvia |
| [script.setup_neyvia_ecosystem](modules/script.setup_neyvia_ecosystem/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.setup_t7_embeddings](modules/script.setup_t7_embeddings/README.md) | Fetch one pinned, bounded embedding model; never install packages. | neyvia |
| [script.sibling_keys](modules/script.sibling_keys/README.md) | Duplicate React sibling keys: two elements under one parent with the same key expression. | neyvia |
| [script.sign_mac_app](modules/script.sign_mac_app/README.md) | Sign a Mac app that carries programs of its own, and have Apple check it (notarisation) when asked to. | neyvia |
| [script.spike_c11_desktop](modules/script.spike_c11_desktop/README.md) | Real C11 desktop feasibility, without ever showing an input-desktop app. | neyvia |
| [script.stage_evolver_core](modules/script.stage_evolver_core/README.md) | Build and stage the exact native evaluator instead of requiring Cargo on an installed PC. | neyvia |
| [script.stage_licences](modules/script.stage_licences/README.md) | The licence texts of other people's work inside the app, copied from the packages themselves: MIT, BSD, ISC and OFL ask that they go with every copy. | neyvia |
| [script.stage_mac_helpers](modules/script.stage_mac_helpers/README.md) | Build Neyvia's small Mac programs into the staged backend. | neyvia |
| [script.stage_mac_runtime](modules/script.stage_mac_runtime/README.md) | The programs the Mac app brings along, so that nobody has to install them: Python with Neyvia's packages, Node.js with npm, and uv. | neyvia |
| [script.stage_native_tools](modules/script.stage_native_tools/README.md) | Put the programs Neyvia's tools call into the staged backend's bin/. | neyvia |
| [script.stage_neyvia_crashproof_candidate](modules/script.stage_neyvia_crashproof_candidate/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.stage_neyvia_reconciled_candidate](modules/script.stage_neyvia_reconciled_candidate/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.stage_neyvia_wip_snapshot](modules/script.stage_neyvia_wip_snapshot/README.md) | Stage a safe, complete Neyvia source workspace for immutable NAS transfer. | neyvia |
| [script.stage_portable_python](modules/script.stage_portable_python/README.md) | Copy an explicitly selected installed Python and its backend dependency closure. | neyvia |
| [script.start-neyvia-controller](modules/script.start-neyvia-controller/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.start_fluxio_backend](modules/script.start_fluxio_backend/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.start_fluxio_services](modules/script.start_fluxio_services/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.start_t7_backend](modules/script.start_t7_backend/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.steer_delivery_service](modules/script.steer_delivery_service/README.md) | Disposable production backend, real adapters, local JSON-RPC fixture only. | neyvia |
| [script.study_docs](modules/script.study_docs/README.md) | Create, build, check, render and compare study documents on the neyvia-study class. | neyvia |
| [script.summarize_A1](modules/script.summarize_A1/README.md) | Verify and bind the A1 real-call receipts to reviewable source/artifact bytes. | neyvia |
| [script.summarize_fix_sidebar_ui](modules/script.summarize_fix_sidebar_ui/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.summarize_proofs_b](modules/script.summarize_proofs_b/README.md) | Audit Paul's exact PROOFS-b share and publish a compact evidence receipt. | neyvia |
| [script.sync_neyvia_cl](modules/script.sync_neyvia_cl/README.md) | Vendor the neyvia-cl package into src/neyvia_cl from a pinned commit of its own repository. | neyvia |
| [script.t14_acceptance](modules/script.t14_acceptance/README.md) | Production acceptance journeys and explicit disposable-state fault injection. | neyvia |
| [script.t18_eval_mcp](modules/script.t18_eval_mcp/README.md) | Matched Luna evaluation bridge; only the disposable task target is exposed. | neyvia |
| [script.task_briefing_eval](modules/script.task_briefing_eval/README.md) | Frozen paraphrases, phase-blind Sol judging, and private A/B receipts. | neyvia |
| [script.task_loop_replay](modules/script.task_loop_replay/README.md) | Does the task loop's playbook make answers better? A strict time-split replay on the owner's own tasks. | neyvia |
| [script.task_memory_backfill](modules/script.task_memory_backfill/README.md) | Run from any cwd: python scripts/task_memory_backfill.py --repo <checkout>. | neyvia |
| [script.test_frontend](modules/script.test_frontend/README.md) | Runs the interface's tests: tests/*.mjs and web/src/**/*.test.js. | neyvia |
| [script.theme_rain_probe](modules/script.theme_rain_probe/README.md) | Matrix rain proof (plan 29 section 5): frame cost, pause rules and a frame, in Neyvia's Obscura engine. | neyvia |
| [script.theme_shots](modules/script.theme_shots/README.md) | Theme proof: every theme on the main surfaces, at 1440 and 390, rendered in Neyvia's Obscura engine. | neyvia |
| [script.tool_asks](modules/script.tool_asks/README.md) | Real asks, played two ways: what an agent spends to reach the right tool by search, and through the doors. | neyvia |
| [script.tool_first_calls](modules/script.tool_first_calls/README.md) | Forty first calls by an agent that has the right idea and imperfect arguments: how many work at once, and how many | neyvia |
| [script.tool_intent_bench](modules/script.tool_intent_bench/README.md) | How well does a plain sentence find the right tool? Runs bench/tool-intents.json against the tool search. | neyvia |
| [script.tool_intent_recount](modules/script.tool_intent_recount/README.md) | Recount tool-search results from a raw file written by tool_intent_bench.py --raw=FILE, without the model. | neyvia |
| [script.tool_layer_bench](modules/script.tool_layer_bench/README.md) | The tool layer on the 20 real tasks, without a model: what an agent's usual first calls cost, shell against fast path. | neyvia |
| [script.tool_stats](modules/script.tool_stats/README.md) | Measure how Neyvia chats use tools: calls, failures by cause, durations, and how much shell time was really file work. | neyvia |
| [script.trash_c9c_builds](modules/script.trash_c9c_builds/README.md) | Recycle only the two temporary build folders created by this C9c task. | neyvia |
| [script.ui_census](modules/script.ui_census/README.md) | Run grant_agent.ui_census from any folder (named in the design coach brief): python scripts/ui_census.py <page or URL>. | neyvia |
| [script.uifix2_contracts](modules/script.uifix2_contracts/README.md) | Executable UIFIX2 manual procedures: the private-beta UI repairs, checked through the real code. | neyvia |
| [script.unblock_codex_network](modules/script.unblock_codex_network/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.update_c11g_manual](modules/script.update_c11g_manual/README.md) | Refresh only computer-use guidance; compile its authored CL artifact. | neyvia |
| [script.usage_film_shot](modules/script.usage_film_shot/README.md) | Trailer captures of the Usage pane, full screen (no sidebar, so no chat titles), Forest dark, 1920x1080 at device scale 2. | neyvia |
| [script.usage_shots](modules/script.usage_shots/README.md) | Usage pane proof: headless Playwright Chromium on a fixtures Vite build, the endpoint answered with this PC's real report. | neyvia |
| [script.validate_agent_submission_receipt](modules/script.validate_agent_submission_receipt/README.md) | Validate an immutable Neyvia agent-submission receipt without source writes. | neyvia |
| [script.vendor-research.cua-driver.discovery-proof](modules/script.vendor-research.cua-driver.discovery-proof/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.vendor-research.cua-driver.live-tools](modules/script.vendor-research.cua-driver.live-tools/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.vendor-research.cua-driver.manifest](modules/script.vendor-research.cua-driver.manifest/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.vendor-research.cua-driver.provenance](modules/script.vendor-research.cua-driver.provenance/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.vendor-research.cua-driver.windows-tools](modules/script.vendor-research.cua-driver.windows-tools/README.md) | Real Windows tool implementations (compiled only on Windows). | neyvia |
| [script.verify-adaptive-work](modules/script.verify-adaptive-work/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-agent-collaboration](modules/script.verify-agent-collaboration/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-agent-failure-recovery](modules/script.verify-agent-failure-recovery/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-agent-route-boundaries](modules/script.verify-agent-route-boundaries/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-ambient](modules/script.verify-ambient/README.md) | Live API/bus journey and the production frontend reducer; no browser simulation. | neyvia |
| [script.verify-app-factory-semantics](modules/script.verify-app-factory-semantics/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-ask-tool-recovery](modules/script.verify-ask-tool-recovery/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-backend-deliverables](modules/script.verify-backend-deliverables/README.md) | Final live check after loading the implemented backend modules. | neyvia |
| [script.verify-behavioral-experiments](modules/script.verify-behavioral-experiments/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-browser-repair](modules/script.verify-browser-repair/README.md) | Real owner HTTP routes, admitted Obscura, and the product's WebView2 runtime. | neyvia |
| [script.verify-capability-routes](modules/script.verify-capability-routes/README.md) | Small executable contract check for capability routing. | neyvia |
| [script.verify-chat-completion-push](modules/script.verify-chat-completion-push/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-chat-lifecycle-bridge](modules/script.verify-chat-lifecycle-bridge/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-chat-no-deadline-cancellation](modules/script.verify-chat-no-deadline-cancellation/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-chat-snapshot-integrity](modules/script.verify-chat-snapshot-integrity/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-claude-system-prompt-file](modules/script.verify-claude-system-prompt-file/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-codex-skill-access](modules/script.verify-codex-skill-access/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-collaboration-continuation](modules/script.verify-collaboration-continuation/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-complete-context](modules/script.verify-complete-context/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-connected-context](modules/script.verify-connected-context/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-connected-controls-backend](modules/script.verify-connected-controls-backend/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-context-policy](modules/script.verify-context-policy/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-context-recovery](modules/script.verify-context-recovery/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-context-window](modules/script.verify-context-window/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-contextual-learning](modules/script.verify-contextual-learning/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-conversation-archive](modules/script.verify-conversation-archive/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-creative-tools](modules/script.verify-creative-tools/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-desktop-backend-deadlines](modules/script.verify-desktop-backend-deadlines/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-desktop-capability-fastpaths](modules/script.verify-desktop-capability-fastpaths/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-desktop-controller](modules/script.verify-desktop-controller/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-desktop-controller-http](modules/script.verify-desktop-controller-http/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-desktop-controller-state](modules/script.verify-desktop-controller-state/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-desktop-state-fastpaths](modules/script.verify-desktop-state-fastpaths/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-desktop-workspace-bootstrap](modules/script.verify-desktop-workspace-bootstrap/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-experience-learning](modules/script.verify-experience-learning/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-experiment-studio](modules/script.verify-experiment-studio/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-experimental-quality](modules/script.verify-experimental-quality/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-external-harness-permissions](modules/script.verify-external-harness-permissions/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-fixwave-intent](modules/script.verify-fixwave-intent/README.md) | Actual SDK FunctionTool + plugin stdio -> local HTTP + transcript adapters. | neyvia |
| [script.verify-fixwave-mcp](modules/script.verify-fixwave-mcp/README.md) | Real local HTTP/stdio protocol journey on ports the system hands out. | neyvia |
| [script.verify-fixwave-onboarding](modules/script.verify-fixwave-onboarding/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-follow-local-only](modules/script.verify-follow-local-only/README.md) | Disposable protocol fixtures exercise real owned process lifecycles, never a signed-in harness or the host speech service. | neyvia |
| [script.verify-goal-loop](modules/script.verify-goal-loop/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-goal-pause](modules/script.verify-goal-pause/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-goal-state](modules/script.verify-goal-state/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-grounded-manuals](modules/script.verify-grounded-manuals/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-handoff-evidence](modules/script.verify-handoff-evidence/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-harness-actions-live](modules/script.verify-harness-actions-live/README.md) | Opt-in live model journey; installs only an authored local package in a disposable workspace. | neyvia |
| [script.verify-harness-batches](modules/script.verify-harness-batches/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-history-payload](modules/script.verify-history-payload/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-improvement-lab](modules/script.verify-improvement-lab/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-innovation-tools](modules/script.verify-innovation-tools/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-installed-programs](modules/script.verify-installed-programs/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-installed-programs-http](modules/script.verify-installed-programs-http/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-intent-actions](modules/script.verify-intent-actions/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-intent-browser-integration](modules/script.verify-intent-browser-integration/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-living-applications](modules/script.verify-living-applications/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-main-chat-continuity](modules/script.verify-main-chat-continuity/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-managed-action-recovery](modules/script.verify-managed-action-recovery/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-manual-depth](modules/script.verify-manual-depth/README.md) | Scratch app-native journeys and matched CLI comparison; no Python test suite. | neyvia |
| [script.verify-manual-first](modules/script.verify-manual-first/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-mcp-jsonl](modules/script.verify-mcp-jsonl/README.md) | End-to-end check: Neyvia's stdio client against a disposable newline MCP server. | neyvia |
| [script.verify-message-rendering](modules/script.verify-message-rendering/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-mission-continuation](modules/script.verify-mission-continuation/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-access](modules/script.verify-native-access/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-action-recovery](modules/script.verify-native-action-recovery/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-capability-discovery](modules/script.verify-native-capability-discovery/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-codex-access](modules/script.verify-native-codex-access/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-command-access](modules/script.verify-native-command-access/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-commands](modules/script.verify-native-commands/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-model-behavior-diagnostic](modules/script.verify-native-model-behavior-diagnostic/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-preview-taste-path](modules/script.verify-native-preview-taste-path/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-stream-fixture](modules/script.verify-native-stream-fixture/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-tool-discovery](modules/script.verify-native-tool-discovery/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-native-workspace-write](modules/script.verify-native-workspace-write/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-opencode-recovery](modules/script.verify-opencode-recovery/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-operation-adapter](modules/script.verify-operation-adapter/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-operation-adapters-expanded](modules/script.verify-operation-adapters-expanded/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-operation-gateway](modules/script.verify-operation-gateway/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-orchestration-runtime](modules/script.verify-orchestration-runtime/README.md) | Exercise the production MCP launch contract from a non-repository workspace. | neyvia |
| [script.verify-perception-frames](modules/script.verify-perception-frames/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-personalization-laya](modules/script.verify-personalization-laya/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-preview-search](modules/script.verify-preview-search/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-product-activity-ui](modules/script.verify-product-activity-ui/README.md) | One real, bounded model request. | neyvia |
| [script.verify-product-polish-ui](modules/script.verify-product-polish-ui/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-product-startup-ui](modules/script.verify-product-startup-ui/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-product-studios-ui](modules/script.verify-product-studios-ui/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-project-files](modules/script.verify-project-files/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-proof-capsules](modules/script.verify-proof-capsules/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-provider-model-catalog](modules/script.verify-provider-model-catalog/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-provider-reconnect](modules/script.verify-provider-reconnect/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-recovery-objects](modules/script.verify-recovery-objects/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-runtime-diagnostics](modules/script.verify-runtime-diagnostics/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-runtime-prompt-dispatch](modules/script.verify-runtime-prompt-dispatch/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-scoped-agent-prompts](modules/script.verify-scoped-agent-prompts/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-semantic-boundaries](modules/script.verify-semantic-boundaries/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-semantic-dispatch](modules/script.verify-semantic-dispatch/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-semantic-http](modules/script.verify-semantic-http/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-semantic-missions](modules/script.verify-semantic-missions/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-semantic-tools](modules/script.verify-semantic-tools/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-session-compaction](modules/script.verify-session-compaction/README.md) | Exercise production boundaries through a disposable deterministic provider. | neyvia |
| [script.verify-shared-environments](modules/script.verify-shared-environments/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-situation-http](modules/script.verify-situation-http/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-situation-interface](modules/script.verify-situation-interface/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-situation-journeys](modules/script.verify-situation-journeys/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-situation-live-evidence](modules/script.verify-situation-live-evidence/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-skill-import](modules/script.verify-skill-import/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-skill-import-bridge](modules/script.verify-skill-import-bridge/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-storage-quota](modules/script.verify-storage-quota/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-t12](modules/script.verify-t12/README.md) | Real isolated backend + native Babylon journeys. | neyvia |
| [script.verify-t12-proxy](modules/script.verify-t12-proxy/README.md) | Real Vite proxy/session/resource calls; this does not claim rendered UI proof. | neyvia |
| [script.verify-t12-recovery](modules/script.verify-t12-recovery/README.md) | Prepare a genuine queued native action, restart the owned backend, then verify. | neyvia |
| [script.verify-t5-compiler](modules/script.verify-t5-compiler/README.md) | Real MCP tools and real scoped file effects; no Python test framework. | neyvia |
| [script.verify-task-continuity](modules/script.verify-task-continuity/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-task-continuity-http](modules/script.verify-task-continuity-http/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-verified-operations](modules/script.verify-verified-operations/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-visual-region-performance](modules/script.verify-visual-region-performance/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-visual-specifications](modules/script.verify-visual-specifications/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-work-scope-continuation](modules/script.verify-work-scope-continuation/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-working-memory](modules/script.verify-working-memory/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-working-memory-continuation](modules/script.verify-working-memory-continuation/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify-workspace-intelligence](modules/script.verify-workspace-intelligence/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_T20](modules/script.verify_T20/README.md) | Real owned HTTP + native WebView2 journeys. | neyvia |
| [script.verify_T6](modules/script.verify_T6/README.md) | Real signed Rust transfers and an installed Python backend, on scratch ports only. | neyvia |
| [script.verify_T8](modules/script.verify_T8/README.md) | Real HTTP/tool/desktop journeys in an owned, restartable backend. | neyvia |
| [script.verify_agent_user_cli_config](modules/script.verify_agent_user_cli_config/README.md) | Real read-only git/gh commands, including one source-launched Claude turn. | neyvia |
| [script.verify_apply_update_action](modules/script.verify_apply_update_action/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_apply_update_reliability](modules/script.verify_apply_update_reliability/README.md) | Exercise Apply against a real disposable backend, with a labelled test chat adapter. | neyvia |
| [script.verify_apply_update_screens](modules/script.verify_apply_update_screens/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_attention_total](modules/script.verify_attention_total/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_authenticated_live_agent](modules/script.verify_authenticated_live_agent/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_authenticated_live_control](modules/script.verify_authenticated_live_control/README.md) | Observe selected Neyvia DOM; unimplemented action journeys stay skipped. | neyvia |
| [script.verify_authenticated_phone_progress](modules/script.verify_authenticated_phone_progress/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_c10_pdf_bounded32](modules/script.verify_c10_pdf_bounded32/README.md) | Actual bounded Arlington PDF extraction and a disposable over-cap transport. | neyvia |
| [script.verify_c1b_apps](modules/script.verify_c1b_apps/README.md) | Real, disposable Windows application action cohort for the C1b driver. | neyvia |
| [script.verify_c1c_apps](modules/script.verify_c1c_apps/README.md) | Real, disposable Windows application action cohort for the C1b driver. | neyvia |
| [script.verify_c4](modules/script.verify_c4/README.md) | Fresh R4 runs and independent artifacts; never reads the blind answer key. | neyvia |
| [script.verify_c4_browse](modules/script.verify_c4_browse/README.md) | Compare the R4 Markdown table to the real page's supported-version table. | neyvia |
| [script.verify_c4_compaction](modules/script.verify_c4_compaction/README.md) | Real Luna continuation under a small host budget, with independent R4 checks. | neyvia |
| [script.verify_c4_native](modules/script.verify_c4_native/README.md) | Read-only preflight for the R4 owner-granted Character Map target. | neyvia |
| [script.verify_c4_production](modules/script.verify_c4_production/README.md) | Actual gateway creation, CAS edit and standalone observer proof, no model. | neyvia |
| [script.verify_c4_ui](modules/script.verify_c4_ui/README.md) | Render the actual R4 artifact in both schemes and exercise its >80% branch. | neyvia |
| [script.verify_c4c_context](modules/script.verify_c4c_context/README.md) | Exercise source paging, failure retention and mixed calls on the real CL host. | neyvia |
| [script.verify_c4c_pressure](modules/script.verify_c4c_pressure/README.md) | Real bounded bug-fix procedure; requested workloads execute at done(). | neyvia |
| [script.verify_c4c_terminal](modules/script.verify_c4c_terminal/README.md) | Actual CL command completion and corrupt-journal refusal; no model needed. | neyvia |
| [script.verify_c4c_transport](modules/script.verify_c4c_transport/README.md) | Real Windows byte-lock contention and UTF-8 subprocess failure checks. | neyvia |
| [script.verify_c7_edges](modules/script.verify_c7_edges/README.md) | Generate and execute adversarial contracts in owned, isolated state. | neyvia |
| [script.verify_c9b_deliverables](modules/script.verify_c9b_deliverables/README.md) | Small real file/CL-host journeys for C9.1; no network, services or test suite. | neyvia |
| [script.verify_c9b_http](modules/script.verify_c9b_http/README.md) | Real C9b owner HTTP journey. | neyvia |
| [script.verify_c9c_outcomes](modules/script.verify_c9c_outcomes/README.md) | Lead re-execution of retained actual outputs against frozen outcome recipes. | neyvia |
| [script.verify_c9c_voting](modules/script.verify_c9c_voting/README.md) | Exercise generated blind voting pages in Neyvia's actual Obscura workspace. | neyvia |
| [script.verify_c9c_voting_native](modules/script.verify_c9c_voting_native/README.md) | Actual generated vote pages, persistence and refusal in isolated Neyvia WebView2. | neyvia |
| [script.verify_calm_folder](modules/script.verify_calm_folder/README.md) | Real-data folder check. | neyvia |
| [script.verify_calm_overview](modules/script.verify_calm_overview/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_catch_up](modules/script.verify_catch_up/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_catch_up_authors](modules/script.verify_catch_up_authors/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_catch_up_context](modules/script.verify_catch_up_context/README.md) | Render the bundled product with disposable HTTP fixtures. | neyvia |
| [script.verify_chat_action_targets](modules/script.verify_chat_action_targets/README.md) | Exercise production row controls with disposable fixtures. | neyvia |
| [script.verify_chat_names](modules/script.verify_chat_names/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_chat_story](modules/script.verify_chat_story/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_chat_story_stream](modules/script.verify_chat_story_stream/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_chat_story_transport](modules/script.verify_chat_story_transport/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_composer_worker_dispatch](modules/script.verify_composer_worker_dispatch/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_connected_app_window_contract](modules/script.verify_connected_app_window_contract/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_connected_claude_chats](modules/script.verify_connected_claude_chats/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_cross_pc](modules/script.verify_cross_pc/README.md) | Real two-process API journey; no Python tests, mocks, tailnet mutations or installs. | neyvia |
| [script.verify_cua_guard_attribution](modules/script.verify_cua_guard_attribution/README.md) | Verify attribution policy, then passively observe the real input desktop. | neyvia |
| [script.verify_cua_guard_coverless](modules/script.verify_cua_guard_coverless/README.md) | Prove the zero-disturbance guard contains a zero-area owned window and still hides a real one. | neyvia |
| [script.verify_desktop_home](modules/script.verify_desktop_home/README.md) | Production navigation, disposable frontend fixtures; all service effects blocked. | neyvia |
| [script.verify_desktop_recovery](modules/script.verify_desktop_recovery/README.md) | Actual compiled Tauri/WebView2 window, hidden on the shared PC. | neyvia |
| [script.verify_desktop_shell_update](modules/script.verify_desktop_shell_update/README.md) | Compiled hidden desktop, production Apply worker, real frozen disposable backend. | neyvia |
| [script.verify_fix2_browser](modules/script.verify_fix2_browser/README.md) | Exercise authoritative browser revision contracts through real native calls. | neyvia |
| [script.verify_fix2_driver](modules/script.verify_fix2_driver/README.md) | Real pinned Windows driver discovery, native call and readiness failures. | neyvia |
| [script.verify_fix2_http](modules/script.verify_fix2_http/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_fix2_laya](modules/script.verify_fix2_laya/README.md) | Actual T15-r2 service + Obscura + production cascade attachment receipt. | neyvia |
| [script.verify_fix2_laya_fallback](modules/script.verify_fix2_laya_fallback/README.md) | Actual service-down decisions before a native page has been captured. | neyvia |
| [script.verify_fix2_sdk](modules/script.verify_fix2_sdk/README.md) | Fresh A1 generation + A2 rendered controls through the production SDK browser. | neyvia |
| [script.verify_fix2_search](modules/script.verify_fix2_search/README.md) | Real production local-only search journey; no network/child exemptions. | neyvia |
| [script.verify_fix_accessibility_ui](modules/script.verify_fix_accessibility_ui/README.md) | Extends the existing real native navigation journey; no mock picker or backend. | neyvia |
| [script.verify_fix_browser](modules/script.verify_fix_browser/README.md) | Real pinned Obscura CDP and production HTTP calls; fixture shares the owned backend port. | neyvia |
| [script.verify_fix_browser_ui](modules/script.verify_fix_browser_ui/README.md) | Production Browser components in an actual owned main WebView2, with real owner backend IPC. | neyvia |
| [script.verify_fix_classic](modules/script.verify_fix_classic/README.md) | Real desktop -> authenticated persistent HTTP owner -> shared durable state. | neyvia |
| [script.verify_fix_followups](modules/script.verify_fix_followups/README.md) | Production HTTP/native/manual/desktop calls in disposable state; no provider, global install or network downloads. | neyvia |
| [script.verify_fix_followups_ui](modules/script.verify_fix_followups_ui/README.md) | Actual compiled Settings/Night Shift components in an owned WebView2 host. | neyvia |
| [script.verify_fix_native_browser](modules/script.verify_fix_native_browser/README.md) | Real authenticated backend and actual product browser_runtime.rs in isolated Tauri shell. | neyvia |
| [script.verify_fix_navigation_ui](modules/script.verify_fix_navigation_ui/README.md) | Proof-only stage of the actual full NxShell, real HTTP owners and native IPC. | neyvia |
| [script.verify_fix_provider_idle](modules/script.verify_fix_provider_idle/README.md) | Exercise the actual Claude protocol driver with a confined CLI peer and slow consumer. | neyvia |
| [script.verify_fix_reader](modules/script.verify_fix_reader/README.md) | Independent production model/manual calls against the native UI owner's live runtime. | neyvia |
| [script.verify_fix_reader_ui](modules/script.verify_fix_reader_ui/README.md) | Real Reader control -> authenticated native queue -> actual article -> safe plaintext overlay. | neyvia |
| [script.verify_fix_remote](modules/script.verify_fix_remote/README.md) | Real two-backend/native FOLLOW proof. Never reads saved credentials. | neyvia |
| [script.verify_fix_sidebar](modules/script.verify_fix_sidebar/README.md) | Real HTTP sidebar proof against 900 persisted chats on an isolated native backend. | neyvia |
| [script.verify_fix_sidebar_grouping](modules/script.verify_fix_sidebar_grouping/README.md) | Actual native conversation/CPU embedding/owner HTTP grouping and undo journey. | neyvia |
| [script.verify_fix_sidebar_network](modules/script.verify_fix_sidebar_network/README.md) | Real controlled TCP/TLS/Settings journey for the loopback I/O policy fast path. | neyvia |
| [script.verify_fix_sidebar_runs](modules/script.verify_fix_sidebar_runs/README.md) | Real disposable SQLite/broker recovery and fresh archive observations, no test framework. | neyvia |
| [script.verify_fix_sidebar_ui](modules/script.verify_fix_sidebar_ui/README.md) | Real full NxShell, fresh native WebView2 or installed Chromium and scoped CLI. | neyvia |
| [script.verify_fix_workflow_readiness](modules/script.verify_fix_workflow_readiness/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_fixwave_item2](modules/script.verify_fixwave_item2/README.md) | Profile-to-mission acceptance call, bounded to one Claude plan-limits turn. | neyvia |
| [script.verify_fixwave_sidebar](modules/script.verify_fixwave_sidebar/README.md) | Production HTTP archive/undo/policy calls with real scratch worktrees and jobs. | neyvia |
| [script.verify_fixwave_tool_maps](modules/script.verify_fixwave_tool_maps/README.md) | Real local compiler/search/read journey plus silent map-integrity checks. | neyvia |
| [script.verify_follow_gamedev](modules/script.verify_follow_gamedev/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_g2_ui_correction_browser](modules/script.verify_g2_ui_correction_browser/README.md) | G2 UI correction browser proof: modal contrast/scroll/CTA + mobile conversation picker. | neyvia |
| [script.verify_harness_auth_inventory](modules/script.verify_harness_auth_inventory/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_harness_comparison](modules/script.verify_harness_comparison/README.md) | Independently verify the frozen live cross-harness comparison receipt. | neyvia |
| [script.verify_html_site_benchmark](modules/script.verify_html_site_benchmark/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_impact_loop](modules/script.verify_impact_loop/README.md) | Run the impact map against the real repo, including package imports and incremental refresh. | neyvia |
| [script.verify_installed_apply](modules/script.verify_installed_apply/README.md) | Drive the real product and worker on the disposable installed-layout service. | neyvia |
| [script.verify_installed_learning](modules/script.verify_installed_learning/README.md) | Exercise a real RSI cycle and retained-recipe retest in a disposable workspace. | neyvia |
| [script.verify_int6_runtime](modules/script.verify_int6_runtime/README.md) | INT6 real HTTP integration proof against an explicitly owned scratch backend. | neyvia |
| [script.verify_iroh_provider_lifecycle](modules/script.verify_iroh_provider_lifecycle/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_launcher_package](modules/script.verify_launcher_package/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_long_context_runtime](modules/script.verify_long_context_runtime/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_marketplace_addon_journey](modules/script.verify_marketplace_addon_journey/README.md) | Real shipped Hello module, real UI commands, and disposable code/state only. | neyvia |
| [script.verify_marketplace_browser](modules/script.verify_marketplace_browser/README.md) | Real GitHub packages, source PC service, normal navigation and Playwright. | neyvia |
| [script.verify_marketplace_followups](modules/script.verify_marketplace_followups/README.md) | Reopen the real capture's install, then exercise a narrower host SDK in isolated state. | neyvia |
| [script.verify_menu_clarity](modules/script.verify_menu_clarity/README.md) | Production menu journeys with disposable fixtures; no service requests escape. | neyvia |
| [script.verify_mobile_conversation_paging_browser](modules/script.verify_mobile_conversation_paging_browser/README.md) | Live browser proof: durable conversation paging 80 → 160 turns. | neyvia |
| [script.verify_mobile_overview](modules/script.verify_mobile_overview/README.md) | Phone journeys through the production components, using disposable dev fixtures only. | neyvia |
| [script.verify_mobile_studio_http](modules/script.verify_mobile_studio_http/README.md) | Exercise Mobile Studio's real authenticated HTTP/tool and preview boundaries. | neyvia |
| [script.verify_mobile_studio_input](modules/script.verify_mobile_studio_input/README.md) | Real NxShell and backend, an opaque frame and trusted input. | neyvia |
| [script.verify_ms_evidence](modules/script.verify_ms_evidence/README.md) | Verify the MS seal against actual files or the exact committed Git blobs. | neyvia |
| [script.verify_ms_workflows](modules/script.verify_ms_workflows/README.md) | Replay real captured Luna answers through registered executable CL manuals. | neyvia |
| [script.verify_native_harness_improvement](modules/script.verify_native_harness_improvement/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_native_harness_quality](modules/script.verify_native_harness_quality/README.md) | Independently verify Neyvia Native's frozen generalization evidence. | neyvia |
| [script.verify_navigation_clarity](modules/script.verify_navigation_clarity/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_neyvia_conversation_fabric](modules/script.verify_neyvia_conversation_fabric/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_neyvia_crashproof_ui](modules/script.verify_neyvia_crashproof_ui/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_neyvia_marketplace_activation](modules/script.verify_neyvia_marketplace_activation/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_neyvia_marketplace_lifecycle](modules/script.verify_neyvia_marketplace_lifecycle/README.md) | Real signed marketplace lifecycle proof: install → activate → disable → rollback. | neyvia |
| [script.verify_neyvia_marketplace_panel_lifecycle](modules/script.verify_neyvia_marketplace_panel_lifecycle/README.md) | Signed-package library lifecycle checks; this does not exercise the Apps and mods UI. | neyvia |
| [script.verify_neyvia_runtime_stack](modules/script.verify_neyvia_runtime_stack/README.md) | Verify real runtime bindings and every declared agent-ready tool. | neyvia |
| [script.verify_office_suite_operator_browser](modules/script.verify_office_suite_operator_browser/README.md) | Browser proof for the LibreOffice/Pandoc Office Suite operator workspace. | neyvia |
| [script.verify_openai_codex_durable_route](modules/script.verify_openai_codex_durable_route/README.md) | Prove one real OpenAI/Codex turn through Neyvia's durable backend. | neyvia |
| [script.verify_overview_run_labels](modules/script.verify_overview_run_labels/README.md) | Disposable browser cases for the unread-running-row fallback. | neyvia |
| [script.verify_overview_state_followups](modules/script.verify_overview_state_followups/README.md) | ', route => { const path = new URL(route.request().url()).pathname; if (path === '/api/ui/attention') return route.fulfill({ json: { ok: true, data: { events: [], cursor: '0', unread: 0 } } }); if (path === '/api/ui/attention/settings') ret | neyvia |
| [script.verify_pane_attachment](modules/script.verify_pane_attachment/README.md) | Production UI and HTTP backend, isolated from the installed app and its bus. | neyvia |
| [script.verify_performance_budget](modules/script.verify_performance_budget/README.md) | Fail-closed Neyvia performance-budget gate. | neyvia |
| [script.verify_personal_mesh_browser_proof](modules/script.verify_personal_mesh_browser_proof/README.md) | Validate a redacted, deterministic Personal Mesh browser-proof receipt. | neyvia |
| [script.verify_phase1_folder_sync_status_browser](modules/script.verify_phase1_folder_sync_status_browser/README.md) | Browser-visible proof for Folder Sync status / conflicts / route panel. | neyvia |
| [script.verify_phase1_nearby_hash_ack_proof](modules/script.verify_phase1_nearby_hash_ack_proof/README.md) | Generate Phase 1 Nearby Send hash-ACK product proof (loopback only). | neyvia |
| [script.verify_phase1_nearby_text_link_browser](modules/script.verify_phase1_nearby_text_link_browser/README.md) | Browser-visible Phase 1 proof: Nearby Send text/link + favorites + receipts. | neyvia |
| [script.verify_phase1_personal_mesh_browser](modules/script.verify_phase1_personal_mesh_browser/README.md) | Browser-visible proof for Phase 1 Personal Mesh operator panel. | neyvia |
| [script.verify_phase2_marketplace_browse_browser](modules/script.verify_phase2_marketplace_browse_browser/README.md) | Browser-visible proof for Phase 2 Marketplace browse/detail slice. | neyvia |
| [script.verify_phase7_ui](modules/script.verify_phase7_ui/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_private_nas_web_deployment](modules/script.verify_private_nas_web_deployment/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_production_release](modules/script.verify_production_release/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_proofs](modules/script.verify_proofs/README.md) | neyvia verify: production contracts and isolated manual self-checks. | neyvia |
| [script.verify_public_launch_readiness](modules/script.verify_public_launch_readiness/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_public_web_distribution](modules/script.verify_public_web_distribution/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_pwa](modules/script.verify_pwa/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_real_neyvia_video_digest](modules/script.verify_real_neyvia_video_digest/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_receipt_bound_evolution](modules/script.verify_receipt_bound_evolution/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_redteam_chat](modules/script.verify_redteam_chat/README.md) | Drive the real compact chat gateway; no fake handlers or model responses. | neyvia |
| [script.verify_row_recognition](modules/script.verify_row_recognition/README.md) | Production rows with disposable frontend fixtures. | neyvia |
| [script.verify_scroll_pack](modules/script.verify_scroll_pack/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_self_improvement_evidence](modules/script.verify_self_improvement_evidence/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_solantir_preview](modules/script.verify_solantir_preview/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_steer_delivery](modules/script.verify_steer_delivery/README.md) | Built NxShell, production HTTP broker and adapter; gated fake Codex peer. | neyvia |
| [script.verify_story_account](modules/script.verify_story_account/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_stream_media](modules/script.verify_stream_media/README.md) | Real disk streams, production HTTP backend, full NxShell and Chromium decoding. | neyvia |
| [script.verify_summary_surfaces](modules/script.verify_summary_surfaces/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_summary_usefulness](modules/script.verify_summary_usefulness/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_t11_settings](modules/script.verify_t11_settings/README.md) | Real authenticated backend journeys; no pytest, provider substitution or public service. | neyvia |
| [script.verify_t13_evidence](modules/script.verify_t13_evidence/README.md) | Independently inspect the preserved real-run bytes and production database. | neyvia |
| [script.verify_t13_http](modules/script.verify_t13_http/README.md) | Real authenticated user/model/desktop state path; starts bounded Luna runs. | neyvia |
| [script.verify_t13_restart](modules/script.verify_t13_restart/README.md) | Observe the same real completed jobs on either side of an owned backend restart. | neyvia |
| [script.verify_t16](modules/script.verify_t16/README.md) | Real native/MCP/HTTP journey. | neyvia |
| [script.verify_t16_ui](modules/script.verify_t16_ui/README.md) | Uses the real preview and real Windows app; no fixtures or intercepted input. | neyvia |
| [script.verify_t17_evidence](modules/script.verify_t17_evidence/README.md) | Validate retained live tool effects, usage arithmetic and final source identity. | neyvia |
| [script.verify_t19](modules/script.verify_t19/README.md) | Actual two-backend HTTP -> T16 -> native Windows journey, no mocked driver. | neyvia |
| [script.verify_t1_dictation](modules/script.verify_t1_dictation/README.md) | Real authenticated prompt-dictation journey. | neyvia |
| [script.verify_t21](modules/script.verify_t21/README.md) | Real owner HTTP -> installed CLI quota views -> persisted state -> Night Shift. | neyvia |
| [script.verify_t21_failures](modules/script.verify_t21_failures/README.md) | Exercise shipped CLI readback with disposable saved quotas and missing CLIs. | neyvia |
| [script.verify_t22_live](modules/script.verify_t22_live/README.md) | Real installed harness turns through the authenticated production HTTP broker. | neyvia |
| [script.verify_t22_parsers](modules/script.verify_t22_parsers/README.md) | Exercise the production adapters through a disposable transcript and native protocol records. | neyvia |
| [script.verify_t22_ui](modules/script.verify_t22_ui/README.md) | Application acceptance in an isolated installed Chrome instance, no user browser/profile. | neyvia |
| [script.verify_t3_voice](modules/script.verify_t3_voice/README.md) | Real authenticated scratch-backend journey; no models, live services, or Python tests. | neyvia |
| [script.verify_t4](modules/script.verify_t4/README.md) | Reproduce T4 journeys and write the consolidated, source-bound release receipt. | neyvia |
| [script.verify_t4_core](modules/script.verify_t4_core/README.md) | Exercise T4 through real backend HTTP and compact MCP subprocess calls. | neyvia |
| [script.verify_t4_feedback](modules/script.verify_t4_feedback/README.md) | Run T4 feedback migration, durability and concurrent-writer acceptance journeys. | neyvia |
| [script.verify_t4_mcp](modules/script.verify_t4_mcp/README.md) | Real local MCP protocol journeys, without patching broker or transport calls. | neyvia |
| [script.verify_t4_search](modules/script.verify_t4_search/README.md) | Real rg/Python search receipts using disposable workspace files (no pytest). | neyvia |
| [script.verify_t7_failures](modules/script.verify_t7_failures/README.md) | Focused production failure paths against the owned disposable T7 backend. | neyvia |
| [script.verify_t7_sidebar](modules/script.verify_t7_sidebar/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_t9_conductor](modules/script.verify_t9_conductor/README.md) | Real owner HTTP -> detached worker -> installed Codex CLI model runs. | neyvia |
| [script.verify_t9_dashboard](modules/script.verify_t9_dashboard/README.md) | Node-driven checks against production dashboard, real Codex RPC/OS locks and a disposable conversation store. | neyvia |
| [script.verify_t9_opencode](modules/script.verify_t9_opencode/README.md) | Real installed OpenCode ACP edit/approval/diff/interrupt/resume journey. | neyvia |
| [script.verify_t9_surfaces](modules/script.verify_t9_surfaces/README.md) | Reopen the saved negative journey on the owned backend at 48233. | neyvia |
| [script.verify_ui_polish](modules/script.verify_ui_polish/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.verify_work_board_codex](modules/script.verify_work_board_codex/README.md) | Real Codex new/resumed turn injection; board inputs seeded explicitly. | neyvia |
| [script.verify_work_board_lifecycle](modules/script.verify_work_board_lifecycle/README.md) | Check terminal cleanup and edit filtering against the real board store. | neyvia |
| [script.verify_work_board_live](modules/script.verify_work_board_live/README.md) | Two real Claude chats through Neyvia's connected-session broker (no fake adapter). | neyvia |
| [script.verify_workbench_program_bridge](modules/script.verify_workbench_program_bridge/README.md) | Exercise the real bounded process path without pretending to capture an OS window. | neyvia |
| [script.verify_worker_self_repair](modules/script.verify_worker_self_repair/README.md) | No description in the file yet (a script file); see the neyvia manual. | neyvia |
| [script.video2_tools_journey](modules/script.video2_tools_journey/README.md) | Evidence script (track VIDEO2): an agent's journey through the neyvia.video.* tools on the one video stack. | neyvia |
| [script.video_manual](modules/script.video_manual/README.md) | Author/compile the video manual (manuals/cl/video.cl): HyperFrames editing actions, the LAYA video | neyvia |
| [script.video_store_proof](modules/script.video_store_proof/README.md) | Evidence script (plan 28 Build 1): the video editors go through the MOD source-install path. | neyvia |
| [script.vision2_calibration](modules/script.vision2_calibration/README.md) | VISION2: rebuild the shipped UI calibration (config/laya_glance_calibration.json) for the current transcriber. | neyvia |
| [script.vision2_new_split](modules/script.vision2_new_split/README.md) | VISION2: a NEW held-out split for the OCR second-pass decision (plan 27 §7, 7 Oct). | neyvia |
| [script.vision2_ocr_decision](modules/script.vision2_ocr_decision/README.md) | VISION2 (plan 27 §7): should the OCR second pass be on by default? Measured, with a rule fixed in advance. | neyvia |
| [script.vision2_second_pass_latency](modules/script.vision2_second_pass_latency/README.md) | VISION2: second-pass latency in ONE warm process (no crop memo), next to the pre-registered measurement. | neyvia |
| [script.vision2_text_runs_identity](modules/script.vision2_text_runs_identity/README.md) | VISION2: prove the faster _text_runs returns exactly what the previous implementation returned. | neyvia |
| [script.vision_blender_practice](modules/script.vision_blender_practice/README.md) | Blender background script: 3D renders with known faults (plan 24 practice, 3D half). | neyvia |
| [script.vision_evolve](modules/script.vision_evolve/README.md) | Missing observable -> Luna-written candidate lens -> grouped keep/reject -> retire (plan 24). | neyvia |
| [script.vision_lens_eval](modules/script.vision_lens_eval/README.md) | Grouped evaluation of LAYA lens sets on every labelled screenshot episode (plan 24). | neyvia |
| [script.vision_practice](modules/script.vision_practice/README.md) | Self-made practice for LAYA's eyes (plan 24 step 5): free, perfectly labelled episodes. | neyvia |
| [script.vision_promote](modules/script.vision_promote/README.md) | Promote the lens decisions of finished plan 24 runs into the repository registry. | neyvia |
| [script.vision_proof](modules/script.vision_proof/README.md) | Plan 24 proof: recompute every number Paul looks at from the run artifacts, then evaluate the | neyvia |
| [script.vision_render_run](modules/script.vision_render_run/README.md) | Plan 24 on 3D renders: the same look -> missing observable -> Luna lens -> held-out keep loop. | neyvia |
| [script.vision_repair_episodes](modules/script.vision_repair_episodes/README.md) | Write any cached model look that has no episode yet (a run killed between caching a look and | neyvia |
| [script.vision_stream](modules/script.vision_stream/README.md) | Plan 24 proof run: a stream of labelled screenshots arriving over time. | neyvia |
| [script.walled_service](modules/script.walled_service/README.md) | Start, stop and prove walled workers: their own state folder, port and a stripped environment. | neyvia |
| [sdk-js.index](modules/sdk-js.index/README.md) | Neyvia app SDK ABI 1. | modules |
| [sdk-js.package](modules/sdk-js.package/README.md) | Part of modules: Module map, source browser and optional mods. | modules |
| [sdk-python.__init__](modules/sdk-python.__init__/README.md) | Stable, transport-only Neyvia app SDK (ABI 1). | modules |
| [sdk-python.client](modules/sdk-python.client/README.md) | Owner-authenticated client of existing Neyvia HTTP commands and CL tools. | modules |
| [sdk-python.pyproject](modules/sdk-python.pyproject/README.md) | Transport-only client for Neyvia's shared app services | modules |
| [skill.deliverables](modules/skill.deliverables/README.md) | No description in the file yet (a skill file); see the neyvia manual. | neyvia |
| [skill.design-craft](modules/skill.design-craft/README.md) | No description in the file yet (a skill file); see the neyvia manual. | neyvia |
| [skill.no-slop](modules/skill.no-slop/README.md) | No description in the file yet (a skill file); see the neyvia manual. | neyvia |
| [soundcraft](modules/soundcraft/README.md) | Agent-usable SoundCraft (ArtCraft/storytold, an Audition-style audio editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | soundcraft |
| [surface.HarnessesSurface](modules/surface.HarnessesSurface/README.md) | The PC ends a failed run with one fixed sentence; the part that stopped it often says why. | proofs-b-browser |
| [surface.ImagePlayground](modules/surface.ImagePlayground/README.md) | A library thumbnail that is honest about loading: a soft shimmer while the file arrives, the picture fading in once decoded, and a quiet card saying the file isn't on this PC when it can't be read (receipts can outlive their images). | image-studio |
| [surface.IosStudioSurface](modules/surface.IosStudioSurface/README.md) | The folder an app gets when nobody names one, as the PC makes it from the app's name. | neyvia |
| [surface.NeyviaApp](modules/surface.NeyviaApp/README.md) | The workspace shell is the only thing a console or desktop visit shows, so its download starts with this module instead of after the session check. | neyvia |
| [surface.NeyviaAppFactory](modules/surface.NeyviaAppFactory/README.md) | No description in the file yet; it exports NeyviaAppFactory (interface controls). | neyvia |
| [surface.NeyviaAppFactoryCanvas](modules/surface.NeyviaAppFactoryCanvas/README.md) | App Factory's canvas: the app being made, shown live in a frame that fits its target (a window for a native desktop app, a browser for a Neyvia local app, a phone for iPhone or Android), with the build flowing along under it. | neyvia |
| [surface.NeyviaAppPreviewWorkspace](modules/surface.NeyviaAppPreviewWorkspace/README.md) | Review the built files directly: the served preview needs a Neyvia session. | neyvia |
| [surface.NeyviaAuthoredToolPanel](modules/surface.NeyviaAuthoredToolPanel/README.md) | What a permission lets a tool do, as a person would say yes to it. | neyvia |
| [surface.NeyviaBrandMark](modules/surface.NeyviaBrandMark/README.md) | Neyvia's sun mark: a broad tree against a banded southern sunset. | neyvia |
| [surface.NeyviaClaudeSubscription](modules/surface.NeyviaClaudeSubscription/README.md) | No description in the file yet; it exports NeyviaClaudeSubscription (interface controls). | neyvia |
| [surface.NeyviaComputerUseProofPanel](modules/surface.NeyviaComputerUseProofPanel/README.md) | No description in the file yet; it exports NeyviaComputerUseProofPanel (interface controls). | neyvia |
| [surface.NeyviaDevicePreview](modules/surface.NeyviaDevicePreview/README.md) | No description in the file yet; it exports NeyviaDevicePreview (interface controls). | neyvia |
| [surface.NeyviaDomainExperiencePanel](modules/surface.NeyviaDomainExperiencePanel/README.md) | One kind of work from the Library: what it uses and makes, and a chat that starts with your own words. | neyvia |
| [surface.NeyviaEcosystemFabricPanel](modules/surface.NeyviaEcosystemFabricPanel/README.md) | One of three parts, chosen in the Library: mail accounts, a question for ChatGPT, or something to share. | neyvia |
| [surface.NeyviaHarnessBatches](modules/surface.NeyviaHarnessBatches/README.md) | No description in the file yet; it exports NeyviaHarnessBatches (interface controls). | neyvia |
| [surface.NeyviaJbheavenWorkshop](modules/surface.NeyviaJbheavenWorkshop/README.md) | No description in the file yet; it exports NeyviaJbheavenWorkshop (interface controls). | neyvia |
| [surface.NeyviaLabEvidencePanel](modules/surface.NeyviaLabEvidencePanel/README.md) | One part of the Lab. | neyvia |
| [surface.NeyviaMarketplacePanel](modules/surface.NeyviaMarketplacePanel/README.md) | One store and one lifecycle, hosted by the normal Neyvia stage. | neyvia |
| [surface.NeyviaMcpBrokerPanel](modules/surface.NeyviaMcpBrokerPanel/README.md) | How a server stands, in words: it works, it needs a sign-in, or why it does not answer. | neyvia |
| [surface.NeyviaMessageBody](modules/surface.NeyviaMessageBody/README.md) | Styles NeyviaMessageBody with Neyvia's shared theme tokens. | proofs |
| [surface.NeyviaNativeStudios](modules/surface.NeyviaNativeStudios/README.md) | Five small studios on the app layout: a picture, a film, a piece of research, a permitted security test and a recording. | neyvia |
| [surface.NeyviaOfficeSuitePanel](modules/surface.NeyviaOfficeSuitePanel/README.md) | No description in the file yet; it exports NeyviaOfficeSuitePanel (interface controls). | neyvia |
| [surface.NeyviaPersonalMeshPanel](modules/surface.NeyviaPersonalMeshPanel/README.md) | No description in the file yet; it exports NeyviaPersonalMeshPanel (interface controls). | neyvia |
| [surface.NeyviaPromptEditorDialog](modules/surface.NeyviaPromptEditorDialog/README.md) | Every rule starts with .nx: the shared reset (nxTokens.css, .nx button and .nx textarea) has the weight of one class more than a bare name and loads later, so without it the text box and the buttons lose their size, padding and border. | system-prompts |
| [surface.NeyviaProviderAuthQueue](modules/surface.NeyviaProviderAuthQueue/README.md) | No description in the file yet; it exports NeyviaProviderAuthQueue (interface controls). | neyvia |
| [surface.NeyviaRedteamCoverageTable](modules/surface.NeyviaRedteamCoverageTable/README.md) | How a set of runs stands, in words. | neyvia |
| [surface.NeyviaRootBoundary](modules/surface.NeyviaRootBoundary/README.md) | The look the person chose, read where the shell keeps it; nothing else of the app may be left to ask. | neyvia |
| [surface.NeyviaSecurityRuntimePanel](modules/surface.NeyviaSecurityRuntimePanel/README.md) | No description in the file yet; it exports NeyviaSecurityRuntimePanel, NeyviaSecurityRuntimeScreen (interface controls). | neyvia |
| [surface.NeyviaSignIn](modules/surface.NeyviaSignIn/README.md) | The sign-in page looks like setup: one question, one column. | neyvia |
| [surface.NeyviaSourceMarketplace](modules/surface.NeyviaSourceMarketplace/README.md) | Apps and mods: everything that can be added to Neyvia on the left, the chosen one beside it with one thing to press. | neyvia |
| [surface.NeyviaTasteReview](modules/surface.NeyviaTasteReview/README.md) | No description in the file yet; it exports NeyviaTasteReview (interface controls). | neyvia |
| [surface.NeyviaToolForm](modules/surface.NeyviaToolForm/README.md) | What a tool asks for, as plain fields (shared by Tools agents made and Tool servers), and what it answered. | neyvia |
| [surface.NeyviaWelcome](modules/surface.NeyviaWelcome/README.md) | The public site's page, for someone who has never seen Neyvia. | neyvia |
| [surface.NxAccessAsk](modules/surface.NxAccessAsk/README.md) | One inline choice for a Read only chat: allow edits for this chat, or keep it read only. | neyvia |
| [surface.NxAccounts](modules/surface.NxAccounts/README.md) | Runs one change; resolves with the new data, and keeps the screen current. | neyvia |
| [surface.NxActivityList](modules/surface.NxActivityList/README.md) | A timer, a goal run or a queued job: no chat of its own, so its name, what kind of thing it is and how it stands. | neyvia |
| [surface.NxActivityPanel](modules/surface.NxActivityPanel/README.md) | What one chat did, newest step first, beside the list it was chosen from. | neyvia |
| [surface.NxAfterTask](modules/surface.NxAfterTask/README.md) | Whether agents improve a task once it works, and how much of each plan they leave alone (neyvia_after_task_command: {} reads, {action: "set", level / reserve} changes; only the owner in the app may change it). | neyvia |
| [surface.NxAgentAction](modules/surface.NxAgentAction/README.md) | Write to a chat, or stop it, without opening it. | neyvia |
| [surface.NxAgentPlan](modules/surface.NxAgentPlan/README.md) | The agent's own current checklist beneath it (idea 58), with its helpers nested under it. | neyvia |
| [surface.NxAgentRow](modules/surface.NxAgentRow/README.md) | One chat as one line, the same on Home and in Activity: who runs it, its name and folder, what it is doing (or what it asks, or what it left), and one fact at the end. | neyvia |
| [surface.NxAgentStarts](modules/surface.NxAgentStarts/README.md) | The owner's switch for agents starting sessions, one per app (neyvia_agent_starts_command: {} reads, {app, choice} sets; only the owner in the app may set it). | neyvia |
| [surface.NxAgentsOverview](modules/surface.NxAgentsOverview/README.md) | Chats whose messages hold the words, as the PC finds them: id to the matching words. | manage |
| [surface.NxAmplifyCard](modules/surface.NxAmplifyCard/README.md) | The amplification for the composer's current text. | suggest |
| [surface.NxAnswerReceipts](modules/surface.NxAnswerReceipts/README.md) | Each answer sits after the part of the chat it was given in, so old choices never collect under the newest steps. | neyvia |
| [surface.NxAnswerRow](modules/surface.NxAnswerRow/README.md) | One answer to a question: its number when a key picks it, its name, what it does and why it is the recommended one. | neyvia |
| [surface.NxAnsweredRequest](modules/surface.NxAnsweredRequest/README.md) | No description in the file yet; it exports answerSummary, NxAnsweredRequest (interface controls). | neyvia |
| [surface.NxAppFrame](modules/surface.NxAppFrame/README.md) | The inside of every app, the same way around: what you can open on the left, the thing itself beside it, and one line above both. | neyvia |
| [surface.NxAppPanel](modules/surface.NxAppPanel/README.md) | The place beside a chat that an app fills. | neyvia |
| [surface.NxAppleTargets](modules/surface.NxAppleTargets/README.md) | What the last Apple action did, in plain words. | neyvia |
| [surface.NxApplyUpdate](modules/surface.NxApplyUpdate/README.md) | Apply update (src/grant_agent/neyvia_apply.py): one button that gets what you and your agents changed on this PC into the running Neyvia. | proofs |
| [surface.NxArrange](modules/surface.NxArrange/README.md) | Everything movable (07 §2, Paul's HyperOS reference): each side region of the shell sits in a <Region> with a splitter on the edge that faces the conversation, and Arrange mode adds a bar to reorder regions, choose the chat's dock side and  | neyvia |
| [surface.NxArtifactPane](modules/surface.NxArtifactPane/README.md) | pane.show {kind: "artifact"}: what an agent produced, shown for real. | media-review |
| [surface.NxAtlasBrief](modules/surface.NxAtlasBrief/README.md) | An Idea Atlas brief, in the order a person decides: what it advises and what to build first, then every choice with the answer that stands, then Send. | neyvia |
| [surface.NxAutopilot](modules/surface.NxAutopilot/README.md) | Autopilot mode on a chat (plan 15 T17). | neyvia-core |
| [surface.NxAwareness](modules/surface.NxAwareness/README.md) | Awareness (Lab): who is changing which files right now, on the left, and the files you say you are in yourself. | neyvia |
| [surface.NxBackdrop](modules/surface.NxBackdrop/README.md) | Settings > Look: what sits behind the chats when it isn't the theme's own (a preset, a colour or your picture), under a layer of the theme's background colour at the dim the contrast guard allows. | neyvia |
| [surface.NxBrowser](modules/surface.NxBrowser/README.md) | The integrated browser (plan 15 T20, Search + Obscura, plan 29): one browser look for every tab. | neyvia |
| [surface.NxBrowserLight](modules/surface.NxBrowserLight/README.md) | Paul's own browser, light (browser_lightness.py): sleeping tabs and their last picture, a tab's own menu (mute, sleep, folders, copy clean link, keep awake), folders, archived pages and what the engine costs right now. | neyvia |
| [surface.NxBrowserPane](modules/surface.NxBrowserPane/README.md) | pane.show {kind: "browser"}: a web page shown in a tab Neyvia owns and controls, never a free-floating iframe. | neyvia |
| [surface.NxBrowserParts](modules/surface.NxBrowserParts/README.md) | Pieces of the integrated browser (NxBrowser.jsx): the command bar, the agent's live tab, reader mode, the agent's view (T18), shield and downloads. | neyvia |
| [surface.NxBrowserPasswordImport](modules/surface.NxBrowserPasswordImport/README.md) | Only source/entry handles and safe counts cross this interface. | neyvia |
| [surface.NxBrowserPip](modules/surface.NxBrowserPip/README.md) | Picture in picture for a browser tab, shell-wide (desktop app only: the page is a native view). | neyvia |
| [surface.NxBrowserStage](modules/surface.NxBrowserStage/README.md) | The browser pane: a page by address, or a tab Neyvia owns (Paul's or an agent's). | neyvia |
| [surface.NxBrowserVault](modules/surface.NxBrowserVault/README.md) | Saved sign-ins lean on Windows' own account protection (browser_vault.py). | neyvia |
| [surface.NxBubbleWindow](modules/surface.NxBubbleWindow/README.md) | The bubble mini window shares the real thread and composer with the dock. | neyvia |
| [surface.NxBubbles](modules/surface.NxBubbles/README.md) | No description in the file yet; it exports NxBubbles (interface controls). | neyvia |
| [surface.NxBuilder](modules/surface.NxBuilder/README.md) | "Projects" (pane "builder", target = a project's folder): every folder you work in, the ones that need you first, and inside one its chats and teams. | neyvia |
| [surface.NxCanopy](modules/surface.NxCanopy/README.md) | Grove's always-visible rail (07 §2 "Grove: multiple agents visible and mission control"): every agent that is running or waiting on you, across projects and harnesses, plus Work on its own at a glance. | neyvia |
| [surface.NxCatchUp](modules/surface.NxCatchUp/README.md) | Who sent it, where that is not plain from its place: your own messages sit on the right and the agent's on the left, so only someone else's name is written. | neyvia |
| [surface.NxChatCard](modules/surface.NxChatCard/README.md) | One card: a header line (icon, title, value, chevron) that opens its body. | neyvia |
| [surface.NxChatCards](modules/surface.NxChatCards/README.md) | Details, the panel's one tab that is always there: the facts about this chat in one list (which model, where, how full, how much of the plan is left), then what is rarely wanted, folded. | neyvia-core |
| [surface.NxChatDestination](modules/surface.NxChatDestination/README.md) | The chat's folder, named once: on the message box, as before the first message; on a phone, in its settings menu. | chat-folders |
| [surface.NxChatMoved](modules/surface.NxChatMoved/README.md) | Above the message box: this chat is held by another app now, with one button that brings it back. | neyvia |
| [surface.NxChatNameSuggestion](modules/surface.NxChatNameSuggestion/README.md) | The review of shorter chat names, opened from the chat list's filter menu. | neyvia |
| [surface.NxChatOutputs](modules/surface.NxChatOutputs/README.md) | Home rows use the shared observation if it is already known. | neyvia |
| [surface.NxChatPanel](modules/surface.NxChatPanel/README.md) | No description in the file yet; it exports NxChatPanel, NxMiniPanel (interface controls). | views-and-scenes |
| [surface.NxChatRowMenu](modules/surface.NxChatRowMenu/README.md) | Everything a chat's row can do besides opening it. | neyvia |
| [surface.NxChatWork](modules/surface.NxChatWork/README.md) | A receipt in the ordinary thread. | neyvia |
| [surface.NxChecklist](modules/surface.NxChecklist/README.md) | The agent's own checklist, pinned just above the composer (plan 12 §1A). | agents |
| [surface.NxCloudSessions](modules/surface.NxCloudSessions/README.md) | No description in the file yet; it exports CloudSend, CloudSessions (interface controls). | neyvia |
| [surface.NxCloudUiBridge](modules/surface.NxCloudUiBridge/README.md) | The device controls (C10) mount outside the shell. | neyvia |
| [surface.NxComments](modules/surface.NxComments/README.md) | The person chose the floating chat by name, so it opens even when the same chat is on screen. | neyvia |
| [surface.NxCompaction](modules/surface.NxCompaction/README.md) | The chat's compaction mark (NxThread "compaction" items, every app). | neyvia |
| [surface.NxComposer](modules/surface.NxComposer/README.md) | Ask every agent for its models in the background, so switching agent in a new chat shows them at once. | neyvia-core |
| [surface.NxComposerMenu](modules/surface.NxComposerMenu/README.md) | The message box's Add: what goes with this message, or another way to send it. | neyvia |
| [surface.NxComposerPlus](modules/surface.NxComposerPlus/README.md) | Any picked, pasted or dropped files: images to the image draft, the rest to the file draft. | neyvia |
| [surface.NxComposerSettings](modules/surface.NxComposerSettings/README.md) | Both composers expose the same small set of choices, without changing defaults. | neyvia |
| [surface.NxConnectionCard](modules/surface.NxConnectionCard/README.md) | A question that arrives late never takes the keyboard from a field or from another row. | neyvia |
| [surface.NxConnectionSignin](modules/surface.NxConnectionSignin/README.md) | A login belongs to the click that started it. | connections |
| [surface.NxConnections](modules/surface.NxConnections/README.md) | Every account, agent and key Neyvia works with, one row each: its name, its state in a word, and a button only when there is something to press. | connections |
| [surface.NxContextMeter](modules/surface.NxContextMeter/README.md) | What fills the context window, drawn three ways from one model (nxChatCardsModel.contextMeter): ContextArcs  the composer's 18 px ring: one arc per reported part, a gap between parts, free space as the track, a notch where the app summarise | design |
| [surface.NxContextRing](modules/surface.NxContextRing/README.md) | Where the window size came from, in plain words (compaction_policy.py and the app adapters name it). | design |
| [surface.NxCrewPanel](modules/surface.NxCrewPanel/README.md) | The helpers one chat started, beside that chat: who needs you, who is working, who waits; finished ones fold away. | neyvia-core |
| [surface.NxDangerMode](modules/surface.NxDangerMode/README.md) | Danger mode: one switch on the PC service (neyvia_danger_mode_command, payload {} reads, {enabled} sets; answers {enabled, changedAt}). | neyvia |
| [surface.NxDecompile](modules/surface.NxDecompile/README.md) | Reverse engineering: open a program, archive or database without running it and read what is inside. | neyvia |
| [surface.NxDesignTaste](modules/surface.NxDesignTaste/README.md) | Art direction in the chat, where the call sits: the pictures an agent found with neyvia.design.pictures as a strip (thumbnail, credit, licence, Use this), the directions neyvia.design.directions proposed as one card (Propose three more asks | art-direction |
| [surface.NxDesk](modules/surface.NxDesk/README.md) | Shared pieces of the desks (Unity, Roblox, Security, Reverse engineering): what one press did, what runs now, LAYA's verdict in words, saved pictures, plain facts, and handing the work to a chat. | neyvia |
| [surface.NxDeviceAccessibility](modules/surface.NxDeviceAccessibility/README.md) | Styles NxDeviceAccessibility with Neyvia's shared theme tokens. | neyvia |
| [surface.NxDictation](modules/surface.NxDictation/README.md) | The box being spoken into closed, or has nowhere to show an offer: say where the words are, unless a box now on screen offers them. | dictation |
| [surface.NxDisclosure](modules/surface.NxDisclosure/README.md) | Decorative only: the containing button or native summary owns focus and state. | neyvia |
| [surface.NxDockDrag](modules/surface.NxDockDrag/README.md) | Drag the docked chat out of the dock to float it (plan 15 T8). | neyvia |
| [surface.NxDraftTextarea](modules/surface.NxDraftTextarea/README.md) | A status update can render between the browser inserting text and React handling the input event. | neyvia |
| [surface.NxDraftTools](modules/surface.NxDraftTools/README.md) | An explicit local writing operation. | neyvia |
| [surface.NxEmulatedKeyboard](modules/surface.NxEmulatedKeyboard/README.md) | No description in the file yet; it exports EmulatedKeyboard (interface controls). | neyvia |
| [surface.NxEngineDesks](modules/surface.NxEngineDesks/README.md) | Unity and Roblox inside Game Studio: your projects on the left, and for the open one whether it works, what the last run looked like, and one button that really plays it (hidden, nothing on screen). | neyvia |
| [surface.NxErrorNotice](modules/surface.NxErrorNotice/README.md) | Span-based so an inline notice also remains valid inside existing paragraphs and form labels. | neyvia |
| [surface.NxEvolver](modules/surface.NxEvolver/README.md) | The last run started from this screen, followed until it finishes (also after a reload). | neyvia |
| [surface.NxEvolverParts](modules/surface.NxEvolverParts/README.md) | Pieces of the Evolver screen (NxEvolver.jsx). | neyvia |
| [surface.NxFileCleanup](modules/surface.NxFileCleanup/README.md) | Settings > Clean-up: the PC-wide clean-up of what finished chats leave behind (agent_cleanup.py). | sidebar |
| [surface.NxFilePane](modules/surface.NxFilePane/README.md) | pane.show {kind: "file"}: open any file under Home, the workspace or a project folder, edit it and save (refused when the file changed on disk meanwhile), and see it against the last git commit, unsaved edits included. | neyvia |
| [surface.NxFilesApp](modules/surface.NxFilesApp/README.md) | The one notice for the last delete (or change) here: what comes next takes its place. | neyvia |
| [surface.NxFolderPicker](modules/surface.NxFolderPicker/README.md) | Folder chooser for a new chat: recent chat folders, local projects, and GitHub repos. | neyvia |
| [surface.NxFolderSettings](modules/surface.NxFolderSettings/README.md) | Where a new chat works when no folder was picked: the saved choice, and a way to change it. | neyvia |
| [surface.NxGameDev](modules/surface.NxGameDev/README.md) | Game Studio (07 §8, T12): your games, your projects and the editors on the left, the open one beside them, with what state it is in and its next step first. | neyvia |
| [surface.NxGameFolder](modules/surface.NxGameFolder/README.md) | The game tools read one folder on the PC and refuse every path outside it, so the page says which one that is, opens it in Files, and takes what is dropped from there instead of a path typed by hand. | neyvia |
| [surface.NxGameInspection](modules/surface.NxGameInspection/README.md) | No description in the file yet; it exports NxGameInspection (interface controls). | game-dev |
| [surface.NxGameModPack](modules/surface.NxGameModPack/README.md) | Mod packaging (gamedev.mod_inspect / gamedev.mod_pack): list a project's files in the game workspace, pick the ones that make the mod, and write a new .zip with a hash manifest. | neyvia |
| [surface.NxGameShelf](modules/surface.NxGameShelf/README.md) | Your games, from the Idea Atlas briefs. | neyvia |
| [surface.NxGenUi](modules/surface.NxGenUi/README.md) | What the message around a block knows: its chat (for Send) and whether it is still arriving. | cards |
| [surface.NxGoalInfo](modules/surface.NxGoalInfo/README.md) | No description in the file yet; it exports NxGoalInfo (interface controls). | neyvia |
| [surface.NxGpuPage](modules/surface.NxGpuPage/README.md) | The one GPU chats share: who has it, who waits, and where the lock they take turns through lives. | neyvia |
| [surface.NxGrowingTree](modules/surface.NxGrowingTree/README.md) | The growing tree (nxTree.css): Neyvia's working animation. | neyvia |
| [surface.NxGuide](modules/surface.NxGuide/README.md) | The guide "Neyvia quick guide", full window: before Setup on a fresh install, and from More, Help and search later. | neyvia |
| [surface.NxHarnessMods](modules/surface.NxHarnessMods/README.md) | Neyvia's own tools inside another agent: what it brings, and the button that adds or removes it. | neyvia |
| [surface.NxHistoryFrames](modules/surface.NxHistoryFrames/README.md) | No description in the file yet; it exports NxHistoryFrames (interface controls). | neyvia |
| [surface.NxHomeOverview](modules/surface.NxHomeOverview/README.md) | Home's one job: who waits for you or what is running, opened with one press, or the next thing started. | neyvia |
| [surface.NxHomeWidgets](modules/surface.NxHomeWidgets/README.md) | The home dashboard under the composer (07 §R1 "3 continue cards and the Night Shift card"), as widgets the user arranges like a phone home screen: press and hold (or Arrange) to wiggle them, drag to reorder, cycle S/M/L, remove and add back | nightshift-loop |
| [surface.NxIdeaAtlas](modules/surface.NxIdeaAtlas/README.md) | Idea Atlas, beside a chat or on its own screen. | neyvia |
| [surface.NxImageStudio](modules/surface.NxImageStudio/README.md) | Image Studio (Studio suite): say what the picture should show, and change it until it is right. | image-studio |
| [surface.NxIndicators](modules/surface.NxIndicators/README.md) | The thin line along the bottom: running timers, nothing else. | neyvia-core |
| [surface.NxInterruptedStarts](modules/surface.NxInterruptedStarts/README.md) | Before the first answer there is no chat id. | neyvia |
| [surface.NxJudge](modules/surface.NxJudge/README.md) | A receipt in the conversation only when the judge found or refused something; it never controls the run. | neyvia |
| [surface.NxJudgeSettings](modules/surface.NxJudgeSettings/README.md) | In Settings > Agents: on or off, and how often it looks. | neyvia |
| [surface.NxKeyField](modules/surface.NxKeyField/README.md) | One provider key, pasted straight into Neyvia. | connections |
| [surface.NxKnownUntil](modules/surface.NxKnownUntil/README.md) | The words already known show at once while the PC is asked for newer ones. | neyvia |
| [surface.NxKomorebi](modules/surface.NxKomorebi/README.md) | Forest's canopy (plan 29 FOREST, "Komorebi": sunlight through leaves) and Morning's daylight twin of it (THEMES2: the same forest at first light, leaf shadows moving over warm paper, shadow and no light). | neyvia |
| [surface.NxLandingClips](modules/surface.NxLandingClips/README.md) | Idea 57: when a change from this chat lands (the merge desk's Accept, or a release), Neyvia records a short demo clip of it in a hidden browser and it shows here, as the landing's finish card: what landed, playable, with its poster. | neyvia |
| [surface.NxLaunchCard](modules/surface.NxLaunchCard/README.md) | The start card: the agent proposes the sessions, the person adjusts and starts them here. | neyvia |
| [surface.NxLauncher](modules/surface.NxLauncher/README.md) | The mic in the search box: Neyvia's own dictation (phonon2 over HTTP), and Ctrl+Shift+Space while the box has focus. | neyvia |
| [surface.NxLaya](modules/surface.NxLaya/README.md) | The LAYA window and the chat's LAYA card (NxChatCards, while LAYA is active): whether the small local model is running (and if not, why, in plain words, with one way to start it), what it answered instead of the big one, how fast, roughly h | neyvia |
| [surface.NxLayaDrive](modules/surface.NxLayaDrive/README.md) | Live task receipts supplied by the driver, never inferred from advisory hits. | neyvia |
| [surface.NxLayaLearned](modules/surface.NxLayaLearned/README.md) | A saved example in words: a learned press names the control, anything else reads as it was written. | neyvia |
| [surface.NxLibrarySurfaces](modules/surface.NxLibrarySurfaces/README.md) | Notebook, Lab and Library: three lists of what Neyvia has, each on the app layout. | neyvia |
| [surface.NxLicences](modules/surface.NxLicences/README.md) | The licences of everything Neyvia includes, as one text the build writes beside the page (vite.config.mjs, licences). | neyvia |
| [surface.NxLiveControl](modules/surface.NxLiveControl/README.md) | Take control of something that runs hidden on the agent desktop (live_view.py). | neyvia |
| [surface.NxLiveOffer](modules/surface.NxLiveOffer/README.md) | An agent handed the owner something to try (live_view.offer: a build it started hidden, a browser tab, an app window). | neyvia |
| [surface.NxLivePreview](modules/surface.NxLivePreview/README.md) | Live output beside a chat (pane kind "live", target = chat id): only what is happening now. | browser |
| [surface.NxLiveSurface](modules/surface.NxLiveSurface/README.md) | One live picture for everything Neyvia shows running hidden: an agent's browser tab while it works, the same tab when the owner takes it over, a game or an app window. | neyvia |
| [surface.NxLiveSwap](modules/surface.NxLiveSwap/README.md) | Live content that changes in place: a new version of a page or an image takes over only once it is ready, so an update never flashes white, blinks empty or remounts what is on screen. | neyvia-core |
| [surface.NxLiveWorkspace](modules/surface.NxLiveWorkspace/README.md) | No description in the file yet; it exports useChatScreens, NxLiveWorkspace (interface controls). | computer-use |
| [surface.NxLocalOnly](modules/surface.NxLocalOnly/README.md) | Local-only (T11) in the interface: a page on the internet is not loaded while it is on, so this screen never reaches out on its own either. | outputs |
| [surface.NxLook](modules/surface.NxLook/README.md) | The look's own settings: text size (Basics), background, typeface and following the sun (Fonts and background). | neyvia |
| [surface.NxMainChat](modules/surface.NxMainChat/README.md) | The main chat (src/grant_agent/main_chat.py): one chat that never ends. | neyvia-core |
| [surface.NxMarkedLines](modules/surface.NxMarkedLines/README.md) | A reply that carried a card (a ```neyvia-ui fence of JSON) arrived here split into report lines: the person saw `{"title": "Brief", "report": "brief", …` and `", "options": [{"label": …` tagged Claimed. | neyvia |
| [surface.NxMarks](modules/surface.NxMarks/README.md) | Paul's marks on a page (plan 41 L4, backend view_marks.py): each tap or drawn box is numbered on the page and listed here with what it is on, and his note for it. | neyvia |
| [surface.NxMathMode](modules/surface.NxMathMode/README.md) | Math mode for prompt dictation (plan 46). | neyvia |
| [surface.NxMedia](modules/surface.NxMedia/README.md) | Images in a chat: the user's pasted screenshots, images in replies, and tool screenshots. | neyvia |
| [surface.NxMediaPreview](modules/surface.NxMediaPreview/README.md) | Decode from the guarded disk stream. | neyvia |
| [surface.NxMemoryHandover](modules/surface.NxMemoryHandover/README.md) | Who said a line and when, in plain words. | memory |
| [surface.NxMemoryPanel](modules/surface.NxMemoryPanel/README.md) | A line new chats are handed as the person's own words (said_memory.py): says so, with who said it and when. | memory |
| [surface.NxMessageParts](modules/surface.NxMessageParts/README.md) | A box whose content can be wider than the message: the keyboard reaches it only then, and data-more names the sides that hide something. | neyvia |
| [surface.NxMissionTimeline](modules/surface.NxMissionTimeline/README.md) | Mission timeline (plan 29): one component for any piece of work. | neyvia |
| [surface.NxMobileBuildParts](modules/surface.NxMobileBuildParts/README.md) | One build, install or download job. | neyvia |
| [surface.NxMobileStudio](modules/surface.NxMobileStudio/README.md) | Mobile Studio (Studio suite): your app in a phone, live while it is being written; then the builds that go on a real phone, beside it. | neyvia |
| [surface.NxModelPicker](modules/surface.NxModelPicker/README.md) | Ordered, searchable model chooser with effort, grouped by provider. | neyvia |
| [surface.NxModelRouting](modules/surface.NxModelRouting/README.md) | Ask another model when stuck: off unless turned on; the chosen model keeps the task and the advice shows in the chat. | neyvia |
| [surface.NxNasProfiles](modules/surface.NxNasProfiles/README.md) | No description in the file yet; it exports NasProfiles (interface controls). | neyvia |
| [surface.NxNeedsChips](modules/surface.NxNeedsChips/README.md) | Plan 41 R4: what the agent said it needs this turn, as small chips at the top of the turn. | neyvia |
| [surface.NxNewChat](modules/surface.NxNewChat/README.md) | No description in the file yet; it exports NxNewChat (interface controls). | chat-folders |
| [surface.NxNewChatSettings](modules/surface.NxNewChatSettings/README.md) | No description in the file yet; it exports NewChatSettings, NewChatProjectSettings (interface controls). | neyvia |
| [surface.NxNeyviaMark](modules/surface.NxNeyviaMark/README.md) | The first Neyvia mark, the mountain road under the north star (src-tauri/icons/neyvia-icon.svg until 2 Oct 2026), redrawn for the North Star theme: the same mountains, road and star, now with a night sky that deepens toward the foot, a gold | neyvia |
| [surface.NxNightAdd](modules/surface.NxNightAdd/README.md) | Adding to the list for while you're away: one line and Enter with the choices already made, or a whole list at once. | neyvia |
| [surface.NxNightCards](modules/surface.NxNightCards/README.md) | Night Shift inside the normal chat (ideas 17, 18, 19, 23, 24). | nightshift-loop |
| [surface.NxNightLimits](modules/surface.NxNightLimits/README.md) | What work on its own may use: one form, one Save. | nightshift-loop |
| [surface.NxNightRecap](modules/surface.NxNightRecap/README.md) | The morning recap on the home screen (plan 33 T4): what Night Shift, its suggestions and the self-improvement loop did while you were away, per mission and task, with each task's receipts (evidence, files it edited, its last words, the chat | nightshift-loop |
| [surface.NxNightShift](modules/surface.NxNightShift/README.md) | "A list for while you're away": one line and Enter adds a task; the list says what needs you, what came out, what is being done and what is next. | nightshift |
| [surface.NxNightShiftOrg](modules/surface.NxNightShiftOrg/README.md) | Night Shift's scheduler readings, its own proposals, colleagues and recipes (ideas 17, 18, 19, 24). | neyvia |
| [surface.NxNightShiftParts](modules/surface.NxNightShiftParts/README.md) | Pieces of the list for while you're away (NxNightShift.jsx) that also show elsewhere: what proves a task is done, last night in a few lines for the widget on Home, and the limits (NxNightLimits.jsx). | nightshift |
| [surface.NxNightShiftSuggestions](modules/surface.NxNightShiftSuggestions/README.md) | The suggestions Night Shift feeds on (src/grant_agent/neyvia_suggest.py feed): the ones you gave it, the ones an agent marked safe for it to take on its own, and what it already took. | nightshift-loop |
| [surface.NxNightTask](modules/surface.NxNightTask/README.md) | One task from the list, opened: what was asked, the one thing to do about it, what came out, and its facts folded. | neyvia |
| [surface.NxNotesApp](modules/surface.NxNotesApp/README.md) | The one notice for the last delete (or change) here: what comes next takes its place. | neyvia |
| [surface.NxNotificationSettings](modules/surface.NxNotificationSettings/README.md) | What reaches you, and where. | neyvia |
| [surface.NxNotifications](modules/surface.NxNotifications/README.md) | The bell answers one question: did anything happen that I should look at? | neyvia |
| [surface.NxOnboarding](modules/surface.NxOnboarding/README.md) | First start, and Setup from Settings: two questions, each on its own screen and each skippable. | onboarding |
| [surface.NxOnboardingConnections](modules/surface.NxOnboardingConnections/README.md) | The first question of setup: Settings > Connections in its short form. | neyvia |
| [surface.NxOnboardingDownloads](modules/surface.NxOnboardingDownloads/README.md) | Extra downloads: what one press installs now, Neyvia inside the agents you already have, and packs for one kind of work. | onboarding |
| [surface.NxOnboardingPacks](modules/surface.NxOnboardingPacks/README.md) | Add-on packs in setup: each one installs on its own through onboarding_pack_install_command (the same call as neyvia.onboarding.pack), shows its progress while the copy runs, and says Installed once every file passed its checksum. | neyvia |
| [surface.NxOnboardingThisComputer](modules/surface.NxOnboardingThisComputer/README.md) | Setup's question about this computer: what runs on it, with the recommended choice already picked. | neyvia |
| [surface.NxOnboardingWelcome](modules/surface.NxOnboardingWelcome/README.md) | The download of Neyvia's own parts, for setup and the downloads page: its state, and the calls that change it. | neyvia |
| [surface.NxOptionsCard](modules/surface.NxOptionsCard/README.md) | "There may be a better way": the same answer rows as a question, without its gold edge, because nothing waits on it. | options-architecture |
| [surface.NxOrchestra](modules/surface.NxOrchestra/README.md) | A draft worth keeping: anything typed beyond the seeded blocks. | neyvia |
| [surface.NxOrchestraBlocks](modules/surface.NxOrchestraBlocks/README.md) | The blocks of the orchestration document. | neyvia |
| [surface.NxOrchestraConfirm](modules/surface.NxOrchestraConfirm/README.md) | An agent's orchestration proposal, confirmed where it was made (orchestration lives in the chat). | neyvia |
| [surface.NxOrchestraDrawer](modules/surface.NxOrchestraDrawer/README.md) | Native dialog supplies focus trapping and Escape; closing restores the parent row. | neyvia |
| [surface.NxOrchestraHeader](modules/surface.NxOrchestraHeader/README.md) | The document's head: what it is, where the mission stands, and the one next action (save, apply the edits, start, pause, stop). | neyvia |
| [surface.NxOrchestraParts](modules/surface.NxOrchestraParts/README.md) | Pieces of the orchestration document (NxOrchestra): the growing text field every block writes in, the "/" menu, the block gutter (drag, menu, insert) and the task status chip. | neyvia |
| [surface.NxOrchestraPlan](modules/surface.NxOrchestraPlan/README.md) | The plan's shared board: what workers posted, who read it, and every edit the file guard refused. | sidebar |
| [surface.NxOtherPcs](modules/surface.NxOtherPcs/README.md) | The devices list (polled faster while something moves) plus a refresh. | neyvia |
| [surface.NxOutputLink](modules/surface.NxOutputLink/README.md) | No description in the file yet; it exports outputGallery, OutputLink (interface controls). | neyvia |
| [surface.NxOutputs](modules/surface.NxOutputs/README.md) | pane.show {kind: "outputs"} (plan 15 T8): every output an agent or Paul published, of every kind, from the durable registry (artifact.list), not from whatever chat text happens to be on screen. | media-review |
| [surface.NxOverviewVerdict](modules/surface.NxOverviewVerdict/README.md) | After this long with no chat list, the headline stops saying "Checking…" as if it had just started. | neyvia |
| [surface.NxOwnerOnly](modules/surface.NxOwnerOnly/README.md) | True when somebody other than this PC's owner is signed in: they read the chats, and only the owner runs and changes things. | neyvia |
| [surface.NxPacks](modules/surface.NxPacks/README.md) | The overseer's view (overseer.py): each pack of sessions one chat started, the single thing that waits on the person, what every session used, the plans in used and left, and at the end one recap with before and after pictures. | neyvia |
| [surface.NxPage](modules/surface.NxPage/README.md) | The one way a screen is put together, so every screen reads the same: the title bar (NxStage) names it, then one tool line, then sections of rows on a single left edge. | neyvia |
| [surface.NxPageAddress](modules/surface.NxPageAddress/README.md) | { src, error } for a page or file shown by its address (nxPageAddress.js). | neyvia |
| [surface.NxPaneLoading](modules/surface.NxPaneLoading/README.md) | One loading state for every screen: a quiet sketch shaped like what is coming, and one line of words saying what. | neyvia |
| [surface.NxPaneNote](modules/surface.NxPaneNote/README.md) | A pane that has nothing to draw says why, with the target it was given. | neyvia |
| [surface.NxPaneObserver](modules/surface.NxPaneObserver/README.md) | Every pane on the stage sits in an ObservedPane. | neyvia |
| [surface.NxPanelAppTabs](modules/surface.NxPanelAppTabs/README.md) | What can stand beside this chat: its history and details, and the apps opened with it. | views-and-scenes |
| [surface.NxPanes](modules/surface.NxPanes/README.md) | Each pane's code arrives when it is first opened (or early, from nxPreloadScreens), so the first screen pays for none of them. | neyvia |
| [surface.NxPdfApp](modules/surface.NxPdfApp/README.md) | The PDF app's user side. | pdf |
| [surface.NxPdfPage](modules/surface.NxPdfPage/README.md) | One PDF page: a sized placeholder until it scrolls near view, then the canvas, a selectable text layer (pdf.js TextLayer) and our own overlays for search hits and highlights. | pdf |
| [surface.NxPdfToolbar](modules/surface.NxPdfToolbar/README.md) | The PDF app's tool line: which page, how big, and what to do with the words you selected. | neyvia |
| [surface.NxPendingCard](modules/surface.NxPendingCard/README.md) | The one thing on the screen that is raised: a question or an approval. | neyvia |
| [surface.NxPerception](modules/surface.NxPerception/README.md) | The perception view (plan 15 T18): what an agent "sees" of a window, a web page, an image or a file, as the text it actually reads (neyvia.perception.observe, notation neyvia.layer.v1), beside the original. | neyvia |
| [surface.NxPermissionPicker](modules/surface.NxPermissionPicker/README.md) | The permission row under a chat's message box: this chat's mode, plus the PC-wide Danger mode switch (on asks once more here; off is one click). | neyvia |
| [surface.NxPermissionScopes](modules/surface.NxPermissionScopes/README.md) | Minutes as the person would say them: the largest unit that fits without a rest. | neyvia |
| [surface.NxPersistentLimit](modules/surface.NxPersistentLimit/README.md) | No description in the file yet; it exports PersistentLimit, PersistentResult, PersistentClock (interface controls). | neyvia |
| [surface.NxPhone](modules/surface.NxPhone/README.md) | The phone frame. | neyvia |
| [surface.NxPhoneEntry](modules/surface.NxPhoneEntry/README.md) | No description in the file yet; it exports PhoneEntry (interface controls). | neyvia |
| [surface.NxPhoneInstall](modules/surface.NxPhoneInstall/README.md) | No description in the file yet; it exports PhoneInstall (interface controls). | neyvia |
| [surface.NxPhoneMore](modules/surface.NxPhoneMore/README.md) | The phone's fifth tab: what the other four do not have. | neyvia |
| [surface.NxPhoneOverviewNav](modules/surface.NxPhoneOverviewNav/README.md) | The shell owns this bar once. | neyvia |
| [surface.NxPlacement](modules/surface.NxPlacement/README.md) | A placeholder in the layout; the window placed there is drawn over it. | design |
| [surface.NxPlanLines](modules/surface.NxPlanLines/README.md) | What is left of each plan and what a choice costs, from one source, so every screen says it the same way. | neyvia |
| [surface.NxPlayPanel](modules/surface.NxPlayPanel/README.md) | "Play this build" in the "This chat" panel (src/grant_agent/playable_build.py). | neyvia-core |
| [surface.NxPlaySurface](modules/surface.NxPlaySurface/README.md) | The picture on the play card (NxPlayPanel.jsx) and its full view. | neyvia-core |
| [surface.NxPreviewPane](modules/surface.NxPreviewPane/README.md) | The driver's state for this pane: sessions, the shown session's frames, focus and log. | computer-use |
| [surface.NxProgramRun](modules/surface.NxProgramRun/README.md) | One expandable receipt, regardless of how many gateway calls the code made. | neyvia |
| [surface.NxProjectPreview](modules/surface.NxProjectPreview/README.md) | The page as rendered on this PC, as one picture to mark (phone over Tailscale). | browser |
| [surface.NxProjectWall](modules/surface.NxProjectWall/README.md) | The project wall travels with every new chat in a folder: Paul's sticky intent notes (so agents don't water down an ambitious ask) and the skeleton map Neyvia refreshes after each session. | neyvia |
| [surface.NxQuestionPane](modules/surface.NxQuestionPane/README.md) | No description in the file yet; it exports NxQuestionPane (interface controls). | sidebar |
| [surface.NxRain](modules/surface.NxRain/README.md) | Terminal theme, optional: Matrix rain on a Canvas-2D layer inside the ambient light (behind the chat). | neyvia |
| [surface.NxReading](modules/surface.NxReading/README.md) | One clock for every mounted reading, including panels retained after a network failure. | neyvia |
| [surface.NxRecap](modules/surface.NxRecap/README.md) | Where a chat stands, readable in seconds: one lead line, then up to four rows (Changed, Proof, Still open, Waiting on you). | neyvia |
| [surface.NxRemote](modules/surface.NxRemote/README.md) | Which side and connection a pane target names. | remote |
| [surface.NxRemoteBanner](modules/surface.NxRemoteBanner/README.md) | Remote control's shared state (GET /api/ui/remote/state), polled once a second while this PC shares a window or uses another PC, every few seconds otherwise. | neyvia |
| [surface.NxReplay](modules/surface.NxReplay/README.md) | Accelerated playback of a whole chat: everything the user and the agents did, in order, at 1-60x, with long silences squeezed (nxReplayModel). | neyvia |
| [surface.NxReplayStep](modules/surface.NxReplayStep/README.md) | Step through what an agent did (idea 58): one action at a time — commands, edits with their recorded diff, errors, questions, screen actions — each with the recorded picture that belongs to it (nxReplayStepModel: exact, labelled approximate | mission-timeline |
| [surface.NxRoutePicker](modules/surface.NxRoutePicker/README.md) | The route this person last chose for Claude Code, when the app offers one. | neyvia |
| [surface.NxRsiHistory](modules/surface.NxRsiHistory/README.md) | "What got better": the self-improvement loop's promoted changes, inside the normal chat (orchestration lives in the chat, never a separate screen). | nightshift-loop |
| [surface.NxRunBoard](modules/surface.NxRunBoard/README.md) | Who is on one chat: the agent that runs it, then every helper it started, the ones that stopped first. | neyvia-core |
| [surface.NxRunChip](modules/surface.NxRunChip/README.md) | A fixed menu is placed against the window, unless an ancestor makes itself the containing block (glass backdrop-filter on the message box when a background picture is set, a transform, containment). | neyvia |
| [surface.NxRunDeck](modules/surface.NxRunDeck/README.md) | "Who's on it" (pane "runboard", target = a chat's id): everyone working on one chat, the pictures they made, its story and what was read off the screen. | neyvia-core |
| [surface.NxRunProgress](modules/surface.NxRunProgress/README.md) | Progress points (the run board, the crew panel): every dot is something an agent really did, a step of its own plan or a report it made at that time; a working agent's current step glows at the tip. | neyvia-core |
| [surface.NxRunStrip](modules/surface.NxRunStrip/README.md) | What the chat is doing lives once, as the live line at the end of the thread (NxThread). | agents |
| [surface.NxRuntime](modules/surface.NxRuntime/README.md) | Settings > Connections (pane "runtime"): the list is NxConnections. | updates |
| [surface.NxSaveHere](modules/surface.NxSaveHere/README.md) | Keep the originating PC in the URL. | neyvia |
| [surface.NxScreenControlPolicy](modules/surface.NxScreenControlPolicy/README.md) | Owner-only project choice. | neyvia |
| [surface.NxScrollStudy](modules/surface.NxScrollStudy/README.md) | What each kind of card asks, in the order they are studied (the first seven make one idea). | neyvia |
| [surface.NxSearchCoverage](modules/surface.NxSearchCoverage/README.md) | The line above the results: whether every message was searched, and inside it the two ways to search more exactly. | neyvia |
| [surface.NxSearchJump](modules/surface.NxSearchJump/README.md) | Keep the focus request independent of live updates. | neyvia |
| [surface.NxSecurity](modules/surface.NxSecurity/README.md) | Security: your scanned folders on the left; for the open one whether it is safe, then each known problem. | neyvia |
| [surface.NxServiceImg](modules/surface.NxServiceImg/README.md) | The src to show for an image the PC service guards. | neyvia |
| [surface.NxSessionsPane](modules/surface.NxSessionsPane/README.md) | Watch together. | agents |
| [surface.NxSettings](modules/surface.NxSettings/README.md) | Settings: everything a person sets up once. | neyvia |
| [surface.NxSettingsAgents](modules/surface.NxSettingsAgents/README.md) | Agents: where they work, how much they do and show, who checks them, what they are told. | system-prompts |
| [surface.NxSettingsBasics](modules/surface.NxSettingsBasics/README.md) | Basics: what most people change, each with its control in the open: the theme, what a new chat opens with and where, and a row to notifications. | neyvia |
| [surface.NxSettingsFind](modules/surface.NxSettingsFind/README.md) | The one search field of Settings: type what you want to change, press Enter, land on the control. | neyvia |
| [surface.NxSettingsHelp](modules/surface.NxSettingsHelp/README.md) | Updates and help: which version runs, the ways to learn it, and who made what. | neyvia |
| [surface.NxSettingsInline](modules/surface.NxSettingsInline/README.md) | Settings that also live where they are used. | neyvia |
| [surface.NxSettingsKit](modules/surface.NxSettingsKit/README.md) | How a setting is drawn, once: its name says what it changes, one short line when the name is not enough, and the control at the end of the row. | neyvia |
| [surface.NxSettingsNavigation](modules/surface.NxSettingsNavigation/README.md) | The pages of Settings, each named for what is inside. | neyvia |
| [surface.NxSettingsParts](modules/surface.NxSettingsParts/README.md) | Settings that talk to the canonical record (T11) or the browser's site policy: what agents do unasked, keeping everything on this PC, and the websites they may open. | neyvia |
| [surface.NxSettingsPrivacy](modules/surface.NxSettingsPrivacy/README.md) | Privacy: what leaves this PC, and what agents may do on their own. | neyvia |
| [surface.NxSettingsTidying](modules/surface.NxSettingsTidying/README.md) | What the last tidy archived (by hand or automatically), so it can be put back later. | neyvia |
| [surface.NxShell](modules/surface.NxShell/README.md) | No description in the file yet; it exports NxShell (interface controls). | design |
| [surface.NxShellParts](modules/surface.NxShellParts/README.md) | The name in the bar. | neyvia |
| [surface.NxSideLine](modules/surface.NxSideLine/README.md) | Engine side / user side (plan 41 L4, backend view_sides.py): every Browser and Preview pane says in one plain line what it shows and who drives it. | neyvia |
| [surface.NxSidebar](modules/surface.NxSidebar/README.md) | More: what has no other place. | agents |
| [surface.NxSidebarLanes](modules/surface.NxSidebarLanes/README.md) | Pinned, Needs you, Working, Done, Projects: each chat once, under the first heading that fits it. | neyvia |
| [surface.NxSidebarParts](modules/surface.NxSidebarParts/README.md) | The chat list. | neyvia-core |
| [surface.NxSidebarRail](modules/surface.NxSidebarRail/README.md) | The collapsed sidebar: the same five places under the same names, then the chats that matter now (needs you, pinned, recent) and the projects. | neyvia |
| [surface.NxSidebarSort](modules/surface.NxSidebarSort/README.md) | Sort No folder chats into folders by subject (plan 15 T7). | neyvia |
| [surface.NxSignIn](modules/surface.NxSignIn/README.md) | Only the app's own sign-in pages are shown as links. | neyvia |
| [surface.NxSlashMenu](modules/surface.NxSlashMenu/README.md) | The list that opens above the composer when a message starts with "/". | neyvia |
| [surface.NxSlashPicker](modules/surface.NxSlashPicker/README.md) | The row a slash picker opens above a chat box: "/theme", "/model", "/font", "/access"… (nxSlashPickers.jsx lists them). | neyvia |
| [surface.NxSourceUpdate](modules/surface.NxSourceUpdate/README.md) | No description in the file yet; it exports SourceUpdate (interface controls). | neyvia |
| [surface.NxStage](modules/surface.NxStage/README.md) | The stage: an app or a pane fills the main area while the conversation docks beside it (NxShell owns the dock). | views-and-scenes |
| [surface.NxStageMenu](modules/surface.NxStageMenu/README.md) | The one menu of an app's title bar: where the app sits, the chat beside it, and comments. | neyvia |
| [surface.NxStillHolds](modules/surface.NxStillHolds/README.md) | What still holds (grant_agent/prove/promises.py): claims earlier turns proved, each with the line of code it rests on. | neyvia |
| [surface.NxStory](modules/surface.NxStory/README.md) | What waits on the person: the recap's waiting rows, else the account's open questions. | neyvia |
| [surface.NxStorySummary](modules/surface.NxStorySummary/README.md) | The recap (lead + changed / proof / still open / waiting on you) when the model wrote one; older saved summaries still read as their paragraph. | proofs |
| [surface.NxStoryVideo](modules/surface.NxStoryVideo/README.md) | No description in the file yet; it exports StoryVideo (interface controls). | neyvia |
| [surface.NxStreamingMarkdown](modules/surface.NxStreamingMarkdown/README.md) | A single frame clock per reply. | neyvia |
| [surface.NxSubAgents](modules/surface.NxSubAgents/README.md) | Sub-agents inside the chat that started them (orchestration lives in the chat): one row per agent with its name, what it is doing and for how long. | harness-mods |
| [surface.NxSuggestion](modules/surface.NxSuggestion/README.md) | A follow-up task an agent proposed with neyvia.suggest, shown as a card where the call sits in the chat. | suggest |
| [surface.NxSwitchedOn](modules/surface.NxSwitchedOn/README.md) | One thing that stays on: its name, what it does for you, how it stands, and the button that stops it. | manage |
| [surface.NxSystemPromptPicker](modules/surface.NxSystemPromptPicker/README.md) | The system prompt Neyvia chats use, one click from the message box (the "Prompt" chip under it) and in Settings. | system-prompts |
| [surface.NxSystemPromptPreview](modules/surface.NxSystemPromptPreview/README.md) | No description in the file yet; it exports SystemPromptPreview (interface controls). | neyvia |
| [surface.NxTalkMode](modules/surface.NxTalkMode/README.md) | Talk mode: press Talk once, then just talk. | neyvia |
| [surface.NxTaskFeedback](modules/surface.NxTaskFeedback/README.md) | Words not saved yet, by run: the thread goes away when another chat is opened, and they must not go with it. | neyvia |
| [surface.NxTeamCard](modules/surface.NxTeamCard/README.md) | A live team inside the chat that started it (neyvia.team.start): who plays which role on which model, the newest captures, open notes bound to a frame, the director's latest call, and one box to tell the team something. | team |
| [surface.NxTeamPane](modules/surface.NxTeamPane/README.md) | The Team pane beside the chat (pane kind "team", target "teamId / artifactId / file"): the newest artifact's frames playing as a loop, large, with the notes bound to them. | neyvia |
| [surface.NxTerminalPane](modules/surface.NxTerminalPane/README.md) | pane.show {kind: "terminal"}: a real shell on this PC (ConPTY through the backend), in the chat's folder or the folder named by the target. | neyvia |
| [surface.NxThemeAmbient](modules/surface.NxThemeAmbient/README.md) | The ambient layers of the themes that are not Forest or Morning (those are NxKomorebi, Terminal's rain is NxRain), plan 29 THEMES2. | neyvia |
| [surface.NxThemePicker](modules/surface.NxThemePicker/README.md) | Settings > Look > Theme: one card per registry theme, each a tiny drawing of itself (page, sidebar, a card and an action in that theme's own colours) so a person picks by sight. | neyvia |
| [surface.NxThread](modules/surface.NxThread/README.md) | The sidebar, Home and the question pane show the same card; they take it from here. | agents |
| [surface.NxThreadMoreActivity](modules/surface.NxThreadMoreActivity/README.md) | The native transcript's recorded overflow, loaded only when opened or cited. | neyvia |
| [surface.NxThreadReasoning](modules/surface.NxThreadReasoning/README.md) | Keep the clock local: ticking one running step never renders the thread. | neyvia-core |
| [surface.NxTidy](modules/surface.NxTidy/README.md) | "Seasons" (07 §4): a tidy chip that appears once stale chats pile up, and the cleanup rules behind it. | neyvia |
| [surface.NxTimers](modules/surface.NxTimers/README.md) | Every start, stop and new estimate arrives as a timer.changed event, and elapsed time is counted here. | neyvia |
| [surface.NxToasts](modules/surface.NxToasts/README.md) | Choice notifications come only from the attention feed. | neyvia |
| [surface.NxTodayCard](modules/surface.NxTodayCard/README.md) | "Files changed today" (idea 59), inside Activity: what each chat changed today, with a scoped Undo for one change and for a chat's last ten minutes. | mission-timeline |
| [surface.NxTogether](modules/surface.NxTogether/README.md) | "Several agents, one goal": say it in one sentence, read who does what, start it, and watch. | neyvia |
| [surface.NxTogetherRun](modules/surface.NxTogetherRun/README.md) | One team, opened: what was asked, the one thing to do now, who does what, what was checked. | neyvia |
| [surface.NxToolCorrections](modules/surface.NxToolCorrections/README.md) | No description in the file yet; it exports ToolCorrectionsCard (interface controls). | tools-depth |
| [surface.NxToolFriction](modules/surface.NxToolFriction/README.md) | How tools feel: what agents said about the tools at the end of their turns (tool_feelings.py), next to what Neyvia measured about the same calls. | neyvia |
| [surface.NxToolScreens](modules/surface.NxToolScreens/README.md) | Tool screens in the new shell (plan 15 T8 "port every remaining tool feature"). | neyvia |
| [surface.NxTour](modules/surface.NxTour/README.md) | The tour: a short "video" made of Neyvia's real screens. | neyvia |
| [surface.NxTourFeatureScenes](modules/surface.NxTourFeatureScenes/README.md) | No description in the file yet; it exports LookScene, WatchingScene, FactoryScene, ConnectorsScene (interface controls). | neyvia |
| [surface.NxTourOrchestration](modules/surface.NxTourOrchestration/README.md) | No description in the file yet; it exports TourOrchestration (interface controls). | neyvia |
| [surface.NxTourScenes](modules/surface.NxTourScenes/README.md) | The tour's scenes: Neyvia's own components (sidebar rows, chat thread, composer, checklist, launcher, missions, workspace, PDF, dictation, phone frame, Night Shift, routines, What got better, memory, What's running, other PCs) fed with exam | neyvia |
| [surface.NxTrustedFolders](modules/surface.NxTrustedFolders/README.md) | The folders the owner trusts once (neyvia_trusted_folders_command: {} reads, {action: "add" / "remove", path} changes; only the owner in the app may change it). | neyvia |
| [surface.NxTurnSummary](modules/surface.NxTurnSummary/README.md) | Where a turn's tokens went: cache reads, fresh input (cache writes included), output, and the cost when the app reported one. | neyvia |
| [surface.NxUndoPane](modules/surface.NxUndoPane/README.md) | Scoped undo (idea 59). | mission-timeline |
| [surface.NxUpdate](modules/surface.NxUpdate/README.md) | The version that runs: changes made on this PC and a whole version to try first (only with the source here), and new releases. | neyvia |
| [surface.NxUpdateLanded](modules/surface.NxUpdateLanded/README.md) | Apply update switches the interface without a restart; windows that are already open keep the one they loaded. | neyvia |
| [surface.NxUsage](modules/surface.NxUsage/README.md) | The last reading stays on screen while the next one is on its way, so nothing jumps when the range changes. | neyvia |
| [surface.NxUsageGo](modules/surface.NxUsageGo/README.md) | OpenCode Go has no "how full" answer of its own: what is spent is added up from OpenCode's records on this PC, and the limits are the ones its site documents for the plan the person says they have. | neyvia |
| [surface.NxVoice](modules/surface.NxVoice/README.md) | Voice control (plan 15 T3): hold Ctrl+Alt+Space (or press the Voice button in the strip), say a command, release. | neyvia |
| [surface.NxVoiceSettings](modules/surface.NxVoiceSettings/README.md) | Talking instead of typing: the keys to hold, and what turns the speech into words. | neyvia |
| [surface.NxWhoWorks](modules/surface.NxWhoWorks/README.md) | Chats that started others, each with its helpers under it, then who wrote to whom. | neyvia |
| [surface.NxWithoutAsking](modules/surface.NxWithoutAsking/README.md) | Settings > Privacy (wave 42, lead's ask): what Neyvia now does without asking, learned from the person's own answers. | neyvia |
| [surface.NxWork](modules/surface.NxWork/README.md) | "Work on its own": the one screen work is handed over from. | neyvia |
| [surface.NxWorkAsk](modules/surface.NxWorkAsk/README.md) | The pieces both tabs of "Work on its own" share: the box work is handed over in, the ring that says how far something is, the one card that asks for an answer, and the row of words a state is told in. | neyvia |
| [surface.NxWorkParts](modules/surface.NxWorkParts/README.md) | What a chat's steps say about its work: when it will finish, what it waits for, the helpers it started; and the one GPU chats share. | neyvia |
| [surface.NxWorkRoutes](modules/surface.NxWorkRoutes/README.md) | Who plans, who builds and who checks a goal several agents work on. | neyvia |
| [surface.NxWorkStatus](modules/surface.NxWorkStatus/README.md) | `quiet`: a chat at rest says nothing; only news (working, waiting, stopped, an error) takes the space. | sidebar |
| [surface.NxWorkerHandin](modules/surface.NxWorkerHandin/README.md) | A saved report is distinct from a current run and from its lead's acceptance. | sidebar |
| [surface.NxWorkflow](modules/surface.NxWorkflow/README.md) | Workflows (plan 33 T8), in the normal chat above the composer: Paul describes a multi-step job in plain words with the Workflow switch on; Neyvia drafts it (steps = tools, manual procedures, agent turns, a check per step) and the draft show | neyvia-core |
| [surface.NxWorkspaceActions](modules/surface.NxWorkspaceActions/README.md) | Commit, push and pull request all follow one path: fill in (if needed), confirm what will happen, run it on the PC with `confirm: true`, then show the real output and re-read the workspace. | neyvia |
| [surface.NxWorkspaceBits](modules/surface.NxWorkspaceBits/README.md) | M / A / D / R / U in a small tinted tile; a file Git does not know yet says New. | neyvia |
| [surface.NxWorkspaceDiff](modules/surface.NxWorkspaceDiff/README.md) | One file's unified diff inside the panel, with a way back and previous/next file. | neyvia |
| [surface.NxWorkspacePanel](modules/surface.NxWorkspacePanel/README.md) | No description in the file yet; it exports RepoSection, PullRequestSection, ChangesSection, NxWorkspacePanel (interface controls). | neyvia |
| [surface.ProviderMark](modules/surface.ProviderMark/README.md) | Sources and licences for every path live in providerMarksData.js (header) and PROVIDER_MARKS_SOURCES.md. | neyvia |
| [surface.agentview.NxAgentCardPreview](modules/surface.agentview.NxAgentCardPreview/README.md) | Browser tiles follow the owned tab without changing its viewport or input authority. | neyvia |
| [surface.agentview.NxAgentView](modules/surface.agentview.NxAgentView/README.md) | One run's live frames, steps and state, polled only while the view can be seen. | neyvia |
| [surface.agentview.nxAgentView](modules/surface.agentview.NxAgentView/README.md) | Agent view (watch and steer agents). | neyvia |
| [surface.agentview.nxAgentViewApi](modules/surface.agentview.nxAgentViewApi/README.md) | The agent view's user side (src/grant_agent/neyvia_agentview.py): GET  /api/ui/agentview/runs                                   every run with its surfaces and latest steps GET  /api/ui/agentview/frame?run=&surface=&since=&fps=&after=  chan | neyvia |
| [surface.agentview.nxAgentViewExample](modules/surface.agentview.nxAgentViewExample/README.md) | Example runs for the tour's "Watch an agent work" chapter. | neyvia |
| [surface.agentview.nxAgentViewModel](modules/surface.agentview.nxAgentViewModel/README.md) | Agent view (watch and steer agents): pure rules the surfaces render. | agent-view |
| [surface.build-provider-marks-preview](modules/surface.build-provider-marks-preview/README.md) | Builds provider-marks-preview.html: every registry mark at 12/16/20/28/48px on dark and light, in colour and mono, with the SVGs inlined. | neyvia |
| [surface.chatCancellation](modules/surface.chatCancellation/README.md) | No description in the file yet; it exports isChatCancellationResult, cancelledChatTurnPatch (interface state and behavior). | agents |
| [surface.details.details.manifest](modules/surface.details.details.manifest/README.md) | Data in the neyvia.details.v1 format. | neyvia |
| [surface.details.kit.demo](modules/surface.details.kit.demo/README.md) | No description in the file yet (a surface file); see the neyvia manual. | neyvia |
| [surface.details.kit.details](modules/surface.details.kit.details/README.md) | Neyvia details for generated apps (details.js). | neyvia |
| [surface.details.kit.model](modules/surface.details.kit.model/README.md) | In Neyvia this re-exports the shared logic; a generated app gets the real file copied here as details/model.js (details.manifest.json). | neyvia |
| [surface.details.nxDetails](modules/surface.details.nxDetails/README.md) | Neyvia details library (nxDetails.jsx). | neyvia |
| [surface.details.nxDetailsModel](modules/surface.details.nxDetailsModel/README.md) | Pure logic behind the small details (nxDetails.jsx). | neyvia |
| [surface.guide.neyvia-slowly](modules/surface.guide.neyvia-slowly/README.md) | Neyvia · Quick guide | neyvia |
| [surface.harnesses](modules/surface.harnesses/README.md) | Harnesses: the box a task is written in, and the runs. | neyvia |
| [surface.imagePlaygroundContracts](modules/surface.imagePlaygroundContracts/README.md) | Manual claims are enforced at the model boundary on every UI action. | image-studio |
| [surface.imagePlaygroundEdits](modules/surface.imagePlaygroundEdits/README.md) | Image Studio revisions: per-layer adjustments, the edit snapshots undo/redo walks, and the one compositor the canvas export and the provider snapshot share, so what is exported is what the canvas shows. | neyvia |
| [surface.imagePlaygroundState](modules/surface.imagePlaygroundState/README.md) | No description in the file yet; it exports IMAGE_PLAYGROUND_STORAGE_KEY, CANVAS_SIZE_PRESETS, IMAGE_PROMPT_PRESETS, IMAGE_TOOL_DEFINITIONS (interface state and behavior). | image-studio |
| [surface.imageProviderAdapters](modules/surface.imageProviderAdapters/README.md) | No description in the file yet; it exports QUEUE_TIMELINE_STAGES, IMAGE_PROVIDER_ADAPTERS, buildIssueThreadRef, snapshotOverlayAnnotations (interface state and behavior). | image-studio |
| [surface.lab.lab](modules/surface.lab.lab/README.md) | Design lab frame (dev only). | neyvia |
| [surface.lab.main](modules/surface.lab.main/README.md) | Design lab (dev only: http://127.0.0.1:<vite port>/design-lab.html). | neyvia |
| [surface.lab.specimens.agent-run-card](modules/surface.lab.specimens.agent-run-card/README.md) | Styles agent-run-card with Neyvia's shared theme tokens. | neyvia |
| [surface.lab.specimens.details](modules/surface.lab.specimens.details/README.md) | Layout for the details specimens only (the details themselves live in details/nxDetails.css). | neyvia |
| [surface.lab.specimens.details-actions](modules/surface.lab.specimens.details-actions/README.md) | Details: actions (plan 17 A2). | neyvia |
| [surface.lab.specimens.details-numbers](modules/surface.lab.specimens.details-numbers/README.md) | Details: numbers and progress (plan 17 A2). | neyvia |
| [surface.lab.specimens.details-states](modules/surface.lab.specimens.details-states/README.md) | Details: states (plan 17 A2). | neyvia |
| [surface.lab.specimens.disclosures](modules/surface.lab.specimens.disclosures/README.md) | No description in the file yet; it exports title (interface controls). | neyvia |
| [surface.lab.specimens.errors](modules/surface.lab.specimens.errors/README.md) | No description in the file yet; it exports title (interface controls). | neyvia |
| [surface.lab.specimens.nov20](modules/surface.lab.specimens.nov20/README.md) | 20 Nov pieces in the design lab, drawn from real backend output (nov20-fixture.json is what morning_brief.build, gemini_google.card_overlay and model_toolbelt.picker_lines returned on disposable state; regenerate it the same way). | neyvia |
| [surface.lab.specimens.nov20-fixture](modules/surface.lab.specimens.nov20-fixture/README.md) | No description in the file yet (a surface file); see the neyvia manual. | neyvia |
| [surface.lab.specimens.page-kit](modules/surface.lab.specimens.page-kit/README.md) | No description in the file yet; it exports title (interface controls). | neyvia |
| [surface.lab.specimens.primitives](modules/surface.lab.specimens.primitives/README.md) | The shared primitives in every state the shell uses, as a reference sheet. | neyvia |
| [surface.lab.specimens.recap](modules/surface.lab.specimens.recap/README.md) | 3 Dec: the recap beside a chat and the context every question carries, drawn by the real components from real backend output (recap-fixture.json is what report_cards.build, question_context.question_card and connected_story_summary.validate | neyvia |
| [surface.lab.specimens.recap-fixture](modules/surface.lab.specimens.recap-fixture/README.md) | No description in the file yet (a surface file); see the neyvia manual. | neyvia |
| [surface.missionControlModel](modules/surface.missionControlModel/README.md) | No description in the file yet; it exports parseWorkspaceSyncConflictBatchResolutions, parseWorkspaceSyncStatus, deriveProjectProgressHistory, deriveWorkspaceHealth (interface state and behavior). | neyvia-reference |
| [surface.missionHelpers](modules/surface.missionHelpers/README.md) | No description in the file yet; it exports titleizeToken, runtimeLabel, missionStatusTone, formatDurationCompact (interface state and behavior). | proofs |
| [surface.missionReviewContracts](modules/surface.missionReviewContracts/README.md) | Projection integrity only: event cards and default example paths are not receipts that an external browser, runtime or supervisor actually ran. | neyvia-reference |
| [surface.modelNames](modules/surface.modelNames/README.md) | Shared by Web and Private. | neyvia |
| [surface.neyviaAppFactoryModel](modules/surface.neyviaAppFactoryModel/README.md) | No description in the file yet; it exports APP_FACTORY_COMMANDS, APP_FACTORY_STAGE_ORDER, appFactoryProgress, appFactoryJobTone (interface state and behavior). | neyvia |
| [surface.neyviaAppFactoryStudio](modules/surface.neyviaAppFactoryStudio/README.md) | App Factory (NeyviaAppFactory + NeyviaAppFactoryCanvas) and App preview: the app being made, in a frame that fits where it will run, with the build under it while it is being made. | neyvia |
| [surface.neyviaApplicationContract](modules/surface.neyviaApplicationContract/README.md) | Neyvia application contract. | neyvia |
| [surface.neyviaAttentionFixtures](modules/surface.neyviaAttentionFixtures/README.md) | Development-only review data for the task observer. | neyvia |
| [surface.neyviaAttentionInbox](modules/surface.neyviaAttentionInbox/README.md) | Neyvia attention inbox. | neyvia |
| [surface.neyviaBackendFetch](modules/surface.neyviaBackendFetch/README.md) | Browser transport for the product panels that call /api/backend directly. | neyvia |
| [surface.neyviaBoot](modules/surface.neyviaBoot/README.md) | The startup splash in index.html covers every loading step (bundle, auth, workspace snapshot, shell chunk, conversation list) as one screen, so the workspace never appears half-empty. | neyvia |
| [surface.neyviaBridge](modules/surface.neyviaBridge/README.md) | No description in the file yet; it exports getTurnDiff, getFullThreadDiff, replayEvents, buildLiveReviewWorkbench (interface state and behavior). | neyvia |
| [surface.neyviaCapabilityContracts](modules/surface.neyviaCapabilityContracts/README.md) | No description in the file yet; it exports checkCapabilityAction (interface state and behavior). | neyvia |
| [surface.neyviaCapabilityEvolutionModel](modules/surface.neyviaCapabilityEvolutionModel/README.md) | No description in the file yet; it exports CAPABILITY_EVOLUTION_COMMANDS, COUNTERFACTUAL_FORGE_SCHEMA, SEALED_SKILL_CANDIDATE_SCHEMA, COUNTERFACTUAL_CASE_LIMIT (interface state and behavior). | neyvia |
| [surface.neyviaChatContracts](modules/surface.neyviaChatContracts/README.md) | Semantic checks run before chat state or recorded tool evidence reaches its consumers. | agents |
| [surface.neyviaChatRecovery](modules/surface.neyviaChatRecovery/README.md) | Settle chat turns whose response was running when this window was not. | agents |
| [surface.neyviaChatStream](modules/surface.neyviaChatStream/README.md) | Normalize only provider-authored public summaries and recorded tool events. | agents |
| [surface.neyviaDevicePreview](modules/surface.NeyviaDevicePreview/README.md) | A phone with the app's web version inside (iOS Studio). | neyvia |
| [surface.neyviaDictation](modules/surface.neyviaDictation/README.md) | No description in the file yet; it exports DICTATION_ERRORS, createDictation (interface state and behavior). | neyvia |
| [surface.neyviaDomainExperiences](modules/surface.neyviaDomainExperiences/README.md) | No description in the file yet; it exports NEYVIA_DOMAIN_EXPERIENCES, domainExperienceById, domainStarterPrompt (interface state and behavior). | neyvia |
| [surface.neyviaEcosystemActionModel](modules/surface.neyviaEcosystemActionModel/README.md) | No description in the file yet; it exports buildPresentationCapturePayload, buildBenchmarkResultPayload, canSubmitBenchmarkResult, canConcludeExperiment (interface state and behavior). | neyvia |
| [surface.neyviaEcosystemFabricModel](modules/surface.neyviaEcosystemFabricModel/README.md) | No description in the file yet; it exports COMMUNICATION_ROUTES, COMMUNICATION_STATES, PRESENTATION_PROFILES, normalizeCommunicationFabric (interface state and behavior). | neyvia |
| [surface.neyviaEmbeddedWorkspace](modules/surface.neyviaEmbeddedWorkspace/README.md) | Neyvia embedded workspace contract. | neyvia |
| [surface.neyviaFonts](modules/surface.neyviaFonts/README.md) | Neyvia typefaces. | neyvia |
| [surface.neyviaFrontendContracts](modules/surface.neyviaFrontendContracts/README.md) | Executable feature-manual claims. | agents |
| [surface.neyviaHarnessBatchModel](modules/surface.neyviaHarnessBatchModel/README.md) | No description in the file yet; it exports parseBatchPrompts (interface state and behavior). | neyvia |
| [surface.neyviaJbheavenWorkshop](modules/surface.NeyviaJbheavenWorkshop/README.md) | JBHEAVEN: the steps you can press, the letters of an alphabet, and the text that comes out. | neyvia |
| [surface.neyviaLiveMessages](modules/surface.neyviaLiveMessages/README.md) | Messages that were pending in this browser session. | proofs |
| [surface.neyviaMissionProjection](modules/surface.neyviaMissionProjection/README.md) | Neyvia shared mission projection. | mission-plan |
| [surface.neyviaModeStarters](modules/surface.neyviaModeStarters/README.md) | No description in the file yet; it exports NEYVIA_CHAT_STARTERS, NEYVIA_ORCHESTRATION_STARTERS, NEYVIA_DEFAULT_ORCHESTRATION_ROLES, normalizeNeyviaOrchestrationRoleIds (interface state and behavior). | neyvia |
| [surface.neyviaMotion](modules/surface.neyviaMotion/README.md) | Neyvia motion preference wiring. | settings |
| [surface.neyviaNativeStudios](modules/surface.NeyviaNativeStudios/README.md) | The five small studios (NeyviaNativeStudios.jsx): only what the app layout and the desk parts do not have. | neyvia |
| [surface.neyviaOfficeSuiteModel](modules/surface.neyviaOfficeSuiteModel/README.md) | Pure helpers for the Craft office / Pandoc operator workspace. | neyvia |
| [surface.neyviaPcHost](modules/surface.neyviaPcHost/README.md) | Computer use acts on the PC. | neyvia |
| [surface.neyviaPersonalMeshModel](modules/surface.neyviaPersonalMeshModel/README.md) | No description in the file yet; it exports MESH_UNAVAILABLE, asList, routeTone, settledValue (interface state and behavior). | neyvia |
| [surface.neyviaPresentationContracts](modules/surface.neyviaPresentationContracts/README.md) | Semantic checks at the presentation boundary, independent of source layout. | neyvia |
| [surface.neyviaProductMode](modules/surface.neyviaProductMode/README.md) | Neyvia Phase B — Chat  /  Orchestration product mode helpers. | neyvia |
| [surface.neyviaReconnect](modules/surface.neyviaReconnect/README.md) | The window must never be blank. | neyvia |
| [surface.neyviaRecovery](modules/surface.neyviaRecovery/README.md) | It wears the person's theme (.nx with data-nx-theme); .nx lays its root out as a row, so this one says grid again. | neyvia |
| [surface.neyviaRunActivity](modules/surface.neyviaRunActivity/README.md) | No description in the file yet; it exports safeReceiptHref, runDurationLabel, visibleRunActivityEvents, presentRunActivity (interface state and behavior). | agents |
| [surface.neyviaRuntimeInvocation](modules/surface.neyviaRuntimeInvocation/README.md) | Neyvia external runtime invocation contract. | neyvia |
| [surface.neyviaRuntimeStore](modules/surface.neyviaRuntimeStore/README.md) | Shared Neyvia runtime invocation store. | neyvia |
| [surface.neyviaSchemaArguments](modules/surface.neyviaSchemaArguments/README.md) | No description in the file yet; it exports asSchemaRecord, schemaArgumentProperties, schemaRequiredArguments, buildSchemaArguments (interface state and behavior). | neyvia |
| [surface.neyviaShellPreferences](modules/surface.neyviaShellPreferences/README.md) | Neyvia shell preferences — durable local UI state. | settings |
| [surface.neyviaSignIn](modules/surface.NeyviaSignIn/README.md) | Sign-in page: the same head, column and rows as setup (nxOnboarding.css), in the theme saved on this device. | neyvia |
| [surface.neyviaSourceStore](modules/surface.neyviaSourceStore/README.md) | Apps and mods (NeyviaSourceMarketplace.jsx). | neyvia |
| [surface.neyviaSourceStoreModel](modules/surface.neyviaSourceStoreModel/README.md) | Plain-words presentation of source apps and mods (the Apps and mods screen). | modules |
| [surface.neyviaStorage](modules/surface.neyviaStorage/README.md) | Keep synchronous React initializers while storing large values outside the small localStorage quota. | neyvia |
| [surface.neyviaSubagents](modules/surface.neyviaSubagents/README.md) | Overview of running subagents. | neyvia |
| [surface.neyviaSunMarkData](modules/surface.neyviaSunMarkData/README.md) | Generated by scripts/brand/neyvia_sun_mark.py. | neyvia |
| [surface.neyviaTasteReview](modules/surface.NeyviaTasteReview/README.md) | Styles neyviaTasteReview with Neyvia's shared theme tokens. | neyvia |
| [surface.neyviaToolAvailability](modules/surface.neyviaToolAvailability/README.md) | Live managed-suite readiness for Neyvia Chat/Library tiles. | neyvia |
| [surface.neyviaToolCallPresentation](modules/surface.neyviaToolCallPresentation/README.md) | Turn a recorded tool call into what a person wants to see. | agents |
| [surface.neyviaToolVisuals](modules/surface.neyviaToolVisuals/README.md) | Neyvia per-tool visual registry. | agents |
| [surface.neyviaToolVisualsInventory](modules/surface.neyviaToolVisualsInventory/README.md) | Inventory-driven tool visuals — backend IDs from docs/NEYVIA_TOOL_ICON_ANIMATION_COVERAGE.md. | neyvia |
| [surface.neyviaWelcome](modules/surface.NeyviaWelcome/README.md) | The public page: setup's column and rows (nxOnboarding.css, neyviaSignIn.css), from the same tokens and themes. | neyvia |
| [surface.neyviaWorkflows](modules/surface.neyviaWorkflows/README.md) | Workflows — the third permanent thing in the sidebar. | neyvia |
| [surface.nxAccess](modules/surface.nxAccess/README.md) | Release QA M16: the one inline choice a Read only chat offers before (or after) a request that must save files, and the note under an agent message that says a file is shown when none arrived. | neyvia |
| [surface.nxAccessModel](modules/surface.nxAccessModel/README.md) | Release QA M16: a chat that runs Read only cannot save anything, and an agent can still say it showed a file. | neyvia-core |
| [surface.nxAccounts](modules/surface.NxAccounts/README.md) | Settings > Account: what the row kit does not have, the password field and its strength. | neyvia |
| [surface.nxAccountsModel](modules/surface.nxAccountsModel/README.md) | Accounts: pure helpers shared by the sign-in page and the Accounts screen. | neyvia |
| [surface.nxActivity](modules/surface.nxActivity/README.md) | Activity: a search line, the list by day, and the chosen chat's steps beside it. | neyvia |
| [surface.nxActivityModel](modules/surface.nxActivityModel/README.md) | What Activity lists: who needs you, what is working, what ended since you last looked, then day by day. | agents |
| [surface.nxAgentAction](modules/surface.NxAgentAction/README.md) | Reply to a chat, or stop it, over the screen it was asked on (NxAgentAction.jsx). | neyvia |
| [surface.nxAgentPlan](modules/surface.NxAgentPlan/README.md) | Styles nxAgentPlan with Neyvia's shared theme tokens. | neyvia |
| [surface.nxAgentRow](modules/surface.NxAgentRow/README.md) | A chat in a list (NxAgentRow on NxPage's Row). | neyvia |
| [surface.nxAgentsApi](modules/surface.nxAgentsApi/README.md) | The user side of the Conductor (plan 15 T9) and Autopilot (T17). | workflows |
| [surface.nxAgentsOverviewApi](modules/surface.nxAgentsOverviewApi/README.md) | No description in the file yet; it exports useAgentsOverview, stopOverviewAgent (interface state and behavior). | agents |
| [surface.nxAgentsOverviewModel](modules/surface.nxAgentsOverviewModel/README.md) | Plain names for where a row comes from (15 Oct: "Conductor" and "Missions" named the engine, not what it does for you). | agents |
| [surface.nxAmplify](modules/surface.nxAmplify/README.md) | Rewritten-prompt card under the composer (NxAmplifyCard.jsx, plan 20 C14). | neyvia |
| [surface.nxAmplifyModel](modules/surface.nxAmplifyModel/README.md) | Rough prompt in, good prompt out (plan 20 C14): the rules behind the card under the composer. | neyvia |
| [surface.nxAnnounce](modules/surface.nxAnnounce/README.md) | One place that speaks to screen readers. | neyvia |
| [surface.nxAnswerReceiptsModel](modules/surface.nxAnswerReceiptsModel/README.md) | Adapter request counters can start over on the next turn. | neyvia |
| [surface.nxAnsweredRequest](modules/surface.NxAnsweredRequest/README.md) | Styles nxAnsweredRequest with Neyvia's shared theme tokens. | neyvia |
| [surface.nxApi](modules/surface.nxApi/README.md) | One call path for the desktop app (Tauri IPC into the Python bridge) and the browser/phone (authenticated HTTP to the PC service). | neyvia |
| [surface.nxAppFrame](modules/surface.NxAppFrame/README.md) | The inside of every app (NxAppFrame.jsx): one line of tools, the list on the left, the work beside it. | neyvia |
| [surface.nxAppSkinModel](modules/surface.nxAppSkinModel/README.md) | Frame and content. | design |
| [surface.nxAppSkins](modules/surface.nxAppSkins/README.md) | What each kind of app needs beyond its layout (nxAppFrame.css): its plate, its marks, its empty page. | neyvia |
| [surface.nxAppUse](modules/surface.nxAppUse/README.md) | Which apps you open, so the switcher shows yours first. | neyvia |
| [surface.nxApps](modules/surface.nxApps/README.md) | The four app suites (07 §R1). | neyvia |
| [surface.nxArrange](modules/surface.NxArrange/README.md) | The movable layout (NxArrange): regions, splitters, Arrange mode, scenes. | neyvia |
| [surface.nxArtifactWatch](modules/surface.nxArtifactWatch/README.md) | Changes to open artifacts, pushed by the PC (GET /api/ui/panes/artifacts, src/grant_agent/neyvia_panes.py stream_artifacts). | neyvia-core |
| [surface.nxAtOnce](modules/surface.nxAtOnce/README.md) | Shown at once, then made to last. | neyvia |
| [surface.nxAtlasBrief](modules/surface.NxAtlasBrief/README.md) | The Idea Atlas brief: a document to read and decide from. | neyvia |
| [surface.nxAtlasFixture](modules/surface.nxAtlasFixture/README.md) | Made-up Idea Atlas answers for looking at the screen under `vite dev` (?fixtures=1&atlas=1): one question the real engine worked through (atlas_open with a made-up orchard shop), as POST /api/ui/atlas returns it, and a list to open it from. | neyvia |
| [surface.nxAttention](modules/surface.nxAttention/README.md) | Nobody is looking: the window is hidden or unfocused, or there was no input for a minute. | neyvia |
| [surface.nxAutopilot](modules/surface.NxAutopilot/README.md) | Autopilot (NxAutopilot.jsx): the run above the composer, the switch and the scope inside it. | neyvia |
| [surface.nxAutopilotModel](modules/surface.nxAutopilotModel/README.md) | Autopilot (plan 15 T17): one intent becomes a checklist; each item runs a manual procedure or its compiled script with executable checks, and only real judgement points go to a model. | autopilot |
| [surface.nxAwareness](modules/surface.NxAwareness/README.md) | Awareness: the parts inside its work column (frame: NxAppFrame, page: nxDesk.css). | neyvia |
| [surface.nxAwayFixture](modules/surface.nxAwayFixture/README.md) | Made-up lists for looking at the screen (`?fixtures=1&away=all / empty / morning / paused / long / stuck / held` under `vite dev`). | neyvia |
| [surface.nxAwayModel](modules/surface.nxAwayModel/README.md) | The list for while you're away, in the order a person reads it: what needs them, what came out, what is being done, what is next. | neyvia |
| [surface.nxBrowser](modules/surface.NxBrowser/README.md) | The integrated browser (NxBrowser.jsx), after Search: tabs down the left, one address field, and the page filling the rest with nothing in the way. | neyvia |
| [surface.nxBrowserApi](modules/surface.nxBrowserApi/README.md) | The integrated browser's user side (plans/15-handoff.md "## T20"): one shared state for Paul and agents, read from the PC service and changed only through its ops. | neyvia |
| [surface.nxBrowserModel](modules/surface.nxBrowserModel/README.md) | The integrated browser's pure logic (plan 15 T20): what the address field means, what it suggests, how a tab's state reads, what reader mode keeps from a page, and where each native tab goes on screen. | neyvia |
| [surface.nxBubbleChat](modules/surface.nxBubbleChat/README.md) | All floating chats use the OS bubbles/bubbleOpen state. | neyvia |
| [surface.nxBubbles](modules/surface.NxBubbles/README.md) | Floating chats (NxBubbles). | neyvia |
| [surface.nxBus](modules/surface.nxBus/README.md) | Command bus client (11-tonight contract). | proofs |
| [surface.nxBusMock](modules/surface.nxBusMock/README.md) | Development-only stand-in for the backend command bus (`?bus=mock` under `vite dev`). | neyvia |
| [surface.nxCalmPreferences](modules/surface.nxCalmPreferences/README.md) | No description in the file yet; it exports setCalmPreferences, useCalmPreferences (interface state and behavior). | neyvia |
| [surface.nxCalmPreferencesModel](modules/surface.nxCalmPreferencesModel/README.md) | No description in the file yet; it exports CALM_DEFAULTS, calmPreferences, checkCalmPreferences (interface state and behavior). | neyvia |
| [surface.nxCalmSidebarModel](modules/surface.nxCalmSidebarModel/README.md) | Presentation of the existing, observed sidebar tree. | neyvia |
| [surface.nxCatchUp](modules/surface.NxCatchUp/README.md) | Styles nxCatchUp with Neyvia's shared theme tokens. | neyvia |
| [surface.nxCatchUpHistory](modules/surface.nxCatchUpHistory/README.md) | Load the requested hour through the same paged history path as the thread. | neyvia |
| [surface.nxCatchUpModel](modules/surface.nxCatchUpModel/README.md) | Catch-up uses recorded times and provenance. | neyvia |
| [surface.nxChangesApi](modules/surface.nxChangesApi/README.md) | Today's changes, scoped undo (/api/ui/changes) and the morning/evening summary (/api/ui/day-summary). | neyvia |
| [surface.nxChatCards](modules/surface.NxChatCards/README.md) | The chat's side cards (NxChatCards, 15 Oct): a stack of compact cards, each one header line (icon, title, value, chevron) that opens on click, after the Claude Code desktop app. | neyvia |
| [surface.nxChatCardsApi](modules/surface.nxChatCardsApi/README.md) | What the chat's side cards read (NxChatCards): the Context card's facts from the PC (connected_session_context_command: this chat's runs' tokens, compaction summary, fading history) and the Outputs card's files from the outputs registry, fi | neyvia |
| [surface.nxChatCardsModel](modules/surface.nxChatCardsModel/README.md) | What a chat's panel says about its context and background work, and the marks that read the same numbers: the composer's context mark, plan windows, the sidebar's tidy bar and search scopes. | design |
| [surface.nxChatFolders](modules/surface.nxChatFolders/README.md) | Styles nxChatFolders with Neyvia's shared theme tokens. | neyvia |
| [surface.nxChatMovedModel](modules/surface.nxChatMovedModel/README.md) | After a run Neyvia stopped, the list names no owner, but the reason still says the Codex app holds the chat. | neyvia |
| [surface.nxChatNames](modules/surface.nxChatNames/README.md) | Suggestions never mutate names until the owner confirms in the UI. | neyvia |
| [surface.nxChatPanel](modules/surface.NxChatPanel/README.md) | One panel, with the existing working surfaces as its tabs. | neyvia |
| [surface.nxChatPresentation](modules/surface.nxChatPresentation/README.md) | The human-facing projection of legacy and current host-decorated chat data. | agents |
| [surface.nxChatTitle](modules/surface.nxChatTitle/README.md) | A chat's short name. | neyvia |
| [surface.nxChecklist](modules/surface.NxChecklist/README.md) | The agent's checklist above the composer (NxChecklist.jsx). | neyvia |
| [surface.nxCloudSessions](modules/surface.NxCloudSessions/README.md) | Styles nxCloudSessions with Neyvia's shared theme tokens. | neyvia |
| [surface.nxCloudUi](modules/surface.nxCloudUi/README.md) | Optional cloud features share the shell's palette, type and focus treatment. | neyvia |
| [surface.nxCommandContracts](modules/surface.nxCommandContracts/README.md) | Claims about how a plain-English command is read, checked before the launcher shows or runs it. | neyvia |
| [surface.nxCommandHandoff](modules/surface.nxCommandHandoff/README.md) | Words voice control's grammar did not know ("connect OpenCode Go"): the launcher reads them as a plain-English command, right where Paul is, and runs a clear reading at once (as dictating into the launcher would). | neyvia |
| [surface.nxCommandModel](modules/surface.nxCommandModel/README.md) | Plain-English commands in the launcher (Ctrl Space), typed or dictated: "connect OpenCode Go", "open connections", "renew my opencode go key", "sign out of claude", "dictation settings". | neyvia |
| [surface.nxCommandText](modules/surface.nxCommandText/README.md) | The command a tool call or approval runs, as a person would type it: argv arrays joined, JSON arguments unpacked, and a shell wrapper ("pwsh.exe" -Command '...', bash -lc "...") reduced to the command inside it. | neyvia |
| [surface.nxCommentAnchors](modules/surface.nxCommentAnchors/README.md) | Where a comment sits (plan 29 B). | neyvia |
| [surface.nxComments](modules/surface.NxComments/README.md) | Comments on anything (NxComments). | neyvia |
| [surface.nxCommentsFixture](modules/surface.nxCommentsFixture/README.md) | Development-only stand-in for /api/ui/comments (`?fixtures=1` under `vite dev`; never bundled into a production build: nxComments imports it only behind `import.meta.env.DEV`). | neyvia |
| [surface.nxCompaction](modules/surface.NxCompaction/README.md) | Compaction mark (NxCompaction.jsx). | neyvia |
| [surface.nxComposerDrafts](modules/surface.nxComposerDrafts/README.md) | The composer's unsent words and a panel's message on their way out, kept as plain rules so every ordering (an edit before the send, a chat switch, a closed composer, a failed send) can be checked without a browser. | neyvia-core |
| [surface.nxComposerKept](modules/surface.nxComposerKept/README.md) | What a message box remembers about words that left it and are not in the chat yet, and about a message that waits for the turn to end. | neyvia |
| [surface.nxComposerModel](modules/surface.nxComposerModel/README.md) | Pure rules behind the composer's + menu: image limits, which route can take images, the retry identity of a send, and how a Neyvia tool is labelled. | neyvia |
| [surface.nxConductorModel](modules/surface.nxConductorModel/README.md) | The Conductor (plan 15 T9): one goal becomes a routed task tree. | conductor |
| [surface.nxConnectionBudget](modules/surface.nxConnectionBudget/README.md) | The PC service speaks HTTP/1.1, so a browser opens at most six connections to it. | neyvia |
| [surface.nxConnections](modules/surface.NxConnections/README.md) | Connections on the settings rows: what a row says when it opens. | neyvia |
| [surface.nxConnectionsModel](modules/surface.nxConnectionsModel/README.md) | Plain-language reading of one connection card (pure, so the wording is checkable). | neyvia |
| [surface.nxContextBlock](modules/surface.nxContextBlock/README.md) | What a chat that floats over an app sends along with the person's words: a few lines about what is open there (nxBubbleChat contextBlock). | neyvia |
| [surface.nxContextMeter](modules/surface.NxContextMeter/README.md) | Context meters (NxContextMeter.jsx). | neyvia |
| [surface.nxContextRing](modules/surface.NxContextRing/README.md) | Styles nxContextRing with Neyvia's shared theme tokens. | neyvia |
| [surface.nxContextUsage](modules/surface.nxContextUsage/README.md) | Only provider context measurements belong in this meter. | neyvia |
| [surface.nxCrewPanel](modules/surface.NxCrewPanel/README.md) | The helpers one chat started, beside it (NxCrewPanel.jsx): the page kit's sections and rows. | neyvia |
| [surface.nxCuaApi](modules/surface.nxCuaApi/README.md) | The computer-use preview's user side (plans/15-handoff.md "## T16"): POST /api/ui/cua {op, args}                       open, snapshot, input, control, allow, foreground, approve, apps, end GET  /api/ui/cua/state?sessionId=                 { | neyvia |
| [surface.nxCuaFixture](modules/surface.nxCuaFixture/README.md) | Dev-only simulated driver for the computer-use preview: the same shapes as the contract in plans/15-handoff.md "## T16" (Session, Frame, LogEntry, focus events, cua ActionResult), with two fake Windows apps (Calculator and Notepad) drawn as | neyvia |
| [surface.nxCuaLive](modules/surface.nxCuaLive/README.md) | The live picture of an app window an agent drives (computer-use preview). | neyvia |
| [surface.nxCuaModel](modules/surface.nxCuaModel/README.md) | Pure helpers for the computer-use preview (plan 15 T16, contract in plans/15-handoff.md "## T16"). | computer-use |
| [surface.nxDangerState](modules/surface.nxDangerState/README.md) | Read the same PC switch for the picker, an ordinary message and a retry. | neyvia |
| [surface.nxDashboardModel](modules/surface.nxDashboardModel/README.md) | Pure helpers for the read of running chats (Watch together, Usage and a chat's details). | agents |
| [surface.nxDesignTaste](modules/surface.NxDesignTaste/README.md) | Art direction cards in the chat (NxDesignTaste.jsx): the picture strip, the proposed directions and the page check. | neyvia |
| [surface.nxDesignTasteModel](modules/surface.nxDesignTasteModel/README.md) | Which transcript tool items are neyvia.design.pictures / .directions / .check calls (NxDesignTaste.jsx draws them). | art-direction |
| [surface.nxDesk](modules/surface.NxDesk/README.md) | Desks (Unity, Roblox, Security, Reverse engineering): the parts inside an app's work column. | neyvia |
| [surface.nxDeskApi](modules/surface.nxDeskApi/README.md) | The app screens (Unity, Roblox, Security, Decompiling) read one state per app and press real buttons: GET/POST /api/ui/desk (grant_agent.app_desks). | neyvia |
| [surface.nxDesktopEvents](modules/surface.nxDesktopEvents/README.md) | The desktop app's tray can ask the page to show a pane: "Open Night Shift" sends { kind: "mission", target: "nightshift" }. | neyvia |
| [surface.nxDevFixtures](modules/surface.nxDevFixtures/README.md) | Development-only design states for the control UI (`?fixtures=1` under `vite dev`). | neyvia |
| [surface.nxDevVoiceFixture](modules/surface.nxDevVoiceFixture/README.md) | Development only (`?fixtures=1` under `vite dev`): a small stand-in for the backend's voice grammar (plans/15-handoff.md "## T3"), so the voice UI can be designed and checked before the real command lands. | neyvia |
| [surface.nxDeviceContinuity](modules/surface.nxDeviceContinuity/README.md) | The JSON attribute lets the API layer load this under node (chat-feel contracts) as well as in the bundle. | neyvia |
| [surface.nxDevicesModel](modules/surface.nxDevicesModel/README.md) | Other PCs (cross-pc): pure helpers shared by the Files app and Accounts. | cross-pc |
| [surface.nxDictation](modules/surface.NxDictation/README.md) | Dictation: mic button, live strip (waveform + words so far), notes. | dictation |
| [surface.nxDictationContracts](modules/surface.nxDictationContracts/README.md) | Executable manual claims. | neyvia |
| [surface.nxDictationEdit](modules/surface.nxDictationEdit/README.md) | Prompt dictation: applying one spoken utterance to a text field. | dictation |
| [surface.nxDictationEngine](modules/surface.nxDictationEngine/README.md) | One observed engine state for the composer, voice commands and Settings. | neyvia |
| [surface.nxDictationParts](modules/surface.nxDictationParts/README.md) | A long recording, cut where nobody is speaking, so each part stays under what the speech service takes at once and no word is split. | neyvia |
| [surface.nxDictationProviders](modules/surface.nxDictationProviders/README.md) | Where speech becomes words: the choices shown in Settings > Voice. | dictation |
| [surface.nxDictationReveal](modules/surface.nxDictationReveal/README.md) | Words appear as they are spoken. | dictation |
| [surface.nxDictationShortcut](modules/surface.nxDictationShortcut/README.md) | A WebView key event, never an OS registration. | neyvia |
| [surface.nxDictationVault](modules/surface.nxDictationVault/README.md) | The recording of a dictation in progress, kept on this device while Paul talks (24 Dec). | neyvia |
| [surface.nxDisclosure](modules/surface.NxDisclosure/README.md) | One quiet affordance for revealing more: a bare chevron at rest, so a screen with ten of them is not ten little boxes; the tile appears under the pointer or the keyboard. | neyvia |
| [surface.nxDisclosureModel](modules/surface.nxDisclosureModel/README.md) | Disclosures point toward hidden content, then down into revealed content. | design |
| [surface.nxDockDrag](modules/surface.NxDockDrag/README.md) | Dragging the docked chat out to float (NxDockDrag). | neyvia |
| [surface.nxDocs](modules/surface.nxDocs/README.md) | Notes and Files (Documents suite). | design |
| [surface.nxDocsApi](modules/surface.nxDocsApi/README.md) | The Notes and Files apps' user side. | neyvia |
| [surface.nxDraftTools](modules/surface.NxDraftTools/README.md) | Styles nxDraftTools with Neyvia's shared theme tokens. | neyvia |
| [surface.nxErrorModel](modules/surface.nxErrorModel/README.md) | Presentation only: diagnostics remain available, never interpreted as markup or replayed as commands. | design |
| [surface.nxErrors](modules/surface.nxErrors/README.md) | Styles nxErrors with Neyvia's shared theme tokens. | neyvia |
| [surface.nxEvolver](modules/surface.NxEvolver/README.md) | Improve: the parts inside its work column (frame: NxAppFrame, page: nxDesk.css). | neyvia |
| [surface.nxEvolverModel](modules/surface.nxEvolverModel/README.md) | Improve (the app `hill-climb`): pure helpers that turn the backend's frozen state (neyvia.evolver.state) into what the screen says. | neyvia |
| [surface.nxFeedback](modules/surface.nxFeedback/README.md) | Rating an answer (plan 20 C9.2): two thumbs beside Copy on its finished line; the reason opens under the line. | neyvia |
| [surface.nxFeedbackModel](modules/surface.nxFeedbackModel/README.md) | After-task feedback (plan 20 C9.2): which runs ask for it, the three answers, and the request shape. | neyvia |
| [surface.nxFileDrafts](modules/surface.nxFileDrafts/README.md) | Text changed in the file editor and not saved yet, kept for each file while its editor is closed. | neyvia |
| [surface.nxFileTargets](modules/surface.nxFileTargets/README.md) | HTML has its own sandboxed viewer. | neyvia |
| [surface.nxFilesModel](modules/surface.nxFilesModel/README.md) | What Files decides about names, folders and rows, without the screen. | neyvia |
| [surface.nxFirstAsk](modules/surface.nxFirstAsk/README.md) | The first run's one tap: words chosen in setup are sent by the new chat itself, through the same checks as a message typed there (folder, access, agent). | onboarding |
| [surface.nxFirstRun](modules/surface.nxFirstRun/README.md) | A first start: is setup still to do, and has the person already begun? | neyvia |
| [surface.nxFolderFind](modules/surface.nxFolderFind/README.md) | What the search field of the folder chooser does with what was typed: which folder Enter takes, and what to say when nothing was found. | neyvia |
| [surface.nxFolderWords](modules/surface.nxFolderWords/README.md) | A folder's name as a person would say it. | neyvia |
| [surface.nxFollowMic](modules/surface.nxFollowMic/README.md) | The Mac's microphone can change while someone is dictating: the iPad's microphone is switched on a few seconds after the mic button here is pressed, and the recording stayed on the Mac's own camera microphone (24 Dec: a whole dictation reco | neyvia |
| [surface.nxFrameLoader](modules/surface.nxFrameLoader/README.md) | Keep one image request in flight. | neyvia |
| [surface.nxFrameVisibility](modules/surface.nxFrameVisibility/README.md) | Geometry and hit tests from the current document, never from a mount ACK. | neyvia |
| [surface.nxGameDev](modules/surface.NxGameDev/README.md) | Game Studio: the parts inside its work column (the frame is NxAppFrame's, the page column NxDesk's). | neyvia |
| [surface.nxGameDevModel](modules/surface.nxGameDevModel/README.md) | Game Dev (07 §8, T12): pure helpers for the Game Dev screen. | game-dev |
| [surface.nxGenUi](modules/surface.NxGenUi/README.md) | Intelligent UI blocks inside a reply (NxGenUi): a quiet card of Neyvia's own controls. | neyvia-core |
| [surface.nxGuide](modules/surface.NxGuide/README.md) | The guide (NxGuide): its own page in a full-window frame. | neyvia |
| [surface.nxHarnessMods](modules/surface.NxHarnessMods/README.md) | Neyvia inside another agent: one line with its button, the rest closed. | neyvia |
| [surface.nxHistoryModel](modules/surface.nxHistoryModel/README.md) | One time axis for chat events and the frame recorder. | neyvia |
| [surface.nxHome](modules/surface.nxHome/README.md) | Home: the greeting's light and the widgets under the composer (NxNewChat, NxHomeWidgets). | design |
| [surface.nxHomeOverview](modules/surface.NxHomeOverview/README.md) | Home: one sentence that says how things stand, the message box, one short list. | neyvia |
| [surface.nxIdeaAtlas](modules/surface.NxIdeaAtlas/README.md) | Idea Atlas (NxIdeaAtlas.jsx): what an agent looked into, as a page to read, and its map. | neyvia |
| [surface.nxIdeaAtlasModel](modules/surface.nxIdeaAtlasModel/README.md) | Pure helpers for the Idea Atlas panel: where a row sits in each view, its neighbours, plain labels. | neyvia |
| [surface.nxIdentities](modules/surface.nxIdentities/README.md) | One identity per theme (plan 29 THEMES2, spec plans/29-theme-identities.md). | neyvia |
| [surface.nxImageStudio](modules/surface.NxImageStudio/README.md) | Image Studio: your pictures on the left, the open one in the darkroom, one box under it, and a form beside it for game art and 3D. | neyvia |
| [surface.nxJudge](modules/surface.NxJudge/README.md) | The judge is a receipt, never an attention or approval state. | neyvia |
| [surface.nxJudgeModel](modules/surface.nxJudgeModel/README.md) | Does this judge entry tell the reader anything? | neyvia |
| [surface.nxKatex](modules/surface.nxKatex/README.md) | KaTeX draws formulas: in answers and in dictation's Math. | neyvia |
| [surface.nxKeptWords](modules/surface.nxKeptWords/README.md) | What the person hears about words typed in the file editor and not saved: that the PC keeps them, that it could not, and after a restart that they are still there. | neyvia |
| [surface.nxLastFirst](modules/surface.nxLastFirst/README.md) | A chat opens on its last screenful. | neyvia |
| [surface.nxLaunch](modules/surface.nxLaunch/README.md) | Styles nxLaunch with Neyvia's shared theme tokens. | neyvia |
| [surface.nxLauncher](modules/surface.NxLauncher/README.md) | The switcher (Ctrl K): last chats beside the apps; one list once you type. | neyvia |
| [surface.nxLauncherModel](modules/surface.nxLauncherModel/README.md) | Launcher search (07 §R7.4): one ranked list across apps, actions, projects and chats. | neyvia |
| [surface.nxLaya](modules/surface.NxLaya/README.md) | LAYA: its window and the card in a chat (NxLaya.jsx). | neyvia |
| [surface.nxLayaDrive](modules/surface.NxLayaDrive/README.md) | Styles nxLayaDrive with Neyvia's shared theme tokens. | neyvia |
| [surface.nxLayaModel](modules/surface.nxLayaModel/README.md) | What the LAYA strip item says, from the backend report (/api/ui/laya). | efficiency |
| [surface.nxLayoutModel](modules/surface.nxLayoutModel/README.md) | The movable layout (07 §2 "Grove: windows and panels can be arranged"), for every density: the user orders the shell's regions, drags their widths, picks which side the chat docks on, and arranges the home widgets. | design |
| [surface.nxLazyScreen](modules/surface.nxLazyScreen/README.md) | Suspense can start a render again before it ever commits. | neyvia |
| [surface.nxLegal](modules/surface.nxLegal/README.md) | Shown wherever provider logos appear (new chat, the More menu). | neyvia |
| [surface.nxLineWords](modules/surface.nxLineWords/README.md) | Words for one line: what a chat is called, and what it did. | neyvia |
| [surface.nxListCache](modules/surface.nxListCache/README.md) | Small synchronous snapshot for the very first render. | neyvia |
| [surface.nxLive](modules/surface.nxLive/README.md) | The live picture of something running hidden on the agent desktop (live_view.py on the service): one long GET that carries NXLF frames, newest only. | neyvia |
| [surface.nxLiveModel](modules/surface.nxLiveModel/README.md) | The live preview's change detector, kept pure so the timing rules can be tested. | neyvia |
| [surface.nxLivePreview](modules/surface.NxLivePreview/README.md) | Live output pane (NxLivePreview.jsx): a terminal that streams, a live server, a fresh frame, the crew's steps. | neyvia |
| [surface.nxLiveSurface](modules/surface.NxLiveSurface/README.md) | LiveSurface (NxLiveSurface.jsx): the picture keeps its own aspect, as large as its box allows, centred. | neyvia |
| [surface.nxLiveSwap](modules/surface.NxLiveSwap/README.md) | LiveFrame: two stacked frames, the visible one in front; the next version loads behind it (painted but invisible). | neyvia |
| [surface.nxLiveWorkModel](modules/surface.nxLiveWorkModel/README.md) | One reading for the header, chip, sidebar and crew; never changes provider state. | sidebar |
| [surface.nxLiveWorkspace](modules/surface.NxLiveWorkspace/README.md) | Styles nxLiveWorkspace with Neyvia's shared theme tokens. | neyvia |
| [surface.nxLook](modules/surface.NxLook/README.md) | Settings > Look on the shell root (NxShell sets the attributes from nxLookModel.js): the typeface pair, the text size and, when it isn't the theme's own, the background behind the chats with its dim layer. | neyvia |
| [surface.nxLookApi](modules/surface.nxLookApi/README.md) | Settings > Look in the running app: your own background picture (kept in the PC's state folder by the Settings service), measured once so the contrast guard knows how bright or dark it really is. | neyvia |
| [surface.nxLookModel](modules/surface.nxLookModel/README.md) | Settings > Look: typeface pairs, text size and the background behind the chats, plus the contrast guard that keeps text readable on any background. | neyvia |
| [surface.nxMachine](modules/surface.nxMachine/README.md) | Words that differ between a Mac and Windows. | neyvia |
| [surface.nxMainChat](modules/surface.NxMainChat/README.md) | The main chat (NxMainChat.jsx): the sidebar's first row and the "What it knows" card in its side panel. | neyvia |
| [surface.nxMainChatModel](modules/surface.nxMainChatModel/README.md) | The ledger records turn outcomes, not acceptance of the user's whole task. | neyvia |
| [surface.nxMarkedLines](modules/surface.NxMarkedLines/README.md) | Checked / claimed / felt: one mark per line of a turn's plain summary (plain reports, 18 Nov). | neyvia |
| [surface.nxMarks](modules/surface.NxMarks/README.md) | Paul's marks on a page (NxMarks.jsx): a flat strip under the page, one row per numbered mark. | neyvia |
| [surface.nxMathMode](modules/surface.NxMathMode/README.md) | Math mode: the toggle beside the mic and the preview strip under the composer. | neyvia |
| [surface.nxMemory](modules/surface.nxMemory/README.md) | Styles nxMemory with Neyvia's shared theme tokens. | neyvia |
| [surface.nxMemoryCitations](modules/surface.nxMemoryCitations/README.md) | Agents cite a memory by id and revision ("`mem_…`, r1") so Neyvia can tell which memories a turn used (memory_intelligence.finish_turn reads the stored reply). | neyvia |
| [surface.nxMemoryDrafts](modules/surface.nxMemoryDrafts/README.md) | Private words stay in this window. | neyvia |
| [surface.nxMemoryHandover](modules/surface.NxMemoryHandover/README.md) | The memory hand-over row (NxMemoryHandover): one quiet line in the thread, the person's words in full colour, who said it and when muted. | neyvia |
| [surface.nxMessageMarkdown](modules/surface.nxMessageMarkdown/README.md) | What Neyvia adds to standard Markdown before and after it is parsed, for a reply on its way and a saved one alike: formulas, bold beside Asian punctuation, words in angle brackets, and the direction of each block. | neyvia |
| [surface.nxMessageParts](modules/surface.NxMessageParts/README.md) | Wide tables, code and formulas inside a message (NxMessageParts.jsx). | neyvia |
| [surface.nxMessageSearch](modules/surface.nxMessageSearch/README.md) | Never append a search window to the paged transcript. | neyvia |
| [surface.nxMissionTimeline](modules/surface.NxMissionTimeline/README.md) | Mission timeline (NxMissionTimeline.jsx, plan 29). | neyvia |
| [surface.nxMissionTimelineApi](modules/surface.nxMissionTimelineApi/README.md) | Mission timeline (plan 29): the UI side of GET /api/ui/mission-timeline (plans/29-mission-timeline-api.md). | neyvia |
| [surface.nxMissionTimelineFixture](modules/surface.nxMissionTimelineFixture/README.md) | Development-only design states for the Mission timeline (`?fixtures=1` under `vite dev`). | neyvia |
| [surface.nxMissionTimelineModel](modules/surface.nxMissionTimelineModel/README.md) | Mission timeline (plan 29): pure helpers for NxMissionTimeline. | neyvia-core |
| [surface.nxMissionsModel](modules/surface.nxMissionsModel/README.md) | Missions (orchestration): one goal, explicit tasks routed to harnesses, prerequisites between them, acceptance checks a person reviews. | mission-plan |
| [surface.nxMobileStudio](modules/surface.NxMobileStudio/README.md) | Mobile Studio: your apps on the left, the phone on its desk (an nx-app-plate), and "Put it on a phone" beside it. | neyvia |
| [surface.nxModelContracts](modules/surface.nxModelContracts/README.md) | Account-display and PDF model claims are checked before results reach the UI. | neyvia |
| [surface.nxModelLabel](modules/surface.nxModelLabel/README.md) | Display names only; provider identifiers sent to the service stay unchanged. | neyvia |
| [surface.nxMorph](modules/surface.nxMorph/README.md) | Shared-element transitions (07 §2 motion, 15 · T2): the thing you pressed grows into what it opens. | neyvia |
| [surface.nxMotion](modules/surface.nxMotion/README.md) | One motion vocabulary. | neyvia |
| [surface.nxMotionFeatures](modules/surface.nxMotionFeatures/README.md) | Motion's animation features (layout animations included), loaded after the shell's first paint so they don't weigh on startup (LazyMotion in NxShell). | neyvia |
| [surface.nxNeedsChips](modules/surface.NxNeedsChips/README.md) | Plan 41 R4: needs chips at the top of a turn. | neyvia |
| [surface.nxNeedsModel](modules/surface.nxNeedsModel/README.md) | Plan 41 R4: the needs line a model writes at the start of its turn (neyvia.needs, src/grant_agent/needs_ladder.py), read back from the tool call so the chat can show it as chips. | neyvia |
| [surface.nxNeedsReason](modules/surface.nxNeedsReason/README.md) | What a chat needs from Paul, in a few words for its row: "Approve screen control", "Approve: npm run clean", "Answer: Which slot should I use?", "Review PR #209". | neyvia |
| [surface.nxNeedsYou](modules/surface.nxNeedsYou/README.md) | Worked out once for the same rows and events, whoever asks: the sidebar, the bell, Home and Activity are on screen together. | neyvia |
| [surface.nxNestedForms](modules/surface.nxNestedForms/README.md) | A browser hides the submit of a form inside another form from the page, then does its default: it loads the address again with the fields in it. | neyvia |
| [surface.nxNewChatDefaults](modules/surface.nxNewChatDefaults/README.md) | What a new chat starts with, per agent: the model, its thinking time and what it may do, chosen in Settings > Basics. | neyvia |
| [surface.nxNewChatFolders](modules/surface.nxNewChatFolders/README.md) | The folders a new chat can start in, newest first, and where it starts when this device has saved no choice. | neyvia |
| [surface.nxNewDraft](modules/surface.nxNewDraft/README.md) | Words put into the New chat box for the person (a first job, a question asked from Ctrl K, a brief from an app). | neyvia |
| [surface.nxNightCards](modules/surface.NxNightCards/README.md) | Night Shift cards in the chat (NxNightCards.jsx): budget, colleague, recipes, morning review, proposals. | neyvia |
| [surface.nxNightCardsModel](modules/surface.nxNightCardsModel/README.md) | Which transcript tool items are Night Shift calls a card should follow in the chat (NxNightCards.jsx renders them): the scheduler's readings (17), a colleague called by name (18), recipes (19), the morning review (23) and the initiative's p | neyvia |
| [surface.nxNightRecap](modules/surface.NxNightRecap/README.md) | The night recap on the home screen (NxNightRecap.jsx). | neyvia |
| [surface.nxNightShift](modules/surface.NxNightShift/README.md) | Pieces of the list for while you're away that also show elsewhere (NxNightShiftParts.jsx): last night in a few lines and what proves a task is done. | neyvia |
| [surface.nxNightShiftApi](modules/surface.nxNightShiftApi/README.md) | Night Shift over the generic backend command (plan 15 T10 contract): nightshift_<action>_command, the same call on the desktop (Tauri IPC) and in a browser (owner-authenticated HTTP). | nightshift |
| [surface.nxNightShiftModel](modules/surface.nxNightShiftModel/README.md) | Night Shift (plan 07 R6, plan 15 T10): tasks that launch each other. | nightshift |
| [surface.nxNightShiftOrg](modules/surface.NxNightShiftOrg/README.md) | What the list's menu opens (NxNightShiftOrg.jsx): why something waits, what was noticed, colleagues and recipes. | neyvia |
| [surface.nxNightShiftReads](modules/surface.nxNightShiftReads/README.md) | Night Shift reads shared across the home widget, the board, the morning recap and Settings (15 Oct, T12). | nightshift-loop |
| [surface.nxNotesModel](modules/surface.nxNotesModel/README.md) | Words written in a note that the PC has not confirmed yet, kept on this device until it has. | neyvia |
| [surface.nxNotificationDelivery](modules/surface.nxNotificationDelivery/README.md) | A result, failure or owner question while you are away (PR #210): one desktop notice per batch. | sidebar |
| [surface.nxNotificationPolicy](modules/surface.nxNotificationPolicy/README.md) | Which attention events interrupt (PR #210). | neyvia |
| [surface.nxNotificationReplyModel](modules/surface.nxNotificationReplyModel/README.md) | This packet is descriptive; the server rereads the exact live request before accepting it. | neyvia |
| [surface.nxNotifications](modules/surface.NxNotifications/README.md) | Styles nxNotifications with Neyvia's shared theme tokens. | neyvia |
| [surface.nxNotificationsModel](modules/surface.nxNotificationsModel/README.md) | Review readiness and task completion cannot stand in for mission acceptance. | neyvia |
| [surface.nxOnboarding](modules/surface.NxOnboarding/README.md) | Setup (first start, and Settings > Updates and help > Setup) and the tour. | onboarding |
| [surface.nxOnboardingModel](modules/surface.nxOnboardingModel/README.md) | First-run setup, pure parts: what interests recommend, how long the tour lasts, and what the download and runtime cards say. | onboarding |
| [surface.nxOrchestra](modules/surface.NxOrchestra/README.md) | Orchestrate (NxOrchestra): a plan you write like a page, on its own or at the top of a chat. | neyvia |
| [surface.nxOrchestraApi](modules/surface.nxOrchestraApi/README.md) | The orchestration document over the real mission API (/api/ui/missions: list, create, control) and the agents overview (which run is which chat). | neyvia |
| [surface.nxOrchestraConfirm](modules/surface.NxOrchestraConfirm/README.md) | An agent's orchestration proposal, confirmed in the chat, then its live view (NxOrchestraConfirm.jsx). | neyvia |
| [surface.nxOrchestraModel](modules/surface.nxOrchestraModel/README.md) | The orchestration document (Paul's own Autopilot): a block page inside the chat that defines a mission — goal, agents, tasks, budget, acceptance — and is also its live control surface. | neyvia |
| [surface.nxOrchestraPlan](modules/surface.NxOrchestraPlan/README.md) | One proposal becomes one calm worker map, in the message flow. | neyvia |
| [surface.nxOrchestraStore](modules/surface.nxOrchestraStore/README.md) | Where the orchestration document is asked for, from anywhere (launcher, sidebar More, Builder, a bus pane.show of "mission", the Autopilot panel): the shell opens it beside the chat on screen. | neyvia |
| [surface.nxOs](modules/surface.nxOs/README.md) | Shell frame: the OS-like layer around the chats (07 §R3, §R7). | neyvia |
| [surface.nxOsStore](modules/surface.nxOsStore/README.md) | Shell state around the chats: density, what fills the stage (an app or a pane, with the chat docked beside it), the launcher, notices, Night Shift and indicator readings. | design |
| [surface.nxOtherPcs](modules/surface.NxOtherPcs/README.md) | Other PCs (NxOtherPcs): another PC's folders in Files, copies between PCs, pairing in Accounts. | neyvia |
| [surface.nxOutcomeObservation](modules/surface.nxOutcomeObservation/README.md) | Fresh measurements of mounted outcomes. | design |
| [surface.nxOutputLinks](modules/surface.nxOutputLinks/README.md) | Only these formats open a player or the sandboxed HTML pane. | neyvia |
| [surface.nxOutputs](modules/surface.NxOutputs/README.md) | Outputs panel and the perception view (plan 15 T8, T18). | neyvia |
| [surface.nxOutputsApi](modules/surface.nxOutputsApi/README.md) | The Outputs panel, app.open and the perception view: their user side (plans/15-handoff.md "## T8" and "## T18"). | neyvia |
| [surface.nxOutputsModel](modules/surface.nxOutputsModel/README.md) | Pure helpers of the Outputs panel, the perception view and dragging the docked chat out (plan 15 T8, T18). | outputs |
| [surface.nxOutputsTab](modules/surface.nxOutputsTab/README.md) | Styles nxOutputsTab with Neyvia's shared theme tokens. | neyvia |
| [surface.nxOverviewPresentation](modules/surface.nxOverviewPresentation/README.md) | A read-only view of the owner's chats. | neyvia-core |
| [surface.nxOwner](modules/surface.nxOwner/README.md) | Another person's account may read the chats and projects on this PC; the service refuses it everything else (403). | neyvia |
| [surface.nxPacks](modules/surface.NxPacks/README.md) | Styles nxPacks with Neyvia's shared theme tokens. | neyvia |
| [surface.nxPage](modules/surface.NxPage/README.md) | How every screen is laid out (NxPage.jsx): one left edge, one row, one heading, one gap. | neyvia |
| [surface.nxPageAddress](modules/surface.NxPageAddress/README.md) | A frame, film, sound or link loads by its address alone. | neyvia |
| [surface.nxPaneLoading](modules/surface.NxPaneLoading/README.md) | One loading state (NxPaneLoading.jsx): words on top, a sketch of the destination under them, a single sheen that sweeps every bar together so the sketch reads as one object, not a dozen blinking boxes. | neyvia |
| [surface.nxPaneObserve](modules/surface.nxPaneObserve/README.md) | Renderer observations for pane.show (plans/15-handoff.md "## FIXCL renderer"). | neyvia |
| [surface.nxPanelModel](modules/surface.nxPanelModel/README.md) | No description in the file yet; it exports snapPanelWidth, chatPanelTabs, checkPanelWidth, sidebarShouldHide (interface state and behavior). | neyvia |
| [surface.nxPanes](modules/surface.NxPanes/README.md) | File, artifact, terminal and runtime panes (pane.show). | updates |
| [surface.nxPanesApi](modules/surface.nxPanesApi/README.md) | The file, artifact and terminal panes' user side: POST /api/ui/panes {op, args} (src/grant_agent/neyvia_panes.py). | neyvia |
| [surface.nxParallelApi](modules/surface.nxParallelApi/README.md) | Parallel branches (plan 29): the pane's side of GET/POST /api/ui/parallel (src/grant_agent, PARALLEL-contract.md). | neyvia |
| [surface.nxParallelFixture](modules/surface.nxParallelFixture/README.md) | Development-only design states for the Parallel branches pane (`?fixtures=1&parallel=working / conflict / settled` under `vite dev`). | neyvia |
| [surface.nxParallelModel](modules/surface.nxParallelModel/README.md) | Parallel branches (plan 29): the pure side of the pane. | neyvia |
| [surface.nxPdf](modules/surface.nxPdf/README.md) | PDF app (Documents suite). | neyvia |
| [surface.nxPdfModel](modules/surface.nxPdfModel/README.md) | PDF app model (Documents suite, the first two-sided app; plan 08 §4). | pdf |
| [surface.nxPendingCard](modules/surface.NxPendingCard/README.md) | A question or an approval (NxPendingCard.jsx): the one raised thing in a chat. | neyvia |
| [surface.nxPersistentLimit](modules/surface.NxPersistentLimit/README.md) | Styles nxPersistentLimit with Neyvia's shared theme tokens. | neyvia |
| [surface.nxPersistentTime](modules/surface.nxPersistentTime/README.md) | Give the first hour as much room as a long background task. | neyvia |
| [surface.nxPhoneEntry](modules/surface.NxPhoneEntry/README.md) | Styles nxPhoneEntry with Neyvia's shared theme tokens. | neyvia |
| [surface.nxPhoneNavigation](modules/surface.nxPhoneNavigation/README.md) | Phone composition only. | neyvia |
| [surface.nxPhoneOverviewModel](modules/surface.nxPhoneOverviewModel/README.md) | The aggregate already reads live tails. | neyvia |
| [surface.nxPictureFiles](modules/surface.nxPictureFiles/README.md) | Save a copy preserves the source bytes. | neyvia |
| [surface.nxPlacement](modules/surface.NxPlacement/README.md) | Placement (NxPlacement): every app or pane is one window, drawn in one layer over its slot. | design |
| [surface.nxPlacementModel](modules/surface.nxPlacementModel/README.md) | Where an app or pane lives on screen (Paul: "the 3D and all the apps must be usable from the side, or full screen, or in other places if the user moves them, or in a little bubble"). | design |
| [surface.nxPlanModel](modules/surface.nxPlanModel/README.md) | An agent's own checklist (Claude Code's todos and tasks, Codex's plan, a Neyvia run's plan). | agents |
| [surface.nxPlayPanel](modules/surface.NxPlayPanel/README.md) | "Play this build" (NxPlayPanel.jsx): one card in the "This chat" panel, the same family as the crew card. | neyvia |
| [surface.nxPlayStrip](modules/surface.nxPlayStrip/README.md) | Frames for the play card (NxPlaySurface.jsx), both from GET /api/connected/live-stream (live_view.py, play_recent.py): the live picture of a build running hidden on the agent desktop (newest frame only, until the stream ends), and the "last | neyvia-core |
| [surface.nxPreloadScreens](modules/surface.nxPreloadScreens/README.md) | Screens that open from a click (every pane, the panel beside the chat, Files, PDF, Browser) are split out of the first download. | neyvia |
| [surface.nxPreview](modules/surface.nxPreview/README.md) | Computer-use preview (pane.show {kind: "preview"}). | neyvia |
| [surface.nxPreviewInput](modules/surface.nxPreviewInput/README.md) | Keep one ordered stream for the window the owner took over. | neyvia |
| [surface.nxPreviewLive](modules/surface.nxPreviewLive/README.md) | The computer-use preview's live picture (NxPreviewPane Viewer + LiveSurface): the canvas fills the window box, which keeps the window's own aspect; overlays (hover, focus, ripple) sit on top in percent of the picture. | neyvia |
| [surface.nxPrimitives](modules/surface.nxPrimitives/README.md) | Portals render outside the shell, so they copy its theme and look attributes. | design |
| [surface.nxProjectPreview](modules/surface.NxProjectPreview/README.md) | Project preview beside a chat (NxProjectPreview.jsx): the real page at desktop and phone width, one toolbar, one side panel. | neyvia |
| [surface.nxProjectPreviewApi](modules/surface.nxProjectPreviewApi/README.md) | The project preview's user side: POST /api/ui/preview {op, args} (src/grant_agent/project_preview.py). | neyvia |
| [surface.nxProjectPreviewModel](modules/surface.nxProjectPreviewModel/README.md) | The project preview's pure rules (no imports, run by the project-preview contract under node): which addresses are previewed, the feel choices, how a picked element's source is worded ("exact" only from the compiler) and what changed on it  | browser |
| [surface.nxProofsEContracts](modules/surface.nxProofsEContracts/README.md) | Executable postconditions of the PROOFS-e model chapters. | neyvia |
| [surface.nxProofsEShellContracts](modules/surface.nxProofsEShellContracts/README.md) | No description in the file yet; it exports checkSidebar, checkInitial, checkOverrides, checkUiAction (interface state and behavior). | neyvia |
| [surface.nxProviderMarkContracts](modules/surface.nxProviderMarkContracts/README.md) | No description in the file yet; it exports checkProviderRegistry, checkProviderResolution, checkProviderTree, checkProviderSvg (interface state and behavior). | design |
| [surface.nxProviderOptions](modules/surface.nxProviderOptions/README.md) | An open chat should see new provider choices without changing the model saved for that chat. | neyvia |
| [surface.nxPush](modules/surface.nxPush/README.md) | The permission request belongs to the Connect tap, including in a Home Screen app. | neyvia |
| [surface.nxQuestionContext](modules/surface.nxQuestionContext/README.md) | The recap beside a chat and the context every question carries (Paul, 3 Dec: "read in seconds"; "every time it asks a question, recap everything connected to it so I can take an informed decision"). | neyvia |
| [surface.nxQuestionTarget](modules/surface.nxQuestionTarget/README.md) | Notification links target a particular request, not whichever question happens to be last. | neyvia |
| [surface.nxReading](modules/surface.NxReading/README.md) | Styles nxReading with Neyvia's shared theme tokens. | neyvia |
| [surface.nxReadingModel](modules/surface.nxReadingModel/README.md) | Matching seconds are carried by the source; defaults cover older hosts. | neyvia |
| [surface.nxRecap](modules/surface.NxRecap/README.md) | The recap (NxRecap.RecapCard) and a question's context (ContextBlock): read in seconds, details one tap away. | neyvia |
| [surface.nxRecentModel](modules/surface.nxRecentModel/README.md) | Recent (was "Every agent"): one list, newest activity first, whatever state each chat is in. | neyvia |
| [surface.nxRecoveryPosition](modules/surface.nxRecoveryPosition/README.md) | Per-profile recovery state. | neyvia |
| [surface.nxRemote](modules/surface.NxRemote/README.md) | Remote control (plan 15 T19): the share/use screen and the always-visible warning on the sharing PC. | neyvia |
| [surface.nxRemoteApi](modules/surface.nxRemoteApi/README.md) | Remote control's user side (plans/15-handoff.md "## T19"). | neyvia |
| [surface.nxRemoteModel](modules/surface.nxRemoteModel/README.md) | Pure helpers for remote control (plan 15 T19; contract in plans/15-handoff.md "## T19"). | neyvia |
| [surface.nxReplay](modules/surface.NxReplay/README.md) | Session replay (NxReplay). | neyvia |
| [surface.nxReplayModel](modules/surface.nxReplayModel/README.md) | Session replay: a chat's recorded items laid on a timeline that plays back fast. | agents |
| [surface.nxReplayStepModel](modules/surface.nxReplayStepModel/README.md) | Which recorded picture belongs to a replay step (idea 58). | mission-timeline |
| [surface.nxReportPlace](modules/surface.nxReportPlace/README.md) | Where a Brief card stands in its chat. | neyvia |
| [surface.nxReports](modules/surface.nxReports/README.md) | Plain reports (harness build 18 Nov): the come-back brief of unread turn results, read like mail, and the "while you were away" notice. | neyvia |
| [surface.nxRequestPriority](modules/surface.nxRequestPriority/README.md) | HTTP/1 browsers share a small connection pool with live event streams. | neyvia |
| [surface.nxRoutineDrafts](modules/surface.nxRoutineDrafts/README.md) | The routine Neyvia made from a chat's words, before it is run, saved or discarded. | neyvia |
| [surface.nxRowAttention](modules/surface.nxRowAttention/README.md) | Keep state separate from progress. | neyvia |
| [surface.nxRowKeys](modules/surface.nxRowKeys/README.md) | A list you can walk without the mouse: Up and Down move through the rows, Enter opens one (it is a button). | neyvia |
| [surface.nxRowPlace](modules/surface.nxRowPlace/README.md) | The keyboard's place in the chat list. | neyvia |
| [surface.nxRowRecognition](modules/surface.nxRowRecognition/README.md) | No description in the file yet; it exports providerName, rowIdentity, recognitionStep (interface state and behavior). | neyvia |
| [surface.nxRowStanding](modules/surface.nxRowStanding/README.md) | How a chat stands, as the end of its row says it: at most one word and one time. | neyvia |
| [surface.nxRowTitle](modules/surface.nxRowTitle/README.md) | "Neyvia-Dogfood · calm-overview": the part after the last " · " is what tells sibling chats apart, so a narrow row shortens the project in front and keeps that part (the full title stays in the tooltip). | neyvia |
| [surface.nxRowTravel](modules/surface.nxRowTravel/README.md) | Home's rows keep their identity: a chat that goes from Working to Needs you, or ends, travels to its new place and its neighbours close up after it, so nothing jumps. | neyvia |
| [surface.nxRsiHistory](modules/surface.NxRsiHistory/README.md) | What got better (NxRsiHistory.jsx): one closed line at the foot of a chat, opened only while a change waits for you. | neyvia |
| [surface.nxRunBoard](modules/surface.NxRunBoard/README.md) | Who's on it (NxRunBoard.jsx) is built from NxPage. | neyvia |
| [surface.nxRunChip](modules/surface.NxRunChip/README.md) | Who answers: the button on the message box, and the settings that open from it (NxRunChip.jsx). | neyvia |
| [surface.nxRunChipModel](modules/surface.nxRunChipModel/README.md) | A model nobody picked is the agent's own choice: the box names the agent, not "Provider default". | neyvia |
| [surface.nxRunDeck](modules/surface.NxRunDeck/README.md) | Who's on it (NxRunDeck.jsx), the images after a step in the chat, LAYA marks, and the live output pane (NxLivePreview.jsx). | neyvia |
| [surface.nxRunStrip](modules/surface.NxRunStrip/README.md) | Styles nxRunStrip with Neyvia's shared theme tokens. | neyvia |
| [surface.nxRunViewApi](modules/surface.nxRunViewApi/README.md) | One read of a chat's run view (connected_session_run_view_command) shared by every surface that shows it: the chat's run deck, the images after each step and the live preview pane. | neyvia |
| [surface.nxRunViewModel](modules/surface.nxRunViewModel/README.md) | The chat screen's view of a run (connected_session_run_view_command): every sub-agent of any harness, the images the chat and its sub-agents made or looked at, the newest viewable output, and LAYA use. | neyvia-core |
| [surface.nxRuntimeModel](modules/surface.nxRuntimeModel/README.md) | The Runtime page's rows: the harness catalog (get_harness_catalog_command: found, version, readiness, sign-in) joined with the live matrix (GET /api/ui/runtime: connected adapter, what it can do, models, owner ceilings). | connections |
| [surface.nxScreenControlPolicy](modules/surface.NxScreenControlPolicy/README.md) | Styles nxScreenControlPolicy with Neyvia's shared theme tokens. | neyvia |
| [surface.nxSearchCoverageModel](modules/surface.nxSearchCoverageModel/README.md) | What a message search could and could not read, in words for the person who searched. | neyvia |
| [surface.nxSentMessages](modules/surface.nxSentMessages/README.md) | The newest user-shaped row may be a helper, a pending correction, or a picture that a text-only retry would omit. | neyvia |
| [surface.nxServiceAuth](modules/surface.nxServiceAuth/README.md) | The desktop app's page (http://tauri.localhost) is another site than the PC service (http://127.0.0.1:47881), so its webview never sends the service's SameSite=Lax session cookie and every service call answered 401. | neyvia |
| [surface.nxServiceFetch](modules/surface.nxServiceFetch/README.md) | Connection recovery only. | neyvia |
| [surface.nxSessionBar](modules/surface.nxSessionBar/README.md) | What the chat's bar holds: its name, one state, then one menu and the side panel. | neyvia |
| [surface.nxSessionChecks](modules/surface.nxSessionChecks/README.md) | Only automation request metadata marks a check; chat titles never do. | neyvia |
| [surface.nxSessions](modules/surface.nxSessions/README.md) | Watch together (NxSessionsPane): one tile per running chat, its last lines moving as it writes. | neyvia |
| [surface.nxSettings](modules/surface.NxSettings/README.md) | Settings (NxSettings.jsx) on the page kit: the groups on the left, the group's rows on the right, one left edge each. | neyvia |
| [surface.nxSettingsApi](modules/surface.nxSettingsApi/README.md) | Canonical Settings (plan 15 T11). | outputs |
| [surface.nxSettingsIndex](modules/surface.nxSettingsIndex/README.md) | Every setting Neyvia has and the one place it lives, so Settings draws its groups from here, its search finds anything, and Ctrl+K finds the same things (settingsForSwitcher). | settings |
| [surface.nxSettingsInline](modules/surface.NxSettingsInline/README.md) | Settings that live where they are used (NxSettingsInline): the + menu's "Show in chats" row. | neyvia |
| [surface.nxSettingsOpen](modules/surface.nxSettingsOpen/README.md) | Going to a setting. | neyvia |
| [surface.nxShell](modules/surface.NxShell/README.md) | Control UI components. | design |
| [surface.nxShellLauncher](modules/surface.nxShellLauncher/README.md) | What the switcher (Ctrl K) offers besides apps and chats, and what each action does. | onboarding |
| [surface.nxShellObserve](modules/surface.nxShellObserve/README.md) | Observe the mounted shell after React commits, including async app loads. | design |
| [surface.nxSideLine](modules/surface.NxSideLine/README.md) | Which side a page or app is on and who drives it (plan 41 L4): one quiet line, theme tokens only. | neyvia |
| [surface.nxSidebar](modules/surface.NxSidebar/README.md) | ---------- the frame's left column ---------- One left edge for everything: marks and icons in a 20 px column at --nx-side-edge, words on the next edge. | neyvia |
| [surface.nxSidebarModel](modules/surface.nxSidebarModel/README.md) | Sidebar grouping and cleanup rules (plan 07 §4). | neyvia |
| [surface.nxSidebarObserve](modules/surface.nxSidebarObserve/README.md) | What the PC read in each chat's transcript (plan 15 T7, sidebar.state): its lane (Images / Quick / Other), the agents it started, and the hover preview. | neyvia |
| [surface.nxSidebarRows](modules/surface.nxSidebarRows/README.md) | The chat list and the agents overview are two readings of one chat, taken at different moments. | neyvia-core |
| [surface.nxSlashMenu](modules/surface.NxSlashMenu/README.md) | Slash commands above the composer (NxSlashMenu.jsx). | neyvia |
| [surface.nxSlashModel](modules/surface.nxSlashModel/README.md) | The composer's slash commands: typing "/" lists the chat's actions (the same ones the + menu holds), each with what it does in one line, so the bar needs fewer buttons. | neyvia |
| [surface.nxSlashPickerModel](modules/surface.nxSlashPickerModel/README.md) | Slash pickers: "/theme", "/model", "/font"… open a row of choices above the chat box. | neyvia |
| [surface.nxSlashPickers](modules/surface.nxSlashPickers/README.md) | Every slash picker and the slash commands that open a screen. | neyvia |
| [surface.nxSpeechSetup](modules/surface.nxSpeechSetup/README.md) | Speech is not set up on the PC: what to say, and the one press that leads to where it can be. | neyvia |
| [surface.nxSpring](modules/surface.nxSpring/README.md) | Motion's existing preset API, backed by the same CSS source of truth as controls and cards. | neyvia |
| [surface.nxStageFocus](modules/surface.nxStageFocus/README.md) | Where the keyboard goes when an app comes up over the chat: where the person goes next, the app's writing area or its list, else its find field. | neyvia |
| [surface.nxStageMenuSlot](modules/surface.nxStageMenuSlot/README.md) | One Menu per screen: an app's own menu (what AppFrame used to draw at the end of its tool line) joins the Menu in the title bar, above where the window goes. | neyvia |
| [surface.nxStageModel](modules/surface.nxStageModel/README.md) | Which window steps aside when a chat is picked (NxShell). | neyvia |
| [surface.nxStaleWork](modules/surface.nxStaleWork/README.md) | How long a "working" chat has gone without a sign of life, in words. | neyvia |
| [surface.nxStartModel](modules/surface.nxStartModel/README.md) | Release QA M16: between Send and the agent's first step a chat said only "Working…", for minutes. | neyvia |
| [surface.nxStillHolds](modules/surface.NxStillHolds/README.md) | Styles nxStillHolds with Neyvia's shared theme tokens. | neyvia |
| [surface.nxStore](modules/surface.nxStore/README.md) | Single client-side store for the control UI. | agents |
| [surface.nxStory](modules/surface.NxStory/README.md) | Styles nxStory with Neyvia's shared theme tokens. | neyvia |
| [surface.nxStoryAccount](modules/surface.nxStoryAccount/README.md) | Revisions come from the server snapshot. | neyvia |
| [surface.nxStoryModel](modules/surface.nxStoryModel/README.md) | The same request and seek rules used by the rendered Story pane. | neyvia |
| [surface.nxStorySummary](modules/surface.NxStorySummary/README.md) | Styles nxStorySummary with Neyvia's shared theme tokens. | neyvia |
| [surface.nxStreamingMarkdown](modules/surface.NxStreamingMarkdown/README.md) | Keep ambiguous trailing syntax out of the DOM until its shape is known. | neyvia |
| [surface.nxSubAgentModel](modules/surface.nxSubAgentModel/README.md) | Sub-agents a chat started, read from the parent's own transcript items (orchestration lives in the chat). | neyvia |
| [surface.nxSubAgentThreads](modules/surface.nxSubAgentThreads/README.md) | A Claude Code sub-agent's own items, read from its sidechain; re-read (only what changed) while it works. | neyvia |
| [surface.nxSubAgents](modules/surface.NxSubAgents/README.md) | Sub-agents inside the chat that started them (NxSubAgents.jsx): one row each, motion only while it works. | neyvia |
| [surface.nxSuggestion](modules/surface.NxSuggestion/README.md) | Suggested-task cards in the chat (NxSuggestion.jsx) and the Night Shift queue (NxNightShiftSuggestions.jsx). | nightshift-loop |
| [surface.nxSuggestionModel](modules/surface.nxSuggestionModel/README.md) | Which transcript tool items are neyvia.suggest calls, and what they say (NxSuggestion.jsx renders them). | nightshift-loop |
| [surface.nxSummaryCadence](modules/surface.nxSummaryCadence/README.md) | Recorded changes wake summary readers, including changes in chats not open here. | neyvia |
| [surface.nxSummaryMeaning](modules/surface.nxSummaryMeaning/README.md) | No description in the file yet; it exports NEEDS_YOU, reportText, unfinished, needsYou (interface state and behavior). | proofs |
| [surface.nxSummarySignals](modules/surface.nxSummarySignals/README.md) | Literal milestone reports only. | neyvia-core |
| [surface.nxSun](modules/surface.nxSun/README.md) | The time-of-day source of the shell (plan 29 THEMES2), as hooks. | neyvia |
| [surface.nxSunModel](modules/surface.nxSunModel/README.md) | The one time-of-day source for the themes (plan 29 THEMES2): where the sun is, which part of the day it is, and what "Follow the sun" shows. | neyvia |
| [surface.nxSurfaceSize](modules/surface.nxSurfaceSize/README.md) | The size of the window an app is drawn in (NxPlacement). | neyvia |
| [surface.nxSwitchedOnApi](modules/surface.nxSwitchedOnApi/README.md) | Re-reads on open, when the overview changes, and every 20 s while the pane is visible. | nightshift-loop |
| [surface.nxSwitchedOnModel](modules/surface.nxSwitchedOnModel/README.md) | What's running › Switched on (plan 37): everything Neyvia keeps on for the person, grouped, in plain words, each with the one control that turns it off. | manage |
| [surface.nxSwitcherModel](modules/surface.nxSwitcherModel/README.md) | The one switcher (Ctrl K): what it shows before a word is typed, and one ranked list for what is typed. | neyvia |
| [surface.nxSystemPrompt](modules/surface.nxSystemPrompt/README.md) | The system prompt picker (NxSystemPromptPicker.jsx): the Prompt chip under a Neyvia chat's box, its popover and the Settings card. | neyvia |
| [surface.nxTalk](modules/surface.nxTalk/README.md) | Talk mode: the Talk button beside the mic and its calm status strip above the box. | neyvia |
| [surface.nxTaskAttention](modules/surface.nxTaskAttention/README.md) | Sidebar, bell and Task history resolve the same transcript-backed facts. | neyvia |
| [surface.nxTaskHistoryModel](modules/surface.nxTaskHistoryModel/README.md) | Locate the checked moment in the current history. | neyvia |
| [surface.nxTeam](modules/surface.nxTeam/README.md) | A live team inside the chat (NxTeamCard.jsx) and its captures beside it (NxTeamPane.jsx). | neyvia |
| [surface.nxTeamApi](modules/surface.nxTeamApi/README.md) | Live teams (src/grant_agent/team_room.py, team_tools.py): GET/POST /api/ui/team for the in-chat Team card and the Team pane. | neyvia |
| [surface.nxTex](modules/surface.nxTex/README.md) | LaTeX as people and models write it, made ready for KaTeX: the commands KaTeX does not know, definitions, labels and numbers. | neyvia |
| [surface.nxThemeRegistry](modules/surface.nxThemeRegistry/README.md) | The one list of themes. | neyvia |
| [surface.nxThemes](modules/surface.nxThemes/README.md) | The themes of the control UI (the list lives in nxThemeRegistry.js; add a theme there and below). | design |
| [surface.nxThreadActivityModel](modules/surface.nxThreadActivityModel/README.md) | Neyvia's stop gate on a chat row (N4, claude_code_host.send_back_item): it sent the turn back with list items still open, or it gave up at its limit and the turn ended unproven. | neyvia-core |
| [surface.nxThreadCache](modules/surface.nxThreadCache/README.md) | The last page of each chat this browser showed, kept in IndexedDB so opening it again (after a reload, a desktop restart, or while the PC is busy answering other requests) shows its newest messages at once while the real read catches up. | neyvia |
| [surface.nxThreadGroups](modules/surface.nxThreadGroups/README.md) | Everything between two messages is one line of steps (NxThread ToolGroup): calls, changes, the thinking around them and what the agent said it needed. | neyvia |
| [surface.nxThreadScroll](modules/surface.nxThreadScroll/README.md) | A shorter viewport or shrinking content can clamp scrollTop without input. | neyvia |
| [surface.nxTimerModel](modules/surface.nxTimerModel/README.md) | No description in the file yet; it exports timerDuration, timerReading (interface state and behavior). | neyvia |
| [surface.nxTimers](modules/surface.NxTimers/README.md) | Styles nxTimers with Neyvia's shared theme tokens. | neyvia |
| [surface.nxToastPlace](modules/surface.nxToastPlace/README.md) | Where a notice stands: the first of three places in which it lies over nothing a person can press. | neyvia |
| [surface.nxToday](modules/surface.nxToday/README.md) | Files changed today (NxTodayCard, inside Activity). | neyvia |
| [surface.nxTogetherApi](modules/surface.nxTogetherApi/README.md) | Every team on this PC in one place: plans (/api/ui/missions), goals a planner splits (conductor_*) and helpers on their own copies (/api/ui/parallel). | neyvia |
| [surface.nxTogetherFixture](modules/surface.nxTogetherFixture/README.md) | Made-up teams for looking at the screen (`?fixtures=1&work=all / empty / planning / ready / working / needs / paused / finished / failed / long` under `vite dev`). | neyvia |
| [surface.nxTogetherModel](modules/surface.nxTogetherModel/README.md) | Several agents on one goal, whoever runs them. | neyvia |
| [surface.nxTokens](modules/surface.nxTokens/README.md) | Neyvia control UI tokens, scoped to the new shell (.nx): type, radii, motion, state names and sizes. | design |
| [surface.nxToolFriction](modules/surface.NxToolFriction/README.md) | Styles nxToolFriction with Neyvia's shared theme tokens. | neyvia |
| [surface.nxToolScreens](modules/surface.NxToolScreens/README.md) | The tool screens (NxToolScreens). | neyvia |
| [surface.nxToolShared](modules/surface.nxToolShared/README.md) | The one style the tool screens still share: the skip link. | neyvia |
| [surface.nxTouch](modules/surface.nxTouch/README.md) | Touch comfort. | design |
| [surface.nxTrail](modules/surface.nxTrail/README.md) | Where you were. | neyvia |
| [surface.nxTransparencyModel](modules/surface.nxTransparencyModel/README.md) | Provider-independent presentation of the canonical connected-session items. | agents |
| [surface.nxTree](modules/surface.nxTree/README.md) | The growing tree: Neyvia's "working" animation (07 §2: agents are growth). | neyvia |
| [surface.nxTurnControl](modules/surface.nxTurnControl/README.md) | Keep a terminal error once, with its retry control still available. | neyvia |
| [surface.nxTurnMessages](modules/surface.nxTurnMessages/README.md) | Explicit message semantics; old provider transcripts keep their existing presentation. | neyvia |
| [surface.nxTurnSummary](modules/surface.NxTurnSummary/README.md) | Files Neyvia's own folder scan saw change in the turn's last round (turn_loop.py), shell writes included. | neyvia |
| [surface.nxUsage](modules/surface.NxUsage/README.md) | Usage (NxUsage.jsx): the plans and their bars, a few figures, one chart, one table. | neyvia |
| [surface.nxUsageModel](modules/surface.nxUsageModel/README.md) | Usage pane model: formatting and shaping for GET /api/ui/usage. | design |
| [surface.nxVisibleState](modules/surface.nxVisibleState/README.md) | Small, content-free renderer feedback for every tool surface. | neyvia |
| [surface.nxVisibleStream](modules/surface.nxVisibleStream/README.md) | Tabs on the same origin share a small connection pool. | neyvia |
| [surface.nxVoice](modules/surface.NxVoice/README.md) | Voice control card (above the strip) and the "Keyboard and voice" sheet. | neyvia |
| [surface.nxWarmChat](modules/surface.nxWarmChat/README.md) | A chat starts loading when someone reaches for it, not when the click lands: a mouse resting on its row, the keyboard on it, or the press itself on a touch screen. | neyvia |
| [surface.nxWebLinks](modules/surface.nxWebLinks/README.md) | The desktop app's window has no tabs: a link that asks for a new one did nothing. | neyvia |
| [surface.nxWhen](modules/surface.nxWhen/README.md) | Every time on screen is written here, the way a person says it. | neyvia |
| [surface.nxWindowDrafts](modules/surface.nxWindowDrafts/README.md) | Unsent words, kept per window and shared between windows. | neyvia |
| [surface.nxWork](modules/surface.NxWork/README.md) | "Work on its own" (NxWork): the box work is handed over in, teams and their helpers, the list for later. | neyvia |
| [surface.nxWorkModel](modules/surface.nxWorkModel/README.md) | Pieces of work in the Agents overview (3 Dec 2026, plan 47 with seven tracks at once): a lead chat with the helper and linked chats it started under one heading, each row with its remaining time and finish clock, what it waits on, and a war | neyvia |
| [surface.nxWorkPlace](modules/surface.nxWorkPlace/README.md) | Where "Work on its own" opens. | neyvia |
| [surface.nxWorkStatus](modules/surface.NxWorkStatus/README.md) | Styles nxWorkStatus with Neyvia's shared theme tokens. | neyvia |
| [surface.nxWorkflow](modules/surface.NxWorkflow/README.md) | Workflows (NxWorkflow.jsx): the draft card, the run above the composer and the switch. | neyvia |
| [surface.nxWorkflowModel](modules/surface.nxWorkflowModel/README.md) | Workflows (plan 33 T8): a reusable one-click pipeline drafted in plain words, run with a check per step, retried, resumed, kept in the library, scheduled or handed to Night Shift. | neyvia-core |
| [surface.nxWorkspace](modules/surface.nxWorkspace/README.md) | Workspace panel (NxWorkspacePanel and friends). | neyvia |
| [surface.nxWorkspaceHooks](modules/surface.nxWorkspaceHooks/README.md) | Last good picture per chat, so switching between the Workspace and Details tabs (or reopening the panel) shows something at once and refreshes quietly. | neyvia |
| [surface.nxWorkspaceModel](modules/surface.nxWorkspaceModel/README.md) | Pure helpers for the Workspace panel. | neyvia |
| [surface.pollingModel](modules/surface.pollingModel/README.md) | One scheduler for every UI poll that has no push channel yet (EFF, token and request waste). | neyvia |
| [surface.promptFileImport](modules/surface.promptFileImport/README.md) | No description in the file yet; it exports MAX_PROMPT_CHARACTERS, MAX_PROMPT_FILE_BYTES (interface state and behavior). | neyvia |
| [surface.proofsBViewContracts](modules/surface.proofsBViewContracts/README.md) | The view consumed by JSX is checked on every real HarnessesSurface render. | proofs-b-browser |
| [surface.providerMark](modules/surface.ProviderMark/README.md) | Provider marks (ProviderMark.jsx). | neyvia |
| [surface.providerMarkModel](modules/surface.providerMarkModel/README.md) | Turns a registry entry into a small SVG element tree. | design |
| [surface.providerMarksData](modules/surface.providerMarksData/README.md) | Provider and integration marks for the Neyvia control UI, as plain vector data. | design |
| [surface.providerModelCatalog](modules/surface.providerModelCatalog/README.md) | No description in the file yet; it exports OPENCODE_GO_CATALOG_SOURCE, OPENCODE_GO_CATALOG_CHECKED_AT, MANAGED_CLI_CATALOG_CHECKED_AT, ASTRA_CATALOG_CHECKED_AT (interface state and behavior). | neyvia |
| [surface.secondlook.SecondLook](modules/surface.secondlook.SecondLook/README.md) | No description in the file yet; it exports SecondLookNote (interface controls). | neyvia |
| [surface.secondlook.secondLook](modules/surface.secondlook.SecondLook/README.md) | Styles secondLook with Neyvia's shared theme tokens. | neyvia |
| [surface.transcriptVisibility](modules/surface.transcriptVisibility/README.md) | Which transcript turns are real enough to show the user. | agents |
| [surface.useFrameImage](modules/surface.useFrameImage/README.md) | No description in the file yet; it exports useFrameImage (interface state and behavior). | neyvia |
| [surface.useGameDevReceipts](modules/surface.useGameDevReceipts/README.md) | Every action from this screen and its receipt, newest first, per session. | neyvia |
| [surface.useHistoryRecording](modules/surface.useHistoryRecording/README.md) | No description in the file yet; it exports useHistoryRecording (interface state and behavior). | neyvia |
| [surface.usePoller](modules/surface.usePoller/README.md) | Poll `run` while `enabled`. | neyvia |
| [surface.useTypingPrepare](modules/surface.useTypingPrepare/README.md) | While the person types (plan 40 #34): one quiet request per typing pause asks this PC to keep the chat's project warm and read the files the draft names (typing_prepare.py). | neyvia-core |
| [surface.useWatchRegion](modules/surface.useWatchRegion/README.md) | No description in the file yet; it exports normalizedRegion, useWatchRegion (interface state and behavior). | computer-use |
| [surface.workspaceModel](modules/surface.workspaceModel/README.md) | No description in the file yet; it exports WORKSPACE_SURFACES, WORKSPACE_SURFACE_IDS, AGENT_STATUS_DEFINITIONS, ROUTE_ROLE_OPTIONS (interface state and behavior). | agents |
| [surface.workspaceToolAccess](modules/surface.workspaceToolAccess/README.md) | No description in the file yet; it exports WORKSPACE_PERMISSION_MODES, WORKSPACE_PERMISSION_STORAGE_KEY, normalizeWorkspacePermissionMode, workspacePermissionAllowsTools (interface state and behavior). | workspace |
| [template.latex.neyvia-study.examples.course-example](modules/template.latex.neyvia-study.examples.course-example/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.latex.neyvia-study.examples.sheet-example](modules/template.latex.neyvia-study.examples.sheet-example/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.latex.neyvia-study.fonts.Inter-ExtraBold](modules/template.latex.neyvia-study.fonts.Inter-ExtraBold/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.latex.neyvia-study.fonts.Inter-ExtraBoldItalic](modules/template.latex.neyvia-study.fonts.Inter-ExtraBoldItalic/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.latex.neyvia-study.fonts.Inter-Italic](modules/template.latex.neyvia-study.fonts.Inter-Italic/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.latex.neyvia-study.fonts.Inter-Regular](modules/template.latex.neyvia-study.fonts.Inter-Regular/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.latex.neyvia-study.neyvia-study](modules/template.latex.neyvia-study.neyvia-study/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.latex.neyvia-study.ports.la-course-ch1](modules/template.latex.neyvia-study.ports.la-course-ch1/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.latex.neyvia-study.ports.la-sheet-ch1](modules/template.latex.neyvia-study.ports.la-sheet-ch1/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.neyvia-app.host-contract](modules/template.neyvia-app.host-contract/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.neyvia-app.manual](modules/template.neyvia-app.manual/README.md) | Shared Neyvia SDK app | neyvia |
| [template.neyvia-app.neyvia.app](modules/template.neyvia-app.neyvia.app/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.neyvia-app.www.app](modules/template.neyvia-app.www.app/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.neyvia-app.www.index](modules/template.neyvia-app.www.index/README.md) | My Neyvia app | neyvia |
| [template.neyvia-module.greeting](modules/template.neyvia-module.greeting/README.md) | Example optional mod: deterministic personal greeting, without side effects. | neyvia |
| [template.neyvia-module.host-contract](modules/template.neyvia-module.host-contract/README.md) | Data in the neyvia.source-contracts.v1 format. | neyvia |
| [template.neyvia-module.manual](modules/template.neyvia-module.manual/README.md) | No description in the file yet (a template file); see the neyvia manual. | neyvia |
| [template.neyvia-module.neyvia.module](modules/template.neyvia-module.neyvia.module/README.md) | Build a personal greeting through a small agent-callable optional mod. | neyvia |
| [tool.card-console.server](modules/tool.card-console.server/README.md) | Card Console -- read-only bench dashboard for NFC/RFID hardware. | neyvia |
| [tool.card-console.static.app](modules/tool.card-console.static.app/README.md) | Card Console front end -- read-only bench dashboard. | neyvia |
| [tool.card-console.static.index](modules/tool.card-console.static.index/README.md) | Card Console | neyvia |
| [tool.card-console.static.styles](modules/tool.card-console.static.styles/README.md) | Styles styles with Neyvia's shared theme tokens. | neyvia |
| [tool.cua-driver-win.NativeWorker](modules/tool.cua-driver-win.NativeWorker/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.cua-driver-win.c1-probe](modules/tool.cua-driver-win.c1-probe/README.md) | Real disposable application for native actions and protection refusals. | neyvia |
| [tool.cua-driver-win.driver](modules/tool.cua-driver-win.driver/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.cua-driver-win.json-host](modules/tool.cua-driver-win.json-host/README.md) | Hidden JSONL host for the Windows UI Automation worker. | neyvia |
| [tool.cua-driver-win.parked-hook](modules/tool.cua-driver-win.parked-hook/README.md) | Previsibility containment for job-owned, non-brokered x64 Windows processes. | neyvia |
| [tool.cua-driver-win.parked-probe](modules/tool.cua-driver-win.parked-probe/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.cua-driver-win.probe](modules/tool.cua-driver-win.probe/README.md) | Disposable native app for the real build -> launch -> agent/Paul test loop. | neyvia |
| [tool.cua-driver-win.remote-indicator](modules/tool.cua-driver-win.remote-indicator/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.cua-driver-win.remote-probe](modules/tool.cua-driver-win.remote-probe/README.md) | Disposable real native app, never substituted for Zen/other product proof. | neyvia |
| [tool.cua-driver-win.stdio-host](modules/tool.cua-driver-win.stdio-host/README.md) | GUI-subsystem host prevents console allocation, while retaining real MCP pipes. | neyvia |
| [tool.dictation_stream_timeline](modules/tool.dictation_stream_timeline/README.md) | Feed a recorded 16 kHz mono WAV through Neyvia's dictation stream as if it were a live microphone and print | neyvia |
| [tool.earshot.cuda](modules/tool.earshot.cuda/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.earshot.cuda-1.0](modules/tool.earshot.cuda-1.0/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.earshot.setup](modules/tool.earshot.setup/README.md) | Part of soundcraft: SoundCraft audio editor: narrate a script, mix voice over music, master loudness (LUFS, true peak), bounce WAV. | soundcraft |
| [tool.laya.bench.floor](modules/tool.laya.bench.floor/README.md) | Data in the neyvia.laya-floor@1 format. | neyvia |
| [tool.laya.bench.instant_replay](modules/tool.laya.bench.instant_replay/README.md) | What do instant lessons answer, and is it right? Made-up cases with known answers go through the app's own lesson store. | neyvia |
| [tool.laya.bench.memory_replay](modules/tool.laya.bench.memory_replay/README.md) | How often does LAYA's memory answer with confidence, and how often is that answer wrong? | neyvia |
| [tool.laya.bench.model_bench](modules/tool.laya.bench.model_bench/README.md) | Accuracy, calibration, abstention, speed and memory of LAYA's small model on two public benchmarks. | neyvia |
| [tool.laya.build_route_vocab](modules/tool.laya.build_route_vocab/README.md) | Build the words by which LAYA proposes a manual for a request, from the manuals that ship. | neyvia |
| [tool.laya.calibration-base](modules/tool.laya.calibration-base/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.laya.capabilities.component-notes](modules/tool.laya.capabilities.component-notes/README.md) | Data in the neyvia.laya.component-notes.v1 format. | neyvia |
| [tool.laya.capabilities.components](modules/tool.laya.capabilities.components/README.md) | Data in the neyvia.laya.sparse-prototypes.v1 format. | neyvia |
| [tool.laya.capabilities.layout-head](modules/tool.laya.capabilities.layout-head/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.laya.capabilities.manual-router](modules/tool.laya.capabilities.manual-router/README.md) | Data in the neyvia.laya.lesson-words.v1 format. | neyvia |
| [tool.laya.laya.__init__](modules/tool.laya.laya.__init__/README.md) | Laya: Fast, non-autoregressive System 1 decision engine with calibrated probabilities. | neyvia |
| [tool.laya.laya.agent](modules/tool.laya.laya.agent/README.md) | High-level inference runtime for laya System 1 decision models. | neyvia |
| [tool.laya.laya.common](modules/tool.laya.laya.common/README.md) | Core model architecture, token sequence construction, and confidence estimation for laya. | neyvia |
| [tool.laya.laya.email](modules/tool.laya.laya.email/README.md) | Email utilities for cleaning and structuring email inputs in laya. | neyvia |
| [tool.laya.laya.lang](modules/tool.laya.laya.lang/README.md) | Dependency-free language/script detection used to route between Laya checkpoints. | neyvia |
| [tool.laya.laya.presets](modules/tool.laya.laya.presets/README.md) | Ready-to-use question presets for common production decision workflows. | neyvia |
| [tool.laya.laya.router](modules/tool.laya.laya.router/README.md) | Route a request to the Laya checkpoint best suited to it. | neyvia |
| [tool.laya.laya_system1.__init__](modules/tool.laya.laya_system1.__init__/README.md) | Local, frozen-weight LAYA typed decisions and scoped instant adaptation. | neyvia |
| [tool.laya.laya_system1.bpe](modules/tool.laya.laya_system1.bpe/README.md) | Read the frozen tokenizer.json with whichever engine this Python already has. | neyvia |
| [tool.laya.laya_system1.contracts](modules/tool.laya.laya_system1.contracts/README.md) | Versioned typed decisions and an injectable T20 hook; no app dependencies. | neyvia |
| [tool.laya.laya_system1.files](modules/tool.laya.laya_system1.files/README.md) | The files of a small LAYA model: find them, and prove they are the recorded ones. | neyvia |
| [tool.laya.laya_system1.memory](modules/tool.laya.laya_system1.memory/README.md) | Verified corrections: what LAYA was taught, and when a taught answer may be used again. | neyvia |
| [tool.laya.laya_system1.runtime](modules/tool.laya.laya_system1.runtime/README.md) | The larger English LAYA transformer (optional, needs torch): prepared frozen inference. | neyvia |
| [tool.laya.laya_system1.service](modules/tool.laya.laya_system1.service/README.md) | Local System One HTTP service. Frozen model predictions plus reversible memory. | neyvia |
| [tool.laya.laya_system1.small](modules/tool.laya.laya_system1.small/README.md) | LAYA's small CPU model: 48,257 trained numbers on top of a frozen word table. No torch, no download, no GPU. | neyvia |
| [tool.laya.model_pack](modules/tool.laya.model_pack/README.md) | Make, check and install the pack with LAYA's small model (17 MB of data, no code). | neyvia |
| [tool.laya.models](modules/tool.laya.models/README.md) | Data in the neyvia.laya-models@1 format. | neyvia |
| [tool.laya.route_vocab](modules/tool.laya.route_vocab/README.md) | Data in the neyvia.laya.route-vocab.v2 format. | neyvia |
| [tool.laya.weights.laya-small-g3-c2.embedding](modules/tool.laya.weights.laya-small-g3-c2.embedding/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.laya.weights.laya-small-g3-c2.head](modules/tool.laya.weights.laya-small-g3-c2.head/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.laya.weights.laya-small-g3-c2.model](modules/tool.laya.weights.laya-small-g3-c2.model/README.md) | Data in the neyvia.laya-small@1 format. | neyvia |
| [tool.laya.weights.laya-small-g3-c2.tokenizer](modules/tool.laya.weights.laya-small-g3-c2.tokenizer/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [tool.neyvia-iroh-cache.Cargo](modules/tool.neyvia-iroh-cache.Cargo/README.md) | Neyvia's allowlisted Iroh blob-transfer sidecar | neyvia |
| [tool.neyvia-iroh-cache.src.main](modules/tool.neyvia-iroh-cache.src.main/README.md) | No description in the file yet (a tool file); see the neyvia manual. | neyvia |
| [vectorcraft](modules/vectorcraft/README.md) | Agent-usable VectorCraft (ArtCraft/storytold, an Illustrator-style vector editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | vectorcraft |
| [web.basePackGate](modules/web.basePackGate/README.md) | First launch runs through native IPC, without Python or a PC service. | neyvia |
| [web.main](modules/web.main/README.md) | No description in the file yet (a web file); see the neyvia manual. | neyvia |
| [web.notificationNavigation](modules/web.notificationNavigation/README.md) | A notification was pressed, and its worker asks this window to go there. | neyvia |
| [web.phoneInstall](modules/web.phoneInstall/README.md) | Capture Chrome's one-use install event before the deferred workspace loads. | neyvia |
| [web.phoneRouting](modules/web.phoneRouting/README.md) | A frame is permanently bound to one PC. | neyvia |
| [web.pwa](modules/web.pwa/README.md) | No description in the file yet (a web file); see the neyvia manual. | neyvia |
| [web.workspace](modules/web.workspace/README.md) | No description in the file yet (a web file); see the neyvia manual. | neyvia |
| [wordcraft](modules/wordcraft/README.md) | Agent-usable WordCraft (ArtCraft/storytold, a Word-style word processor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia. | wordcraft |

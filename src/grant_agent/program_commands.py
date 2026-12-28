"""What a program with the person's sign-in may use.

Every program of this account can sign in to this PC's service (/api/auth/local-session), also a script an agent wrote or
was talked into. It is not the person: their own window and phone say so in headers a page cannot leave out
(neyvia_browser.from_person). For such a program every command and every address that takes something in is decided here
once. What is not named here is refused, so a new command is the person's until someone decides otherwise;
tests/test_release_r5_hostile_content_2.py fails while a command has no decision.

The same action has a tool for chats: a command here goes no further than what a chat may do with that tool
(native_access.harness_mutation_tools). local_caller.decides_for_person still looks at the arguments of the allowed ones.
"""
from __future__ import annotations

from typing import Any


def _commands(text: str) -> frozenset[str]:
    return frozenset(name + "_command" for name in text.split())


# It only tells: state, lists, one saved thing, a check, or a plan that nothing carries out.
_READS = _commands("""
    accounts_list approval_modes artifact_get artifact_list check_module_marketplace_toolchain_updates cli_catalog
    cli_catalog_recommend cli_installer_status compile_chatgpt_presentation_prompt compile_model_tool_belt
    compile_openai_tool_belt components_status conductor_get conductor_list connected_agents_dashboard connected_app_auth
    connected_chrome_status connected_events_poll connected_folder_route connected_folders connected_github_repos
    connected_judge_ledger connected_limits connected_network_chats connected_provider_options connected_session_context
    connected_session_file_diff connected_session_media connected_session_read connected_session_report_cards
    connected_session_run_view connected_session_story connected_session_tool_output connected_session_turn_activity
    connected_session_workspace connected_sessions_list connected_subagent_read describe_authored_tool describe_capability
    describe_mcp_tool describe_runtime_composition describe_tool_suite dictation_status evaluate_gpu_policy
    evaluate_security_action
    get_active_module_context get_agent_chat_run_status get_agent_chat_stream get_agent_collaboration
    get_agent_prompt_library get_antigravity_signin_status get_app_factory_catalog get_app_factory_job
    get_application_surface_catalog get_application_surface_status get_archived_neyvia_conversations
    get_capability_artifact_lineage get_capability_evolution get_capability_os_snapshot get_capability_run
    get_capability_ui_contract get_communication_fabric get_connected_app_chat_run get_connected_app_window
    get_connected_apps_snapshot get_connected_devices get_context_import get_context_import_sources
    get_control_room_mission_detail get_control_room_mission_events get_control_room_snapshot get_control_room_summary
    get_control_room_workspace_action_receipt get_conversation_session_state get_conversation_state get_deep_benchmark_lab
    get_deep_benchmark_run get_efficient_workflow get_encrypted_chat_accounts get_encrypted_chat_compatibility
    get_encrypted_chat_history get_encrypted_chat_lifecycle get_experimental_systems get_external_chat get_external_chats
    get_folder_sync_compatibility get_folder_sync_events get_folder_sync_health get_google_gemini_oauth_status
    get_harness_batch get_harness_catalog get_harness_comparison get_harness_instruction get_harness_job
    get_harness_runtime_inspection get_hermes_anthropic_auth_status get_hermes_subscription_status get_html_site_benchmark
    get_installed_module_catalog get_integration_readiness get_ios_studio_status get_mcp_broker_snapshot
    get_mesh_enrollment_trust get_mesh_migration_plan get_mesh_service_catalog get_mesh_snapshot
    get_minimax_openclaw_auth_status get_mission_continuity get_mission_operator_update get_model_catalog
    get_model_tool_feedback get_module_marketplace_browse get_module_marketplace_toolchain get_nas_deploy_readiness
    get_nas_storage_pressure get_native_tool_catalog get_nearby_active_transfer get_nearby_receiver_sidecar_status
    get_nearby_send_compatibility get_nearby_transfer_history get_neyvia_application_registry get_neyvia_attention_inbox
    get_neyvia_conversation get_neyvia_conversation_deletion_snapshot get_neyvia_conversations get_neyvia_dynamic_graph
    get_neyvia_dynamic_plan get_neyvia_semantic_objects get_ntfy_status get_openai_codex_oauth_session
    get_openai_codex_oauth_status get_openrouter_oauth_status get_operator_preferences get_p2p_cache_compatibility
    get_p2p_cache_stats get_p2p_provider_receipts get_p2p_provider_status get_progressive_setup get_provider_auth_queue
    get_provider_model_catalog get_provider_secret_presence get_real_agent_runtime_proof_status
    get_runtime_capability_inventory get_runtime_invocation_readiness get_runtime_invocation_registry
    get_secret_broker_audit get_secret_broker_compatibility get_secret_handle_catalog get_secret_revocation_status
    get_security_runtime_audit get_skill_library get_task_continuity get_web_push_status get_workspace_intelligence
    has_telegram_bot_token image_playground_readiness impact_map inspect_codex_import inspect_communication_archive
    inspect_managed_cli_runtime inspect_module_package inspect_skill_import lesson_list list_agent_questions
    list_authored_tools list_computer_use_twins list_connected_app_windows list_context_imports list_efficient_workflows
    list_harness_batches list_harness_jobs list_workspace_directory load_context_import marketplace_github_resolve_release
    marketplace_github_update_check modules_get modules_list modules_source modules_validate neyvia_packs neyvia_plans
    neyvia_update_apply_status neyvia_update_status onboarding_base_pack_status onboarding_pack_status onboarding_runtimes onboarding_state
    plan_application_surface_launch plan_capability_run plan_encrypted_chat_message plan_encrypted_self_chat
    plan_experimental_system_action plan_folder_sync plan_module_install plan_module_oci_activation plan_nearby_send
    plan_p2p_cache_fetch plan_p2p_cache_import plan_p2p_publication plan_secret_use preview_context_import
    prompt_amplification_get read_context_import read_p2p_cache_text resolve_application_embedding retrieve_neyvia_context
    scan_share_capsule search_authored_tools search_capabilities search_mcp_tools search_tool_suite
    search_workspace_directories settings_background_get settings_get settings_network_check sidebar_preview
    sidebar_receipt sidebar_state source_marketplace_get source_marketplace_list source_marketplace_read
    source_marketplace_updates task_feedback_get validate_application_surface validate_authored_tool
    validate_capability_pack validate_computer_use_twin validate_module_manifest validate_neyvia_application_manifest
    validate_security_scope work_board_list
    evolver_artifact evolver_cycle_status evolver_genome evolver_job evolver_lineage evolver_receipt evolver_state
    scroll_job scroll_receipt scroll_state scroll_stats scroll_validate
""")

# They look at the caller or the arguments themselves: a program gets what a chat gets, or only the part that reads.
_OWN_CHECK = _commands("""
    browser_action browser_annotate browser_call browser_capture browser_decide browser_dom browser_downloads
    browser_evaluate browser_history browser_history_clear browser_observe browser_open browser_permission_answer
    browser_permissions browser_promote browser_reader browser_receipt browser_shield browser_state browser_tab browser_wait
    memory_compaction memory_correct memory_done_before memory_forget memory_inspect memory_ladder memory_list
    memory_project memory_recall memory_remember
    nightshift_accept nightshift_begin nightshift_block nightshift_colleagues nightshift_create nightshift_edit
    nightshift_import nightshift_initiative nightshift_recap nightshift_recap_seen nightshift_recipes nightshift_remove
    nightshift_repair nightshift_reparent nightshift_resources nightshift_scheduler nightshift_start nightshift_stop
    nightshift_suggestions nightshift_summary nightshift_task nightshift_tasks nightshift_tick
    call_native_tool connected_judge_settings connected_live connected_second_look_settings connected_session_options
    neyvia_danger_mode neyvia_update_live rsi_loop standing_permissions tool_corrections
    neyvia_after_task neyvia_agent_starts neyvia_launch neyvia_trusted_folders
""")

# The work an agent does for the person, each with the rights of its chat; the tools for chats do the same.
_AGENT_WORK = _commands("""
    app_open artifact_open artifact_publish work_board_claim work_board_release
    conductor_plan connected_harness_loop connected_judge_checkpoint connected_judge_contest connected_main_chat
    connected_session_checkpoint connected_session_compact connected_session_goal connected_session_mark_seen
    connected_session_new connected_session_prepare connected_session_reclaim connected_session_recover connected_session_send
    connected_session_steer connected_session_stop connected_subagent_message
    apply_control_room_mission_action cancel_agent_chat cancel_harness_batch cancel_harness_job prepare_harness_batch
    quickstart_control_room_mission send_agent_chat send_control_room_mission_follow_up start_control_room_mission
    start_harness_batch start_harness_job
    app_sdk_build app_sdk_describe app_sdk_new app_sdk_preview app_sdk_state app_sdk_toolchain
    gamedev_action gamedev_asset_validate gamedev_hashlink_observe gamedev_mod_create gamedev_mod_inspect gamedev_mod_pack
    gamedev_mod_receipt gamedev_mod_sandbox gamedev_mod_target gamedev_mod_verify gamedev_project_status gamedev_receipt
    gamedev_receipts gamedev_sessions gamedev_setup gamedev_state gamedev_status gamedev_unity_change gamedev_unity_editor
    gamedev_unity_judge gamedev_unity_status gamedev_wait
    lesson_revert prompt_amplify scroll_import scroll_pack scroll_preview scroll_review
    dictation_process dictation_redecode dictation_stream dictation_transcribe
""")

# Documented for programs (sdk.py, docs/FLUXIO_RUNTIME_SDK.md, packages/neyvia-sdk; a sign-in only opens the app's own
# page, where the person finishes it) or sent by Neyvia's own workers (neyvia_time_tools).
_SDK = _commands("""
    connected_app_sign_in neyvia_time_tool observe_application_surface record_delivery_receipt
    register_sdk_application run_runtime_auto_update run_runtime_lane_cycle unregister_sdk_application
""")

PROGRAM_COMMANDS = _READS | _OWN_CHECK | _AGENT_WORK | _SDK

# The person's own. Kept as a list so that a new command shows up as undecided instead of silently landing here.
PERSON_COMMANDS = (
    # Takes an app away from the agent that uses it; a chat ends its own session with its own tool.
    _commands("cua_end") |
    # Installs, updates, removes or switches on something that then runs inside Neyvia or on this PC.
    _commands("""
        activate_installed_module activate_staged_module apply_skill_repair cli_install cli_prepare_action cli_repair
        cli_uninstall cli_update components_install components_remove components_sync components_update disable_module
        install_app_factory_job install_skill_import install_windows_ios_toolchain manage_cli_proxy_api
        materialize_capability_skill neyvia_update_apply neyvia_update_build neyvia_update_preview
        neyvia_update_rollback neyvia_update_switch onboarding_base_pack_pause onboarding_base_pack_start
        onboarding_pack_install repair_browser_dependencies rollback_app_factory_install
        rollback_capability_skill_materialization rollback_module source_marketplace_install source_marketplace_reinstall
        source_marketplace_remove source_marketplace_restore source_marketplace_rollback source_marketplace_set
        source_marketplace_update stage_module_oci_activation
    """)
    # Trust, signatures and what may run unasked.
    | _commands("""
        approve_neyvia_dynamic_plan decide_capability_evolution_trial publish_module_package review_agent_brief
        review_contextual_correction review_module_permissions review_quality_challenge revoke_module_publisher_trust
        set_approval_mode set_host_session_control sign_module_package trust_mcp_server trust_module_publisher
        accept_constellation_outcome conductor_control conductor_review decide_continuity_retry
    """)
    # Accounts, sign-ins and secrets.
    | _commands("""
        accounts_update advance_provider_auth_queue cancel_provider_auth_queue clear_provider_secret clear_telegram_bot_token
        complete_minimax_openclaw_auth complete_openai_codex_oauth connected_app_sign_in_code
        generate_web_push_vapid_config revoke_secret_lease revoke_secret_subject save_provider_secret
        save_telegram_bot_token set_opencode_provider_api_key setup_hermes_subscription skip_provider_auth_queue_item
        start_antigravity_signin start_codex_device_auth start_google_gemini_oauth start_hermes_anthropic_oauth
        start_minimax_openclaw_auth start_openai_codex_oauth start_openrouter_oauth start_provider_auth_queue use_secret
    """)
    # Leaves this PC, reaches another one, or speaks for the person.
    | _commands("""
        advertise_mesh_service answer_agent_question answer_connected_app_chat apply_p2p_publication build_share_capsule
        cancel_connected_app_chat connected_cloud_session connected_playable connected_session_answer
        connected_session_git_action discover_nearby_devices expire_encrypted_chat_sessions fetch_p2p_cache_object
        prepare_encrypted_chat_enrollment probe_ios_builder probe_mesh_peer record_web_push_subscription
        recover_encrypted_chat_account register_communication_account remove_encrypted_chat_device revoke_mesh_service
        scroll_send send_connected_app_chat send_encrypted_chat_message send_nearby_files send_ntfy_notification
        send_telegram_message send_web_push_notification task_feedback_submit
    """)
    # Their settings, chats, folders and the other apps on their screen.
    | _commands("""
        act_connected_app_window append_neyvia_conversation_turn apply_control_room_mission_route
        apply_control_room_workspace_action apply_folder_sync_plan capture_chatgpt_presentation_content
        clear_conversation_state configure_control_room_mission_orchestration connected_chrome_find_elements
        connected_chrome_launch connected_chrome_list_tabs connected_chrome_observe connected_chrome_open_tab
        connected_chrome_stop connected_folder_clone connected_folder_worktree connected_session_folder
        create_neyvia_conversation create_neyvia_question_branch delete_neyvia_conversation delete_neyvia_conversations
        dictation_names dictation_settings export_control_room_data import_capability_run_bundle import_communication_archive
        import_context_selection import_p2p_cache_object onboarding_save open_external_url override_folder_sync
        pause_folder_sync prompt_amplification_edit reopen_neyvia_conversation rescan_folder_sync reset_agent_prompt_library
        resolve_workspace_sync_conflict resolve_workspace_sync_conflict_batch restore_neyvia_conversation resume_folder_sync
        revert_folder_sync save_agent_collaboration save_agent_prompt_library save_conversation_state
        save_harness_instruction save_harness_profile save_ios_builder save_operator_preferences save_windows_ios_config
        save_workspace_profile set_neyvia_conversation_goal_mode set_neyvia_conversation_project
        set_neyvia_conversation_title settings_background_save settings_setup settings_update settle_neyvia_conversation
        sidebar_confirm sidebar_undo snooze_neyvia_conversation thunder_execute_proposal thunder_open_console
        thunder_project_memory thunder_propose_action thunder_read_console thunder_save_project_memory
        update_progressive_setup wake_neyvia_conversation
    """)
    # Starts a longer job, a build or a program, or writes the records those keep. Chats have their own tools for the ones
    # they may use, and no program calls these commands.
    | _commands("""
        adapt_authored_tool app_sdk_action app_sdk_verify attach_verifier_proof benchmark_capability_os
        benchmark_model_tool_routing build_capability_counterfactual_forge build_module_package
        build_neyvia_ecosystem_context_pack build_purple_team_plan call_situation checkpoint_mission_continuity
        close_runtime_invocation conclude_experimental_system create_app_factory_from_materialization create_app_factory_job
        create_capability_evolution_trial create_capability_run create_codex_skill create_deep_benchmark_run
        create_efficient_workflow create_experimental_system create_ios_app create_neyvia_dynamic_children
        create_neyvia_orchestration_plan decompose_neyvia_dynamic_plan design_taste disconnect_capability_adapter_session
        dispatch_computer_use_twin dispatch_computer_use_verification establish_capability_proof_lease evolver_apply
        evolver_cancel evolver_cycle evolver_run export_mission_proof_digest finish_capability_run gamedev_hashlink_run
        gamedev_mod_film gamedev_mod_run heartbeat_capability_adapter_session image_playground_operation
        open_runtime_invocation reap_runtime_invocations record_capability_evolution_evidence record_capability_preview
        record_capability_proof_lease_disposition record_continuity_tool_attempt record_control_room_lane_control
        record_deep_benchmark_result record_experimental_observation record_model_tool_feedback record_neyvia_synthesis
        record_preview_bridge_proof recover_mission_continuity register_capability_adapter_session
        register_capability_artifact relate_capability_artifacts renew_capability_proof_lease request_neyvia_dynamic_plan
        resume_app_factory_job retry_neyvia_agent_node run_authenticated_live_agent_proof run_computer_use_twin
        run_neyvia_orchestration run_runtime_invocation_turn save_authored_tool save_capability_pack save_codex_skill
        save_computer_use_twin save_task_continuity scroll_concepts scroll_generate seal_capability_skill_candidate
        spawn_neyvia_dynamic_children start_app_factory_native_build start_ios_build start_ios_preview stop_ios_preview
        stop_neyvia_orchestration test_app_factory_job transition_neyvia_agent_node update_runtime_invocation
        verify_computer_use_change
    """)
    # The panels' own way to a tool, which takes the caller's word for what was approved. A program calls the same tools
    # through /api/ui/tools/call, /mcp or call_native_tool, where a chat's rules hold.
    | _commands("""
        call_mcp_tool execute_authored_tool execute_capability execute_tool_suite run_model_tool_plan
    """)
)


def program_may(command: str, arguments: Any) -> bool:
    """Whether a program with the person's sign-in may send this command with these arguments."""
    from .local_caller import decides_for_person
    return command in PROGRAM_COMMANDS and not decides_for_person(command, arguments)


# The same for the addresses below /api/ui/, /api/nightshift/ and /api/apps/ that take something in (POST). A GET only tells.
# These look at the caller themselves, are an agent's work, or carry a permission of their own in the address or a header.
PROGRAM_POSTS = frozenset({
    "/api/ui/autopilot", "/api/ui/browser", "/api/ui/browser/runtime", "/api/ui/comments", "/api/ui/connections", "/api/ui/cua",
    "/api/ui/day-summary", "/api/ui/desk", "/api/ui/devices", "/api/ui/files", "/api/ui/harness-mods/session",
    "/api/ui/harness-mods/tool", "/api/ui/claude-code/report", "/api/ui/jbheaven/action", "/api/ui/jbheaven/read",
    "/api/ui/landing-clips", "/api/ui/navigation", "/api/ui/notes", "/api/ui/outputs", "/api/ui/parallel",
    "/api/ui/remote", "/api/ui/tools/call", "/api/ui/tools/preflight", "/api/ui/voice", "/api/ui/voice/round",
    "/api/ui/voice/speak", "/api/ui/workflows", "/api/ui/agentview", "/api/apps/pdf/raster",
})
PROGRAM_POSTS_BELOW = ("/api/ui/agentview/", "/api/ui/claude-code/mod/", "/api/ui/cua/", "/api/ui/mobile-preview/",
                       "/api/ui/remote/", "/api/nightshift/")
# Several actions at one address: the field that names it, and the ones a program may use.
_POST_ACTIONS = {
    "/api/ui/atlas": ("op", "state", {"state", "list", "open", "games"}),
    "/api/ui/changes": ("op", "", {"preview", "recovery"}),
    "/api/ui/harness-mods": ("action", "list", {"list"}),
    "/api/ui/image-studio": ("op", "state", {"state"}),
    "/api/ui/missions": ("operation", "", {"list"}),
    # Files, their unsaved words (file.hold, file.held, file.drop) and typing in a terminal are the person's window's alone.
    "/api/ui/panes": ("op", "", {"terminal.list"}),
    "/api/ui/runtime": ("action", "", {"self-check-fix"}),  # puts back a missing part of Neyvia's own checks
}
# These name a command, in the field and with the beginning given here: the command's own decision counts.
_POST_NAMES_COMMAND = {
    "/api/ui/conductor": ("operation", "list", "conductor_"), "/api/ui/evolver": ("operation", "state", "evolver_"),
    "/api/ui/scroll": ("operation", "state", "scroll_"), "/api/ui/scroll/state": ("operation", "state", "scroll_"),
    "/api/ui/sidebar": ("command", "sidebar_state_command", ""),
}
_POST_DICTATION = "/api/ui/dictation/"
# The person's own: their answers, settings and buttons, and what their window says it shows.
PERSON_POSTS = frozenset({
    "/api/ui/ack", "/api/ui/app-state", "/api/ui/approve", "/api/ui/attention/desktop", "/api/ui/attention/phone-setup",
    "/api/ui/attention/read", "/api/ui/attention/settings", "/api/ui/decline", "/api/ui/laya", "/api/ui/pending-pane",
    "/api/ui/preview", "/api/ui/prove/promises", "/api/ui/reports/read", "/api/ui/settings",
    "/api/ui/settings/setup", "/api/ui/team",
})
# An outside app names the folder it works in here, so it is there already. The tools it calls judge their own paths.
NAMES_ITS_OWN_FOLDER = ("/api/ui/harness-mods", "/api/ui/claude-code/", "/api/ui/tools/")
POSTS_BY_BODY = frozenset({"/api/ui/waiting", *_POST_ACTIONS, *_POST_NAMES_COMMAND})


def program_may_post(path: str, body: Any) -> bool:
    """Whether a program with the person's sign-in may post this to an address of the window."""
    from .local_caller import decides_at
    body = body if isinstance(body, dict) else {}
    if decides_at(path, body):
        return False
    if path in _POST_ACTIONS:
        field, default, allowed = _POST_ACTIONS[path]
        return str(body.get(field) or default) in allowed
    if path in _POST_NAMES_COMMAND:
        field, default, begins = _POST_NAMES_COMMAND[path]
        named = str(body.get(field) or default)
        return program_may(begins + named + "_command" if begins else named, body)
    if path.startswith(_POST_DICTATION):  # the words of a recording; the settings name the program that hears it
        return path.removeprefix(_POST_DICTATION).split("/")[0] in {"process", "redecode", "stream", "transcribe"}
    return path == "/api/ui/waiting" or path in PROGRAM_POSTS or path.startswith(PROGRAM_POSTS_BELOW)


def call_native(root, name: str, arguments: Any, *, nas_root=None, action_id: str = "") -> dict[str, Any]:
    """One native tool for a program with the person's sign-in: the mode, grants and approvals of an outside chat, as
    neyvia_cl.owner_protocol gives them, in the folder the caller named. One call is one intent, so a change gets its own
    action id, as with the doors."""
    from pathlib import Path
    from .native_access import harness_mutation_tools
    from .native_tools import NativeToolRegistry
    from .neyvia_gateway import NeyviaToolGateway
    gateway = NeyviaToolGateway(Path(root), allow_mutations=True, permission_mode="workspace",
                                action_scope="http-program")
    if nas_root:
        gateway.native = NativeToolRegistry(gateway.root, nas_root=nas_root)
    gateway.allowed_mutation_tools = set(harness_mutation_tools(gateway.native._specs))
    answer = gateway._door_call(name, arguments if isinstance(arguments, dict) else {}, action_id)
    if not isinstance(answer, dict):
        return answer
    if answer.get("status") == "mutation_outside_contract":
        return {"tool": name, "ok": False, "status": "person_required",
                "error": "A program may not do this. The person does it in Neyvia's own window or on their phone."}
    if "toolResult" in answer:  # a change: what the tool said, under the name a read has it
        answer = {"tool": name, **answer, "result": answer["toolResult"]}
        del answer["toolResult"]
    return answer

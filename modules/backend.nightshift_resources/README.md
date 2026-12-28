# nightshift_resources

Admission and event-driven limits; cancellation retains the repository lock.

- **Public API:** `Resources`, `Wait`, `allowed_time`, `asks_you`, `disk_hold`, `drive_name`, `folder_free_bytes`, `free_bytes`, `gpu_hold`, `gpu_kept_for`, `heavy_hold`, `memory_hold`, `memory_reading`, `new_swap_bytes`, `one_at_a_time`, `outside_heavy_holders`, `plan_full`, `positive`, `quiet_window`, `ready_gb`, `start_model`, `system_drive`, `task_disk_name`, `validate_policy`, `wait`, `wait_kind`, `window_key`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `efficiency.machine.admission`, `nightshift-loop.machine.admission`, `nightshift.loop.disk-floor`, `nightshift.machine.admission`, `nightshift.org.claude-unknown-paces`, `nightshift.org.machine-admission`, `nightshift.org.plan-reset-resume`, `p22.plan-hold`, `packs.replay.used-left`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_sessions.live_limits](../backend.connected_sessions.live_limits/README.md), [backend.connected_sessions.neyvia_options](../backend.connected_sessions.neyvia_options/README.md), [backend.native_resource_profiles](../backend.native_resource_profiles/README.md), [backend.neyvia_missions](../backend.neyvia_missions/README.md), [backend.neyvia_settings](../backend.neyvia_settings/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift](../backend.nightshift/README.md), [backend.nightshift_usage](../backend.nightshift_usage/README.md), [backend.resource_admission](../backend.resource_admission/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/nightshift_resources.py](../../src/grant_agent/nightshift_resources.py).

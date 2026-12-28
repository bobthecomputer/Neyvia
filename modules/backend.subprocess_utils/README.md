# subprocess_utils

What ``errors="console"`` puts where a program's text is not UTF-8: the letters Windows meant.

- **Public API:** `background_creationflags`, `batch_file_as_line`, `batch_folder`, `capture_bounded_process`, `cli_error_line`, `cmd_folder`, `drive_letter_folder`, `git_executable`, `git_missing`, `git_probe`, `hidden_windows_subprocess_kwargs`, `install_hidden_subprocess_default`, `is_batch_file`, `own_interpreter`, `own_python_path`, `powershell_quoted`, `process_is_alive`, `split_process_command`, `stable_working_path`, `stop_owned_process`, `windows_command_line`, `windows_pid_alive`, `without_apple_install_window`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `cursor.hidden-feedback`, `native.runtime.process-journey`, `proofs-e-wz.hidden-default`, `proofs-e-wz.hidden-options`, `proofs-e-wz.windows-words`, `proofs.scratch-isolation`, `sessions.workspace.cli`.
- **Dependencies:** [backend.cluster](../backend.cluster/README.md), [backend.contract_resources](../backend.contract_resources/README.md), [backend.git_look](../backend.git_look/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.proofs_e_wz](../backend.proofs_e_wz/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/subprocess_utils.py](../../src/grant_agent/subprocess_utils.py).

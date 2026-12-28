"""Start an OpenClaw mission on Windows: choose the agent's model, then hand over the task.

    python -m grant_agent.openclaw_bridge <add the agent> -- <set its model> -- <run the task>

The three used to be one cmd.exe line. cmd reads quotes and line breaks in its own way, so the agent got the first word or
the first line of the task. Here each program is started by itself and gets its arguments as they are.
"""
from __future__ import annotations

import subprocess
import sys

from .subprocess_utils import hidden_windows_subprocess_kwargs, install_hidden_subprocess_default
from .tool_discovery import prompt_argv


def main(argv: list[str] | None = None) -> int:
    rest = list(sys.argv[1:] if argv is None else argv)
    setups = []
    for _ in range(2):
        end = rest.index("--")
        setups.append(rest[:end])
        rest = rest[end + 1:]
    try:
        task = prompt_argv(rest)
        # An agent that is already there cannot be added again; then its model is set.
        if not any(subprocess.run(prompt_argv(setup), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, check=False, **hidden_windows_subprocess_kwargs()).returncode == 0
                   for setup in setups):
            print("OpenClaw could not be set to the chosen model, so the task was not started. Check that OpenClaw knows "
                  "this model, or choose another one.", flush=True)
            return 1
        return subprocess.run(task, stdout=sys.stdout, stderr=sys.stderr, check=False,
                              **hidden_windows_subprocess_kwargs()).returncode
    except (OSError, RuntimeError) as error:
        print(f"OpenClaw could not start: {error}", flush=True)
        return 1


if __name__ == "__main__":
    install_hidden_subprocess_default()
    from .tool_discovery import never_from_this_folder
    never_from_this_folder()
    raise SystemExit(main())

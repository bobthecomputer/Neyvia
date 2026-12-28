"""Lightweight command entry point for the Neyvia native harness."""

from __future__ import annotations

import sys

def main(argv: list[str] | None = None) -> int:
    """Answer readiness probes without importing the full agent runtime."""
    selected = list(sys.argv[1:] if argv is None else argv)
    prompt = None
    if selected and selected[0].startswith("--prompt-file="):
        # The service hands long prompts over in a one-shot file: a Windows command line stops at 32,767 characters.
        from .tool_discovery import read_prompt_file

        # Preserve the person's line endings in the prompt and the authored request.
        # Text-mode universal newlines would change both the request hash and the edit.
        prompt = read_prompt_file(selected[0].split("=", 1)[1])
        selected = selected[1:]
    for index, value in enumerate(selected):
        if value.startswith("--authored-request-file="):
            from pathlib import Path
            request_file = Path(value.split("=", 1)[1])
            selected[index] = "--authored-request=" + request_file.read_bytes().decode("utf-8")
            request_file.unlink(missing_ok=True)
            break
    if "--version" in selected:
        from .proofs_d_neyvia import agent_version
        print(agent_version())
        return 0
    if prompt is not None:
        # Behind "--" a message that starts with a dash ("-h shows nothing") is never read as an option.
        selected += ["--", prompt]

    from .neyvia_agent import main as run_agent

    return run_agent(selected)


if __name__ == "__main__":
    raise SystemExit(main())

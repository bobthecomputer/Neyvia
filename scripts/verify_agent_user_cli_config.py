"""Real read-only git/gh commands, including one source-launched Claude turn.

No backend connection; isolated HOME/work folder, existing credential paths only.
Receipts contain outcomes, never credential contents or command output.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import uuid

for key in ("NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL"):
    os.environ.pop(key, None)

from grant_agent.connected_sessions.claude_stream import ClaudeRun, child_env, kill_process_tree
from grant_agent.connected_sessions.model import TurnOptions
from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs

repo = Path(__file__).resolve().parents[1]
root = Path(tempfile.mkdtemp(prefix="neyvia-cli-config-"))
work, managed = root / "work", root / "home"
work.mkdir(); managed.mkdir()
result = {"checks": [], "ok": False}


def command(argv, env):
    run = subprocess.run(argv, cwd=work, env=env, capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=40, **hidden_windows_subprocess_kwargs())
    return run.returncode, run.stdout.strip()


try:
    owner = Path(os.environ["USERPROFILE"])
    git, gh = shutil.which("git"), shutil.which("gh")
    assert git and gh
    normal = dict(os.environ, HOME=str(owner), GIT_CEILING_DIRECTORIES=str(root))
    normal.pop("XDG_CONFIG_HOME", None)
    name_code, expected_name = command([git, "config", "user.name"], normal)
    auth_code, _ = command([gh, "auth", "status"], normal)
    assert name_code == 0 and expected_name and auth_code == 0, "Owner git/gh baseline is unavailable"
    isolated = dict(normal, HOME=str(managed), NEYVIA_RUNTIME_HOME=str(managed), XDG_CONFIG_HOME=str(managed / ".config"))
    for key in ("GIT_CONFIG_GLOBAL", "GH_CONFIG_DIR"):
        isolated.pop(key, None)
    before_git, _ = command([git, "config", "user.name"], isolated)
    before_gh, _ = command([gh, "auth", "status"], isolated)
    result["before"] = {"gitExitCode": before_git, "ghExitCode": before_gh}
    assert before_git != 0 and before_gh != 0, "The managed-home regression was not reproduced"
    # Only this proof process receives the isolated environment. No global config
    # or live service environment changes, and no plugin may attach to a service.
    os.environ.clear(); os.environ.update(isolated)
    for key in ("CLAUDE_CODE_PLUGIN_DIRS", "NEYVIA_BACKEND", "NEYVIA_CHAT_ID"):
        os.environ.pop(key, None)
    fixed = child_env()
    code, actual_name = command([git, "config", "user.name"], fixed)
    gh_code, _ = command([gh, "auth", "status"], fixed)
    assert code == 0 and actual_name == expected_name and gh_code == 0
    result["checks"].append("Production child_env keeps managed HOME while git identity matches the operator and gh auth status exits zero")
    cli = Path(os.environ["APPDATA"]) / "npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe"
    assert cli.is_file()
    result["claudeVersion"] = command([str(cli), "--version"], fixed)[1]
    commands = {"git config user.name", "gh auth status"}
    observed, state, errors = {}, [], []
    run = None

    def emit(event):
        if event.get("type") in {"item.added", "item.updated"}:
            item = event.get("item", {})
            data = item.get("data", {})
            if item.get("kind") == "tool" and data.get("command") in commands:
                observed[data["command"]] = {"status": data.get("status"), "exitCode": data.get("exitCode")}
        if event.get("type") == "run.state":
            state.append(event.get("state"))
            pending = event.get("pendingRequest") or {}
            if event.get("state") == "waiting_approval":
                decision = "approve" if pending.get("command") in commands else "deny"
                run.answer(pending["requestId"], {"decision": decision})

    class ObservedRun(ClaudeRun):
        def _handle(self, message):
            if message.get("type") == "system" and message.get("subtype") == "init":
                result["claudeModel"] = message.get("model")
                result["claudeTools"] = message.get("tools")
            super()._handle(message)

    run = ObservedRun(cli=str(cli), run_id=uuid.uuid4().hex, session_id=None,
                    message="Use your available command tool (PowerShell on Windows, Bash if available). Run exactly these two read-only commands separately: `git config user.name` and `gh auth status`. Do not read files, change config, run other commands or display tokens. Say whether both succeeded.",
                    options=TurnOptions(), cwd=str(work), emit=emit, context_probe=False,
                    extra_args=["--tools", "Bash,PowerShell", "--allowedTools", "Bash(git config user.name)", "Bash(gh auth status)",
                                "PowerShell(git config user.name)", "PowerShell(gh auth status)",
                                "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--setting-sources", "",
                                "--no-session-persistence", "--disable-slash-commands"],
                    extra_env={"CLAUDE_CONFIG_DIR": str(owner / ".claude")}, idle_timeout=90, pending_timeout=30)

    def execute():
        try:
            run.run()
        except Exception as exc:
            errors.append(type(exc).__name__)

    thread = threading.Thread(target=execute, daemon=True); thread.start(); thread.join(180)
    if thread.is_alive():
        if run.process:
            kill_process_tree(run.process)
        raise RuntimeError("Claude proof exceeded its deadline")
    result["claudeCommands"] = observed
    result["claudeFinalState"] = state[-1] if state else None
    result["claudeErrors"] = errors
    if not observed:
        diagnostic = root / "claude-diagnostic.json"
        diagnostic.write_text(json.dumps([{ "kind": item.kind, "text": item.data.get("text"),
                                           "name": item.data.get("name"), "command": item.data.get("command") }
                                          for item in run._items.values()], indent=2), encoding="utf-8")
        print("Local diagnostic:", diagnostic)
    assert not errors and run.state == "completed", "The real Claude turn did not complete"
    assert set(observed) == commands and all(item["exitCode"] == 0 for item in observed.values()), "Both real tool results must confirm success"
    result["checks"].append("A real ClaudeRun session executed both requested commands successfully with its command tool")
    assert not list(managed.rglob("hosts.yml")) and not list(managed.rglob(".gitconfig"))
    result["checks"].append("No git config or GitHub credential file was copied into the managed home")
    result["ok"] = True
finally:
    destination = repo / "docs/proof/agent-user-cli-config"
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "verification.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))

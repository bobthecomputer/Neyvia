from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from ..opencode_go_models import native_go_transport_args
from ..models import Mission, RuntimeCapability, RuntimeInstallStatus, WorkspaceProfile
from ..neyvia_version import NEYVIA_AGENT_VERSION
from ..subprocess_utils import hidden_windows_subprocess_kwargs
from ..tool_discovery import prompt_file_args
from .base import (
    AgentRuntimeAdapter,
    build_mission_resume_objective,
    mission_phase_route,
    runtime_subprocess_env,
    runtime_which,
    shell_join,
)


def _launcher(workspace_root: Path) -> list[str]:
    """The installed command, else this program's own interpreter: Neyvia Agent is part of this release, a chat runs it
    the same way (web_backend_chat), and a packaged build installs no command for it. It starts in the project, whose own
    grant_agent.py or json.py must not run in place of Neyvia's (-P)."""
    command = runtime_which("neyvia-agent", workspace_root)
    return [command] if command else [sys.executable, "-P", "-m", "grant_agent.neyvia_agent_cli"]


class NeyviaRuntimeAdapter(AgentRuntimeAdapter):
    """Expose OWN, Neyvia's native plan-first agent, as a supervised runtime."""

    runtime_id = "neyvia-agent"
    label = "Neyvia Agent (OWN)"

    def list_capabilities(self) -> list[RuntimeCapability]:
        return [
            RuntimeCapability(
                key="native_agent_loop",
                label="Native agent loop",
                available=True,
                detail="Neyvia owns the model loop rather than wrapping another coding CLI.",
            ),
            RuntimeCapability(
                key="progressive_tools",
                label="Progressive tools",
                available=True,
                detail="Tools are searched, described, policy checked, and receipt bound.",
            ),
            RuntimeCapability(
                key="specialists",
                label="Planner and verifier specialists",
                available=True,
                detail="Bounded specialist delegation is built into the native run.",
            ),
            RuntimeCapability(
                key="durable_sessions",
                label="Durable sessions",
                available=True,
                detail="SQLite session state and JSON receipts survive process restarts.",
            ),
        ]

    def detect(self, workspace_root: Path) -> RuntimeInstallStatus:
        command = runtime_which("neyvia-agent", workspace_root)
        version = None
        issues: list[str] = []
        if command:
            try:
                completed = subprocess.run(
                    [command, "--version"],
                    cwd=str(workspace_root),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=8,
                    check=False,
                    env=runtime_subprocess_env(workspace_root),
                    **hidden_windows_subprocess_kwargs(),
                )
                output = (completed.stdout or completed.stderr).strip()
                match = re.search(r"(?<!\d)(\d+(?:\.\d+){1,3})", output)
                version = match.group(1) if match else None
                if completed.returncode != 0:
                    issues.append(f"Neyvia Agent version probe exited with {completed.returncode}.")
            except Exception as exc:  # pragma: no cover - defensive runtime boundary.
                issues.append(f"Unable to read Neyvia Agent version: {exc}")
        else:
            version = NEYVIA_AGENT_VERSION  # started with this program's interpreter, see _launcher
        return RuntimeInstallStatus(
            runtime_id=self.runtime_id,
            label=self.label,
            detected=True,
            command=command or sys.executable,
            version=version,
            latest_version=None,
            update_available=False,
            update_command="python -m pip install --upgrade ." if command else "",
            update_source_url="",
            install_hint="Install the Neyvia Python package into the managed runtime.",
            doctor_summary="OWN is installed and can be spawned as Neyvia's native agent.",
            issues=issues,
            capabilities=self.list_capabilities(),
        )

    def install(self) -> dict[str, str]:
        return {
            "command": "python -m pip install --upgrade .",
            "follow_up": "neyvia-agent --version",
        }

    def doctor(self, workspace_root: Path) -> RuntimeInstallStatus:
        return self.detect(workspace_root)

    def update(self, workspace_root: Path) -> dict[str, str]:
        if not runtime_which("neyvia-agent", workspace_root):
            return {"command": "", "follow_up": ""}  # it is updated with Neyvia itself
        return self.install()

    def start_mission(
        self,
        mission: Mission,
        workspace: WorkspaceProfile,
    ) -> dict[str, object]:
        return self._launch(mission, workspace, mission.objective)

    def resume_mission(
        self,
        mission: Mission,
        workspace: WorkspaceProfile,
    ) -> dict[str, object]:
        return self._launch(mission, workspace, build_mission_resume_objective(mission))

    def _launch(
        self,
        mission: Mission,
        workspace: WorkspaceProfile,
        objective: str,
    ) -> dict[str, object]:
        root = Path(workspace.root_path)
        route = mission_phase_route(mission)
        model = str(route.get("model") or "").strip()
        if model.lower() in {"", "provider-default", "route-selected", "codex"}:
            model = "gpt-5.6-sol"
        args = [
            *_launcher(root),
            *(prompt_file_args(root, objective) or [objective]),
            "--root",
            str(root),
            "--session-id",
            str(mission.mission_id or "neyvia-mission"),
            "--model",
            model,
            "--reasoning-effort",
            str(route.get("effort") or "high"),
            "--max-turns",
            "unlimited",
            "--json",
        ]
        if str(route.get("provider") or "").lower() in {"opencode-go", "opencodego"}:
            args.extend(native_go_transport_args(model))
        elif str(route.get("provider") or "").lower() == "anthropic":
            args.extend(["--transport", "anthropic-messages", "--provider-id", "anthropic"])
        return {
            "launch_command": shell_join(args),
            "workspace": workspace.root_path,
            "runtime_id": self.runtime_id,
            "route_contract": {
                "phase": str(route.get("phase") or "execute"),
                "role": str(route.get("role") or "executor"),
                "provider": str(route.get("provider") or "responses-compatible"),
                "model": model,
                "effort": str(route.get("effort") or "high"),
                "transport": "neyvia-native-receipt",
            },
            "route_summary": (
                f"{route.get('role') or 'executor'} via OWN / {model}"
            ),
        }

    def stream_events(self, mission: Mission) -> list[dict[str, object]]:
        return [
            {
                "kind": "runtime.stream",
                "message": "OWN emits a durable native Neyvia run receipt.",
                "missionId": mission.mission_id,
            }
        ]

    def request_approval(self, mission: Mission, prompt: str) -> dict[str, object]:
        return {"channel": "desktop", "message": prompt, "missionId": mission.mission_id}

    def stop_mission(self, mission: Mission) -> dict[str, object]:
        return {
            "message": f"Stop requested for OWN mission {mission.mission_id}.",
            "runtime_id": self.runtime_id,
        }

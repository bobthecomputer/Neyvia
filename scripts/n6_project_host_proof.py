"""Exercise make-project through the real CL host on scratch data. No model response is claimed."""
import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from n6_autonomy_runtime_proof import command, post
from grant_agent.connected_sessions.projectless import home
from grant_agent.web_backend import FluxioWebBackend
from grant_agent.neyvia_workspace_tools import workspace_for
from grant_agent.neyvia_gateway import NeyviaToolGateway
from grant_agent.neyvia_cl import mutation_recovery
from grant_agent.cl.protocol import Protocol


def main():
    root = Path("/tmp/nx-scratch")
    post("/api/auth/local-session", {})
    stamp = str(time.time_ns())
    folder = home(root, "neyvia", "host-project-" + stamp)
    Path(folder, "notes.txt").write_text("Host routing probe. No model generated this file.")
    seed = command("create_neyvia_conversation_command", {"title": "Project idea (setup only)", "metadata": {"source": "connected-sessions", "workspacePath": folder}})
    backend = FluxioWebBackend(root, REPO / "web/dist")
    service = workspace_for(root, backend)
    broker = service.broker()
    sid = broker._adapter("neyvia")._sid(seed["conversationId"])
    protocol = Protocol(NeyviaToolGateway(root, allow_mutations=True, permission_mode="workspace", action_scope=sid))
    args = {"name": "Pocket Notes " + stamp[-6:], "path": str(root / "projects"), "git": True}
    recovery = mutation_recovery("neyvia.chat.make_project", args, protocol)
    result = protocol.run(recovery["recovery"]["arguments"]["lines"])
    after = broker.require_summary(sid).public()
    target = root / "projects" / args["name"]
    report = {"kind": "host-driven CL probe; no real model reply or model tool call claimed", "id": sid, "source": folder,
        "arguments": args, "recovery": recovery, "cl": result, "after": after,
        "files": {"notes.txt": (target / "notes.txt").read_text() if (target / "notes.txt").exists() else None}}
    (REPO / "proof/n6-cloud/autonomy/host-make-project.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({"ok": result.get("ok"), "id": sid, "cwd": after.get("cwd")}))
    if not result.get("ok"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

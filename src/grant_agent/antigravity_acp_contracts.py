"""Contracts for Gemini on the Google subscription through Google's Antigravity agent (manuals/cl/antigravity.cl,
tool neyvia.antigravity.check).

Each contract drives the real antigravity_acp code: the risk switch gates install, sign-in, probe, picker rows and the
chat bridge; install accepts only an archive whose sha256 matches the registry entry and writes the agy-acp launcher;
a stand-in ACP agent (a real subprocess speaking JSON-RPC on stdio) is probed, refuses sessions until its Google
sign-in finished, surfaces Google's page for the browser, then lists its Gemini models; API-key, Vertex and Enterprise
sign-in methods are never chosen; a chat turn runs over Neyvia's ACP client with the antigravity runtime; the card
always carries the warning. No network, no Google account, no model call.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

AGENT = r'''
import json, sys, os, pathlib
marker = pathlib.Path(sys.argv[1])
def send(row): sys.stdout.write(json.dumps(row) + "\n"); sys.stdout.flush()
for line in sys.stdin:
    row = json.loads(line); method, ident, params = row.get("method"), row.get("id"), row.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": ident, "result": {"protocolVersion": 1, "agentInfo": {"name": "antigravity-stand-in", "version": "1.5.2"},
              "authMethods": [{"id": "gemini-api-key", "name": "Gemini API key"}, {"id": "vertex", "name": "Agent Platform (Vertex AI)"},
                              {"id": "google-account", "name": "Sign in with Google"}]}})
    elif method == "authenticate":
        if params.get("methodId") != "google-account":
            send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32602, "message": "wrong method " + str(params.get("methodId"))}}); continue
        sys.stderr.write("Open https://accounts.google.com/o/oauth2/v2/auth?client_id=agy&state=s1 in your browser\n"); sys.stderr.flush()
        if marker.name == "wait-for-cancel":
            import time
            time.sleep(10)
        marker.write_text("signed")
        send({"jsonrpc": "2.0", "id": ident, "result": {}})
    elif method == "session/new":
        if not marker.exists():
            send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32000, "message": "Authentication required"}}); continue
        send({"jsonrpc": "2.0", "id": ident, "result": {"sessionId": "s1", "models": {"currentModelId": "gemini-3.8-flash",
              "availableModels": [{"modelId": "gemini-3.8-flash", "name": "Gemini 3.8 Flash (High)"}, {"modelId": "gemini-4-neon", "name": "Gemini 4 Neon"}]}}})
    elif ident is not None:
        send({"jsonrpc": "2.0", "id": ident, "result": {}})
'''


def checks() -> dict[str, bool]:
    from . import antigravity_acp as ag
    out: dict[str, bool] = {}
    base = Path(tempfile.mkdtemp(prefix="neyvia-agy-contracts-"))
    try:
        root = base / "state"
        root.mkdir()
        agent = base / "agent.py"
        agent.write_text(AGENT, encoding="utf-8")
        marker = base / "signed"
        command = [sys.executable, str(agent), str(marker)]

        # 1. Off until Paul accepts the risk: install, probe, sign-in and picker rows all refuse; the card warns.
        refused = []
        for step in (lambda: ag.install(root, base=base / "rt", download=lambda u, t: None), lambda: ag.probe(root, command=command),
                     lambda: ag.start_signin(root, command=command)):
            try:
                step()
            except PermissionError as error:
                refused.append("accept this risk" in str(error))
        card = ag.card_overlay(root, {"id": "antigravity", "state": "not-installed", "why": "", "fix": None})
        out["off_until_risk_accepted"] = refused == [True, True, True] and ag.model_rows(root) == [] and \
            card["antigravity"]["state"] == "not-accepted" and "terms violation" in card["antigravity"]["warning"]

        # 2. Install: only an archive matching the registry's sha256; the launcher lands on the runtime path.
        ag.accept(root)
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as bundle:
            bundle.writestr("agy_acp_server.par", "#!/bin/sh\necho stand-in\n")
            bundle.writestr("localharness_external", "#!/bin/sh\n")
        data = payload.getvalue()
        digest = hashlib.sha256(data).hexdigest()
        saved = dict(ag.BINARIES)
        try:
            ag.BINARIES["linux-x86_64"] = ("https://dl.google.com/x.zip", "./agy_acp_server.par", ["--uid="], digest)
            bad = ag.install(root, key="linux-x86_64", base=base / "rt", download=lambda url, target: target.write_bytes(data + b"x"))
            good = ag.install(root, key="linux-x86_64", base=base / "rt", download=lambda url, target: target.write_bytes(data))
        finally:
            ag.BINARIES.clear()
            ag.BINARIES.update(saved)
        launcher = Path(good.get("launcher", ""))
        out["checksum_refuses_tampered_download"] = bad["ok"] is False and "checksum" in bad["why"]
        out["install_writes_launcher"] = good["ok"] and launcher.is_file() and "--uid=" in launcher.read_text() and \
            (os.name == "nt" or os.access(launcher, os.X_OK)) and json.loads((ag.folder(root) / "install.json").read_text())["sha256"] == digest
        out["registry_pins_every_platform"] = set(saved) == {"darwin-aarch64", "darwin-x86_64", "linux-x86_64", "linux-aarch64", "windows-x86_64", "windows-aarch64"} and \
            all(len(row[3]) == 64 and row[0].startswith("https://dl.google.com/agy-extensions/") for row in saved.values())

        # 2b. Google's Antigravity CLI (the route with Gemini 4 Neon): manifest from Google's updater, the download only
        # from Google storage and only with the manifest's sha512; the agy-acp launcher then runs `agy acp`.
        exe_bytes = b"stand-in agy"
        sha = hashlib.sha512(exe_bytes).hexdigest()
        good_manifest = {"version": "9.9.9", "url": "https://storage.googleapis.com/antigravity-public/x/agy.exe", "sha512": sha}
        far = ag.install_cli(root, key="linux-x86_64", base=base / "rt2", target=base / "cli" / "agy1",
                             fetch=lambda url: {**good_manifest, "url": "https://example.com/agy.exe"}, download=lambda u, t: t.write_bytes(exe_bytes))
        tampered = ag.install_cli(root, key="linux-x86_64", base=base / "rt2", target=base / "cli" / "agy2",
                                  fetch=lambda url: good_manifest, download=lambda u, t: t.write_bytes(exe_bytes + b"x"))
        # Use the same discoverable runtime/bin layout as the installed app.
        cli = ag.install_cli(root, key="linux-x86_64", base=root / "runtime", target=base / "cli" / "agy3",
                             fetch=lambda url: good_manifest, download=lambda u, t: t.write_bytes(exe_bytes))
        cli_launcher = Path(cli.get("launcher", ""))
        launch = cli_launcher.read_text() if cli_launcher.is_file() else ""
        if os.name == "nt":
            has_command = f'"{base / "cli" / "agy3"}" acp %*' in launch
        else:
            has_command = shlex.split(launch.splitlines()[-1]) == [
                "exec", str(base / "cli" / "agy3"), "acp", "$@"] if launch else False
        out["cli_install_checked_and_runs_agy_acp"] = (
            far["ok"] is False and tampered["ok"] is False and "checksum" in tampered["why"]
            and not (base / "cli" / "agy1").exists() and not (base / "cli" / "agy2").exists()
            and cli["ok"] and cli["kind"] == "cli" and cli["version"] == "9.9.9"
            and cli_launcher.is_file() and has_command
        )

        # 3. Probe before sign-in: the agent refuses sessions; the card asks for Google's sign-in.
        before = ag.probe(root, command=command)
        out["probe_says_not_signed_in"] = before["signedIn"] is False and "Authentication required" in before["error"] and \
            {m["id"] for m in before["authMethods"]} == {"gemini-api-key", "vertex", "google-account"}

        # 4. Sign-in: the Google-account method (never the API key or Vertex), Google's page surfaced, then models.
        out["google_method_chosen"] = ag._google_method([{"id": "gemini-api-key", "name": "Gemini API key"},
                                                         {"id": "ent", "name": "Gemini Enterprise"},
                                                         {"id": "google-account", "name": "Sign in with Google"}])["id"] == "google-account" and \
            ag._google_method([{"id": "k", "name": "API key"}]) is None
        waiting = ag.start_signin(root, command=[*command[:-1], str(base / "wait-for-cancel")])
        sid = waiting["sessionId"]
        ag.cancel_signin(sid)
        stopped = ag.signin_status(sid)
        out["cancel_closes_signin"] = (waiting["status"] == "waiting" and stopped["status"] == "cancelled"
                                       and not stopped["authUrl"] and ag._signins[sid]["closed"].is_set())
        started = ag.start_signin(root, command=command)
        for _ in range(100):
            done = ag.signin_status(started["sessionId"])
            if done["status"] in {"authenticated", "failed"}:
                break
            time.sleep(0.1)
        out["signin_surfaces_google_page"] = done["authenticated"] and done["authUrl"].startswith("https://accounts.google.com/") and \
            done["message"].startswith("Signed in with Google")
        state = ag.status(root)
        out["models_from_the_agent"] = state["signedIn"] and [m["model"] for m in state["models"]] == ["gemini-3.8-flash", "gemini-4-neon"]
        rows = ag.model_rows(root)
        out["picker_rows_carry_warning"] = [r["model"] for r in rows] == ["gemini-3.8-flash", "gemini-4-neon"] and all("unconfirmed" in r["description"] for r in rows)
        out["no_google_tokens_in_neyvia"] = not any("token" in path.name.lower() for path in ag.folder(root).iterdir())

        # 5. The chat bridge refuses once the risk is withdrawn; a turn runs over Neyvia's ACP client as antigravity.
        ag.accept(root, False)
        from . import external_cli_bridge as bridge
        try:
            bridge.build_cli_args(runtime="antigravity", command="agy-acp", prompt="hi", mode="chat")
            args_ok = True
        except ValueError:
            args_ok = False
        out["withdrawn_risk_hides_models"] = ag.model_rows(root) == [] and args_ok and "antigravity" in bridge.SUPPORTED_EXTERNAL_CLI_RUNTIMES
        ag.accept(root)
        from unittest.mock import patch
        from .connected_sessions import opencode_acp
        from .harness_acp import run as acp_run
        from .harness_mcp import acp_server
        env = {"NEYVIA_AGENT_BINDING_FILE": "fixture-only", "NEYVIA_AGENT_BINDING_REQUIRED": "1"}
        actual = acp_server(base, env, "fixture-only")
        seen: dict = {}

        class Protocol:
            def __init__(self, command, **kwargs):
                self.kwargs, self.command = kwargs, command
                self.pid, self.server_info = 0, {"agentCapabilities": {}}
                seen["self"] = self

            def ensure_started(self):
                pass

            def request(self, method, params, timeout=30):
                if method == "session/new":
                    return {"sessionId": "agy-1", "models": {"currentModelId": "gemini-4-neon", "availableModels": [{"modelId": "gemini-4-neon"}]}}
                if method == "_x.ai/mcp/list":
                    return {"result": {"servers": [{"name": "neyvia", "session": {"enabled": True, "status": "ready", "tools": [{"name": "neyvia__neyvia_cl", "enabled": True}]}}]}}
                if method == "session/prompt":
                    self.kwargs["on_notification"](1, "session/update", {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "on your plan"}}})
                    return {"stopReason": "end_turn"}
                return {}

            def respond(self, *args):
                pass

            def reject(self, *args):
                pass

            def last_stderr(self):
                return []

            def close(self):
                pass

        with patch.object(opencode_acp, "AppServerConnection", Protocol):
            code, text, sid, _tail = acp_run("antigravity", str(launcher), base, "hello", "gemini-4-neon", env, [actual], lambda **event: None)
        out["chat_turn_over_acp"] = code == 0 and text == "on your plan" and sid == "agy-1" and seen["self"].command()[-1] == str(launcher)  # Windows runs the .cmd through cmd /c
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return out


def self_check() -> dict:
    """Run the offline diagnostic away from the service's state and live ACP clients."""
    # The diagnostic swaps a transport and writes simulated setup receipts. A
    # separate interpreter keeps both the overrides and state local to one run.
    with tempfile.TemporaryDirectory(prefix="neyvia-agy-check-") as scratch:
        from .subprocess_utils import hidden_windows_subprocess_kwargs
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "LANG")
               if k in os.environ}
        env.update(HOME=scratch, USERPROFILE=scratch, TMPDIR=scratch, TMP=scratch, TEMP=scratch,
                   LOCALAPPDATA=scratch, APPDATA=scratch, PATH=str(Path(sys.executable).parent),
                   NEYVIA_RUNTIME_ROOT=str(Path(scratch) / "runtime"))
        code = ("import json, sys; sys.path.insert(0, sys.argv[1]); "
                "from grant_agent.antigravity_acp_contracts import checks; print(json.dumps(checks()))")
        worker = subprocess.run([sys.executable, "-IB", "-c", code, str(Path(__file__).resolve().parents[1])],
                                cwd=scratch, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=60, **hidden_windows_subprocess_kwargs())
        if worker.returncode:
            raise RuntimeError("The offline Antigravity setup check could not run.")
        contracts = json.loads(worker.stdout)
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts,
            "networkCalls": 0, "modelCalls": 0, "googleAccountUsed": False}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))

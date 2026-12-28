"""Start a real frozen backend for the isolated compiled-desktop update journey."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

for name in ("NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL"):
    os.environ.pop(name, None)
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from grant_agent import neyvia_apply as update
from grant_agent.neyvia_onboarding import save_state
from grant_agent.neyvia_conversations import NeyviaConversationStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    root.relative_to(REPO / ".agent_control/proofs")
    if args.port in {47880, 47881}:
        raise ValueError("A disposable port is required")
    os.environ["NX_MAIN_TREE"] = str(REPO)
    prior = sorted(path / "backend" for path in update.releases_dir(REPO).glob("*") if (path / "release.json").is_file() and (path / "backend/src").is_dir())
    release = update.releases_dir(REPO) / time.strftime("%Y%m%d-%H%M%S")
    release.mkdir(parents=True, exist_ok=False)
    update.build_service(REPO, release, lambda stage, message, **fields: print(message, flush=True), previous=prior[-1] if prior else None)
    shutil.copytree(REPO / "web/dist", release / "web-release")
    inventory = update._fresh_source_hashes(REPO)
    manifest = {"stamp": release.name, "entry": str(release / "backend/scripts/run_web_backend.py"),
                "staticRoot": str(release / "web-release"), "source": str(REPO), "sourceHashes": inventory,
                "parts": {"service": release.name, "interface": release.name}}
    state = release / "backend/.agent_control/proofs/desktop-shell-state"
    state.mkdir(parents=True)
    save_state(state, {"dismissed": True})
    store = NeyviaConversationStore(state)
    store.create_conversation(title="Sample recovery conversation", conversation_id="desktop-recovery-sample", title_mode="off")
    for index in range(18):
        store.append_turn("desktop-recovery-sample", role="user" if index % 2 == 0 else "assistant",
                          content=f"Sample message {index + 1}. This disposable conversation checks that the same paragraph remains visible after the desktop renderer restarts.\n\nThe service and its saved conversation stay in place while the desktop is replaced.")
    # Record the final tree after fixture preparation, before the service starts.
    manifest["sourceHashes"] = update._fresh_source_hashes(REPO)
    update.save(release / "release.json", manifest)
    update.save(root / "proof-release.json", {**manifest, "dataRoot": str(state)})
    # No provider launches or mocked update commands: all UI calls reach this frozen backend.
    command = [sys.executable, manifest["entry"], "--root", str(state), "--port", str(args.port),
               "--host", "127.0.0.1", "--static-root", manifest["staticRoot"],
               "--skip-runtime-auto-update", "--skip-proof-self-check"]
    raise SystemExit(subprocess.call(command, cwd=REPO))


if __name__ == "__main__":
    main()

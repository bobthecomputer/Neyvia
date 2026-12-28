"""Run the source service with disposable marketplace state, never the installed PC service."""
import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))


def main():
    # Agent shells can inherit the installed app's UI routing. This service owns
    # disposable state and must never follow either inherited routing variable.
    os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
    os.environ.pop("NEYVIA_UI_BACKEND_URL", None)
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=47991)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--anonymous-github", action="store_true")
    parser.add_argument("--dump-after", type=int, default=0, help="Optional diagnostic stack timer")
    args = parser.parse_args()
    state = args.state.resolve()
    state.relative_to((REPO / ".agent_control/proofs").resolve())
    if args.dump_after:
        import faulthandler
        trace_file = (state / "python-stacks.log").open("w")
        faulthandler.dump_traceback_later(args.dump_after, repeat=True, file=trace_file)
    if args.port in {47880, 47881}:
        parser.error("The installed service ports cannot be used for this journey")
    # No provider sign-ins, background installs, global sync or device joins.
    os.environ.update({"NEYVIA_PROOF_CREDENTIAL_GUARD": "1", "NEYVIA_GITHUB_ANONYMOUS": "1" if args.anonymous_github else "0",
                       "NEYVIA_LAYA_AUTOSTART": "0", "NEYVIA_COORDINATOR_AUTOSTART": "0",
                       "FLUXIO_WATCHDOG_AUTOSTART": "0", "NEYVIA_NO_COMPONENT_SYNC": "1",
                       "NEYVIA_NO_NETWORK_JOIN": "1", "FLUXIO_RUNTIME_AUTO_UPDATE": "0"})
    from grant_agent.proof_credential_guard import install
    install(state)
    from grant_agent import marketplace_catalog
    marketplace_catalog.CATALOG = args.catalog.resolve()
    from grant_agent.web_backend import main as serve
    return serve(["--root", str(state), "--host", "127.0.0.1", "--port", str(args.port),
                  "--static-root", str(REPO / "web/dist"), "--skip-proof-self-check", "--skip-runtime-auto-update"])


if __name__ == "__main__":
    raise SystemExit(main())

"""Run a packaged-code snapshot or this checkout using owned disposable state."""
import argparse
import os
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]


def main():
    os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
    os.environ.pop("NEYVIA_UI_BACKEND_URL", None)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--dump-after", type=int, default=0, help="Optional diagnostic watchdog; disabled for normal journeys")
    args = parser.parse_args()
    payload, state = args.payload.resolve(), args.state.resolve()
    payload.relative_to(REPO)
    state.relative_to(payload / ".agent_control/proofs")
    if args.port in {47880, 47881}:
        parser.error("Live service ports are forbidden")
    state.mkdir(parents=True, exist_ok=True)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(payload / "src"))
    os.environ.update({
        "NEYVIA_PROOF_CREDENTIAL_GUARD": "1", "NEYVIA_GITHUB_ANONYMOUS": "1",
        "NEYVIA_LAYA_AUTOSTART": "0", "NEYVIA_COORDINATOR_AUTOSTART": "0",
        "FLUXIO_WATCHDOG_AUTOSTART": "0", "NEYVIA_NO_COMPONENT_SYNC": "1",
        "NEYVIA_NO_NETWORK_JOIN": "1", "FLUXIO_RUNTIME_AUTO_UPDATE": "0",
        "NEYVIA_ADDONS_ROOT": str(state / "addons"),
        "NEYVIA_MANAGED_RUNTIME_ROOT": str(state / "managed-runtime"),
    })
    if args.dump_after:
        import faulthandler
        trace = (state / "stacks.log").open("w")
        faulthandler.dump_traceback_later(args.dump_after, repeat=True, file=trace)
    from grant_agent.proof_credential_guard import install
    install(state)
    from grant_agent.web_backend import main as serve
    return serve(["--root", str(state), "--host", "127.0.0.1", "--port", str(args.port),
                  "--static-root", str(payload / "web/dist"), "--skip-proof-self-check",
                  "--skip-runtime-auto-update"])


if __name__ == "__main__":
    raise SystemExit(main())

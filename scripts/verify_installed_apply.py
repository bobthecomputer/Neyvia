"""Real installed-layout Apply journey, confined to a disposable tree and port.

Copies product inputs and the installed interface, never live state. The probe
module and deliberate blank page exist only inside this test installation.
"""
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs


def setup(dependencies):
    base = REPO / ".agent_control" / f"installed-apply-{time.time_ns()}"
    tree = base / "editable"
    installed = base / "installed/backend"
    tree.mkdir(parents=True)
    for name in ("src", "config", "manuals", "docs/standard", "plugins", "packages", "scripts", "web"):
        shutil.copytree(REPO / name, tree / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules", "evidence"))
    for name in ("package.json", "package-lock.json", "vite.config.mjs"):
        shutil.copy2(REPO / name, tree / name)
    shutil.copy2(REPO / ".gitignore", tree / ".gitignore")
    # Reuse installed dependencies without installing, changing their contents,
    # or changing a global npm setting. This junction belongs to the scratch tree.
    subprocess.run(["cmd", "/c", "mklink", "/J", str(tree / "node_modules"), str(dependencies.resolve())],
                   check=True, capture_output=True, **hidden_windows_subprocess_kwargs())
    subprocess.run(["git", "init", "-q", str(tree)], check=True, capture_output=True, **hidden_windows_subprocess_kwargs())
    (tree / "src/grant_agent/update_fixture_value.py").write_text("def value():\n    return 'before'\n", encoding="utf-8")
    # Compile the genuine manuals/cache from these copied inputs, just as the
    # production service build gate requires. No gate is patched or skipped.
    env = {**os.environ, "PYTHONPATH": str(tree / "src")}
    for script in ("cl_compile_manuals.py", "build_fixcl_manual_cache.py"):
        result = subprocess.run([sys.executable, str(tree / "scripts" / script)], cwd=tree, env=env,
                                capture_output=True, text=True, **hidden_windows_subprocess_kwargs())
        (base / f"{script}.log").write_text(result.stdout + result.stderr, encoding="utf-8")
        if result.returncode:
            raise RuntimeError(f"Scratch manual build failed: {base / (script + '.log')}")
    from grant_agent.neyvia_updates import source_hashes
    hashes = source_hashes(tree)
    for name in ("src", "config", "manuals", "docs/standard", "plugins", "packages", "scripts", "web/dist"):
        shutil.copytree(tree / name, installed / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "evidence"))
    shutil.copy2(tree / "package.json", installed / "package.json")
    installed_web = Path(os.environ.get("LOCALAPPDATA", "")) / "Neyvia/backend/web/dist"
    if (installed_web / "index.html").is_file():
        shutil.copytree(installed_web, installed / "web/dist", dirs_exist_ok=True)
    (installed / "backend-bundle-manifest.json").write_text(json.dumps({
        "schema": "neyvia.backend-bundle.v1", "sourceCheckout": str(tree), "sourceHashes": hashes,
        "generatedAt": "2026-10-28T12:00:00.000Z"}), encoding="utf-8")
    config = {"base": str(base), "tree": str(tree), "installed": str(installed), "port": 47942}
    (REPO / ".agent_control/installed-apply-fixture.json").write_text(json.dumps(config), encoding="utf-8")
    print(json.dumps(config), flush=True)


def serve(installed_baseline=False):
    config = json.loads((REPO / ".agent_control/installed-apply-fixture.json").read_text())
    installed = (Path(os.environ["LOCALAPPDATA"]) / "Neyvia/backend") if installed_baseline else Path(config["installed"])
    # The original resolver runs git from its state root. Keep this baseline
    # outside any checkout, as the real installed state is, so git cannot walk
    # up into this proof's parent worktree and conceal the installed failure.
    state = (Path(tempfile.mkdtemp(prefix="neyvia-installed-baseline-")) / ".agent_control/proofs/apply") if installed_baseline else installed / ".agent_control/proofs/apply"
    if installed_baseline:
        config["port"] += 1
    assert config["port"] != 47881
    os.environ.pop("NX_MAIN_TREE", None)
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(state)
    os.environ["NEYVIA_NO_NETWORK_JOIN"] = "1"
    os.environ["NEYVIA_NO_COMPONENT_SYNC"] = "1"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    sys.dont_write_bytecode = True
    for name in list(sys.modules):
        if name == "grant_agent" or name.startswith("grant_agent."):
            del sys.modules[name]
    sys.path.insert(0, str(installed / "src"))
    # The setup command runs in a different process: no product module imported
    # from the checkout is present in this installed service's module table.
    from grant_agent.proof_credential_guard import install
    install(state.parents[2])
    from grant_agent.web_backend import FluxioWebBackend, make_handler, _HandshakeSafeThreadingHTTPServer
    if not installed_baseline:
        from grant_agent import update_fixture_value

    class Backend(FluxioWebBackend):
        def dispatch(self, command, payload):
            if installed_baseline:
                return super().dispatch(command, payload)
            if command == "proof_update_source":
                from grant_agent import neyvia_update_source as resolver
                recorded = json.loads((installed / "backend-bundle-manifest.json").read_text())["sourceCheckout"]
                git = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=recorded,
                                     capture_output=True, text=True, **hidden_windows_subprocess_kwargs())
                return {"override": os.environ.get("NX_MAIN_TREE"), "module": resolver.__file__,
                        "recorded": recorded, "git": git.returncode, "out": git.stdout, "error": git.stderr}
            if command == "proof_update_value":
                return {"value": update_fixture_value.value(), "pid": os.getpid()}
            return super().dispatch(command, payload)

    backend = Backend(state, installed / "web/dist")
    original = make_handler(backend)

    class Handler(original):
        def do_GET(self):
            # An actual post-switch boot failure. The health check still sees
            # the same real service; the product browser gate must reject blank.
            if not installed_baseline and self.path == "/control" and update_fixture_value.value() == "blank":
                body = b'<div id="root"></div>'
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

    server = _HandshakeSafeThreadingHTTPServer(("127.0.0.1", config["port"]), Handler)
    print(f"Disposable installed-layout service on {config['port']}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["setup", "serve"])
    parser.add_argument("--dependencies", type=Path)
    parser.add_argument("--installed-baseline", action="store_true", help="Read the actual installed code and interface, with disposable state and a separate port")
    args = parser.parse_args()
    if args.action == "setup":
        if not args.dependencies or not args.dependencies.is_dir():
            parser.error("setup needs the existing dependency folder")
        setup(args.dependencies)
    else:
        serve(args.installed_baseline)

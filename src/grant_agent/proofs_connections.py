"""Pure cases for the connections screen's invariants (track CONN): no process, network or credential is touched."""
from __future__ import annotations

from pathlib import Path
import json
import sys
import time
from unittest.mock import patch

from . import neyvia_connections as connections

CONTRACT = "conn.screen.invariants"
_ARGV = ["wt", "-w", "new", "--title", "Claude Code sign-in", "cmd", "/k", "claude auth login"]


def _good() -> list[dict]:
    cards = [
        {"id": "claude-code", "state": "needs-signin", "why": "Not signed in to Claude.", "provable": True,
         "fix": {"kind": "terminal", "label": "Sign in with Claude", "command": "claude auth login", "argv": _ARGV}},
        {"id": "codex", "state": "connected", "why": "Signed in.", "provable": True, "fix": None,
         "proof": {"ok": True, "steps": [{"step": "tool call", "ok": True, "detail": "1 tool call(s) in the turn"}]},
         "signout": {key: value for key, value in connections.SIGNOUT["codex"].items() if key != "argv"}},
        {"id": "gptme", "state": "not-installed", "why": "gptme is not on this PC.", "fix": {"kind": "install", "label": "Install", "command": "pipx install gptme"}},
        {"id": "api-keys", "state": "connected", "why": "OpenRouter key saved.", "fix": {"kind": "keys", "label": "Add or change keys"},
         "keys": [{"id": "openrouter", "label": "OpenRouter", "saved": True}],
         "signout": {"kind": "forget", "label": "Forget a key", "explain": "Neyvia deletes the key it saved on this PC. The key keeps working at the provider."}},
        {"id": "local-models", "state": "checking", "why": "Looking…", "fix": None},
    ]
    for card in cards:
        if card.get("proof"):
            card.update(version="fixture 1", route={"harness": card["id"]}, authObservedAt=connections._now(), accountIdentity=None)
            card["proof"].update(at=connections._now(), binding=connections.proof_binding(card))
    return cards


def _refused(mutate) -> bool:
    cards = _good()
    mutate(cards)
    try:
        connections.check_cards(cards)
    except ValueError:
        return True
    return False


def _passive_status(base: Path) -> dict:
    from types import SimpleNamespace
    service = SimpleNamespace(bus=SimpleNamespace(root=base, get=lambda *args: {}))
    cache = {"at": 0, "value": None, "partial": {}, "running": False}
    with patch.object(connections, "_cache", cache), patch.object(connections.threading, "Thread", side_effect=AssertionError("opening Connections started a probe")):
        result = connections.status(None, service)
    if result["checking"] or not result["cards"] or any(card["state"] != "unchecked" for card in result["cards"]):
        raise AssertionError("an unobserved connection must say not checked")
    return {"cards": len(result["cards"]), "probes": 0, "credentialReads": 0}


def _screen_invariants() -> dict:
    connections.check_cards(_good())
    cases = {
        "signed-out receipt": lambda c: c[0].update(proof={"ok": True}),
        "needs sign-in without a next step": lambda c: c[0].update(fix=None),
        "connected without a reason": lambda c: c[1].update(why=""),
        "sign-in that is not a terminal": lambda c: c[0]["fix"].update(argv=["cmd", "/c", "claude auth login"]),
        "secret in the payload": lambda c: c[3].update(why="Key sk saved, apiKey=abc"),
        "unknown state": lambda c: c[2].update(state="mystery"),
        "repeated id": lambda c: c[2].update(id="codex"),
        "sign-out on a signed-out card": lambda c: c[0].update(signout=dict(c[1]["signout"])),
        "sign-out that does not say what it does": lambda c: c[1]["signout"].update(explain="Sign out."),
        "hidden sign-out without the program's own command": lambda c: c[1]["signout"].pop("command"),
        "forget a key Neyvia did not save": lambda c: c[3]["keys"][0].update(saved=False),
        "sign-out of an unknown kind": lambda c: c[1]["signout"].update(kind="delete-files"),
    }
    missed = [name for name, mutate in cases.items() if not _refused(mutate)]
    if missed:
        raise AssertionError(f"{CONTRACT}: the screen invariants let through: {', '.join(missed)}")
    return {"contract": CONTRACT, "refused": sorted(cases)}


def _install_lifecycle(root):
    from . import connections_install as installer
    from .neyvia_workspace_tools import WorkspaceTools
    service = WorkspaceTools(root)
    events, calls = [], []
    # The package transport is a real hidden disposable helper. It performs no
    # network install and cannot launch an installed provider or desktop window.
    def package(ident, folder, emit, approval):
        calls.append((ident, approval))
        emit('Local package transport fixture')
        result = installer.run_hidden([sys.executable, '-I', '-c',
            "import sys; print('fixture-harness 1.0'); sys.exit(" + ('1' if len(calls) == 1 else '0') + ")"],
            folder, emit, timeout=15)
        if result.returncode:
            raise RuntimeError('Controlled package transport failure')
        return result.stdout.strip()
    def terminal():
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            row = installer.progress(service, 'codex') or {}
            if row.get('state') in {'failed', 'completed'}:
                return row
            time.sleep(.02)
        raise AssertionError('Install fixture did not settle')
    try:
        with service.bus.connection_scope(), patch.object(installer, 'install_package', package), patch.object(installer, 'neyvia_managed_runtime_root', lambda: root/'managed'):
            result = installer.install(service, {'id':'codex','fromClick':True}, events.append)
            assert result.get('needsConsent') and not calls
            approval = result.get('approvalId') or result.get('approval', {}).get('id')
            if not approval:
                raise AssertionError('Consent request has no exact approval identity: '+str(result))
            wrong = installer.install(service, {'id':'codex','fromClick':True,'consent':True,'approvalId':'unrelated'}, events.append)
            assert wrong.get('needsConsent') and not calls
            installer.install(service, {'id':'codex','fromClick':True,'consent':True,'approvalId':approval}, events.append)
            failed = terminal(); assert failed['state']=='failed' and not events
            installer._jobs.pop((str(root),'codex'))  # a restarted backend reads the durable failure/consent
            installer.install(service, {'id':'codex','fromClick':True}, events.append)
            completed = terminal(); assert completed['state']=='completed' and completed['version']=='fixture-harness 1.0'
            assert events==['codex'] and len(calls)==2 and calls[0][1]==calls[1][1]==approval
            receipt = json.loads((root/'managed/connections/codex.json').read_text(encoding='utf-8'))
            assert receipt.get('version')==completed['version']
        return {'consentRequired':True,'unrelatedConsentRefused':True,'failurePersisted':True,
                'restartRetrySameConsent':True,'verifiedVersion':completed['version'],
                'boundary':'Real install state/approval/progress persistence and hidden child process; finite package transport fixture, no provider install'}
    finally:
        service.close()


# ------------------------------------------------------------------ sign out, forget key and the bound manual checks
# Everything below runs on a scratch root and a scratch home. The harnesses are small fake programs written into the
# scratch home: they answer --version, their own status command and their own sign-out the way the real ones do, and
# keep a fake sign-in file there. The API keys are fake strings in Neyvia's own key store on the scratch root. No real
# harness, account, sign-in file or key is read or changed, and no window opens (OpenCode's terminal is a dry run).

_FAKE_HARNESS = r'''
import json, sys
from pathlib import Path
name, home, args = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
signin = home / (".fake-" + name) / "signed-in.json"
if args[:1] == ["--version"]:
    print({"claude": "9.9.9 (Claude Code, Neyvia proof fake)", "codex": "codex-cli 9.9.9 (Neyvia proof fake)",
           "gptme": "gptme v9.9.9 (Neyvia proof fake)", "opencode": "1.19.3"}[name]); sys.exit(0)
if name == "opencode":
    # OpenCode 1.19.3 as measured: names-only `auth list` (ANSI, bullets), its own saved Go key wins over
    # OPENCODE_API_KEY, `run` sends one chat request to the configured opencode-go baseURL, `session delete` removes it.
    import os, urllib.request, urllib.error
    sys.stdout.reconfigure(encoding="utf-8")  # the real one writes UTF-8 box characters
    state = home / ".fake-opencode"
    state.mkdir(parents=True, exist_ok=True)
    stored = [line for line in (state / "stored.txt").read_text(encoding="utf-8").splitlines() if line] if (state / "stored.txt").is_file() else []
    go_key = (state / "go-key.txt").read_text(encoding="utf-8").strip() if (state / "go-key.txt").is_file() else ""
    if args[:2] == ["auth", "list"]:
        dot, bar = "\x1b[34m●\x1b[39m", "\x1b[90m│\x1b[39m"
        rows = [("OpenCode Go", "api")] if go_key else []
        rows += [(label, "api") for label in stored]
        env = [("OpenCode", "OPENCODE_API_KEY"), ("OpenCode Go", "OPENCODE_API_KEY")] if os.environ.get("OPENCODE_API_KEY") else []
        out = ["\x1b[90m┌\x1b[39m  Credentials \x1b[90m~\\.local\\share\\opencode\\auth.json", bar]
        out += [f"{dot}  {label} \x1b[90m{kind}" for label, kind in rows] + [f"\x1b[90m└\x1b[39m  {len(rows)} credentials", "",
                "\x1b[90m┌\x1b[39m  Environment", bar] + [f"{dot}  {label} \x1b[90m{var}" for label, var in env]
        print("\n".join(out)); sys.exit(0)
    if args[:1] == ["run"]:
        with (state / "runs.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(args) + "\n")
        base = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])["provider"]["opencode-go"]["options"]["baseURL"]
        key = go_key or os.environ.get("OPENCODE_API_KEY", "")
        request = urllib.request.Request(base + "/chat/completions", data=b"{}", method="POST",
                                         headers={"authorization": "Bearer " + key, "content-type": "application/json"})
        try:
            status = urllib.request.urlopen(request, timeout=20).status
        except urllib.error.HTTPError as error:
            status = error.code
        print(json.dumps({"type": "error", "sessionID": "ses_neyviaProofFake01", "error": {"name": "APIError", "data": {"statusCode": status}}}))
        sys.exit(1)
    if args[:2] == ["session", "delete"]:
        with (state / "deleted.txt").open("a", encoding="utf-8") as stream:
            stream.write(args[2] + "\n")
        print("Session " + args[2] + " deleted"); sys.exit(0)
if name == "claude" and args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": signin.is_file()})); sys.exit(0)
if name == "claude" and args[:2] == ["auth", "logout"]:
    signin.unlink(missing_ok=True); print("Successfully logged out from your Anthropic account."); sys.exit(0)
if name == "codex" and args[:2] == ["login", "status"]:
    print("Not logged in"); sys.exit(1)
if name == "gptme" and "--non-interactive" in args:
    word = Path("connection-check.txt").read_text(encoding="utf-8").strip()
    print(json.dumps({"type": "tool_use", "name": "read", "input": {"path": "connection-check.txt"}}))
    print(json.dumps({"type": "result", "result": word})); sys.exit(0)
print("unsupported in the proof fake: " + " ".join(args), file=sys.stderr); sys.exit(2)
'''


def _fake_bin(home: Path) -> dict[str, str]:
    folder = home / "fake-bin"
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "fake_harness.py"
    script.write_text(_FAKE_HARNESS, encoding="utf-8")
    return {"script": str(script), "folder": str(folder)}


def _shim(home: Path, name: str) -> str:
    """A launcher like npm's, so Neyvia runs the fake exactly as it runs a real harness."""
    from .proof_contracts import write_launcher
    paths = _fake_bin(home)
    return str(write_launcher(paths["folder"], name, sys.executable, "-I", paths["script"], name, home))


class _KeyOwner:
    """The PC service's own key-store methods (FluxioWebBackend's), bound to a scratch root instead of the live one."""

    def __init__(self, root: Path):
        import threading
        from .web_backend import FluxioWebBackend, _load_persisted_provider_secrets
        for name in ("_fresh_provider_auth_presence", "_publish_provider_secret_updates", "_replace_persisted_provider_secret_cache_locked",
                     "_provider_env"):
            setattr(self, name, getattr(FluxioWebBackend, name).__get__(self))
        self.root = root
        self._provider_secrets_lock = threading.RLock()
        self.provider_secrets = _load_persisted_provider_secrets(root)
        self._persisted_provider_secret_ids = set(self.provider_secrets)


class _Scratch:
    """Scratch root + home, the fakes on PATH lookups, and this module's process-wide caches put back afterwards."""

    def __init__(self, base: Path):
        import os as _os
        from unittest.mock import patch as _patch
        self.root, self.home = base / "root", base / "home"
        self.root.mkdir(parents=True, exist_ok=True)
        self.home.mkdir(parents=True, exist_ok=True)
        self.found: dict[str, str] = {}
        # HOME differs from the profile folder on purpose: the key-presence check then looks only inside HOME (it reads
        # other apps' sign-in stores for presence), and the WSL lookup is off, so nothing outside the scratch is read.
        env = {"HOME": str(self.home), "USERPROFILE": str(base / "profile"), "KIMI_SHARE_DIR": str(self.home / ".kimi"),
               "HERMES_HOME": str(self.home / ".hermes"), "OPENCLAW_STATE_DIR": str(self.home / ".openclaw"),
               "FLUXIO_DISABLE_WSL_AUTH_DISCOVERY": "1",
               # The runtime environment adds keys from the managed runtime home; keep that one in the scratch too.
               "NEYVIA_MANAGED_RUNTIME_ROOT": str(base / "managed-runtime")}
        self._env = _patch.dict(_os.environ, env)
        from . import provider_keys
        # The provider key cards stay offline unless a case points them at its own loopback stand-in: an address no
        # request can leave for (urllib refuses the scheme at once).
        offline = "neyvia-proof-offline://"
        self._patches = [_patch.dict(provider_keys.ENDPOINTS, {name: [(offline + name, style) for _, style in rows]
                                                               for name, rows in provider_keys.ENDPOINTS.items()}),
                         _patch.object(connections, "GO_UPSTREAM", offline + "opencode-go"),
                         _patch.object(connections, "_which", lambda command, root: self.found.get(command, "")),
                         _patch.object(connections, "_local_card", lambda root: {
                             "id": "local-models", "kind": "local", "label": "Local models", "about": "Models running on this PC, free and private.",
                             "provable": False, "version": "", "docs": None, "state": "not-installed", "why": "No local model server found.",
                             "fix": {"kind": "link", "label": "Get Ollama", "command": "", "url": "https://ollama.com/download"}, "servers": []})]

    def __enter__(self):
        import copy
        import os as _os
        from .web_backend import PROVIDER_SECRET_ENV
        self._saved = (copy.deepcopy(connections._cache), dict(connections._proving), set(connections._signing), set(connections._signing_out), dict(connections._late))
        self._env.start()
        (self.root.parent / "profile").mkdir(exist_ok=True)
        every_key_name = {name for spec in connections.KEY_SPECS.values() for name in spec.get("env", ())}
        for name in {*PROVIDER_SECRET_ENV.values(), *every_key_name, "OPENCODE_GO_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "XAI_API_KEY", "HERMES_AUTH_STORE",
                     "FLUXIO_RUNTIME_HOME", "SYNTELOS_RUNTIME_HOME", "MINIMAX_OAUTH_TOKEN", "FLUXIO_MINIMAX_OPENCLAW_OAUTH_PRESENT"}:
            _os.environ.pop(name, None)  # the person's own environment never leaks into the scratch keys
        for item in self._patches:
            item.start()
        connections._cache.update(at=0.0, value=None, running=False, partial={})
        connections._late.clear()
        from .neyvia_workspace_tools import WorkspaceTools
        self.service = WorkspaceTools(self.root)
        # Keep a real SQLite connection open across this fixture's requests.
        # Each production connect() still commits independently and reads fresh
        # rows; only repeated last-connection WAL checkpoints are avoided.
        self._connection = self.service.bus.connection_scope()
        self._connection.__enter__()
        return self

    def backend(self):
        self.service.backend = _KeyOwner(self.root)
        return self.service.backend

    def inspect(self, ident: str) -> dict:
        # A reading already running may have started before the fakes this case just wrote: let it finish first, so
        # the forced reading below is the one that sees them.
        deadline = time.monotonic() + 60
        while connections._cache.get("running") and time.monotonic() < deadline:
            time.sleep(0.1)
        connections._cache["at"] = 0.0
        deadline = time.monotonic() + 60
        force = True
        while True:
            # Ask for one fresh reading, then observe that reading settling.
            # Re-forcing every poll can restart the probe just as it finishes.
            with self.service.bus.connection_scope():
                card = connections.call(self.service, "connections.inspect", {"id": ident, "force": force})
            force = False
            with connections._lock:
                running = connections._cache["running"]
            if not running and card["state"] != "checking":
                return card
            if time.monotonic() > deadline:
                raise AssertionError(f"the {ident} card never settled: {card.get('state')}")
            time.sleep(0.2)

    def __exit__(self, *exc):
        deadline = time.monotonic() + 30
        while connections._cache.get("running") and time.monotonic() < deadline:
            time.sleep(0.1)
        for item in reversed(self._patches):
            item.stop()
        self._env.stop()
        try:
            self._connection.__exit__(*exc)
            self.service.close()
        finally:
            cache, proving, signing, signing_out, late = self._saved
            connections._cache.clear(); connections._cache.update(cache)
            connections._proving.clear(); connections._proving.update(proving)
            connections._signing.clear(); connections._signing.update(signing)
            connections._signing_out.clear(); connections._signing_out.update(signing_out)
            connections._late.clear(); connections._late.update(late)
        return False


def _refuses(call, *words) -> str:
    try:
        call()
    except (ValueError, PermissionError) as error:
        text = str(error)
        if not all(word.lower() in text.lower() for word in words):
            raise AssertionError(f"refused, but not in the plain words expected ({words}): {text}") from None
        return text
    raise AssertionError("an action that must be refused went through")


def _signout(base: Path) -> dict:
    from .manual_check_proof import require
    from .proof_contracts import write_launcher
    with _Scratch(base) as box:
        backend = box.backend()
        box.found["claude"] = _shim(box.home, "claude")
        box.found["opencode"] = str(write_launcher(Path(box.found["claude"]).parent, "opencode", sys.executable, "-I", "-c", "pass"))
        signin = box.home / ".fake-claude" / "signed-in.json"
        signin.parent.mkdir(parents=True, exist_ok=True)
        signin.write_text("{\"fake\": true}", encoding="utf-8")

        card = box.inspect("claude-code")
        # The bound sign-in check on the real card a finished sign-in produces, and on cards that miss it.
        signed_in = require("connections", "overview", "signed-in", card, inputs={"id": "claude-code"},
                            misses=[{**card, "state": "needs-signin"}, {**card, "fix": {"kind": "terminal", "label": "Sign in with Claude"}}],
                            tool="neyvia.connections.inspect", args={"id": "claude-code"})
        offer = card.get("signout") or {}
        assert card["state"] == "connected" and offer.get("kind") == "hidden" and offer.get("command") == "claude auth logout", card
        box.service.bus.put(connections.RECEIPT_KEY, {"claude-code": {"id": "claude-code", "ok": True, "steps": []}})
        request = lambda **extra: connections.request(backend, box.service, {"operation": "signout", "id": "claude-code", **extra}, "POST")
        _refuses(lambda: request(confirm=True), "person")
        _refuses(lambda: request(fromClick=True), "confirm")
        _refuses(lambda: connections.call(box.service, "connections.signout", {"id": "claude-code", "fromClick": True, "confirm": True}), "person's own control")
        assert signin.is_file(), "a refused sign-out changed the sign-in"
        done = request(fromClick=True, confirm=True)
        after = box.inspect("claude-code")
        assert done["signedOut"] is True and done["ran"] == "claude auth logout" and not signin.exists(), done
        assert after["state"] == "needs-signin" and after.get("fix", {}).get("providerId") == "claude-code" and "signout" not in after, after
        assert "claude-code" not in (box.service.bus.get(connections.RECEIPT_KEY, {}) or {}), "the old Test it receipt survived the sign-out"

        # OpenCode asks which provider to sign out of: its own sign-out opens in the person's terminal (dry run here).
        opened = connections.request(backend, box.service, {"operation": "signout", "id": "opencode", "fromClick": True, "confirm": True, "dryRun": True}, "POST")
        assert opened["argv"][0] == "wt" and opened["argv"][-1].endswith("auth logout") and opened["launched"] is False, opened
        gptme = _refuses(lambda: connections.request(backend, box.service, {"operation": "signout", "id": "gptme", "fromClick": True, "confirm": True}, "POST"),
                         "API keys")
        return {"signedInCheck": signed_in, "ran": done["ran"], "fakeSignInRemoved": True, "cardAfter": after["state"],
                "receiptDropped": True, "opencodeTerminal": opened["argv"][-1], "gptme": gptme[:80],
                "refusals": ["no click", "no confirm", "agent tool"]}


def _forget_key(base: Path) -> dict:
    import os as _os
    from .web_backend import _write_persisted_provider_secrets, _read_provider_secret_store
    with _Scratch(base) as box:
        _write_persisted_provider_secrets(box.root, {"openrouter": "sk-or-neyvia-proof-fake-0001", "anthropic": "sk-ant-neyvia-proof-fake-0002"})
        backend = box.backend()
        _os.environ["OPENAI_API_KEY"] = "neyvia-proof-fake-environment-key"
        card = box.inspect("api-keys")
        rows = {row["id"]: row["saved"] for row in card.get("keys") or []}
        assert rows == {"openai": False, "anthropic": True, "openrouter": True} and card["signout"]["kind"] == "forget", card
        forget = lambda provider, **extra: connections.request(backend, box.service, {"operation": "forget-key", "provider": provider, **extra}, "POST")
        _refuses(lambda: forget("openrouter", fromClick=True), "confirm")
        not_ours = _refuses(lambda: forget("openai", fromClick=True, confirm=True), "did not save", "environment")
        done = forget("openrouter", fromClick=True, confirm=True)
        left = _read_provider_secret_store(box.root)
        after = box.inspect("api-keys")
        assert done["forgotten"] is True and done["stillFound"] is False and set(left) == {"anthropic"}, (done, sorted(left))
        assert {row["id"]: row["saved"] for row in after["keys"]} == {"openai": False, "anthropic": True}, after
        assert _os.environ["OPENAI_API_KEY"] == "neyvia-proof-fake-environment-key", "a key Neyvia did not save was touched"
        return {"forgotten": "openrouter", "storeAfter": sorted(left), "cardAfter": after["why"], "notOurs": not_ours[:90]}


def _bound_checks(base: Path) -> dict:
    """install-done and round-trip, each on the real result of its goal (fake harness, fake key) and failing on misses."""
    from unittest.mock import patch as _patch
    from . import connections_install as installer
    from .manual_check_proof import require
    from .web_backend import _write_persisted_provider_secrets
    with _Scratch(base) as box:
        backend = box.backend()

        def package(ident, folder, emit, approval):
            emit("Local package fixture: writing the fake codex launcher")
            box.found["codex"] = _shim(box.home, "codex")
            done = installer.run_hidden([box.found["codex"], "--version"], folder, emit, timeout=30)
            return done.stdout.strip()

        with _patch.object(installer, "install_package", package), _patch.object(installer, "neyvia_managed_runtime_root", lambda: box.root / "managed"):
            asked = connections.request(backend, box.service, {"operation": "install", "id": "codex", "fromClick": True}, "POST")
            approval = asked.get("approvalId") or (asked.get("approval") or {}).get("id")
            started = connections.request(backend, box.service, {"operation": "install", "id": "codex", "fromClick": True, "consent": True,
                                                                  "approvalId": approval, "wait": 60}, "POST")
            card = connections.call(box.service, "connections.inspect", {"id": "codex"})
        assert started.get("settled") is True, started
        installing = {**card, "state": "installing", "installed": False, "install": {**card["install"], "state": "installing"}}
        install_done = require("connections", "overview", "install-done", card, inputs={"id": "codex"},
                               misses=[installing, {**card, "install": {**card["install"], "state": "failed"}}, {**card, "version": ""}],
                               tool="neyvia.connections.inspect", args={"id": "codex"})
        version = card.get("version")

        _write_persisted_provider_secrets(box.root, {"openrouter": "sk-or-neyvia-proof-fake-0003"})
        backend = box.backend()
        box.found["gptme"] = _shim(box.home, "gptme")
        gptme = box.inspect("gptme")
        assert gptme["state"] == "configured", gptme
        from .web_backend import FluxioWebBackend
        from .proof_credential_guard import prepare_broker_fixture
        prepare_broker_fixture(box.root)
        service = FluxioWebBackend(box.root, box.root)  # a chat of this harness runs in Neyvia's own service
        backend.dispatch, backend.neyvia_mcp = service.dispatch, service.neyvia_mcp
        import os as _os
        programs = str(Path(box.found["gptme"]).parent) + _os.pathsep + _os.environ.get("PATH", "")
        with _patch.dict(_os.environ, {"PATH": programs}):  # the chat looks its harness up as any program
            proved = connections.request(backend, box.service, {"operation": "prove", "id": "gptme", "fromClick": True, "wait": 120}, "POST")
        card = connections.call(box.service, "connections.inspect", {"id": "gptme"})
        steps = [dict(step) for step in (card.get("proof") or {}).get("steps") or []]
        no_tool = {**card, "proof": {**card["proof"], "steps": [{**step, "ok": False} if step["step"] == "tool call" else step for step in steps]}}
        round_trip = require("connections", "overview", "round-trip", card, inputs={"id": "gptme"},
                             misses=[no_tool, {**card, "proof": {**card["proof"], "ok": False}}, {**card, "state": "needs-signin"}],
                             tool="neyvia.connections.inspect", args={"id": "gptme"})
        return {"installDone": install_done, "installedVersion": version, "proveFinished": proved.get("finished"),
                "roundTrip": round_trip, "steps": [(step["step"], step["ok"]) for step in steps]}


_GO_EXPIRED, _GO_FRESH = "neyvia-proof-fake-go-expired-0001", "neyvia-proof-fake-go-fresh-0002"


def _opencode_go(base: Path) -> dict:
    """OpenCode Go on the OpenCode card: detected, an expired key offers Renew (OpenCode Go's own key prompt), and a
    fresh key reads connected, whether OpenCode saved it (checked through the relay) or Neyvia did. A fake OpenCode
    in the measured 1.19.3 shapes and a loopback stand-in for OpenCode Go; no real key, account or window."""
    import os as _os
    import subprocess as _subprocess
    import threading
    from http.server import BaseHTTPRequestHandler
    from unittest.mock import patch as _patch
    from . import opencode_go_key
    from .proof_ports import proof_port
    from .web_backend import _read_provider_secret_store
    seen: list[str] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            header = self.headers.get("authorization") or ""
            seen.append({"Bearer " + _GO_FRESH: "fresh", "Bearer " + _GO_EXPIRED: "expired"}.get(header, "other"))
            if self.path != "/v1/models":
                status, body = 404, {"error": {"message": "not found"}}
            elif seen[-1] == "fresh":
                status, body = 200, {"object": "list", "data": [{"id": "deepseek-v4.1-flash"}]}
            elif seen[-1] == "expired":  # the provider's real answer, word for word (20 Oct 2026)
                status, body = 401, {"error": {"type": "authentication_error", "code": "api_key_expired", "message":
                                     "This API key has expired. Create a new API key in OpenCode Console and replace it in your "
                                     "client or secret store. Signing in again will not renew this key."}}
            else:
                status, body = 401, {"error": {"type": "server_error", "message": "Invalid credential"}}
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            return

    server = opencode_go_key.OwnPort(("127.0.0.1", proof_port(48477)), Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    saved_checks = dict(connections._go_checks)
    connections._go_checks.clear()
    try:
        with _Scratch(base) as box, _patch.object(connections, "GO_UPSTREAM", f"http://127.0.0.1:{server.server_address[1]}/v1"), \
                _patch.object(connections, "GO_RELAY_PORT", proof_port(48492)):
            backend = box.backend()
            fake = box.found["opencode"] = _shim(box.home, "opencode")
            state = box.home / ".fake-opencode"
            state.mkdir(parents=True, exist_ok=True)
            secret_free = lambda card: _GO_EXPIRED not in json.dumps(card) and _GO_FRESH not in json.dumps(card)
            renew_line = f"echo {connections.GO_HINT} & " + _subprocess.list2cmdline([fake, "auth", "login", "--provider", "opencode-go"])

            # 1. Only an OpenCode Zen key: not OpenCode Go. Connect opens the OpenCode Go key field; OpenCode's own
            #    sign-in for OpenCode Go (never the URL form) is the alternative.
            (state / "stored.txt").write_text("OpenCode\n", encoding="utf-8")
            card = box.inspect("opencode")
            assert card["state"] == "needs-signin" and card["opencodeGo"] == {"stored": False, "environment": False}, card
            assert card["fix"] == {**connections.GO_PASTE, "label": "Add OpenCode key"} and not card.get("signinTerminal"), card["fix"]

            # 2. The expired key in the environment: detected, checked for real, Renew opens the key field.
            (state / "stored.txt").write_text("OpenCode\nOpenRouter\n", encoding="utf-8")
            _os.environ["OPENCODE_API_KEY"] = _GO_EXPIRED
            card = box.inspect("opencode")
            go = card["opencodeGo"]
            assert go["environment"] and not go["stored"] and go["verdict"] == "expired" and go["source"] == "environment", (
                go, {name: row.get("message") for name, row in connections._go_checks.items()})
            fix = card["fix"]
            assert card["state"] == "needs-signin" and "expired" in card["why"] and "OpenRouter" in card["why"], card
            assert fix == {**connections.GO_PASTE, "label": "Renew OpenCode Go key"}, fix
            assert secret_free(card) and seen[-1] == "expired", "the key reached the card, or OpenCode Go was not asked"
            opened = connections.request(backend, box.service, {"operation": "connect", "id": "opencode", "fromClick": True, "terminal": True, "dryRun": True}, "POST")
            assert opened["method"] == "provider" and opened["launched"] is False and "argv" not in opened, opened
            keys = box.inspect("api-keys")
            assert keys["fix"] == {**connections.GO_PASTE, "label": "Replace OpenCode Go key"} and "expired" in keys["why"], keys
            assert not card.get("signinTerminal")

            # 3. Pasting in Neyvia: refused without a click, for a key with spaces and for an expired key (nothing saved);
            #    a fresh key is checked, then saved in Neyvia's own store, and Neyvia's runs pass it on over the stale one.
            save = lambda secret, **extra: connections.request(backend, box.service, {"operation": "save-key", "provider": "opencode-go", "secret": secret, **extra}, "POST")
            _refuses(lambda: save(_GO_FRESH), "person")
            _refuses(lambda: save("two words " + _GO_FRESH, fromClick=True), "no spaces")
            stale_paste = save(_GO_EXPIRED, fromClick=True)
            assert stale_paste["saved"] is False and stale_paste["verdict"] == "expired" and "opencode-go" not in _read_provider_secret_store(box.root), stale_paste
            pasted = save(_GO_FRESH, fromClick=True)
            assert pasted["saved"] is True and _GO_FRESH not in json.dumps(pasted) and _GO_EXPIRED not in json.dumps(stale_paste), pasted
            assert set(_read_provider_secret_store(box.root)) == {"opencode-go"}, "the pasted key was not kept in Neyvia's store"
            card = box.inspect("opencode")
            assert card["state"] == "connected" and card["authenticatedLive"] is True and card["opencodeGo"]["source"] == "neyvia", card
            assert "the key Neyvia saved" in card["why"] and not card.get("fix") and secret_free(card), card
            keys = box.inspect("api-keys")
            assert keys["fix"]["label"] == "Add or change keys" and secret_free(keys), keys

            # A deliberately stale OpenCode store cannot shadow the key explicitly
            # chosen by Neyvia. The supported config env reference selects it.
            (state / "go-key.txt").write_text(_GO_EXPIRED, encoding="utf-8")
            card = box.inspect("opencode")
            assert card["state"] == "connected" and card["opencodeGo"]["source"] == "neyvia", card
            from .web_backend import FluxioWebBackend
            class Holder:
                root = box.root
                provider_secrets = {"opencode-go": _GO_FRESH}
            env = FluxioWebBackend._provider_env(Holder())
            options = json.loads(env["OPENCODE_CONFIG_CONTENT"])["provider"]["opencode-go"]["options"]
            assert options["apiKey"] == "{env:OPENCODE_API_KEY}"
            assert env["OPENCODE_API_KEY"] == _GO_FRESH and _GO_FRESH not in env["OPENCODE_CONFIG_CONTENT"]
            assert (state / "go-key.txt").read_text(encoding="utf-8") == _GO_EXPIRED
            return {"chatgptLogin": "hidden provider flow", "expired": fix["label"] + " (key field)",
                    "expiredPasteRefused": stale_paste["why"], "savedInNeyvia": "connected",
                    "staleOpenCodeStorePreserved": True, "explicitKeyReference": options["apiKey"], "upstreamSaw": seen}
    finally:
        server.shutdown()
        server.server_close()
        connections._go_checks.clear()
        connections._go_checks.update(saved_checks)


_K = {name: f"neyvia-proof-fake-{name}-{index:04d}" for index, name in enumerate(
    ("openai-bad", "openai-old", "openai-good", "anthropic-good", "openrouter-bad", "openrouter-good", "minimax-cn",
     "kimi-down", "moonshot-good", "go-fresh", "gemini-bad", "gemini-good", "deepseek-good"), start=10)}


def _every_key(base: Path) -> dict:
    """Every provider key Neyvia knows is its own card: found where (names only), checked with the provider's free key
    check, replaced from its own field. One loopback stand-in answers for every provider in the shapes measured on
    20 Oct 2026; fake keys only, Hermes' own status is a stand-in, no real key, account, store or window."""
    import os as _os
    import threading
    from http.server import BaseHTTPRequestHandler
    from unittest.mock import patch as _patch
    from . import hermes_claude_subscription, opencode_go_key, provider_keys
    from .proof_ports import proof_port
    from .web_backend import _read_provider_secret_store, _write_persisted_provider_secrets
    seen: list[tuple[str, str, str]] = []  # (provider path, header style, which fake key)
    accept = {"openai": {_K["openai-good"]}, "anthropic": {_K["anthropic-good"]}, "openrouter": {_K["openrouter-good"]},
              "minimax": set(), "minimaxi": {_K["minimax-cn"]}, "kimi": set(), "moonshot": {_K["moonshot-good"]},
              "opencode-go": {_K["go-fresh"]}, "gemini": {_K["gemini-good"]}, "deepseek": {_K["deepseek-good"]}}
    refusal = {  # each provider's own words for a key it does not take (measured with a fake key)
        "openai": lambda key: {"error": {"message": f"Incorrect API key provided: {key[:8]}{'*' * 19}{key[-4:]}. You can find your API key "
                                                    "at https://platform.openai.com/account/api-keys.", "type": "invalid_request_error", "code": "invalid_api_key"}},
        "anthropic": lambda key: {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}},
        "openrouter": lambda key: {"error": {"message": "User not found.", "code": 401}},
        "minimax": lambda key: {"type": "error", "error": {"type": "authorized_error", "message": "login fail: Please carry the API secret key in the 'Authorization' field of the request header (1004)"}},
        "kimi": lambda key: {"error": {"message": "The API Key appears to be invalid or may have expired. Please verify your credentials and try again.", "type": "invalid_authentication_error"}},
        "opencode-go": lambda key: {"error": {"type": "server_error", "message": "Invalid credential"}},
        "gemini": lambda key: {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}},
        "deepseek": lambda key: {"error": {"message": f"Authentication Fails, Your api key: ****{key[-4:]} is invalid", "type": "authentication_error"}},
    }
    refusal.update(minimaxi=refusal["minimax"], moonshot=refusal["kimi"])

    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            provider = self.path.strip("/").split("/")[0]
            bearer = (self.headers.get("authorization") or "")[7:]
            key, style = ((self.headers.get("x-api-key"), "x-api-key") if self.headers.get("x-api-key") else
                          (self.headers.get("x-goog-api-key"), "x-goog-api-key") if self.headers.get("x-goog-api-key") else (bearer, "bearer"))
            if provider == "anthropic" and self.headers.get("anthropic-version") != "2023-06-01":
                key = ""
            seen.append((provider, style, next((name for name, value in _K.items() if value == key), "other")))
            if key == _K["kimi-down"]:
                status, body = 500, {"error": {"message": "upstream overloaded"}}
            elif key in accept.get(provider, set()):
                status, body = 200, {"object": "list", "data": [{"id": "fixture-model"}]}
            else:
                status, body = (400 if provider == "gemini" else 401), refusal.get(provider, refusal["openrouter"])(key or "none")
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            return

    server = opencode_go_key.OwnPort(("127.0.0.1", proof_port(48494)), Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = f"http://127.0.0.1:{server.server_address[1]}"
    endpoints = {"openai": [(here + "/openai/v1/models", "bearer")], "anthropic": [(here + "/anthropic/v1/models", "anthropic")],
                 "openrouter": [(here + "/openrouter/api/v1/key", "bearer")],
                 "minimax": [(here + "/minimax/v1/models", "bearer"), (here + "/minimaxi/v1/models", "bearer")],
                 "kimi-code": [(here + "/kimi/coding/v1/models", "bearer"), (here + "/moonshot/v1/models", "bearer")],
                 "gemini": [(here + "/gemini/v1beta/models", "google")], "deepseek": [(here + "/deepseek/models", "bearer")]}
    saved_checks = dict(connections._go_checks)
    connections._go_checks.clear()
    try:
        with _Scratch(base) as box, _patch.dict(provider_keys.ENDPOINTS, endpoints), \
                _patch.object(connections, "GO_UPSTREAM", here + "/opencode-go/v1"), \
                _patch.object(connections, "_runtime_env", lambda root: {}):
            fakes = list(_K.values())
            secret_free = lambda value: not any(key in json.dumps(value, default=str) for key in fakes)
            cards = lambda: {card["id"]: card for card in connections.status(box.service.backend, box.service)["cards"]}

            # 1. Nothing anywhere: every provider is its own card, not set up, with its own field as the next step.
            box.backend()
            box.inspect("api-keys")
            first = cards()
            assert [ident for ident in connections.ORDER if ident.startswith("key-")] == list(connections.KEY_CARD_IDS), connections.ORDER
            for provider, spec in connections.KEY_SPECS.items():
                card = first["key-" + provider]
                assert spec["paste"], provider
                expected_fix = connections.connections_auth.offer(card["id"], spec["label"]) if provider in {"openrouter", "minimax", "gemini"} else {**connections.key_paste(provider), "label": f"Add {spec['label']} key"}
                if provider == "gemini":  # Google sign-in, named with what it costs; pasting a key stays on the card
                    assert card["paste"] is True, card
                    expected_fix = {**expected_fix, "label": "Sign in with Google (API pricing)"}
                assert card["state"] == "not-installed" and card["fix"] == expected_fix, card
                assert card["keyPage"].startswith("https://") and card["sources"] == [], card
            # Claude through Hermes is a Hermes option (its runtime row), never a key card here.
            assert "key-hermes-anthropic" not in first, sorted(first)

            # 2. Keys found: a wrong OpenAI key in the environment (and an older one Neyvia saved for Codex), a good
            #    Anthropic key, a Kimi key the provider can't check right now, an OpenRouter key only in OpenClaw's store
            #    and a MiniMax sign-in file (names only: Neyvia never reads those values).
            _write_persisted_provider_secrets(box.root, {"openai-codex": _K["openai-old"]})
            backend = box.backend()
            _os.environ.update(OPENAI_API_KEY=_K["openai-bad"], ANTHROPIC_API_KEY=_K["anthropic-good"], KIMI_API_KEY=_K["kimi-down"],
                               OPENCODE_API_KEY=_K["go-fresh"])
            store = box.home / ".openclaw" / "agents" / "main" / "agent" / "auth-profiles.json"
            store.parent.mkdir(parents=True, exist_ok=True)
            store.write_text(json.dumps({"profiles": {"openrouter:default": {"provider": "openrouter", "token": "fixture"}}}), encoding="utf-8")
            (box.home / ".minimax").mkdir(exist_ok=True)
            (box.home / ".minimax" / "oauth_creds.json").write_text("{}", encoding="utf-8")
            box.inspect("api-keys")
            now = cards()
            openai, anthropic, kimi = now["key-openai"], now["key-anthropic"], now["key-kimi-code"]
            # Neyvia's saved key (the Codex alias) is the one it passes on, over the environment's.
            assert openai["state"] == "needs-signin" and openai["check"]["verdict"] == "refused" and openai["check"]["source"] == "neyvia", openai
            assert openai["fix"] == {**connections.key_paste("openai"), "label": "Replace OpenAI key"} and "refused" in openai["why"], openai
            assert [row["id"] for row in openai["sources"]] == ["neyvia", "environment"] and openai["sources"][0]["used"], openai["sources"]
            scrubbed = connections._go_checks["held:openai"]["message"]
            assert "*" not in scrubbed and "[key]" in scrubbed, "the provider's masked copy of the key was kept"
            assert anthropic["state"] == "connected" and "accepted the key in this PC's environment" in anthropic["why"], anthropic
            assert ("anthropic", "x-api-key", "anthropic-good") in seen, "Anthropic was not asked with its own key header"
            assert kimi["state"] == "configured" and "did not answer" in kimi["why"] and kimi["check"]["verdict"] == "unknown", kimi
            router, minimax = now["key-openrouter"], now["key-minimax"]
            assert router["state"] == "configured" and [row["id"] for row in router["sources"]] == ["openclaw"] and "never reads" in router["why"], router
            assert router["fix"]["kind"] == "provider" and router["fix"]["providerId"] == "key-openrouter", router
            assert [row["id"] for row in minimax["sources"]] == ["minimax-signin"] and minimax["state"] == "configured", minimax
            assert now["key-opencode-go"]["state"] == "connected", now["key-opencode-go"]
            keys = now["api-keys"]
            assert keys["fix"] == {**connections.key_paste("openai"), "label": "Replace OpenAI key"} and "OpenAI key Neyvia passes on" in keys["why"], keys
            assert {row["id"]: (row.get("check") or {}).get("verdict") for row in keys["keys"]}["anthropic"] == "ok", keys["keys"]
            assert secret_free(now), "a key reached a card"

            # 3. Pasting: only a click, only providers with a key field, one piece of text; a refused paste is not saved;
            #    an accepted one replaces Neyvia's key (and the Codex alias), and the card reads connected at once.
            save = lambda provider, secret, **extra: connections.request(backend, box.service, {"operation": "save-key", "provider": provider, "secret": secret, **extra}, "POST")
            _refuses(lambda: save("openai", _K["openai-good"]), "person")
            _refuses(lambda: save("hermes-anthropic", _K["openai-good"], fromClick=True), "keys panel")
            _refuses(lambda: save("perplexity", _K["openai-good"], fromClick=True), "keys panel")
            _refuses(lambda: save("anthropic", "two words " + _K["anthropic-good"], fromClick=True), "no spaces")
            refused = save("openrouter", _K["openrouter-bad"], fromClick=True)
            assert refused["saved"] is False and refused["verdict"] == "refused" and "OpenRouter refused" in refused["why"], refused
            assert "openrouter" not in _read_provider_secret_store(box.root), "a refused key was saved"
            answers = [refused]
            # Gemini refuses a key with 400 (its own words say so): that is a refusal, not "did not answer".
            wrong = save("gemini", _K["gemini-bad"], fromClick=True)
            assert wrong["saved"] is False and wrong["verdict"] == "refused" and "Gemini refused" in wrong["why"], wrong
            assert ("gemini", "x-goog-api-key", "gemini-bad") in seen, "Gemini was not asked with its own key header"
            answers.append(wrong)
            for provider, secret in (("openrouter", _K["openrouter-good"]), ("openai", _K["openai-good"]), ("minimax", _K["minimax-cn"]),
                                     ("kimi-code", _K["moonshot-good"]), ("gemini", _K["gemini-good"]), ("deepseek", _K["deepseek-good"])):
                done = save(provider, secret, fromClick=True)
                answers.append(done)
                assert done["saved"] is True and done["verdict"] == "ok", (provider, done)
            held = _read_provider_secret_store(box.root)
            assert set(held) == {"openrouter", "openai", "openai-codex", "minimax-cn", "kimi-code", "gemini", "deepseek"}, sorted(held)
            # The runs get them under the names their tools read (OpenCode reads Gemini's as GOOGLE_GENERATIVE_AI_API_KEY).
            run_env = backend._provider_env()
            assert run_env.get("GEMINI_API_KEY") == run_env.get("GOOGLE_GENERATIVE_AI_API_KEY") == _K["gemini-good"], "Gemini's key does not reach the runs"
            assert run_env.get("DEEPSEEK_API_KEY") == _K["deepseek-good"], "DeepSeek's key does not reach the runs"
            assert held["openai"] == held["openai-codex"] == _K["openai-good"], "the older Codex key still shadows the new OpenAI key"
            assert held["minimax-cn"] == _K["minimax-cn"] and held["kimi-code"] == _K["moonshot-good"], "a key was saved under the wrong id"
            box.inspect("api-keys")
            after = cards()
            assert after["key-openai"]["state"] == "connected" and "the key Neyvia saved" in after["key-openai"]["why"], after["key-openai"]
            assert "This PC's environment" in after["key-openai"]["why"], "the stale environment key is no longer named"
            assert after["key-openrouter"]["state"] == "connected" and "OpenClaw's store" in after["key-openrouter"]["why"], after["key-openrouter"]
            assert after["key-minimax"]["state"] == "connected" and "mainland" in after["key-minimax"]["why"], after["key-minimax"]
            assert after["key-kimi-code"]["state"] == "connected", after["key-kimi-code"]
            assert after["key-gemini"]["state"] == after["key-deepseek"]["state"] == "connected", (after["key-gemini"], after["key-deepseek"])
            assert after["api-keys"]["fix"]["label"] == "Add or change keys", after["api-keys"]
            assert secret_free(after) and secret_free(answers), "a key reached a card or an answer"

            # 4. The screen invariants refuse a key card that lies or opens another provider's field.
            good = after["key-openai"]
            for name, broken in {"another provider's field": {**openai, "fix": {**openai["fix"], "provider": "anthropic"}},
                                 "connected without a check": {**good, "check": {**good["check"], "verdict": "unknown"}},
                                 "not accepted without the provider saying so": {**openai, "check": {**openai["check"], "verdict": "unknown"}},
                                 "an unnamed source": {**good, "sources": [{"id": "registry", "label": "The registry", "used": True}]},
                                 "an unknown provider": {**good, "id": "key-perplexity", "provider": "perplexity"},
                                 "a key in the reason": {**good, "why": good["why"] + " apiKey=" + _K["openai-good"]}}.items():
                _refuses(lambda: connections.check_cards([broken]), "connection")
            return {"cards": len(connections.KEY_CARD_IDS), "notSetUp": "Add <provider> key on every paste card",
                    "openaiRefused": openai["why"][:80], "anthropic": anthropic["why"][:70], "kimiDown": kimi["state"],
                    "harnessStoreOnly": router["why"][:80], "saved": sorted(held), "minimax": after["key-minimax"]["why"][:70],
                    "upstreamSaw": sorted({(provider, style) for provider, style, _ in seen})}
    finally:
        server.shutdown()
        server.server_close()
        connections._go_checks.clear()
        connections._go_checks.update(saved_checks)


def _chat_tools(base):
    from .proofs_chat_tools import check
    return check(base)


def _isolated_cases(base, identities):
    """Use the existing proof-worker entry point for independent stateful fixtures.

    Mocked home directories and process-wide auth/policy state must never be
    shared between simultaneous fixtures. Every original case still runs once.
    """
    import os
    from concurrent.futures import ThreadPoolExecutor
    from threading import Lock
    from .subprocess_utils import capture_bounded_process
    repo = Path(__file__).resolve().parents[2]
    proofs = next(parent for parent in base.parents
                  if parent.name == "proofs" and parent.parent.name == ".agent_control")
    workspace = proofs.parent.parent

    def run(identity):
        folder = base / identity.replace(".", "-")
        folder.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "NEYVIA_CONNECTIONS_CASE_WORKER": "1", "NEYVIA_GATE_CONTRACTS": json.dumps([identity])}
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "CODEX_HOME",
                    "HERMES_HOME", "OPENCLAW_STATE_DIR", "NEYVIA_MANAGED_RUNTIME_ROOT"):
            directory = folder / "worker-home" / key.lower()
            directory.mkdir(parents=True, exist_ok=True)
            env[key] = str(directory)
        (folder / "worker-home/userprofile/AppData/Local").mkdir(parents=True, exist_ok=True)  # Chrome refuses to start in a profile without it
        captured = capture_bounded_process([sys.executable, str(repo / "scripts/verify_proofs.py"),
            "--root", str(workspace), "--area-worker", "connections", "--area-root", str(folder)],
            cwd=repo, env=env, input_text=None, timeout=240)
        (folder / "executor-stdout.log").write_text(captured["stdout"], encoding="utf-8")
        (folder / "diagnostics.log").write_text(captured["stderr"], encoding="utf-8")
        try:
            result = json.loads(captured["stdout"])
            rows = result["cases"]
            if len(rows) != 1 or rows[0]["id"] != identity or rows[0].get("contracts") != [identity]:
                raise ValueError("case worker did not run its exact assigned contract")
            if captured["returncode"] or captured["timedOut"]:
                if rows[0].get("ok"):
                    raise ValueError("case worker claimed success after a failed process")
            return rows[0]
        except (ValueError, KeyError, TypeError) as error:
            return {"id": identity, "contracts": [identity], "ok": False,
                    "error": f"Case worker exit {captured['returncode']}, timedOut={captured['timedOut']}: {error}; "
                             + captured["stderr"][-1500:]}

    # Chromium and MCP catalogs have separate memory peaks. Finish the browser
    # before starting MCP children; all remaining fixtures keep isolated homes.
    completed = {identity: run(identity) for identity in identities if identity == "conn.access.bound-observation"}
    order = sorted((identity for identity in identities if identity not in completed),
                   key=lambda identity: (identity != "conn.chat.tools-reachable", identities.index(identity)))
    # These three fixtures reuse the same assigned listener pair in the
    # manifest. Keep each child alive for its entire phase, including teardown.
    # Cases that use no listeners can still execute alongside any phase.
    listeners = {"conn.chat.tools-reachable", "conn.opencode-go.renew", "conn.keys.every-provider"}
    listener_lock = Lock()

    def run_phase(identity):
        if identity in listeners:
            with listener_lock:
                return run(identity)
        return run(identity)

    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = {identity: pool.submit(run_phase, identity) for identity in order}
        cases = [completed[identity] if identity in completed else pending[identity].result() for identity in identities]
    return {"ok": bool(cases) and all(row["ok"] for row in cases), "cases": cases,
            "contracts": [row["id"] for row in cases if row["ok"]],
            "isolation": "Each original CL case ran in the existing proof worker with its own scratch state; no assertions skipped."}


def _claude_one_signin(base: Path) -> dict:
    """Chat banner, Connections and Agent apps read Claude Code's sign-in from one record; the newest reading wins."""
    import subprocess as sp
    from types import SimpleNamespace
    from .connected_sessions.claude import ClaudeAdapter
    from .connected_sessions.claude_login import remember_auth, seen_auth
    contract = "conn.claude.one-sign-in"
    base.mkdir(parents=True, exist_ok=True)
    backend = SimpleNamespace(root=base)
    old = "2026-11-02T17:14:22+00:00"  # the stale Connections reading seen on Paul's PC on 8 Dec

    def card(state):
        return {"id": "claude-code", "kind": "harness", "label": "Claude Code", "about": "", "provable": True, "installed": True,
                "version": "2.1.337", "state": state, "authenticatedLive": state == "connected", "authObservedAt": old,
                "why": "`claude auth status` confirmed login." if state == "connected" else "Not signed in to Claude.",
                "fix": None if state == "connected" else {"kind": "provider", "label": "Connect", "command": ""}}

    untouched = card("connected")
    connections._newest_claude_auth(untouched, backend)
    if untouched["state"] != "connected":
        raise AssertionError(f"{contract}: with no newer reading the card must keep its own")
    adapter = ClaudeAdapter(state_root=base)
    adapter._run_cli = lambda args, timeout, cwd=None: sp.CompletedProcess(args, 0, '{"loggedIn": false, "authMethod": "none"}', "")
    adapter._gateway_host = lambda: None
    if adapter.auth(force=True)["kind"] != "signed-out" or (seen_auth(base) or {}).get("kind") != "signed-out":
        raise AssertionError(f"{contract}: the chat's own `claude auth status` reading must become the shared record")
    stale = card("connected")
    connections._newest_claude_auth(stale, backend)
    connections.check_cards([stale])
    if stale["state"] != "needs-signin" or stale["authenticatedLive"] or not (stale.get("fix") or {}).get("label"):
        raise AssertionError(f"{contract}: a month-old Signed in card must follow the newer signed-out reading")
    adapter._run_cli = lambda args, timeout, cwd=None: sp.CompletedProcess(args, 0, '{"loggedIn": true, "authMethod": "claude.ai", "subscriptionType": "max"}', "")
    adapter.auth(force=True)
    back = card("needs-signin")
    connections._newest_claude_auth(back, backend)
    connections.check_cards([back])
    if back["state"] != "connected" or back["authenticatedLive"] is not True or back.get("fix"):
        raise AssertionError(f"{contract}: a newer signed-in reading must clear the card's sign-in prompt")
    before = seen_auth(base)
    remember_auth(base, "unknown", "an unknown setup", "chat")
    if seen_auth(base) != before:
        raise AssertionError(f"{contract}: a reading with no answer must never replace a real one")
    record = json.loads((base / ".agent_control/connected/claude-auth.json").read_text(encoding="utf-8"))
    if set(record) != {"kind", "label", "source", "at"}:
        raise AssertionError(f"{contract}: the shared record holds only kind, label, source and time: {sorted(record)}")
    return {"stale": stale["state"], "afterSignIn": back["state"], "record": sorted(record)}


def _harness_sources():
    from .proofs_harness_sources import check_registration
    return check_registration()


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = Path(scratch or tempfile.mkdtemp(prefix="proof-connections-"))
    cases = []
    from .proofs_trust_misc import connections_case
    import os
    identities = ["conn.signin.generic", "conn.read.no-probe", "conn.access.bound-observation", CONTRACT, "conn.install.lifecycle", "conn.signout.own-logout",
                  "conn.forget-key.neyvia-store", "conn.checks.bound", "conn.opencode-go.renew", "conn.keys.every-provider",
                  "conn.chat.tools-reachable", "conn.harness.catalog-sources", "conn.claude.one-sign-in"]
    supervised = any(parent.name == "proofs" and parent.parent.name == ".agent_control" for parent in base.parents)
    if os.environ.get("NEYVIA_CONNECTIONS_CASE_WORKER") != "1" and supervised:
        return _isolated_cases(base, [identity for identity in identities if wants(identity)])
    from .proofs_connections_auth import check as signin_check
    for identity, action in [('conn.signin.generic', lambda: signin_check(base / 'signin')), ('conn.read.no-probe', lambda: _passive_status(base)), ('conn.access.bound-observation', lambda: connections_case(base / 'trust')), (CONTRACT, _screen_invariants), ('conn.install.lifecycle', lambda: _install_lifecycle(base)),
                             ('conn.signout.own-logout', lambda: _signout(base / "signout")),
                             ('conn.forget-key.neyvia-store', lambda: _forget_key(base / "forget")),
                             ('conn.checks.bound', lambda: _bound_checks(base / "checks")),
                             ('conn.opencode-go.renew', lambda: _opencode_go(base / "opencode-go")),
                             ('conn.keys.every-provider', lambda: _every_key(base / "every-key")),
                             # Starts the real Neyvia MCP servers and a loopback service; see proofs_chat_tools.
                              ('conn.chat.tools-reachable', lambda: _chat_tools(base / "chat-tools")),
                              ('conn.harness.catalog-sources', _harness_sources),
                              ('conn.claude.one-sign-in', lambda: _claude_one_signin(base / "claude-one-sign-in"))]:
        if not wants(identity):
            continue
        began = time.perf_counter()
        with (base / "case-progress.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"id": identity, "state": "started", "at": time.time()}) + "\n")
        try:
            cases.append({'id': identity, 'contracts': [identity], 'ok': True, 'observed': action()})
        except Exception as error:  # noqa: BLE001 - the case records why
            cases.append({'id': identity, 'contracts': [identity], 'ok': False, 'error': f"{type(error).__name__}: {str(error)[:240]} ... {str(error)[-900:]}"})
        with (base / "case-progress.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"id": identity, "state": "passed" if cases[-1]["ok"] else "failed",
                "durationMs": round((time.perf_counter() - began) * 1000), "error": cases[-1].get("error")}) + "\n")
    return {'ok': bool(cases) and all(row['ok'] for row in cases), 'cases': cases,
            'contracts': [row['id'] for row in cases if row['ok']]}

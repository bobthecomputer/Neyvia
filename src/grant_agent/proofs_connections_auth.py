"""Executable CL evidence for the common sign-in lifecycle; no saved accounts."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from . import connections_auth as auth


def check(base: Path) -> dict:
    base.mkdir(parents=True, exist_ok=True)
    saved, published = {}, []

    class Bus:
        root = base

        def get(self, key, default=None):
            return saved.get(key, default)

        def put(self, key, value):
            saved[key] = value

    service = SimpleNamespace(bus=Bus())
    source = base / "provider-login-fixture.py"
    source.write_text('''import sys, time
print("A deliberately unrelated https://attacker.invalid/signin", flush=True)
print("https://auth.openai.com/codex/device", flush=True)
print("ABCD-EFGH", flush=True)
print("private output must never be saved", flush=True)
time.sleep(60)
''', encoding="utf-8")
    flow = {"hosts": ["auth.openai.com"]}

    def wait(ident, predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            row = auth.snapshot(service, ident)
            if row and predicate(row):
                return row
            time.sleep(.02)
        raise AssertionError("Sign-in did not reach its expected lifecycle state")

    def launch(ident, probe, extra=None):
        return auth.start(service, ident, {**flow, **(extra or {})}, probe, published.append,
                          argv=[sys.executable, str(source)], env=auth.browser_environment(dict(__import__("os").environ)))

    try:
        state = {"id": "fixture", "state": "needs-signin"}
        launch("fixture", lambda: dict(state))
        waiting = wait("fixture", lambda row: row.get("userCode") == "ABCD-EFGH")
        assert waiting["verificationUrl"] == "https://auth.openai.com/codex/device"
        duplicate = launch("fixture", lambda: dict(state))
        assert duplicate["launched"] is False and duplicate["signin"]["sessionId"] == waiting["sessionId"]
        state.update(state="connected", accountIdentity="fixture@example.invalid")
        wait("fixture", lambda row: row["state"] == "connected")
        assert published[-1]["state"] == "connected"
        auth._sessions[(str(base), "fixture")].process.wait(timeout=8)

        launch("cancel", lambda: {"state": "needs-signin"})
        wait("cancel", lambda row: row["state"] == "waiting")
        auth.cancel(service, "cancel")
        cancelled = wait("cancel", lambda row: row["state"] == "cancelled")
        assert not cancelled.get("verificationUrl") and not cancelled.get("userCode")
        assert auth._sessions[(str(base), "cancel")].process.poll() is not None

        launch("expiry", lambda: {"state": "needs-signin"})
        wait("expiry", lambda row: row["state"] == "waiting")
        auth._sessions[(str(base), "expiry")].started -= auth.TTL + 1
        wait("expiry", lambda row: row["state"] == "expired")

        launch("wrong-account", lambda: {"state": "connected", "accountIdentity": "other@example.invalid"},
               {"expectedAccount": "expected@example.invalid"})
        wrong = wait("wrong-account", lambda row: row["state"] == "failed")
        assert "different account" in wrong["message"]
        assert len(published) == 1

        failed = auth.start(service, "refused", flow, lambda: {"state": "needs-signin"}, published.append,
            argv=[sys.executable, "-c", "raise SystemExit(1)"])
        wait("refused", lambda row: row["state"] == "failed")
        assert failed["ok"]

        for value in ("javascript:alert(1)", "https://auth.openai.com.attacker.invalid/", "https://user:pass@auth.openai.com/"):
            assert not auth.safe_url(value, flow["hosts"])
        durable = json.dumps(saved)
        assert "verificationUrl" not in durable and "ABCD-EFGH" not in durable and "private output" not in durable
        saved["connections.signin:restarted"] = {"state": "waiting"}
        assert auth.snapshot(service, "restarted")["state"] == "failed"
        receipt = {"duplicateStartSuppressed": True, "capturedProviderLink": waiting["verificationUrl"],
            "completionFromProviderStatus": True, "cancelStopsOwnedProcess": True, "expired": True,
            "wrongAccountRefused": True, "exitWithoutStatusRefused": True, "restartRecoverable": True,
            "unsafeUrlsRefused": True, "noRawOutputOrAuthorizationLinksPersisted": True,
            "boundary": "Real hidden disposable child processes and production sign-in controller; synthetic provider output/status, no account consent."}
        (base / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        return receipt
    finally:
        for ident in ("fixture", "cancel", "expiry", "wrong-account", "refused"):
            auth.cancel(service, ident)

"""Bounded outcomes for browser procedure binding and goal admission."""
from __future__ import annotations

import json
import time
from pathlib import Path

CONTRACTS = (
    "browser-script.input-binding",
    "browser-script.goal-observation",
    "browser-script.query-binding",
    "browser-script.invalid-name",
    "browser-vault.protected-boundary",
    "browser-vault.export-formats",
    "browser-vault.import-boundary",
)


def input_binding():
    from .browser_scripts import bind

    template = {
        "steps": [{"action": "fill", "target": {"role": "searchbox", "name": "Search"},
                   "value": {"$input": "query"}}],
        "checks": [{"path": "/url", "contains": {"$input": "queryParameter"}},
                   {"path": "/results/count", "equals": 3}],
    }
    result = bind(template, {"query": "green tea", "queryParameter": "q=green%20tea"})
    expected = {
        "steps": [{"action": "fill", "target": {"role": "searchbox", "name": "Search"},
                   "value": "green tea"}],
        "checks": [{"path": "/url", "contains": "q=green%20tea"},
                   {"path": "/results/count", "equals": 3}],
    }
    if result != expected:
        raise ValueError(f"Bound browser procedure differed from its concrete inputs: {result!r}")
    return {"boundProcedure": result}


def goal_observation():
    from .browser_scripts import goal

    observation = {"rendered": {"message": "Order confirmed: A-17"},
                   "results": [{"name": "Green tea"}, {"name": "Mint tea"}]}
    checks = [{"path": "/rendered/message", "contains": "A-17"},
              {"path": "/results/1/name", "equals": "Mint tea"}]
    result = goal(observation, checks)
    expected = {"verified": True, "checks": [{"predicate": checks[0], "passed": True},
                                               {"predicate": checks[1], "passed": True}]}
    if result != expected:
        raise ValueError(f"Observed browser goals were not returned exactly: {result!r}")

    miss = goal(observation, [{"path": "/results/1/name", "equals": "Chamomile"}])
    expected_miss = {"verified": False, "checks": [{"predicate": {"path": "/results/1/name", "equals": "Chamomile"},
                                                      "passed": False}]}
    if miss != expected_miss:
        raise ValueError(f"A nonmatching observed result was admitted: {miss!r}")
    return {"matchedObservation": result, "nonmatchingObservation": miss}


def query_binding():
    from .browser_scripts import observed_input_bindings

    template = {
        "steps": [{"action": "fill", "value": {"$input": "query"}}],
        "checks": [{"path": "/url", "contains": {"$input": "queryParameter"}}],
    }
    inputs = {"query": "green tea", "queryParameter": "q=green%20tea"}
    observation = {"url": "https://shop.example.test/search?q=green%20tea"}
    result = observed_input_bindings(template, inputs, observation)
    expected = {"queryParameter": {"urlQueryParameter": "q", "sourceInput": "query", "encoding": "percent"}}
    if result != expected:
        raise ValueError(f"Observed query binding lost its parameter provenance: {result!r}")
    return {"observedBindings": result}


def invalid_name():
    from .browser_scripts import execute
    from .neyvia_browser import BrowserError

    class NoObservationService:
        directory = Path(".")

    # Invalid names must be rejected before observing a tab or reading/writing a procedure.
    try:
        execute(NoObservationService(), "script.run", {"name": "../escape", "tabId": "unused"})
    except BrowserError as error:
        if error.code != "invalid_script" or str(error) != "Supply a bounded procedure name":
            raise ValueError(f"Invalid procedure name returned the wrong error: {error.code}: {error}") from error
    else:
        raise ValueError("Path-like procedure name reached browser observation")
    return {"rejectedName": "../escape", "errorCode": "invalid_script",
            "errorMessage": "Supply a bounded procedure name", "observationAttempted": False}


def vault_boundary():
    """Real DPAPI persistence and admission checks; no browser effect is claimed."""
    import secrets
    import tempfile
    from .neyvia_browser import BrowserError, BrowserService
    from .browser_vault import delivery
    from .neyvia_workspace_tools import tool_specs
    from types import SimpleNamespace
    repo = Path(__file__).resolve().parents[2]
    specs = {row.name: row for row in tool_specs(SimpleNamespace, root=repo)}
    assert specs['neyvia.browser.vault.list'].mutability_class == 'read'
    assert specs['neyvia.browser.vault.fill'].mutability_class == 'external_action'
    assert specs['neyvia.browser.vault.verify'].mutability_class == 'read'
    routes = json.loads((repo / 'plugins/neyvia/parity.json').read_text(encoding='utf-8'))
    assert {'neyvia.browser.vault.list', 'neyvia.browser.vault.fill', 'neyvia.browser.vault.verify'} <= set(routes['tools'])
    from .cl import frontier_effects
    assert frontier_effects.supported('neyvia.browser.vault.fill')
    with tempfile.TemporaryDirectory(prefix="neyvia-vault-contract-") as directory:
        root = Path(directory)
        service = BrowserService(root)
        password = secrets.token_urlsafe(32)
        saved = service.request("vault.save", {"profileId": "default", "origin": "https://login.example.org/account",
            "label": "Contract sign-in", "username": "contract-user", "password": password, "shared": True}, owner=True)
        entry_id = saved["entry"]["id"]
        reloaded = BrowserService(root)
        visible = reloaded.request("vault.list")
        assert visible["entries"][0]["id"] == entry_id
        encoded = (service.directory / "vault.json").read_text(encoding="utf-8")
        assert password not in encoded and "contract-user" not in encoded
        assert password not in json.dumps(saved) + json.dumps(visible)
        refusals = []
        def refused(op, args, code):
            try:
                reloaded.request(op, args)
            except BrowserError as error:
                assert error.code == code, (op, error.code, code)
                refusals.append(code)
            else:
                raise ValueError("Vault boundary unexpectedly admitted " + op)
        refused("vault.save", {}, "owner_required")
        refused("vault.update", {"entryId": entry_id, "shared": False}, "owner_required")
        refused("vault.lock", {"locked": False}, "owner_required")
        refused("profile.create", {"name": "Other"}, "owner_required")
        # This is a dispatch-only protocol fixture, with no native process/page or effect.
        tab = {"id": "tab-vault-contract", "profileId": "default", "url": "https://login.example.org/",
               "private": False, "live": True, "loading": False, "agentGranted": True, "grantEpoch": 1}
        reloaded.state["tabs"].append(tab)
        reloaded.projections[tab["id"]] = {"revision": "contract-r1"}
        args = {"tabId": tab["id"], "entryId": entry_id, "revision": "contract-r1"}
        # Owner path avoids any browsing-policy grant changes in these finite checks.
        def owner_refused(code):
            try:
                reloaded.request("vault.fill", args, owner=True)
            except BrowserError as error:
                assert error.code == code, (error.code, code)
                refusals.append(code)
            else:
                raise ValueError("Vault scope check unexpectedly admitted delivery")
        tab["url"] = "https://other.example.org/"
        owner_refused("sign_in_scope")
        tab.update(url="https://login.example.org/", profileId="other")
        owner_refused("sign_in_scope")
        tab.update(profileId="default", private=True)
        owner_refused("sign_in_scope")
        tab["private"] = False
        args["revision"] = "old"
        owner_refused("stale_projection")
        args["revision"] = "contract-r1"
        owner_refused("runtime_unavailable")
        reloaded.request("vault.lock", {"locked": True}, owner=True)
        owner_refused("vault_locked")
        reloaded.request("vault.lock", {"locked": False}, owner=True)
        # Exercise the capability-only one-time delivery without executing a page.
        reloaded.token, reloaded.last_poll = "contract-runtime", time.monotonic()
        owner_refused("runtime_update_required")
        reloaded.runtime_capabilities = {"vault.fill"}
        queued = reloaded.request("vault.fill", args, owner=True)
        action = reloaded.actions[queued["actionId"]]
        assert password not in json.dumps(action)
        assert delivery(reloaded, action)["password"] == password
        reloaded.request("vault.update", {"entryId": entry_id, "shared": False}, owner=True)  # any change ends a waiting delivery
        try:
            delivery(reloaded, action)
        except BrowserError as error:
            assert error.code == "sign_in_expired"
            refusals.append(error.code)
        else:
            raise ValueError("A revoked delivery was admitted")
        reloaded.request("vault.update", {"entryId": entry_id, "active": False}, owner=True)
        # Since 11 Nov every active sign-in is listed and usable (the person's choice); turning it off takes it away.
        assert reloaded.request("vault.list", owner=True)["entries"] == [] == reloaded.request("vault.list")["entries"]
        return {"encryptedAtRest": True, "reloadPersisted": True, "noSecretInReceipts": True,
                "revokedEntryHidden": True, "refusals": refusals, "browserExecuted": False}



def export_formats():
    """Finite export-decoder contract using dummy credentials only; no browser files."""
    import io
    import zipfile
    from .browser_password_exports import decode
    from .neyvia_browser import BrowserError
    csv = b'name,url,username,password\nDummy,https://example.org/login,dummy,dummy-only-one\nDummy,https://example.org/again,dummy,dummy-only-two\nDummy,http://example.org,dummy,dummy-only-three\n'
    rows, skipped, duplicates = decode(csv, '.csv')
    assert len(rows) == 1 and skipped == 1 and duplicates == 1
    assert rows[0]['origin'] == 'https://example.org' and rows[0]['password'] == 'dummy-only-two'
    bitwarden = {'encrypted': False, 'items': [{'type': 1, 'login': {'username': 'dummy', 'password': 'dummy-only-one',
        'uris': [{'uri': 'https://example.org/login'}, {'uri': 'https://other.example.org'}]}}]}
    assert len(decode(json.dumps(bitwarden).encode(), '.json')[0]) == 2
    onepassword = {'accounts': [{'vaults': [{'items': [{'categoryUuid': '001', 'overview': {'url': 'https://example.org'},
        'details': {'loginFields': [{'designation': 'username', 'value': 'dummy'}, {'designation': 'password', 'value': 'dummy-only-one'}]}}]}]}]}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('export.data', json.dumps(onepassword))
    assert len(decode(buffer.getvalue(), '.1pux')[0]) == 1
    assert len(decode(b'Title,Url,Username,Password\nDummy,https://example.org,dummy,dummy-only-one\n', '.csv')[0]) == 1
    assert len(decode(b'type,login_uri,login_username,login_password\nlogin,https://example.org,dummy,dummy-only-one\n', '.csv')[0]) == 1
    for raw, extension in [(b'not a password export', '.csv'), (b'{"encrypted":true}', '.json'), (b'dummy-only-one', '.1pux')]:
        try:
            decode(raw, extension)
        except BrowserError as error:
            assert error.code == 'invalid_password_export' and 'dummy-only-one' not in str(error)
        else:
            raise ValueError('Invalid export admitted')
    return {'browserCsv': True, 'bitwardenCsvJson': True, 'onePasswordCsv1pux': True,
            'deduplicated': True, 'unsupportedOriginSkipped': True, 'safeErrors': True, 'realPasswordsUsed': False}


def import_boundary():
    """Real Windows DPAPI + file lifecycle; a dummy CSV only. No native browser is launched."""
    import tempfile
    from .browser_password_import import PasswordImport, OPERATIONS
    from .browser_vault import _read
    from .neyvia_browser import BrowserService, BrowserError
    with tempfile.TemporaryDirectory(prefix='neyvia-import-contract-') as directory:
        root = Path(directory)
        service = BrowserService(root)
        for op in OPERATIONS:
            try:
                service.request(op, {})
            except BrowserError as error:
                assert error.code == 'owner_required'
            else:
                raise ValueError('Agent reached owner import operation')
        importer = PasswordImport(service)
        importer.job = {'id': 'dummy-import', 'profileId': 'default', 'status': 'importing', 'fileDeleted': False}
        path = root / 'dummy-export.csv'
        original = b'name,url,username,password\nDummy,https://example.org/login,dummy,dummy-only-two\nDummy,https://example.org/again,dummy,dummy-only-two\n'
        path.write_bytes(original)
        importer._consume(path)
        public = importer.view()
        assert public['job']['imported'] == 1 and public['job']['fileDeleted'] and not path.exists()
        seen = service.request('vault.list')['entries']  # an agent sees the handle, never the name or the password
        assert len(seen) == 1 and 'username' not in seen[0] and 'dummy' not in json.dumps(seen).lower()
        rows = service.request('vault.list', owner=True)['entries']
        assert len(rows) == 1 and rows[0]['shared'] is False
        entry_id = rows[0]['id']
        service.request('vault.update', {'entryId': entry_id, 'shared': True}, owner=True)
        path.write_bytes(original.replace(b'dummy-only-two', b'dummy-only-updated'))
        importer._consume(path)
        again = service.request('vault.list', owner=True)['entries']
        assert len(again) == 1 and again[0]['id'] == entry_id and not again[0]['shared']
        reloaded = BrowserService(root)
        assert _read(reloaded)['entries'][0]['password'] == 'dummy-only-updated'
        assert 'dummy' not in json.dumps(reloaded.request('vault.list')['entries']).lower()
        invalid = root / 'invalid.csv'
        invalid.write_bytes(b'not a password export')
        try:
            importer._consume(invalid)
        except BrowserError as error:
            assert error.code == 'invalid_password_export'
        else:
            raise ValueError('Invalid export admitted')
        assert invalid.read_bytes() == b'not a password export'
        durable = (service.directory / 'vault.json').read_text(encoding='utf-8')
        assert 'dummy-only' not in durable + json.dumps(public) + json.dumps(again)
    return {'dpapiReload': True, 'fileDeleted': True, 'agentsSeeHandlesOnly': True, 'updatedHandleRetained': True,
            'agentImportDenied': True, 'invalidFilePreserved': True, 'realPasswordsUsed': False, 'browserExecuted': False}


def self_check(root):
    from .contract_gate import wants
    root = Path(root) / "browser-scripts"
    root.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    cases = []
    for identity, contract, action in (
        ("input-binding", CONTRACTS[0], input_binding),
        ("goal-observation", CONTRACTS[1], goal_observation),
        ("query-binding", CONTRACTS[2], query_binding),
        ("invalid-name", CONTRACTS[3], invalid_name),
        ("protected-vault-boundary", CONTRACTS[4], vault_boundary),
        ("export-formats", CONTRACTS[5], export_formats),
        ("password-import-boundary", CONTRACTS[6], import_boundary),
    ):
        if not wants(contract):continue
        try:
            observed = action()
            cases.append({"id": identity, "contracts": [contract], "ok": True, "observed": observed})
        except Exception as error:
            cases.append({"id": identity, "contracts": [contract], "ok": False,
                          "error": f"{type(error).__name__}: {error}"})
    report = {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
              "durationMs": round((time.perf_counter() - started) * 1000, 2)}
    (root / "outcomes.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report

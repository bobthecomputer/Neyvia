"""Executable UIFIX2 manual procedures: the private-beta UI repairs, checked through the real code.

run(n) executes one contract and returns what it observed: the names a PDF gets, the plain sentence a stopped chat
source shows, the route "Open here" takes, and so on. Each contract asserts its goal first; only then is the
observation written to .agent_control/uifix2/UIFIX2-<n>.json under the folder it runs in (the old receipt is
removed before the contract starts, so a failed run leaves nothing to read). The workspace manual's uifix2-<n>
checks read that file and assert the observed goal values themselves, not a "passed" flag. run(0) runs all.
Confined fixtures only (a scratch LOCALAPPDATA); nothing is downloaded or installed for the user.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))


def node(source):
    """Run an ES module in the repo and return the JSON it prints last."""
    done = subprocess.run(["node", "--input-type=module", "-e", source], cwd=REPO, check=True, capture_output=True, text=True, encoding="utf-8")
    return json.loads(done.stdout.strip().splitlines()[-1])


def c1_pdf_opens_and_names_plainly():
    """PDFs open where module workers don't, and are named by their file, never an encoded route."""
    names = node("""
import {displayName} from './web/src/neyvia/next/nxPdfModel.js';
console.log(JSON.stringify([displayName({value:'http://127.0.0.1:1/api/ui/files/raw?path=D%3A%5CRuns%5Ctour-fixtures%5CINTN.pdf'}),
  displayName({value:'/api/apps/pdf/file?path=C%3A%5Cdocs%5CReport%20Q3.pdf'}), displayName({value:'raw?path=D%3A%5C'}),
  displayName({file:{name:'Field notes.pdf'}})]));
""")
    assert names == ["INTN.pdf", "Report Q3.pdf", "document.pdf", "Field notes.pdf"], names
    model = (REPO / "web/src/neyvia/next/nxPdfModel.js").read_text(encoding="utf-8")
    fallback = "globalThis.pdfjsWorker" in model and "moduleWorkersWork" in model
    assert fallback, "main-thread pdf.js fallback is missing"
    app = (REPO / "web/src/neyvia/next/NxPdfApp.jsx").read_text(encoding="utf-8")
    named = "split(/[\\\\/]/).pop()" not in app and "displayName(source)" in app
    assert named, "PDF name is not derived through displayName"
    assert "It took too long to open" in app, "an endless Opening state is possible"
    return {"names": names, "mainThreadFallback": fallback, "namedByDisplayName": named, "openingTimesOut": True}


def c2_cua_helper_plain_and_shared():
    """The screen-control helper is found in a shared per-user runtime, and its absence reads plainly."""
    with tempfile.TemporaryDirectory(dir=REPO / ".agent_control") as scratch:
        os.environ["LOCALAPPDATA"] = scratch
        os.environ.pop("NEYVIA_CUA_DRIVER_DIR", None)
        from grant_agent import cua_upstream as cua
        candidates = cua.runtime_candidates()
        shared = candidates[0] == Path(scratch) / "Neyvia/runtimes/cua-driver" / cua.DRIVER_VERSION
        assert shared, candidates
        assert candidates[-1] == cua.checkout_runtime()
        status = cua.runtime_status(Path(scratch) / "nothing-here")
        assert not status["available"] and status["code"] == "missing", status
        for word in ("cua-driver.exe", "install_cua_driver", "T16", "--source"):
            assert word not in status["reason"], (word, status["reason"])
        assert status["setup"]["canInstall"] and "install_cua_driver.py" in status["detail"]
        bad = Path(scratch) / "bad"
        bad.mkdir()
        (bad / "cua-driver.exe").write_bytes(b"not the pinned driver")
        (bad / "cua-driver-uia.exe").write_bytes(b"not the pinned driver")
        driver = bad / 'cua-driver.exe'
        first_digest = cua._digest(driver)
        stamp = driver.stat().st_mtime_ns
        driver.write_bytes(b'bad the pinned driver')
        os.utime(driver, ns=(stamp + 1000000, stamp + 1000000))
        assert cua._digest(driver) != first_digest, 'a changed helper retained its old cached digest'
        refusals = {}
        try:
            cua.install_runtime(bad, Path(scratch) / "target")
            raise AssertionError("an unverified helper was staged")
        except RuntimeError as exc:
            assert "hash mismatch" in str(exc)
            refusals["helper"] = "hash mismatch"
        try:
            cua.install_runtime(target=Path(scratch) / "target", fetch=lambda: b"not the release")
            raise AssertionError("an unverified download was staged")
        except RuntimeError as exc:
            assert "SHA256" in str(exc)
            refusals["download"] = "SHA256"
        staged = (Path(scratch) / "target" / "cua-driver.exe").exists()
        assert not staged
    pane = (REPO / "web/src/neyvia/next/NxPreviewPane.jsx").read_text(encoding="utf-8")
    assert "Set up the helper" in pane and 'call("install_driver"' in pane and "nx-pv-idle-reason" not in pane
    return {"sharedRuntimeFirst": shared, "missing": {"code": status["code"], "reason": status["reason"]},
            "refused": refusals, "staged": staged, "setupButton": "Set up the helper"}


def c3_sidebar_sources_calm():
    """A chat source that can't be read becomes one plain line; raw errors stay in the tooltip."""
    from grant_agent.connected_sessions.broker import source_problem
    from grant_agent.connected_sessions.codex_rpc import ConnectionLost, CodexError
    from grant_agent.connected_sessions.registry import ConnectedError
    stopped = source_problem("codex", ConnectionLost())
    assert stopped["state"] == "offline" and stopped["reason"] == "Codex isn't responding right now.", stopped
    assert "app-server" not in stopped["reason"] and "app-server" in stopped["detail"]
    busy = source_problem("claude-code", ConnectedError("adapter_busy", "The app is still answering an earlier request.", 503))
    assert busy["state"] == "loading" and "earlier request" not in busy["reason"], busy
    backoff = source_problem("codex", CodexError("app_server_backoff", "Codex app-server keeps stopping; retrying shortly."))
    assert backoff["state"] == "offline" and "app-server" not in backoff["reason"]
    sidebar = (REPO / "web/src/neyvia/next/NxSidebar.jsx").read_text(encoding="utf-8")
    assert "<SourceStatus" in sidebar and 'source.state !== "missing"' in sidebar
    shots = (REPO / "scripts/placement_shots.py").read_text(encoding="utf-8")
    assert '"codex", "hermes", "claude"' in shots, "the tour must create CODEX_HOME so Codex can start"
    return {"stopped": {"state": stopped["state"], "reason": stopped["reason"]},
            "busy": {"state": busy["state"], "reason": busy["reason"]},
            "backoff": {"state": backoff["state"], "reason": backoff["reason"]}}


def c4_gamedev_names_and_selection():
    """Game Dev sessions are named in words and a reloaded Browser 3D scene stays selected."""
    seen = node("""
import {sessionLabel, keepSelection, engineState, folderName} from './web/src/neyvia/next/nxGameDevModel.js';
const rows=[{sessionId:'old',environment:'browser-null',status:'disconnected',projectPath:'p',context:'Edit'},{sessionId:'new',environment:'browser-null',status:'connected',projectPath:'p',context:'Edit'}];
console.log(JSON.stringify({labels:[sessionLabel({context:'Edit',environment:'browser-null'}),sessionLabel({context:'Edit',environment:'browser-webgl'}),sessionLabel({context:'Edit',environment:'native-editor'})],
  oddLabels:['browser-null','weird-id',null,undefined].map(env=>sessionLabel({context:'Edit',environment:env})),
  reloaded:keepSelection('old',rows),
  nativeKept:keepSelection('n',[{sessionId:'n',environment:'native-editor',status:'disconnected'},{sessionId:'o',status:'connected'}]),
  godot:engineState({engine:'godot'}).word, folder:folderName('D:/a/b/project')}));
""")
    assert seen["labels"] == ["Browser 3D editor \u00b7 no 3D picture", "Browser 3D editor", "Editor"], seen
    assert not any(re.search(r"null|undefined|-", label.replace("3D", "")) for label in seen["oddLabels"]), seen
    assert (seen["reloaded"], seen["nativeKept"], seen["godot"], seen["folder"]) == ("new", "n", "Needs you", "project"), seen
    return seen


def c5_no_fixture_text_in_apps():
    """The tour proves state survives moves without typing fixture text into real fields."""
    journeys = (REPO / "scripts/placement_journeys.py").read_text(encoding="utf-8")
    mark = journeys.split('MARK = """', 1)[1].split('"""', 1)[0]
    typed = "kept across moves" in journeys or ".set.call(field" in mark
    marked = "__placementMark = id" in mark
    assert not typed and marked
    kept = 'state.get("fieldKept") is True' in journeys
    assert kept
    return {"fixtureTextTyped": typed, "marksTheElement": marked, "checksFieldKept": kept}


def c6_layout_repairs():
    """No card over the App preview sample; prose fields wrap; CiteCraft hides internal ids."""
    preview = (REPO / "web/src/neyvia/NeyviaAppPreviewWorkspace.jsx").read_text(encoding="utf-8")
    overlay = "badge={" in preview  # the state stands beside the app's name, not on the sample
    assert not overlay and 'action={visiblePreview' in preview
    textarea = ".af-form textarea { white-space: pre-wrap;" in (REPO / "web/src/neyvia/neyviaAppFactoryStudio.css").read_text(encoding="utf-8")
    awareness = "white-space: pre-wrap" in (REPO / "web/src/neyvia/next/nxAwareness.css").read_text(encoding="utf-8")
    assert textarea and awareness
    studios = (REPO / "web/src/neyvia/NeyviaNativeStudios.jsx").read_text(encoding="utf-8")
    ids = "<small>{source.id}</small>" in studios or "source-a1" in studios
    assert 'name: "CiteCraft"' in studios and not ids
    return {"previewEmptyOverlays": overlay, "proseWraps": textarea and awareness, "citeCraftShowsIds": ids}


CONTRACTS = {1: c1_pdf_opens_and_names_plainly, 2: c2_cua_helper_plain_and_shared, 3: c3_sidebar_sources_calm,
             4: c4_gamedev_names_and_selection, 5: c5_no_fixture_text_in_apps, 6: c6_layout_repairs}


def run(number=0):
    (REPO / ".agent_control").mkdir(exist_ok=True)
    receipts = Path.cwd() / ".agent_control" / "uifix2"
    receipts.mkdir(parents=True, exist_ok=True)
    chosen = CONTRACTS if not number else {number: CONTRACTS[number]}
    written = {}
    for key, check in chosen.items():
        path = receipts / f"UIFIX2-{key}.json"
        path.unlink(missing_ok=True)
        observed = check()
        path.write_text(json.dumps({"contract": key, "goal": check.__doc__.strip(), "observed": observed}, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        written[key] = str(path)
    return {"contracts": sorted(written), "receipts": written}


if __name__ == "__main__":
    print(json.dumps(run(int(sys.argv[1]) if len(sys.argv) > 1 else 0)))

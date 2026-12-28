"""Fast production workspace report to durable Outputs journey."""
from __future__ import annotations

from .runs_root import p22
import hashlib
import time
import uuid
from pathlib import Path

CONTRACTS = ("p22.workspace.output-journey",)
GIT = "workspace.git.commit-reread"


def require(condition, detail):
    if not condition:
        raise ValueError("Contract p22.workspace.output-journey: " + detail)


def check_git(registry, state_root):
    """workspace.git.status / workspace.git.commit on a scratch repository inside the scratch workspace (never Neyvia's own)."""
    import subprocess
    from types import SimpleNamespace
    from .cl.workspace_git_effects import checks_for, snapshot_for

    def fail(detail):
        raise ValueError("Contract " + GIT + ": " + detail)

    def git(*args):
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", timeout=30)
        if done.returncode:
            fail("scratch git " + " ".join(args) + " failed: " + done.stderr.strip()[:300])
        return done.stdout.strip()

    def call(name, args):
        receipt = registry.call(name, args)
        return receipt.get("result") if receipt.get("ok") else {"refused": str(receipt.get("error") or receipt.get("result"))}

    repo = state_root / "scratch-repo"
    repo.mkdir()
    git("init", "-q", "-b", "main")
    git("config", "user.name", "Neyvia contract")
    git("config", "user.email", "contract@neyvia.invalid")
    (repo / "plan.md").write_text("first\n", encoding="utf-8")
    git("add", "plan.md")
    git("commit", "-q", "-m", "Start")
    first = git("rev-parse", "HEAD")
    clean = call("workspace.git.status", {"path": "scratch-repo"})
    if not (clean.get("clean") is True and clean.get("head") == first and clean.get("lastCommit", {}).get("subject") == "Start"):
        fail("a clean repository must read clean at its HEAD: " + str(clean)[:300])

    (repo / "plan.md").write_text("first\nsecond\n", encoding="utf-8")
    (repo / "notes.md").write_text("new file\n", encoding="utf-8")
    protocol = SimpleNamespace(gateway=SimpleNamespace(root=state_root))
    args = {"path": "scratch-repo", "message": "Plan: second step\n\nWhy it changed."}
    before = snapshot_for(protocol, "workspace.git.commit", args)
    made = call("workspace.git.commit", args)
    effect = checks_for(protocol, "workspace.git.commit", args)[0]["check"]
    if not (made.get("commit") and made["commit"] != first and made.get("previousHead") == first and made.get("committed") == ["plan.md"]):
        fail("a commit must move HEAD and name the tracked file it committed: " + str(made)[:300])
    if git("rev-parse", "HEAD") != made["commit"] or git("rev-parse", "HEAD^") != first or git("log", "-1", "--format=%s") != "Plan: second step":
        fail("git itself must show the new commit on top of the old HEAD with the message's first line")
    if [row["path"] for row in made.get("remaining", [])] != ["notes.md"] or "notes.md" in git("show", "--name-only", "--format=", "HEAD").split():
        fail("a new file that was not named stays uncommitted")
    if effect(args, made, before) is not True:
        fail("the CL effect check must accept the commit it re-reads from git")
    if effect(args, {**made, "commit": first}, before) is not False:
        fail("the CL effect check must refuse an answer that git does not show")

    named = {"path": "scratch-repo", "message": "Add notes", "paths": ["notes.md"]}
    added = call("workspace.git.commit", named)
    after = call("workspace.git.status", {"path": "scratch-repo"})
    if not (added.get("committed") == ["notes.md"] and after.get("clean") is True and after.get("head") == added.get("commit")):
        fail("a new file named in paths is committed and the repository reads clean: " + str(added)[:300])
    nothing = call("workspace.git.commit", {"path": "scratch-repo", "message": "Empty"})
    if "Nothing to commit" not in str(nothing.get("refused")):
        fail("a commit with nothing changed must be refused in plain words: " + str(nothing)[:300])
    outside = call("workspace.git.status", {"path": ".."})
    if "inside the workspace" not in str(outside.get("refused")):
        fail("a folder outside the workspace must be refused: " + str(outside)[:300])
    return {"id": "workspace.git-commit", "contracts": [GIT], "ok": True, "commits": [made["commit"], added["commit"]],
            "uncommittedNewFileKept": True, "effectRefusesFalseAnswer": True, "emptyCommitRefused": True}


def self_check(root=None):
    """Write, publish, reopen and supersede a real report in an isolated workspace."""
    from .contract_gate import wants

    started = time.perf_counter()
    if not wants((*CONTRACTS, GIT)):
        return {"ok": True, "contracts": [], "cases": [], "durationMs": 0}

    supplied = Path(root).expanduser().resolve() if root else (p22() / "workspace-journey").resolve()
    allowed_root = p22().resolve()
    require(supplied.is_relative_to(allowed_root),
            "scratch root must stay under the runs folder")
    state_root = (supplied / uuid.uuid4().hex).resolve()
    require(state_root.is_relative_to(allowed_root),
            "per-run state root must stay under the runs folder")
    state_root.mkdir(parents=True, exist_ok=False)
    from .native_tools import NativeToolRegistry
    from .neyvia_workspace_tools import WorkspaceTools

    registry = NativeToolRegistry(state_root)
    service = WorkspaceTools(state_root)
    session_id = "p22-workspace-" + uuid.uuid4().hex
    run_id = "p22-output-" + uuid.uuid4().hex
    request_id = "p22-report-" + uuid.uuid4().hex
    relative = "report.md"
    report = "# Release notes\n\nThe report was saved through the workspace action.\n"
    revised = "# Release notes\n\nThe reviewed report has a corrected result.\n"
    try:
        before_events = service.bus.since()
        cursor = int(before_events[-1]["id"]) if before_events else 0

        write_receipt = registry.call("workspace.write", {"path": relative, "content": report})
        created = write_receipt.get("result", {})
        require(write_receipt.get("ok") and created.get("ok") and created.get("status") == "created" and created.get("readbackVerified"),
                "workspace.write must create the report and verify its persisted bytes")
        first_hash = hashlib.sha256(report.encode("utf-8")).hexdigest()
        require(created.get("sha256") == first_hash and (state_root / relative).read_text(encoding="utf-8") == report,
                "the durable file bytes and returned SHA-256 must match the report")

        published = service.call("artifact.publish", {
            "path": relative, "kind": "report", "title": "Release notes",
            "sessionId": session_id, "runId": run_id, "requestId": request_id,
            "metadata": {"producer": "workspace-journey"},
        })
        require(published.get("ok") and published["artifact"]["sha256"] == first_hash
                and published["artifact"]["sessionId"] == session_id
                and published["artifact"]["runId"] == run_id,
                "the Outputs publication must retain exact report bytes and session/run provenance")
        first_id = published["artifact"]["id"]

        rows = service.call("artifact.list", {"sessionId": session_id, "runId": run_id, "limit": 10})
        require(rows.get("total") == 1 and [row["id"] for row in rows.get("artifacts", [])] == [first_id],
                "filtered Outputs listing must expose this report and no unrelated workspace output")
        available = service.call("artifact.get", {"id": first_id})
        require(available.get("availability") == "available" and available["currentSha256"] == first_hash,
                "a fresh output read must verify the exact saved bytes")

        retry = service.call("artifact.publish", {
            "path": relative, "kind": "report", "title": "Release notes",
            "sessionId": session_id, "runId": run_id, "requestId": request_id,
            "metadata": {"producer": "workspace-journey"},
        })
        require(retry.get("ok") and retry.get("replayed") is True
                and retry["artifact"]["id"] == first_id and "event" not in retry,
                "an identical request retry must reuse its publication without a second event")
        retry_events = service.bus.since(cursor)
        published_events = [event for event in retry_events if event["action"] == "artifact.published"]
        require(len(published_events) == 1 and published_events[0]["payload"]["artifact"]["id"] == first_id,
                "the durable observer must record one publication for both calls")

        change_receipt = registry.call("workspace.write", {
            "path": relative, "content": revised, "expectedSha256": first_hash,
        })
        changed = change_receipt.get("result", {})
        revised_hash = hashlib.sha256(revised.encode("utf-8")).hexdigest()
        require(change_receipt.get("ok") and changed.get("ok") and changed.get("status") == "updated"
                and changed.get("sha256") == revised_hash and changed.get("readbackVerified"),
                "the reviewed compare-and-swap write must save and verify the revised report")
        stale = service.call("artifact.get", {"id": first_id})
        require(stale.get("availability") == "changed" and stale.get("currentSha256") == revised_hash,
                "the original publication must report changed bytes after the report is revised")
        refused = service.call("artifact.open", {"id": first_id})
        require(refused.get("ok") is False and refused.get("status") == "conflict",
                "opening a publication whose bytes changed must be refused before pane creation")
        after_refusal = service.bus.since(cursor)
        require(not any(event["action"] == "pane.show" for event in after_refusal),
                "a changed-byte refusal must not enqueue a preview pane")

        latest = service.call("artifact.publish", {
            "path": relative, "kind": "report", "title": "Release notes",
            "sessionId": session_id, "runId": run_id, "requestId": request_id + "-revised",
            "metadata": {"producer": "workspace-journey"},
        })
        require(latest.get("ok") and latest["artifact"]["sha256"] == revised_hash
                and latest["artifact"].get("previousId") == first_id,
                "a revised report must create a new linked output version")
        opened = service.call("artifact.open", {"id": latest["artifact"]["id"]})
        require(opened.get("ok") and opened.get("status") == "pending_renderer"
                and opened.get("event", {}).get("action") == "pane.show",
                "the available version must create the guarded artifact pane request")
        request = opened["event"]["payload"]
        require(request.get("kind") == "artifact" and request.get("target") == str((state_root / relative).resolve())
                and opened.get("preview", {}).get("kind") == "markdown"
                and opened.get("preview", {}).get("text") == revised,
                "the artifact pane must carry the exact revised Markdown bytes from its guarded read")
        case = {"id": "workspace.output-journey", "contracts": list(CONTRACTS), "ok": True,
                "publishedId": first_id, "revisedId": latest["artifact"]["id"],
                "replayEvents": len(published_events), "staleOpenRefused": True,
                "paneStatus": opened["status"]}
        cases = [case] + ([check_git(registry, state_root)] if wants(GIT) else [])
        return {"ok": True, "contracts": sorted({c for row in cases for c in row["contracts"]}), "cases": cases, "failures": [],
                "durationMs": round((time.perf_counter() - started) * 1000, 3),
                "stateRoot": str(state_root),
                "frontier": "Runs actual workspace.write and Outputs services with SQLite state and the native event bus. It proves exact-byte gating and a pane request, not a mounted or visible browser renderer."}
    except Exception as error:
        failed = [GIT] if GIT in str(error) else list(CONTRACTS)
        return {"ok": False, "contracts": failed, "cases": [{"id": "workspace.git-commit" if failed == [GIT] else "workspace.output-journey",
                "contracts": failed, "ok": False, "error": str(error)}], "failures": [str(error)],
                "durationMs": round((time.perf_counter() - started) * 1000, 3), "stateRoot": str(state_root)}
    finally:
        service.close()

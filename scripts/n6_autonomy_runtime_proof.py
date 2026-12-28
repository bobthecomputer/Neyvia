"""Run the requested cheap-model journeys on the owned loopback scratch service; never substitutes a provider."""
import http.cookiejar
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:48500"
OUT = Path(__file__).resolve().parents[1] / "proof/n6-cloud/autonomy"
SESSION = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def post(path, data):
    request = urllib.request.Request(BASE + path, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
    try:
        with SESSION.open(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        return json.load(error)


def command(name, payload):
    response = post("/api/backend", {"command": name, "payload": payload})
    return response.get("data", response)


def observe(start):
    if not start.get("sessionId"):
        return start
    for _ in range(60):
        page = command("connected_session_read_command", {"id": start["sessionId"], "limit": 40})
        run = page.get("run") or {}
        if run.get("state") in {"completed", "failed", "interrupted", "cancelled", "waiting_input", "waiting_approval"}:
            return page
        time.sleep(1)
    return {"start": start, "timedOut": True}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    post("/api/auth/local-session", {})
    sources = command("connected_sessions_list_command", {"limit": 10}).get("sources", [])
    report = {"base": BASE, "sources": sources, "models": {}, "chats": {}, "proofStatus": "attempted; inspect real outcomes below"}
    stamp = str(time.time_ns())
    for app, model in (("neyvia", "neyvia-agent|openai-codex|gpt-6-luna"), ("codex", "gpt-6-luna"), ("claude-code", None), ("opencode", None)):
        source = next((row for row in sources if row.get("app") == app), {})
        if source.get("available") is not True:
            report["chats"][app] = {"unavailable": source.get("reason") or "Not installed"}
            continue
        options = command("connected_provider_options_command", {"app": app})
        report["models"][app] = {"model": model, "observed": any(row.get("id") == model for row in options.get("models", []))}
        if not model or not report["models"][app]["observed"]:
            report["chats"][app] = {"unproven": "No explicitly selected cheap model; no provider substituted"}
            continue
        start = command("connected_session_new_command", {"app": app, "cwd": "", "message": "Reply briefly: Hello from a chat without a project. Do not call tools.",
            "requestId": "n6-no-project-" + app + "-" + stamp,
            "options": {"model": model, "effort": "low", "permissionMode": "read-only" if app == "neyvia" else "ask"}})
        report["chats"][app] = {"start": start, "observed": observe(start)}
        if start.get("sessionId"):
            make = command("connected_session_send_command", {"id": start["sessionId"], "message": "Make a project for this called Pocket Notes inside /tmp/nx-scratch/projects. Keep this same conversation in it. Start a repository and keep any chat files.",
                "requestId": "n6-make-project-" + app + "-" + stamp,
                "options": {"model": model, "effort": "low", "permissionMode": "workspace" if app == "neyvia" else "auto"}})
            report["chats"][app]["makeProject"] = {"start": make, "observed": observe(make)}
    report["tasks"] = {}
    report["scratchPolicyBefore"] = command("nightshift_resources_command", {})
    report["scratchPolicyForModelProof"] = command("nightshift_resources_command", {"holdAtPlanPercent": None, "maxTaskSeconds": 45})
    for mode in ("autonomous", "night"):
        task = command("nightshift_create_command", {"id": "n6-availability-" + mode + "-" + stamp, "title": "Ask Paul which tone to use", "mode": mode,
            "prompt": "Write a welcome note. Before writing, ask Paul whether its tone should be friendly or formal using the normal question tool. Hold this work for his answer; do not invent a tone.",
            "harness": "codex", "model": "gpt-6-luna", "effort": "low", "permissionMode": "read-only"})
        row = {"created": task}
        if task.get("id"):
            row["start"] = command("nightshift_start_command", {"ids": [task["id"]]})
            for _ in range(60):
                current = command("nightshift_task_command", {"id": task["id"]})
                row["task"] = current
                # Scheduled night work must stay waiting at daytime; never bypass admission for the proof.
                if current.get("status") == "waiting" and current.get("reason") or current.get("status") in {"blocked", "needs_review", "done"}:
                    break
                time.sleep(1)
            if mode == "night" and current.get("status") == "waiting":
                row["stoppedAfterScheduleObservation"] = command("nightshift_stop_command", {"id": task["id"]})
            run = current.get("runId")
            if run:
                row["run"] = command("connected_session_run_view_command", {"runId": run})
                import sqlite3
                with sqlite3.connect("file:/tmp/nx-scratch/.agent_control/connected_chats.sqlite3?mode=ro", uri=True) as db:
                    saved = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (run,)).fetchone()
                if saved:
                    record = json.loads(saved[0])
                    row["brokerDispatchReceipt"] = {key: record.get(key) for key in ("taskText", "workspaceRoot", "model", "permissionMode", "state", "error")}
                    row["modelReceivedPrompt"] = "Unproven if the provider failed before a reply"
        report["tasks"][mode] = row
    OUT.joinpath("real-runtime-attempts.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"apps": {app: row.get("observed", {}).get("run", {}).get("state") or row.get("unavailable") or row.get("unproven") for app, row in report["chats"].items()}, "tasks": {mode: row.get("task", {}).get("status") for mode, row in report["tasks"].items()}}))


if __name__ == "__main__":
    main()

"""A small fake ``codex app-server --stdio`` for the connected-sessions tests.

It speaks the JSON-RPC subset the Codex adapter uses, with the field names of
codex-cli 0.153.4's generated schema. Behaviour is driven by:

  FAKE_CODEX_WORLD  JSON file: {"threads": [...], "turns": {threadId: [Turn]},
                    "projects", "models", "skills", "plugins", "mcp", "apps", "config"}
  FAKE_CODEX_LOG    JSONL file: every request received, {"method", "params"}
  FAKE_TURN_SECONDS how long a SLOW turn takes
  FAKE_CODEX_CALLS  JSON file [[tool, arguments], ...]: every other turn calls these in the chat's own Neyvia tool
                    process and writes the answers beside it, as <file>.said; it then says FAKE_CODEX_REPORT

and by keywords in the user message of a turn:

  APPROVE  ask to run a command; finish when answered
  FILE     ask to apply a file change; finish when answered
  ASK      ask a question (request_user_input); echo the answer
  LONG     stream text until interrupted or steered
  SLOW     sleep FAKE_TURN_SECONDS, then finish
  CRASH    stream one delta, then exit the process
  PLAN     send a plan update, then finish
  THINK    stream a reasoning summary, then finish
  (none)   stream "Hello from the fake." and finish
"""
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path

WORLD = {}
if os.environ.get("FAKE_CODEX_WORLD"):
    with open(os.environ["FAKE_CODEX_WORLD"], encoding="utf-8") as handle:
        WORLD = json.load(handle)
LOG = os.environ.get("FAKE_CODEX_LOG")
SEND_LOCK = threading.Lock()
LOG_LOCK = threading.Lock()
GOAL_LOCK = threading.Lock()
WAITERS = {}  # server request id -> {"event", "result"}
THREADS = {t["id"]: t for t in WORLD.get("threads", [])}
STATE = {"next_server_id": 100, "counter": 0, "goals": {}, "loaded": set(),
         "archived": {t["id"] for t in WORLD.get("threads", []) if t.get("archived")}, "active": {}, "queue": {}}
TURNS = {k: list(v) for k, v in WORLD.get("turns", {}).items()}


def send(message):
    with SEND_LOCK:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()


def note(method, params):
    send({"method": method, "params": params})


def log(method, params):
    if not LOG:
        return
    with LOG_LOCK:
        with open(LOG, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"method": method, "params": params}) + "\n")


def uuid7(ms=None):
    ms = ms or int(time.time() * 1000)
    STATE["counter"] += 1
    hexms = f"{ms:012x}"
    return f"{hexms[:8]}-{hexms[8:]}-7000-8000-{STATE['counter']:012x}"


def full_thread(partial):
    base = {"id": "", "extra": None, "sessionId": "", "forkedFromId": None, "parentThreadId": None, "preview": "",
            "ephemeral": False, "section": None, "sectionEnteredAt": None, "projectId": None, "historyMode": "paginated",
            "modelProvider": "openai", "model": "fake-model", "reasoningEffort": "medium", "createdAt": 1790000000,
            "updatedAt": 1790000000, "recencyAt": None, "status": {"type": "notLoaded"}, "path": None,
            "cwd": "C:\\work\\demo", "cliVersion": "0.158.0", "source": "vscode", "canAcceptDirectInput": None,
            "threadSource": None, "agentNickname": None, "agentRole": None, "gitInfo": None, "name": None, "turns": []}
    base.update(partial)
    base["sessionId"] = base["sessionId"] or base["id"]
    return base


def sync_goal(thread_id):
    """Real Codex repeats a resumed thread's goal: the goal as it is when the notification is sent."""
    with GOAL_LOCK:
        goal = STATE["goals"].get(thread_id)
        if goal:
            note("thread/goal/updated", {"threadId": thread_id, "turnId": None, "goal": dict(goal)})
        else:
            note("thread/goal/cleared", {"threadId": thread_id})


def start_mcp_servers(thread_id, params):
    """Real Codex starts a loaded thread's MCP servers in the background and reports each one's status."""
    STATE.setdefault("servers", {})[thread_id] = params.get("config") or {}
    names = [key.split(".", 1)[1] for key in params.get("config") or {} if key.startswith("mcp_servers.") and key.count(".") == 1]
    for name in names:
        for status in ("starting", "ready"):
            note("mcpServer/startupStatus/updated", {"threadId": thread_id, "name": name, "status": status, "error": None})


def error(request_id, code, message):
    send({"id": request_id, "error": {"code": code, "message": message}})


def page(items, params, default_limit=100):
    start = int(params.get("cursor") or 0)
    limit = int(params.get("limit") or default_limit)
    chunk = items[start:start + limit]
    following = str(start + limit) if start + limit < len(items) else None
    return chunk, following


def ask_server(method, params):
    """Send a server request and block until the client answers it."""
    STATE["next_server_id"] += 1
    request_id = STATE["next_server_id"]
    waiter = {"event": threading.Event(), "result": None}
    WAITERS[request_id] = waiter
    send({"id": request_id, "method": method, "params": params})
    return request_id, waiter


def command_item(item_id, status, output=None, exit_code=None, cwd="C:\\work\\demo"):
    return {"type": "commandExecution", "id": item_id, "pluginId": None, "scriptPath": None, "command": "pwsh -Command Get-Date",
            "cwd": cwd, "processId": None, "source": "agent", "status": status, "commandActions": [],
            "aggregatedOutput": output, "exitCode": exit_code, "durationMs": 5 if status != "inProgress" else None}


def run_turn(thread_id, turn_id, text, extra_input):
    thread = THREADS[thread_id]
    cwd = thread.get("cwd") or "C:\\work\\demo"
    turn = {"id": turn_id, "items": [], "itemsView": "full", "status": "inProgress", "error": None,
            "startedAt": int(time.time()), "completedAt": None, "durationMs": None}
    STATE["active"][thread_id] = {"turnId": turn_id, "steered": [], "interrupted": threading.Event(), "steer_event": threading.Event()}
    active = STATE["active"][thread_id]
    active["turn"] = turn
    note("turn/started", {"threadId": thread_id, "turn": turn})
    note("thread/status/changed", {"threadId": thread_id, "status": {"type": "active", "activeFlags": []}})
    user_item = {"type": "userMessage", "id": uuid7(), "clientId": None, "content": extra_input or [{"type": "text", "text": text, "text_elements": []}]}
    note("item/started", {"item": user_item, "threadId": thread_id, "turnId": turn_id, "startedAtMs": int(time.time() * 1000)})
    note("item/completed", {"item": user_item, "threadId": thread_id, "turnId": turn_id, "completedAtMs": int(time.time() * 1000)})
    turn["items"].append(user_item)
    final = "completed"
    agent_id = "msg_" + uuid.uuid4().hex[:12]
    reply = "Hello from the fake."
    agent_state = {"started": False, "text": ""}

    def start_agent():
        if agent_state["started"]:
            return
        agent_state["started"] = True
        note("item/started", {"item": {"type": "agentMessage", "id": agent_id, "text": "", "phase": "final_answer",
                                        "memoryCitation": None, "delivery": None, "questions": None},
                              "threadId": thread_id, "turnId": turn_id, "startedAtMs": int(time.time() * 1000)})

    def delta(chunk):
        start_agent()
        agent_state["text"] += chunk
        note("item/agentMessage/delta", {"threadId": thread_id, "turnId": turn_id, "itemId": agent_id, "delta": chunk})

    if "APPROVE" in text or "FILE" in text:
        item_id = "call_" + uuid.uuid4().hex[:8]
        if "FILE" in text:
            changes = [{"path": os.path.join(cwd, "notes.txt"), "kind": {"type": "update", "move_path": None},
                        "diff": "@@ -1,2 +1,3 @@\n keep\n-old\n+new\n+extra\n"}]
            item = {"type": "fileChange", "id": item_id, "changes": changes, "status": "inProgress"}
            note("item/started", {"item": item, "threadId": thread_id, "turnId": turn_id, "startedAtMs": int(time.time() * 1000)})
            request_id, waiter = ask_server("item/fileChange/requestApproval", {
                "threadId": thread_id, "turnId": turn_id, "itemId": item_id, "startedAtMs": int(time.time() * 1000),
                "reason": "Write notes.txt", "grantRoot": None})
        else:
            note("item/started", {"item": command_item(item_id, "inProgress", cwd=cwd), "threadId": thread_id, "turnId": turn_id,
                                  "startedAtMs": int(time.time() * 1000)})
            request_id, waiter = ask_server("item/commandExecution/requestApproval", {
                "kind": "command", "threadId": thread_id, "turnId": turn_id, "itemId": item_id,
                "startedAtMs": int(time.time() * 1000), "environmentId": None, "reason": "Needs a shell",
                "command": "pwsh -Command Get-Date", "cwd": cwd,
                "availableDecisions": ["accept", "acceptForSession", "decline", "cancel"]})
        # Wait for the answer or an interrupt.
        while not waiter["event"].wait(0.05):
            if active["interrupted"].is_set():
                break
        decision = (waiter["result"] or {}).get("decision")
        note("serverRequest/resolved", {"threadId": thread_id, "requestId": request_id})
        if decision == "cancel" or active["interrupted"].is_set():
            final = "interrupted"
        elif decision == "accept":
            done = ({"type": "fileChange", "id": item_id, "changes": changes, "status": "completed"} if "FILE" in text
                    else command_item(item_id, "completed", "Tue Sep 29\n", 0, cwd))
            note("item/completed", {"item": done, "threadId": thread_id, "turnId": turn_id, "completedAtMs": int(time.time() * 1000)})
            turn["items"].append(done)
            reply = "It ran."
        else:
            done = ({"type": "fileChange", "id": item_id, "changes": changes, "status": "declined"} if "FILE" in text
                    else command_item(item_id, "declined", cwd=cwd))
            note("item/completed", {"item": done, "threadId": thread_id, "turnId": turn_id, "completedAtMs": int(time.time() * 1000)})
            turn["items"].append(done)
            reply = "You declined."
    elif "ASK" in text:
        item_id = "call_" + uuid.uuid4().hex[:8]
        request_id, waiter = ask_server("item/tool/requestUserInput", {
            "threadId": thread_id, "turnId": turn_id, "itemId": item_id, "isBlocking": True, "autoResolutionMs": None,
            "questions": [{"id": "color", "header": "Color", "question": "Which color?", "isOther": True, "isSecret": False,
                           "options": [{"label": "red", "description": "Warm"}, {"label": "blue", "description": "Cool"}]}]})
        while not waiter["event"].wait(0.05):
            if active["interrupted"].is_set():
                break
        note("serverRequest/resolved", {"threadId": thread_id, "requestId": request_id})
        answers = ((waiter["result"] or {}).get("answers") or {}).get("color", {}).get("answers") or []
        reply = f"You chose {answers[0] if answers else 'nothing'}."
        if active["interrupted"].is_set():
            final = "interrupted"
    elif "GATED" in text:
        active["gated"] = True
        if "SUGGEST" in text:
            update = {"type": "agentMessage", "id": uuid7(), "text": "I'll check the affected user journey next.",
                      "phase": "commentary", "memoryCitation": None, "delivery": None, "questions": None}
            turn["items"].append(update)
            note("item/completed", {"item": update, "threadId": thread_id, "turnId": turn_id})
        gated_item_id = "gated-tool-" + turn_id
        item = command_item(gated_item_id, "inProgress", cwd=cwd)
        note("item/started", {"item": item, "threadId": thread_id, "turnId": turn_id})
        # The test releases a tool step only after asserting the steer arrived.
        # No natural turn completion or timing-based fallback can pass this.
        gate = Path(os.environ["FAKE_CODEX_GATE"])
        while not gate.exists() and not active["interrupted"].wait(0.02):
            pass
        final = "interrupted" if active["interrupted"].is_set() else "completed"
        reply = "Correction and image received at the next tool step."
        item = command_item(gated_item_id, "completed", "Step released", 0, cwd)
        turn["items"].append(item)
        note("item/completed", {"item": item, "threadId": thread_id, "turnId": turn_id})
    elif "LONG" in text:
        start_agent()
        count = 0
        while not active["interrupted"].is_set() and not active["steer_event"].is_set():
            count += 1
            delta(f"tick{count} ")
            time.sleep(0.05)
        reply = None
        if active["interrupted"].is_set():
            final = "interrupted"
        else:
            reply = "wrapped up"
    elif "SLOW" in text:
        start_agent()
        deadline = time.time() + float(os.environ.get("FAKE_TURN_SECONDS", "1.5"))
        while time.time() < deadline and not active["interrupted"].is_set():
            time.sleep(0.05)
        reply = "Finally done."
        if active["interrupted"].is_set():
            final, reply = "interrupted", None
    elif "CRASH" in text:
        start_agent()
        delta("about to ")
        time.sleep(0.1)
        os._exit(7)
    elif os.environ.get("FAKE_CODEX_CALLS"):
        from tool_process import call_listed
        call_listed(STATE["servers"][thread_id]["mcp_servers.neyvia"], cwd, os.environ["FAKE_CODEX_CALLS"])
        reply = os.environ.get("FAKE_CODEX_REPORT", "Called.")
    elif "PLAN" in text:
        note("turn/plan/updated", {"threadId": thread_id, "turnId": turn_id, "explanation": "Two steps",
                                   "plan": [{"step": "Read", "status": "completed"}, {"step": "Write", "status": "inProgress"}]})
    elif "THINK" in text:
        reasoning_id = "rs_" + uuid.uuid4().hex[:8]
        note("item/started", {"item": {"type": "reasoning", "id": reasoning_id, "summary": [], "content": []},
                              "threadId": thread_id, "turnId": turn_id, "startedAtMs": int(time.time() * 1000)})
        note("item/reasoning/summaryPartAdded", {"threadId": thread_id, "turnId": turn_id, "itemId": reasoning_id, "summaryIndex": 0})
        note("item/reasoning/summaryTextDelta", {"threadId": thread_id, "turnId": turn_id, "itemId": reasoning_id, "delta": "Weighing options", "summaryIndex": 0})
        note("item/completed", {"item": {"type": "reasoning", "id": reasoning_id, "summary": ["Weighing options"], "content": []},
                                "threadId": thread_id, "turnId": turn_id, "completedAtMs": int(time.time() * 1000)})

    if reply is not None and final == "completed":
        delta(reply)
    if agent_state["started"]:
        agent = {"type": "agentMessage", "id": agent_id, "text": agent_state["text"], "phase": "final_answer",
                 "memoryCitation": None, "delivery": None, "questions": None}
        note("item/completed", {"item": agent, "threadId": thread_id, "turnId": turn_id, "completedAtMs": int(time.time() * 1000)})
        turn["items"].append(agent)
    note("thread/tokenUsage/updated", {"threadId": thread_id, "turnId": turn_id, "tokenUsage": {
        "total": {"totalTokens": 900, "inputTokens": 800, "cachedInputTokens": 0, "cacheWriteInputTokens": 0, "outputTokens": 100, "reasoningOutputTokens": 0},
        "last": {"totalTokens": 450, "inputTokens": 400, "cachedInputTokens": 0, "cacheWriteInputTokens": 0, "outputTokens": 50, "reasoningOutputTokens": 0},
        "modelContextWindow": 128000}})
    turn.update(status=final, completedAt=int(time.time()), durationMs=100)
    TURNS.setdefault(thread_id, []).append(turn)
    thread["updatedAt"] = int(time.time())
    STATE["active"].pop(thread_id, None)  # before it is told: a goal set at once after the end must not find this turn at work
    note("turn/completed", {"threadId": thread_id, "turn": turn})
    note("thread/status/changed", {"threadId": thread_id, "status": {"type": "idle"}})
    if text == "goal step" and STATE.get("chain", 0) > 1 and thread_id in STATE["goals"]:
        STATE["chain"] -= 1
        time.sleep(0.01)
        run_turn(thread_id, uuid7(), "goal step", None)


def compaction(thread_id):
    turn_id = uuid7()
    turn = {"id": turn_id, "items": [], "itemsView": "full", "status": "inProgress", "error": None,
            "startedAt": int(time.time()), "completedAt": None, "durationMs": None}
    note("turn/started", {"threadId": thread_id, "turn": turn})
    item = {"type": "contextCompaction", "id": "cmp_" + uuid.uuid4().hex[:8]}
    note("item/started", {"item": item, "threadId": thread_id, "turnId": turn_id, "startedAtMs": int(time.time() * 1000)})
    time.sleep(0.1)
    if os.environ.get("FAKE_COMPACT_FAIL"):
        note("error", {"error": {"message": "compaction blew up", "codexErrorInfo": None, "additionalDetails": None, "misalignment": None},
                       "willRetry": False, "threadId": thread_id, "turnId": turn_id})
        turn.update(status="failed", error={"message": "compaction blew up", "codexErrorInfo": None, "additionalDetails": None, "misalignment": None})
    else:
        # Real Codex reports the new size just before it closes the compaction item.
        note("thread/tokenUsage/updated", {"threadId": thread_id, "turnId": turn_id, "tokenUsage": {
            "total": {"totalTokens": 50, "inputTokens": 40, "cachedInputTokens": 0, "cacheWriteInputTokens": 0, "outputTokens": 10, "reasoningOutputTokens": 0},
            "last": {"totalTokens": 50, "inputTokens": 40, "cachedInputTokens": 0, "cacheWriteInputTokens": 0, "outputTokens": 10, "reasoningOutputTokens": 0},
            "modelContextWindow": 128000}})
        note("item/completed", {"item": item, "threadId": thread_id, "turnId": turn_id, "completedAtMs": int(time.time() * 1000)})
        turn.update(status="completed")
    turn.update(completedAt=int(time.time()))
    note("turn/completed", {"threadId": thread_id, "turn": turn})


def handle(message):
    method, params, request_id = message.get("method"), message.get("params") or {}, message.get("id")
    log(method, params)
    if method == "initialize":
        send({"id": request_id, "result": {"userAgent": "fake/0.153.4", "codexHome": "C:\\fake\\.codex", "platformFamily": "windows", "platformOs": "windows"}})
    elif method == "thread/list":
        rows = [t for t in THREADS.values() if (t["id"] in STATE["archived"]) == bool(params.get("archived"))]
        rows.sort(key=lambda t: t["updatedAt"], reverse=True)
        chunk, following = page(rows, params)
        send({"id": request_id, "result": {"data": [full_thread(t) for t in chunk], "nextCursor": following, "backwardsCursor": None}})
    elif method == "thread/read":
        thread = THREADS.get(params.get("threadId"))
        if thread is None:
            error(request_id, -32600, "thread not found: " + str(params.get("threadId")))
        else:
            active = STATE["active"].get(thread["id"])
            body = full_thread(thread)
            if active:
                body["status"] = {"type": "active", "activeFlags": []}
            send({"id": request_id, "result": {"thread": body}})
    elif method == "thread/turns/list":
        turns = list(TURNS.get(params.get("threadId"), []))
        if params.get("sortDirection", "desc") == "desc":
            turns.reverse()
        chunk, following = page(turns, params, 25)
        send({"id": request_id, "result": {"data": chunk, "nextCursor": following, "backwardsCursor": None}})
    elif method == "thread/items/list":
        turns = list(TURNS.get(params.get("threadId"), []))
        active = STATE["active"].get(params.get("threadId"), {}).get("turn")
        if active and not any(t["id"] == active["id"] for t in turns):
            turns.append(active)
        entries = [{"turnId": t["id"], "item": i} for t in turns for i in t["items"]]
        if params.get("sortDirection", "asc") == "desc":
            entries.reverse()
        chunk, following = page(entries, params, 50)
        send({"id": request_id, "result": {"data": chunk, "nextCursor": following, "backwardsCursor": None}})
    elif method == "thread/resume":
        thread = THREADS.get(params.get("threadId"))
        if thread is None:
            error(request_id, -32600, "thread not found")
            return
        fresh = thread["id"] not in STATE["loaded"]  # an already loaded thread keeps its running servers
        STATE["loaded"].add(thread["id"])
        threading.Timer(0.02, sync_goal, (thread["id"],)).start()
        send({"id": request_id, "result": {"thread": full_thread(thread), "model": "fake-model", "modelProvider": "openai",
                                           "serviceTier": None, "cwd": thread.get("cwd", "C:\\work\\demo"), "runtimeWorkspaceRoots": [],
                                           "instructionSources": [], "approvalPolicy": "on-request", "approvalsReviewer": "user",
                                           "sandbox": {"type": "dangerFullAccess"}, "activePermissionProfile": None, "reasoningEffort": "medium",
                                           "multiAgentMode": "explicitRequestOnly", "initialTurnsPage": None,
                                           "turnsBackwardsCursor": None, "itemsBackwardsCursor": None}})
        if fresh:
            start_mcp_servers(thread["id"], params)
    elif method == "thread/start":
        thread_id = uuid7()
        THREADS[thread_id] = full_thread({"id": thread_id, "cwd": params.get("cwd"), "updatedAt": int(time.time()), "createdAt": int(time.time())})
        STATE["loaded"].add(thread_id)
        send({"id": request_id, "result": {"thread": THREADS[thread_id], "model": "fake-model", "modelProvider": "openai",
                                           "serviceTier": None, "cwd": params.get("cwd"), "runtimeWorkspaceRoots": [], "instructionSources": [],
                                           "approvalPolicy": "on-request", "approvalsReviewer": "user", "sandbox": {"type": "dangerFullAccess"},
                                           "activePermissionProfile": None, "reasoningEffort": "medium", "multiAgentMode": "explicitRequestOnly"}})
        start_mcp_servers(thread_id, params)
    elif method == "thread/unsubscribe":
        STATE["loaded"].discard(params.get("threadId"))
        send({"id": request_id, "result": {"status": "unsubscribed"}})
    elif method == "turn/start":
        thread_id = params["threadId"]
        if thread_id in STATE["active"]:
            error(request_id, -32600, "activeTurnNotSteerable")
            return
        turn_id = uuid7()
        log("_turn_id", {"threadId": thread_id, "turnId": turn_id})
        # Keywords come from the user's message only: Neyvia appends context blocks (continuity history,
        # coordination notes) that can quote earlier messages such as "APPROVE this".
        text = next((part.get("text", "") for part in params.get("input", []) if part.get("type") == "text"), "")
        send({"id": request_id, "result": {"turn": {"id": turn_id, "items": [], "itemsView": "notLoaded", "status": "inProgress",
                                                    "error": None, "startedAt": int(time.time()), "completedAt": None, "durationMs": None}}})
        threading.Thread(target=run_turn, args=(thread_id, turn_id, text, params.get("input")), daemon=True).start()
    elif method == "turn/steer":
        active = STATE["active"].get(params["threadId"])
        refusal = os.environ.get('FAKE_CODEX_REFUSE_STEER')
        if refusal and Path(refusal).exists():
            Path(refusal).unlink()
            error(request_id, -32600, 'no active turn')
            # Its natural-completion event may follow the explicit refusal.
            Path(os.environ['FAKE_CODEX_GATE']).touch()
            return
        if not active or active["turnId"] != params.get("expectedTurnId"):
            error(request_id, -32600, "expected turn id does not match the active turn")
            return
        active["steered"].append(params.get("input"))
        if active.get("gated"):
            item = {"type": "userMessage", "id": uuid7(), "content": params["input"]}
            active["turn"]["items"].append(item)
            note("item/completed", {"threadId": params["threadId"], "turnId": active["turnId"], "item": item})
        active["steer_event"].set()
        send({"id": request_id, "result": {"turnId": active["turnId"]}})
    elif method == "turn/interrupt":
        active = STATE["active"].get(params["threadId"])
        if active:
            active["interrupted"].set()
        send({"id": request_id, "result": {}})
    elif method == "thread/goal/set":
        thread_id = params["threadId"]
        now = int(time.time())
        with GOAL_LOCK:
            goal = STATE["goals"].get(thread_id) or {"threadId": thread_id, "objective": "", "status": "active", "tokenBudget": None,
                                                       "tokensUsed": 0, "timeUsedSeconds": 0, "createdAt": now, "updatedAt": now}
            goal.update({k: v for k, v in params.items() if k in ("objective", "status", "tokenBudget") and v is not None})
            STATE["goals"][thread_id] = goal
            send({"id": request_id, "result": {"goal": goal}})
            note("thread/goal/updated", {"threadId": thread_id, "turnId": None, "goal": dict(goal)})
            goal["tokensUsed"] += 10  # the counters keep moving while a goal runs
            note("thread/goal/updated", {"threadId": thread_id, "turnId": None, "goal": dict(goal)})
        if "LOOP" in goal["objective"] and thread_id not in STATE["active"]:  # a goal starts its own turns
            threading.Thread(target=run_turn, args=(thread_id, uuid7(), "LONG goal", None), daemon=True).start()
        if "CHAIN" in goal["objective"] and thread_id not in STATE["active"]:
            STATE["chain"] = 2
            threading.Thread(target=run_turn, args=(thread_id, uuid7(), "goal step", None), daemon=True).start()
    elif method == "thread/goal/get":
        send({"id": request_id, "result": {"goal": STATE["goals"].get(params["threadId"])}})
    elif method == "thread/goal/clear":
        with GOAL_LOCK:
            cleared = STATE["goals"].pop(params["threadId"], None) is not None
            send({"id": request_id, "result": {"cleared": cleared}})
            note("thread/goal/cleared", {"threadId": params["threadId"]})
    elif method == "thread/compact/start":
        send({"id": request_id, "result": {}})
        threading.Thread(target=compaction, args=(params["threadId"],), daemon=True).start()
    elif method == "thread/archive":
        STATE["archived"].add(params["threadId"])
        send({"id": request_id, "result": {}})
    elif method == "thread/unarchive":
        STATE["archived"].discard(params["threadId"])
        send({"id": request_id, "result": {}})
    elif method == "thread/name/set":
        THREADS[params["threadId"]]["name"] = params["name"]
        send({"id": request_id, "result": {}})
        note("thread/name/updated", {"threadId": params["threadId"], "threadName": params["name"]})
    elif method == "project/list":
        chunk, following = page(WORLD.get("projects", []), params)
        send({"id": request_id, "result": {"data": chunk, "nextCursor": following}})
    elif method == "threadSection/list":
        send({"id": request_id, "result": {"data": [], "nextCursor": None}})
    elif method == "model/list":
        chunk, following = page(WORLD.get("models", []), params, 3)
        send({"id": request_id, "result": {"data": chunk, "nextCursor": following}})
    elif method == "config/read":
        send({"id": request_id, "result": {"config": WORLD.get("config", {}), "origins": {}, "layers": None}})
    elif method == "skills/list":
        send({"id": request_id, "result": {"data": [{"cwd": (params.get("cwds") or [""])[0], "skills": WORLD.get("skills", []), "errors": []}]}})
    elif method == "plugin/installed":
        send({"id": request_id, "result": {"marketplaces": WORLD.get("plugins", []), "marketplaceLoadErrors": []}})
    elif method == "mcpServerStatus/list":
        send({"id": request_id, "result": {"data": WORLD.get("mcp", []), "nextCursor": None}})
    elif method == "app/list":
        if WORLD.get("apps_error"):
            error(request_id, -32603, "failed to list apps: Request failed with status 403 Forbidden <html>" + "x" * 5000)
        else:
            send({"id": request_id, "result": {"data": WORLD.get("apps", []), "nextCursor": None}})
    elif method == "mcpServer/oauth/login":
        send({"id": request_id, "result": {"authorizationUrl": "https://auth.example.test/login?name=" + params["name"]}})
    elif method == "thread/loaded/list":
        send({"id": request_id, "result": {"data": sorted(STATE["loaded"]), "nextCursor": None}})
    elif method == "account/read":
        account = WORLD.get("account", {"type": "chatgpt", "email": "someone@example.test", "planType": "plus"})
        send({"id": request_id, "result": {"account": account, "requiresOpenaiAuth": True}})
    elif method == "account/login/start" and params.get("type") == "chatgptDeviceCode":
        send({"id": request_id, "result": {"type": "chatgptDeviceCode", "loginId": "login-1", "userCode": "ABCD-1234",
                                          "verificationUrl": "https://auth.openai.com/codex/device"}})
    elif request_id is not None:
        error(request_id, -32601, f"method not found: {method}")


def main():
    for raw in sys.stdin:
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if "method" not in message and message.get("id") in WAITERS:
            waiter = WAITERS.pop(message["id"])
            log("_response", {"id": message["id"], "result": message.get("result"), "error": message.get("error")})
            waiter["result"] = message.get("result") or {}
            waiter["event"].set()
            continue
        if message.get("method") == "initialized":
            continue
        handle(message)


if __name__ == "__main__":
    main()

"""Goal-checked browser cascade on the existing tab and action receipt seams."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from types import SimpleNamespace
import uuid
from urllib.parse import urlsplit

from .browser_site_manuals import fresh_observation
from .browser_scripts import goal as check_predicates

PROPERTIES = {"tabId": {"type": "string"}, "goal": {"type": "string", "maxLength": 12000},
    "requirements": {"type": "array", "minItems": 1, "maxItems": 24, "items": {"type": "string", "maxLength": 2000}},
    "checks": {"type": "array", "maxItems": 12, "items": {"type": "object"}},
    "script": {"type": "string"}, "inputs": {"type": "object"}, "layaContext": {"type": "object"},
    "allowModel": {"type": "boolean"}, "maxActions": {"type": "integer", "minimum": 0, "maximum": 24},
    "maxModelCalls": {"type": "integer", "minimum": 1, "maximum": 8}}
# task.pause only: why Paul is needed when the page shows no wall. sign_in = the next step needs his account
# (the page offers a sign-in); owner_review = a change or choice he should see first. prompt = one plain line to him.
PAUSE_PROPERTIES = {**PROPERTIES, "reason": {"enum": ["sign_in", "owner_review"]}, "prompt": {"type": "string", "maxLength": 400}}


def _normalized(value):
    return " ".join(str(value).split())


def _wall(observation):
    import re
    content = str(observation.get("title", "")) + " " + str(observation.get("text", ""))[:5000]
    from urllib.parse import urlsplit
    page = urlsplit(observation.get("url", ""))
    if re.search(r"(?:^|\.)google\.[a-z.]+$", page.hostname or "") and page.path.startswith("/sorry/") and re.search(r"trafic exceptionnel|non un robot|unusual traffic", content, re.I):
        return "access_wall"
    if re.search(r"captcha|verify (?:you are|that you are) human|unusual traffic", content, re.I) or any(re.search(r"recaptcha|hcaptcha", str(f.get("url", f.get("src", ""))), re.I) for f in observation.get("frames", [])):
        return "captcha"
    if re.search(r"^just a moment|checking (?:your )?browser", content.strip(), re.I):
        return "javascript_challenge"
    if observation.get("authentication", {}).get("required"):
        return "authentication"
    if re.search(r"access denied|security check", content, re.I):
        return "access_wall"
    return None


def _offers_sign_in(observation):
    import re
    if any(row.get("secret") for row in observation.get("elements", [])):
        return True
    names = " ".join(str(row.get("name", "")) for row in observation.get("elements", [])[:400])
    said = names + " " + str(observation.get("text", ""))[:20000]
    return bool(re.search(r"\b(?:log ?in|sign ?in|se connecter|connexion|anmelden|einloggen|iniciar sesi[oó]n|accedi|iniciar sess[aã]o|fazer login|inloggen"
                          r"|zaloguj|giriş yap|войти|увійти|logga in|logg inn|log ind|kirjaudu|přihlásit)\b|ログイン|サインイン|登录|登入|로그인|تسجيل الدخول|התחברות", said, re.I))


def handoff(service, args, *, owner=False, chat=None):
    """Retain the actual blocked page; renderer acknowledgement is separate proof."""
    from .browser_drive import _acting_chat
    from .browser_retention import task_folder
    from .neyvia_browser import fail
    from .durability import atomic_write_json
    from .browser_site_policy import _current_app
    from .cl.renderer_effects import show
    from .neyvia_workspace_tools import workspace_for
    observation = fresh_observation(service, args["tabId"], owner)
    tab = service.tab(args)
    # A tab the agent controlled (Paul's grant or a site grant) may be handed off on any page it reached.
    if not owner and (service.another_chats(tab) or not (tab["agentGranted"] or service.agent_control(tab, ask=False))):
        fail("tab_not_granted", "A task may hand off only its owner-granted tab")
    reason = _wall(observation)
    asked = args.get("reason")
    if not reason:
        if asked == "sign_in" and not _offers_sign_in(observation):
            fail("sign_in_not_offered", "This page shows no sign-in. Open the site's sign-in page (or a page with its Log in link), then pause again")
        if asked not in {"sign_in", "owner_review"}:
            fail("wall_not_observed", "No wall on this page. To hand it to the person anyway, pass reason sign_in (the next step needs their account) or owner_review")
        reason = asked
    if reason in {"sign_in", "authentication"} and not owner:
        # A sign-in Paul already saved (shared with agents) is used here, so the agent never asks him for it.
        from .browser_vault import auto_sign_in
        signed = auto_sign_in(service, args["tabId"], observation)
        if signed and signed["ok"]:
            return {**signed, "tabId": args["tabId"], "ownerHandoff": False,
                    "next": f"Signed in with the person's saved sign-in '{signed['entry']['label']}'. Continue the task on this tab; no handoff was made."}
        if signed:
            args = {**args, "prompt": (str(args.get("prompt") or "") + " The saved sign-in for this site was filled but the page still asks to sign in.").strip()}
    task_id = uuid.uuid4().hex
    host = urlsplit(observation.get("url", "")).hostname or "this site"
    note = " ".join(str(args.get("prompt") or "").split())
    prompt = {"sign_in": f"Sign in to {host} in this pane: select Sign in, sign in on the page, then select Resume. The agent waits and never sees your password.",
              "owner_review": f"The agent needs you to look at this page on {host}, then select Resume task."}.get(
        reason, "Do this page's human check or sign-in in this pane, then select Resume task. The agent is paused.")
    if note:
        prompt = note + " " + prompt
    saved = {key: value for key, value in args.items() if key in PROPERTIES}
    value = {"ok": True, "status": "needs_owner", "taskId": task_id, "tabId": args["tabId"],
        "reason": reason, "prompt": prompt, "ownerHandoff": True, "args": saved,
        "observation": observation, "paneStatus": "pending_renderer", "resumed": False,
        "next": "Wait: check neyvia.browser.state every 30 s; this tab's ownerTask.status becomes resumed when the person hands it back."}
    service.request("tab.grant", {"tabId": args["tabId"], "enabled": False, "pause": True}, owner=True)
    with service.lock:
        tab = service.tab(args)
        tab.update(pinned=True, ownerTask={key: value[key] for key in ("taskId", "status", "reason", "prompt")})
        service.state["activeTabId"] = tab["id"]
        service.save()
    pane_request = {"kind": "browser", "target": args["tabId"],
        "placement": "side", "side": "right", "ownerTaskId": task_id}
    if tab.get("engine") == "obscura" and service.headless:
        pane_request["runtimeSessionId"] = service.headless.status()["sessionId"]
    pane = show(workspace_for(service.root), pane_request)
    value.update(paneId=pane["paneId"], paneEventId=str(pane["event"]["id"]))
    # The page itself stays in its tab; the chat is noted because the person resumes the task, not the agent.
    atomic_write_json(task_folder(service, tab) / (task_id + "-handoff.json"), {
        **{key: row for key, row in value.items() if key != "observation"}, "chatId": _acting_chat() if chat is None else chat,
        "app": _current_app()})
    return value


def resume(service, args, *, owner=False):
    from .browser_retention import task_folder, task_receipt
    from .neyvia_browser import fail
    from .durability import atomic_write_json
    import re
    if not owner:
        fail("owner_required", "Only the owner may resume an owner handoff")
    task_id = args.get("taskId", "")
    if not isinstance(task_id, str) or not re.fullmatch(r"[a-f0-9]{32}", task_id):
        fail("invalid_task", "Use the persisted handoff task id")

    def paused():
        waiting = next((tab for tab in service.state["tabs"] if tab.get("ownerTask", {}).get("taskId") == task_id), {})
        path = task_folder(service, waiting) / (task_id + "-handoff.json")
        if not path.is_file():
            fail("invalid_task", "The persisted handoff does not exist")
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved["resumed"]:
            fail("task_resumed", "This handoff was already resumed; inspect its saved outcome")
        tab = service.tab({"tabId": saved["tabId"]})
        if tab.get("ownerTask", {}).get("taskId") != task_id:
            fail("task_superseded", "This tab has a newer owner handoff; resume its current task")
        return path, saved, tab

    with service.lock:
        tab = paused()[2]
    # Outside the lock: the desktop needs it to read the page, and so does every other tab meanwhile.
    observation = fresh_observation(service, tab["id"], True)
    if _wall(observation):
        return {"ok": True, "status": "needs_owner", "taskId": task_id, "reason": _wall(observation), "ownerHandoff": True, "observation": observation}
    with service.lock:
        path, saved, tab = paused()  # the person may have pressed Resume twice, or closed the tab
        saved["resumed"] = True
        atomic_write_json(path, {key: row for key, row in saved.items() if key != "args"})  # only waiting work needs its inputs
        service.request("tab.grant", {"tabId": tab["id"], "enabled": True}, owner=True)
        tab = service.tab({"tabId": saved["tabId"]})
        if saved.get("reason") in {"sign_in", "owner_review"}:
            # The agent paused itself mid-work and is waiting on this status; it continues on its own.
            tab["ownerTask"]["status"] = "resumed"
            service.save()
            return {"ok": True, "status": "resumed", "taskId": task_id, "tabId": tab["id"], "ownerHandoff": True}
        tab["ownerTask"]["status"] = "resuming"
        service.save()
    # Resume answers the wall, nothing else: what the task does next is the agent's, and its questions go to its chat.
    from .neyvia_agentview import AGENT_CLIENT
    asking = AGENT_CLIENT.set({"chatId": saved["chatId"], "app": saved.get("app", "")} if saved.get("chatId") else None)
    try:
        result = run(service, saved["args"], owner=True, chat=saved.get("chatId"))
    finally:
        AGENT_CLIENT.reset(asking)
    result.update(ownerHandoff=True, resumedFrom=task_id)
    atomic_write_json(path.with_name(task_id + "-resumed.json"), task_receipt(result))
    with service.lock:
        tab["ownerTask"]["status"] = result["status"]
        service.save()
    return result


def _model(service, goal, requirements, observation, documents, stages, uncertain_actions):
    payload = {"goal": goal, "requirements": requirements, "uncertainActions": list(uncertain_actions), "current": {**observation, "documentIndex": len(documents) - 1},
               "finishOnly": bool(stages and stages[-1]["stage"] == "answer-required"),
               "documents": [{**document, "index": index} for index, document in enumerate(documents)],
               "previousStages": stages[-20:], "asOf": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    return _model_request(service, payload)


def _model_request(service, payload):
    from .neyvia_browser import remove_owned_tree
    model = os.environ.get('NEYVIA_BROWSER_TASK_MODEL', 'gpt-6-luna')
    if model == 'claude-haiku-5-5':
        from .browser_model import claude
        return claude(service, payload)
    if model != 'gpt-6-luna':
        raise ValueError('Unsupported explicit browser planner; no provider substitution')
    from .chat_sharing import last_look
    held = last_look(service.root, 'openai')
    if held:
        raise ValueError(held)
    directory = service.directory / "tasks" / uuid.uuid4().hex
    directory.mkdir(parents=True)
    worker = Path(__file__).resolve().parents[2] / "scripts" / "browser_luna.cjs"
    node = shutil.which("node")
    if not node or not worker.is_file():
        raise ValueError("Installed Node/Codex planner is unavailable; no model substitution")
    try:
        result = subprocess.run([node, str(worker), str(directory)], input=json.dumps(payload),
            capture_output=True, text=True, encoding="utf-8", timeout=135,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    finally:
        remove_owned_tree(directory)  # the planner's own files quote the page and what to fill in; its answer came back
    if result.returncode:
        raise ValueError("Luna planner failed: " + result.stderr[-1000:])
    return json.loads(result.stdout)


def run(service, args, *, owner=False, chat=None):
    from .neyvia_browser import fail
    from .browser_drive import begin, step as drive_step, publish
    from .browser_retention import task_folder, task_receipt, trim_tasks
    goal, requirements = args.get("goal"), args.get("requirements")
    if not isinstance(goal, str) or not goal.strip() or len(goal) > 12000 or not isinstance(requirements, list) or not 1 <= len(requirements) <= 24 or any(not isinstance(v, str) or not v.strip() or len(v) > 2000 for v in requirements):
        fail("invalid_goal", "Supply bounded goal text and independent all-clause requirements")
    tab_id = args["tabId"]
    with service.lock:
        if not service.agent_control(service.tab(args), ask=not owner, owner=owner):
            fail("tab_not_granted", "Owner tab grant is required for browser tasks")
    checks = args.get("checks", [])
    if not isinstance(checks, list) or len(checks) > 12:
        fail("invalid_goal", "Supply bounded explicit goal predicates")
    # Validate before any effect. Predicate scope is supplied by the caller;
    # without predicates, only all-clause fresh evidence can finish the task.
    from .browser_verification import validate_expect
    for predicate in checks:
        validate_expect({"expect": predicate})
    began = time.monotonic()
    stages, documents, models = [], [], []
    steps = 0
    uncertain_actions = set()

    def action_key(action, page):
        element = next((e for e in page.get("elements", []) if e["id"] == action.get("element")), {})
        return (page.get("url"), action.get("kind"), action.get("value"), element.get("name"))
    maximum = args.get("maxActions", 8)
    model_maximum = args.get("maxModelCalls", 4)
    if isinstance(maximum, bool) or not isinstance(maximum, int) or not 0 <= maximum <= 24 or isinstance(model_maximum, bool) or not isinstance(model_maximum, int) or not 1 <= model_maximum <= 8:
        fail("invalid_goal", "Task budgets are bounded integers")
    observation = fresh_observation(service, tab_id, owner)
    driver = begin(service, args, chat=chat)
    # The planner writes beside the task files: a private tab's stay in the folder that goes with the tab.
    planner = SimpleNamespace(root=service.root, directory=task_folder(service, service.tab(args)).parent)

    def capture(value):
        nonlocal observation
        observation = value
        documents.append(value)

    capture(observation)

    def result(status, **extra):
        driver.browser_completed = status == 'done'
        value = {"ok": status in {"done", "model_required", "paused"}, "status": status, "goal": goal, "tabId": tab_id,
                 "stages": stages, "modelCalls": len(models), "modelReceipts": models,
                 "steps": steps, "drive": driver.summary(), "observation": observation,
                 "durationMs": round((time.monotonic() - began) * 1000, 2), **extra}
        from .durability import atomic_write_json
        if status == "needs_owner" and _wall(observation):
            paused = handoff(service, args, owner=owner, chat=driver.chat)
            value.update(taskId=paused["taskId"], ownerHandoff=True, prompt=paused["prompt"], paneStatus=paused["paneStatus"], paneId=paused["paneId"], paneEventId=paused["paneEventId"])
        if not driver.private:
            atomic_write_json(service.directory / "tasks" / (uuid.uuid4().hex + "-task.json"), task_receipt(value))
            trim_tasks(service)
        return value

    if _wall(observation):
        # Ordinary engine retry belongs to the explicitly private-desktop host;
        # this service never creates a visible window or solves a challenge.
        wall = _wall(observation)
        return result("needs_owner", reason=wall)
    if args.get("script"):
        try:
            name = args["script"]
            import re
            if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", name):
                fail("invalid_script", "Use an existing bounded compiled procedure name")
            script_path = service.directory / "compiled" / (name + ".json")
            if script_path.is_file() and len(json.loads(script_path.read_text(encoding="utf-8")).get("steps", [])) > maximum:
                return result("frontier", reason="Compiled procedure exceeds the caller's action budget; zero dispatches")
            # Saved steps are the agent's, also after the person resumed the task: what sends, pays or deletes still asks.
            compiled = service.request("script.run", {"tabId": tab_id, "name": args["script"], "inputs": args.get("inputs", {})}, owner=False)
            capture(compiled["observation"])
            steps += len(compiled.get("receipts", []))
            stages.append({"stage": "compiled", "verification": compiled.get("verification"), "modelCalls": 0,
                           **({"reason": compiled["error"]["message"]} if compiled.get("error") else {})})
            if any(receipt.get("verification", {}).get("verified") is not True and receipt.get("actionId") for receipt in compiled.get("receipts", [])):
                capture(fresh_observation(service, tab_id, owner))
                stages.append({"stage": "read-only-recovery", "status": "observed", "actionReplays": 0, "effectVerified": False})
        except ValueError as error:
            stages.append({"stage": "compiled", "status": "frontier", "reason": str(error), "replaySafe": False})
            if getattr(error, "code", None) not in {"script_missing", "script_scope", "script_quarantined", "invalid_script", "stale_projection", "invalid_target", "effect_unconfirmed", "fresh_observation_unavailable"}:
                return result("frontier", reason=str(error), replaySafe=False)
            capture(fresh_observation(service, tab_id, owner))
    verification = check_predicates(observation, checks)
    if verification["verified"]:
        return result("done", verification=verification)
    while True:
        if _wall(observation):
            return result("needs_owner", reason=_wall(observation))
        if not service.tab(args)['agentGranted']:
            return result('paused', reason='Owner took over; no further dispatches')
        verification = check_predicates(observation, checks)
        if verification['verified']:
            return result('done', verification=verification)
        if steps < maximum:
            driven = drive_step(service, tab_id, driver, observation, owner=owner)
            stages.append({'stage': 'laya', 'status': driven['route'], 'reason': driven.get('reason'),
                           'step': driven.get('row'), 'decision': driven.get('decision')})
            if driven.get('row', {}).get('dispatched'):
                steps += 1
                capture(driven.get('effect', {}).get('observation') or fresh_observation(service, tab_id, owner))
                if driven['ok']:
                    continue
                return result('model_required', reason='LAYA postcheck failed; inspect once, no replay', replaySafe=False)
        if args.get('allowModel') is not True:
            publish(service, tab_id, driver)
            return result('model_required', reason='LAYA escalated; agent may choose the next step')
        if len(models) >= model_maximum:
            return result('frontier', reason='Bounded model-call budget exhausted')
        try:
            planned = _model(planner, goal, requirements, observation, documents, stages, uncertain_actions)
        except (ValueError, subprocess.TimeoutExpired) as error:
            return result("frontier", reason=str(error))
        models.append(planned["receipt"])
        decision = planned["decision"]
        stages.append({"stage": "agent", "model": planned['receipt'].get('model'), "status": decision["status"], "reason": decision["reason"]})
        if decision["status"] == "done":
            clauses = decision.get("clauses", [])
            verified = bool(decision.get("answer", "").strip())
            for requirement in requirements:
                rows = [c for c in clauses if c.get("requirement") == requirement]
                if len(rows) != 1 or not rows[0].get("met"):
                    verified = False
                    continue
                clause = rows[0]
                document_index = clause.get("document")
                if isinstance(document_index, bool) or not isinstance(document_index, int) or not 0 <= document_index < len(documents):
                    verified = False
                    continue
                document = documents[document_index]
                content = _normalized(" ".join([document.get("url", ""), document.get("title", ""), document.get("text", ""), json.dumps(document.get("tables", [])), json.dumps([e.get("name", "") for e in document.get("elements", []) if e.get("role") == "image"], ensure_ascii=False)]))
                quotes = [v for v in [clause.get("quote", ""), *clause.get("quotes", [])] if _normalized(v)]
                if not quotes or any(_normalized(v) not in content for v in quotes):
                    verified = False
            predicates_passed = False
            if checks:
                predicates_passed = check_predicates(observation, checks)["verified"]
                verified = verified and predicates_passed
            verification = {"verified": verified, "clauses": clauses}
            stages.append({"stage": "goal", "verification": verification,
                "reason": None if verified else "Quote, exact document index, or predicate failed; correct against supplied indexed fresh documents"})
            if verified and predicates_passed:
                # The goal predicates are deterministic and passed on the live page, and every requirement quote
                # is present in the observed documents: a second model call would only repeat the check.
                stages.append({"stage": "completion-judge", "verdict": True, "skipped": "deterministic-checks-passed", "modelCalls": 0})
                return result("done", answer=decision["answer"], verification=verification)
            if verified:
                if len(models) >= model_maximum:
                    return result("frontier", reason="Completion judge requires remaining model-call budget")
                try:
                    judged = _model_request(planner, {"mode": "judge", "goal": goal, "requirements": requirements,
                        "answer": decision["answer"], "documents": documents, "previousStages": stages[-10:]})
                except (ValueError, subprocess.TimeoutExpired) as error:
                    return result("frontier", reason=str(error))
                models.append(judged["receipt"])
                verdict = judged["decision"]
                stages.append({"stage": "completion-judge", **verdict})
                if verdict["verdict"]:
                    return result("done", answer=decision["answer"], verification=verification)
                if verdict["reached_captcha"]:
                    return result("needs_owner", reason=verdict["failure_reason"])
            continue
        action = decision["action"]
        if decision["status"] == "act" and action["kind"] == "none":
            stages.append({"stage": "answer-required", "reason": "No action was selected or dispatched. Return the complete requested answer with status done if all cited facts satisfy the goal; otherwise return frontier. The completion judge still checks every requirement."})
            continue
        if decision["status"] != "act" or steps >= maximum:
            return result("needs_owner" if decision["status"] == "needs_owner" and _wall(observation) else "frontier", reason=decision["reason"])
        element = next((e for e in observation["elements"] if e["id"] == action["element"] and not e.get("secret") and e.get("enabled", True)), None)
        if action["kind"] == "observe":
            capture(fresh_observation(service, tab_id, owner))
            continue
        if action["kind"] == "native":
            return result("native_retry_required", reason="Insufficient JavaScript result rendering")
        if not element or action["kind"] not in {"click", "fill", "select", "submit", "follow"}:
            return result("frontier", reason="Planner target is not observed and enabled")
        key = action_key(action, observation)
        if key in uncertain_actions:
            stages.append({"stage": "plan-rejected", "reason": "Unconfirmed effect cannot be replayed", "dispatched": False})
            capture(fresh_observation(service, tab_id, owner))
            continue
        try:
            from .browser_drive import ACTIVE, watch_model
            before_action = observation
            action_started = time.perf_counter()
            acting = ACTIVE.set({'decidedBy': 'agent', 'driver': driver})
            try:
                effect = _dispatch_model_action(service, tab_id, action, element, observation, owner)
            finally:
                ACTIVE.reset(acting)
            watch_model(service, tab_id, driver, before_action, action, element, effect,
                        planned['receipt'], (time.perf_counter() - action_started) * 1000)
            steps += 1
            verified_effect = effect.get('verification', {}).get('verified') is True
            if action['kind'] != 'follow' and not verified_effect:
                uncertain_actions.add(key)
                capture(fresh_observation(service, tab_id, owner))
                stages.append({'stage': 'read-only-recovery', 'actionReplays': 0, 'effectVerified': False})
                continue
            capture(effect.get('observation') or fresh_observation(service, tab_id, owner))
            stages.append({'stage': 'action', 'action': action, 'verification': effect.get('verification'), 'steps': steps})
        except ValueError as error:
            return result('frontier', reason=str(error), replaySafe=False)


def _dispatch_model_action(service, tab_id, action, element, observation, owner):
    """Resolve again and dispatch once through the existing semantic batch."""
    from .neyvia_browser import fail
    if action['kind'] == 'follow' and element.get('href'):
        return service.request('tab.navigate', {'tabId': tab_id, 'url': element['href']}, owner=False)
    from .browser_site_manuals import target_for
    fresh = fresh_observation(service, tab_id, owner)
    if fresh['url'] != observation['url']:
        fail('stale_projection', 'Navigation changed during planning; replan before dispatch')
    target = target_for(element)
    return service.request('action.batch', {'tabId': tab_id, 'revision': fresh['revision'],
        'steps': [{'target': target, 'action': action['kind'], 'value': action['value']}]}, owner=False)

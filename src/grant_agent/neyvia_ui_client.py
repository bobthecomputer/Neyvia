"""Loopback bridge for native agent workers; no provider credentials are copied."""
from __future__ import annotations

import http.cookiejar
import ipaddress
import json
import os
import threading
import urllib.error
import urllib.request
from urllib.parse import urlparse

# Release QA M7: every tool call signed in again with a fresh cookie jar, and each sign-in added a row to the
# account screen (hundreds of "Python-urllib" rows). One jar per backend lives for the worker process: it signs in
# once, and again only when the sign-in gate refuses the session (the service restarted, or the session ended).
_JARS: dict[str, http.cookiejar.CookieJar] = {}
_JARS_LOCK = threading.Lock()


def _signed_in_opener(base: str, *, fresh: bool = False):
    with _JARS_LOCK:
        jar = _JARS.setdefault(base, http.cookiejar.CookieJar())
        if fresh:
            jar.clear()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(jar))
        if not len(jar):
            opener.open(urllib.request.Request(base + "/api/auth/local-session", data=b"{}",
                                              headers={"Content-Type": "application/json"}), timeout=30).close()
    return opener


def _refused_at_sign_in(exc: urllib.error.HTTPError) -> bool:
    """The 401 is the service's sign-in gate (neyvia_ui_api.serve: {"ok": false, "loginRequired": true})."""
    try:
        body = json.loads(exc.read() or b"{}")
    except (OSError, ValueError):
        return False
    return isinstance(body, dict) and body.get("loginRequired") is True


_COMMANDS = ("terminal.exec", "python.kernel")


def _access_refusal(body, tool):
    """The reason of this service's pre-dispatch refusal for this exact action, or "" for anything else."""
    reasons = {"access_not_granted", "never_for_agents", "no_such_tool"}
    if tool in _COMMANDS:
        reasons.add("read_only_command")
    elif tool in ("workspace.write", "workspace.edit", "workspace.patch"):
        reasons.add("read_only_workspace")
    if (isinstance(tool, str) and tool and isinstance(body, dict) and body.get("ok") is False
            and body.get("code") == "agent_binding_refused" and body.get("reason") in reasons
            and body.get("toolId") in (tool, "neyvia." + tool)):
        return body["reason"]
    return ""


class Refused(urllib.error.HTTPError):
    """The service's own words for why it did not do a call. A bare "HTTP Error 400: Bad Request" told the agent nothing."""

    def __str__(self):
        return self.msg


def _in_its_words(exc):
    """The same refusal with what the service said, or the error itself when there were no words in it."""
    try:
        said = json.loads(exc.read(65536) or b"{}")
    except (OSError, ValueError):
        return exc
    words = said.get("error") if isinstance(said, dict) else ""
    return Refused(exc.url, exc.code, words.strip(), exc.headers, None) if isinstance(words, str) and words.strip() else exc


def _answered(exc):
    """What the service said beside a 403 or a 500 to an agent's call, or {} when the answer is not of that kind."""
    try:
        body = json.loads(exc.read(65536))
    except (OSError, ValueError):
        return {}
    known = {403: "agent_binding_refused", 500: "tool_failed"}
    said = (isinstance(body, dict) and body.get("ok") is False and body.get("code") == known.get(exc.code)
            and isinstance(body.get("error"), str) and body["error"].strip())
    return body if said else {}


def call_tool(name: str, args: dict, *, preflight=False, expected_root=None, project=None) -> dict:
    base = (os.environ.get("NEYVIA_UI_BACKEND_URL") or "").rstrip("/")
    if not base:
        raise ValueError("This tool works through the open Neyvia, and this chat's tools were not told where it is. Nothing was done.")
    parsed = urlparse(base)
    try:
        loopback = parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname or "").is_loopback
    except ValueError:
        loopback = False
    if parsed.scheme != "http" or not loopback:
        raise ValueError("Model UI bridge must use a loopback backend")
    # The chat this worker serves, as forward_command sends it: a label the service uses to
    # follow Paul's words for this chat (browser_site_policy), never extra authority.
    from .native_spawn_contracts import SPAWN_PARENT
    chat_id = str(SPAWN_PARENT.get() or os.environ.get("NEYVIA_CHAT_ID") or "")
    if chat_id.startswith(("http-owner:", "claude-")):
        chat_id = os.environ.get("NEYVIA_CHAT_ID", "")
    agent = ({"_agent": {"chatId": chat_id, "app": os.environ.get("NEYVIA_APP", "neyvia"),
                         "title": os.environ.get("NEYVIA_CHAT_TITLE", "")}} if chat_id else {})
    # A CL host in this worker dispatching this exact action: the owner service runs it under that binding
    # instead of answering the goal-required recovery a second time (neyvia_cl.call_owner).
    from .cl.integration import BOUND_DISPATCH
    bound = BOUND_DISPATCH.get()
    dispatch = ({"_dispatch": {"host": "cl", "actionId": str(bound.get("actionId") or "")}}
                if isinstance(bound, dict) and bound.get("tool") == "neyvia." + name and bound.get("actionId") else {})
    payload = {"tool": "neyvia." + name, "arguments": args, **agent, **dispatch,
               **({"project": project} if project else {}),
               **({"_expectedStateRoot": str(expected_root)} if expected_root is not None else {})}
    timeout = min(1800, max(0, float(args.get("timeoutSeconds", 1800)))) + 30 if name == "attention.wait" else 240 if name == "perception.observe" and args.get("layer") in {"image", "video"} else 90
    # A credential is supplied only by trusted host context, never derived
    # from the caller's chat id, tool arguments, or dispatch labels.
    from .agent_call_binding import current_credential
    credential = current_credential()
    headers = {"Content-Type": "application/json"}
    # A model's own call that takes long is answered "still running" before this client gives up. Without it a
    # slow command raised "timed out" here and ended the whole reply (23 Dec), while the command went on.
    patient = bool(credential) and not preflight and name in {"native.call", "cl", "program.run"}
    if patient:
        payload["answerWithin"] = timeout - 15
    if credential:
        headers["X-Neyvia-Agent-Binding"] = credential
    body = json.dumps(payload).encode()
    request = lambda: urllib.request.Request(base + ("/api/ui/tools/preflight" if preflight else "/api/ui/tools/call"), data=body,
                                             headers=headers)
    for fresh in (False, True):
        try:
            with _signed_in_opener(base, fresh=fresh).open(request(), timeout=timeout) as response:
                receipt = json.load(response)["data"]
            break
        except TimeoutError:
            if not patient:
                raise
            what = str(args.get("toolId") or name)
            return {"ok": False, "status": "no_answer", "toolId": what, "executionStatus": "unknown",
                    "message": f"Neyvia gave no answer for {what} in {timeout:.0f} s. It may still be running or may have "
                               "finished. Check what it was meant to change before you send it again."}
        except urllib.error.HTTPError as exc:
            # Only sign-in can be retried. A tool that already acted must never run twice.
            if not fresh and exc.code == 401 and _refused_at_sign_in(exc):
                continue
            if not patient:
                raise _in_its_words(exc) from None
            said = _answered(exc) if exc.code in {403, 500} else {}  # the calls a model makes itself
            refused = _access_refusal(said, args.get("toolId")) if exc.code == 403 and name == "native.call" else ""
            if refused == "never_for_agents":
                return {"ok": False, "status": "refused", "toolId": args["toolId"], "executionStatus": "not_started", "reason": refused,
                        "message": f"The action did not run: agents cannot run {args['toolId']} at any access level, so a change of "
                                   "this chat's access does not help. Do not retry it. Tell the person what is left to do, and that "
                                   "they can do it themselves in Neyvia"
                                   + (" with the Commit button beside this chat's changes" if args["toolId"] == "workspace.git.commit" else "")
                                   + ". Never claim it ran."}
            if refused == "no_such_tool":
                return {"ok": False, "status": "unknown_tool", "toolId": args["toolId"], "executionStatus": "not_started",
                        "reason": refused, "error": said["error"]}
            if said and not refused:
                # Neyvia's own words, whatever they are: a bare "403 Forbidden" reads as if a website had refused.
                return {"ok": False, "status": "refused" if exc.code == 403 else "failed", "toolId": args.get("toolId") or "neyvia." + name,
                        "executionStatus": "unknown", "error": said["error"]}
            if refused:
                if refused == "access_not_granted":
                    what = "The command" if args["toolId"] in _COMMANDS else "The action"
                    return {"ok": False, "status": "approval_required", "toolId": args["toolId"],
                            "approvalRequested": False, "executionStatus": "not_started",
                            "reason": "access_not_granted",
                            "message": f"{what} did not run: this chat's access does not cover {args['toolId']}. "
                                       "No website or server refused anything. Do not retry it in this run. "
                                       "Finish what you can with your other tools, then tell the person what is left and that "
                                       "they can choose Full access for this chat: click the model name by the "
                                       "message box, then What it may do. Never claim it ran."}
                if args["toolId"] in _COMMANDS:
                    return {"ok": False, "status": "approval_required", "toolId": args["toolId"],
                            "approvalRequested": False, "executionStatus": "not_started",
                            "reason": "read_only_command",
                            "message": "Read-only chat. The command did not run. Do not retry it. "
                                       "If you can answer from the request, answer directly. "
                                       "If the task requires execution, explain the limit. Never claim it ran."}
                return {"ok": False, "status": "approval_required", "toolId": args["toolId"],
                        "approvalRequested": False, "executionStatus": "not_started",
                        "reason": "read_only_workspace",
                        "message": "This chat is read-only. This action made no change to the file. "
                                   "Tell the person it was not saved and provide the requested content in chat. "
                                   "Do not retry a file change in this run."}
            raise
    if preflight:
        return receipt
    if patient and receipt.get("call") and receipt.get("status") in {"running", "queued"}:
        return receipt  # not finished: it names the call and how to ask for its answer
    if name in {"cl", "cl.describe", "cl.completion", "program.run"} or name.startswith("memory."):
        return receipt  # Interpreter envelopes already carry their actual result, and memory answers with the result itself.
    return receipt.get("result") if receipt.get("ok") else {
        "ok": False, "status": receipt.get("status", "failed"), "error": receipt.get("error"),
        **(receipt.get("result") or {}),
    }

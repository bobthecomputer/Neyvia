"""Reply buttons carry an exact question identity, never an approval or a tool action."""
from __future__ import annotations


def question_reply(session_id, pending, run_id=""):
    questions = pending.get("questions") or []
    if pending.get("kind") != "question" or len(questions) != 1 or not pending.get("requestId"):
        return None
    question = questions[0]
    if question.get("isSecret") or not question.get("id"):
        return None
    choices = []
    for option in question.get("options") or []:
        label = option.get("label", option.get("value")) if isinstance(option, dict) else option
        if isinstance(label, str) and label.strip() and len(label) <= 200:
            choices.append(label)
    return {"sessionId": session_id, "runId": run_id or "", "requestId": pending["requestId"],
            "questionId": question["id"], "choices": choices[:3]}


def reply_actions(reply):
    return [{"action": f"question-choice-{i}", "title": choice} for i, choice in enumerate((reply or {}).get("choices") or [])]

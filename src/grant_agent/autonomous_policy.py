"""Availability and admission for the two modes of the shared task engine."""
from datetime import datetime, timedelta


def prepare(args):
    mode = args.get("mode", "autonomous")
    if mode not in {"autonomous", "night"}:
        raise ValueError("mode must be autonomous or night")
    result = {"mode": mode}
    if mode == "night":
        current = datetime.now().astimezone()
        due = current.replace(hour=23, minute=0, second=0, microsecond=0)
        if current.hour < 7:
            due -= timedelta(days=1)
        result["notBefore"] = due.isoformat()
    return result


def prompt(task, text=None, notes=()):
    """The task's own words first, then what Neyvia adds (the rules, ``notes``) in a packet the chat does not show."""
    from .turn_brief import host_note
    text = task["prompt"] if text is None else text
    policy = {
        "autonomous": "Work on its own, now. The owner is available. Ask the owner when a decision or missing information blocks correct work, using neyvia.ask_user so it appears in Needs you. Normal notifications apply. Continue independent authorized work while waiting. Do not guess an answer or treat silence as approval.",
        "night": "Night Shift, overnight. The owner is asleep and cannot help until morning. Do not ask for an immediate answer or wait for interactive help. Continue independent authorized work; hold blocked work with a clear question for the morning report. Never treat the owner's unavailability as permission, guess an answer, or broaden authority.",
    }.get(task.get("mode"))
    # No mode means an existing task: preserve its original instructions.
    if policy:
        policy += " When what was asked is done and checked, call neyvia.next.step and follow its move until it says stop."
    note = host_note(policy or "", *notes)
    return text + "\n\n" + note if note else text


def wait_reason(service, task):
    due = task.get("notBefore")
    if task.get("mode") != "night" or not due:
        return None
    due = datetime.fromisoformat(due)
    current = datetime.now().astimezone()
    if due <= current and 7 <= current.hour < 23:
        due = current.replace(hour=23, minute=0, second=0, microsecond=0)
    if due > current:
        service.resources.wake_at(due, "scheduled:" + task["id"])
        return "Starts by itself at " + due.astimezone().strftime("%H:%M on %d %b") + "."
    return None

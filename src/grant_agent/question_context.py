"""Every question to Paul carries its context, so he can decide without reading the chat.

Paul asked (3 Dec): whenever an agent asks something, recap everything connected to it. One shape serves every
route (neyvia-ui cards, report-cards, neyvia.waiting.check, the Claude Code and Codex mods):

    context{why, options:[{label, effect}], recommended:{choice, why}, affects:[text], unknown:[text]}

why          what was done and why the question came up
options      at least two real choices, each with what it changes
recommended  the default Paul can take in one tap, and why
affects      what the answer touches: files, chats, the live install, money, time
unknown      what nobody has checked yet ([] says plainly that nothing is untested)

``missing`` names the parts a question lacks; ``check_card`` fails a card that asks without a complete context node.
Pure and model-free, so contracts and every route can run it.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

FIELDS = ("why", "options", "recommended", "affects", "unknown")
LABELS = {"why": "why it came up", "options": "at least two options, each with what it changes",
          "recommended": "the recommended option and why", "affects": "what the answer affects",
          "unknown": "what is unknown or untested ([] when nothing is)"}
ASKING_INPUTS = {"slider", "input", "select", "choice", "chips", "toggle"}
SHAPE = ("context{why, options:[{label,effect}], recommended:{choice,why}, affects:[text], unknown:[text]}")


def _text(value: Any, limit: int = 600) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, (str, int, float)) else ""


def _texts(value: Any, limit: int = 8) -> list[str]:
    items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    return [text for text in (_text(item, 300) for item in items[:limit]) if text]


def normalize(raw: Any) -> dict[str, Any] | None:
    """The context in its one shape, or None when nothing usable was given. Accepts the node itself or {context:{...}}."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    if isinstance(raw.get("context"), dict):
        raw = raw["context"]
    options = []
    for item in raw.get("options") if isinstance(raw.get("options"), list) else []:
        if isinstance(item, dict):
            label = _text(item.get("label") or item.get("choice") or item.get("value"), 120)
            effect = _text(item.get("effect") or item.get("consequence") or item.get("description"), 300)
        else:
            label, effect = _text(item, 120), ""
        if label:
            options.append({"label": label, "effect": effect})
    recommended = raw.get("recommended")
    if isinstance(recommended, str):
        recommended = {"choice": recommended, "why": ""}
    recommended = recommended if isinstance(recommended, dict) else {}
    value = {"why": _text(raw.get("why")), "options": options[:6],
             "recommended": {"choice": _text(recommended.get("choice") or recommended.get("label"), 120),
                             "why": _text(recommended.get("why"), 300)},
             "affects": _texts(raw.get("affects")),
             "unknown": _texts(raw.get("unknown")) if "unknown" in raw else None}
    if not any([value["why"], options, value["recommended"]["choice"], value["affects"], value["unknown"]]):
        return None
    return value


def missing(raw: Any) -> list[str]:
    """The parts a question's context still lacks, in plain words; [] when it is complete."""
    value = normalize(raw)  # idempotent: a node that is already in shape reads back unchanged
    if value is None:
        return [LABELS[name] for name in FIELDS]
    gaps = []
    if not value["why"]:
        gaps.append(LABELS["why"])
    if len(value["options"]) < 2 or not all(item["effect"] for item in value["options"]):
        gaps.append(LABELS["options"])
    choice = value["recommended"]["choice"]
    if not choice or not value["recommended"]["why"] or (
            value["options"] and choice.casefold() not in {item["label"].casefold() for item in value["options"]}):
        gaps.append(LABELS["recommended"])
    if not value["affects"]:
        gaps.append(LABELS["affects"])
    if value["unknown"] is None:
        gaps.append(LABELS["unknown"])
    return gaps


def node(raw: Any) -> dict[str, Any]:
    """The neyvia-ui ``context`` node for a complete context (raises ValueError naming what is missing)."""
    gaps = missing(raw)
    if gaps:
        raise ValueError("A question to the person needs its context first. Missing: " + "; ".join(gaps) + ". Shape: " + SHAPE + ".")
    return {"type": "context", **normalize(raw)}


def _nodes(ui: Any):
    for item in ui if isinstance(ui, list) else []:
        if isinstance(item, dict):
            yield item
            yield from _nodes(item.get("ui"))


def asks(card: dict[str, Any]) -> bool:
    """True when the card waits on Paul: an answer button, a picture pick, or an input it sends."""
    return bool(card.get("send")) or any(
        item.get("send") is True or (item.get("type") == "images" and item.get("bind"))
        or (card.get("send") is not False and item.get("bind") and item.get("type") in ASKING_INPUTS)
        for item in _nodes(card.get("ui")))


def check_card(card: Any) -> dict[str, Any]:
    """ok=False when a card asks Paul something without a complete context node; says exactly what is missing."""
    if isinstance(card, str):
        card = normalize_card_text(card)
    if not isinstance(card, dict):
        return {"ok": False, "asks": None, "missing": ["a readable neyvia-ui card"]}
    if not asks(card):
        return {"ok": True, "asks": False, "missing": []}
    found = next((item for item in _nodes(card.get("ui")) if item.get("type") == "context"), None)
    gaps = missing(found) if found else [LABELS[name] for name in FIELDS]
    return {"ok": not gaps, "asks": True, "missing": gaps,
            **({"fix": "Add a node " + SHAPE + " before the answer buttons."} if gaps else {})}


def normalize_card_text(text: str) -> dict[str, Any] | None:
    import re
    match = re.search(r"```neyvia-ui\s*\n([\s\S]*?)\n```", text)
    try:
        value = json.loads(match[1] if match else text)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def buttons(raw: Any) -> list[dict[str, Any]]:
    """One answer button per option, the recommended one first, marked and primary: one tap takes the default."""
    context = normalize(raw) or {"options": [], "recommended": {"choice": ""}}
    choice = context["recommended"]["choice"].casefold()
    options = sorted(context["options"], key=lambda item: item["label"].casefold() != choice)
    return [{"type": "button", "label": item["label"] + (" (recommended)" if item["label"].casefold() == choice else ""),
             "set": {"pick": item["label"]}, "send": True, "tone": "primary" if item["label"].casefold() == choice else "outline"}
            for item in options]


def question_card(question: str, raw: Any, *, card_id: str = "", title: str = "Your call") -> dict[str, Any]:
    """A ready card: the question, its context and one button per option with the recommended one first."""
    context = node(raw)
    return {"title": title, "report": "pause", "id": card_id or uuid.uuid4().hex, "dismissible": True, "state": {},
            "ui": [{"type": "text", "text": _text(question, 400), "tone": "strong"}, context, {"type": "row", "ui": buttons(context)}]}


def self_check() -> dict[str, Any]:
    """Executable contracts (kind broken), no model call."""
    full = {"why": "The overview redesign is merged; Apply would put it on the live install.",
            "options": [{"label": "Apply now", "effect": "Live Neyvia restarts for about a minute; chats reconnect."},
                        {"label": "After the reboot", "effect": "Nothing changes until you restart the PC."}],
            "recommended": {"choice": "After the reboot", "why": "You chose to hold Apply until the reboot."},
            "affects": ["live Neyvia on 47881"], "unknown": ["The phone layout was checked only on the scratch copy."]}
    checks = {
        "complete_context_passes": missing(full) == [],
        "empty_context_names_every_part": len(missing(None)) == len(FIELDS),
        "options_need_effects": LABELS["options"] in missing({**full, "options": [{"label": "A"}, {"label": "B"}]}),
        "recommended_must_be_an_option": LABELS["recommended"] in missing({**full, "recommended": {"choice": "Something else", "why": "x"}}),
        "unknown_may_be_empty_but_present": missing({**full, "unknown": []}) == [] and LABELS["unknown"] in missing(
            {key: value for key, value in full.items() if key != "unknown"}),
        "text_context_is_read": missing(json.dumps(full)) == [],
    }
    asking = {"title": "Pick", "ui": [{"type": "button", "label": "Go", "set": {"pick": "go"}, "send": True}]}
    checks["asking_card_without_context_fails"] = check_card(asking)["ok"] is False
    checks["asking_card_with_context_passes"] = check_card({**asking, "ui": [{"type": "context", **full}, *asking["ui"]]})["ok"] is True
    checks["report_card_does_not_need_context"] = check_card({"title": "Numbers", "ui": [{"type": "stat", "label": "x", "value": 1}]})["ok"] is True
    card = question_card("Apply the overview now?", full, card_id="q1")
    checks["ready_card_puts_recommended_first"] = (card["ui"][2]["ui"][0]["set"]["pick"] == "After the reboot"
                                                   and check_card(card)["ok"])
    try:
        node({"why": "x"})
        checks["incomplete_node_refused"] = False
    except ValueError as error:
        checks["incomplete_node_refused"] = "Missing:" in str(error)
    return {"passed": all(checks.values()), "checks": {key: {"kind": "broken", "passed": value} for key, value in checks.items()},
            "modelCalls": 0}


if __name__ == "__main__":
    result = self_check()
    print(json.dumps(result, ensure_ascii=False, indent=1))
    raise SystemExit(0 if result["passed"] else 1)

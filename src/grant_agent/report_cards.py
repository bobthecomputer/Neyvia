"""Chat report builders, durable display receipts and one-click answer accounting.

Display receipts share connected_chats.sqlite3 with the chat's run records. They
never replace the user's actual message: the normal composer delivers that to
the selected agent. No model calls, platform dependencies or repository writes.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

from .state_recovery import once_more

COMMAND = "connected_session_report_cards_command"
KINDS = ("brief", "first-look", "comparison", "pause", "scoreboard", "recap")
ASKING = ("brief", "first-look", "comparison", "pause")  # cards with answer buttons: they carry a context node
_FENCE = re.compile(r"```json\s*\n([\s\S]*?)\n```", re.I)
_CARDS = re.compile(r"```neyvia-ui\s*\n([\s\S]*?)\n```", re.I)
REPO = Path(__file__).resolve().parents[2]


def parse_reply(message_text: str) -> dict | None:
    """Read a card answer; accept the original {neyviaUi,state} replies too.

    Plain text is deliberately left alone. JSON embedded in other prose is
    accepted only inside a json fence and with the full card-answer signature.
    """
    for match in _FENCE.finditer(str(message_text or "")):
        try:
            value = json.loads(match[1])
        except (ValueError, TypeError):
            continue
        if not isinstance(value, dict) or not isinstance(value.get("state"), dict):
            continue
        if "neyviaUi" not in value or value["neyviaUi"] is not None and not isinstance(value["neyviaUi"], str):
            continue
        if not any(key in value for key in ("report", "id", "pick")):
            return value  # Existing calculators and setting cards.
        if (value.get("report") in KINDS and isinstance(value.get("id"), str) and value["id"].strip()
                and isinstance(value.get("pick"), dict) and "choice" in value["pick"]):
            return value
    return None


def _chapter(name: str) -> dict:
    # Compiled from authored CL, without loading a registry or any private state.
    document = json.loads((REPO / "manuals/outputs.manual.json").read_text(encoding="utf-8"))
    return document["chapters"][name]


def prompt() -> str:
    """The same short CL instructions for full, slim, headless and mod routes."""
    return "\n".join(_chapter("card-start")["guidance"])


def guide() -> str:
    from .neyvia_manuals import render
    document = json.loads((REPO / "manuals/outputs.manual.json").read_text(encoding="utf-8"))
    return render(document["chapters"]["report-cards"], document["schemas"], layer="outputs", source_version="1.1")


def _card(kind: str, title: str, line: str, ui: list, data: dict, send=False) -> dict:
    head = [{"type": "text", "text": line, **({"tone": "strong"} if kind == "pause" else {})}]
    if kind in ASKING:
        # Paul decides from the card alone (3 Dec): why it came up, options with effects, the recommended one, what it
        # touches, what is untested. node() raises, naming the missing parts, when the caller gave no full context.
        from .question_context import node
        head.append(node(data.get("context")))
    return {"title": title, "report": kind, "id": str(data.get("id") or uuid.uuid4().hex),
            "dismissible": True, "state": {}, "ui": [*head, *ui], "send": send}


def _buttons(choices: list[tuple[str, str]]) -> list:
    return [{"type": "button", "label": label, "set": {"pick": value}, "send": True} for value, label in choices]


def brief(data: dict) -> dict:
    ui = [{"type": "text", "text": str(data.get("outcome") or "Work in progress"), "tone": "strong"}]
    ui += [{"type": "text", "text": str(item.get("text", "") if isinstance(item, dict) else item)}
           for item in data.get("done", [])[:4]]
    if data.get("keep"):
        ui.append({"type": "text", "text": "Keep: " + "; ".join(map(str, data["keep"][:3]))})
    ui += _buttons([("accept", "Looks right"), ("change", "Change the brief")])
    return _card("brief", "The brief", "What I’m making. Tap to agree or ask for a change; work can continue.", ui, data)


def first_look(data: dict) -> dict:
    items = data.get("items", data.get("drafts", []))[:3]
    if items and all(isinstance(item, dict) and item.get("src") for item in items):
        ui = [{"type": "images", "items": items, "bind": "pick"}]
    else:
        ui = [{"type": "text", "text": str(item.get("label") or item.get("title") or item.get("text") or "Draft")}
              for item in items if isinstance(item, dict)]
        ui += _buttons([(str(item.get("value", item.get("id", item.get("label", at)))), str(item.get("label") or item.get("title") or f"Draft {at + 1}"))
                        for at, item in enumerate(items) if isinstance(item, dict)])
    return _card("first-look", "First look", "Rough directions. Tap a picture or a named direction to choose it.", ui, data)


def comparison(data: dict) -> dict:
    ui = [{"type": "compare", "before": data.get("before", {}), "after": data.get("after", {}),
           "changes": data.get("changes", [])[:5]}]
    ui += _buttons([("before", "Keep the earlier one"), ("after", "Use the new one")])
    return _card("comparison", "What changed", "Compare the two versions. Tap to keep the earlier one or use the new one.", ui, data)


def pause(data: dict) -> dict:
    from .question_context import buttons, normalize
    context = normalize(data.get("context")) or {}
    ui = []
    if data.get("keepList"):
        ui.append({"type": "text", "text": "Keep: " + "; ".join(map(str, data["keepList"][:3]))})
    # The context's own options are the answers (recommended first); the old four steps only when it names none.
    ui += [{"type": "row", "ui": buttons(context)}] if context.get("options") else _buttons(
        [("keep_going", "Keep going"), ("change_direction", "Change direction"), ("polish_only", "Polish only"), ("stop", "Stop")])
    line = str(data.get("question") or data.get("why") or data.get("improve") or "Choose the next step.")
    return _card("pause", "Next step", line, ui, data)


def scoreboard(data: dict) -> dict:
    rows = [[str(row.get("question") or row.get("name") or row.get("id") or ""),
             "not measured yet" if row.get("value") is None else str(row["value"]),
             str(row.get("direction") or ""), str(row.get("date") or "")]
            for row in data.get("rows", data.get("metrics", []))[:12]]
    return _card("scoreboard", "How it’s going", "The latest measured results. Read the numbers, or remove this card in one click.",
                 [{"type": "table", "columns": ["Measure", "Now", "Change", "Date"], "rows": rows}], data)


RECAP_KINDS = ("changed", "proof", "open", "waiting")


def recap(data: dict) -> dict:
    """Where the work stands, readable in seconds: one lead line, then changed / proof / still open / waiting on you."""
    rows = []
    for kind in RECAP_KINDS:
        said = []
        for item in data.get(kind) or []:
            text = str(item.get("text", "") if isinstance(item, dict) else item).strip()
            detail = str(item.get("detail", "") if isinstance(item, dict) else "").strip()
            if text:
                said.append((text, detail))
        # Nothing drops out without being said: a long line keeps its whole text underneath, and rows past the sixth are
        # gathered under one that says how many.
        if len(said) > 6:
            said = said[:5] + [(f"and {len(said) - 5} more", "\n".join(text for text, _ in said[5:]))]
        for text, detail in said:
            if len(text) > 220:
                text, detail = text[:217].rsplit(" ", 1)[0] + "…", detail or text
            rows.append({"kind": kind, "text": text, **({"detail": detail[:1200]} if detail else {})})
    lead = str(data.get("lead") or "").strip()
    if len(lead) > 200:
        lead = lead[:197].rsplit(" ", 1)[0] + "…"
    if not lead and not rows:
        raise ValueError("A recap needs a lead line or at least one of changed, proof, open, waiting.")
    return {"title": str(data.get("title") or "Where it stands"), "report": "recap", "id": str(data.get("id") or uuid.uuid4().hex),
            "dismissible": True, "state": {}, "ui": [{"type": "recap", "lead": lead, "rows": rows}], "send": False}


BUILDERS = {"brief": brief, "first-look": first_look, "comparison": comparison, "pause": pause, "scoreboard": scoreboard,
            "recap": recap}


def build(kind: str, data: dict) -> dict:
    if kind not in BUILDERS:
        raise ValueError("Choose brief, first-look, comparison, pause, scoreboard or recap.")
    card = BUILDERS[kind](data)
    return {"card": card, "text": "```neyvia-ui\n" + json.dumps(card, ensure_ascii=False) + "\n```"}


def _db_path(root: Path) -> Path:
    return Path(root) / ".agent_control" / "connected_chats.sqlite3"


def _table(db):
    db.execute("CREATE TABLE IF NOT EXISTS report_cards (session_id TEXT NOT NULL, card_id TEXT NOT NULL, "
               "dismissed INTEGER NOT NULL DEFAULT 0, reply TEXT, updated REAL NOT NULL, PRIMARY KEY(session_id,card_id))")


@once_more(lambda root, *_, **__: _db_path(root))
def saved(root: Path, session_id: str, card_id: str) -> dict:
    path = _db_path(root)
    empty = {"id": card_id, "dismissed": False, "reply": None}
    if not path.exists():
        return empty
    with closing(sqlite3.connect(path, timeout=10)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_cards'").fetchone():
            return empty
        row = db.execute("SELECT dismissed,reply FROM report_cards WHERE session_id=? AND card_id=?", (session_id, card_id)).fetchone()
    return {"id": card_id, "dismissed": bool(row[0]), "reply": json.loads(row[1]) if row[1] else None} if row else empty


@once_more(lambda root, *_, **__: _db_path(root))
def save(root: Path, session_id: str, card_id: str, *, dismiss=False, reply=None) -> dict:
    """Monotonic receipts: dismissal and the first accepted answer cannot be undone."""
    if not session_id or not card_id or len(card_id) > 512:
        raise ValueError("A chat and card id are required.")
    path = _db_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        _table(db)
        db.execute("INSERT INTO report_cards(session_id,card_id,dismissed,reply,updated) VALUES(?,?,?,?,?) "
                   "ON CONFLICT(session_id,card_id) DO UPDATE SET dismissed=MAX(report_cards.dismissed,excluded.dismissed), "
                   "reply=COALESCE(report_cards.reply,excluded.reply),updated=excluded.updated",
                   (session_id, card_id, int(dismiss), json.dumps(reply, ensure_ascii=False) if reply else None, time.time()))
    return saved(root, session_id, card_id)


def handle_command(backend, body: dict) -> dict:
    from .connected_sessions.broker import broker_for
    from .connected_sessions.registry import ConnectedError
    session_id, card_id = str(body.get("id") or ""), str(body.get("cardId") or "")
    broker_for(backend.root, backend).require_summary(session_id)
    action = body.get("action", "read")
    if action in {"read", "answer", "dismiss"} and (action != "read" or body.get("seen")):
        try:  # cards that learn (card_sense.py): which kind of card, what happened to it, on which device
            from .card_sense import observe
            observe(backend.root, session_id, card_id, "seen" if action == "read" else action,
                    kind=str(body.get("kind") or ""), device=str(body.get("device") or ""))
        except Exception:  # noqa: BLE001 - learning never breaks a card
            pass
    if action == "read":
        return saved(backend.root, session_id, card_id)
    if action == "dismiss":
        return save(backend.root, session_id, card_id, dismiss=True)
    if action == "answer":
        reply = parse_reply(body.get("text", ""))
        if not reply or reply.get("id", card_id) != card_id:
            raise ConnectedError("invalid_request", "That card answer is incomplete.")
        return save(backend.root, session_id, card_id, reply=reply)
    raise ConnectedError("invalid_request", "Unknown card action.")


def count_records(chats) -> dict:
    """Count actual person messages, never UI clicks or display receipts alone.

    Each unique decision-card id is counted once per chat. A matched structured
    reply is one click; a next free-text person reply answers the latest pending
    card as typed. Dismissals/ignored cards remain unanswered in the denominator.
    """
    needed = clicked = typed = pending = 0
    for chat in chats:
        cards, answers = {}, {}
        for item in chat.get("items", []):
            text = str((item.get("data") or {}).get("text") or item.get("text") or "")
            kind = item.get("kind", item.get("who"))
            if kind in {"assistant", "agent"}:
                for match in _CARDS.finditer(text):
                    try:
                        card = json.loads(match[1])
                    except ValueError:
                        continue
                    if isinstance(card, dict) and card.get("id") and card.get("report") in KINDS and _needs_answer(card):
                        cards[str(card["id"])] = card
            elif kind in {"user", "person"} and item.get("author", (item.get("data") or {}).get("author", "person")) == "person":
                reply = parse_reply(text)
                key = reply.get("id") if reply else None
                if key in cards and key not in answers and reply.get("report") == cards[key]["report"]:
                    answers[key] = "click"
                elif not reply and text.strip():
                    key = next((key for key in reversed(cards) if key not in answers), None)
                    if key:
                        answers[key] = "typed"
        needed += len(cards)
        clicked += sum(value == "click" for value in answers.values())
        typed += sum(value == "typed" for value in answers.values())
        pending += len(cards) - len(answers)
    return {"metric": "cards-answered-in-click", "needed": needed, "clicked": clicked, "typed": typed,
            "unanswered": pending, "value": clicked / needed if needed else None}


def _needs_answer(card):
    from .question_context import asks
    return asks(card)


def measure(broker, session_id: str) -> dict:
    """Use the broker's existing paginated transcript reader on any agent route."""
    pages, before, seen = [], None, set()
    while True:
        page = broker.read(session_id, before_seq=before, limit=200, cards=True)
        items = page.get("items", [])
        pages.insert(0, items)
        seqs = [item["seq"] for item in items if isinstance(item.get("seq"), int)]
        if not page.get("has_earlier") or not seqs or min(seqs) in seen:
            break
        before = min(seqs)
        seen.add(before)
    result = count_records([{"items": [item for items in pages for item in items]}])
    return {**result, "sessionId": session_id, "source": "connected chat records"}


def catalog_check() -> dict:
    import ast
    # Read only the catalog literal, so this invariant can run without booting UI or agent tools.
    js = (REPO / "web/src/neyvia/next/nxGenUi.js").read_text(encoding="utf-8")
    py = ast.parse((REPO / "src/grant_agent/neyvia_awareness.py").read_text(encoding="utf-8"))
    python_types = next(ast.literal_eval(node.value) for node in py.body if isinstance(node, ast.Assign)
                        and any(isinstance(target, ast.Name) and target.id == "GENUI_TYPES" for target in node.targets))
    js_types = json.loads(re.search(r"export const CATALOG = Object.freeze\((\[[^;]+\])\)", js)[1])
    return {"kind": "broken", "matches": list(python_types) == js_types, "python": list(python_types), "javascript": js_types}


def self_check() -> dict:
    """Executable manual checks, in disposable state; no chat data or model call."""
    import tempfile
    checks = {"catalog": catalog_check()["matches"]}
    reply = {"neyviaUi": "First look", "report": "first-look", "id": "pick-a", "state": {"pick": "B"}, "pick": {"choice": "B"}}
    text = "My choice\n```json\n" + json.dumps(reply) + "\n```"
    checks["structured_reply"] = parse_reply(text) == reply
    checks["legacy_reply"] = parse_reply('```json\n{"neyviaUi":"Old", "state":{"n":3}}\n```')["state"]["n"] == 3
    checks["plain_text"] = parse_reply("Keep the earlier one") is None
    checks["malformed_reply"] = parse_reply('```json\n{"neyviaUi":"Oops"\n```') is None
    with tempfile.TemporaryDirectory(prefix="neyvia-report-cards-") as directory:
        root = Path(directory)
        save(root, "chat", "pick-a", reply=reply)
        save(root, "chat", "pick-a", dismiss=True)
        # Each read/write opens a fresh connection; no browser storage is involved.
        restored = saved(root, "chat", "pick-a")
        checks["durable_dismissal"] = restored["dismissed"] and restored["reply"] == reply
        checks["session_isolation"] = not saved(root, "other-chat", "pick-a")["dismissed"]
        save(root, "chat", "pick-a", reply={**reply, "pick": {"choice": "A"}})
        checks["first_answer_kept"] = saved(root, "chat", "pick-a")["reply"] == reply
    from . import question_context
    context = {"why": "A scripted report needs a yes.", "affects": ["this scripted chat"], "unknown": [],
               "options": [{"label": "Looks right", "effect": "Work goes on as briefed."},
                           {"label": "Change the brief", "effect": "Work waits for the new brief."}],
               "recommended": {"choice": "Looks right", "why": "Nothing in the brief is disputed."}}
    checks["question_context"] = question_context.self_check()["passed"]
    try:
        build("pause", {"why": "No context given"})
        checks["question_without_context_refused"] = False
    except ValueError as error:
        checks["question_without_context_refused"] = "Missing:" in str(error)
    built = build("pause", {"why": "Choose the next step", "context": context})["card"]
    checks["question_with_context_passes"] = question_context.check_card(built)["ok"] and built["ui"][1]["type"] == "context"
    summary = build("recap", {"lead": "Overview redesign merged", "changed": ["Rows group a lead with its helpers"],
                              "proof": [{"text": "Scratch screenshots", "detail": "Port 48297, phone and desktop"}],
                              "open": ["Not applied to live"], "waiting": []})["card"]
    checks["recap_reads_in_rows"] = ([row["kind"] for row in summary["ui"][0]["rows"]] == ["changed", "proof", "open"]
                                     and not question_context.asks(summary))
    items = []
    for at in range(10):
        card = brief({"id": f"brief-{at}", "outcome": "A scripted report", "context": context})
        items.append({"kind": "assistant", "data": {"text": "```neyvia-ui\n" + json.dumps(card) + "\n```"}})
        if at < 8:
            answer = {**reply, "neyviaUi": card["title"], "report": "brief", "id": card["id"]}
            items.append({"kind": "user", "data": {"text": "```json\n" + json.dumps(answer) + "\n```"}})
        elif at == 8:
            items.append({"kind": "user", "data": {"text": "Please change it"}})
    measured = count_records([{"items": items}])
    checks["record_count"] = measured == {"metric": "cards-answered-in-click", "needed": 10, "clicked": 8, "typed": 1, "unanswered": 1, "value": 0.8}
    return {"passed": all(checks.values()), "checks": {key: {"kind": "broken", "passed": value} for key, value in checks.items()},
            "scriptedMetric": measured, "modelCalls": 0}


def register(registry, spec_type):
    schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["guide", "build", "check", "parse", "measure", "catalog", "verify"]},
        "report": {"type": "string", "enum": list(KINDS)}, "data": {"type": "object"},
        "text": {"type": "string"}, "sessionId": {"type": "string"}}, "additionalProperties": False}
    registry._specs["neyvia.report-cards"] = spec_type(name="neyvia.report-cards", category="manuals",
        description="Build a compact chat report or recap, read card formats, check that a question card carries its context, parse a click answer, or count one-click replies from a chat. No model call.",
        input_schema=schema, mutability_class="read", parallel_safe=True)

    def call(args):
        action = args.get("action", "guide")
        if action == "guide":
            return {"text": guide()}
        if action == "build":
            return build(args.get("report", "brief"), args.get("data", {}))
        if action == "check":
            from .question_context import check_card
            return check_card(args.get("data") or args.get("text", ""))
        if action == "parse":
            return {"reply": parse_reply(args.get("text", ""))}
        if action == "catalog":
            return catalog_check()
        if action == "verify":
            return self_check()
        if action == "measure":
            from .connected_sessions.broker import broker_for
            from .ui_command_bus import state_root
            return measure(broker_for(state_root(registry.root)), str(args.get("sessionId") or ""))
        raise ValueError("Unknown report-card action.")
    registry._handlers["neyvia.report-cards"] = call


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--session", help="Count reports in this real connected chat")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Neyvia runtime state folder, not a transcript file")
    args = parser.parse_args()
    if args.session:
        from .connected_sessions.broker import broker_for
        from .ui_command_bus import state_root
        print(json.dumps(measure(broker_for(state_root(args.root)), args.session), ensure_ascii=False))
    else:
        result = self_check()
        print(json.dumps(result, ensure_ascii=False))
        raise SystemExit(0 if result["passed"] else 1)

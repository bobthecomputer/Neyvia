"""Cheap parallel rough directions, early chat cards, real timing and ordinary picks."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timezone
from difflib import SequenceMatcher
from html import escape
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid

from . import intent_brief as intent
from .durability import atomic_write_json, append_jsonl_durable, file_transaction


def applies(request):
    rules = intent.policy("better-options", "first-look-policy")
    return bool(re.search(rules["open"], request, re.I) and
                (not re.search(rules["obvious"], request, re.I) or re.search(rules["explicitDirections"], request, re.I)))


def _epoch(value):
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return time.time()


def _own_words(text, rules):
    """What a finish line is about, without the words put before it."""
    text = re.sub(rules["stripAcceptance"], "", text, flags=re.I)
    return text.removeprefix(intent.QUESTION).removeprefix(intent.FAULT)


def _visible_content(brief):
    rules = intent.policy("better-options", "first-look-policy")["visibleContent"]
    title = re.sub(rules["stripLead"], "", brief["outcome"], flags=re.I).strip(" .")
    match = re.search(rules["sections"], title, re.I)
    sections = re.split(rules["split"], match.group(1)) if match else []
    if match:
        title = title[:match.start()].strip(" ,")
    if not sections:
        sections = [_own_words(row["text"], rules)
                    for row in brief["done"][1:] if not row["check"] and
                    not re.search(rules["instructions"], row["text"], re.I)]
    return [title, *[s.strip(" .") for s in sections if s.strip()], *rules["fallback"]]


def _svg(brief, direction, target):
    """Small actual layout studies; geometry/type/colour are authored in the manual."""
    spec = direction["layout"]
    labels = _visible_content(brief)
    nodes = [f'<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300" viewBox="0 0 480 300"><title>{escape(direction["title"])}</title>',
             f'<rect width="480" height="300" fill="{escape(spec["background"], quote=True)}"/>']
    for box in spec["boxes"]:
        x, y, w, h = box["rect"]
        nodes.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{box.get("radius", 0)}" fill="{escape(box["fill"], quote=True)}"/>')
        value = labels[min(box.get("content", 0), len(labels) - 1)]
        limit = max(8, int(w / (box.get("size", 14) * .6)))
        words = value.split()
        lines, line = [], ""
        for word in words:
            if len(line + " " + word) > limit and line:
                lines.append(line)
                line = word
            else:
                line = (line + " " + word).strip()
        lines.append(line)
        max_lines = max(1, int((h - 20) / (box.get("size", 14) + 5)))
        for index, text in enumerate(lines[:max_lines]):
            if index == max_lines - 1 and len(lines) > max_lines:
                text = text[:max(1, limit - 1)] + "…"
            nodes.append(f'<text x="{x + 12}" y="{y + 22 + index * (box.get("size", 14) + 5)}" font-family="sans-serif" font-size="{box.get("size", 14)}" fill="{escape(box["ink"], quote=True)}">{escape(text)}</text>')
    nodes.append("</svg>")
    target.parent.mkdir(parents=True, exist_ok=True)
    from .durability import atomic_write_text
    atomic_write_text(target, "".join(nodes))
    return str(target)


def _details(brief):
    """The brief's details that say something the request itself does not."""
    rules = intent.policy("better-options", "first-look-policy")["visibleContent"]
    norm = lambda text: re.sub(r"\W+", " ", str(text)).strip().lower()
    subject = norm(brief["outcome"])
    found = {norm(_own_words(row["text"], rules)) for row in brief["done"]
             if not row["text"].startswith(intent.COMPARE)}  # a source to look at is no direction to choose
    return {text for text in found if text and text != subject and text not in subject}


def render_local(brief, direction, kind, folder):
    """No provider, no pretend photorealism: an inspectable composition or short text."""
    rules = intent.policy("better-options", "first-look-policy")["visibleContent"]
    checks = [_own_words(row["text"], rules) for row in brief["done"]]
    subject = brief["outcome"].rstrip(" .").casefold()
    checks = [text for text in checks if text.rstrip(" .").casefold() != subject and not text.startswith(intent.COMPARE)] or checks
    material = {"subject": brief["outcome"], "first": checks[0],
                "second": checks[min(1, len(checks) - 1)], "last": checks[-1]}
    text = direction["text"].format(**material)[:900]
    words = list(re.finditer(r"\S+", text))
    if len(words) > 120:
        text = text[:words[119].end()]
    result = {"title": direction["title"], "direction": direction["approach"], "text": text,
              "method": "local-svg-layout-study" if kind == "image" else "local-short-outline",
              "findings": [], "cost": {"usd": 0, "providerCalls": 0}}
    if kind == "image":
        result["src"] = _svg(brief, direction, folder / (direction["id"] + ".svg"))
        result["contentHash"] = hashlib.sha256(Path(result["src"]).read_bytes()).hexdigest()
    else:
        result["contentHash"] = hashlib.sha256(text.encode()).hexdigest()
    return result


def _distance(a, b):
    # No model. For local layout studies the SVG is already structural text;
    # supplied raster drafts may use bounded pixel distance instead.
    if a.get("src") and b.get("src"):
        try:
            from PIL import Image, ImageChops, ImageStat
            with Image.open(a["src"]) as left, Image.open(b["src"]) as right:
                left = left.convert("RGB").resize((32, 32))
                right = right.convert("RGB").resize((32, 32))
                return sum(ImageStat.Stat(ImageChops.difference(left, right)).mean) / (3 * 255)
        except (OSError, ValueError, ImportError):
            pass
    text_a = str(a.get("text", ""))
    text_b = str(b.get("text", ""))
    return 1 - SequenceMatcher(None, text_a, text_b).ratio()


def wild_index(candidates, bold, past_picks=()):
    try:
        from .creative_guard import select_wild_card
        index = select_wild_card(candidates, list(past_picks), bold)
        if type(index) is int and 0 <= index < len(candidates):
            return index, "creative_guard"
    except (ImportError, ValueError, TypeError):
        pass
    except Exception:
        pass  # An unavailable optional judge cannot remove a direction.
    distances = [sum(_distance(candidate, other) for at, other in enumerate(candidates) if at != index)
                 for index, candidate in enumerate(candidates)]
    return max(range(len(candidates)), key=lambda index: (distances[index], index)), "plain-distance"


def card_for(look):
    drafts = look["drafts"]
    ui = [{"type": "text", "text": "Rough directions. Pick one or add a change; work can continue meanwhile."}]
    if all(d.get("src") for d in drafts):
        ui.append({"type": "images", "items": [{"src": d["src"], "label": d["label"], "value": d["id"],
                    "caption": d["title"] + ": " + d["direction"]} for d in drafts], "bind": "pick"})
    else:
        for draft in drafts:
            ui.append({"type": "card", "title": draft["label"] + " · " + draft["title"],
                       "ui": [{"type": "text", "text": draft["text"]}]})
    # Paul decides from the card alone (3 Dec). The suggestion is the first direction that is not the bold one (closest
    # to the brief as asked); the bold one stays a full option beside it, never folded or dropped.
    steady = next((draft for draft in drafts if not draft.get("bold")), drafts[0])
    ui.append({"type": "context", "why": "These are rough first takes on your brief, made in parallel so you can steer before the real work.",
               "options": [{"label": "Use " + draft["label"],
                            "effect": "Builds out " + draft["title"] + (": the bigger swing" if draft.get("bold") else "") + "; the others stay saved."}
                           for draft in drafts] + [{"label": "Say what to change", "effect": "Your words below steer the next take instead."}],
               "recommended": {"choice": "Use " + steady["label"], "why": "Closest to the brief as you wrote it; pick the bold one for a bigger swing."},
               "affects": ["the direction this chat builds next"], "unknown": ["These are rough drafts; none has been checked against the brief yet."]})
    for draft in drafts:
        ui.append({"type": "button", "label": "Use " + draft["label"], "set": {"pick": draft["id"]}, "send": True,
                   "tone": "primary" if draft is steady else "outline"})
    ui.append({"type": "input", "bind": "words", "label": "What would you change?", "placeholder": "Optional"})
    return {"title": "First look", "report": "first-look", "id": look["id"], "dismissible": True,
            "state": {"pick": "", "words": ""}, "ui": ui, "send": {"label": "Use direction", "text": "My first-look choice"}}


def _save(session_id, look, root):
    path = intent.path_for(session_id, root)
    with file_transaction(path):
        record = intent.read_record(session_id, root)
        # Late work must never replace a newer request or an already chosen look.
        if (record.get("brief") or {}).get("id") != look["briefId"]:
            return False
        previous = record.get("firstLook") or {}
        if previous.get("choice"):
            return False
        record["firstLook"] = look
        atomic_write_json(path, record)
    return True


def _measure(look, record, *, root=None, metrics_path=None, evidence_status="runtime-local-drafts"):
    now = datetime.now(timezone.utc)
    seconds = look.get("secondsToFirstLook")
    costs = [draft.get("cost", {}) for draft in look["drafts"]]
    unknown = look.get("renderer") == "caller" and (look.get("failures") or not costs)
    cost = {key: (None if unknown or any(not isinstance(c.get(key), (int, float)) for c in costs)
                  else sum(c[key] for c in costs)) for key in ("usd", "providerCalls")}
    row = {"schema": "neyvia.efficiency-result.v1", "id": "intent-time-to-first-look-" + now.strftime("%Y%m%d") + "-" + look["id"][:12],
           "metric_id": "intent-time-to-first-look", "study": "T3 request to first draft card", "at": now.isoformat(),
           "evidence_status": evidence_status, "method": "Request receipt timestamp to first card published by first_look.start; local monotonic generation timing; skipped/failed runs retain a null value.",
           "tasks": {"description": "One request", "repetitions": 1, "independent_unit": "request"},
           "metrics": [{"name": "intent-time-to-first-look", "unit": "seconds", "value": seconds}],
           "value": seconds, "sample_size": 1 if seconds is not None else 0,
           "cost": cost,
           "failures": look.get("failures", []), "status": look["status"], "draftCount": len(look["drafts"]),
           "requestAt": record["requestAt"], "firstCardAt": look.get("firstCardAt"),
           "generationSeconds": look.get("generationSeconds"), "methods": sorted({d["method"] for d in look["drafts"]}),
           "limitations": ["Local drafts are rough vector compositions or short outlines, not final media.",
                           "A returned tool card measures transport handoff; browser paint and the person's real pick need the live check."]}
    append_jsonl_durable(Path(metrics_path) if metrics_path else intent.runtime_root(root) / "intent" / "metrics.jsonl", row)
    return row


def start(session_id, request=None, *, root=None, kind="auto", count=3, emit=None, renderer=None,
          past_picks=(), metrics_path=None, evidence_status="runtime-local-drafts", request_at=None):
    """Render in parallel; publish on first completion, update the same card as others land.

    A caller may supply its existing renderer; it receives a 480px/short draft
    budget and a deadline. Its failures are reported, never labelled as a
    successful provider result. The default uses real local rough layouts.
    """
    begun = time.monotonic()
    if type(count) is not int or count not in {2, 3}:
        raise ValueError("First look needs two or three directions")
    if request is not None and not (intent.live_turn(session_id, root=root) and intent.load(session_id, root=root)):
        # Inside a running turn the brief already exists; a new one would bring a second card.
        intent.build(request, session_id, root=root, request_at=request_at)
    record = intent.read_record(session_id, root)
    brief = intent.load(session_id, root=root)
    if not brief:
        raise ValueError("Create a brief or provide a request first")
    request = record["request"]
    old = record.get("firstLook") or {}
    if old.get("briefId") == brief["id"] and (old.get("status") in {"ready", "chosen", "skipped"}
                                              or intent.live_turn(session_id, root=root)):
        return {**old, **({"card": card_for(old), "text": intent.fence(card_for(old))} if old["drafts"] else {})}
    rules = intent.policy("better-options", "first-look-policy")
    look = {"id": uuid.uuid4().hex, "sessionId": session_id, "briefId": brief["id"],
            "kind": kind, "renderer": "caller" if renderer else "local", "status": "making", "drafts": [], "failures": [], "secondsToFirstLook": None}
    if not applies(request):
        look.update(status="skipped", reason="One obvious answer; no direction choice requested", generationSeconds=time.monotonic() - begun)
        _save(session_id, look, root)
        _measure(look, record, root=root, metrics_path=metrics_path, evidence_status=evidence_status)
        return look
    if kind == "auto":
        kind = "image" if re.search(rules["visual"], request, re.I) else "plan" if re.search(rules["plan"], request, re.I) else "text"
    if kind not in {"image", "text", "plan"}:
        raise ValueError("Use image, text or plan")
    if renderer is None and kind != "image" and len(_details(brief)) < 2:
        # Local text takes only rearrange the brief's own details. With fewer than two beyond the request, all three
        # read as the request repeated ("The promise: <request>", 10 Dec film rehearsal): nothing to steer between.
        if old.get("drafts") and intent.live_turn(session_id, root=root):
            # A brief refined mid-turn keeps the takes this turn already showed rather than withdrawing them.
            return {**old, "card": card_for(old), "text": intent.fence(card_for(old))}
        look.update(kind=kind, status="skipped", reason="The request alone gives no different takes to choose from",
                    generationSeconds=time.monotonic() - begun)
        _save(session_id, look, root)
        _measure(look, record, root=root, metrics_path=metrics_path, evidence_status=evidence_status)
        return look
    look["kind"] = kind
    folder = intent.runtime_root(root) / "intent" / "drafts" / look["id"]
    deadline = time.monotonic() + min(rules["seconds"], max(.1, 85 - (time.time() - _epoch(record["requestAt"]))))
    directions = rules["directions"][:count]
    executor = ThreadPoolExecutor(max_workers=count, thread_name_prefix="first-look")
    def make(direction):
        if renderer is None:
            return render_local(brief, direction, kind, folder)
        return renderer(brief=brief, direction=direction, kind=kind, folder=folder,
                        budget={"width": 480, "detail": "rough", "maxWords": 120, "deadline": deadline})
    pending = {executor.submit(make, direction): direction for direction in directions}
    try:
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                look["failures"].append({"kind": "broken", "where": "first-look generation", "reason": "draft deadline exceeded", "count": len(pending)})
                break
            completed, _ = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
            for future in completed:
                direction = pending.pop(future)
                try:
                    draft = future.result()
                    if not isinstance(draft, dict) or not (draft.get("text") or draft.get("src")):
                        raise ValueError("Renderer returned no inspectable draft")
                    draft = {**draft, "id": direction["id"], "title": draft.get("title") or direction["title"],
                             "direction": draft.get("direction") or direction["approach"],
                             "method": draft.get("method", "caller-renderer")}
                    look["drafts"].append(draft)
                except Exception as exc:
                    look["failures"].append({"kind": "broken", "where": direction["id"], "reason": type(exc).__name__ + ": " + str(exc)[:180]})
            if look["drafts"]:
                look["drafts"].sort(key=lambda d: [x["id"] for x in directions].index(d["id"]))
                wild, method = wild_index(look["drafts"], brief["bold"], past_picks)
                look["wildCardBy"] = method
                for index, draft in enumerate(look["drafts"]):
                    draft.update(bold=index == wild, label=chr(65 + index) + (" · Bold one" if index == wild else ""))
                look["status"] = "making" if pending else "ready" if len(look["drafts"]) >= 2 else "partial"
                if _save(session_id, look, root):
                    card = card_for(look)
                    if emit:
                        try:
                            emit(card)
                        except Exception as exc:
                            look["failures"].append({"kind": "broken", "where": "card delivery", "reason": type(exc).__name__})
                        else:
                            if look["secondsToFirstLook"] is None:
                                look["firstCardAt"] = datetime.now(timezone.utc).isoformat()
                                look["secondsToFirstLook"] = max(0, time.time() - _epoch(record["requestAt"]))
    finally:
        for future in pending:
            future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
    look.update(generationSeconds=time.monotonic() - begun,
                status="ready" if len(look["drafts"]) >= 2 else "partial" if look["drafts"] else "failed")
    keys = [d.get("contentHash") or d.get("text") for d in look["drafts"]]
    if len(keys) > len(set(keys)):
        look["failures"].append({"kind": "broken", "where": "draft directions", "reason": "duplicate draft content"})
        look["status"] = "partial"
    if not emit and look["drafts"]:
        # A tool caller receives its first card only when the tool returns.
        look["firstCardAt"] = datetime.now(timezone.utc).isoformat()
        look["secondsToFirstLook"] = max(0, time.time() - _epoch(record["requestAt"]))
    _save(session_id, look, root)
    _measure(look, record, root=root, metrics_path=metrics_path, evidence_status=evidence_status)
    return {**look, **({"card": card_for(look), "text": intent.fence(card_for(look))} if look["drafts"] else {})}


def parse_reply(message_text):
    try:
        from .report_cards import parse_reply as parse
        value = parse(message_text)
        if value is not None:
            return value
    except (ImportError, ValueError, TypeError):
        pass
    for fenced in re.findall(r"```(?:json|neyvia-ui)?\s*\n(.*?)\n```", str(message_text), re.S):
        try:
            value = json.loads(fenced)
        except ValueError:
            continue
        if isinstance(value, dict) and value.get("neyviaUi") and isinstance(value.get("state"), dict):
            return value
    return None


def _persons_reply(session_id, reply, root):
    """The person's latest message in this chat that answers the same card, or "" when they sent none."""
    from .memory_capture import person_messages
    said = [text for _, messages in person_messages((intent.runtime_root(root), os.environ.get("NEYVIA_PROOF_ROOT"),
                                                     os.environ.get("NEYVIA_BOARD_STATE_ROOT")), session_id) for text in messages]
    for text in reversed(said):
        found = parse_reply(text)
        if found and (found.get("report"), found.get("id")) == (reply.get("report"), reply.get("id")):
            return text
    return ""


def accept_reply(message_text, session_id, *, root=None, from_person=False):
    """Save the person's pick. ``from_person``: the host itself received this message from them. An agent only points at
    the reply: their own message in the chat is what counts, and without one nothing is saved as their choice."""
    reply = parse_reply(message_text)
    if not from_person and reply and reply.get("report") == "first-look":
        look = intent.read_record(session_id, root).get("firstLook") or {}
        if reply.get("id") == look.get("id") and not look.get("choice"):
            message_text = _persons_reply(session_id, reply, root)
            if not message_text:
                raise ValueError("The person has not answered this card in the chat, so nothing was saved as their choice. "
                                 "Wait for their answer, or go on with your own pick and say so")
            reply = parse_reply(message_text)
    path = intent.path_for(session_id, root)
    with file_transaction(path):
        record = intent.read_record(session_id, root)
        look = record.get("firstLook") or {}
        if not reply or reply.get("report") != "first-look" or reply.get("id") != look.get("id"):
            raise ValueError("Pick does not belong to this chat's first look")
        pick = reply.get("pick") if isinstance(reply.get("pick"), dict) else {}
        choice = pick["choice"] if "choice" in pick else reply["state"].get("pick")
        if choice is None or choice == "" or type(choice) is bool:
            raise ValueError("Choose a draft from this first look")
        # SPEC images have labels; different renderers may return the label,
        # a zero-based index or the explicit value. Persist one canonical id.
        chosen = next((draft for index, draft in enumerate(look["drafts"])
                       if choice in (draft["id"], draft["label"], chr(65 + index), index, str(index), draft.get("src"))), None)
        if not chosen:
            raise ValueError("Choose a draft from this first look")
        choice = chosen["id"]
        if look.get("choice"):
            if look["choice"] != choice:
                raise ValueError("This card was already answered; state a correction in chat")
            return {"brief": record["brief"], "choice": choice, "saved": True, "replayed": True}
        before = message_text.split("```", 1)[0].strip()
        after = message_text.rsplit("```", 1)[-1].strip()
        if before.startswith(("My first-look choice", 'My choices in "First look"')):
            before = ""
        outside = "\n".join(part for part in (before, after) if part)
        words = str(reply["state"].get("words") or "")
        if outside and outside not in {"My first-look choice", "My choices in \"First look\":"}:
            words = (words + "\n" + outside).strip()
        brief = intent.update(session_id, words=words, direction=chosen, root=root)
        record = intent.read_record(session_id, root)
        look.update(choice=choice, words=words, status="chosen")
        try:
            from .taste_memory import add_pick
            look["tastePickId"] = add_pick("writing" if look["kind"] == "text" else look["kind"], chosen,
                [draft for draft in look["drafts"] if draft["id"] != choice], words=words, source="first-look:" + look["id"])
        except ImportError:
            look["tasteMemory"] = "not installed; chosen and rejected drafts kept for later harvest"
        except Exception as exc:
            look["tasteMemory"] = "unavailable: " + type(exc).__name__
        record["firstLook"] = look
        atomic_write_json(path, record)
    return {"brief": brief, "choice": choice, "saved": True}


def inspect(session_id, *, root=None):
    look = intent.read_record(session_id, root).get("firstLook") or {}
    drafts = look.get("drafts", [])
    return {**look, "draftCount": len(drafts), "boldCount": sum(bool(d.get("bold")) for d in drafts),
            "differing": len({d.get("contentHash") or d.get("text") for d in drafts}) == len(drafts) and len(drafts) >= 2,
            "under90Seconds": look.get("secondsToFirstLook") is not None and look["secondsToFirstLook"] <= 90}

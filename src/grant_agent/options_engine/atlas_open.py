"""Open Idea Atlases: the atlas loop for any question, driven by an agent or a person.

The games lab seeds its own data and writes its own candidates. An open atlas
starts empty and is filled by whoever is working the problem:

    look(question=...)   open or resume an atlas and read the map in words
    add(items=...)       goals (what the work must achieve) and what exists
    look()               uncovered goals, empty spots next to proven work, blind
                         spots, where your own ideas landed, a push when stuck
    propose(ideas=...)   place ideas; near-copies of existing work are refused
    test(idea, check)    the host reads real evidence; best per square is kept

Same engine pieces as the seeded atlas: the frozen encoder (or the declared
word-hash map), ``novelty.gaps`` for empty spots, the method ``LENSES`` as a way
out of a rut, a frozen judge (``atlas-evidence``) and ``Archive`` for the best
passing idea in each square.

Nothing here calls a model. The agent using it is the generator; the atlas
tells it where it has not looked and refuses to take its word for quality.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
import time
import uuid

from ..evolver_core import _hash
from ..plain_names import loses, mark, plain_name, same_text
from ..state_recovery import read_saved, read_to_replace
from ..transition_memory import atomic_json, locked, read_json
from . import atlas as seeded
from .archive import Archive, quality
from .judges import checked, get as get_judge, identity as judge_identity
from .novelty import cosine, nearest, novelty

MAX_ITEMS, MAX_IDEAS, MAX_TEXT = 400, 300, 1200
KINDS = ("goal", "existing")
JUDGE = "atlas-evidence"


def _base(root):
    return Path(root) / ".neyvia" / "idea-atlas" / "open"


def _letters(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")


def _same_name(kept, asked):
    """Whether two titles or questions are the same one; for plain letters, marks and capitals make no difference."""
    if not _clean(kept, MAX_TEXT):
        return False
    return same_text(kept) == same_text(asked) if loses(asked) or loses(kept) else _letters(kept) == _letters(asked)


def _signs(text):
    return re.findall(r"[+#]+", str(text or ""))  # C, C++ and C# are three subjects


def id_for(root, title, question):
    """The id of the atlas for this title or question: the one already kept for it, or a free one of its own."""
    name = _clean(title, MAX_TEXT) or _clean(question, MAX_TEXT)
    whole = _letters(name)
    if whole and len(whole) <= 48 and not loses(name):
        kept = read_json(_path(root, whole), None) or {}
        other = kept and _signs(name) not in (_signs(kept.get("title")), _signs(kept.get("question")))
        return whole[:39].strip("-") + "-" + mark(name) if other else whole
    if not name:
        raise ValueError("Give the atlas a title or a question")
    short = whole[:48].strip("-")
    marked = plain_name(name, lambda text: _letters(text)[:39].strip("-"), fallback="atlas", limit=48)
    if whole and not loses(name):
        marked = short[:39].strip("-") + "-" + mark(whole)
    # Letters that are not plain, and everything past 48 letters, used to be left out of the id. An atlas from then is
    # still found under that id, and only by its own title or question.
    kept = read_json(_path(root, short), None) if short else None
    if kept:
        same = (_same_name(kept.get("title"), _clean(title, 90)) if title else
                _same_name(kept.get("question"), _clean(question, MAX_TEXT)) or len(name) <= 90 and _same_name(kept.get("title"), name))
        return short if same else marked
    return marked if loses(name) or not short else short


def _path(root, atlas_id):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", str(atlas_id or "")):
        raise ValueError("Unknown atlas id")
    return _base(root) / atlas_id / "atlas.json"


def _load(root, atlas_id):
    record = read_json(_path(root, atlas_id), None)
    if not record:
        raise ValueError("No atlas with this id; call look with a question to open one")
    from ..chat_reading import because, why_not_record
    if why := why_not_record(root, record):
        raise PermissionError("Your model may not read this atlas, because " + because(why, "a chat that worked on it")
                              + ". The person sees it on the screen; start one of your own with another title.")
    return record


def _written(root, record):
    """Keep which chats worked on this atlas: it holds their words, so it is told only to models that may read them."""
    from ..chat_reading import made_in
    chat = made_in(root)
    if chat and chat not in record.setdefault("chats", []):
        record["chats"].append(chat)


def _clean(value, limit):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _tags(value):
    if not isinstance(value, list):
        return []
    return sorted({_clean(t, 40).lower() for t in value if _clean(t, 40)})[:12]


def export(root, atlas_id):
    """An atlas as shipped data: goals, existing things and ideas with their verdicts; the map is rebuilt on arrival."""
    record = dict(_load(root, atlas_id))
    record.pop("archiveKey", None)  # squares are re-offered against the map built where it lands
    record["shippedAt"] = time.time()
    return record


# The brief: what the person asked for. A map, gaps and test results are an agent's working notes; the answer to
# "is my idea good, what is wrong with it, make it better" is a proposal in the person's own terms.
from ..atlas_brief_spec import BRIEF_LISTS, BRIEF_TEXT, HEADINGS, KITS, SHAPES, VERDICTS, kit_for, shape_for  # noqa: E402


def _kit(record):
    name = kit_for(record.get("title", ""), record.get("question", ""), record.get("kit"))
    return (name, KITS[name]) if name else (None, None)


# What this person always wants: kept once for every atlas on this PC, shown whenever a problem opens, and a brief has
# to say how it meets each one. This is the tool's memory of taste; Neyvia's project memory gets the same line.
_NO_TASTE = {"schema": "neyvia.idea-atlas.person.v1", "preferences": []}
_TASTE_DAMAGED = "What Neyvia noted about your taste for new ideas could not be read, so this list starts empty."
_ATLAS_DAMAGED = "One map of ideas could not be read, so it starts again."


def _is_taste(saved):
    return isinstance(saved.get("preferences"), list)


def _person_path(root):
    return _base(root) / "person.json"


def preferences(root, kit=None):
    rows = (read_json(_person_path(root), None) or {}).get("preferences", [])
    return [row for row in rows if row.get("about") in (None, "", "everything", kit)]


def _prefer(root, text, about, source, *, chat="", project=None):
    text = _clean(text, 400)
    about = str(about or "everything").strip().lower()[:40] or "everything"
    if not text:
        return None
    path, said = _person_path(root), _said(root, chat, text)
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked(path):
        data = read_saved(path, root, _TASTE_DAMAGED, instead=_NO_TASTE, whole=_is_taste) or {**_NO_TASTE, "preferences": []}
        key = _hash(["preference", text.lower()])[:12]
        row = next((row for row in data["preferences"] if row["id"] == key), None)
        if row is None and len(data["preferences"]) >= 80:
            return None
        known = row is not None
        if not known:
            row = {"id": key, "text": text, "about": about, "source": source, "at": time.time()}
            data["preferences"].append(row)
        if said:
            row["saidIn"] = said
        if said or not known:
            atomic_json(path, data)
    _standing(root, [row], chat=chat, project=project, said=said)
    return None if known else row


def _said(root, chat, text):
    """The chat whose own message of the person holds these words; "" when they are only what an agent wrote down."""
    try:
        from ..memory_capture import said_in_chat
        return said_in_chat((root, os.environ.get("NEYVIA_PROOF_ROOT"), os.environ.get("NEYVIA_BOARD_STATE_ROOT")), chat, text)
    except Exception:  # noqa: BLE001 - what cannot be checked is not called the person's
        return ""


def _standing(root, rows, *, chat="", project=None, said="", shipped=False):
    """What the person always wants, about everything, is a standing rule: every harness reads those at the start of a
    chat (learned_rules). What they want about one subject reaches a turn on that subject instead (turn_brief).

    An agent calls this, perhaps with words a page or a file gave it. So it is the person's rule only when their own
    message in the calling chat says it; else it is learned as an agent's note, like any other sighting."""
    try:
        from .. import learned_rules
        from ..harness_mod_sessions import shown_id
        for row in rows:
            if row.get("about") in (None, "", "everything"):
                if said or shipped:
                    learned_rules.state(row["text"], about="everything", chat=said, shipped=shipped, state_root=root,
                                        source="in a chat, " + time.strftime("%Y-%m-%d") if said else "Neyvia")
                else:
                    learned_rules.noted(row["text"], chat=shown_id(chat), project=str(project or ""), state_root=root)
    except Exception:  # noqa: BLE001 - the preference is saved either way
        pass


def questions_in(text):
    """The questions inside a person's message, word for word (dictated text included)."""
    import re
    # A dot or bang ends a sentence only when a space or the end follows: "GPT-6.2 Astra" and "v1.7" stay whole
    # (17 Nov a question was cut to "2 Astra, and fixes ...").
    found = [re.sub(r"\s+", " ", part).strip(" -") for part in re.findall(r"(?:(?<![^?\n])|(?<=[.!])(?=[\s.?!]))(?:[^.?!\n]|[.!](?=[^\s.?!]))*\?", str(text or ""))]
    return [q for q in found if len(q) >= 12][:16]


def _ask(record, text, source):
    text = _clean(text, 400)
    key = _hash(["question", text.lower()])[:12]
    rows = record.setdefault("questions", [])
    if not text or any(row["id"] == key for row in rows) or len(rows) >= 24:
        return False
    rows.append({"id": key, "text": text, "source": source, "at": time.time()})
    return True


def _answered(question, answers):
    """The answer given to one stored question: matched by id, or by the question's own words."""
    words = question["text"].lower()
    for row in answers:
        said = str(row.get("question") or "").strip().lower()
        if said and (said == question["id"] or said == words or (len(said) >= 16 and (words.startswith(said[:60]) or said.startswith(words[:60])))):
            return row
    return None


def _decisions(raw):
    """Choices laid out for the person: each with at least three real options, what each gives and costs, and the pick."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= 14:
        raise ValueError("The brief needs decisions: 1-14 choices that shape the result, each with its options and your pick.")
    out = []
    for row in raw:
        options = row.get("options") if isinstance(row, dict) else None
        thin = [] if not isinstance(options, list) else [
            f'option "{str(o.get("name") or "")[:40]}": ' + ", ".join(problem for problem, bad in (
                ("name needs 2-60 characters", not 2 <= len(str(o.get("name") or "").strip()) <= 60),
                ("gives needs 10-280 characters", not 10 <= len(str(o.get("gives") or "").strip()) <= 280),
                ("costs needs 10-280 characters", not 10 <= len(str(o.get("costs") or "").strip()) <= 280)) if bad)
            for o in options if isinstance(o, dict) and (not 2 <= len(str(o.get("name") or "").strip()) <= 60 or not 10 <= len(str(o.get("gives") or "").strip()) <= 280
                                                         or not 10 <= len(str(o.get("costs") or "").strip()) <= 280)]
        if (not isinstance(row, dict) or not 10 <= len(str(row.get("question") or "").strip()) <= 240 or not isinstance(options, list) or not 3 <= len(options) <= 6
                or any(not isinstance(o, dict) for o in options) or thin):
            # Say which choice and which option: a refusal that names nothing made agents guess (14 Nov).
            where = f' Decision "{str((row or {}).get("question") or "")[:60]}"' if isinstance(row, dict) else ""
            raise ValueError("Each decision needs the question and at least three real options, each with a name, what it gives and what it costs. "
                             "One option is a plan you are attached to; three let the person see what was weighed." + where
                             + (": " + "; ".join(thin) if thin else (": it has " + str(len(options)) + " options" if isinstance(options, list) else "")))
        pick, why = str(row.get("pick") or "").strip(), str(row.get("why") or "").strip()
        names = [str(o["name"]).strip() for o in options]
        if not 2 <= len(pick) <= 240 or not 30 <= len(why) <= 700 or not any(name.lower() in pick.lower() for name in names):
            raise ValueError(f'Decision "{str(row["question"])[:60]}": pick must name one or more of its options ({", ".join(names)}), and why needs 30-700 characters.')
        out.append({"question": str(row["question"]).strip(), "pick": pick, "why": why, **({"area": str(row["area"]).strip()[:40]} if row.get("area") else {}),
                    "options": [{"name": n, "gives": str(o["gives"]).strip(), "costs": str(o["costs"]).strip(), **({"like": str(o["like"]).strip()[:140]} if o.get("like") else {}),
                                 **({"colors": [c for c in o["colors"] if isinstance(c, str) and len(c) in (4, 7) and c.startswith("#")][:6]} if isinstance(o.get("colors"), list) else {})}
                                for n, o in zip(names, options)]})
    return out


def write_brief(root, atlas_id, brief):
    """Store the proposal for the person. Refuses an incomplete one, and one written in test numbers."""
    import re
    if not isinstance(brief, dict):
        raise ValueError("brief must be an object")
    missing, clean = [], {}
    shape = shape_for(_kit(_load(root, atlas_id))[0])
    if shape == "general" and not any(brief.get(key) for key in ("use", "fit", "works", "steps")) and all(brief.get(key) for key in SHAPES["game"][0]):
        # Not detected as a game (the word is not in the title or first sentence), yet written as one: a game idea
        # phrased as "a spy campaign for phones" keeps the game shape. The kit itself still only follows detection.
        shape = "game"
    text_fields, list_fields = SHAPES[shape]
    if brief.get("verdict") not in VERDICTS:
        missing.append("verdict (one of: " + ", ".join(VERDICTS) + ")")
    for key, what in text_fields.items():
        value = brief.get(key)
        if not isinstance(value, str) or len(value.strip()) < 30 or len(value) > 900:
            missing.append(f"{key}: {what} (30-900 characters)")
        else:
            clean[key] = value.strip()
    for key, (what, low, high) in list_fields.items():
        value = brief.get(key)
        if not isinstance(value, list) or not low <= len(value) <= high or any(not isinstance(v, str) or not 8 <= len(v.strip()) <= 320 for v in value):
            missing.append(f"{key}: {what} ({low}-{high} short lines)")
        else:
            clean[key] = [v.strip() for v in value]
    if missing:
        other = sorted((set(SHAPES["game"][0]) | set(SHAPES["game"][1])) - set(text_fields) - set(list_fields))
        hint = (" This atlas is not about a game, so its brief uses " + ", ".join(sorted(set(text_fields) | set(list_fields))) + "; leave out "
                + ", ".join(other) + "." if shape == "general" and any(brief.get(k) for k in other) else "")
        raise ValueError("The brief is not complete. Still needed: " + "; ".join(missing) + hint)
    # What the person asked comes first: no brief is stored while one of their questions has no answer.
    asked = _load(root, atlas_id).get("questions", [])
    answers = [row for row in (brief.get("answers") or []) if isinstance(row, dict) and 20 <= len(str(row.get("answer") or "").strip()) <= 800]
    open_ = [q["text"] for q in asked if _answered(q, answers) is None]
    if open_:
        raise ValueError(f"The person asked {len(open_)} question(s) this brief does not answer. Answer each in answers ({{question, answer}}, 20-800 characters), "
                         "directly, before anything else: " + " | ".join(open_))
    matched = {id(_answered(q, answers)): q["text"] for q in asked}
    clean["answers"] = [{"question": matched.get(id(row), str(row["question"]).strip()[:400]), "answer": str(row["answer"]).strip()} for row in answers]
    clean["decisions"] = _decisions(brief.get("decisions"))
    record_now = _load(root, atlas_id)
    kit_name, kit = _kit(record_now)
    chapters = []
    for row in brief.get("chapters") or []:
        lines = row.get("lines") if isinstance(row, dict) else None
        if (not isinstance(row, dict) or not 3 <= len(str(row.get("title") or "").strip()) <= 80 or not isinstance(lines, list) or not 1 <= len(lines) <= 14
                or any(not isinstance(line, str) or not 8 <= len(line.strip()) <= 420 for line in lines)):
            raise ValueError("Each chapter needs a title and 1-14 lines of 8-420 characters (the real list: classes, equipment, acts).")
        chapters.append({"title": str(row["title"]).strip(), "lines": [line.strip() for line in lines], **({"area": str(row["area"]).strip()[:40]} if row.get("area") else {})})
    if len(chapters) > 12:
        raise ValueError("At most 12 chapters")
    clean["chapters"] = chapters
    if kit:
        # Counsel: a proposal of this kind has to decide every one of these, and spell out these lists.
        decided = {d.get("area") for d in clean["decisions"]}
        written = {c.get("area") for c in chapters}
        need = [f'{label} (area "{key}"): {ask}' for key, (label, ask) in kit["areas"].items() if key not in decided | written]
        need += [f'chapter {label} (area "{key}"): {ask}' for key, (label, ask) in kit["chapters"].items() if key not in written]
        if need:
            raise ValueError(f"A proposal for {kit['title']} is not complete until it has decided or written these. Add a decision (three or more options) or a chapter "
                             "with the matching area for each: " + " | ".join(need))
    wants = [row for row in preferences(root, kit_name) if row.get("saidIn")]  # what only an agent noted is no debt
    said = [row for row in (brief.get("respects") or []) if isinstance(row, dict) and 15 <= len(str(row.get("how") or "").strip()) <= 400]
    met = lambda want: next((row for row in said if str(row.get("preference") or "").strip().lower() in (want["id"], want["text"].lower())  # noqa: E731
                             or (len(str(row.get("preference") or "")) >= 16 and want["text"].lower().startswith(str(row["preference"]).strip().lower()[:60]))), None)
    unmet = [want["text"] for want in wants if met(want) is None]
    if unmet:
        raise ValueError(f"This person has said what they always want, and the brief does not say how it meets {len(unmet)} of them. Add respects "
                         "({preference, how}, 15-400 characters each) for: " + " | ".join(unmet))
    clean["respects"] = [{"preference": want["text"], "how": str(met(want)["how"]).strip()} for want in wants]
    words = " ".join([*(clean[k] for k in text_fields), *(line for k in list_fields for line in clean[k]), *(a["answer"] for a in clean["answers"]),
                      *(text for d in clean["decisions"] for text in (d["pick"], d["why"], *(o["gives"] + " " + o["costs"] for o in d["options"]))),
                      *(line for c in clean["chapters"] for line in c["lines"]), *(r["how"] for r in clean["respects"])])
    found = re.search(r"\b[a-z]+[A-Z][a-zA-Z]+\b|\b(bot|bots|playtest|play-test|seed|seeds)\b", words)
    if "%" in words or found:
        # Name the word: "re-seed" or a camelCase name trips this, and a bare refusal sends the writer hunting.
        raise ValueError("Write the brief for the person, in the words of someone who will use the thing: no percentages, score names or talk of bots and "
                         f"play-tests here (found {'%' if '%' in words else found[0]!r}). Test results stay on the ideas; the brief says what to build and why it will feel good.")
    clean["verdict"] = brief["verdict"]
    clean["shape"] = shape
    if isinstance(brief.get("title"), str) and brief["title"].strip():
        clean["title"] = brief["title"].strip()[:80]
    if type(brief.get("rank")) is int and 1 <= brief["rank"] <= 50:
        clean["rank"] = brief["rank"]
        clean["rankWhy"] = str(brief.get("rankWhy") or "").strip()[:300]
    path = _path(root, atlas_id)
    with locked(path):
        record = _load(root, atlas_id)
        clean["basedOn"] = {"ideas": len(record["ideas"]), "tested": sum(i["status"] != "untested" for i in record["ideas"]),
                            "existing": sum(i["kind"] == "existing" for i in record["items"])}
        record["brief"] = {**clean, "writtenAt": time.time()}
        record["updatedAt"] = time.time()
        _written(root, record)
        atomic_json(path, record)
    return {"atlas": atlas_id, "brief": record["brief"], "report": brief_text(record)}


def brief_text(record):
    """One brief as plain text a person reads top to bottom."""
    b = record.get("brief")
    if not b:
        return ""
    lines = lambda key: "\n".join("- " + line for line in b[key])  # noqa: E731
    heads = HEADINGS[b.get("shape") or "game"]  # briefs stored before 18 Nov are all in the game shape
    steps = " -> ".join(b[heads["steps"][1]])
    head = (f"{b['rank']}. " if b.get("rank") else "") + (b.get("title") or record["title"])
    asked = [line for a in b.get("answers", []) for line in ("You asked: " + a["question"], a["answer"], "")]
    choices = []
    for d in b.get("decisions", []):
        choices += [d["question"]] + [f"- {o['name']}" + (f" (like {o['like']})" if o.get("like") else "") + f": gives {o['gives']} Costs: {o['costs']}" for o in d["options"]]
        choices += ["My pick: " + d["pick"] + ". " + d["why"], ""]
    return "\n".join([head, "", "Verdict: " + VERDICTS[b["verdict"]] + " " + b["why"], *(["Why this place in the order: " + b["rankWhy"]] if b.get("rankWhy") else []), "",
                      *asked, *(["The choices, and what I picked", *choices] if choices else []),
                      "What is wrong with it as first described", lines("wrong"), "", "Make it this", b["pitch"], "", heads["use"][0], b[heads["use"][1]], "",
                      heads["works"][0], lines(heads["works"][1]), "", heads["steps"][0], steps, "",
                      *(line for title, key in heads["fit"] for line in (title, b[key], "")),
                      "What makes it yours", b["different"], "", "Build this first", b["first"], "",
                      "What nobody knows until it exists", lines("unknown"),
                      *(line for c in b.get("chapters", []) for line in ("", c["title"], *("- " + row for row in c["lines"]))),
                      *((["", "What you always want, and how this meets it"] + [f"- {r['preference']} -> {r['how']}" for r in b["respects"]]) if b.get("respects") else [])])


def report(root, group=None):
    """Every atlas that has a brief, in the order the briefs rank them: the answer for the person, in one piece."""
    from ..chat_reading import why_not_record
    seed(root)
    rows = []
    for path in sorted(_base(root).glob("*/atlas.json")):
        record = read_json(path, {})
        if record.get("brief") and not why_not_record(root, record) and (not group or str(group).lower() in record.get("title", "").lower()):
            rows.append(record)
    rows.sort(key=lambda r: (r["brief"].get("rank", 99), r["title"]))
    return {"briefs": [{"atlas": r["id"], "title": r["brief"].get("title") or r["title"], "rank": r["brief"].get("rank"), "verdict": r["brief"]["verdict"]} for r in rows],
            "report": "\n\n----\n\n".join(brief_text(r) for r in rows) if rows else "",
            "then": None if rows else "No atlas has a brief yet. Write one with atlas.brief once you know what you would propose."}


def games(root):
    """The person's games, for the Game Studio shelf: every atlas about a game that has a brief, in rank order, with
    what a card needs (verdict, the pitch, the art pick and its colours, the first thing to build, a first playable
    when one ships with Neyvia). Read-only; the full brief is drawn from the atlas itself."""
    seed(root)
    playable = read_json(seeded.DATA / "playables.json", None) or {}
    cut = lambda text, room: text if len(text) <= room else text[:room - 1].rsplit(" ", 1)[0] + "…"  # noqa: E731
    repo = Path(__file__).resolve().parents[3]
    ready = lambda row: row if row and (repo / row["path"]).is_file() else None  # noqa: E731 - never promise a build that is not there
    rows = []
    for path in sorted(_base(root).glob("*/atlas.json")):
        record = read_json(path, {})
        brief = record.get("brief")
        if not brief or record.get("partOf") or kit_for(record.get("title", ""), record.get("question", ""), record.get("kit")) != "game":
            continue
        art = next((row for row in brief.get("decisions", []) if row.get("area") == "art"), None)
        chosen = [option for option in (art or {}).get("options", []) if option["name"].lower() in art["pick"].lower()]
        rows.append({"atlas": record["id"], "title": brief.get("title") or record["title"], "about": record["title"], "rank": brief.get("rank"),
                     "verdict": brief["verdict"], "pitch": cut(brief["pitch"], 260), "first": brief["first"],
                     "art": {"pick": art["pick"], "colors": (chosen[0].get("colors") if chosen else None) or []} if art else None,
                     "playable": ready(playable.get(record["id"]))})
    rows.sort(key=lambda row: (row["rank"] or 99, row["title"]))
    return {"games": rows}


def seed(root):
    """Bring what ships with Neyvia into this workspace: atlases (atlas_data/open/*.json) and what the owner always wants
    (atlas_data/person.json). Both ship empty: they held the owner's own preferences, game ideas and product maps, and
    every new install showed them as its own memory and briefs (11 Dec 2026). They come from this person's own work only.

    It used to copy them once and never again, so a PC that had seeded once never saw a newer shipped brief or a newly
    stated preference: the owner's PC kept the first version of everything. Now:
    - a preference that ships later is added (never removed, never changed, never added back once forgotten here);
    - a shipped atlas that is newer replaces the local copy only if nobody worked on that copy here, and the old copy
      is kept beside it as atlas.before-update.json."""
    shipped = seeded.DATA / "person.json"
    if shipped.exists():
        data = read_json(shipped, None)
        if data and isinstance(data.get("preferences"), list):
            path = _person_path(root)
            path.parent.mkdir(parents=True, exist_ok=True)
            with locked(path):
                local = read_saved(path, root, _TASTE_DAMAGED, instead=_NO_TASTE, whole=_is_taste) or {**_NO_TASTE, "preferences": []}
                known = {row.get("id") for row in local.get("preferences", [])} | set(local.get("forgotten", []))
                fresh = [row for row in data["preferences"] if row.get("id") not in known]
                if fresh or not path.exists():
                    local["preferences"] = local.get("preferences", []) + fresh
                    atomic_json(path, local)
            if fresh:
                _standing(root, fresh, shipped=True)
    for source in sorted((seeded.DATA / "open").glob("*.json")):
        try:
            path = _path(root, source.stem)
        except ValueError:
            continue
        record = read_json(source, None)
        if not record or record.get("id") != source.stem:
            continue
        if not path.exists():
            atomic_json(path, {**record, "seededFrom": record.get("updatedAt")})
            continue
        local = read_to_replace(path, root, _ATLAS_DAMAGED) or {}
        if (record.get("updatedAt") or 0) <= (local.get("updatedAt") or 0):
            continue
        if "seededFrom" in local:
            untouched = local.get("updatedAt") == local["seededFrom"]
        else:
            # A copy seeded before this rule: untouched if it was written well after its own last change (the seed
            # wrote it), rather than at the moment of a change made here.
            untouched = path.stat().st_mtime - float(local.get("updatedAt") or 0) > 60
        if untouched:
            atomic_json(path.with_name("atlas.before-update.json"), local)
            atomic_json(path, {**record, "seededFrom": record.get("updatedAt")})


def list_atlases(root):
    from ..chat_reading import why_not_record
    seed(root)
    rows = []
    for path in sorted(_base(root).glob("*/atlas.json")):
        record = read_json(path, {})
        if record.get("id") and not why_not_record(root, record):
            rows.append({"id": record["id"], "title": record["title"], "question": record["question"],
                         "items": len(record["items"]), "ideas": len(record["ideas"]), "updatedAt": record.get("updatedAt")})
    return sorted(rows, key=lambda r: -(r["updatedAt"] or 0))


def open_atlas(root, question, title=None, atlas_id=None, kit=None):
    """Create an atlas for a question, or resume the one with the same id."""
    question = _clean(question, MAX_TEXT)
    atlas_id = atlas_id or id_for(root, title, question)
    path = _path(root, atlas_id)
    with locked(path):
        record = read_json(path, None)
        if record is None:
            if not question:
                raise ValueError("A new atlas needs the question it is for")
            read_to_replace(path, root, _ATLAS_DAMAGED)
            record = {"schema": "neyvia.idea-atlas.open.v1", "id": atlas_id, "title": _clean(title or question, 90),
                      "question": question, "items": [], "ideas": [], "questions": [], "createdAt": time.time(), "updatedAt": time.time()}
            if kit_for(record["title"], question, kit):
                record["kit"] = kit_for(record["title"], question, kit)
            for asked in questions_in(question):
                _ask(record, asked, "asked when the atlas was opened")
            _written(root, record)
            atomic_json(path, record)
    return record


def add(root, atlas_id, items, *, chat="", project=None):
    """Add goals and existing things. Exact repeats are skipped, never doubled. ``chat`` is the calling chat and
    ``project`` its folder: whether a preference is the person's own words is looked up there."""
    if not isinstance(items, list) or not items:
        raise ValueError("items must be a non-empty list")
    path = _path(root, atlas_id)
    added, skipped, remembered = [], [], []
    with locked(path):
        record = _load(root, atlas_id)
        known = {_hash([i["kind"], i["title"].lower()]) for i in record["items"]}
        for raw in items:
            if not isinstance(raw, dict):
                raise ValueError("Each item is an object with title, text and kind")
            kind = raw.get("kind", "existing")
            if kind == "preference":
                # Something the person always wants. Kept for every atlas, and handed to Neyvia's own memory as well.
                row = _prefer(root, raw.get("text") or raw.get("title"), raw.get("about"), _clean(raw.get("source"), 300) or "the person",
                              chat=chat, project=project)
                if row:
                    added.append("preference")
                    remembered.append({"tool": "neyvia.memory.remember", "args": {"key": "person-preference-" + row["id"], "content": row["text"], "kind": "preference", "requestId": "atlas-" + row["id"]}})
                continue
            if kind == "question":
                # Something the person asked, word for word. It is not a point on the map: it is a debt until answered.
                if _ask(record, raw.get("text") or raw.get("title"), _clean(raw.get("source"), 300) or "the person"):
                    added.append("question")
                continue
            title, text = _clean(raw.get("title"), 120), _clean(raw.get("text"), MAX_TEXT)
            if kind not in KINDS or not title or not text:
                raise ValueError("Each item needs kind (goal or existing), a title and a text")
            proven = raw.get("proven", 1 if kind == "existing" else 0)
            if type(proven) is not int or not 0 <= proven <= 3:
                raise ValueError("proven is 0 (claimed), 1, 2 or 3 (strongly proven)")
            key = _hash([kind, title.lower()])
            if key in known:
                skipped.append(title)
                continue
            if len(record["items"]) >= MAX_ITEMS:
                raise ValueError(f"An atlas holds at most {MAX_ITEMS} items")
            known.add(key)
            measures = {str(k)[:40]: float(v) for k, v in (raw.get("measures") or {}).items()
                        if type(v) in (int, float) and math.isfinite(v)} if isinstance(raw.get("measures"), dict) else {}
            item = {"id": key[:12], "kind": kind, "title": title, "text": text, "tags": _tags(raw.get("tags")),
                    "proven": proven, "source": _clean(raw.get("source"), 300), "measures": measures, "at": time.time()}
            record["items"].append(item)
            added.append(item["id"])
        record["updatedAt"] = time.time()
        _written(root, record)
        atomic_json(path, record)
    return {"atlas": atlas_id, "added": len(added), "alreadyThere": skipped, "items": len(record["items"]), "questions": len(record.get("questions", [])),
            **({"alsoRemember": remembered, "why": "Call these as written so Neyvia's project memory holds the same preference for every agent."} if remembered else {})}


# --------------------------------------------------------------------------
# Map
# --------------------------------------------------------------------------

def _text_vectors(root, atlas_id, texts, enc):
    """Encode each text once per encoder; a sidecar cache keeps look() cheap."""
    path = _base(root) / atlas_id / "vectors.json"
    key = _hash(enc["identity"])
    cache = read_json(path, {})
    cache = cache if cache.get("encoder") == key else {"encoder": key, "vectors": {}}
    missing = [t for t in dict.fromkeys(texts) if _hash(t) not in cache["vectors"]]
    if missing:
        for text, vector in zip(missing, enc["fn"](missing)):
            cache["vectors"][_hash(text)] = [round(float(x), 6) for x in vector]
        atomic_json(path, cache)
    return [cache["vectors"][_hash(t)] for t in texts]


def _vector(text_vector, tags):
    tag_vector = seeded._hashed(tags, 64, signed=False)
    return seeded._unit([x for x in seeded._unit(text_vector)] + [x * .6 for x in tag_vector])


def _axis_labels(items, coords):
    import numpy as np
    counts = {}
    for item in items:
        for tag in item["tags"]:
            counts[tag] = counts.get(tag, 0) + 1
    tags = [t for t, n in counts.items() if 2 <= n < len(items)]
    labels = []
    for dim in range(2):
        coord = np.asarray([c[dim] for c in coords])
        scored = []
        for tag in tags:
            column = np.asarray([1. if tag in it["tags"] else 0. for it in items])
            if coord.std() and column.std():
                scored.append((float(np.corrcoef(coord, column)[0, 1]), tag))
        scored.sort()
        labels.append({"low": ", ".join(t for r, t in scored[:2] if r < -.2) or "-",
                       "high": ", ".join(t for r, t in scored[::-1][:2] if r > .2) or "-"})
    return {"x": labels[0], "y": labels[1]}


def build_map(root, record):
    """An atlas-shaped dict the seeded gap search understands."""
    enc = dict(seeded.encoder(_base(root) / record["id"]))
    items = [dict(i) for i in record["items"]]
    texts = [i["title"] + ". " + i["text"] for i in items]
    from .atlas_search import IDENTITY, Lexicon
    lexicon = Lexicon(texts + [record["question"]])  # also names the regions of the map
    if enc["semantic"]:
        encode = lambda batch: _text_vectors(root, record["id"], batch, enc)  # noqa: E731
    else:
        # No semantic encoder here: a word model fitted on this atlas's own texts (stems, rare words, shared
        # neighbourhoods) replaces the plain word hash. Still a word model, and it says so.
        encode = lexicon.encode
        enc.update(name="fitted word model", identity=IDENTITY,
                   note="The semantic encoder is not available here, so this atlas compares wording with a word model fitted on its own "
                        "texts (word stems, rare words weigh more, words that keep the same company count as close). Nearby is a hint, "
                        "not proof. Reason: " + str(enc.get("unavailable"))[:300])
    raw = encode(texts + [record["question"]])
    text_vectors, question = raw[:-1], raw[-1]
    vectors = [_vector(v, i["tags"]) for v, i in zip(text_vectors, items)]
    key = _hash({"v": seeded.VERSION, "encoder": enc["identity"], "q": record["question"],
                 "items": [[i["id"], i["text"], i["tags"], i["proven"]] for i in items]})
    anchors = [v for v, i in zip(vectors, items) if i["kind"] == "existing"]
    basis = seeded._pca(anchors if len(anchors) >= 3 else vectors) if len(vectors) >= 3 else None  # goals are placed onto what exists
    coords = [seeded.project(basis, v) if basis else [.5, .5] for v in vectors]
    for item, xy in zip(items, coords):
        item.update(x=round(xy[0], 4), y=round(xy[1], 4), cell=seeded.cell_of(xy), acclaim=item["proven"])
    goals = [v for v, i in zip(vectors, items) if i["kind"] == "goal"]
    brief = seeded._unit([sum(col) / (len(goals) + 1) for col in zip(*(goals + [_vector(question, [])]))])
    return {"key": key, "domain": "open", "noun": "things", "items": items, "vectors": vectors, "textVectors": text_vectors,
            "encode": encode, "lexicon": lexicon,
            "basis": basis, "briefVector": brief, "grid": seeded.GRID,
            "axes": _axis_labels([i for i in items if i["kind"] == "existing"] or items,
                                 [c for c, i in zip(coords, items) if i["kind"] == "existing"] or coords) if basis else {"x": {"low": "-", "high": "-"}, "y": {"low": "-", "high": "-"}},
            "encoder": {k: v for k, v in enc.items() if k != "fn"}}


def _spots(root, record, atlas, limit=6):
    """Empty spots for this map. The engine's gap search is pure Python (seconds on a large atlas), so its result
    is kept beside the atlas until the items change."""
    if sum(i["kind"] == "existing" for i in atlas["items"]) < 6:
        return []
    path = _base(root) / record["id"] / "spots.json"
    cached = read_json(path, {})
    if cached.get("key") != atlas["key"] or cached.get("limit") != limit:
        cached = {"key": atlas["key"], "limit": limit, "spots": seeded.targets(atlas, "open", limit=limit)}
        atomic_json(path, cached)
    return cached["spots"]


def _place(atlas, vector):
    existing = [i for i, it in enumerate(atlas["items"]) if it["kind"] == "existing"]
    pool = [atlas["vectors"][i] for i in existing]
    xy = seeded.project(atlas["basis"], vector) if atlas["basis"] else [.5, .5]
    close = nearest(vector, pool, 3) if pool else []
    return {"xy": [round(xy[0], 4), round(xy[1], 4)], "cell": seeded.cell_of(xy),
            "novelty": round(novelty(vector, pool, 5)["distance"], 4) if pool else None,
            "closest": [{"id": atlas["items"][existing[r["index"]]]["id"], "title": atlas["items"][existing[r["index"]]]["title"],
                         "distance": round(r["distance"], 4)} for r in close]}


def _idea_text_vector(atlas, idea):
    return atlas["encode"]([idea["title"] + ". " + idea["text"]])[0]


def _idea_vector(atlas, idea):
    return _vector(_idea_text_vector(atlas, idea), idea.get("tags", []))


def _goal_coverage(atlas, ideas):
    """For every goal: what sits closest, and how proven that is."""
    items, vectors = atlas["items"], atlas["textVectors"]  # descriptions only: goals and features rarely share tags
    existing = [i for i, it in enumerate(items) if it["kind"] == "existing"]
    passed = [_idea_text_vector(atlas, i) for i in ideas if i.get("status") == "passed"]
    import numpy as np
    matrix = np.asarray(vectors, dtype=float)
    pool = matrix[existing] if existing else np.zeros((0, matrix.shape[1] if matrix.ndim == 2 else 0))
    rows = []
    for g, goal in enumerate(items):
        if goal["kind"] != "goal":
            continue
        scores = pool @ matrix[g] if existing else []  # unit vectors: the dot product is the cosine
        near = sorted(((float(score), i) for score, i in zip(scores, existing)), reverse=True)[:3]
        closeness = near[0][0] if near else 0.
        proof = sum(items[i]["proven"] for _, i in near) / len(near) if near else 0.
        served = max((cosine(vectors[g], vector) for vector in passed), default=0.)
        by = [i["title"] for i in ideas if i.get("status") == "passed" and goal["id"] in (i.get("serves") or [])]
        rows.append({"id": goal["id"], "title": goal["title"], "closeness": round(max(closeness, 0.), 3),
                     "proof": round(proof, 2), "nearest": [{"title": items[i]["title"], "proven": items[i]["proven"],
                                                             "closeness": round(max(s, 0.), 3)} for s, i in near],
                     "servedByPassedIdea": round(max(served, 0.), 3), "coveredByTestedIdeas": by,
                     "coverage": round(max(closeness, served, 0.) * (.25 + .25 * proof), 4)})
    rows.sort(key=lambda r: r["coverage"])
    cut = max(1, len(rows) // 3)
    # A word-hash map only compares wording, so it may miss work described in other words: say so instead of
    # claiming nothing exists. The semantic encoder may say "nothing close exists".
    nothing = "nothing close exists" if atlas["encoder"]["semantic"] else "no close match by wording (coarse map: check the nearest ones yourself)"
    for index, row in enumerate(rows):
        row["state"] = ("covered by a tested idea" if row["coveredByTestedIdeas"] else
                        nothing if index < cut and row["closeness"] < .35 else
                        "only weakly proven work nearby" if row["proof"] < 1.5 else
                        "least covered" if index < cut else "covered")
    return rows


def _blind_spots(atlas, ideas):
    """Proven clusters far from the question that nobody has pointed an idea at."""
    items = atlas["items"]
    relevance = seeded._relevance(atlas, "open")
    cells = {}
    for i, item in enumerate(items):
        if item["kind"] == "existing":
            cells.setdefault(tuple(item["cell"]), []).append(i)
    goal_cells = {tuple(i["cell"]) for i in items if i["kind"] == "goal"} | {tuple(i["cell"]) for i in ideas if i.get("cell")}
    near_goal = {(cx + dx, cy + dy) for cx, cy in goal_cells for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    rows = []
    for cell, members in cells.items():
        proof = sum(items[i]["proven"] for i in members) / len(members)
        if len(members) >= 2 and proof >= 2 and cell not in near_goal:
            rows.append({"cell": list(cell), "titles": [items[i]["title"] for i in members[:4]], "proof": round(proof, 2),
                         "relevance": round(sum(relevance[i] for i in members) / len(members), 3)})
    rows.sort(key=lambda r: (-r["proof"], r["relevance"]))
    return rows[:3]


def _regions(atlas, ideas):
    """The map in a handful of named regions, and how many of them the ideas have reached.

    A region is a 2x2 block of map squares holding at least two existing things; its name is the words that set
    its members apart. The share of regions with at least one idea is the plainest measure of tunnel vision.
    """
    items = atlas["items"]
    # A small map gets few, large regions; a large one up to five per side. Aim: a handful a mind can hold.
    count = sum(i["kind"] == "existing" for i in items)
    per_side = max(2, min(5, round(math.sqrt(count / 3))))
    span = seeded.GRID / per_side
    block_of = lambda cell: (min(per_side - 1, int(cell[0] / span)), min(per_side - 1, int(cell[1] / span)))  # noqa: E731
    blocks = {}
    for item in items:
        block = blocks.setdefault(block_of(item["cell"]), {"existing": [], "goals": 0})
        if item["kind"] == "existing":
            block["existing"].append(item)
        else:
            block["goals"] += 1
    # An idea reaches the region its closest existing thing belongs to (a rigid grid would miss ideas that land
    # just across a block edge from the work they build on).
    home = {item["id"]: block_of(item["cell"]) for item in items if item["kind"] == "existing"}
    reached, reached_ids = {}, {}
    for idea in ideas:
        closest = (idea.get("closest") or [{}])[0].get("id")
        key = home.get(closest) or (block_of(idea["cell"]) if idea.get("cell") else None)
        if key is not None:
            reached[key] = reached.get(key, 0) + 1
            reached_ids.setdefault(key, []).append(idea["id"])
    plain = _plain_titles([i["title"] for i in items])
    rows = []
    for key, block in blocks.items():
        members = block["existing"]
        if len(members) < 2:
            continue
        # Named by the words its members share and the rest of the map lacks.
        name = ", ".join(atlas["lexicon"].top_terms([m["title"] + ". " + m["text"] for m in members], 3)) or members[0]["title"]
        # For a person the words are a riddle; the thing at the middle of the region is a name they recognise.
        cx, cy = sum(m["x"] for m in members) / len(members), sum(m["y"] for m in members) / len(members)
        middle = min(members, key=lambda m: (round(math.hypot(m["x"] - cx, m["y"] - cy), 3), -m["proven"]))
        rows.append({"id": f"r{key[0]}{key[1]}", "name": name, "label": plain(middle["title"]), "ideaIds": reached_ids.get(key, []),
                     "things": len(members), "examples": [m["title"] for m in sorted(members, key=lambda m: -m["proven"])[:3]],
                     "proof": round(sum(m["proven"] for m in members) / len(members), 2), "goals": block["goals"], "ideas": reached.get(key, 0),
                     "box": [round(key[0] / per_side, 3), round(key[1] / per_side, 3), round(1 / per_side, 3)],
                     "members": [m["id"] for m in members]})
    rows.sort(key=lambda r: (-(r["ideas"] > 0), -r["things"] * (1 + r["proof"])))
    looked = sum(1 for r in rows if r["ideas"])
    has_goals = any(i["kind"] == "goal" for i in items)
    return rows, {"regions": len(rows), "lookedAt": looked, "share": round(looked / len(rows), 3) if rows else None,
                  "notLookedAt": [r["name"] for r in rows if not r["ideas"]][:5],
                  # Proven regions that no goal sits in: what the question itself did not ask about.
                  "noGoalMentionsIt": [r["name"] for r in rows if has_goals and not r["goals"] and r["proof"] >= 1.5][:4]}


def _plain_titles(titles):
    """Titles as a person would say them: without a list number, and without a prefix half the map shares."""
    import re
    heads = {}
    for title in titles:
        head, colon, rest = title.partition(": ")
        if colon and rest:
            heads[head] = heads.get(head, 0) + 1
    shared = {head for head, n in heads.items() if n >= 3}

    def plain(title):
        head, colon, rest = title.partition(": ")
        if colon and head in shared:
            title = rest
        return re.sub(r"^\d+\.\s+", "", title).strip() or title
    return plain


def for_people(view, coverage, regions, ideas, stuck):
    """The same atlas, said for the person rather than the agent: areas with names, what nobody looked at, what to do.

    Every move carries the sentence the chat sends to the agent when the person picks it, so awareness turns into
    direction in one press. Nothing here is a judgment the tool did not already make.
    """
    counts, aware, title = view["counts"], view["awareness"], view["atlas"]["title"]
    by_id = {i["id"]: i for i in ideas}
    plain = _plain_titles([g["title"] for g in coverage] + [e for r in regions for e in r["examples"]])
    state = lambda idea: "passed" if idea["status"] == "passed" else "untested" if idea["status"] == "untested" else "did not pass"  # noqa: E731
    areas = []
    for region in regions:
        mine = [by_id[i] for i in region["ideaIds"] if i in by_id]
        areas.append({"id": region["id"], "label": region["label"], "things": region["things"], "goals": region["goals"],
                      "examples": [plain(e) for e in region["examples"]], "members": region["members"],
                      "ideas": [{"id": i["id"], "title": i["title"], "state": state(i)} for i in mine],
                      "state": "passed" if any(i["status"] == "passed" for i in mine) else "ideas" if mine else "not looked at"})
    # Passed first, then ideas waiting for a test, then what nobody looked at: the strip reads like progress.
    areas.sort(key=lambda a: (["passed", "ideas", "not looked at"].index(a["state"]), -a["things"]))
    area_ask = lambda a: (f'In the Idea Atlas "{title}" nobody has looked at the area around "{a["label"]}" ({", ".join(a["examples"][:3])}). '  # noqa: E731
                          f'Open it with atlas_look (region {a["id"]}), then propose one idea there that serves a goal and say how it would be tested.')
    goal_ask = lambda name: f'In the Idea Atlas "{title}" nothing covers the goal "{name}". Use atlas_scout to check what already exists for it, then propose one idea aimed at it.'  # noqa: E731
    for area in areas:
        if area["state"] == "not looked at":
            area["ask"] = area_ask(area)
    open_goals = [{"id": g["id"], "title": plain(g["title"]), "ask": goal_ask(plain(g["title"]))} for g in coverage if not g["state"].startswith("covered")]
    covered = len(coverage) - len(open_goals)
    untested = [i for i in ideas if i["status"] == "untested"]
    quiet = [a for a in areas if a["state"] == "not looked at"]
    moves = []
    if stuck:
        moves.append({"kind": "stuck", "label": "Leave the corner the last three ideas landed in",
                      "ask": f'In the Idea Atlas "{title}" your last three ideas landed in the same corner. Call atlas_look, take an area or goal nobody has looked at, and propose one idea there with a method you have not used.'})
    for area in quiet[:2]:
        moves.append({"kind": "area", "area": area["id"], "label": f'Look at the area around "{area["label"]}"',
                      "ask": area["ask"]})
    if untested:
        more = f" and {len(untested) - 1} more" if len(untested) > 1 else ""
        moves.append({"kind": "test", "idea": untested[0]["id"], "label": f'Test "{untested[0]["title"]}"{more}',
                      "ask": f'In the Idea Atlas "{title}" the idea "{untested[0]["title"]}" has no test yet. Do the real work for it, then call atlas_test with evidence the host can read, and tell me what the test saw.'})
    if open_goals:
        moves.append({"kind": "goal", "goal": open_goals[0]["id"], "label": f'Find an idea for "{open_goals[0]["title"]}"',
                      "ask": open_goals[0]["ask"]})
    if not moves:
        moves.append({"kind": "raise", "label": "Raise the bar: add harder goals",
                      "ask": f'In the Idea Atlas "{title}" every goal is covered and nothing is untested. Add two harder goals in my words, then look again.'})
    # "No goal asks about this" is only worth a person's time when goals do sit in some areas and this one is
    # not simply a goal under another name. (With wording-only placement, goals can all land apart from the things.)
    goal_names = {plain(g["title"]).lower() for g in coverage}
    flagged = {r["id"] for r in regions if r["name"] in aware["noGoalMentionsIt"]}
    unasked = [a["label"] for a in areas if a["id"] in flagged and a["label"].lower() not in goal_names] if any(r["goals"] for r in regions) else []
    said = [f"{aware['lookedAt']} of {aware['regions']} areas have at least one idea." if aware["regions"] else "Not enough is on the map yet to split it into areas."]
    if quiet:
        said.append(("One area has" if len(quiet) == 1 else f"{len(quiet)} areas have") + " not been looked at.")
    elif aware["regions"]:
        said.append("Every area has been looked at.")
    return {"headline": " ".join(said),
            "numbers": {"areas": [aware["lookedAt"], aware["regions"]], "goals": [covered, len(coverage)], "passed": [counts["passed"], counts["ideas"]], "waiting": len(untested)},
            "areas": areas, "openGoals": open_goals[:6], "moves": moves[:4],
            "noGoalAsksAbout": unasked[:3]}


def _stuck(ideas):
    last = [i for i in ideas if i.get("cell")][-3:]
    if len(last) < 3:
        return None
    spread = max(max(abs(a["cell"][0] - b["cell"][0]), abs(a["cell"][1] - b["cell"][1])) for a in last for b in last)
    if spread <= 1:
        return "Your last three ideas landed in the same corner of the map. Leave it: take an empty spot or an uncovered goal below and use a method you have not used yet."
    return None


def _unused_lenses(ideas):
    from .core import LENSES
    used = {i.get("lens") for i in ideas}
    return [{"id": row["id"], "how": row["instruction"]} for row in LENSES if row["id"] not in used][:3]


def _sync_archive(root, record, atlas):
    """Re-offer tested ideas when the map changed, so squares follow the current map."""
    if record.get("archiveKey") == atlas["key"]:
        return False
    store = Archive(root, directory=_base(root) / record["id"])
    frozen = judge_identity(JUDGE)
    for idea in record["ideas"]:
        if idea.get("judge"):
            place = _place(atlas, _idea_vector(atlas, idea))
            idea.update(xy=place["xy"], cell=place["cell"])
            result = {**idea["judge"], "features": {"cellX": place["cell"][0], "cellY": place["cell"][1]}}
            store.offer(_option(idea), result, context=atlas["key"], judge_identity=frozen)
    record["archiveKey"] = atlas["key"]
    return True


def _option(idea):
    return {"id": idea["id"], "domain": JUDGE, "lens": idea.get("lens") or "free", "mechanismFamily": "atlas",
            "title": idea["title"], "text": idea["text"], "artifact": {"check": idea.get("check")}}


def _idea_view(idea):
    keep = ("id", "title", "text", "tags", "lens", "status", "xy", "cell", "novelty", "closest", "landing", "goal", "serves", "servesUnknown", "judge", "summary", "at")
    return {k: idea[k] for k in keep if k in idea}


def chat_card(view, people):
    """The atlas for a person, as a `neyvia-ui` block the agent puts in its reply.

    The map is how the tool thinks; a person wants the numbers, what has not been looked at and a way to say
    "do that one". Neyvia draws this with its own components (stat, progress, table, chips), and the Send button
    returns the chosen move to the agent as a message. Nothing here is code the model wrote.
    """
    import json
    brief = view.get("brief")
    if brief:
        # The brief is drawn by Neyvia itself from the atlas, so the agent pastes a pointer, not the whole text: the
        # person gets every choice as something they can change and send back, and it is always the stored version.
        block = {"title": brief.get("title") or view["atlas"]["title"], "ui": [{"type": "atlas", "id": view["atlas"]["id"]}], "send": False}
        return "```neyvia-ui\n" + json.dumps(block, ensure_ascii=False) + "\n```"
    numbers = people["numbers"]
    of = lambda pair: f"{pair[0]} of {pair[1]}"  # noqa: E731
    said = {"passed": "has a passed idea", "ideas": "ideas, none tested", "not looked at": "not looked at"}
    ui = [{"type": "text", "text": people["headline"]},
          {"type": "row", "ui": [{"type": "stat", "label": "Areas looked at", "value": of(numbers["areas"])},
                                 {"type": "stat", "label": "Goals covered", "value": of(numbers["goals"])},
                                 {"type": "stat", "label": "Ideas that passed a real test", "value": of(numbers["passed"])}]},
          {"type": "progress", "label": "How much of the option space has been looked at", "value": numbers["areas"][0], "max": max(1, numbers["areas"][1])}]
    if people["areas"]:
        ui.append({"type": "table", "caption": "The options, by area", "columns": ["Area", "Already there", "Ideas"],
                   "rows": [[a["label"], f'{a["things"]} things', said[a["state"]] if not a["ideas"] or a["state"] != "passed"
                             else f'{sum(i["state"] == "passed" for i in a["ideas"])} passed of {len(a["ideas"])}'] for a in people["areas"][:6]]})
    if people["openGoals"]:
        ui.append({"type": "text", "text": "Goals nothing covers yet: " + "; ".join(g["title"] for g in people["openGoals"][:3]) + "."})
    if people["noGoalAsksAbout"]:
        ui.append({"type": "text", "text": "No goal asks about: " + "; ".join(people["noGoalAsksAbout"]) + ". Should one?"})
    moves = [m["label"] for m in people["moves"]]
    # Chips, not a segmented choice: the moves are sentences and must wrap inside a chat column.
    ui.append({"type": "chips", "bind": "move", "label": "What should happen next", "options": moves})
    block = {"title": "Idea Atlas · " + view["atlas"]["title"], "state": {"move": moves[0]}, "ui": ui, "send": "Do this next"}
    return "```neyvia-ui\n" + json.dumps(block, ensure_ascii=False) + "\n```"


def look(root, atlas_id=None, question=None, title=None, full=False, region=None, detail=False, show=False, kit=None):
    """The map in words (and, with full=True, the points for the panel)."""
    if not atlas_id and not question:
        return {"atlases": list_atlases(root), "labs": [d for d in seeded.domains()],
                "start": "Call look with a question to open an atlas for the problem you are working on."}
    record = open_atlas(root, question or "", title=title, atlas_id=atlas_id, kit=kit) if question or not atlas_id else _load(root, atlas_id)
    path = _path(root, record["id"])
    with locked(path):
        record = _load(root, record["id"])
        atlas = build_map(root, record)
        if _sync_archive(root, record, atlas):
            atomic_json(path, record)
    items, ideas = atlas["items"], record["ideas"]
    goals = [i for i in items if i["kind"] == "goal"]
    existing = [i for i in items if i["kind"] == "existing"]
    spots = _spots(root, record, atlas)
    coverage = _goal_coverage(atlas, ideas)
    blind = _blind_spots(atlas, ideas) if len(existing) >= 6 else []
    stuck = _stuck(ideas)
    lenses = _unused_lenses(ideas)
    regions, awareness = _regions(atlas, ideas) if atlas["basis"] else ([], {"regions": 0, "lookedAt": 0, "share": None, "notLookedAt": [], "noGoalMentionsIt": []})
    elites = [row for row in Archive(root, directory=_base(root) / record["id"]).elites() if row.get("context") == atlas["key"]]
    untested = [i for i in ideas if i["status"] == "untested"]
    steps = []
    if not goals:
        steps.append("Add 2-8 goals: what must be true when this is solved (kind: goal). The operator's own words count.")
    if len(existing) < 6:
        steps.append(f"Add what already exists ({len(existing)} so far; at least 6 are needed before empty spots can be found): prior art, current features, known approaches, earlier attempts. Give each a proven level 0-3 and a source. atlas.scout finds candidates in the tools, features, files and other atlases around you.")
    if stuck:
        steps.append(stuck)
    if awareness["noGoalMentionsIt"] and len(steps) < 3:
        steps.append("No goal mentions these proven regions: " + "; ".join(awareness["noGoalMentionsIt"][:3]) + ". Tell the operator, or say why they do not matter here.")
    if len(ideas) >= 3 and awareness["regions"] >= 3 and awareness["share"] <= .34:
        steps.append(f"You have looked at {awareness['lookedAt']} of {awareness['regions']} regions of this map. Not looked at yet: " + "; ".join(awareness["notLookedAt"][:3]) + ". Aim an idea at one, or say why it does not matter.")
    weak = [g for g in coverage if not g["state"].startswith("covered")]
    if weak:
        steps.append(f"Goal \"{weak[0]['title']}\": {weak[0]['state']}. Check what really exists for it, then propose an idea aimed at it.")
    if spots:
        lens = f" Try the {lenses[0]['id']} method: {lenses[0]['how']}" if lenses else ""
        steps.append(f"Empty spot {spots[0]['id']} sits next to {' and '.join(spots[0]['anchorTitles'][:2])}: nothing is there yet.{lens}")
    if untested:
        steps.append(f"{len(untested)} idea(s) are untested, e.g. \"{untested[0]['title']}\". Do the real work, then call test with evidence the host can read.")
    if blind:
        steps.append("Blind spot: proven work around " + ", ".join(blind[0]["titles"][:2]) + " is far from every goal and idea. Check whether the question is missing something there.")
    if not steps:
        steps.append("Every goal is covered and nothing is untested. Add harder goals, or stop here.")
    answered = (record.get("brief") or {}).get("answers", [])
    open_questions = [q["text"] for q in record.get("questions", []) if _answered(q, answered) is None]
    if open_questions:
        steps.insert(0, f"The person asked {len(open_questions)} question(s) that have no answer yet. Answer each one directly in atlas.brief (answers), and lay out "
                        "at least three options for each real choice (decisions): " + " | ".join(q[:90] for q in open_questions[:4]))
    elif ideas and not record.get("brief"):
        # The person asked whether the idea is good and how to make it better. That answer is a brief, not a table.
        steps.insert(0, "No brief yet. When you know what you would propose, give the person the answer with atlas.brief (verdict, what is wrong, "
                        "the better version, how it plays and feels, the loop, what to build first), not test numbers.")
    if weak and len(steps) < 4:
        steps.append("atlas.scout searches the tools, feature families, workspace files and other atlases for what may already cover a goal.")
    view = {"atlas": {"id": record["id"], "title": record["title"], "question": record["question"]},
            "counts": {"goals": len(goals), "existing": len(existing), "ideas": len(ideas),
                       "passed": sum(i["status"] == "passed" for i in ideas), "squaresHeld": len(elites)},
            "goals": coverage[:8] if not full else coverage,
            "emptySpots": [{"id": t["id"], "between": t["anchorTitles"], "why": t["why"], "closeToQuestion": t["relevance"],
                            **({"xy": t["xy"], "cell": t["cell"], "kind": t["kind"], "anchorIds": t["anchorIds"]} if full else {})} for t in spots],
            "blindSpots": blind, "stuck": stuck, "methodsNotTriedYet": lenses,
            "awareness": awareness,
            "regions": regions if full else [{k: v for k, v in r.items() if k not in ("members", "box")} for r in regions[:6]],
            "ideas": [_idea_view(i) if full else {k: i.get(k) for k in ("id", "title", "status", "cell", "novelty")} for i in ideas[-(len(ideas) if full else 8):]],
            "bestPerSquare": [{"id": row["option"]["id"], "title": row["option"]["title"], "score": round(quality(row["judge"]), 3)} for row in
                              sorted(elites, key=lambda r: -quality(r["judge"]))[:8]],
            "next": steps[:4], "encoder": atlas["encoder"]["note"] if full else atlas["encoder"]["name"]}
    view["brief"] = record.get("brief")
    view["openQuestions"] = open_questions
    kit_name, kit = _kit(record)
    decided = {d.get("area") for d in (record.get("brief") or {}).get("decisions", [])} | {c.get("area") for c in (record.get("brief") or {}).get("chapters", [])}
    view["kit"] = kit_name
    view["toDecide"] = [{"area": key, "what": label, "ask": ask} for key, (label, ask) in {**kit["areas"], **kit["chapters"]}.items() if key not in decided] if kit else []
    wants = preferences(root, kit_name)
    view["theyAlwaysWant"] = [row["text"] for row in wants if row.get("saidIn")]
    if len(wants) > len(view["theyAlwaysWant"]):  # an agent's words, perhaps a page's: worth reading, not theirs
        view["agentsNoted"] = {"note": "What agents noted they always want, not found in their own messages. What they ask now comes first.",
                               "wants": [row["text"] for row in wants if not row.get("saidIn")]}
    people = for_people(view, coverage, regions, ideas, stuck) if (show or full) and atlas["basis"] else None
    card = chat_card(view, people) if show and people else None
    if full and people:
        view["forPeople"] = people
    have = None
    if question and not existing:
        # A new problem: before anything else, what this agent already has for it. Tools, feature families and earlier
        # atlases found by the question itself, so "I cannot do that" is checked against the real list first.
        try:
            from .atlas_search import scout as search
            found = search(root, record["question"], limit=2)["found"]
            have = [{"what": row["title"], "from": kind} for kind in ("tools", "featureFamilies", "otherAtlases") for row in found.get(kind, [])][:6]
        except Exception:  # noqa: BLE001 - a reminder must never block opening an atlas
            have = None
    if not full and not detail:
        view = _brief(view, coverage)
    if have:
        view["youAlreadyHave"] = have
        view["before"] = "Check these before you say something cannot be done here; atlas.scout finds more."
    if show and not card:
        view["how"] = "Nothing to show yet: the card needs at least six existing things on the map."
    if card:
        view["showThePerson"] = card
        view["how"] = "Put showThePerson in your reply exactly as it is (the fenced block draws an interactive card; its button sends the person's choice back to you)."
    if region:
        # Zoom: everything in one region, so the overview can stay short and no option stays out of reach.
        chosen = next((r for r in regions if r["id"] == region or r["name"] == region), None)
        if chosen is None:
            raise ValueError("No region with this id or name; look without region lists them")
        members = {i["id"]: i for i in items}
        inside = set(chosen["members"])
        view["region"] = {"id": chosen["id"], "name": chosen["name"],
                          "things": [{"title": members[m]["title"], "proven": members[m]["proven"], "text": members[m]["text"][:200], "source": members[m].get("source", "")} for m in chosen["members"]],
                          "ideas": [{"id": i["id"], "title": i["title"], "status": i["status"]} for i in ideas if (i.get("closest") or [{}])[0].get("id") in inside]}
    if full:
        keep = ("id", "kind", "title", "text", "tags", "proven", "source", "measures", "x", "y", "cell")
        view["map"] = {"grid": atlas["grid"], "axes": atlas["axes"], "items": [{k: i[k] for k in keep if k in i} for i in items]}
    return view


def _brief(view, coverage):
    """The look an agent gets by default: what to do next and the few facts behind it, in well under a thousand
    tokens even on a large atlas. `detail` returns the longer lists; `region` opens one region."""
    covered = sum(g["state"].startswith("covered") for g in coverage)
    return {"atlas": view["atlas"], "brief": "written" if view.get("brief") else "missing", **({"openQuestions": len(view["openQuestions"])} if view.get("openQuestions") else {}),
            **({"toDecide": [row["area"] + ": " + row["ask"] for row in view["toDecide"]], "theyAlwaysWant": view["theyAlwaysWant"],
                **({"agentsNoted": view["agentsNoted"]} if view.get("agentsNoted") else {})} if view.get("toDecide") else {}), "counts": {**view["counts"], "goalsCovered": covered},
            "next": view["next"][:3], "stuck": view["stuck"],
            "awareness": {**view["awareness"], "notLookedAt": view["awareness"]["notLookedAt"][:3], "noGoalMentionsIt": view["awareness"]["noGoalMentionsIt"][:2]},
            "leastCoveredGoals": [{"title": g["title"], "state": g["state"].split(" (")[0], "nearest": [n["title"] for n in g["nearest"][:2]]}
                                  for g in coverage if not g["state"].startswith("covered")][:3],
            "emptySpots": [{"id": t["id"], "between": t["between"][:2]} for t in view["emptySpots"][:3]],
            # "around" is the thing at the middle of the region: the name to use when you talk to a person about it.
            "regions": [{"id": r["id"], "around": r["label"], "things": r["things"], "ideas": r["ideas"]} for r in view["regions"][:5]],
            "methodsNotTriedYet": view["methodsNotTriedYet"][:1],
            "ideas": [{"id": i["id"], "title": i["title"], "status": i["status"]} for i in view["ideas"][-5:]],
            "more": "detail=true: every goal, blind spots, best per square. region=<id>: one region in full."}


def propose(root, atlas_id, ideas):
    """Place ideas on the map. Copies of existing work or earlier ideas are refused."""
    if not isinstance(ideas, list) or not ideas:
        raise ValueError("ideas must be a non-empty list")
    path = _path(root, atlas_id)
    from .core import LENSES
    lens_ids = {row["id"] for row in LENSES}
    with locked(path):
        record = _load(root, atlas_id)
        atlas = build_map(root, record)
        threshold = atlas["encoder"]["duplicateThreshold"]
        earlier = [(_idea_text_vector(atlas, i), i["title"]) for i in record["ideas"]]
        spots = {t["id"]: t for t in _spots(root, record, atlas)}
        placed, refused = [], []
        for raw in ideas:
            if not isinstance(raw, dict):
                raise ValueError("Each idea is an object with a title and a text")
            title, text = _clean(raw.get("title"), 120), _clean(raw.get("text"), MAX_TEXT)
            if not title or len(text) < 40:
                raise ValueError("Each idea needs a title and a text of at least 40 characters that says how it works")
            if len(record["ideas"]) >= MAX_IDEAS:
                raise ValueError(f"An atlas holds at most {MAX_IDEAS} ideas")
            tags = _tags(raw.get("tags"))
            text_vector = atlas["encode"]([title + ". " + text])[0]
            copies = [(cosine(text_vector, v), it["title"], "existing work") for v, it in zip(atlas["textVectors"], atlas["items"]) if it["kind"] == "existing"]
            copies += [(cosine(text_vector, vector), earlier_title, "your earlier idea") for vector, earlier_title in earlier]
            top = max(copies, default=(0., "", ""))
            if top[0] >= threshold:
                refused.append({"title": title, "sameAs": top[1], "what": top[2], "similarity": round(top[0], 3),
                                "do": "Change the mechanism, not the wording, or aim at an empty spot."})
                continue
            vector = _vector(text_vector, tags)
            place = _place(atlas, vector)
            idea = {"id": uuid.uuid4().hex[:12], "title": title, "text": text, "tags": tags, "status": "untested",
                    "lens": raw.get("lens") if raw.get("lens") in lens_ids else None, "at": time.time(),
                    **place}
            earlier.append((text_vector, title))
            spot = spots.get(str(raw.get("spot") or ""))
            if spot:
                idea["landing"] = {**seeded._landing(spot, vector, place["cell"]), "spot": spot["id"]}
            goal_rows = [(cosine(vector, v), it["title"]) for v, it in zip(atlas["vectors"], atlas["items"]) if it["kind"] == "goal"]
            if goal_rows:
                best = max(goal_rows)
                idea["goal"] = {"title": best[1], "closeness": round(max(best[0], 0.), 3)}
            # The agent may say outright which goals an idea is for; a passed idea then covers them, whatever the wording.
            named = {str(g).strip().lower() for g in (raw.get("serves") or []) if str(g).strip()} if isinstance(raw.get("serves"), list) else set()
            idea["serves"] = [it["id"] for it in atlas["items"] if it["kind"] == "goal" and (it["id"] in named or it["title"].lower() in named)]
            unknown = named - {it["id"] for it in atlas["items"]} - {it["title"].lower() for it in atlas["items"] if it["kind"] == "goal"}
            if unknown:
                idea["servesUnknown"] = sorted(unknown)[:4]
            record["ideas"].append(idea)
            placed.append(_idea_view(idea))
        record["updatedAt"] = time.time()
        _written(root, record)
        atomic_json(path, record)
    return {"atlas": atlas_id, "placed": placed, "refused": refused, "stuck": _stuck(record["ideas"]),
            "then": "Ideas stay untested until you call test with evidence the host can read."}


def test(root, atlas_id, idea_id, check, summary="", *, evidence_root=None):
    """Judge one idea from real evidence and offer it to its map square.

    Evidence paths resolve inside ``evidence_root`` (the chat's own folder) when given, else inside ``root``.
    """
    path = _path(root, atlas_id)
    judge = get_judge(JUDGE)
    frozen = judge_identity(JUDGE)
    with locked(path):
        record = _load(root, atlas_id)
        idea = next((i for i in record["ideas"] if i["id"] == idea_id), None)
        if idea is None:
            raise ValueError("No idea with this id in the atlas")
        atlas = build_map(root, record)
        _sync_archive(root, record, atlas)
        place = _place(atlas, _idea_vector(atlas, idea))
        idea.update(xy=place["xy"], cell=place["cell"], check=check if isinstance(check, dict) else None)
        result = checked(judge(_option(idea), {"root": str(Path(evidence_root or root).resolve()), "cell": place["cell"]}))
        ran = not result["evidence"][0].startswith("NOT RUN")
        if ran:
            idea.update(status="passed" if result["passed"] else "failed", judge=result, summary=_clean(summary, 600), testedAt=time.time())
            kept = Archive(root, directory=_base(root) / atlas_id).offer(_option(idea), result, context=atlas["key"], judge_identity=frozen)
        else:
            kept = {"kept": False}
        record["updatedAt"] = time.time()
        _written(root, record)
        atomic_json(path, record)
    return {"atlas": atlas_id, "idea": idea_id, "status": idea["status"], "ran": ran, "passed": bool(ran and result["passed"]),
            "score": round(quality(result), 3), "evidence": result["evidence"], "keptAsBestInItsSquare": bool(kept["kept"]),
            "note": None if ran else "Nothing was recorded: the idea is still untested. Produce a file the host can read and try again."}


def scout(root, atlas_id=None, query=None, *, workspace=None, limit=4):
    """Search around the agent for things that already exist; nothing is added. Defaults to the least covered goal."""
    from .atlas_search import capabilities, scout as search
    have, what = [], str(query or "").strip()
    if not atlas_id and not what:
        return capabilities(root)  # no question asked: what this agent can do here at all
    if atlas_id:
        record = _load(root, atlas_id)
        have = [i["title"] for i in record["items"]]
        if not what:
            goals = _goal_coverage(build_map(root, record), record["ideas"])
            what = (goals[0]["title"] + ". " + next(i["text"] for i in record["items"] if i["id"] == goals[0]["id"])) if goals else record["question"]
    return {"atlas": atlas_id, **search(root, what, workspace=workspace, have=have, limit=limit)}

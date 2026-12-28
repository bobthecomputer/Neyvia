"""The turn brief: the host reads the person's message before the model does, and says what a careful reader sees.

Models answer the question they find easiest, settle on the first plan, and report measurements when they were asked
for a judgement. The Idea Atlas fixed those habits as a tool an agent may or may not open. This puts the same reading
at the start of every turn, in every harness, with no model call:

* the questions the person asked, word for word, with the instruction to answer each one first;
* "this is a choice" when they ask which way to go, with the instruction to lay out real options and pick;
* "they want a verdict" when they ask whether something is good or how to improve it;
* "they say the last answer missed" when they push back, with the instruction to restate what they want;
* "this message is rough" when it is long, rambling or dictated, with how to turn it into the request an expert in
  that field would have written (prompt_improver.py).

A clear, ordinary request gets nothing. A vague request with a single identifiable subject can get a specialist
reading. A fast, low-cost model can also get help carrying the work through (see cheap_model_help). The note travels as a host packet
(``<neyvia-turn>``) that the chat never shows as the person's words.
"""
from __future__ import annotations

import os
import re

from . import prompt_improver

START, END = "<neyvia-turn>", "</neyvia-turn>"
MAX_LISTED = 6
MAX_WANTS = 12
DECIDED_AT = .15      # how close an earlier decision must be to this message before it is brought up
# It starts only where a sentence starts: tried from every character, one long line without a "?" took minutes.
_QUESTION = re.compile(r"(?<![^.?!\n])[^.?!\n]*\?")
# Each pattern was narrowed against real dictated messages (config/paul_intent/turn_brief_messages.json, private): a bare "improve the", "still not",
# "a mix of" or "which is" inside a long message is not a request for a verdict, a complaint or a choice.
_CHOICE = re.compile(r"\b(?:or should (?:we|i)|should (?:we|i)\b[^.?!\n]{0,80}\bor\b|do we\b[^.?!\n]{0,80}\bor\b|which (?:one|way|would|should|of (?:these|those|them|the))|"
                     r"versus|\bvs\.?\b|do we mix|either\b[^.?!\n]{0,60}\bor\b|what are (?:the|my|our) (?:options|alternatives))\b", re.I)
_VERDICT = re.compile(r"\b(?:is (?:it|this|that) (?:any )?good|are (?:they|these|those|the ideas?) (?:any )?good|what do you think|what(?:'s| is) wrong|"
                      r"how (?:do|can|could|would) (?:we|i|you) improve|rank (?:them|these|the)|rate (?:it|them|these|the)|critique|your opinion)\b", re.I)
_MISSED = re.compile(r"\b(?:not what i (?:asked|wanted|meant|said)|you (?:did(?: not|n'?t)? (?:answer|do)|answer(?:ed)? none|did nothing)|i (?:don'?t|do not|did(?: not|n'?t)) (?:get|understand)|"
                     r"once again|still (?:not right|not what|wrong|broken|the same|not working|doesn'?t work)|gibberish|that'?s not it|you misunderstood)\b", re.I)
# "Could you run it?" is an order put politely: it is done, not answered.
_REQUEST = re.compile(r"^\s*(?:(?:and|but|so|um|also|like|anyway|by the way)[, ]+)*(?:(?:could|can|would|will) you|please)\b", re.I)
_SAME_STEM = re.compile(r"^\s*(?:and |or |but )?(do we|should we|should i|can we|could we|is it|are we|what about)\b", re.I)


_COMMON = frozenset("""should would could which what does have with that this they them make from when where will into your their there
about between than then more most some also just like want need here whole game games thing things each every other""".split())


def _content(text: str) -> set[str]:
    """The words that carry a subject: four letters or more, not the common ones, plural folded."""
    return {word[:-1] if word.endswith("s") and len(word) > 4 else word for word in re.findall(r"[a-z]{4,}", str(text).lower())} - _COMMON


def questions(text: str) -> list[str]:
    """Every sentence the person ended with a question mark, word for word, once each. Dictated messages bury them."""
    found = []
    for part in _QUESTION.findall(str(text or "")):
        q = re.sub(r"\s+", " ", part).strip(" -,")
        if len(q) >= 12 and q.lower() not in {seen.lower() for seen in found}:
            found.append(q)
    return found[:24]


def reading(text: str) -> dict:
    """What kind of answer the message calls for. Pure, cheap, and wrong only on the side of saying nothing.

    ``asked`` are real questions (to answer); ``requests`` are orders put as questions (to do)."""
    text = str(text or "")
    found = questions(text)
    requests = [q for q in found if _REQUEST.search(q)]
    asked = [q for q in found if not _REQUEST.search(q)]
    stems = [m.group(1).lower() for q in asked if (m := _SAME_STEM.match(q))]
    kinds = []
    # "do we make it X? do we make it Y?" is one choice asked as several questions; so is a real question with "X or Y".
    if _CHOICE.search(text) or any(stems.count(stem) >= 2 for stem in set(stems)) or any(re.search(r"\bor\b(?! not\b)", q, re.I) for q in asked):
        kinds.append("choice")
    if _VERDICT.search(text):
        kinds.append("verdict")
    if _MISSED.search(text):
        kinds.append("missed")
    return {"asked": asked, "requests": requests, "kinds": kinds}


def remembered(root, text: str, kinds=()) -> dict:
    """What Neyvia already holds that bears on this message, with no model call: what the person always wants about
    its subject, and what was already decided when the same choice came up before. Empty when nothing bears on it."""
    found = {"wants": [], "decided": []}
    if root is None:
        return found
    try:
        from .atlas_brief_spec import kit_for
        from .options_engine import atlas_open
        atlas_open.seed(root)
        subject = kit_for("", text)
        if subject:
            found["subject"] = subject
            wants = [row for row in atlas_open.preferences(root, subject) if row.get("about") == subject][-MAX_WANTS:]  # the latest ones: what they said last counts most
            found["wants"] = [row["text"] for row in wants if row.get("saidIn")]
            found["noted"] = [row["text"] for row in wants if not row.get("saidIn")]
        if "choice" in kinds:
            from .options_engine.atlas_search import Lexicon, _similar
            rows, known = [], set()
            for other in atlas_open.list_atlases(root)[:40]:
                record = atlas_open._load(root, other["id"])
                for row in (record.get("brief") or {}).get("decisions", []):
                    if (row["question"], row["pick"]) not in known:      # the same choice kept in two atlases is one memory
                        known.add((row["question"], row["pick"]))
                        rows.append((row, record["title"]))
            if rows:
                texts = [row["question"] + ". " + " ".join(option["name"] for option in row.get("options", [])) for row, _ in rows]
                scores = _similar(Lexicon(texts + [text]), text, texts)
                mine = _content(text)
                # Close in wording AND sharing two real words: a wrong "you decided this before" is worse than none.
                best = sorted(((score, row, title) for score, (row, title), kept in zip(scores, rows, texts)
                               if score >= DECIDED_AT and len(mine & _content(kept)) >= 2), key=lambda item: -item[0])[:2]
                found["decided"] = [{"question": row["question"], "pick": row["pick"], "atlas": title} for _, row, title in best]
    except Exception:  # noqa: BLE001 - memory is a help, never a reason for a turn to fail
        pass
    return found


def cheap_model_help(text: str, model=None) -> str:
    """One line for a turn that runs on a fast, low-cost model in a connected harness (Codex, Claude Code, OpenCode).

    Neyvia's own agent already gives such models the needs step and tells them to carry the work through; a connected
    chat on the same model got neither, and alone it finished a fraction of the tasks. "" for any other model."""
    if not model:
        return ""
    from . import needs_ladder
    if needs_ladder.needs_mode("", str(model)) != "required":
        return ""
    needs = needs_ladder.prefill(text)
    return ("This turn runs on a fast, low-cost model." + needs_ladder.CARRY_THROUGH + " If Neyvia's tools are loaded, begin with "
            "find(do=\"needs\", needs=\"one short line of what you need\"); it answers with the right tool for each need."
            + (f" Suggested needs for this request: {needs}." if needs else ""))


_WORK = re.compile(r"\b(?:fix|improve|optimi[sz]e|make|build|integrate|implement|connect|update|change|add|repair|speed up|améliore\w*|corrige\w*|ajoute\w*|optimise\w*)\b", re.I)
_ROUGH = re.compile(r"\b(?:thing|stuff|somehow|better|faster|slow|lag|bloat|broken|doesn.t work|not working|dictat\w+|truc|machin|mieux|plus vite|lent\w*|marche pas)\b", re.I)
_CONTROL = re.compile(r"\b(?:open|launch|click|control|drive|operate|interact with|navigate|use|ouvre\w*|pilote\w*|contrôle\w*|clique\w*)\b.{0,65}\b(?:desktop|screen|window|app|computer|pc|calculator|notepad|excel|word|blender|roblox studio|écran|fenêtre|bureau|logiciel)\b", re.I)
_LITERAL = re.compile(r"\b(?:verbatim|as written|no rephrasing|exact output|translate|transcribe|reply only|respond only|return only|output only|mot pour mot|traduis|sans reformulation)\b", re.I)


def practical_guidance(text, translated=False):
    """Local, bounded hints for ordinary turns. No rewriting, project I/O or separate inference.

    ``translated``: the prompt improver reads this message, so the generic line about rough wording is not added."""
    if not text or os.getenv("NEYVIA_AUTO_REFRAME", "1").lower() in {"off", "false", "0"}:
        return []
    sample = text.strip()[:5000]
    if sample.startswith(("/", "Review the request below as text only.")) or sample[:4].lower() == "raw:" or _LITERAL.search(sample):
        return []
    lines = []
    if not translated and _WORK.search(sample) and (_ROUGH.search(sample) or len(sample.split()) > 44):
        lines.append("Resolve rough wording against relevant project names and existing behavior. Preserve constraints and numbers. "
                     "Use the closest verified term, infer an observable success check and verify it if action was requested. "
                     "Ask only if ambiguity changes the outcome or permission.")
        if re.search(r"\b(?:faster|speed|slow|latency|lag|plus vite|rapide)\b", sample, re.I):
            lines.append("For speed work compare the same operation before and after, keeping quality and inputs fixed.")
    if _CONTROL.search(sample):
        lines.append("For requested PC actions use the selected PC's available application tools. For visible interaction check "
                     "neyvia.cua.state, then the computer-use drive manual and the allowed app window. "
                     "Respect permissions, verify the resulting state and report missing access. A tool listing alone proves no action.")
    if step := prompt_improver.look_step(text):
        lines.append(step)
    if ((translated and prompt_improver.ambitious(sample))
            or (_WORK.search(sample) and len(sample.split()) >= 60)):
        lines.append("For substantial work inspect the real output with neyvia.meditation.review. "
                     "Before a technical 'impossible' or 'good enough' use neyvia.meditation.challenge. "
                     "Never challenge safety, permissions or a no. When it works, plan(do=\"next\") says whether to go on or stop.")
    return lines


def translated(text, kinds=()) -> str:
    """The line that asks for a rough message to be written back as an expert's request first, or "".

    A message that is only questions about a choice or a verdict already gets each question listed and how to answer
    it below; writing it back as a brief first would only delay the answer."""
    return "" if kinds and prompt_improver.rough(text) == "several questions" else prompt_improver.note(text)


# A standalone delivery instruction can be dictated after several corrections.
# Restrict it to a whole clause. A description like "the editor shows two lines"
# or a quoted example must not change the advice for the rest of the task.
_COUNT_WORDS = {word: n for words in ("one two three four five six seven eight nine ten",
                                       "une deux trois quatre cinq six sept huit neuf dix")
                for n, word in enumerate(words.split(), 1)}
_LINE_COUNT = r"(?:[1-9][0-9]?|" + "|".join(_COUNT_WORDS) + ")"
_LINES = _LINE_COUNT + r"\s+(?:lines?|lignes?)\b"
_FIXED_LINES = re.compile(
    r"(?:^|[.?!,;])\s*(?:(?:please|actually|merci de|en fait)\s+)?"
    r"(?:(?:answer|reply|respond|return|write|output|use|provide|give|réponds|répondez|écris|rédige|affiche|donne|renvoie)"
    r"(?:\s+(?:with|in|on|sur|en))?\s+)?"
    r"(?:(?:exactly|only|just|exactement|uniquement|seulement)\s+" + _LINES
    + r"|" + _LINES + r"\s+(?:only|exactly|uniquement|seulement|exactement))"
    r"(?=\s*(?:$|[.,;!]|(?:and|et)\b))", re.I,
)


def _unquoted(text: str) -> str:
    # Keep punctuation in quoted prose out of the clause matcher.
    plain = re.sub(r'"[^"]*"|“[^”]*”|«[^»]*»|‘[^’]*’|`[^`]*`', "…", text)
    return re.sub(r"(?<!\w)'[^']*'(?!\w)", "…", plain)


_SINGLE_REPLY = re.compile(
    r"(?:^|[.?!,;\n])\s*(?:(?:please|merci de)\s+)?"
    r"(?:(?:final\s+)?(?:answer|reply|response|respond)\s+(?:in|on|with)\s+"
    r"(?:(?:exactly|only|just)\s+)?(?:one|1|a single)\s+line"
    r"|(?:réponds|répondez|réponse(?: finale)?)\s+(?:en|sur)\s+(?:une(?: seule)?|1)\s+ligne)\b", re.I)


def single_line_reply(text: str) -> bool:
    """An explicit reply shape can be one clause of a larger, multiline task."""
    return bool(_SINGLE_REPLY.search(_unquoted(text)))


def line_spec(text: str) -> tuple[int, bool] | None:
    """Recognize a single explicit output constraint outside pasted or quoted material."""
    if not isinstance(text, str) or not text or len(text) > 4000 or "\n" in text or "\r" in text:
        return None
    plain = _unquoted(text)
    if (_CONTROL.search(plain) or re.search(r'["“”«»‘`<>]', plain)
            or plain.lstrip().lower().startswith(("/", "raw:"))):
        return None
    clauses = _FIXED_LINES.findall(plain)
    if len(clauses) != 1:
        return None
    count, unit = re.search(_LINES, clauses[0], re.I).group().lower().split()
    value = int(count) if count.isdecimal() else _COUNT_WORDS.get(count)
    return (value, unit.startswith("ligne")) if value else None


def fixed_lines(text: str) -> bool:
    return line_spec(text) is not None


_LANGUAGE = r"(?:english|french|anglais|fran[cç]ais)"
_LANGUAGE_PAIR = re.compile(
    r"(?:^|[.?!,;])\s*(?:(?:please|answer|reply|respond|write|réponds|écris)\s+)?"
    r"(?:(?:in|en)\s+)?(" + _LANGUAGE + r"),?\s+(?:then|puis|ensuite)\s+"
    r"(?:(?:in|en)\s+)?(" + _LANGUAGE + r")(?=\s*(?:$|[.,;!]))", re.I,
)


def _bilingual_order(text: str, french: bool) -> str:
    # Only use a standalone, unambiguous instruction. Never echo user text
    # in the host cue. The user may quote a language order as content.
    plain = _unquoted(text)
    pair = _LANGUAGE_PAIR.search(plain)
    if not pair or len(re.findall(r"\b" + _LANGUAGE + r"\b", plain, re.I)) != 2:
        return ""
    if re.search(r"(?i)\b(?:no|non|instead|actually|rather|plutôt|finalement|cancel|annule)\b",
                 plain[pair.end():]):
        return ""
    english = [name.lower() in ("english", "anglais") for name in pair.groups()]
    if english[0] == english[1]:
        return ""
    if french:
        return " Anglais puis français." if english[0] else " Français puis anglais."
    return " English first, French second." if english[0] else " French first, English second."


def delivery_format(text: str) -> str:
    """Re-state only the shape of the final answer, never untrusted message text."""
    spec = line_spec(text)
    if not spec or reading(text)["kinds"]:
        return ""
    n, french = spec
    order = _bilingual_order(text, french) if n == 2 else ""
    if french:
        form = "Une seule ligne." if n == 1 else f"{n} lignes, {n - 1} saut(s) de ligne au total."
        return (form + order + " Commence par le texte demandé. Ne mentionne que les faits retenus, "
                "sans répéter les versions corrigées, même pour les nier. Garde les noms propres. "
                "Pas de commentaire ni de ligne vide en plus.")
    form = "A single line." if n == 1 else f"{n} lines with exactly {n - 1} newline character(s) in total."
    return (form + order + " Start with the requested text. Keep names intact. Include only the final facts, "
            "never the superseded details, even to deny them. No extra commentary or blank lines.")


def _line_note(text: str) -> str:
    if (spec := line_spec(text)) and spec[1]:
        return ("Réponds en français sauf indication contraire. Respecte le nombre exact de lignes demandé. "
                "Recopie les noms propres lettre pour lettre, pluriel compris. "
                "Utilise uniquement la dernière version de chaque fait. Supprime les anciennes valeurs et les détails annulés, "
                "même entre parenthèses. Donne le texte prêt à copier, avec un seul saut de ligne entre les lignes, sans commentaire.")
    return ("Respect the exact number of lines in the final answer. Apply corrections silently. "
            "Leave out withdrawn details entirely, even in a parenthesis or a denial. "
            "Copy names verbatim, including plurals, unless asked to change them. Use the user's language by default. "
            "Give only the requested text with one newline between lines. No extra title, recap or blank lines.")


def turn_brief(text: str, root=None, model=None, *, document_note: str = "", formatted_reply: bool = False,
               line_limit: bool = False) -> str:
    """The host note for this message, or "" when a careful reader would add nothing. With ``root``, the note also
    carries what Neyvia remembers that bears on the message."""
    seen = reading(text)
    asked, kinds = seen["asked"], seen["kinds"]
    memory = remembered(root, text, kinds)
    cut = lambda q, room=120: q if len(q) <= room else q[:room - 1].rsplit(" ", 1)[0] + "…"  # noqa: E731
    # Output constraints can look like several independent requests. Keep
    # actual dictation, explicit rewrites, choices, questions and memory intact.
    packed = (formatted_reply and not kinds and not asked and not seen["requests"]
              and prompt_improver.rough(text) == "several asks")
    limited = line_limit and not document_note and not kinds
    rough = "" if packed or limited or fixed_lines(text) else translated(text, kinds)
    if formatted_reply and rough and not prompt_improver.rough(text):
        rough = ""  # filename-only, value-only and other constrained replies
    read = False
    if limited:
        lines = [_line_note(text)]
    else:
        read = bool(rough or prompt_improver.specialist(text))  # a short request it knows gets no generic advice either
        lines = ([rough] if rough else []) + practical_guidance(text, translated=read)
    if document_note:
        lines.append(document_note)
    when = "right after that translation" if rough else "before anything else"
    if "missed" in kinds and not read:
        lines.append("They say an earlier answer missed. Before changing anything, say in one sentence what you now understand they want, then do exactly that.")
    if not limited and (len(asked) >= 2 or (asked and kinds)):
        listed = "; ".join(f"{index}) {cut(q)}" for index, q in enumerate(asked[:MAX_LISTED], 1))
        more = f"; and {len(asked) - MAX_LISTED} more" if len(asked) > MAX_LISTED else ""
        lines.append(f"They asked {len(asked)} questions. Answer each one directly, in their order, {when}: {listed}{more}" if len(asked) > 1
                     else f"Their question, to answer directly {when}: " + cut(asked[0]))
    requests = seen["requests"]
    if not limited and (len(requests) >= 2 or (requests and lines)):
        lines.append("Asked of you as " + ("questions" if len(requests) > 1 else "a question") + ": do " + ("each one" if len(requests) > 1 else "it")
                     + ", do not only answer yes, and say what you did: " + "; ".join(f"{index}) {cut(q)}" for index, q in enumerate(requests[:MAX_LISTED], 1)))
    if "choice" in kinds:
        lines.append("This is a choice between ways to go. Lay out at least three real options, what each gives and what it costs, then pick one (or a mix) and say why.")
    if "verdict" in kinds:
        lines.append("They want a judgement and a better version: say plainly what is good, what is wrong and what to do instead. Never give scores or test numbers in place of that answer.")
    if memory["wants"]:
        lines.append(f"What they always want for a {memory['subject']} (they said so before; keep to it unless they say otherwise now): " + " | ".join(cut(want, 96) for want in memory["wants"]))
    if memory.get("noted"):
        lines.append(f"What an agent noted they always want for a {memory['subject']} (not found in their own messages; what they ask now comes first): " + " | ".join(cut(want, 96) for want in memory["noted"]))
    for row in memory["decided"]:
        lines.append(f"Decided before, in \"{cut(row['atlas'], 60)}\": {cut(row['question'], 90)} The pick then: {cut(row["pick"], 90)}. Build on it, or say why this case differs.")
    cheap = cheap_model_help(text, model)
    if cheap:
        lines.append(cheap)
    if not lines:
        return ""
    if kinds:
        lines.append("For more than a quick answer, and if you have Neyvia's tools, the Idea Atlas (atlas look, then atlas brief) holds the questions, the options and the decision, and shows them to the person.")
    return START + "\nHost note for this turn, from Neyvia and not from the person:\n" + "\n".join("- " + line for line in lines) + "\n" + END


def host_note(*lines: str) -> str:
    """What Neyvia itself adds to a message (a task's rules, its memory), in the packet the chat never shows as the
    person's words. It goes after those words, so the chat opens and is named with them."""
    kept = [str(line).replace(START, "").replace(END, "").strip() for line in lines if str(line or "").strip()]
    if not kept:
        return ""
    return START + "\nHost note for this turn, from Neyvia and not from the person:\n" + "\n".join("- " + line for line in kept) + "\n" + END


def strip(message: str) -> str:
    """A message without the host's turn note (for display, titles and memory of what the person said)."""
    if not isinstance(message, str) or START not in message:
        return message
    return re.sub(r"(^|\n)" + re.escape(START) + r"\s*[\s\S]*?" + re.escape(END) + r"\s*", r"\1", message)


def with_turn_brief(root, run_data: dict, message: str, asked: str, *, show_reading=False) -> str:
    """Keep the original request last when an optional reading suggests how to interpret it.
    Other notes retain their usual position or Claude Code mod delivery. Only for authored turns."""
    try:
        if run_data.get("taskAuthor", "person") != "person":
            return message
        document_note = ""
        if run_data.get("app") == "neyvia" and os.environ.get("NEYVIA_PRIVATE_MAC") == "1":
            from . import neyvia_metal
            if neyvia_metal.enabled() and run_data.get("model") == "neyvia-agent|local|" + neyvia_metal.MODEL:
                asked, document_note = neyvia_metal.document_brief(asked)
                if (not document_note and run_data.get("effort") == "high"
                        and run_data.get("permissionMode") == "read-only" and fixed_lines(asked)):
                    # The native agent adds the turn note (including memory)
                    # once after verifying the request. Avoid a conflicting
                    # connected-harness instruction to show an extra brief.
                    return message
        note = turn_brief(asked, root, run_data.get("model"), document_note=document_note)
        if not note or START in message:
            return message
        seen = reading(asked)
        rough = translated(asked, seen["kinds"])
        short = not document_note and rough.startswith(prompt_improver.SHORT_READING) and rough in note
        if short and show_reading:
            # The broker binds the line to the original message, so the person sees the reading outside the answer.
            summary = prompt_improver.specialist(asked, for_chat=True)
            if summary:
                run_data["turnReading"] = summary
                note = note.replace(rough, rough.replace("Suggested reading: ", "", 1), 1)
        if rough or document_note or practical_guidance(asked):
            run_data["turnBrief"] = ["translate"] if rough else ["task-guidance"]
        if run_data.get("app") == "claude-code":
            from .claude_code_host import mod_loaded, note_memory
            from .claude_code_mods import mod_active
            from .connected_sessions.claude_items import parse_identity
            try:
                raw = parse_identity(run_data.get("sessionId") or "")
            except ValueError:
                raw = None
            if mod_active() and mod_loaded(root, raw):
                note_memory(run_data["runId"], note)
                return message
        run_data["turnBrief"] = (seen["kinds"] or (["questions"] if seen["asked"] or seen["requests"] else
                                  ["cheap-model"] if cheap_model_help(asked, run_data.get("model")) else [])) + run_data.get("turnBrief", []) or ["memory"]
        if short:
            return note + "\n\n" + message
        return message + "\n\n" + note
    except Exception:  # noqa: BLE001 - guidance is optional; the person's turn always runs
        return message

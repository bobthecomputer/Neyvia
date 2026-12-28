"""The prompt improver: a rough or dictated message becomes the request an expert in that field would have written.

The host can supply one concrete, optional direction for a named subject. The working agent
resolves names, constraints and ambiguous subjects in context. No extra inference call.

An earlier version also quoted "limits found in their words" and named a technical term from a fixed list. Read by hand
on real dictated messages (17 Dec), about 4 in 10 of those limits were ordinary sentences, and 7 in 10 "tail latency"
labels were about something else (a robot that turns slowly, more helpers to go faster). A speed word alone still never
selects a domain, and the original always wins over a suggested interpretation.

``raw:`` at the start of a message sends it as typed. NEYVIA_PROMPT_IMPROVER=off switches the note off.
"""
from __future__ import annotations

import os
import re

LONG_WORDS = 120  # long enough that something gets dropped even with one ask
BUSY_WORDS = 50  # with several asks or buried questions this much is already worth writing back
PACKED = (30, 4)  # and this many words when they hold this many asks
MAX_CHARS = 16000  # past this it is a written spec, not a rough message

# One example carries the form better than any rule: without it a small model wrote "term: ...; check: ..." on every line,
# or a paragraph of its own before the list and 450 words in all.
SHAPE = (
    "**As I read it**\n"
    "1. (exact part) \u2192 (change at the requested scale, in the field's own terms, and what can be seen, "
    "counted or timed when it is right)\n"
    "2. (next ask) \u2192 (...)\n"
    "Only if needed, quote what must stay or give the uncertain word and how you read it."
)
METHOD = (
    "Read to the end. Later corrections win. Discard background talk, resolve dictated names against the project "
    "and flag uncertain ones. One line per ask, including complaints and wishes. Example — Tower menu \u2192 "
    "Show cost and old and new damage on selection. A new player can tell what they get before buying. "
    "Keep scope, numbers and constraints. Label your picks. Verify suspected causes. Ambiguity never grants permission."
)

_EXPLICIT = re.compile(r"\b(?:rephrase|reword|re-?write)\b[^.?!\n]{0,40}\b(?:prompt|message|request|this|that)\b|"
                       r"\b(?:improve|clean up|sharpen|fix) (?:my|the|this|that) (?:prompt|message|request)\b|"
                       r"\b(?:prompt|message) (?:should|to) be (?:rephrased|reworded|improved|rewritten)\b", re.I)
_LITERAL = re.compile(r"\b(?:verbatim|no rephrasing|exact output|reply only|respond only|mot pour mot|sans reformulation)\b", re.I)
_ASK = re.compile(r"\b(?:can you|could you|i (?:want|need|would like)|you (?:should|need|must|have to)|we (?:should|need)|"
                  r"there (?:should|needs to)|make|build|fix|check|add|remove|show|launch|continue|redo|improve|write|"
                  r"create|find|change|look into|work on)\b", re.I)
# Dictation joins its asks with commas: "it should ring, and dont change the name, oh and I want to pick the minutes" is
# one sentence and three asks. Counted by sentence, 1 rough message in 9 went as typed (17 Dec, 1,427 real ones).
_CLAUSE = re.compile(r"[,;]\s+|(?<!\s)\s+(?=(?:and|but|also|plus|then|oh|so)\s+(?:also|it|you|we|i|the|please|make|add|fix|check|remove|don'?t|"
                     r"do not|no)\b)", re.I)
_LIMIT = re.compile(r"\b(?:should|needs? to|must|has to|have to)\b|"
                    r"\b(?:don'?t|do not|never|no more|stop)\b(?! (?:know|get|understand|see|think|care|mind|like))", re.I)
_POLITE = re.compile(r"\b(?:can|could|would|will) you\b|\bplease\b", re.I)  # an order dressed as a question
# "It's not clear at all. I don't get it." names no ask, and is the message that most needs translating.
_COMPLAINT = re.compile(r"\b(?:not (?:clear|good|enough|what i)|unclear|don'?t (?:get|understand|see|know (?:what|why|how))|"
                        r"do not (?:get|understand|see)|(?:pretty|really|so|is|it'?s|looks?|feels?) (?:bad|ugly|horrible|terrible|weird|wrong|off|cheap|shit|slow|broken)|"
                        r"doesn'?t (?:work|do (?:nothing|anything)|feel|look)|froze|stuck|random(?:ly)?)\b", re.I)
_PASTED = re.compile(r"<pasted_content\b[\s\S]*?</pasted_content[^>]*>|```[\s\S]*?```")
# Another agent's brief, a task document or a goal that opens with its own headings is already written out.
_WRITTEN = re.compile(r"#{1,3}\s|<|(?:task|background)\b[^\n]{0,12}\((?:from|for)\b|you are (?:the|a|an)\b", re.I)

# Require a subject AND a quality gap. "Faster" alone tells us nothing about the field.
# Closed vocabulary. Share the chat line with the agent unless a technical
# check needs more room. Neither may copy arbitrary words from the message.
_SUBJECTS = {
    "material": (r"textures?|pbr|game materials?",
                 "Match the swatch and compare wear, grain and tiling near and far.",
                 "Match linear albedo to reference. Set distinct intact and worn roughness, contact wear and micro-normals. Break broad repeats with offset sampling. Compare before/after tiled close and at play distance in matched frontal and raking light."),
    "combat": (r"combat|sword strikes?|hit feel|boss (?:fight|battle)s?",
               "Tune hit timing and check the player has time to counter.",
               "Budget windup + active + recovery within the total. Give each hit a clear impact. Check the telegraph allows enough time for its counter using only available moves."),
    "movement": (r"platformer jump|jump(?:ing)? (?:physics|controls?|feel)|player movement",
                 "Tune acceleration and check stopping distance and input lag at play speed.",
                 "Tune acceleration, braking and input buffering. Check stopping distance and response to a late input at play speed."),
    "level": (r"(?:game |dungeon )?level (?:design|layout)|this level(?! of)|enemy variety|enemies",
              "Vary the threats and trace a winning route with the available moves.",
              "Give each threat a distinct tell, risk and player decision. Silently trace a winning route using only the allowed mechanics."),
    "form": (r"forms?(?! of)|checkout|dialog|buttons?|empty (?:state|screen)|sign[ -]?up|error message|progress screen",
             "Name the next action and check it fits the current state."),
    "navigation": (r"menus?|dashboard|settings (?:screen|page)|interface|ui|hud|toolbar|sidebar|navigation",
                   "Group controls by task and check the selection at the narrowest width."),
    "story": (r"dialogue|story|novel|opening (?:line|paragraph)|scene in .{0,15}book",
              "Keep the voice, use concrete detail and check the rhythm aloud."),
    "copy": (r"e-?mails?|reports?|announcements?|(?:product|website|sales) copy|headline|instructions|paragraph|article|draft|essay",
             "Tighten the wording and check facts, timing and tone against the source."),
    "performance": (r"queries|query|code|functions?|algorithms?|endpoints?|database|lookup|api|cache|scripts?",
                    "Speed up the slowest step. Compare cost and results on the same input.",
                    "Verify the dominant cost. Consider indexing repeated scans or binary search on sorted data. Check complexity, order, ties and missing values."),
    "correctness": (r"code|parser|api|functions?|validation|cache|scripts?|(?:unit|regression|integration) tests?|queries|query",
                    "Trace the smallest failing input, boundary values and repeat calls."),
    "practice": (r"flash ?cards?|study plan|revision plan|quiz(?:zes)?|practice questions?",
                 "Prompt recall without giving the answer away. Verify against the source."),
    "concept": (r"explain|teach me|understand|learn|study|fractions?|algebra|recursion|probability|percentages?",
                "Work through the difficult step and check it with an example.",
                "Make the difficult step visible in a worked example at the learner’s level. Double-check the reasoning and arithmetic."),
}
_TOPICS = {key: re.compile(r"\b(?:" + pattern + r")\b", re.I)
           for key, (pattern, *_) in _SUBJECTS.items()}
_CODE_PART = re.compile(r"\b(?:js|javascript|ts|typescript|python|java|swift|rust|ruby|lua|sql|php|kotlin|go|gdscript)"
                        r"\s+(?:functions?|scripts?|queries|query|tests?|snippets?|code|parser)\b", re.I)
_BIG = re.compile(r"\b(?:triple[ -]?ay?|aaa|high[ -]end|overhaul|massive\w*|dramatic\w*|go big|rethink|a lot|way more|completely|barely changed)\b", re.I)
_SPOKEN = re.compile(r"\b(?:h[ .]+u[ .]+d|p[ .]+b[ .]+r|u[ .]+i|a[ .]+a[ .]+a)\b", re.I)
_SMALL = re.compile(r"\b(?:subtle|slightly|a little|tiny|minor|small (?:tweak|change)|light touch|touch up|no (?:big|major) changes?)\b", re.I)
_VAGUE = re.compile(
    r"\b(?:better|improve|cheap|plastic|cluttered|confus\w*|unclear|unhelpful|obvious|mess|clearer|clean(?:er| up)|"
    r"terrible|horrible|dull|weak|robotic|fake|wooden|salesy|vague|wordy|tighten|sharpen|too (?:easy|hard|much|loose)|"
    r"solid|properly|behave|dodgy|reliable|flaky|buggy|boring|stiff|unfair|hard to|struggling|lost|don.?t get|"
    r"won.?t stick|keep\w* (?:breaking|getting stuck)|more (?:life|useful|clearly)|help me (?:really )?(?:study|understand)|"
    r"make it (?:click|simple|sing)|fix (?:it|that)|less (?:flat|repetitive)|makes? no sense|easier to read)\b", re.I)
_SPEED = re.compile(r"\b(?:slow\w*|fast\w*|speed up|speed it up|latency|lag\w*)\b", re.I)
_SKIP = re.compile(
    r"\b(?:as written|translat\w*|transcribe|exactly \w+ lines?|return only|output only|leave it|never mind|"
    r"(?:don['’]?t|do not) (?:change|touch|edit|improve|rewrite|make|need|want|redo|rebuild)|no (?:changes?|edits?|need to|implementation)|"
    r"only(?! (?:slightly|a little|a bit))|solely|just (?:the|tell|explain|show|count)|without (?:moving|editing|rearranging)|"
    r"leave .{1,40} where (?:it is|they are)|"
    r"leave [^.!?\n]{1,60} alone|changed my mind|stop (?:work|here|now)|(?:keep .{0,55}|exactly )as (?:is|it is|they are)|"
    r"without changing (?:any |the )?(?:wording|copy)|review the request below as text only)\b", re.I)
_PRAISE = re.compile(r"\b(?:thanks for|thank you for|love (?:the|my|this)|i (?:like|liked|prefer)|"
                     r"(?:old|earlier|previous) .{1,40} (?:was|felt|looked) better|"
                     r"(?:is|looks?|feels?|got|became) (?:much |a lot |way )?(?:better|faster|cleaner|clearer|more useful))\b", re.I)
_KEEP = re.compile(r"\b(?:don['’]?t|do not) (?:change|touch|edit) (?:the |my )?"
                   r"(?:colou?rs?|palette|silhouette|layout|timing|name|price|length|meaning|tone)\b", re.I)


def subjects(text: str) -> list[str]:
    """Specific nouns win over a generic verb such as 'explain'."""
    hits = [key for key, pattern in _TOPICS.items() if pattern.search(text)]
    if "performance" in hits and "correctness" in hits:
        hits.remove("correctness" if _SPEED.search(text) else "performance")
    if "story" in hits and "copy" in hits and re.search(r"\bopening paragraph\b", text, re.I):
        hits.remove("copy")
    if len(hits) > 1 and "concept" in hits:
        hits.remove("concept")
    return hits


def named_part(text: str) -> str:
    """A single named deliverable shared by reading and correction capture.

    Copy a noun the person used. A broad study verb or multiple parts cannot
    identify which work a lesson belongs to.
    """
    topics = subjects(text)
    if len(topics) != 1 or topics[0] == "concept":
        return ""
    if topics[0] in ('correctness', 'performance'):
        # A function in a different language may need the opposite advice.
        matches = {m[0].casefold() for m in _CODE_PART.finditer(text)}
        if matches:
            return matches.pop() if len(matches) == 1 else ""
    matches = {m[0].casefold() for m in _TOPICS[topics[0]].finditer(text)}
    return matches.pop() if len(matches) == 1 else ""


def ambitious(text: str) -> bool:
    return bool(_BIG.search(text) and not _SMALL.search(text))

# What did gain, 26 Dec 2026 (docs/research/harness-evolution/keywords): the model seeing its own result and redoing
# it. Naming the field's keywords first, the idea it was tested against, did not hold up on fresh requests.
LOOK_STEP = ("Render or run what you make, look at the result yourself, and redo what falls short before you call it "
             "done.")
_SEEN = re.compile(r"\b(?:textures?|pictures?|images?|illustrations?|artwork|sprites?|icons?|logo|animations?|shaders?|"
                   r"scene|sky|screen|page|menu|hud|ui|interface|layout|dashboard|poster|slides?|diagram|website|"
                   r"cutscene|video)\b", re.I)
_MAKES = re.compile(r"\b(?:make|create|draw|design|build|generate|paint|improve|polish|redo|redesign|fix|add|change|"
                    r"upgrade|rework|write|give me|i (?:need|want)|looks? (?:so )?(?:cheap|bad|flat|ugly|plastic|off|wrong|boring)|"
                    r"triple[ -]?a)\b", re.I)


def look_step(text) -> str:
    """The line for a request to make or change something that can be seen, or "". Off with the improver."""
    if not isinstance(text, str) or os.getenv("NEYVIA_PROMPT_IMPROVER", "1").strip().lower() in {"0", "off", "false"}:
        return ""
    own = _SPOKEN.sub(lambda m: re.sub(r"[ .]", "", m[0]), _KEEP.sub(" ", _PASTED.sub(" ", text))).strip()
    if not own or own.lower().startswith(("raw:", "/")) or "<neyvia-turn>" in text or len(own) > MAX_CHARS:
        return ""
    if _LITERAL.search(own) or _SKIP.search(own) or (own.endswith("?") and not _POLITE.search(own)):
        return ""
    return LOOK_STEP if _SEEN.search(own) and _MAKES.search(own) else ""


def specialist(text, *, for_chat=False) -> str:
    """A one-line working interpretation, always alongside the unmodified request."""
    if not isinstance(text, str) or not text or len(text) > MAX_CHARS:
        return ""
    own = _KEEP.sub(" ", _PASTED.sub(" ", text)).strip()
    if (not own or own.lower().startswith(("raw:", "/")) or "<neyvia-turn>" in text
            or _WRITTEN.match(own) or _LITERAL.search(own) or _SKIP.search(own)
            or os.getenv("NEYVIA_PROMPT_IMPROVER", "1").strip().lower() in {"0", "off", "false"}):
        return ""
    own = re.sub(r'''`[^`]*`|"[^"]*"|“[^”]*”|(?<!\w)'[^']*'(?!\w)''', " ", own)
    # Resolve common letter-by-letter dictation only for matching. Preserve
    # the exact original for display, copying, delivery and future learning.
    own = _SPOKEN.sub(lambda m: re.sub(r"[ .]", "", m[0]), own)
    if ((own.endswith("?") and not _POLITE.search(own))
            or (_PRAISE.search(own) and not _ASK.search(own))
            or re.match(r"(?:please )?(?:how|why|where|when|what|is|which|list|find|search|open|read|print|run|"
                        r"rename|name|compare|tell me|show an example)\b", own, re.I)
            or re.search(r"\bexplain (?:how|why|whether)\b", own, re.I)):
        return ""
    if not (_BIG.search(own) or _VAGUE.search(own) or _SPEED.search(own) or _COMPLAINT.search(own)):
        return ""
    topics = subjects(own)
    if len(topics) != 1:
        return ""
    if topics[0] in {"material", "navigation"} and re.search(
            r"\b(?:cake|bread|dough|food|skin care|soup|sauce|recipe|restaurant|knitted)\b", own, re.I):
        return ""
    if topics[0] not in {"concept", "practice"} and re.search(
            r"\b(?:explain|teach me|help me (?:really )?(?:understand|study)|want to learn|readability)\b", own, re.I):
        return ""
    if _SPEED.search(own) and topics[0] in {"copy", "form", "navigation", "story"}:
        return ""
    scope = ("Small adjustment" if _SMALL.search(own) else
             "Substantial, visible change" if ambitious(own) else "Focused revision")
    topic = topics[0]
    _, summary, *detail = _SUBJECTS[topic]
    direction = detail[0] if detail else summary
    if topic == "material":
        # A visible overhaul needs a reference for the size of the change.
        # Keep the sampling check when repetition itself is the complaint.
        if ambitious(own) and not re.search(r"\b(?:repeat\w*|tiling|looks? the same)\b", own, re.I):
            direction = ("Lock reference values for linear albedo, intact and worn roughness. "
                         "Bare metal is 100% metallic, other materials 0%. Make broad breakup, contact wear and "
                         "micro-normal grain distinct. Check tiled before/after near and far in matching raking light.")
        elif re.search(r"\b(?:metal|steel|iron|brass|copper|aluminium|aluminum)\b", own, re.I):
            direction += " Mask exposed metal separately from coatings."
    if topic == "movement" and re.search(r"\bjump", own, re.I):
        summary = "Tune the arc and check height and clearance at the actual frame rate."
        direction = ("For a level landing at constant horizontal speed, flight time T = range / speed. "
                     "For apex height H use launch speed 4H/T and downward gravity 8H/T²; if they give the time to the top instead, T is twice it. Check clearance at the actual frame rate.")
    if for_chat:
        # A specific noun is more useful on screen than repeating 'Focused
        # revision' under every message. The scene pattern includes free text.
        parts = (m[0].lower() for m in _TOPICS[topic].finditer(own))
        part = next((p for p in parts if p not in {"explain", "teach me", "understand", "learn"}), "study")
        if part.startswith("scene in "):
            part = "scene"
        part = part.upper() if part in {"api", "ui", "hud", "pbr"} else part.capitalize()
        scale = " (light edit)" if _SMALL.search(own) else " (overhaul)" if ambitious(own) else ""
        return f"{part}{scale} → {summary}"
    return scope + " → " + direction


def _asks(own: str) -> int:
    """How many things the message asks for, wishes or forbids, clause by clause."""
    count = 0
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", own):
        # "Do we make it a library?" is a question about a choice, not an order to make one.
        if sentence.rstrip().endswith("?") and not _POLITE.search(sentence):
            continue
        count += sum(1 for clause in _CLAUSE.split(sentence) if _ASK.search(clause) or _LIMIT.search(clause))
    return count


def rough(text) -> str:
    """Why this message should be translated first ("explicit", "long", "several asks", "several questions",
    "complaint"), or "" when it goes as typed."""
    if not isinstance(text, str) or "<neyvia-turn>" in text:
        return ""
    stripped = text.strip()
    if not stripped or len(stripped) > MAX_CHARS or stripped.lower().startswith(("raw:", "/")):
        return ""
    own = _PASTED.sub(" ", stripped)  # pasted blocks and code are material, not their rough asks
    if _LITERAL.search(own):
        return ""
    if _EXPLICIT.search(own):
        return "explicit"
    if _WRITTEN.match(stripped) or len(re.findall(r"^#{1,3}\s", own, re.M)) >= 2:
        return ""
    lines = [line for line in own.splitlines() if line.strip()]
    codey = sum(1 for line in lines if re.search(r"[{};=]|^\s*(?:at |File \"|\$ |PS |>>>)|\b\d{2}:\d{2}:\d{2}\b", line))
    if len(lines) >= 5 and codey > len(lines) * 0.4:
        return ""
    words = len(re.findall(r"\w+", own))
    if words >= LONG_WORDS:
        return "long"
    if words >= PACKED[0] and _asks(own) >= (3 if words >= BUSY_WORDS else PACKED[1]):
        return "several asks"
    if words >= BUSY_WORDS:
        if sum(1 for s in re.split(r"(?<=[.!?])\s+|\n+", own) if s.rstrip().endswith("?")) >= 2:
            return "several questions"
        if len(_COMPLAINT.findall(own)) >= 2:
            return "complaint"
    return ""


# For the agent only. It used to ask for one line back, which put the advice on the person's screen.
SHORT_READING = "Check silently. Keep their scope and format. Suggested reading: "


def note(text) -> str:
    """The turn note's line for a rough message, or "" when it goes as typed. Never raises into a turn."""
    try:
        if os.getenv("NEYVIA_PROMPT_IMPROVER", "1").strip().lower() in {"0", "off", "false"}:
            return ""
        reason = rough(text)
        aid = specialist(text)
        if not reason:
            # Off unless asked for. In blind comparisons on the test model it never added a usable answer: on 50 unseen
            # requests, 25 usable without it and 19 and 23 with two versions of it (26 Dec 2026).
            wanted = os.getenv("NEYVIA_PROMPT_IMPROVER", "").strip().lower() == "line"
            return SHORT_READING + aid if aid and wanted else ""
        # "Open your reply with it" was not enough: with tools at hand a small model did the work and wrote this at the end.
        return ("This message is rough. Show your reading in their language before any tool call. Use this form once, "
                "in at most 300 words. Answer their questions separately and start work.\n" + SHAPE + "\n" + METHOD
                + (" Suggested reading: " + aid if aid else ""))
    except Exception:  # noqa: BLE001 - the improver is help; the turn always runs
        return ""


def worksheet(text, heard=()) -> dict:
    """What "better prompt" hands an agent: the words with misheard names repaired, and how to write the better version.

    No model is called, so it says plainly that the writing is still to do."""
    result = {"text": str(text or ""), **({"heard": list(heard)} if heard else {})}
    if step := look_step(text):
        result["afterMaking"] = step
    if aid := specialist(text):
        return {**result, "reading": aid, "todo": "Use the reading only where it fits. Show one line in their language. Keep every limit in text."}
    return {**result,
            "todo": "Nothing here rewrote it: write the better prompt yourself, from `text`. " + METHOD,
            "shape": SHAPE,
            "forAnotherTool": "If it goes to a helper or a generator, hand back one block ready to paste, in the words that tool acts on. "
                              "3D: silhouette, real size, parts, surface, style, triangle budget. Image: subject, framing, light, palette, "
                              "medium. Video: shots with lengths, movement, sound. Code: files, behaviour now and wanted, check. Mark what "
                              "you chose with \"(my pick)\" and keep their limits word for word."}

"""Prompt-only text policy shared by HTTP, desktop and model dictation callers.

Commands describe editor actions; this module never sends a prompt or edits a note.
Only final, unquoted command clauses may act. Live recognition remains a preview.
"""
from __future__ import annotations

import re

_FR = set("je tu nous vous le la les un une des du de ce ces ma mon mes ton ta tes leur leurs est sont pour avec dans sur cette ceci cela peux peut veux merci ouvre ajoute écris écrire fais donne explique prépare demain bonjour français envoie annule".split())
_EN = set("i you we they the a an is are for with this that please can could want write add open build tomorrow hello english send cancel".split())
_COMMANDS = {
    "undo that": "undo", "annule ça": "undo", "annule ca": "undo",
    "scratch that": "scratch", "strike that": "scratch", "efface ça": "scratch", "efface ca": "scratch",
    "delete the last sentence": "delete_last_sentence", "supprime la dernière phrase": "delete_last_sentence",
    "new line": "new_line", "newline": "new_line", "next line": "new_line", "à la ligne": "new_line", "a la ligne": "new_line", "nouvelle ligne": "new_line",
    "new paragraph": "new_paragraph", "nouveau paragraphe": "new_paragraph",
    "send it": "send", "send": "send", "send that": "send", "envoie": "send", "envoie-le": "send", "envoie le": "send",
    "cancel": "cancel", "cancel that": "cancel", "annule": "cancel", "undo": "undo",
    "delete last sentence": "delete_last_sentence",
}
_NAMES = {
    r"\b(?:claude|cloud|clod|clawed)\s+code\b": "Claude Code",
    r"\bcode\s*(?:x|ex)\b|\bcodex\b": "Codex",
    r"\b(?:neyvia|ney\s*via|nevia|neevia|nayvia|naivia)\b": "Neyvia",
    r"\blaya\b": "LAYA",
    r"\bphonon(?:\s+(?:two|2)|-2)\b": "Phonon-2",
    r"\b(?:quen|qwen)\b": "Qwen",
    r"\bopen\s*code\b": "OpenCode",
}
BUILTIN_NAMES = {"Claude Code": ["claude code", "cloud code", "clawed code", "clod code"],
                 "Codex": ["codex", "code x", "code ex"],
                 "Neyvia": ["neyvia", "nevia", "neevia", "nayvia", "ney via", "naivia"],
                 "LAYA": ["laya"], "Phonon-2": ["phonon two", "phonon 2", "phonon-2"],
                 "Qwen": ["quen", "qwen"], "OpenCode": ["open code", "opencode"], "Tauri": ["tauri"]}
# Words people repeat by accident. Anything else said twice is kept: digits, number words, "had had", "vous vous", "oh la la".
_STUTTERS = "the|an|and|of|to|i|we|please|le|les|je|et|de"
_FILLERS = r"(?:um+|uh+|erm|hmm|euh+|bah)"
# These two act only as a sentence of their own: "Don't send it" and "Do not delete the last sentence" keep their words.
_OWN_SENTENCE_OPS = frozenset({"send", "delete_last_sentence"})
# These act wherever they are said, except where the sentence itself uses the words: "add a new line at the end".
_ANYWHERE_OPS = frozenset({"new_line", "new_paragraph", "scratch"})
_PHRASES = {ops: "|".join(re.escape(k) for k, v in sorted(_COMMANDS.items(), key=lambda row: -len(row[0])) if v in ops)
            for ops in (_ANYWHERE_OPS, _OWN_SENTENCE_OPS)}
_COMMAND_NEXT = re.compile(r"(?i)\s*(?:(?:" + _PHRASES[_ANYWHERE_OPS] + r")\b|(?:" + _PHRASES[_OWN_SENTENCE_OPS] + r")\b[.!?,;]*\s*$)")
# Said in one breath, only a neighbour that can hardly end or begin a sentence of its own shows that the words belong to it.
_BREAK_IS_A_THING = frozenset(
    "a an the each every any another some no my your our his its their which what very whole brand entirely completely totally "
    "trailing leading blank empty extra add adds adding added insert inserts inserting append appends remove removes strip strips "
    "print prints escape escapes treat treats handle handles with without to of per by than when "
    "une la les cette ce chaque toute aucune aucun notre votre ajoute ajouter insère insérer".split())
_LINE_IS_REACHED = frozenset(  # "à la ligne" is never a thing with an article: "point un à la ligne point deux"
    "aller va vais allez passer passe passes passez revenir reviens revient retourner retourne retour retours".split())
_BREAK_POINTED_AT = frozenset({"this", "that"})  # "fix this new line": the command, when a pause or another command follows
_BREAK_GOES_ON = re.compile(r"(?i)\s+(?:of(?!\s+course\b)|characters?|chars?|symbols?|delimiters?|delimited|separated|or)\b")
_LINE_GOES_ON = re.compile(  # "à la ligne 12 du fichier", but not the next thing on a list: "à la ligne 2 poires"
    r"(?i)\s+(?:(?:suivante|précédente|numéro|de\s+commandes?)\b|\d+(?=\s*(?:$|[.,;:!?])|\s+(?:du|de|des|dans|qui|et|où)\b))")
_SCRATCH_IS_DONE = frozenset(
    "to not never don't can can't cannot could couldn't will won't would wouldn't should shouldn't must may might shall let's i we they he she "
    "didn't doesn't il elle on qui je tu ne".split())
_SCRATCH_GOES_ON = re.compile(r"(?i)\s+(?:balance|itch|surface|from|off|out|de\s+la|du|des|dans|sur)\b")
_LAST_FILLER = re.compile(r"\b" + _FILLERS + r"$", re.I)
# "um" is a word in German ("um 15 Uhr") and Portuguese ("um botão"): with more of these than English words, it stays.
_UM_IS_A_WORD = set("das ist und ich nicht ein eine einen dem den der wir uns sie mich dich sich uhr zu mit für auf bitte geht "
                    "eins zwei drei vier fünf sechs sieben acht neun zehn zwölf halb wann wo kann kannst muss müssen soll haben habe wird werden "
                    "sind wurde nur noch auch aber oder wenn dass kein keine mein meine sehr bitten bittet vom zum zur nach aus wie "
                    "não uma você vocês isso é há são ao aos preciso quero tenho fazer faça adicione crie escreva arquivo botão erro novo nova "
                    "tem meu minha seu sua ele ela pode bom muito dois três".split())
_MICRONS = re.compile(  # "5 um thick" is a size, "5 um apples" a pause
    r"(?i)\s*(?:$|[.;:!?)]|(?:thick|thin|wide|deep|long|tall|high|across|apart|d['’](?:épaisseur|écart)|de (?:large|long|haut|profondeur|diamètre))"
    r"(?=\s*(?:$|[.,;:!?)])|\s+(?:and|or|by|at|in|on|with|for|to|is|so|but|when|because|et|ou|sur|avec|pour)\b)|(?:and|to|or|by|x|et|à|ou) [\d.,]+ um\b)")
# The point after these does not end a sentence, nor does the last one in "p.m.", "e.g." or "U.S.".
_SHORTENED = re.compile(r"(?:(?<![^\W\d_])(?:[^\W\d_]\.)+[^\W\d_]|\b(?:[Ee]tc|[Vv]s|[Aa]pprox|[Aa]prox|[Cc]f|[Ff]igs?|al|ex|ej|resp|"
                        r"Inc|Ltd|Corp|Mr|Mrs|Ms|Dr|Dra|Prof|St|Sr|Sra|Jr|Ud|Uds)|c\.-à-d)$")
_TITLE = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Dra|Prof|Sr|Sra)\.$")  # a name follows: "Mr. Smith"
# What keeps its small letter at the start of a sentence: iPhone, user_id, index.html, src/app, run(), npm.
_SMALL_START = re.compile(
    r"[a-zà-ÿ]+[A-ZÀ-Þ]|[\w-]*_\w|\w+\(\)|[\w.-]+@\w|[\w-]+/\S*\.[a-z]|(?:src|lib|packages|scripts)/\w|"
    r"(?!(?:node|next|vue|nuxt|express|react|nest|three|d3)\.js\b)[\w.-]+\."
    r"(?:py|js|mjs|cjs|jsx|ts|tsx|json|toml|ya?ml|md|txt|html?|css|sh|rs|lock|cfg|ini|sql|csv|xml|log|exe|zip|pdf|png|jpg)\b|"
    r"(?:npm|npx|pnpm|cd|ls|sudo|ssh)\s|(?:pip3?|yarn)\s+(?:install|uninstall|add|run|build|list|freeze)\b|"
    r"git\s+(?:add|commit|push|pull|status|clone|checkout|merge|rebase|log|diff|fetch|branch|reset|init)\b")
_AFTER_COMMAND = re.compile(  # "then cd codex", but not "the CD Codex made"
    r"(?i)(?:\b(?:npm (?:i|install)|npx|pip3? install|brew install|ollama (?:run|pull)|cargo (?:add|install)|mkdir)"
    r"|(?:^|[.!?,;:&|`$\n]\s*|\b(?:run|then|and|type|to|do|use|enter|puis|et|tape|lance) )cd)(?: -\S+)* $")
_ASKED_TURNED = (r"(?:\w-(?:t-)?(?:je|tu|il|elle|ils|elles)\b|(?:(?:\w-)?t|peut|doit|veut|sait|est)-on\b"  # "peux-tu", "a-t-on"
                 r"|(?:pouvez|voulez|pourriez|voudriez|avez|êtes|savez|devez|devriez|pensez)-vous\b)")
_QUESTION = re.compile(
    r"(?i)(?:(?:what|how|why|can|could|should|would|is|are|do|does|did|est-ce|pourquoi|comment|quand|où)\b"
    r"|(?:where|when|who)\s+(?:is|are|was|were|do|does|did|can|could|should|would|will)\b"
    r"|(?:y\s+)?\w*" + _ASKED_TURNED + r"|quel(?:le)?s?\s+(?:(?:est|sont|était|étaient|sera|seront)\b|.*" + _ASKED_TURNED + "))")
_NOT_A_QUESTION = re.compile(
    r"(?i)(?:do\s+(?:not|it|this|that|an?|so|as|nothing|everything|whatever|only|just|something|another|exactly|what|them)\b"
    # "do the refactor in one commit": after "do", only several can be asked about ("do the tests run in parallel")
    r"|do\s+(?:the|my|our|your|his|her|their)\s+(?!(?:\S+\s+)?(?:\S*s|people|children|men|women|data|media|criteria|police|staff|team|"
    r"run|go|come|work|start|pass|load|happen|need|finish|fail|get|end|open|close|look|play|live|sit|stay|eat|meet|sleep)\s)"
    r"(?:\S+\s+){1,2}(?:first|today|tomorrow|tonight|now|then|in|on|for|with|at|by|before|after)\b"
    r"|do\s+(?:the|these|those|my|our|your|his|her|their)\s+(?:\S+$|same\b|rest\b|\S+(?:\s+(?!(?:run|go|come|work|start|pass|load|happen|need|"
    r"finish|fail|get|end|exist|open|close|appear|show|render|build|compile|crash|break|stop|restart|connect|sync|update|try|return|match|look|apply|"
    r"play|use)\b)\S+)?\s+(?:first|again|later|instead|please|yourself|next)$)"
    r"|(?:can|could|should|would)\s+(?:be|have|not|also|probably|love|prefer|confirm)\b"
    # "should the test fail, restart the server", but not "should it stop, start or wait"
    r"|should\s+(?!i\b|we\b)[^,]+,\s*(?:please|then|do|don't|let|restart|stop|start|run|use|try|call|tell|send|open|close|check|make|keep|go|ask|write|"
    r"revert|roll|show|delete|remove|skip|retry|return|raise|contact|report|(?:i|we|you|it|they)\s+(?:will|must|should|can|need))\b(?!\s*(?:$|,|(?:or|and)\b))"
    # "what we need is a faster server"
    r"|(?:what|how|why)\s+(?:i|we|you|they|he|she|it|the\s+(?!hell|heck|fuck|devil)\w+)\s+\w.*\b(?:is|are|was|were|matters|depends)\b"
    r"|what\s+an?\b|what\s+(?:matters|counts|follows)\s+(?:most\s+)?(?:is|was)\b"
    # the English verb: "comment out the second line"
    r"|comment\s+(?:(?:on\s+)?(?:the|this|that|your|each|every|these|those)|out|all|it)\b"
    # "quand tu as fini, préviens-moi", but not "quand tu arrives, tu fais quoi"
    r"|quand\s+(?:je|tu|il|elle|on|nous|vous|ils|elles|le|la|les|l['’]\w+|mon|ma|ton|ta|ce|cette)\s(?=.*,|.*-(?:moi|le|la|les|lui)$)"
    r"(?!.*(?:\b(?:est-ce|quoi|comment|pourquoi|qui|où|quel\w*|combien)\b|" + _ASKED_TURNED + ")))")
_QUOTED = re.compile(r'("[^"\n]*"|“[^”\n]*”|«[^»\n]*»|`[^`\n]*`|(?<!\w)\'[^\'\n]*\'(?!\w))')


def starts_sentence(text: str, at: int) -> bool:
    """Whether what begins at this offset is a sentence of its own: at the text's start, on a new line, or after . ! ?
    ("to: send" and "but don't... send it" are one sentence). A "um" before it doesn't count. Words introduced by
    "literally" never are one: they are to be typed."""
    if re.search(r"(?i)\bliterally\s+$", text[:at]):
        return False
    begin = at
    while True:
        while at and (text[at - 1].isspace() or text[at - 1] == ","):
            at -= 1
        filler = _LAST_FILLER.search(text, max(0, at - 20), at)
        if not filler:
            break
        begin = at = filler.start()
    before = text[:begin].rstrip()
    if not before or "\n" in text[len(before):begin]:
        return True
    sentence = before.rstrip("\"”»’')]`")
    return len(before) < begin and sentence.endswith((".", "!", "?")) and not sentence.endswith("..")


def breaks_in(text: str, start: int, end: int, final: bool = True, after_command: bool = False) -> bool:
    """Whether the "new line" or "scratch that" at this place is the command, not words of the sentence around it.

    Between two pauses, or at the end, it is, and a line break also in one breath ("first point new line second point"):
    unless the word before or after it shows that the sentence goes on ("add a new line at the end"). Taking words back
    in the middle of a breath is never guessed."""
    before, after = text[:start].rstrip(), text[end:]
    op = _COMMANDS[" ".join(text[start:end].casefold().split())]
    while filler := _LAST_FILLER.search(before, max(0, len(before) - 20)):
        before = before[:filler.start()].rstrip()
    paused = after_command or not before or "\n" in text[len(before):start] or before[-1] in ".,;:!?…—–\"”»)" or before.endswith(" -")
    word = re.search(r"[^\s.,;:!?]*$", before[-40:])[0].casefold().replace("’", "'")
    joined = start > 0 and text[start - 1] in "'’-"  # "j'efface ça"
    alone_after = bool(_COMMAND_NEXT.match(after) or not after.strip() and final or re.match(r"\s*[.,;:!?…—–\n\"“«]", after))
    if op == "scratch":
        if paused:
            return alone_after or not _SCRATCH_GOES_ON.match(after)
        return alone_after and not joined and word not in _SCRATCH_IS_DONE and not word.endswith(("n't", "'ll", "'d"))
    if not alone_after and (_BREAK_GOES_ON.match(after) or text[start:end].casefold().endswith("la ligne") and _LINE_GOES_ON.match(after)):
        return False
    if paused:
        return True
    said = text[start:end].casefold()
    if said.endswith("la ligne"):
        return not (joined or word in _LINE_IS_REACHED or said.startswith("a") and word in {"y", "il"})
    return not (joined or word in _BREAK_IS_A_THING or word in {"un", "le"} and said.endswith("paragraphe")
                or word.endswith("'s") or word in _BREAK_POINTED_AT and not alone_after)


def detect_language(text: str, history=()) -> dict:
    words = re.findall(r"[^\W\d_]+", text.casefold())
    fr = sum(word in _FR for word in words)
    en = sum(word in _EN for word in words)
    # Accents are supporting evidence; a proper name alone is not a French utterance.
    if fr:
        fr += min(2, len(re.findall(r"[àâçéèêëîïôûùüœ]", text.casefold()))) * .5
    if fr >= 2 and en >= 2:
        language = "mixed"
    elif fr or en:
        language = "fr" if fr > en else "en"
    else:
        language = "unknown"
        for prior in reversed(list(history)[-20:]):
            previous = {"language": prior, "route": "qwen" if prior in {"fr", "mixed"} else "phonon2"} if prior in {"en", "fr", "mixed"} else detect_language(str(prior))
            if previous["language"] != "unknown":
                return {**previous, "language_confidence": .45, "language_source": "history"}
    return {"language": language, "language_confidence": round(max(fr, en) / (fr + en), 3) if fr + en else 0,
            "language_source": "text", "route": "qwen" if language in {"fr", "mixed"} else "phonon2"}


def _filler(match) -> str:
    """Nothing for a sound made while thinking; the word itself where it is one: HMM, "5 um thick", "uh-oh", "um 15 Uhr"."""
    text, word, start, end = match.string, match[1], match.start(), match.end(1)
    before, after = text[max(0, start - 200):start], text[end:end + 200]
    if word.isupper() and re.search(r"[a-zà-ÿ]", before + after):
        return match[0]
    if re.search(r"\w-$|[/@\\]$", before) or re.match(r"[-./@\\]\w", after) or before[-1:] in {'"', "“", "`"} and after[:1] in {'"', "”", "`"}:
        return match[0]
    if word.casefold() == "um":
        if re.search(r"\d $", before) and (_MICRONS.match(after) and not re.search(r"(?i)\bat [\d.,:]+ $", before)
                                           or re.search(r"(?i)\b(?:an?|une?) [\d.,]+ $", before)):
            return match[0]
        around = [w.casefold() for w in re.findall(r"[^\W\d_]+", before + " " + after) if not w.isupper()]
        if sum(w in _UM_IS_A_WORD or "ã" in w or "õ" in w for w in around) > sum(w in _EN for w in around):
            return match[0]
    return ""


def _stutter(match) -> str:
    """One word for a word said twice by accident, but both where the second begins something: "to to-do", "of Of Mice and Men"."""
    said, after = match[0].split(), match.string[match.end():match.end() + 40]
    both = said[0] + " " + said[-1]
    if re.match(r"-\w|@\w|\.[a-z]", after):
        return both
    if len(said) == 2:
        if said[0].islower() and said[1][0].isupper() and re.match(r"\s+[A-ZÀ-Þ]", after):
            return both
        if said == ["de", "de"] and re.match(  # "la politique de de Gaulle"
                r"\s+(?:Gaulle|Villepin|Villiers|Funès|Beauvoir|Niro|Palma|Gennes|Broglie|Moivre|Rham|Morgan|Vries|Bruijn|Bruyne|Sitter)\b", after):
            return both
        if said == ["I", "I"] and re.search(r"\b(?:[Ww]orld [Ww]ar|War|Phase|Part|Type|Act|Volume|Chapter|Level|Class|Stage)\s+$",
                                            match.string[max(0, match.start() - 40):match.start()]):
            return both
    return said[0]


def _in_a_path(match, known=()) -> bool:
    """Whether this name is a piece of a path, an address, a package or a command: ~/.codex, laya.py, @openai/codex."""
    before = match.string[max(0, match.start() - 200):match.start()]
    left = re.search(r"\S*$", before)[0].lstrip("(\"'“«`")
    right = re.match(r"\S*", match.string[match.end():match.end() + 200])[0]
    if re.match(r"\.[a-z0-9]", right):
        return True
    if " " in match[0].strip():
        return False
    if re.search(r"[@~=\\]", left + right) or re.search(r"(?:^|\w)\.(?!\.)|^-", left) or re.match(r":\w", right) or re.search(r"/\S*\.[a-z0-9]", right):
        return True
    if "/" in left + right:  # "claude code/codex" are two names, "neyvia/core" is one place
        others = (left + right.rstrip(".,;:!?)\"'”»`")).strip("/").split("/")
        return not all(o.casefold() in {"claude", "code", "chatgpt", "gpt", "gemini", "cursor", "copilot", "opus", "sonnet", *known} or any(re.fullmatch(p, o, re.I) for p in _NAMES) for o in others)
    return bool(_AFTER_COMMAND.search(before))


def _sentence_ends(text: str, at: int) -> bool:
    """Whether the . ! ? just before this offset ends a sentence: not in "p.m. today", "etc.", "wait...", "a ?? b" or "cd .."."""
    before = text[max(0, at - 40):at]
    rest = before.rstrip(".!?")
    if not rest.strip():
        return True
    marks = before[len(rest):]
    return not (marks.endswith("..") or rest[-1].isspace() or marks == "." and _SHORTENED.search(rest))


def _capital(match) -> str:
    mark = match[1].rstrip()
    if mark and "\n" not in match[1] and not _sentence_ends(match.string, match.start() + len(mark)):
        if not _TITLE.search(match.string[max(0, match.start() - 6):match.start() + len(mark)]):
            return match[0]
    return match[0] if _SMALL_START.match(match.string, match.start(2)) else match[1] + match[2].upper()


def _end_mark(text: str) -> str:
    """The mark for a last sentence that came without one: a question mark only where it asks."""
    begins = 0
    for end in re.finditer(r"[.!?](?=\s)|\n", text):
        if end[0] == "\n" or _sentence_ends(text, end.end()):
            begins = end.end()
    last = text[begins:].strip()
    return "?" if _QUESTION.match(last) and not _NOT_A_QUESTION.match(last) else "."


def _cleanup(text: str, names: dict | None = None, terminal=True) -> tuple[str, list]:
    fixes = []
    def replace(pattern, replacement, kind, flags=0):
        nonlocal text
        def apply(match):
            new = replacement(match) if callable(replacement) else replacement
            if match[0] != new:
                fixes.append({"from": match[0], "to": new, "kind": kind})
            return new
        text = re.sub(pattern, apply, text, flags=flags)
    known = {word.casefold() for pair in (names or {}).items() for word in pair if isinstance(word, str)}
    def name(canonical, misheard=False):
        def write(match):
            if not _in_a_path(match, known):
                return canonical
            return canonical.lower() if misheard and match[0].islower() and " " not in match[0] else match[0]
        return write
    replace(r"\b(" + _FILLERS + r")\b[, ]*", _filler, "filler", re.I)
    replace(r"\b(" + _STUTTERS + r")(\s+\1)+\b", _stutter, "repeat", re.I)
    for pattern, replacement in _NAMES.items():
        replace(pattern, name(replacement, True), "name", re.I)
    replace(r"\bqueen\b(?=\s+(?:asr|model))|(?<=asr )\bqueen\b|(?<=model )\bqueen\b", "Qwen", "name", re.I)
    replace(r"\btory\b(?=\s+(?:app|build))|(?<=app )\btory\b|(?<=build )\btory\b", "Tauri", "name", re.I)
    for spoken, canonical in (names or {}).items():
        if isinstance(spoken, str) and isinstance(canonical, str) and spoken.strip():
            replace(r"(?<!\w)" + re.escape(spoken) + r"(?!\w)", name(canonical), "name", re.I)
    replace(r"[ \t]{2,}", " ", "punctuation")
    # Only a mark that ends something moves to its word: ".env", "./utils", "!=", "??" and "git add ." keep their space.
    replace(r"(?<!git add)(?<!docker build)(?<!\bcd)(?<!\bls)(?<! -e) +([,;]|(?:[.!?]|\.{3,}|(?!\?\?\s+[^\sA-ZÀ-Þ])[!?]{2,})(?=[\s\"”»')\]]|$))",
            lambda m: m[1], "punctuation")
    text = text.strip()
    replace(r"(^|[.!?]\s+|\n+)([a-zà-ÿ])", _capital, "capital")
    if terminal and text and text[-1] not in '.!?;:,\n"”»`' and not text.endswith("'"):
        mark = _end_mark(text)
        fixes.append({"from": "", "to": mark, "kind": "punctuation"})
        text += mark
    return text, fixes


def process_prompt(text: str, history=(), final: bool = True, names: dict | None = None, stable: bool = False) -> dict:
    """Parse the shared policy and enforce its manual postconditions inline."""
    from .proofs_dictation import check_prompt
    result = _process_prompt(text, history, final, names, stable)
    check_prompt(text, history, final, names, stable, result)
    return result


def _process_prompt(text: str, history=(), final: bool = True, names: dict | None = None, stable: bool = False) -> dict:
    if not isinstance(text, str) or len(text) > 100_000:
        raise ValueError("Dictation text must be a string of at most 100000 characters")
    if not isinstance(history, (list, tuple)) or len(history) > 20 or any(not isinstance(row, str) or len(row) > 100_000 for row in history):
        raise ValueError("Dictation history must contain at most twenty utterances")
    language = detect_language(text, history)
    if not final and not stable:
        return {"text": text, "segments": [{"type": "text", "text": text}] if text else [],
                "commands": [], "fixes": [], "requiresPreview": True, **language}
    segments = []
    # Quotes are opaque. The rest is split into complete clauses; command phrases
    # inside an ordinary sentence stay literal (breaks_in, starts_sentence).
    anywhere, breaks, enders = _ANYWHERE_OPS, _PHRASES[_ANYWHERE_OPS], _PHRASES[_OWN_SENTENCE_OPS]
    # Whole-only actions are checked against the whole utterance, never subclauses.
    whole = _COMMANDS.get(text.casefold().strip(" \t\r\n.,;!?"))
    if final and whole:
        return {"text": "", "segments": [{"type": "command", "op": whole, "said": text.strip()}],
                "commands": [{"op": whole}], "fixes": [], "requiresPreview": True, **language}
    parts = _QUOTED.split(text)
    part_at = 0
    for part_index, part in enumerate(parts):
        bit_at, part_at = part_at, part_at + len(part)
        if not part:
            continue
        if _QUOTED.fullmatch(part):
            if segments and segments[-1]["type"] == "text":
                segments[-1]["text"] += part
            else:
                segments.append({"type": "text", "text": part})
            continue
        for clause in [part]:
            normalized = clause.casefold().strip(" \t.,;!?")
            command = _COMMANDS.get(normalized)
            if command not in anywhere:
                command = None
            if command:
                segments.append({"type": "command", "op": command, "said": clause.strip()})
                continue
            pattern = r"(?i)((?:literally\s+)?\b(?:" + breaks + r")\b"
            if final and part_index == len(parts) - 1:
                pattern += r"|(?:literally\s+)?\b(?:" + enders + r")\b[.!?,;]*\s*$"
            pattern += ")"
            for bit in re.split(pattern, clause):
                at, bit_at = bit_at, bit_at + len(bit)
                if not bit:
                    continue
                if not bit.strip(" \t\n.,;!?"):
                    if segments and segments[-1]["type"] == "text":  # the comma in: "red", "blue"
                        segments[-1]["text"] += bit
                    continue
                literal = re.match(r"(?i)literally\s+", bit)
                if literal:
                    bit = bit[literal.end():]
                command = None if literal else _COMMANDS.get(bit.casefold().strip(" \t\r\n.,;!?"))
                if command in _OWN_SENTENCE_OPS and not (starts_sentence(text, at) or segments and segments[-1]["type"] == "command"):
                    command = None
                if command in anywhere and not breaks_in(
                        text, at, at + len(bit), final, bool(segments) and segments[-1]["type"] == "command"):
                    command = None
                if command:
                    segments.append({"type": "command", "op": command, "said": bit.strip()})
                elif segments and segments[-1]["type"] == "text":
                    segments[-1]["text"] += bit
                else:
                    segments.append({"type": "text", "text": bit})
    fixes = []
    for index, segment in enumerate(segments):
        if segment["type"] == "text":
            if index and segments[index - 1]["type"] == "command":
                prefix = re.match(r"^[\s.,;:]+", segment["text"])
                if prefix:
                    fixes.append({"from": prefix[0], "to": "", "kind": "punctuation"})
                    segment["text"] = segment["text"][prefix.end():]
            segment["text"], changes = _cleanup(segment["text"], names, terminal=final)
            fixes.extend(changes)
    segments = [s for s in segments if s["type"] != "text" or s["text"]]
    return {"text": " ".join(s["text"] for s in segments if s["type"] == "text"), "segments": segments,
            "commands": [{"op": s["op"]} for s in segments if s["type"] == "command"], "fixes": fixes, "requiresPreview": True, **language}


def revision_span(old: str, new: str) -> dict | None:
    if not old or new.startswith(old):
        return None
    at = 0
    while at < min(len(old), len(new)) and old[at] == new[at]:
        at += 1
    return {"at": at, "from": old[at:], "to": new[at:]}


def agreed_prefix(old: str, new: str) -> str:
    """LocalAgreement-2: only complete words at the shared leading boundary."""
    count = 0
    for before, after in zip(word_spans(old), word_spans(new)):
        if before[0] != after[0]:
            break
        count += 1
    return prefix_words(new, count)


def word_spans(text: str) -> list[tuple[str, int]]:
    """Normalised word + raw end offset, keeping offsets across punctuation/stutters."""
    words = []
    for match in re.finditer(r"\S+", text):
        word = re.sub(r"^[^\w]+|[^\w]+$", "", match[0].casefold())
        if not word:
            continue
        if words and words[-1][0] == word:
            words[-1] = (word, match.end())
        else:
            words.append((word, match.end()))
    return words


def prefix_words(text: str, count: int) -> str:
    words = word_spans(text)
    return text[:words[min(count, len(words)) - 1][1]] if count and words else ""


def frontier_text(previous: str, partial: str, committed: str, agreed: str, new_decode: bool) -> tuple[str, str]:
    """Keep the word frontier while explicitly revising its spelling from new evidence.

    The engine previews from the open piece's start, so current tokens share the
    utterance's origin. Word offsets (rather than cleaned string lengths) prevent
    a stutter or a comma from duplicating the stable prefix in provisional text.
    """
    count = max(len(word_spans(previous)), len(word_spans(committed)), len(word_spans(agreed)))
    raw = prefix_words(partial, count) if new_decode and len(word_spans(partial)) >= count else previous
    if len(word_spans(committed)) > len(word_spans(raw)):
        raw = committed
    if not raw:
        return "", partial
    current, stable_words = word_spans(partial), word_spans(raw)
    if len(current) >= len(stable_words) and [w[0] for w in current[:len(stable_words)]] == [w[0] for w in stable_words]:
        return raw, partial[current[len(stable_words) - 1][1]:].lstrip()
    return raw, partial

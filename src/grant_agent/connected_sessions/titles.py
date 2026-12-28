"""Short creation names and searchable briefs; existing names need owner confirmation."""
import re
from ..memory_recall import visible_chat_text
from ..owner_update_text import clip
from .registry import ConnectedError

_INSTRUCTION = re.compile(r"^(?:you(?:['’]re| (?:are|will|must|should|have|own|work))|your (?:task|job|role|part)|act as)\b", re.I)

def instruction_title(value):
    return bool(_INSTRUCTION.match(str(value or "").strip()))

def clean_brief(message):
    return visible_chat_text(str(message or ""))[:100000].strip()

# Task phrases can follow a role or another instruction. Keep compound tasks
# together and preserve periods inside version numbers.
_TASK = re.compile(
    r"(?:^|[.!?…;:\n]\s*|\b(?:to|please|and|then)\s+)(?:[-*]\s*)?"
    r"((?:implement|build|fix|create|review|test|profile|diagnose|debug|investigate|repair|port|add|remove|replace|update|improve|refactor|design|write|develop|integrate|wire|migrate|optimi[sz]e|audit|verify|document)"
    r"\s+(?:[^.!?…;\n]|(?<=\d)\.(?=\d))+)", re.I)


def _opening(text):
    """Only the opening paragraph describes the job; later examples are not names."""
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or re.match(r"^(?:[-*•]\s|\d+[.)]\s)", line):
            break
        lines.append(line.lstrip('# '))
    return '\n'.join(lines)


def _opening_task(text):
    # A role introduction may precede the task in this same opening paragraph.
    # Never search inside a prohibition or a later case list.
    for sentence in re.split(r"(?<!\d)[.!?…;]|\.(?!\d)|\n", text):
        if re.search(r"\b(?:do not|don't|never|must not|should not|cannot)\b", sentence, re.I):
            continue
        sentence = re.sub(r"^(?:please|then|your (?:task|job) is to)\s+", "", sentence.strip(), flags=re.I)
        action = _TASK.search(sentence) if instruction_title(sentence) else _TASK.match(sentence)
        if action:
            return action
    return None


def _owned_subject(text):
    """An explicit responsibility outranks incidental verbs in review instructions."""
    part = re.search(r"\byour part is\s+([^.!?…;\n]+)", text, re.I)
    own = re.match(r"^you own\s+([^.!?…;\n]+)", text, re.I)
    if not (part or own):
        return None
    subject = (part or own)[1].strip()
    if not part:
        subject = re.split(r",\s*(?:(?:and )?(?:Paul|the (?:person|user|owner))['’]s|which|where)\b", subject, maxsplit=1, flags=re.I)[0]
    subject = re.sub(r"^(?:(?:Paul|the (?:person|user|owner))['’]s|the)\s+", "", subject, flags=re.I)
    subject = re.sub(r"^making\s+", "", subject, flags=re.I)
    if re.fullmatch(r"Neyvia run its agent team by itself", subject, re.I):
        return "Neyvia team runs itself"
    if re.fullmatch(r"(?:agent )?skills,? manuals and judg(?:e)?ment", subject, re.I):
        return "Agent skills, manuals and judgment"
    if re.fullmatch(r"(?:Neyvia['’]s? )?(?:agent )?context and memory", subject, re.I):
        return "Agent context and memory"
    if re.fullmatch(r"(?:the )?calm sidebar", subject, re.I):
        return "Calm sidebar"
    subject = subject.capitalize() if subject.isupper() else subject
    return re.sub(r"\bneyvia\b", "Neyvia", subject, flags=re.I)


def _balanced(value):
    punctuation = re.sub(r"(?<=\w)['’](?=\w)", "", value)
    if punctuation.count('"') % 2 or punctuation.count("'") % 2:
        return False
    pairs = {')': '(', ']': '[', '}': '{', '”': '“', '’': '‘'}
    stack = []
    for char in punctuation:
        if char in pairs.values():
            stack.append(char)
        elif char in pairs and (not stack or stack.pop() != pairs[char]):
            return False
    return not stack


def _short_phrase(value):
    if re.search(r"[\u2190-\u21ff\u2794-\u27bf]|(?:-|=)>|<(?:-|=)", value):
        return ""
    value = re.sub(r"[`*<>]", "", value).strip()
    value = re.sub(r"^(?:the|an?)\s+", "", value, flags=re.I)
    if value:
        value = value[0].upper() + value[1:]
    if not _balanced(value):
        return ""
    if len(value) > 1 and (value[0], value[-1]) in {('"', '"'), ("'", "'"), ('“', '”'), ('‘', '’')}:
        value = value[1:-1]
    # Never slice through a word or leave half of a parenthetical phrase.
    words = []
    for word in value.split():
        if len(words) == 9 or len(' '.join([*words, word])) > 48:
            break
        words.append(word)
    while words and not _balanced(' '.join(words)):
        words.pop()
    while words and words[-1].casefold().rstrip(',') in {'and', 'then', 'with', 'without', 'for', 'to', 'of', 'the', 'a', 'an', 'your', 'its'}:
        words.pop()
    return ' '.join(words).rstrip(' ,:;')


def short_title(brief, cwd=""):
    text = re.sub(r"\byou['’]re\b", "You are", clean_brief(brief), flags=re.I)
    opening = _opening(text)
    line = opening.splitlines()[0] if opening else ""
    line = re.sub(r"^(?:task|goal|project|title):\s*", "", line, flags=re.I)
    role = re.match(r"^you are (?:the |a |an )?(.+?) of (?:a |an |the )?([^,.!\n]+)", line, re.I)
    action = _opening_task(opening)
    owned = _owned_subject(opening)
    if owned:
        line = owned
    elif role:
        line = role[2][0].upper() + role[2][1:] + ": " + role[1].lower()
    if re.match(r"^you are working on\b", line, re.I) and action:
        line = action[1]
    line = re.sub(r"^(?:you are (?:taking over|working on|building|implementing|fixing)|your (?:task|job) is to|please)\s+", "", line, flags=re.I)
    if instruction_title(line):
        # A role description is not the task's name. Prefer an explicit action.
        line = action[1] if action else ""
    if re.match(r"^(?:do not|don't|never|must not|should not)\b", line, re.I):
        line = ""
    if not owned:
        line = re.split(r"[,;!?…]|(?<!\d)\.|\.(?!\d)|(?<!\s)\s+(?:in the repo|on branch)\b", line, maxsplit=1)[0]
    title = _short_phrase(line)
    if title and not owned and re.search(r"\bmod\b", opening, re.I) and not re.search(r"\bmods?\b", title, re.I):
        title = _short_phrase(title + " mod")
    if not title:
        folder = str(cwd or "").replace("\\", "/").rstrip("/").split("/")[-1]
        title = _short_phrase(folder + " task") if folder else ""
        title = title or "New task"
    return title

# A first message used as a name becomes a short one wherever a chat is named in a line. The same rules as tidyTitle in
# web/src/neyvia/next/nxLineWords.js; a name the owner gave is never passed in.
_FILLER = [re.compile(rule, re.I) for rule in (
    r"^\[?(?:image|attachment|file) ?#?\d*\]?[:\s]+",
    r"^(?:okay|ok|so|hey|hi|hello|now|well|please|alright|all right|right|also|um+|uh+|yeah|yes|basically|urgent|sorry|and|but)\b[\s,.:!-]*",
    r"^(?:what i(?:'d| would)? (?:want|need|like)(?: you)?(?: to do)? is(?: for you)?(?: to)?|i(?:'d| would)? (?:just )?(?:want|need|like)(?: for)?(?: you)?(?: to)?"
    r"|(?:can|could|would|will) you(?: please)?(?: just)?|i think (?:that )?(?:you|we) should|let(?:'s| us)|we (?:should|need to|have to)"
    r"|you (?:should|need to|have to|must|will)|(?:your|the) (?:task|job|goal) is(?: to)?|go ahead and)\b[\s,:]*",
    r"^you (?=(?:do|make|build|write|fix|check|run|add|create|find|read|keep)\b)",
    r"^(?:title|task|goal|project):\s*")]
_DANGLING = set("a an and as at be because but by can did do for from had has have he her his i if in into is it its my not of on or our over "
                "she so some than that the their them then there these they this those through to under until up was we were what when where which "
                "while who will with without you your".split())


def tidy_title(value):
    raw = " ".join(str(value or "").split())
    cut = bool(re.search(r"(?:…|\.\.\.)$", raw))
    start = re.sub(r"^he (?=[a-z]+ )", "The ", raw)
    if not (cut or len(raw) > 90 or re.match(r"https?:", raw, re.I) or (len(raw) > 40 and any(rule.match(raw) for rule in _FILLER[:3]))):
        return start
    site = re.search(r"\bhttps?://(?:www\.)?([^\s/]+)(?:/([\w.-]+/[\w.-]+))?", start, re.I)
    text = re.sub(r"\bhttps?://(?:www\.)?([^\s/]+)(/\S*)?", " ", re.sub(r"(?:…|\.\.\.)$", "", start), flags=re.I)
    text = " ".join(re.sub(r"[\"“”`*#]", "", text).split())
    before = None
    while before != text:
        before = text
        for rule in _FILLER:
            text = rule.sub("", text, count=1)
    clause = ""
    for part in re.split(r"[.;:!?](?:\s|$)|\s[–—-]\s|,\s|\s(?=(?:because|so that|which|where|whereas|although)\b)", text):
        if len(clause.split(" ")) < 3:
            clause = " ".join(one for one in (clause, part) if one)
    words = []
    for word in clause.strip().split(" "):
        if len(words) == 10 or len(" ".join([*words, word])) > 60:
            break
        words.append(word)
    if cut and words and text.endswith(" ".join(words)):
        words.pop()
    while len(words) > 1 and re.sub(r"[^a-z]", "", words[-1].lower()) in _DANGLING:
        words.pop()
    name = re.sub(r"[\s,;:.(–—-]+$", "", " ".join(words))
    if site and len(words) < 3:
        return site[2] or site[1]
    return name[0].upper() + name[1:] if len(name) >= 3 else clip(raw, 60)


def creation_title(value, brief, cwd):
    if value is None:
        return short_title(brief, cwd)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80 or any(ord(c) < 32 for c in value):
        raise ConnectedError("invalid_title", "Choose a chat name of 1 to 80 characters on one line.", 400)
    return value.strip()

def task_creation(title, brief, cwd=""):
    """The name of a chat Neyvia starts for a task: the task's own title, on one line, never the first words of the prompt
    or the folder's name. ``title`` may be any length; a chat name holds 80 characters."""
    name = tidy_title("".join(c if ord(c) >= 32 else " " for c in str(title or "")))
    if len(name) > 80:
        name = name[:79].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"
    brief = clean_brief(str(brief or ""))
    return {"title": name or short_title(brief, cwd), "derived": False, "brief": brief[:2000]}


def search_text(row, saved=None):
    return " ".join(str(v or "") for v in (row.title, row.brief, (saved or {}).get("creationBrief"), row.project, row.cwd, row.git_branch)).casefold()


def api_creation(value, message, cwd):
    """Only the new-chat API opts into naming; conversational prompts stay provider-owned."""
    brief = clean_brief(message)
    if value is None and not instruction_title(brief) and not re.match(r"^(?:task|goal|project|title):", brief, re.I):
        return None
    return {"title": creation_title(value, brief, cwd), "derived": value is None, "brief": brief}


def visible_title(value, brief="", cwd=""):
    text = str(value or "").strip()
    if re.search(r"</?(?:neyvia[-_:][\w-]+|system[-_]reminder|environment_context)\b", text, re.I):
        clean = clean_brief(text)
        if not clean or clean.startswith("<"):
            clean = clean_brief(brief)
        return short_title(clean if clean and not clean.startswith("<") else "", cwd)
    return text or "Untitled chat"


def projected_title(provider, saved, cwd=""):
    if saved.get("title"):
        return saved["title"]
    if saved.get("creationTitle"):
        return saved["creationTitle"]
    derived = saved.get("derivedTitle")
    if derived and (provider == saved.get("derivedFrom") or instruction_title(provider)
                    or not provider or provider.lower() in {"new chat", "untitled chat", "untitled session"}
                    or saved.get("creationBrief", "").startswith(provider)):
        # Derived names are replaceable display hints, not owner renames. Repair
        # old fragments on read; never overwrite a later provider/explicit title.
        return short_title(saved['creationBrief'], cwd) if saved.get('creationBrief') else derived
    return provider

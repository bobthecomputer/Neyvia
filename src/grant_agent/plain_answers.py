"""When typed or dictated words are a yes, a no, or neither.

A question gives the person buttons and a line to type in. Words that only begin with a yes, or hold one ("Approve nothing
yet", "Always ask me first", "ok, not yet"), are no yes. So a typed answer counts only when it is a button's own words, or
says nothing but yes or no, in English, French, German, Spanish, Italian or Portuguese. Everything else is "": the caller
does nothing, hands the words to the agent and asks again.
"""
from __future__ import annotations

import re
import unicodedata

_YES = (
    "yes|yep|yeah|yup|ok|okay|sure|fine|alright|all right|of course|go ahead|do it|please do|that's fine|allow|allow it|allow this|approve|approve it"
    "|approve this|approved|i approve|yes i approve|you may|go for it"
    "|oui|ouais|d'accord|vas-y|vas y|allez-y|allez y|bien sûr|autoriser|autorise|autorise-le|approuver|j'approuve|j'autorise"
    "|ja|jawohl|jo|klar|gerne|natürlich|einverstanden|in ordnung|mach das|mach es|erlauben|erlaube es|genehmigen|genehmigt|ich stimme zu"
    "|sí|si|vale|claro|claro que sí|por supuesto|adelante|de acuerdo|está bien|hazlo|permitir|permítelo|aprobar|apruebo|aprobado"
    "|sì|certo|certamente|va bene|d'accordo|vai|vai pure|fallo|procedi|consenti|consentilo|approva|approvo|approvato"
    "|sim|pode|pode ser|está bem|tá bom|tudo bem|com certeza|de acordo|vá em frente|avance|pode avançar|faça isso|aprovar|aprovo|aprovado"
)
_NO = (
    "no|nope|nah|no way|never|block|block it|refuse it|please don't|don't|do not|deny|denied|refuse|don't allow|do not allow|not allowed|don't allow it|don't do it|don't open it|stop"
    "|non|jamais|refuser|je refuse|n'autorise pas|ne pas autoriser|ne le fais pas"
    "|nein|nee|niemals|nicht erlauben|ablehnen|abgelehnt|mach das nicht|auf keinen fall"
    "|nunca|no permitir|no lo hagas|denegar|rechazar|de ninguna manera"
    "|mai|rifiuta|nega|non farlo|non consentire|assolutamente no"
    "|não|nao|recusar|negar|não permitir|não faça isso|de jeito nenhum"
)
# These say yes only behind a yes: "yes, open it", "oui, tu peux".
_WITH_YES = (
    "open it|send it|do that|do so|you can|you may|that's ok|that's okay|that's right|go|fine|i do|tu peux|vous pouvez|c'est bon|mach|du darfst|das passt|passt"
    "|puedes|ábrelo|puoi|aprilo|podes|abre"
)
# What the chat hands on when the person closes a question without answering it. That is no yes, and they are not asked at once again.
DISMISSED = "The person dismissed this question without an answer. Carry on without it, or ask again in your reply."
_POLITE = ("please|thanks|thank you|thx|merci|s'il te plaît|s'il vous plaît|stp|svp|bitte|danke|por favor|gracias|per favore|grazie"
           "|obrigado|obrigada")


def _only(words: str, then: str = "") -> re.Pattern:
    """The words, several of them or with a courtesy, and nothing else: "yes", "ok, go ahead", "ja bitte"."""
    words, then = unicodedata.normalize("NFC", words), unicodedata.normalize("NFC", then)
    return re.compile(rf"(?:{words})(?:[,.!]? (?:{words}{then}|{_POLITE}))*")


_ONLY_YES, _ONLY_NO = _only(_YES, "|" + _WITH_YES), _only(_NO)


def spoken(answer) -> str:
    """The answer without capitals, extra spaces, curly apostrophes and the full stop or exclamation mark at its end. A question
    mark and dots that trail off stay: "ok?" and "yes..." are no plain yes."""
    text = " ".join(unicodedata.normalize("NFC", str(answer or "")).replace("’", "'").casefold().split())
    return text if re.search(r"[.…]{2}$|…$", text) else re.sub(r"\s*[.!]+$", "", text)


def is_button(answer, *labels) -> bool:
    """Whether the answer is one of these buttons' own words."""
    said = spoken(answer)
    return bool(said) and any(said == spoken(label) for label in labels if label)


def plain_answer(answer) -> str:
    """"yes" or "no" when the answer says only that, else ""."""
    said = spoken(answer)
    if said == spoken(DISMISSED):
        return "no"
    return "yes" if _ONLY_YES.fullmatch(said) else "no" if _ONLY_NO.fullmatch(said) else ""


def quoted(answer) -> str:
    """The person's words for a message to the agent, on one line and not longer than a few sentences."""
    said = " ".join(str(answer or "").split())
    return said if len(said) <= 400 else said[:400] + "…"

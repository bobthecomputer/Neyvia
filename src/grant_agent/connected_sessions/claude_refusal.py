"""Why Claude Code did not start a turn, or ended it before Claude saw the message, in plain words with the next step.

The program writes such a reason to stderr before it exits, or into a result of its own (``errors``, and in newer
versions ``startup_failure_reason``: one word for the cause). The ones people meet have a sentence here; any other is
shown in the program's own words, shortened, without paths, keys, codes and options of its command line.

The chat shows a failure as it is written only when it is one short plain text (failure_words.shown_as_written, under 200
characters). A longer one is cut down there and loses its next step, so every sentence here stays within that.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable

from ..failure_words import _own_words as plain_words, shown_as_written, without_private

Scrub = Callable[[str], str]
SHOWN_CHARS = 140  # of the program's own words, beside Neyvia's (``started``, ``unfinished``)

_AGAIN = ", then send your message again."
# (its word for the cause, what it writes, Neyvia's error code, what the person reads)
_KNOWN: tuple[tuple[tuple[str, ...], str, str, str], ...] = (
    (("cli_version_too_old",),
     r"version of Claude Code \([^)]*\) needs an update|or higher\) is required to continue|minimum version required by your organization",
     "cli_too_old", "This Claude Code is too old, so it did not start. Open a terminal, type claude update and press Enter" + _AGAIN),
    ((), r"newer than the maximum version allowed by your organization",
     "cli_error", "Your organization allows only an older Claude Code than the one here, so it did not start. Ask the person who "
                  "manages it for the allowed version."),
    (("consumer_terms_accept_on_web",), r"need to accept them (?:at|on)\b",
     "terms", "Anthropic has new terms, and Claude Code does not start before you have answered them. Open claude.ai in your "
              "browser with the same account and answer them there" + _AGAIN),
    (("consumer_terms_review_in_terminal",), r"must run .{0,3}claude.{0,3} to review the updated terms|ACTION REQUIRED\].{0,80}Terms",
     "terms", "Anthropic has new terms, and Claude Code does not start before you have answered them. Open a terminal, type "
              "claude, press Enter and answer them" + _AGAIN),
    (("org_signin_ended", "gateway_signin_required"), r"(?!)",
     "auth_failed", "Your organization's Claude sign-in has ended. Sign in again in Settings, Connections" + _AGAIN),
    (("session_held_by_background",), r"(?!)",
     "cli_error", "Claude Code is still working on this chat in the background, so it was not opened here. Wait until "
                  "that ends" + _AGAIN),
    (("config_file_invalid",), r"(?!)",
     "cli_error", "Claude Code cannot read one of its own settings files, so it did not start. Open a terminal, type claude, press "
                  "Enter and follow what it says" + _AGAIN),
    (("cwd_unavailable",), r"(?!)",
     "cli_error", "Claude Code cannot open this chat's folder. It was moved, deleted or renamed, or you may not read it. Put it "
                  "back" + _AGAIN),
    (("shell_tool_missing",), r"(?!)",
     "cli_error", "Claude Code needs Git for Windows on this PC, so it did not start. Install Git for Windows" + _AGAIN),
    (("org_config_required_unavailable", "remote_settings_required_unavailable", "org_verify_failed"), r"(?!)",
     "cli_error", "Claude Code could not load what your organization requires, so it did not start. Check the internet connection"
                  + _AGAIN),
    (("bypass_root",), r"(?!)",
     "cli_error", "Claude Code does not start with Full access for this computer's root account. Choose less access for this chat"
                  + _AGAIN),
)
# A chat that began on another account, or on an API key, and the sign-in of now: the program goes on only when told to,
# because that account then reads the chat's history and pays. Neyvia never tells it to by itself.
_OTHER_ACCOUNT = re.compile(
    r"--allow-account-switch|this session wasn.t opened|(?:session|conversation) belongs to (?:a Console API key|another account)|"
    r"can.t (?:continue|be resumed) on (?:your current|this) sign-in|now signed in to a different organization|"
    r"continuing this conversation in a new account", re.IGNORECASE)
_NOT_A_REASON = re.compile(r"\(node:\d+\)|\(Use `node|\[\w+\]|(?:\w*warning|debug|info)\b|\d{4}-\d\d-\d\dT|.*terms will take effect|"
                           r".*Privacy Policy will take effect", re.IGNORECASE)
_CRASH = re.compile(r"\s*(?:at \S+.*[(:]\S*\d|File \"|\^+\s*$|\d+ \| )|Traceback \(|node:internal")
_SECRET = re.compile(r"\b(token|key|secret|password|authorization|bearer)(\s*[=:]\s*)\S+", re.IGNORECASE)
_HOOK_SAID = re.compile(r"\s*(?:UserPromptSubmit|UserPromptExpansion) operation (?:blocked|stopped) by hook:?\s*(.*)", re.IGNORECASE | re.DOTALL)


def account_refusal(text: str) -> str | None:
    """The chat belongs to another sign-in than the one in use: what that means and the ways on."""
    if not _OTHER_ACCOUNT.search(text):
        return None
    key = re.search(r"belongs to a Console API key", text, re.IGNORECASE)
    began, back = ("an API key", "Use that key") if key else ("another Claude sign-in", "Sign in with that one")
    # Where it says that the history stays with an organization, or that a copy has no use, no copy is offered.
    copy = re.search(r"--fork-session|/fork|in a new account", text) and not re.search(
        r"fork-session can.t help|opens only on a sign-in|only under that organization", text, re.IGNORECASE)
    if copy:  # the menu entry makes a copy (--fork-session), which the account of now reads and pays for
        return (f"This chat began with {began}, so your message was not sent. {back}, or choose \u201cContinue in a new chat\u201d in its "
                "menu: the account signed in now then reads it and pays.")
    return f"This chat began with {began}, so your message was not sent. Nothing is lost. {back} in Settings, Connections{_AGAIN}"


def known(text: str, cause: Any = None) -> tuple[str, str] | None:
    """(what to say, Neyvia's code) for a refusal Neyvia has a sentence for."""
    if said := account_refusal(text):
        return said, "account_changed"
    for causes, words, code, said in _KNOWN:
        if cause in causes or re.search(words, text, re.IGNORECASE):
            return said, code
    return None


def _short(text: str, limit: int) -> str:
    """Whole sentences up to the limit; a single longer one is cut at a word."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    ends = [match.end() for match in re.finditer(r"[.!?](?=\s)", head)]
    return head[:ends[-1]] if ends and ends[-1] > 40 else head.rsplit(" ", 1)[0].rstrip(" ,;:") + "\u2026"


def clean(text: str, scrub: Scrub, limit: int = SHOWN_CHARS) -> str:
    """Without keys, addresses of people and folders (a file keeps its name), and no longer than ``limit``."""
    text = re.sub(r"<(?:path|email|address|redacted)>", "(hidden)", scrub(without_private(_SECRET.sub(r"\1\2(hidden)", text))))
    return _short(" ".join(text.split()), limit)


def _quotes(text: str, prompt: str) -> bool:
    for line in str(prompt or "").splitlines():
        line = " ".join(line.split()).lower()
        if len(line) >= 8 and (line[:40] in text.lower() or len(text) >= 12 and text.lower() in line):
            return True
    return False


def own_words(lines: Iterable[str], scrub: Scrub, prompt: str = "") -> str:
    """What the program said, fit to show: no stack, warning, option of its command line, or line that carries the message."""
    kept = []
    for line in lines:
        text = re.sub(r"^(?:error|fatal)\s*:\s*", "", clean(str(line or ""), scrub, 2000), flags=re.IGNORECASE)
        if text and not _NOT_A_REASON.match(text) and not _quotes(text, prompt):
            kept.append(text)
    said = re.sub(r"\s*\([^()]*--[a-z][^()]*\)", "", " ".join(kept))
    said = " ".join(part for part in re.split(r"(?<=[.!?])\s+", said) if not re.search(r"(?:^|\s)--[a-z]", part))
    said = re.sub(r"\s*(?:\(exit code:? \d+\)|\bwith (?:exit )?code \d+)|\brequest[ _]id:? [\w-]+|\breq_\w+", "", said, flags=re.IGNORECASE)
    said = _short(plain_words(said), SHOWN_CHARS)
    return said if len(re.findall(r"[^\W\d_]{2,}", said)) >= 2 and shown_as_written(started(said)) else ""


def started(said: str) -> str:
    return f"Claude Code did not start this turn. It says: \u201c{said}\u201d"


def unfinished(said: str) -> str:
    return f"Claude Code could not finish this turn. It says: \u201c{said}\u201d"


def crashed(lines: Iterable[str]) -> bool:
    return any(_CRASH.match(line) for line in lines)


def refusal(lines: list[str], scrub: Scrub, *, cause: Any = None, prompt: str = "") -> tuple[str, str] | None:
    """(what to say, Neyvia's code) for a program that ended before it began the turn; None when it gave no reason."""
    whole = " ".join(" ".join(scrub(line).split()) for line in lines)
    if found := known(whole, cause):
        return found
    said = "" if crashed(lines) else own_words(lines, scrub, prompt)
    return (started(said), "cli_error") if said else None


_HOOK_KINDS = {"blocked_by_hook", "stopped_by_hook", "dropped_by_hook", "not_passed_on", "no_verdict"}


def hook_ended(message: dict[str, Any]) -> dict[str, Any] | None:
    """How a hook ended a prompt before Claude saw it, from the program's line about it; None for any other line."""
    if message.get("level") == "notice":
        return None  # a report of background work, or another session's message: not one the person sent
    ended = message.get("prompt_submit_outcome")
    if isinstance(ended, dict) and ended.get("kind") in _HOOK_KINDS:  # the program may add kinds that mean something else
        return ended
    text = next((value for key in ("content", "result") if isinstance(value := message.get(key), str) and _HOOK_SAID.match(value)), None)
    if text is None:
        return None
    reason = re.split(r"\n\s*Original prompt:", _HOOK_SAID.match(text)[1])[0]
    return {"kind": "blocked_by_hook", "reason": reason}


def hook_words(ended: dict[str, Any], scrub: Scrub) -> str:
    """The person's sentence for ``hook_ended``: what stopped the message, its reason, and what to do."""
    reason = clean(str(ended.get("reason") or ""), scrub, 300)
    says = f" It says: \u201c{reason}\u201d" if reason else ""
    if ended.get("kind") == "not_passed_on":
        return "A plugin of Claude Code answered your message itself, so it did not go on to Claude." + says
    if ended.get("kind") == "no_verdict":
        said = "A hook of Claude Code, a check before each message, gave no answer, so Claude did not get yours."
    else:
        said = "A hook of Claude Code, a check before each message, stopped yours."
    if ended.get("prompt_kept") is True:
        return said + says + " It stays in this chat, and Claude reads it with your next one."
    return said + says + " Change the message or the hook" + _AGAIN


def hook_failure(ended: dict[str, Any], scrub: Scrub) -> tuple[str, str | None]:
    """(the turn's failure, a note for the chat with the whole reason when that is too long for it)."""
    whole = hook_words(ended, scrub)
    if shown_as_written(whole):
        return whole, None
    return hook_words({**ended, "reason": ""}, scrub), whole

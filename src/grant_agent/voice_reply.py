"""Spoken replies for Talk mode (plan 40 idea 60): the agent's answer read aloud by a local voice.

The voice is the computer's own: Windows' speech engine (SAPI 5 through COM) or the Mac's ``say`` program, already
there, free and offline: no model download, no network, no key. On Windows one worker thread owns the COM voice so a
reply is spoken in about half a second instead of a cold PowerShell start (8.5 s measured 2 Nov). Either way the voice
only writes a sound file: Neyvia's window plays it with its microphone closed, and stops it at once. Where there is no
voice, the route and the dictation status say why.

What is spoken is a short form of the reply: code blocks, links, tables and markdown marks are left out, and only the
first sentences up to SPOKEN_MAX characters are read, ending with "The rest is in the chat." when cut. The language
follows the reply's words (French voice for French text). Audio is cached under <state>/.neyvia/voice-replies/ and
each finished round (speech to words, words to reply, reply to voice) is appended to
<state>/.neyvia/voice-talk.jsonl with its timings, so a round trip can be recounted.

This module never reads or writes the dictation settings (.neyvia/dictation.json) or any other voice setting.
Off: NEYVIA_VOICE_REPLY=0.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

SPOKEN_MAX = 420
CACHE_KEEP = 60
MAX_BODY = 64_000
VOICES = {"fr": ("Hortense", "Julie", "Paul"), "en": ("Hazel", "Zira", "George", "Susan")}
SAY = "/usr/bin/say"
MAC_VOICES = {"fr": ("Audrey", "Aurélie", "Thomas", "Jacques", "Amélie"), "en": ("Ava", "Zoe", "Allison", "Samantha", "Daniel", "Karen")}
CUT_NOTE = {"en": "The rest is in the chat.", "fr": "La suite est dans le chat."}


class VoiceReplyError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def enabled() -> bool:
    return os.environ.get("NEYVIA_VOICE_REPLY", "1").strip().lower() not in {"0", "false", "off", "no"}


def available() -> bool:
    return os.name == "nt" or bool(_mac_voices())


def why_not() -> str:
    """Why replies cannot be read aloud here, in plain words; "" when they can."""
    if not enabled():
        return "Spoken replies are switched off on this computer (NEYVIA_VOICE_REPLY=0)."
    if available():
        return ""
    if sys.platform == "darwin":
        return "This Mac has no voice to read replies aloud. You can add one in System Settings under Accessibility."
    return "Reading replies aloud needs Windows or a Mac."


# --------------------------------------------------------------------------- what is said


def spoken_form(text: str, limit: int = SPOKEN_MAX) -> dict[str, Any]:
    """The reply as it should sound: prose only, first sentences, plain words. Returns {text, language, cut}."""
    from .neyvia_prompt_dictation import detect_language
    raw = str(text or "")
    body = re.sub(r"```.*?(```|$)", " ", raw, flags=re.S)                     # code blocks
    body = re.sub(r"^(?:(?<!^\n)(?<!^[^\S\n]\n)\s+)?\|.*\|\s*$", " ", body, flags=re.M)                   # table rows
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", body)                         # images
    body = re.sub(r"\[([^\]]{1,500}+)\]\([^)]*\)", r"\1", body)                      # links keep their words
    body = re.sub(r"https?://\S+", "a link", body)
    body = re.sub(r"`([^`]{1,40})`", r"\1", body)                             # short inline code reads as words
    body = re.sub(r"`[^`]*`", " ", body)
    body = re.sub(r"^\s{0,3}(#{1,6}|[-*+]|\d+[.)])\s+", "", body, flags=re.M)  # headings, list marks
    body = re.sub(r"[*_~>]+", "", body)
    lines = []
    for line in (part.strip() for part in body.splitlines()):
        line = re.sub(r"\s{2,}", " ", line)
        if not line:
            continue
        line = line[:-1].rstrip() + "." if line[-1] in ":;," else line
        lines.append(line if line[-1] in ".!?" else line + ".")
    body = " ".join(lines)
    language = detect_language(body).get("language")
    language = "fr" if language == "fr" else "en"
    sentences = re.split(r"(?<=[.!?])\s+", body)
    said, cut = "", False
    for sentence in sentences:
        if not sentence:
            continue
        if said and len(said) + 1 + len(sentence) > limit:
            cut = True
            break
        said = f"{said} {sentence}".strip()
    if len(said) > limit:  # one very long sentence
        said, cut = said[:limit].rsplit(" ", 1)[0] + ".", True
    if cut:
        said = f"{said} {CUT_NOTE[language]}"
    return {"text": said, "language": language, "cut": cut}


# --------------------------------------------------------------------------- the local voice (one COM thread)


class _Voice:
    def __init__(self):
        self.jobs: queue.Queue = queue.Queue()
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self.names: list[str] = []

    def _run(self):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        voice = win32com.client.Dispatch("SAPI.SpVoice")
        tokens = voice.GetVoices()
        self.names = [tokens.Item(i).GetDescription() for i in range(tokens.Count)]
        while True:
            text, language, out, done = self.jobs.get()
            try:
                wanted = VOICES.get(language, VOICES["en"])
                for index in range(tokens.Count):
                    if any(name in tokens.Item(index).GetDescription() for name in wanted):
                        voice.Voice = tokens.Item(index)
                        break
                stream = win32com.client.Dispatch("SAPI.SpFileStream")
                stream.Open(str(out), 3)  # SSFMCreateForWrite
                voice.AudioOutputStream = stream
                voice.Speak(text)
                stream.Close()
                done.put((voice.Voice.GetDescription(), None))
            except Exception as error:  # noqa: BLE001 - handed back to the caller as a refusal
                done.put((None, error))

    def say(self, text: str, language: str, out: Path, timeout: float = 30) -> str:
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="neyvia-voice-reply", daemon=True)
                self.thread.start()
        done: queue.Queue = queue.Queue()
        self.jobs.put((text, language, out, done))
        try:
            name, error = done.get(timeout=timeout)
        except queue.Empty:
            raise VoiceReplyError("voice_timeout", "The local voice did not answer in time.") from None
        if error is not None:
            raise VoiceReplyError("voice_failed", f"The local voice could not speak: {error}")
        return name


_VOICE = _Voice()


# --------------------------------------------------------------------------- the Mac's own voice (the say program)


_mac_found: list[tuple[str, str]] = []  # (name as say wants it, language), kept once there is one
_mac_none_until = 0.0  # none found: looked for again after a minute, for a voice added meanwhile
_mac_lock = threading.Lock()


def _mac_voices() -> list[tuple[str, str]]:
    global _mac_none_until
    if _mac_found or sys.platform != "darwin":
        return _mac_found
    with _mac_lock:
        if not _mac_found and time.monotonic() >= _mac_none_until:
            try:
                listed = subprocess.run([SAY, "-v", "?"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10).stdout.decode("utf-8", "replace")
            except (OSError, subprocess.SubprocessError):
                listed = ""
            # "Samantha (English (US)) en_US    # Hello! My name is Samantha."
            _mac_found[:] = re.findall(r"^(\S.*?)\s+([a-z]{2,3})[_-]\w+\s+#", listed, flags=re.M)
            _mac_none_until = time.monotonic() + 60
        return _mac_found


def _mac_voice(language: str) -> str | None:
    """The best voice for this language, else the one the person set for the whole Mac (None)."""
    names = [name for name, spoken in _mac_voices() if spoken == language]
    for wanted in MAC_VOICES.get(language, MAC_VOICES["en"]):
        for name in names:
            if unicodedata.normalize("NFC", name).split(" (")[0] == wanted:
                return name
    return names[0] if names else None


def _mac_say(text: str, language: str, out: Path, timeout: float = 30) -> str:
    """Write the spoken text into ``out``; nothing is played. The words go in on standard input, so no other program
    can read them in the list of running commands."""
    voice = _mac_voice(language)
    text = re.sub(r"([\[\]])\1+", r"\1", text)  # say takes [[...]] as an order to itself, not as words
    try:
        done = subprocess.run([SAY, *(["-v", voice] if voice else []), "-o", str(out), "--file-format=WAVE", "--data-format=LEI16@22050", "-f", "-"],
                              input=text.encode("utf-8", "replace"), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise VoiceReplyError("voice_timeout", "The Mac's voice did not answer in time.") from None
    except OSError as error:
        raise VoiceReplyError("voice_failed", f"The Mac's voice could not speak: {error}") from error
    if done.returncode:
        raise VoiceReplyError("voice_failed", "The Mac's voice could not speak. " + done.stderr.decode("utf-8", "replace").strip()[:200])
    return voice or "the voice set for this Mac"


def _seconds(sound: Path) -> float:
    import wave
    try:
        with wave.open(str(sound), "rb") as audio:
            return round(audio.getnframes() / float(audio.getframerate() or 1), 2)
    except (OSError, EOFError, wave.Error):
        return 0.0


def for_status(wait: float = 1.0) -> dict[str, Any]:
    """What the start of a voice chat needs to know: {available, reason}. A Mac that is slow to list its voices never
    holds this up: available is None until it has answered."""
    answer: dict[str, Any] = {"available": None, "reason": ""}

    def look():
        reason = why_not()
        answer.update(available=not reason, reason=reason)
    looking = threading.Thread(target=look, name="neyvia-voice-look", daemon=True)
    looking.start()
    looking.join(wait)
    return dict(answer)


def _store(state_root: Path) -> Path:
    path = Path(state_root) / ".neyvia" / "voice-replies"
    path.mkdir(parents=True, exist_ok=True)
    return path


def speak(state_root: Path, text: str) -> dict[str, Any]:
    """Speak a reply into a WAV file under the state root. Returns {path, bytes, voice, language, spoken, cut, ms, cached}."""
    if not enabled():
        raise VoiceReplyError("off", why_not())
    if not available():
        raise VoiceReplyError("unavailable", why_not())
    form = spoken_form(text)
    if not form["text"]:
        raise VoiceReplyError("empty", "This reply has nothing to read aloud (only code or tables).")
    key = hashlib.sha256(f"{form['language']}\n{form['text']}".encode()).hexdigest()[:24]
    folder = _store(state_root)
    out = folder / f"{key}.wav"
    meta = folder / f"{key}.json"
    started = time.perf_counter()
    if out.exists() and meta.exists():
        info = json.loads(meta.read_text(encoding="utf-8"))
        return {**info, "path": str(out), "ms": int((time.perf_counter() - started) * 1000), "cached": True}
    temp = folder / f".{key}.{os.getpid()}.{threading.get_ident()}.wav"
    try:
        voice = (_mac_say if sys.platform == "darwin" else _VOICE.say)(form["text"], form["language"], temp)
        seconds = _seconds(temp)
        if not seconds:
            raise VoiceReplyError("voice_failed", "The voice of this computer wrote no sound for this reply.")
        os.replace(temp, out)
    except (VoiceReplyError, OSError):
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass  # still held by a voice that did not answer
        raise
    info = {"bytes": out.stat().st_size, "voice": voice, "language": form["language"], "spoken": form["text"], "cut": form["cut"],
            "seconds": seconds}
    meta.write_text(json.dumps(info), encoding="utf-8")
    for old in sorted(folder.glob("*.wav"), key=lambda p: p.stat().st_mtime)[:-CACHE_KEEP]:
        for path in (old, old.with_suffix(".json")):
            try:
                path.unlink()
            except OSError:
                pass
    return {**info, "path": str(out), "ms": int((time.perf_counter() - started) * 1000), "cached": False}


ROUND_KEYS = ("sessionId", "heardText", "speechMs", "speechEndToWordsMs", "wordsToSentMs", "sentToReplyMs", "replyToVoiceMs",
              "voiceMs", "roundMs", "engine", "device", "interrupted", "replyItem")


def record_round(state_root: Path, row: dict[str, Any]) -> dict[str, Any]:
    """Append one Talk round's timings (as the page measured them) to voice-talk.jsonl."""
    clean = {key: row.get(key) for key in ROUND_KEYS if key in row}
    clean["heardText"] = str(clean.get("heardText") or "")[:400]
    clean["at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    path = Path(state_root) / ".neyvia" / "voice-talk.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(clean) + "\n")
    return clean


# --------------------------------------------------------------------------- HTTP


def serve_http(backend, handler, parsed, method: str) -> None:
    """POST /api/ui/voice/speak {text} -> audio/wav (headers carry what was said); POST /api/ui/voice/round {..} -> JSON."""
    from .ui_command_bus import state_root
    from .web_backend import _json_response
    length = int(handler.headers.get("content-length") or 0)
    if method != "POST" or length < 0 or length > MAX_BODY:
        _json_response(handler, 400 if method == "POST" else 405, {"ok": False, "error": "Send the reply text as JSON (POST)."})
        return
    try:
        body = json.loads(handler.rfile.read(length) or b"{}")
    except ValueError:
        _json_response(handler, 400, {"ok": False, "error": "The body is not JSON."})
        return
    root = state_root(backend.root)
    if parsed.path == "/api/ui/voice/round":
        _json_response(handler, 200, {"ok": True, "data": record_round(root, body if isinstance(body, dict) else {})})
        return
    try:
        result = speak(root, str((body or {}).get("text") or ""))
    except VoiceReplyError as error:
        _json_response(handler, 409 if error.code in {"off", "unavailable", "empty"} else 503,
                       {"ok": False, "error": str(error), "code": error.code})
        return
    data = Path(result["path"]).read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", "audio/wav")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Neyvia-Voice", json.dumps({k: result[k] for k in ("voice", "language", "cut", "ms", "cached", "seconds")}))
    handler.end_headers()
    handler.wfile.write(data)

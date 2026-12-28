"""Isolated installed-library reader; stdin and stdout are JSON, never provider data.

It runs as a process of its own: a PDF from anywhere can unpack to far more than its size, and pypdf's own limits do not
cover everything. Whatever happens here ends here, and the service only sees a sentence about it.
"""
from __future__ import annotations

import json
import re
import sys
import time

TOO_LARGE = "This PDF unpacks to far more than its size, so reading its text was stopped before it filled the memory of this computer."
TOO_MUCH = "This PDF is built so that reading its text would take far too much work, so that was stopped. Open it in a PDF viewer to see what it is."
MEMORY = 1024 * 1024 * 1024
DRAWING = 20_000_000  # numbers and commands of one page. pypdf stops at 2 million, which a detailed map or plan can hold
MAX_TEXT = 2 * 1024 * 1024  # characters of one answer


def _clean(text):
    """The text as real characters. A broken math font can give half of one, which no file or answer can hold."""
    return str(text or "").encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _open(path):
    from pypdf import PdfReader
    try:
        from pypdf import overwrite_configuration
        overwrite_configuration(stream_parsing_work_maximum_count=DRAWING)
    except (ImportError, TypeError):
        pass  # an older pypdf of another interpreter has no such limit
    reader = PdfReader(path, strict=False)
    # Most protected papers and statements only limit printing: they open everywhere without a password.
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("This PDF needs a password to open. Save a copy without the password and use that.")
    return reader


def read(request):
    import pypdf
    reader = _open(request["path"])
    deadline = time.monotonic() + float(request.get("seconds", 45))
    count = len(reader.pages)
    result = {"pages": count, "engine": "pypdf"}
    if request["action"] == "extract":
        page = int(request["page"])
        if not 1 <= page <= count:
            raise ValueError("Page is outside this PDF")
        text = _clean(reader.pages[page - 1].extract_text())
        limit = int(request.get("maxChars", 20000))
        result.update(page=page, text=text[:limit], totalChars=len(text), truncated=len(text) > limit)
    elif request["action"] == "search":
        query = str(request["query"])
        limit = int(request.get("maxHits", 500))
        hits = []
        if query:
            for number, page in enumerate(reader.pages, 1):
                if number > 1 and time.monotonic() > deadline:
                    result.update(hits=hits, truncated=True, searchedPages=number - 1)
                    return result
                text = _clean(page.extract_text())
                # Search original text: casefold can expand Unicode characters
                # and shift citation offsets (observed in real RFC PDFs).
                for match in re.finditer(re.escape(query), text, re.IGNORECASE):
                    at = match.start()
                    if len(hits) >= limit:
                        result.update(hits=hits, truncated=True)
                        return result
                    hits.append({"page": number, "offset": at,
                                 "text": text[max(0, at - 30):match.end() + 60]})
        result.update(hits=hits, truncated=False)
    elif request["action"] == "pages":
        # The first pages one after another, as far as the time and the size of an answer allow.
        limit, texts, characters = int(request.get("maxChars", MAX_TEXT)), [], 0
        first = reader.pages[:int(request.get("first", count))]
        for page in first:
            if characters >= MAX_TEXT or texts and time.monotonic() > deadline:
                break
            text = _clean(page.extract_text())
            texts.append({"text": text[:min(limit, MAX_TEXT - characters)], "totalChars": len(text)})
            characters += len(text) + 2
        meta, box = reader.metadata or {}, reader.pages[0].mediabox if count else None
        result.update(version=pypdf.__version__, texts=texts, truncated=len(texts) < len(first) or characters >= MAX_TEXT,
                      pageSize=[round(float(box.width)), round(float(box.height))] if count else None,
                      rotations=[int(page.get("/Rotate") or 0) for page in first],
                      info={key: _clean(meta.get("/" + key)) for key in ("Title", "Author", "Subject", "Producer") if meta.get("/" + key)})
    return result


def _watch_memory():
    """End this process when it holds more than MEMORY. macOS and Windows keep no such limit for a program."""
    import os
    import threading
    try:
        import psutil
    except ImportError:
        return  # another interpreter's reader: the time limit still holds
    this = psutil.Process()

    def watch():
        while this.memory_info().rss < MEMORY:
            time.sleep(0.1)
        print(TOO_LARGE, file=sys.stderr, flush=True)
        os._exit(1)
    threading.Thread(target=watch, daemon=True).start()


def main():
    return read(json.load(sys.stdin))


if __name__ == "__main__":
    import logging
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    logging.disable(logging.CRITICAL)  # stderr is the reason the person reads, not the library's notes about the file
    _watch_memory()
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except Exception as exc:
        print(TOO_MUCH if type(exc).__name__ == "LimitReachedError" else str(exc), file=sys.stderr)
        raise SystemExit(1)

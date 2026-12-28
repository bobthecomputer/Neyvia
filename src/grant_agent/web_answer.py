"""A bounded, extractive fact lookup over the existing public search and documents.

Retrieval scores select passages, never certify semantic entailment. Agreement is
reported only for the same explicit extraction from distinct publisher domains
and nonidentical pages. Multi-hop reasoning belongs to research.answer.
"""
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit

from .research_journey import _stem, keywords, rank, select
from .research_pipeline import normalized, public_url, source_access_problem
from .research_sources import explicit_as_of
from .research_quotes import STOP
from .result_stamp import instant, page_metadata, stamp

DESCRIPTION = ("Use web.answer first for a quick public fact, name, number or date with an exact passage and link. "
               "Searches and fetches in parallel, scores passages in plain text, returns page/fetch dates, "
               "stops on two independent matching extractions; reports disagreement or not found without guessing. "
               "Use neyvia.research.answer for multi-hop reasoning, comparisons requiring several premises, or a sourced report.")
PROPERTIES = {
    "question": {"type": "string", "minLength": 1, "maxLength": 2000},
    "urls": {"type": "array", "items": {"type": "string", "maxLength": 2000}, "maxItems": 8,
             "description": "Optional public source URLs; omit to search."},
    "maxSources": {"type": "integer", "minimum": 2, "maximum": 8},
    "timeoutSeconds": {"type": "number", "minimum": 1, "maximum": 60},
    "vertical": {"type": "string", "enum": ["web", "encyclopedia", "scholarly", "code"]},
}


def tool_spec(spec_type):
    return spec_type(name="web.answer", description=DESCRIPTION, category="web", mutability_class="read",
                     capabilities=("web.search", "web.document", "web.citation"),
                     input_schema={"type": "object", "properties": PROPERTIES, "required": ["question"], "additionalProperties": False})


def attach(registry, spec_type):
    spec = tool_spec(spec_type)
    registry._specs[spec.name] = spec
    registry._handlers[spec.name] = lambda args: answer(args["question"], registry=registry,
        urls=args.get("urls"), max_sources=args.get("maxSources", 6), timeout_seconds=args.get("timeoutSeconds", 20),
        vertical=args.get("vertical", "web"))


def publisher(url):
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    parts = host.split(".")
    # Conservative common public suffixes; unknown suffixes can undercount,
    # never count subdomains of the same publisher as separate evidence.
    size = 3 if len(parts) > 2 and ".".join(parts[-2:]) in {"co.uk", "org.uk", "com.au", "co.nz", "co.jp", "com.br", "co.in"} else 2
    return ".".join(parts[-size:])


def _key(value):
    return re.sub(r"[^\w%]+", " ", re.sub(r"(?<=\d),(?=\d)", "", value).casefold()).strip()


def _extract(question, passage):
    """Only explicit source values; ambiguous extractions keep their sentence."""
    if re.search(r"\b(search results for|search this site|related searches)\b", passage, re.I):
        return None
    if re.search(r"\b(not (?:known|knowable|published|available)|unknown|cannot be determined|no (?:reliable |public )?record|speculat|will be|might be|could be)\b", passage, re.I):
        return None
    if re.match(r"\s*(when|what date|which year|what year|in what year|on what date)\b", question, re.I):
        month = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
        dates = re.findall(r"\b(?:\d{4}-\d{2}-\d{2}|" + month + r"\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+" + month + r"\s+\d{4})\b", passage, re.I)
        if not dates:
            dates = re.findall(r"\b(?:1[5-9]|20|21)\d{2}\b", passage)
        dates = list(dict.fromkeys(dates))
        if len(dates) == 1 and dates[0] not in question:
            return dates[0]
        return None
    if re.match(r"\s*how old\b", question, re.I):
        ages = re.findall(r"\b(?:aged\s+(\d{1,3})|(\d{1,3})\s*(?:years?[- ]old|years? of age))\b", passage, re.I)
        ages = list(dict.fromkeys(a or b for a, b in ages))
        return ages[0] if len(ages) == 1 else None
    if re.search(r"\b(how many|how much|population|height|distance|what number)\b", question, re.I):
        numbers = re.findall(r"(?<![\w.])\d+(?:[,.]\d+)*(?:\s*(?:million|billion|trillion|percent|%|kilometres?|kilometers?|km|metres?|meters?|kg|USD|EUR))?(?!\w)", passage, re.I)
        numbers = list(dict.fromkeys(n for n in numbers if not re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", question)))
        if len(numbers) == 1:
            return numbers[0].strip()
        return None
    if re.search(r"\b(who|which actor|which person|which author|what is the name|what was the name)\b", question, re.I):
        names = re.findall(r"\b(?:by|is|was|named|called)\s+([A-Z][\w’'-]+(?:\s+[A-Z][\w’'-]+){1,4})\b", passage)
        subject = re.match(r"([A-Z][\w’'-]+(?:\s+[A-Z][\w’'-]+){1,4})\s+(?:is|was|has|had|wrote|created|founded)\b", passage)
        if subject:
            names.append(subject[1])
        names = list(dict.fromkeys(names))
        if len(names) == 1:
            return names[0]
        return None
    # An exact declarative sentence is a fact candidate, not a guessed scalar.
    return passage if len(passage) <= 450 and re.search(r"\b(is|was|are|were|has|had|became|founded|created|wrote|launched|born|opened)\b", passage, re.I) else None


def _date_key(value):
    for form in ("%B %d, %Y", "%B %d %Y", "%d %B %Y", "%Y-%m-%d", "%b %d, %Y", "%b %d %Y", "%d %b %Y"):
        try:
            return datetime.strptime(value.replace(".", ""), form).date().isoformat()
        except ValueError:
            pass
    return _key(value)


def _candidates(question, document):
    text = document["text"]
    def terms_of(value):
        return {"release" if (s := _stem(t)) == "releas" else s for t in keywords(value) if t not in STOP}
    terms = terms_of(question)
    # Identity can be in the title, but a requested attribute must be in text.
    title_terms = terms_of(document.get("title", ""))
    attributes = (terms - title_terms) | (terms & {"release", "birth", "launch", "date", "found", "population", "count", "height", "distance", "author", "write", "discover", "invent", "open"})
    prerelease = r"\b(alpha|beta|candidate|rc\d+|planned|proposed|expected)\b"
    if not re.search(prerelease, question, re.I) and re.search(prerelease, document.get("title", ""), re.I):
        return []
    if re.search(r"\b(version|release|python)\b", question, re.I):
        version = r"\b\d+\.\d+(?:\.\d+)?(?:a\d+|b\d+|rc\d+)?\b"
        asked = re.findall(version, question)
        titled = re.findall(version, document.get("title", ""))
        if asked and titled and not all(any(q == v or q.endswith(".0") and q[:-2] == v for v in titled) for q in asked):
            return []
    result = []
    ranked = rank(question, [document], per_source=6, total=6)
    # Short labelled facts ("Release Date: Oct. 2, 2023") are real
    # observations too. Sentence tokenization must not lose them at "Oct.".
    fields = []
    for match in re.finditer(r"(?m)^.{0,100}:.{1,250}$", text):
        label = match[0].split(":", 1)[0]
        final_release = "release" in terms and re.search(r"\b\d+\.\d+(?:\.\d+)?\s+final\b", label, re.I)
        if terms_of(label) & attributes or final_release:
            fields.append({"start": match.start(), "end": match.end(), "score": 1000})
    for row in fields + ranked:
        start, end = row["start"], row["end"]
        passage = text[start:end]
        if not re.search(prerelease, question, re.I) and re.search(prerelease, passage, re.I):
            continue
        found = terms_of(passage)
        coverage = len(terms & (found | title_terms)) / max(1, len(terms))
        explicit_final = "release" in terms and re.search(r"\b\d+\.\d+(?:\.\d+)?\s+final\b", passage, re.I)
        if coverage < .7 or attributes and not attributes & found and not explicit_final or passage.rstrip().endswith("?"):
            continue
        fact = _extract(question, passage)
        if not fact:
            continue
        key = _date_key(fact)
        result.append({"fact": fact, "passage": passage, "link": document["finalUrl"], "pageDate": document.get("pageDate"),
                       "pageDateBasis": document.get("pageDateBasis", "unknown"), "fetchedAt": document.get("fetchedAt"),
                       "readAt": instant(), "cacheHit": document.get("cacheHit", False), "start": start, "end": end,
                       "document": document.get("document"), "textSha256": document["textSha256"],
                       "publisher": publisher(document["finalUrl"]), "match": key, "score": row["score"],
                       "coverage": round(coverage, 3)})
    return result


def answer(question, *, registry=None, urls=None, max_sources=6, timeout_seconds=20, vertical="web", saved_pages=None):
    """One public lookup. saved_pages is a replay adapter, never a gold answer."""
    question = str(question).strip()
    if not question or len(question) > 2000 or not 1 <= timeout_seconds <= 60 or not 2 <= max_sources <= 8:
        raise ValueError("Ask one question <=2000 characters, 2..8 sources and a 1..60 second budget")
    started, fetched = time.monotonic(), instant()
    deadline = started + timeout_seconds
    attempts, documents, candidates = [], [], []
    cancelled = threading.Event()
    from .public_web_search import search
    from .native_tools import _request, _DuckDuckGoParser, _ReadableHtmlParser

    def request(url, **kwargs):
        if cancelled.is_set() or time.monotonic() >= deadline:
            raise TimeoutError("web.answer budget exhausted")
        public_url(url)
        kwargs["timeout"] = max(.1, min(6, deadline - time.monotonic()))
        return _request(url, **kwargs)

    def fetch(row, index):
        if cancelled.is_set():
            raise TimeoutError("Agreement already reached")
        url = public_url(row["url"])
        if saved_pages is not None:
            page = next(p for p in saved_pages if p["url"] == url)
            if not page.get("fetchedAt"):
                raise ValueError("Saved source has no recorded fetch time")
            text = page["text"]
            return {**page, "index": index, "finalUrl": url, "cacheHit": True,
                    "textSha256": hashlib.sha256(text.encode()).hexdigest()}
        if registry is None:
            raise ValueError("Live lookups require a native document registry")
        cached = registry.documents.cached(url, 120)
        if cached:
            text, metadata = cached
            return {**metadata, "text": text, "index": index, "cacheHit": True}
        body, response = request(url, headers={"User-Agent": "NeyviaAgent/1.0 (Automation; public fact lookup)"})
        final = public_url(response.geturl())
        content_type = str(response.headers.get("Content-Type", ""))
        if "application/pdf" in content_type or b"%PDF-" in body[:1024]:
            raise ValueError("PDF needs web.fetch or research.journey; quick lookup did not guess from binary content")
        from .web_documents import decoded
        page = decoded(body, response.headers.get_content_charset(), content_type)
        parser = _ReadableHtmlParser()
        if "html" in content_type or "<html" in page[:500].lower():
            parser.feed(page)
            text, title = parser.readable_blocks(), parser.title
        else:
            text, title = page, row.get("title", "")
        problem = source_access_problem(title, text)
        if problem or len(text.strip()) < 40:
            raise ValueError(problem or "No readable page text")
        if len(question) > 80 and normalized(question[:120]) in normalized(text):
            raise ValueError("Exact benchmark-question mirror refused before answer extraction")
        metadata = {"url": url, "finalUrl": final, "title": title, "status": getattr(response, "status", 200),
                    "contentType": content_type, "responseTruncated": len(body) >= 2 * 1024 * 1024,
                    **page_metadata(body, last_modified=response.headers.get("Last-Modified"))}
        if cancelled.is_set():
            raise TimeoutError("Lookup stopped before this page was stored")
        text, metadata = registry.documents.save(url, text, metadata, body)
        return {**metadata, "text": text, "index": index, "cacheHit": False}

    def search_rows():
        if saved_pages is not None:
            # Replay uses the same lexical retrieval over saved source text,
            # not the reference answer or its URLs.
            return [{"url": p["url"], "title": p.get("title", ""), "snippet": ""} for p in sorted(saved_pages,
                key=lambda p: len(set(keywords(question)) & set(keywords(p.get("title", "") + " " + p["text"]))), reverse=True)[:max_sources]]
        if urls:
            return [{"url": public_url(url), "title": "", "snippet": ""} for url in urls]
        result = search({"query": question, "limit": max_sources, "vertical": vertical, "counterSearch": "off",
                         "timeoutSeconds": max(1, min(8, deadline - time.monotonic() - 2))}, request=request, parser_type=_DuckDuckGoParser)
        attempts.extend({"stage": "search", **row} for row in result["transportAttempts"])
        return result["results"]

    status, reason = "not_found", "No readable passage supports this question"
    chosen, agreement = [], False
    # Plain code cannot answer a future/private unknowable question from a
    # superficially matching sentence. Keep it in the denominator as abstention.
    unknowable = bool(re.search(r"\b(will .* (?:win|be|happen)|tomorrow|unpublished|private password|unknowable)\b", question, re.I))
    pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="web-answer")
    pending = {}
    try:
        if unknowable:
            rows = []
        else:
            planning = pool.submit(copy_context().run, search_rows)
            rows = select(planning.result(timeout=max(.01, deadline - time.monotonic())), max_sources)
        attempts.append({"stage": "plan", "urls": [r["url"] for r in rows], "asOf": explicit_as_of(question)})
        pending = {pool.submit(copy_context().run, fetch, row, i): row for i, row in enumerate(rows)}
        while pending and time.monotonic() < deadline:
            done, _ = wait(pending, timeout=max(0, deadline - time.monotonic()), return_when=FIRST_COMPLETED)
            if not done:
                break
            # Inspect every completed result before an early stop, retaining
            # any disagreement already observed in the same batch.
            for future in sorted(done, key=lambda f: pending[f]["url"]):
                row = pending.pop(future)
                try:
                    document = future.result()
                    if len(question) > 80 and normalized(question[:120]) in normalized(document["text"]):
                        raise ValueError("Exact benchmark-question mirror refused, including cached/replayed sources")
                    cutoff = explicit_as_of(question)
                    if cutoff and document.get("pageDate") and document["pageDate"][:10] > cutoff:
                        raise ValueError("Page is newer than the requested as-of date; use deep historical research")
                    documents.append(document)
                    found = _candidates(question, document)
                    if found:
                        candidates.append(found[0])
                    attempts.append({"stage": "fetch", "url": row["url"], "status": "read", "matched": len(found),
                                     "characters": len(document["text"]), "fetchedAt": document.get("fetchedAt")})
                except Exception as exc:
                    attempts.append({"stage": "fetch", "url": row["url"], "status": "failed", "reason": str(exc)[:240]})
            groups = {}
            for candidate in candidates:
                groups.setdefault(candidate["match"], []).append(candidate)
            agreeing = [group for group in groups.values() if len({r["publisher"] for r in group}) >= 2 and len({r["textSha256"] for r in group}) >= 2]
            if len(groups) > 1:
                # Different sentence wordings alone are not a proven factual
                # contradiction. Preserve them as disagreement, never pick one.
                status, reason = "disagreement", "Sources returned different explicit facts; compare their dated passages"
                chosen = sorted(candidates, key=lambda r: -r["score"])[:4]
            elif agreeing:
                status, reason, chosen, agreement = "found", "Two distinct publishers state the same extracted fact", agreeing[0][:2], True
                break
            elif candidates:
                status, reason, chosen = "found", "One explicit source fact; independent agreement not established", candidates[:1]
        if pending and time.monotonic() >= deadline:
            reason += "; lookup budget exhausted"
        if unknowable:
            reason = "Question asks for unpublished, private or future information; no public fact established"
    except Exception as exc:
        attempts.append({"stage": "search", "query": question, "status": "failed", "reason": (type(exc).__name__ + ": " + str(exc))[:300]})
    finally:
        cancelled.set()
        for future, row in pending.items():
            future.cancel()
            attempts.append({"stage": "fetch", "url": row["url"], "status": "not_awaited", "reason": "agreement or time budget"})
        # Do not wait for slower in-flight HTTP requests after agreement.
        pool.shutdown(wait=False, cancel_futures=True)
    evidence = [{k: v for k, v in r.items() if k not in {"match", "score", "coverage"}} for r in chosen]
    first = evidence[0] if status == "found" and evidence else {}
    result = {"schema": "neyvia.web-answer.v1", "question": question, "status": status,
              "fact": first.get("fact", "not found" if status == "not_found" else "sources disagree"),
              "passage": first.get("passage"), "link": first.get("link"), "pageDate": first.get("pageDate"),
              "fetchedAt": first.get("fetchedAt"), "readAt": instant(), "evidence": evidence, "agreement": agreement,
              "agreementBasis": "same explicit extraction; different publisher domain and full-page text hash; not a semantic proof",
              "reason": reason, "tried": list(attempts), "elapsedSeconds": round(time.monotonic() - started, 4),
              "cost": {"modelUsd": 0, "modelCalls": 0, "totalUsd": None, "basis": "No model or paid search required; network/CPU and any configured provider price unmetered"}}
    result["cl"] = render(result)
    result["resultStamp"] = stamp("web.answer", payload=first or result, read_at=result["readAt"])
    return result


def render(result):
    lines = ["M web.answer status=" + result["status"] + " fact=" + json.dumps(result["fact"], ensure_ascii=False)]
    for evidence in result["evidence"]:
        lines.append("M passage " + json.dumps({k: evidence.get(k) for k in ("fact", "passage", "link", "pageDate", "fetchedAt")}, ensure_ascii=False, separators=(",", ":")))
    if result["status"] != "found":
        lines.append("M lookup " + json.dumps({"reason": result["reason"], "tried": result["tried"]}, ensure_ascii=False, separators=(",", ":")))
    return "\n".join(lines) + "\n"


def main(argv=None):
    import argparse
    import tempfile
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    parser.add_argument("--url", action="append")
    parser.add_argument("--saved-pages", type=Path)
    parser.add_argument("--timeout", type=float, default=20)
    args = parser.parse_args(argv)
    pages = json.loads(args.saved_pages.read_text()) if args.saved_pages else None
    from .native_tools import NativeToolRegistry
    with tempfile.TemporaryDirectory(prefix="neyvia-answer-") as root:
        registry = NativeToolRegistry(Path(root))
        print(json.dumps(answer(args.question, registry=registry, urls=args.url, saved_pages=pages, timeout_seconds=args.timeout), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

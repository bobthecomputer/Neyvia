"""Plural public search: several free engines at once, merged, graded and checked against the opposite claim.

A web search asks every free engine this PC can reach in parallel (operator SearXNG or Brave key when set, the
paced no-key DuckDuckGo HTML endpoint, the installed DDGS engines one by one, and the Wikipedia index), inside one
time box. Results are merged by address and keep which engine found each one, at which rank and in which language.
Every source gets a grade with its reason: primary (the subject's own or official source), reputable (an edited
secondary source), forum (people writing for themselves: forums, Q&A, blogs, social), seo-farm (pages written for
search ranking) or unknown. Yes/no and "is it true" questions also run a counter-search for the opposite claim, so
the caller sees disagreement instead of only agreement. Verticals use free public APIs: OpenAlex and arXiv for
scholarly work, GitHub for code, Wikipedia for encyclopedia articles.

Every attempt is recorded: an engine that fails, is disabled, times out or serves a human-verification page says
so; a verification page is never solved or bypassed. No engine needs a paid key.
"""
import html
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ElementTree
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

AGENT = "NeyviaAgent/1.0 (Automation; Public Research)"
VERTICALS = ("web", "scholarly", "code", "encyclopedia")
GRADES = ("primary", "reputable", "forum", "seo-farm", "unknown")
GRADE_WEIGHT = {"primary": 1.35, "reputable": 1.2, "unknown": 1.0, "forum": 0.85, "seo-farm": 0.45}
_DDG_LOCK = threading.Lock()
_DDG_LAST = [0.0]
_DDG_BLOCKED_UNTIL = [0.0]
_CHALLENGE = re.compile(r"anomaly-modal|bots use DuckDuckGo too|challenge-form|Unfortunately, bots", re.I)
_ENGINE_LOCK = threading.Lock()
_ENGINE_CLASSES = {}


class EngineDisabled(Exception):
    """The installed engine is switched off by its maintainers; it is reported, never called."""

# Installed DDGS text engines worth asking, by their own name. ddgs "duckduckgo" is Bing underneath and the paced
# HTML endpoint already covers DuckDuckGo, so it is left out to avoid counting one index twice.
DDGS_ENGINES = ("yandex", "yahoo", "startpage", "brave", "mojeek", "google", "bing")
# Engines that answer reliably from a home connection go first and also serve extra languages and counter-searches.
STEADY = ("ddgs-yandex", "ddgs-startpage", "ddgs-yahoo")
LANG_REGION = {"en": "us-en", "fr": "fr-fr", "de": "de-de", "es": "es-es", "it": "it-it", "pt": "br-pt",
               "nl": "nl-nl", "pl": "pl-pl", "ru": "ru-ru", "ja": "jp-jp", "zh": "cn-zh", "ko": "kr-kr",
               "sv": "se-sv", "tr": "tr-tr", "uk": "ua-uk"}
_STOPWORDS = {
    "fr": {"le", "la", "les", "des", "est", "une", "quelle", "quel", "pourquoi", "comment", "avec", "pour", "dans", "sortie", "du", "et", "de"},
    "de": {"der", "die", "das", "und", "ist", "nicht", "wie", "warum", "welche", "mit", "für", "ein", "eine", "wann"},
    "es": {"el", "los", "las", "una", "es", "por", "qué", "cómo", "cuándo", "con", "para", "del", "fecha"},
    "it": {"il", "gli", "una", "è", "perché", "come", "quando", "con", "per", "della", "che", "data"},
    "pt": {"o", "os", "uma", "é", "não", "porque", "como", "quando", "com", "para", "da", "do", "data"},
    "nl": {"de", "het", "een", "is", "niet", "waarom", "hoe", "wanneer", "met", "voor", "van"},
}


# ---------------------------------------------------------------- source grades

_PRIMARY_HOSTS = {"doi.org", "arxiv.org", "ietf.org", "rfc-editor.org", "w3.org", "iso.org", "europa.eu", "who.int",
                  "un.org", "oecd.org", "worldbank.org", "imf.org", "pypi.org", "npmjs.com", "crates.io", "python.org",
                  "docs.python.org", "nodejs.org", "kernel.org", "sec.gov", "legislation.gov.uk", "data.gov",
                  "openalex.org", "api.github.com", "unicode.org", "ecma-international.org", "whatwg.org"}
# The makers' own documentation. A "docs." or "learn." in front of any other name says nothing about whose it is.
_OFFICIAL_DOCS = {"learn.microsoft.com", "docs.microsoft.com", "developer.microsoft.com", "developer.apple.com", "developer.android.com",
                  "developers.google.com", "cloud.google.com", "ai.google.dev", "docs.aws.amazon.com", "docs.oracle.com",
                  "docs.github.com", "docs.gitlab.com", "docs.docker.com", "kubernetes.io", "docs.rs", "doc.rust-lang.org", "go.dev",
                  "docs.unity3d.com", "docs.unity.com", "dev.epicgames.com", "docs.godotengine.org", "docs.blender.org",
                  "docs.nvidia.com", "developer.nvidia.com", "docs.anthropic.com", "docs.claude.com", "platform.openai.com",
                  "developers.openai.com", "docs.stripe.com", "docs.djangoproject.com", "docs.scipy.org", "docs.pytest.org",
                  "docs.redhat.com", "docs.mongodb.com", "docs.expo.dev", "developer.wordpress.org", "developer.chrome.com",
                  "developers.cloudflare.com", "developer.hashicorp.com", "api.stackexchange.com", "docs.npmjs.com"}
# Anyone can put a page here, under the address of a well-known company.
_ANYONE_HOSTS = {"docs.google.com", "sites.google.com", "drive.google.com", "forms.gle", "storage.googleapis.com",
                 "storage.cloud.google.com", "web.app",
                 "firebaseapp.com", "amazonaws.com", "cloudfront.net", "forms.office.com", "sharepoint.com", "azurewebsites.net",
                 "windows.net", "github.io", "gitlab.io", "gitbook.io", "readthedocs.io", "netlify.app", "vercel.app", "pages.dev",
                 "workers.dev", "herokuapp.com", "onrender.com", "notion.site", "notion.so", "webflow.io", "wixsite.com", "weebly.com",
                 "myshopify.com", "carrd.co", "gist.github.com", "raw.githubusercontent.com"}
_REPUTABLE_HOSTS = {"wikipedia.org", "britannica.com", "reuters.com", "apnews.com", "bbc.co.uk", "bbc.com",
                    "nytimes.com", "theguardian.com", "washingtonpost.com", "ft.com", "economist.com", "bloomberg.com",
                    "nature.com", "science.org", "sciencedirect.com", "springer.com", "link.springer.com", "wiley.com",
                    "pubmed.ncbi.nlm.nih.gov", "jstor.org", "semanticscholar.org", "acm.org", "ieee.org",
                    "lemonde.fr", "lefigaro.fr", "liberation.fr", "spiegel.de", "zeit.de", "faz.net", "elpais.com",
                    "corriere.it", "nhk.or.jp", "arstechnica.com", "theverge.com", "wired.com", "techcrunch.com",
                    "theregister.com", "lwn.net", "developer.mozilla.org", "mozilla.org", "npr.org", "pbs.org",
                    "cnn.com", "nbcnews.com", "cbsnews.com", "aljazeera.com", "dw.com", "france24.com", "afp.com",
                    "scientificamerican.com", "newscientist.com", "smithsonianmag.com", "nationalgeographic.com",
                    "snopes.com", "factcheck.org", "politifact.com", "fullfact.org", "statista.com", "pewresearch.org",
                    "imdb.com", "larousse.fr", "merriam-webster.com", "oed.com", "cambridge.org", "oup.com",
                    "mayoclinic.org", "clevelandclinic.org", "hopkinsmedicine.org", "nhs.uk", "cdc.gov", "investopedia.com", "anandtech.com", "tomshardware.com"}
_FORUM_HOSTS = {"reddit.com", "stackoverflow.com", "stackexchange.com", "superuser.com", "serverfault.com",
                "askubuntu.com", "quora.com", "news.ycombinator.com", "x.com", "twitter.com", "facebook.com",
                "instagram.com", "tiktok.com", "youtube.com", "medium.com", "substack.com", "dev.to", "hashnode.dev",
                "blogspot.com", "wordpress.com", "tumblr.com", "discord.com", "lemmy.world", "mastodon.social",
                "linkedin.com", "pinterest.com", "steamcommunity.com", "answers.microsoft.com", "gamefaqs.gamespot.com",
                "fandom.com", "jeuxvideo.com", "gutefrage.net", "zhihu.com", "yahoo.co.jp", "4chan.org", "telegram.me"}
_SEO_HOSTS = {"answers.com", "ehow.com", "softonic.com", "uptodown.com", "filehippo.com", "techjunkie.com",
              "thetechhacker.com", "makeuseof.com", "alphr.com", "lifewire.com", "howtogeek.com", "date-pratique.fr",
              "comment-economiser.fr", "commentcamarche.net", "ccm.net", "webcazine.com", "thecoderworld.com",
              "geeksforgeeks.org", "javatpoint.com", "tutorialspoint.com", "w3schools.com", "wikihow.com",
              "reference.com", "ask.com", "thoughtco.com",
              "bestreviews.com", "top10.com", "consumersearch.com", "whatisthebest.org", "brainly.com",
              "coursehero.com", "chegg.com", "studocu.com", "scribd.com", "slideshare.net"}
_SEO_TLDS = {"xyz", "top", "click", "buzz", "site", "online", "live", "icu", "monster", "rest", "cfd", "sbs", "info", "biz"}
_SEO_WORDS = re.compile(r"(best|top-?\d+|review|reviews|compare|versus|cheap|coupon|deal|deals|hacks?|tips|tricks|"
                        r"guide|guides|howto|how-to|whatis|what-is|facts|answers|ranker|rankings?|bestof|insider|"
                        r"trending|viral|world|hub|zone|geek|tech[a-z]*info|wiki[a-z]+)", re.I)
_SEO_TITLE = re.compile(r"(\btop \d+\b|\bbest\b.*\b(20\d\d)\b|\bultimate guide\b|\beverything you need to know\b|"
                        r"\b\d+ (ways|tips|tricks|reasons)\b|\bexplained in simple\b|\bin 20\d\d\b.*\?)", re.I)
_QUERY_NOISE = {"what", "when", "where", "which", "who", "whom", "why", "how", "does", "did", "the", "and", "for",
                "with", "release", "date", "version", "official", "true", "that", "this", "from", "into", "about",
                "latest", "news", "best", "price", "review", "download", "free", "online", "guide", "is", "are",
                "was", "were", "can", "will", "has", "have", "not"}


def _host(url):
    # Read as a browser reads it, where a backslash is a slash: https://evil.com\\@irs.gov is a page of evil.com.
    return (urlsplit(str(url).replace("\\", "/")).hostname or "").lower().removeprefix("www.")


def publisher(url):
    host = _host(url)
    parts = host.split(".")
    size = 3 if len(parts) > 2 and ".".join(parts[-2:]) in {
        "co.uk", "org.uk", "ac.uk", "gov.uk", "com.au", "co.nz", "co.jp", "or.jp", "com.br", "co.in", "gouv.fr"} else 2
    return ".".join(parts[-size:])


def _matches(host, names):
    return any(host == name or host.endswith("." + name) for name in names)


def grade_source(url, title="", snippet="", query=""):
    """One grade with a plain reason. Heuristic and transparent: the reason names the rule that decided it."""
    host = _host(url)
    if not host:
        return "unknown", "no readable address"
    label = publisher(url).split(".")[0]
    tld = host.rsplit(".", 1)[-1]
    path = urlsplit(url).path.lower()
    # Endings that anyone can register a name under, also a name like "gov" or "edu".
    sold = tld in {"ac", "cc", "eu", "io", "nu", "pw", "su", "tk"}
    if re.search(r"(^|\.)((gov|mil|gouv|gob|govt)(\.[a-z]{2})?|go\.(jp|kr|th|id|ke|tz|ug|cr))$", host) and not sold or tld == "int":
        return "primary", "government or intergovernmental site"
    if re.search(r"(^|\.)(edu(\.[a-z]{2})?|ac\.[a-z]{2})$", host) and not sold:
        return "primary", "university or academic institution"
    if _matches(host, _ANYONE_HOSTS):
        return "unknown", "anyone can publish at this address; the company in the name may not have written it"
    if _matches(host, {"arxiv.org", "doi.org", "openalex.org"}):
        return "primary", "the paper itself (preprint or publisher record)"
    if _matches(host, _PRIMARY_HOSTS):
        return "primary", "standards body, registry or official documentation"
    if _matches(host, _OFFICIAL_DOCS):
        return "primary", "the maker's own documentation"
    if _matches(host, {"github.com"}) and path.count("/") >= 2 and not path.startswith(("/topics", "/search")):
        return "primary", "the project's own code repository"
    if _matches(host, _FORUM_HOSTS) or re.match(r"(forum|forums|community|discourse|discuss|answers|board|boards)\.", host) \
            or "/forum" in path or "/r/" in path or "/discussions/" in path or "/questions/" in path:
        return "forum", "forum, Q&A, blog or social post: people writing for themselves"
    if _matches(host, _REPUTABLE_HOSTS):
        return "reputable", "edited encyclopedia, newsroom, publisher or reference work"
    if _matches(host, _SEO_HOSTS):
        return "seo-farm", "known content site written for search traffic"
    tokens = [token for token in re.findall(r"[a-z0-9]{4,}", query.lower()) if token not in _QUERY_NOISE]
    official = ("", "engine", "project", "foundation", "lang", "org", "js", "py", "dev", "io", "inc", "corp")
    for token in tokens:
        if label in {token + end for end in official}:
            if tld in _SEO_TLDS - {"info"}:
                return "unknown", f"named after the subject ({label}), but .{tld} is an ending anyone takes; read it before trusting it"
            return "primary", f"site named after the subject ({label}); the name alone does not prove who runs it"
    if tld in _SEO_TLDS:
        return "seo-farm", f"throwaway top-level domain .{tld}"
    if label.count("-") >= 2:
        return "seo-farm", "keyword-stuffed domain name"
    if _SEO_WORDS.search(label) and len(label) > 8:
        return "seo-farm", "domain built from search keywords"
    if _SEO_TITLE.search(title or ""):
        return "seo-farm", "listicle or keyword-bait title"
    return "unknown", "no rule matched; read it before trusting it"


# ---------------------------------------------------------------- engines

def _load_engines():
    """Import the installed DDGS engines once, on one thread: parallel first imports deadlock on module locks."""
    with _ENGINE_LOCK:
        if _ENGINE_CLASSES:
            return _ENGINE_CLASSES
        try:
            import importlib
            from ddgs.base import BaseSearchEngine
        except Exception as exc:
            _ENGINE_CLASSES["__error__"] = f"DDGS is not installed: {type(exc).__name__}"
            return _ENGINE_CLASSES
        for name in DDGS_ENGINES:
            try:
                module = importlib.import_module("ddgs.engines." + name)
                found = [value for value in vars(module).values() if isinstance(value, type)
                         and issubclass(value, BaseSearchEngine) and getattr(value, "name", None) == name]
                _ENGINE_CLASSES[name] = found[0] if found else None
            except Exception:
                _ENGINE_CLASSES[name] = None
        return _ENGINE_CLASSES


def _engine_results(backend, query, limit, region="us-en", timeout=8):
    # Call the installed engine class directly: DDGS.text silently falls back to auto for a disabled backend and
    # its cache omits backend identity, so attribution must never depend on the requested backend string.
    from .local_network_policy import check_internet
    check_internet()
    engine_class = _load_engines().get(backend)
    if engine_class is None:
        raise RuntimeError(_ENGINE_CLASSES.get("__error__") or f"DDGS engine {backend} is not installed")
    if getattr(engine_class, "disabled", False):
        raise EngineDisabled("Installed DDGS engine is disabled by its maintainers; not called")
    rows = engine_class(timeout=max(1, int(timeout))).search(query, region=region) or []
    return [{"title": row.title, "url": row.href, "snippet": row.body}
            for row in rows if str(getattr(row, "href", "") or "").startswith(("http://", "https://"))][:limit]


def _ddg_interval():
    try:
        return max(0.0, float(os.environ.get("NEYVIA_DDG_MIN_INTERVAL_MS", "2500")) / 1000)
    except ValueError:
        return 2.5


def _duckduckgo(query, limit, request, parser_type, region="wt-wt"):
    """One paced POST to the no-key HTML endpoint, honest agent identity.

    Requests from this process are spaced so a research burst stays within the
    endpoint's tolerance. A served verification page pauses the transport for
    this process; it is reported, never answered.
    """
    with _DDG_LOCK:
        now = time.monotonic()
        if now < _DDG_BLOCKED_UNTIL[0]:
            raise PermissionError("DuckDuckGo verification page served recently; transport paused, not bypassed")
        wait_s = _DDG_LAST[0] + _ddg_interval() - now
        if wait_s > 0:
            time.sleep(wait_s)
        try:
            data, _ = request("https://html.duckduckgo.com/html/", headers={
                "User-Agent": AGENT, "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "text/html"}, body=urlencode({"q": query, "kl": region}).encode())
        finally:
            _DDG_LAST[0] = time.monotonic()
        page = data.decode("utf-8", errors="replace")
        if _CHALLENGE.search(page):
            _DDG_BLOCKED_UNTIL[0] = time.monotonic() + 60
            raise PermissionError("DuckDuckGo served a human-verification page; not solved or bypassed")
    parser = parser_type()
    parser.feed(page)
    rows, seen = [], set()
    for row in parser.results:
        url = row.get("url", "")
        try:
            host = urlsplit(url).netloc.lower()
        except ValueError:
            continue
        # Sponsored results redirect through DuckDuckGo's ad click endpoint.
        if not url.startswith(("http://", "https://")) or host.endswith("duckduckgo.com") or url in seen:
            continue
        seen.add(url)
        rows.append({"title": row.get("title", ""), "url": url, "snippet": row.get("snippet", "")})
    return rows[:limit]


def _wikipedia(query, limit, request, language="en"):
    data, _ = request(f"https://{language}.wikipedia.org/w/api.php?" + urlencode(
        {"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": limit}),
        headers={"User-Agent": AGENT})
    rows = json.loads(data.decode("utf-8"))["query"]["search"]
    return [{"title": row["title"], "url": f"https://{language}.wikipedia.org/wiki/" + quote(row["title"].replace(" ", "_")),
             "snippet": html.unescape(re.sub("<[^>]+>", "", row["snippet"]))} for row in rows]


def _openalex(query, limit, request):
    data, _ = request("https://api.openalex.org/works?" + urlencode(
        {"search": query, "per-page": limit, "select": "id,doi,title,publication_year,abstract_inverted_index,primary_location"}),
        headers={"User-Agent": AGENT, "Accept": "application/json"})
    rows = []
    for work in json.loads(data.decode("utf-8")).get("results", []):
        index = work.get("abstract_inverted_index") or {}
        words = sorted((position, word) for word, positions in index.items() for position in positions)
        landing = ((work.get("primary_location") or {}).get("landing_page_url") or work.get("doi") or work.get("id") or "")
        if landing:
            rows.append({"title": str(work.get("title") or ""), "url": landing,
                         "snippet": " ".join(word for _, word in words)[:400],
                         "year": work.get("publication_year"), "doi": work.get("doi")})
    return rows[:limit]


def _arxiv(query, limit, request):
    data, _ = request("https://export.arxiv.org/api/query?" + urlencode(
        {"search_query": "all:" + query, "max_results": limit}), headers={"User-Agent": AGENT})
    atom = "{http://www.w3.org/2005/Atom}"
    rows = []
    for entry in ElementTree.fromstring(data).findall(atom + "entry"):
        url = (entry.findtext(atom + "id") or "").strip()
        if url:
            rows.append({"title": " ".join((entry.findtext(atom + "title") or "").split()), "url": url,
                         "snippet": " ".join((entry.findtext(atom + "summary") or "").split())[:400]})
    return rows[:limit]


def _github(query, limit, request):
    data, _ = request("https://api.github.com/search/repositories?" + urlencode({"q": query, "per_page": limit}),
                      headers={"User-Agent": AGENT, "Accept": "application/vnd.github+json"})
    return [{"title": row.get("full_name", ""), "url": row.get("html_url", ""), "snippet": str(row.get("description") or "")}
            for row in json.loads(data.decode("utf-8")).get("items", []) if row.get("html_url")][:limit]


def _searxng(base, query, limit, request, language):
    data, _ = request(f"{base}/search?{urlencode({'q': query, 'format': 'json', 'language': language})}",
                      headers={"Accept": "application/json"})
    payload = json.loads(data.decode("utf-8", errors="replace"))
    return [{"title": item.get("title", ""), "url": item.get("url", ""), "snippet": item.get("content", "")}
            for item in list(payload.get("results") or [])[:limit]]


def _brave_api(key, query, limit, request, language):
    data, _ = request(f"https://api.search.brave.com/res/v1/web/search?{urlencode({'q': query, 'count': limit, 'search_lang': language})}",
                      headers={"Accept": "application/json", "X-Subscription-Token": key})
    payload = json.loads(data.decode("utf-8", errors="replace"))
    return [{"title": item.get("title", ""), "url": item.get("url", ""), "snippet": item.get("description", "")}
            for item in list(payload.get("web", {}).get("results") or [])[:limit]]


# ---------------------------------------------------------------- languages and counter-search

def detect_language(query):
    words = set(re.findall(r"[^\W\d_]+", query.lower()))
    if re.search(r"[぀-ヿ]", query):
        return "ja"
    if re.search(r"[一-鿿]", query):
        return "zh"
    if re.search(r"[가-힯]", query):
        return "ko"
    if re.search(r"[Ѐ-ӿ]", query):
        return "ru"
    scores = {lang: len(words & stop) for lang, stop in _STOPWORDS.items()}
    best = max(scores, key=scores.get)
    english = len(words & {"the", "is", "are", "of", "and", "what", "when", "how", "why", "does", "did", "was", "a", "to", "in"})
    return best if scores[best] >= 2 and scores[best] > english else "en"


_YESNO = re.compile(r"^\s*(is|are|was|were|does|do|did|can|could|has|have|had|will|would|should|est-ce que|is it true|"
                    r"ist|sind|hat|est|sont|es|son)\b", re.I)
_CLAIMISH = re.compile(r"\b(is it true|true that|really|myth|hoax|fact check|proof that|cause[sd]?|cures?|safe|dangerous|"
                       r"linked to|more than|less than|faster than|better than|bigger than)\b", re.I)
_CONTRA = re.compile(r"\b(not true|false|myth|debunk\w*|hoax|no evidence|isn't|is not|aren't|are not|wasn't|was not|"
                     r"didn't|did not|doesn't|does not|never|incorrect|misconception|misleading|disproven|refut\w*|"
                     r"faux|pas vrai|idée reçue|falsch|kein beweis|mito|falso)\b", re.I)


def is_factual_question(query):
    return bool(_YESNO.search(query) or _CLAIMISH.search(query))


def counter_query(query):
    """The opposite claim, in search words. 'Is coffee bad for you?' -> 'coffee is not bad for you myth evidence'."""
    text = re.sub(r"\?+\s*$", "", query.strip())
    text = re.sub(r"^\s*(is it true that|is it true|est-ce que)\s+", "", text, flags=re.I)
    match = re.match(r"^\s*(is|are|was|were|does|do|did|can|could|has|have|had|will|would|should)\s+(.+)$", text, re.I)
    if match:
        verb, rest = match.group(1).lower(), match.group(2)
        words = rest.split()
        subject_size = 1 if len(words) < 3 else 2 if words[0].lower() in {"the", "a", "an"} else 1
        subject, predicate = " ".join(words[:subject_size]), " ".join(words[subject_size:])
        negation = {"does": "does not", "do": "do not", "did": "did not", "can": "cannot", "will": "will not"}.get(verb, verb + " not")
        return f"{subject} {negation} {predicate}"
    return f"{text} is false"


def counter_phrasings(counter):
    """Two ways to look for the opposite: the negated statement itself, and the same words with myth/debunked."""
    core = re.sub(r"\b(is|are|was|were|does|do|did|will|has|have) not\b|\bcannot\b|\bis false\b", "", counter).strip()
    return list(dict.fromkeys([counter, re.sub(r"\s+", " ", core) + " myth debunked"]))


def _relevant(row, query):
    tokens = {token for token in re.findall(r"[^\W\d_]{4,}", query.lower()) if token not in _QUERY_NOISE}
    text = ((row.get("title") or "") + " " + (row.get("snippet") or "") + " " + (row.get("url") or "")).lower()
    return not tokens or any(token in text for token in tokens)


# ---------------------------------------------------------------- merging

_TRACKING = re.compile(r"^(utm_|fbclid|gclid|msclkid|ref$|ref_src|igshid|mc_|yclid|_hs)", re.I)


def canonical(url):
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    query = urlencode([(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.match(key)])
    path = re.sub(r"/(index\.html?)?$", "", parts.path) or ""
    return host + path + ("?" + query if query else "")


def merge(batches, query, limit, k=8, per_publisher_cap=3):
    """Reciprocal-rank fusion across engines, kept attributable, weighted by grade, at most 3 rows per publisher."""
    merged = {}
    for batch in batches:
        for rank, row in enumerate(batch["rows"], start=1):
            try:
                key, host = canonical(row["url"]), publisher(row["url"])
            except ValueError:  # an address no browser could open either, such as http://[broken
                continue
            if not key:
                continue
            item = merged.get(key)
            if item is None:
                grade, reason = grade_source(row["url"], row.get("title", ""), row.get("snippet", ""), query)
                item = merged[key] = {**{name: value for name, value in row.items() if name not in {"provider"}},
                                      "publisher": host, "grade": grade, "gradeReason": reason,
                                      "foundBy": [], "fusion": 0.0}
            elif len(row.get("snippet") or "") > len(item.get("snippet") or ""):
                item["snippet"] = row["snippet"]
            item["foundBy"].append({"engine": batch["engine"], "rank": rank, "language": batch["language"]})
            item["fusion"] += 1.0 / (k + rank)
    rows = list(merged.values())
    for row in rows:
        # One engine asked in two languages (ddgs-yahoo, ddgs-yahoo@en) is still one engine agreeing.
        row["engineCount"] = len({re.split(r"[@#]", hit["engine"])[0] for hit in row["foundBy"]})
        row["score"] = round(row.pop("fusion") * GRADE_WEIGHT[row["grade"]], 5)
    rows.sort(key=lambda row: (-row["score"], -row["engineCount"]))
    picked, per_publisher = [], {}
    for row in rows:
        count = per_publisher.get(row["publisher"], 0)
        if per_publisher_cap and count >= per_publisher_cap:
            continue
        per_publisher[row["publisher"]] = count + 1
        picked.append(row)
    return picked[:limit], len(rows)


# ---------------------------------------------------------------- search

def _plan(vertical, query, limit, request, parser_type, languages, translations, wanted, timeout):
    """Jobs as (engine, language, query, function). Each job is one attributable engine call."""
    jobs = []

    def add(engine, language, text, function):
        if wanted and engine not in wanted:
            return
        jobs.append((engine, language, text, function))

    if vertical == "scholarly":
        add("openalex", "en", query, lambda: _openalex(query, limit, request))
        add("arxiv", "en", query, lambda: _arxiv(query, limit, request))
        return jobs, []
    if vertical == "code":
        add("github-repositories", "en", query, lambda: _github(query, limit, request))
        return jobs, []
    if vertical == "encyclopedia":
        for index, language in enumerate(languages):
            text = translations.get(language, query)
            add("wikipedia-public-index" if index == 0 else f"wikipedia-{language}", language, text,
                lambda text=text, language=language: _wikipedia(text, limit, request, language))
        return jobs, []
    skipped = []
    searxng = str(os.environ.get("NEYVIA_SEARXNG_URL") or os.environ.get("FLUXIO_SEARXNG_URL") or "").rstrip("/")
    brave_key = str(os.environ.get("BRAVE_SEARCH_API_KEY") or "").strip()
    for index, language in enumerate(languages):
        text = translations.get(language, query)
        region = LANG_REGION.get(language, "us-en")
        suffix = "" if index == 0 else f"@{language}"
        if searxng:
            add("searxng" + suffix, language, text, lambda text=text, language=language: _searxng(searxng, text, limit, request, language))
        if brave_key and index == 0:
            add("brave-api", language, text, lambda text=text, language=language: _brave_api(brave_key, text, limit, request, language))
        if index == 0:
            # The paced endpoint serializes requests in this process, so it runs once, in the first language.
            add("duckduckgo-html", language, text, lambda text=text, region=region: _duckduckgo(
                text, limit, request, parser_type, region if language != "en" else "wt-wt"))
        for name in DDGS_ENGINES:
            engine = "ddgs-" + name
            if index > 0 and engine not in STEADY:
                continue
            engine_class = _load_engines().get(name)
            if engine_class is not None and getattr(engine_class, "disabled", False):
                if not wanted or engine + suffix in wanted:
                    skipped.append({"provider": engine + suffix, "language": language, "status": "disabled", "resultCount": 0,
                                    "elapsedMs": 0, "reason": "Installed DDGS engine is disabled by its maintainers; not called"})
                continue
            add(engine + suffix, language, text, lambda name=name, text=text, region=region: _engine_results(name, text, limit, region, timeout))
        add("wikipedia-public-index" + suffix, language, text, lambda text=text, language=language: _wikipedia(text, min(limit, 5), request, language))
    if not searxng:
        skipped.append({"provider": "searxng", "status": "not_configured", "resultCount": 0, "elapsedMs": 0,
                        "reason": "Optional self-hosted SearXNG (NEYVIA_SEARXNG_URL) is not set"})
    if not brave_key:
        skipped.append({"provider": "brave-api", "status": "not_configured", "resultCount": 0, "elapsedMs": 0,
                        "reason": "Optional paid key BRAVE_SEARCH_API_KEY is not set; no-key transports used"})
    return jobs, skipped


def _timed(function):
    """(seconds, rows, error): a failure comes back with its timing so the receipt says how long it took."""
    began = time.monotonic()
    try:
        rows = function()
    except Exception as exc:
        return time.monotonic() - began, None, exc
    return time.monotonic() - began, rows, None


def search(args, *, request, parser_type):
    from .local_network_policy import LocalOnlyError
    started = time.monotonic()
    query = str(args["query"]).strip()
    if not query:
        raise ValueError("Search needs a nonblank query")
    limit = max(1, min(int(args.get("limit") or 8), 20))
    vertical = str(args.get("vertical") or "web")
    if vertical not in VERTICALS:
        raise ValueError("Choose vertical web, scholarly, code or encyclopedia")
    timeout = float(args.get("timeoutSeconds") or 8)
    if not 1 <= timeout <= 30:
        raise ValueError("timeoutSeconds must be between 1 and 30")
    detected = detect_language(query)
    requested = [str(code).lower()[:2] for code in (args.get("languages") or []) if str(code).strip()]
    translations = {str(key).lower()[:2]: str(value).strip() for key, value in dict(args.get("translations") or {}).items()
                    if str(value).strip()}
    languages = list(dict.fromkeys(requested or ([detected] + (["en"] if detected != "en" else []))))
    languages += [code for code in translations if code not in languages]
    languages = languages[:3]
    wanted = {str(name) for name in (args.get("engines") or [])}
    counter_mode = str(args.get("counterSearch") or "auto").lower()
    if counter_mode not in {"auto", "on", "off"}:
        raise ValueError("counterSearch is auto, on or off")
    explicit_counter = str(args.get("counterQuery") or "").strip()
    run_counter = vertical == "web" and (counter_mode == "on" or bool(explicit_counter)
                                         or (counter_mode == "auto" and is_factual_question(query)))
    jobs, skipped = _plan(vertical, query, limit, request, parser_type, languages, translations, wanted, timeout)
    if not jobs:
        raise ValueError("No engine left to ask: check the engines list")
    counter_text = explicit_counter or (counter_query(query) if run_counter else "")
    counter_jobs = []
    if run_counter:
        region = LANG_REGION.get(languages[0], "us-en")
        for number, phrasing in enumerate(counter_phrasings(counter_text)):
            for engine in STEADY:
                name = engine.removeprefix("ddgs-")
                counter_jobs.append((f"counter:{engine}" + ("" if number == 0 else "#myth"), languages[0], phrasing,
                                     lambda name=name, phrasing=phrasing, region=region: _engine_results(name, phrasing, limit, region, timeout)))
    _load_engines()
    deadline = started + timeout
    attempts, failures = list(skipped), []
    batches, counter_batches = [], []
    pool = ThreadPoolExecutor(max_workers=max(1, len(jobs) + len(counter_jobs)), thread_name_prefix="plural-search")
    futures = {}
    try:
        for job in jobs + counter_jobs:
            futures[pool.submit(_timed, job[3])] = (job, time.monotonic())
        done, pending = wait(futures, timeout=max(0.05, deadline - time.monotonic()))
        for future, (job, submitted) in futures.items():
            engine, language, text = job[0], job[1], job[2]
            entry = {"provider": engine, "language": language, "elapsedMs": round((deadline - submitted) * 1000)}
            if future in pending:
                future.cancel()
                entry.update(status="timed_out", resultCount=0, reason=f"{engine} gave no answer inside the {timeout:g} s time box")
                failures.append(entry["reason"])
                attempts.append(entry)
                continue
            try:
                spent, rows, error = future.result()
                entry["elapsedMs"] = round(spent * 1000)
                if error is not None:
                    raise error.reason if isinstance(getattr(error, "reason", None), LocalOnlyError) else error
            except LocalOnlyError as exc:
                entry.update(status="failed", resultCount=0, reason=str(exc))
            except PermissionError as exc:
                entry.update(status="challenge", resultCount=0, reason=str(exc))
            except EngineDisabled as exc:
                entry.update(status="disabled", resultCount=0, reason=str(exc))
            except Exception as exc:
                entry.update(status="failed", resultCount=0, reason=f"{engine} failed: {type(exc).__name__}: {str(exc)[:160]}")
            else:
                rows = [row for row in rows if str(row.get("url") or "").startswith(("http://", "https://"))]
                entry.update(status="completed" if rows else "empty", resultCount=len(rows))
                if rows:
                    (counter_batches if engine.startswith("counter:") else batches).append(
                        {"engine": engine.removeprefix("counter:"), "language": language, "query": text, "rows": rows})
                else:
                    entry["reason"] = f"{engine} returned no results"
            if entry.get("reason") and entry["status"] != "completed":
                failures.append(entry["reason"])
            attempts.append(entry)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    order = {job[0]: index for index, job in enumerate(jobs + counter_jobs)}
    attempts.sort(key=lambda entry: order.get(entry["provider"], -1))
    if not batches:
        label = {"web": "Public search", "scholarly": "Scholarly search", "code": "Code search",
                 "encyclopedia": "Encyclopedia search"}[vertical]
        raise RuntimeError(f"{label} unavailable: " + "; ".join(dict.fromkeys(failures) or ["no engine answered"]))
    batches.sort(key=lambda batch: order.get(batch["engine"], 0))
    # One archive (arXiv, Wikipedia, GitHub) is the whole point of a vertical, so only the web caps each publisher.
    results, distinct = merge(batches, query, limit, per_publisher_cap=3 if vertical == "web" else 0)
    answered = sorted({batch["engine"] for batch in batches}, key=lambda name: order.get(name, 0))
    asked = [entry["provider"] for entry in attempts if not entry["provider"].startswith("counter:")
             and entry["status"] not in {"not_configured"}]
    grade_counts = {grade: sum(1 for row in results if row["grade"] == grade) for grade in GRADES}
    out = {"query": query, "vertical": vertical, "mode": "plural",
           "provider": "plural:" + "+".join(answered) if len(answered) > 1 else answered[0],
           "results": results, "elapsedMs": round((time.monotonic() - started) * 1000),
           "timeBoxSeconds": timeout, "languages": languages, "detectedLanguage": detected,
           "enginesAsked": len(asked), "enginesAnswered": len(answered), "answeredBy": answered,
           "distinctResults": distinct, "agreedByTwoOrMore": sum(1 for row in results if row["engineCount"] >= 2),
           "grades": grade_counts, "transportAttempts": attempts, "transportFailures": failures}
    if vertical == "encyclopedia":
        out["scope"] = "Encyclopedia only"
    if run_counter:
        main_keys = {canonical(row["url"]) for row in results}
        relevant = [{**batch, "rows": [row for row in batch["rows"] if _relevant(row, query)]} for batch in counter_batches]
        every, _ = merge(relevant, query, 20)
        # Pages the main search already returned add no second view; they are counted, not repeated.
        counter_rows = [row for row in every if canonical(row["url"]) not in main_keys][:min(limit, 6)]
        for row in counter_rows:
            row["contradicts"] = "possible" if _CONTRA.search((row.get("title") or "") + " " + (row.get("snippet") or "")) else "unclear"
        out["counterSearch"] = {
            "query": counter_text, "why": "explicit counterQuery" if explicit_counter else
            ("counterSearch on" if counter_mode == "on" else "the question is a factual or yes/no claim"),
            "answeredBy": sorted({batch["engine"] for batch in counter_batches}),
            "results": counter_rows, "possibleContradictions": sum(1 for row in counter_rows if row["contradicts"] == "possible"),
            "overlapWithMain": sum(1 for row in every if canonical(row["url"]) in main_keys),
            "note": "A counter-result only shows someone wrote the opposite; open it and weigh its grade before deciding."}
    else:
        out["counterSearch"] = {"skipped": "not a factual or yes/no question" if counter_mode == "auto" and vertical == "web"
                                else "counterSearch off" if counter_mode == "off" else f"not used for {vertical} search"}
    return out

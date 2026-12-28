"""Design references: study other people's real work before designing, the way working designers do.

An agent with a design task (a page, an app screen, a game UI, a logo, a 3D look) uses ``neyvia.references.*`` to:

- ``find``: sweep for real references on several shelves at once: designer portfolios and galleries (personal sites,
  Behance, Dribbble, Are.na, ArtStation, award and gallery sites, game UI archives), shipped products, work from other
  fields (signage, film titles, cockpits, heraldry...), and the tasteskill library of studied sites. Every search is
  kept, including the ones that found nothing (a related-work sweep, from science).
- ``capture``: open each pick in the agent's own browser tab when the engine is installed (to read the page and its
  credits) and render it faithfully in Neyvia's headless Chromium (no window) to keep screens, measured type,
  colour, layout and motion, with the credit and source of every reference (a reference wall, from graphic design).
- ``note``: say what each reference does and why it works, aspect by aspect, plus what to avoid (a precedent study,
  from architecture). Generic words ("clean", "modern") do not count as a move.
- ``directions``: turn the wall into two to four distinct, nameable directions. Each one is pitched as "A meets B"
  from two different sources (comparables, from publishing), takes from several credited references and never more
  than half from one (credited sampling, from music production), names one target frame to aim at (a visual target,
  from game studios), gets a look-book page with frames, palette and type from the captures (a look book, from film),
  and one direction is the bold one. The result feeds the existing art-direction flow: target frames become
  ``design.review`` references, the palette and type become the brief.
- ``compare``: put the build next to its target at the same size (A/B against a reference track, from music mixing;
  a paintover sheet, from game studios), with measured differences in palette, type and density, and a copy guard
  that flags a build too close to one reference.

Everything is stored under Neyvia's state (``.agent_control/design_references``), named by ``rf-``/``rb-``/``rd-``/
``rc-`` ids that ``neyvia.references.read`` returns. References are for ideas and are always credited; nothing here
copies a site's code or assets into a project. The method is the ``design-references`` manual.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .ui_command_bus import state_root

HERE = Path(__file__).resolve().parent
LIBRARY = HERE / "third_party" / "taste_skill" / "library" / "sites.json"
ID = re.compile(r"^(rf|rb|rd|rc)-[0-9a-f]{12}$")
MEDIA = ["web-page", "app-screen", "game-ui", "logo", "3d-look", "illustration", "motion", "poster"]
SHELVES = ["portfolios", "products", "fields", "library"]
ASPECTS = ["layout", "type", "colour", "image", "composition", "motion", "material", "interaction", "sound", "story"]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Neyvia-design-references/1"
DESKTOP = (1440, 900)
PHONE = (390, 844)

# Where designers keep their work, per medium. A login-walled gallery stays in the list on purpose: the capture reports
# the wall instead of pretending to have seen the work.
GALLERIES = {
    "web-page": ["siteinspire.com", "godly.website", "awwwards.com", "minimal.gallery", "land-book.com", "typewolf.com", "are.na"],
    "app-screen": ["dribbble.com", "behance.net", "screenlane.com", "refero.design", "mobbin.com", "are.na"],
    "game-ui": ["gameuidatabase.com", "interfaceingame.com", "artstation.com", "behance.net", "hudsandguis.com"],
    "logo": ["logobook.com", "behance.net", "dribbble.com", "fontsinuse.com", "are.na"],
    "3d-look": ["artstation.com", "sketchfab.com", "behance.net", "polycount.com"],
    "illustration": ["behance.net", "dribbble.com", "are.na", "artstation.com", "itsnicethat.com"],
    "motion": ["vimeo.com", "artofthetitle.com", "behance.net", "motionographer.com"],
    "poster": ["typographicposters.com", "fontsinuse.com", "are.na", "behance.net", "itsnicethat.com"],
}
PORTFOLIO_WORDS = {"web-page": "website", "app-screen": "app UI", "game-ui": "game UI", "logo": "logo identity",
                   "3d-look": "3D art style", "illustration": "illustration", "motion": "motion design", "poster": "poster"}
PRODUCT_QUERIES = {
    "web-page": ["{s} website", "{s} site design case study"],
    "app-screen": ["{s} app screens", "{s} app UI case study"],
    "game-ui": ["{s} game UI menu HUD", "{s} game interface design breakdown"],
    "logo": ["{s} brand identity case study", "{s} logo design process"],
    "3d-look": ["{s} game art style breakdown", "{s} 3D art direction"],
    "illustration": ["{s} illustration editorial", "{s} illustrated campaign"],
    "motion": ["{s} motion design reel", "{s} animated identity"],
    "poster": ["{s} poster series", "{s} gig poster"],
}
# Other fields that solved a near problem first. Each is a search a designer would actually make.
FIELDS = {
    "web-page": [("editorial design", "{m} magazine spread layout"), ("wayfinding", "{m} wayfinding signage design"),
                 ("exhibition design", "{m} museum exhibition graphics"), ("book design", "{m} book cover typography")],
    "app-screen": [("timetables and forms", "{m} timetable information design"), ("instrument panels", "{m} instrument panel dial design"),
                   ("field guides", "{m} field guide page layout"), ("wayfinding", "{m} wayfinding signage design")],
    "game-ui": [("film interfaces", "{m} film user interface FUI"), ("car dashboards", "{m} car dashboard instrument cluster design"),
                ("aviation displays", "{m} cockpit display symbology"), ("board games", "{m} board game card component design")],
    "logo": [("heraldry", "{m} heraldry coat of arms"), ("Japanese family crests", "kamon family crest {m}"),
             ("makers' marks", "{m} makers mark stamp letterpress"), ("postage stamps", "{m} postage stamp design")],
    "3d-look": [("film production design", "{m} film production design concept art"), ("architectural models", "{m} architectural model photography"),
                ("stop-motion sets", "{m} stop motion set miniature"), ("product photography", "{m} product photography lighting")],
    "illustration": [("printmaking", "{m} woodcut linocut print"), ("botanical illustration", "{m} botanical illustration plate"),
                     ("comics", "{m} comic page layout"), ("children's books", "{m} picture book illustration")],
    "motion": [("film titles", "{m} film title sequence"), ("choreography", "{m} dance choreography stage"),
               ("kinetic sculpture", "{m} kinetic sculpture"), ("stage lighting", "{m} stage lighting design")],
    "poster": [("Swiss style", "{m} swiss international style poster"), ("Polish poster school", "{m} polish school poster"),
               ("protest graphics", "{m} protest poster print"), ("record sleeves", "{m} record sleeve album cover design")],
}
# Words that describe a feeling, not a move. A take made only of these is not a precedent study.
GENERIC = {"clean", "modern", "minimal", "minimalist", "sleek", "beautiful", "nice", "elegant", "simple", "bold", "stunning",
           "premium", "fresh", "cool", "great", "good", "vibe", "vibes", "aesthetic", "pretty", "slick", "polished", "professional",
           "stylish", "striking", "awesome", "lovely", "amazing", "unique", "creative", "dynamic", "feel", "look", "looks", "style",
           "design", "nice-looking", "very", "really", "overall", "just", "like", "the", "a", "an", "and", "of", "with", "its", "it",
           "is", "to", "in", "on", "for", "that", "this", "has", "uses", "use", "using"}
# Hosts that are aggregators, encyclopedias, social feeds or login walls: they point at work, they are not the work.
SKIP_HOSTS = ("pinterest.", "wikipedia.org", "wikimedia.org", "reddit.com", "quora.com", "facebook.com", "instagram.com", "x.com",
              "twitter.com", "tiktok.com", "linkedin.com", "amazon.", "ebay.", "etsy.com", "medium.com", "codefronts.com")
VIDEO_HOSTS = ("youtube.com", "youtu.be", "vimeo.com")
LISTING = re.compile(r"(?:^/?$|/page/\d+|/category/|/categories/|/search|/tag/|/tags/|/ideas/|/collections/?$|/websites/?$|/explore|/browse)", re.I)
PLACEHOLDER_AUTHOR = re.compile(r"^(author|admin(istrator)?|webmaster|user|unknown|editor|staff|team|wordpress|[^\s]+@[^\s]+)$", re.I)
WALLED = re.compile(r"just a moment|attention required|access denied|verify you are human|sign in to|log in to|please enable javascript|captcha", re.I)
HABITS = [
    {"id": "related-work-sweep", "field": "science", "name": "Related-work sweep",
     "rule": "Search several shelves (portfolios, shipped products, other fields, the studied library) and keep the searches that found nothing."},
    {"id": "reference-wall", "field": "graphic design", "name": "Reference wall (mood board)",
     "rule": "At least 4 captured references from at least 3 sources before choosing; 6 from 4 is the target."},
    {"id": "precedent-study", "field": "architecture", "name": "Precedent study",
     "rule": "Every reference a direction uses has a note: what it does, aspect by aspect, in concrete words, and what to avoid."},
    {"id": "comparables", "field": "publishing", "name": "Comparables (\"A meets B\")",
     "rule": "Each direction is pitched as two references from different sources meeting."},
    {"id": "credited-sampling", "field": "music production", "name": "Credited sampling",
     "rule": "Every take names its source; no direction takes more than half of its moves from one reference; a build too close to one reference is flagged."},
    {"id": "look-book", "field": "film", "name": "Look book",
     "rule": "Each direction gets a page of frames, palette and type taken from the captures."},
    {"id": "visual-target", "field": "game studios", "name": "Visual target and paintover",
     "rule": "Each direction names one target frame before building; the build is laid next to it and the differences are measured."},
    {"id": "reference-track", "field": "music mixing", "name": "A/B against a reference track",
     "rule": "Build and target are compared at the same width and height, side by side, never from memory."},
]


# ---------------------------------------------------------------- storage

def _store(root) -> Path:
    path = state_root(Path(root)) / ".agent_control" / "design_references"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _new_id(kind: str) -> str:
    return f"{kind}-{uuid.uuid4().hex[:12]}"


def _save(root, record: dict) -> Path:
    path = _store(root) / f"{record['id']}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


def read(root, identity, kind: str = "") -> dict:
    if not isinstance(identity, str) or not ID.fullmatch(identity):
        raise ValueError("id must be rf-, rb-, rd- or rc- followed by 12 hex characters")
    if kind and not identity.startswith(kind + "-"):
        raise ValueError(f"{identity} is not a {dict(rf='find', rb='board', rd='directions', rc='comparison')[kind]} id ({kind}-...)")
    path = _store(root) / f"{identity}.json"
    if not path.is_file():
        raise ValueError("No saved references record " + identity)
    return json.loads(path.read_text(encoding="utf-8"))


def _host(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _source(url: str) -> str:
    """The source a reference belongs to: a designer's own subdomain on a gallery counts as its own source."""
    host = _host(url)
    parts = host.split(".")
    if len(parts) > 2 and ".".join(parts[-2:]) in {"artstation.com", "behance.net", "dribbble.com", "github.io", "cargo.site",
                                                     "format.com", "myportfolio.com", "squarespace.com", "webflow.io", "framer.website"}:
        return host
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _words(text) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", str(text or "").lower()) if w]


# ---------------------------------------------------------------- find: the related-work sweep

def _query_words(subject: str, mood: str) -> tuple[str, str]:
    s = " ".join(str(subject or "").split()[:6])
    m = " ".join(str(mood or "").split()[:4]) or s
    return s, m


def plan_queries(medium: str, subject: str, mood: str = "", fields=None, shelves=None) -> list[dict]:
    """The searches a designer would make for this task, per shelf. Pure; no network."""
    if medium not in MEDIA:
        raise ValueError("medium must be one of " + ", ".join(MEDIA))
    shelves = list(shelves or SHELVES)
    s, m = _query_words(subject, mood)
    plan = []
    if "portfolios" in shelves:
        for index, host in enumerate(GALLERIES[medium][:4]):
            # Galleries are tagged by subject and by mood: half the searches use each.
            words = s if index % 2 == 0 else m
            plan.append({"shelf": "portfolios", "query": f"{words} {PORTFOLIO_WORDS[medium]} site:{host}", "gallery": host})
    if "products" in shelves:
        for template in PRODUCT_QUERIES[medium]:
            plan.append({"shelf": "products", "query": template.format(s=s)})
    if "fields" in shelves:
        chosen = []
        for field in fields or []:
            name = " ".join(str(field).split()[:5])
            if name:
                chosen.append((name, f"{m} {name}"))
        if not chosen:
            # The field's own words find its best work; the task's mood words pull in unrelated pages.
            chosen = [(name, " ".join(template.format(m="").split())) for name, template in FIELDS[medium][:3]]
        for name, query in chosen[:4]:
            plan.append({"shelf": "fields", "field": name, "query": query})
    return plan


def library_matches(medium: str, subject: str, mood: str, limit: int = 4) -> list[dict]:
    """Studied sites from the vendored tasteskill library that share words with the task (web media only)."""
    if medium not in {"web-page", "app-screen", "poster", "logo"} or not LIBRARY.is_file():
        return []
    wanted = set(_words(subject)) | set(_words(mood))
    wanted -= GENERIC
    rows = json.loads(LIBRARY.read_text(encoding="utf-8"))
    scored = []
    for row in rows:
        text = " ".join([row.get("idea", ""), " ".join(row.get("mood") or []), row.get("kind", ""), row.get("archetype", ""),
                         row.get("imagery", "") if isinstance(row.get("imagery"), str) else ""])
        overlap = wanted & set(_words(text))
        if overlap:
            scored.append((len(overlap) + (row.get("score") or 0) / 20, sorted(overlap), row))
    scored.sort(key=lambda item: -item[0])
    return [{"shelf": "library", "url": row["url"], "title": row.get("name") or _host(row["url"]),
             "snippet": row.get("idea", "")[:300], "credit": f"listed by {row.get('source')}",
             "matched": overlap, "steal": row.get("steal")} for _, overlap, row in scored[:limit]]


def _web_search(registry, query: str) -> dict:
    out = registry.call("web.search", {"query": query}) if registry is not None else {"ok": False, "error": "no search registry"}
    if not out.get("ok"):
        return {"ok": False, "error": str(out.get("error") or "search failed")[:300], "results": []}
    result = out.get("result") or {}
    return {"ok": True, "results": result.get("results") or [], "engines": result.get("answeredBy") or []}


def find(root, args: dict, *, search=None, registry=None) -> dict:
    """Run the sweep. ``search(query) -> {ok, results, engines}`` is injectable for the offline contracts."""
    medium = args.get("medium")
    subject = str(args.get("subject") or "").strip()
    if not subject:
        raise ValueError("subject is required: a few words about what is being designed (its world, not the medium)")
    mood = str(args.get("mood") or "").strip()
    limit = int(args.get("limit") or 5)
    shelves = args.get("shelves") or SHELVES
    plan = plan_queries(medium, subject, mood, args.get("fields"), shelves)
    if search is None:
        if registry is None:
            from .native_tools import NativeToolRegistry
            registry = NativeToolRegistry(Path(root))
        search = lambda q: _web_search(registry, q)  # noqa: E731
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="refs-find") as pool:
        answers = list(pool.map(lambda row: (row, _safe(search, row["query"])), plan))
    seen, candidates, sweep = set(), [], []
    for row, answer in answers:
        kept = 0
        for hit in answer.get("results") or []:
            url = str(hit.get("url") or "")
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            if row.get("gallery") and row["gallery"] not in _host(url):
                continue  # a site: search that leaked another host is not that gallery
            if hit.get("grade") == "seo-farm" or not _work_page(url, medium):
                continue
            seen.add(url)
            kept += 1
            candidates.append({"shelf": row["shelf"], **({"field": row["field"]} if row.get("field") else {}),
                               "url": url, "title": html.unescape(str(hit.get("title") or _host(url)))[:160],
                               "snippet": html.unescape(str(hit.get("snippet") or ""))[:300], "source": _source(url),
                               "grade": hit.get("grade"), "query": row["query"],
                               "foundBy": sorted({str(f.get("engine", "")).split("@")[0] for f in hit.get("foundBy") or [] if f.get("engine")})})
            if kept >= limit:
                break
        sweep.append({"shelf": row["shelf"], "query": row["query"], **({"field": row["field"]} if row.get("field") else {}),
                      "found": kept, **({} if answer.get("ok") else {"error": answer.get("error")})})
    if "library" in shelves:
        studied = library_matches(medium, subject, mood)
        for row in studied:
            if row["url"] not in seen:
                seen.add(row["url"])
                candidates.append({**row, "source": _source(row["url"])})
        sweep.append({"shelf": "library", "query": "tasteskill studied sites matching: " + " ".join(sorted(set(_words(subject + " " + mood)) - GENERIC)),
                      "found": len(studied)})
    for index, row in enumerate(candidates, 1):
        row["id"] = f"c{index}"
    searched = sorted({row["shelf"] for row in sweep})
    with_results = sorted({row["shelf"] for row in sweep if row["found"]})
    identity = _new_id("rf")
    record = {"id": identity, "kind": "find", "createdAt": time.time(), "task": str(args.get("task") or "")[:600],
              "medium": medium, "subject": subject, "mood": mood, "candidates": candidates, "sweep": sweep,
              "habit": {"id": "related-work-sweep", "shelvesSearched": searched, "shelvesWithResults": with_results,
                        "emptySearches": [row["query"] for row in sweep if not row["found"]],
                        "ok": len(searched) >= 3 and len(with_results) >= 2}}
    _save(root, record)
    return {"findId": identity, "ok": True, "medium": medium, "count": len(candidates), "habit": record["habit"],
            "candidates": [{key: row.get(key) for key in ("id", "shelf", "field", "title", "url", "source", "snippet")} for row in candidates],
            "next": "Open the strongest picks across shelves with neyvia.references.capture(findId, picks=[ids]); "
                    "take at least one from another field. Capture opens each one and keeps its credit."}


def _work_page(url: str, medium: str) -> bool:
    """A page that shows one piece of work or one maker, not a listing, an encyclopedia entry or a feed."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.port not in (None, 80, 443) or any(skip in host for skip in SKIP_HOSTS):
        return False
    if any(video in host for video in VIDEO_HOSTS):
        return medium == "motion"
    gallery = any(host.endswith(g) for g in {g for row in GALLERIES.values() for g in row})
    return not (gallery and LISTING.search(parts.path or "/"))


def _safe(function, *args):
    try:
        return function(*args)
    except Exception as exc:  # noqa: BLE001 - one failed search is recorded, the sweep goes on
        return {"ok": False, "error": str(exc)[:300], "results": []}


# ---------------------------------------------------------------- capture: the reference wall

CREDIT_SCRIPT = r"""(() => {
  const meta = n => (document.querySelector(`meta[name="${n}"],meta[property="${n}"]`) || {}).content || '';
  const text = (document.body && document.body.innerText || '').replace(/\s+/g, ' ');
  const lines = [];
  for (const re of [/(?:designed|made|built|site|website|design|art direction|illustrations?|art) by\s+([^.|·•\n]{2,60})/ig, /©\s*(?:\d{4}\s*)?([^.|·•\n]{2,60})/g]) {
    let m; while ((m = re.exec(text)) && lines.length < 4) lines.push(m[0].trim().slice(0, 90));
  }
  const author = document.querySelector('a[rel~="author"],[itemprop="author"],.author,[class*="author" i]');
  return {title: document.title || '', author: meta('author') || (author && author.textContent.trim().slice(0, 80)) || '',
          site: meta('og:site_name') || meta('application-name') || '', ogTitle: meta('og:title'), description: meta('description').slice(0, 240),
          canonical: (document.querySelector('link[rel="canonical"]') || {}).href || location.href, lines,
          words: text.split(' ').filter(Boolean).length};
})()"""


def _palette(path: Path, count: int = 6) -> list[dict]:
    from PIL import Image
    with Image.open(path) as image:
        small = image.convert("RGB").resize((120, max(1, round(120 * image.height / max(1, image.width)))))
    quant = small.quantize(colors=12, method=Image.Quantize.MEDIANCUT)
    palette = quant.getpalette() or []
    counts = sorted(quant.getcolors() or [], reverse=True)
    total = sum(n for n, _ in counts) or 1
    rows = []
    for n, index in counts:
        r, g, b = palette[index * 3: index * 3 + 3]
        colour = f"#{r:02x}{g:02x}{b:02x}"
        if any(_distance(colour, row["color"]) < 12 for row in rows):
            continue
        rows.append({"color": colour, "share": round(n / total, 3)})
        if len(rows) >= count:
            break
    return rows


def _lab(colour: str) -> tuple[float, float, float]:
    r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lin = [((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in (r, g, b)]
    x = (lin[0] * 0.4124 + lin[1] * 0.3576 + lin[2] * 0.1805) / 0.95047
    y = lin[0] * 0.2126 + lin[1] * 0.7152 + lin[2] * 0.0722
    z = (lin[0] * 0.0193 + lin[1] * 0.1192 + lin[2] * 0.9505) / 1.08883
    f = lambda t: t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116  # noqa: E731
    return 116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))


def _distance(a: str, b: str) -> float:
    la, lb = _lab(a), _lab(b)
    return sum((p - q) ** 2 for p, q in zip(la, lb)) ** 0.5


def _ink(path: Path) -> float:
    """Share of the frame that differs from its own background colour: a rough density measure."""
    from PIL import Image, ImageChops
    with Image.open(path) as image:
        small = image.convert("RGB").resize((160, 100))
    background = max(small.getcolors(160 * 100), key=lambda item: item[0])[1]
    diff = ImageChops.difference(small, Image.new("RGB", small.size, background)).convert("L")
    return round(sum(1 for v in diff.getdata() if v > 28) / (160 * 100), 3)


def _dhash(path: Path, size: int = 16) -> int:
    from PIL import Image
    with Image.open(path) as image:
        grey = image.convert("L").resize((size + 1, size))
    pixels = list(grey.getdata())
    bits = 0
    for row in range(size):
        for col in range(size):
            left, right = pixels[row * (size + 1) + col], pixels[row * (size + 1) + col + 1]
            bits = (bits << 1) | (left > right)
    return bits


def similarity(a: Path, b: Path) -> float:
    """1.0 = the same picture; ordinary different pages land well under 0.8."""
    return round(1 - bin(_dhash(a) ^ _dhash(b)).count("1") / 256, 3)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


_SOURCES: dict = {}


def _probe_sources() -> dict:
    """tasteskill's own measuring functions (probe, frame), loaded once, the same ones design.check uses."""
    if not _SOURCES:
        from .neyvia_design_taste import RULES, _sources, skill_dir
        _SOURCES.update(_sources(str(skill_dir()), RULES.stat().st_mtime))
    return _SOURCES


def _summary(metrics: dict) -> dict:
    kind = metrics.get("type") or {}
    color = metrics.get("color") or {}
    page = metrics.get("page") or {}
    hero = metrics.get("hero") or {}
    body = kind.get("body") or {}
    return {"typefaces": [{"family": row.get("family"), "share": round(row.get("share") or 0, 2)}
                          for row in kind.get("families") or [] if (row.get("share") or 0) >= 0.03][:4],
            "bodySize": body.get("size"), "bodyFont": body.get("font"), "largest": kind.get("max"),
            "hero": {key: hero.get(key) for key in ("text", "lines", "size", "vw", "font", "align")} if hero else None,
            "background": color.get("bodyBg"), "dark": color.get("dark"), "button": color.get("button"),
            "repetition": metrics.get("repetition"),
            "screens": page.get("screens"), "words": page.get("words"), "pictures": page.get("realPictures"),
            "videos": page.get("videoCount"), "uppercaseShare": kind.get("upperShare"), "centredShare": kind.get("centerShare"),
            "radius": (metrics.get("surfaces") or {}).get("boxRadius"), "nav": metrics.get("nav")}


def render_page(url: str, folder: Path, *, phone: bool = False, screens: int = 3, probe: bool = True) -> dict:
    """Faithful pixels and measurements of one page in Neyvia's headless Chromium (temporary profile, no window)."""
    from .chromium_review import chromium_review_page
    from .neyvia_design_taste import MOTION_RECORDER
    folder.mkdir(parents=True, exist_ok=True)
    sources = _probe_sources() if probe else {}
    width, height = DESKTOP
    frames, metrics, motion, credit = [], {}, None, {}
    with chromium_review_page(width=width, height=height) as page:
        page._send("Emulation.setScrollbarsHidden", {"hidden": True})
        page._send("Page.addScriptToEvaluateOnNewDocument", {"source": MOTION_RECORDER})
        status = page.goto(url, timeout=30000)
        if status is not None and status >= 400:
            raise RuntimeError(f"HTTP {status}: the page did not load")
        try:
            page.evaluate("Promise.race([document.fonts.ready.then(() => true), new Promise(r => setTimeout(() => r(false), 4000))])")
        except Exception:  # noqa: BLE001 - fonts that never settle still leave a page to look at
            pass
        page.wait_for_timeout(1600)
        credit = page.evaluate(CREDIT_SCRIPT) or {}
        first = folder / "screen-1.png"
        page.screenshot(path=str(first))
        frames.append(first)
        if probe:
            try:
                metrics = page.evaluate(f"({sources['probe']})()") or {}
            except Exception as exc:  # noqa: BLE001
                metrics = {"error": str(exc)[:200]}
        total = int(((metrics.get("page") or {}).get("height")) or page.evaluate("document.documentElement.scrollHeight") or height)
        for index in range(1, min(screens, max(1, -(-total // height))) ):
            page.evaluate(f"window.scrollTo({{top: {index * height}, behavior: 'instant'}})")
            page._send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": width // 2, "y": height // 2, "deltaX": 0, "deltaY": 2})
            page.wait_for_timeout(700)
            shot = folder / f"screen-{index + 1}.png"
            page.screenshot(path=str(shot))
            frames.append(shot)
            page.evaluate("window.__motionSample && window.__motionSample()")
        try:
            motion = page.evaluate("window.__motion ? window.__motion() : null")
        except Exception:  # noqa: BLE001
            motion = None
    if phone:
        with chromium_review_page(width=PHONE[0], height=PHONE[1]) as page:
            page.goto(url, timeout=30000)
            page.wait_for_timeout(1600)
            shot = folder / "phone-1.png"
            page.screenshot(path=str(shot))
            frames.append(shot)
    return {"status": status, "frames": frames, "metrics": metrics, "motion": motion, "credit": credit}


def _credit(url: str, page: dict, tab: dict, given: str = "") -> dict:
    """Who made it, from the page itself; falls back to the site and says so."""
    tab_text = str(tab.get("text") or "")
    by = re.findall(r"(?:designed|made|built|site|design|art direction|illustrations?|art) by\s+([^.|·•\n]{2,60})", tab_text, re.I)[:2]
    author = (page.get("author") or (by[0].strip() if by else "")).strip()
    if PLACEHOLDER_AUTHOR.match(author) or author.lower() == _host(url).lower():
        author = ""  # a theme default ("Author", "admin") credits nobody
    title = (page.get("ogTitle") or page.get("title") or tab.get("title") or _host(url)).strip()[:140]
    site = (page.get("site") or _host(url)).strip()[:80]
    if not author:
        match = re.match(r"^\s*([^|·•\-–—]{3,50}?)\s*[|·•\-–—]\s*(?:portfolio|design|studio|art|projects?)\b", title, re.I)
        author = match.group(1).strip() if match else ""
    line = f"{title}, by {author}" if author and author.lower() not in title.lower() else title
    return {"title": title, "author": author, "site": site, "url": page.get("canonical") or url, "host": _host(url),
            "lines": (page.get("lines") or [])[:3], "from": "page" if author else "site name",
            "line": f"{line} ({_host(url)})" + (f", {given}" if given else "")}


def _agent_tab(root, url: str) -> dict:
    """Open the page in the agent's own browser tab (Obscura) to read it, then close the tab.

    Only the browser service already running in this process is used, so a tool call can never start a second engine
    on another state root. The engine draws pages without their full styling, which is why pixels come from the
    headless Chromium render; the tab is for reading the page and its credits the way the agent browses."""
    try:
        from . import neyvia_browser
        from .browser_obscura import engine_present
    except Exception as exc:  # noqa: BLE001
        return {"opened": False, "why": "browser module unavailable: " + str(exc)[:120]}
    if not engine_present():
        return {"opened": False, "why": "The agent browser engine (Obscura) is not installed on this PC right now; "
                                        "the page was read from the headless render instead"}
    key = str(state_root(Path(root)).resolve())
    services = dict(getattr(neyvia_browser, "_SERVICES", {}))
    service = services.get(key) or (next(iter(services.values())) if len(services) == 1 else None)
    if service is None:
        return {"opened": False, "why": "Neyvia's browser service is not running in this process"}
    tab_id = None
    try:
        opened = service.request("tab.open", {"url": url, "engine": "obscura", "openedBy": "neyvia"})
        tab_id = opened.get("tabId") or (opened.get("tab") or {}).get("id")
        observation = service.request("observe", {"tabId": tab_id, "cached": False})
        if observation.get("actionId") and not observation.get("text"):
            from .neyvia_browser import wait_observation
            observation = wait_observation(service, observation)
        return {"opened": True, "tabId": tab_id, "title": str(observation.get("title") or "")[:160],
                "text": str(observation.get("text") or "")[:6000], "engine": "obscura"}
    except Exception as exc:  # noqa: BLE001 - Paul's Browsing setting or the engine said no; the reason is kept
        return {"opened": False, "tabId": tab_id, "why": str(exc).splitlines()[0][:240] if str(exc) else type(exc).__name__}
    finally:
        if tab_id:
            try:
                service.request("tab.close", {"tabId": tab_id})
            except Exception:  # noqa: BLE001
                pass


def _fetch_image(url: str, target: Path) -> Path:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=15) as response:
        kind = response.headers.get("Content-Type", "")
        data = response.read(12_000_001)
    if not kind.startswith("image/") or len(data) > 12_000_000:
        raise ValueError("not an image under 12 MB")
    from PIL import Image
    import io
    with Image.open(io.BytesIO(data)) as image:
        from .image_budget import upright
        upright(image).convert("RGB").save(target, "PNG")
    return target


def _is_image_url(url: str) -> bool:
    return bool(re.search(r"\.(png|jpe?g|webp|gif|avif)(\?|$)", url, re.I))


def capture_one(root, board_folder: Path, ref_id: str, item: dict, *, phone=False, render=render_page, tab=_agent_tab) -> dict:
    url = item["url"]
    folder = board_folder / ref_id
    started = time.time()
    row = {"id": ref_id, "url": url, "shelf": item.get("shelf") or "given", **({"field": item["field"]} if item.get("field") else {}),
           "why": str(item.get("why") or "")[:300], "source": _source(url), "capturedAt": started}
    try:
        if _is_image_url(url):
            folder.mkdir(parents=True, exist_ok=True)
            frame = _fetch_image(url, folder / "screen-1.png")
            page = {"status": 200, "frames": [frame], "metrics": {}, "motion": None, "credit": {"title": item.get("title") or _host(url)}}
            agent = {"opened": False, "why": "an image file, saved directly"}
            row["kind"] = "image"
        else:
            agent = tab(root, url)
            page = render(url, folder, phone=phone)
            row["kind"] = "page"
        frames = [Path(p) for p in page["frames"]]
        inks = [_ink(p) for p in frames]
        # A first screen that is still blank (late-loading hero, cookie veil) never becomes the cover.
        if len(frames) > 1 and inks[0] < 0.02 and max(inks) >= 0.02:
            first = next(i for i, v in enumerate(inks) if v >= 0.02)
            frames = [frames[first]] + frames[:first] + frames[first + 1:]
            row["blankFirstScreen"] = True
        credit = _credit(url, page.get("credit") or {}, agent, str(item.get("credit") or ""))
        walled = bool(WALLED.search(credit["title"] + " " + " ".join(credit.get("lines") or []))) or \
            (row["kind"] == "page" and int((page.get("credit") or {}).get("words") or 0) < 12) or max(inks) < 0.02
        row.update(ok=True, credit=credit, agentTab={k: v for k, v in agent.items() if k != "text"},
                   frames=[{"path": str(p), "sha256": _sha(p)} for p in frames],
                   palette=_palette(frames[0]), ink=_ink(frames[0]),
                   measured=_summary(page.get("metrics") or {}) if page.get("metrics") else None,
                   motion=page.get("motion"), walled=walled, seconds=round(time.time() - started, 1))
        if walled:
            row["wallNote"] = "The page showed a wall (sign-in, bot check or nearly no content); it is kept but should not carry a direction."
    except Exception as exc:  # noqa: BLE001 - one failed page never sinks the wall
        row.update(ok=False, error=str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__,
                   seconds=round(time.time() - started, 1))
    (folder).mkdir(parents=True, exist_ok=True)
    (folder / "ref.json").write_text(json.dumps(row, ensure_ascii=False, indent=1), encoding="utf-8")
    return row


def wall_habit(refs: list[dict]) -> dict:
    good = [r for r in refs if r.get("ok") and not r.get("walled")]
    sources = sorted({r["source"] for r in good})
    shelves = sorted({r.get("shelf") for r in good})
    return {"id": "reference-wall", "captured": len(good), "sources": len(sources), "shelves": shelves,
            "fromOtherFields": sum(1 for r in good if r.get("shelf") == "fields"),
            "ok": len(good) >= 4 and len(sources) >= 3, "target": "6 references from 4 sources, one from another field",
            "atTarget": len(good) >= 6 and len(sources) >= 4 and any(r.get("shelf") == "fields" for r in good)}


def capture(root, args: dict, *, render=render_page, tab=_agent_tab) -> dict:
    items = []
    if args.get("findId"):
        found = read(root, args["findId"], "rf")
        by_id = {row["id"]: row for row in found["candidates"]}
        for pick in args.get("picks") or []:
            if pick not in by_id:
                raise ValueError(f"{pick} is not a candidate of {args['findId']}")
            items.append(by_id[pick])
    for given in args.get("urls") or []:
        given = given if isinstance(given, dict) else {"url": given}
        url = str(given.get("url") or "")
        if not url.startswith(("http://", "https://")):
            raise ValueError("urls must be http(s) addresses")
        items.append({"url": url, "shelf": given.get("shelf") or "given", "field": given.get("field"), "why": given.get("why"),
                      "credit": given.get("credit"), "title": given.get("title")})
    if not items:
        raise ValueError("Give picks from a find (findId + picks) or urls")
    if len(items) > 10:
        raise ValueError("Capture at most 10 references per call")
    if args.get("boardId"):
        board = read(root, args["boardId"], "rb")
    else:
        board = {"id": _new_id("rb"), "kind": "board", "createdAt": time.time(), "name": str(args.get("name") or "")[:120],
                 "findId": args.get("findId"), "refs": [], "notes": {}}
    folder = _store(root) / "boards" / board["id"]
    start = len(board["refs"])
    jobs = [(f"r{start + i + 1}", item) for i, item in enumerate(items)]
    from .local_browser_authority import current_page_rule, under_page_rule
    rule = current_page_rule()

    def one(job):
        with under_page_rule(rule):
            return capture_one(root, folder, job[0], job[1], phone=bool(args.get("phone")), render=render, tab=tab)
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="refs-capture") as pool:
        rows = list(pool.map(one, jobs))
    board["refs"].extend(rows)
    board["habit"] = wall_habit(board["refs"])
    board["page"] = str(write_board_page(root, board))
    _save(root, board)
    return {"boardId": board["id"], "ok": any(r.get("ok") for r in rows), "habit": board["habit"], "page": board["page"],
            "refs": [_ref_view(r) for r in rows],
            "next": "Look at the frames (open the page or each frame path), then neyvia.references.note: for each reference "
                    "you may use, what it does aspect by aspect and what to avoid."}


def _ref_view(r: dict) -> dict:
    if not r.get("ok"):
        return {key: r.get(key) for key in ("id", "url", "shelf", "error")}
    measured = r.get("measured") or {}
    return {"id": r["id"], "shelf": r.get("shelf"), **({"field": r["field"]} if r.get("field") else {}), "credit": r["credit"]["line"],
            "creditFrom": r["credit"]["from"], "frames": [f["path"] for f in r["frames"]], "palette": [p["color"] for p in r["palette"]],
            "type": [t["family"] for t in measured.get("typefaces") or []], "walled": r.get("walled"),
            "agentTab": "opened" if (r.get("agentTab") or {}).get("opened") else (r.get("agentTab") or {}).get("why")}


# ---------------------------------------------------------------- note: the precedent study

def _concrete(text: str) -> tuple[bool, str]:
    words = _words(text)
    content = [w for w in words if w not in GENERIC]
    if len(words) < 6:
        return False, "say the move in at least six words: what, where, how big"
    if len(content) < 4:
        return False, "only feeling words; name the observable move (position, size, colour, rhythm, material)"
    return True, ""


def note(root, args: dict) -> dict:
    board = read(root, args.get("boardId"), "rb")
    refs = {r["id"]: r for r in board["refs"] if r.get("ok")}
    issues, saved = [], 0
    for item in args.get("notes") or []:
        ref = item.get("ref")
        if ref not in refs:
            issues.append({"ref": ref, "problem": "not a captured reference on this board"})
            continue
        takes = []
        for take in item.get("take") or []:
            aspect, what = take.get("aspect"), str(take.get("what") or "").strip()
            ok, why = _concrete(what)
            if aspect not in ASPECTS:
                issues.append({"ref": ref, "take": what[:80], "problem": "aspect must be one of " + ", ".join(ASPECTS)})
            elif not ok:
                issues.append({"ref": ref, "take": what[:80], "problem": why})
            else:
                takes.append({"aspect": aspect, "what": what[:400]})
        avoid = [str(a).strip()[:300] for a in item.get("avoid") or [] if str(a).strip()]
        if not takes:
            issues.append({"ref": ref, "problem": "no usable take"})
            continue
        board["notes"][ref] = {"take": takes, "avoid": avoid, "why": str(item.get("why") or "")[:400], "at": time.time()}
        saved += 1
    noted = sorted(board["notes"])
    board["page"] = str(write_board_page(root, board))
    _save(root, board)
    return {"boardId": board["id"], "ok": saved > 0 and not issues, "saved": saved, "issues": issues, "noted": noted,
            "habit": {"id": "precedent-study", "noted": len(noted), "withAvoid": sum(1 for n in board["notes"].values() if n["avoid"])},
            "page": board["page"],
            "next": "When enough references are noted, propose two to four directions with neyvia.references.directions."}


# ---------------------------------------------------------------- directions: comps, sampling, look book, target

def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def check_directions(board: dict, directions: list[dict]) -> tuple[list[dict], list[dict]]:
    """Every habit check over proposed directions. Pure; returns (checks, problems)."""
    refs = {r["id"]: r for r in board["refs"] if r.get("ok")}
    notes = board.get("notes") or {}
    checks, problems = [], []

    def check(habit, ok, detail, *, blocking=True, direction=None):
        checks.append({"habit": habit, "ok": bool(ok), "detail": detail, **({"direction": direction} if direction else {}),
                       "kind": "broken" if blocking else "unusual"})
        if not ok and blocking:
            problems.append({"habit": habit, **({"direction": direction} if direction else {}), "problem": detail})

    wall = wall_habit(board["refs"])
    check("reference-wall", wall["ok"], f"{wall['captured']} usable references from {wall['sources']} sources (need 4 from 3)")
    check("count", 2 <= len(directions) <= 4, f"{len(directions)} directions (two to four; three is the usual)")
    names = [str(d.get("name") or "").strip().lower() for d in directions]
    check("distinct-names", len(set(names)) == len(names) and all(names), "every direction has its own name")
    bold = [d for d in directions if d.get("bold")]
    check("bold-option", len(bold) >= 1, "one direction is marked bold: the farthest from the obvious answer")
    cross = [d for d in directions if any(refs.get(r, {}).get("shelf") == "fields" for r in d.get("refs") or [])]
    check("other-field", len(cross) >= 1, "at least one direction borrows from another field's reference")
    sets = []
    for d in directions:
        name = str(d.get("name") or "?")
        used = [r for r in d.get("refs") or [] if r in refs]
        missing = [r for r in d.get("refs") or [] if r not in refs]
        if missing:
            check("refs-exist", False, "unknown or failed references: " + ", ".join(missing), direction=name)
        idea = str(d.get("idea") or "").strip()
        check("idea", 20 <= len(idea) <= 240 and idea.count(". ") == 0, "the idea is one sentence (20 to 240 characters)", direction=name)
        walled = [r for r in used if refs[r].get("walled")]
        check("no-walled", not walled, "a walled page cannot carry a direction: " + ", ".join(walled), direction=name)
        comps = [c for c in d.get("comps") or [] if c in refs]
        check("comparables", len(comps) == 2 and refs[comps[0]]["source"] != refs[comps[1]]["source"] if len(comps) == 2 else False,
              "comps names two captured references from different sources (\"A meets B\")", direction=name)
        takes = d.get("take") or []
        sources = [t.get("ref") for t in takes]
        check("credited-takes", takes and all(s in used for s in sources),
              "every take names a reference listed in this direction's refs", direction=name)
        if takes:
            top = max(sources.count(s) for s in set(sources))
            check("credited-sampling", len(set(sources)) >= 2 and top * 2 <= len(takes),
                  f"takes come from {len(set(sources))} references; the most from one is {top} of {len(takes)} (at most half)", direction=name)
        for take in takes:
            ok, why = _concrete(take.get("what", ""))
            if take.get("aspect") not in ASPECTS or not ok:
                check("concrete-take", False, f"\"{str(take.get('what', ''))[:60]}\": {why or 'unknown aspect'}", direction=name)
        unnoted = [r for r in used if r not in notes]
        check("precedent-study", not unnoted, "every reference used has a note: " + (", ".join(unnoted) + " missing" if unnoted else "all noted"),
              direction=name)
        check("avoid", bool(d.get("avoid")), "says what not to copy or repeat", direction=name)
        target = d.get("target")
        check("visual-target", target in used and refs.get(target, {}).get("frames"),
              "names one target frame from its own references", direction=name)
        frames = sum(len(refs[r].get("frames") or []) for r in used)
        check("look-book", frames >= 2, f"{frames} frames for the look book (at least 2)", direction=name)
        sets.append((name, set(used) | {w for t in takes for w in _words(t.get("what")) if w not in GENERIC}))
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            same = _jaccard(sets[i][1], sets[j][1])
            check("distinct-directions", same < 0.5, f"{sets[i][0]} and {sets[j][0]} share {round(same * 100)}% of references and moves (under 50%)")
    return checks, problems


def look_book(board: dict, direction: dict) -> dict:
    refs = {r["id"]: r for r in board["refs"] if r.get("ok")}
    used = [refs[r] for r in direction.get("refs") or [] if r in refs]
    target = refs.get(direction.get("target"))
    order = ([target] if target else []) + [r for r in used if r is not target]
    colours = []
    for ref in order:
        for row in ref.get("palette") or []:
            if row["share"] >= 0.02 and not any(_distance(row["color"], c) < 14 for c in colours):
                colours.append(row["color"])
    faces = []
    for ref in order:
        for face in (ref.get("measured") or {}).get("typefaces") or []:
            if face["family"] and face["family"] not in faces:
                faces.append(face["family"])
    comps = [refs[c]["credit"]["title"] for c in direction.get("comps") or [] if c in refs]
    return {"name": direction["name"], "idea": direction.get("idea"), "bold": bool(direction.get("bold")),
            "pitch": " meets ".join(comps), "target": target and {"ref": target["id"], "frame": target["frames"][0]["path"], "credit": target["credit"]["line"]},
            "frames": [{"ref": r["id"], "path": f["path"]} for r in order for f in r.get("frames", [])[:2]][:6],
            "palette": colours[:7], "type": faces[:4],
            "take": direction.get("take") or [], "avoid": direction.get("avoid") or [],
            "credits": [r["credit"]["line"] for r in order]}


def directions(root, args: dict) -> dict:
    board = read(root, args.get("boardId"), "rb")
    proposed = args.get("directions") or []
    checks, problems = check_directions(board, proposed)
    identity = _new_id("rd")
    books = [look_book(board, d) for d in proposed] if not problems else []
    record = {"id": identity, "kind": "directions", "createdAt": time.time(), "boardId": board["id"],
              "task": str(args.get("task") or "")[:600], "directions": proposed, "checks": checks, "problems": problems,
              "lookBooks": books, "ok": not problems}
    if books:
        record["feeds"] = {direction["name"]: {
            "design.review.references": [b for b in [direction["target"] and direction["target"]["frame"]] if b]
                                         + [f["path"] for f in direction["frames"] if not direction["target"] or f["path"] != direction["target"]["frame"]][:3],
            "palette": direction["palette"], "type": direction["type"], "take": direction["take"],
            "avoid": direction["avoid"], "bold": direction["bold"], "credits": direction["credits"]} for direction in books}
        board["directionsId"] = identity
        board["lookBooks"] = books
        board["page"] = str(write_board_page(root, board))
        _save(root, board)
    _save(root, record)
    habits = {h["id"]: all(c["ok"] for c in checks if c["habit"] == h["id"]) for h in HABITS if any(c["habit"] == h["id"] for c in checks)}
    return {"directionsId": identity, "ok": not problems, "problems": problems, "habits": habits,
            "lookBooks": [{key: b[key] for key in ("name", "pitch", "bold", "palette", "type", "target")} for b in books],
            "feeds": record.get("feeds"), "page": board.get("page"),
            "next": ("Show the person the board page and let them pick (the bold one stays on the table). Build from the chosen look "
                     "book: palette and type into the brief, target and frames as design.review references; then "
                     "neyvia.references.compare(directionsId, direction, build) to lay the build next to its target.")
            if not problems else "Fix the problems and call again; nothing is saved as chosen until every check passes."}


# ---------------------------------------------------------------- compare: target, reference track, copy guard

def _shot_build(build: str, folder: Path) -> tuple[Path, dict]:
    folder.mkdir(parents=True, exist_ok=True)
    text = str(build or "").strip()
    if re.search(r"\.png$", text, re.I) and Path(text).is_file():
        return Path(text), {}
    from .neyvia_design_taste import _target
    url, server = _target(text)
    try:
        page = render_page(url, folder / "build", screens=1)
    finally:
        if server is not None:
            server.shutdown()
    return Path(page["frames"][0]), page.get("metrics") or {}


def side_by_side(left: Path, right: Path, out: Path, labels=("Target", "Build")) -> dict:
    from PIL import Image, ImageDraw
    width, height = 720, 450
    sheet = Image.new("RGB", (width * 2 + 24, height + 40), (246, 244, 240))
    draw = ImageDraw.Draw(sheet)
    sizes = []
    for index, (path, label) in enumerate(((left, labels[0]), (right, labels[1]))):
        with Image.open(path) as image:
            image = image.convert("RGB")
            scale = width / image.width
            fitted = image.resize((width, max(1, round(image.height * scale))))
            fitted = fitted.crop((0, 0, width, min(height, fitted.height)))
        x = index * (width + 24)
        sheet.paste(fitted, (x, 40))
        sizes.append(fitted.size)
        draw.text((x + 4, 12), label[:110], fill=(40, 40, 40))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return {"path": str(out), "sameSize": sizes[0][0] == sizes[1][0], "halfWidth": width}


def compare(root, args: dict) -> dict:
    record = read(root, args.get("directionsId"), "rd")
    board = read(root, record["boardId"], "rb")
    book = next((b for b in record.get("lookBooks") or [] if b["name"].lower() == str(args.get("direction") or "").lower()), None)
    if book is None:
        raise ValueError("direction must be one of: " + ", ".join(b["name"] for b in record.get("lookBooks") or []))
    target = Path(book["target"]["frame"])
    identity = _new_id("rc")
    folder = _store(root) / "compares" / identity
    build, metrics = _shot_build(args.get("build"), folder)
    sheet = side_by_side(target, build, folder / "target-vs-build.png", ("Target: " + book["target"]["credit"], "Build"))
    build_palette = _palette(build)
    target_ref = next(r for r in board["refs"] if r["id"] == book["target"]["ref"])
    nearest = [min(_distance(c["color"], p) for p in book["palette"]) for c in build_palette if c["share"] >= 0.03] or [99.0]
    measured = _summary(metrics) if metrics else {}
    build_faces = {t["family"] for t in measured.get("typefaces") or []}
    same = similarity(target, build)
    closest = max(((similarity(Path(f["path"]), build), r["id"]) for r in board["refs"] if r.get("ok") for f in r["frames"][:1]), default=(0, None))
    result = {"id": identity, "kind": "compare", "createdAt": time.time(), "directionsId": record["id"], "direction": book["name"],
              "build": str(args.get("build")), "sheet": sheet,
              "deltas": {"paletteDistance": round(sum(nearest) / len(nearest), 1),
                         "paletteNote": "mean distance from each build colour to the nearest look-book colour (under 15 reads as the same family)",
                         "density": {"target": target_ref.get("ink"), "build": _ink(build)},
                         "typeShared": sorted(build_faces & set(book["type"])), "buildType": sorted(build_faces),
                         "bodySize": {"target": (target_ref.get("measured") or {}).get("bodySize"), "build": measured.get("bodySize")},
                         "largest": {"target": ((target_ref.get("measured") or {}).get("largest") or {}).get("size"),
                                     "build": (measured.get("largest") or {}).get("size")}},
              "copyGuard": {"similarityToTarget": same, "closestReference": closest[1], "closestSimilarity": closest[0],
                            "tooClose": closest[0] >= 0.9,
                            "note": "Take the move, not the page: at 0.9 or more the build is close to a copy of that reference."}}
    _save(root, result)
    return {"compareId": identity, "ok": sheet["sameSize"] and not result["copyGuard"]["tooClose"], **{k: result[k] for k in ("sheet", "deltas", "copyGuard")},
            "next": "Open the sheet and look: does the build carry the direction's takes? Change what the deltas and your eyes say, then compare again."}


# ---------------------------------------------------------------- the board page (wall + look books)

def _rel(path: str, base: Path) -> str:
    try:
        return Path(os.path.relpath(path, base)).as_posix()
    except ValueError:
        return Path(path).as_uri()


def write_board_page(root, board: dict) -> Path:
    folder = _store(root) / "boards" / board["id"]
    folder.mkdir(parents=True, exist_ok=True)
    esc = html.escape
    notes = board.get("notes") or {}
    cards = []
    for r in board["refs"]:
        if not r.get("ok"):
            cards.append(f'<article class="ref failed"><p class="meta">{esc(r["id"])} · could not open</p><p>{esc(r.get("url", ""))}</p>'
                         f'<p class="why">{esc(r.get("error", ""))}</p></article>')
            continue
        chips = "".join(f'<span class="chip" style="background:{p["color"]}" title="{p["color"]} {round(p["share"] * 100)}%"></span>' for p in r["palette"])
        faces = ", ".join(t["family"] for t in (r.get("measured") or {}).get("typefaces") or []) or "not measured"
        shelf = r.get("shelf", "")
        label = f'{shelf}{": " + r["field"] if r.get("field") else ""}'
        n = notes.get(r["id"])
        note_html = ""
        if n:
            note_html = "<ul class='takes'>" + "".join(f"<li><b>{esc(t['aspect'])}</b> {esc(t['what'])}</li>" for t in n["take"]) + \
                        "".join(f"<li class='avoid'><b>avoid</b> {esc(a)}</li>" for a in n["avoid"]) + "</ul>"
        wall = '<p class="why">Wall: sign-in, bot check or no content. Not used for directions.</p>' if r.get("walled") else ""
        cards.append(f'<article class="ref"><img src="{esc(_rel(r["frames"][0]["path"], folder))}" alt="{esc(r["credit"]["title"])}" loading="lazy">'
                     f'<p class="meta">{esc(r["id"])} · {esc(label)}</p><p class="credit"><a href="{esc(r["credit"]["url"])}">{esc(r["credit"]["line"])}</a></p>'
                     f'<p class="palette">{chips}</p><p class="type">Type: {esc(faces)}</p>{wall}{note_html}</article>')
    books = []
    for b in board.get("lookBooks") or []:
        frames = "".join(f'<img src="{esc(_rel(f["path"], folder))}" alt="frame from {esc(f["ref"])}" loading="lazy">' for f in b["frames"][:4])
        chips = "".join(f'<span class="swatch" style="background:{c}"><i>{c}</i></span>' for c in b["palette"])
        takes = "".join(f"<li><b>{esc(t.get('aspect', ''))}</b> {esc(t.get('what', ''))} <span class='src'>from {esc(t.get('ref', ''))}</span></li>" for t in b["take"])
        avoid = "".join(f"<li class='avoid'><b>avoid</b> {esc(a)}</li>" for a in b["avoid"])
        target = (f'<figure class="target"><img src="{esc(_rel(b["target"]["frame"], folder))}" alt="target frame">'
                  f'<figcaption>Target frame: {esc(b["target"]["credit"])}</figcaption></figure>') if b.get("target") else ""
        books.append(f'<section class="book"><h2>{esc(b["name"])}{" <em>bold</em>" if b["bold"] else ""}</h2><p class="pitch">{esc(b["pitch"])}</p>'
                     f'<p class="idea">{esc(b.get("idea") or "")}</p>{target}<div class="frames">{frames}</div><div class="swatches">{chips}</div>'
                     f'<p class="type">Type seen: {esc(", ".join(b["type"]) or "not measured")}</p><ul class="takes">{takes}{avoid}</ul>'
                     f'<p class="credits">Credits: {esc("; ".join(b["credits"]))}</p></section>')
    habit = board.get("habit") or wall_habit(board["refs"])
    title = board.get("name") or "Reference wall"
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><style>
:root{{--bg:#f6f4f0;--ink:#1d1b18;--soft:#6b665e;--line:#ddd8cf;--card:#fff;--accent:#2f6b4f}}
@media (prefers-color-scheme:dark){{:root{{--bg:#151513;--ink:#ecebe6;--soft:#a39e94;--line:#2c2b27;--card:#1e1d1a;--accent:#7cc19b}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,Segoe UI,sans-serif}}
header,main{{max-width:1320px;margin:0 auto;padding:24px 20px}}h1{{font-size:28px;margin:0 0 6px}}h2{{font-size:22px;margin:0}}
.lede{{color:var(--soft);margin:0}}.wall{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:16px}}
.ref{{background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}}.ref img{{width:100%;aspect-ratio:16/10;object-fit:cover;object-position:top;display:block;border-bottom:1px solid var(--line)}}
.ref p,.ref ul{{margin:8px 12px}}.meta{{color:var(--soft);font-size:13px}}.credit a{{color:var(--ink)}}.why{{color:#b4532a;font-size:13px}}
.chip{{display:inline-block;width:22px;height:22px;border-radius:4px;margin-right:4px;border:1px solid var(--line)}}
.type{{font-size:13px;color:var(--soft)}}.takes{{padding-left:18px;font-size:14px}}.takes b{{color:var(--accent);margin-right:4px}}.avoid b{{color:#b4532a}}
.src{{color:var(--soft);font-size:12px}}.book{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px;margin:20px 0}}
.book em{{font-style:normal;font-size:13px;background:var(--accent);color:var(--card);padding:2px 8px;border-radius:99px;margin-left:8px;vertical-align:middle}}
.pitch{{font-size:17px;margin:6px 0}}.idea{{color:var(--soft);margin:0 0 12px}}.target img{{width:100%;max-width:880px;border:1px solid var(--line);border-radius:8px}}
figure{{margin:0 0 12px}}figcaption{{font-size:13px;color:var(--soft)}}.frames{{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px}}
.frames img{{width:100%;aspect-ratio:16/10;object-fit:cover;object-position:top;border:1px solid var(--line);border-radius:6px}}
.swatches{{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}}.swatch{{width:84px;height:56px;border-radius:6px;border:1px solid var(--line);position:relative}}
.swatch i{{position:absolute;bottom:-18px;left:0;font-size:11px;font-style:normal;color:var(--soft)}}.credits{{font-size:12px;color:var(--soft);margin-top:18px}}
.habit{{font-size:13px;color:var(--soft)}}</style></head><body>
<header><h1>{esc(title)}</h1><p class="lede">Real work studied for ideas, every piece credited. Take the move, never the page.</p>
<p class="habit">Reference wall: {habit['captured']} usable references from {habit['sources']} sources ({", ".join(habit['shelves'])}).</p></header>
<main>{"".join(books)}<h2 style="margin:24px 0 12px">The wall</h2><div class="wall">{"".join(cards)}</div></main></body></html>"""
    path = folder / "board.html"
    path.write_text(page, encoding="utf-8")
    return path


# ---------------------------------------------------------------- tool definitions and the offline contracts

SCHEMAS = {
    "neyvia.references.find": {"type": "object", "additionalProperties": False, "required": ["medium", "subject"], "properties": {
        "medium": {"type": "string", "enum": MEDIA, "description": "What is being designed."},
        "subject": {"type": "string", "minLength": 2, "maxLength": 200,
                    "description": "A few words about the subject's world, not the medium: 'harbour fish bar', 'deep sea survival game', 'violin maker'."},
        "mood": {"type": "string", "maxLength": 120, "description": "Optional mood or material words: 'salt-worn, hand-painted', 'cold brutalist'."},
        "fields": {"type": "array", "items": {"type": "string", "maxLength": 60}, "maxItems": 4,
                   "description": "Other fields to borrow from (default: chosen for the medium, e.g. film interfaces and cockpits for game UI)."},
        "shelves": {"type": "array", "items": {"type": "string", "enum": SHELVES}, "maxItems": 4, "description": "Default: all four."},
        "limit": {"type": "integer", "minimum": 1, "maximum": 10, "description": "Results kept per search, default 5."},
        "task": {"type": "string", "maxLength": 600, "description": "The design task in plain words, kept with the record."}}},
    "neyvia.references.capture": {"type": "object", "additionalProperties": False, "properties": {
        "findId": {"type": "string", "pattern": "^(rf|rb|rd|rc)-[0-9a-f]{12}$", "description": "An rf- id from references.find."},
        "picks": {"type": "array", "items": {"type": "string", "pattern": "^c[0-9]{1,3}$"}, "maxItems": 10, "description": "Candidate ids from that find."},
        "urls": {"type": "array", "maxItems": 10, "items": {"type": "object", "additionalProperties": False, "required": ["url"], "properties": {
            "url": {"type": "string", "minLength": 8, "maxLength": 2000}, "why": {"type": "string", "maxLength": 300},
            "shelf": {"type": "string", "enum": ["portfolios", "products", "fields", "library", "given"]},
            "field": {"type": "string", "maxLength": 60}, "credit": {"type": "string", "maxLength": 200}, "title": {"type": "string", "maxLength": 160}}},
            "description": "References you already know (a page or an image file), with the field when it is from another field."},
        "boardId": {"type": "string", "pattern": "^(rf|rb|rd|rc)-[0-9a-f]{12}$", "description": "An rb- board id: add to that board."},
        "name": {"type": "string", "maxLength": 120, "description": "A name for a new board."},
        "phone": {"type": "boolean", "description": "Also keep a phone-width first screen."}}},
    "neyvia.references.note": {"type": "object", "additionalProperties": False, "required": ["boardId", "notes"], "properties": {
        "boardId": {"type": "string", "pattern": "^(rf|rb|rd|rc)-[0-9a-f]{12}$", "description": "An rb- board id from references.capture."},
        "notes": {"type": "array", "minItems": 1, "maxItems": 12, "items": {"type": "object", "additionalProperties": False, "required": ["ref", "take"], "properties": {
            "ref": {"type": "string", "pattern": "^r[0-9]{1,3}$"},
            "take": {"type": "array", "minItems": 1, "maxItems": 6, "items": {"type": "object", "additionalProperties": False, "required": ["aspect", "what"], "properties": {
                "aspect": {"type": "string", "enum": ASPECTS}, "what": {"type": "string", "maxLength": 400,
                                                                       "description": "The observable move: what, where, how big, why it works."}}}},
            "avoid": {"type": "array", "items": {"type": "string", "maxLength": 300}, "maxItems": 4, "description": "What not to copy or repeat."},
            "why": {"type": "string", "maxLength": 400}}}}}},
    "neyvia.references.directions": {"type": "object", "additionalProperties": False, "required": ["boardId", "directions"], "properties": {
        "boardId": {"type": "string", "pattern": "^(rf|rb|rd|rc)-[0-9a-f]{12}$", "description": "An rb- board id from references.capture."},
        "task": {"type": "string", "maxLength": 600},
        "directions": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "object", "additionalProperties": False,
                                                                              "required": ["name", "idea", "refs", "comps", "take", "avoid", "target"], "properties": {
            "name": {"type": "string", "minLength": 2, "maxLength": 60},
            "idea": {"type": "string", "maxLength": 240, "description": "One sentence a competitor could not use."},
            "refs": {"type": "array", "items": {"type": "string", "pattern": "^r[0-9]{1,3}$"}, "minItems": 2, "maxItems": 8},
            "comps": {"type": "array", "items": {"type": "string", "pattern": "^r[0-9]{1,3}$"}, "minItems": 2, "maxItems": 2,
                      "description": "Two references from different sources: the pitch reads 'A meets B'."},
            "take": {"type": "array", "minItems": 2, "maxItems": 10, "items": {"type": "object", "additionalProperties": False, "required": ["ref", "aspect", "what"], "properties": {
                "ref": {"type": "string", "pattern": "^r[0-9]{1,3}$"}, "aspect": {"type": "string", "enum": ASPECTS}, "what": {"type": "string", "maxLength": 400}}}},
            "avoid": {"type": "array", "items": {"type": "string", "maxLength": 300}, "minItems": 1, "maxItems": 5},
            "target": {"type": "string", "pattern": "^r[0-9]{1,3}$", "description": "The one frame this direction aims at."},
            "bold": {"type": "boolean", "description": "The bold one: farthest from the obvious answer. At least one direction is bold."}}}}}},
    "neyvia.references.compare": {"type": "object", "additionalProperties": False, "required": ["directionsId", "direction", "build"], "properties": {
        "directionsId": {"type": "string", "pattern": "^(rf|rb|rd|rc)-[0-9a-f]{12}$", "description": "An rd- id from references.directions."},
        "direction": {"type": "string", "minLength": 1, "maxLength": 60, "description": "The direction's name, as in the look book."},
        "build": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "The build: http(s) URL, an absolute .html path or a .png screenshot."}}},
    "neyvia.references.read": {"type": "object", "additionalProperties": False, "required": ["id"], "properties": {
        "id": {"type": "string", "pattern": "^(rf|rb|rd|rc)-[0-9a-f]{12}$"}}},
    "neyvia.references.check": {"type": "object", "additionalProperties": False, "properties": {}},
}
DESCRIPTIONS = {
    "neyvia.references.find": (
        "Before designing a page, app screen, game UI, logo, poster, motion piece or 3D look, find real work to study: designer "
        "portfolios and galleries (Behance, Dribbble, Are.na, ArtStation, Siteinspire, Godly, Game UI Database...), shipped "
        "products, work from other fields that solved a near problem (signage, film titles, cockpits, heraldry, printmaking...) "
        "and the studied-sites library. Searches several free engines; keeps every search, also the ones that found nothing. "
        "Returns candidates per shelf; open the best with neyvia.references.capture."),
    "neyvia.references.capture": (
        "Open references (picks from a find, or URLs you know) and keep what matters: the page is read in the agent's own browser "
        "tab when the engine is installed, and rendered faithfully in Neyvia's headless Chromium (no window) for first screens, "
        "measured typefaces and sizes, palette from the pixels, density and motion, with each one's credit and source. Builds "
        "a reference wall page (board.html) you can open. Pages behind a sign-in or bot wall are kept and marked."),
    "neyvia.references.note": (
        "Precedent study: for each captured reference you may use, say what it does aspect by aspect (layout, type, colour, image, "
        "composition, motion, material, interaction, sound, story) in concrete words, and what to avoid. Feeling words alone "
        "('clean', 'modern') are refused with the reason."),
    "neyvia.references.directions": (
        "Turn a reference wall into two to four distinct, named directions. Each is pitched as 'A meets B' from two different "
        "sources, takes moves from several credited references (never more than half from one), names one target frame, says "
        "what to avoid, and one is the bold one; at least one borrows from another field. Every failed check comes back with the "
        "reason and nothing is kept until all pass. Returns a look book per direction (frames, palette, type) on the board page "
        "and what feeds the art-direction flow: the target and frames as design.review references, palette and type for the brief."),
    "neyvia.references.compare": (
        "Lay the build next to its direction's target frame at the same size (a paintover sheet) and measure the differences: "
        "palette distance to the look book, shared typefaces, body and largest text size, density. A copy guard flags a build "
        "that is nearly the same picture as any one reference."),
    "neyvia.references.read": "Read a saved references record by id: a find (rf-), a board (rb-), directions (rd-) or a comparison (rc-).",
    "neyvia.references.check": (
        "Check the design-references contracts offline (local pages, stand-in search, no network, no model call): the sweep keeps "
        "empty searches, captures keep credit and frames, feeling-word notes are refused, directions that copy one reference, "
        "lack a second source, another field or a bold option are refused, and compare sheets are level-matched with a working copy guard."),
}
ALIASES = {
    "neyvia.references.find": ("design references", "portfolio", "inspiration", "mood board", "find examples", "study other designers",
                               "dribbble", "behance", "are.na", "artstation", "precedent"),
    "neyvia.references.capture": ("capture reference", "screenshot website for reference", "reference wall", "save inspiration"),
    "neyvia.references.note": ("precedent study", "what to take from a reference", "annotate references"),
    "neyvia.references.directions": ("design directions from references", "look book", "a meets b", "art direction options"),
    "neyvia.references.compare": ("compare with reference", "paintover", "visual target", "reference track"),
    "neyvia.references.read": (), "neyvia.references.check": (),
}


def call(root, name, args, registry=None):
    args = args if isinstance(args, dict) else {}
    if name == "neyvia.references.find":
        return find(root, args, registry=registry)
    if name == "neyvia.references.capture":
        return capture(root, args)
    if name == "neyvia.references.note":
        return note(root, args)
    if name == "neyvia.references.directions":
        return directions(root, args)
    if name == "neyvia.references.compare":
        return compare(root, args)
    if name == "neyvia.references.read":
        return {"ok": True, **read(root, args.get("id"))}
    if name == "neyvia.references.check":
        return contracts()
    raise ValueError("Unknown references tool: " + name)


def attach(registry, spec_type):
    root = registry.root
    for name, schema in SCHEMAS.items():
        # Like design.pictures: searches and captures keep their own records under Neyvia's state and never change the
        # workspace, so they are read-class and need no mutation grant.
        registry._specs[name] = spec_type(name=name, description=DESCRIPTIONS[name], category="design", capabilities=(name,),
                                          aliases=ALIASES[name], mutability_class="read", input_schema=schema,
                                          parallel_safe=name != "neyvia.references.check")
        registry._handlers[name] = lambda arguments, name=name: call(root, name, arguments, registry)


def contracts() -> dict:
    """The design-references promises, checked offline: local fixture pages, a stand-in search, no network or model."""
    import functools
    import http.server
    import tempfile
    rows = []

    def check(name, ok, detail=""):
        rows.append({"contract": name, "passed": bool(ok), "detail": str(detail)[:300]})

    pages = {
        "harbour.html": "<title>Harbour Lights | Portfolio of Ana Brel</title><meta name='author' content='Ana Brel'>"
                        "<body style='margin:0;background:#0f2a3a;color:#f3e9d2;font:18px Georgia'><h1 style='font-size:120px;margin:40px'>Harbour</h1>"
                        "<p style='margin:40px'>Designed by Ana Brel. Lanterns along the quay, painted by hand. " + "words " * 40 + "</p></body>",
        "signage.html": "<title>Wayfinding for the North Station</title><body style='margin:0;background:#ffd400;color:#111;font:20px Arial'>"
                        "<h1 style='font-size:90px;margin:30px'>Platform 4 &rarr;</h1><p style='margin:30px'>" + "signs " * 60 + "</p></body>",
        "studio.html": "<title>Moss Studio</title><meta property='og:site_name' content='Moss Studio'><body style='margin:0;background:#eef0e8;color:#24331f;font:16px Verdana'>"
                       "<div style='display:grid;grid-template-columns:1fr 1fr;gap:20px;padding:40px'><h1 style='font-size:64px'>Moss</h1><p>" + "garden " * 60 + "</p></div></body>",
        "wall.html": "<title>Just a moment...</title><body>Checking your browser</body>",
        "slate.html": "<title>Market slate</title><body style='margin:0;background:#2b2b2b;color:#fafafa;font:22px Courier'>"
                      "<h1 style='margin:40px'>Today: mackerel, sole, cockles</h1><p style='margin:40px'>" + "chalk " * 50 + "</p></body>",
        "build.html": "<title>Build</title><body style='margin:0;background:#10293a;color:#f1e6cf;font:18px Georgia;text-align:center'>"
                      "<p style='margin:120px 0 0;font-size:22px;letter-spacing:.3em'>THE QUAY FISH BAR</p><h1 style='font-size:64px;margin:20px'>Open from six</h1>"
                      "<div style='columns:3;width:900px;margin:60px auto;text-align:left'>" + "fish " * 160 + "</div></body>",
    }
    with tempfile.TemporaryDirectory(prefix="neyvia-references-check-") as folder:
        root = Path(folder) / "root"
        site = Path(folder) / "site"
        site.mkdir()
        for name, body in pages.items():
            (site / name).write_text("<!doctype html><html><head><meta charset='utf-8'></head>" + body + "</html>", encoding="utf-8")
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass
        handler = functools.partial(Quiet, directory=str(site))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("NEYVIA_REVIEW_PAGE_PORT") or 0)), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}/"
        # A walled root keeps its own state even inside a service whose environment names the live state folder
        # (proof_credential_guard.disposable), so the contracts never write into Paul's records.
        (root / ".neyvia").mkdir(parents=True)
        (root / ".neyvia" / "walled-root").write_text("design-references contracts", encoding="utf-8")
        try:
            searched = []

            def stand_in(query):
                searched.append(query)
                if "site:godly.website" in query:
                    return {"ok": True, "results": []}
                if "exhibition" in query:
                    raise RuntimeError("engine down")
                return {"ok": True, "results": [{"url": f"https://maker{len(searched)}.example/work", "title": "Harbour", "snippet": "s"},
                                                {"url": "https://www.pinterest.com/pin/1", "title": "a pin"},
                                                {"url": "https://spam.example/x", "grade": "seo-farm", "title": "spam"}]}
            found = find(root, {"medium": "web-page", "subject": "harbour fish bar", "mood": "salt lantern"}, search=stand_in)
            habit = found["habit"]
            check("find.sweeps-shelves", habit["ok"] and set(habit["shelvesSearched"]) >= {"portfolios", "products", "fields"}, habit)
            failed = [row for row in read(root, found["findId"])["sweep"] if row.get("error")]
            check("find.keeps-empty-searches", any("site:godly.website" in q for q in habit["emptySearches"])
                  and failed and "engine down" in failed[0]["error"], habit["emptySearches"][:3])
            check("find.drops-seo-farms-and-feeds", found["count"] and all("spam.example" not in c["url"] and "pinterest" not in c["url"]
                                                                        for c in found["candidates"]), found["count"])
            check("find.drops-gallery-listings", not _work_page("https://www.siteinspire.com/websites/page/3", "web-page")
                  and _work_page("https://www.siteinspire.com/website/10696-marthe-siestrunck", "web-page"), "listing vs item page")
            game = plan_queries("game-ui", "deep sea survival")
            check("find.other-fields-per-medium", any(q.get("field") == "film interfaces" for q in game), [q["query"] for q in game][:3])

            def no_tab(root_, url):
                return {"opened": False, "why": "stand-in: no agent engine in the contract run"}
            cap = capture(root, {"urls": [{"url": base + "harbour.html", "shelf": "portfolios"},
                                          {"url": base + "signage.html", "shelf": "fields", "field": "wayfinding"},
                                          {"url": base + "studio.html", "shelf": "products"},
                                          {"url": base + "wall.html", "shelf": "portfolios"},
                                          {"url": base + "slate.html", "shelf": "products"}], "name": "Contract wall"}, tab=no_tab)
            board = read(root, cap["boardId"])
            refs = {r["id"]: r for r in board["refs"]}
            good = [r for r in board["refs"] if r.get("ok")]
            check("capture.credit-and-frames", all(r["credit"]["line"] and r["frames"] and Path(r["frames"][0]["path"]).is_file()
                                                   and r["frames"][0]["sha256"] == _sha(Path(r["frames"][0]["path"])) for r in good) and len(good) == 5,
                  [r.get("error") for r in board["refs"] if not r.get("ok")])
            check("capture.author-from-page", refs["r1"]["credit"]["author"] == "Ana Brel" and refs["r3"]["credit"]["site"] == "Moss Studio",
                  [refs["r1"]["credit"], refs["r3"]["credit"]["site"]])
            placeholder = _credit("https://hit.example/", {"author": "Author", "title": "HIT"}, {})
            check("capture.no-placeholder-author", placeholder["author"] == "" and placeholder["from"] == "site name", placeholder)
            check("capture.measures-type-and-colour", "Georgia" in " ".join(t["family"] for t in refs["r1"]["measured"]["typefaces"])
                  and _distance(refs["r1"]["palette"][0]["color"], "#0f2a3a") < 10, [refs["r1"]["measured"]["typefaces"], refs["r1"]["palette"][:2]])
            check("capture.marks-walls", refs["r4"]["walled"] and not refs["r1"]["walled"], refs["r4"]["credit"]["title"])
            check("capture.board-page", Path(cap["page"]).is_file() and "Ana Brel" in Path(cap["page"]).read_text(encoding="utf-8"), cap["page"])
            check("capture.agent-tab-reason-kept", refs["r1"]["agentTab"]["opened"] is False and refs["r1"]["agentTab"]["why"], refs["r1"]["agentTab"])
            # the wall habit only counts usable pages from distinct sources: three local pages share one host
            check("wall.counts-sources", board["habit"]["captured"] == 4 and board["habit"]["sources"] == 1 and not board["habit"]["ok"], board["habit"])
            for r in board["refs"]:  # stand-in distinct sources so the direction checks can be exercised
                r["source"] = {"r1": "anabrel.example", "r2": "northstation.example", "r3": "moss.example", "r4": "wall.example",
                               "r5": "slate.example"}[r["id"]]
            _save(root, board)
            bad_note = note(root, {"boardId": board["id"], "notes": [{"ref": "r1", "take": [{"aspect": "colour", "what": "clean modern sleek look"}]}]})
            check("note.refuses-feeling-words", not bad_note["ok"] and bad_note["issues"], bad_note["issues"][:1])
            good_note = note(root, {"boardId": board["id"], "notes": [
                {"ref": "r1", "take": [{"aspect": "type", "what": "a single word set at 120 pixels in a serif across the first screen"},
                                       {"aspect": "colour", "what": "night-blue ground with warm cream text like lamplight on water"}],
                 "avoid": ["copying the word Harbour or the exact blue"]},
                {"ref": "r2", "take": [{"aspect": "type", "what": "huge directional arrow beside the label as the main graphic gesture"}],
                 "avoid": ["station yellow everywhere"]},
                {"ref": "r3", "take": [{"aspect": "layout", "what": "two equal columns with the name left and running text right"}],
                 "avoid": ["the green palette"]}]})
            check("note.keeps-concrete-takes", good_note["ok"] and good_note["saved"] == 3, good_note["issues"])
            base_direction = {"name": "Lamplit quay", "idea": "The bar's name glows like a lantern over dark harbour water.",
                              "refs": ["r1", "r2"], "comps": ["r1", "r2"], "target": "r1", "bold": True, "avoid": ["no stock photos of fish"],
                              "take": [{"ref": "r1", "aspect": "colour", "what": "night-blue ground with warm cream text like lamplight on water"},
                                       {"ref": "r2", "aspect": "type", "what": "huge directional arrow beside the label as the main graphic gesture"}]}
            second = {"name": "Garden ledger", "idea": "A calm two-column ledger of the day's catch, written like a market slate.",
                      "refs": ["r3", "r1"], "comps": ["r3", "r1"], "target": "r3", "avoid": ["no green"],
                      "take": [{"ref": "r3", "aspect": "layout", "what": "two equal columns with the name left and running text right"},
                               {"ref": "r1", "aspect": "type", "what": "a single word set at 120 pixels in a serif across the first screen"}]}
            copied = {**base_direction, "take": base_direction["take"] + [
                {"ref": "r1", "aspect": "type", "what": "a single word set at 120 pixels in a serif across the first screen"},
                {"ref": "r1", "aspect": "layout", "what": "forty pixel margins around the whole first screen block"}]}
            _, problems = check_directions(read(root, board["id"]), [copied, second])
            check("directions.refuse-one-source-copy", any(p["habit"] == "credited-sampling" for p in problems), problems[:2])
            _, problems = check_directions(read(root, board["id"]), [{**base_direction, "comps": ["r1", "r1"]}, second])
            check("directions.refuse-same-source-comps", any(p["habit"] == "comparables" for p in problems), problems[:2])
            _, problems = check_directions(read(root, board["id"]), [{**base_direction, "bold": False}, second])
            check("directions.need-bold", any(p["habit"] == "bold-option" for p in problems), problems[:2])
            no_field = {**base_direction, "refs": ["r1", "r3"], "comps": ["r1", "r3"],
                        "take": [base_direction["take"][0], second["take"][0]]}
            _, problems = check_directions(read(root, board["id"]), [no_field, second])
            check("directions.need-other-field", any(p["habit"] == "other-field" for p in problems), problems[:2])
            _, problems = check_directions(read(root, board["id"]), [{**base_direction, "refs": ["r1", "r4"], "comps": ["r1", "r4"],
                                                                     "take": [base_direction["take"][0], {"ref": "r4", "aspect": "layout", "what": "a centred message on an otherwise empty white page"}]}, second])
            check("directions.refuse-walled", any(p["habit"] in {"no-walled", "precedent-study"} for p in problems), problems[:2])
            made = directions(root, {"boardId": board["id"], "directions": [base_direction, second]})
            check("directions.look-books", made["ok"] and len(made["lookBooks"]) == 2 and made["lookBooks"][0]["pitch"]
                  and len(made["lookBooks"][0]["palette"]) >= 2 and made["feeds"]["Lamplit quay"]["design.review.references"], made.get("problems"))
            compared = compare(root, {"directionsId": made["directionsId"], "direction": "Lamplit quay", "build": base + "build.html"})
            check("compare.level-matched-sheet", compared["sheet"]["sameSize"] and Path(compared["sheet"]["path"]).is_file(), compared["sheet"])
            check("compare.palette-measured", compared["deltas"]["paletteDistance"] < 15, compared["deltas"])
            same = compare(root, {"directionsId": made["directionsId"], "direction": "Lamplit quay",
                                  "build": refs["r1"]["frames"][0]["path"]})
            check("compare.copy-guard", same["copyGuard"]["tooClose"] and not compared["copyGuard"]["tooClose"],
                  [same["copyGuard"]["closestSimilarity"], compared["copyGuard"]["closestSimilarity"]])
        except Exception as exc:  # noqa: BLE001 - a crash is a failed contract with its reason
            check("contracts.ran", False, f"{type(exc).__name__}: {exc}")
        finally:
            server.shutdown()
    passed = bool(rows) and all(r["passed"] for r in rows)
    return {"ok": passed, "passed": passed, "contracts": rows, "networkCalls": 0, "modelCalls": 0,
            "habits": [{key: h[key] for key in ("name", "field", "rule")} for h in HABITS]}

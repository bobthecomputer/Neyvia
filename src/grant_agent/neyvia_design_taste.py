"""Art direction tools from tasteskill v2 (Leonxlnx, MIT; vendored in third_party/taste_skill, see NOTICE.md).

``neyvia.design.*`` give every harness (Claude Code mod, Codex MCP, Neyvia Native) four things the skill does well:

- ``design.directions`` proposes three researched directions for a brief (idea, composition, type, palette, hero, section
  blueprints) from the skill's library, and with ``direction`` gives the chosen one in full. Library only, no network.
  The chat card can propose three more (``design_taste_command`` op again): a new seed, never one already proposed.
- ``design.pictures`` searches open collections (Openverse, Wikimedia Commons, Art Institute of Chicago, the Met; video:
  Commons, Internet Archive, NASA) for real pictures of the subject's world, with licence and a one-line credit, and
  keeps a 500 px thumbnail of each in Neyvia's state so the chat can show them and the agent can look at them.
- ``design.pictures.get`` downloads chosen pictures into the project (inside it only) and records their credits;
  ``design.pictures.credits`` reads those credits back for the footer and the report.
- ``design.check`` applies the skill's inspector rules (eyebrows, hairlines, gradients, resting shadows, headlines over
  two lines, empty screens, covered text...) to a page rendered in Neyvia's own headless browser at 1440/768/390.

Every proposal, search and check is stored under the state root and named by an id (``dir-``/``pics-``/``chk-`` + 12 hex)
that the result names first; ``design.read`` returns it, the chat cards read it through ``design_taste_command``.
The method that ties these together is the ``art-direction`` manual (manuals/cl/art-direction.cl).
"""
from __future__ import annotations

import base64
import functools
import http.server
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .ui_command_bus import now, state_root

HERE = Path(__file__).resolve().parent
VENDORED = HERE / "third_party" / "taste_skill"
RULES = HERE / "design_taste_rules.mjs"
NEEDED = ("scripts/draw.mjs", "scripts/assets.mjs", "scripts/lib/probe.mjs", "scripts/lib/rules.mjs", "library/directions.json")
UA = "Neyvia-design-pictures/1 (+https://github.com/bobthecomputer/Neyvia; via tasteskill assets)"
ID = re.compile(r"^(dir|pics|chk)-[0-9a-f]{12}$")
REF = r"^(openverse|commons|aic|met|archive|nasa):[^\s,]{1,200}$"
SECTORS = ["saas", "dev-tool", "ai-product", "consumer-app", "finance", "agency", "studio-portfolio", "personal-portfolio", "ecommerce",
           "physical-product", "fashion", "hospitality", "restaurant", "real-estate", "architecture", "event", "health", "education",
           "nonprofit", "culture", "music", "other"]
ROLES = ["intro", "features", "showcase", "how-it-works", "testimonial", "proof", "stats", "pricing", "faq", "cta", "about", "work",
         "gallery", "list", "contact", "footer", "services", "menu", "schedule", "lineup", "speakers", "rooms", "tickets", "booking", "team", "projects"]
TONES = ["quiet", "bold", "warm", "technical", "playful", "luxury", "editorial"]
HAVE = ["photography", "product-photo", "product-ui", "illustration", "video"]
HEIGHT = {1440: 900, 1280: 800, 1024: 768, 768: 1024, 390: 844, 375: 812}
THUMB_WIDTH = 500  # a Wikimedia standard thumbnail step (330, 500, 960, ...); other widths are refused there
THUMB_MAX = 3_000_000

DEFINITIONS = [
    ("design.directions",
     "Art direction for a public web page (landing, marketing, portfolio, product, one-pager; not app screens): proposes three "
     "researched directions for the brief from tasteskill's library of 247 studied sites, each with its idea, composition, "
     "hero, type, palette and section blueprints. Choose the one that can carry something only this subject has, then call "
     "again with direction=<id> (same seed) for the full sheet (sheetPath). No network. The chat shows the three as a card, "
     "where the person can ask for three more (read them with design.read).",
     {"brief": {"type": "string", "minLength": 1, "maxLength": 600, "description": "One line about the subject: who, where, what is special."},
      "sector": {"type": "string", "enum": SECTORS},
      "sections": {"type": "array", "items": {"type": "string", "enum": ROLES}, "maxItems": 12,
                   "description": "Section roles in the order of the page's argument; the hero is implied."},
      "tone": {"type": "string", "enum": TONES, "description": "Only when the brief clearly asks for one."},
      "have": {"type": "array", "items": {"type": "string", "enum": HAVE}, "maxItems": 5,
               "description": "Imagery the project really owns. Pictures found with design.pictures do not count."},
      "brand": {"type": "object", "additionalProperties": False, "description": "Values read from supplied client files.",
                "properties": {"ink": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
                               "paper": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
                               "display": {"type": "string", "maxLength": 100}, "text": {"type": "string", "maxLength": 100},
                               "logo": {"type": "string", "maxLength": 200}, "name": {"type": "string", "maxLength": 100}}},
      "keep": {"type": "array", "items": {"type": "string", "enum": ["palette", "type"]}, "maxItems": 2,
               "description": "The brand already fixes these; only the composition is dealt."},
      "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647, "description": "Reuse the seed of the first call when choosing."},
      "direction": {"type": "string", "pattern": "^[a-z0-9-]{1,60}$", "description": "The chosen direction id: deals its full sheet."}},
     ["brief", "sector"]),
    ("design.pictures",
     "Find real, openly licensed pictures of the subject's world (its street in old postcards, a map, its material, its trade "
     "in engravings, a museum object of its kind) in Openverse, Wikimedia Commons, the Art Institute of Chicago and the Met, or "
     "footage with video=true (Commons, Internet Archive, NASA). Safe licences by default (CC0, public domain, CC BY, CC BY-SA). "
     "Each result has a direct image URL, source page, size, creator, licence, a one-line credit and a thumbPath you can open "
     "to look at it. The chat shows them as a picture strip. Query in the subject's own words plus a medium: "
     "'ostend harbour postcard', 'azulejo tiles', 'botanical engraving fig'.",
     {"query": {"type": "string", "minLength": 1, "maxLength": 200},
      "video": {"type": "boolean", "description": "Search for footage instead of still pictures."},
      "source": {"type": "string", "pattern": "^[a-z,]{2,80}$", "description": "all (default), or comma-separated: openverse, commons, aic, met, museums; video: commons, archive, nasa."},
      "licence": {"type": "string", "enum": ["safe", "pd"], "description": "safe (default) or pd (public domain and CC0 only)."},
      "orientation": {"type": "string", "enum": ["landscape", "portrait", "square"]},
      "minWidth": {"type": "integer", "minimum": 0, "maximum": 8000},
      "limit": {"type": "integer", "minimum": 1, "maximum": 10, "description": "Results per source, default 4."},
      "project": {"type": "string", "maxLength": 400, "description": "Absolute project folder the pictures are for; the Claude Code mod fills this chat's folder."}},
     ["query"]),
    ("design.pictures.get",
     "Download chosen pictures or clips (refs from design.pictures) into the project, inside it only (default folder assets/), "
     "and record each one's title, creator, licence, source page and credit in <folder>/credits.json. A found picture shows "
     "the subject's world; never present it as the client's own product, room, dish, person or team.",
     {"refs": {"type": "array", "items": {"type": "string", "pattern": REF}, "minItems": 1, "maxItems": 12},
      "project": {"type": "string", "minLength": 1, "maxLength": 400, "description": "Absolute project folder; the Claude Code mod fills this chat's folder."},
      "to": {"type": "string", "minLength": 1, "maxLength": 200, "description": "Folder inside the project, relative; default assets."},
      "searchId": {"type": "string", "pattern": "^pics-[0-9a-f]{12}$", "description": "The search the refs came from, so the chat card shows them as used."}},
     ["refs", "project"]),
    ("design.pictures.credits",
     "Read the credits recorded for a project's downloaded pictures: the footer credit line (HTML), the list for the report, "
     "and any recorded file that is missing.",
     {"project": {"type": "string", "minLength": 1, "maxLength": 400},
      "to": {"type": "string", "minLength": 1, "maxLength": 200, "description": "Folder inside the project, relative; default assets."}},
     ["project"]),
    ("design.check",
     "Measure a public page at desktop, tablet and phone widths. Every finding has kind broken or unusual. "
     "Only unsilenced broken findings fail; unusual findings are mentioned once and never block. "
     "Use allow or brief.onPurpose to mark deliberate choices. Compare versions with taste.compare.",
     {"url": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "http(s) or file URL, or an absolute path to a local .html file."},
      "widths": {"type": "array", "items": {"type": "integer", "minimum": 320, "maximum": 2560}, "minItems": 1, "maxItems": 4},
      "brief": {"type": "object"},
      "allow": {"type": "array", "items": {"type": "string", "pattern": "^[a-z-]{2,40}$"}, "maxItems": 20,
                "description": "On-purpose check names; silenced findings are returned and never block."}},
     ["url"]),
    ("design.read",
     "Read a saved design.directions proposal, design.pictures search or design.check report by its id.",
     {"id": {"type": "string", "pattern": "^(dir|pics|chk)-[0-9a-f]{12}$"}},
     ["id"]),
    ("design.report",
     "Read a preview.taste report (the taste-report.json path it returned) for Neyvia's own screens: its gate (clear or "
     "blocked), the blocking findings, and for each screen whether it really rendered: no load error, text measured, and a "
     "screenshot whose bytes still match the report. A blank page has gate clear but rendered false. Reads only.",
     {"report": {"type": "string", "description": "The report path preview.taste returned."}},
     ["report"]),
]
PREVIEW_ARGS = {"id": {"type": "string", "pattern": "^pv-[0-9a-f]{12}$"},
                "device": {"type": "string", "enum": ["desktop", "phone"]},
                "colorScheme": {"type": "string", "enum": ["light", "dark"]},
                "readySelector": {"type": "string", "maxLength": 300}}
PREVIEW_REQUEST = {"requestId": {"type": "string", "minLength": 1, "maxLength": 120}}
DEFINITIONS.extend([
    ("design.preview.open", "Open the chat's owned local dev server as a persistent rendered visual workspace. For a page inside a larger checkout, pass its absolute project subfolder and start the dev server there. Returns preview id, hold and a fresh hydrated DOM capture. Keep the id and hold; observe pings it. Never substitutes fetched HTML. Late-hydrating apps can supply readySelector or __NEYVIA_PREVIEW_READY__.",
     {"sessionId": {"type": "string", "minLength": 1}, "url": {"type": "string", "minLength": 1},
      "project": {"type": "string", "minLength": 1}, **PREVIEW_REQUEST,
      **{key: value for key, value in PREVIEW_ARGS.items() if key != "id"}}, ["sessionId", "url"]),
    ("design.preview.observe", "Capture the persistent running page's rendered DOM and screenshot. References survive ordinary re-renders; ambiguous, removed or navigated refs refuse. Device/theme contexts have independent refs. This is a browser state, separate from a person's interactive iframe.",
     {**PREVIEW_ARGS, "hold": {"type": "string"}}, ["id"]),
    ("design.preview.action", "Click or fill a ref from observe, or reload the same owned page. Uses real browser input and returns a new verified render. Stale refs refuse without guessing. Reload invalidates document refs. Typing and clicking can change the previewed app's data.",
     {**PREVIEW_ARGS, **PREVIEW_REQUEST, "action": {"type": "string", "enum": ["click", "type", "reload"]},
      "ref": {"type": "string", "maxLength": 120}, "text": {"type": "string", "maxLength": 20000}}, ["id", "action"]),
    ("design.preview.image", "Inspect one loaded image, canvas or SVG independently of the page, by its ref. Returns integrity-bound cropped PNG path and dimensions. Open that path with your image viewer, or call perception.observe(layer='image', source={path: screenshot}) for the existing independent perception model's transcription. Alt text alone is not image inspection.",
     {**PREVIEW_ARGS, "ref": {"type": "string", "minLength": 1}}, ["id", "ref"]),
    ("design.preview.close", "Release only your hold on a visual workspace; another open UI keeps its hold.",
     {"id": PREVIEW_ARGS["id"], "hold": {"type": "string", "minLength": 1}, **PREVIEW_REQUEST}, ["id", "hold"]),
    ("design.review", "Start a background comparison of fresh rendered desktop/phone light/dark captures with reference images and the design manual, using the independent design critic. Poll op='status' until finished. Persist every round; only unsilenced broken findings block; taste is a proven pair comparison. Fix findings with your generation/editing tools, then start again until passed. Missing taste proof stays unsure and cannot block delivery.",
     {"id": PREVIEW_ARGS["id"], "brief": {"type": "string", "minLength": 1, "maxLength": 6000},
      "op": {"type": "string", "enum": ["start", "status"]},
      "references": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string", "maxLength": 500}},
      "rounds": {"type": "integer", "minimum": 1, "maximum": 8}}, ["id", "brief"]),
])
NAMES = frozenset(row[0] for row in DEFINITIONS)
MUTABILITY = {"design.directions": "none", "design.pictures": "read", "design.pictures.get": "artifact_write",
              "design.pictures.credits": "read", "design.check": "read", "design.read": "read",
              "design.report": "read", "design.preview.open": "artifact_write", "design.preview.observe": "read",
              "design.preview.action": "external_action", "design.preview.image": "read", "design.preview.close": "none",
              "design.review": "read"}


# ---------------------------------------------------------------- the skill and node

def skill_dir() -> Path:
    """The vendored copy, or NEYVIA_TASTE_SKILL_DIR when it points at a complete newer one."""
    override = str(os.environ.get("NEYVIA_TASTE_SKILL_DIR") or "").strip()
    if override:
        folder = Path(override).expanduser()
        missing = [name for name in NEEDED if not (folder / name).is_file()]
        if missing:
            raise ValueError("NEYVIA_TASTE_SKILL_DIR lacks " + ", ".join(missing))
        return folder.resolve()
    return VENDORED


def node_executable() -> str:
    found = shutil.which("node")
    if found:
        return found
    try:
        from .managed_node_runtime import MANAGED_NODE_VERSION, managed_runtime_root
        managed = managed_runtime_root() / f"node-v{MANAGED_NODE_VERSION}-win-x64" / ("node.exe" if os.name == "nt" else "bin/node")
        if managed.is_file():
            return str(managed)
    except Exception:  # noqa: BLE001 - a missing runtime is reported below
        pass
    raise RuntimeError("The design tools need Node.js 22 or newer on this PC (node was not found on PATH).")


def _run_node(args: list[str], *, cwd: Path, env: dict | None = None, timeout: int = 120, stdin: str | None = None) -> dict:
    """Run one node script hidden, bounded; the contracts replace this to stay offline."""
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    try:
        done = subprocess.run([node_executable(), *args], cwd=str(cwd), env={**os.environ, **(env or {})}, input=stdin or "",
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              **hidden_windows_subprocess_kwargs())
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{Path(args[0]).name} did not finish within {timeout} s") from exc
    return {"code": done.returncode, "stdout": done.stdout, "stderr": done.stderr}


def _script(name: str) -> str:
    return str(skill_dir() / "scripts" / name)


# ---------------------------------------------------------------- the store

def _store(root) -> Path:
    path = state_root(Path(root)) / ".agent_control" / "design_taste"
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


def read(root, identity) -> dict:
    if not isinstance(identity, str) or not ID.fullmatch(identity):
        raise ValueError("id must be dir-, pics- or chk- followed by 12 hex characters")
    path = _store(root) / f"{identity}.json"
    if not path.is_file():
        raise ValueError("No saved design record " + identity)
    return json.loads(path.read_text(encoding="utf-8"))


def _project(value, *, required=True) -> Path | None:
    if value in (None, ""):
        if required:
            raise ValueError("project is required: the absolute folder of the page being built")
        return None
    if not isinstance(value, str) or len(value) > 400:
        raise ValueError("project must be a folder path under 400 characters")
    path = Path(os.path.expandvars(value.strip())).expanduser()
    if not path.is_absolute():
        raise ValueError("project must be an absolute folder path")
    if not path.is_dir():
        raise ValueError("project must be an existing folder")
    return path.resolve()


def _inside(project: Path, to) -> Path:
    """The target folder for downloads: relative, no '..', no link on the way, and inside the project once resolved."""
    to = "assets" if to in (None, "") else to
    if not isinstance(to, str) or len(to) > 200:
        raise ValueError("to must be a relative folder inside the project")
    raw = to.replace("\\", "/").strip()
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw) or any(part in {"..", ""} for part in raw.rstrip("/").split("/")):
        raise ValueError("to must be a relative folder inside the project, without '..'")
    target = project.joinpath(*raw.rstrip("/").split("/"))
    step = project
    for part in raw.rstrip("/").split("/"):
        step = step / part
        if step.is_symlink() or (hasattr(step, "is_junction") and step.is_junction()):
            raise ValueError("to must not pass through a link or junction")
    if os.path.commonpath([str(target.resolve()), str(project)]) != str(project):
        raise ValueError("to resolves outside the project")
    return target


def _known_args(args: dict, name: str) -> dict:
    allowed = next(row[2] for row in DEFINITIONS if row[0] == name)
    unknown = sorted(set(args) - set(allowed))
    if unknown:
        raise ValueError("Unknown field(s) for neyvia." + name + ": " + ", ".join(unknown))
    return args


# ---------------------------------------------------------------- design.directions

def _sentences(text, count=2, limit=420) -> str:
    parts = re.split(r"(?<=\.)\s", str(text or "").strip())
    out = " ".join(parts[:count]).strip()
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


def _face(face) -> dict | None:
    if not isinstance(face, dict):
        return None
    return {"family": face.get("family"), "weights": face.get("weights"), "settings": _sentences(face.get("settings"), 1, 200)}


def apply_brand(sheet: dict, brand: dict) -> dict:
    if brand:
        sheet["brand"] = dict(brand)
        palette = sheet.get("palette") or {}
        kind = sheet.get("type") or {}
        for key, field in (("paper", "bg"), ("ink", "ink")):
            if brand.get(key):
                palette[field] = brand[key]
        for field in ("display", "text"):
            if brand.get(field):
                kind[field] = {"family": brand[field]}
        sheet.update(palette=palette, type=kind)
    return sheet


def compact_sheet(sheet: dict, *, full: bool) -> dict:
    """The parts of a dealt sheet an agent decides with (full=True keeps whole blueprints for building)."""
    d, hero, kind, pal, photos = (sheet.get(key) or {} for key in ("direction", "hero", "type", "palette", "photos"))
    blue = (lambda text: str(text or "")) if full else (lambda text: _sentences(text, 1, 260))
    row = {
        "id": d.get("id"), "name": d.get("name"),
        "idea": d.get("idea") if full else _sentences(d.get("idea")),
        "composition": d.get("composition") if full else _sentences(d.get("composition")),
        "needs": d.get("needs") or [], "richness": d.get("richness"), "bold": "bold" in (d.get("tones") or []),
        "hero": {"name": hero.get("name"), "blueprint": blue(hero.get("blueprint")), **({"mobile": hero.get("mobile"), "headline": hero.get("headline")} if full else {})},
        "type": {"name": kind.get("name"), "display": _face(kind.get("display")), "text": _face(kind.get("text")), "links": kind.get("links") or [],
                 **({"scale": kind.get("scale"), "note": kind.get("note")} if full else {})},
        "palette": {key: pal.get(key) for key in ("name", "bg", "surface", "ink", "muted", "accent", "accentInk", "fields")} | ({"note": pal.get("note")} if full else {}),
        "photos": {"set": photos.get("title") or photos.get("set"), "note": photos.get("note"), "use": sheet.get("imagery")},
        "motion": (sheet.get("motion") or {}).get("name"),
        "sections": [{"role": s.get("role"), "name": s.get("name"), "shape": s.get("shape"), "blueprint": blue(s.get("blueprint")),
                      **({"mobile": s.get("mobile")} if full else {})} for s in sheet.get("sections") or []],
        "allow": sheet.get("allow") or [],
    }
    row["references"] = [{"name": r.get("name"), "url": r.get("url"), "idea": _sentences(r.get("idea"), 1, 240)}
                         for r in (sheet.get("references") or [])[:4]]
    if full:
        row["pitfalls"] = d.get("pitfalls")
        row["motionPlan"] = sheet.get("motion")
    if sheet.get("brand"):
        row["brand"] = sheet["brand"]
    return row


def _draw_args(args: dict, seed: int) -> list[str]:
    out = ["--sector", args["sector"], "--brief", args["brief"], "--seed", str(seed)]
    for key in ("sections", "have", "keep", "avoid"):
        if args.get(key):
            out += ["--" + key, ",".join(args[key])]
    if args.get("tone"):
        out += ["--tone", args["tone"]]
    return out


# ---------------------------------------------------------------- the brief's job (task first, facts, client name)

_QUOTED = re.compile(r"(?<![A-Za-z])[\"\u201c\u2018']([^\"\u201c\u201d\u2018\u2019']{3,60}?)[\"\u201d\u2019'](?![A-Za-z])")
_FACTS = re.compile(r"[£$€]\s?\d[\d,.]*(?:p\b)?|\b\d{1,2}:\d{2}\b|\b\d+p\b|"
                    r"\b\d[\d,.]*\s?(?:mm|cm|m²|km|kg|ml|nm|lumens|°C|%)(?![a-z])|"
                    r"\b\d{1,3}(?:,\d{3})+\b|\b\d{2,}\b|\S+@\S+\.\w+")
_TOOL_WORDS = re.compile(r"\b(?:app|web app|tool|notebook|logbook|log|diary|tracker|rota|board|booking|book|reserve|hold|"
                         r"order(?:ing)?|check[- ]?in|pledge|handover|planner|timer|configurator|calculator|quiz|"
                         r"course|screens?|phone[- ]first|mobile[- ]first)\b", re.I)
_PAGE_WORDS = re.compile(r"\b(?:microsite|site|website|pages?|essay|programme|program|lookbook|portfolio|catalogue|"
                         r"release|collection|gallery|story|stories)\b", re.I)


def brief_job(brief: str, client: str = "") -> dict:
    """What the page is for, read from the brief alone: a task tool or a public page, the journey, the named screens,
    the literal facts the brief asks to show, and the client's own name. The builder's look checks the facts."""
    text = str(brief or "")
    task = len(_TOOL_WORDS.findall(text)) > len(_PAGE_WORDS.findall(text))
    sentences = re.split(r"(?<=[.!?])\s+", text)
    journey = next((s for s in sentences if re.search(r"\bjourney\b", s, re.I)), "")
    screens = next((m.group(1).strip() for m in [re.search(r"\b(?:Screens|Sections|Pages)\s*:\s*([^.]+)", text)] if m), "")
    facts, seen = [], set()
    for token in [*_QUOTED.findall(text), *(m.group(0) for m in _FACTS.finditer(text))]:
        token = token.strip().rstrip(".,;:)")
        key = token.lower()
        if token and key not in seen:
            seen.add(key)
            facts.append(token)
    job = {
        "kind": "task" if task else "page",
        "journey": journey,
        "screens": screens,
        "mustShow": facts[:24],
        "client": client or None,
        "firstScreen": ("At 390 x 844 and at 1440 x 900 the first screen holds the client's mark and name, the facts the "
                        "person needs to act, and the first control of the journey. No poster intro before the working "
                        "surface: the direction's voice (type, colour, motif) dresses the working surface itself."
                        if task else
                        "The first screen names the subject in the direction's voice and shows where the brief's "
                        "interaction starts: its first control, or the facts it is about with an obvious way in. On the "
                        "phone the hero may lead, but the interaction begins within the first screen and a half."),
        "adherence": ("Use the client's name exactly" + (f" ({client})" if client else "") + ". Build every page or screen "
                      "the brief names, with its facts in the brief's own words and numbers. Every step of the journey "
                      "works offline and survives a reload where the brief asks. Where a static site cannot really do "
                      "something (a download, a payment, a message), design the real interface and complete the action "
                      "locally with an honest note, never an apology in place of the feature."),
        "pages": ("Each page carries its own content; repeat only the client's mark, navigation and footer."),
    }
    if task:
        job["boldOnTask"] = ("The bold option spends its boldness on the working surface: the key number, the choice or the "
                             "board set at poster scale (the amount being pledged is the headline; the choices are the masthead).")
    return job


def directions(root, args: dict, *, avoid=(), after: str = "") -> dict:
    """Propose three directions (or, with direction, the chosen one in full). ``avoid`` (the card's Propose three more)
    leaves out directions already proposed; ``after`` names the proposal this one follows."""
    _known_args(args, "design.directions")
    brief = str(args.get("brief") or "").strip()
    if not brief or len(brief) > 600:
        raise ValueError("brief is required: one line about the subject (600 characters at most)")
    if args.get("sector") not in SECTORS:
        raise ValueError("sector must be one of " + ", ".join(SECTORS))
    brand = args.get("brand") or {}
    keep = set(args.get("keep") or [])
    if brand.get("ink") and brand.get("paper"):
        keep.add("palette")
    if brand.get("display") and brand.get("text"):
        keep.add("type")
    args = {**args, "brief": brief, "keep": sorted(keep), **({"avoid": sorted(set(avoid))} if avoid else {})}
    seed = int(args["seed"]) if args.get("seed") is not None else secrets.randbelow(2_000_000_000)
    store = _store(root)
    history = store / "history.json"
    identity = _new_id("dir")
    draw = _script("draw.mjs")
    base = _draw_args(args, seed)
    record = {"id": identity, "kind": "directions", "createdAt": now(), "seed": seed,
              "input": {key: args.get(key) for key in ("brief", "sector", "sections", "tone", "have", "keep", "brand")},
              **({"avoided": args["avoid"], "after": after} if avoid else {})}
    chosen = args.get("direction")
    job = brief_job(brief, brand.get("name") or "")
    fitted = lambda row: {**row, "job": {k: v for k, v in job.items() if k != "boldOnTask" or row.get("bold")}}
    if chosen:
        folder = store / identity
        folder.mkdir(parents=True, exist_ok=True)
        dealt = _run_node([draw, *base, "--direction", chosen, "--out", str(folder)], cwd=folder, env={"TASTE_SKILL_HISTORY": str(history)})
        sheet_json = folder / "direction.json"
        if dealt["code"] or not sheet_json.is_file():
            raise ValueError((dealt["stderr"] or dealt["stdout"]).strip()[:600] or "The direction could not be read from the library")
        sheet_md = folder / "direction.md"
        notes = "\n".join(f"- {k}: {v}" for k, v in brand.items())
        sheet_md.write_text(dealt["stdout"] + ("\n## Client files\n" + notes + "\n" if notes else ""), encoding="utf-8")
        sheet = apply_brand(json.loads(sheet_json.read_text(encoding="utf-8")), brand)
        if brand:
            sheet_json.write_text(json.dumps(sheet, indent=2, ensure_ascii=False), encoding="utf-8")
        record.update(chosen=fitted(compact_sheet(sheet, full=True)), sheetPath=str(sheet_md), sheetJsonPath=str(sheet_json),
                      options=[fitted(compact_sheet(sheet, full=False))])
    else:
        with tempfile.TemporaryDirectory(prefix="neyvia-design-deal-") as scratch:
            scratch = Path(scratch)
            preview_history = scratch / "history.json"
            if history.is_file():  # previews read recent history (fresh directions) but never add to it
                shutil.copyfile(history, preview_history)
            env = {"TASTE_SKILL_HISTORY": str(preview_history)}
            dealt = _run_node([draw, *base, "--options", "3"], cwd=scratch, env=env)
            if dealt["code"]:
                raise ValueError((dealt["stderr"] or dealt["stdout"]).strip()[:600] or "No directions could be proposed")
            ids = re.findall(r"^## `([a-z0-9-]+)`", dealt["stdout"], re.M)
            if avoid and not ids:
                raise ValueError("Every direction the library has for this brief was already proposed")
            if len(ids) < (1 if avoid else 2):
                raise ValueError("The draw returned no directions to choose from")
            options = []
            for position, direction in enumerate(ids):
                out = scratch / f"option-{position}"
                sheet_run = _run_node([draw, *base, "--direction", direction, "--out", str(out)], cwd=scratch, env=env)
                if sheet_run["code"] or not (out / "direction.json").is_file():
                    raise ValueError((sheet_run["stderr"] or sheet_run["stdout"]).strip()[:600] or "A direction could not be read from the library")
                sheet = apply_brand(json.loads((out / "direction.json").read_text(encoding="utf-8")), brand)
                row = fitted(compact_sheet(sheet, full=False))
                block = dealt["stdout"].split(f"## `{direction}`", 1)[1].split("\n## ", 1)[0]
                row["needsPictures"] = "Needs: many pictures" in block
                row["chooseArguments"] = {key: value for key, value in record["input"].items() if value}
                row["chooseArguments"].update(seed=seed, direction=direction)
                options.append(row)
        record["options"] = options
        if avoid:  # the library has fewer directions for this kind of page than were asked for: say so, never repeat one
            record["exhausted"] = len(options) < 3
    path = _save(root, record)
    result = {"ok": True, "dealId": identity, "seed": seed, "recordPath": str(path)}
    if chosen:
        result.update(chosen=record["chosen"], sheetPath=record["sheetPath"],
                      next="Adopt the sheet. Fill 'On this page, <something only this subject has> becomes <the device>', then find pictures with design.pictures.")
    else:
        result.update(options=record["options"],
                      next=f"Choose the direction that carries the subject's inventory. Call design.directions with its chooseArguments to retain brand files, section roles and seed={seed}.")
    return result


# ---------------------------------------------------------------- design.pictures

QS = re.compile(r"(?:(?<!\s)\s+)?\b(?:title|label)\s+QS:.*$", re.S)
WIKI_THUMB = re.compile(r"^(https://(?:upload|thumb)\.wikimedia\.org/wikipedia/commons/thumb/.+?/)(?:lossy-page\d+-)?\d+px-(-?)([^/]+)$")
WIKI_ORIGINAL = re.compile(r"^https://upload\.wikimedia\.org/wikipedia/commons/([0-9a-f])/([0-9a-f]{2})/([^/?#]+)$")
AIC = re.compile(r"^(https://www\.artic\.edu/iiif/2/[^/]+)/full/\d+,/0/default\.jpg$")


def clean_title(title) -> str:
    text = QS.sub("", str(title or "")).strip()
    text = re.sub(r"^(?:Dutch|French|German|English|Italian|Spanish|Portuguese):\s+", "", text)
    return re.sub(r"\s+", " ", text)[:160] or "Untitled"


def thumb_url(item: dict) -> str | None:
    """A small rendition the source really serves: Wikimedia's 500 px step, the IIIF 500 px width, the Met's small image."""
    image = str(item.get("poster") if item.get("media") == "video" else item.get("image") or "")
    if item.get("media") != "video" and item.get("smaller"):
        return item["smaller"]
    match = WIKI_THUMB.match(image)
    if match:
        prefix, dash, name = match.groups()
        if "lossy-page" in image or image.endswith((".tif.jpg", ".tiff.jpg", ".pdf.jpg")):
            return image  # paged originals keep the rendition the API chose
        return f"{prefix}{THUMB_WIDTH}px-{dash}{name}"
    match = WIKI_ORIGINAL.match(image)
    if match and (item.get("imageWidth") or 0) > THUMB_WIDTH:
        a, ab, name = match.groups()
        return f"https://upload.wikimedia.org/wikipedia/commons/thumb/{a}/{ab}/{name}/{THUMB_WIDTH}px-{name}"
    match = AIC.match(image)
    if match:
        return f"{match.group(1)}/full/{THUMB_WIDTH},/0/default.jpg"
    return image or None


def _slug(text) -> str:
    """assets.mjs's file stem rule: ASCII words joined by '-', seven words and 60 characters at most."""
    plain = "".join(ch for ch in unicodedata.normalize("NFKD", str(text or "")) if not unicodedata.combining(ch)).lower()
    words = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
    return "-".join(words.split("-")[:7])[:60].rstrip("-")


def credit_line(row: dict) -> str:
    """The upstream credit format, from the cleaned title."""
    creator = row.get("creator") or ""
    by = f" by {creator[:60]}" if creator and not re.match(r"^(unknown|anonymous)\b", creator, re.I) else ""
    date = f", {str(row['date'])[:30]}" if row.get("source") in {"aic", "met"} and row.get("date") else ""
    title = row["title"] if len(row["title"]) <= 90 else row["title"][:89].rstrip(" ,;:.-") + "…"
    return f'"{title}"{by}{date}, {row.get("licence") or "licence on the source page"}, via {row.get("via") or row.get("source")}'


def normalise(payload: dict) -> dict:
    """assets.mjs --json -> the compact rows the agent and the chat strip use."""
    rows, failed = [], []
    for source in payload.get("sources") or []:
        if source.get("error"):
            failed.append({"source": source.get("name") or source.get("source"), "error": str(source["error"])[:200]})
        for item in source.get("items") or []:
            if item.get("license") not in {"cc0", "pd", "by", "by-sa"}:  # Neyvia never offers non-commercial or no-derivative pictures
                continue
            row = {
                "ref": item["ref"], "source": item.get("source"), "media": item.get("media") or "image", "via": item.get("via") or "",
                "title": clean_title(item.get("title")), "creator": re.sub(r"\s+", " ", str(item.get("creator") or ""))[:120],
                "date": item.get("date"), "kind": item.get("kind"),
                "licence": item.get("licenseLabel") or "", "licenceCode": item.get("license"), "licenceUrl": item.get("licenseUrl"),
                "creditRequired": bool(item.get("creditRequired")), "page": item.get("page"),
                "image": item.get("image"), "thumb": thumb_url(item),
                "width": item.get("imageWidth"), "height": item.get("imageHeight"),
                "fullWidth": item.get("width"), "fullHeight": item.get("height"), "bytes": item.get("bytes"),
                "duration": item.get("duration"), "notes": [str(note)[:240] for note in (item.get("notes") or [])][:4],
            }
            row["credit"] = credit_line(row)
            rows.append(row)
    return {"items": rows, "failed": failed}


def _fetch(url: str, timeout: float = 10.0) -> bytes:
    """One thumbnail. The Art Institute's image server answers only clients that name themselves in AIC-User-Agent."""
    request = urllib.request.Request(url, headers={"User-Agent": UA, "AIC-User-Agent": UA, "Accept": "image/*"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - https URLs from the search result
        kind = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if not kind.startswith("image/") or kind == "image/svg+xml":
            raise ValueError("not a raster image: " + (kind or "no type"))
        data = response.read(THUMB_MAX + 1)
    if len(data) > THUMB_MAX:
        raise ValueError("thumbnail too large")
    return data


def _thumbs(root, identity: str, rows: list[dict]) -> None:
    folder = _store(root) / "thumbs" / identity
    folder.mkdir(parents=True, exist_ok=True)

    def one(pair):
        index, row = pair
        url = row.get("thumb")
        if not url or not str(url).startswith("https://"):
            return
        try:
            data = _fetch(url)
        except Exception as exc:  # noqa: BLE001 - a missing thumbnail is shown as such, never fails the search
            row["thumbError"] = str(exc)[:120]
            return
        ext = "png" if data[:4] == b"\x89PNG" else "webp" if data[8:12] == b"WEBP" else "gif" if data[:3] == b"GIF" else "jpg"
        path = folder / f"{index:02d}.{ext}"
        path.write_bytes(data)
        row["thumbPath"] = str(path)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(one, enumerate(rows)))


def pictures(root, args: dict) -> dict:
    _known_args(args, "design.pictures")
    query = str(args.get("query") or "").strip()
    if not query or len(query) > 200:
        raise ValueError("query is required (200 characters at most)")
    project = _project(args.get("project"), required=False)
    video = bool(args.get("video"))
    limit = int(args.get("limit") or 4)
    if not 1 <= limit <= 10:
        raise ValueError("limit is 1 to 10")
    command = [_script("assets.mjs"), query, "--json", "--limit", str(limit)]
    if video:
        command.append("--video")
    if args.get("source"):
        if not re.fullmatch(r"[a-z,]{2,80}", str(args["source"])):
            raise ValueError("source is all or a comma-separated list of source names")
        command += ["--source", args["source"]]
    if args.get("licence"):
        if args["licence"] not in {"safe", "pd"}:
            raise ValueError("licence is safe or pd")
        command += ["--license", args["licence"]]
    if args.get("orientation"):
        command += ["--orientation", str(args["orientation"])]
    if args.get("minWidth") is not None:
        command += ["--min-width", str(int(args["minWidth"]))]
    with tempfile.TemporaryDirectory(prefix="neyvia-design-search-") as scratch:
        done = _run_node(command, cwd=Path(scratch), timeout=150)
    text = done["stdout"].strip()
    try:
        payload = json.loads(text[text.index("{"):]) if "{" in text else None
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise RuntimeError("The picture search gave no result: " + (done["stderr"] or done["stdout"]).strip()[-400:])
    found = normalise(payload)
    identity = _new_id("pics")
    _thumbs(root, identity, found["items"])
    record = {"id": identity, "kind": "pictures", "createdAt": now(), "query": query, "media": "video" if video else "image",
              "project": str(project) if project else None, "to": "assets", "count": len(found["items"]),
              "items": found["items"], "failed": found["failed"], "used": {}}
    path = _save(root, record)
    rows = [{key: row.get(key) for key in ("ref", "media", "title", "creator", "date", "licence", "creditRequired", "credit", "page",
                                            "image", "width", "height", "duration", "thumbPath", "notes") if row.get(key) not in (None, [], "")}
            for row in found["items"]]
    return {"searchId": identity, "ok": True, "query": query, "media": record["media"], "count": len(rows), "items": rows,
            "failedSources": found["failed"], "recordPath": str(path),
            "next": ("Look at the thumbPath files before choosing. Then design.pictures.get(refs, project) downloads the chosen ones "
                     "with their credits." if rows else
                     "Nothing usable: use fewer words, the place's own name for things, a medium ('postcard', 'old map', 'engraving') "
                     "or a decade. If nothing honest exists, draw it from the subject.")}


# ---------------------------------------------------------------- design.pictures.get / credits

def _credits_file(target: Path) -> Path:
    return target / "credits.json"


def _read_credits(target: Path) -> list[dict]:
    try:
        rows = json.loads(_credits_file(target).read_text(encoding="utf-8"))
        return rows if isinstance(rows, list) else []
    except (OSError, ValueError):
        return []


def get(root, args: dict) -> dict:
    _known_args(args, "design.pictures.get")
    refs = args.get("refs")
    if not isinstance(refs, list) or not 1 <= len(refs) <= 12 or not all(isinstance(r, str) and re.fullmatch(REF, r) for r in refs):
        raise ValueError("refs must be 1 to 12 refs as design.pictures returns them (openverse:<id>, commons:<id>, aic:<id>, ...)")
    project = _project(args.get("project"))
    target = _inside(project, args.get("to"))
    relative = target.relative_to(project).as_posix()
    done = _run_node([_script("assets.mjs"), "--get", ",".join(refs), "--to", relative], cwd=project, timeout=600)
    failures = {m.group(1): m.group(2).strip() for m in re.finditer(r"^Could not get (\S+): (.+)$", done["stderr"], re.M)}
    credits = _read_credits(target)
    by_ref = {row.get("ref"): row for row in credits}
    saved, changed = [], False
    for ref in refs:
        row = by_ref.get(ref)
        if ref in failures or row is None:
            continue
        file = (project / str(row.get("file") or "")).resolve()
        if os.path.commonpath([str(file), str(target.resolve())]) != str(target.resolve()) or not file.is_file():
            failures[ref] = "the download was not found inside " + relative
            continue
        title = clean_title(row.get("title"))
        if title != row.get("title"):
            row["title"] = title
            stem = _slug(title)  # upstream named the file after the raw title, label junk included
            renamed = file.with_name(stem + file.suffix) if stem else file
            if (row.get("media") or "image") == "image" and renamed != file and not renamed.exists():
                file = file.rename(renamed)
                row["file"] = file.relative_to(project).as_posix()
            row["credit"] = credit_line({"title": title, "creator": row.get("creator"), "date": row.get("date"),
                                         "source": ref.split(":", 1)[0], "licence": row.get("license"), "via": row.get("via")})
            changed = True
        saved.append({"ref": ref, "file": file.relative_to(project).as_posix(), "path": str(file), "media": row.get("media") or "image",
                      "width": row.get("width"), "height": row.get("height"), "bytes": row.get("bytes"), "licence": row.get("license"),
                      "creditRequired": row.get("creditRequired"), "credit": row.get("credit"), "page": row.get("page"),
                      **({"poster": row["poster"]} if row.get("poster") else {}), "notes": row.get("notes") or []})
    for ref in refs:
        if ref not in failures and not any(s["ref"] == ref for s in saved):
            failures[ref] = (done["stderr"] or done["stdout"]).strip()[-300:] or "not downloaded"
    if changed:
        _credits_file(target).write_text(json.dumps(credits, ensure_ascii=False, indent=1), encoding="utf-8")
    search = args.get("searchId")
    if search and saved:
        try:
            record = read(root, search)
            record.setdefault("used", {}).update({row["ref"]: {"file": row["file"], "project": str(project)} for row in saved})
            _save(root, record)
        except ValueError:
            pass
    return {"ok": bool(saved), "saved": saved, "failed": [{"ref": ref, "error": why[:300]} for ref, why in failures.items()],
            "creditsFile": str(_credits_file(target)),
            "next": "Credit every picture on the page (design.pictures.credits prints the footer line) and list them in the report."}


def _esc(text) -> str:
    return str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def credits(root, args: dict) -> dict:
    _known_args(args, "design.pictures.credits")
    project = _project(args.get("project"))
    target = _inside(project, args.get("to"))
    rows, seen, missing = [], set(), []
    for row in _read_credits(target):
        if row.get("ref") in seen:
            continue
        seen.add(row.get("ref"))
        (rows if (project / str(row.get("file") or "")).is_file() else missing).append(row)

    def html(row):
        creator = row.get("creator") or ""
        by = f" by {_esc(creator[:60])}" if creator and not re.match(r"^(unknown|anonymous)\b", creator, re.I) else ""
        lic = f'<a href="{_esc(row.get("licenseUrl"))}">{_esc(row.get("license"))}</a>' if row.get("licenseUrl") else _esc(row.get("license"))
        return f'<a href="{_esc(row.get("page"))}">“{_esc(str(row.get("title") or "")[:90])}”</a>{by}, {lic}, via {_esc(row.get("via"))}'

    kinds = {row.get("media") or "image" for row in rows}
    label = "Pictures and footage" if len(kinds) > 1 else "Footage" if kinds == {"video"} else "Pictures"
    return {"ok": True, "count": len(rows), "credits": [{key: row.get(key) for key in ("file", "ref", "title", "creator", "license", "page", "via", "credit", "creditRequired", "media")} for row in rows],
            "missing": [row.get("file") for row in missing],
            "footerHtml": f'<p class="credits">{label}: ' + "; ".join(html(row) for row in rows) + ".</p>" if rows else "",
            "report": [f"- {row.get('file')}: {row.get('credit')}. {row.get('page')}" for row in rows]}


# ---------------------------------------------------------------- design.check

MOTION_RECORDER = r"""(() => {
  const seen = new WeakSet(); const c = { elements: 0, css: 0, transitions: 0, scripted: 0 };
  const note = (t, k) => { if (!(t instanceof Element) || seen.has(t)) return; seen.add(t); c.elements++; c[k]++; };
  addEventListener('animationstart', (e) => note(e.target, 'css'), true);
  addEventListener('transitionrun', (e) => note(e.target, 'transitions'), true);
  const watch = () => new MutationObserver((list) => { for (const m of list) { const s = m.target.getAttribute && m.target.getAttribute('style') || ''; if (/transform|translate|opacity|scale|rotate|clip-path/.test(s)) note(m.target, 'scripted'); } })
    .observe(document.documentElement, { attributes: true, attributeFilter: ['style'], subtree: true });
  if (document.documentElement) watch(); else addEventListener('DOMContentLoaded', watch);
  window.__motionSample = () => { for (const a of document.getAnimations ? document.getAnimations() : []) { const t = a.effect && a.effect.target; if (t) note(t, a.constructor && a.constructor.name === 'CSSTransition' ? 'transitions' : 'css'); } };
  window.__motion = () => { window.__motionSample(); const v = [...document.querySelectorAll('video')]; return { ...c, videos: v.length, playingVideos: v.filter((x) => x.autoplay || !x.paused).length }; };
})();"""


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, refusal=None, **kwargs):
        self.refusal = refusal
        super().__init__(*args, **kwargs)  # answers the request

    def send_head(self):
        # A link in the folder may lead out of it, and the browser sees only this server's address.
        if self.refusal and self.refusal(Path(self.translate_path(self.path)).as_uri()):
            self.send_error(403)
            return None
        return super().send_head()

    def log_message(self, *args):  # noqa: D401 - a throwaway loopback server for one check
        pass


class _QuietServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):  # the browser closing a connection early is not an error here
        pass


@functools.lru_cache(maxsize=4)
def _sources(skill: str, rules_mtime: float) -> dict:
    done = _run_node([str(RULES), skill, "sources"], cwd=HERE, timeout=60)
    if done["code"]:
        raise RuntimeError("The inspector rules did not load: " + done["stderr"][-400:])
    return json.loads(done["stdout"])


def _target(url: str):
    """(url to open, local server or None). A local file is served from its folder over 127.0.0.1, like the inspector does."""
    text = str(url or "").strip()
    scheme = urllib.parse.urlparse(text).scheme.lower()
    if scheme in {"http", "https"}:
        return text, None
    if scheme == "file":
        path = Path(urllib.request.url2pathname(urllib.parse.urlparse(text).path))
    elif re.match(r"^[A-Za-z]:[\\/]", text) or text.startswith(("/", "\\\\")):
        path = Path(text)
    else:
        raise ValueError("url must be http(s), file, or an absolute path to a local .html file")
    if not path.is_file() or path.suffix.lower() not in {".html", ".htm"}:
        raise ValueError("No local .html file at " + str(path))
    from .local_browser_authority import current_page_rule
    handler = functools.partial(_Quiet, directory=str(path.parent), refusal=current_page_rule())
    # Inside the gate the page server takes its assigned port; everywhere else any free one.
    server = _QuietServer(("127.0.0.1", int(os.environ.get("NEYVIA_REVIEW_PAGE_PORT") or 0)), handler)
    threading.Thread(target=server.serve_forever, name="design-check-serve", daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/{urllib.parse.quote(path.name)}", server


def _render(url: str, width: int, sources: dict, out: Path, name: str) -> dict:
    """One width in Neyvia's headless renderer: the first screen, each further screen, measured as the inspector does."""
    from .chromium_review import chromium_review_page
    height = HEIGHT.get(width, round(width * 0.625))
    shots = []
    with chromium_review_page(width=width, height=height) as page:
        page._send("Emulation.setScrollbarsHidden", {"hidden": True})
        page._send("Page.addScriptToEvaluateOnNewDocument", {"source": MOTION_RECORDER})
        status = page.goto(url, timeout=30000)
        if status is not None and status >= 400:
            raise RuntimeError(f"HTTP {status}: the page did not load")
        page.evaluate("document.fonts.ready.then(() => true)")
        page.wait_for_timeout(1400)  # the load choreography finishes before the first screen is judged
        fold = out / f"{name}-01.png"
        page.screenshot(path=str(fold))
        shots.append(str(fold))
        metrics = page.evaluate(f"({sources['probe']})()")
        frames = [page.evaluate(f"({sources['frame']})()")]
        screens = min(11, max(0, -(-int(metrics["page"]["height"]) // height) - 1))
        for index in range(1, screens + 1):
            page.evaluate(f"window.scrollTo({{top: {index * height}, behavior: 'instant'}})")
            page._send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": width // 2, "y": height // 2, "deltaX": 0, "deltaY": 2})
            page.wait_for_timeout(650)
            shot = out / f"{name}-{index + 1:02d}.png"
            page.screenshot(path=str(shot))
            shots.append(str(shot))
            frames.append(page.evaluate(f"({sources['frame']})()"))
            page.evaluate("window.__motionSample && window.__motionSample()")
        motion = page.evaluate("window.__motion ? window.__motion() : null")
        page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
        page.wait_for_timeout(350)
        after = page.evaluate(f"({sources['probe']})()")
    chosen = after if len(after.get("headings") or []) >= len(metrics.get("headings") or []) else metrics
    return {"width": width, "metrics": chosen, "frames": frames, "motion": motion, "screenshots": shots}


def _summary(metrics: dict) -> dict:
    hero = metrics.get("hero") or {}
    kind = metrics.get("type") or {}
    page = metrics.get("page") or {}
    return {"hero": {key: hero.get(key) for key in ("text", "words", "lines", "size", "vw", "font")} if hero else None,
            "typefaces": [f"{row.get('family')} {round((row.get('share') or 0) * 100)}%" for row in kind.get("families") or [] if (row.get("share") or 0) >= 0.02],
            "sizes": kind.get("sizes"), "screens": page.get("screens"), "words": page.get("words"),
            "pictures": page.get("realPictures"), "videos": page.get("videoCount"),
            "repetition": metrics.get("repetition"), "firstScreen": metrics.get("firstScreen"),
            "composition": {"heroAlignment": hero.get("align"), "heroPosition": hero.get("position"),
                            "heroWidth": hero.get("widthRatio"), "heroMedia": metrics.get("heroMedia"),
                            "cardRows": len((metrics.get("surfaces") or {}).get("cardRows") or []),
                            "background": (metrics.get("color") or {}).get("bodyBg")}}


def check(root, args: dict) -> dict:
    _known_args(args, "design.check")
    widths = [int(w) for w in (args.get("widths") or [1440, 768, 390])]
    if not 1 <= len(widths) <= 4 or any(not 320 <= w <= 2560 for w in widths):
        raise ValueError("widths are 1 to 4 numbers from 320 to 2560")
    allow = [str(rule) for rule in [*(args.get("allow") or []), *((args.get("brief") or {}).get("onPurpose") or [])]]
    skill = skill_dir()
    sources = _sources(str(skill), RULES.stat().st_mtime)
    identity = _new_id("chk")
    out = _store(root) / identity
    out.mkdir(parents=True, exist_ok=True)
    url, server = _target(args.get("url"))
    viewports, errors = [], []
    try:
        for width in widths:
            name = "desktop" if width >= 1100 else "tablet" if width >= 600 else "phone"
            try:
                viewports.append(_render(url, width, sources, out, f"{name}-{width}"))
            except Exception as exc:  # noqa: BLE001 - say which width could not be measured
                errors.append({"width": width, "error": f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}" if str(exc) else type(exc).__name__})
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
    if not viewports:
        raise RuntimeError("The page could not be measured: " + "; ".join(e["error"] for e in errors))
    judged = _run_node([str(RULES), str(skill), "judge"], cwd=HERE, timeout=60,
                       stdin=json.dumps({"allow": allow, "viewports": [{k: v[k] for k in ("width", "metrics", "frames", "motion")} for v in viewports]}))
    if judged["code"]:
        raise RuntimeError("The inspector rules failed: " + judged["stderr"][-400:])
    findings = json.loads(judged["stdout"])["findings"]
    from .creative_guard import findings as classify_findings, blocks
    findings = classify_findings(findings, allow)
    from .creative_guard import mention_once
    all_findings = findings
    findings = mention_once(findings, 'design-check:' + str((args.get('brief') or {}).get('id') or args.get('url')), root=root)
    fails = sum(blocks(f) and f.get('level') == 'FAIL' for f in findings)
    record = {"id": identity, "kind": "check", "createdAt": now(), "url": str(args.get("url")), "widths": widths, "allow": allow,
              "ok": fails == 0 and not errors, "fails": fails, "warns": sum(1 for f in findings if f.get("level") == "WARN"),
              "findings": findings, "observedFindings": all_findings, "errors": errors,
              "measured": {str(v["width"]): _summary(v["metrics"]) for v in viewports},
              "screenshots": {str(v["width"]): v["screenshots"] for v in viewports}, "skill": "vendored" if skill == VENDORED else str(skill)}
    path = _save(root, record)
    return {"checkId": identity, **{key: record[key] for key in ("ok", "fails", "warns", "findings", "errors", "measured", "screenshots")},
            "recordPath": str(path),
            "next": ("Fix every FAIL and re-run. " if fails else "No FAIL: the measurements pass; that is the floor. ") +
                    "Compare rendered versions with taste.compare; unusual findings never block and taste never removes an option."}


# ---------------------------------------------------------------- design.report (preview.taste reports, read only)

def _sha256(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def taste_report(service, args: dict) -> dict:
    """What a preview.taste report says, and whether each screen really rendered: no load error, text measured (a blank
    page measures none) and a screenshot whose bytes still match the report. Reads only."""
    from .taste_lens import TASTE_LENS_SCHEMA
    _known_args(args, "design.report")
    raw = str(args.get("report") or "").strip()
    if not raw:
        raise ValueError("report is the taste-report.json path preview.taste returned")
    path = service.safe_path(raw) if hasattr(service, "safe_path") else Path(raw).resolve()
    if path.name != "taste-report.json" or not path.is_file():
        raise ValueError("report must be the taste-report.json file preview.taste wrote: " + str(path))
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != TASTE_LENS_SCHEMA:
        raise ValueError("That file is not a preview.taste report")
    screens = {}
    for name, measured in (data.get("measurements") or {}).items():
        measured = measured if isinstance(measured, dict) else {}
        shot = (data.get("screenshots") or {}).get(name) or {}
        image = Path(str(shot.get("path") or ""))
        matches = bool(shot.get("sha256")) and image.is_file() and _sha256(image) == shot["sha256"]
        screens[name] = {"error": measured.get("error") or None,
                         "textMeasured": int(((measured.get("contrast") or {}).get("measured")) or 0),
                         "screenshot": str(image) if matches else None, "screenshotMatches": matches,
                         "width": shot.get("width"), "height": shot.get("height")}
    missing = [name for name, row in screens.items() if row["error"] or not row["textMeasured"] or not row["screenshotMatches"]]
    return {"ok": True, "report": str(path), "url": data.get("url"), "colorScheme": data.get("colorScheme"),
            "gate": data.get("gate"), "score": data.get("score"), "counts": data.get("counts") or {},
            "blocking": [row.get("title") for row in data.get("findings") or [] if row.get("severity") == "block"][:8],
            "rendered": bool(screens) and not missing, "notRendered": missing, "screens": screens}


# ---------------------------------------------------------------- the tool entry and the owner's side (chat cards)

def call(service, name: str, args: dict):
    root = service.bus.root
    args = args if isinstance(args, dict) else {}
    if (name.startswith("design.preview.") or name == "design.review") and service.backend is None:
        if os.environ.get("NEYVIA_UI_BACKEND_URL"):
            from .neyvia_ui_client import call_tool
            return call_tool(name, args)
        raise ValueError("Rendered Preview tools need the running Neyvia service; no separate browser broker was started")
    if name.startswith("design.preview."):
        return preview_tool(service, name, args)
    if name == "design.review":
        return review_preview(service, args)
    if name == "design.directions":
        return directions(root, args)
    if name == "design.pictures":
        return pictures(root, args)
    if name == "design.pictures.get":
        return get(root, args)
    if name == "design.pictures.credits":
        return credits(root, args)
    if name == "design.check":
        return check(root, args)
    if name == "design.read":
        _known_args(args, "design.read")
        return {"ok": True, **read(root, args.get("id"))}
    if name == "design.report":
        return taste_report(service, args)
    raise ValueError("Unknown design tool: " + name)


def preview_tool(service, name, args):
    from . import project_preview as preview
    _known_args(args, name)
    root = service.bus.root
    holds = getattr(service, "_design_preview_holds", None)
    if holds is None:
        service._design_preview_holds = holds = {}
    if name == "design.preview.open":
        opened = preview.call(root, "open", args, binding=preview.broker_binding(service.broker()))
        if opened.get("off"):
            raise ValueError("Project Preview is disabled; no rendered workspace opened")
        identifier = opened["preview"]["id"]
        holds[identifier] = opened["hold"]
        try:
            capture = preview.call(root, "model.observe", {**args, "id": identifier})
        except Exception:
            preview.call(root, "close", {"id": identifier, "hold": holds.pop(identifier)})
            raise
        return {**capture, "hold": opened["hold"], "preview": opened["preview"]}
    identifier = args["id"]
    hold = args.get("hold") or holds.get(identifier)
    if hold:
        preview.call(root, "ping", {"id": identifier, "hold": hold})
    if name == "design.preview.close":
        result = preview.call(root, "close", args)
        holds.pop(identifier, None)
        return result
    operation = args.get("action") if name == "design.preview.action" else name.rsplit(".", 1)[-1]
    if operation not in {"observe", "click", "type", "reload", "image"}:
        raise ValueError("Unknown Preview action")
    result = preview.call(root, "model." + operation, args)
    if operation == "image":
        # Persist a real crop so all harnesses can use their own image reader;
        # never send a wall of base64 as if the model had inspected the pixels.
        import io
        from PIL import Image
        with preview._LOCK:
            bound = preview._find(args)
        folder = preview._project_dir(root, bound.project) / "frames"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ("frame-" + secrets.token_hex(8) + ".png")
        raw = base64.b64decode(result.pop("data"))
        path.write_bytes(raw)
        with Image.open(io.BytesIO(raw)) as image:
            result.update(width=image.width, height=image.height)
        result.update(screenshot=str(path), rendered=True,
            fileUrl=f"/api/ui/preview/file?kind=frame&project={preview.project_key(bound.project)}&name={path.name}")
        from .durability import atomic_write_json
        atomic_write_json(path.with_suffix(".json"), result)
        result["next"] = "Open screenshot with your image viewer, or call neyvia.perception.observe with layer=image and source.path=screenshot. The returned crop alone does not prove model inspection."
    return result


def review_preview(service, args):
    from . import project_preview as preview
    _known_args(args, "design.review")
    with preview._LOCK:
        bound = preview._find(args)
        if bound.root.resolve() != Path(service.bus.root).resolve():
            raise ValueError("That preview belongs to another workspace")
    with bound.review_lock:
        jobs = getattr(service, "_design_review_jobs", None)
        if jobs is None:
            service._design_review_jobs = jobs = {}
        future = jobs.get(bound.id)
        if future is not None and getattr(future, "design_brief", None) != args["brief"]:
            if args.get("op") == "status":
                return {"ok": False, "status": "not_started", "passed": False, "reason": "No review started for this brief"}
            if not future.done():
                return {"ok": False, "status": "blocked", "passed": False, "reason": "Another brief is still being reviewed in this Preview"}
            future = None
        if args.get("op") == "status":
            if future is None:
                return {"ok": False, "status": "not_started", "passed": False}
            if future.done():
                try:
                    result = future.result()
                    if result.get("passed"):
                        from .design_coach import review_gate
                        stored = json.loads(Path(result["recordPath"]).read_text(encoding="utf-8"))
                        current = preview.source_identity(bound.project)
                        failures = [] if current["complete"] and current["id"] == result["source"] else ["Source changed or is incomplete; start a new rendered review"]
                        gate = review_gate(result["screens"], result["critic"], references=stored["references"], failures=failures, required=4)
                        if not gate["passed"]:
                            return {**result, **gate, "ok": False, "status": "revise" if result.get("remaining") else "blocked", "reason": "Earlier review no longer verifies the current artifact"}
                    return result
                except Exception as exc:
                    return {"ok": False, "status": "blocked", "passed": False, "reason": str(exc)}
        elif future is None or future.done():
            from .chat_sharing import held_back_for
            held = held_back_for(service.bus.root, "openai")  # asked here: the worker does not know which chat this is
            future = _REVIEW_WORKERS.submit(_review_with_hold, service, bound, dict(args), held)
            future.design_brief = args["brief"]
            jobs[bound.id] = future
        return {"ok": True, "status": "reviewing", "passed": False,
                "next": "Poll design.review with the same id and brief, op=status; do not start another round while this one runs"}


_REVIEW_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="design-review")


def _review_with_hold(service, bound, args, held=""):
    from . import project_preview as preview
    hold, stopped = "review-" + secrets.token_hex(6), threading.Event()
    def keep_open():
        while True:
            with preview._LOCK:
                bound.holders[hold] = time.time()
                bound.touched = time.time()
            if stopped.wait(30):
                return
    heartbeat = threading.Thread(target=keep_open, name="design-preview-hold", daemon=True)
    heartbeat.start()
    try:
        return _review_preview(service, args, held)
    finally:
        stopped.set()
        heartbeat.join(timeout=1)
        with preview._LOCK:
            bound.holders.pop(hold, None)
            original = getattr(service, "_design_preview_holds", {}).get(bound.id)
            if original:
                bound.holders[original] = time.time()


def _review_preview(service, args, held=""):
    from . import project_preview as preview
    from .design_coach import critic, direction, reference_screens, review_gate, trust
    from .durability import atomic_write_json
    _known_args(args, "design.review")
    root = service.bus.root
    with preview._LOCK:
        bound = preview._find(args)
        if bound.root.resolve() != Path(root).resolve():
            raise ValueError("That preview belongs to another workspace")
    references = []
    for raw in args.get("references") or []:
        path = Path(raw).expanduser()
        path = (path if path.is_absolute() else bound.project / path).resolve()
        from .design_references import _store as references_store
        if not (preview._within(bound.project, path) or preview._within(_store(root), path)
                or preview._within(references_store(root), path)):  # frames a references.capture kept (look-book feeds)
            raise ValueError("Reference images must belong to this project, its design picture library or a captured reference wall")
        if not path.is_file() or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"} or path.stat().st_size > 20_000_000:
            raise ValueError("Choose an existing reference image of at most 20 MB")
        references.append({"label": path.name, "size": "reference", "screenshot": str(path), "sha256": _sha256(path)})
    if not references:
        from .design_coach import for_neyvia
        references = reference_screens(root) if for_neyvia(root, args["brief"], bound.project) else []
    references = [{**row, "sha256": _sha256(Path(row["screenshot"]))} for row in references]
    path = _store(root) / (bound.id + "-review.json")
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {"rounds": [], "limit": int(args.get("rounds") or 4), "brief": args["brief"], "references": references}
    if previous["brief"] != args["brief"]:
        # Another design task in the same open chat may reuse the browser. Its
        # earlier adverse rounds remain immutable rather than being discarded.
        archive = path.with_name(bound.id + "-review-" + secrets.token_hex(6) + ".json")
        atomic_write_json(archive, previous)
        previous = {"rounds": [], "limit": int(args.get("rounds") or 4), "brief": args["brief"], "references": references}
    if [(r["screenshot"], r.get("sha256")) for r in previous["references"]] != [(r["screenshot"], r["sha256"]) for r in references]:
        raise ValueError("Keep the same reference images and bytes through this loop; use a new brief for another design task")
    if len(previous["rounds"]) >= previous["limit"]:
        return {"ok": False, "status": "blocked", "passed": False, "reason": "Review limit reached; the design has not passed",
                "rounds": previous["rounds"], "recordPath": str(path)}
    screens, failures = [], []
    source = preview.source_identity(bound.project)
    if not source["complete"]:
        failures.append("Source identity is incomplete: reduce oversized files or split the project before claiming a verified design pass")
    for scheme in ("light", "dark"):
        for device in ("desktop", "phone"):
            try:
                frame = preview.call(root, "model.capture", {"id": bound.id, "device": device, "colorScheme": scheme})
                screens.append({"label": f"{scheme} {device}", "size": device, "screenshot": frame["screenshot"],
                    "sha256": frame["sha256"], "source": frame["source"]["id"], "rendered": frame["rendered"],
                    "brokenImages": frame["readiness"]["brokenImages"]})
            except Exception as exc:
                failures.append(f"{scheme} {device}: {exc}")
    if preview.source_identity(bound.project)["id"] != source["id"] or any(s["source"] != source["id"] for s in screens):
        failures.append("The source changed during review; render the new version before judging")
    if failures:
        verdict = {"error": "Render verification failed"}
    elif held:  # the measured checks still run; only the taste comparison is a model at OpenAI
        verdict = {"better": "unsure", "why": held, "verdict": held, "issues": [], "unseen": []}
    else:
        verdict = critic(args["brief"], screens, reference=references, lines=direction(root))
    gate = review_gate(screens, verdict, references=references, failures=failures, required=4)
    record = {"round": len(previous["rounds"]) + 1, "source": source["id"], "screens": screens,
              "critic": verdict, **gate, "createdAt": now()}
    previous["rounds"].append(record)
    atomic_write_json(path, previous)
    return {"ok": gate["passed"], "status": "passed" if gate["passed"] else "revise" if len(previous["rounds"]) < previous["limit"] else "blocked",
            **record, "recordPath": str(path), "remaining": max(0, previous["limit"] - len(previous["rounds"])),
            "next": "Passed against the supplied references and rules" if gate["passed"] else
                "Fix the findings with your editing/generation tools, then call design.review again. The taste comparison stays unsure until proven; only measured defects block."}


# ---------------------------------------------------------------- the default: a turn that builds or restyles a public web page

# A verb of making followed closely by a public page. App screens, Neyvia's own interface and dashboards are not public pages.
_MAKE = r"(?:build|make|create|design|redesign|restyle|re-style|refresh|rework|revamp|redo|code|write|put together|mock up|set up|start|ship|" \
        r"cr[ée]e[rz]?|fai[st]|refai[st]|refaire|construi[st]|construire|redessine[rz]?)"
_PAGE = r"(?:landing ?page|one[- ]pager|one[- ]page (?:site|website)|web ?site|web ?page|site web|page web|homepage|home page|" \
        r"portfolio(?: site| page)?|marketing (?:site|page)|product page|event page|launch page|microsite|site for|site about|" \
        r"(?:a|an|our|my|their|his|her|new|small|simple) (?:[\w'-]+ ){0,3}site(?! ?packages?| ?map))"
_PUBLIC_PAGE = re.compile(r"\b" + _MAKE + r"\b[^.!?\n]{0,80}?\b" + _PAGE + r"\b", re.I)
_NOT_PUBLIC = re.compile(r"\b(?:neyvia|app screen|settings (?:screen|page|pane)|dashboard|admin|composer|sidebar|this app|the app's)\b", re.I)


def wants_art_direction(message) -> bool:
    """True when a person's message asks to build or restyle a public web page (landing, marketing, portfolio, one-pager...)."""
    text = str(message or "")[:4000]
    match = _PUBLIC_PAGE.search(text)
    return bool(match) and not _NOT_PUBLIC.search(match.group(0))


def turn_hint(message, *, via_mod: bool = False) -> str:
    """The short art-direction note for a public-web-page turn (empty for every other turn). Manual: art-direction."""
    if not wants_art_direction(message):
        return ""
    tools = ("ToolSearch query='select:mcp__neyvia__manual_load,mcp__neyvia__references_find,mcp__neyvia__references_capture,"
             "mcp__neyvia__design_directions,mcp__neyvia__design_pictures,"
             "mcp__neyvia__design_pictures_get,mcp__neyvia__design_pictures_credits,mcp__neyvia__design_check'" if via_mod else
             "the neyvia.references.* and neyvia.design.* tools")
    return ("Neyvia art direction (default for public web pages): before building, read the manual "
            "neyvia.manual.load(id='art-direction') and follow it with " + tools + ": list what only this subject has, study "
            "real work first (references.find and references.capture: portfolios, shipped products, other fields, credited; "
            "manual design-references), ask for directions and build from the chosen sheet, use real openly licensed pictures "
            "of the subject's world with their credits (never as the client's own), then gate with design.check and look at "
            "its screenshots. Read the client's logo, type, palette and product files first. Pass keep and have for "
            "the constraints and assets actually supplied. Rehearse the principal interaction on a phone, including "
            "its completed state. Keep motion that explains a change and support reduced motion.")


def with_turn_hint(root, run_data: dict, message: str) -> str:
    """Give a public-web-page turn its art-direction note: as Claude Code mod context when the mod is loaded, otherwise
    ahead of the message (the turn's taskText stays what the person typed). Never fails a turn."""
    try:
        if not wants_art_direction(message):
            return message
        via_mod = False
        if run_data.get("app") == "claude-code":
            from .claude_code_host import mod_loaded
            from .claude_code_mods import mod_active
            from .connected_sessions.claude_items import parse_identity
            try:
                raw = parse_identity(run_data.get("sessionId") or "")
            except ValueError:
                raw = None
            via_mod = mod_active() and mod_loaded(root, raw)
        note = turn_hint(message, via_mod=via_mod)
        if via_mod:
            from .claude_code_host import note_memory
            note_memory(run_data["runId"], note)
            return message
        return note + "\n\n" + message
    except Exception:  # noqa: BLE001 - guidance is optional; the person's turn always runs
        return message


COMMANDS = frozenset({"design_taste_command"})


def card_record(record: dict) -> dict:
    """What a chat card needs: no local paths, thumbnails by index."""
    if record.get("kind") == "pictures":
        return {**{key: record.get(key) for key in ("id", "kind", "createdAt", "query", "media", "project", "to", "count", "failed", "used")},
                "items": [{**{key: row.get(key) for key in ("ref", "media", "title", "creator", "date", "licence", "licenceUrl", "creditRequired",
                                                            "credit", "page", "image", "width", "height", "duration")},
                           "hasThumb": bool(row.get("thumbPath"))} for row in record.get("items") or []]}
    if record.get("kind") == "directions":
        return {key: record.get(key) for key in ("id", "kind", "createdAt", "seed", "input", "options", "chosen", "after", "again", "exhausted")}
    if record.get("kind") == "check":
        return {**{key: record.get(key) for key in ("id", "kind", "createdAt", "url", "widths", "ok", "fails", "warns", "findings", "errors")},
                "pictures": {width: (row or {}).get("pictures") for width, row in (record.get("measured") or {}).items()},
                "shots": {width: len(paths or []) for width, paths in (record.get("screenshots") or {}).items()}}
    return {"id": record.get("id"), "kind": record.get("kind")}


def request(backend, body) -> dict:
    """design_taste_command: the chat cards. get (records by id), thumb (a cached thumbnail as a data URL), use (download
    one picture), again (three more directions, none already proposed) and shot (one page-check screenshot)."""
    body = body if isinstance(body, dict) else {}
    root = backend.root
    op = str(body.get("op") or "get")
    if op == "get":
        ids = body.get("ids")
        if not isinstance(ids, list) or not all(isinstance(value, str) for value in ids) or len(ids) > 50:
            raise ValueError("ids must be a list of design record ids")
        records = []
        for identity in ids:
            try:
                records.append(card_record(read(root, identity)))
            except ValueError:
                records.append({"id": identity, "missing": True})
        return {"records": records}
    record = read(root, body.get("id"))
    if op == "again":
        return propose_again(root, record)
    if op == "shot":
        return check_shot(root, record, body)
    if record.get("kind") != "pictures":
        raise ValueError("Only a picture search has thumbnails and pictures to use")
    row = next((item for item in record.get("items") or [] if item.get("ref") == body.get("ref")), None)
    if row is None:
        raise ValueError("That picture is not in this search")
    if op == "thumb":
        path = Path(str(row.get("thumbPath") or ""))
        if not path.is_file() or os.path.commonpath([str(path.resolve()), str(_store(root).resolve())]) != str(_store(root).resolve()):
            return {"ref": row["ref"], "dataUrl": None, "error": row.get("thumbError") or "No thumbnail was kept"}
        kind = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(path.suffix.lower(), "image/jpeg")
        return {"ref": row["ref"], "dataUrl": f"data:{kind};base64," + base64.b64encode(path.read_bytes()).decode("ascii")}
    if op == "use":
        project = body.get("project") or record.get("project")
        if not project:
            raise ValueError("No project folder is known for this chat; ask the agent to download it with design.pictures.get")
        result = get(root, {"refs": [row["ref"]], "project": project, "to": record.get("to") or "assets", "searchId": record["id"]})
        return {**result, "record": card_record(read(root, record["id"]))}
    raise ValueError("Use op get, thumb, use, again or shot")


def propose_again(root, record: dict) -> dict:
    """Three more directions for the same brief: a new seed, and none of the directions any earlier set proposed. The
    first proposal keeps the chain (again), so its card shows the latest set after a reload."""
    if record.get("kind") != "directions" or record.get("chosen"):
        raise ValueError("Only three proposed directions can be followed by three more")
    first = read(root, record["after"]) if record.get("after") else record
    chain = [first, *[read(root, identity) for identity in first.get("again") or []]]
    if any(item.get("exhausted") for item in chain):
        raise ValueError("Every direction the library has for this brief was already proposed")
    seen = sorted({row["id"] for item in chain for row in item.get("options") or [] if row.get("id")})
    given = {key: value for key, value in (first.get("input") or {}).items() if value not in (None, [], "")}
    result = directions(root, given, avoid=seen, after=first["id"])
    fresh = [row["id"] for row in result["options"]]
    if set(fresh) & set(seen):
        raise ValueError("The library proposed a direction again: " + ", ".join(sorted(set(fresh) & set(seen))))
    first["again"] = [*(first.get("again") or []), result["dealId"]]
    _save(root, first)
    return {"record": card_record(read(root, result["dealId"])), "first": first["id"], "again": first["again"], "avoided": seen,
            "exhausted": bool(read(root, result["dealId"]).get("exhausted"))}


def check_shot(root, record: dict, body: dict) -> dict:
    """One screenshot a page check took, as a data URL (from this record's own folder only)."""
    if record.get("kind") != "check":
        raise ValueError("Only a page check has screenshots")
    paths = (record.get("screenshots") or {}).get(str(body.get("width"))) or []
    index = body.get("index", 0)
    if not isinstance(index, int) or not 0 <= index < len(paths):
        raise ValueError("No such screenshot in this check")
    path = Path(str(paths[index])).resolve()
    folder = (_store(root) / record["id"]).resolve()
    if not path.is_file() or os.path.commonpath([str(path), str(folder)]) != str(folder):
        return {"dataUrl": None, "error": "That screenshot is no longer there"}
    kind = {".png": "image/png", ".webp": "image/webp"}.get(path.suffix.lower(), "image/jpeg")
    return {"width": str(body.get("width")), "index": index, "count": len(paths),
            "dataUrl": f"data:{kind};base64," + base64.b64encode(path.read_bytes()).decode("ascii")}


def handle_command(backend, name, payload):
    if name not in COMMANDS:
        raise ValueError("Unknown design command")
    return request(backend, payload)


def respond(handler, backend, name, args):
    """POST /api/backend design_taste_command: the PC owner's chat cards only."""
    from .web_backend import _json_response
    session = backend.authenticated_session(handler)
    if not session or str(session.get("username") or "").casefold() != backend.username.casefold():
        _json_response(handler, 403, {"ok": False, "error": "The PC owner's account is required for design pictures"})
        return
    try:
        _json_response(handler, 200, {"ok": True, "data": handle_command(backend, name, args or {})})
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
        _json_response(handler, 400, {"ok": False, "error": str(exc)[:600]})

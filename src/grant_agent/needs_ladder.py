"""Plan 41 L1: the needs step and one ladder.

A turn starts with a short ``needs:`` line in plain words ("ask the person a question in the UI; open a page for them to sign
in; past work on novel scrapers"). The harness answers each need from one ladder, the same shape for every kind of
thing a model can need:

  level 1  one line per match: what it is, when to use it, and a "not this one" contrast   (``Rung.line``)
  level 2  the card: how, pitfalls, taste lines, one example of correct use                  (``Rung.card``)
  level 3  the source: tool schema, manual chapter, skill body, full memory entry           (``Source.level3``)

Kinds on the ladder: ``tool``, ``ui`` (facts about what the person can see and do), ``offer`` (things worth offering),
``skill`` (a manual, with its CL taste lines behind level 2) and ``memory``. Memory is an open slot: lane CC1 registers a
source with ``register_source(Source(kind="memory", match=..., level3=...))`` and its rungs appear next to tools, with the
same three levels. Rung ids are ``<kind>:<name>``; ``ladder(id, level)`` resolves any of them.

Weak models (picked by model identity, like ``model_tool_intelligence.model_assistance``) must write the needs line
before anything else: the native runtime forces the first tool call to ``neyvia_needs`` and refuses other tools until it
ran. Strong models get it as an option. Weak models also get a slim start (the CL primer without the full manual index)
because the index and taste lines now live behind the ladder.

Self-tuning (lane CC5) may rewrite a rung's contrast: ``<state root>/.agent_control/ladder/contrasts.json`` maps a rung id
to a replacement "not this one" line; it is read on every answer and an absent file changes nothing.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable

LADDER_SCHEMA = "neyvia.ladder.v1"
NEEDS_SCHEMA = "neyvia.needs.v1"
NEEDS_TOOL = "neyvia.needs"
LADDER_TOOL = "neyvia.ladder"
NATIVE_NEEDS_TOOL = "neyvia_needs"
NATIVE_LADDER_TOOL = "neyvia_ladder"
LEVEL1_PER_NEED = 3
MAX_NEEDS = 6
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = frozenset("a an the to for of in on at and or with my his her him their them they person paul user owner me i you it this that some any be is are "
                  "need needs want from into about so as by can do get".split())


@dataclass(frozen=True)
class Rung:
    """One thing a need can be answered with. Every kind uses this shape."""
    id: str                 # "<kind>:<name>", e.g. "tool:web.search", "ui:browser-pane", "memory:ep-123"
    kind: str               # tool | ui | offer | skill | memory | project
    name: str               # what the model calls or looks for
    use: str                # level 1: when to use it (one clause)
    not_this: str = ""      # level 1: the contrast, "not this one: ..."
    how: str = ""           # level 2: how to do it right
    pitfalls: tuple[str, ...] = ()   # level 2
    example: str = ""       # level 2: one correct use
    source: str = ""        # level 3 pointer: "tool:<id>", "manual:<id>[/<chapter>]", "text:<key>"
    cues: tuple[str, ...] = ()       # words or phrases in a need that select this rung
    taste: tuple[str, ...] = ()      # level 2: CL taste lines (M/X) that used to be dumped at turn start

    def line(self) -> str:
        text = f"{self.id}: {self.use}"
        return text + (f" Not this one: {self.not_this}" if self.not_this else "")

    def card(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "name": self.name, "use": self.use, "notThisOne": self.not_this,
                "how": self.how, "pitfalls": list(self.pitfalls), "example": self.example,
                "tasteLines": list(self.taste), "level3": self.source or None}


@dataclass
class Source:
    """A provider of rungs. ``rungs`` lists static rungs; ``match`` answers one need dynamically (memory, tool search);
    ``level3`` returns the source text for one of its rung ids."""
    kind: str
    rungs: Callable[[Path], Iterable[Rung]] | None = None
    match: Callable[[str, Path, int], list[Rung]] | None = None
    level3: Callable[[str, Path], dict[str, Any]] | None = None
    card: Callable[[str, Path], Rung | None] | None = None


_SOURCES: dict[str, Source] = {}
_LOCK = threading.Lock()


def register_source(source: Source) -> None:
    """Add or replace the provider for one kind (CC1 registers ``memory`` here)."""
    with _LOCK:
        _SOURCES[source.kind] = source


def sources() -> dict[str, Source]:
    with _LOCK:
        return dict(_SOURCES)


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(str(text).lower()) if t not in _STOP and len(t) > 1]


# A need means the same thing whatever it calls the person who asks: "ask Paul", "ask the user", "ask them".
_PERSON = re.compile(r"\b(?:(?:the|my|our) (?:person|user|owner|human)|person|paul|him|her|them|his|their|he|she|they)(?: s)?\b")


def _plain(text: str) -> str:
    """Lower-case words with every way of naming the person written as one."""
    return _PERSON.sub("them", " ".join(_TOKEN.findall(str(text).lower())))


def _stem(token: str) -> str:
    for suffix in ("ing", "ers", "er", "es", "ed", "s"):
        if len(token) > len(suffix) + 2 and token.endswith(suffix):
            return token[: -len(suffix)]
    return token


# ----------------------------------------------------------------------------------------------- curated rungs
# Each rung was written from the tool's own registry description; contrasts name the tool models confuse it with.

ASK_NAMES = {"native": "neyvia_ask_user", "codex": "neyvia.ask_user", "claude-code": "AskUserQuestion"}
ASK_CUES = ("ask", "question", "questions", "clarify", "choose", "choice", "decide", "decision", "confirm", "which one",
            "prefer", "preference", "pick", "tell me which", "approval", "approve", "permission", "their answer", "wait for", "check with")
ACT_CUES = ("sign in", "signin", "sign-in", "signed in", "signed-in", "log me in", "log in", "login", "log-in", "captcha", "consent", "oauth", "authorize",
            "authorise", "2fa", "password", "for them to", "user acts", "they must",
            "they can click", "let them", "their browser", "show them", "they click", "click for")

TOOL_RUNGS = (
    Rung("tool:ask_user", "tool", "neyvia_ask_user",
         "ask the person one thing you cannot settle yourself; they get a question card with up to 3 buttons and the turn waits.",
         "a question typed in your reply: the person gets no buttons and nothing waits for their answer.",
         how="One short question, up to three options; end the sensible reversible one with '(Recommended)'. Then end the turn: the answer resumes it.",
         pitfalls=("Do not also write the question in your reply text.",
                   "Routine reversible choices: pick one and say what you chose instead of asking.",
                   "Public pushes, deleting outside the project, spending money, messaging people and credentials always wait for the person."),
         example='neyvia_ask_user(question="Which site should the scraper start with?", options=["Royal Road (Recommended)", "Wattpad", "Both"])',
         source="tool:neyvia.ask_user", cues=ASK_CUES),
    Rung("tool:web.search", "tool", "web.search",
         "quick lookup: current links and snippets in seconds, no key (web, scholarly, code, encyclopedia).",
         "research.journey when the person wants a cited answer built from several sources.",
         how="Search, then read one result with web.read or web.passages if you need its text. Name the source you used.",
         pitfalls=("A one-fact question never needs a research run.", "Snippets can be stale: open the page before quoting a number."),
         example='web.search(query="Godot 4.5 release date", limit=5)',
         source="tool:web.search",
         cues=("search", "look up", "lookup", "google", "find out", "quick", "link", "links", "latest", "current",
               "news", "price", "version", "release date", "who is", "what is", "check online", "web")),
    Rung("tool:research.journey", "tool", "research.journey",
         "a cited answer from several sources: search, fetch, dedupe, passages, citations re-checked; takes minutes and saves a receipt.",
         "web.search for a quick lookup or a single link.",
         how="Pass the question and maxSources (default small). Tell the person it takes a few minutes. research.answer is the Sol variant that captures each source through Obscura (needs obscuraPort).",
         pitfalls=("Slow and heavier: never for one fact or one link.", "Report the receipt path and the cited sources, not a summary from memory."),
         example='research.journey(question="Which open-source web novel scrapers support Royal Road, and how do they handle rate limits?", maxSources=6)',
         source="tool:research.journey",
         cues=("research", "report", "sources", "cited", "citation", "citations", "in depth", "in-depth", "deep",
               "literature", "survey", "compare sources", "write-up", "overview of", "investigate")),
    Rung("tool:browser.open", "tool", "neyvia.browser.open",
         "open a page in a shared tab: engine webview2 is the visible browser the person can use, obscura is headless and agent-only.",
         "web.read when you only need the text of a known page.",
         how="For a page the person must act on: browser.open(url, engine=\"webview2\"), then pane.show(kind=\"browser\"), then ask them with the question card and end the turn.",
         pitfalls=("The person sees the tab only after pane.show(kind=\"browser\").",
                   "An obscura tab is invisible to the person: never ask them to sign in there.",
                   "A site outside their Browsing setting returns site_needs_owner: end your turn, they are asked in the chat."),
         example='neyvia.browser.open(url="https://www.royalroad.com/account/login", engine="webview2")',
         source="tool:neyvia.browser.open",
         cues=("open", "page", "site", "website", "browse", "browser", "url", "tab", *ACT_CUES)),
    Rung("tool:pane.show", "tool", "neyvia.pane.show",
         "put a pane on the person's stage (browser, preview, file, diff, question, outputs...) whenever they must see or act in it.",
         "describing the page in text and asking them to find it.",
         how="kind is the pane (browser, preview, file, diff, artifact, terminal, outputs, question); target names the tab, session or file, empty for the newest.",
         pitfalls=("Opening something is not showing it: call pane.show before telling the person to look.",),
         example='neyvia.pane.show(kind="browser", target="")',
         source="tool:neyvia.pane.show",
         cues=("show", "see", "visible", "pane", "display", "watch", "look at", *ACT_CUES)),
    Rung("tool:web.read", "tool", "web.read",
         "read the text of one known page quickly, no tab and nothing shown to the person.",
         "browser.open when the person must see or act on the page; web.search when you do not know the page yet.",
         example='web.read(url="https://docs.godotengine.org/en/stable/about/release_policy.html")',
         source="tool:web.read", cues=("read page", "read the page", "fetch", "page text", "article", "docs page")),
    Rung("tool:image.generate", "tool", "neyvia.image.generate",
         "make a new image from a prompt through the image provider (owner approval applies).",
         "image.edit to change an existing image; ui.inspiration.search to find real reference designs.",
         pitfalls=("Generation asks the person's approval: say what you will generate first.",),
         example='neyvia.image.generate(prompt="warm sunset landing page hero, soft green UI accents", requestId="hero-1")',
         source="tool:neyvia.image.generate",
         cues=("image", "picture", "illustration", "draw", "generate image", "inspiration image", "mood", "concept art", "logo")),
    Rung("tool:ui.inspiration.search", "tool", "ui.inspiration.search",
         "find real interface inspiration as a visual board (surface, platform, style, colour, layout).",
         "image.generate when nothing real fits and the person wants a new picture.",
         example='ui.inspiration.search(query="calm green settings page desktop")',
         source="tool:ui.inspiration.search", cues=("inspiration", "reference", "references", "examples of", "look like", "design ideas")),
    Rung("tool:memory.task.search", "tool", "neyvia.memory.task.search",
         "find earlier task episodes in this repository (what was done, which files) before redoing work.",
         "web.search for outside facts; it only knows this PC's past work.",
         example='neyvia.memory.task.search(query="novel scraper")',
         source="tool:neyvia.memory.task.search",
         cues=("past work", "before", "previous", "last time", "done before", "earlier", "history", "remember", "again", "similar", "how did we")),
    Rung("tool:atlas.look", "tool", "neyvia.atlas.look",
         "work out a hard choice or an idea: it keeps the person's questions, what exists already, the options and what is still missing, and names the next move.",
         "neyvia_ask_user when only the person can settle it; a plain reply when the answer is one line.",
         how="Call it with the question in the person's own words. Follow the next step it names: add what exists, propose options, then atlas.brief.",
         pitfalls=("Do not settle on the first approach that comes to mind: list at least three, with what each gives and what it costs.",
                   "Scores and test numbers are not an answer: say what is good, what is wrong and what to do instead.",
                   "Before saying something cannot be done, look: it lists what you already have and the ways not yet tried."),
         example='neyvia.atlas.look(question="Should the spy game be a roguelike, an extraction loop or an RPG?")',
         source="tool:neyvia.atlas.look",
         cues=("options", "weigh the options", "weigh", "choosing", "choose between", "alternatives", "which approach", "which way", "trade-off", "tradeoffs", "stuck", "new idea", "ideas", "brainstorm",
               "compare approaches", "design decision", "improve the concept", "rank them", "what is wrong with", "is it good")),
    Rung("tool:atlas.brief", "tool", "neyvia.atlas.brief",
         "give the person the worked-out answer as a card they can act on: the verdict, each of their questions answered, each choice with its options and your pick.",
         "a long reply with the same content: there they cannot tap another option or send their changes back.",
         how="After atlas.look has the questions and options: write the brief. It refuses a brief that skips a question or offers fewer than three options.",
         pitfalls=("Write for the person, in plain words: no percentages, no internal names.",),
         example='neyvia.atlas.brief(atlas="game-the-spy-campaign", brief={...})',
         source="tool:neyvia.atlas.brief", cues=("brief", "proposal", "verdict", "recommendation", "lay out the options", "pitch", "what do you propose")),
    # 3D and game work: these tools existed, but no model was ever pointed at them, so agents modelled by hand or said
    # they could not make 3D at all.
    Rung("tool:image.model3d", "tool", "neyvia.image.model3d",
         "make a 3D model from a description or a picture, with Blender: GLB and OBJ files, a rendered preview and mesh numbers.",
         "neyvia.image.generate for a flat picture; neyvia.gamedev.* to place a finished model in an editor scene.",
         how="Call neyvia.image.model3d(name, description) directly: Neyvia runs its checked CL recipe, starts the Blender job and answers with jobId (and the finished job when it is quick). Follow a running job with neyvia.image.job(id), then neyvia.image.check(job) for LAYA's look. Describe shape, proportions and size, not mood.",
         pitfalls=("It needs Blender on this PC, as the program or as the Python module (pip install bpy); neyvia.image.readiness "
                   "says which one is in use (blender.label). Say so if both are missing instead of drawing the model as an image.",
                   "One object per call: a weapon, a prop, a character. Build a scene from several."),
         example='neyvia.image.model3d(name="arming-sword", description="straight blade 80 cm, cross guard, round pommel, low-poly")',
         source="tool:neyvia.image.model3d",
         cues=("3d", "3d model", "3d asset", "model a", "mesh", "glb", "gltf", "blender", "low-poly", "low poly", "weapon model", "prop", "sculpt")),
    Rung("tool:forge.model3d", "tool", "neyvia.forge.model3d",
         "make or improve a 3D model from a turnaround sheet with LAYA on this PC, with no model calls in the loop.",
         "neyvia.image.model3d for a first quick model from words.",
         how="Call it directly with out set to a folder of your project: it answers within a minute; a longer build goes on and out/job.json says running, done or failed.",
         example='neyvia.forge.model3d(prompt="a kettle helm, side front top back", out="<project>/assets/kettle-helm")',
         source="tool:neyvia.forge.model3d", cues=("turnaround", "improve the model", "refine the mesh", "better 3d", "model sheet")),
    Rung("tool:gameart.animate", "tool", "neyvia.gameart.animate",
         "animate a game character from a picture or a prompt: idle, walk, run, attack, hurt, death; neyvia.gameart.check measures a sprite, cut-out or pixel image first.",
         "neyvia.gamedev.* for animation inside a 3D editor.",
         example='neyvia.gameart.animate(prompt="a footman with a spear", action="attack")',
         source="tool:neyvia.gameart.animate", cues=("sprite", "sprites", "animate", "animation", "walk cycle", "character sheet", "pixel art", "cutout", "cut-out")),
    Rung("tool:vfx.make", "tool", "neyvia.vfx.make",
         "draw anime spell and ability effects (wind-up, slash, impact, bolt, rings, smoke, glints) as game flipbooks by code: no model, no upload, about a second for the set.",
         "neyvia.gameart.* for characters and props; neyvia.image.* when a painted picture is wanted.",
         how="Give out; pick effects from vfx.list; rim/core colour them (a game can recolour at runtime). Open sheets.png; receipt.json has the checks per sheet.",
         pitfalls=("ok=true checks cuts, blanks and blobs, not taste: look at the strip.", "Roblox use decodes name.luau into an EditableImage on the client."),
         example='neyvia.vfx.make(out="<project>/vfx", effects=["charge","slash","shockring"], rim=[0.3,0.8,1.0], core=[0.95,1,1])',
         source="tool:neyvia.vfx.make",
         cues=("vfx", "visual effect", "spell effect", "ability effect", "flipbook", "particle texture", "slash effect", "impact frame", "anime effect", "shockwave", "lightning")),
    Rung("tool:texture.make", "tool", "neyvia.texture.make",
         "draw seamless 4K PBR materials by code (brick, deck planks, granite setts, riveted hull plate, tidal silt, sailcloth, the Orb Clash court), aged by a weather simulation run on their own relief: streaks, grime, rust runs, salt crust; about 8 s a material, no model, no upload.",
         "neyvia.image.* when a painted one-off picture is wanted; neyvia.forge.model3d to texture a model inside Blender.",
         how="Give out; pick materials from texture.list; set age and climate (sea, city, dry, none). Open NAME-preview.png and a 1:1 albedo crop; receipt.json has the checks per material; roblox/ holds the 1024 cuts.",
         pitfalls=("ok=true checks seams and values, not taste: look at the lit preview and a full-size crop.", "Roblox takes at most 1024 px; the 4K masters are for Blender, Unity and trailer shots."),
         example='neyvia.texture.make(out="<project>/textures", materials=["brick","hullplate"], size=4096, age=40, climate="sea")',
         source="tool:neyvia.texture.make",
         cues=("texture", "textures", "material", "pbr", "4k texture", "normal map", "roughness map", "albedo", "seamless", "tileable", "brick texture", "wood texture", "metal texture", "weathering")),
    Rung("tool:art.judge", "tool", "neyvia.art.judge",
         "measure a frame's art direction: two-value read, thumbnail squint, palette scheme and saturation budget, where the eye lands and what competes, detail lead, horizon tilt, banding, silhouette; art.rank orders variants.",
         "eyes for taste itself; neyvia.laya.* lenses for UI defects.",
         how="Give image (PNG); add intent (focus [x,y], sat_budget, key, scheme) when you know what the frame must do; overlay=PATH draws the eye rings and the two-value read to look at.",
         pitfalls=("A frame can pass every lens and still be dull, or break one on purpose: the lenses measure, they do not decide.", "Crop away editor chrome first: a white title bar wins the eye."),
         example='neyvia.art.judge(image="<frame>.png", focus=[0.62,0.4], sat_budget=0.12, overlay="<frame>-judged.png")',
         source="tool:neyvia.art.judge",
         cues=("composition", "art direction", "focal point", "value structure", "notan", "squint test", "palette", "colour harmony", "saturation", "rule of thirds", "frame review", "shot review", "readability", "silhouette")),
    Rung("tool:art.shelf", "tool", "neyvia.art.shelf",
         "make and choose a Roblox game icon or thumbnail: art.cut cuts candidates from game frames around what the eye lands on; art.shelf ranks them, at the size players see, by how hard they pull the eye beside neighbouring games.",
         "art.judge for a full-size frame's composition; image generation when there is no game frame to cut from.",
         how="art.cut(image=<4K frame>, kind=icon|thumb, out=DIR, safe=[0,0.09,1,0.84] to leave the HUD out), then art.shelf(images=<candidates>, kind, neighbours=<other games' icons or frames>, sheet=PATH) and look at the sheet at 100%.",
         pitfalls=("Capture frames with the HUD hidden: a HUD bar in a crop warns ui_panels and loses points.", "Without neighbours the candidates only compete with each other; give real neighbours for shelf_pull to mean something.", "Measured pull is not click-through: look at the sheet, then A/B on Roblox if the game allows it."),
         example='neyvia.art.cut(image="<frame>.png", kind="icon", out="<dir>", safe=[0,0.09,1,0.84])',
         source="tool:neyvia.art.shelf",
         cues=("roblox icon", "game icon", "thumbnail", "store page", "click", "clicks", "discovery", "shelf", "storefront", "capsule", "key art", "promo art")),
    Rung("tool:gamedev.status", "tool", "neyvia.gamedev.status",
         "build inside a real game editor (Unity, Godot, Roblox Studio, Blender, Browser 3D): see which are installed and connected, then act on a live session and read its receipt.",
         "neyvia.image.model3d to make the asset itself; a web page when the person only wants to try an idea quickly.",
         how="gamedev.status, then gamedev.sessions; gamedev.setup copies the bridge into a project; gamedev.action queues one editor action and gamedev.wait returns its receipt.",
         pitfalls=("An installed editor is not a connected one: the project must be open in it.", "Validate a GLB with gamedev.asset_validate before loading it."),
         example='neyvia.gamedev.status()',
         source="tool:neyvia.gamedev.status", cues=("unity", "godot", "roblox", "game editor", "editor", "scene", "playtest", "game engine", "level")),
    Rung("tool:gamedev.unity_change", "tool", "neyvia.gamedev.unity_change",
         "change and play a Unity project hidden, then have LAYA judge the run: scripts, objects, imported models, frames from editor and play mode.",
         "a live editor session (gamedev.unity_editor) when many small edits follow each other.",
         how="gamedev.unity_status lists projects; unity_change does one change and plays it; gamedev.unity_judge(project, brief={objects, moves, visibleChange}) says if it landed. Manual chapter game-dev.unity.",
         pitfalls=("A compile pass is not a result: look at the run's sheet.png.", "A project open in a Unity window cannot be run hidden."),
         example='neyvia.gamedev.unity_judge(project="C:/Games/first-level")',
         source="tool:neyvia.gamedev.unity_change", cues=("unity project", "unity scene", "unity game", "unity level", "c# script in unity")),
    Rung("tool:roblox.judge", "tool", "neyvia.roblox.judge",
         "know if a Roblox place can really be finished: LAYA judges the reach check, script errors and the newest play test of that exact version (the judge reads it; only roblox.studio_test starts Studio).",
         "roblox.check alone when only the script text changed and no one claims it plays.",
         how="roblox.status lists places; roblox.studio_test(place) plays it hidden; roblox.judge(place, brief={played: true, reachedGoal: true}).",
         pitfalls=("A clean check is not a played place.", "Studio must be signed in once on this PC."),
         example='neyvia.roblox.judge(place="C:/Games/sky-run/build/place.rbxlx", brief={"played": True, "reachedGoal": True})',
         source="tool:neyvia.roblox.judge", cues=("roblox place", "roblox game", "rbxlx", "obby", "play test the place", "roblox level")),
    Rung("tool:security.scan", "tool", "neyvia.rea.security_scan",
         "find known vulnerabilities in a project: dependencies from lockfiles checked against OSV, CISA KEV and EPSS, with LAYA's verdict (neyvia.security.judge).",
         "rea.vuln_lookup for one package or CVE; code review for bugs no database knows about.",
         how="rea.security_scan(path), then security.judge(path=path); after updating, scan again: that second scan is the proof. Manual security.",
         pitfalls=("No known problem is not proof of safety.", "Offline scans leave packages unchecked."),
         example='neyvia.rea.security_scan(path="C:/Projects/my-app")',
         source="tool:neyvia.rea.security_scan", cues=("security scan", "vulnerability", "vulnerabilities", "cve", "vulnerable dependencies", "security audit", "is this dependency safe", "safe to ship", "safe to release")),
    Rung("tool:decompile.judge", "tool", "neyvia.rea.inspect",
         "look inside a program, archive or database without running it: format, imports, sections, text inside, .NET types, with claims checked by neyvia.decompile.judge.",
         "workspace.read for source files; a debugger or a real run only with the user's yes.",
         how="rea.inspect(path) first, then rea.binary, rea.strings, rea.managed or rea.archive; decompile.judge(path, brief={imports, strings}) confirms a claim. Manual decompile.",
         pitfalls=("A string or an import is a lead, not behaviour.", "Never run the sample to find out."),
         example='neyvia.rea.inspect(path="C:/Tools/unknown.exe")',
         source="tool:neyvia.rea.inspect", cues=("decompile", "reverse engineer", "reverse engineering", "what does this exe", "inside this binary", "disassemble", "look inside this program", "exe", "dll", "without running")),
    Rung("tool:parallel.start", "tool", "neyvia.parallel.start",
         "split a large job across helpers: one main agent and one to eight workers, each on its own branch, checked and merged at the end.",
         "doing it alone when the parts depend on each other step by step; neyvia_ask_user when the split itself is the person's decision.",
         how="Give the goal and one track per independent part, each with the model that fits it: a strong one (Sol) for the hard part, a middle one (Terra) for routine parts. The person's plan limits apply.",
         pitfalls=("Tracks must not touch the same files.", "Each worker gets only its track text: put what it needs to know in it."),
         example='neyvia.parallel.start(goal="Stance demo", tracks=[{"name": "arena art"}, {"name": "combat"}])',
         source="tool:neyvia.parallel.start",
         cues=("sub-agents", "subagents", "sub agents", "spawn", "workers", "helpers", "in parallel", "delegate", "split the work", "several agents", "team of agents")),
    Rung("tool:notify", "tool", "neyvia.notify",
         "record an update in the person's notification history without interrupting them.",
         "neyvia_ask_user for a choice; your reply when they are watching the chat.",
         example='neyvia.notify(message="Scraper finished: 120 chapters saved", level="success")',
         source="tool:neyvia.notify", cues=("notify", "notification", "let them know", "tell them when", "ping", "alert")),
)

UI_RUNGS = (
    Rung("ui:question-card", "ui", "question card",
         "The person answers through the question card from neyvia_ask_user; it shows buttons and the turn waits for them.",
         "ending your reply with 'Should I...?' or 'Let me know': no buttons appear, and the turn ends as if done.",
         how="Ask with the question tool, then stop. If you can settle it yourself, decide and say what you chose.",
         pitfalls=("A question in prose is invisible to Neyvia's attention list: the person may never see it is waiting.",),
         example='neyvia_ask_user(question="Keep the old layout as a fallback?", options=["Yes (Recommended)", "No"])',
         source="text:question", cues=ASK_CUES),
    Rung("ui:browser-pane", "ui", "browser pane",
         "The person can click a page only while the browser pane shows it: open it in webview2, call pane.show(kind=\"browser\"), then ask them to act.",
         "an obscura or headless tab, or a tab opened without pane.show: the person cannot see or click it.",
         how="1) neyvia.browser.open(url, engine=\"webview2\") 2) neyvia.pane.show(kind=\"browser\") 3) neyvia_ask_user(\"Sign in on the page I opened, then press Done\", [\"Done\"]) 4) end the turn.",
         pitfalls=("Never type the person's password or answer a captcha for them.",
                   "Saying 'I opened the page' is not enough: the pane must be shown."),
         example='neyvia.browser.open(url="https://github.com/login", engine="webview2"); neyvia.pane.show(kind="browser", target="")',
         source="manual:browser", cues=ACT_CUES + ("browser pane", "browser")),
    Rung("ui:preview", "ui", "preview pane",
         "a running app, page, game or computer-use window is visible to the person only in the preview pane: pane.show(kind=\"preview\").",
         "a headless render or a screenshot path: the person sees nothing until the pane shows.",
         how="Start or open the preview (design.preview.open, mobile.preview, cua), then pane.show(kind=\"preview\"). The person can take over there.",
         example='neyvia.pane.show(kind="preview", target="")',
         source="manual:computer-use/drive",
         cues=("preview", "demo", "show them the app", "running app", "game", "watch it", "try it", "see it", "mod install", "build it")),
    Rung("ui:what-the-person-sees", "ui", "what the person sees",
         "The person sees the chat, its cards and the panes on their stage; never your tool results or files unless you show or link them.",
         "assuming they saw a file or result because a tool returned it.",
         how="Show results with pane.show or link the output; say in one line what is now on their screen.",
         source="text:sees", cues=("show", "result", "results", "output", "file", "see", "visible", "screen")),
    Rung("ui:neyvia-ui-block", "ui", "neyvia-ui block",
         "a small interactive control in your reply (sliders, choices, compare, steps) drawn from Neyvia's components; Send returns its state.",
         "the question card when you need one answer before you can continue.",
         how="Optional, nonblocking report in the chat. Use neyvia.report-cards(action=\"build\", report=\"first-look\", data={...}); emit its text. Level 3 has media fields, five reports, saved removal and structured replies.",
         example='```neyvia-ui\n{"title":"Pick a palette","state":{"p":"green"},"ui":[{"type":"choice","bind":"p","options":["green","sunset"]}],"send":"Use this"}\n```',
         source="text:genui", cues=("report", "brief", "first look", "pause", "scoreboard", "image", "audio", "approve", "compare", "options", "settings", "try values", "slider", "calculator", "pick", "tradeoff", "configure")),
)

OFFER_RUNGS = (
    Rung("offer:inspiration-image", "offer", "inspiration image",
         "you can offer to generate an inspiration image (neyvia.image.generate) when the person describes a look, scene, character or design idea.",
         how="Offer in one line; generate only after they say yes (it needs approval).",
         source="tool:neyvia.image.generate",
         cues=("design", "look", "style", "idea", "logo", "scene", "character", "mood", "landing", "theme", "art", "visual", "redesign")),
    Rung("offer:compare-control", "offer", "compare control",
         "you can offer a neyvia-ui control so the person compares options or tries values themselves.",
         source="text:genui", cues=("report", "brief", "first look", "pause", "scoreboard", "image", "audio", "approve", "compare", "options", "which", "tradeoff", "settings", "choose", "pick")),
    Rung("offer:show-preview", "offer", "show the preview",
         "you can offer to show the running result in the preview pane while you work.",
         source="manual:computer-use/drive", cues=("build", "app", "page", "game", "mod", "site", "website", "install")),
    Rung("offer:follow-up", "offer", "follow-up task",
         "you can propose a follow-up task with neyvia.suggest(title, brief, why) instead of doing it now.",
         source="tool:neyvia.suggest", cues=("later", "follow", "next", "also", "todo", "afterwards", "another time")),
)

TEXT_SOURCES = {
    "question": "The question tool writes a durable pending question; Neyvia shows it as a card with buttons in the chat and in Needs you. The run pauses until the person answers. A question written in the reply text has none of this.",
    "sees": "The person's screen: the sidebar, the chat (messages, cards, chips) and the stage panes (browser, preview, file, diff, outputs, terminal, question). Tool results stay in the activity log unless shown with pane.show or linked.",
}


def _genui_text() -> str:
    try:
        from .neyvia_awareness import GENUI_PROMPT
        from .report_cards import guide
        return GENUI_PROMPT + "\n" + guide()
    except Exception:  # noqa: BLE001 - the ladder works without the UI catalog
        return ""


def _overrides(root: Path) -> dict[str, str]:
    path = Path(root) / ".agent_control" / "ladder" / "contrasts.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and v.strip()} if isinstance(data, dict) else {}


# ----------------------------------------------------------------------------------------------- manuals as skills

_MANUAL_CACHE: dict[str, Any] = {}


def _manual_rows() -> list[dict[str, str]]:
    cached = _MANUAL_CACHE.get("rows")
    if cached is not None:
        return cached
    rows = []
    config = Path(__file__).resolve().parents[2] / "config" / "neyvia_manuals.json"
    try:
        for row in json.loads(config.read_text(encoding="utf-8")).get("manuals", []):
            if row.get("id") and row.get("description"):
                rows.append({"id": str(row["id"]), "description": str(row["description"]), "cl": str(row.get("clSource") or "")})
    except (OSError, ValueError):
        rows = []
    _MANUAL_CACHE["rows"] = rows
    return rows


def _taste_lines(manual_id: str, limit: int = 12) -> tuple[str, ...]:
    """The manual's own guidance (M) and pitfall (X) lines: the taste that used to sit in every turn's start."""
    key = "taste:" + manual_id
    if key in _MANUAL_CACHE:
        return _MANUAL_CACHE[key]
    row = next((r for r in _manual_rows() if r["id"] == manual_id), None)
    lines: list[str] = []
    if row and row["cl"]:
        try:
            text = (Path(__file__).resolve().parents[2] / row["cl"]).read_text(encoding="utf-8")
        except OSError:
            text = ""
        for line in text.splitlines():
            if line.startswith(("X ", "M ")):
                body = re.sub(r'\s+src:"[^"]*".*$', "", line)
                lines.append(body[:260])
            if len(lines) >= limit:
                break
    _MANUAL_CACHE[key] = tuple(lines)
    return _MANUAL_CACHE[key]


def _skill_rung(row: dict[str, str]) -> Rung:
    return Rung("skill:" + row["id"], "skill", row["id"], f"manual {row['id']}: {row['description']}",
                how=f'Level 3 loads it: neyvia.manual.load(id="{row["id"]}", chapter="overview"), or help("{row["id"]}") in CL.',
                source="manual:" + row["id"], cues=())


@lru_cache(maxsize=512)
def _manual_terms(identity: str, description: str) -> frozenset[str]:
    """Index shipped manual text only. Never cache requests, matches or overrides."""
    return frozenset(_stem(t) for t in _tokens(identity.replace("-", " ") + " " + description))


def _match_skills(need: str, root: Path, limit: int) -> list[Rung]:
    words = {_stem(t) for t in _tokens(need)}
    if not words:
        return []
    scored = []
    for row in _manual_rows():
        hay = _manual_terms(row["id"], row["description"])
        hits = len(words & hay)
        if row["id"] in need.lower():
            hits += 3
        if hits >= 2 or (hits and len(words) <= 2):
            scored.append((hits, row))
    scored.sort(key=lambda item: -item[0])
    return [_skill_rung(row) for _, row in scored[:limit]]


def _skill_card(rung_id: str, root: Path) -> Rung | None:
    manual_id = rung_id.split(":", 1)[1]
    row = next((r for r in _manual_rows() if r["id"] == manual_id), None)
    if row is None:
        return None
    return replace(_skill_rung(row), taste=_taste_lines(manual_id))


def _manual_level3(ref: str, root: Path) -> dict[str, Any]:
    manual_id, _, chapter = ref.partition("/")
    try:
        from .neyvia_manuals import get_manual, render
        manual = get_manual(manual_id)
        chapters = list((manual.get("chapters") or {}).keys())
        chapter = chapter if chapter in chapters else ("overview" if "overview" in chapters else (chapters[0] if chapters else ""))
        text = render(manual, chapter) if chapter else ""
        return {"source": "manual", "id": manual_id, "chapter": chapter, "chapters": chapters, "text": str(text)[:12000]}
    except Exception as exc:  # noqa: BLE001 - level 3 says where to look even when the manual can't render here
        return {"source": "manual", "id": manual_id, "chapter": chapter,
                "next": f'neyvia.manual.load(id="{manual_id}", chapter="{chapter or "overview"}")', "note": str(exc)[:200]}


# ----------------------------------------------------------------------------------------------- the ladder

def _builtin_rungs() -> tuple[Rung, ...]:
    return TOOL_RUNGS + UI_RUNGS + OFFER_RUNGS


def _score(need: str, rung: Rung) -> int:
    text = f" {_plain(need)} "
    score = 0
    for cue in rung.cues:
        phrase = f" {_plain(cue)} "
        if phrase.strip() and phrase in text:
            score += 3 + phrase.count(" ") - 2  # multi-word cues weigh more
    name_words = {_stem(t) for t in _tokens(rung.name.replace(".", " ").replace("_", " "))}
    score += 2 * len(name_words & {_stem(t) for t in _tokens(need)})
    return score


def split_needs(text: str) -> list[str]:
    body = re.sub(r"^\s*needs\s*:\s*", "", str(text or "").strip(), flags=re.I)
    parts = [p.strip(" .-•\t") for p in re.split(r"[;\n]|•", body)]
    return [p for p in parts if len(p) > 1][:MAX_NEEDS]


def parse_needs_line(reply: str) -> tuple[list[str], str]:
    """A reply that opens with a ``needs:`` line: (needs, the reply without that line). Works for any harness."""
    text = str(reply or "")
    match = re.match(r"\s*needs\s*:\s*([^\n]+)\n?", text, flags=re.I)
    if not match:
        return [], text
    return split_needs(match.group(1)), text[match.end():].lstrip("\n")


def answer(needs: str | list[str], root: str | Path, *, search: Callable[[str, int], list[dict[str, Any]]] | None = None,
           harness: str = "native", per_need: int = LEVEL1_PER_NEED) -> dict[str, Any]:
    """Level 1 for every need: up to ``per_need`` rungs each, plus offers for the whole line."""
    root = Path(root)
    items = needs if isinstance(needs, list) else split_needs(needs)
    overrides = _overrides(root)
    builtin = _builtin_rungs()
    registered = sources()
    out, offers, seen_offers = [], [], set()
    for need in items:
        scored = sorted(((s, r) for r in builtin if r.kind != "offer" and (s := _score(need, r)) >= 3),
                        key=lambda item: -item[0])
        # UI facts first: they are what weak models miss. The chat card is the exception: its cues name what it can draw
        # (report, image, brief), so a tool that fits the need better leads ("a cited research report" is research).
        tool = max((s for s, r in scored if r.kind != "ui"), default=0)
        picks = [r for s, r in sorted(scored, key=lambda item: 0 if item[1].kind == "ui" and (
            item[1].id != "ui:neyvia-ui-block" or item[0] >= tool) else 1)]
        for kind, source in registered.items():
            if source.match is not None:
                try:
                    picks.extend(source.match(need, root, per_need))
                except Exception:  # noqa: BLE001 - one broken source never hides the others
                    continue
        if len(picks) < per_need:
            picks.extend(_match_skills(need, root, 1))
        if len(picks) < per_need and search is not None:
            try:
                for row in search(need, 2):
                    name = str(row.get("name") or "")
                    if name in {NEEDS_TOOL, LADDER_TOOL, NATIVE_NEEDS_TOOL, NATIVE_LADDER_TOOL}:
                        continue  # the step itself is never an answer to a need
                    if name and not any(p.name.endswith(name.removeprefix("neyvia.")) for p in picks):
                        picks.append(Rung("tool:" + name, "tool", name, _first_sentences(row.get("description"), 180),
                                          source="tool:" + name))
            except Exception:  # noqa: BLE001
                pass
        unique, ids = [], set()
        for rung in picks:
            if rung.id not in ids:
                ids.add(rung.id)
                unique.append(replace(rung, not_this=overrides.get(rung.id, rung.not_this)))
        rows = [_named(r, harness) for r in unique[:per_need]]
        out.append({"need": need, "matches": [{"id": r.id, "kind": r.kind, "line": r.line()} for r in rows],
                    "unmatched": not rows})
        for rung in OFFER_RUNGS:
            if rung.id not in seen_offers and _score(need, rung) >= 3:
                seen_offers.add(rung.id)
                offers.append({"id": rung.id, "line": rung.line()})
    text = render_level1(out, offers[:2])
    return {"schema": LADDER_SCHEMA, "level": 1, "needs": out, "offers": offers[:2], "text": text,
            "next": f"{LADDER_TOOL}(id, level=2) for a card with pitfalls and an example; level=3 for the source."}


def _named(rung: Rung, harness: str) -> Rung:
    # Every rung that mentions the question tool says it in this harness's name (browser-pane's steps do too).
    name = ASK_NAMES.get(harness, "neyvia_ask_user")
    swap = lambda s: s.replace("neyvia_ask_user", name)  # noqa: E731
    return replace(rung, name=name if rung.id == "tool:ask_user" else rung.name, use=swap(rung.use),
                   not_this=swap(rung.not_this), how=swap(rung.how), example=swap(rung.example),
                   pitfalls=tuple(swap(p) for p in rung.pitfalls))


def _first_sentences(text: Any, limit: int) -> str:
    """Whole sentences up to the limit, so a registry description never stops mid-clause."""
    flat = " ".join(str(text or "").split())
    if len(flat) <= limit:
        return flat
    cut = flat[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    return cut[:end + 1] if end > 40 else cut.rsplit(" ", 1)[0] + "..."


def render_level1(rows: list[dict[str, Any]], offers: list[dict[str, Any]]) -> str:
    lines = []
    for row in rows:
        lines.append("need: " + row["need"])
        if row["unmatched"]:
            lines.append("  - nothing on the ladder; try neyvia.tools.search or say it differently")
        lines.extend("  - " + m["line"] for m in row["matches"])
    if offers:
        lines.append("offers:")
        lines.extend("  - " + o["line"] for o in offers)
    firsts = {row["matches"][0]["id"] for row in rows if row["matches"]}
    if firsts & {"ui:question-card", "tool:ask_user"}:
        # Replays showed weak models naming the question as a need and then exploring for the whole turn first.
        lines.append("Ask first: when their answer changes what you do, put the question on the question card now, "
                     "before other work, then end the turn and wait.")
    lines.append(f"Level 2 (pitfalls, example): {LADDER_TOOL}(id=\"<id>\", level=2). Level 3 (source): level=3.")
    return "\n".join(lines)


def find(rung_id: str, root: str | Path, harness: str = "native") -> Rung | None:
    root = Path(root)
    rung_id = str(rung_id or "").strip()
    bare = rung_id.split(":", 1)[-1].removeprefix("neyvia.").replace("_", ".")
    for rung in _builtin_rungs():
        names = {rung.id.split(":", 1)[-1], rung.name.removeprefix("neyvia.").replace("_", ".")}
        if rung.id == rung_id or rung.name == rung_id or (rung_id.split(":", 1)[0] in {rung.kind, bare} and bare in names):
            return _named(replace(rung, not_this=_overrides(root).get(rung.id, rung.not_this)), harness)
    kind = rung_id.split(":", 1)[0]
    if kind == "skill":
        return _skill_card(rung_id, root)
    source = sources().get(kind)
    if source is not None and source.card is not None:
        return source.card(rung_id, root)
    return None


def ladder(rung_id: str, level: int, root: str | Path, *, harness: str = "native",
           describe: Callable[[str], dict[str, Any]] | None = None) -> dict[str, Any]:
    """Level 2 (card) or level 3 (source) for one rung id from a level-1 answer."""
    root = Path(root)
    level = max(1, min(int(level or 2), 3))
    rung = find(rung_id, root, harness)
    kind = str(rung_id).split(":", 1)[0]
    if rung is None and level < 3:
        raise KeyError(f"Unknown ladder id: {rung_id}. Use the ids a neyvia.needs answer listed.")
    if level == 1:
        return {"schema": LADDER_SCHEMA, "level": 1, "id": rung.id, "line": rung.line()}
    if level == 2:
        return {"schema": LADDER_SCHEMA, "level": 2, **rung.card()}
    ref = (rung.source if rung else "") or ""
    source_kind, _, target = ref.partition(":")
    if kind in sources() and sources()[kind].level3 is not None and source_kind not in {"tool", "manual", "text"}:
        return {"schema": LADDER_SCHEMA, "level": 3, "id": rung_id, **sources()[kind].level3(rung_id, root)}
    if source_kind == "tool":
        detail: dict[str, Any] = {"source": "tool", "tool": target}
        if describe is not None:
            try:
                detail["schema"] = describe(target)
            except Exception as exc:  # noqa: BLE001
                detail["note"] = str(exc)[:200]
        detail.setdefault("next", f'neyvia.tools.describe(name="{target}")')
        return {"schema": LADDER_SCHEMA, "level": 3, "id": rung_id, **detail}
    if source_kind == "manual":
        return {"schema": LADDER_SCHEMA, "level": 3, "id": rung_id, **_manual_level3(target, root)}
    if source_kind == "text":
        text = _genui_text() if target == "genui" else TEXT_SOURCES.get(target, "")
        return {"schema": LADDER_SCHEMA, "level": 3, "id": rung_id, "source": "text", "text": text}
    if kind in sources() and sources()[kind].level3 is not None:
        return {"schema": LADDER_SCHEMA, "level": 3, "id": rung_id, **sources()[kind].level3(rung_id, root)}
    raise KeyError(f"No level 3 source for {rung_id}")


# ----------------------------------------------------------------------------------------------- weak models

# Model identity, not task: these families get the forced needs step and the slim start.
_WEAK = re.compile(r"(haiku|flash|deepseek|\bmini\b|-mini|mini-|nano|lite\b|-lite|small|glm|kimi|qwen|minimax|gemma|"
                   r"llama|mistral|phi-|\bluna\b|-luna|grok-3-mini|ministral|codestral|\b[0-9]{1,2}b\b)", re.I)


def is_weak_model(provider: str = "", model: str = "") -> bool:
    """Decide by identity, like model_assistance. NEYVIA_NEEDS_STEP=force|off overrides."""
    setting = os.environ.get("NEYVIA_NEEDS_STEP", "auto").strip().lower()
    if setting in {"force", "always", "on"}:
        return True
    if setting in {"off", "never", "0"}:
        return False
    return bool(_WEAK.search(f"{model or ''}"))


def needs_mode(provider: str = "", model: str = "") -> str:
    """'required' for weak models, 'optional' for strong ones, 'off' when switched off."""
    if os.environ.get("NEYVIA_NEEDS_STEP", "auto").strip().lower() in {"off", "never", "0"}:
        return "off"
    return "required" if is_weak_model(provider, model) else "optional"


# A cheap model's usual failure here is not a wrong answer but a small one: it describes the work, stops at a plan, or
# says it cannot do what its tools can. This line is given to the models that must write their needs first.
CARRY_THROUGH = (" Carry the request through: do the work with your tools rather than describe it or stop at a plan. You "
                 "can do more here than you assume, so name the need and look before saying something cannot be done. "
                 "When one way fails, try another before you stop. End by saying what is done, what is not, and why.")


def instructions(mode: str, *, harness: str = "native", prefill: str = "") -> str:
    """The system-prompt paragraph that introduces the needs step."""
    tool = NATIVE_NEEDS_TOOL if harness == "native" else ("needs" if harness == "claude-code" else NEEDS_TOOL)
    ladder_tool = NATIVE_LADDER_TOOL if harness == "native" else ("ladder" if harness == "claude-code" else LADDER_TOOL)
    example = "ask the person a question in the UI; open a page for them to sign in; past work on novel scrapers"
    if mode == "off":
        return ""
    head = (f"Needs step: before anything else in every turn, call {tool} with one short line of what you need, in plain "
            f"words, separated by semicolons (example: \"{example}\"). " if mode == "required" else
            f"Needs step (optional): when you are unsure which tool, screen or manual fits, call {tool} with a short line of "
            f"what you need (example: \"{example}\"). ")
    body = (f"It answers each need with one line per match and a 'Not this one' contrast; read the contrast. "
            f"{ladder_tool}(id, level=2) gives pitfalls and an example, level=3 the source. "
            "The person only sees the chat, its cards and the panes you show: questions go through the question tool, "
            "and a page they must act on needs the browser pane shown.")
    hint = f" Suggested from the request (correct it if wrong): needs: {prefill}." if prefill and mode == "required" else ""
    return head + body + (CARRY_THROUGH if mode == "required" else "") + hint


def slim_primer() -> str:
    """The CL primer for weak models: the 300-token primer and one line about the ladder, no manual index or UI catalog."""
    from .cl.protocol import REPO
    primer = (REPO / "docs/standard/1.1/primer.md").read_text(encoding="utf-8").strip()
    from .report_cards import prompt as report_card_prompt
    return (primer + "\n" + report_card_prompt() + "\nManuals, skills, taste lines and the neyvia-ui catalog are on the ladder: name the need in "
            f"{NATIVE_NEEDS_TOOL} and open the card ({NATIVE_LADDER_TOOL}) instead of loading whole manuals.\n")


# ----------------------------------------------------------------------------------------------- prefill and records

def prefill(message: str, history: Iterable[str] = ()) -> str:
    """A suggested needs line from the request (and the last turns), for weak models to correct."""
    text = " ".join([*list(history)[-2:], str(message or "")])[-4000:]
    picks = []
    for rung in UI_RUNGS + TOOL_RUNGS:
        if _score(text, rung) >= 3:
            picks.append(rung)
    phrases = {
        "ui:question-card": "ask the person a question in the UI", "ui:browser-pane": "open a page for the person to act on",
        "ui:preview": "show the person the running result", "tool:web.search": "quick web lookup",
        "tool:research.journey": "cited research report", "tool:memory.task.search": "past work on this",
        "tool:image.generate": "generate an image", "tool:atlas.look": "weigh the options before choosing",
        "tool:atlas.brief": "give the person the answer as a brief they can act on", "tool:image.model3d": "make a 3D model",
        "tool:gamedev.status": "build in a game editor", "tool:parallel.start": "split the work across helpers",
        "tool:gameart.animate": "animate a game character",
    }
    seen, out = set(), []
    for rung in picks:
        phrase = phrases.get(rung.id)
        if phrase and phrase not in seen:
            seen.add(phrase)
            out.append(phrase)
    if "quick web lookup" in seen and "cited research report" in seen:
        # Both matched: keep the one the request leans on, never both.
        out.remove("cited research report" if re.search(r"\b(quick|just|look up|search)\b", text, re.I) else "quick web lookup")
    return "; ".join(out[:4])


def _records_path(root: Path, session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id or "unscoped")[:120]
    return Path(root) / ".agent_control" / "needs" / f"{safe}.jsonl"


def record(root: str | Path, session_id: str, needs: list[str], *, model: str = "", source: str = "model",
           corrected_from: str = "") -> None:
    """Keep the needs per chat: prefill reads them, and a chip correction is stored next to what it corrected."""
    path = _records_path(Path(root), session_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps({"at": time.time(), "needs": needs, "model": model, "source": source,
                                     **({"correctedFrom": corrected_from} if corrected_from else {})}) + "\n")
    except OSError:
        pass


def recent(root: str | Path, session_id: str, limit: int = 3) -> list[dict[str, Any]]:
    path = _records_path(Path(root), session_id)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


# ----------------------------------------------------------------------------------------------- tool surface

NEEDS_DESCRIPTION = ("Say what you need this turn in plain words, separated by semicolons (\"ask the person a question in the UI; "
                     "open a page for them to sign in; past work on novel scrapers\"). Returns one line per match with when "
                     "to use it and a 'Not this one' contrast: tools, what the person can see, offers, manuals and memory.")
LADDER_DESCRIPTION = ("Open one id from a needs answer: level 2 is the card (how, pitfalls, taste lines, one correct example), "
                      "level 3 the source (tool schema, manual chapter, full memory entry).")
NEEDS_SCHEMA_JSON = {"type": "object", "properties": {"needs": {"type": "string", "minLength": 1, "maxLength": 600}},
                     "required": ["needs"], "additionalProperties": False}
LADDER_SCHEMA_JSON = {"type": "object", "properties": {"id": {"type": "string", "minLength": 3, "maxLength": 200},
                                                       "level": {"type": "integer", "minimum": 1, "maximum": 3}},
                      "required": ["id"], "additionalProperties": False}


def tool_specs(spec_type: Any) -> list[Any]:
    return [spec_type(name=NEEDS_TOOL, description=NEEDS_DESCRIPTION, category="tools", input_schema=NEEDS_SCHEMA_JSON,
                      aliases=("what do I need", "needs step", "which tool"), mutability_class="read"),
            spec_type(name=LADDER_TOOL, description=LADDER_DESCRIPTION, category="tools", input_schema=LADDER_SCHEMA_JSON,
                      aliases=("ladder card", "tool card"), mutability_class="read")]


def handlers(registry: Any) -> dict[str, Callable[[dict[str, Any]], dict[str, Any]]]:
    root = Path(getattr(registry, "root", "."))

    def search(query: str, limit: int) -> list[dict[str, Any]]:
        return registry.search(query, limit=limit) if hasattr(registry, "search") else []

    def describe(name: str) -> dict[str, Any]:
        return registry.describe(name) if hasattr(registry, "describe") else {}

    return {NEEDS_TOOL: lambda args: needs_call(root, args, search=search),
            LADDER_TOOL: lambda args: ladder(str(args.get("id") or ""), int(args.get("level") or 2), root,
                                             harness=str(args.get("harness") or "native"), describe=describe)}


def needs_call(root: str | Path, args: dict[str, Any], *, search=None, session_id: str = "", model: str = "",
               harness: str = "native") -> dict[str, Any]:
    needs = split_needs(str(args.get("needs") or ""))
    if not needs:
        raise ValueError("needs must name at least one need, e.g. \"ask the person a question in the UI\"")
    result = answer(needs, root, search=search, harness=str(args.get("harness") or harness))
    if session_id:
        record(root, session_id, needs, model=model)
    return {"schema": NEEDS_SCHEMA, "ok": True, **result}


def _builtin_memory_card(rung_id: str, root: Path) -> Rung | None:
    return None


# The memory slot starts empty (CC1 fills it); the built-in tool rung memory.task.search answers "past work" meanwhile.

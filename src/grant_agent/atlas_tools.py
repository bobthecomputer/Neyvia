"""Idea Atlas tools for agents (any harness, through the Neyvia tool registry).

One loop for any design or problem: look -> scout -> add -> look -> propose -> test.
The agent is the generator; the atlas shows where it has not looked, pushes
when it circles one spot, refuses copies and reads the evidence itself.
"""
from __future__ import annotations

from pathlib import Path

_STR = {"type": "string"}
_ITEM = {"type": "object", "additionalProperties": False, "required": ["kind", "text"], "properties": {
    "kind": {"type": "string", "enum": ["goal", "existing", "question", "preference"], "description": "goal = what must be true when this is solved; existing = something that already exists (prior art, a current feature, a known approach, an earlier attempt); question = something the person asked, word for word (it must be answered in the brief); preference = something this person always wants (kept for every atlas; every brief must say how it meets it)"},
    "title": {"type": "string", "minLength": 1, "maxLength": 120}, "text": {"type": "string", "minLength": 1, "maxLength": 1200},
    "tags": {"type": "array", "maxItems": 12, "items": {"type": "string", "maxLength": 40}},
    "proven": {"type": "integer", "minimum": 0, "maximum": 3, "description": "existing only: 0 claimed, 1 works somewhere, 2 well established, 3 strongly proven. Base it on evidence you saw."},
    "source": {"type": "string", "maxLength": 300, "description": "where you saw it: file path, URL, the operator's message"},
    "measures": {"type": "object", "additionalProperties": {"type": "number"}, "description": "optional measured numbers about this item"}}}
_IDEA = {"type": "object", "additionalProperties": False, "required": ["title", "text"], "properties": {
    "title": {"type": "string", "minLength": 1, "maxLength": 120},
    "text": {"type": "string", "minLength": 40, "maxLength": 1200, "description": "how it works, concretely; not a slogan"},
    "tags": {"type": "array", "maxItems": 12, "items": {"type": "string", "maxLength": 40}},
    "spot": {"type": "string", "description": "id of the empty spot it aims at, from atlas.look"},
    "serves": {"type": "array", "maxItems": 6, "items": {"type": "string"}, "description": "titles or ids of the goals this idea is for; once it passes its test those goals count as covered"},
    "lens": {"type": "string", "description": "id of the method used, from methodsNotTriedYet"}}}
_CHECK = {"type": "object", "required": ["type"], "properties": {
    "type": {"type": "string", "enum": ["file_contains", "json_value", "json_number", "judge"]},
    "path": {"type": "string", "description": "evidence file inside the workspace, written by real work (a test run, a benchmark, a contract marker)"},
    "text": _STR, "pointer": {"type": "string", "description": "JSON pointer such as /results/0/score"}, "equals": {},
    "min": {"type": "number"}, "max": {"type": "number"},
    "scale": {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "number"}, "description": "[worst, best]: ranks ideas against each other in a square"},
    "domain": {"type": "string", "enum": ["atlas-chronos", "atlas-spy", "atlas-duel", "atlas-campaign", "atlas-pacing", "architecture"]}, "artifact": {"type": "object"}, "context": {"type": "object"}}}

from .atlas_brief_spec import BRIEF_LISTS, BRIEF_TEXT, GENERAL_LISTS, GENERAL_TEXT

_DEFINITIONS = [
    ("atlas.look",
     "Idea Atlas. Use it whenever you design something or work a problem with more than one way forward, before you settle, "
     "and again when you feel stuck. Pass question to open (or resume) an atlas for the problem; pass atlas to re-read one. "
     "It answers with: goals nothing covers yet, empty spots next to proven work, blind spots the question did not mention, "
     "the map in a few named regions with how many you have looked at, regions no goal mentions, a warning when you circle "
     "one spot, methods you have not tried, and the next moves. Pass region to list everything in one region, and show=true whenever a person asked for this or has to choose: you get a card to put in your reply, and the conversation is where people read an atlas. "
     "Then: atlas.scout (find what exists), atlas.add (goals and what exists), atlas.propose (your ideas), atlas.test (real evidence). No arguments lists atlases.",
     "artifact_write", {"question": {"type": "string", "maxLength": 1200}, "title": {"type": "string", "maxLength": 90}, "atlas": _STR,
                        "region": {"type": "string", "description": "id or name of one region from an earlier look: lists everything in it"},
                        "detail": {"type": "boolean", "description": "true returns the longer lists (every goal, blind spots, best per square); the default is short on purpose"},
                        "kit": {"type": "string", "enum": ["game"], "description": "when opening: the kind of thing being designed, so the atlas can list everything a complete proposal must decide (set automatically for a game)"},
                        "show": {"type": "boolean", "description": "true also returns a ready card for the person (a neyvia-ui block: the numbers, the regions, what nobody looked at and a choice of next moves they can send back); paste it in your reply"}}, []),
    ("atlas.add",
     "Add goals (what must be true when solved) and what already exists (prior art, current features, known approaches, earlier "
     "attempts, each with a proven level 0-3 and a source) to an Idea Atlas. At least 6 existing things are needed before empty "
     "spots can be found. Repeats are skipped.",
     "artifact_write", {"atlas": _STR, "items": {"type": "array", "minItems": 1, "maxItems": 60, "items": _ITEM}}, ["atlas", "items"]),
    ("atlas.propose",
     "Place your ideas on an Idea Atlas. Each comes back with where it landed, how new it is, its closest existing work and the "
     "goal it serves. Near-copies of existing work or of your earlier ideas are refused with what they copy. Ideas stay untested.",
     "artifact_write", {"atlas": _STR, "ideas": {"type": "array", "minItems": 1, "maxItems": 12, "items": _IDEA}}, ["atlas", "ideas"]),
    ("atlas.test",
     "Judge one Idea Atlas idea from real evidence. Do the work with your normal tools, write the result to a file in the "
     "workspace, then name it here: the host reads the file itself (file_contains, json_value, json_number with min/max and an "
     "optional [worst, best] scale) or runs a frozen judge. Your own opinion cannot pass an idea. The best passing idea in each "
     "map square is kept.",
     "artifact_write", {"atlas": _STR, "idea": _STR, "check": _CHECK, "summary": {"type": "string", "maxLength": 600}}, ["atlas", "idea", "check"]),
    ("atlas.scout",
     "Find what already exists around you before you propose: Neyvia tools you have, feature families, files in the workspace "
     "and things mapped in other atlases, ranked for a query (or, with only atlas, for its least covered goal). Use it when "
     "you are not sure you have seen every option, and before you tell anyone you cannot do something. With no arguments it "
     "lists what you can do here, counted from the live tool registry. Finds are leads: read the ones that matter.",
     "read", {"atlas": _STR, "query": {"type": "string", "maxLength": 600}, "limit": {"type": "integer", "minimum": 1, "maximum": 10}}, []),
    ("atlas.brief",
     "Write the answer the person asked for. When someone asks whether their idea is good, what is wrong with it, or to improve it, they want a proposal, "
     "not a map or test numbers: a direct answer to every question they asked, the choices that shape the result with at least three real options each and your pick, a verdict, what is wrong as first described, the improved version, what you do moment to moment, what makes it feel real, "
     "the loop, what holds the hours together, how it works on their device, what makes it theirs, the first thing to build and what nobody knows yet. "
     "That is the shape for a game. For anything else (a feature, a tool, a plan) the brief says how it works in practice (use), where it fits (fit), "
     "what decides whether it works (works) and how it unfolds (steps) instead of play, feel, loop, structure and device; pass only atlas to see which fields it needs. "
     "Pass atlas and brief to store it (an incomplete brief, or one written in percentages and scores, is refused); pass only atlas to read it; "
     "pass report=true to get every brief in ranked order as one text to give the person.",
     "artifact_write", {"atlas": {"type": "string"}, "report": {"type": "boolean"}, "group": {"type": "string", "maxLength": 60, "description": "with report: only atlases whose title contains this"},
                        "brief": {"type": "object", "additionalProperties": False, "properties": {
                            "title": {"type": "string", "maxLength": 80, "description": "a working title"},
                            "verdict": {"type": "string", "enum": ["build it", "good with changes", "rethink", "drop"]},
                            "rank": {"type": "integer", "minimum": 1, "maximum": 50, "description": "its place among the ideas the person gave you, 1 = strongest"},
                            "rankWhy": {"type": "string", "maxLength": 300},
                            "answers": {"type": "array", "maxItems": 24, "description": "one direct answer to each question the person asked (the atlas lists them); a brief is refused while one is unanswered",
                                        "items": {"type": "object", "additionalProperties": False, "required": ["question", "answer"], "properties": {
                                            "question": {"type": "string", "maxLength": 400}, "answer": {"type": "string", "minLength": 20, "maxLength": 800}}}},
                            "decisions": {"type": "array", "minItems": 1, "maxItems": 14, "description": "the choices that shape the result; each with at least three real options, so nobody is stuck on the first plan",
                                          "items": {"type": "object", "additionalProperties": False, "required": ["question", "options", "pick", "why"], "properties": {
                                              "question": {"type": "string", "minLength": 10, "maxLength": 240},
                                              "area": {"type": "string", "maxLength": 40, "description": "which area of the kit this decides (atlas.look lists toDecide)"},
                                              "options": {"type": "array", "minItems": 3, "maxItems": 6, "items": {"type": "object", "additionalProperties": False, "required": ["name", "gives", "costs"], "properties": {
                                                  "name": {"type": "string", "minLength": 2, "maxLength": 60}, "like": {"type": "string", "maxLength": 140, "description": "a known example"},
                                                  "colors": {"type": "array", "maxItems": 6, "items": {"type": "string"}, "description": "for a look or art style: its colours as #rrggbb, shown as swatches"},
                                                  "gives": {"type": "string", "minLength": 10, "maxLength": 280}, "costs": {"type": "string", "minLength": 10, "maxLength": 280}}}},
                                              "pick": {"type": "string", "minLength": 2, "maxLength": 240, "description": "names one option, or several when the answer is a mix"},
                                              "why": {"type": "string", "minLength": 30, "maxLength": 700}}}},
                            "chapters": {"type": "array", "maxItems": 12, "description": "the developed lists: roles or classes, equipment and abilities, the campaign act by act",
                                         "items": {"type": "object", "additionalProperties": False, "required": ["title", "lines"], "properties": {
                                             "title": {"type": "string", "minLength": 3, "maxLength": 80}, "area": {"type": "string", "maxLength": 40},
                                             "lines": {"type": "array", "minItems": 1, "maxItems": 14, "items": {"type": "string", "minLength": 8, "maxLength": 420}}}}},
                            "respects": {"type": "array", "maxItems": 40, "description": "for each thing this person always wants (atlas.look lists theyAlwaysWant): how this proposal meets it",
                                         "items": {"type": "object", "additionalProperties": False, "required": ["preference", "how"], "properties": {
                                             "preference": {"type": "string", "maxLength": 400}, "how": {"type": "string", "minLength": 15, "maxLength": 400}}}},
                            **{key: {"type": "string", "minLength": 30, "maxLength": 900, "description": what} for key, what in {**BRIEF_TEXT, **GENERAL_TEXT}.items()},
                            **{key: {"type": "array", "minItems": low, "maxItems": high, "items": {"type": "string", "minLength": 8, "maxLength": 320}, "description": what}
                               for key, (what, low, high) in {**BRIEF_LISTS, **GENERAL_LISTS}.items()}}}}, []),
    ("atlas.run",
     "Run a built Idea Atlas lab that writes and bot-playtests its own candidates (domain games; brief chronos or spy). "
     "Returns the run receipt and the best ideas.",
     "artifact_write", {"domain": {"type": "string", "enum": ["games"]}, "brief": {"type": "string", "enum": ["chronos", "spy"]},
                        "maxTargets": {"type": "integer", "minimum": 1, "maximum": 8}, "perTarget": {"type": "integer", "minimum": 1, "maximum": 8}}, ["domain", "brief"]),
]


LOOK_DESCRIPTION = _DEFINITIONS[0][1] + " In native chats the other atlas tools are neyvia.atlas.add, .propose and .test (find them with tool search)."


def tool_specs(cls):
    """Native registry specs (neyvia.atlas.*), so every harness mod routes them like any Neyvia tool."""
    return [cls(name="neyvia." + name, description=description, category="atlas",
                input_schema={"type": "object", "properties": properties, "required": required, "additionalProperties": False},
                mutability_class=mutability, parallel_safe=False)
            for name, description, mutability, properties, required in _DEFINITIONS]


def _needed(record):
    """The fields this atlas's brief needs: the game shape for a game, the general shape for anything else."""
    from .atlas_brief_spec import SHAPES, VERDICTS, shape_for
    from .options_engine import atlas_open
    shape = shape_for(atlas_open._kit(record)[0])
    text_fields, list_fields = SHAPES[shape]
    return {"shape": shape, **text_fields, **{k: v[0] for k, v in list_fields.items()}, "verdict": list(VERDICTS)}


def call(root, name, args, *, evidence_root=None, chat=""):
    from .options_engine import atlas, atlas_open
    root = Path(root).resolve()
    name = str(name).removeprefix("neyvia.")
    args = dict(args or {})
    if name == "atlas.look":
        return atlas_open.look(root, atlas_id=args.get("atlas") or None, question=args.get("question") or None, title=args.get("title") or None,
                               region=args.get("region") or None, detail=args.get("detail") is True, show=args.get("show") is True, kit=args.get("kit") or None)
    if name == "atlas.add":
        from .browser_site_policy import current_chat
        return atlas_open.add(root, args.get("atlas"), args.get("items"), chat=chat or current_chat(), project=evidence_root or root)
    if name == "atlas.propose":
        return atlas_open.propose(root, args.get("atlas"), args.get("ideas"))
    if name == "atlas.test":
        return atlas_open.test(root, args.get("atlas"), args.get("idea"), args.get("check"), args.get("summary") or "",
                               evidence_root=evidence_root)
    if name == "atlas.scout":
        return atlas_open.scout(root, args.get("atlas") or None, args.get("query") or None, workspace=evidence_root, limit=args.get("limit") or 4)
    if name == "atlas.brief":
        if args.get("report") is True:
            return atlas_open.report(root, args.get("group") or None)
        if not args.get("atlas"):
            raise ValueError("atlas is required (or report=true for every brief in ranked order)")
        if args.get("brief") is not None:
            return atlas_open.write_brief(root, args["atlas"], args["brief"])
        record = atlas_open._load(root, args["atlas"])
        return {"atlas": args["atlas"], "brief": record.get("brief"), "report": atlas_open.brief_text(record)} if record.get("brief") else {
            "atlas": args["atlas"], "brief": None, "needed": _needed(record)}
    if name == "atlas.run":
        record = atlas.run(root, args.get("domain") or "games", args.get("brief") or "chronos",
                           max_targets=int(args.get("maxTargets") or 4), per_target=int(args.get("perTarget") or 3))
        return {"run": {k: record[k] for k in ("id", "passed", "keptInArchive", "durationMs", "writer")},
                "best": [{"title": c["title"], "passed": c["judge"]["passed"], "scores": c["judge"]["scores"], "text": c["text"],
                          "landing": c["landing"]["plain"], "keptAsBestInItsSquare": c["archive"]["kept"]} for c in record["candidates"][:5]]}
    raise ValueError("Unknown atlas tool")

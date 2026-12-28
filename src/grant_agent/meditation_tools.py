"""Agent tools for sealed rooms (meditation.py): start a run, read it, and check its contracts offline."""
from __future__ import annotations

import json
import random
import re
import tempfile
import time
import uuid
from pathlib import Path

from . import meditation

_PHRASE = {"type": "string", "minLength": 1, "maxLength": 200, "writeOnly": True}
_PHRASES = {"type": "array", "items": _PHRASE, "maxItems": 12}
SCHEMAS = {
    "neyvia.meditation.challenge": {
        "type": "object", "additionalProperties": False, "required": ["claim", "boundary", "request"],
        "properties": {
            "claim": {"type": "string", "minLength": 1, "maxLength": 600, "writeOnly": True},
            "request": {"type": "string", "minLength": 1, "maxLength": 6000, "writeOnly": True,
                        "description": "Include current constraints and later corrections."},
            "boundary": {"enum": ["technical", "safety", "permission", "owner-no", "unknown"]},
            "probe": {"enum": ["counterexample", "json", "lossless", "capacity", "catalog"],
                      "description": "Try the cheapest of three outputs, compact JSON whitespace, try zlib, count distinct labels, or check a registered tool."},
            "routes": {"type": "array", "minItems": 3, "maxItems": 3, "writeOnly": True,
                       "description": "Give three approaches and comparable cost estimates. Only the cheapest needs a trial output.",
                       "items": {"type": "object", "additionalProperties": False, "required": ["approach", "cost"],
                                 "properties": {"approach": _PHRASE, "cost": {"type": "integer", "minimum": 0},
                                                "output": {"type": "string", "maxLength": 16000, "minLength": 1}}}},
            "sample": {"type": "string", "maxLength": 64000, "writeOnly": True},
            "limit": {"type": "integer", "minimum": 0, "description": "Maximum allowed bytes or distinct slots."},
            "tool": {"type": "string", "maxLength": 160, "writeOnly": True}}},
    "neyvia.meditation.review": {
        "type": "object", "additionalProperties": False, "required": ["request", "output"],
        "properties": {
            "request": {"type": "string", "minLength": 1, "maxLength": 6000, "writeOnly": True},
            "output": {"type": "string", "maxLength": 64000, "writeOnly": True, "description": "Actual deliverable text, not a completion claim."},
            "required": _PHRASES, "forbidden": _PHRASES,
            "inspection": {"type": "array", "maxItems": 8, "writeOnly": True,
                           "description": "Per ask, cite the request and actual output verbatim. Give a concrete defect or an empty issue for a clean check.",
                           "items": {"type": "object", "additionalProperties": False, "required": ["ask", "excerpt", "issue"],
                                     "properties": {"ask": _PHRASE, "excerpt": _PHRASE,
                                                    "issue": {"type": "string", "maxLength": 200}}}},
            "round": {"type": "integer", "minimum": 1, "maximum": 2}}},
    "neyvia.meditation.run": {"type": "object", "additionalProperties": False, "required": ["task"], "properties": {
        "task": {"type": "string", "minLength": 1, "maxLength": 6000,
                 "description": "The bare task, exactly as each room should see it. Leave out the chat's context on purpose."},
        "items": {"type": "integer", "minimum": 0, "maximum": 300,
                  "description": "For list answers (names, ideas, options): how many items each room writes, best first. 0 for one prose answer."},
        "rooms": {"type": "integer", "minimum": 2, "maximum": 8, "description": "Sealed rooms (default 5)."},
        "rounds": {"type": "integer", "minimum": 1, "maximum": 5, "description": "Rounds per room, the first plus pressure rounds (default 3)."},
        "material": {"type": "string", "maxLength": 60000,
                     "description": "Optional source material; split by paragraph so each room gets a different share."},
        "families": {"type": "array", "items": {"type": "string"}, "maxItems": 6,
                     "description": "Model families for rooms, e.g. [\"claude\", \"local\", \"deepseek\"]. Default: every family that answers here."},
        "models": {"type": "array", "items": {"type": "string"}, "maxItems": 8, "description": "Exact models for rooms, overriding families."},
        "compareWithPlain": {"type": "integer", "minimum": 0, "maximum": 8,
                             "description": "Also run this many plain chats (same task, no angle, no pressure) and compare how much they share."},
        "effort": {"type": "string", "enum": ["low", "medium", "high"], "description": "Claude reasoning effort for rooms (default low)."},
        "waitSeconds": {"type": "integer", "minimum": 0, "maximum": 900,
                        "description": "Wait this long for the result (default 0: return the run id at once and read it later)."}}},
    "neyvia.meditation.read": {"type": "object", "additionalProperties": False, "properties": {
        "runId": {"type": "string", "maxLength": 80, "description": "The run to read; leave out to list recent runs."},
        "waitSeconds": {"type": "integer", "minimum": 0, "maximum": 900, "description": "Wait this long for a running run to finish."},
        "full": {"type": "boolean", "description": "Include every round, prompt and the plain chats' lists."}}},
    "neyvia.meditation.check": {"type": "object", "additionalProperties": False, "properties": {}},
}
DESCRIPTIONS = {
    "neyvia.meditation.challenge": "Challenge a technical claim with three routes and one cheap local test. Give the output, limit, exact tool name or three alternatives. Without evidence this only plans. Never challenge safety, permission or a no.",
    "neyvia.meditation.review": "Before handing over substantial work. " +
        meditation.EXPERT + " Cite request and output. Checks counts, literals and JSON shape. One repair. Round 2 stops. No model call.",
    "neyvia.meditation.run": (
        "Get many genuinely different answers to one task from sealed rooms. Each room is a fresh model with no tools that "
        "sees only the bare task, its own starting angle and its own earlier answers, never this chat or another room. "
        "A cheap model first writes the obvious answer; every round tells each room a better answer exists (worded "
        "differently), and sends back its items that are too close to the obvious answer or off the task. Rooms use "
        "different model families where available (Claude models, OpenCode Go with Neyvia's saved key, local models, DeepSeek or OpenRouter with a key, and GPT through a tool-free read-only Codex run), only those this chat may be sent to. "
        "A blind judge from another family ranks the anonymised answers. Returns the ranking plus a separate list of "
        "items that would raise the bar. Use it for naming, ideas, angles or any task where the first answer everyone "
        "gives is not enough. Runs in the background; read it with neyvia.meditation.read."),
    "neyvia.meditation.read": "Read a sealed-rooms run: its state, the blind ranking with each answer, the would-raise-the-bar list, the obvious answer and how much the rooms overlap. Without a run id it lists recent runs.",
    "neyvia.meditation.check": "Check the sealed-rooms contracts offline with stand-in models (no model calls, about two seconds): rooms stay sealed, pressure is worded differently each round, obvious and drifting items go back marked, the judge sees no model or room names, the bar list stays apart, Codex rooms run tool-free and read-only in their own folder and one failing room does not sink the run.",
}


def call(root, name, args, *, catalog=()):
    from .chat_work import CALLER_CHAT
    if name == "neyvia.meditation.challenge":
        return meditation.challenge(**args, catalog=catalog)
    if name == "neyvia.meditation.review":
        return meditation.review(args["request"], args["output"], required=args.get("required", ()),
                                 forbidden=args.get("forbidden", ()), inspection=args.get("inspection", ()),
                                 round_number=args.get("round", 1))
    if name == "neyvia.meditation.check":
        return contracts()
    if name == "neyvia.meditation.read":
        if not args.get("runId"):
            return {"ok": True, "recent": meditation.recent(root)}
        return _wait(root, args["runId"], int(args.get("waitSeconds") or 0), bool(args.get("full")))
    if name != "neyvia.meditation.run":
        raise ValueError("Unknown meditation tool")
    options = {"rooms": int(args.get("rooms") or 5), "rounds": int(args.get("rounds") or meditation.DEFAULT_ROUNDS),
               "items": int(args.get("items") or 0) or None, "material": str(args.get("material") or ""),
               "families_wanted": args.get("families") or None, "models": args.get("models") or None,
               "plain": int(args.get("compareWithPlain") or 0), "effort": args.get("effort") or "low",
               "chat": CALLER_CHAT.get()}
    started = meditation.start(root, args["task"], **options)
    wait = int(args.get("waitSeconds") or 0)
    if not wait:
        return {"ok": True, **started, "next": f"Read it with neyvia.meditation.read(runId=\"{started['runId']}\", waitSeconds=600)."}
    return _wait(root, started["runId"], wait, False)


def _wait(root, run_id, seconds, full):
    deadline = time.monotonic() + seconds
    record = meditation.read(root, run_id)
    while record and record.get("state") == "running" and time.monotonic() < deadline:
        time.sleep(2)
        record = meditation.read(root, run_id)
    if record is None:
        return {"ok": False, "error": f"No sealed-rooms run {run_id}"}
    result = meditation.summary(record)
    if full and record.get("state") == "done":
        result["full"] = {k: record.get(k) for k in ("roundsByRoom", "prompts", "obviousMap", "results", "ranking", "plain", "log")}
    return result


def attach(registry, spec_type):
    aliases = {"neyvia.meditation.review": ("self check", "check my work", "expert review"),
               "neyvia.meditation.challenge": ("impossible", "good enough")}
    root = registry.root
    for name, schema in SCHEMAS.items():
        # Like the judge's checkpoint: a run spends model calls and keeps its own record under .neyvia/meditation;
        # it never changes the workspace, so outside callers need no mutation grant.
        spec = spec_type(name=name, description=DESCRIPTIONS[name], category="creativity", capabilities=(name,),
                         aliases=aliases.get(name, ()),
                         mutability_class="read", input_schema=schema)
        registry._specs[name] = spec
        registry._handlers[name] = lambda arguments, name=name: call(root, name, arguments, catalog=registry._specs)


# ------------------------------------------------------------------------------------------------ offline contracts
_SYLLABLES = ("ka", "ro", "mi", "tu", "sel", "von", "dra", "pli", "qua", "zen", "lo", "fir", "gax", "bru", "nym", "oke")


def _word(rng):
    return "".join(rng.choice(_SYLLABLES) for _ in range(3)).capitalize()


def contracts() -> dict:
    """Run the whole engine on stand-in models and check what the spec promises, without any model call."""
    task = "Invent names for a lantern shop."
    obvious = ["Bright Light", "Lantern House", "Glow Shop", "Light Store", "Lamp Co"]
    secret = "CHAT-CONTEXT-MARKER-7731"
    produced: dict[int, set] = {}
    prompts: dict[str, list] = {}
    judge_prompts: list[str] = []

    def send(route, system, prompt, *, tag, max_tokens=4000, temperature=.9):
        prompts.setdefault(tag, []).append(prompt)
        if tag == "obvious-map":
            return "\n".join(obvious), {"answeredBy": [route["model"]]}
        if tag.startswith("judge-"):
            judge_prompts.append(prompt)
            a, b = prompt.split("ANSWER A", 1)[1].split("ANSWER B", 1)
            return ("A" if "Kel" in a else "B" if "Kel" in b else "A"), {}
        room = int(re.match(r"room-(\d+)-round-(\d+)", tag).group(1))
        round_no = int(re.match(r"room-(\d+)-round-(\d+)", tag).group(2))
        if room == 4:
            raise RuntimeError("stand-in provider down")
        rng = random.Random(room * 1000 + round_no)
        mine = produced.setdefault(room, set())
        if round_no == 1 and room != 3:  # room 3 never writes an obvious item, so it must never be shown one
            items = [obvious[0], obvious[1], "This is a long sentence that is plainly not a name at all."]
        else:
            items = []
        while len(items) < 10:
            word = ("Kel" if room == 1 else "") + _word(rng)
            items.append(word)
        mine.update(items)
        return "\n".join(items), {"answeredBy": [route["model"]]}

    found = {"claude": {"available": True, "why": "", "routes": [
                 {"family": "claude", "kind": "claude", "model": "claude-haiku-5-5"},
                 {"family": "claude", "kind": "claude", "model": "claude-opus-5-5"}]},
             "local": {"available": True, "why": "", "routes": [
                 {"family": "local", "kind": "llama", "model": "tiny-judge", "path": "x.gguf", "exe": "x", "sizeGb": 1.0}]},
             "openai": {"available": True, "why": "", "routes": [{"family": "openai", "kind": "codex", "model": "gpt-6.2-astra"}]}}
    rows = []

    def check(name, ok, detail=""):
        rows.append({"contract": name, "passed": bool(ok), "detail": str(detail)[:300]})

    with tempfile.TemporaryDirectory(prefix="neyvia-meditation-check-") as folder:
        record = meditation.run(Path(folder), task, rooms=5, rounds=3, items=10, send=send, found=found,
                                families_wanted=["claude", "openai"], chat=secret, seed=7)
    check("run.finishes", record.get("state") == "done", record.get("why"))
    room_prompts: dict[int, list] = {}
    for tag in sorted((t for t in prompts if t.startswith("room-")), key=lambda t: int(t.rsplit("-", 1)[1])):
        room_prompts.setdefault(int(tag.split("-")[1]), []).extend(prompts[tag])
    leaks = []
    word = lambda x, text: re.search(r"(?<![A-Za-z])" + re.escape(x) + r"(?![A-Za-z])", text)  # noqa: E731
    for room, texts in room_prompts.items():
        own = produced.get(room, set())
        others = {x for r, items in produced.items() if r != room for x in items} - own
        for index, text in enumerate(texts):
            leaked = [x for x in others if word(x, text)]
            unearned = [x for x in obvious if word(x, text) and x not in own]
            if secret in text or leaked or unearned or task not in text:
                leaks.append((room, index, leaked[:3], unearned[:3]))
    check("rooms.sealed", not leaks and room_prompts, f"leaks: {leaks[:3]}")
    phrases = {room: [next((p for p in meditation.PRESSURE if p in t), None) for t in texts[1:]] for room, texts in room_prompts.items()}
    per_room = all(len(set(v)) == len(v) and None not in v for v in phrases.values())
    per_round = all(len({v[i] for v in phrases.values() if len(v) > i}) == sum(len(v) > i for v in phrases.values())
                    for i in range(2))
    check("pressure.worded-differently", per_room and per_round, phrases)
    second = room_prompts.get(1, ["", ""])[1]
    check("marks.obvious-and-drift", obvious[0] in second.split("obvious first answer anyone would give.")[-1]
          and "plainly not a name" in second.split("drifted away from the task.")[-1], second[-400:])
    blind = all(not re.search(r"(?i)claude|haiku|opus|local|tiny-judge|room|family|model", p) for p in judge_prompts)
    ranking = (record.get("ranking") or {}).get("ranking", [])
    check("judge.blind", blind and judge_prompts and record["ranking"]["judge"] == "local:tiny-judge"
          and not record["ranking"]["judgeSameFamilyAsARoom"], record.get("ranking", {}).get("judge"))
    check("judge.keeps-every-answer", sorted(r["room"] for r in ranking) == list(range(5))
          and sorted(r["label"] for r in ranking) == list("ABCDE"), ranking)
    top = ranking[0]["room"] if ranking else None
    check("judge.ranks-consistent-winner-first", top == 0, ranking[:2])
    bar = record.get("raiseTheBar") or []
    marked = {x for r in record.get("results", []) for x in obvious}
    check("bar.apart-and-on-task", all(row["item"] not in marked and "sentence" not in row["item"] for row in bar)
          and len(record.get("results", [])) == 5, bar[:3])
    sealed = _codex_sealed()
    check("codex.rooms-sealed", any("gpt" in r["model"] for r in record.get("results", [])) and sealed[0],
          [sealed[1], [r["model"] for r in record.get("results", [])]])
    failed = next((r for r in record.get("results", []) if r["room"] == 4), {})
    check("one-room-failing-keeps-the-run", failed.get("errors") and record.get("state") == "done", failed.get("errors"))
    fixture = meditation.list_metrics([["Alpha", "Beta"], ["Alpha", "Gamma"]], [], meditation.Meaning())
    check("metrics.counted", fixture["sharedFirstPicks"] == 1 and fixture["inTwoListsPer100"] == 50.0, fixture)
    check("opencode-go.saved-key-available", *_saved_key_family())
    check("angles-and-drift.fit-the-task", *_fit_the_task())
    passed = all(r["passed"] for r in rows)
    return {"ok": passed, "passed": passed, "contracts": rows, "modelCalls": 0}


def _saved_key_family():
    """A key saved in Neyvia's store makes the OpenCode Go family available (saved store before the environment),
    and with Claude-only rooms its DeepSeek Flash route is the judge. Reads only: any model call fails the check."""
    calls = []
    real = meditation._openai_chat
    meditation._openai_chat = lambda *a, **k: calls.append(a) or ("", {})
    stand_in = "oc_contract-stand-in-" + uuid.uuid4().hex[:8]
    try:
        with tempfile.TemporaryDirectory(prefix="neyvia-meditation-key-") as folder:
            store = Path(folder) / ".agent_control" / "provider_secrets.json"
            store.parent.mkdir(parents=True)
            store.write_text(json.dumps({"schema": "fluxio.provider_secrets.v1", "updatedAt": "2026-11-18T00:00:00Z",
                                         "secrets": {"opencode-go": stand_in}}), encoding="utf-8")
            row = meditation.outside_families(Path(folder)).get("opencode-go", {})
            key_first = meditation._key(Path(folder), "opencode-go") == stand_in
            claude = [{"family": "claude", "kind": "claude", "model": "claude-opus-5-5"}]
            judge, same = meditation.pick_judge({"claude": {"available": True, "routes": claude}, "opencode-go": row}, claude)
    finally:
        meditation._openai_chat = real
    models = [r["model"] for r in row.get("routes", [])]
    ok = (row.get("available") and key_first and "deepseek-v4.1-flash" in models and not calls
          and judge and judge["model"] == "deepseek-v4.1-flash" and not same)
    return ok, {"available": row.get("available"), "savedKeyFirst": key_first, "models": models, "modelCalls": len(calls),
                "judge": judge and meditation.route_label(judge)}


def _fit_the_task():
    """Naming angles go only to naming tasks, and drift is judged against the task's own format: bare names on a task
    that wants lines drift, full lines there do not; a sentence where names are wanted drifts (2 Dec live run)."""
    words = meditation.Meaning.__new__(meditation.Meaning)
    words.available, words.cache = False, {}
    lines_task = "Name five ways the player can feel the sword's previous owner without any text. One line each."
    obvious = ["Worn grip leather darkened exactly where a particular hand held it for years",
               "A scabbard re-stitched again and again with mismatched thread by someone who could not let it go"]
    lines = ["A dog ignores everyone in the room, then curls up with its chin on the scabbard.",
             "Rain beads everywhere on the hilt except the hollow worn by the old owner's thumb."]
    bare = ["Tenar", "Eco"]
    m = meditation.mark_items(lines + bare, obvious, lines_task, words, 14.0)
    n = meditation.mark_items(["Lantern House", "This is a whole sentence about a lantern house."], ["Bright Light"],
                              "Name a cafe.", words, 2.0)
    deal = meditation.cards_for(14.0), meditation.cards_for(2.0)
    ok = (m["drift"] == bare and not set(lines) & set(m["drift"]) and n["drift"] == [n_ for n_ in
          ["This is a whole sentence about a lantern house."]] and not meditation.NAMING_CARDS & set(deal[0])
          and meditation.NAMING_CARDS <= set(deal[1]))
    return ok, {"linesTaskDrift": m["drift"], "namesTaskDrift": n["drift"], "lineAngles": len(deal[0]), "nameAngles": len(deal[1])}


def _codex_sealed():
    """A Codex room starts with no tools, no user config, rules, memories, hooks, plugins, apps, web search or
    sub-agents, in a read-only sandbox inside its own room folder. The process is a stand-in: no model call."""
    seen = {}

    class StandIn:
        returncode = 0

        def __init__(self, command, **kw):
            seen.update(command=command, cwd=str(kw.get("cwd")))
            Path(command[command.index("--output-last-message") + 1]).write_text("stand-in answer", encoding="utf-8")
            self.pid = 0

        def communicate(self, text, timeout=None):
            seen["stdin"] = text.decode("utf-8")
            return b'{"type":"turn.completed","usage":{"input_tokens":3,"output_tokens":2}}\n', b""

    real = meditation.subprocess.Popen
    meditation.subprocess.Popen = StandIn
    try:
        with tempfile.TemporaryDirectory(prefix="neyvia-meditation-codex-") as folder:
            room = Path(folder) / "sealed" / "room-0"
            reply, meta = meditation.call_codex({"model": "gpt-6.2-astra"}, "system", "task", room)
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        meditation.subprocess.Popen = real
    command = " ".join(seen.get("command", []))
    need = ["--sandbox read-only", "--ignore-user-config", "--ignore-rules", "--ephemeral", 'web_search="disabled"',
            "--disable memories", "--disable hooks", "--disable plugins", "--disable apps", "--disable multi_agent",
            "--model gpt-6.2-astra", "--cd " + str(room)]
    missing = [n for n in need if n not in command]
    ok = (not missing and seen.get("cwd") == str(room) and reply == "stand-in answer"
          and "Do not call tools" in seen.get("stdin", "") and meta["usage"]["output_tokens"] == 2)
    return ok, {"missing": missing, "cwd": seen.get("cwd"), "reply": reply}

"""Roblox Studio, deep.

Neyvia works on the place file itself, so building, checking and tuning need no Studio; Studio adds the real playtest.

* **The place is the source of truth.** ``.rbxlx`` (and ``.rbxmx`` models) are read and written here with every
  property kept as it was; scripts, parts and tuning round-trip to files and back.
* **Scripts as files.** ``roblox.export`` writes each script to ``src/<Service>/…/<Name>.server.luau`` (Script),
  ``.client.luau`` (LocalScript) or ``.luau`` (ModuleScript), Rojo's naming, plus ``tuning.json``; ``roblox.build``
  puts edited files back into the place (new files become new scripts).
* **Luau with checks.** Blocks closed, deprecated globals (wait, spawn, delay → task.*), a client script reaching
  server-only services, a server trusting a client's number, a loop that never yields, ``--!strict``; plus
  ``luau-analyze`` and ``selene`` when they are on this PC (said either way).
* **Tuning in the place.** Walk speed, jump height and gravity are the place's own StarterPlayer and Workspace
  properties; game knobs live as Value objects in ``ReplicatedStorage/NeyviaTuning`` that scripts read.
* **Reachability.** Every platform from the spawn is checked against the place's walk speed, jump height and gravity
  (Roblox's own jump physics); the goal too.
* **LAYA repair, model-free.** Findings are the shared scene-core predicates (manuals/cl/laya-3d.cl, domain
  ``roblox-place``); ``roblox.tune`` runs scene_core.improve: a fix is kept only when findings strictly shrink, within
  bounds that keep the game feeling like Roblox, and rolled back by hash otherwise.
* **Playtest in Studio.** ``roblox.playtest`` asks the Neyvia bridge plugin (scripts/gamedev/roblox) to start a play
  test through StudioTestService with test arguments; the place's ``NeyviaPlaytest`` script walks the checked route,
  collects errors and frame time and ends the test with a receipt kept next to the place. Without a connected Studio
  it says exactly what to open.
"""
from __future__ import annotations

import collections
import copy
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

SCHEMA = "neyvia.roblox.v1"
DOMAIN = "roblox-place"
GRAVITY = 196.2
BOUNDS = {"CharacterWalkSpeed": (8.0, 32.0), "CharacterJumpHeight": (4.0, 16.0), "Gravity": (120.0, 196.2)}
STEP = {"CharacterWalkSpeed": 2.0, "CharacterJumpHeight": 0.8, "Gravity": -12.0}
SCRIPT_CLASSES = {"Script": ".server.luau", "LocalScript": ".client.luau", "ModuleScript": ".luau"}
SERVER_ONLY = ("ServerStorage", "ServerScriptService")
CHARACTER_HALF_WIDTH = 1.0
CHARACTER_HEIGHT = 5.0  # an R15 body from feet to head top, the reach of a touch
MARGIN = 0.9


# ============================================================================================ place file

class Place:
    """An .rbxlx/.rbxmx document; items keep every property element as read, so writing changes only what was edited."""

    def __init__(self, tree: ET.ElementTree, path: Path | None = None):
        self.tree, self.path = tree, path
        self.root = tree.getroot()

    @classmethod
    def load(cls, path: str | Path) -> "Place":
        data = Path(path).read_bytes()
        if data.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<roblox!"):
            raise ValueError("This is a binary place (.rbxl). Save it from Studio as .rbxlx (File > Save to File As) first.")
        text = data.decode("utf-8-sig")
        return cls(ET.ElementTree(ET.fromstring(text)), Path(path))

    def save(self, path: str | Path | None = None) -> Path:
        target = Path(path or self.path)
        target.parent.mkdir(parents=True, exist_ok=True)
        ET.indent(self.tree, space="\t")
        target.write_text(ET.tostring(self.root, encoding="unicode", xml_declaration=False) + "\n", encoding="utf-8")
        self.path = target
        return target

    def sha256(self) -> str:
        return hashlib.sha256(ET.tostring(self.root)).hexdigest()

    # ---- items
    def items(self, parent: ET.Element | None = None):
        for item in (parent if parent is not None else self.root).findall("Item"):
            yield item

    def walk(self, parent: ET.Element | None = None, prefix: str = ""):
        for item in self.items(parent):
            path = (prefix + "/" if prefix else "") + name_of(item)
            yield path, item
            yield from self.walk(item, path)

    def find(self, path: str) -> ET.Element | None:
        node = None
        for name in [part for part in path.split("/") if part]:
            node = next((item for item in self.items(node) if name_of(item) == name), None)
            if node is None:
                return None
        return node

    def ensure(self, path: str, cls: str = "Folder") -> ET.Element:
        node = None
        for name in [part for part in path.split("/") if part]:
            found = next((item for item in self.items(node) if name_of(item) == name), None)
            if found is None:
                found = new_item(self, cls if node is not None else name, name)
                (node if node is not None else self.root).append(found)
            node = found
        return node


def _props(item: ET.Element) -> ET.Element:
    props = item.find("Properties")
    if props is None:
        props = ET.SubElement(item, "Properties")
        item.remove(props)
        item.insert(0, props)
    return props


def prop(item: ET.Element, name: str) -> ET.Element | None:
    return next((element for element in _props(item) if element.get("name") in {name, name[:1].lower() + name[1:]}), None)


def name_of(item: ET.Element) -> str:
    element = prop(item, "Name")
    return element.text or "" if element is not None else item.get("class", "")


def get(item: ET.Element, name: str, default: Any = None) -> Any:
    element = prop(item, name)
    if element is None:
        return default
    tag = element.tag
    if tag in {"float", "double", "int", "int64", "token"}:
        try:
            return float(element.text) if tag in {"float", "double"} else int(element.text)
        except (TypeError, ValueError):
            return default
    if tag == "bool":
        return (element.text or "").strip().lower() == "true"
    if tag in {"Vector3"}:
        return [float(element.findtext(axis) or 0) for axis in "XYZ"]
    if tag in {"CoordinateFrame", "CFrame"}:
        return {"p": [float(element.findtext(axis) or 0) for axis in "XYZ"],
                "r": [float(element.findtext(f"R{i}{j}") or (1 if i == j else 0)) for i in range(3) for j in range(3)]}
    return element.text if element.text is not None else default


def put(item: ET.Element, name: str, value: Any, tag: str | None = None) -> None:
    element = prop(item, name)
    if element is None:
        tag = tag or ("bool" if isinstance(value, bool) else "float" if isinstance(value, float) else
                      "int" if isinstance(value, int) else "string")
        element = ET.SubElement(_props(item), tag, {"name": name})
    if element.tag == "Vector3":
        for axis, number in zip("XYZ", value):
            (element.find(axis) if element.find(axis) is not None else ET.SubElement(element, axis)).text = _num(number)
    elif element.tag == "bool":
        element.text = "true" if value else "false"
    elif element.tag in {"float", "double", "int", "int64", "token"}:
        element.text = _num(value) if element.tag in {"float", "double"} else str(int(value))
    else:
        element.text = str(value)


def _num(value: Any) -> str:
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return text if text not in {"", "-0"} else "0"


def new_item(place: Place, cls: str, name: str) -> ET.Element:
    item = ET.Element("Item", {"class": cls, "referent": "RBX" + uuid.uuid4().hex[:24].upper()})
    props = ET.SubElement(item, "Properties")
    ET.SubElement(props, "string", {"name": "Name"}).text = name
    return item


def new_script(place: Place, cls: str, name: str, source: str) -> ET.Element:
    item = new_item(place, cls, name)
    ET.SubElement(_props(item), "ProtectedString", {"name": "Source"}).text = source
    return item


def new_part(place: Place, name: str, position: list[float], size: list[float], *, cls: str = "Part",
             color: tuple[int, int, int] = (163, 162, 165)) -> ET.Element:
    item = new_item(place, cls, name)
    props = _props(item)
    ET.SubElement(props, "bool", {"name": "Anchored"}).text = "true"
    frame = ET.SubElement(props, "CoordinateFrame", {"name": "CFrame"})
    for axis, number in zip("XYZ", position):
        ET.SubElement(frame, axis).text = _num(number)
    for i in range(3):
        for j in range(3):
            ET.SubElement(frame, f"R{i}{j}").text = "1" if i == j else "0"
    vec = ET.SubElement(props, "Vector3", {"name": "size"})
    for axis, number in zip("XYZ", size):
        ET.SubElement(vec, axis).text = _num(number)
    ET.SubElement(props, "Color3uint8", {"name": "Color3uint8"}).text = str((color[0] << 16) | (color[1] << 8) | color[2] | 0xFF000000)
    return item


# ============================================================================================ starter place

PLAYTEST_SOURCE = r'''--!strict
-- NeyviaPlaytest: acts only inside a Studio play test that Neyvia started (StudioTestService test arguments);
-- in a live server or an ordinary play test it returns at once. It walks the route Neyvia's reach check found,
-- collects errors and frame time, and ends the test with the result Neyvia keeps as the playtest receipt.
local ok, StudioTestService = pcall(function() return game:GetService("StudioTestService") end)
if not ok then return end
local argsOk, args = pcall(function() return StudioTestService:GetTestArgs() end)
if not argsOk or type(args) ~= "table" or type(args.neyvia) ~= "table" then return end
local Players = game:GetService("Players")
local RunService = game:GetService("RunService")
local LogService = game:GetService("LogService")
local errors, frames, worst = {}, 0, 0
LogService.MessageOut:Connect(function(message, kind)
	if kind == Enum.MessageType.MessageError and #errors < 50 then table.insert(errors, string.sub(message, 1, 300)) end
end)
RunService.Heartbeat:Connect(function(dt)
	frames += 1
	if dt > worst then worst = dt end
end)
local result = {spawned = false, reachedGoal = false, errors = errors, steps = {}, tuning = {}}
local player = Players:GetPlayers()[1] or Players.PlayerAdded:Wait()
local character = player.Character or player.CharacterAdded:Wait()
local humanoid = character:WaitForChild("Humanoid", 10) :: Humanoid?
local root = character:WaitForChild("HumanoidRootPart", 10) :: BasePart?
result.spawned = humanoid ~= nil and root ~= nil
if humanoid and root and type(args.neyvia.route) == "table" then
	for index, point in ipairs(args.neyvia.route) do
		local target = Vector3.new(point[1], point[2], point[3])
		humanoid:MoveTo(target)
		task.delay(0.15, function() humanoid.Jump = true end)
		local reached = humanoid.MoveToFinished:Wait()
		table.insert(result.steps, {index = index, reached = reached, distance = math.floor((root.Position - target).Magnitude * 10) / 10})
	end
end
local goal = workspace:FindFirstChild("Goal", true)
if goal and goal:IsA("BasePart") and root then
	result.reachedGoal = (root.Position - goal.Position).Magnitude <= math.max(goal.Size.X, goal.Size.Z) / 2 + 4
end
task.wait(2)
result.frames = frames
result.worstFrameMs = math.floor(worst * 1000)
local tuning = game:GetService("ReplicatedStorage"):FindFirstChild("NeyviaTuning")
if tuning then
	for _, value in ipairs(tuning:GetChildren()) do
		if value:IsA("ValueBase") then result.tuning[value.Name] = (value :: any).Value end
	end
end
-- roblox.studio_test reads "passed": the walk ended on the goal with no errors.
result.passed = result.spawned and result.reachedGoal and #errors == 0
StudioTestService:EndTest(result)
'''

TEMPLATE = """<roblox xmlns:xmime="http://www.w3.org/2005/05/xmlmime" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="http://www.roblox.com/roblox.xsd" version="4">
<External>null</External><External>nil</External>
</roblox>"""


def new_place(gaps: list[float] | None = None, rises: list[float] | None = None) -> Place:
    """A small obby: spawn, platforms with the given gaps and rises, a goal, a coin script reading NeyviaTuning."""
    place = Place(ET.ElementTree(ET.fromstring(TEMPLATE)))
    for service in ("Workspace", "Lighting", "ReplicatedStorage", "ServerScriptService", "ServerStorage", "StarterPlayer", "StarterGui", "Players"):
        place.root.append(new_item(place, service, service))
    put(place.find("Workspace"), "Gravity", GRAVITY, "float")
    starter = place.find("StarterPlayer")
    put(starter, "CharacterWalkSpeed", 16.0, "float")
    put(starter, "CharacterJumpHeight", 7.2, "float")
    put(starter, "CharacterUseJumpPower", False, "bool")
    level = new_item(place, "Folder", "Level")
    place.find("Workspace").append(level)
    level.append(new_part(place, "Spawn", [0, 0, 0], [8, 1, 8], cls="SpawnLocation"))
    x, y = 0.0, 0.0
    for index, (gap, rise) in enumerate(zip(gaps or [6, 8, 9], rises or [1, 2, 0]), 1):
        x += 8 + gap
        y += rise
        level.append(new_part(place, f"Platform{index}", [x, y, 0], [8, 1, 8], color=(110, 153, 202)))
    level.append(new_part(place, "Goal", [x + 8 + 4, y, 0], [6, 1, 6], color=(75, 151, 75)))
    tuning = new_item(place, "Configuration", "NeyviaTuning")
    coin = new_item(place, "IntValue", "CoinValue")
    put(coin, "Value", 10, "int")
    tuning.append(coin)
    place.find("ReplicatedStorage").append(tuning)
    sss = place.find("ServerScriptService")
    sss.append(new_script(place, "Script", "Coins", '--!strict\nlocal Players = game:GetService("Players")\n'
                          'local tuning = game:GetService("ReplicatedStorage"):WaitForChild("NeyviaTuning")\n'
                          'Players.PlayerAdded:Connect(function(player)\n\tlocal stats = Instance.new("Folder")\n'
                          '\tstats.Name = "leaderstats"\n\tlocal coins = Instance.new("IntValue")\n\tcoins.Name = "Coins"\n'
                          '\tcoins.Value = 0\n\tcoins.Parent = stats\n\tstats.Parent = player\n'
                          '\tlocal goal = workspace:WaitForChild("Level"):WaitForChild("Goal")\n'
                          '\tgoal.Touched:Connect(function(hit)\n\t\tif hit.Parent == player.Character then\n'
                          '\t\t\tcoins.Value += (tuning:WaitForChild("CoinValue") :: IntValue).Value\n\t\tend\n\tend)\nend)\n'))
    sss.append(new_script(place, "Script", "NeyviaPlaytest", PLAYTEST_SOURCE))
    return place


# ============================================================================================ Luau checks

_LONG = re.compile(r"\[(=*)\[")
_STRIP_NEXT = re.compile(r"[-\"'`\[]")
_DEPRECATED = (
    (re.compile(r"(?<![\w.:])wait\s*\("), "wait() is deprecated: use task.wait()", "task.wait("),
    (re.compile(r"(?<![\w.:])spawn\s*\("), "spawn() is deprecated: use task.spawn()", "task.spawn("),
    (re.compile(r"(?<![\w.:])delay\s*\("), "delay() is deprecated: use task.delay()", "task.delay("),
    (re.compile(r":connect\s*\("), ":connect() is deprecated: use :Connect()", ":Connect("),
    (re.compile(r"(?<![\w.:])LoadLibrary\s*\("), "LoadLibrary was removed from Roblox", None),
    (re.compile(r"(?<![\w.:])[gs]etfenv\s*\("), "getfenv/setfenv turn off Luau optimisations", None),
    (re.compile(r"Instance\.new\(\s*\"[A-Za-z]+\"\s*,"), "Instance.new with a parent argument is slow: set Parent last", None),
)


def _strip(source: str) -> tuple[str, list[int]]:
    """Code with strings and comments blanked (newlines kept), for structural checks."""
    out, i, n = [], 0, len(source)
    while i < n:
        ch = source[i]
        if source.startswith("--", i):
            long = _LONG.match(source, i + 2)
            if long:
                close = source.find("]" + long.group(1) + "]", long.end())
                end = n if close < 0 else close + len(long.group(1)) + 2
            else:
                end = source.find("\n", i)
                end = n if end < 0 else end
            out.append(re.sub(r"[^\n]", " ", source[i:end]))
            i = end
        elif ch in "\"'`":
            j = i + 1
            while j < n and source[j] != ch and source[j] != "\n":
                j += 2 if source[j] == "\\" else 1
            out.append(ch + " " * (min(j, n) - i - 1) + (ch if j < n and source[j] == ch else ""))
            i = j + 1 if j < n and source[j] == ch else j
        elif ch == "[" and _LONG.match(source, i):
            long = _LONG.match(source, i)
            close = source.find("]" + long.group(1) + "]", long.end())
            end = n if close < 0 else close + len(long.group(1)) + 2
            out.append(re.sub(r"[^\n]", " ", source[i:end]))
            i = end
        else:
            # plain code up to the next quote, dash or bracket in one slice (one char at a time was 27 s on 323 scripts)
            nxt = _STRIP_NEXT.search(source, i + 1)
            end = n if nxt is None else nxt.start()
            out.append(source[i:end])
            i = end
    return "".join(out), []


_EXPR_BEFORE = re.compile(r"(?:[=(,{\[+\-*/%^#<>~]|\.\.|\b(?:return|and|or|not|in))\s*$")


_CHAIN_BEFORE = re.compile(r"\b(?:then|else)\s*$")


def _is_if_expression(code: str, start: int) -> bool:
    """A Luau if-expression sits where a value goes (after `=`, `(`, `,`, `return`, an operator...)."""
    return bool(_EXPR_BEFORE.search(code[max(0, start - 40):start]))


# ---- the real Luau parser (luau-compile --only-parse) decides block and syntax errors whenever it is on this PC.
# Neyvia's own block scanner is a fallback only: it cannot see every Luau form (8 Dec: an `else if` inside an
# if-expression read as an unclosed function, and PowerFx/PowerCues were reported broken though luau-compile took them).
TOOLS_BIN = Path.home() / ".neyvia" / "tools" / "roblox" / "bin"
_PARSE_CACHE = Path.home() / ".neyvia" / "cache" / "luau-parse"
_PARSE_LINE = re.compile(r"^(.*?)\((\d+),(\d+)\): (?:SyntaxError: )?(.*)$")


def luau_compile() -> str | None:
    exe = TOOLS_BIN / ("luau-compile.exe" if os.name == "nt" else "luau-compile")
    return str(exe) if exe.is_file() else shutil.which("luau-compile")


def _parse_key(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8", "surrogatepass")).hexdigest()


def parse_luau(sources: list[str]) -> list[dict[str, Any] | None]:
    """luau-compile's parse verdict for each source: {"ok": True} or {"ok": False, "line", "text"}; None for every source
    when luau-compile is not on this PC. Verdicts are cached by source bytes, and the misses are parsed in one process
    (a Windows process start is ~0.1 s, so one per script would add seconds to a 400-script project check)."""
    exe = luau_compile()
    if not exe:
        return [None] * len(sources)
    keys = [_parse_key(source) for source in sources]
    out: list[dict[str, Any] | None] = []
    missing: dict[str, str] = {}
    for key, source in zip(keys, sources):
        try:
            out.append(json.loads((_PARSE_CACHE / key[:2] / (key + ".json")).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            out.append(None)
            missing[key] = source
    if missing:
        import tempfile
        verdicts: dict[str, dict[str, Any]] = {}
        with tempfile.TemporaryDirectory(prefix="neyvia-luau-parse-") as folder:
            names = {}
            for index, (key, source) in enumerate(missing.items()):
                file = Path(folder) / f"{index:05d}.luau"
                file.write_text(source, encoding="utf-8", errors="surrogatepass")
                names[file.name] = key
            batches, batch, length = [], [], 0
            for file_name in names:  # stay under Windows' 32,767-char command line
                if batch and length + len(folder) + len(file_name) + 2 > 24000:
                    batches.append(batch)
                    batch, length = [], 0
                batch.append(file_name)
                length += len(folder) + len(file_name) + 2
            if batch:
                batches.append(batch)
            try:
                from .subprocess_utils import hidden_windows_subprocess_kwargs
                quiet = hidden_windows_subprocess_kwargs()
            except Exception:  # noqa: BLE001 - only hides console windows
                quiet = {}
            for batch in batches:
                try:
                    done = subprocess.run([exe, "--null", "--only-parse", *[str(Path(folder) / f) for f in batch]],
                                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, **quiet)
                except (OSError, subprocess.TimeoutExpired):
                    return out  # parser unusable: the scanner decides for the scripts not already cached
                for line in (done.stdout + "\n" + done.stderr).splitlines():
                    found = _PARSE_LINE.match(line.strip())
                    if found and Path(found.group(1)).name in names:
                        key = names[Path(found.group(1)).name]
                        verdicts.setdefault(key, {"ok": False, "line": int(found.group(2)), "column": int(found.group(3)),
                                                  "text": found.group(4).strip()})
                for file_name in batch:
                    verdicts.setdefault(names[file_name], {"ok": True})
        for key, verdict in verdicts.items():
            try:
                file = _PARSE_CACHE / key[:2] / (key + ".json")
                file.parent.mkdir(parents=True, exist_ok=True)
                temp = file.with_name(file.name + f".{uuid.uuid4().hex[:6]}.tmp")
                temp.write_text(json.dumps(verdict), encoding="utf-8")
                temp.replace(file)
            except OSError:
                pass
        out = [row if row is not None else verdicts.get(key) for row, key in zip(out, keys)]
    return out


def script_class(item: ET.Element) -> str:
    """The class a script's checks should use: a Script with RunContext=Client (Rojo's non-legacy .client.luau) runs on
    the client like a LocalScript; RunContext=Server and Legacy stay Script."""
    cls = item.get("class") or "Script"
    if cls == "Script" and get(item, "RunContext") == 2:
        return "LocalScript"
    return cls


# check_luau results by script: the checks are pure, and a build changes a few of its scripts (323 in realm-extraction,
# about 10 s to check them all). The key holds this file's own bytes, so editing a check clears the cache.
_CHECKS_VERSION = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]
_CHECKS_CACHE = Path.home() / ".neyvia" / "cache" / "luau-checks"


def check_luau(source: str, name: str = "script", cls: str = "Script", path: str = "",
               parsed: dict[str, Any] | None = None) -> dict[str, Any]:
    """Neyvia's own Luau checks (cached by script and checker version); see _check_luau. ``parsed``: luau-compile's
    verdict when the caller already has it (check_place parses every script in one batch)."""
    if parsed is None:
        parsed = parse_luau([source])[0]
    key = hashlib.sha256(json.dumps([_CHECKS_VERSION, source, name, cls, path, parsed]).encode("utf-8")).hexdigest()
    file = _CHECKS_CACHE / key[:2] / (key + ".json")
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    result = _check_luau(source, name, cls, path, parsed)
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        temp = file.with_name(file.name + f".{uuid.uuid4().hex[:6]}.tmp")
        temp.write_text(json.dumps(result), encoding="utf-8")
        temp.replace(file)
    except OSError:
        pass
    return result


def _check_luau(source: str, name: str = "script", cls: str = "Script", path: str = "",
                parsed: dict[str, Any] | None = None) -> dict[str, Any]:
    """Neyvia's own Luau checks; each finding has a line, a level (error, warn, info) and plain words. Block and syntax
    errors come from luau-compile's parser when ``parsed`` holds its verdict; the scanner below only runs without it."""
    code, _ = _strip(source)
    findings: list[dict[str, Any]] = []
    line_of = lambda index: code.count("\n", 0, index) + 1
    if parsed is not None:
        if not parsed.get("ok"):
            text = str(parsed.get("text") or "Luau cannot parse this script.")
            opened = re.search(r"to close '\w+' at line (\d+)", text)
            findings.append({"line": int(opened.group(1)) if opened else int(parsed.get("line") or 1), "level": "error",
                             "rule": "block" if opened else "syntax", "via": "luau-compile",
                             "text": f"{text} (luau-compile, at line {parsed.get('line')})"})
    else:
        findings += _scan_blocks(code, line_of)
    findings += _scan_rest(source, code, cls, path, line_of)
    errors = sum(row["level"] == "error" for row in findings)
    return {"name": name, "class": cls, "path": path, "lines": source.count("\n") + 1, "findings": findings,
            "errors": errors, "warnings": sum(row["level"] == "warn" for row in findings),
            "deprecated": sum(row["rule"] == "deprecated" for row in findings), "ok": errors == 0,
            "parser": "luau-compile" if parsed is not None else "neyvia-scanner (luau-compile not on this PC)"}


def _scan_blocks(code: str, line_of: Any) -> list[dict[str, Any]]:
    """The fallback block scanner: function/if/for/while/do/repeat … end/until, and bracket counts. When a block is
    left open it names the last block opened inside it, the usual culprit (an `else if` written as two words
    opens a new block; inside an if-expression it does not, and the scanner follows that)."""
    findings: list[dict[str, Any]] = []
    stack: list[tuple[str, int, int]] = []
    closed: list[tuple[str, int, int]] = []  # (word, opened line, position) of each block an 'end' closed
    # Every if-expression owns exactly one 'else'. ``pending`` counts if-expressions still waiting for theirs, so an
    # 'else' (or 'then') is the expression's while pending > 0, and an `if` right after it is a chained expression
    # (`x = if c then a else if d then b else e` has no 'end'). A function body starts a fresh count.
    pending, expr_word, saved = 0, False, []
    for match in re.finditer(r"\b(function|if|for|while|do|repeat|end|until|then|elseif|else)\b", code):
        word, line, at = match.group(1), line_of(match.start()), match.start()
        if word == "if" and (_is_if_expression(code, at) or (expr_word and _CHAIN_BEFORE.search(code[max(0, at - 40):at]))):
            pending += 1
            expr_word = False
            continue
        if word in {"then", "else", "elseif"}:
            if word == "else" and pending:
                pending -= 1
                expr_word = True
            else:
                expr_word = word == "then" and pending > 0
            continue
        expr_word = False
        if word == "function":
            saved.append(pending)
            pending = 0
        if word in {"function", "if", "repeat", "for", "while"}:
            stack.append((word, line, at))
        elif word == "do":
            if stack and stack[-1][0] in {"for", "while"}:
                stack[-1] = (stack[-1][0] + "+do", stack[-1][1], stack[-1][2])
            else:
                stack.append(("do", line, at))
        elif word == "end":
            if not stack or stack[-1][0] == "repeat":
                findings.append({"line": line, "level": "error", "rule": "block", "text": "An 'end' with no block to close."})
            else:
                closed.append(stack.pop())
                if closed[-1][0] == "function":
                    pending = saved.pop() if saved else 0
        elif word == "until":
            if not stack or stack[-1][0] != "repeat":
                findings.append({"line": line, "level": "error", "rule": "block", "text": "An 'until' with no 'repeat'."})
            else:
                stack.pop()
    for word, line, at in stack:
        inner = max((c for c in closed if c[2] > at), key=lambda c: c[2], default=None)
        hint = (f" The last block opened inside it, the '{inner[0].split('+')[0]}' at line {inner[1]}, is the likely one"
                " missing its 'end' (an `else if` written as two words opens a new block that needs its own)." if inner else "")
        findings.append({"line": line, "level": "error", "rule": "block", "suspect": inner[1] if inner else None,
                         "text": f"The '{word.split('+')[0]}' block that starts here is never closed with 'end'"
                                 + (" or 'until'." if word == "repeat" else ".") + hint})
    for opener, closer in ("()", "{}", "[]"):
        if code.count(opener) != code.count(closer):
            findings.append({"line": 1, "level": "error", "rule": "brackets", "text": f"Unbalanced {opener}{closer}: {code.count(opener)} open, {code.count(closer)} closed."})
    return findings


def _scan_rest(source: str, code: str, cls: str, path: str, line_of: Any) -> list[dict[str, Any]]:
    """Roblox pitfalls the parser does not know: deprecated calls, client/server mix-ups, trusting the client, hangs."""
    findings: list[dict[str, Any]] = []
    for pattern, words, _fix in _DEPRECATED:
        for match in pattern.finditer(code):
            findings.append({"line": line_of(match.start()), "level": "warn", "rule": "deprecated", "text": words})
    if cls == "LocalScript" or path.startswith(("StarterPlayer", "StarterGui", "ReplicatedFirst")):
        for service in SERVER_ONLY:
            spots = [m.start() for m in re.finditer(r"\." + service + r"\b", code)]
            spots += [m.start() for m in re.finditer(r"GetService\(\s*[\"']" + service + r"[\"']", source)]
            for start in spots:
                findings.append({"line": line_of(start), "level": "error", "rule": "client-server",
                                 "text": f"A client script cannot see {service}: move this to the server or use ReplicatedStorage."})
    if cls == "Script":
        for match in re.finditer(r"\bLocalPlayer\b", code):
            findings.append({"line": line_of(match.start()), "level": "error", "rule": "client-server",
                             "text": "Players.LocalPlayer is nil in a server Script: take the player from the event instead."})
        for match in re.finditer(r"OnServerEvent:Connect\(function\(\s*\w+\s*,\s*(\w+)", code):
            body = code[match.end(): match.end() + 600]
            param = match.group(1)
            used = re.search(r"(?:[+\-*/]=?|=)\s*" + param + r"\b|\b" + param + r"\s*[+\-*/]", body)
            if used and not re.search(r"(math\.clamp|typeof|tonumber|<=|>=|<|>)", body):
                findings.append({"line": line_of(match.start()), "level": "warn", "rule": "trust",
                                 "text": f"The server uses the client's '{match.group(1)}' without checking it: a cheater can send any number."})
    for match in re.finditer(r"\bwhile\s+true\s+do\b", code):
        body = code[match.end(): match.end() + 800]
        if not re.search(r"\b(task\.wait|wait|Wait|RenderStepped|Heartbeat|yield)\b", body.split("\nend", 1)[0]):
            findings.append({"line": line_of(match.start()), "level": "error", "rule": "hang",
                             "text": "This 'while true do' loop never waits: it freezes the game. Add task.wait()."})
    if not source.lstrip().startswith("--!strict"):
        findings.append({"line": 1, "level": "info", "rule": "strict", "text": "No --!strict line: Luau's type checks stay off for this script."})
    return findings


def modernize(source: str) -> tuple[str, int]:
    """The safe automatic fix: wait/spawn/delay → task.*, :connect → :Connect (only outside strings and comments)."""
    code, _ = _strip(source)
    edits = []
    for pattern, _words, fix in _DEPRECATED:
        if fix:
            edits += [(m.start(), m.end(), fix) for m in pattern.finditer(code)]
    for start, end, fix in sorted(edits, reverse=True):
        source = source[:start] + fix + source[end:]
    return source, len(edits)


# luau-analyze knows Luau, not Roblox: these names exist in every Roblox script, so "unknown global" for them is noise,
# and so are unknown Roblox types and what follows from them (the typed pass is roblox.project's lint, with luau-lsp).
_ROBLOX_NAMES = (r"(game|workspace|script|plugin|shared|Instance|Vector2|Vector3|Vector3int16|CFrame|Color3|ColorSequence|"
                 r"ColorSequenceKeypoint|NumberRange|NumberSequence|NumberSequenceKeypoint|UDim|UDim2|Rect|Ray|Region3|BrickColor|"
                 r"TweenInfo|RaycastParams|OverlapParams|PhysicalProperties|Random|DateTime|Enum|Font|Faces|Axes|PathWaypoint|"
                 r"task|wait|delay|spawn|tick|time|warn|typeof|settings|UserSettings|elapsedTime|version)")
_ROBLOX_NOISE = re.compile(rf"Unknown type '|'unknown'|Unknown global '{_ROBLOX_NAMES}'|`{_ROBLOX_NAMES}` is not (defined|declared locally)|\[multiple_statements\]")


def outside_tools(files: list[Path]) -> list[dict[str, Any]]:
    """luau-analyze and selene when installed; the result says which ran and which are not on this PC."""
    out = []
    folder = files[0].parent if files else None
    if folder:  # without it selene reads Luau as old Lua and reports parse errors that are not there
        (folder / "selene.toml").write_text('std = "luau"\n', encoding="utf-8")
    for tool, argv in (("luau-analyze", ["luau-analyze", "--formatter=plain"]), ("selene", ["selene", "--display-style=quiet"])):
        exe = shutil.which(argv[0])
        if not exe:
            out.append({"tool": tool, "ran": False, "why": f"{tool} is not on this PC; Neyvia's own checks ran."})
            continue
        try:
            done = subprocess.run([exe, *argv[1:], *map(str, files)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, cwd=folder)
            found = [line.replace(str(folder) + os.sep, "").replace(folder.as_posix() + "/", "") for line in (done.stdout + done.stderr).splitlines()
                     if re.search(r"\(\d+,\d+\)|:\d+:\d+", line)]
            # Once a file names a Roblox type luau-analyze cannot know, its other type errors are follow-ons of that one.
            untyped = {line.split(":")[0] for line in found if "Unknown type '" in line or "*error-type*" in line}
            said = "\n".join(line for line in found if not _ROBLOX_NOISE.search(line)
                             and not (line.split(":")[0] in untyped and "TypeError:" in line and "Unknown global" not in line))
            out.append({"tool": tool, "ran": True, "exit": done.returncode, "output": said[-4000:]})
        except (OSError, subprocess.TimeoutExpired) as error:
            out.append({"tool": tool, "ran": False, "why": f"{tool} could not run: {type(error).__name__}."})
    return out


# ============================================================================================ reach

def tuning_of(place: Place) -> dict[str, float]:
    starter = place.find("StarterPlayer")
    workspace = place.find("Workspace")
    use_power = bool(get(starter, "CharacterUseJumpPower", False)) if starter is not None else False
    walk = float(get(starter, "CharacterWalkSpeed", 16.0)) if starter is not None else 16.0
    gravity = float(get(workspace, "Gravity", GRAVITY)) if workspace is not None else GRAVITY
    if use_power:
        power = float(get(starter, "CharacterJumpPower", 50.0))
        height = power * power / (2 * gravity)
    else:
        height = float(get(starter, "CharacterJumpHeight", 7.2)) if starter is not None else 7.2
    knobs = {}
    folder = place.find("ReplicatedStorage/NeyviaTuning")
    for item in place.items(folder) if folder is not None else []:
        value = get(item, "Value")
        if value is not None:
            knobs[name_of(item)] = value
    return {"CharacterWalkSpeed": walk, "CharacterJumpHeight": round(height, 3), "Gravity": gravity,
            "useJumpPower": use_power, "knobs": knobs}


def _box(item: ET.Element) -> dict[str, Any] | None:
    frame, size = get(item, "CFrame"), get(item, "Size") or get(item, "size")
    if not frame or not size:
        return None
    r = frame["r"]
    half = [abs(r[i * 3 + 0]) * size[0] / 2 + abs(r[i * 3 + 1]) * size[1] / 2 + abs(r[i * 3 + 2]) * size[2] / 2 for i in range(3)]
    p = frame["p"]
    return {"min": [p[k] - half[k] for k in range(3)], "max": [p[k] + half[k] for k in range(3)], "top": p[1] + half[1]}


def _drop(boxes: list[dict[str, Any]]) -> float:
    return max(b["top"] for b in boxes) - min(b["top"] for b in boxes) if boxes else 0.0


class _Grid:
    """Boxes bucketed by x/z cells of at least ``reach`` studs, so a box's neighbours within ``reach`` are found
    without scanning every box. Boxes spanning very many cells (baseplates, terrain slabs) are always candidates."""

    BIG = 256

    def __init__(self, boxes: list[dict[str, Any]], reach: float):
        self.boxes, self.reach = boxes, max(0.0, reach)
        self.cell = max(16.0, self.reach + 1.0)
        self.k0 = max(1, math.ceil(self.reach / self.cell))
        self.cells: dict[tuple[int, int], list[int]] = {}
        self.big: list[int] = []
        for index, box in enumerate(boxes):
            x0, x1, z0, z1 = self.span(box)
            if (x1 - x0 + 1) * (z1 - z0 + 1) > self.BIG:
                self.big.append(index)
                continue
            for cx in range(x0, x1 + 1):
                for cz in range(z0, z1 + 1):
                    self.cells.setdefault((cx, cz), []).append(index)
        spans = [self.span(box) for box in boxes] or [(0, 0, 0, 0)]
        self.bounds = (min(s[0] for s in spans), max(s[1] for s in spans), min(s[2] for s in spans), max(s[3] for s in spans))

    def span(self, box: dict[str, Any]) -> tuple[int, int, int, int]:
        c = self.cell
        return (math.floor(box["min"][0] / c), math.floor(box["max"][0] / c),
                math.floor(box["min"][2] / c), math.floor(box["max"][2] / c))

    @staticmethod
    def ring(x0: int, x1: int, z0: int, z1: int, k: int):
        if k == 0:
            for cx in range(x0, x1 + 1):
                for cz in range(z0, z1 + 1):
                    yield cx, cz
            return
        a, b, c, d = x0 - k, x1 + k, z0 - k, z1 + k
        for cx in range(a, b + 1):
            yield cx, c
            yield cx, d
        for cz in range(c + 1, d):
            yield a, cz
            yield b, cz

    def near(self, box: dict[str, Any]) -> list[int]:
        """Indices of every box whose x/z edge distance to ``box`` can be within ``reach``, in index order."""
        x0, x1, z0, z1 = self.span(box)
        pool = set(self.big)
        for k in range(self.k0 + 1):
            for key in self.ring(x0, x1, z0, z1, k):
                pool.update(self.cells.get(key, ()))
        return sorted(pool)

    def best(self, box: dict[str, Any], score, overhang: float):
        """min over every box of score(index) -> (ok, gap, rise) or None, keyed (not ok, gap, index): rings widen until
        no unseen box can beat the best (an unseen box past ring k is more than k cells away)."""
        x0, x1, z0, z1 = self.span(box)
        gx0, gx1, gz0, gz1 = self.bounds
        pool, seen, top, k = set(self.big), set(), None, 0
        while True:
            for key in self.ring(x0, x1, z0, z1, k):
                pool.update(self.cells.get(key, ()))
            for index in pool - seen:
                row = score(index)
                if row is not None:
                    rank = (not row[0], row[1], index)
                    if top is None or rank < top[0]:
                        top = (rank, row)
            seen |= pool
            if x0 - k <= gx0 and x1 + k >= gx1 and z0 - k <= gz0 and z1 + k >= gz1:
                break
            if k >= self.k0 and top is not None and (not top[0][0] or top[0][1] <= k * self.cell - overhang):
                break
            k += 1
        return top[1] if top else (False, 0.0, 0.0)


def reach(place: Place) -> dict[str, Any]:
    """From the spawn, which platforms and the goal can a character reach with this place's own physics?"""
    tune = tuning_of(place)
    g, walk, height = tune["Gravity"], tune["CharacterWalkSpeed"], tune["CharacterJumpHeight"]
    v0 = math.sqrt(2 * g * height)
    parts, triggers = [], []
    for path, item in place.walk():
        if item.get("class") in {"Part", "SpawnLocation", "WedgePart", "MeshPart", "TrussPart"} and path.startswith("Workspace/"):
            box = _box(item)
            if not box:
                continue
            if get(item, "CanCollide", True) is not False and box["max"][0] - box["min"][0] >= 1 and box["max"][2] - box["min"][2] >= 1:
                parts.append({"path": path, "name": name_of(item), "class": item.get("class"), **box})
            elif get(item, "CanCollide", True) is False and name_of(item).lower().startswith("goal"):
                triggers.append({"path": path, "name": name_of(item), "class": item.get("class"), **box})
    spawns = [p for p in parts if p["class"] == "SpawnLocation"]
    goal = next((p for p in parts if p["name"].lower().startswith("goal")), None)
    # A Goal with CanCollide off is a touch trigger, not a floor: it counts as reached when a character standing on a
    # reached part can touch it (its bottom within a body height plus a jump). Before 8 Dec such a goal was dropped and
    # the check said "No part named Goal". It is never a surface to jump on from.
    goal_trigger = False
    if goal is None and triggers:
        goal = {**triggers[0], "trigger": True, "top": triggers[0]["min"][1] - CHARACTER_HEIGHT}
        parts.append(goal)
        goal_trigger = True

    def can(a, b):
        dx = max(0.0, b["min"][0] - a["max"][0], a["min"][0] - b["max"][0])
        dz = max(0.0, b["min"][2] - a["max"][2], a["min"][2] - b["max"][2])
        gap = max(0.0, math.hypot(dx, dz) - 2 * CHARACTER_HALF_WIDTH)  # the body overhangs both the edge it leaves and the one it lands on
        rise = b["top"] - a["top"]
        if rise > height * MARGIN:
            return False, gap, rise
        land = (v0 + math.sqrt(max(0.0, v0 * v0 - 2 * g * rise))) / g
        return gap <= walk * land * MARGIN, gap, rise

    # No jump covers more ground than the longest fall in this place allows, so only parts that close can link. A grid
    # of that cell size keeps the flood fill near-linear (a 6456-part map took 12.9 M pair checks and 70-100 s, run
    # twice per roblox.project, before 7 Dec). Same answers as the all-pairs scan: candidates are a superset of every
    # linking part and are visited in the original order, so routes and tie-breaks do not change.
    grid = _Grid(parts, walk * (v0 + math.sqrt(v0 * v0 + 2 * g * _drop(parts))) / g * MARGIN + 2 * CHARACTER_HALF_WIDTH)
    reached, frontier, route = set(), collections.deque(), {}
    for spawn in spawns:
        reached.add(spawn["path"])
        frontier.append(spawn)
    while frontier:
        here = frontier.popleft()
        if here.get("trigger"):
            continue
        for index in grid.near(here):
            other = parts[index]
            if other["path"] in reached:
                continue
            ok, _, _ = can(here, other)
            if ok:
                reached.add(other["path"])
                route[other["path"]] = here["path"]
                frontier.append(other)
    rows = []
    # the best source for each part: any reached part that can reach it, else the nearest reached part (lowest index on
    # ties, as min() did). Only reached parts can be sources, so they get their own grid (kept in index order, so the
    # tie-break is the same); most of a big map's parts are unreachable decoration the search would otherwise wade through.
    sources = [part for part in parts if part["path"] in reached and not part.get("trigger")]
    source_grid = _Grid(sources, grid.reach)
    for part in parts:
        best = source_grid.best(part, lambda index, part=part: can(sources[index], part)
                                if sources[index] is not part else None, 2 * CHARACTER_HALF_WIDTH)
        rows.append({"path": part["path"], "name": part["name"], "reachable": part["path"] in reached,
                     "gap": round(best[1], 2), "rise": round(best[2], 2), "spawn": part["class"] == "SpawnLocation",
                     "goal": part is goal, "top": [round((part["min"][0] + part["max"][0]) / 2, 2), round(part["top"] + 3, 2), round((part["min"][2] + part["max"][2]) / 2, 2)]})
    path_to_goal = []
    if goal and goal["path"] in reached:
        node = goal["path"]
        while node in route:
            path_to_goal.append(node)
            node = route[node]
        path_to_goal.reverse()
    tops = {row["path"]: row["top"] for row in rows}
    jump_length = walk * 2 * v0 / g
    return {"tuning": tune, "jumpHeight": round(height, 2), "jumpLength": round(jump_length, 2), "parts": rows,
            "spawns": len(spawns), "goal": goal["path"] if goal else "", "goalReachable": bool(goal and goal["path"] in reached),
            "goalTrigger": goal_trigger,
            "unreachable": [row["path"] for row in rows if not row["reachable"]], "route": [tops[p] for p in path_to_goal]}


# ============================================================================================ round trip

def _script_file(path: str, cls: str) -> str:
    return "src/" + path + SCRIPT_CLASSES[cls]


def _edited_since_export(folder: Path, files: dict[str, bytes]) -> list[str]:
    """Files an export would replace that hold neither what the last export wrote there nor what this one writes."""
    try:
        wrote = json.loads((folder / "neyvia-roblox.json").read_text(encoding="utf-8"))
        wrote = {**{row["file"]: row["sha256"] for row in wrote["scripts"]}, **(wrote.get("files") or {})}
    except (OSError, ValueError, KeyError, TypeError):
        wrote = {}
    edited = []
    for name, new in files.items():
        if not os.path.lexists(folder / name):
            continue
        try:
            raw = (folder / name).read_bytes()
        except OSError:
            edited.append(name)
            continue
        ways = {raw, raw.replace(b"\r\n", b"\n")}  # Windows and some editors end lines with both
        if new in ways or wrote.get(name) in {hashlib.sha256(way).hexdigest() for way in ways}:
            continue
        try:
            if name == "tuning.json" and json.loads(raw) == json.loads(new):
                continue  # the same numbers, written another way
        except ValueError:
            pass
        edited.append(name)
    return edited


def export(place_path: str | Path, folder: str | Path) -> dict[str, Any]:
    """Place → files: every script as a Rojo-named .luau file, tuning.json, level.json; place.rbxlx kept as the base."""
    place, folder = Place.load(place_path), Path(folder)
    base = folder / "place.rbxlx"
    scripts, texts = [], {}
    for path, item in place.walk():
        cls = item.get("class")
        if cls in SCRIPT_CLASSES:
            name, source = _script_file(path, cls), get(item, "Source", "") or ""
            texts[name] = source
            scripts.append({"path": path, "class": cls, "file": name, "sha256": hashlib.sha256(source.encode()).hexdigest()})
    tune = tuning_of(place)
    texts["tuning.json"] = json.dumps({k: tune[k] for k in ("CharacterWalkSpeed", "CharacterJumpHeight", "Gravity")} | {"knobs": tune["knobs"]}, indent=1)
    seen = reach(place)
    texts["level.json"] = json.dumps(seen["parts"], indent=1)
    files = {name: text.encode("utf-8") for name, text in texts.items()}
    if Path(place_path).resolve() != base.resolve():
        files["place.rbxlx"] = Path(place_path).read_bytes()
    edited = _edited_since_export(folder, files)
    if edited:
        raise ValueError(f"{', '.join(edited[:6])}{' and others' if len(edited) > 6 else ''} in {folder} changed since the last export, "
                         "and this export would replace that work. Put it into the place first (roblox.build), or export to a new folder. "
                         "Nothing was written.")
    folder.mkdir(parents=True, exist_ok=True)
    if "place.rbxlx" in files:
        base.write_bytes(files["place.rbxlx"])
    for name, text in texts.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    manifest = {"schema": SCHEMA, "base": "place.rbxlx", "scripts": scripts,
                "files": {name: hashlib.sha256(base.read_bytes() if name == "place.rbxlx" else texts[name].encode()).hexdigest()
                          for name in ("place.rbxlx", "tuning.json", "level.json")}, "exportedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    (folder / "neyvia-roblox.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return {"ok": True, "folder": str(folder), "scripts": len(scripts), "files": [row["file"] for row in scripts], "tuning": "tuning.json"}


def build(folder: str | Path, out: str | Path | None = None) -> dict[str, Any]:
    """Files → place: script sources from src/, new files as new scripts, tuning.json into the place's properties."""
    folder = Path(folder)
    place = Place.load(folder / "place.rbxlx")
    changed, added = [], []
    known = {path: item for path, item in place.walk() if item.get("class") in SCRIPT_CLASSES}
    src = folder / "src"
    for file in sorted(src.rglob("*.luau")) if src.is_dir() else []:
        rel = file.relative_to(src).as_posix()
        cls = "Script" if rel.endswith(".server.luau") else "LocalScript" if rel.endswith(".client.luau") else "ModuleScript"
        path = rel[: -len(SCRIPT_CLASSES[cls])]
        source = file.read_text(encoding="utf-8")
        item = known.get(path)
        if item is None:
            parent_path, _, name = path.rpartition("/")
            parent = place.ensure(parent_path) if parent_path else place.root
            parent.append(new_script(place, cls, name, source))
            added.append(path)
        elif (get(item, "Source", "") or "") != source:
            put(item, "Source", source, "ProtectedString")
            changed.append(path)
    tuning = json.loads((folder / "tuning.json").read_text(encoding="utf-8")) if (folder / "tuning.json").exists() else {}
    applied = apply_tuning(place, tuning)
    target = place.save(out or folder / "build" / "place.rbxlx")
    return {"ok": True, "place": str(target), "changed": changed, "added": added, "tuning": applied, "sha256": place.sha256()}


def apply_tuning(place: Place, tuning: dict[str, Any]) -> dict[str, Any]:
    applied = {}
    starter, workspace = place.find("StarterPlayer"), place.find("Workspace")
    for key in ("CharacterWalkSpeed", "CharacterJumpHeight"):
        if key in tuning and starter is not None:
            put(starter, key, float(tuning[key]), "float")
            applied[key] = float(tuning[key])
    if "CharacterJumpHeight" in tuning and starter is not None:
        put(starter, "CharacterUseJumpPower", False, "bool")
    if "Gravity" in tuning and workspace is not None:
        put(workspace, "Gravity", float(tuning["Gravity"]), "float")
        applied["Gravity"] = float(tuning["Gravity"])
    folder = place.find("ReplicatedStorage/NeyviaTuning")
    for name, value in (tuning.get("knobs") or {}).items():
        if folder is None:
            folder = place.ensure("ReplicatedStorage/NeyviaTuning", "Configuration")
        item = next((i for i in place.items(folder) if name_of(i) == name), None)
        if item is None:
            cls = "BoolValue" if isinstance(value, bool) else "IntValue" if isinstance(value, int) else "NumberValue" if isinstance(value, float) else "StringValue"
            item = new_item(place, cls, name)
            folder.append(item)
        put(item, "Value", value, "bool" if isinstance(value, bool) else "int" if isinstance(value, int) else "double" if isinstance(value, float) else "string")
        applied[name] = value
    return applied


# ============================================================================================ assets (.rbxmx)

def export_model(place_path: str | Path, instance: str, out: str | Path) -> dict[str, Any]:
    place = Place.load(place_path)
    item = place.find(instance)
    if item is None:
        raise ValueError(f"No instance at {instance} in the place.")
    doc = ET.fromstring(TEMPLATE)
    doc.append(copy.deepcopy(item))
    model = Place(ET.ElementTree(doc))
    target = model.save(out)
    return {"ok": True, "model": str(target), "instance": instance, "class": item.get("class"),
            "items": sum(1 for _ in model.walk()), "sha256": model.sha256()}


def import_model(place_path: str | Path, model_path: str | Path, parent: str, out: str | Path | None = None) -> dict[str, Any]:
    place, model = Place.load(place_path), Place.load(model_path)
    target_parent = place.find(parent) or place.ensure(parent)
    added = []
    for item in model.items():
        fresh = copy.deepcopy(item)
        for node in [fresh, *fresh.iter("Item")]:
            node.set("referent", "RBX" + uuid.uuid4().hex[:24].upper())  # never clash with the place's own referents
        target_parent.append(fresh)
        added.append(parent + "/" + name_of(fresh))
    saved = place.save(out or place_path)
    return {"ok": True, "place": str(saved), "added": added}


# ============================================================================================ LAYA (scene core)

def _scene_nodes(place: Place) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    seen = reach(place)
    nodes = [{"id": "place", "kind": "roblox-place", "certainty": "observed",
              "measurements": {"spawns": seen["spawns"], "goals": 1 if seen["goal"] else 0}}]
    for row in seen["parts"]:
        kind = "roblox-goal" if row["goal"] else "roblox-spawn" if row["spawn"] else "roblox-platform"
        nodes.append({"id": row["path"], "kind": kind, "certainty": "observed",
                      "measurements": {"reachable": row["reachable"], "gap": row["gap"], "rise": row["rise"]}})
    for result in check_scripts(place):
        nodes.append({"id": result["path"], "kind": "roblox-script", "certainty": "observed",
                      "measurements": {"errors": result["errors"], "deprecated": result["deprecated"]}})
    metrics = {"walkSpeed": seen["tuning"]["CharacterWalkSpeed"], "jumpHeight": seen["jumpHeight"],
               "unreachable": len(seen["unreachable"]), "boundedTuning": int(all(
                   BOUNDS[key][0] - 1e-6 <= seen["tuning"][key] <= BOUNDS[key][1] + 1e-6 for key in BOUNDS))}
    return nodes, metrics


def transcribe(source: dict[str, Any]) -> dict[str, Any]:
    nodes, metrics = _scene_nodes(Place.load(source["place"]))
    return {"surface": "roblox-place-file", "nodes": nodes, "metrics": metrics, "truncated": False,
            "provenance": {"place": Path(source["place"]).name}, "unknown": ["Feel in a real play test is proven by roblox.playtest in Studio."]}


def vocabulary() -> list[dict[str, Any]]:
    manual = Path(__file__).resolve().parents[2] / "manuals" / "cl" / "laya-3d.cl"
    return [rule for line in manual.read_text(encoding="utf-8").splitlines() if line.startswith("-- @predicate ")
            for rule in [json.loads(line[14:])] if DOMAIN in rule.get("domains", [])]


def checkpoint(source: dict[str, Any]) -> bytes:
    return Path(source["place"]).read_bytes()


def restore(source: dict[str, Any], saved: bytes) -> None:
    Path(source["place"]).write_bytes(saved)


def _needed(key: str, tune: dict[str, Any], gap: float, rise: float) -> float:
    """The value of one knob that would make a jump of this gap and rise reachable, the others unchanged."""
    g, walk, height = tune["Gravity"], tune["CharacterWalkSpeed"], tune["CharacterJumpHeight"]
    air = lambda H, gg: (math.sqrt(2 * gg * H) + math.sqrt(max(0.0, 2 * gg * (H - rise)))) / gg
    if key == "CharacterJumpHeight":
        need = max(height, rise / MARGIN + 0.05)
        while gap > walk * air(need, g) * MARGIN and need < BOUNDS[key][1]:
            need += 0.1  # a higher jump also stays longer in the air
        return need
    if key == "CharacterWalkSpeed":
        return gap / (MARGIN * air(height, g)) + 0.05 if rise <= height * MARGIN else walk
    t = gap / (MARGIN * walk)  # Gravity: lower gravity, longer flight for the same jump height
    return ((math.sqrt(2 * height) + math.sqrt(max(0.0, 2 * (height - rise)))) / t) ** 2 - 0.5 if t > 0 and rise <= height * MARGIN else g


def _tune(key: str):
    """A bounded knob change aimed at the finding's own gap and rise (its evidence), at least one step."""
    def fix(source: dict[str, Any], finding: dict[str, Any]) -> dict[str, Any]:
        place = Place.load(source["place"])
        tune = tuning_of(place)
        before = tune[key]
        evidence = finding.get("evidence") or {}
        target = _needed(key, tune, float(evidence.get("measurements.gap") or 0), float(evidence.get("measurements.rise") or 0))
        stepped = before + STEP[key]
        wanted = max(target, stepped) if STEP[key] > 0 else min(target, stepped)
        lo, hi = BOUNDS[key]
        after = round(min(hi, max(lo, wanted)), 2)
        apply_tuning(place, {key: after})
        place.save()
        return {"edit": f"{key} {round(before, 2)} → {after}", "bounded": lo <= after <= hi, "changed": after != before}
    return fix


def _both(source: dict[str, Any], finding: dict[str, Any]) -> dict[str, Any]:
    """Jump height just enough for the rise, then walk speed just enough for the gap (more jump if speed hits its cap)."""
    place = Place.load(source["place"])
    tune = tuning_of(place)
    evidence = finding.get("evidence") or {}
    gap, rise = float(evidence.get("measurements.gap") or 0), float(evidence.get("measurements.rise") or 0)
    g = tune["Gravity"]
    height = min(BOUNDS["CharacterJumpHeight"][1], max(tune["CharacterJumpHeight"], rise / MARGIN + 0.05))
    air = lambda H: (math.sqrt(2 * g * H) + math.sqrt(max(0.0, 2 * g * (H - rise)))) / g
    walk = max(tune["CharacterWalkSpeed"], gap / (MARGIN * air(height)) + 0.05)
    while walk > BOUNDS["CharacterWalkSpeed"][1] and height < BOUNDS["CharacterJumpHeight"][1]:
        height = min(BOUNDS["CharacterJumpHeight"][1], height + 0.2)
        walk = max(tune["CharacterWalkSpeed"], gap / (MARGIN * air(height)) + 0.05)
    height, walk = round(height, 2), round(min(walk, BOUNDS["CharacterWalkSpeed"][1]), 2)
    apply_tuning(place, {"CharacterJumpHeight": height, "CharacterWalkSpeed": walk})
    place.save()
    return {"edit": f"jump height {round(tune['CharacterJumpHeight'], 2)} → {height}, walk speed {round(tune['CharacterWalkSpeed'], 2)} → {walk}",
            "bounded": True, "changed": (height, walk) != (tune["CharacterJumpHeight"], tune["CharacterWalkSpeed"])}


def _modernize_fix(source: dict[str, Any], finding: dict[str, Any]) -> dict[str, Any]:
    place = Place.load(source["place"])
    item = next((it for path, it in place.walk() if path == finding["node"]), None)
    if item is None:
        return {"edit": "script not found", "changed": False}
    fixed, count = modernize(get(item, "Source", "") or "")
    put(item, "Source", fixed, "ProtectedString")
    place.save()
    return {"edit": f"{finding['node']}: {count} deprecated call{'s' if count != 1 else ''} → task.*", "changed": bool(count)}


FIXES = {"roblox.tune.jump_up": _tune("CharacterJumpHeight"), "roblox.tune.speed_up": _tune("CharacterWalkSpeed"),
         "roblox.tune.gravity_down": _tune("Gravity"), "roblox.tune.jump_and_speed": _both, "roblox.luau.modernize": _modernize_fix}


def ensure_adapter():
    from .scene_core import Adapter, adapter, register
    try:
        return adapter(DOMAIN)
    except ValueError:
        made = Adapter(transcribe=transcribe, vocabulary=vocabulary, fixes=dict(FIXES), checkpoint=checkpoint, restore=restore)
        register(DOMAIN, made)
        return made


def tune(root: str | Path, place_path: str | Path, *, steps: int = 12, seconds: float = 30.0,
         allowed: list[str] | None = None) -> dict[str, Any]:
    """LAYA repair of the place: scene_core.improve with this place's findings; bounded tuning, kept only if better."""
    from .scene_core import improve, judge, transcribe as scene_transcribe
    ensure_adapter()
    source = {"place": str(place_path)}
    before = reach(Place.load(place_path))
    started, all_steps, receipts = time.perf_counter(), [], []
    order = [fix for fix in ("roblox.luau.modernize", "roblox.tune.jump_up", "roblox.tune.jump_and_speed", "roblox.tune.speed_up",
                             "roblox.tune.gravity_down")
             if fix in (allowed or list(FIXES))]
    progress = True
    while progress and len(all_steps) < steps and time.perf_counter() - started < seconds:
        progress = False
        for fix in order:  # each knob gets its own improve run; scene_core keeps it only when findings strictly shrink
            left = seconds - (time.perf_counter() - started)
            if left <= 0 or len(all_steps) >= steps:
                break
            result = improve(DOMAIN, source, {"max_steps": min(4, steps - len(all_steps)), "max_seconds": max(1.0, min(left, 60.0)),
                                              "allowed_fixes": [fix], "guards": {"boundedTuning": "min"}}, root=str(root))
            all_steps += result["steps"]
            receipts.append(result["receipt"])
            progress = progress or any(step["status"] == "kept" for step in result["steps"])
    after = reach(Place.load(place_path))
    verdict = judge(scene_transcribe(DOMAIN, source), root=str(root), record=False)
    kept = [step for step in all_steps if step["status"] == "kept"]
    return {"ok": not verdict["findings"], "place": str(place_path), "steps": len(all_steps), "kept": len(kept),
            "reverted": sum(step["status"] == "reverted" for step in all_steps),
            "edits": [step.get("fix", {}).get("edit") for step in kept], "before": {"unreachable": before["unreachable"], "tuning": before["tuning"]},
            "after": {"unreachable": after["unreachable"], "tuning": after["tuning"], "goalReachable": after["goalReachable"]},
            "findingsLeft": [{"predicate": f["predicate"], "node": f["node"]} for f in verdict["findings"]], "receipts": receipts}


# ============================================================================================ checks

def check_scripts(place: Place) -> list[dict[str, Any]]:
    """check_luau for every script in the place, parsed by luau-compile in one batch; a Script with RunContext=Client
    is checked as the client script it is (its row keeps class Script and says runContext Client)."""
    items = [(path, item) for path, item in place.walk() if item.get("class") in SCRIPT_CLASSES]
    sources = [get(item, "Source", "") or "" for _path, item in items]
    rows = []
    for (path, item), source, parsed in zip(items, sources, parse_luau(sources)):
        cls = script_class(item)
        row = check_luau(source, name_of(item), cls, path, parsed)
        if cls != item.get("class"):
            row = {**row, "class": item.get("class"), "runContext": "Client"}
        rows.append(row)
    return rows


def check_place(place_path: str | Path, *, outside: bool = True) -> dict[str, Any]:
    place = Place.load(place_path)
    scripts = check_scripts(place)
    seen = reach(place)
    problems = []
    if not seen["spawns"]:
        problems.append("No SpawnLocation: players appear at the world origin.")
    if not seen["goal"]:
        problems.append("No part named Goal: Neyvia cannot check the level can be finished.")
    elif not seen["goalReachable"]:
        problems.append("The goal cannot be reached with this place's walk speed, jump height and gravity.")
    notes = []
    if seen.get("goalTrigger"):
        notes.append(f"{seen['goal']} has CanCollide off, so it was checked as a touch trigger: reached when a character on a "
                     "reached part can touch it, never as a floor to jump from.")
    client_scripts = [row["path"] for row in scripts if row.get("runContext") == "Client"]
    if client_scripts:
        notes.append(f"{len(client_scripts)} Script(s) with RunContext=Client were checked as client scripts.")
    if seen["unreachable"]:
        problems.append(f"{len(seen['unreachable'])} part(s) cannot be reached from the spawn: " + ", ".join(p.split('/')[-1] for p in seen["unreachable"][:6]) + ".")
    knobs = seen["tuning"]["knobs"]
    for row in scripts:
        source = get(place.find(row["path"]), "Source", "") or ""
        holders = set(re.findall(r"local\s+(\w+)\s*=\s*[^\n]*NeyviaTuning", source))
        names = re.findall(r'NeyviaTuning["\']?\)?\s*[:.]\s*(?:WaitForChild|FindFirstChild)\(\s*["\'](\w+)', source) + \
            re.findall(r"NeyviaTuning\.(\w+)", source)
        for holder in holders:
            names += re.findall(r"\b" + holder + r"\s*:\s*(?:WaitForChild|FindFirstChild)\(\s*[\"'](\w+)", source)
            names += [n for n in re.findall(r"\b" + holder + r"\.(\w+)", source) if n not in {"Parent", "Name", "ChildAdded"}]
        for name in dict.fromkeys(names):
            if name not in knobs:
                problems.append(f"{row['path']} reads NeyviaTuning/{name}, which the place does not have.")
    extra = []
    if outside and scripts:
        temp = Path(place_path).parent / ".neyvia-luau-check"
        temp.mkdir(exist_ok=True)
        files = []
        for index, (path, item) in enumerate((p, i) for p, i in place.walk() if i.get("class") in SCRIPT_CLASSES):
            file = temp / f"{index:03d}-{name_of(item)}.luau"
            file.write_text(get(item, "Source", "") or "", encoding="utf-8")
            files.append(file)
        extra = outside_tools(files)
        shutil.rmtree(temp, ignore_errors=True)
    errors = sum(row["errors"] for row in scripts) + sum(1 for p in problems if "cannot" in p or "No " in p[:3])
    return {"schema": SCHEMA, "place": str(place_path), "ok": errors == 0 and not problems, "scripts": scripts, "problems": problems,
            "reach": {k: seen[k] for k in ("jumpHeight", "jumpLength", "goal", "goalReachable", "goalTrigger", "unreachable", "spawns")},
            "tuning": seen["tuning"], "notes": notes, "outsideTools": extra, "plain": ("Place checks passed." if errors == 0 and not problems else
                                             f"{sum(r['errors'] for r in scripts)} script error(s); " + " ".join(problems))}


# ============================================================================================ playtest

def playtest(root: str | Path, place_path: str | Path, *, seconds: int = 30, gamedev: Any = None, wait_seconds: float = 90.0) -> dict[str, Any]:
    """A real play test in Roblox Studio through the Neyvia bridge plugin; the receipt is kept next to the place."""
    from .neyvia_gamedev import installed_editor, service_for
    service = gamedev or service_for(Path(root))
    place_path = Path(place_path)
    loaded = Place.load(place_path)
    if not any(name_of(item) == "NeyviaPlaytest" and item.get("class") in SCRIPT_CLASSES for _path, item in loaded.walk()):
        return {"ok": False, "status": "needs-playtest-script",
                "plain": "This place has no NeyviaPlaytest script, so a play test here would report nothing. Start the place "
                         "with roblox.new (it adds ServerScriptService/NeyviaPlaytest), or test a Rojo game that has its own "
                         "test script with roblox.studio_test."}
    seen = reach(loaded)
    sessions = [s for s in service.sessions().get("sessions", []) if s.get("engine") == "roblox" and s.get("status") == "connected"]
    edit = next((s for s in sessions if s.get("context") == "Edit" and "run" in (s.get("capabilities") or [])), None)
    if not edit:
        studio = installed_editor("roblox") if gamedev is None else None
        steps = ["Open this place in Roblox Studio: " + str(place_path),
                 "Install the Neyvia bridge once: neyvia.gamedev.setup with engine roblox and this project folder, then add the "
                 "plugin file from .neyvia/roblox/ to Studio's Plugins folder and allow its local HTTP requests.",
                 "Run roblox.playtest again; Neyvia waits for the plugin to connect."]
        return {"ok": False, "status": "needs-studio", "studioInstalled": bool(studio and studio.get("installed")) if isinstance(studio, dict) else bool(studio),
                "steps": steps, "plain": "No Roblox Studio with the Neyvia plugin is connected, so no play test ran.", "route": seen["route"]}
    test_args = {"neyvia": {"route": seen["route"], "seconds": int(max(5, min(120, seconds))), "place": place_path.name}}
    queued = service.action({"sessionId": edit["sessionId"], "action": "run", "args": {"mode": "play", "testArgs": test_args}})
    started = service.wait(queued["requestId"], 30000)
    if started.get("status") != "succeeded":
        return {"ok": False, "status": "did-not-start", "plain": "Studio did not start the play test: " + str(started.get("error") or started.get("status")),
                "receipt": started}
    deadline, result = time.time() + wait_seconds, None
    while time.time() < deadline:
        live = next((s for s in service.sessions().get("sessions", []) if s.get("engine") == "roblox" and s.get("context") == "Edit"
                     and s.get("status") == "connected"), None)
        if live:
            look = service.action({"sessionId": live["sessionId"], "action": "inspect", "args": {"path": "game", "depth": 0}})
            seen_now = service.wait(look["requestId"], 15000)
            state = (seen_now.get("result") or {})
            if not state.get("playLaunchActive") and state.get("playResult"):
                result = state["playResult"]
                break
        time.sleep(2)
    if result is None:
        return {"ok": False, "status": "no-result", "plain": f"The play test did not report back within {int(wait_seconds)} s."}
    value = result.get("value") or {}
    receipt = {"schema": SCHEMA + ".playtest", "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "place": place_path.name,
               "placeSha256": hashlib.sha256(place_path.read_bytes()).hexdigest(), "succeeded": bool(result.get("succeeded")),
               "spawned": bool(value.get("spawned")), "reachedGoal": bool(value.get("reachedGoal")), "errors": value.get("errors") or [],
               "worstFrameMs": value.get("worstFrameMs"), "steps": value.get("steps") or [], "tuning": value.get("tuning") or {},
               "error": result.get("error")}
    folder = place_path.parent / ".neyvia" / "roblox" / "playtests"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (time.strftime("%Y%m%d-%H%M%S") + ".json")
    path.write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    ok = receipt["succeeded"] and receipt["spawned"] and receipt["reachedGoal"] and not receipt["errors"]
    return {"ok": ok, "status": "played", "receipt": str(path), **receipt,
            "plain": ("The play test reached the goal with no errors." if ok else
                      "The play test ran: " + ("goal reached" if receipt["reachedGoal"] else "goal not reached") + f", {len(receipt['errors'])} error(s).")}


# ============================================================================================ tools

TEXT = {"type": "string"}
DEFINITIONS = [
    ("roblox.new", "Start a Roblox place without Studio: a small obby (spawn, platforms, goal), a coin script reading "
     "ReplicatedStorage/NeyviaTuning and the NeyviaPlaytest script, saved as .rbxlx in the project folder.",
     {"project": TEXT, "gaps": {"type": "array", "items": {"type": "number"}, "maxItems": 20},
      "rises": {"type": "array", "items": {"type": "number"}, "maxItems": 20}}, ["project"]),
    ("roblox.check", "Check a Roblox place (.rbxlx) or one Luau source: syntax and blocks by Luau's own parser "
     "(luau-compile; Neyvia's scanner only when it is missing, said in each script's parser field), deprecated calls, "
     "client/server (a Script with RunContext=Client counts as a client script), trusting the client, loops that never "
     "wait, --!strict; spawn, goal (the first part whose name starts with Goal; one with CanCollide off is checked as a "
     "touch trigger and the answer says so), every platform reachable with the place's own walk speed, jump height and "
     "gravity, tuning names scripts read; luau-analyze and selene when installed. Read-only.",
     {"place": TEXT, "source": TEXT, "class": {"type": "string", "enum": list(SCRIPT_CLASSES)}}, []),
    ("roblox.export", "Place → files: every script as a Rojo-named .luau file under src/, tuning.json and level.json, so "
     "scripts are edited as files.", {"place": TEXT, "folder": TEXT}, ["place", "folder"]),
    ("roblox.build", "Files → place: script files back into the place (new files become scripts), tuning.json into "
     "StarterPlayer, Workspace and NeyviaTuning; writes build/place.rbxlx.", {"folder": TEXT, "out": TEXT}, ["folder"]),
    ("roblox.asset", "Models as files: export an instance of a place to .rbxmx, or import a .rbxmx under a parent "
     "(fresh referents, nothing in the place overwritten).",
     {"action": {"type": "string", "enum": ["export", "import"]}, "place": TEXT, "instance": TEXT, "model": TEXT,
      "parent": TEXT, "out": TEXT}, ["action", "place"]),
    ("roblox.tune", "LAYA repair of a place, model-free: unreachable platforms and goal, deprecated calls; tries bounded "
     "fixes (jump height, walk speed, gravity, task.* calls) and keeps one only when the findings strictly shrink.",
     {"place": TEXT, "steps": {"type": "integer", "minimum": 1, "maximum": 20}}, ["place"]),
    ("roblox.playtest", "Play the place in Roblox Studio through the Neyvia bridge plugin (StudioTestService): the "
     "place must already hold the ServerScriptService/NeyviaPlaytest script (roblox.new adds it; a place without it is "
     "refused before Studio is asked), which walks the checked route and reports errors and frame time; the receipt is "
     "kept next to the place. Needs a Studio open with the bridge plugin connected and says what to open when there is "
     "none. For a Rojo game with its own test script use roblox.studio_test instead (hidden Studio, no setup).", {"place": TEXT, "seconds": {"type": "integer", "minimum": 5, "maximum": 120}}, ["place"]),
    ("roblox.contracts", "Run the Roblox contracts offline: a real place built, checked, round-tripped, tuned and "
     "play-tested against a stand-in Studio bridge; no Studio, no network, no model.", {}, []),
]
MUTABILITY = {"roblox.new": "artifact_write", "roblox.check": "read", "roblox.export": "artifact_write",
              "roblox.build": "artifact_write", "roblox.asset": "artifact_write", "roblox.tune": "artifact_write",
              "roblox.playtest": "artifact_write", "roblox.contracts": "read"}


def _path(root: Path, value: Any) -> Path:
    path = Path(str(value or "")).expanduser()
    return path if path.is_absolute() else root / path


def call(service: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    root = Path(getattr(getattr(service, "bus", None), "root", None) or service.root)
    from .kept_files import around
    if name == "roblox.contracts":
        from .roblox_studio_contracts import self_check
        return self_check()
    if name == "roblox.new":
        project = _path(root, args["project"])
        if os.path.lexists(project / "place.rbxlx"):
            raise ValueError(f"{project} already holds place.rbxlx, and a new place would replace it. Work on that place, or give "
                             "another project folder.")
        place = new_place(args.get("gaps"), args.get("rises"))
        target = place.save(project / "place.rbxlx")
        return {"ok": True, "place": str(target), **check_place(target, outside=False)}
    if name == "roblox.check":
        if args.get("source") is not None:
            return check_luau(str(args["source"]), cls=str(args.get("class") or "Script"))
        return check_place(_path(root, args["place"]))
    if name == "roblox.export":
        return export(_path(root, args["place"]), _path(root, args["folder"]))
    if name == "roblox.build":
        folder, out = _path(root, args["folder"]), _path(root, args["out"]) if args.get("out") else None
        return around([out or folder / "build" / "place.rbxlx"], lambda: build(folder, out))
    if name == "roblox.asset":
        if args["action"] == "export":
            out = _path(root, args.get("out") or "model.rbxmx")
            return around([out], lambda: export_model(_path(root, args["place"]), str(args["instance"]), out))
        out = _path(root, args["out"]) if args.get("out") else None
        return around([out or _path(root, args["place"])], lambda: import_model(
            _path(root, args["place"]), _path(root, args["model"]), str(args.get("parent") or "Workspace"), out))
    if name == "roblox.tune":
        return around([_path(root, args["place"])], lambda: tune(root, _path(root, args["place"]), steps=int(args.get("steps") or 12)))
    if name == "roblox.playtest":
        return playtest(root, _path(root, args["place"]), seconds=int(args.get("seconds") or 30))
    raise ValueError("Unknown Roblox tool")

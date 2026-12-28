"""CL proofs for the control UI's drawn assets (config/proofs/assets.json, manual design).

  ui.assets.meter-parts     every meter shows what fills it, or names the app that did not report it
  ui.assets.meter-palette   the meter part colours read at 3:1 on every theme surface, stay apart from each
                            other and from the sun colours (amber running, gold needs you, red failed)
  ui.assets.theme-colours   no drawn asset takes a colour outside the theme tokens; the known legacy files
                            form a baseline that may only shrink
  ui.assets.manifest-icons  every icon the manifest, index.html and the service worker name exists at its
                            stated size; the maskable icon keeps its 80% safe zone, the iOS icon is opaque and
                            the notification badge is a white silhouette

Pure source and file checks plus the chat cards model under node; nothing is served or rendered. The screenshots
in proof/n6-cloud/assets are the rendered evidence.
"""
from __future__ import annotations

import itertools
import json
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path

from .proofs_a_sessions import require

REPO = Path(__file__).resolve().parents[2]
NEXT = REPO / "web" / "src" / "neyvia" / "next"
PUBLIC = REPO / "web" / "public"

# ---------------------------------------------------------------- meter parts


_MODEL_SCRIPT = r"""
const m = await import(process.argv[1]);
const cache = (o) => Object.entries(o).map(([id, tokens]) => ({ group: "cache", id, tokens }));
const content = (o) => Object.entries(o).map(([id, tokens]) => ({ group: "content", id, tokens, estimated: id !== "conversation" }));
const ring = c => { const r = m.contextRing(c); return r && { label: r.label, level: r.level, group: r.group, parts: r.parts.map(p => [p.id, p.tokens, p.percent, p.tone]),
  also: r.alsoParts.map(p => p.id), unsplit: r.unsplit, next: r.next, spoken: r.spoken, free: r.free && r.free.tokens, triggerRatio: r.triggerRatio }; };
console.log(JSON.stringify({
  native: ring({ used_tokens: 74000, window_tokens: 200000, auto_compact_tokens: 170000, source: "provider-usage",
    parts: [...content({ instructions: 6200, manuals: 3100, tools: 9400, conversation: 55300 }), ...cache({ cached: 60000, fresh: 14000 })] }),
  claude: ring({ used_tokens: 158000, window_tokens: 200000, auto_compact_tokens: 167000, source: "claude-cli", parts: cache({ cached: 146500, cache_write: 7800, fresh: 3700 }) }),
  codex: ring({ used_tokens: 30900, window_tokens: 272000, source: "codex-app-server", parts: cache({ cached: 24000, fresh: 6000, output: 900 }) }),
  full: ring({ used_tokens: 272000, window_tokens: 272000, source: "codex-app-server" }),
  opencode: ring({ used_tokens: 12000, source: "opencode" }),
  unknownApp: ring({ used_tokens: 12000, window_tokens: 100000 }),
  forged: ring({ used_tokens: 50000, window_tokens: 200000, source: "claude-cli", parts: cache({ cached: 40000, fresh: 1 }) }),
  card: m.contextCard({ context: { usedTokens: 170000, windowTokens: 200000, autoCompactTokens: 180000 } }).tone,
  cardFull: m.contextCard({ context: { usedTokens: 200000, windowTokens: 200000 } }).tone,
  limit: m.limitFillWords("Codex"), limitHere: m.limitFillWords("Claude Code", { inUsage: true }),
}));
"""


def _model() -> dict:
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    done = subprocess.run(["node", "--input-type=module", "-e", _MODEL_SCRIPT, (NEXT / "nxChatCardsModel.js").as_uri()], cwd=REPO,
                          capture_output=True, text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, "ui.assets.meter-parts", "the chat cards model must load under node: " + done.stderr[-400:])
    return json.loads(done.stdout)


def _meter_parts() -> dict:
    contract = "ui.assets.meter-parts"
    from .connected_sessions.context_parts import claude_parts, clean_parts, codex_parts, native_parts
    from .connected_sessions.codex_items import context_from_usage
    # Backend: a split is kept only when it adds up to what the app reported; anything else is dropped, never padded.
    claude = claude_parts({"input_tokens": 3700, "cache_read_input_tokens": 146500, "cache_creation_input_tokens": 7800})
    require([(p["id"], p["tokens"]) for p in claude] == [("cached", 146500), ("cache_write", 7800), ("fresh", 3700)]
            and claude_parts({"output_tokens": 5}) is None, contract, f"Claude's cache split must follow its usage: {claude}")
    codex = context_from_usage({"last": {"inputTokens": 30000, "cachedInputTokens": 24000, "outputTokens": 900, "totalTokens": 30900}}, updated_at=None)
    require(codex.used_tokens == 30900 and [(p["id"], p["tokens"]) for p in codex.parts] == [("cached", 24000), ("fresh", 6000), ("output", 900)]
            and codex_parts({"inputTokens": 30000, "cachedInputTokens": 24000, "outputTokens": 900}, 31900) is None,
            contract, f"Codex's split must add up to its total or be dropped: {codex}")
    native = native_parts(52000, 40000, instructions=6000, manuals=3000, tools=9000)
    groups = {p["group"] for p in native}
    require(groups == {"cache", "content"} and sum(p["tokens"] for p in native if p["group"] == "content") == 52000
            and all(p["estimated"] == (p["id"] in ("instructions", "manuals", "tools")) for p in native if p["group"] == "content")
            and native_parts(10000, None, instructions=6000, manuals=3000, tools=9000) is None
            and clean_parts([{"group": "cache", "id": "cached", "tokens": 1}], 52000) is None,
            contract, f"Neyvia's own parts are estimates that must not exceed the provider's total: {native}")
    # UI model: the ring's arcs are the reported parts, a missing split names the app, states follow the window.
    seen = _model()
    native_ring, claude_ring, codex_ring = seen["native"], seen["claude"], seen["codex"]
    require(native_ring["group"] == "content" and [p[0] for p in native_ring["parts"]] == ["instructions", "manuals", "tools", "conversation"]
            and native_ring["also"] == ["cached", "fresh"] and native_ring["free"] == 126000 and native_ring["level"] == "ok"
            and native_ring["next"] == "Neyvia will summarise older messages at 85%." and "Conversation 28%" in native_ring["spoken"],
            contract, f"a Neyvia chat's ring must draw what its prompt holds: {native_ring}")
    require(claude_ring["group"] == "cache" and claude_ring["level"] == "near" and claude_ring["next"].startswith("Claude Code will summarise")
            and codex_ring["group"] == "cache" and [p[0] for p in codex_ring["parts"]] == ["cached", "fresh", "output"] and codex_ring["level"] == "ok",
            contract, f"Claude Code and Codex rings must draw the provider's cache split, amber only near compaction: {claude_ring} {codex_ring}")
    require(seen["full"]["level"] == "full" and seen["full"]["unsplit"] == "Breakdown not reported by Codex"
            and seen["opencode"]["unsplit"] == "Breakdown not reported by OpenCode" and seen["opencode"]["parts"] == []
            and seen["unknownApp"]["unsplit"] == "Breakdown not reported by this app"
            and seen["forged"]["parts"] == [] and seen["forged"]["unsplit"].startswith("Breakdown not reported"),
            contract, f"a missing or inconsistent split must say which app did not report it: {seen['opencode']} {seen['forged']}")
    require(seen["card"] == "caution" and seen["cardFull"] == "red", contract,
            f"the Context card is amber near compaction and red only when the next request cannot fit: {seen['card']} {seen['cardFull']}")
    require("not what used it" in seen["limit"] and seen["limit"].startswith("Codex") and "table on this page" in seen["limitHere"],
            contract, f"plan windows must say the app reports only how full they are: {seen['limit']}")
    # Rendered sources: each meter draws from those models; the single-arc ring and the single-fill bars are gone.
    ring_src = (NEXT / "NxContextRing.jsx").read_text(encoding="utf-8")
    cards_src = (NEXT / "NxChatCards.jsx").read_text(encoding="utf-8")
    usage_src = (NEXT / "NxUsage.jsx").read_text(encoding="utf-8")
    require("<ContextArcs meter={ring}" in ring_src and "<ContextBar meter={ring}" in ring_src and "<SpendBar spent={spent}" in ring_src
            and "nx-ring-fill" not in ring_src, contract, "the composer ring must draw parts and keep turn spend on its own meter")
    require("<ContextBar meter={view.meter}" in cards_src and "limitFillWords(" in cards_src and "<Meter value={view.percent}" not in cards_src,
            contract, "a chat's context must draw its parts")
    require("limitFillWords(appName(app), { inUsage: true })" in usage_src,
            contract, "every plan window meter must say what it cannot show")
    return {"rings": {key: seen[key]["level"] for key in ("native", "claude", "codex", "full", "opencode")}}


# ---------------------------------------------------------------- meter palette


def _hex(value: str) -> tuple[float, float, float]:
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _contrast(a: str, b: str) -> float:
    lum = lambda h: sum(w * _linear(c) for w, c in zip((0.2126, 0.7152, 0.0722), _hex(h)))
    low, high = sorted((lum(a), lum(b)))
    return (high + 0.05) / (low + 0.05)


def _oklab(value: str) -> tuple[float, float, float]:
    r, g, b = (_linear(c) for c in _hex(value))
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s, 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def _distance(a: str, b: str) -> float:
    return sum((x - y) ** 2 for x, y in zip(_oklab(a), _oklab(b))) ** 0.5


def _mix(a: str, b: str, share: float) -> str:
    return "#" + "".join(f"{round((share * x + (1 - share) * y) * 255):02x}" for x, y in zip(_hex(a), _hex(b)))


def _meter_palette() -> dict:
    contract = "ui.assets.meter-palette"
    css = (NEXT / "nxThemes.css").read_text(encoding="utf-8")
    tokens = (NEXT / "nxTokens.css").read_text(encoding="utf-8")
    require("--nx-part-1: var(--nx-accent);" in tokens and "--nx-part-4: var(--nx-muted);" in tokens, contract,
            "parts 1 and 4 must be the theme's accent and muted ink")
    themes = re.findall(r'data-nx-theme="([a-z]+)"\] \{ --nx-part-2: (#[0-9a-f]{6}); --nx-part-3: (#[0-9a-f]{6}); \}', css)
    from_registry = re.findall(r'\{ id: "([a-z]+)"', (NEXT / "nxThemeRegistry.js").read_text(encoding="utf-8"))
    require(sorted(name for name, *_ in themes) == sorted(from_registry), contract,
            f"every theme must set its two meter companions: {sorted(n for n, *_ in themes)} vs {sorted(from_registry)}")
    report = {}
    for name, part2, part3 in themes:
        start = css.index(":root,") if name == "dark" else css.index(f'.nx[data-nx-theme="{name}"] {{')
        block = css[start: css.index("\n}", start)]
        tok = lambda key: re.search(r"--nx-" + key + r":\s*(#[0-9a-fA-F]{6})", block).group(1)
        surfaces = [tok("panel"), tok("bg"), tok("raised")]
        parts = [tok("accent"), part2, part3, tok("muted")]
        free = _mix(tok("text"), tok("panel"), 0.13)
        worst = min(_contrast(colour, surface) for colour in parts for surface in surfaces)
        apart = min(_distance(a, b) for a, b in itertools.combinations(parts + [free], 2))
        sun = min(_distance(colour, tok(key)) for colour in (part2, part3) for key in ("amber", "gold", "red"))
        require(worst >= 3 and apart >= 0.08 and sun >= 0.12, contract,
                f"{name}: meter parts need 3:1 on panel/page/raised ({worst:.2f}), 0.08 apart ({apart:.3f}) and 0.12 from the sun colours ({sun:.3f})")
        report[name] = {"contrast": round(worst, 2), "apart": round(apart, 3), "fromSun": round(sun, 3)}
    chart = (NEXT / "nxUsageModel.js").read_text(encoding="utf-8")
    colours = re.search(r"const AGENT_COLORS = \{([^}]*)\}", chart).group(1)
    require(not re.search(r"--nx-(gold|amber|red|state-)", colours), contract, f"the token chart must not paint agents with state colours: {colours}")
    return report


# ---------------------------------------------------------------- theme colours

_COLOUR = re.compile(r"#[0-9a-fA-F]{8}\b|#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|\brgba?\([^)]*\)|\bhsla?\([^)]*\)")
# Colour data by design: theme and skin definitions, generated brand marks, fixtures. Checked elsewhere or not drawn.
_DATA_FILES = {"nxThemes.css", "nxTokens.css", "providerMarksData.js", "neyviaSunMarkData.js", "nxThemeRegistry.js"}
# Raw colours found on 2026-11-06 (n6/assets). A file may only go down; a new file or a higher count fails.
# Add `nx-raw-colour: <reason>` in a comment before a rule that must keep a fixed colour (a QR code, a scrim on a screenshot).
RAW_COLOUR_BASELINE = {
    "NxDeviceAccessibility.css": 10, "NxKomorebi.jsx": 4, "NxLook.jsx": 2, "NxNeyviaMark.jsx": 14, "NxPhone.jsx": 7, "NxRain.jsx": 2,
    "NxTerminalPane.jsx": 7, "NxThemeAmbient.jsx": 8, "agentview/nxAgentViewExample.js": 50, "nxAppSkinModel.js": 315, "nxCuaFixture.js": 27,
    "nxDevFixtures.js": 7, "nxIdentities.css": 77, "nxImageStudio.css": 7, "nxLivePreview.css": 9, "nxLookModel.js": 128, "nxPdfModel.js": 1,
    "nxPhoneEntry.css": 6,  # the Star theme's own sign-in page
    "nxPlayPanel.css": 38, "nxProjectPreview.css": 6, "nxSunModel.js": 5, "nxToolShared.css": 176,
}


def raw_colours(path: Path, tokens: set[str]) -> list[tuple[int, str]]:
    """Colours in a file that are not a token definition, a fallback of a defined token, or under a stated exemption."""
    found, exempt = [], False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if "nx-raw-colour:" in line:
            exempt = True
        for match in _COLOUR.finditer(line):
            before = line[:match.start()]
            # A colour in a comment is not drawn; "PR #209" or "(#206)" there is a number (4 Dec).
            if line.lstrip().startswith(("//", "/*", "*")) or "//" in before or re.search(r"\b(?:PRs?|issues?)\s*$", before, re.I):
                continue
            if re.search(r"--[a-z0-9-]+\s*:\s*[^;]*$", before):
                continue
            fallback = re.search(r"var\((--[a-z0-9-]+),[^()]*$", before)
            if (fallback and fallback.group(1) in tokens) or exempt:
                continue
            found.append((number, match.group(0)))
        if line.rstrip().endswith("}"):
            exempt = False
    return found


def _theme_colours() -> dict:
    contract = "ui.assets.theme-colours"
    tokens = set(re.findall(r"(--nx-[a-z0-9-]+)\s*:", (NEXT / "nxThemes.css").read_text(encoding="utf-8") + (NEXT / "nxTokens.css").read_text(encoding="utf-8")))
    counts, grown = {}, []
    for path in sorted(NEXT.rglob("*")):
        if path.suffix not in (".css", ".jsx", ".js") or "vendor" in path.parts or path.name in _DATA_FILES or ".test." in path.name:
            continue
        hits = raw_colours(path, tokens)
        if not hits:
            continue
        name = path.relative_to(NEXT).as_posix()
        counts[name] = len(hits)
        if len(hits) > RAW_COLOUR_BASELINE.get(name, 0):
            grown.append(f"{name}: {len(hits)} (baseline {RAW_COLOUR_BASELINE.get(name, 0)}), first {hits[0]}")
    require(not grown, contract, "colours outside the theme tokens grew: " + "; ".join(grown))
    # The fixed files from this pass stay fixed.
    for name in ("nxMemory.css", "nxNightRecap.css", "nxDictation.css", "nxRunDeck.css", "nxRunBoard.css", "nxDocs.css", "nxDesignTaste.css", "NxContextMeter.jsx",
                 "nxContextMeter.css", "nxContextRing.css", "nxUsageModel.js"):
        require(name not in counts, contract, f"{name} must take every colour from the theme tokens: {counts.get(name)}")
    return {"files": len(counts), "colours": sum(counts.values()), "baselineColours": sum(RAW_COLOUR_BASELINE.values())}


# ---------------------------------------------------------------- manifest icons


def read_png(path: Path) -> tuple[int, int, int, list[bytes]]:
    """(width, height, channels, rows) of an 8-bit, non-interlaced PNG: enough to check size, opacity and alpha."""
    data = path.read_bytes()
    require(data[:8] == b"\x89PNG\r\n\x1a\n", "ui.assets.manifest-icons", f"{path.name} is not a PNG")
    at, idat, header = 8, b"", None
    while at < len(data):
        length, kind = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8: at + 8 + length]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        at += 12 + length
    width, height, depth, colour, _, _, interlace = header
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(colour)
    require(depth == 8 and channels and not interlace, "ui.assets.manifest-icons", f"{path.name}: unsupported PNG layout {header}")
    raw, stride, rows, previous = zlib.decompress(idat), width * channels, [], bytearray(width * channels)
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for x in range(stride):
            left = line[x - channels] if x >= channels else 0
            up, corner = previous[x], previous[x - channels] if x >= channels else 0
            if kind == 1: line[x] = (line[x] + left) & 255
            elif kind == 2: line[x] = (line[x] + up) & 255
            elif kind == 3: line[x] = (line[x] + (left + up) // 2) & 255
            elif kind == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                line[x] = (line[x] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 255
        rows.append(bytes(line))
        previous = line
    return width, height, channels, rows


def _manifest_icons() -> dict:
    contract = "ui.assets.manifest-icons"
    manifest = json.loads((PUBLIC / "manifest.webmanifest").read_text(encoding="utf-8"))
    listed = list(manifest["icons"]) + [icon for shortcut in manifest.get("shortcuts", []) for icon in shortcut.get("icons", [])]
    checked = {}
    for icon in listed:
        path = PUBLIC / icon["src"].lstrip("/")
        require(path.is_file(), contract, f"the manifest lists {icon['src']}, which does not exist")
        width, height, channels, rows = read_png(path)
        require(f"{width}x{height}" == icon["sizes"], contract, f"{icon['src']} is {width}x{height}, the manifest says {icon['sizes']}")
        if icon.get("purpose") == "maskable":
            # Maskable: opaque, and nothing but the background outside the central circle of 80% (radius 0.4 x width).
            corner = rows[0][:3]
            require(channels == 3 or all(row[x] == 255 for row in rows for x in range(3, len(row), 4)), contract, f"{icon['src']} must be opaque")
            outside = sum(1 for y, row in enumerate(rows) for x in range(width)
                          if ((x + 0.5 - width / 2) ** 2 + (y + 0.5 - height / 2) ** 2) ** 0.5 > 0.4 * width
                          and sum(abs(a - b) for a, b in zip(row[x * channels:x * channels + 3], corner)) > 24)
            require(outside == 0, contract, f"{icon['src']} draws {outside} pixels outside the maskable safe zone")
        checked[icon["src"]] = icon["sizes"]
    sizes = {icon["sizes"] for icon in manifest["icons"]}
    purposes = {(icon["sizes"], icon.get("purpose", "any")) for icon in manifest["icons"]}
    require({"192x192", "512x512"} <= sizes and {("192x192", "maskable"), ("512x512", "maskable")} <= purposes, contract,
            f"the manifest needs 192 and 512 icons, each also maskable: {sorted(purposes)}")
    page = (REPO / "web" / "index.html").read_text(encoding="utf-8")
    touch = re.search(r'<link href="([^"]+)" rel="apple-touch-icon" sizes="(\d+)x(\d+)"', page)
    require(touch is not None, contract, "index.html must name an apple-touch-icon with its size")
    width, height, channels, rows = read_png(PUBLIC / touch.group(1).lstrip("/"))
    require((width, height) == (int(touch.group(2)), int(touch.group(3))) and (channels == 3 or all(row[x] == 255 for row in rows for x in range(3, len(row), 4))),
            contract, "the iOS icon must match its stated size and be opaque (iOS fills transparency with black)")
    favicon = re.search(r'<link href="([^"]+)" rel="icon" type="image/svg\+xml"', page)
    mark = (PUBLIC / favicon.group(1).lstrip("/")).read_text(encoding="utf-8")
    sun = (NEXT / "neyviaSunMarkData.js").read_text(encoding="utf-8")
    paths = re.findall(r'"d":"([^"]+)"', sun)
    require(paths and all(d in mark for d in paths), contract, "the favicon must be the current Neyvia sun mark (scripts/brand/neyvia_sun_mark.py)")
    # Push display (and its badge) lives in notification-worker.js, which both workers import.
    worker = (PUBLIC / "service-worker.js").read_text(encoding="utf-8") + (PUBLIC / "notification-worker.js").read_text(encoding="utf-8")
    badge = re.search(r'badge: "([^"]+)"', worker).group(1)
    width, height, channels, rows = read_png(PUBLIC / badge.lstrip("/"))
    colours = {row[x * 4:x * 4 + 3] for row in rows for x in range(width) if row[x * 4 + 3] > 0}
    alpha = [row[x * 4 + 3] for row in rows for x in range(width)]
    require(channels == 4 and colours == {b"\xff\xff\xff"} and 0.2 < sum(a > 128 for a in alpha) / len(alpha) < 0.8, contract,
            f"the notification badge must be a white silhouette on transparency (Android draws its alpha only): {badge}")
    for name in re.findall(r'"(/icons/[^"]+)"', worker) + re.findall(r"'(/icons/[^']+)'", (PUBLIC / "phone-entry-worker.js").read_text(encoding="utf-8")):
        require((PUBLIC / name.lstrip("/")).is_file(), contract, f"a worker names {name}, which does not exist")
    return {"manifest": checked, "appleTouch": touch.group(1), "badge": badge}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    cases = []
    for contract, procedure in (("ui.assets.meter-parts", _meter_parts), ("ui.assets.meter-palette", _meter_palette),
                                ("ui.assets.theme-colours", _theme_colours), ("ui.assets.manifest-icons", _manifest_icons)):
        if wants(contract):
            cases.append({"id": contract, "contracts": [contract], "ok": True, "observed": procedure()})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "source, model and file checks on this checkout; the rendered screenshots are in proof/n6-cloud/assets"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))

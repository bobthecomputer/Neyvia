"""Measure off-token CSS values; no browser, service, tests or dependency needed.

Default: Home, sidebar, composer/chat chrome and Settings. --all measures every
next-shell stylesheet. --files selects a lane. Token definitions are the source
of truth, not consumers. Media/container query breakpoints are reported apart:
CSS custom properties cannot be used in those conditions. Percentages, viewport
units, unitless geometry/opacity and zero are not design-scale literals.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "web/src/neyvia/next"
SCREENS = (
    "nxHome.css", "nxHomeOverview.css", "nxSidebar.css", "nxShell.css",
    "nxSettings.css", "nxSettingsInline.css", "nxActivity.css",
    "nxPhoneNavigation.css", "nxOs.css",
)
SOURCES = {"nxTokens.css", "nxThemes.css", "nxMotion.css"}
DECLARATION = re.compile(r"(?<=[{;])\s*([\w-]+)\s*:\s*([^;{}]+)")
LITERAL = re.compile(
    r"#[\da-fA-F]{3,8}\b|\b(?:rgba?|hsla?|oklch|oklab)\([^)]*\)"
    r"|(?<![\w-])-?(?:\d*\.)?\d+(?:px|rem|em|ms|s)\b"
    r"|\bcubic-bezier\([^)]*\)|\b(?:ease-in-out|ease-in|ease-out|ease|linear)\b"
)
COMMENTS = re.compile(r"/\*.*?\*/", re.S)
VARIABLE = re.compile(r"var\(--[\w-]+\)")
COLOR_WORDS = re.compile(r"\b(?:white|black|red|green|blue|gray|grey|orange|yellow|purple)\b")


def measure(path: Path, text: str | None = None) -> dict:
    text = path.read_text(encoding="utf-8-sig") if text is None else text
    # Keep offsets/line numbers even when a comment spans several lines.
    code = COMMENTS.sub(lambda m: "".join("\n" if c == "\n" else " " for c in m[0]), text)
    findings = []
    for match in DECLARATION.finditer(code):
        prop, value = match.groups()
        if prop.startswith("--") and path.name in SOURCES:
            continue
        value = re.sub(r"url\([^)]*\)", "", value)
        value = VARIABLE.sub("", value)
        matches = list(LITERAL.finditer(value))
        if "color" in prop or prop in {"background", "border", "box-shadow", "fill", "stroke"}:
            matches += list(COLOR_WORDS.finditer(value))
        for literal in matches:
            # Zero has no scale. Do not require a fake --zero token.
            if re.fullmatch(r"-?0(?:px|rem|em|ms|s)", literal[0]):
                continue
            # Easing words are only motion literals in motion declarations.
            if literal[0] in {"ease", "linear", "ease-in", "ease-out", "ease-in-out"} and not prop.startswith(("animation", "transition")):
                continue
            findings.append({"line": code.count("\n", 0, match.start(1)) + 1,
                             "property": prop, "literal": literal[0], "value": match[2].strip()})
    breakpoints = [{"line": code.count("\n", 0, m.start()) + 1, "condition": m[0].strip()}
                   for m in re.finditer(r"@(?:media|container)[^{]+", code) if re.search(r"\d+(?:px|em|rem)", m[0])]
    return {"file": path.relative_to(ROOT).as_posix(), "count": len(findings),
            "byProperty": dict(Counter(row["property"] for row in findings)),
            "findings": findings, "queryGeometry": breakpoints}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="Measure all shell stylesheets, not just the owned screens")
    parser.add_argument("--files", nargs="+", help="Stylesheet names in next/, or repository-relative paths")
    parser.add_argument("--output", type=Path, help="Save full JSON receipt")
    parser.add_argument("--details", action="store_true", help="Print every line, property and literal")
    parser.add_argument("--ref", help="Read a Git revision instead of the working files, for a reproducible baseline")
    parser.add_argument("--max", type=int, help="Optional off-token budget; exit nonzero when exceeded (for example --max 0)")
    args = parser.parse_args()
    paths = sorted(CSS.glob("*.css")) if args.all else [CSS / name for name in SCREENS]
    if args.files:
        paths = [(ROOT / name if "/" in name else CSS / name) for name in args.files]
    rows = []
    for path in paths:
        if path.name in SOURCES:
            continue
        source = None
        if args.ref:
            if args.ref.startswith('-'):
                parser.error("--ref must be a Git revision, not an option")
            source = subprocess.run(["git", "show", f'{args.ref}:{path.relative_to(ROOT).as_posix()}'],
                                    cwd=ROOT, check=True, capture_output=True, encoding="utf-8").stdout
        rows.append(measure(path, source))
    receipt = {"schema": "neyvia.design-language-measure/v1", "at": datetime.now(timezone.utc).isoformat(),
               "scope": "all" if args.all else "selected" if args.files else "primary screens",
               "revision": args.ref or "working tree",
               "total": sum(row["count"] for row in rows), "files": rows,
               "exclusions": ["Token-source declarations", "Media/container conditions (reported as queryGeometry)",
                              "Percentages, viewport units, unitless values and zero"]}
    for row in rows:
        print(f'{row["count"]:5}  {row["file"]}')
        if args.details:
            for item in row["findings"]:
                print(f'       :{item["line"]} {item["property"]}: {item["literal"]}')
    print(f'Total: {receipt["total"]} off-token values ({receipt["scope"]})')
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    if args.max is not None and receipt["total"] > args.max:
        print(f'Over budget: {receipt["total"]} > {args.max}', file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()

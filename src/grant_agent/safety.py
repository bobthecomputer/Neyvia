from __future__ import annotations

import re

HIGH_RISK_PATTERNS = [
    "rm -rf",
    "del /f /s /q",
    "format ",
    "mkfs",
    "shutdown",
    "reboot",
    "git reset --hard",
]

MEDIUM_RISK_PATTERNS = [
    "git clean -fd",
    "drop database",
    "truncate table",
]


# "format" that means the layout of code or text: "ruff format .", "npm run format -- src", "git log --format %h". Only these
# exact spellings are taken out before the patterns are looked for; every other "format " still counts as formatting a disk.
_CODE_FORMAT = re.compile(
    r"(?:(?<![^\s/\\])(?:(?:ruff|dotnet|biome|buf|mix|swift|pnpm|yarn|(?:npm|pnpm|yarn|bun)[ \t]+run)[ \t]+"
    r"|(?:clang|swift)-)|(?<=\s)--)format(?=\s)"
    r"(?![^\n]*(?:(?<![a-z0-9])[a-z]:|\\\\[?.]))"  # not with a drive behind it: "if exist ruff format c:" formats the disk
)


def risk_level_for_command(command: str) -> str:
    lowered = _CODE_FORMAT.sub("", command.lower())
    for pattern in HIGH_RISK_PATTERNS:
        if pattern in lowered:
            return "high"
    for pattern in MEDIUM_RISK_PATTERNS:
        if pattern in lowered:
            return "medium"
    return "low"

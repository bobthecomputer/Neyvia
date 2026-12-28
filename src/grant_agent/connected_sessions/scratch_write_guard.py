"""PreToolUse hook for a scratch Neyvia: its agents keep out of the person's own profile folders.

A scratch Neyvia (a disposable copy used for captures and journeys, ``NEYVIA_SCRATCH_ROOT`` set) runs its chats as
the person, so their shell and file tools can reach the real Documents. On 11 Dec a scratch agent ran
``mkdir -p ~/Documents/Neyvia`` and saved "Sunday shopping list.xlsx" there. This hook refuses an Edit or Write into
those folders and a shell command that names them, and tells the agent where the scratch's own files go.

Standard library only: Claude Code runs it as ``python -I scratch_write_guard.py <scratch root> <profile>``; it reads
the hook event on stdin. Exit 2 with the reason on stderr refuses the call; exit 0 lets it run.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import PureWindowsPath

FOLDERS = ("Documents", "Desktop", "Downloads", "Pictures", "Music", "Videos", "OneDrive", "Neyvia Notes")
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "PowerShell"}
_NAMES = "|".join(re.escape(name) for name in FOLDERS)


def _home_pattern(profile: str) -> re.Pattern[str]:
    roots = [r"~", r"\$HOME", r"\$\{HOME\}", r"%USERPROFILE%", r"\$env:USERPROFILE", r"\$\{env:USERPROFILE\}"]
    if profile:
        # The profile written any way a shell writes it: C:\Users\x, C:/Users/x, /c/Users/x.
        parts = [re.escape(p) for p in re.split(r"[\\/]+", profile.strip("\\/")) if p]
        if parts and re.fullmatch(r"[A-Za-z]:", parts[0].replace("\\", "")):
            drive = parts[0].replace("\\", "")[0]
            rest = r"[\\/]+".join(parts[1:])
            roots.append(r"(?:" + drive + r":|/" + drive + r")[\\/]+" + rest)
    return re.compile(r"(?:" + "|".join(roots) + r")[\\/]+[\"']?(?:" + _NAMES + r")\b"
                      r"|home\(\)\s*/\s*[\"'](?:" + _NAMES + r")\b"
                      r"|GetFolderPath\([^)]*(?:MyDocuments|Personal|Desktop|DesktopDirectory|MyPictures|MyMusic|MyVideos)",
                      re.IGNORECASE)


def refusal(event: dict, root: str, profile: str) -> str | None:
    """Why this tool call is refused in a scratch, or None."""
    tool = str(event.get("tool_name") or "")
    data = event.get("tool_input") or {}
    where = (root.rstrip("\\/") + "\\files") if root else "this chat's own folder"
    reason = ("This is a scratch Neyvia: it never writes into the person's own folders (Documents, Desktop, Downloads, "
              "Neyvia Notes and the like). Save files under " + where + " instead.")
    if tool in EDIT_TOOLS:
        target = str(data.get("file_path") or data.get("notebook_path") or "")
        if not target or not profile:
            return None
        path, home = PureWindowsPath(target.replace("/", "\\")), PureWindowsPath(profile)
        try:
            first = path.relative_to(home).parts[:1]
        except ValueError:
            return None
        return reason if first and first[0].casefold() in {name.casefold() for name in FOLDERS} else None
    if tool in SHELL_TOOLS:
        return reason if _home_pattern(profile).search(str(data.get("command") or "")) else None
    return None


def main(argv: list[str]) -> int:
    root = argv[1] if len(argv) > 1 else ""
    profile = argv[2] if len(argv) > 2 else ""
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")  # not the Windows code page
    except ValueError:
        return 0
    reason = refusal(event if isinstance(event, dict) else {}, root, profile)
    if reason:
        sys.stderr.write(reason)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

"""Stop a release that was started in the wrong repository. The two release workflows run this first; nothing to install.

    python scripts/check_release_repository.py

Installed apps look for updates in one repository, the one named in src-tauri/tauri.conf.json, and what is released there
is seen by everybody. The makers work in another, private one that holds the same workflows. So a release goes on only in
the named repository, and only from a copy that scripts/public_export.py made. GitHub says where it runs in
GITHUB_REPOSITORY.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def problem(root: Path, repository: str) -> str:
    """Why no release may be made here, or ""."""
    config = json.loads((root / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    home = re.match(r"https://github\.com/([^/]+/[^/]+)/releases/", config["plugins"]["updater"]["endpoints"][0])[1]
    if repository.casefold() != home.casefold():
        return (f"This is {repository or 'not a run on GitHub'}, and Neyvia is released only in {home}: installed apps and the download "
                "link look there. Nothing was built. Put a public copy (scripts/public_export.py) into that repository and "
                "start the release there. Never push this repository's own commits or tags to it.")
    if not (root / "PUBLIC_COPY.json").is_file():
        return ("These files were not made by scripts/public_export.py (PUBLIC_COPY.json is missing), so private files and names may "
                f"be among them. Nothing was built. If they were pushed to {home} by mistake, make it private on GitHub now "
                "(Settings, General, Change visibility) and look at what it holds before anything else.")
    return ""


if __name__ == "__main__":
    said = problem(ROOT, os.environ.get("GITHUB_REPOSITORY", ""))
    if said:
        print(f"::error::{said}")
        raise SystemExit(1)
    print("This is the repository Neyvia is released from, and a public copy.")

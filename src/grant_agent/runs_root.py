"""Where big scratch work goes (contract-gate runs, build caches, proof receipts): the "runs folder".

It used to be hard-coded to D:/NeyviaRuns. When that USB drive failed (22 Nov 2026) the self-check refused to run at
all and /api/health said selfCheck "error". Now:

1. NEYVIA_RUNS_ROOT, when set;
2. D:/NeyviaRuns, on a PC that already keeps it there. A D: drive alone is not enough: it can be a USB stick or a
   recovery partition;
3. C:/NeyviaRuns otherwise on Windows, ~/NeyviaRuns elsewhere.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def runs_root() -> Path:
    chosen = os.environ.get("NEYVIA_RUNS_ROOT")
    if chosen:
        return Path(chosen).expanduser().resolve()
    if os.name == "nt":
        return Path("D:/NeyviaRuns") if Path("D:/NeyviaRuns").is_dir() else Path("C:/NeyviaRuns")
    return Path.home() / "NeyviaRuns"


def p22() -> Path:
    """The contract gate's own scratch (gates, caches, worker state, resource logs)."""
    return runs_root() / "P22"


def kept_for_child() -> dict[str, str]:
    """The settings a child process needs when it gets a home folder of its own. On a Mac the runs folder lies in the
    home, so a check that was given a throwaway home looked for its work there and refused its own files. The test
    browser's program files lie there too, and a check said it was not installed."""
    if os.name == "nt":
        return {}
    kept = {"NEYVIA_RUNS_ROOT": str(runs_root())}
    browsers = Path.home() / ("Library/Caches" if sys.platform == "darwin" else ".cache") / "ms-playwright"
    if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH") and browsers.is_dir():
        kept["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers)
    return kept

"""Run grant_agent.opencode_page_check from any folder (named in the design coach brief): python scripts/page_check.py <page or URL>."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from grant_agent.opencode_page_check import main

raise SystemExit(main())

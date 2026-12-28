"""Run grant_agent.ui_census from any folder (named in the design coach brief): python scripts/ui_census.py <page or URL>."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from grant_agent.ui_census import main

raise SystemExit(main())

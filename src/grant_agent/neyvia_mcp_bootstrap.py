"""Pin stdio imports to this checkout, even with a shared/linked Python environment."""
from pathlib import Path
import os
import sys

# As in scripts/run_web_backend.py: one maths thread, or every open chat sets aside 1 GB the first time a tool loads numpy.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from grant_agent.neyvia_mcp_stdio import main
from grant_agent.tool_discovery import own_programs_first

if __name__ == "__main__":
    own_programs_first()
    raise SystemExit(main())

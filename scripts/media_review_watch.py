"""Media review watcher CLI: see grant_agent.media_review (contracts in manuals/cl/media-review.cl)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grant_agent.media_review import main  # noqa: E402

if __name__ == "__main__":
    main()

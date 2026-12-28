"""Generate every harness instruction, skill and exhaustive route ledger."""
from pathlib import Path
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from grant_agent.harness_mods import build
if __name__ == '__main__':
    result=build('--check' in sys.argv)
    print(json.dumps(result,indent=2));raise SystemExit(0 if result['ok'] else 1)

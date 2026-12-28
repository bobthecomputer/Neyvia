"""Run grant_agent.laya_glance_proof.run() and keep its answer in scripts/evidence/LAYAG-proof.json.

Exit code 1 when the proof did not pass; the evidence is written only when the pictures were read."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from grant_agent.laya_glance_proof import run  # noqa: E402


def main():
    report = run()
    if report['available']:
        (ROOT / 'scripts/evidence/LAYAG-proof.json').write_text(json.dumps(report, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({k: ({n: (c['passed'], c['of']) for n, c in v.items()} if k == 'cases' else v) for k, v in report.items()}, indent=1))
    return 0 if report['passed'] is True else 1


if __name__ == '__main__':
    raise SystemExit(main())

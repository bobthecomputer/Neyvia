"""VISION2: rebuild the shipped UI calibration (config/laya_glance_calibration.json) for the current transcriber.

The predicate fix (and the second-pass default, if on) changes ``transcriber_version()``, which orphans the
shipped per-predicate counts (load_calibration then returns None and nothing is admitted). The counts are
rebuilt from the 495 labelled episodes as judged by scripts/vision2_ocr_decision.py under the setting that
is now the default, exactly as scripts/vision_promote.py defines them (image-level tp/fp/tn/fn per type over
fit + check + final).

Usage: python scripts/vision2_calibration.py [--decision scripts/evidence/VISION2-ocr-decision.json]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--decision', default=str(ROOT / 'scripts/evidence/VISION2-ocr-decision.json'))
    ap.add_argument('--refresh', action='store_true', help='Remeasure existing labelled captures with current OCR; never reuse stale outcomes')
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--receipt', type=Path)
    a = ap.parse_args()
    from grant_agent import laya_glance_image
    from grant_agent.laya_glance import TYPES, transcriber_version, SHIPPED_CALIBRATION
    from laya_glance_eval import metrics
    key = 'on' if laya_glance_image.SECOND_PASS_ENABLED else 'off'
    if a.refresh:
        from vision_lens_eval import labelled_rows, judge_all
        from grant_agent.scene_core.lenses import load
        old = labelled_rows()
        if not old or any(not Path(r['image']).is_file() for r in old):
            raise ValueError('Labelled calibration captures missing; no promotion')
        lenses = [e for e in load()['lenses'] if e['status'] == 'active']
        judged = judge_all(old, lenses, workers=a.workers)
        old = [{**r, key: j['fired']} for r, j in zip(old, judged)]
        if a.receipt:
            a.receipt.write_text(json.dumps({'transcriber': transcriber_version(), 'rows': old,
                                            'scope': 'existing labels remeasured; no labels, thresholds or lenses changed'}, indent=1), encoding='utf-8')
    else:
        d = json.loads(Path(a.decision).read_text(encoding='utf-8'))
        if d.get('transcriber') != transcriber_version():
            raise ValueError('Decision receipt is not bound to current transcriber; use --refresh')
        old = [r for r in d['rows'] if r['split'] in ('fit', 'check', 'final')]
    m = metrics([{**r, 'fired': r[key]} for r in old], TYPES)
    counts = {t: {k: m[t][k] for k in ('tp', 'fp', 'tn', 'fn')} for t in TYPES}
    prev = json.loads(SHIPPED_CALIBRATION.read_text(encoding='utf-8'))
    shipped = {'schema': 'neyvia.laya-glance-calibration.v1', 'transcriber': transcriber_version(), 'level': 0.95, 'counts': counts,
               'sources': len(old), 'lenses': prev.get('lenses', []), 'previousTranscriber': prev.get('transcriber'),
               'secondPass': laya_glance_image.SECOND_PASS_ENABLED,
               'meaning': 'Per-predicate image-level outcomes of the pixel glance on labelled captures (episodes); '
                          'precision/NPV bounds are k/(n+1). Rebuilt by scripts/vision2_calibration.py; '
                          'fresh captures' if a.refresh else 'hash-bound decision receipt'}
    SHIPPED_CALIBRATION.write_text(json.dumps(shipped, indent=1) + '\n', encoding='utf-8')
    print(json.dumps({'transcriber': shipped['transcriber'], 'previous': shipped['previousTranscriber'], 'secondPass': key,
                      'internal-id': counts['internal-id'], 'encoded-path': counts['encoded-path']}, indent=1))


if __name__ == '__main__':
    main()

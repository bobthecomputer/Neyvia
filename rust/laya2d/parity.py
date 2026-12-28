"""Parity of the Rust laya2d check against game_art.py --check: same findings, same facts, and the time each takes.

    python rust/laya2d/parity.py [--keep] [--exe LAYA2D] [--record FILE.json] [extra.png ...]

Exits 1 when anything differs. The binary is the one gameart.check would run (rust_tools.binary) unless --exe names
another; --record saves the outcome and the times.

Builds a few images with PIL (fake-pixel upscale on magenta with strays, anti-aliased cut-out with a green halo, a
native sprite with strays/bumps/pinholes, sprite sheets), adds config/proofs/fixtures/image-gameart/*.png and any PNG
given, then for each image and kind runs Python check() in-process and the Rust binary. Prints findings per side, every
fact that differs, and timings (plus one cold start of the Python CLI, which is what gameart.check pays without the
binary). Also compares the key-aware halo/spill facts (--key) and palette_of against the Python functions. Scratch
images are deleted unless --keep.
"""
from __future__ import annotations

import json
import math
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SRC = REPO / 'src'
EXE = None  # set by main()
sys.path.insert(0, str(SRC))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter  # noqa: E402


def make_images(folder: Path) -> list[tuple[str, Path, str, list[str]]]:
    rng = random.Random(8122026)
    out = []
    # 1. fake pixels: a 40x40 outlined sprite, x8 nearest, on magenta, with a few stray pixels
    small = Image.new('RGBA', (40, 40), (255, 0, 255, 255))
    d = ImageDraw.Draw(small)
    d.ellipse((6, 8, 33, 37), fill=(20, 20, 30, 255))
    d.ellipse((8, 10, 31, 35), fill=(60, 140, 220, 255))
    d.rectangle((14, 2, 25, 10), fill=(20, 20, 30, 255))
    d.rectangle((16, 4, 23, 9), fill=(230, 200, 60, 255))
    d.point([(15, 20), (24, 22)], fill=(250, 250, 250, 255))
    big = small.resize((320, 320), Image.NEAREST)
    px = big.load()
    for _ in range(12):
        px[rng.randrange(320), rng.randrange(320)] = (rng.randrange(256), rng.randrange(256), rng.randrange(256), 255)
    p = folder / 'fake-pixel-magenta.png'
    big.save(p)
    out.append(('fake-pixel-magenta', p, 'pixel', []))
    # 1b. the size the image route draws: a 64x64 sprite at x16 (1024 px), slightly blurred like a model's output
    sprite = small.resize((64, 64), Image.NEAREST)
    gen = sprite.resize((1024, 1024), Image.NEAREST).filter(ImageFilter.GaussianBlur(0.8))
    p = folder / 'generated-1024.png'
    gen.save(p)
    out.append(('generated-1024', p, 'pixel', []))
    # 2. anti-aliased cut-out on green, then the same art keyed badly (green halo in the soft edge)
    S = 4
    hi = Image.new('RGBA', (220 * S, 180 * S), (0, 200, 0, 255))
    d = ImageDraw.Draw(hi)
    d.ellipse((40 * S, 30 * S, 180 * S, 160 * S), fill=(200, 40, 50, 255))
    d.polygon([(100 * S, 5 * S), (130 * S, 5 * S), (120 * S, 40 * S)], fill=(240, 200, 80, 255))
    on_green = hi.resize((220, 180), Image.BOX)
    p = folder / 'aa-on-green.png'
    on_green.save(p)
    out.append(('aa-on-green', p, 'cutout', []))
    arr = np.asarray(on_green).astype(np.float32)
    g = np.array([0, 200, 0], np.float32)
    dist = np.sqrt(((arr[..., :3] - g) ** 2).sum(-1))
    alpha = np.clip(dist / 120, 0, 1)
    halo = arr.copy()
    halo[..., 3] = (alpha * 255).round()
    # colour left unmixed: soft edge pixels keep the green they were blended with
    halo[alpha == 0, :3] = 0
    keyed = Image.fromarray(halo.astype(np.uint8), 'RGBA').copy()
    kp = keyed.load()
    for _ in range(6):  # a few specks and a pinhole
        x, y = rng.randrange(5, 30), rng.randrange(5, 30)
        kp[x, y] = (200, 40, 50, 255)
    kp[110, 95] = (0, 0, 0, 0)
    p = folder / 'cutout-green-halo.png'
    keyed.save(p)
    out.append(('cutout-green-halo', p, 'cutout', ['--key', '0,200,0']))
    # 3. native pixel sprite (64x64, transparent) with strays, bumps, a pinhole, a loose margin, soft alpha
    n = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(n)
    d.rectangle((10, 12, 41, 49), fill=(30, 25, 40, 255))
    d.rectangle((11, 13, 40, 48), fill=(120, 170, 90, 255))
    d.rectangle((20, 20, 30, 30), fill=(90, 130, 70, 255))
    npx = n.load()
    for (x, y) in [(15, 16), (33, 40), (25, 44), (37, 15)]:
        npx[x, y] = (128, 176, 96, 255)  # near-colour strays
    npx[42, 30] = (30, 25, 40, 255)  # a stub
    npx[10, 22] = (0, 0, 0, 0)  # a bite
    npx[26, 36] = (0, 0, 0, 0)  # a pinhole
    npx[5, 5] = (120, 170, 90, 255)  # a speck
    npx[41, 49] = (30, 25, 40, 140)  # soft alpha
    p = folder / 'native-sprite.png'
    n.save(p)
    out.append(('native-sprite', p, 'pixel', []))
    # 4. painted icon (the proofs_image_studio_tools.py LAYA 2D case: 420x400 painted blob, seeded noise)
    rng2 = random.Random(20261022)
    art = Image.new('RGBA', (420, 400), (0, 0, 0, 0))
    d = ImageDraw.Draw(art)
    d.ellipse((60, 90, 360, 380), fill=(170, 40, 50, 255))
    d.polygon([(170, 20), (250, 20), (240, 110), (180, 110)], fill=(120, 90, 60, 255))
    a = np.asarray(art).astype(np.int32)
    noise = np.array([[rng2.randint(-18, 18) for _ in range(420)] for _ in range(400)])
    xs = np.arange(420)[None, :]
    shade = (40 * (xs - 210) / 210).astype(int) + noise
    on = a[..., 3] > 0
    a[..., 0] = np.where(on, np.clip(a[..., 0] - shade, 0, 255), a[..., 0])
    a[..., 1] = np.where(on, np.clip(a[..., 1] - shade // 2, 0, 255), a[..., 1])
    a[..., 2] = np.where(on, np.clip(a[..., 2] + np.array([[rng2.randint(-10, 10) for _ in range(420)] for _ in range(400)]), 0, 255), a[..., 2])
    p = folder / 'painted-icon.png'
    Image.fromarray(a.astype(np.uint8), 'RGBA').save(p)
    out.append(('painted-icon', p, 'pixel', []))
    out.append(('painted-icon', p, 'cutout', []))
    out.append(('painted-icon +size24 colours8', p, 'pixel', ['--size', '24', '--colours', '8']))
    out.append(('painted-icon +size128 pow2 pad6', p, 'cutout', ['--size', '128', '--pow2', '--pad', '6']))
    # 5. sprite sheets: four figures on magenta (one drifting low), and a transparent 2x3 exact-grid sheet, one flipped
    sheet = Image.new('RGBA', (4 * 96, 128), (255, 0, 255, 255))
    d = ImageDraw.Draw(sheet)
    for i in range(4):
        x0, drop = i * 96 + 24 + (i % 2) * 3, (6 if i == 2 else 0)
        d.ellipse((x0, 20 + drop, x0 + 44, 64 + drop), fill=(240, 200, 160, 255))
        d.rectangle((x0 + 8, 62 + drop, x0 + 36, 110 + drop), fill=(40, 90, 200, 255))
        d.rectangle((x0 + 36, 70 + drop, x0 + 52 + i * 3, 78 + drop), fill=(40, 90, 200, 255))
    p = folder / 'sheet-magenta.png'
    sheet.save(p)
    out.append(('sheet-magenta', p, 'sprites', ['--rows', '1', '--columns', '4']))
    out.append(('sheet-magenta +pixel centre size48', p, 'sprites', ['--rows', '1', '--columns', '4', '--style', 'pixel', '--anchor', 'centre', '--size', '48']))
    grid = Image.new('RGBA', (3 * 64, 2 * 80), (0, 0, 0, 0))
    d = ImageDraw.Draw(grid)
    for k in range(6):
        r, c = divmod(k, 3)
        x0, y0 = c * 64 + 12, r * 80 + 8
        flip = k == 4
        d.ellipse((x0 + 8, y0, x0 + 32, y0 + 24), fill=(250, 210, 170, 255))
        d.rectangle((x0 + 10, y0 + 24, x0 + 30, y0 + 64), fill=(180, 50, 60, 255))
        nose = (x0 - 0, y0 + 30, x0 + 10, y0 + 40) if flip else (x0 + 30, y0 + 30, x0 + 40 + k, y0 + 40)
        d.rectangle(nose, fill=(180, 50, 60, 255))
    p = folder / 'sheet-grid-flip.png'
    grid.save(p)
    out.append(('sheet-grid-flip', p, 'sprites', ['--rows', '2', '--columns', '3']))
    return out


def py_cold(kind, image):
    """Seconds one gameart.check takes without the binary: a new Python that imports numpy and scipy first."""
    t = time.perf_counter()
    subprocess.run([sys.executable, '-m', 'grant_agent.scene_core.game_art', kind, '--image', str(image), '--out', '.', '--check'],
                   cwd=SRC, capture_output=True, check=True)
    return time.perf_counter() - t


def python(kind, image, extra):
    from grant_agent.scene_core import game_art
    opts = {}
    it = iter(extra)
    for a in it:
        if a in ('--rows', '--columns', '--size', '--colours', '--pad'):
            opts[a[2:]] = int(next(it))
        elif a in ('--style', '--anchor'):
            opts[a[2:]] = next(it)
        elif a == '--pow2':
            opts['pow2'] = True
        elif a == '--key':
            next(it)
    t = time.perf_counter()
    answer = game_art.check(kind, image, opts=opts)
    ms = (time.perf_counter() - t) * 1000
    return json.loads(json.dumps(answer, default=str)), ms


def rust(kind, image, extra, key=False):
    args = list(extra) if key else [a for a in extra if a != '--key' and ',' not in a]
    t = time.perf_counter()
    done = subprocess.run([str(EXE), 'check', kind, '--image', str(image), '--manual', str(REPO / 'manuals/cl/laya-2d.cl'), '--compact', *args], capture_output=True, text=True)
    ms = (time.perf_counter() - t) * 1000
    if done.returncode:
        raise SystemExit(f'rust check failed on {image}: exit {done.returncode} {done.stderr}')
    return json.loads(done.stdout), ms


def close(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool) or a is None or b is None or isinstance(a, str):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-3, abs_tol=2e-4) and (type(a) is type(b))
    return a == b


def main():
    global EXE
    import argparse
    from grant_agent.rust_tools import binary
    ap = argparse.ArgumentParser(description='Compare the Rust laya2d check with the Python one.')
    ap.add_argument('--keep', action='store_true')
    ap.add_argument('--exe', type=Path)
    ap.add_argument('--record', type=Path)
    ap.add_argument('images', nargs='*', type=Path)
    a = ap.parse_args()
    keep, extra_imgs, record = a.keep, a.images, a.record
    EXE = a.exe or binary('laya2d')
    if EXE is None or not EXE.is_file():
        raise SystemExit(f'laya2d is not built: cd {HERE} && cargo build --release')
    folder = Path(tempfile.mkdtemp(prefix='laya2d-parity-'))
    try:
        cases = make_images(folder)
        fixtures = REPO / 'config/proofs/fixtures/image-gameart'
        for f in sorted(fixtures.glob('*.png')) if fixtures.is_dir() else []:
            cases += [(f.stem, f, 'pixel', []), (f.stem, f, 'cutout', [])]
        for f in extra_imgs:
            cases += [(f.stem, f, 'pixel', []), (f.stem, f, 'cutout', [])]
        rows, all_same = [], True
        for name, image, kind, extra in cases:
            py, py_ms = python(kind, image, extra)
            rs, rs_ms = rust(kind, image, extra)
            pf = sorted(f"{f['predicate']}@{f['node']}" for f in py['findings'])
            rf = sorted(f"{f['predicate']}@{f['node']}" for f in rs['findings'])
            pn = {n['id']: n['measurements'] for n in py['nodes']}
            rn = {n['id']: n['measurements'] for n in rs['nodes']}
            diffs = []
            for nid in sorted(set(pn) | set(rn)):
                a, b = pn.get(nid, {}), rn.get(nid, {})
                for k in list(a) + [k for k in b if k not in a]:
                    if not close(a.get(k), b.get(k)):
                        diffs.append(f'{nid}.{k}: py={a.get(k)!r} rs={b.get(k)!r}')
                if list(a) != list(b):
                    diffs.append(f'{nid}: key order/set differs')
            ev = [f"{p['predicate']}: py={p['evidence']} rs={r['evidence']}" for p, r in zip(py['findings'], rs['findings'])
                  if p['predicate'] == r['predicate'] and not close(p['evidence'], r['evidence'])]
            told = [[(f['fix'], f['severity']) for f in side['findings']] + [side['complete'], side['notJudged'], side['setup']] for side in (py, rs)]
            same = pf == rf and not diffs and told[0] == told[1]
            all_same &= same
            rows.append((name, kind, py_ms, rs_ms, rs['ms'], same))
            print(f'\n== {name} [{kind}] {"SAME" if same else "DIFFERS"}  python {py_ms:.1f} ms, '
                  f'rust {rs_ms:.1f} ms wall ({rs["ms"]:.2f} ms inside)')
            print('  python:', ', '.join(pf) or '(none)')
            print('  rust:  ', ', '.join(rf) or '(none)')
            if told[0] != told[1]:
                print('  differs:', *told, sep='\n    ')
            for line in diffs + ev:
                print('  diff', line)
            if '--key' in extra:
                key = tuple(int(v) for v in extra[extra.index('--key') + 1].split(','))
                from grant_agent.scene_core import game_art as ga
                img = ga.load(image)
                t = time.perf_counter()
                halo, band = ga.halo_mask(img, key)
                spill = int(ga.spill_mask(img, key).sum())
                kms = (time.perf_counter() - t) * 1000
                share = round(float(halo.sum()) / max(1, band), 4)
                rk, _ = rust(kind, image, extra, key=True)
                m = rk['nodes'][0]['measurements']
                same = share == m['haloShare'] and spill == m['keySpill']
                all_same &= same
                print(f'  key {key} {"SAME" if same else "DIFFERS"}: python haloShare={share} keySpill={spill} ({kms:.1f} ms) | rust haloShare={m["haloShare"]} '
                      f'keySpill={m["keySpill"]} ({rk["ms"]:.2f} ms inside); rust findings with key: '
                      + ', '.join(f['predicate'] for f in rk['findings']))
        # palette_of parity on the painted icon and the AA cut-out
        from grant_agent.scene_core import game_art as ga
        print('\n== palette_of (k=16)')
        for name, image, *_ in cases[:3] + cases[4:5]:
            img = ga.load(image)
            t = time.perf_counter()
            pal = ga.palette_of(img[ga.solid(img)][:, :3], 16).tolist()
            pms = (time.perf_counter() - t) * 1000
            done = subprocess.run([str(EXE), 'palette', '--image', str(image), '--k', '16', '--compact'], capture_output=True, text=True)
            rp = json.loads(done.stdout)
            all_same &= rp['palette'] == pal
            print(f'  {name}: {"SAME" if rp["palette"] == pal else "DIFFERS"} ({len(pal)} vs {len(rp["palette"])} colours) '
                  f'python {pms:.1f} ms, rust {rp["ms"]:.2f} ms inside')
            if rp['palette'] != pal:
                print('    python', pal, '\n    rust  ', rp['palette'])
        cold = py_cold(cases[0][2], cases[0][1])
        print(f'\nA cold Python start takes {cold:.1f} s; the binary has none.')
        print('\n| image | kind | python ms | rust wall ms | rust inside ms | same |')
        print('|---|---|---|---|---|---|')
        for name, kind, a, b, c, ok in rows:
            print(f'| {name} | {kind} | {a:.1f} | {b:.1f} | {c:.2f} | {"yes" if ok else "NO"} |')
        print('\nALL SAME' if all_same else '\nSOME DIFFER (see above)')
        if record:
            record.write_text(json.dumps({'allSame': all_same, 'platform': sys.platform, 'pythonColdStartSeconds': round(cold, 1),
                                          'cases': [{'image': n, 'kind': k, 'same': ok, 'pythonMs': round(p), 'rustMs': round(r)}
                                                    for n, k, p, r, _, ok in rows]}, indent=1) + '\n', encoding='utf-8')
        return 0 if all_same else 1
    finally:
        if keep:
            print('scratch kept at', folder)
        else:
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())

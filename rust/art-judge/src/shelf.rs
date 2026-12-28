//! Store shelf: where a Roblox game earns its clicks. Cut icon and thumbnail candidates from a frame around what the
//! eye lands on, judge each at the size players see it (a home-page tile, a phone tile), and measure how hard it pulls
//! the eye on a shelf of neighbours, then draw that shelf so a person can look at it the way a player does.
//!
//!   art-judge cut IMAGE --kind icon|thumb --out DIR [--count 8] [--safe X0,Y0,X1,Y1]
//!   art-judge shelf CANDIDATE... --kind icon|thumb [--neighbours IMG,IMG,...] [--sheet OUT.png]
//!
//! Sizes are Roblox's upload sizes (icon 512x512, thumbnail 1920x1080) and approximate display sizes (icon tile
//! 150 px on desktop, 100 px on a phone; a wide thumbnail card about 300x169, 192x108 on a phone).

use super::*;

pub struct Kind {
    pub name: &'static str,
    up: (usize, usize),
    tile: (usize, usize),
    phone: (usize, usize),
    radius: f32,
}

pub fn kind_of(s: &str) -> Result<Kind, String> {
    match s {
        "icon" => Ok(Kind { name: "icon", up: (512, 512), tile: (150, 150), phone: (100, 100), radius: 0.11 }),
        "thumb" => Ok(Kind { name: "thumb", up: (1920, 1080), tile: (300, 169), phone: (192, 108), radius: 0.05 }),
        _ => Err("kind is icon or thumb".into()),
    }
}

/// Resample a rectangle of the frame (pixels, may be fractional) to nw x nh in linear light: box filter when shrinking,
/// bilinear when enlarging.
fn resample(src: &Src, rect: (f32, f32, f32, f32), nw: usize, nh: usize) -> Src {
    let (x0, y0, cw, ch) = rect;
    let (fx, fy) = (cw / nw as f32, ch / nh as f32);
    let px = |x: usize, y: usize| {
        let p = src.rgb[y.min(src.h - 1) * src.w + x.min(src.w - 1)];
        [lin(p[0]), lin(p[1]), lin(p[2])]
    };
    let rgb: Vec<[u8; 3]> = (0..nw * nh)
        .into_par_iter()
        .map(|i| {
            let (x, y) = (i % nw, i / nw);
            let (sx, sy) = (x0 + x as f32 * fx, y0 + y as f32 * fy);
            let mut acc = [0f32; 3];
            if fx >= 1.0 && fy >= 1.0 {
                let ax = (sx.floor().max(0.0) as usize).min(src.w - 1);
                let ay = (sy.floor().max(0.0) as usize).min(src.h - 1);
                let bx = ((sx + fx).ceil() as usize).clamp(ax + 1, src.w);
                let by = ((sy + fy).ceil() as usize).clamp(ay + 1, src.h);
                let mut k = 0f32;
                for yy in ay..by {
                    for xx in ax..bx {
                        let c = px(xx, yy);
                        acc[0] += c[0];
                        acc[1] += c[1];
                        acc[2] += c[2];
                        k += 1.0;
                    }
                }
                for a in acc.iter_mut() {
                    *a /= k;
                }
            } else {
                let (cx, cy) = ((sx + fx * 0.5 - 0.5).max(0.0), (sy + fy * 0.5 - 0.5).max(0.0));
                let (ix, iy) = (cx as usize, cy as usize);
                let (tx, ty) = (cx - ix as f32, cy - iy as f32);
                let (a, b, c, d) = (px(ix, iy), px(ix + 1, iy), px(ix, iy + 1), px(ix + 1, iy + 1));
                for k in 0..3 {
                    acc[k] = (a[k] * (1.0 - tx) + b[k] * tx) * (1.0 - ty) + (c[k] * (1.0 - tx) + d[k] * tx) * ty;
                }
            }
            [srgb8(acc[0]), srgb8(acc[1]), srgb8(acc[2])]
        })
        .collect();
    Src { w: nw, h: nh, rgb, alpha: None }
}

/// The whole image fitted to an aspect by a centred crop, then resampled.
fn fit(src: &Src, nw: usize, nh: usize) -> Src {
    let want = nw as f32 / nh as f32;
    let have = src.w as f32 / src.h as f32;
    let rect = if have > want {
        let cw = src.h as f32 * want;
        ((src.w as f32 - cw) * 0.5, 0.0, cw, src.h as f32)
    } else {
        let ch = src.w as f32 / want;
        (0.0, (src.h as f32 - ch) * 0.5, src.w as f32, ch)
    };
    resample(src, rect, nw, nh)
}

fn save(src: &Src, path: &Path) -> Result<(), String> {
    let data: Vec<u8> = src.rgb.iter().flat_map(|p| p.iter().copied()).collect();
    write_png(path, src.w, src.h, &data)
}

fn parse_rect(v: &str) -> Result<(f32, f32, f32, f32), String> {
    let p: Vec<f32> = v.split(',').filter_map(|s| s.trim().parse().ok()).collect();
    if p.len() != 4 || !(p[0] < p[2] && p[1] < p[3]) || p.iter().any(|v| !(0.0..=1.0).contains(v)) {
        return Err("safe is X0,Y0,X1,Y1 in 0..1 frame units, X0<X1 and Y0<Y1".into());
    }
    Ok((p[0], p[1], p[2], p[3]))
}

/// Up to `n` saliency peaks inside the safe area, each at least `gap` (frame units) from the ones before it.
fn peaks(wk: &Work, sal: &[f32], safe: (f32, f32, f32, f32), n: usize, gap: f32) -> Vec<(f32, f32, f32)> {
    let (w, h) = (wk.w, wk.h);
    let mut order: Vec<usize> = (0..w * h)
        .filter(|&i| {
            let (x, y) = ((i % w) as f32 / w as f32, (i / w) as f32 / h as f32);
            x >= safe.0 && x <= safe.2 && y >= safe.1 && y <= safe.3
        })
        .collect();
    order.sort_by(|a, b| sal[*b].total_cmp(&sal[*a]));
    let mut out: Vec<(f32, f32, f32)> = Vec::new();
    for i in order {
        let p = ((i % w) as f32 / w as f32, (i / w) as f32 / h as f32);
        if out.iter().all(|q| (q.0 - p.0).hypot(q.1 - p.1) >= gap) {
            out.push((p.0, p.1, sal[i]));
            if out.len() == n {
                break;
            }
        }
    }
    out
}

fn iou(a: (f32, f32, f32, f32), b: (f32, f32, f32, f32)) -> f32 {
    let ix = ((a.0 + a.2).min(b.0 + b.2) - a.0.max(b.0)).max(0.0);
    let iy = ((a.1 + a.3).min(b.1 + b.3) - a.1.max(b.1)).max(0.0);
    let inter = ix * iy;
    inter / (a.2 * a.3 + b.2 * b.3 - inter).max(1e-6)
}

/// Cut candidates: around the strongest places the eye lands, at several zooms, the subject centred (icons) or on a
/// third (thumbnails), kept inside the safe area (leave the HUD out), near-duplicates dropped.
pub fn cut(path: &Path, kind: &Kind, out: &Path, count: usize, safe: (f32, f32, f32, f32)) -> Result<Value, String> {
    let t = Instant::now();
    let src = read_image(path)?;
    let wk = work_of(&src);
    let sal = saliency(&wk);
    let subjects = peaks(&wk, &sal, safe, 3, 0.18);
    if subjects.is_empty() {
        return Err("the safe area holds no pixels".into());
    }
    let (fw, fh) = (src.w as f32, src.h as f32);
    let (sx0, sy0, sx1, sy1) = (safe.0 * fw, safe.1 * fh, safe.2 * fw, safe.3 * fh);
    let aspect = kind.up.0 as f32 / kind.up.1 as f32;
    let full = (sy1 - sy0).min((sx1 - sx0) / aspect);
    let places: &[(f32, f32)] = if kind.name == "icon" { &[(0.5, 0.48)] } else { &[(0.5, 0.5), (1.0 / 3.0, 0.45), (2.0 / 3.0, 0.45)] };
    let mut props: Vec<((f32, f32, f32, f32), usize, f32, (f32, f32))> = Vec::new();
    for (si, s) in subjects.iter().enumerate() {
        let (px, py) = (s.0 * fw, s.1 * fh);
        for &z in &[0.52f32, 0.38, 0.72, 0.28, 1.0] {
            let ch = full * z;
            let cw = ch * aspect;
            for &(ax, ay) in places {
                let x0 = (px - cw * ax).clamp(sx0, (sx1 - cw).max(sx0));
                let y0 = (py - ch * ay).clamp(sy0, (sy1 - ch).max(sy0));
                let r = (x0, y0, cw, ch);
                if props.iter().all(|p| iou(p.0, r) < 0.72) {
                    props.push((r, si, z, (ax, ay)));
                }
            }
        }
    }
    // Strongest subject first; for each, the order of the zoom list (middle zooms first).
    let zrank = |z: f32| [0.52f32, 0.38, 0.72, 0.28, 1.0].iter().position(|v| (v - z).abs() < 1e-3).unwrap_or(9);
    props.sort_by(|a, b| a.1.cmp(&b.1).then(zrank(a.2).cmp(&zrank(b.2))));
    let props: Vec<_> = {
        let mut by: Vec<Vec<_>> = vec![Vec::new(); subjects.len()];
        for p in props {
            by[p.1].push(p);
        }
        // Interleave subjects so a small count still covers more than one idea.
        let mut out = Vec::new();
        let mut k = 0;
        while out.len() < count && by.iter().any(|b| k < b.len()) {
            for b in &by {
                if k < b.len() && out.len() < count {
                    out.push(b[k]);
                }
            }
            k += 1;
        }
        out
    };
    fs::create_dir_all(out).map_err(|e| format!("{}: {e}", out.display()))?;
    let stem = path.file_stem().and_then(|s| s.to_str()).unwrap_or("frame").to_string();
    let rows: Vec<Value> = props
        .par_iter()
        .enumerate()
        .map(|(i, (r, si, z, place))| {
            let file = out.join(format!("{stem}-{}-{:02}.png", kind.name, i + 1));
            let img = resample(&src, *r, kind.up.0, kind.up.1);
            save(&img, &file).map(|_| {
                json!({"file": file.display().to_string(), "subject": si + 1, "zoom": r3(*z),
                       "rect": [r3(r.0 / fw), r3(r.1 / fh), r3((r.0 + r.2) / fw), r3((r.1 + r.3) / fh)],
                       "subject_at": [r3(place.0), r3(place.1)], "upscaled": r.2 < kind.up.0 as f32})
            })
        })
        .collect::<Result<_, _>>()?;
    Ok(json!({"image": path.display().to_string(), "kind": kind.name, "size": [kind.up.0, kind.up.1], "out": out.display().to_string(),
              "subjects": subjects.iter().map(|s| json!([r3(s.0), r3(s.1)])).collect::<Vec<_>>(), "safe": [safe.0, safe.1, safe.2, safe.3],
              "files": rows.iter().map(|r| r["file"].clone()).collect::<Vec<_>>(), "candidates": rows, "next": "art-judge shelf <candidates> --kind KIND --sheet shelf.png ranks them where players see them",
              "ms": (t.elapsed().as_secs_f64() * 1000.0).round()}))
}

/// Edges of flat dark UI panels (HUD bars, timers, prompts): a run of near-constant dark pixels a third of the image
/// wide or more, with a sharp step against the row above or below along the same run. Game geometry in perspective
/// rarely holds a dead-straight dark edge that long; a panel does on both of its long sides.
fn panel_edges(src: &Src) -> usize {
    let wk = work_at(src, 256);
    let (w, h) = (wk.w, wk.h);
    let l = |x: usize, y: usize| wk.lab[y * w + x][0];
    let min_run = w / 3;
    let mut edges = 0;
    let mut last = usize::MAX;
    for y in 1..h - 1 {
        let mut x = 0;
        let mut hit = false;
        while x + 1 < w && !hit {
            if l(x, y) > 0.32 {
                x += 1;
                continue;
            }
            let start = x;
            while x + 1 < w && (l(x + 1, y) - l(x, y)).abs() < 0.012 && l(x + 1, y) <= 0.32 {
                x += 1;
            }
            if x - start >= min_run {
                let step = |yy: usize| (start..=x).map(|xx| (l(xx, yy) - l(xx, y)).abs()).sum::<f32>() / (x - start + 1) as f32;
                if step(y - 1).max(step(y + 1)) > 0.08 {
                    hit = true;
                }
            }
            x += 1;
        }
        if hit {
            if last == usize::MAX || y > last + 1 {
                edges += 1;
            }
            last = y;
        }
    }
    edges
}

/// Measures of one tile at display size.
struct TileRead {
    read: f32,
    phone_read: f32,
    subject: f32,
    rivals: usize,
    clutter: f32,
    corner: f32,
    accent: f32,
    mean: [f32; 3],
    panels: usize,
}

fn hot_bbox(wk: &Work, sal: &[f32]) -> (f32, usize) {
    let (w, h) = (wk.w, wk.h);
    let peak = sal.iter().cloned().fold(f32::MIN, f32::max);
    let floor = pct(sal, 0.5);
    let top = sal.iter().enumerate().max_by(|a, b| a.1.total_cmp(b.1)).map(|x| x.0).unwrap_or(0);
    let (tx, ty) = ((top % w) as isize, (top / w) as isize);
    let excess: Vec<f32> = sal.iter().map(|v| (v - floor).max(0.0)).collect();
    let total: f32 = excess.iter().sum::<f32>().max(1e-6);
    let mut span = 1.0f32;
    for half in 1..w.max(h) as isize {
        let (x0, x1) = ((tx - half).max(0) as usize, ((tx + half) as usize).min(w - 1));
        let (y0, y1) = ((ty - half).max(0) as usize, ((ty + half) as usize).min(h - 1));
        let mut m = 0f32;
        for y in y0..=y1 {
            m += excess[y * w + x0..=y * w + x1].iter().sum::<f32>();
        }
        if m >= 0.5 * total {
            span = ((x1 - x0 + 1) * (y1 - y0 + 1)) as f32 / (w * h) as f32;
            break;
        }
    }
    let hot: Vec<u8> = sal.iter().map(|&v| (v >= floor + 0.5 * (peak - floor)) as u8).collect();
    let (label, regs) = regions(&hot, w, h);
    let main = label[top] as usize;
    let share = span;
    let mut maxes = vec![f32::MIN; regs.len()];
    for (i, &k) in label.iter().enumerate() {
        maxes[k as usize] = maxes[k as usize].max(sal[i]);
    }
    let rivals = regs.iter().enumerate().filter(|(k, r)| *k != main && r.key == 1 && maxes[*k] >= floor + 0.8 * (peak - floor)).count();
    (share, rivals)
}

fn thumb_sd(wk: &Work) -> f32 {
    squint_lens(wk).data["thumb_contrast"].as_f64().unwrap_or(0.0) as f32
}

fn read_tile(src: &Src, kind: &Kind) -> TileRead {
    let tile = fit(src, kind.tile.0, kind.tile.1);
    let phone = fit(src, kind.phone.0, kind.phone.1);
    let wk = work_at(&tile, 4096);
    let sal = saliency(&wk);
    let (subject, rivals) = hot_bbox(&wk, &sal);
    let (w, h) = (wk.w, wk.h);
    let l = |x: usize, y: usize| wk.lab[y * w + x][0];
    let mut g = Vec::with_capacity(w * h);
    for y in 0..h - 1 {
        for x in 0..w - 1 {
            g.push((l(x + 1, y) - l(x, y)).hypot(l(x, y + 1) - l(x, y)));
        }
    }
    // Saliency that the rounded corners will clip away.
    let r = kind.radius * w.min(h) as f32;
    let total: f32 = sal.iter().sum::<f32>().max(1e-6);
    let mut cut = 0f32;
    for y in 0..h {
        for x in 0..w {
            let dx = (r - x as f32).max(x as f32 - (w as f32 - 1.0 - r)).max(0.0);
            let dy = (r - y as f32).max(y as f32 - (h as f32 - 1.0 - r)).max(0.0);
            if dx > 0.0 && dy > 0.0 && dx.hypot(dy) > r {
                cut += sal[y * w + x];
            }
        }
    }
    let n = wk.lab.len() as f32;
    let mut mean = [0f32; 3];
    for c in &wk.lab {
        for k in 0..3 {
            mean[k] += c[k] / n;
        }
    }
    // Accent: chroma where the eye lands (saliency-weighted) over the tile's mean chroma.
    let chroma = |c: &[f32; 3]| c[1].hypot(c[2]);
    let (mut cw, mut sw) = (0f32, 0f32);
    for (c, s) in wk.lab.iter().zip(&sal) {
        cw += chroma(c) * s;
        sw += s;
    }
    let mean_c = wk.lab.iter().map(chroma).sum::<f32>() / n;
    let accent = (cw / sw.max(1e-6)) / mean_c.max(0.01);
    TileRead { read: thumb_sd(&wk), phone_read: thumb_sd(&work_at(&phone, 4096)), subject, rivals, clutter: pct(&g, 0.9), corner: cut / total, mean, accent, panels: panel_edges(src) }
}

/// Lay tiles in a row on Roblox's dark or light page, rounded like the site draws them.
fn shelf_row(tiles: &[&Src], kind: &Kind, dark: bool, mark: Option<usize>) -> (Src, Vec<(usize, usize)>) {
    let (tw, th) = kind.tile;
    let (gap, pad) = (14usize, 16usize);
    let w = pad * 2 + tiles.len() * tw + (tiles.len().saturating_sub(1)) * gap;
    let h = pad * 2 + th + 10;
    let bg = if dark { [25u8, 27, 29] } else { [242u8, 244, 245] };
    let mut rgb = vec![bg; w * h];
    let r = kind.radius * tw.min(th) as f32;
    let mut at = Vec::new();
    for (i, t) in tiles.iter().enumerate() {
        let x0 = pad + i * (tw + gap);
        at.push((x0, pad));
        for y in 0..th {
            for x in 0..tw {
                let dx = (r - x as f32).max(x as f32 - (tw as f32 - 1.0 - r)).max(0.0);
                let dy = (r - y as f32).max(y as f32 - (th as f32 - 1.0 - r)).max(0.0);
                let a = (r + 0.5 - dx.hypot(dy)).clamp(0.0, 1.0);
                if a <= 0.0 {
                    continue;
                }
                let p = t.rgb[y * tw + x];
                let o = &mut rgb[(pad + y) * w + x0 + x];
                for k in 0..3 {
                    o[k] = (p[k] as f32 * a + o[k] as f32 * (1.0 - a)).round() as u8;
                }
            }
        }
        if mark == Some(i) {
            for y in pad + th + 4..pad + th + 7 {
                for x in x0 + tw / 4..x0 + tw * 3 / 4 {
                    rgb[y * w + x] = [0, 176, 111];
                }
            }
        }
    }
    (Src { w, h, rgb, alpha: None }, at)
}

/// Share of the shelf's saliency each tile holds, against the mean of the other tiles: above 1 it out-pulls them.
fn pull_of(row: &Src, at: &[(usize, usize)], kind: &Kind, idx: usize) -> f32 {
    let wk = work_at(row, 4096);
    let sal = saliency(&wk);
    let mass: Vec<f32> = at
        .iter()
        .map(|&(x0, y0)| {
            let mut m = 0f32;
            for y in y0..y0 + kind.tile.1 {
                for x in x0..x0 + kind.tile.0 {
                    m += sal[y * wk.w + x];
                }
            }
            m
        })
        .collect();
    let others: Vec<f32> = mass.iter().enumerate().filter(|(i, _)| *i != idx).map(|(_, m)| *m).collect();
    let mean = others.iter().sum::<f32>() / others.len().max(1) as f32;
    mass[idx] / mean.max(1e-6)
}

pub fn shelf(cands: &[PathBuf], neighbours: &[PathBuf], kind: &Kind, sheet: Option<&Path>) -> Result<Value, String> {
    let t = Instant::now();
    if cands.is_empty() {
        return Err("give at least one candidate".into());
    }
    let load = |p: &PathBuf| read_image(p).map(|s| (p.clone(), s));
    let cs: Vec<(PathBuf, Src)> = cands.par_iter().map(load).collect::<Result<_, _>>()?;
    let ns: Vec<(PathBuf, Src)> = neighbours.par_iter().map(load).collect::<Result<_, _>>()?;
    let ctiles: Vec<Src> = cs.iter().map(|(_, s)| fit(s, kind.tile.0, kind.tile.1)).collect();
    let ntiles: Vec<Src> = ns.iter().map(|(_, s)| fit(s, kind.tile.0, kind.tile.1)).collect();
    let against_candidates = ns.is_empty();
    let reads: Vec<TileRead> = cs.par_iter().map(|(_, s)| read_tile(s, kind)).collect();
    let nmean: [f32; 3] = {
        let pool: Vec<[f32; 3]> = if against_candidates { reads.iter().map(|r| r.mean).collect() } else { ntiles.iter().map(|t| read_tile(t, kind).mean).collect() };
        let n = pool.len().max(1) as f32;
        let mut m = [0f32; 3];
        for p in &pool {
            for k in 0..3 {
                m[k] += p[k] / n;
            }
        }
        m
    };
    // Each candidate's shelf and full-size judge are independent: run them in parallel.
    let per: Vec<(Value, Src, Src)> = cs.par_iter().enumerate().map(|(i, (path, _))| -> Result<(Value, Src, Src), String> {
        // Its shelf: up to four neighbours (or the other candidates) with the candidate in the middle.
        let pool: Vec<&Src> = if against_candidates { ctiles.iter().enumerate().filter(|(j, _)| *j != i).map(|(_, t)| t).take(4).collect() } else { ntiles.iter().take(4).collect() };
        let mid = pool.len() / 2;
        let mut row: Vec<&Src> = pool.clone();
        row.insert(mid, &ctiles[i]);
        let (dark_row, at) = shelf_row(&row, kind, true, Some(mid));
        let (light_row, at_l) = shelf_row(&row, kind, false, Some(mid));
        let pull = if row.len() > 1 { pull_of(&dark_row, &at, kind, mid).min(pull_of(&light_row, &at_l, kind, mid)) } else { 1.0 };
        let r = &reads[i];
        let distinct = ((r.mean[0] - nmean[0]).powi(2) + (r.mean[1] - nmean[1]).powi(2) + (r.mean[2] - nmean[2]).powi(2)).sqrt();
        let full = judge(path, &Intent { sat_budget: 0.2, focus: None, key: None, scheme: None, overlay: None }, None)?;
        let fit_v = full["paul_fit"]["fit"].as_f64().unwrap_or(0.0) as f32;
        let mut warns = Vec::new();
        if r.read < 0.09 {
            warns.push(format!("melts on the shelf: at {}x{} only {:.3} lightness contrast survives the squint", kind.tile.0, kind.tile.1, r.read));
        }
        if r.phone_read < 0.08 {
            warns.push(format!("melts on a phone tile ({}x{}): {:.3} contrast", kind.phone.0, kind.phone.1, r.phone_read));
        }
        if r.subject < 0.04 {
            warns.push(format!("subject too small to read at tile size: half of what draws the eye fits in {:.0}% of the tile", r.subject * 100.0));
        } else if r.subject > 0.6 {
            warns.push(format!("no subject: what draws the eye is spread over {:.0}% of the tile", r.subject * 100.0));
        }
        if r.panels >= 1 {
            warns.push(format!("UI in the image: {} straight dark panel edge(s), a HUD bar or prompt; cut it out or capture with the HUD hidden", r.panels));
        }
        if r.accent < 1.05 {
            warns.push(format!("no colour accent: the place the eye lands is no more vivid than the rest of the tile ({:.2}x)", r.accent));
        }
        if r.rivals >= 2 {
            warns.push(format!("{} places compete for the eye inside one tile: one idea per icon", r.rivals + 1));
        }
        if r.clutter > 0.22 {
            warns.push(format!("busy at tile size: fine steps reach {:.2} (p90), the detail turns to noise at {} px", r.clutter, kind.tile.0));
        }
        if r.corner > 0.06 {
            warns.push(format!("{:.0}% of what draws the eye sits in the corners the rounded tile clips", r.corner * 100.0));
        }
        if pull < 0.9 && row.len() > 1 {
            warns.push(format!("loses the shelf: it pulls {:.0}% as much eye as the tiles around it", pull * 100.0));
        }
        // A subject spanning about 8-35% of the tile reads best; outside that it is a speck or a wash.
        let span = if r.subject < 0.08 { (r.subject / 0.08).max(0.0) } else if r.subject > 0.35 { (1.0 - (r.subject - 0.35) / 0.35).max(0.0) } else { 1.0 };
        let score = (pull.min(1.6) / 1.6) * 0.3 + (r.read / 0.16).min(1.0) * 0.1 + (r.phone_read / 0.14).min(1.0) * 0.1
            + span * 0.2 + ((r.accent - 1.0) / 0.8).clamp(0.0, 1.0) * 0.1 + (1.0 - ((r.clutter - 0.12) / 0.15).clamp(0.0, 1.0)) * 0.05
            + if r.rivals < 2 { 0.05 } else { 0.0 } + fit_v * 0.1
            - if r.panels >= 1 { 0.15 } else { 0.0 };
        Ok((json!({"image": path.display().to_string(), "score": r3(score), "ok": warns.is_empty(), "warned": warns,
            "shelf_pull": r3(pull), "read": r3(r.read), "phone_read": r3(r.phone_read), "subject_span": r3(r.subject), "rivals": r.rivals,
            "clutter": r3(r.clutter), "accent": r3(r.accent), "ui_panels": r.panels, "corner_clip": r3(r.corner), "distinct": r3(distinct), "paul_fit": r3(fit_v), "row": i}),
        dark_row, light_row))
    }).collect::<Result<_, _>>()?;
    let out: Vec<Value> = per.iter().map(|p| p.0.clone()).collect();
    let rows_px: Vec<&Src> = per.iter().flat_map(|p| [&p.1, &p.2]).collect();
    if let Some(sheet) = sheet {
        let w = rows_px.iter().map(|r| r.w).max().unwrap_or(1);
        let h: usize = rows_px.iter().map(|r| r.h).sum();
        let mut data = vec![12u8; w * h * 3];
        let mut y0 = 0;
        for r in &rows_px {
            for y in 0..r.h {
                for x in 0..r.w {
                    let i = ((y0 + y) * w + x) * 3;
                    data[i..i + 3].copy_from_slice(&r.rgb[y * r.w + x]);
                }
            }
            y0 += r.h;
        }
        write_png(sheet, w, h, &data)?;
    }
    let mut ranked = out.clone();
    ranked.sort_by(|a, b| b["score"].as_f64().unwrap_or(0.0).total_cmp(&a["score"].as_f64().unwrap_or(0.0)));
    Ok(json!({"kind": kind.name, "tile": [kind.tile.0, kind.tile.1], "phone": [kind.phone.0, kind.phone.1],
              "against": if against_candidates { "the other candidates (give neighbours for a real shelf)" } else { "the neighbours given" },
              "best": ranked.first().map(|r| r["image"].clone()), "ranked": ranked, "sheet": sheet.map(|p| p.display().to_string()),
              "sheet_rows": "per candidate, in the order given: its shelf on Roblox's dark page, then the light page; the green bar marks it",
              "note": "measured at display size against these neighbours, not a click-through prediction: look at the sheet at 100%",
              "ms": (t.elapsed().as_secs_f64() * 1000.0).round()}))
}

pub fn safe_of(v: Option<&String>) -> Result<(f32, f32, f32, f32), String> {
    v.map(|s| parse_rect(s)).unwrap_or(Ok((0.0, 0.0, 1.0, 1.0)))
}

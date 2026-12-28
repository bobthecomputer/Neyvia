//! The LAYA 2D eyes of game_art.py, one function per Python function, same thresholds.

use crate::img::*;

pub fn dist(p: [u8; 4], c: [f32; 3]) -> f32 {
    let (a, b, d) = (p[0] as f32 - c[0], p[1] as f32 - c[1], p[2] as f32 - c[2]);
    (a * a + b * b + d * d).sqrt()
}

pub struct Border {
    pub colour: [u8; 3],
    pub uniform: f64,
    pub opaque: f64,
}

fn median_hist(hist: &[u64; 256], n: u64) -> f64 {
    let kth = |k: u64| {
        let mut c = 0;
        for (v, &h) in hist.iter().enumerate() {
            c += h;
            if c > k { return v as f64; }
        }
        255.0
    };
    if n % 2 == 1 { kth(n / 2) } else { (kth(n / 2 - 1) + kth(n / 2)) / 2.0 }
}

/// game_art.border_key: median of a 4 px border band (corners counted per strip), its uniformity and opacity.
pub fn border_key(img: &Img) -> Border {
    border(img, 4)
}

pub fn border(img: &Img, band: usize) -> Border {
    let (w, h) = (img.w, img.h);
    let mut strips: Vec<[u8; 4]> = Vec::new();
    let rb = band.min(h);
    let cb = band.min(w);
    for y in 0..rb { strips.extend_from_slice(&img.px[y * w..y * w + w]); }
    for y in h - rb..h { strips.extend_from_slice(&img.px[y * w..y * w + w]); }
    for y in 0..h { for x in 0..cb { strips.push(img.px[y * w + x]); } }
    for y in 0..h { for x in w - cb..w { strips.push(img.px[y * w + x]); } }
    let n = strips.len() as u64;
    let mut med = [0f64; 3];
    for c in 0..3 {
        let mut hist = [0u64; 256];
        for p in &strips { hist[p[c] as usize] += 1; }
        med[c] = median_hist(&hist, n);
    }
    let cf = [med[0] as f32, med[1] as f32, med[2] as f32];
    let uniform = strips.iter().filter(|p| dist(**p, cf) < 40.0).count() as f64 / n as f64;
    let opaque = strips.iter().filter(|p| p[3] == 255).count() as f64 / n as f64;
    Border { colour: [med[0] as u8, med[1] as u8, med[2] as u8], uniform, opaque }
}

pub fn opaque_background(img: &Img) -> f64 {
    let b = border_key(img);
    // printed: Python rounds .8625 as the number it is, a scaled round makes a tie of it
    if b.opaque > 0.95 && b.uniform > 0.8 { format!("{:.3}", b.uniform).parse().unwrap() } else { 0.0 }
}

/// game_art.interior_colour: per pixel, the colour of the nearest pixel `inset` steps inside the shape.
pub fn interior_colour(img: &Img, mask: &[bool], inset: u32) -> Vec<[f32; 3]> {
    let (w, h) = (img.w, img.h);
    let mut inner = erode(mask, w, h, inset);
    if !inner.iter().any(|&b| b) { inner = mask.to_vec(); }
    let rgb = |p: [u8; 4]| [p[0] as f32, p[1] as f32, p[2] as f32];
    if !inner.iter().any(|&b| b) {
        return img.px.iter().map(|&p| rgb(p)).collect();
    }
    let (_, idx) = edt(&inner, w, h);
    idx.iter().map(|&j| rgb(img.px[j as usize])).collect()
}

/// game_art.halo_mask count and band size: fringe pixels mixed toward the key.
pub fn halo(img: &Img, key: Option<[u8; 3]>) -> (usize, usize) {
    let (w, h) = (img.w, img.h);
    let mask: Vec<bool> = img.px.iter().map(|p| p[3] > 0).collect();
    let band = edge_band(&mask, w, h, 2);
    let nb = count(&band);
    let key = match key { Some(k) if nb > 0 => k, _ => return (0, nb) };
    let inside = interior_colour(img, &solid(img), 3);
    let k = [key[0] as f32, key[1] as f32, key[2] as f32];
    let mut n = 0;
    for i in 0..w * h {
        if !band[i] { continue; }
        let p = img.px[i];
        let seg = [k[0] - inside[i][0], k[1] - inside[i][1], k[2] - inside[i][2]];
        let dref2 = seg[0] * seg[0] + seg[1] * seg[1] + seg[2] * seg[2];
        let d_ref = dref2.sqrt();
        let rel = [p[0] as f32 - inside[i][0], p[1] as f32 - inside[i][1], p[2] as f32 - inside[i][2]];
        let mix = ((rel[0] * seg[0] + rel[1] * seg[1] + rel[2] * seg[2]) / dref2.max(1e-3)).clamp(0.0, 1.0);
        let o = [rel[0] - mix * seg[0], rel[1] - mix * seg[1], rel[2] - mix * seg[2]];
        let off = (o[0] * o[0] + o[1] * o[1] + o[2] * o[2]).sqrt();
        if d_ref > 80.0 && mix > 0.12 && off < (0.3 * d_ref * mix + 20.0).max(30.0) { n += 1; }
    }
    (n, nb)
}

fn hsv(p: [u8; 3]) -> (f32, f32, f32) {
    let (r, g, b) = (p[0] as f32 / 255.0, p[1] as f32 / 255.0, p[2] as f32 / 255.0);
    let mx = r.max(g).max(b);
    let mn = r.min(g).min(b);
    let d = mx - mn + 1e-9;
    let h = if mx == r { ((g - b) / d).rem_euclid(6.0) } else if mx == g { (b - r) / d + 2.0 } else { (r - g) / d + 4.0 } * 60.0;
    let s = if mx > 0.0 { (mx - mn) / (mx + 1e-9) } else { 0.0 };
    (h, s, mx)
}

const LUMA: [f32; 3] = [0.299, 0.587, 0.114];

/// game_art.key_tint: key-coloured chroma an edge pixel carries beyond the colour just inside it.
fn key_tint(img: &Img, key: [u8; 3]) -> Vec<f32> {
    let (w, h) = (img.w, img.h);
    let vis: Vec<bool> = img.px.iter().map(|p| p[3] > 16).collect();
    let band = edge_band(&vis, w, h, 3);
    let ins = interior_colour(img, &solid(img), 4);
    let k = [key[0] as f32, key[1] as f32, key[2] as f32];
    let kl = k[0] * LUMA[0] + k[1] * LUMA[1] + k[2] * LUMA[2];
    let mut kc = [k[0] - kl, k[1] - kl, k[2] - kl];
    let nrm = (kc[0] * kc[0] + kc[1] * kc[1] + kc[2] * kc[2]).sqrt() + 1e-6;
    kc.iter_mut().for_each(|v| *v /= nrm);
    let mut tint = vec![0f32; w * h];
    for i in 0..w * h {
        if !band[i] { continue; }
        let p = [img.px[i][0] as f32, img.px[i][1] as f32, img.px[i][2] as f32];
        let lp = p[0] * LUMA[0] + p[1] * LUMA[1] + p[2] * LUMA[2];
        let li = ins[i][0] * LUMA[0] + ins[i][1] * LUMA[1] + ins[i][2] * LUMA[2];
        let e: Vec<f32> = (0..3).map(|c| (ins[i][c] * lp / li.max(1.0)).clamp(0.0, 255.0)).collect();
        let own = (p[0] - lp) * kc[0] + (p[1] - lp) * kc[1] + (p[2] - lp) * kc[2];
        if own > 10.0 {
            let t = (p[0] - e[0]) * kc[0] + (p[1] - e[1]) * kc[1] + (p[2] - e[2]) * kc[2];
            tint[i] = t.min(own);
        }
    }
    tint
}

/// game_art.spill_mask count: visible pixels still carrying the key hue, or tinted toward it at the edge.
pub fn spill(img: &Img, key: Option<[u8; 3]>) -> usize {
    let key = match key { Some(k) => k, None => return 0 };
    let m: Vec<bool> = img.px.iter().map(|p| p[3] > 16).collect();
    if !m.iter().any(|&b| b) { return 0; }
    let (kh, ks, _) = hsv(key);
    if ks < 0.5 { return 0; }
    let mut hue = vec![false; m.len()];
    for i in 0..m.len() {
        if !m[i] { continue; }
        let p = img.px[i];
        let (h, s, v) = hsv([p[0], p[1], p[2]]);
        let dh = ((h - kh + 180.0).rem_euclid(360.0) - 180.0).abs();
        hue[i] = dh < 20.0 && s > 0.3 && v > 0.3;
    }
    let tint = key_tint(img, key);
    (0..m.len()).filter(|&i| hue[i] || (m[i] && tint[i] > 14.0)).count()
}

/// game_art.rim_key: the green or magenta screen a badly keyed figure still wears all around its rim, and
/// whether that line may as well be drawn (one exact colour).
pub fn rim_key(img: &Img) -> Option<([u8; 3], bool)> {
    let all: Vec<bool> = img.px.iter().map(|p| p[3] > 16).collect();
    if all.iter().all(|&b| b) { return None; }
    let (x0, y0, x1, y1) = bbox(&all, img.w, img.h)?;
    let img = &crop_cell(img, (x0 as i64, y0 as i64, x1 as i64, y1 as i64), None);
    let (w, h) = (img.w, img.h);
    let seen: Vec<bool> = img.px.iter().map(|p| p[3] > 16).collect();
    let long_side = w.max(h);
    let width = 2.max(3.min(long_side / 64)).max(long_side / 200) as u32;
    let inner = erode(&solid(img), w, h, width + 1);
    if !inner.iter().any(|&b| b) { return None; }
    let (far, idx) = edt(&inner, w, h);
    let body: Vec<bool> = far.iter().map(|&d| d <= (2 * width + 3) as f32).collect();
    let line = edge_band(&seen, w, h, 1);
    let on: Vec<usize> = (0..w * h).filter(|&i| line[i] && body[i]).collect();
    if (on.len() as f64) < 0.4 * count(&line) as f64 { return None; }
    let n = on.len() as f64;
    let my = on.iter().map(|&i| (i / w) as f64).sum::<f64>() / n;
    let mx = on.iter().map(|&i| (i % w) as f64).sum::<f64>() / n;
    let band = edge_band(&seen, w, h, width);
    let rgb = |p: [u8; 4]| hsv([p[0], p[1], p[2]]);
    let (mut found, mut best) = (None, 0.35);
    for (hue, stray) in [(120f32, 25f32), (300.0, 12.0)] {
        let off = |a: f32| ((a - hue + 180.0).rem_euclid(360.0) - 180.0).abs();
        let worn: Vec<bool> = (0..w * h).map(|i| {
            if !band[i] || !body[i] { return false; }
            let (ph, s, v) = rgb(img.px[i]);
            let (ih, is, _) = rgb(img.px[idx[i] as usize]);
            off(ph) < 25.0 && s > 0.45 && v > 0.35 && !(off(ih) < 45.0 && is > 0.2)
        }).collect();
        let mut chroma: Vec<(u8, usize)> = (0..w * h).filter(|&i| worn[i]).map(|i| {
            let p = &img.px[i][..3];
            (p.iter().max().unwrap() - p.iter().min().unwrap(), i)
        }).collect();
        if chroma.is_empty() { continue; }
        chroma.sort_unstable_by(|a, b| b.cmp(a));
        let least = chroma[(chroma.len() - 1) / 10].0;
        let strong: Vec<usize> = chroma.iter().filter(|c| c.0 >= least).map(|c| c.1).collect();
        let key = [0, 1, 2].map(|c| median(&strong.iter().map(|&i| img.px[i][c] as f64).collect::<Vec<_>>()) as u8);
        let near = dilate(&worn, w, h, 2);
        let (mut hit, mut size) = ([0usize; 4], [0usize; 4]);
        for &i in &on {
            let q = ((i / w) as f64 > my) as usize * 2 + ((i % w) as f64 > mx) as usize;
            size[q] += 1;
            hit[q] += near[i] as usize;
        }
        let share = hit.iter().sum::<usize>() as f64 / n;
        let (kh, ks, kv) = hsv(key);
        if share > best && ks as f64 >= 0.83 && kv as f64 >= 0.6 && off(kh) <= stray
            && (0..4).all(|q| size[q] > 0 && hit[q] as f64 / size[q] as f64 >= 0.15) {
            let far_off = |i: usize| (0..3).map(|c| img.px[i][c].abs_diff(key[c])).max().unwrap();
            let soft: Vec<usize> = chroma.iter().map(|c| c.1).filter(|&i| img.px[i][3] > 64 && img.px[i][3] < 250).collect();
            let of = |hits: usize, all: usize| hits as f64 / all as f64;
            let drawn = if of(soft.len(), chroma.len()) >= 0.15 {
                of(soft.iter().filter(|&&i| far_off(i) <= 6).count(), soft.len()) >= 0.8
            } else {
                of(chroma.iter().filter(|c| far_off(c.1) == 0).count(), chroma.len()) >= 0.95
            };
            found = Some((key, drawn));
            best = share;
        }
    }
    found
}

/// game_art.islands: number of separate bits under `share` of the largest shape (8-connected).
pub fn islands(img: &Img, share: f64) -> usize {
    let m = solid(img);
    let (_, n, sizes) = label(&m, img.w, img.h, true);
    if n <= 1 { return 0; }
    let mx = *sizes[1..].iter().max().unwrap() as f64;
    let lim = (share * mx).max(2.0);
    sizes[1..].iter().filter(|&&s| (s as f64) < lim).count()
}

/// game_art.haze: faint (alpha 1..39) pixels more than 3 px from the shape.
pub fn haze(img: &Img) -> usize {
    let faint: Vec<bool> = img.px.iter().map(|p| p[3] > 0 && p[3] < 40).collect();
    if !faint.iter().any(|&b| b) { return 0; }
    let m = solid(img);
    let (d, _) = edt(&m, img.w, img.h);
    (0..faint.len()).filter(|&i| faint[i] && d[i] > 3.0).count()
}

/// game_art.pinholes: pixels of small enclosed clear regions.
pub fn pinholes(img: &Img) -> usize {
    let (w, h) = (img.w, img.h);
    let m = solid(img);
    let clear: Vec<bool> = m.iter().map(|&b| !b).collect();
    let (lab, n, sizes) = label(&clear, w, h, false);
    if n == 0 { return 0; }
    let border = border_labels(&lab, w, h, n);
    let limit = (0.0005 * count(&m) as f64).max(1.0);
    (1..=n).filter(|&l| (sizes[l] as f64) <= limit && !border[l]).map(|l| sizes[l]).sum()
}

pub fn colours(img: &Img) -> usize {
    let mut seen = vec![0u64; (1 << 24) / 64];
    let mut n = 0;
    for p in &img.px {
        if p[3] < 128 { continue; }
        let c = ((p[0] as usize) << 16) | ((p[1] as usize) << 8) | p[2] as usize;
        let (wd, bit) = (c >> 6, 1u64 << (c & 63));
        if seen[wd] & bit == 0 { seen[wd] |= bit; n += 1; }
    }
    n
}

/// game_art.strays: isolated pixels no 8-neighbour shares, yet one is within `contrast`.
pub fn strays(img: &Img) -> usize {
    let (w, h) = (img.w as isize, img.h as isize);
    let mut n = 0;
    for y in 0..h {
        for x in 0..w {
            let p = img.px[(y * w + x) as usize];
            if p[3] < 128 { continue; }
            let (mut same, mut near) = (false, i64::MAX);
            for dy in -1..=1isize {
                for dx in -1..=1isize {
                    if dx == 0 && dy == 0 { continue; }
                    let (nx, ny) = (x + dx, y + dy);
                    if nx < 0 || ny < 0 || nx >= w || ny >= h { continue; }
                    let q = img.px[(ny * w + nx) as usize];
                    if q[3] < 128 { continue; }
                    let d: i64 = (0..3).map(|c| { let v = q[c] as i64 - p[c] as i64; v * v }).sum();
                    if d == 0 { same = true; }
                    near = near.min(d);
                }
            }
            if !same && near < 48 * 48 { n += 1; }
        }
    }
    n
}

/// game_art.bumps: one-pixel stubs and bites on flat edges.
pub fn bumps(img: &Img) -> usize {
    let (w, h) = (img.w as isize, img.h as isize);
    let m = solid(img);
    let at = |x: isize, y: isize| x >= 0 && y >= 0 && x < w && y < h && m[(y * w + x) as usize];
    let mut c = 0;
    for y in 0..h {
        for x in 0..w {
            let (n, s, we, e) = (at(x, y - 1), at(x, y + 1), at(x - 1, y), at(x + 1, y));
            let (nw, ne, sw, se) = (at(x - 1, y - 1), at(x + 1, y - 1), at(x - 1, y + 1), at(x + 1, y + 1));
            let n4 = n as u8 + s as u8 + we as u8 + e as u8;
            if at(x, y) {
                if n4 == 1 && ((s && sw && se) || (n && nw && ne) || (we && nw && sw) || (e && ne && se)) { c += 1; }
            } else if n4 == 3 && ((!s && !sw && !se) || (!n && !nw && !ne) || (!we && !nw && !sw) || (!e && !ne && !se)) {
                c += 1;
            }
        }
    }
    c
}

/// game_art.outline_gap: share of the 1 px edge that is not dark against the colour inside it.
pub fn outline_gap(img: &Img) -> f64 {
    let (w, h) = (img.w, img.h);
    let m = solid(img);
    let edge = edge_band(&m, w, h, 1);
    let ne = count(&edge);
    if ne < 8 { return 0.0; }
    let inside = interior_colour(img, &m, 2);
    let mut dark = 0usize;
    for i in 0..w * h {
        if !edge[i] { continue; }
        let li = (inside[i][0] as f64 * 0.299 + inside[i][1] as f64 * 0.587 + inside[i][2] as f64 * 0.114) / 255.0;
        let p = img.px[i];
        let le = (p[0] as f32 / 255.0) * 0.299 + (p[1] as f32 / 255.0) * 0.587 + (p[2] as f32 / 255.0) * 0.114;
        if (le as f64) < 0.6 * li || le < 0.14 { dark += 1; }
    }
    // one exact colour around the whole figure, another inside: an outline of its own
    let on: Vec<usize> = (0..w * h).filter(|&i| edge[i]).collect();
    let tone = [0, 1, 2].map(|c| median(&on.iter().map(|&i| img.px[i][c] as f64).collect::<Vec<_>>()));
    let line = on.iter().filter(|&&i| (0..3).all(|c| img.px[i][c] as f64 == tone[c])
        && (0..3).any(|c| (inside[i][c] as f64 - tone[c]).abs() > 24.0)).count();
    if line as f64 / ne as f64 >= 0.8 { return 0.0; }
    pyround(1.0 - dark as f64 / ne as f64, 4)
}

fn pow2(v: i64) -> i64 {
    if v <= 1 { 1 } else { 1i64 << (64 - ((v - 1) as u64).leading_zeros()) }
}

pub fn margin_excess(img: &Img, pad: i64, square2: bool) -> f64 {
    let Some((x0, y0, x1, y1)) = bbox(&solid(img), img.w, img.h) else { return 0.0 };
    let (w, h) = (img.w as i64, img.h as i64);
    let (x0, y0, x1, y1) = (x0 as i64, y0 as i64, x1 as i64, y1 as i64);
    let extra = if square2 {
        (w - pow2(x1 - x0 + 2 * pad)).max(0) + (h - pow2(y1 - y0 + 2 * pad)).max(0)
    } else {
        (x0 - pad).max(0) + (y0 - pad).max(0) + (w - x1 - pad).max(0) + (h - y1 - pad).max(0)
    };
    pyround(extra as f64 / w.max(h) as f64, 4)
}

pub fn subject_pow2(v: i64) -> i64 { pow2(v) }

/// game_art.bleed_share: clear pixels within 3 px of the shape whose hidden colour differs from the nearest solid one.
pub fn bleed_share(img: &Img) -> f64 {
    let m = solid(img);
    let any_clear = img.px.iter().any(|p| p[3] == 0);
    if !m.iter().any(|&b| b) || !any_clear { return 0.0; }
    let (d, idx) = edt(&m, img.w, img.h);
    let (mut near, mut off) = (0usize, 0usize);
    for i in 0..m.len() {
        let p = img.px[i];
        if p[3] != 0 || d[i] > 3.0 { continue; }
        near += 1;
        let q = img.px[idx[i] as usize];
        let diff = (0..3).map(|c| (p[c] as i16 - q[c] as i16).abs()).max().unwrap();
        if diff > 24 { off += 1; }
    }
    if near == 0 { return 0.0; }
    pyround(off as f64 / near as f64, 4)
}

fn linear_lut() -> &'static [f64; 256] {
    static LUT: std::sync::OnceLock<[f64; 256]> = std::sync::OnceLock::new();
    LUT.get_or_init(|| {
        let mut t = [0f64; 256];
        for (v, o) in t.iter_mut().enumerate() {
            let c = v as f64 / 255.0;
            *o = if c > 0.04045 { ((c + 0.055) / 1.055).powf(2.4) } else { c / 12.92 };
        }
        t
    })
}

/// game_art.to_lab for one colour (sRGB D65 to Lab, the same constants).
pub fn to_lab(p: [u8; 3]) -> [f64; 3] {
    let lut = linear_lut();
    let (r, g, b) = (lut[p[0] as usize], lut[p[1] as usize], lut[p[2] as usize]);
    let x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.9505;
    let y = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    let z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.089;
    let f = |t: f64| if t > 0.008856 { t.cbrt() } else { 7.787 * t + 16.0 / 116.0 };
    let (fx, fy, fz) = (f(x), f(y), f(z));
    [116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)]
}

// ------------------------------------------------------------------------------------------- palette

/// game_art.palette_of: k colours, Lab k-means weighted by pixel count, seeded by maximin picks that guard accents.
pub fn palette_of(px: &[[u8; 3]], k: usize) -> Vec<[u8; 3]> {
    let mut codes: Vec<u32> = px.iter().map(|p| ((p[0] as u32) << 16) | ((p[1] as u32) << 8) | p[2] as u32).collect();
    codes.sort_unstable();
    let mut cols: Vec<[u8; 3]> = Vec::new();
    let mut counts: Vec<f64> = Vec::new();
    let mut i = 0;
    while i < codes.len() {
        let mut j = i;
        while j < codes.len() && codes[j] == codes[i] { j += 1; }
        let c = codes[i];
        cols.push([(c >> 16) as u8, (c >> 8) as u8, c as u8]);
        counts.push((j - i) as f64);
        i = j;
    }
    if cols.len() <= k { return cols; }
    if cols.len() > 20000 {
        let mut order: Vec<usize> = (0..cols.len()).collect();
        order.sort_by(|&a, &b| counts[b].partial_cmp(&counts[a]).unwrap());
        order.truncate(20000);
        cols = order.iter().map(|&o| cols[o]).collect();
        counts = order.iter().map(|&o| counts[o]).collect();
    }
    let lab: Vec<[f64; 3]> = cols.iter().map(|&c| to_lab(c)).collect();
    let d2 = |a: &[f64; 3], b: &[f64; 3]| (a[0] - b[0]).powi(2) + (a[1] - b[1]).powi(2) + (a[2] - b[2]).powi(2);
    let argmax = |v: &[f64]| { let mut b = 0; for (i, &x) in v.iter().enumerate() { if x > v[b] { b = i; } } b };
    let first = argmax(&counts);
    let mut centres = vec![first];
    let mut d: Vec<f64> = lab.iter().map(|l| d2(l, &lab[first])).collect();
    for _ in 0..k - 1 {
        let score: Vec<f64> = d.iter().zip(&counts).map(|(&dd, &wv)| dd.sqrt() * (wv / 3.0).min(1.0)).collect();
        let pick = argmax(&score);
        centres.push(pick);
        for (dd, l) in d.iter_mut().zip(&lab) { *dd = dd.min(d2(l, &lab[pick])); }
    }
    let mut c: Vec<[f64; 3]> = centres.iter().map(|&i| lab[i]).collect();
    let assign = |c: &[[f64; 3]]| -> Vec<usize> {
        lab.iter().map(|l| { let mut b = 0; let mut bd = f64::INFINITY; for (j, cc) in c.iter().enumerate() { let v = d2(l, cc); if v < bd { bd = v; b = j; } } b }).collect()
    };
    for _ in 0..12 {
        let lbl = assign(&c);
        let mut sum = vec![[0f64; 3]; c.len()];
        let mut wsum = vec![0f64; c.len()];
        for (i, &j) in lbl.iter().enumerate() {
            for t in 0..3 { sum[j][t] += lab[i][t] * counts[i]; }
            wsum[j] += counts[i];
        }
        for j in 0..c.len() {
            if wsum[j] > 0.0 { for t in 0..3 { c[j][t] = sum[j][t] / wsum[j]; } }
        }
    }
    let lbl = assign(&c);
    let mut pal: Vec<[u8; 3]> = Vec::new();
    for j in 0..c.len() {
        let mut sel: Vec<usize> = (0..lbl.len()).filter(|&i| lbl[i] == j).collect();
        if sel.is_empty() { continue; }
        let keep = (sel.len() / 4).max(1);
        let off = |i: usize| (d2(&lab[i], &c[j]) * 1e6).round();
        sel.sort_by(|&a, &b| off(a).partial_cmp(&off(b)).unwrap());
        let near = &sel[..keep];
        let mut best = near[0];
        for &i in near { if counts[i] > counts[best] { best = i; } }
        pal.push(cols[best]);
    }
    pal.sort();
    pal.dedup();
    pal
}

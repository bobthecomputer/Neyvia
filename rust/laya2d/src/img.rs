//! Pixels and the array tools game_art.py borrows from numpy/scipy/PIL: RGBA load, masks, city-block and exact
//! Euclidean distance transforms (with nearest-feature indices), connected components and PIL's BOX/NEAREST resize.

use std::fs::File;
use std::io::BufReader;

#[derive(Clone)]
pub struct Img {
    pub w: usize,
    pub h: usize,
    pub px: Vec<[u8; 4]>,
}

impl Img {
    pub fn new(w: usize, h: usize) -> Img {
        Img { w, h, px: vec![[0; 4]; w * h] }
    }
}

/// PIL `Image.open(path).convert('RGBA')` for PNG: palette + tRNS, grey, 16-bit (high byte) all end as RGBA8.
pub fn load(path: &str) -> Result<Img, String> {
    let f = File::open(path).map_err(|e| format!("cannot open {path}: {e}"))?;
    let mut dec = png::Decoder::new(BufReader::new(f));
    dec.set_transformations(png::Transformations::normalize_to_color8());
    let mut r = dec.read_info().map_err(|e| format!("not a readable PNG ({path}): {e}"))?;
    let mut buf = vec![0u8; r.output_buffer_size()];
    let info = r.next_frame(&mut buf).map_err(|e| format!("PNG decode failed ({path}): {e}"))?;
    let (w, h) = (info.width as usize, info.height as usize);
    let ch = match info.color_type {
        png::ColorType::Grayscale => 1,
        png::ColorType::GrayscaleAlpha => 2,
        png::ColorType::Rgb => 3,
        png::ColorType::Rgba => 4,
        png::ColorType::Indexed => return Err("palette PNG was not expanded".into()),
    };
    let line = info.line_size;
    let mut px = Vec::with_capacity(w * h);
    for y in 0..h {
        let row = &buf[y * line..y * line + w * ch];
        for x in 0..w {
            let p = &row[x * ch..x * ch + ch];
            px.push(match ch {
                1 => [p[0], p[0], p[0], 255],
                2 => [p[0], p[0], p[0], p[1]],
                3 => [p[0], p[1], p[2], 255],
                _ => [p[0], p[1], p[2], p[3]],
            });
        }
    }
    Ok(Img { w, h, px })
}

pub fn solid(img: &Img) -> Vec<bool> {
    img.px.iter().map(|p| p[3] >= 128).collect()
}

pub fn count(m: &[bool]) -> usize {
    m.iter().filter(|&&b| b).count()
}

/// (x0, y0, x1, y1), exclusive ends, like game_art.bbox.
pub fn bbox(m: &[bool], w: usize, h: usize) -> Option<(usize, usize, usize, usize)> {
    let (mut x0, mut y0, mut x1, mut y1) = (usize::MAX, usize::MAX, 0, 0);
    for y in 0..h {
        let row = &m[y * w..y * w + w];
        if let Some(a) = row.iter().position(|&b| b) {
            let b = w - 1 - row.iter().rev().position(|&b| b).unwrap();
            x0 = x0.min(a);
            x1 = x1.max(b + 1);
            y0 = y0.min(y);
            y1 = y + 1;
        }
    }
    if x0 == usize::MAX { None } else { Some((x0, y0, x1, y1)) }
}

const INF: u32 = u32::MAX / 4;

/// City-block distance from each pixel to the nearest pixel where `m` is false. With `outside_false` the canvas is
/// ringed by false pixels (scipy binary_erosion's border_value=0). Exact (Rosenfeld-Pfaltz two-pass).
pub fn l1_to_false(m: &[bool], w: usize, h: usize, outside_false: bool) -> Vec<u32> {
    let mut d = vec![0u32; w * h];
    for y in 0..h {
        for x in 0..w {
            let i = y * w + x;
            d[i] = if !m[i] {
                0
            } else if outside_false {
                (x + 1).min(y + 1).min(w - x).min(h - y) as u32
            } else {
                INF
            };
        }
    }
    for y in 0..h {
        for x in 0..w {
            let i = y * w + x;
            let mut v = d[i];
            if y > 0 { v = v.min(d[i - w] + 1); }
            if x > 0 { v = v.min(d[i - 1] + 1); }
            d[i] = v;
        }
    }
    for y in (0..h).rev() {
        for x in (0..w).rev() {
            let i = y * w + x;
            let mut v = d[i];
            if y + 1 < h { v = v.min(d[i + w] + 1); }
            if x + 1 < w { v = v.min(d[i + 1] + 1); }
            d[i] = v;
        }
    }
    d
}

/// scipy binary_erosion(mask, iterations=it) with the default cross (outside counts as clear).
pub fn erode(m: &[bool], w: usize, h: usize, it: u32) -> Vec<bool> {
    l1_to_false(m, w, h, true).into_iter().map(|d| d > it).collect()
}

/// scipy binary_dilation(mask, iterations=it) with the default cross.
pub fn dilate(m: &[bool], w: usize, h: usize, it: u32) -> Vec<bool> {
    let inv: Vec<bool> = m.iter().map(|&b| !b).collect();
    l1_to_false(&inv, w, h, false).into_iter().map(|d| d <= it).collect()
}

/// game_art.edge_band: pixels of `m` within `width` (city block) of a clear pixel or the canvas edge.
pub fn edge_band(m: &[bool], w: usize, h: usize, width: u32) -> Vec<bool> {
    let d = l1_to_false(m, w, h, true);
    m.iter().zip(d).map(|(&b, d)| b && d <= width).collect()
}

/// Exact Euclidean distance to the nearest `target` pixel and that pixel's flat index (scipy
/// distance_transform_edt(~target, return_indices=True)); Felzenszwalb-Huttenlocher, separable.
pub fn edt(target: &[bool], w: usize, h: usize) -> (Vec<f32>, Vec<u32>) {
    let mut row_of = vec![u32::MAX; w * h]; // nearest target row in the same column
    for x in 0..w {
        let mut last = u32::MAX;
        for y in 0..h {
            if target[y * w + x] { last = y as u32; }
            row_of[y * w + x] = last;
        }
        let mut next = u32::MAX;
        for y in (0..h).rev() {
            if target[y * w + x] { next = y as u32; }
            let up = row_of[y * w + x];
            let du = if up == u32::MAX { u64::MAX } else { (y as u64) - up as u64 };
            let dn = if next == u32::MAX { u64::MAX } else { next as u64 - y as u64 };
            if dn < du { row_of[y * w + x] = next; }
        }
    }
    let mut dist = vec![f32::INFINITY; w * h];
    let mut idx: Vec<u32> = (0..(w * h) as u32).collect();
    let mut f = vec![0f64; w];
    let mut v = vec![0usize; w];
    let mut z = vec![0f64; w + 1];
    for y in 0..h {
        let mut any = false;
        for x in 0..w {
            let r = row_of[y * w + x];
            f[x] = if r == u32::MAX { f64::INFINITY } else { any = true; let d = y as f64 - r as f64; d * d };
        }
        if !any { continue; }
        let mut k = 0usize;
        let mut started = false;
        for q in 0..w {
            if !f[q].is_finite() { continue; }
            if !started {
                v[0] = q;
                z[0] = f64::NEG_INFINITY;
                z[1] = f64::INFINITY;
                started = true;
                continue;
            }
            loop {
                let p = v[k];
                let s = ((f[q] + (q * q) as f64) - (f[p] + (p * p) as f64)) / (2.0 * q as f64 - 2.0 * p as f64);
                if s <= z[k] && k > 0 {
                    k -= 1;
                    continue;
                }
                if s <= z[k] {
                    // k == 0 and the new parabola dominates everywhere
                    v[0] = q;
                    z[0] = f64::NEG_INFINITY;
                    z[1] = f64::INFINITY;
                    break;
                }
                k += 1;
                v[k] = q;
                z[k] = s;
                z[k + 1] = f64::INFINITY;
                break;
            }
        }
        let mut k = 0usize;
        for x in 0..w {
            while z[k + 1] < x as f64 { k += 1; }
            let p = v[k];
            let dx = x as f64 - p as f64;
            dist[y * w + x] = (dx * dx + f[p]).sqrt() as f32;
            idx[y * w + x] = row_of[y * w + p] * w as u32 + p as u32;
        }
    }
    (dist, idx)
}

/// Connected components (scipy ndimage.label): 4-connected by default, 8 with `eight`. Labels start at 1 in raster
/// order of each component's first pixel. Returns (labels, count, sizes indexed by label). Two-pass union-find.
pub fn label(m: &[bool], w: usize, h: usize, eight: bool) -> (Vec<u32>, usize, Vec<usize>) {
    fn find(p: &mut [u32], mut x: u32) -> u32 {
        while p[x as usize] != x {
            let up = p[p[x as usize] as usize];
            p[x as usize] = up;
            x = up;
        }
        x
    }
    let mut lab = vec![0u32; w * h];
    let mut parent: Vec<u32> = vec![0];
    for y in 0..h {
        for x in 0..w {
            let i = y * w + x;
            if !m[i] { continue; }
            let mut best = 0u32;
            let mut nb = [0u32; 4];
            let mut k = 0;
            if x > 0 && lab[i - 1] != 0 { nb[k] = lab[i - 1]; k += 1; }
            if y > 0 {
                if lab[i - w] != 0 { nb[k] = lab[i - w]; k += 1; }
                if eight {
                    if x > 0 && lab[i - w - 1] != 0 { nb[k] = lab[i - w - 1]; k += 1; }
                    if x + 1 < w && lab[i - w + 1] != 0 { nb[k] = lab[i - w + 1]; k += 1; }
                }
            }
            for &l in &nb[..k] {
                let r = find(&mut parent, l);
                if best == 0 { best = r; } else if r != best {
                    let (lo, hi) = if r < best { (r, best) } else { (best, r) };
                    parent[hi as usize] = lo;
                    best = lo;
                }
            }
            if best == 0 {
                best = parent.len() as u32;
                parent.push(best);
            }
            lab[i] = best;
        }
    }
    // final labels in raster order of first appearance (scipy's numbering)
    let mut remap = vec![0u32; parent.len()];
    let mut sizes = vec![0usize];
    let mut n = 0u32;
    for v in lab.iter_mut() {
        if *v == 0 { continue; }
        let r = find(&mut parent, *v) as usize;
        if remap[r] == 0 {
            n += 1;
            remap[r] = n;
            sizes.push(0);
        }
        *v = remap[r];
        sizes[*v as usize] += 1;
    }
    (lab, n as usize, sizes)
}

/// Labels that touch the canvas border.
pub fn border_labels(lab: &[u32], w: usize, h: usize, n: usize) -> Vec<bool> {
    let mut b = vec![false; n + 1];
    for x in 0..w {
        b[lab[x] as usize] = true;
        b[lab[(h - 1) * w + x] as usize] = true;
    }
    for y in 0..h {
        b[lab[y * w] as usize] = true;
        b[lab[y * w + w - 1] as usize] = true;
    }
    b
}

/// PIL Resample.c precompute_coeffs with the BOX filter: (xmin, weights) per output pixel.
fn box_coeffs(in_size: usize, out_size: usize) -> Vec<(usize, Vec<f64>)> {
    let scale = in_size as f64 / out_size as f64;
    let filterscale = scale.max(1.0);
    let support = 0.5 * filterscale;
    let ss = 1.0 / filterscale;
    (0..out_size)
        .map(|xx| {
            let center = (xx as f64 + 0.5) * scale;
            let xmin = ((center - support + 0.5) as i64).max(0) as usize;
            let xmax = (((center + support + 0.5) as i64).min(in_size as i64) as usize).saturating_sub(xmin);
            let mut k: Vec<f64> = (0..xmax)
                .map(|x| {
                    let t = (x as f64 + xmin as f64 - center + 0.5) * ss;
                    if t > -0.5 && t <= 0.5 { 1.0 } else { 0.0 }
                })
                .collect();
            let ww: f64 = k.iter().sum();
            if ww != 0.0 { k.iter_mut().for_each(|v| *v /= ww); }
            (xmin, k)
        })
        .collect()
}

/// PIL `Image.fromarray(float32).resize((dw, dh), Image.BOX)`: horizontal pass then vertical, double accumulators.
pub fn resize_box_f32(src: &[f32], sw: usize, sh: usize, dw: usize, dh: usize) -> Vec<f32> {
    if sw == dw && sh == dh {
        return src.to_vec();
    }
    let mut cur = src.to_vec();
    let mut cw = sw;
    if dw != sw {
        let co = box_coeffs(sw, dw);
        let mut out = vec![0f32; dw * sh];
        for y in 0..sh {
            for (xx, (xmin, k)) in co.iter().enumerate() {
                let mut s = 0f64;
                for (j, wv) in k.iter().enumerate() { s += cur[y * cw + xmin + j] as f64 * wv; }
                out[y * dw + xx] = s as f32;
            }
        }
        cur = out;
        cw = dw;
    }
    if dh != sh {
        let co = box_coeffs(sh, dh);
        let mut out = vec![0f32; cw * dh];
        for (yy, (ymin, k)) in co.iter().enumerate() {
            for x in 0..cw {
                let mut s = 0f64;
                for (j, wv) in k.iter().enumerate() { s += cur[(ymin + j) * cw + x] as f64 * wv; }
                out[yy * cw + x] = s as f32;
            }
        }
        cur = out;
    }
    cur
}

/// game_art.premultiplied_resize: premultiply, resize each channel as float, unpremultiply, round half to even.
pub fn premultiplied_resize(img: &Img, dw: usize, dh: usize) -> Img {
    let n = img.w * img.h;
    let mut ch: Vec<Vec<f32>> = vec![vec![0f32; n]; 4];
    for (i, p) in img.px.iter().enumerate() {
        let a = p[3] as f32 / 255.0;
        for c in 0..3 { ch[c][i] = p[c] as f32 * a; }
        ch[3][i] = p[3] as f32;
    }
    let out: Vec<Vec<f32>> = ch.iter().map(|c| resize_box_f32(c, img.w, img.h, dw, dh)).collect();
    let mut res = Img::new(dw, dh);
    for i in 0..dw * dh {
        let al = out[3][i];
        let a2 = (al / 255.0).clamp(1e-6, 1.0);
        let mut p = [0u8; 4];
        for c in 0..3 {
            let v = if al > 0.5 { out[c][i] / a2 } else { 0.0 };
            p[c] = v.round_ties_even().clamp(0.0, 255.0) as u8;
        }
        p[3] = al.round_ties_even().clamp(0.0, 255.0) as u8;
        res.px[i] = p;
    }
    res
}

/// game_art.crop_cell: a box that may reach past the canvas, padded with `fill` (opaque) or clear.
pub fn crop_cell(img: &Img, box_: (i64, i64, i64, i64), fill: Option<[u8; 3]>) -> Img {
    let (x0, y0, x1, y1) = box_;
    let (cw, ch) = ((x1 - x0).max(0) as usize, (y1 - y0).max(0) as usize);
    let mut out = Img::new(cw, ch);
    if cw == 0 || ch == 0 {
        return out;
    }
    if let Some(f) = fill {
        out.px.iter_mut().for_each(|p| *p = [f[0], f[1], f[2], 255]);
    }
    for y in 0..ch {
        let sy = y0 + y as i64;
        if sy < 0 || sy >= img.h as i64 { continue; }
        for x in 0..cw {
            let sx = x0 + x as i64;
            if sx < 0 || sx >= img.w as i64 { continue; }
            out.px[y * cw + x] = img.px[sy as usize * img.w + sx as usize];
        }
    }
    out
}

/// numpy median (mean of the two middle values for an even count).
pub fn median(v: &[f64]) -> f64 {
    if v.is_empty() {
        return f64::NAN;
    }
    let mut s = v.to_vec();
    s.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let n = s.len();
    if n % 2 == 1 { s[n / 2] } else { (s[n / 2 - 1] + s[n / 2]) / 2.0 }
}

/// Python round(x, nd) (half to even on the scaled value; exact for the values these facts produce).
pub fn pyround(x: f64, nd: i32) -> f64 {
    let m = 10f64.powi(nd);
    let y = (x * m).round_ties_even() / m;
    if y == 0.0 { 0.0 } else { y }
}

/// Stage timing on stderr when LAYA2D_PROFILE is set (measurement work only; stdout stays one JSON document).
pub fn lap(label: &str, t: &mut std::time::Instant) {
    static ON: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    if *ON.get_or_init(|| std::env::var_os("LAYA2D_PROFILE").is_some()) {
        eprintln!("{label:>14} {:8.2} ms", t.elapsed().as_secs_f64() * 1000.0);
    }
    *t = std::time::Instant::now();
}

//! art-judge: measured art direction on any image. Taste stays with eyes; these are the parts of it that have numbers.
//!
//!   art-judge judge IMAGE [--overlay OUT.png] [--sat-budget 0.2] [--focus X,Y] [--key low|mid|high] [--scheme NAME]
//!   art-judge rank IMAGE IMAGE... [same intent options]
//!   art-judge cut FRAME --kind icon|thumb --out DIR       store candidates cut around the subject (shelf.rs)
//!   art-judge shelf CANDIDATE... --kind icon|thumb        judged at display size on a shelf of neighbours
//!
//! Lenses, each with a value, a verdict (good / warn) and plain words:
//!   values   two-value read (Otsu split, how cleanly the frame falls into a dark and a light mass), range, key
//!   squint   contrast left when the frame is shrunk to a thumbnail: does it read at a glance
//!   palette  dominant colours (k-means in OKLab), hue scheme, saturation budget, warm-light / cool-shadow split
//!   focus    where the eye lands (multi-scale centre-surround saliency), how hard a second place competes,
//!            distance to the thirds, pulled to an edge
//!   detail   whether detail gathers where the eye lands and leaves places to rest
//!   tilt     a near-level horizon that is slightly off (accidental tilt)
//!   banding  8-bit steps in smooth gradients
//!   shape    silhouette fill and outline complexity, when the image has alpha
//! Every command prints one JSON document; exit 0 when nothing warned, 1 when a lens warned, 2 on bad arguments.

use rayon::prelude::*;
use serde_json::{json, Value};
use std::f32::consts::PI;
use std::fs;
use std::io::BufWriter;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Instant;

const VERSION: &str = env!("CARGO_PKG_VERSION");
const WORK: usize = 512;

mod shelf;

// ---- image ---------------------------------------------------------------------------------------------------------
struct Src {
    w: usize,
    h: usize,
    rgb: Vec<[u8; 3]>,
    alpha: Option<Vec<u8>>,
}

/// PNG or JPEG (by signature), so Studio contact sheets and camera frames need no conversion.
fn read_image(path: &Path) -> Result<Src, String> {
    let head = fs::read(path).map_err(|e| format!("{}: {e}", path.display()))?;
    if head.len() > 2 && head[0] == 0xFF && head[1] == 0xD8 {
        let mut dec = jpeg_decoder::Decoder::new(std::io::Cursor::new(head));
        let px = dec.decode().map_err(|e| format!("{}: {e}", path.display()))?;
        let info = dec.info().ok_or("jpeg without a header")?;
        let (w, h) = (info.width as usize, info.height as usize);
        let rgb: Vec<[u8; 3]> = match info.pixel_format {
            jpeg_decoder::PixelFormat::RGB24 => px.chunks(3).map(|p| [p[0], p[1], p[2]]).collect(),
            jpeg_decoder::PixelFormat::L8 => px.iter().map(|&v| [v; 3]).collect(),
            other => return Err(format!("{}: jpeg pixel format {other:?} is not read; save as PNG", path.display())),
        };
        return Ok(Src { w, h, rgb, alpha: None });
    }
    read_png(path)
}

fn read_png(path: &Path) -> Result<Src, String> {
    let file = fs::File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut dec = png::Decoder::new(file);
    dec.set_transformations(png::Transformations::EXPAND | png::Transformations::STRIP_16);
    let mut r = dec.read_info().map_err(|e| format!("{}: {e}", path.display()))?;
    let mut buf = vec![0; r.output_buffer_size()];
    let info = r.next_frame(&mut buf).map_err(|e| e.to_string())?;
    let (w, h) = (info.width as usize, info.height as usize);
    let ch = info.color_type.samples();
    let px = &buf[..w * h * ch];
    let rgb: Vec<[u8; 3]> = px.chunks(ch).map(|p| if ch >= 3 { [p[0], p[1], p[2]] } else { [p[0]; 3] }).collect();
    let alpha = match ch {
        4 => Some(px.chunks(4).map(|p| p[3]).collect()),
        2 => Some(px.chunks(2).map(|p| p[1]).collect()),
        _ => None,
    };
    Ok(Src { w, h, rgb, alpha })
}

fn write_png(path: &Path, w: usize, h: usize, data: &[u8]) -> Result<(), String> {
    let file = fs::File::create(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut enc = png::Encoder::new(BufWriter::new(file), w as u32, h as u32);
    enc.set_color(png::ColorType::Rgb);
    enc.set_depth(png::BitDepth::Eight);
    let mut wr = enc.write_header().map_err(|e| e.to_string())?;
    wr.write_image_data(data).map_err(|e| e.to_string())?;
    wr.finish().map_err(|e| e.to_string())
}

fn lin(c: u8) -> f32 {
    let c = c as f32 / 255.0;
    if c <= 0.04045 { c / 12.92 } else { ((c + 0.055) / 1.055).powf(2.4) }
}

fn srgb8(c: f32) -> u8 {
    let c = c.clamp(0.0, 1.0);
    let s = if c <= 0.0031308 { c * 12.92 } else { 1.055 * c.powf(1.0 / 2.4) - 0.055 };
    (s * 255.0 + 0.5) as u8
}

/// Linear sRGB to OKLab.
fn oklab(r: f32, g: f32, b: f32) -> [f32; 3] {
    let l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b).cbrt();
    let m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b).cbrt();
    let s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b).cbrt();
    [
        0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
        1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
        0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s,
    ]
}

fn oklab_to_lin(c: [f32; 3]) -> [f32; 3] {
    let l = (c[0] + 0.3963377774 * c[1] + 0.2158037573 * c[2]).powi(3);
    let m = (c[0] - 0.1055613458 * c[1] - 0.0638541728 * c[2]).powi(3);
    let s = (c[0] - 0.0894841775 * c[1] - 1.2914855480 * c[2]).powi(3);
    [
        4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    ]
}

/// The frame at working size (long side WORK) in OKLab, box-averaged in linear light.
struct Work {
    w: usize,
    h: usize,
    lab: Vec<[f32; 3]>,
    rgb: Vec<[u8; 3]>,
}

fn work_of(src: &Src) -> Work {
    work_at(src, WORK)
}

/// The frame in OKLab with its long side at most `long` (box-averaged in linear light; never enlarged).
fn work_at(src: &Src, long: usize) -> Work {
    let f = (src.w.max(src.h) as f32 / long as f32).max(1.0);
    let (w, h) = (((src.w as f32 / f).round() as usize).max(1), ((src.h as f32 / f).round() as usize).max(1));
    let lab: Vec<[f32; 3]> = (0..w * h)
        .into_par_iter()
        .map(|i| {
            let (x, y) = (i % w, i / w);
            let (x0, x1) = ((x as f32 * f) as usize, (((x + 1) as f32 * f) as usize).min(src.w).max((x as f32 * f) as usize + 1));
            let (y0, y1) = ((y as f32 * f) as usize, (((y + 1) as f32 * f) as usize).min(src.h).max((y as f32 * f) as usize + 1));
            let mut acc = [0f32; 3];
            let mut k = 0f32;
            for yy in y0..y1.min(src.h) {
                for xx in x0..x1.min(src.w) {
                    let p = src.rgb[yy * src.w + xx];
                    acc[0] += lin(p[0]);
                    acc[1] += lin(p[1]);
                    acc[2] += lin(p[2]);
                    k += 1.0;
                }
            }
            let k = k.max(1.0);
            oklab(acc[0] / k, acc[1] / k, acc[2] / k)
        })
        .collect();
    let rgb = lab.par_iter().map(|c| {
        let l = oklab_to_lin(*c);
        [srgb8(l[0]), srgb8(l[1]), srgb8(l[2])]
    }).collect();
    Work { w, h, lab, rgb }
}

/// Box blur with radius r (window clipped at the edges, divided by the pixels it holds), O(1) per pixel: running
/// prefix sums along rows, then along columns of the transposed result, both in parallel.
fn box_blur(m: &[f32], w: usize, h: usize, r: usize) -> Vec<f32> {
    if r == 0 {
        return m.to_vec();
    }
    fn pass(src: &[f32], w: usize, h: usize, r: usize) -> Vec<f32> {
        // Blur each row of a w x h buffer and write it transposed (h x w), so two passes blur both axes.
        let rows: Vec<Vec<f32>> = (0..h)
            .into_par_iter()
            .map(|y| {
                let row = &src[y * w..(y + 1) * w];
                let mut pre = vec![0f64; w + 1];
                for x in 0..w {
                    pre[x + 1] = pre[x] + row[x] as f64;
                }
                (0..w).map(|x| {
                    let (a, b) = (x.saturating_sub(r), (x + r).min(w - 1));
                    ((pre[b + 1] - pre[a]) / (b - a + 1) as f64) as f32
                }).collect()
            })
            .collect();
        let mut out = vec![0f32; w * h];
        for (y, row) in rows.iter().enumerate() {
            for (x, v) in row.iter().enumerate() {
                out[x * h + y] = *v;
            }
        }
        out
    }
    let t = pass(m, w, h, r);
    pass(&t, h, w, r)
}

fn pct(v: &[f32], q: f32) -> f32 {
    let mut s = v.to_vec();
    let k = ((s.len() as f32 * q) as usize).min(s.len() - 1);
    *s.select_nth_unstable_by(k, |a, b| a.total_cmp(b)).1
}

fn r3(x: f32) -> f64 {
    ((x as f64) * 1000.0).round() / 1000.0
}

fn hex(c: [u8; 3]) -> String {
    format!("#{:02x}{:02x}{:02x}", c[0], c[1], c[2])
}

// ---- intent --------------------------------------------------------------------------------------------------------
struct Intent {
    sat_budget: f32,
    focus: Option<(f32, f32)>,
    key: Option<String>,
    scheme: Option<String>,
    overlay: Option<PathBuf>,
}

struct Lens {
    name: &'static str,
    good: bool,
    score: f32,
    says: String,
    data: Value,
}

// ---- lenses --------------------------------------------------------------------------------------------------------
/// Blown highlights: connected areas of clipped near-white (every channel 245+ after the box average, so only areas
/// clipped across a whole work pixel count). Returns the share of the frame in areas of at least `min_share`, the
/// largest area's share and the mask, so lightness range can be measured on what is actually lit, not burnt out.
fn blown(wk: &Work, min_share: f32) -> (f32, f32, Vec<bool>) {
    let (w, h) = (wk.w, wk.h);
    let hot: Vec<bool> = wk.rgb.iter().map(|c| c[0].min(c[1]).min(c[2]) >= 245).collect();
    let mut seen = vec![false; w * h];
    let mut mask = vec![false; w * h];
    let (mut total, mut largest) = (0usize, 0usize);
    let min_px = ((w * h) as f32 * min_share).ceil().max(2.0) as usize;
    let mut stack = Vec::new();
    let mut blob = Vec::new();
    for start in 0..w * h {
        if !hot[start] || seen[start] {
            continue;
        }
        blob.clear();
        stack.push(start);
        seen[start] = true;
        while let Some(i) = stack.pop() {
            blob.push(i);
            let (x, y) = (i % w, i / w);
            let mut go = |j: usize| {
                if hot[j] && !seen[j] {
                    seen[j] = true;
                    stack.push(j);
                }
            };
            if x > 0 { go(i - 1); }
            if x + 1 < w { go(i + 1); }
            if y > 0 { go(i - w); }
            if y + 1 < h { go(i + w); }
        }
        if blob.len() >= min_px {
            total += blob.len();
            largest = largest.max(blob.len());
            for &i in &blob {
                mask[i] = true;
            }
        }
    }
    let n = (w * h) as f32;
    (total as f32 / n, largest as f32 / n, mask)
}

fn values_lens(wk: &Work, it: &Intent) -> (Lens, f32) {
    let l: Vec<f32> = wk.lab.iter().map(|c| c[0]).collect();
    let n = l.len() as f32;
    let mut hist = [0f32; 256];
    for &v in &l {
        hist[((v.clamp(0.0, 1.0)) * 255.0) as usize] += 1.0;
    }
    let mean = l.iter().sum::<f32>() / n;
    let total_var = l.iter().map(|v| (v - mean).powi(2)).sum::<f32>() / n;
    // Otsu: the split that leaves the most variance between the two masses.
    let (mut best_t, mut best_b) = (0.5f32, 0f32);
    let (mut w0, mut s0) = (0f32, 0f32);
    let s_all: f32 = (0..256).map(|i| hist[i] * (i as f32 + 0.5) / 256.0).sum();
    for i in 0..255 {
        w0 += hist[i];
        s0 += hist[i] * (i as f32 + 0.5) / 256.0;
        let w1 = n - w0;
        if w0 < 1.0 || w1 < 1.0 {
            continue;
        }
        let (m0, m1) = (s0 / w0, (s_all - s0) / w1);
        let b = w0 * w1 * (m0 - m1).powi(2) / (n * n);
        if b > best_b {
            best_b = b;
            best_t = (i as f32 + 1.0) / 256.0;
        }
    }
    let clarity = if total_var > 1e-9 { best_b / total_var } else { 0.0 };
    let dark = l.iter().filter(|&&v| v < best_t).count() as f32 / n;
    let range = pct(&l, 0.98) - pct(&l, 0.02);
    // the same spread over what is lit rather than burnt out: a clipped flare or a blank glowing face is not a highlight
    let (blown_share, blown_blob, mask) = blown(wk, 0.0005);
    let lit: Vec<f32> = l.iter().zip(&mask).filter(|(_, m)| !**m).map(|(v, _)| *v).collect();
    let range_lit = if lit.len() > 16 { pct(&lit, 0.98) - pct(&lit, 0.02) } else { 0.0 };
    let key = if mean < 0.4 { "low" } else if mean > 0.68 { "high" } else { "mid" };
    let mut warns = Vec::new();
    if clarity < 0.6 {
        warns.push(format!("muddy values: only {:.0}% of the tonal variance falls between one dark and one light mass, so the frame has no clear two-value read", clarity * 100.0));
    }
    if range < 0.35 {
        warns.push(format!("narrow range: the 2-98% lightness spread is {:.2}, the frame looks fogged", range));
    } else if range < 0.6 {
        warns.push(format!("flat light: the 2-98% lightness spread is {:.2}; every praised frame spans 0.65 or more, no deep darks against real highlights", range));
    }
    if blown_share > 0.006 {
        warns.push(format!("blown highlights: {:.1}% of the frame is clipped white (largest area {:.1}%); a burnt-out flare or a blank glowing face is not a highlight, bring it under white so it keeps form", blown_share * 100.0, blown_blob * 100.0));
    }
    if dark < 0.12 || dark > 0.88 {
        warns.push(format!("one mass swallows the frame: {:.0}% falls on the dark side", dark * 100.0));
    }
    if let Some(k) = &it.key {
        if k != key {
            warns.push(format!("key: asked for a {k}-key frame, it reads {key}-key (mean lightness {:.2})", mean));
        }
    }
    let good = warns.is_empty();
    let says = if good {
        format!("reads in two values: {:.0}% dark mass against light, split at lightness {:.2}, {key}-key", dark * 100.0, best_t)
    } else {
        warns.join("; ")
    };
    let score = (clarity / 0.8).min(1.0) * (range / 0.7).min(1.0);
    (Lens { name: "values", good, score, says, data: json!({"clarity": r3(clarity), "split": r3(best_t), "dark_share": r3(dark), "range": r3(range), "range_lit": r3(range_lit), "blown": r3(blown_share), "blown_blob": r3(blown_blob), "mean": r3(mean), "key": key}) }, best_t)
}

fn squint_lens(wk: &Work) -> Lens {
    // Shrink to a 16-wide thumbnail: what survives is what reads across a room or in a store grid.
    let tw = 16usize;
    let th = ((wk.h * tw) / wk.w).max(4);
    let mut thumb = vec![0f32; tw * th];
    for (i, t) in thumb.iter_mut().enumerate() {
        let (tx, ty) = (i % tw, i / tw);
        let (x0, x1) = (tx * wk.w / tw, ((tx + 1) * wk.w / tw).max(tx * wk.w / tw + 1));
        let (y0, y1) = (ty * wk.h / th, ((ty + 1) * wk.h / th).max(ty * wk.h / th + 1));
        let mut s = 0f32;
        let mut k = 0f32;
        for y in y0..y1.min(wk.h) {
            for x in x0..x1.min(wk.w) {
                s += wk.lab[y * wk.w + x][0];
                k += 1.0;
            }
        }
        *t = s / k.max(1.0);
    }
    let m = thumb.iter().sum::<f32>() / thumb.len() as f32;
    let sd = (thumb.iter().map(|v| (v - m).powi(2)).sum::<f32>() / thumb.len() as f32).sqrt();
    let good = sd >= 0.07;
    let says = if good {
        format!("reads at a glance: a 16-pixel thumbnail keeps {:.3} lightness contrast", sd)
    } else {
        format!("melts at a glance: shrunk to a thumbnail only {:.3} lightness contrast survives, big shapes need more value separation", sd)
    };
    Lens { name: "squint", good, score: (sd / 0.17).min(1.0), says, data: json!({"thumb_contrast": r3(sd), "thumb": [tw, th]}) }
}

fn kmeans(px: &[[f32; 3]], k: usize) -> Vec<([f32; 3], f32)> {
    // Deterministic k-means++ seeding on a fixed stride, then Lloyd iterations.
    let mut cents: Vec<[f32; 3]> = vec![px[px.len() / 2]];
    let d2 = |a: &[f32; 3], b: &[f32; 3]| (a[0] - b[0]).powi(2) + (a[1] - b[1]).powi(2) + (a[2] - b[2]).powi(2);
    while cents.len() < k {
        let far = px.par_iter().enumerate().map(|(i, p)| (cents.iter().map(|c| d2(p, c)).fold(f32::MAX, f32::min), i))
            .reduce(|| (0.0, 0), |a, b| if a.0 >= b.0 { a } else { b });
        if far.0 < 1e-6 {
            break;
        }
        cents.push(px[far.1]);
    }
    let mut assign = vec![0usize; px.len()];
    for _ in 0..16 {
        assign.par_iter_mut().zip(px.par_iter()).for_each(|(a, p)| {
            *a = cents.iter().enumerate().map(|(j, c)| (d2(p, c), j)).fold((f32::MAX, 0), |m, x| if x.0 < m.0 { x } else { m }).1;
        });
        let mut sums = vec![[0f64; 4]; cents.len()];
        for (p, &a) in px.iter().zip(&assign) {
            sums[a][0] += p[0] as f64;
            sums[a][1] += p[1] as f64;
            sums[a][2] += p[2] as f64;
            sums[a][3] += 1.0;
        }
        for (c, s) in cents.iter_mut().zip(&sums) {
            if s[3] > 0.0 {
                *c = [(s[0] / s[3]) as f32, (s[1] / s[3]) as f32, (s[2] / s[3]) as f32];
            }
        }
    }
    let mut counts = vec![0f32; cents.len()];
    for &a in &assign {
        counts[a] += 1.0;
    }
    let mut out: Vec<([f32; 3], f32)> = cents.into_iter().zip(counts).map(|(c, n)| (c, n / px.len() as f32)).filter(|x| x.1 > 0.0).collect();
    out.sort_by(|a, b| b.1.total_cmp(&a.1));
    out
}

fn hue_deg(c: &[f32; 3]) -> f32 {
    let h = c[2].atan2(c[1]).to_degrees();
    if h < 0.0 { h + 360.0 } else { h }
}

fn hue_gap(a: f32, b: f32) -> f32 {
    let d = (a - b).abs() % 360.0;
    d.min(360.0 - d)
}

fn palette_lens(wk: &Work, it: &Intent, split: f32) -> Lens {
    let step = (wk.lab.len() / 20000).max(1);
    let px: Vec<[f32; 3]> = wk.lab.iter().step_by(step).copied().collect();
    let clusters = kmeans(&px, 6);
    let chroma = |c: &[f32; 3]| c[1].hypot(c[2]);
    let vivid = wk.lab.iter().filter(|c| chroma(c) > 0.12).count() as f32 / wk.lab.len() as f32;
    // Hue scheme from the chromatic clusters.
    let chromatic: Vec<(f32, f32)> = clusters.iter().filter(|(c, s)| chroma(c) > 0.035 && *s > 0.03).map(|(c, s)| (hue_deg(c), *s)).collect();
    let mut groups: Vec<(f32, f32)> = Vec::new(); // (hue, weight), merged within 40 degrees
    for &(h, s) in &chromatic {
        if let Some(g) = groups.iter_mut().find(|g| hue_gap(g.0, h) < 40.0) {
            g.0 = if hue_gap(g.0, h) < 1e-3 { h } else { (g.0 * g.1 + h * s) / (g.1 + s) };
            g.1 += s;
        } else {
            groups.push((h, s));
        }
    }
    let scheme = match groups.len() {
        0 => "neutral",
        1 => "monochrome",
        2 => {
            let g = hue_gap(groups[0].0, groups[1].0);
            if g < 80.0 { "analogous" } else if g > 140.0 { "complementary" } else { "split" }
        }
        3 => {
            let gaps = [hue_gap(groups[0].0, groups[1].0), hue_gap(groups[1].0, groups[2].0), hue_gap(groups[0].0, groups[2].0)];
            if gaps.iter().all(|g| (*g - 120.0).abs() < 30.0) { "triad" } else if gaps.iter().cloned().fold(0.0, f32::max) < 100.0 { "analogous" } else { "split" }
        }
        _ => "scattered",
    };
    // Temperature of lights against shadows: warm hues sit roughly 20..100 degrees in OKLab.
    let warmth = |sel: &dyn Fn(&[f32; 3]) -> bool| {
        let (mut w, mut k) = (0f32, 0f32);
        for c in wk.lab.iter().filter(|c| sel(c) && chroma(c) > 0.02) {
            let h = hue_deg(c).to_radians();
            // +1 for orange (~60 deg), -1 for blue (~240 deg).
            w += (h - 60f32.to_radians()).cos() * chroma(c);
            k += chroma(c);
        }
        if k > 0.0 { w / k } else { 0.0 }
    };
    let light_w = warmth(&|c: &[f32; 3]| c[0] >= split);
    let shadow_w = warmth(&|c: &[f32; 3]| c[0] < split);
    let temp = if light_w > 0.15 && shadow_w < light_w - 0.3 { "warm light, cool shadow" } else if light_w < -0.15 && shadow_w > light_w + 0.3 { "cool light, warm shadow" } else { "one temperature" };
    // Colour budget per pixel: how many 40-degree hue arcs hold 85% of the colour (chroma-weighted), and how much
    // colour strays outside the two strongest arcs.
    let mut hist = [0f32; 36];
    for c in wk.lab.iter().filter(|c| chroma(c) > 0.04) {
        hist[((hue_deg(c) / 10.0) as usize).min(35)] += chroma(c);
    }
    let total: f32 = hist.iter().sum();
    let (mut left, mut arcs, mut stray) = (hist, 0usize, 0f32);
    if total > 1e-6 {
        let mut covered = 0f32;
        while covered < 0.85 * total && arcs < 9 {
            let (best, at) = (0..36).map(|b| ((0..4).map(|k| left[(b + k) % 36]).sum::<f32>(), b)).fold((0f32, 0usize), |m, x| if x.0 > m.0 { x } else { m });
            if best <= 0.0 {
                break;
            }
            for k in 0..4 {
                left[(at + k) % 36] = 0.0;
            }
            covered += best;
            arcs += 1;
            if arcs == 2 {
                stray = (total - covered) / total;
            }
        }
        if arcs < 2 {
            stray = 0.0;
        }
    }
    let colourful = total / wk.lab.len() as f32;
    let mut warns = Vec::new();
    if vivid > it.sat_budget {
        warns.push(format!("saturation budget spent: {:.0}% of the frame is vivid (budget {:.0}%), so nothing is special", vivid * 100.0, it.sat_budget * 100.0));
    }
    if scheme == "scattered" {
        warns.push(format!("hues scattered: {} separate hue families, no scheme holds them", groups.len()));
    }
    if let Some(s) = &it.scheme {
        if s != scheme {
            warns.push(format!("scheme: asked for {s}, the palette reads {scheme}"));
        }
    }
    let swatches: Vec<Value> = clusters.iter().map(|(c, s)| {
        let l = oklab_to_lin(*c);
        json!({"hex": hex([srgb8(l[0]), srgb8(l[1]), srgb8(l[2])]), "share": r3(*s), "lightness": r3(c[0]), "chroma": r3(chroma(c)), "hue": r3(hue_deg(c))})
    }).collect();
    let good = warns.is_empty();
    let says = if good { format!("{scheme} palette, {:.0}% vivid (budget {:.0}%), {temp}", vivid * 100.0, it.sat_budget * 100.0) } else { warns.join("; ") };
    let score = (if vivid > it.sat_budget { it.sat_budget / vivid } else { 1.0 }) * if scheme == "scattered" { 0.5 } else { 1.0 };
    Lens { name: "palette", good, score, says, data: json!({"swatches": swatches, "scheme": scheme, "hue_families": groups.len(), "vivid_share": r3(vivid), "budget": it.sat_budget, "temperature": temp, "light_warmth": r3(light_w), "shadow_warmth": r3(shadow_w), "hue_arcs": arcs, "stray_share": r3(stray), "colour_weight": r3(colourful)}) }
}

struct Focus {
    p1: (f32, f32),
    p2: Option<(f32, f32)>,
    sal: Vec<f32>,
}

fn saliency(wk: &Work) -> Vec<f32> {
    let (w, h) = (wk.w, wk.h);
    let chans: Vec<Vec<f32>> = (0..3).map(|c| wk.lab.iter().map(|p| if c == 0 { p[0] } else { p[c] * 1.6 }).collect()).collect();
    let scale = (w.max(h) / 128).max(1);
    let mut sal = vec![0f32; w * h];
    for (centre, surround) in [(1, 6), (2, 12), (4, 24)] {
        let (c_r, s_r) = (centre * scale, surround * scale);
        let parts: Vec<(Vec<f32>, Vec<f32>)> = chans.par_iter().map(|ch| (box_blur(ch, w, h, c_r), box_blur(ch, w, h, s_r))).collect();
        for i in 0..w * h {
            let d: f32 = parts.iter().map(|(c, s)| (c[i] - s[i]).powi(2)).sum::<f32>().sqrt();
            sal[i] += d;
        }
    }
    // A mild centre prior: people look at the middle first, a frame must earn an edge focus.
    for y in 0..h {
        for x in 0..w {
            let (dx, dy) = (x as f32 / w as f32 - 0.5, y as f32 / h as f32 - 0.5);
            sal[y * w + x] *= 1.0 - 0.35 * (dx * dx + dy * dy).sqrt() / 0.707;
        }
    }
    box_blur(&sal, w, h, 3 * scale)
}

fn focus_lens(wk: &Work, it: &Intent) -> (Lens, Focus) {
    let (w, h) = (wk.w, wk.h);
    let sal = saliency(wk);
    let argmax = |m: &[f32], skip: Option<(usize, usize)>| {
        let mut best = (f32::MIN, 0usize);
        for (i, &v) in m.iter().enumerate() {
            if let Some((sx, sy)) = skip {
                let (x, y) = (i % w, i / w);
                let d = ((x as f32 - sx as f32) / w as f32).hypot((y as f32 - sy as f32) / h as f32);
                if d < 0.2 {
                    continue;
                }
            }
            if v > best.0 {
                best = (v, i);
            }
        }
        best
    };
    let (v1, i1) = argmax(&sal, None);
    let (x1, y1) = (i1 % w, i1 / w);
    let (v2, i2) = argmax(&sal, Some((x1, y1)));
    let p1 = (x1 as f32 / w as f32, y1 as f32 / h as f32);
    let p2 = (i2 % w, i2 / w);
    let p2f = (p2.0 as f32 / w as f32, p2.1 as f32 / h as f32);
    let floor = pct(&sal, 0.5);
    let dominance = ((v2 - floor) / (v1 - floor).max(1e-6)).clamp(0.0, 1.0);
    let thirds = [(1.0 / 3.0, 1.0 / 3.0), (2.0 / 3.0, 1.0 / 3.0), (1.0 / 3.0, 2.0 / 3.0), (2.0 / 3.0, 2.0 / 3.0)];
    let to_third = thirds.iter().map(|t| (p1.0 - t.0).hypot(p1.1 - t.1)).fold(f32::MAX, f32::min);
    let edge = p1.0.min(1.0 - p1.0).min(p1.1).min(1.0 - p1.1);
    let mut warns = Vec::new();
    if dominance > 0.85 {
        warns.push(format!("two places fight for the eye: the second hot spot at ({:.2}, {:.2}) pulls {:.0}% as hard as the first", p2f.0, p2f.1, dominance * 100.0));
    }
    if edge < 0.06 {
        warns.push(format!("the eye is pulled to the edge at ({:.2}, {:.2}), out of the frame", p1.0, p1.1));
    }
    if let Some((fx, fy)) = it.focus {
        let d = (p1.0 - fx).hypot(p1.1 - fy);
        if d > 0.15 {
            warns.push(format!("the eye lands at ({:.2}, {:.2}), {:.2} away from where you wanted it ({fx:.2}, {fy:.2})", p1.0, p1.1, d));
        }
    }
    let good = warns.is_empty();
    let place = if to_third < 0.08 { "on a third" } else if (p1.0 - 0.5).hypot(p1.1 - 0.5) < 0.08 { "dead centre" } else { "off the thirds" };
    let says = if good { format!("the eye lands at ({:.2}, {:.2}), {place}; the next place pulls {:.0}% as hard", p1.0, p1.1, dominance * 100.0) } else { warns.join("; ") };
    let score = (1.0 - ((dominance - 0.55).max(0.0) / 0.45)).clamp(0.0, 1.0) * if edge < 0.06 { 0.6 } else { 1.0 };
    (Lens { name: "focus", good, score, says, data: json!({"eye": [r3(p1.0), r3(p1.1)], "second": [r3(p2f.0), r3(p2f.1)], "competition": r3(dominance), "to_third": r3(to_third), "placement": place, "edge_distance": r3(edge)}) },
     Focus { p1, p2: if dominance > 0.5 { Some(p2f) } else { None }, sal })
}

fn grad(wk: &Work) -> (Vec<f32>, Vec<f32>) {
    let (w, h) = (wk.w, wk.h);
    let l = |x: isize, y: isize| wk.lab[(y.clamp(0, h as isize - 1) as usize) * w + x.clamp(0, w as isize - 1) as usize][0];
    let mut gx = vec![0f32; w * h];
    let mut gy = vec![0f32; w * h];
    gx.par_chunks_mut(w).zip(gy.par_chunks_mut(w)).enumerate().for_each(|(y, (rx, ry))| {
        let y = y as isize;
        for x in 0..w as isize {
            rx[x as usize] = (l(x + 1, y - 1) + 2.0 * l(x + 1, y) + l(x + 1, y + 1)) - (l(x - 1, y - 1) + 2.0 * l(x - 1, y) + l(x - 1, y + 1));
            ry[x as usize] = (l(x - 1, y + 1) + 2.0 * l(x, y + 1) + l(x + 1, y + 1)) - (l(x - 1, y - 1) + 2.0 * l(x, y - 1) + l(x + 1, y - 1));
        }
    });
    (gx, gy)
}

fn detail_lens(wk: &Work, f: &Focus, gx: &[f32], gy: &[f32]) -> Lens {
    let (w, h) = (wk.w, wk.h);
    let g = 8usize;
    let mut cells = vec![0f32; g * g];
    let mut cnt = vec![0f32; g * g];
    for y in 0..h {
        for x in 0..w {
            let c = (y * g / h) * g + x * g / w;
            cells[c] += gx[y * w + x].hypot(gy[y * w + x]);
            cnt[c] += 1.0;
        }
    }
    for (c, n) in cells.iter_mut().zip(&cnt) {
        *c /= n.max(1.0);
    }
    let med = pct(&cells, 0.5).max(1e-6);
    let fc = ((f.p1.1 * g as f32) as usize).min(g - 1) * g + ((f.p1.0 * g as f32) as usize).min(g - 1);
    let lead = cells[fc] / med;
    let rest = cells.iter().filter(|&&c| c < 0.45 * med).count() as f32 / cells.len() as f32;
    let spread = pct(&cells, 0.9) / med;
    let mut warns = Vec::new();
    if spread < 1.5 && rest < 0.08 {
        warns.push(format!("detail everywhere: busiest areas are only {:.1}x the median and nothing rests, so nothing leads", spread));
    }
    if lead < 0.8 {
        warns.push(format!("the eye lands where detail is thin ({:.1}x the median): detail and focus disagree", lead));
    }
    let good = warns.is_empty();
    let says = if good { format!("detail gathers where the eye lands ({:.1}x the median) and {:.0}% of the frame rests", lead, rest * 100.0) } else { warns.join("; ") };
    let score = ((lead - 0.6) / 1.4).clamp(0.0, 1.0) * 0.5 + (rest / 0.2).min(1.0) * 0.5;
    Lens { name: "detail", good, score, says, data: json!({"lead_at_eye": r3(lead), "rest_share": r3(rest), "spread": r3(spread), "grid": g, "cells": cells.iter().map(|c| r3(*c / med)).collect::<Vec<_>>()}) }
}

/// Connected regions (4-neighbour) of equal key; returns the label per pixel and per region (key, area, bbox).
struct Region {
    key: u8,
    area: usize,
    bbox: [usize; 4],
}

fn regions(key: &[u8], w: usize, h: usize) -> (Vec<u32>, Vec<Region>) {
    let mut label = vec![u32::MAX; w * h];
    let mut out: Vec<Region> = Vec::new();
    let mut stack = Vec::new();
    for start in 0..w * h {
        if label[start] != u32::MAX {
            continue;
        }
        let id = out.len() as u32;
        let k = key[start];
        let mut r = Region { key: k, area: 0, bbox: [w, h, 0, 0] };
        label[start] = id;
        stack.push(start);
        while let Some(i) = stack.pop() {
            let (x, y) = (i % w, i / w);
            r.area += 1;
            r.bbox = [r.bbox[0].min(x), r.bbox[1].min(y), r.bbox[2].max(x), r.bbox[3].max(y)];
            let mut go = |j: usize| {
                if label[j] == u32::MAX && key[j] == k {
                    label[j] = id;
                    stack.push(j);
                }
            };
            if x > 0 { go(i - 1); }
            if x + 1 < w { go(i + 1); }
            if y > 0 { go(i - w); }
            if y + 1 < h { go(i + w); }
        }
        out.push(r);
    }
    (label, out)
}

fn eye_index(wk: &Work, f: &Focus) -> usize {
    let ex = ((f.p1.0 * wk.w as f32) as usize).min(wk.w - 1);
    let ey = ((f.p1.1 * wk.h as f32) as usize).min(wk.h - 1);
    ey * wk.w + ex
}

/// Is the subject (where the eye lands) the brightest and most contrasted place: its window's mean lightness, local
/// contrast and pop against its surround, ranked among windows of the same size laid over the whole frame.
fn subject_lens(wk: &Work, f: &Focus) -> Lens {
    let (w, h) = (wk.w, wk.h);
    let l: Vec<f32> = wk.lab.iter().map(|c| c[0]).collect();
    let l2: Vec<f32> = l.iter().map(|v| v * v).collect();
    let r = (w.min(h) / 16).max(3);
    let (m, m2, ms) = (box_blur(&l, w, h, r), box_blur(&l2, w, h, r), box_blur(&l, w, h, 3 * r));
    let sd: Vec<f32> = (0..w * h).map(|i| (m2[i] - m[i] * m[i]).max(0.0).sqrt()).collect();
    let pop: Vec<f32> = (0..w * h).map(|i| (m[i] - ms[i]).abs()).collect();
    let mut samples = Vec::new();
    let mut y = r;
    while y + r < h {
        let mut x = r;
        while x + r < w {
            samples.push(y * w + x);
            x += r;
        }
        y += r;
    }
    if samples.is_empty() {
        samples.push((h / 2) * w + w / 2);
    }
    let e = eye_index(wk, f);
    let rank = |v: &[f32]| samples.iter().filter(|&&i| v[i] <= v[e]).count() as f32 / samples.len() as f32;
    let (bright, contrast, popr) = (rank(&m), rank(&sd), rank(&pop));
    let top = |v: &[f32]| *samples.iter().max_by(|&&a, &&b| v[a].total_cmp(&v[b])).unwrap();
    let at = |i: usize| (r3((i % w) as f32 / w as f32), r3((i / w) as f32 / h as f32));
    let (bi, ci) = (top(&m), top(&sd));
    // A subject stands out by value one way or the other: brightest, or a dark shape on the lightest ground.
    let extreme = bright.max(1.0 - bright);
    let lead = contrast;
    let mut warns = Vec::new();
    if lead < 0.3 {
        warns.push(format!("the subject is not where the contrast is: the eye's window is more contrasted than only {:.0}% of the frame; the hardest contrast sits at {:?}", contrast * 100.0, at(ci)));
    }
    if extreme < 0.6 {
        warns.push(format!("the subject sits in the middle values ({:.0}th percentile of lightness): neither the brightest place (that is at {:?}) nor a dark shape on light", bright * 100.0, at(bi)));
    }
    let good = warns.is_empty();
    let says = if good {
        format!("the subject leads: brighter than {:.0}% of the frame, more contrasted than {:.0}%, stands out from its surround more than {:.0}%", bright * 100.0, contrast * 100.0, popr * 100.0)
    } else {
        warns.join("; ")
    };
    let score = ((lead / 0.8).min(1.0) * 0.7 + ((extreme - 0.5) / 0.5).clamp(0.0, 1.0) * 0.3).clamp(0.0, 1.0);
    Lens { name: "subject", good, score, says, data: json!({"bright_rank": r3(bright), "contrast_rank": r3(contrast), "pop_rank": r3(popr), "value_extreme": r3(extreme), "brightest_at": at(bi), "most_contrast_at": at(ci), "window": 2 * r + 1}) }
}

/// One clear silhouette: the hot area where the eye lands as one region, no rival hot region, and in two values the
/// figure there is a shape of its own (not one mass that runs into the frame edges), separated from its ground.
fn silhouette_lens(wk: &Work, f: &Focus, split: f32) -> Lens {
    let (w, h) = (wk.w, wk.h);
    let n = (w * h) as f32;
    let sal = &f.sal;
    let peak = sal.iter().cloned().fold(f32::MIN, f32::max);
    let floor = pct(sal, 0.5);
    let e = eye_index(wk, f);
    // Hot areas: saliency above half way from the median to the peak.
    let hot: Vec<u8> = sal.iter().map(|&v| (v >= floor + 0.5 * (peak - floor)) as u8).collect();
    let (hl, hr) = regions(&hot, w, h);
    let mut hot_max = vec![f32::MIN; hr.len()];
    for (i, &k) in hl.iter().enumerate() {
        hot_max[k as usize] = hot_max[k as usize].max(sal[i]);
    }
    let main = hl[e] as usize;
    let rivals = hr.iter().enumerate().filter(|(k, g)| *k != main && g.key == 1 && hot_max[*k] >= floor + 0.8 * (peak - floor)).count();
    // Value separation of the hot area from a ring around it.
    let l: Vec<f32> = wk.lab.iter().map(|c| c[0]).collect();
    let inside: Vec<f32> = hl.iter().map(|&k| (k as usize == main) as u8 as f32).collect();
    let ring_r = (w.min(h) / 24).max(2);
    let near = box_blur(&inside, w, h, ring_r);
    let (mut li, mut ni, mut lr, mut nr) = (0f32, 0f32, 0f32, 0f32);
    for i in 0..w * h {
        if inside[i] > 0.5 {
            li += l[i];
            ni += 1.0;
        } else if near[i] > 0.0 {
            lr += l[i];
            nr += 1.0;
        }
    }
    let sep = if ni > 0.0 && nr > 0.0 { (li / ni - lr / nr).abs() } else { 0.0 };
    // Two-value figure: the eye's region in the lightly blurred two-value read.
    let lb = box_blur(&l, w, h, (w.max(h) / 256).max(1));
    let two: Vec<u8> = lb.iter().map(|&v| (v >= split) as u8).collect();
    let (tl, tr) = regions(&two, w, h);
    let fig = &tr[tl[e] as usize];
    let fig_share = fig.area as f32 / n;
    let edges = [fig.bbox[0] == 0, fig.bbox[1] == 0, fig.bbox[2] + 1 == w, fig.bbox[3] + 1 == h].iter().filter(|b| **b).count();
    let hot_share = hr[main].area as f32 / n;
    let mut warns = Vec::new();
    if sep < 0.05 && fig_share > 0.3 && edges >= 2 {
        warns.push(format!("no silhouette: the subject melts into its ground ({:.2} lightness against the ring around it) and in two values is part of one mass covering {:.0}% of the frame", sep, fig_share * 100.0));
    }
    let good = warns.is_empty();
    let says = if good {
        format!("silhouette: {:.2} lightness between the subject and its ground, a two-value shape of {:.1}% of the frame, {rivals} rival hot area(s) (advice: among judged frames the busy praised ones had rivals too)", sep, fig_share * 100.0)
    } else {
        warns.join("; ")
    };
    let own = if fig_share > 0.3 && edges >= 2 { 0.0 } else { 1.0 };
    let score = ((sep / 0.2).min(1.0) * 0.5 + own * 0.3 + if rivals == 0 { 0.2 } else { 0.0 }).clamp(0.0, 1.0);
    Lens { name: "silhouette", good, score, says, data: json!({"rivals": rivals, "separation": r3(sep), "figure_share": r3(fig_share), "figure_edges": edges, "hot_share": r3(hot_share)}) }
}

/// Surface: is there material on the surfaces or are they blocks of flat colour. The 90th percentile of the pixel-to-
/// pixel lightness step at working size, and the share of 8x8 cells that are flat. Calibrated on a person's verdicts (see
/// CALIBRATION): every frame called slop sat below 0.085, every frame praised but one above 0.097.
fn surface_lens(wk: &Work) -> Lens {
    let (w, h) = (wk.w, wk.h);
    let l = |x: usize, y: usize| wk.lab[y * w + x][0];
    let mut g = Vec::with_capacity(w * h);
    for y in 0..h.saturating_sub(1) {
        for x in 0..w.saturating_sub(1) {
            g.push((l(x + 1, y) - l(x, y)).hypot(l(x, y + 1) - l(x, y)));
        }
    }
    if g.is_empty() {
        g.push(0.0);
    }
    let g90 = pct(&g, 0.9);
    let c = 8usize;
    let (mut flat, mut cells) = (0usize, 0usize);
    for cy in 0..h / c {
        for cx in 0..w / c {
            let (mut s1, mut s2) = (0f32, 0f32);
            for y in cy * c..(cy + 1) * c {
                for x in cx * c..(cx + 1) * c {
                    s1 += l(x, y);
                    s2 += l(x, y) * l(x, y);
                }
            }
            let n = (c * c) as f32;
            let sd = (s2 / n - (s1 / n).powi(2)).max(0.0).sqrt();
            flat += (sd < 0.012) as usize;
            cells += 1;
        }
    }
    let flat_share = flat as f32 / cells.max(1) as f32;
    let good = g90 >= 0.08;
    let says = if good {
        format!("surfaces carry material: fine lightness steps of {:.3} at the 90th percentile, {:.0}% of the frame flat", g90, flat_share * 100.0)
    } else {
        format!("blocks of flat colour: fine lightness steps reach only {:.3} at the 90th percentile (praised frames sit at 0.097 and up), {:.0}% of the frame is flat; give surfaces texture, wear and small forms", g90, flat_share * 100.0)
    };
    Lens { name: "surface", good, score: ((g90 - 0.05) / 0.07).clamp(0.0, 1.0), says, data: json!({"step_p90": r3(g90), "flat_share": r3(flat_share)}) }
}

fn tilt_lens(wk: &Work, gx: &[f32], gy: &[f32]) -> Lens {
    // Near-horizontal edges vote for their tilt in quarter-degree bins within +-8 degrees.
    let mags: Vec<f32> = gx.iter().zip(gy).map(|(a, b)| a.hypot(*b)).collect();
    let strong = pct(&mags, 0.9).max(1e-4);
    let mut bins = vec![0f32; 65];
    let mut total = 0f32;
    for i in 0..mags.len() {
        if mags[i] < strong {
            continue;
        }
        let (a, b) = (gx[i], gy[i]);
        if b.abs() < 3.0 * a.abs() {
            continue;
        }
        let t = (a / b).atan().to_degrees();
        if t.abs() <= 8.0 {
            bins[((t + 8.0) * 4.0).round() as usize] += mags[i];
            total += mags[i];
        }
    }
    let _ = wk;
    let (mut bi, mut bv) = (32usize, 0f32);
    for (i, v) in bins.iter().enumerate() {
        let s = v + if i > 0 { bins[i - 1] * 0.5 } else { 0.0 } + if i < 64 { bins[i + 1] * 0.5 } else { 0.0 };
        if s > bv {
            bv = s;
            bi = i;
        }
    }
    let angle = bi as f32 / 4.0 - 8.0;
    let share = if total > 0.0 { bv / total } else { 0.0 };
    let accidental = angle.abs() >= 0.75 && angle.abs() <= 6.0 && share > 0.18;
    let says = if accidental {
        format!("a near-level line tilts {:.2} degrees: level it, or commit to a real Dutch angle", angle)
    } else if share > 0.18 {
        format!("the dominant near-level line sits at {:.2} degrees", angle)
    } else {
        "no dominant horizon line".into()
    };
    Lens { name: "tilt", good: !accidental, score: if accidental { 0.6 } else { 1.0 }, says, data: json!({"angle": r3(angle), "share": r3(share)}) }
}

fn banding_lens(src: &Src) -> Lens {
    // In smooth stretches of a row, count places where the 8-bit value steps by exactly one code and holds flat on
    // both sides: the contour lines of a quantised gradient.
    let (w, h) = (src.w, src.h);
    let luma = |p: [u8; 3]| (p[0] as u32 * 54 + p[1] as u32 * 183 + p[2] as u32 * 19) >> 8;
    let rows: Vec<usize> = (0..h).step_by(3).collect();
    let (steps, smooth): (u64, u64) = rows.par_iter().map(|&y| {
        let r = &src.rgb[y * w..(y + 1) * w];
        let lv: Vec<i32> = r.iter().map(|p| luma(*p) as i32).collect();
        let (mut st, mut sm) = (0u64, 0u64);
        let run = 6usize;
        let mut x = run;
        while x + run < w {
            let a = lv[x - 1];
            let b = lv[x];
            let flat_l = lv[x - run..x].iter().all(|&v| v == a);
            let flat_r = lv[x..x + run].iter().all(|&v| v == b);
            if flat_l && flat_r && (a - b).abs() == 1 {
                st += 1;
                x += run;
                continue;
            }
            if (a - b).abs() <= 1 {
                sm += 1;
            }
            x += 1;
        }
        (st, sm)
    }).reduce(|| (0, 0), |a, b| (a.0 + b.0, a.1 + b.1));
    let rate = steps as f32 / (smooth.max(1) as f32) * 1000.0;
    let smooth_share = smooth as f32 / (rows.len() * w) as f32;
    let banded = rate > 6.0 && smooth_share > 0.1;
    let says = if banded {
        format!("banding: {:.1} one-code steps per thousand smooth pixels, the gradients show contour lines; dither or render at 16-bit", rate)
    } else {
        format!("gradients hold: {:.1} one-code steps per thousand smooth pixels", rate)
    };
    Lens { name: "banding", good: !banded, score: if banded { 0.7 } else { 1.0 }, says, data: json!({"steps_per_k": r3(rate), "smooth_share": r3(smooth_share)}) }
}

fn shape_lens(src: &Src) -> Option<Lens> {
    let a = src.alpha.as_ref()?;
    let (w, h) = (src.w, src.h);
    let inside = |x: usize, y: usize| a[y * w + x] > 127;
    let (mut x0, mut y0, mut x1, mut y1, mut area, mut perim) = (w, h, 0, 0, 0u64, 0u64);
    for y in 0..h {
        for x in 0..w {
            if !inside(x, y) {
                continue;
            }
            area += 1;
            x0 = x0.min(x);
            y0 = y0.min(y);
            x1 = x1.max(x);
            y1 = y1.max(y);
            if x == 0 || y == 0 || x + 1 == w || y + 1 == h || !inside(x - 1, y) || !inside(x + 1, y) || !inside(x, y - 1) || !inside(x, y + 1) {
                perim += 1;
            }
        }
    }
    if area == 0 {
        return Some(Lens { name: "shape", good: false, score: 0.0, says: "the alpha is empty: no silhouette".into(), data: json!({"area": 0}) });
    }
    let bbox = ((x1 - x0 + 1) * (y1 - y0 + 1)) as f32;
    let fill = area as f32 / bbox;
    // 1 for a disc, higher for spiky or stringy outlines.
    let complexity = (perim as f32).powi(2) / (4.0 * PI * area as f32);
    let mut warns = Vec::new();
    if complexity > 9.0 {
        warns.push(format!("busy silhouette: outline complexity {:.1} (a disc is 1), it will shimmer at small size", complexity));
    }
    if fill < 0.2 {
        warns.push(format!("thin silhouette: it fills only {:.0}% of its box, hard to read as a shape", fill * 100.0));
    }
    let good = warns.is_empty();
    let says = if good { format!("silhouette fills {:.0}% of its box, outline complexity {:.1}", fill * 100.0, complexity) } else { warns.join("; ") };
    Some(Lens { name: "shape", good, score: if good { 1.0 } else { 0.6 }, says, data: json!({"fill": r3(fill), "complexity": r3(complexity), "box": [x0, y0, x1, y1]}) })
}

// ---- overlay -------------------------------------------------------------------------------------------------------
fn overlay(path: &Path, wk: &Work, split: f32, f: &Focus, swatches: &Value) -> Result<(), String> {
    let (w, h) = (wk.w, wk.h);
    let strip = 36usize;
    let (cw, ch) = (w * 3, h + strip);
    let mut px = vec![18u8; cw * ch * 3];
    let smax = f.sal.iter().cloned().fold(0f32, f32::max).max(1e-6);
    let put = |px: &mut Vec<u8>, x: usize, y: usize, c: [u8; 3]| {
        if x < cw && y < ch {
            let i = (y * cw + x) * 3;
            px[i..i + 3].copy_from_slice(&c);
        }
    };
    for y in 0..h {
        for x in 0..w {
            let p = wk.rgb[y * w + x];
            put(&mut px, x, y, p);
            // Middle: the two-value read.
            let v = if wk.lab[y * w + x][0] >= split { 226 } else { 34 };
            put(&mut px, w + x, y, [v, v, v]);
            // Right: where the eye goes, over a dimmed frame.
            let s = (f.sal[y * w + x] / smax).powf(1.5);
            let g = (p[0] as f32 * 0.3 + p[1] as f32 * 0.59 + p[2] as f32 * 0.11) * 0.35;
            put(&mut px, 2 * w + x, y, [(g + s * 230.0).min(255.0) as u8, (g + s * 140.0).min(255.0) as u8, (g * 0.8) as u8]);
        }
    }
    // Thirds on the frame and the heat view.
    for panel in [0usize, 2] {
        for k in 1..3 {
            let (gx, gy) = (k * w / 3, k * h / 3);
            for y in (0..h).step_by(2) {
                put(&mut px, panel * w + gx, y, [120, 200, 120]);
            }
            for x in (0..w).step_by(2) {
                put(&mut px, panel * w + x, gy, [120, 200, 120]);
            }
        }
    }
    let ring = |px: &mut Vec<u8>, cx: f32, cy: f32, r: f32, c: [u8; 3]| {
        for panel in [0usize, 1, 2] {
            for t in 0..720 {
                let a = t as f32 / 720.0 * 2.0 * PI;
                for dr in 0..3 {
                    let rr = r + dr as f32;
                    let (x, y) = (cx * w as f32 + rr * a.cos(), cy * h as f32 + rr * a.sin());
                    if x >= 0.0 && y >= 0.0 && (x as usize) < w && (y as usize) < h {
                        put(px, panel * w + x as usize, y as usize, c);
                    }
                }
            }
        }
    };
    let r = (w.min(h) as f32) * 0.06;
    ring(&mut px, f.p1.0, f.p1.1, r, [255, 70, 50]);
    if let Some(p2) = f.p2 {
        ring(&mut px, p2.0, p2.1, r * 0.8, [255, 190, 40]);
    }
    // Palette strip, each swatch as wide as its share.
    if let Some(sw) = swatches.as_array() {
        let mut x = 0usize;
        for s in sw {
            let share = s["share"].as_f64().unwrap_or(0.0) as f32;
            let hx = s["hex"].as_str().unwrap_or("#000000");
            let c = [u8::from_str_radix(&hx[1..3], 16).unwrap_or(0), u8::from_str_radix(&hx[3..5], 16).unwrap_or(0), u8::from_str_radix(&hx[5..7], 16).unwrap_or(0)];
            let wd = (share * cw as f32).round() as usize;
            for xx in x..(x + wd).min(cw) {
                for y in h + 4..ch - 4 {
                    put(&mut px, xx, y, c);
                }
            }
            x += wd;
        }
    }
    write_png(path, cw, ch, &px)
}

/// The frames Paul's verdicts were measured on (8 Dec): which lenses told his praised frames from his rejected ones.
const CALIBRATION: &str = "rejected: Realm 7 Dec 01:25 sheet (conduct, frozen, shatter, reliquary, lamplighter; called slop, block of colours and mannequins) and Drawdown base frames 07a/07b (bare blocks); praised: Realm after the 4K pass (20:30 keepers crane, maproom, liftout, millbridge; 18:50 firefight, loot room, extract pressure, gullet). Separating: lightness range AUC 1.00, surface step AUC 0.98, squint AUC 0.89; subject contrast 0.68; silhouette, palette budget and detail-at-eye did not separate. Blown white (8 Dec): praised frames keep clipped areas at or under 0.3% of the frame; above 0.4% the range credit falls, gone by 1.6% (Clean Job takedown 1.8%: 0.90 -> 0.50).";

/// How close the frame sits to Paul's praised frames on the three measures that separated his verdicts.
fn paul_fit(values: &Lens, surface: &Lens, squint: &Lens) -> Value {
    let get = |l: &Lens, k: &str| l.data[k].as_f64().unwrap_or(0.0) as f32;
    // range is measured on what is lit, and blown white areas take the credit back: every praised frame keeps clipped
    // white under 0.3% of the frame; the Clean Job takedown (a clipped display-case flare, a blank glowing face) has 1.8%
    let blown = get(values, "blown");
    let burnt = ((blown - 0.004) / 0.012).clamp(0.0, 1.0);
    let range = ((get(values, "range_lit") - 0.55) / 0.2).clamp(0.0, 1.0) * (1.0 - burnt);
    let step = ((get(surface, "step_p90") - 0.06) / 0.05).clamp(0.0, 1.0);
    let thumb = ((get(squint, "thumb_contrast") - 0.09) / 0.08).clamp(0.0, 1.0);
    let fit = range * 0.4 + step * 0.4 + thumb * 0.2;
    json!({"fit": r3(fit), "reads_as": if fit >= 0.7 { "like the praised frames" } else if fit >= 0.45 { "between" } else { "like the frames called slop" },
           "parts": {"range": r3(range), "surface": r3(step), "squint": r3(thumb), "blown_penalty": r3(burnt)}, "calibration": CALIBRATION})
}

// ---- commands ------------------------------------------------------------------------------------------------------
fn judge(path: &Path, it: &Intent, overlay_to: Option<&Path>) -> Result<Value, String> {
    let t = Instant::now();
    let src = read_image(path)?;
    let wk = work_of(&src);
    let (values, split) = values_lens(&wk, it);
    let squint = squint_lens(&wk);
    let palette = palette_lens(&wk, it, split);
    let (focus, f) = focus_lens(&wk, it);
    let (gx, gy) = grad(&wk);
    let detail = detail_lens(&wk, &f, &gx, &gy);
    let tilt = tilt_lens(&wk, &gx, &gy);
    let banding = banding_lens(&src);
    let surface = surface_lens(&wk);
    let subject = subject_lens(&wk, &f);
    let silhouette = silhouette_lens(&wk, &f, split);
    let fit = paul_fit(&values, &surface, &squint);
    let mut lenses = vec![values, squint, palette, focus, subject, silhouette, surface, detail, tilt, banding];
    if let Some(s) = shape_lens(&src) {
        lenses.push(s);
    }
    if let Some(o) = overlay_to {
        let sw = lenses.iter().find(|l| l.name == "palette").map(|l| l.data["swatches"].clone()).unwrap_or(Value::Null);
        overlay(o, &wk, split, &f, &sw)?;
    }
    let warned: Vec<&str> = lenses.iter().filter(|l| !l.good).map(|l| l.name).collect();
    let score = lenses.iter().map(|l| l.score).sum::<f32>() / lenses.len() as f32;
    let mut m = serde_json::Map::new();
    for l in &lenses {
        m.insert(l.name.into(), json!({"good": l.good, "says": l.says, "score": r3(l.score), "data": l.data}));
    }
    Ok(json!({
        "image": path.display().to_string(), "size": [src.w, src.h], "work": [wk.w, wk.h],
        "ok": warned.is_empty(), "warned": warned, "score": r3(score), "lenses": m,
        "overlay": overlay_to.map(|p| p.display().to_string()), "paul_fit": fit,
        "note": "measured lenses, not taste: a frame can pass all of them and still be dull, or break one on purpose",
        "ms": (t.elapsed().as_secs_f64() * 1000.0).round(),
    }))
}

fn parse(args: &[String]) -> Result<(Vec<PathBuf>, Intent), String> {
    let mut it = Intent { sat_budget: 0.2, focus: None, key: None, scheme: None, overlay: None };
    let mut files = Vec::new();
    let mut i = 0;
    while i < args.len() {
        let a = &args[i];
        if !a.starts_with("--") {
            files.push(PathBuf::from(a));
            i += 1;
            continue;
        }
        let v = args.get(i + 1).ok_or(format!("{a} needs a value"))?;
        match a.as_str() {
            "--sat-budget" => it.sat_budget = v.parse().map_err(|_| "sat-budget is a share, e.g. 0.2")?,
            "--focus" => {
                let p: Vec<f32> = v.split(',').filter_map(|s| s.trim().parse().ok()).collect();
                if p.len() != 2 {
                    return Err("focus is X,Y in 0..1 frame units".into());
                }
                it.focus = Some((p[0], p[1]));
            }
            "--key" => {
                if !["low", "mid", "high"].contains(&v.as_str()) {
                    return Err("key is low, mid or high".into());
                }
                it.key = Some(v.clone())
            }
            "--scheme" => it.scheme = Some(v.clone()),
            "--overlay" => it.overlay = Some(PathBuf::from(v)),
            other => return Err(format!("unknown option {other}")),
        }
        i += 2;
    }
    if files.is_empty() {
        return Err("give at least one PNG".into());
    }
    Ok((files, it))
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let fail = |msg: String| {
        println!("{}", json!({"tool": "art-judge", "ok": false, "error": msg}));
        ExitCode::from(2)
    };
    match args.first().map(String::as_str) {
        Some("judge") => {
            let (files, it) = match parse(&args[1..]) {
                Ok(x) => x,
                Err(e) => return fail(e),
            };
            if files.len() != 1 {
                return fail("judge takes one image; rank takes several".into());
            }
            match judge(&files[0], &it, it.overlay.as_deref()) {
                Ok(mut v) => {
                    let ok = v["ok"] == json!(true);
                    v["tool"] = json!("art-judge");
                    v["version"] = json!(VERSION);
                    v["command"] = json!("judge");
                    println!("{v}");
                    if ok { ExitCode::SUCCESS } else { ExitCode::from(1) }
                }
                Err(e) => fail(e),
            }
        }
        Some("rank") => {
            let (files, it) = match parse(&args[1..]) {
                Ok(x) => x,
                Err(e) => return fail(e),
            };
            let t = Instant::now();
            let mut rows: Vec<Value> = Vec::new();
            for f in &files {
                match judge(f, &it, None) {
                    Ok(v) => rows.push(json!({"image": v["image"], "score": v["score"], "paul_fit": v["paul_fit"]["fit"], "warned": v["warned"],
                        "says": v["lenses"].as_object().map(|m| m.iter().filter(|(_, l)| l["good"] == json!(false)).map(|(k, l)| format!("{k}: {}", l["says"].as_str().unwrap_or(""))).collect::<Vec<_>>()).unwrap_or_default()})),
                    Err(e) => return fail(e),
                }
            }
            rows.sort_by(|a, b| b["score"].as_f64().unwrap_or(0.0).total_cmp(&a["score"].as_f64().unwrap_or(0.0)));
            println!("{}", json!({"tool": "art-judge", "version": VERSION, "command": "rank", "ok": true, "best": rows.first().map(|r| r["image"].clone()),
                                  "ranked": rows, "ms": (t.elapsed().as_secs_f64() * 1000.0).round(),
                                  "note": "ranked by measured lenses only; look at the top two before keeping one"}));
            ExitCode::SUCCESS
        }
        Some(cmd @ ("cut" | "shelf")) => {
            // Options: --kind icon|thumb, cut: --out DIR --count N --safe X0,Y0,X1,Y1; shelf: --neighbours A,B,... --sheet OUT.png
            let mut files: Vec<PathBuf> = Vec::new();
            let mut opt: std::collections::HashMap<String, String> = std::collections::HashMap::new();
            let rest = &args[1..];
            let mut i = 0;
            while i < rest.len() {
                if let Some(k) = rest[i].strip_prefix("--") {
                    match rest.get(i + 1) {
                        Some(v) => opt.insert(k.to_string(), v.clone()),
                        None => return fail(format!("--{k} needs a value")),
                    };
                    i += 2;
                } else {
                    files.push(PathBuf::from(&rest[i]));
                    i += 1;
                }
            }
            let known: &[&str] = if cmd == "cut" { &["kind", "out", "count", "safe"] } else { &["kind", "neighbours", "sheet"] };
            if let Some(k) = opt.keys().find(|k| !known.contains(&k.as_str())) {
                return fail(format!("unknown option --{k} for {cmd}"));
            }
            let kind = match shelf::kind_of(opt.get("kind").map(String::as_str).unwrap_or("icon")) {
                Ok(k) => k,
                Err(e) => return fail(e),
            };
            let res = if cmd == "cut" {
                if files.len() != 1 {
                    return fail("cut takes one frame".into());
                }
                let Some(out) = opt.get("out") else { return fail("cut needs --out DIR".into()) };
                let count = match opt.get("count").map(|v| v.parse::<usize>()) {
                    None => 8,
                    Some(Ok(n)) if (1..=40).contains(&n) => n,
                    _ => return fail("count is 1..40".into()),
                };
                match shelf::safe_of(opt.get("safe")) {
                    Ok(safe) => shelf::cut(&files[0], &kind, Path::new(out), count, safe),
                    Err(e) => return fail(e),
                }
            } else {
                let neighbours: Vec<PathBuf> = opt.get("neighbours").map(|v| v.split(',').filter(|s| !s.trim().is_empty()).map(|s| PathBuf::from(s.trim())).collect()).unwrap_or_default();
                shelf::shelf(&files, &neighbours, &kind, opt.get("sheet").map(Path::new))
            };
            match res {
                Ok(mut v) => {
                    let warned = v["ranked"].as_array().map(|r| r.iter().any(|x| x["ok"] == json!(false))).unwrap_or(false);
                    v["tool"] = json!("art-judge");
                    v["version"] = json!(VERSION);
                    v["command"] = json!(cmd);
                    v["ok"] = json!(!warned);
                    println!("{v}");
                    if warned { ExitCode::from(1) } else { ExitCode::SUCCESS }
                }
                Err(e) => fail(e),
            }
        }
        _ => fail("usage: art-judge judge IMAGE [--overlay OUT.png] [--sat-budget F] [--focus X,Y] [--key low|mid|high] [--scheme NAME] | rank IMAGE... [options] | cut FRAME --kind icon|thumb --out DIR [--count N] [--safe X0,Y0,X1,Y1] | shelf CANDIDATE... --kind icon|thumb [--neighbours A,B] [--sheet OUT.png]".into()),
    }
}

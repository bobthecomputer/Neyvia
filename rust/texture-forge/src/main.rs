//! texture-forge: seamless PBR materials drawn by code, aged by their own weather, checked and previewed.
//!
//!   texture-forge list
//!   texture-forge make --out DIR [--materials a,b] [--size 4096] [--seed N] [--age YEARS] [--climate sea|city|dry|none] [--no-roblox]
//!   texture-forge check DIR [NAME ...]
//!
//! Per material it writes NAME-albedo.png (sRGB), NAME-normal.png (OpenGL, +Y up), NAME-roughness.png,
//! NAME-metallic.png, NAME-ao.png, NAME-height.png (16-bit), roblox/NAME-*.png (1024 px, the most Roblox takes),
//! NAME-preview.png (lit 2x2 tiling beside the maps; a cover such as the court is lit once) and receipt.json. Every command prints one JSON document; exit 0
//! when every check passed, 1 when one failed, 2 on bad arguments.

mod materials;
mod noise;
mod weather;

use materials::{Lie, Material, MATERIALS};
use rayon::prelude::*;
use serde_json::{json, Value};
use std::fs;
use std::io::BufWriter;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Instant;

const VERSION: &str = env!("CARGO_PKG_VERSION");

struct Opts {
    out: PathBuf,
    materials: Vec<&'static Material>,
    size: usize,
    seed: u32,
    age: f32,
    climate: &'static weather::Climate,
    roblox: bool,
}

// ---- PNG io --------------------------------------------------------------------------------------------------------
fn write_png(path: &Path, w: usize, h: usize, color: png::ColorType, depth: png::BitDepth, data: &[u8]) -> Result<u64, String> {
    let file = fs::File::create(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut enc = png::Encoder::new(BufWriter::new(file), w as u32, h as u32);
    enc.set_color(color);
    enc.set_depth(depth);
    enc.set_compression(png::Compression::Fast);
    let mut wr = enc.write_header().map_err(|e| e.to_string())?;
    wr.write_image_data(data).map_err(|e| e.to_string())?;
    wr.finish().map_err(|e| e.to_string())?;
    Ok(fs::metadata(path).map(|m| m.len()).unwrap_or(0))
}

struct Img {
    w: usize,
    h: usize,
    ch: usize,
    px: Vec<f32>, // 0..1 per channel
}

fn read_png(path: &Path) -> Result<Img, String> {
    let file = fs::File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut dec = png::Decoder::new(file);
    dec.set_transformations(png::Transformations::EXPAND);
    let mut r = dec.read_info().map_err(|e| e.to_string())?;
    let mut buf = vec![0; r.output_buffer_size()];
    let info = r.next_frame(&mut buf).map_err(|e| e.to_string())?;
    let ch = info.color_type.samples();
    let px: Vec<f32> = if info.bit_depth == png::BitDepth::Sixteen {
        buf[..info.buffer_size()].chunks(2).map(|b| u16::from_be_bytes([b[0], b[1]]) as f32 / 65535.0).collect()
    } else {
        buf[..info.buffer_size()].iter().map(|&b| b as f32 / 255.0).collect()
    };
    Ok(Img { w: info.width as usize, h: info.height as usize, ch, px })
}

// ---- maps ----------------------------------------------------------------------------------------------------------
fn to8(v: f32) -> u8 {
    (v.clamp(0.0, 1.0) * 255.0 + 0.5) as u8
}

fn srgb_to_lin(c: f32) -> f32 {
    if c <= 0.04045 { c / 12.92 } else { ((c + 0.055) / 1.055).powf(2.4) }
}

fn lin_to_srgb(c: f32) -> f32 {
    if c <= 0.0031308 { c * 12.92 } else { 1.055 * c.powf(1.0 / 2.4) - 0.055 }
}

/// Tangent-space normals from a wrapped height field: slope = dh/du * depth / 256 (tile units), OpenGL +Y up.
fn normals(h: &[f32], n: usize, depth: f32) -> Vec<u8> {
    let mut out = vec![0u8; n * n * 3];
    let k = depth / 256.0 * n as f32 / 2.0;
    out.par_chunks_mut(n * 3).enumerate().for_each(|(y, row)| {
        let up = (y + n - 1) % n;
        let dn = (y + 1) % n;
        for x in 0..n {
            let l = h[y * n + (x + n - 1) % n];
            let r = h[y * n + (x + 1) % n];
            let dx = (r - l) * k;
            let dy = (h[up * n + x] - h[dn * n + x]) * k; // +y is up the image
            let (nx, ny, nz) = (-dx, -dy, 1.0f32);
            let len = (nx * nx + ny * ny + nz * nz).sqrt();
            row[x * 3] = to8(nx / len * 0.5 + 0.5);
            row[x * 3 + 1] = to8(ny / len * 0.5 + 0.5);
            row[x * 3 + 2] = to8(nz / len * 0.5 + 0.5);
        }
    });
    out
}

/// Cavity occlusion from the height field at a fine and a broad radius.
fn occlusion(h: &[f32], n: usize) -> Vec<u8> {
    let mut fine = h.to_vec();
    let mut mid = h.to_vec();
    let mut broad = h.to_vec();
    weather::blur(&mut fine, n, (n / 512).max(1));
    weather::blur(&mut mid, n, (n / 160).max(2));
    weather::blur(&mut broad, n, (n / 48).max(3));
    (0..n * n)
        .into_par_iter()
        .map(|i| {
            let c = (fine[i] - h[i]).max(0.0) * 5.0 + (mid[i] - h[i]).max(0.0) * 3.0 + (broad[i] - h[i]).max(0.0) * 1.6;
            to8(1.0 - c.min(0.9))
        })
        .collect()
}

/// Box downsample of interleaved u8 channels by an integer factor.
fn shrink(src: &[u8], n: usize, ch: usize, to: usize, renormal: bool) -> Vec<u8> {
    let f = n / to;
    let mut out = vec![0u8; to * to * ch];
    out.par_chunks_mut(to * ch).enumerate().for_each(|(y, row)| {
        for x in 0..to {
            let mut acc = [0f32; 4];
            for dy in 0..f {
                for dx in 0..f {
                    let i = ((y * f + dy) * n + x * f + dx) * ch;
                    for c in 0..ch {
                        acc[c] += src[i + c] as f32;
                    }
                }
            }
            let m = (f * f) as f32;
            if renormal {
                let v: Vec<f32> = (0..3).map(|c| acc[c] / m / 255.0 * 2.0 - 1.0).collect();
                let len = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt().max(1e-6);
                for c in 0..3 {
                    row[x * ch + c] = to8(v[c] / len * 0.5 + 0.5);
                }
            } else {
                for c in 0..ch {
                    row[x * ch + c] = (acc[c] / m + 0.5) as u8;
                }
            }
        }
    });
    out
}

/// Lit preview: the material tiled 2x2 under a low raking light, beside albedo, normal, roughness and AO.
fn norm3(v: [f32; 3]) -> [f32; 3] {
    let len = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt().max(1e-9);
    [v[0] / len, v[1] / len, v[2] / len]
}

fn dot3(a: [f32; 3], b: [f32; 3]) -> f32 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

/// The sky a smooth surface mirrors: bright hazy horizon to a cooler zenith, dark below the horizon.
fn sky_at(r: [f32; 3]) -> [f32; 3] {
    let e = r[2];
    if e <= 0.0 {
        return [0.06, 0.06, 0.07];
    }
    let k = e.sqrt();
    let (hz, zn) = ([3.4f32, 3.3, 3.1], [1.6f32, 2.0, 2.7]);
    let base = [hz[0] + (zn[0] - hz[0]) * k, hz[1] + (zn[1] - hz[1]) * k, hz[2] + (zn[2] - hz[2]) * k];
    // broken cloud, projected on a plane overhead: brighter where cloud, the blue between darker
    let (px, py) = ((r[0] / e.max(0.08) * 0.22).rem_euclid(1.0), (r[1] / e.max(0.08) * 0.22).rem_euclid(1.0));
    let cloud = noise::smoothstep(-0.1, 0.45, noise::fbm(px, py, 3, 4, 0.55, 911));
    let lift = 0.55 + 0.75 * cloud;
    [base[0] * lift, base[1] * lift, base[2] * (0.75 + 0.45 * cloud)]
}

/// Lit 2x2 tiling (left) and the maps (right). The lit tile is seen from a game camera's angle (60 degrees off the
/// vertical, looking up the image), so smooth surfaces show what they mirror: the sky, and one warm lamp whose glint is
/// placed over the largest stretch of standing water when there is any. Water then reads as water, not as a dark hole.
/// The maps come in at `m` px: `t` for a tile (lit 2x2), `2t` for a cover (lit once, at full preview detail).
fn preview(alb: &[u8], nor: &[u8], rough: &[u8], metal: &[u8], ao: &[u8], m: usize, t: usize) -> Vec<u8> {
    let (w, h) = (t * 4, t * 2);
    let cover = m != t;
    let f = m / t;
    let mut out = vec![0u8; w * h * 3];
    // a low key from the left, a little toward the camera: from behind the square its broad highlight would wash a
    // corner of the frame white for this perspective camera
    let l = norm3([-0.75, -0.05, 0.62]);
    // a perspective camera standing below the lit square looking up it, 60 degrees off the vertical at the middle: the
    // view direction changes across the frame, so a puddle mirrors a changing sky, as on a real street
    let eye = [t as f32, -(2.0 * t as f32 + 1.0 * t as f32), 1.73 * t as f32];
    // The lamp: over the most enclosed mirror-smooth pixel (most smooth neighbours), in the tile copy nearest the
    // middle of the lit square, set back so its reflection lands there for this camera.
    let smooth: Vec<f32> = rough.iter().map(|&r| if r <= 18 { 1.0 } else { 0.0 }).collect();
    let mut best = (0.0f32, 0usize, 0usize);
    let step = (m / 64).max(1);
    let rad = (m / 40).max(2) as i64;
    for y in (0..m).step_by(step) {
        for x in (0..m).step_by(step) {
            if smooth[y * m + x] == 0.0 {
                continue;
            }
            let mut c = 0.0;
            for dy in (-rad..=rad).step_by(2) {
                for dx in (-rad..=rad).step_by(2) {
                    let (xx, yy) = ((x as i64 + dx).rem_euclid(m as i64) as usize, (y as i64 + dy).rem_euclid(m as i64) as usize);
                    c += smooth[yy * m + xx];
                }
            }
            if c > best.0 {
                best = (c, x, y);
            }
        }
    }
    let lamp = if best.0 > 4.0 {
        // a tile shifts to the copy nearest the middle; a cover has only the one
        let gx = best.1 as f32 + if !cover && best.1 < t / 2 { t as f32 } else { 0.0 };
        let gy = best.2 as f32 + if !cover && best.2 < t / 2 { t as f32 } else { 0.0 };
        let z = 0.14 * t as f32;
        // the lamp stands up-image of its glint, where the camera's reflected ray meets the lamp's height
        let v = norm3([eye[0] - gx, eye[1] + gy, eye[2]]);
        let along = z / v[2].max(0.2);
        Some([gx - v[0] * along, gy + v[1] * along, z])
    } else {
        None
    };
    out.par_chunks_mut(w * 3).enumerate().for_each(|(y, row)| {
        for x in 0..w {
            let o = x * 3;
            if x < 2 * t {
                let i = if cover { y * m + x } else { (y % t) * t + (x % t) };
                let n = norm3([nor[i * 3] as f32 / 127.5 - 1.0, nor[i * 3 + 1] as f32 / 127.5 - 1.0, nor[i * 3 + 2] as f32 / 127.5 - 1.0]);
                let a = [srgb_to_lin(alb[i * 3] as f32 / 255.0), srgb_to_lin(alb[i * 3 + 1] as f32 / 255.0), srgb_to_lin(alb[i * 3 + 2] as f32 / 255.0)];
                let r = (rough[i] as f32 / 255.0).max(0.02);
                let m = metal[i] as f32 / 255.0;
                let occ = ao[i] as f32 / 255.0;
                let view = norm3([eye[0] - x as f32, eye[1] + y as f32, eye[2]]);
                let hv = norm3([l[0] + view[0], l[1] + view[1], l[2] + view[2]]);
                let shin = (2.0 / (r * r * r * r) - 2.0).min(4000.0);
                let lobe = |nh: f32| (shin + 2.0) / 8.0 * nh.max(0.0).powf(shin);
                let nl = dot3(n, l).max(0.0);
                let spec = (lobe(dot3(n, hv)) * nl).min(40.0);
                // mirror term: Fresnel at this camera angle, sharp only for smooth surfaces
                let nv = dot3(n, view).max(0.0);
                let refl = [2.0 * nv * n[0] - view[0], 2.0 * nv * n[1] - view[1], 2.0 * nv * n[2] - view[2]];
                let sky_c = sky_at(refl);
                let gloss = (1.0 - r).powi(4);
                let fres = (1.0 - nv).powi(5);
                // the lamp: a warm pool of light and its glint
                let (mut lamp_d, mut lamp_s) = (0.0f32, 0.0f32);
                if let Some(p) = lamp {
                    let d = [p[0] - x as f32, -(p[1] - y as f32), p[2]];
                    let dist2 = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) / (t as f32 * t as f32);
                    let ll = norm3(d);
                    let nll = dot3(n, ll).max(0.0);
                    let hl = norm3([ll[0] + view[0], ll[1] + view[1], ll[2] + view[2]]);
                    let fall = 0.05 / (dist2 + 0.01);
                    lamp_d = nll * fall;
                    // the glint belongs to the mirror: a damp lip only shines dully
                    lamp_s = (lobe(dot3(n, hl)) * nll * fall).min(40.0) * (1.0 - r).powi(12);
                }
                const WARM: [f32; 3] = [1.0, 0.78, 0.5];
                for c in 0..3 {
                    let f0 = 0.04 * (1.0 - m) + a[c] * m;
                    let f = f0 + (1.0 - f0) * fres;
                    // Key light plus a soft sky: metals need something to reflect or they read black.
                    let amb = 0.18 + 0.12 * n[1].max(0.0);
                    let lin = a[c] * (1.0 - m) * (nl * 2.2 + amb * occ + lamp_d * WARM[c])
                        + f0 * (spec * 2.2 + 0.9 * amb * occ)
                        + f * sky_c[c] * 1.5 * gloss * occ
                        + f * lamp_s * WARM[c];
                    let mapped = lin / (1.0 + lin) * 1.25;
                    row[o + c] = to8(lin_to_srgb(mapped));
                }
            } else {
                let (gx, gy) = ((x - 2 * t) / t, y / t);
                let (sx, sy) = ((x - 2 * t) % t, y % t);
                let i = sy * f * m + sx * f;
                let px = match (gx, gy) {
                    (0, 0) => [alb[i * 3], alb[i * 3 + 1], alb[i * 3 + 2]],
                    (1, 0) => [nor[i * 3], nor[i * 3 + 1], nor[i * 3 + 2]],
                    (0, 1) => [rough[i]; 3],
                    _ => [ao[i]; 3],
                };
                row[o..o + 3].copy_from_slice(&px);
            }
        }
    });
    out
}

// ---- checks --------------------------------------------------------------------------------------------------------
/// How much harder the wrap edge steps than the hardest-stepping 5% of interior columns and rows (or, when the tile
/// has strong joints of its own, than its strongest joint): under 1 when the tile is seamless. Comparing against the interior's own strong edges keeps a real joint that happens to fall on the
/// wrap (a plank butt, a weave line) from reading as a seam.
fn seam(plane: &[f32], n: usize) -> f32 {
    let rows: Vec<usize> = (0..n).step_by(4).collect();
    let col_steps: Vec<f32> = (0..n)
        .into_par_iter()
        .map(|x| rows.iter().map(|&y| (plane[y * n + (x + 1) % n] - plane[y * n + x]).abs()).sum::<f32>() / rows.len() as f32)
        .collect();
    let row_steps: Vec<f32> = (0..n)
        .into_par_iter()
        .map(|y| rows.iter().map(|&x| (plane[((y + 1) % n) * n + x] - plane[y * n + x]).abs()).sum::<f32>() / rows.len() as f32)
        .collect();
    // A joint that happens to sit on the wrap (a plank seam, a plate butt) steps like the tile's other joints; a real
    // seam steps harder than its strongest one. So the wrap is measured against both the 95th percentile and the max.
    let ratio = |steps: &[f32]| {
        let wrap = steps[n - 1];
        let mut inner: Vec<f32> = steps[..n - 1].to_vec();
        let top = inner.iter().cloned().fold(0f32, f32::max).max(1e-6);
        let k = ((inner.len() as f32 * 0.95) as usize).min(inner.len() - 1);
        let p = *inner.select_nth_unstable_by(k, |a, b| a.total_cmp(b)).1;
        if wrap <= 1.15 * top && top > 1.6 * p.max(1e-6) { (wrap / top).min(1.0) } else { wrap / p.max(1e-6) }
    };
    ratio(&col_steps).max(ratio(&row_steps))
}

/// One map as a 0..1 plane (channel mean) for the checks.
fn plane(data: &[u8], ch: usize, sixteen: bool) -> Vec<f32> {
    if sixteen {
        data.par_chunks(2 * ch).map(|p| (0..ch).map(|c| u16::from_be_bytes([p[2 * c], p[2 * c + 1]]) as f32).sum::<f32>() / (ch as f32 * 65535.0)).collect()
    } else {
        data.par_chunks(ch).map(|p| p.iter().map(|&b| b as f32).sum::<f32>() / (ch as f32 * 255.0)).collect()
    }
}

/// Read the maps back from disk (for `check`) and judge them.
fn judge(name: &str, dir: &Path) -> Value {
    let mut maps: Vec<(&str, Result<Img, String>)> = Vec::new();
    for map in ["albedo", "normal", "roughness", "height"] {
        maps.push((map, read_png(&dir.join(format!("{name}-{map}.png")))));
    }
    let mut fails = Vec::new();
    let mut ok_maps = Vec::new();
    for (map, r) in maps {
        match r {
            Ok(img) if img.w == img.h => ok_maps.push((map, img)),
            Ok(_) => fails.push(format!("{map}: not square")),
            Err(e) => fails.push(format!("{map}: unreadable ({e})")),
        }
    }
    let views: Vec<(&str, usize, usize, &[f32])> = ok_maps.iter().map(|(m, i)| (*m, i.w, i.ch, i.px.as_slice())).collect();
    judge_maps(&views, fails)
}

/// Judge maps given as (name, size, channels, 0..1 samples).
fn judge_maps(maps: &[(&str, usize, usize, &[f32])], mut fails: Vec<String>) -> Value {
    let mut warns = Vec::new();
    let mut seams = serde_json::Map::new();
    for &(map, n, ch, px) in maps {
        let img = Img { w: n, h: n, ch, px: Vec::new() };
        let lumplane: Vec<f32> = if ch == 1 { px.to_vec() } else { px.par_chunks(ch).map(|c| c[..ch.min(3)].iter().sum::<f32>() / ch.min(3) as f32).collect() };
        {
            {
                let s = seam(&lumplane, n);
                seams.insert(map.into(), json!((s * 100.0).round() / 100.0));
                if s > 1.6 {
                    fails.push(format!("seam: {map} steps {s:.2}x harder at the wrap than its strongest inner edges, so it shows a line when tiled"));
                }
                let img = Img { px: px.to_vec(), ..img };
                if map == "albedo" {
                    let n = img.w * img.h;
                    let lum: Vec<f32> = img.px.chunks(img.ch).map(|c| 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]).collect();
                    let dark = lum.iter().filter(|&&l| l < 15.0 / 255.0).count() as f32 / n as f32;
                    let hot = lum.iter().filter(|&&l| l > 243.0 / 255.0).count() as f32 / n as f32;
                    if dark > 0.04 {
                        warns.push(format!("dark: {:.1}% of the albedo is below sRGB 15, darker than real surfaces (charcoal is ~30)", dark * 100.0));
                    }
                    if hot > 0.01 {
                        warns.push(format!("hot: {:.1}% of the albedo is above sRGB 243, brighter than fresh snow", hot * 100.0));
                    }
                    let mean = lum.iter().sum::<f32>() / n as f32;
                    let sd = (lum.iter().map(|l| (l - mean).powi(2)).sum::<f32>() / n as f32).sqrt();
                    if sd < 0.02 {
                        warns.push("flat: the albedo barely varies, it will read as plastic".into());
                    }
                }
                if map == "normal" {
                    let mz = img.px.chunks(img.ch).map(|c| c[2] * 2.0 - 1.0).sum::<f32>() / (img.w * img.h) as f32;
                    if mz < 0.75 {
                        warns.push(format!("normal: mean z {mz:.2}, the relief is so strong it will alias and look noisy"));
                    }
                }
                if map == "roughness" {
                    let n = (img.w * img.h) as f32;
                    let mean = img.px.iter().sum::<f32>() / n;
                    let sd = (img.px.iter().map(|v| (v - mean).powi(2)).sum::<f32>() / n).sqrt();
                    if sd < 0.03 {
                        warns.push("uniform roughness: one gloss everywhere reads as CG".into());
                    }
                }
            }
        }
    }
    json!({"ok": fails.is_empty(), "fails": fails, "warns": warns, "seam": seams})
}

// ---- make ----------------------------------------------------------------------------------------------------------
fn make_one(m: &Material, o: &Opts) -> Result<Value, String> {
    let n = o.size;
    let t_all = Instant::now();
    // 1. History on a coarse grid, from the base material.
    let t0 = Instant::now();
    let g = (n / 4).clamp(256, 1024);
    let base: Vec<materials::Sample> = (0..g * g)
        .into_par_iter()
        .map(|i| (m.base)(((i % g) as f32 + 0.5) / g as f32, ((i / g) as f32 + 0.5) / g as f32, o.seed))
        .collect();
    let gh: Vec<f32> = base.iter().map(|s| s.height).collect();
    let gp: Vec<f32> = base.iter().map(|s| s.porous).collect();
    let gi: Vec<f32> = base.iter().map(|s| s.iron).collect();
    drop(base);
    let w = weather::run(g, &gh, &gp, &gi, m.lie == Lie::Wall, o.age, o.climate, o.seed ^ 0xA5A5);
    let weather_ms = t0.elapsed().as_secs_f64() * 1000.0;
    // The history itself is an output too: R grime, G streaks, B salt, A rust, for engines that age materials in a shader.
    let wmask: Vec<u8> = (0..g * g).flat_map(|i| [to8(w.grime[i]), to8(w.streak[i]), to8(w.salt[i]), to8(w.rust[i])]).collect();
    // 2. Full resolution: the base again, with its history laid on.
    let t1 = Instant::now();
    let c = o.climate;
    let mut alb = vec![0u8; n * n * 3];
    let mut rough = vec![0u8; n * n];
    let mut metal = vec![0u8; n * n];
    let mut height = vec![0f32; n * n];
    alb.par_chunks_mut(n * 3)
        .zip(rough.par_chunks_mut(n))
        .zip(metal.par_chunks_mut(n))
        .zip(height.par_chunks_mut(n))
        .enumerate()
        .for_each(|(y, (((ar, rr), mr), hr))| {
            let v = (y as f32 + 0.5) / n as f32;
            for x in 0..n {
                let u = (x as f32 + 0.5) / n as f32;
                let s = (m.base)(u, v, o.seed);
                let [wg, ws, wsa, wr] = w.at4(u, v);
                let grime = wg * (0.35 + 0.65 * c.soot);
                let streak = ws * c.rain;
                let salt = wsa * c.salt * s.porous;
                let rust = wr;
                let mut a = s.albedo;
                // Grime darkens and browns what is there rather than painting over it, so the surface still reads.
                let g = 0.6 * grime;
                a = [a[0] * (1.0 - g * 0.55), a[1] * (1.0 - g * 0.58), a[2] * (1.0 - g * 0.62)];
                // Runoff: darker where it runs, with the faint green of what grows in it by the sea.
                // The history grid is coarser than the maps, so its runs are broken into crisp rivulets here: fine
                // across and long down a wall, a speckle on the ground. Same mean darkening, sharp at 1:1.
                let riv = if m.lie == Lie::Wall { noise::gnoise_a(u, v, 360, 18, o.seed ^ 76) } else { noise::gnoise(u, v, 300, o.seed ^ 76) };
                let st = streak * (1.0 - s.metal) * (0.7 + 0.6 * noise::smoothstep(-0.35, 0.35, riv));
                a = [a[0] * (1.0 - 0.34 * st), a[1] * (1.0 - 0.29 * st), a[2] * (1.0 - 0.3 * st)];
                a = noise::mix3(a, [0.44, 0.21, 0.09], 0.65 * rust * (1.0 - s.iron));
                // Salt blooms as a broken crust: patchy at its edge, solid where it is thick.
                let edge = 0.18 * noise::fbm(u, v, 160, 3, 0.55, o.seed ^ 79);
                let crust = noise::smoothstep(0.3 + edge, 0.8 + edge, salt)
                    * noise::smoothstep(-0.15, 0.3, noise::fbm(u, v, 20, 3, 0.5, o.seed ^ 78))
                    * (0.7 + 0.3 * noise::fbm(u, v, 384, 2, 0.6, o.seed ^ 77));
                a = noise::mix3(a, [0.80, 0.80, 0.76], 0.7 * crust.clamp(0.0, 1.0));
                ar[x * 3] = to8(a[0]);
                ar[x * 3 + 1] = to8(a[1]);
                ar[x * 3 + 2] = to8(a[2]);
                // Standing water keeps its own surface: grime and crust lie under it, not on it, so it stays flat and mirror-smooth.
                let dry = 1.0 - s.water;
                let r = s.rough + (0.06 * grime - 0.12 * streak * s.porous + 0.1 * crust) * dry;
                rr[x] = to8(r.clamp(0.02, 1.0));
                mr[x] = to8(s.metal * (1.0 - 0.8 * rust) * (1.0 - grime * 0.5));
                hr[x] = s.height + (0.012 * crust + 0.004 * grime) * dry;
            }
        });
    let base_ms = t1.elapsed().as_secs_f64() * 1000.0;
    let t2 = Instant::now();
    let (nor, ao) = rayon::join(|| normals(&height, n, m.depth), || occlusion(&height, n));
    let h16: Vec<u8> = height.par_iter().flat_map_iter(|v| ((v.clamp(0.0, 1.0) * 65535.0) as u16).to_be_bytes()).collect();
    drop(height);
    let derive_ms = t2.elapsed().as_secs_f64() * 1000.0;
    // 3. Files, written in parallel.
    let t3 = Instant::now();
    let name = if o.seed == 0 { m.name.to_string() } else { format!("{}-s{}", m.name, o.seed) };
    let path = |map: &str| o.out.join(format!("{name}-{map}.png"));
    use png::{BitDepth as B, ColorType as C};
    let jobs: Vec<(PathBuf, usize, C, B, &[u8])> = vec![
        (path("albedo"), n, C::Rgb, B::Eight, &alb),
        (path("normal"), n, C::Rgb, B::Eight, &nor),
        (path("roughness"), n, C::Grayscale, B::Eight, &rough),
        (path("metallic"), n, C::Grayscale, B::Eight, &metal),
        (path("ao"), n, C::Grayscale, B::Eight, &ao),
        (path("height"), n, C::Grayscale, B::Sixteen, &h16),
    ];
    write_png(&path("weather"), g, g, C::Rgba, B::Eight, &wmask)?;
    let written: Vec<Result<u64, String>> = jobs.par_iter().map(|(p, s, c, b, d)| write_png(p, *s, *s, *c, *b, d)).collect();
    let mut bytes = 0u64;
    for r in written {
        bytes += r?;
    }
    let t = (n / 4).min(512);
    // A cover is lit once over the whole left half, so it is shrunk to twice the tile's preview size.
    let pm_n = if m.cover { 2 * t } else { t };
    let (pa, pn, pr, pm, po) = (shrink(&alb, n, 3, pm_n, false), shrink(&nor, n, 3, pm_n, true), shrink(&rough, n, 1, pm_n, false), shrink(&metal, n, 1, pm_n, false), shrink(&ao, n, 1, pm_n, false));
    let prev = path("preview");
    write_png(&prev, t * 4, t * 2, C::Rgb, B::Eight, &preview(&pa, &pn, &pr, &pm, &po, pm_n, t))?;
    let mut roblox = Vec::new();
    if o.roblox && n >= 1024 {
        let dir = o.out.join("roblox");
        fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        for (map, src, ch, c, nrm) in [("albedo", &alb, 3, C::Rgb, false), ("normal", &nor, 3, C::Rgb, true), ("roughness", &rough, 1, C::Grayscale, false), ("metallic", &metal, 1, C::Grayscale, false)] {
            let p = dir.join(format!("{name}-{map}.png"));
            write_png(&p, 1024, 1024, c, B::Eight, &shrink(src, n, ch, 1024, nrm))?;
            roblox.push(p.display().to_string());
        }
    }
    let write_ms = t3.elapsed().as_secs_f64() * 1000.0;
    let t4 = Instant::now();
    let (pr, ph) = (plane(&rough, 1, false), plane(&h16, 1, true));
    let fa: Vec<f32> = alb.par_iter().map(|&b| b as f32 / 255.0).collect();
    let fnor: Vec<f32> = nor.par_iter().map(|&b| b as f32 / 255.0).collect();
    let verdict = judge_maps(&[("albedo", n, 3, &fa), ("normal", n, 3, &fnor), ("roughness", n, 1, &pr), ("height", n, 1, &ph)], Vec::new());
    let judge_ms = t4.elapsed().as_secs_f64() * 1000.0;
    Ok(json!({
        "material": m.name, "name": name, "about": m.about, "size": n,
        "ok": verdict["ok"], "fails": verdict["fails"], "warns": verdict["warns"], "seam": verdict["seam"],
        "weather": {"climate": c.name, "age": o.age, "droplets": w.droplets, "grid": g},
        "ms": {"weather": weather_ms.round(), "base": base_ms.round(), "derive": derive_ms.round(), "write": write_ms.round(), "judge": judge_ms.round(), "total": (t_all.elapsed().as_secs_f64() * 1000.0).round()},
        "bytes": bytes,
        "files": {"albedo": path("albedo"), "normal": path("normal"), "roughness": path("roughness"), "metallic": path("metallic"),
                   "ao": path("ao"), "height": path("height"), "weather": path("weather"), "preview": prev, "roblox": roblox},
    }))
}

fn parse(args: &[String]) -> Result<Opts, String> {
    let mut o = Opts { out: PathBuf::new(), materials: MATERIALS.iter().collect(), size: 4096, seed: 0, age: 30.0,
                       climate: weather::climate("sea").unwrap(), roblox: true };
    let mut i = 0;
    while i < args.len() {
        if args[i] == "--no-roblox" {
            o.roblox = false;
            i += 1;
            continue;
        }
        let val = args.get(i + 1).ok_or(format!("{} needs a value", args[i]))?;
        match args[i].as_str() {
            "--out" => o.out = PathBuf::from(val),
            "--materials" => {
                o.materials = val.split(',').filter(|s| !s.is_empty())
                    .map(|n| materials::find(n.trim()).ok_or(format!("no material {n:?}; texture-forge list names them")))
                    .collect::<Result<_, _>>()?
            }
            "--size" => o.size = val.parse().map_err(|_| "size is a number")?,
            "--seed" => o.seed = val.parse().map_err(|_| "seed is a number")?,
            "--age" => o.age = val.parse().map_err(|_| "age is a number of years")?,
            "--climate" => o.climate = weather::climate(val).ok_or(format!("no climate {val:?} (sea, city, dry, none)"))?,
            other => return Err(format!("unknown option {other}")),
        }
        i += 2;
    }
    if o.out.as_os_str().is_empty() {
        return Err("make needs --out DIR".into());
    }
    if ![512, 1024, 2048, 4096, 8192].contains(&o.size) {
        return Err("size is 512, 1024, 2048, 4096 or 8192".into());
    }
    Ok(o)
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let fail = |msg: String| {
        println!("{}", json!({"tool": "texture-forge", "ok": false, "error": msg}));
        ExitCode::from(2)
    };
    match args.first().map(String::as_str) {
        Some("list") => {
            let mats: Vec<Value> = MATERIALS.iter().map(|m| json!({"name": m.name, "lie": if m.lie == Lie::Wall {"wall"} else {"floor"}, "cover": m.cover, "about": m.about})).collect();
            let cl: Vec<&str> = weather::CLIMATES.iter().map(|c| c.name).collect();
            println!("{}", json!({"tool": "texture-forge", "version": VERSION, "command": "list", "materials": mats, "climates": cl}));
            ExitCode::SUCCESS
        }
        Some("make") => {
            let o = match parse(&args[1..]) {
                Ok(o) => o,
                Err(e) => return fail(e),
            };
            if let Err(e) = fs::create_dir_all(&o.out) {
                return fail(format!("{}: {e}", o.out.display()));
            }
            let all = Instant::now();
            let mut sheets = Vec::new();
            let mut ok = true;
            for m in &o.materials {
                match make_one(m, &o) {
                    Ok(v) => {
                        ok &= v["ok"] == json!(true);
                        sheets.push(v);
                    }
                    Err(e) => return fail(e),
                }
            }
            let receipt = json!({"tool": "texture-forge", "version": VERSION, "command": "make", "ok": ok, "size": o.size,
                                 "seed": o.seed, "age": o.age, "climate": o.climate.name, "threads": rayon::current_num_threads(),
                                 "ms": (all.elapsed().as_secs_f64() * 1000.0).round(), "materials": sheets});
            let _ = fs::write(o.out.join("receipt.json"), serde_json::to_string_pretty(&receipt).unwrap_or_default());
            println!("{receipt}");
            if ok { ExitCode::SUCCESS } else { ExitCode::from(1) }
        }
        Some("check") if args.len() > 1 => {
            let dir = PathBuf::from(&args[1]);
            let names: Vec<String> = if args.len() > 2 {
                args[2..].to_vec()
            } else {
                let mut v: Vec<String> = fs::read_dir(&dir).map(|rd| rd.filter_map(|e| e.ok()).filter_map(|e| {
                    e.file_name().to_str().and_then(|s| s.strip_suffix("-albedo.png").map(str::to_string))
                }).collect()).unwrap_or_default();
                v.sort();
                v
            };
            let mut ok = !names.is_empty();
            let res: Vec<Value> = names.iter().map(|n| {
                let v = judge(n, &dir);
                ok &= v["ok"] == json!(true);
                json!({"name": n, "verdict": v})
            }).collect();
            println!("{}", json!({"tool": "texture-forge", "version": VERSION, "command": "check", "ok": ok, "materials": res}));
            if ok { ExitCode::SUCCESS } else { ExitCode::from(1) }
        }
        _ => fail("usage: texture-forge list | make --out DIR [--materials a,b] [--size N] [--seed N] [--age Y] [--climate C] [--no-roblox] | check DIR [NAME...]".into()),
    }
}

//! Periodic noise on the unit tile: every lattice wraps at an integer period, so anything built from these tiles
//! seamlessly, domain warps included (a periodic warp of a periodic field is still periodic).

use std::f32::consts::TAU;
use std::sync::OnceLock;

#[inline]
pub fn hash(x: i32, y: i32, s: u32) -> u32 {
    let mut h = (x as u32).wrapping_mul(0x8da6_b343) ^ (y as u32).wrapping_mul(0xd816_3841) ^ s.wrapping_mul(0xcb1a_b31f);
    h ^= h >> 13;
    h = h.wrapping_mul(0x5bd1_e995);
    h ^= h >> 15;
    h
}

#[inline]
pub fn rnd(x: i32, y: i32, s: u32) -> f32 {
    (hash(x, y, s) >> 8) as f32 / 16_777_216.0
}

fn grads() -> &'static [(f32, f32); 64] {
    static G: OnceLock<[(f32, f32); 64]> = OnceLock::new();
    G.get_or_init(|| {
        let mut g = [(0.0, 0.0); 64];
        for (i, e) in g.iter_mut().enumerate() {
            let a = i as f32 / 64.0 * TAU;
            *e = (a.cos(), a.sin());
        }
        g
    })
}

#[inline]
fn fade(t: f32) -> f32 {
    t * t * t * (t * (t * 6.0 - 15.0) + 10.0)
}

/// Gradient noise in about -1..1 with period `p` lattice cells across the tile.
pub fn gnoise(u: f32, v: f32, p: i32, s: u32) -> f32 {
    let g = grads();
    let (x, y) = (u * p as f32, v * p as f32);
    let (fx0, fy0) = (x.floor(), y.floor());
    let (fx, fy) = (x - fx0, y - fy0);
    let (ix, iy) = ((fx0 as i32).rem_euclid(p), (fy0 as i32).rem_euclid(p));
    let (jx, jy) = ((ix + 1) % p, (iy + 1) % p);
    let dot = |cx: i32, cy: i32, dx: f32, dy: f32| {
        let (gx, gy) = g[(hash(cx, cy, s) & 63) as usize];
        gx * dx + gy * dy
    };
    let (a, b) = (dot(ix, iy, fx, fy), dot(jx, iy, fx - 1.0, fy));
    let (c, d) = (dot(ix, jy, fx, fy - 1.0), dot(jx, jy, fx - 1.0, fy - 1.0));
    let (su, sv) = (fade(fx), fade(fy));
    let ab = a + (b - a) * su;
    let cd = c + (d - c) * su;
    (ab + (cd - ab) * sv) * 1.41
}

/// Gradient noise with its own period across (`px`) and down (`py`) the tile: long in one direction, fine in the other.
pub fn gnoise_a(u: f32, v: f32, px: i32, py: i32, s: u32) -> f32 {
    let g = grads();
    let (x, y) = (u * px as f32, v * py as f32);
    let (fx0, fy0) = (x.floor(), y.floor());
    let (fx, fy) = (x - fx0, y - fy0);
    let (ix, iy) = ((fx0 as i32).rem_euclid(px), (fy0 as i32).rem_euclid(py));
    let (jx, jy) = ((ix + 1) % px, (iy + 1) % py);
    let dot = |cx: i32, cy: i32, dx: f32, dy: f32| {
        let (gx, gy) = g[(hash(cx, cy, s) & 63) as usize];
        gx * dx + gy * dy
    };
    let (a, b) = (dot(ix, iy, fx, fy), dot(jx, iy, fx - 1.0, fy));
    let (c, d) = (dot(ix, jy, fx, fy - 1.0), dot(jx, jy, fx - 1.0, fy - 1.0));
    let (su, sv) = (fade(fx), fade(fy));
    let ab = a + (b - a) * su;
    let cd = c + (d - c) * su;
    (ab + (cd - ab) * sv) * 1.41
}

/// Fractal sum of `gnoise_a`, both periods doubling per octave.
pub fn fbm_a(u: f32, v: f32, px: i32, py: i32, octaves: u32, s: u32) -> f32 {
    let (mut sum, mut amp, mut norm, mut qx, mut qy) = (0.0, 1.0, 0.0, px, py);
    for o in 0..octaves {
        sum += gnoise_a(u, v, qx, qy, s.wrapping_add(o * 6151)) * amp;
        norm += amp;
        amp *= 0.5;
        qx *= 2;
        qy *= 2;
    }
    sum / norm
}

/// Fractal sum, each octave's period doubling from `p`; about -1..1.
pub fn fbm(u: f32, v: f32, p: i32, octaves: u32, gain: f32, s: u32) -> f32 {
    let (mut sum, mut amp, mut norm, mut per) = (0.0, 1.0, 0.0, p);
    for o in 0..octaves {
        sum += gnoise(u, v, per, s.wrapping_add(o * 7919)) * amp;
        norm += amp;
        amp *= gain;
        per *= 2;
    }
    sum / norm
}

/// Ridged fractal: sharp creases (cracks, veins, grain lines), 0..1.
pub fn ridged(u: f32, v: f32, p: i32, octaves: u32, s: u32) -> f32 {
    let (mut sum, mut amp, mut norm, mut per) = (0.0, 1.0, 0.0, p);
    for o in 0..octaves {
        let n = 1.0 - gnoise(u, v, per, s.wrapping_add(o * 104_729)).abs();
        sum += n * n * amp;
        norm += amp;
        amp *= 0.5;
        per *= 2;
    }
    sum / norm
}

pub struct Cell {
    pub f1: f32,
    pub f2: f32,
    pub id: u32,
    /// Offset from the pixel to the nearest feature point, in cell units.
    pub dx: f32,
    pub dy: f32,
}

/// Periodic Worley noise: distances to the nearest and second feature points (cell units) and the nearest cell's id.
pub fn worley(u: f32, v: f32, p: i32, jitter: f32, s: u32) -> Cell {
    let (x, y) = (u * p as f32, v * p as f32);
    let (cx, cy) = (x.floor() as i32, y.floor() as i32);
    let mut best = Cell { f1: 9.0, f2: 9.0, id: 0, dx: 0.0, dy: 0.0 };
    for oy in -1..=1 {
        for ox in -1..=1 {
            let (gx, gy) = (cx + ox, cy + oy);
            let (wx, wy) = (gx.rem_euclid(p), gy.rem_euclid(p));
            let px = gx as f32 + 0.5 + (rnd(wx, wy, s) - 0.5) * jitter;
            let py = gy as f32 + 0.5 + (rnd(wx, wy, s ^ 0x9e37) - 0.5) * jitter;
            let (dx, dy) = (px - x, py - y);
            let d = (dx * dx + dy * dy).sqrt();
            if d < best.f1 {
                best.f2 = best.f1;
                best.f1 = d;
                best.id = hash(wx, wy, s ^ 0x51ed);
                best.dx = dx;
                best.dy = dy;
            } else if d < best.f2 {
                best.f2 = d;
            }
        }
    }
    best
}

pub fn smoothstep(e0: f32, e1: f32, x: f32) -> f32 {
    let t = ((x - e0) / (e1 - e0)).clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

pub fn mix3(a: [f32; 3], b: [f32; 3], t: f32) -> [f32; 3] {
    [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t]
}

pub fn mul3(a: [f32; 3], k: f32) -> [f32; 3] {
    [a[0] * k, a[1] * k, a[2] * k]
}

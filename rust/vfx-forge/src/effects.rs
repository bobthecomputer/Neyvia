//! The effects. Each one returns a "heat" field per frame (0 clear, about 0.5 rim, 1 white-hot core) on a
//! supersampled grid; the sheet cel-bands it afterwards. Timing lives in the frames themselves, the way hand-drawn
//! anime effects are timed: held flashes, snap frames, long dissolves, flicker redraws every other frame.

use std::f32::consts::PI;

#[derive(Clone)]
pub struct Rng(u64);

impl Rng {
    pub fn new(seed: u64) -> Rng {
        Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ 0xD1B5_4A32_D192_ED03)
    }
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }
    pub fn f(&mut self) -> f32 {
        (self.next() >> 40) as f32 / (1u64 << 24) as f32
    }
    pub fn uni(&mut self, lo: f32, hi: f32) -> f32 {
        lo + (hi - lo) * self.f()
    }
    pub fn normal(&mut self, mu: f32, sd: f32) -> f32 {
        let u1 = self.f().max(1e-7);
        let u2 = self.f();
        mu + sd * (-2.0 * u1.ln()).sqrt() * (2.0 * PI * u2).cos()
    }
}

/// The supersampled frame: x, y in -1..1 (y up), radius and angle per pixel, precomputed once per sheet.
pub struct Field {
    pub n: usize,
    pub x: Vec<f32>,
    pub y: Vec<f32>,
    pub r: Vec<f32>,
    pub a: Vec<f32>,
    c: f32,
}

impl Field {
    pub fn new(n: usize) -> Field {
        let c = (n as f32 - 1.0) / 2.0;
        let mut x = Vec::with_capacity(n * n);
        let mut y = Vec::with_capacity(n * n);
        for row in 0..n {
            for col in 0..n {
                x.push((col as f32 - c) / c);
                y.push((c - row as f32) / c);
            }
        }
        let r = x.iter().zip(&y).map(|(a, b)| a.hypot(*b)).collect();
        let a = x.iter().zip(&y).map(|(a, b)| b.atan2(*a)).collect();
        Field { n, x, y, r, a, c }
    }
    pub(crate) fn len(&self) -> usize {
        self.n * self.n
    }
    pub(crate) fn zeros(&self) -> Vec<f32> {
        vec![0.0; self.len()]
    }
    /// Pixel rows/cols covering the square around (x, y) with half-size `h` (frame units).
    pub(crate) fn span(&self, x0: f32, x1: f32, y0: f32, y1: f32) -> (usize, usize, usize, usize) {
        let n = self.n as f32;
        let col = |x: f32| (x * self.c + self.c).clamp(0.0, n - 1.0) as usize;
        let row = |y: f32| (self.c - y * self.c).clamp(0.0, n - 1.0) as usize;
        (row(y1), row(y0), col(x0), col(x1))
    }
    /// Max a capsule (segment p0..p1, half-width w) into `heat`, scaled by `v`, touching only its bounding box.
    pub(crate) fn capsule(&self, heat: &mut [f32], p0: (f32, f32), p1: (f32, f32), w: f32, v: f32) {
        if w <= 0.0 {
            return;
        }
        let (r0, r1, c0, c1) = self.span(p0.0.min(p1.0) - w, p0.0.max(p1.0) + w, p0.1.min(p1.1) - w, p0.1.max(p1.1) + w);
        let (dx, dy) = (p1.0 - p0.0, p1.1 - p0.1);
        let l2 = dx * dx + dy * dy + 1e-9;
        for row in r0..=r1 {
            for col in c0..=c1 {
                let i = row * self.n + col;
                let (px, py) = (self.x[i] - p0.0, self.y[i] - p0.1);
                let u = ((px * dx + py * dy) / l2).clamp(0.0, 1.0);
                let d = (px - u * dx).hypot(py - u * dy);
                let h = (1.0 - d / w).clamp(0.0, 1.0) * v;
                if h > heat[i] {
                    heat[i] = h;
                }
            }
        }
    }
}

/// Smooth value noise on a bilinear lattice, deterministic per seed.
pub struct Noise {
    g: usize,
    lat: Vec<f32>,
    scale: f32,
}

impl Noise {
    pub fn new(seed: u64, scale: f32) -> Noise {
        let g = scale as usize + 2;
        let mut rng = Rng::new(seed);
        Noise { g, lat: (0..g * g).map(|_| rng.f()).collect(), scale }
    }
    pub fn at(&self, x: f32, y: f32) -> f32 {
        let u = ((x + 1.0) / 2.0 * self.scale).clamp(0.0, self.scale);
        let v = ((y + 1.0) / 2.0 * self.scale).clamp(0.0, self.scale);
        let i = (u.floor() as usize).min(self.g - 2);
        let j = (v.floor() as usize).min(self.g - 2);
        let (fu, fv) = (u - i as f32, v - j as f32);
        let (fu, fv) = (fu * fu * (3.0 - 2.0 * fu), fv * fv * (3.0 - 2.0 * fv));
        let l = |jj: usize, ii: usize| self.lat[jj * self.g + ii];
        (l(j, i) * (1.0 - fu) + l(j, i + 1) * fu) * (1.0 - fv) + (l(j + 1, i) * (1.0 - fu) + l(j + 1, i + 1) * fu) * fv
    }
}

pub struct Ctx<'a> {
    pub f: &'a Field,
    pub seed: u64,
}

pub(crate) fn ease_out(t: f32) -> f32 {
    1.0 - (1.0 - t.clamp(0.0, 1.0)).powi(3)
}

pub(crate) fn ease_in(t: f32) -> f32 {
    t.clamp(0.0, 1.0).powf(2.2)
}

pub(crate) fn wrap(a: f32) -> f32 {
    (a + PI).rem_euclid(2.0 * PI) - PI
}

pub type Draw = fn(f32, usize, &Ctx) -> Vec<f32>;

pub struct Effect {
    pub name: &'static str,
    pub draw: Draw,
    pub fps: u32,
    pub role: &'static str,
    pub about: &'static str,
    /// Its own rim and core colours (a power's look), used unless --rim/--core override them.
    pub pal: Option<([f32; 3], [f32; 3])>,
    /// Draw a dark ink outline round every shape (palette index 1), so the effect reads on a pale floor.
    pub ink: bool,
    /// The ink's width as a share of the frame; 0 keeps the default (1/110 of the frame, at least 2 px).
    pub ink_w: f32,
    /// The last frame leads back into the first: frames are timed k/count, not k/(count-1).
    pub looped: bool,
    /// How the game should mount it: "billboard" faces the camera, "floor" lies on the court, "lane" lies on the court
    /// stretched from the caster (bottom of the frame, -y) to the target (top, +y).
    pub face: &'static str,
}

pub(crate) const BASE: Effect = Effect { name: "", draw: charge, fps: 24, role: "", about: "", pal: None, ink: false, ink_w: 0.0, looped: false, face: "billboard" };

pub const EFFECTS: &[Effect] = &[
    Effect { name: "charge", draw: charge, fps: 24, role: "windup", about: "Motes spiral in, a ring closes, the core swells and holds hot: the breath before a deed.", ..BASE },
    Effect { name: "slash", draw: slash, fps: 30, role: "strike", about: "A crescent cut: sweeps on in four frames, holds bright, then thins and shears into streaks.", ..BASE },
    Effect { name: "impact", draw: impact, fps: 30, role: "strike", about: "One white frame, a spiked star snapping out and shrinking to needles, a ring running out.", ..BASE },
    Effect { name: "bolt", draw: bolt, fps: 24, role: "strike", about: "A jagged branching bolt redrawn every other frame (anime flicker), a flash on frame two.", ..BASE },
    Effect { name: "shockring", draw: shockring, fps: 24, role: "aftermath", about: "A fat uneven ground ring running out, eaten from the inside by noise as it thins.", ..BASE },
    Effect { name: "puff", draw: puff, fps: 20, role: "aftermath", about: "Cel smoke: lobes grow, take a hard shadow band, then break into drifting blobs.", ..BASE },
    Effect { name: "sparkle", draw: sparkle, fps: 20, role: "aftermath", about: "Four-point glints that pop in staggered, hold one frame and shrink to a point.", ..BASE },
    Effect { name: "salt", draw: salt, fps: 24, role: "strike", about: "Hexagonal salt crystals flung out, spinning, one facet catching the light.", ..BASE },
    Effect { name: "speedlines", draw: speedlines, fps: 24, role: "windup", about: "Wedge dash lines converging on a clear centre, redrawn each frame.", ..BASE },
];

/// Every effect: the generic set, then the Orb Clash tactic powers (powers.rs), whose looks come from what each does.
pub fn all() -> impl Iterator<Item = &'static Effect> {
    EFFECTS.iter().chain(crate::powers::POWERS.iter())
}

pub fn find(name: &str) -> Option<&'static Effect> {
    all().find(|e| e.name == name)
}

// ---- windup -------------------------------------------------------------------------------------------------------
fn charge(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let f = c.f;
    let mut heat = f.zeros();
    let mut rng = Rng::new(c.seed.wrapping_add(500));
    for _ in 0..22 {
        let theta = rng.uni(0.0, 2.0 * PI);
        let r0 = rng.uni(0.5, 0.82);
        let spin = rng.uni(1.2, 2.6);
        let size = rng.uni(0.016, 0.032);
        let delay = rng.uni(0.0, 0.3);
        let s = ((t - delay) / (1.0 - delay)).clamp(0.0, 1.0);
        if s <= 0.0 {
            continue;
        }
        let rad = r0 * (1.0 - ease_in(s));
        if rad < 0.05 {
            continue; // swallowed by the core
        }
        let ang = theta + spin * s;
        let head = (ang.cos() * rad, ang.sin() * rad);
        let back = rad + 0.06 + 0.22 * s; // the tail trails outward and back along the spiral
        let tail = ((ang - 0.25).cos() * back, (ang - 0.25).sin() * back);
        f.capsule(&mut heat, head, tail, size * (1.0 - 0.4 * s), 0.85);
    }
    let ring_r = 0.78 * (1.0 - ease_in(t)) + 0.1;
    let ring_w = 0.010 + 0.016 * t;
    let core_r = 0.05 + 0.17 * ease_in(t);
    let pulse = if (t * 15.0) as i32 % 2 == 0 { 1.0 } else { 0.85 };
    for i in 0..heat.len() {
        let r = f.r[i];
        let ring = if t < 0.92 { (1.0 - (r - ring_r).abs() / ring_w).clamp(0.0, 1.0) * 0.5 } else { 0.0 };
        let core = (1.0 - r / core_r).clamp(0.0, 1.0).powf(0.45) * (0.55 + 0.45 * t) * pulse;
        heat[i] = heat[i].max(ring).max(core);
    }
    heat
}

fn speedlines(t: f32, k: usize, c: &Ctx) -> Vec<f32> {
    let f = c.f;
    let mut rng = Rng::new(c.seed.wrapping_add(300 + k as u64));
    // Fewer, wedge-shaped lines than a plain spray: each widens outward and ends in a point toward the centre.
    // They end inside the frame's circle so the sheet spins on a particle without showing a square.
    let lines: Vec<(f32, f32, f32, f32)> = (0..24).map(|_| (rng.uni(-PI, PI), rng.uni(0.010, 0.030), rng.uni(0.42, 0.66), rng.uni(0.86, 0.96))).collect();
    let life = 1.0 - ease_in(t) * 0.8;
    (0..f.len())
        .map(|i| {
            let (a, r) = (f.a[i], f.r[i]);
            for &(ang, w, r0, r1) in &lines {
                if r <= r0 || r >= r1 {
                    continue;
                }
                let taper = ((r - r0) / (r1 - r0)).clamp(0.0, 1.0) * ((r1 - r) / 0.04).clamp(0.0, 1.0);
                let d = wrap(a - ang).abs();
                if d < w * taper {
                    return (0.9 - 0.4 * (d / (w * taper))) * life;
                }
            }
            0.0
        })
        .collect()
}

// ---- strike -------------------------------------------------------------------------------------------------------
fn slash(t: f32, k: usize, c: &Ctx) -> Vec<f32> {
    let f = c.f;
    let span = 250.0 * ease_out((t + 0.07) / 0.28);
    let life = if t < 0.42 { 1.0 } else { (1.0 - ease_in((t - 0.42) / 0.58)).max(0.0) };
    let radius = 0.70 + 0.04 * t;
    let nz = Noise::new(c.seed.wrapping_add(k as u64 + 11), 9.0);
    let shear = t >= 0.42;
    let gate = -0.2 + 1.6 * (t - 0.42); // more of the arc gaps out as it dies
    (0..f.len())
        .map(|i| {
            // Degrees swept clockwise from the start angle (200); the leading edge is along = 1.
            let s = (200.0 - f.a[i].to_degrees()).rem_euclid(360.0);
            if span <= 0.0 || s > span {
                return 0.0;
            }
            let along = s / span;
            let thick = (0.035 + 0.22 * (PI * along.powf(1.7)).sin().max(0.0).powf(1.4)) * life;
            let d = (f.r[i] - radius).abs();
            let mut h = (1.0 - d / thick.max(1e-4)).clamp(0.0, 1.0);
            if shear && h > 0.0 && (f.a[i] * 34.0 + nz.at(f.x[i], f.y[i]) * 6.0).sin() <= gate {
                h = 0.0;
            }
            h
        })
        .collect()
}

fn impact(t: f32, k: usize, c: &Ctx) -> Vec<f32> {
    let f = c.f;
    if t < 0.07 {
        return f.r.iter().map(|&r| (1.2 - r * 1.4).clamp(0.0, 1.0).powf(0.6)).collect();
    }
    let s = (t - 0.07) / 0.93;
    let nz = Noise::new(c.seed.wrapping_add(k as u64 * 7 + 3), 4.0);
    let reach = (0.25 + 0.75 * ease_out(s * 2.2)) * (1.0 - 0.35 * s);
    let width = (1.0 - s).powf(1.6);
    let fade = (1.0 - s).powf(0.8);
    let needle = 6.0 + 40.0 * s * s;
    let body = 0.35 * (1.0 - s).powi(2);
    let ring_r = 0.3 + 0.65 * ease_out(s);
    let ring_w = 0.035 * (1.0 - s) + 0.004;
    (0..f.len())
        .map(|i| {
            let (r, a) = (f.r[i], f.a[i]);
            let star = ((a * 9.0 + 0.4).cos() * 0.5 + 0.5).powf(needle); // spikes thin to needles as it dies
            let jitter = nz.at(f.x[i], f.y[i]) * 0.25;
            let h = ((reach * (body + 0.65 * star + jitter * (1.0 - s)) - r) / (0.12 * width + 1e-3)).clamp(0.0, 1.0) * fade;
            let ring = (1.0 - (r - ring_r).abs() / ring_w).clamp(0.0, 1.0) * 0.55 * (1.0 - s);
            h.max(ring)
        })
        .collect()
}

fn bolt_seg(f: &Field, heat: &mut [f32], rng: &mut Rng, p0: (f32, f32), p1: (f32, f32), w: f32, depth: u32) {
    let l = (p1.0 - p0.0).hypot(p1.1 - p0.1);
    if depth == 0 || l < 0.06 {
        f.capsule(heat, p0, p1, w, 1.0);
        return;
    }
    let mid = (((p0.0 + p1.0) / 2.0 + rng.normal(0.0, 0.18) * l).clamp(-0.85, 0.85), ((p0.1 + p1.1) / 2.0 + rng.normal(0.0, 0.18) * l).clamp(-0.86, 0.86));
    bolt_seg(f, heat, rng, p0, mid, w, depth - 1);
    bolt_seg(f, heat, rng, mid, p1, w, depth - 1);
    if depth >= 3 && rng.f() < 0.45 {
        let end = ((mid.0 + rng.normal(0.0, 0.4) * l).clamp(-0.82, 0.82), (mid.1 - rng.uni(0.2, 0.6) * l).max(-0.84));
        bolt_seg(f, heat, rng, mid, end, w * 0.6, depth - 2);
    }
}

fn bolt(t: f32, k: usize, c: &Ctx) -> Vec<f32> {
    let f = c.f;
    let mut rng = Rng::new(c.seed.wrapping_add(1000 + (k / 2) as u64));
    let mut heat = f.zeros();
    let life = 1.0 - ease_in(t);
    let p0 = (rng.normal(0.0, 0.08).clamp(-0.3, 0.3), 0.84);
    let p1 = (rng.normal(0.0, 0.12).clamp(-0.4, 0.4), -0.84);
    bolt_seg(f, &mut heat, &mut rng, p0, p1, 0.05 * life + 0.012, 6);
    let flash = k == 1;
    for i in 0..heat.len() {
        if flash {
            heat[i] = heat[i].max((0.9 - f.r[i]).clamp(0.0, 1.0) * 0.6);
        }
        heat[i] *= 0.4 + 0.6 * life;
    }
    heat
}

fn salt(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let f = c.f;
    let mut heat = f.zeros();
    let mut rng = Rng::new(c.seed.wrapping_add(99));
    let sixth = PI / 6.0;
    for _ in 0..16 {
        let ang = rng.uni(0.0, 2.0 * PI);
        let dist = (0.1 + 0.75 * ease_out(t)) * rng.uni(0.5, 1.0);
        let (cx, cy) = (ang.cos() * dist, ang.sin() * dist - 0.25 * t * t);
        let size = rng.uni(0.05, 0.11) * (1.0 - 0.7 * ease_in(t));
        let spin = rng.uni(-6.0, 6.0) * t;
        let reach = size * 1.2;
        let (r0, r1, c0, c1) = f.span(cx - reach, cx + reach, cy - reach, cy + reach);
        for row in r0..=r1 {
            for col in c0..=c1 {
                let i = row * f.n + col;
                let (px, py) = (f.x[i] - cx, f.y[i] - cy);
                let a = py.atan2(px) - spin;
                let hexr = px.hypot(py) * (((a + sixth).rem_euclid(PI / 3.0)) - sixth).cos() / sixth.cos();
                if hexr < size {
                    let facet = if (a + spin * 0.5).sin() > 0.3 { 1.0 } else { 0.55 };
                    heat[i] = heat[i].max(facet);
                }
            }
        }
    }
    heat
}

// ---- aftermath ----------------------------------------------------------------------------------------------------
fn shockring(t: f32, k: usize, c: &Ctx) -> Vec<f32> {
    let f = c.f;
    let r = 0.12 + 0.84 * ease_out(t);
    let w = 0.16 * (1.0 - t).powf(1.3) + 0.01;
    let lump = Noise::new(c.seed.wrapping_add(k as u64 + 5), 7.0);
    let eat = Noise::new(c.seed.wrapping_add(k as u64 * 3 + 1), 10.0);
    let gate = (0.15 + 0.85 * t.powf(1.5)) * 0.9;
    (0..f.len())
        .map(|i| {
            let (x, y) = (f.x[i], f.y[i]);
            let d = (f.r[i] - r + lump.at(x, y) * 0.12 * (0.5 + t)).abs();
            let h = (1.0 - d / w).clamp(0.0, 1.0).powf(0.7);
            if h <= 0.0 {
                return 0.0;
            }
            h * if eat.at(x, y) > gate { 1.0 } else { 0.25 * (1.0 - t) }
        })
        .collect()
}

fn puff(t: f32, k: usize, c: &Ctx) -> Vec<f32> {
    let f = c.f;
    let mut rng = Rng::new(c.seed.wrapping_add(42));
    let lobes: Vec<(f32, f32, f32)> = (0..6).map(|_| (rng.uni(-0.25, 0.25), rng.uni(-0.2, 0.25), rng.uni(0.28, 0.42))).collect();
    let grow = ease_out(t / 0.35);
    let shrink = 1.0 - 0.5 * (t - 0.6).max(0.0) / 0.4;
    let nz = Noise::new(c.seed.wrapping_add(k as u64 + 21), 8.0);
    let placed: Vec<(f32, f32, f32)> = lobes
        .iter()
        .map(|&(cx, cy, rr)| (cx * (1.0 + t * 0.9), cy + t * 0.25, (rr * (0.3 + 0.7 * grow) * shrink).max(1e-3)))
        .collect();
    (0..f.len())
        .map(|i| {
            let (x, y) = (f.x[i], f.y[i]);
            let mut h = 0.0f32;
            for &(cx, cy, r) in &placed {
                h = h.max((1.0 - (x - cx).hypot(y - cy) / r).clamp(0.0, 1.0));
            }
            if h <= 0.02 {
                return 0.0;
            }
            let shade = if y + 0.25 * x < -0.05 + 0.2 * t { 0.42 } else { 0.62 }; // hard shadow, lit from up-left
            let out = shade + ((h - 0.55) * 3.0).clamp(0.0, 1.0) * (1.0 - t) * 0.35;
            if t > 0.55 && nz.at(x, y) <= (t - 0.55) * 1.6 {
                return 0.0;
            }
            out
        })
        .collect()
}

fn sparkle(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let f = c.f;
    let mut heat = f.zeros();
    let mut rng = Rng::new(c.seed.wrapping_add(7));
    for i in 0..7 {
        let (cx, cy) = (rng.uni(-0.7, 0.7), rng.uni(-0.7, 0.7));
        let scale = rng.uni(0.18, 0.32);
        let s = (t + 0.07 - i as f32 * 0.08) / 0.45;
        if !(0.0..=1.0).contains(&s) {
            continue;
        }
        let size = ease_out(s * 3.0) * (1.0 - ease_in((s - 0.3).max(0.0) / 0.7)) * scale;
        if size <= 1e-4 {
            continue;
        }
        let rs = size.sqrt();
        let (r0, r1, c0, c1) = f.span(cx - size * 1.3, cx + size * 1.3, cy - size * 1.3, cy + size * 1.3);
        for row in r0..=r1 {
            for col in c0..=c1 {
                let j = row * f.n + col;
                let (dx, dy) = ((f.x[j] - cx).abs(), (f.y[j] - cy).abs());
                let star = (1.0 - (dx.sqrt() + dy.sqrt()) / (rs + 1e-4) * 0.9).clamp(0.0, 1.0).powf(0.8);
                heat[j] = heat[j].max(star);
            }
        }
    }
    heat
}

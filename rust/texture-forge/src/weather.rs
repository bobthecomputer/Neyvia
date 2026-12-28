//! Weather: the material's history, run as water on its own height field instead of painted on with noise.
//!
//! Thousands of droplets land, run (down the wall for walls, downhill for floors), pick up dirt off exposed faces and
//! drop it where they slow in recesses (grime), stain the faces they run over below every ledge (streaks), carry
//! rust off iron and leave it as runs underneath, and bloom salt where they finally dry on something porous. Every
//! mask wraps, so the tile stays seamless. Age scales how many droplets have run; the climate how much soot and salt
//! the water carries.

use rayon::prelude::*;

pub struct Climate {
    pub name: &'static str,
    pub soot: f32,
    pub salt: f32,
    pub rain: f32,
}

pub const CLIMATES: &[Climate] = &[
    Climate { name: "sea", soot: 0.35, salt: 1.0, rain: 1.0 },
    Climate { name: "city", soot: 1.0, salt: 0.1, rain: 1.0 },
    Climate { name: "dry", soot: 0.5, salt: 0.3, rain: 0.35 },
    Climate { name: "none", soot: 0.0, salt: 0.0, rain: 0.0 },
];

pub fn climate(name: &str) -> Option<&'static Climate> {
    CLIMATES.iter().find(|c| c.name == name)
}

/// Accumulated history on a coarse grid (n x n): grime, streak, salt, rust run, each 0..1 after normalising.
pub struct Masks {
    pub n: usize,
    pub grime: Vec<f32>,
    pub streak: Vec<f32>,
    pub salt: Vec<f32>,
    pub rust: Vec<f32>,
    pub droplets: usize,
}

impl Masks {
    /// Cubic B-spline, wrapped sample of one mask at tile coordinates: smooth to the second derivative, so a
    /// threshold on it draws organic edges instead of the coarse grid's squares.
    /// All four masks at once (grime, streak, salt, rust): one set of weights and indices instead of four.
    pub fn at4(&self, u: f32, v: f32) -> [f32; 4] {
        let n = self.n as i64;
        let (x, y) = (u * self.n as f32 - 0.5, v * self.n as f32 - 0.5);
        let (x0, y0) = (x.floor(), y.floor());
        let (fx, fy) = (x - x0, y - y0);
        let wts = |t: f32| {
            let t2 = t * t;
            let t3 = t2 * t;
            [(1.0 - t).powi(3) / 6.0, (3.0 * t3 - 6.0 * t2 + 4.0) / 6.0, (-3.0 * t3 + 3.0 * t2 + 3.0 * t + 1.0) / 6.0, t3 / 6.0]
        };
        let (wx, wy) = (wts(fx), wts(fy));
        let (ix, iy) = (x0 as i64, y0 as i64);
        let cols: [usize; 4] = std::array::from_fn(|i| (ix + i as i64 - 1).rem_euclid(n) as usize);
        let mut acc = [0f32; 4];
        for (j, wyj) in wy.iter().enumerate() {
            let row = (iy + j as i64 - 1).rem_euclid(n) as usize * self.n;
            for (i, wxi) in wx.iter().enumerate() {
                let k = row + cols[i];
                let w = wxi * wyj;
                acc[0] += self.grime[k] * w;
                acc[1] += self.streak[k] * w;
                acc[2] += self.salt[k] * w;
                acc[3] += self.rust[k] * w;
            }
        }
        acc
    }

    #[allow(dead_code)]
    pub fn at(&self, m: &[f32], u: f32, v: f32) -> f32 {
        let n = self.n as i64;
        let (x, y) = (u * self.n as f32 - 0.5, v * self.n as f32 - 0.5);
        let (x0, y0) = (x.floor(), y.floor());
        let (fx, fy) = (x - x0, y - y0);
        let wts = |t: f32| {
            let t2 = t * t;
            let t3 = t2 * t;
            [(1.0 - t).powi(3) / 6.0, (3.0 * t3 - 6.0 * t2 + 4.0) / 6.0, (-3.0 * t3 + 3.0 * t2 + 3.0 * t + 1.0) / 6.0, t3 / 6.0]
        };
        let (wx, wy) = (wts(fx), wts(fy));
        let (ix, iy) = (x0 as i64, y0 as i64);
        let mut acc = 0.0;
        for (j, wyj) in wy.iter().enumerate() {
            let row = (iy + j as i64 - 1).rem_euclid(n) as usize * self.n;
            let mut r = 0.0;
            for (i, wxi) in wx.iter().enumerate() {
                r += m[row + (ix + i as i64 - 1).rem_euclid(n) as usize] * wxi;
            }
            acc += r * wyj;
        }
        acc
    }
}

struct Grid<'a> {
    n: usize,
    h: &'a [f32],
}

impl Grid<'_> {
    fn idx(&self, x: f32, y: f32) -> usize {
        let n = self.n as i64;
        ((y as i64).rem_euclid(n) * n + (x as i64).rem_euclid(n)) as usize
    }
    /// Height and gradient (per cell), bilinear and wrapped.
    fn sample(&self, x: f32, y: f32) -> (f32, f32, f32) {
        let n = self.n as i64;
        let (x0, y0) = (x.floor(), y.floor());
        let (fx, fy) = (x - x0, y - y0);
        let w = |a: f32| (a as i64).rem_euclid(n) as usize;
        let (i0, i1, j0, j1) = (w(x0), w(x0 + 1.0), w(y0), w(y0 + 1.0));
        let g = |i: usize, j: usize| self.h[j * self.n + i];
        let (a, b, c, d) = (g(i0, j0), g(i1, j0), g(i0, j1), g(i1, j1));
        let h = (a + (b - a) * fx) + ((c + (d - c) * fx) - (a + (b - a) * fx)) * fy;
        let gx = (b - a) * (1.0 - fy) + (d - c) * fy;
        let gy = (c - a) * (1.0 - fx) + (d - b) * fx;
        (h, gx, gy)
    }
}

/// Run the history. `height`, `porous`, `iron` are n x n grids; `wall` sends water down the image.
pub fn run(n: usize, height: &[f32], porous: &[f32], iron: &[f32], wall: bool, age: f32, c: &Climate, seed: u32) -> Masks {
    let cells = n * n;
    let droplets = ((cells as f32) * 0.6 * (age / 25.0).clamp(0.0, 4.0) * c.rain) as usize;
    let grid = Grid { n, h: height };
    let chunks = rayon::current_num_threads().clamp(1, 8);
    let per = droplets.div_ceil(chunks.max(1));
    // Height is 0..1 across the whole tile; in cell steps a 1-cell move sees tiny drops, so slopes are scaled up.
    let slope_k = n as f32 * 0.9;
    let (gx_bias, gy_bias) = if wall { (0.0f32, 1.0f32) } else { (0.0, 0.0) };
    // On a wall most water does not land evenly: it comes off whatever is above (a sill, a gutter seam, a ledge) in a
    // few runs. Those runs, wrapped through the tile, are what make old walls read as old.
    let mut sst = (seed as u64).wrapping_mul(0x2545_F491_4F6C_DD1D) | 1;
    let mut srand = move || {
        sst ^= sst << 13;
        sst ^= sst >> 7;
        sst ^= sst << 17;
        (sst >> 40) as f32 / 16_777_216.0
    };
    let sources: Vec<(f32, f32)> = (0..9).map(|_| (srand() * n as f32, (0.004 + 0.02 * srand()) * n as f32)).collect();
    let sums = (0..chunks)
        .into_par_iter()
        .map(|ch| {
            let mut grime = vec![0f32; cells];
            let mut streak = vec![0f32; cells];
            let mut salt = vec![0f32; cells];
            let mut rust = vec![0f32; cells];
            let mut st = (seed as u64) ^ ((ch as u64 + 1) * 0x9E37_79B9_7F4A_7C15);
            let mut rand = move || {
                st ^= st << 13;
                st ^= st >> 7;
                st ^= st << 17;
                (st >> 40) as f32 / 16_777_216.0
            };
            for _ in 0..per {
                let (mut x, mut y) = (rand() * n as f32, rand() * n as f32);
                if wall && rand() < 0.6 {
                    let (sx, sw) = sources[((rand() * sources.len() as f32) as usize).min(sources.len() - 1)];
                    x = sx + (rand() - 0.5) * sw;
                }
                let (mut dx, mut dy) = (0.0f32, 0.0f32);
                let (mut speed, mut water, mut sed, mut carried_rust) = (1.0f32, 1.0f32, 0.0f32, 0.0f32);
                for _ in 0..80 {
                    let (h, gx, gy) = grid.sample(x, y);
                    let (mut nx, mut ny) = (-gx * slope_k + gx_bias, -gy * slope_k + gy_bias);
                    if wall {
                        // Water on a wall wanders: surface tension, grit and wind push each run a little sideways.
                        nx += (rand() - 0.5) * 0.9;
                    }
                    if !wall && nx.abs() + ny.abs() < 1e-4 {
                        nx = rand() - 0.5;
                        ny = rand() - 0.5;
                    }
                    let inertia = 0.35;
                    dx = dx * inertia + nx * (1.0 - inertia);
                    dy = dy * inertia + ny * (1.0 - inertia);
                    let len = dx.hypot(dy);
                    if len < 1e-5 {
                        break;
                    }
                    dx /= len;
                    dy /= len;
                    let (x2, y2) = (x + dx, y + dy);
                    let (h2, _, _) = grid.sample(x2, y2);
                    let dh = (h2 - h) * slope_k * 0.05;
                    let i = grid.idx(x, y);
                    if dh > 0.0 {
                        // Climbing out of a recess: it fills, drops what it carries, slows.
                        let dep = sed.min(dh);
                        grime[i] += dep;
                        sed -= dep;
                        speed *= 0.5;
                    } else {
                        let cap = (-dh).max(0.004) * speed * water * 4.0;
                        if sed > cap {
                            let dep = (sed - cap) * 0.3;
                            grime[i] += dep;
                            sed -= dep;
                        } else {
                            sed += (cap - sed) * 0.1 * (1.0 - porous[i] * 0.3);
                        }
                    }
                    speed = (speed * speed - dh * 4.0).max(0.01).sqrt().min(4.0);
                    streak[i] += water * (0.03 + sed * 6.0);
                    carried_rust = (carried_rust + iron[i] * 0.25).min(1.0);
                    if iron[i] < 0.5 {
                        rust[i] += carried_rust * water * 0.12;
                    }
                    carried_rust *= 0.97;
                    let before = water;
                    water *= 0.965 - 0.01 * porous[i];
                    // What evaporates where the water is slow leaves its salt behind on whatever drinks it.
                    salt[i] += (before - water) * porous[i] / (0.5 + speed);
                    x = x2;
                    y = y2;
                    if water < 0.06 {
                        break;
                    }
                }
                // What is still carried settles where the drop died, spread over its neighbours, not one hot cell.
                for (ox, oy, k) in [(0.0f32, 0.0f32, 0.4f32), (1.0, 0.0, 0.15), (-1.0, 0.0, 0.15), (0.0, 1.0, 0.15), (0.0, -1.0, 0.15)] {
                    let i = grid.idx(x + ox, y + oy);
                    grime[i] += sed * 0.5 * k;
                    salt[i] += water * porous[i] * 0.25 * k;
                }
            }
            (grime, streak, salt, rust)
        })
        .reduce(
            || (vec![0f32; cells], vec![0f32; cells], vec![0f32; cells], vec![0f32; cells]),
            |mut a, b| {
                for k in 0..cells {
                    a.0[k] += b.0[k];
                    a.1[k] += b.1[k];
                    a.2[k] += b.2[k];
                    a.3[k] += b.3[k];
                }
                a
            },
        );
    let (mut grime, mut streak, mut salt, mut rust) = sums;
    // Salt blooms as a crust, not as dots: it gets a wider spread than the stains.
    // Three box passes make a near-Gaussian: one box pass turns every lone deposit into a visible square.
    for (m, r) in [(&mut grime, 1), (&mut streak, (n / 512).max(1)), (&mut salt, (n / 400).max(1)), (&mut rust, 1)] {
        for _ in 0..3 {
            blur(m, n, r);
        }
        normalise(m);
    }
    Masks { n, grime, streak, salt, rust, droplets }
}

/// Wrapped box blur, radius r, separable.
pub fn blur(m: &mut [f32], n: usize, r: usize) {
    if r == 0 {
        return;
    }
    let mut tmp = vec![0f32; m.len()];
    let k = (2 * r + 1) as f32;
    tmp.par_chunks_mut(n).enumerate().for_each(|(y, row)| {
        let src = &m[y * n..(y + 1) * n];
        let mut acc: f32 = (0..=2 * r).map(|d| src[(d + n - r) % n]).sum();
        for x in 0..n {
            row[x] = acc / k;
            acc += src[(x + r + 1) % n] - src[(x + n - r) % n];
        }
    });
    let cols: Vec<Vec<f32>> = (0..n)
        .into_par_iter()
        .map(|x| {
            let mut out = vec![0f32; n];
            let mut acc: f32 = (0..=2 * r).map(|d| tmp[((d + n - r) % n) * n + x]).sum();
            for y in 0..n {
                out[y] = acc / k;
                acc += tmp[((y + r + 1) % n) * n + x] - tmp[((y + n - r) % n) * n + x];
            }
            out
        })
        .collect();
    for (x, col) in cols.into_iter().enumerate() {
        for y in 0..n {
            m[y * n + x] = col[y];
        }
    }
}

/// Keep what stands above the usual and scale so the 98th percentile is 1, compressing the top softly: a mask that
/// is everywhere is no mark at all, and a few hot cells must not set the whole range.
fn normalise(m: &mut [f32]) {
    let mut s: Vec<f32> = m.iter().copied().filter(|v| *v > 0.0).collect();
    if s.is_empty() {
        return;
    }
    let len = s.len();
    let mid = *s.select_nth_unstable_by(len / 2, |a, b| a.total_cmp(b)).1;
    let k = ((len as f32 * 0.98) as usize).min(len - 1);
    let p = *s.select_nth_unstable_by(k, |a, b| a.total_cmp(b)).1;
    let floor = mid * 0.7;
    let span = (p - floor).max(1e-6);
    for v in m.iter_mut() {
        let x = (*v - floor).max(0.0) / span;
        *v = 1.0 - (-2.2 * x).exp();
    }
}

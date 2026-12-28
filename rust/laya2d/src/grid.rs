//! Fake-pixel grid finder (game_art._period, _fit, grid, fake_pixel): colour-change profiles, autocorrelation, then a
//! fractional period and phase per axis that put grid lines on the change peaks.

use crate::img::{pyround, Img};
use crate::measure::colours;
use std::collections::HashMap;

/// numpy.arange for floats: len = ceil((stop-start)/step), values start + i*((start+step)-start).
fn arange(start: f64, stop: f64, step: f64) -> Vec<f64> {
    let n = ((stop - start) / step).ceil();
    if !(n > 0.0) {
        return Vec::new();
    }
    let n = n as usize;
    let d = (start + step) - start;
    (0..n).map(|i| if i == 1 { start + step } else { start + i as f64 * d }).collect()
}

/// scipy uniform_filter1d(x, size) with mode 'reflect' (d c b a | a b c d | d c b a), odd size.
fn uniform(x: &[f64], size: usize) -> Vec<f64> {
    let n = x.len() as i64;
    let half = (size / 2) as i64;
    let at = |i: i64| {
        let p = 2 * n;
        let mut j = i.rem_euclid(p);
        if j >= n { j = p - 1 - j; }
        x[j as usize]
    };
    (0..n)
        .map(|i| (i - half..=i + half).map(at).sum::<f64>() / size as f64)
        .collect()
}

fn mean_at(profile: &[f64], period: f64, phase: f64) -> Option<f64> {
    let n = profile.len();
    let count = (n as f64 / period + 1.0).ceil() as usize;
    let (mut s, mut c) = (0f64, 0usize);
    for k in 0..count {
        let idx = (phase + k as f64 * period).round_ties_even();
        if idx >= 0.0 && (idx as usize) < n {
            s += profile[idx as usize];
            c += 1;
        }
    }
    if c > 0 { Some(s / c as f64) } else { None }
}

/// game_art._period: (period, phase, strength) of fake pixels along one axis, zeros when none.
fn period(profile: &[f64]) -> (f64, f64, f64) {
    let (low, high0) = (3usize, 80usize);
    let n = profile.len();
    if n < 4 * low {
        return (0.0, 0.0, 0.0);
    }
    let base = uniform(profile, 31);
    let p: Vec<f64> = profile.iter().zip(&base).map(|(a, b)| (a - b).max(0.0)).collect();
    if p.iter().cloned().fold(f64::NEG_INFINITY, f64::max) <= 0.0 {
        return (0.0, 0.0, 0.0);
    }
    let high = high0.min(n / 4);
    if high <= low {
        return (0.0, 0.0, 0.0);
    }
    let ac_at = |k: usize| (0..n - k).map(|i| p[i] * p[i + k]).sum::<f64>();
    let a0 = ac_at(0) + 1e-9;
    let ac: Vec<f64> = (0..=high + 1).map(|k| if k < n { ac_at(k) / a0 } else { 0.0 }).collect();
    let seg = &ac[low..=high];
    let peaks: Vec<usize> = (1..seg.len().saturating_sub(1))
        .filter(|&i| seg[i] >= seg[i - 1] && seg[i] >= seg[i + 1])
        .map(|i| i + low)
        .collect();
    if peaks.is_empty() {
        return (0.0, 0.0, 0.0);
    }
    let top = peaks.iter().map(|&i| ac[i]).fold(f64::NEG_INFINITY, f64::max);
    let lag = *peaks.iter().find(|&&i| ac[i] >= 0.6 * top).unwrap();
    let smooth = uniform(&p, 3);
    let mut best = (-1.0f64, lag as f64, 0.0f64);
    let pers = arange(lag as f64 - 0.6, lag as f64 + 0.61, 0.05);
    for (per, (score, phase)) in pers.iter().zip(par_map(&pers, pers.len() * n, |&per| fit(&smooth, per))) {
        if score > best.0 {
            best = (score, *per, phase);
        }
    }
    (best.1, best.2, ac[lag])
}

/// Map `f` over `items`, results in input order (the searches keep the first best, as numpy does). Threads only when
/// the search is big (`work` = items x profile length): a small one finishes before threads would even start.
fn par_map<T: Sync, R: Send + Default + Clone>(items: &[T], work: usize, f: impl Fn(&T) -> R + Sync) -> Vec<R> {
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get()).min(8).min(items.len().max(1));
    if threads <= 1 || work < 400_000 {
        return items.iter().map(&f).collect();
    }
    let mut out = vec![R::default(); items.len()];
    let chunk = items.len().div_ceil(threads);
    std::thread::scope(|sc| {
        for (src, dst) in items.chunks(chunk).zip(out.chunks_mut(chunk)) {
            let f = &f;
            sc.spawn(move || {
                for (s, d) in src.iter().zip(dst.iter_mut()) {
                    *d = f(s);
                }
            });
        }
    });
    out
}

fn fit(profile: &[f64], per: f64) -> (f64, f64) {
    let mut best = (-1.0f64, 0.0f64);
    for phase in arange(0.0, per, 0.25) {
        let score = mean_at(profile, per, phase).unwrap_or(0.0);
        if score > best.0 {
            best = (score, phase);
        }
    }
    best
}

pub struct Grid {
    pub x: (f64, f64, f64),
    pub y: (f64, f64, f64),
}

/// game_art.grid: one square period fitted on both change profiles together, a phase per axis.
pub fn grid(img: &Img) -> Grid {
    let (w, h) = (img.w, img.h);
    let f = |i: usize| -> [f64; 4] { let p = img.px[i]; [p[0] as f64, p[1] as f64, p[2] as f64, p[3] as f64] };
    let diff = |a: [f64; 4], b: [f64; 4]| (0..4).map(|c| (a[c] - b[c]).abs()).sum::<f64>();
    let mut px = vec![0f64; w.saturating_sub(1)];
    let mut py = vec![0f64; h.saturating_sub(1)];
    for y in 0..h {
        for x in 0..w {
            let here = f(y * w + x);
            if x + 1 < w { px[x] += diff(here, f(y * w + x + 1)); }
            if y + 1 < h { py[y] += diff(here, f((y + 1) * w + x)); }
        }
    }
    px.iter_mut().for_each(|v| *v /= h as f64);
    py.iter_mut().for_each(|v| *v /= w as f64);
    let (gx, gy) = (period(&px), period(&py));
    if gx.0 < 2.0 || gy.0 < 2.0 {
        return Grid { x: gx, y: gy };
    }
    let prof: Vec<Vec<f64>> = [&px, &py]
        .iter()
        .map(|p| {
            let base = uniform(p, 31);
            let q: Vec<f64> = p.iter().zip(&base).map(|(a, b)| (a - b).max(0.0)).collect();
            let q = uniform(&q, 3);
            let m = q.iter().sum::<f64>() / q.len() as f64 + 1e-9;
            q.into_iter().map(|v| v / m).collect()
        })
        .collect();
    let mut best = (-1.0f64, 0.0f64, 0.0f64, 0.0f64);
    let pers = arange(gx.0.min(gy.0) - 0.8, gx.0.max(gy.0) + 0.81, 0.05);
    let fits = par_map(&pers, pers.len() * (px.len() + py.len()), |&per| (fit(&prof[0], per), fit(&prof[1], per)));
    for (per, ((sx, phx), (sy, phy))) in pers.iter().zip(fits) {
        if sx + sy > best.0 {
            best = (sx + sy, *per, phx, phy);
        }
    }
    Grid { x: (best.1, best.2, gx.2), y: (best.1, best.3, gy.2) }
}

/// The colours across or down the picture, clear pixels as one: (pixels in a line, lines, the pixel at i in line j).
fn along(img: &Img, across: bool) -> (usize, usize, impl Fn(usize, usize) -> [u8; 4] + '_) {
    let (n, m) = if across { (img.w, img.h) } else { (img.h, img.w) };
    (n, m, move |i: usize, j: usize| {
        let p = img.px[if across { j * img.w + i } else { i * img.w + j }];
        if p[3] == 0 { [0; 4] } else { p }
    })
}

/// game_art.whole_grid: every colour change lies on one whole-number grid, so the art was enlarged without smoothing.
fn whole_grid(img: &Img) -> Option<Grid> {
    let lines = [true, false].map(|across| {
        let (n, m, at) = along(img, across);
        let mut count = vec![0usize; n - 1];
        for j in 0..m {
            for i in 0..n - 1 { count[i] += (at(i, j) != at(i + 1, j)) as usize; }
        }
        count
    });
    let at = [0, 1].map(|a| (0..lines[a].len()).filter(|&i| lines[a][i] > 0).collect::<Vec<_>>());
    if at[0].len().min(at[1].len()) < 6 { return None; }
    let gcd = |mut a: usize, mut b: usize| { while b > 0 { (a, b) = (b, a % b); } a };
    let step = at[0].windows(2).chain(at[1].windows(2)).fold(0, |g, v| gcd(g, v[1] - v[0]));
    let axis = |step: usize, phase: usize| (step as f64, phase as f64, 1.0);
    if step > 1 { return Some(Grid { x: axis(step, at[0][0] % step), y: axis(step, at[1][0] % step) }); }
    if img.w.max(img.h) <= 256 { return None; }
    for step in (2..=80).rev() {
        let phase = [0, 1].map(|a| {
            let n = &lines[a];
            let on = |p: usize| n.iter().skip(p).step_by(step).sum::<usize>();
            let best = (0..step).rev().max_by_key(|&p| on(p)).unwrap();  // the first of the best, as Python's max
            let beside = n.iter().enumerate().filter(|(i, _)| i % step != best).map(|(_, &v)| v).max().unwrap_or(0);
            let total = n.iter().sum::<usize>();
            (beside <= 2 && (total - on(best)) as f64 <= 0.06 * total as f64).then_some(best)
        });
        if let [Some(x), Some(y)] = phase { return Some(Grid { x: axis(step, x), y: axis(step, y) }); }
    }
    None
}

/// game_art.off_blocks: how much changes inside the blocks of a grid, against the step from block to block.
fn off_blocks(img: &Img, g: &Grid) -> f64 {
    // per axis: the pixels in the middle half of a block, the centre each belongs to, and all the centres
    let axis = |n: usize, (size, phase, _): (f64, f64, f64)| {
        let place = |i: usize| (i as f64 - phase - 0.5) / size;
        let first = place(0).floor();
        let count = (place(n - 1).floor() - first) as usize + 1;
        let centres: Vec<usize> = (0..count)
            .map(|k| (phase + 0.5 + (first + k as f64 + 0.5) * size).round_ties_even().clamp(0.0, (n - 1) as f64) as usize).collect();
        let inner: Vec<(usize, usize)> = (0..n).filter(|&i| (place(i) - place(i).floor() - 0.5).abs() < 0.25)
            .map(|i| (i, centres[(place(i).floor() - first) as usize])).collect();
        (inner, centres)
    };
    let ((ys, rows), (xs, columns)) = (axis(img.h, g.y), axis(img.w, g.x));
    let gap = |a: (usize, usize), b: (usize, usize)| {
        let at = |(y, x): (usize, usize)| { let p = img.px[y * img.w + x]; if p[3] == 0 { [0; 4] } else { p } };
        at(a).iter().zip(at(b)).map(|(&p, q)| p.abs_diff(q) as u64).sum::<u64>()
    };
    let (r, c) = (rows.len(), columns.len());
    let step = if r.min(c) > 1 {
        let down: u64 = rows.windows(2).map(|y| columns.iter().map(|&x| gap((y[0], x), (y[1], x))).sum::<u64>()).sum();
        let along: u64 = rows.iter().map(|&y| columns.windows(2).map(|x| gap((y, x[0]), (y, x[1]))).sum::<u64>()).sum();
        (down as f64 / ((r - 1) * c * 4) as f64 + along as f64 / (r * (c - 1) * 4) as f64) / 2.0
    } else { 0.0 };
    let inside: u64 = ys.iter().map(|&(y, cy)| xs.iter().map(|&(x, cx)| gap((y, x), (cy, cx))).sum::<u64>()).sum();
    inside as f64 / (ys.len() * xs.len() * 4) as f64 / step.max(1e-3)
}

/// game_art.own_size: whether art over 256 px is pixel art at its own size; None when it cannot be told.
pub fn own_size(img: &Img) -> Option<bool> {
    if img.px.iter().any(|p| p[3] > 0 && p[3] < 255) || colours(img) > 256 { return Some(false); }
    let (mut changes, mut blends, mut least) = (0usize, 0usize, usize::MAX);
    let mut shades: HashMap<[u8; 4], (usize, usize)> = HashMap::new();  // beside a near shade, beside any
    for across in [true, false] {
        let (n, m, at) = along(img, across);
        let every = 1.max(m / 1024);
        let mut moved = vec![false; n - 1];
        for j in 0..m {
            for i in 0..n - 1 {
                let (l, own) = (at(i, j), at(i + 1, j));
                if l == own { continue; }
                moved[i] = true;
                changes += 1;
                if j % every == 0 {
                    let near = (0..4).all(|c| l[c].abs_diff(own[c]) <= 16) as usize;
                    for shade in [l, own] {
                        let s = shades.entry(shade).or_default();
                        *s = (s.0 + near, s.1 + 1);
                    }
                }
                if i + 2 < n && own != at(i + 2, j) {
                    let r = at(i + 2, j);
                    blends += (l[3] > 0 && r[3] > 0 && (0..4).all(|c| own[c] >= l[c].min(r[c]) && own[c] <= l[c].max(r[c]))) as usize;
                }
            }
        }
        least = least.min(moved.split(|&v| !v).map(<[bool]>::len).max().unwrap_or(0));
    }
    if changes == 0 || blends as f64 >= 0.3 * changes as f64 { return Some(false); }
    let share = shades.values().filter(|s| 2 * s.0 >= s.1).count() as f64 / shades.len() as f64;
    if share >= 0.25 { return if share >= 0.5 && shades.len() > 64 { Some(false) } else { None }; }
    if least >= 12 { Some(true) } else { None }
}

/// game_art.fake_pixel: (block size or 0, its grid).
pub fn fake_pixel(img: &Img, own: Option<bool>) -> (f64, Option<Grid>) {
    let found = whole_grid(img).or_else(|| {
        if own != Some(false) || img.w.max(img.h) <= 256 { return None; }
        let g = grid(img);
        let limit = if colours(img) > 256 { 0.8 } else { 0.1 };
        (g.x.0.min(g.y.0) >= 2.0 && g.x.2.min(g.y.2) >= 0.25 && off_blocks(img, &g) < limit).then_some(g)
    });
    (found.as_ref().map_or(0.0, |g| pyround((g.x.0 + g.y.0) / 2.0, 2)), found)
}

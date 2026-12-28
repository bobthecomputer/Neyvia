//! Orb Clash tactic powers, one look per mechanic (Sim.POWERS): nothing here is a recoloured generic burst.
//!
//!   railstance  FLOOR NAIL   iron nails punched up along a scored line, a slug fired down it that splits the court under the target
//!   tellcatch   TELL CATCH   a hand snatches the wind-up halo off the orb's head and leaves its print
//!   inward      FUNNEL RING  a drain on the court: log-spiral grooves turning inward; the shoved orb wrung round in a spiral
//!   sparepart   SPARE RIND   a peel shell curls up out of the floor; it wraps the orb that hits it, cinches, bursts off
//!   cutframe    CUT FRAME    the orb's last frame torn out of the film where it stood, spliced in where it lands
//!   redrent     RED RENT     jaws take a bite out of the orb (the price); the paid swing bites back, tooth marks and coins
//!   fuseprint   FUSE PRINT   a fingerprint whose ridges are a fuse: lit ridge by ridge, armed, then blown out
//!
//! Frames are drawn on the -1..1 square, y up. "lane" sheets run from the caster (y = -0.86) to the target (y = +0.86)
//! and may be stretched along y by the game; "floor" sheets lie flat on the court; "billboard" sheets face the camera.
//! Every power sheet is inked, so it reads on Orb Clash's pale lavender court.

use crate::effects::{ease_in, ease_out, wrap, Ctx, Effect, Noise, Rng, BASE};
use std::f32::consts::PI;

const TAU: f32 = 2.0 * PI;

const NAIL: ([f32; 3], [f32; 3]) = ([1.0, 0.50, 0.10], [1.0, 0.96, 0.80]);
const TELL: ([f32; 3], [f32; 3]) = ([0.45, 0.36, 1.0], [0.92, 0.96, 1.0]);
const FUNNEL: ([f32; 3], [f32; 3]) = ([0.08, 0.78, 0.62], [0.86, 1.0, 0.90]);
const RIND: ([f32; 3], [f32; 3]) = ([0.88, 0.74, 0.08], [1.0, 0.98, 0.78]);
const CUT: ([f32; 3], [f32; 3]) = ([0.18, 0.70, 1.0], [0.92, 1.0, 1.0]);
const RENT: ([f32; 3], [f32; 3]) = ([0.90, 0.10, 0.24], [1.0, 0.86, 0.80]);
const FUSE: ([f32; 3], [f32; 3]) = ([0.84, 0.22, 0.95], [1.0, 0.90, 0.55]);

macro_rules! fx {
    ($name:expr, $draw:expr, $fps:expr, $role:expr, $pal:expr, $face:expr, $looped:expr, $about:expr) => {
        Effect { name: $name, draw: $draw, fps: $fps, role: $role, about: $about, pal: Some($pal), ink: true, looped: $looped, face: $face, ..BASE }
    };
}

pub const POWERS: &[Effect] = &[
    fx!("nail_rails", nail_rails, 24, "windup", NAIL, "lane", false, "FLOOR NAIL brace: a line is scored down the lane through a row of seven nails punched up out of the court (the game raises the nails as lit iron parts), then a charge runs the line to the target."),
    fx!("nail_hole", nail_hole, 24, "strike", NAIL, "floor", false, "FLOOR NAIL punch, under each nail: one white frame of shattered floor, a broken lip round the hole, cracks running out and a dust puff; hold the last frame."),
    fx!("nail_beam", nail_beam, 30, "strike", NAIL, "lane", false, "FLOOR NAIL beam: a white slug shoots up the scored line behind chevron shocks, striking sparks off each nail, the beam necks and breaks."),
    fx!("nail_crack", nail_crack, 20, "strike", NAIL, "floor", false, "FLOOR NAIL hit, under the target: the court splits radially from under the orb, white-hot seams cooling, a crushed ring round it, chips flung out."),
    fx!("nail_cancel", nail_cancel, 24, "aftermath", NAIL, "lane", false, "FLOOR NAIL cancelled: the nails are yanked back into the court with a white snap and a puff of dust each; the scored line cracks and its pieces skid apart."),
    // a wide ink line: from the battle camera a thin one vanished and the hand read as a flat sticker
    Effect { ink_w: 1.0 / 52.0, ..fx!("tell_grab", tell_grab, 30, "strike", TELL, "billboard", false, "TELL CATCH: an inked, shaded hand drops on the halo over the target's head, snaps shut on it (the halo crushes out between its fingers), yanks away going see-through and leaves its print glowing on the orb.") },
    fx!("funnel_ring", funnel_ring, 20, "field", FUNNEL, "floor", true, "FUNNEL RING (loop): a drain on the court, a raised lip and six log-spiral grooves whose dashes run inward."),
    fx!("funnel_skid", funnel_skid, 24, "aftermath", FUNNEL, "lane", false, "FUNNEL RING bend: twin skid marks curve from the shoved orb into the ring's centre, grit thrown off the outside of the turn."),
    fx!("funnel_twist", funnel_twist, 24, "strike", FUNNEL, "floor", false, "FUNNEL RING bend hit, round the dragged orb: three spiral streaks wind in round its base, a thin ring spins at its foot, grit slung off the turn."),
    fx!("rind_grow", rind_grow, 24, "summon", RIND, "billboard", false, "SPARE RIND summon: five peel segments curl up out of the floor and close into a pored shell; hold the last frame."),
    fx!("rind_wrap", rind_wrap, 30, "strike", RIND, "billboard", false, "SPARE RIND catch: the rind's segments slap round the orb that hit it and cinch tight, pores bulging, then split and spring off with a spray of juice."),
    fx!("cut_tear", cut_tear, 30, "strike", CUT, "billboard", false, "CUT FRAME origin: the orb's last frame snaps up as a sprocketed film cell, tears on a zigzag and the halves fall, edges burning."),
    fx!("cut_splice", cut_splice, 30, "strike", CUT, "billboard", false, "CUT FRAME landing: two film halves slam together on the orb, a white splice bar, the cell border blows outward."),
    fx!("rent_bite", rent_bite, 30, "windup", RENT, "billboard", false, "RED RENT pay: two jaws of teeth close on the orb, a crescent of it is torn off on a perforated line and drips away."),
    fx!("rent_swing", rent_swing, 30, "strike", RENT, "billboard", false, "RED RENT swing: a heavy crescent with a ticket's perforated inner edge sweeps round the target, two rows of tooth marks punch into its edge, red drips as it shears (the game sprays red coins)."),
    fx!("fuse_arm", fuse_arm, 24, "windup", FUSE, "floor", false, "FUSE PRINT mark: a fingerprint stamps down dim and a spark burns along its ridges, outside in, until the whorl is lit."),
    fx!("fuse_armed", fuse_armed, 20, "field", FUSE, "floor", true, "FUSE PRINT armed (loop): the lit whorl with a pulse running in along the ridges to a beating core."),
    fx!("fuse_burst", fuse_burst, 30, "strike", FUSE, "floor", false, "FUSE PRINT burst: the ridges blow outward as broken rings at their own speeds behind a white core flash."),
    fx!("fuse_fade", fuse_fade, 20, "aftermath", FUSE, "floor", false, "FUSE PRINT fizzle: the unlit print smears sideways and crumbles away."),
];

// ---- shape kit -------------------------------------------------------------------------------------------------------
/// Distance from p to the segment a..b, and where along it (0..1) the nearest point is.
fn seg(px: f32, py: f32, ax: f32, ay: f32, bx: f32, by: f32) -> (f32, f32) {
    let (dx, dy) = (bx - ax, by - ay);
    let u = (((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy + 1e-9)).clamp(0.0, 1.0);
    ((px - ax - u * dx).hypot(py - ay - u * dy), u)
}

/// Solid coverage of a shape at signed distance d (negative inside), anti-aliased over a few pixels.
fn cover(d: f32) -> f32 {
    (0.5 - d / 0.012).clamp(0.0, 1.0)
}

fn smooth(a: f32, b: f32, x: f32) -> f32 {
    let t = ((x - a) / (b - a)).clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

fn rot(x: f32, y: f32, a: f32) -> (f32, f32) {
    let (s, c) = a.sin_cos();
    (x * c - y * s, x * s + y * c)
}

/// A teardrop: a ball of radius r at (cx, cy) with a tail of length `tail` pointing back along (vx, vy).
#[allow(clippy::too_many_arguments)]
fn drop(px: f32, py: f32, cx: f32, cy: f32, r: f32, vx: f32, vy: f32, tail: f32) -> f32 {
    let l = vx.hypot(vy).max(1e-4);
    let (tx, ty) = (cx - vx / l * tail, cy - vy / l * tail);
    let (d, u) = seg(px, py, cx, cy, tx, ty);
    d - r * (1.0 - u).powf(0.8)
}

fn each(c: &Ctx, mut h: impl FnMut(f32, f32, f32, f32) -> f32) -> Vec<f32> {
    let f = c.f;
    (0..f.len()).map(|i| h(f.x[i], f.y[i], f.r[i], f.a[i])).collect()
}

// ---- FLOOR NAIL -------------------------------------------------------------------------------------------------------
// The brace punches a row of iron nails up out of the court along the lane; the game raises them as real lit parts
// (kit/Vfx/PowerProps.luau). These sheets draw what the court does round them: a scored guide line through the nails,
// a punched hole with cracks and a dust puff under each nail (nail_hole, a floor sheet the game lays at every nail, so it
// stays round however long the lane is), the charge running the line, the slug, and the radial split where the slug
// drives into the target (nail_crack).
const LANE0: f32 = -0.86;
const LANE1: f32 = 0.86;
/// Nails in the row; nail_x / nail_y / nail_pop are the same numbers as PowerProps.nail in the game.
const NAILS: usize = 7;
/// The lane sheet is about this much longer than wide in the court; puffs drawn on it are squashed to stay round.
const LANE_ASPECT: f32 = 2.8;

fn nail_y(j: usize) -> f32 {
    LANE0 + 0.1 + j as f32 * (LANE1 - LANE0 - 0.2) / (NAILS - 1) as f32
}

/// On the lane's centre line, so the row sits on the scored line whichever way the game flips a lane sheet.
fn nail_x(_j: usize) -> f32 {
    0.0
}

/// When nail j punches up, in nail_rails' sheet time (0..1 over its 16 frames).
fn nail_pop(j: usize) -> f32 {
    0.05 + 0.075 * j as f32
}

/// Distance to the scored line: from the caster through every nail to the target.
fn guide(x: f32, y: f32) -> f32 {
    let mut d = 9.0f32;
    let mut prev = (0.0, LANE0);
    for j in 0..NAILS {
        let p = (nail_x(j), nail_y(j));
        d = d.min(seg(x, y, prev.0, prev.1, p.0, p.1).0);
        prev = p;
    }
    d.min(seg(x, y, prev.0, prev.1, 0.0, LANE1).0)
}

fn nail_rails(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let charge = ((t - 0.6) / 0.4).clamp(0.0, 1.0);
    let pulse = LANE0 + (LANE1 - LANE0) * ease_in(charge);
    // the line is scored just ahead of the newest nail
    let lead = (0..NAILS).filter(|&j| t >= nail_pop(j) - 0.05).map(|j| nail_y(j) + 0.08).fold(LANE0, f32::max);
    let lead = if t >= nail_pop(NAILS - 1) { LANE1 } else { lead };
    each(c, |x, y, _, _| {
        if y < LANE0 || y > lead {
            return 0.0;
        }
        let d = guide(x, y);
        let mut h = (0.34 + 0.2 * charge) * cover(d - 0.014);
        if lead - y < 0.06 && t < nail_pop(NAILS - 1) {
            h = h.max(0.95 * cover(d - 0.02)); // the scoring point, hot
        }
        if charge > 0.0 && charge < 1.0 && (y - pulse).abs() < 0.09 {
            h = h.max(cover(d - 0.03)); // the charge running the line
        }
        h
    })
}

fn nail_hole(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let mut rng = Rng::new(c.seed.wrapping_add(7200));
    let cracks: Vec<(f32, f32)> = (0..6).map(|i| (i as f32 / 6.0 * TAU + rng.uni(-0.35, 0.35), rng.uni(0.4, 0.66))).collect();
    let lobes: Vec<(f32, f32, f32)> = (0..9).map(|i| (i as f32 / 9.0 * TAU + rng.uni(-0.25, 0.25), rng.uni(0.75, 1.1), rng.uni(0.8, 1.25))).collect();
    let open = ease_out(t / 0.12);
    let grow = ease_out(t / 0.2);
    let dust = t.clamp(0.0, 1.0);
    each(c, |x, y, r, a| {
        let mut h = 0.0f32;
        if t < 0.08 {
            h = h.max(cover((r - 0.3).abs() - 0.07)); // the punch: one white frame of shattered floor
        }
        // the hole: a broken lip round the pit the nail stands in (the pit itself is left to the ink)
        if (a * 5.0 + 1.0).sin() > -0.7 {
            h = h.max(0.5 * cover((r - 0.2 * open).abs() - 0.045));
        }
        // cracks running out from the lip, jagged, white-hot first, then the rim colour
        for &(ang, len) in &cracks {
            let l = len * grow;
            if r > 0.2 && r < 0.2 + l {
                let jag = 0.022 * (r * 37.0 + ang * 5.0).sin();
                let w = 0.022 * (1.0 - (r - 0.2) / l).max(0.0) + 0.006;
                let d = (wrap(a - ang) * r - jag).abs() - w;
                h = h.max((if t < 0.25 { 0.9 } else { 0.46 }) * cover(d));
            }
        }
        // the dust puff: lumpy cel lobes rolling out, thinning to a haze, gone
        if dust < 1.0 {
            for &(ang, reach, size) in &lobes {
                let dist = 0.25 + 0.5 * reach * ease_out(dust);
                let rad = (0.1 + 0.12 * ease_out(dust)) * size * (1.0 - dust * dust);
                let d = (x - ang.cos() * dist).hypot(y - ang.sin() * dist) - rad;
                h = h.max((if dust < 0.3 { 0.24 } else { 0.11 }) * cover(d));
            }
        }
        h
    })
}

fn nail_beam(t: f32, k: usize, c: &Ctx) -> Vec<f32> {
    let head = LANE0 + (LANE1 - LANE0) * ease_out(t / 0.22);
    // a tight rod between the nail heads, not a slab: a wide pale beam outshone the orb it hits
    let life = 1.0 - ease_in(((t - 0.22) / 0.5).clamp(0.0, 1.0));
    let neck = 0.075 * life + 0.008;
    let nz = Noise::new(c.seed.wrapping_add(7000 + k as u64), 12.0);
    let gate = (t - 0.45) * 1.8;
    each(c, |x, y, _, _| {
        let mut h = 0.0f32;
        if y < LANE0 - 0.04 || y > LANE1 + 0.04 {
            return 0.0;
        }
        h = h.max((0.4 + 0.3 * life) * cover(guide(x, y) - 0.014)); // the scored line, still hot
        if y <= head + 0.02 {
            // the beam: a white core in an orange sheath, necking as it dies and breaking up last
            let broken = t > 0.45 && nz.at(x * 0.3, y) < gate;
            if !broken {
                let d = x.abs();
                h = h.max(0.62 * cover(d - (neck + 0.04 * life)));
                h = h.max(cover(d - neck * 0.55));
            }
            // chevron shocks riding up behind the slug
            let spacing = 0.3;
            let phase = (y - head) / spacing;
            let v = (phase - phase.floor() - 0.5).abs();
            let chev = (v * spacing - x.abs() * 0.45).abs() < 0.02 && x.abs() < 0.36 && head - y < 0.6;
            if chev && t < 0.4 {
                h = h.max(0.85 * (1.0 - t / 0.4));
            }
        }
        if t < 0.24 {
            // the slug head: a white wedge
            let d = (x.abs() * 1.4 + (y - head).max(0.0) * 2.0).max(head - 0.25 - y) - 0.12;
            h = h.max(cover(d));
        }
        // sparks struck off each nail head as the slug passes it
        for j in 0..NAILS {
            let since = (head - nail_y(j)) / 0.5;
            if since <= 0.0 || since >= 1.0 || t > 0.6 {
                continue;
            }
            for s in 0..3 {
                let ang = (j * 3 + s) as f32 * 2.1 + 0.4;
                let dist = 0.06 + 0.24 * ease_out(since);
                let (cx, cy) = (nail_x(j) + ang.cos() * dist, nail_y(j) + ang.sin() * dist / LANE_ASPECT);
                let d = drop(x, y, cx, cy, 0.024 * (1.0 - since), ang.cos(), ang.sin() / LANE_ASPECT, 0.06);
                h = h.max(0.95 * cover(d));
            }
        }
        h
    })
}

fn nail_cancel(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let fade = 1.0 - ease_in(((t - 0.3) / 0.7).max(0.0));
    let mut rng = Rng::new(c.seed.wrapping_add(7300));
    let kicks: Vec<(f32, f32)> = (0..=NAILS).map(|_| (rng.uni(-0.14, 0.14), rng.uni(-0.6, 0.6))).collect();
    let s = ease_out(t / 0.4);
    let dt = (t / 0.85).min(1.0);
    each(c, |x, y, _, _| {
        let mut h = 0.0f32;
        // the scored line cracks at every nail; its pieces skid apart, turn and cool
        let mut prev = (0.0, LANE0);
        for (j, &(kx, spin)) in kicks.iter().enumerate() {
            let p = if j < NAILS { (nail_x(j), nail_y(j)) } else { (0.0, LANE1) };
            let m = ((prev.0 + p.0) / 2.0, (prev.1 + p.1) / 2.0);
            let half = ((p.0 - prev.0) * 0.4, (p.1 - prev.1) * 0.4);
            let (lx, ly) = rot(x - m.0 - kx * s, (y - m.1) * LANE_ASPECT, -spin * s);
            let d = seg(lx, ly / LANE_ASPECT, -half.0, -half.1, half.0, half.1).0;
            h = h.max(0.42 * fade * cover(d - 0.014));
            prev = p;
        }
        // where each nail is yanked back into the court: a white snap, then a puff of dust
        for j in 0..NAILS {
            let (nx, ny) = (nail_x(j), nail_y(j));
            if t < 0.12 {
                h = h.max(cover((x - nx).hypot((y - ny) * LANE_ASPECT) - 0.07));
            }
            for i in 0..4 {
                let ang = i as f32 * 1.7 + j as f32;
                let dist = 0.05 + 0.18 * ease_out(dt);
                let (cx, cy) = (nx + ang.cos() * dist, ny + ang.sin() * dist / LANE_ASPECT);
                let rad = (0.05 + 0.07 * ease_out(dt)) * (1.0 - dt * dt);
                let d = (x - cx).hypot((y - cy) * LANE_ASPECT) - rad;
                h = h.max((if dt < 0.3 { 0.24 } else { 0.11 }) * cover(d));
            }
        }
        h
    })
}

fn nail_crack(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let mut rng = Rng::new(c.seed.wrapping_add(7400));
    // eight jagged splits out from under the orb, a few of them forking: (a, b, radius where the piece starts)
    let mut lines: Vec<((f32, f32), (f32, f32), f32)> = Vec::new();
    for i in 0..8 {
        let mut ang = i as f32 / 8.0 * TAU + rng.uni(-0.25, 0.25);
        let len = rng.uni(0.52, 0.66);
        let mut p = (ang.cos() * 0.32, ang.sin() * 0.32);
        let mut r0 = 0.32;
        for s in 0..6 {
            ang += rng.uni(-0.22, 0.22);
            let r1 = 0.32 + len * (s + 1) as f32 / 6.0;
            let q = (ang.cos() * r1, ang.sin() * r1);
            lines.push((p, q, r0));
            if s == 2 && i % 3 == 0 {
                let fa = ang + if i % 2 == 0 { 0.6 } else { -0.6 };
                lines.push((q, (q.0 + fa.cos() * 0.22, q.1 + fa.sin() * 0.22), r1));
            }
            p = q;
            r0 = r1;
        }
    }
    let chips: Vec<(f32, f32, f32, f32)> = (0..12).map(|_| (rng.uni(0.0, TAU), rng.uni(0.15, 0.4), rng.uni(0.025, 0.045), rng.uni(-6.0, 6.0))).collect();
    let run = 0.3 + 0.75 * ease_out(t / 0.18);
    let cool = smooth(0.1, 0.6, t);
    let fade = 1.0 - 0.5 * smooth(0.7, 1.0, t);
    each(c, |x, y, r, a| {
        let mut h = 0.0f32;
        for &(pa, pb, r0) in &lines {
            if r0 > run {
                continue;
            }
            let (d, u) = seg(x, y, pa.0, pa.1, pb.0, pb.1);
            let rr = r0 + u * (pb.0.hypot(pb.1) - r0);
            if rr > run {
                continue;
            }
            let w = 0.026 * (1.0 - (rr - 0.3) / 0.75).max(0.15);
            // a white-hot seam down the middle of each split, cooling to the rim colour
            let tone = if d < w * 0.45 { 0.97 - 0.5 * cool } else { 0.5 - 0.1 * cool };
            h = h.max(tone * fade * cover(d - w));
        }
        // the court crushed in a broken ring just outside the orb
        if (a * 7.0 + 0.5).sin() > -0.4 {
            h = h.max(0.48 * fade * cover((r - 0.56).abs() - 0.035 * (1.0 - 0.5 * cool)));
        }
        // chips of court flung out, tumbling
        let s = (t / 0.6).min(1.0);
        if s < 1.0 {
            for &(ang, sp, size, spin) in &chips {
                let dist = 0.5 + sp * ease_out(s) * 1.2;
                let (lx, ly) = rot(x - ang.cos() * dist, y - ang.sin() * dist, spin * s);
                h = h.max(0.46 * (1.0 - s * s) * cover((lx.abs() - size).max(ly.abs() - size * 0.6)));
            }
        }
        if t < 0.07 {
            h = h.max(cover((r - 0.6).abs() - 0.06)); // the blow: one white frame round the split's mouth
        }
        h
    })
}

// ---- TELL CATCH -------------------------------------------------------------------------------------------------------
// The tell is the halo an orb lifts over its head as it winds up. Tell Catch snatches it: a hand drops on the halo, snaps
// shut (the halo crushes out between its fingers), yanks away, and leaves its print glowing on the orb for a beat. The
// frame sits above the orb (13 studs, lifted 3.4 studs), so the orb stays clear below the hand the whole time.
const HALO_Y: f32 = -0.02;
const ORB_Y: f32 = -0.52; // the orb's centre in this frame (its radius is 0.4)
const HAND: f32 = 0.92; // hand scale: small enough that the caught orb shows below and round it

/// The halo over the orb's head: a flattened ring, squeezed narrow by the fist; `lit` is how charged the wind-up is.
fn halo(x: f32, y: f32, squeeze: f32, lit: f32) -> f32 {
    let rx = 0.34 * (1.0 - 0.75 * squeeze);
    let e = (x / rx).hypot((y - HALO_Y) / 0.09);
    let d = (e - 1.0).abs() * 0.09 - 0.024;
    (if y > HALO_Y { 0.5 + 0.45 * lit } else { 0.46 }) * cover(d)
}

/// The hand seen from above, fingers down: `close` 0 spread open, 1 a fist. (signed distance, tone) of the nearest
/// part, so the palm, fingers, knuckles and thumb read apart; `arm` adds a forearm reaching in from above.
fn hand(x: f32, y: f32, close: f32, arm: bool) -> (f32, f32) {
    let (px, py) = (x.abs() - 0.18, (y - 0.12).abs() - 0.16);
    let palm = px.max(0.0).hypot(py.max(0.0)) + px.max(py).min(0.0) - 0.08;
    let mut best = (palm, 0.46);
    if arm {
        let (fa, _) = seg(x, y, 0.0, 0.3, 0.06, 1.2);
        let fa = fa - (0.15 - 0.03 * ((y - 0.3) / 0.9).clamp(0.0, 1.0));
        if fa < best.0 {
            best = (fa, if y > 0.62 { 0.2 } else { 0.42 });
        }
    }
    for (i, &kx) in [-0.19f32, -0.065, 0.065, 0.19].iter().enumerate() {
        let len = [0.3f32, 0.36, 0.35, 0.28][i] * (1.0 - 0.62 * close);
        let (d, _) = seg(x, y, kx, -0.04, kx * (1.0 + 1.3 * (1.0 - close)), -0.04 - len);
        let d = d - 0.058;
        if d < best.0 {
            // a knuckle catches the light where the finger leaves the palm
            let knuckle = (x - kx).hypot(y + 0.04 + 0.03 * close) < 0.045;
            best = (d, if knuckle { 0.66 } else { 0.5 });
        }
    }
    let (d, _) = seg(x, y, -0.25, 0.08, -0.45 + 0.42 * close, -0.14 - 0.03 * close);
    let d = d - 0.066;
    if d < best.0 {
        best = (d, 0.54);
    }
    best
}

fn tell_grab(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let land = 0.2;
    let shut_t = 0.28;
    let drop_in = 0.05 * (1.0 - ease_in(t / land)); // a short drop: the hand fills the frame above the halo
    let close = smooth(land, shut_t, t);
    let yank = 0.3 * ease_in(((t - 0.34) / 0.16).clamp(0.0, 1.0));
    let gone = 1.0 - smooth(0.38, 0.5, t);
    let oy = HALO_Y + 0.44 - 0.16 * close + drop_in + yank;
    let snap = t >= shut_t && t < shut_t + 0.07;
    let print_t = ((t - 0.3) / 0.7).clamp(0.0, 1.0);
    let print_fade = 1.0 - smooth(0.45, 1.0, print_t);
    // small enough that the whole print sits inside the orb's disc (radius 0.4 here): the orb's own edge stays clear
    let print_scale = 0.55 * (1.0 + 0.12 * (1.0 - ease_out(print_t / 0.2)));
    let mut rng = Rng::new(c.seed.wrapping_add(7600));
    let bits: Vec<(f32, f32, f32)> = (0..8).map(|i| (if i % 2 == 0 { -1.0 } else { 1.0 }, rng.uni(0.4, 1.0), rng.uni(-0.5, 0.6))).collect();
    each(c, |x, y, _, _| {
        let mut h = 0.0f32;
        // the halo: charging over the head until the fist closes on it
        if t < shut_t + 0.04 {
            h = h.max(halo(x, y, close, (t / land).min(1.0)));
        } else {
            // crushed: bits of it squirt out either side of the fist, falling
            let s = ((t - shut_t) / 0.5).min(1.0);
            for &(side, sp, up) in &bits {
                let (cx, cy) = (side * (0.16 + 0.45 * sp * ease_out(s)), HALO_Y + 0.05 + up * 0.25 * s - 0.5 * s * s);
                let d = drop(x, y, cx, cy, 0.028 * (1.0 - 0.6 * s), side, up - 2.0 * s, 0.05);
                h = h.max(0.62 * (1.0 - s * s) * cover(d));
            }
        }
        // the handprint left on the orb: a thin glowing outline only, fingers up, as if pressed on it (a filled print
        // read as a pale hand pasted over the orb and hid it)
        if t >= 0.3 && print_fade > 0.0 {
            let (d, _) = hand(x / print_scale, -(y - ORB_Y) / print_scale + 0.1, 0.0, false);
            let d = d * print_scale;
            // rim colour, not pale: with the hand's wide ink a pale line read as a white icon pasted on the orb
            if d.abs() < 0.006 {
                h = h.max(0.42 * print_fade);
            }
        }
        // the hand, laid over everything with a clear seam round it (the ink fills it), cel-shaded from a light at the
        // upper left: a pale lit edge, full colour, and a see-through shadow side, so it reads as a solid hand in the
        // effect's style, not a flat sticker; it thins to see-through as it yanks away
        if gone > 0.0 {
            let (hx, hy) = (x / HAND, (y - oy) / HAND);
            let (d, tone) = hand(hx, hy, close, false);
            let d = d * HAND;
            if d < 0.0 {
                let e = 0.004;
                let gx = hand(hx + e, hy, close, false).0 - hand(hx - e, hy, close, false).0;
                let gy = hand(hx, hy + e, close, false).0 - hand(hx, hy - e, close, false).0;
                let g = gx.hypot(gy).max(1e-6);
                let lit = (-0.6 * gx + 0.8 * gy) / g; // the outward normal toward the light
                let edge = -d < 0.05 * HAND;
                let thin = t > 0.36;
                let v = if tone > 0.6 {
                    0.85 // knuckle glints
                } else if edge && lit > 0.35 {
                    0.62 // the lit edge
                } else if (edge && lit < -0.3) || thin {
                    0.22 // the shadow side: see-through, the orb behind shows
                } else {
                    0.42
                };
                h = v * gone.max(0.4) * cover(d);
                if gone < 0.4 {
                    h = h.min(0.22);
                }
            } else if d < 0.02 {
                h = 0.0;
            }
        }
        if snap {
            // the snap: white ticks off the fist's sides
            for side in [-1.0f32, 1.0] {
                for ang in [0.5f32, 0.0, -0.5] {
                    let (ox, oy2) = (side * 0.32 * HAND, oy - 0.12);
                    let (dx, dy) = (side * ang.cos(), ang.sin());
                    let (d, _) = seg(x, y, ox + dx * 0.06, oy2 + dy * 0.06, ox + dx * 0.2, oy2 + dy * 0.2);
                    h = h.max(cover(d - 0.02));
                }
            }
        }
        h
    })
}

// ---- FUNNEL RING ------------------------------------------------------------------------------------------------------
fn funnel_ring(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let arms = 6.0;
    let turn = t * TAU / arms; // one arm spacing per loop, so the loop is seamless
    let tight = 1.6; // log-spiral pitch
    each(c, |_, _, r, a| {
        let mut h = 0.0f32;
        // the lip: a raised rim with a bright inner bevel
        h = h.max(0.5 * cover((r - 0.82).abs() - 0.045));
        h = h.max(0.85 * cover((r - 0.775).abs() - 0.012));
        if r > 0.12 && r < 0.74 {
            let ph = (a - tight * r.ln() - turn) * arms / TAU;
            let fr = ph - ph.floor();
            let groove = (fr - 0.5).abs(); // 0 on a groove
            let w = 0.07 + 0.08 * (r - 0.12) / 0.62;
            if groove < w {
                // dashes running inward along each groove
                let dash = ((r.ln() * 5.0 + t * TAU).sin() * 0.5 + 0.5).powf(1.5);
                let lead = if groove < w * 0.35 { 0.88 } else { 0.42 };
                h = h.max(lead * (0.45 + 0.55 * dash));
            }
        }
        // the throat
        h = h.max(0.7 * cover((r - 0.11).abs() - 0.025));
        h
    })
}

fn funnel_skid(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let n = 24;
    let path: Vec<(f32, f32)> = (0..=n)
        .map(|i| {
            let s = i as f32 / n as f32;
            (0.42 * (s * PI).sin() * (1.0 - 0.3 * s), -0.8 + 1.56 * s)
        })
        .collect();
    let lay = ease_out(t / 0.42);
    let fade = 1.0 - ease_in(((t - 0.45) / 0.55).max(0.0));
    let mut rng = Rng::new(c.seed.wrapping_add(7500));
    let grit: Vec<(f32, f32, f32)> = (0..12).map(|_| (rng.uni(0.15, 0.85), rng.uni(0.06, 0.2), rng.uni(0.018, 0.034))).collect();
    each(c, |x, y, _, _| {
        let mut h = 0.0f32;
        for i in 0..n {
            let s0 = i as f32 / n as f32;
            if s0 > lay {
                break;
            }
            let (a, b) = (path[i], path[i + 1]);
            let (nx, ny) = (-(b.1 - a.1), b.0 - a.0);
            let l = nx.hypot(ny).max(1e-5);
            let (nx, ny) = (nx / l, ny / l);
            for off in [-0.075f32, 0.075] {
                let (d, _) = seg(x, y, a.0 + nx * off, a.1 + ny * off, b.0 + nx * off, b.1 + ny * off);
                let head = lay < 1.0 && lay - s0 < 0.08;
                h = h.max((if head { 0.95 } else { 0.45 }) * fade * cover(d - 0.028));
            }
        }
        // grit thrown off the outside of the turn as short streaks
        for &(s, out, r) in &grit {
            if s > lay {
                continue;
            }
            let i = ((s * n as f32) as usize).min(n - 1);
            let (a, b) = (path[i], path[i + 1]);
            let (nx, ny) = (b.1 - a.1, -(b.0 - a.0));
            let l = nx.hypot(ny).max(1e-5);
            let age = ((lay - s) / 0.4).clamp(0.0, 1.0);
            let dist = 0.12 + out * ease_out(age);
            let (cx, cy) = (a.0 + nx / l * dist, a.1 + ny / l * dist);
            let d = drop(x, y, cx, cy, r * (1.0 - 0.6 * age), nx, ny, r * 3.0);
            h = h.max(0.6 * fade * cover(d));
        }
        h
    })
}

/// The bend's hit, on the court round the dragged orb: the groove grabs it and wrings it round. Three spiral streaks wind
/// in round its base (hot heads, cooling tails), a thin ring spins at its foot, and grit is slung off the turn. Nothing
/// is drawn inside the orb's own radius; the orb's spin and stretch come from its clip (pw_funnel_bend).
fn funnel_twist(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let spin = 2.6 * ease_out(t / 0.6);
    let fade = 1.0 - smooth(0.55, 1.0, t);
    let mut rng = Rng::new(c.seed.wrapping_add(7550));
    let grit: Vec<(f32, f32, f32)> = (0..14).map(|_| (rng.uni(0.0, TAU), rng.uni(0.5, 1.0), rng.uni(0.018, 0.032))).collect();
    let s = (t / 0.7).min(1.0);
    each(c, |x, y, r, a| {
        let mut h = 0.0f32;
        for arm in 0..3 {
            let head = arm as f32 * TAU / 3.0 + spin;
            for lap in 0..2 {
                let back = (head - a).rem_euclid(TAU) + lap as f32 * TAU; // angle behind the streak's head
                if back > 2.6 {
                    continue;
                }
                let rs = 0.9 * (-0.18 * back).exp();
                let w = 0.05 * (1.0 - back / 2.6) + 0.008;
                let tone = if back < 0.22 { 0.97 } else if back < 0.9 { 0.62 } else { 0.46 };
                h = h.max(tone * fade * cover((r - rs).abs() - w));
            }
        }
        h = h.max(0.5 * fade * cover((r - 0.6).abs() - 0.018));
        if s < 1.0 {
            for &(ang, sp, rad) in &grit {
                // slung off tangentially from the foot ring, the way the spin throws them
                let a0 = ang + spin;
                let (px, py) = (a0.cos() * 0.62, a0.sin() * 0.62);
                let (tx, ty) = (-a0.sin(), a0.cos());
                let dist = 0.26 * sp * ease_out(s);
                let (cx, cy) = (px + tx * dist + px * 0.4 * dist, py + ty * dist + py * 0.4 * dist);
                let d = drop(x, y, cx, cy, rad * (1.0 - 0.6 * s), tx, ty, rad * 3.0);
                h = h.max(0.6 * (1.0 - s * s) * cover(d));
            }
        }
        h
    })
}

// ---- SPARE RIND -------------------------------------------------------------------------------------------------------
const BASE_Y: f32 = -0.62;
const LEANS: [f32; 5] = [-1.05, -0.55, 0.0, 0.55, 1.05];

/// One peel segment from (ox, oy): a curved lens whose tip leans `lean` from vertical and curls by `curl`. Returns the
/// signed distance and where along the segment (0..1) the nearest point is.
#[allow(clippy::too_many_arguments)]
fn petal(x: f32, y: f32, ox: f32, oy: f32, len: f32, lean: f32, curl: f32, width: f32) -> (f32, f32) {
    let steps = 10;
    let mut best = (9.0f32, 0.0f32);
    let mut prev = (ox, oy);
    for i in 1..=steps {
        let s = i as f32 / steps as f32;
        let ang = lean + curl * s * s;
        let p = (ox + len * s * ang.sin(), oy + len * s * ang.cos());
        let (d, u) = seg(x, y, prev.0, prev.1, p.0, p.1);
        let ss = (i as f32 - 1.0 + u) / steps as f32;
        let w = width * (PI * ss).sin().max(0.0).powf(0.7) + 0.004;
        if d - w < best.0 {
            best = (d - w, ss);
        }
        prev = p;
    }
    best
}

fn shell(x: f32, y: f32, grow: f32, close: f32, pores: &Noise) -> f32 {
    let mut h = 0.0f32;
    for (j, &lean) in LEANS.iter().enumerate() {
        let spread = lean * (1.0 + 0.25 * (1.0 - close));
        let curl = -lean * 0.95 * close;
        let ox = lean * 0.15;
        let (d, s) = petal(x, y, ox, BASE_Y, 0.88 * grow, spread, curl, 0.2 + 0.035 * (j % 2) as f32);
        if d < 0.02 {
            let body = cover(d);
            // a pith vein down the middle and a lit side
            let (vd, _) = petal(x, y, ox, BASE_Y, 0.88 * grow, spread, curl, 0.0);
            let vein = cover(vd - 0.012) * 0.62;
            let lit: f32 = if x < ox + lean * 0.4 * s { 0.5 } else { 0.4 };
            if d < -0.022 {
                h = lit.max(vein); // painted over the petals before it
                if lit > 0.45 && d > -0.05 && s > 0.35 {
                    h = 0.86; // a white rim light along the lit edge: the hot read that says glossy peel
                }
            } else if d < -0.006 {
                h = 0.0; // a clear seam just inside its edge, which the ink pass fills: every petal keeps its outline
            } else {
                h = h.max((lit * body).max(vein * body));
            }
        }
    }
    if close > 0.85 && h > 0.35 && h < 0.6 && pores.at(x, y) > 0.8 {
        // oil-gland pores on the closed peel: the read that says rind, not armour
        h = 0.85;
    }
    // the ground ring it grew from
    let ring = ((x / 0.78).hypot((y - BASE_Y) / 0.14) - 1.0).abs() - 0.04;
    h.max(0.3 * grow * cover(ring))
}

fn rind_grow(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let grow = ease_out(t / 0.55).max(0.05);
    let close = smooth(0.25, 0.95, t);
    let pores = Noise::new(c.seed.wrapping_add(7700), 40.0);
    each(c, |x, y, _, _| shell(x, y, grow, close, &pores))
}

fn rind_wrap(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    // The catch: the spare rind's five segments slap round the orb that hit it and cinch tight, pores bulging, then split
    // and spring off in tumbling curls with a spray of juice. They wrap the orb's edge; its middle shows through.
    let pores = Noise::new(c.seed.wrapping_add(7700), 40.0);
    let mut rng = Rng::new(c.seed.wrapping_add(7800));
    let spins: Vec<f32> = (0..5).map(|_| rng.uni(-5.0, 5.0)).collect();
    let drops: Vec<(f32, f32, f32)> = (0..14).map(|_| (rng.uni(0.0, TAU), rng.uni(0.8, 1.6), rng.uni(0.03, 0.055))).collect();
    let wrapped = ease_out(t / 0.22);
    let cinch = smooth(0.2, 0.42, t);
    let split = ((t - 0.5) / 0.5).clamp(0.0, 1.0);
    let rad = 0.86 - 0.18 * wrapped - 0.08 * cinch;
    each(c, |x, y, r, _| {
        let mut h = 0.0f32;
        for (j, &spin) in spins.iter().enumerate() {
            let swing = if j % 2 == 0 { 1.0 } else { -1.0 };
            let mid = j as f32 / 5.0 * TAU + 0.3 + 0.9 * (1.0 - wrapped) * swing;
            let half = (0.5 + 0.12 * cinch) * (1.0 - 0.45 * split); // springing off, each curls up shorter
            // split: each segment flies out along its middle and tumbles about its own centre
            let centre = (mid.cos() * rad, mid.sin() * rad);
            let fly = ease_out(split) * 0.12;
            let off = (mid.cos() * fly, mid.sin() * fly - 0.16 * split * split);
            let (lx, ly) = rot(x - centre.0 - off.0, y - centre.1 - off.1, -spin * split);
            let (px, py) = (lx + centre.0, ly + centre.1);
            let pr = px.hypot(py);
            let da = wrap(py.atan2(px) - mid).abs();
            if da >= half {
                continue;
            }
            let thick = 0.085 * (1.0 + 0.25 * cinch) * (1.0 - 0.5 * split) * (1.0 - (da / half).powf(4.0)).max(0.0).sqrt();
            let d = (pr - rad).abs() - thick;
            if d > 0.015 {
                continue;
            }
            let mut v = if pr > rad { 0.6 } else { 0.42 }; // the lit outer face (rim toward core), the shaded inner
            if (pr - rad).abs() < 0.012 {
                v = 0.62; // the pith seam
            } else if cinch > 0.5 && v < 0.6 && pores.at(px * 1.3, py * 1.3) > 0.8 {
                v = 0.85; // oil-gland pores bulging as it cinches
            }
            h = h.max(v * (1.0 - split * split) * cover(d));
        }
        if (0.18..0.25).contains(&t) {
            h = h.max(0.97 * cover((r - 0.56).abs() - 0.03)); // the slap: one white frame round the orb's edge
        }
        if split > 0.0 {
            for &(ang, sp, rr) in &drops {
                let (vx, vy) = (ang.cos() * sp, ang.sin() * sp * 0.6 + 0.4);
                let (cx, cy) = (ang.cos() * 0.6 + vx * 0.2 * split, ang.sin() * 0.6 + vy * 0.2 * split - 0.4 * split * split);
                let d = drop(x, y, cx, cy, rr * (1.0 - 0.5 * split), vx, vy - 2.6 * split, rr * (2.0 + 3.0 * split));
                h = h.max(0.55 * (1.0 - split.powf(3.0)) * cover(d));
            }
        }
        h
    })
}

// ---- CUT FRAME --------------------------------------------------------------------------------------------------------
const CELL_W: f32 = 0.56;
const CELL_H: f32 = 0.64;

/// The film cell: a sprocketed border round a ghost of the orb, in the cell's own frame.
fn cell(x: f32, y: f32, border_heat: f32, ghost: f32) -> f32 {
    let outer = (x.abs() - CELL_W).max(y.abs() - CELL_H);
    let inner = (x.abs() - (CELL_W - 0.14)).max(y.abs() - (CELL_H - 0.06));
    let mut h = 0.0f32;
    if outer < 0.0 && inner > 0.0 {
        // sprocket holes punched along both sides
        let hole_y = (y + CELL_H) / 0.16;
        let fy = hole_y - hole_y.floor();
        let hole = (x.abs() - (CELL_W - 0.07)).abs() < 0.035 && (fy - 0.5).abs() < 0.22;
        if !hole {
            h = border_heat;
        }
    }
    if ghost > 0.0 {
        h = h.max(ghost * cover(x.hypot(y + 0.04) - 0.3));
        // the ghost's highlight crescent, so it reads as the orb
        let hl = ((x + 0.08).hypot(y - 0.06) - 0.18).max(-(x.hypot(y + 0.04) - 0.22));
        h = h.max((ghost + 0.3).min(1.0) * cover(hl));
    }
    h
}

/// Which side of the zigzag tear a point is on (positive = upper half).
fn tear_side(x: f32, y: f32) -> f32 {
    let tooth = ((x * 7.0).rem_euclid(1.0) - 0.5).abs() * 0.12 - 0.03;
    y - (0.32 * -x + tooth)
}

fn cut_tear(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let nz = Noise::new(c.seed.wrapping_add(7900), 14.0);
    let pop = if t < 0.1 { 1.12 - 0.12 * (t / 0.1) } else { 1.0 };
    let rip = ((t - 0.12) / 0.16).clamp(0.0, 1.0); // the tear running across
    let s = ((t - 0.3) / 0.7).max(0.0);
    each(c, |x, y, _, _| {
        if s <= 0.0 {
            let (cx, cy) = (x / pop, y / pop);
            let mut h = cell(cx, cy, if t < 0.06 { 1.0 } else { 0.55 }, 0.32);
            let front = -0.7 + 1.4 * rip;
            if rip > 0.0 && cx < front && tear_side(cx, cy).abs() < 0.025 && cx.abs() < CELL_W {
                h = 1.0;
            }
            return h;
        }
        // the halves part along the tear and fall, their torn edges burning back
        let fall = ease_in(s);
        let fade = 1.0 - s.powf(1.6);
        let mut h = 0.0f32;
        for (side, dx, dy, spin) in [(1.0f32, -0.1f32, 0.08f32, 0.22f32), (-1.0, 0.1, -0.06, -0.32)] {
            let sink = 0.16 * fall * if side < 0.0 { 1.0 } else { 0.4 };
            let (lx, ly) = rot(x - dx * ease_out(s), y - dy * ease_out(s) + sink, -spin * s);
            let ts = tear_side(lx, ly) * side;
            if ts < 0.0 {
                continue;
            }
            let v = cell(lx, ly, 0.55, 0.32);
            let inside = lx.abs() < CELL_W && ly.abs() < CELL_H;
            if inside {
                let burn = ts < 0.035 + 0.05 * nz.at(lx, ly);
                h = h.max(if burn { 0.95 } else { v } * fade);
            }
        }
        h
    })
}

fn cut_splice(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let meet = 0.24;
    let slam = ease_in((t / meet).min(1.0));
    let s = ((t - meet) / (1.0 - meet)).max(0.0);
    each(c, |x, y, _, _| {
        let mut h = 0.0f32;
        if t < meet {
            // the halves fly in from either side on the tear line
            let off = 0.3 * (1.0 - slam);
            for side in [1.0f32, -1.0] {
                let (lx, ly) = (x + side * off, y - side * off * 0.4);
                if tear_side(lx, ly) * side >= 0.0 && lx.abs() < CELL_W && ly.abs() < CELL_H {
                    h = h.max(cell(lx, ly, 0.55, 0.3 * slam) * (0.3 + 0.7 * slam));
                }
            }
            return h;
        }
        // splice: a white bar along the join, then the border blows outward and thins away
        let grow = 1.0 + 0.4 * ease_out(s);
        let fade = 1.0 - s.powf(1.2);
        h = h.max(cell(x / grow, y / grow, 0.6 * fade, 0.0));
        if s < 0.35 {
            let bar = tear_side(x, y).abs() - 0.05 * (1.0 - s / 0.35);
            h = h.max(cover(bar).min(cover(x.abs() - CELL_W)));
        }
        h
    })
}

// ---- RED RENT ---------------------------------------------------------------------------------------------------------
fn jaw(x: f32, y: f32, up: bool, gap: f32) -> f32 {
    let r0 = 0.52;
    let cy = if up { gap } else { -gap };
    let (px, py) = (x, y - cy);
    if (up && py < -0.02) || (!up && py > 0.02) {
        return 0.0;
    }
    let a = py.atan2(px);
    let r = px.hypot(py);
    let gum = cover((r - (r0 + 0.08)).abs() - 0.05);
    // teeth: triangles pointing at the centre, the upper and lower sets offset so they interlock
    let n = 9.0;
    let phase = a * n / PI + if up { 0.0 } else { 0.5 };
    let fr = (phase - phase.floor() - 0.5).abs() * 2.0; // 0 at a tooth's middle
    let tip = r0 - 0.2 * (1.0 - fr);
    let tooth = cover(tip - r).min(cover(r - (r0 + 0.04)));
    (0.5 * gum).max(0.62 * tooth)
}

fn rent_bite(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let close_t = 0.3;
    let gap = 0.2 * (1.0 - ease_in(t / close_t)) + 0.05 * smooth(0.55, 1.0, t);
    let s = ((t - close_t) / (1.0 - close_t)).max(0.0);
    let mut rng = Rng::new(c.seed.wrapping_add(8000));
    let drips: Vec<(f32, f32)> = (0..6).map(|_| (rng.uni(-0.12, 0.12), rng.uni(0.4, 1.0))).collect();
    let jf = 1.0 - smooth(0.55, 1.0, t);
    each(c, |x, y, _, _| {
        let mut h = 0.0f32;
        if jf > 0.0 {
            h = h.max(jf * jaw(x, y, true, gap));
            h = h.max(jf * jaw(x, y, false, gap));
        }
        if t >= close_t && t < close_t + 0.07 {
            h = h.max(cover((x.hypot(y) - 0.42).abs() - 0.05));
        }
        if s > 0.0 {
            // the crescent of orb it took, torn on a perforated line, spinning off and dripping
            let fly = ease_out(s);
            let (cx, cy) = (0.3 + 0.28 * fly, 0.05 - 0.45 * s * s);
            let (lx, ly) = rot(x - cx, y - cy, -1.4 * s);
            let moon = (lx.hypot(ly) - 0.26).max(-((lx + 0.16).hypot(ly) - 0.24));
            let fade = 1.0 - s.powf(2.0);
            h = h.max(0.5 * fade * cover(moon));
            // perforation dots along the torn edge
            let bite_r = (lx + 0.16).hypot(ly);
            let ang = ly.atan2(lx + 0.16);
            if ((ang * 9.0).rem_euclid(1.0) - 0.5).abs() < 0.22 && (bite_r - 0.26).abs() < 0.02 && moon < 0.02 {
                h = h.max(0.9 * fade);
            }
            for &(dx, sp) in &drips {
                let dy = 0.15 * sp * s + 0.28 * s * s;
                let d = drop(x, y, cx + dx, cy - 0.18 - dy, 0.035, 0.0, -1.0, 0.06 + 0.1 * s);
                h = h.max(0.55 * fade * cover(d));
            }
        }
        h
    })
}

fn rent_swing(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let span = 250.0 * ease_out((t + 0.06) / 0.24);
    let hold = t < 0.45;
    let life = if hold { 1.0 } else { (1.0 - ease_in((t - 0.45) / 0.55)).max(0.0) };
    let radius = 0.7; // clear of the orb (radius 0.47 in this 11-stud frame): the swing passes round it
    // the bite lands with the blow: pw_rent_swing's strike ends at 0.233 s, sheet time 0.46 at 30 fps
    let bite = ((t - 0.46) / 0.54).clamp(0.0, 1.0);
    let mut rng = Rng::new(c.seed.wrapping_add(8200));
    let drips: Vec<(f32, f32)> = (0..9).map(|_| (rng.uni(0.05, 0.95), rng.uni(0.5, 1.0))).collect();
    let s = ((t - 0.3) / 0.7).max(0.0);
    each(c, |x, y, r, a| {
        let mut h = 0.0f32;
        let sw = (200.0 - a.to_degrees()).rem_euclid(360.0);
        if span > 0.0 && sw <= span {
            let along = sw / span;
            let thick = (0.05 + 0.27 * (PI * along.powf(1.5)).sin().max(0.0).powf(1.2)) * life;
            let inner = radius - thick * 0.35;
            let outer = radius + thick * 0.65;
            if r > inner && r < outer {
                let mut v = if r > outer - 0.04 { 0.98 } else { 0.5 };
                // the ticket's perforations along the inner edge
                let step = (along * 26.0).rem_euclid(1.0);
                if r < inner + 0.05 && (step - 0.5).abs() < 0.2 && thick > 0.08 {
                    v = 0.0;
                }
                h = h.max(v);
            }
        }
        if t >= 0.46 {
            // the bite: two rows of tooth marks punched into the orb's edge, white-hot as they land, cooling to red,
            // like jaws closed through it from both sides
            for (from, to) in [(112.0f32, 198.0f32), (-62.0, 18.0)] {
                for i in 0..4 {
                    let ang = (from + (to - from) * (i as f32 + 0.5) / 4.0).to_radians();
                    // a puncture: a short rounded dent just inside the orb's edge, pointing at its centre
                    let (ex, ey) = (ang.cos() * 0.44, ang.sin() * 0.44);
                    let d = drop(x, y, ex, ey, 0.05, ang.cos(), ang.sin(), 0.08);
                    let tone = if bite < 0.25 { 0.97 } else if bite < 0.5 { 0.66 } else { 0.5 };
                    h = h.max(tone * (1.0 - smooth(0.6, 1.0, bite)) * cover(d));
                }
            }
        }
        if s > 0.0 {
            // red drips falling off the arc
            for &(at, sp) in &drips {
                let ang = (200.0 - at * 250.0).to_radians();
                let (ox, oy) = (ang.cos() * radius, ang.sin() * radius);
                let dy = 0.5 * sp * s * s + 0.08 * s;
                let d = drop(x, y, ox, oy - dy, 0.03 * (1.0 - 0.4 * s), 0.0, -1.0, 0.04 + 0.16 * s);
                h = h.max(0.55 * (1.0 - s.powf(2.5)) * cover(d));
            }
        }
        h
    })
}

// ---- FUSE PRINT -------------------------------------------------------------------------------------------------------
const RIDGES: f32 = 6.25;
const PRINT_R: f32 = 0.8;
const WHORL: f32 = 0.15;

/// The print's ridge coordinate at a point: a warped, slightly egg-shaped radial field with a loop at its core.
fn print_q(x: f32, y: f32, nz: &Noise) -> f32 {
    let (x, y) = (x / 0.78, y / 0.78);
    let (ex, ey) = (x, y * 0.82 + 0.06);
    let r = ex.hypot(ey);
    let a = ey.atan2(ex);
    r + 0.06 * (2.0 * a + 0.6).sin() * r.min(0.3) / 0.3 + 0.025 * (3.0 * a - 0.4).sin() * r + 0.06 * (nz.at(x, y) - 0.5)
}

/// Which ridge a point sits in, and how far it is from that ridge's centre line (0 centre, 0.5 mid-groove).
fn ridge(q: f32) -> (f32, f32) {
    let v = q * RIDGES;
    (v.floor(), (v - v.floor() - 0.5).abs())
}

/// One fat ridge in cross-section. Cold: a solid charred body. Lit: a molten seam down its middle, charred body either
/// side. The grooves between ridges stay narrow enough for the ink pass to fill solid.
fn ridge_heat(d: f32, lit: bool) -> f32 {
    if d > 0.4 {
        0.0
    } else if lit {
        if d < 0.1 { 0.97 } else { 0.48 }
    } else {
        0.42
    }
}

/// The whorl at the print's centre, a solid boss: cold with a black pit, lit as a molten disc of radius `hot`.
fn whorl_heat(q: f32, lit: bool, hot: f32) -> f32 {
    if lit {
        if q < hot { 0.97 } else { 0.48 }
    } else if q < 0.045 {
        0.0
    } else {
        0.42
    }
}

fn fuse_arm(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let nz = Noise::new(c.seed.wrapping_add(8300), 6.0);
    let stamp = if t < 0.08 { 1.08 - 0.08 * t / 0.08 } else { 1.0 };
    let rings = (PRINT_R * RIDGES).ceil() - 1.0; // ridge rings outside the whorl
    let burn = (t / 0.84).min(1.0).powf(1.3) * rings; // rings lit outside in, round each ring in turn
    let whorl_lit = t >= 0.84;
    let flare = if whorl_lit { 1.0 - ((t - 0.84) / 0.16).min(1.0) } else { 0.0 };
    // the spark: a fat blob riding the ridge being lit
    let head_ring = rings - burn.floor();
    let head_a = burn - burn.floor();
    let head_q = (head_ring + 0.5) / RIDGES;
    each(c, |x, y, _, _| {
        let (x, y) = (x / stamp, y / stamp);
        let q = print_q(x, y, &nz);
        let a = (y.atan2(x) + PI) / TAU;
        let mut h = 0.0f32;
        if t >= 0.08 && !whorl_lit && burn < rings {
            let da = (a - head_a + 0.5).rem_euclid(1.0) - 0.5;
            let sp = (da * TAU * head_q).hypot(q - head_q);
            if sp < 0.065 {
                return 1.0;
            }
            if sp < 0.1 {
                h = 0.86;
            }
        }
        if q > PRINT_R {
            return h;
        }
        if q < WHORL {
            return h.max(whorl_heat(q, whorl_lit, 0.08 + 0.05 * flare));
        }
        let (idx, d) = ridge(q);
        let order = (rings - idx) + a; // outer ring first
        if order < burn - 0.35 {
            h.max(ridge_heat(d, true))
        } else if order < burn {
            h.max(if d < 0.4 { 0.86 } else { 0.0 }) // fresh flame fills the whole ridge behind the spark
        } else {
            h.max(ridge_heat(d, false))
        }
    })
}

fn fuse_armed(t: f32, _k: usize, c: &Ctx) -> Vec<f32> {
    let nz = Noise::new(c.seed.wrapping_add(8300), 6.0);
    // two beats per loop: a heavy band rolls in along the ridges and the whorl kicks when it lands
    let phase = (t * 2.0).rem_euclid(1.0);
    let band_q = PRINT_R * (1.0 - phase) + 0.06;
    let kick = (1.0 - phase).powi(6).max((1.0 - phase * 6.0).max(0.0));
    each(c, |x, y, _, _| {
        let q = print_q(x, y, &nz);
        if q > PRINT_R {
            return 0.0;
        }
        let near = (q - band_q).abs();
        if q < WHORL + 0.03 * kick {
            return whorl_heat(q, true, 0.08 + 0.05 * kick);
        }
        let (_, d) = ridge(q);
        if near < 0.07 && q > WHORL {
            // the pulse: grooves fill, the band reads as one solid hot ring
            return if d < 0.3 { 0.97 } else { 0.66 };
        }
        ridge_heat(d, true)
    })
}

fn fuse_burst(t: f32, k: usize, c: &Ctx) -> Vec<f32> {
    let cracks = Noise::new(c.seed.wrapping_add(8400 + (k / 2) as u64), 7.0);
    let mut rng = Rng::new(c.seed.wrapping_add(8450));
    // ridge chunks thrown out at their own speeds, each a curved slab with a molten seam and a smoke trail
    let shards: Vec<(f32, f32, f32, f32)> = (0..8)
        .map(|i| (i as f32 * TAU / 8.0 + rng.uni(-0.2, 0.2), rng.uni(0.28, 0.42), rng.uni(-2.5, 2.5), rng.uni(0.85, 1.15)))
        .collect();
    let s = ((t - 0.08) / 0.92).max(0.0);
    each(c, |x, y, r, a| {
        if t < 0.08 {
            // the white core flash, a toothed disc
            return cover(r - (0.36 + 0.2 * t / 0.08) * (1.0 + 0.08 * (a * 7.0).cos()));
        }
        let mut h = 0.0f32;
        // the blast disc: filled at first, hollowing into a fat shock band that cracks apart as it runs out
        let front = 0.4 + 0.42 * ease_out(s);
        let width = 0.4 * (1.0 - s).powf(1.6);
        let inner = front - width;
        if r < front && r > inner && width > 0.015 {
            let cut = cracks.at(a.cos() * 0.7, a.sin() * 0.7);
            if s < 0.2 || cut > 0.12 + 1.1 * (s - 0.2) {
                let lead = front - r;
                h = if lead < 0.04 + 0.05 * (1.0 - s) {
                    if s < 0.45 { 0.97 } else { 0.66 }
                } else if lead < width * 0.55 {
                    if s < 0.3 { 0.86 } else { 0.48 }
                } else {
                    0.42
                };
            }
        }
        for &(ang, speed, spin, size) in &shards {
            let fly = 0.28 + speed * ease_out(s);
            let (cx, cy) = (fly * ang.cos(), fly * ang.sin());
            let grow = size * (1.0 - 0.35 * s);
            let (len, th) = (0.19 * grow, 0.075 * grow);
            if s > 0.9 {
                continue;
            }
            let (lx, ly) = rot(x - cx, y - cy, -(ang + PI / 2.0 + spin * s));
            let bend = ly + 1.2 * lx * lx; // curved like the ridge it was torn from
            let sd = (lx.abs() - len).max(bend.abs() - th);
            if sd < 0.0 {
                let hot = if bend.abs() < th * 0.35 { if s < 0.6 { 0.97 } else { 0.66 } } else { 0.48 };
                h = h.max(hot);
            } else {
                h = h.max(0.66 * cover(drop(x, y, cx, cy, th * 0.7, ang.cos(), ang.sin(), 0.16 * (1.0 - s))).min(1.0 - s));
            }
        }
        h
    })
}

fn fuse_fade(t: f32, k: usize, c: &Ctx) -> Vec<f32> {
    let nz = Noise::new(c.seed.wrapping_add(8300), 6.0);
    let crumble = Noise::new(c.seed.wrapping_add(8500 + (k / 2) as u64), 9.0);
    each(c, |x, y, _, _| {
        let smear = 0.12 * ease_out(t) * (y * 3.0).sin();
        let q = print_q(x - smear, y, &nz);
        if q > PRINT_R || crumble.at(x, y) < 0.1 + 0.9 * t.powf(0.8) {
            return 0.0;
        }
        // the seams gutter out: molten, then embers, then a black crack
        let ember = if t < 0.12 { 0.97 } else if t < 0.35 { 0.66 } else { 0.0 };
        let fade = 1.0 - 0.45 * t;
        if q < WHORL {
            return if q < 0.08 && ember > 0.0 { ember } else { whorl_heat(q, false, 0.0) * fade };
        }
        let (_, d) = ridge(q);
        if d < 0.1 && ember > 0.0 {
            ember
        } else {
            ridge_heat(d, false) * fade
        }
    })
}

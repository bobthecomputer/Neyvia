//! The base materials, before any weather: each answers one sample per point of the unit tile. Heights are 0..1
//! (0 deepest); `iron` marks what can run rust when it rains, `porous` what drinks water and blooms salt.

use crate::noise::*;

#[derive(Clone, Copy, Default)]
pub struct Sample {
    pub albedo: [f32; 3],
    pub height: f32,
    pub rough: f32,
    pub metal: f32,
    pub iron: f32,
    pub porous: f32,
    /// Standing water over the surface (0..1): weather leaves it flat and mirror-smooth.
    pub water: f32,
}

#[derive(Clone, Copy, PartialEq)]
pub enum Lie {
    /// Hung on a wall: water runs down the image.
    Wall,
    /// Laid on the ground: water runs downhill on the height field only.
    Floor,
}

pub struct Material {
    pub name: &'static str,
    pub lie: Lie,
    /// Relief in normal-map units: how deep the full 0..1 height reads.
    pub depth: f32,
    pub about: &'static str,
    pub base: fn(f32, f32, u32) -> Sample,
    /// Drawn once over one whole surface (a court) instead of as a repeating tile: the preview shows it once, large.
    pub cover: bool,
}

pub const MATERIALS: &[Material] = &[
    Material { name: "brick", lie: Lie::Wall, depth: 9.0, base: brick, cover: false,
        about: "Hand-made red brick in running bond: fired colour per brick with burnt headers, chipped arrises, pitted faces, recessed gritty mortar." },
    Material { name: "planks", lie: Lie::Floor, depth: 6.0, base: planks, cover: false,
        about: "Ship's deck planking: staggered butts, grain with knots, silvered where dry, black pitch in the seams, iron nail heads." },
    Material { name: "cobbles", lie: Lie::Floor, depth: 10.0, base: cobbles, cover: false,
        about: "Granite setts in courses (100 mm gauge, 200-300 mm long, hewn out of true): domed polished crowns, rounded and chipped arrises, sunk and rocked setts, sand and moss in the joints, water standing where the street dips." },
    Material { name: "hullplate", lie: Lie::Wall, depth: 7.0, base: hullplate, cover: false,
        about: "Riveted iron hull plate at sea: rust gathering along the failing lengths of seam, blooming from rivet heads and running down in streaks below them, rusted chips with tails, corrosion blisters, fender scrapes to the primer, sun-chalked paint a shade apart per plate, rolled overpaint and brushed touch-ups the seams rust through." },
    Material { name: "silt", lie: Lie::Floor, depth: 7.0, base: silt, cover: false,
        about: "Tidal silt: wave ripples, shell and pebble litter, water lying in the troughs, cracked where it has dried." },
    Material { name: "sailcloth", lie: Lie::Wall, depth: 1.1, base: sailcloth, cover: false,
        about: "Heavy canvas in plain weave: uneven slubbed threads, tide-mark stains and mildew spots." },
    Material { name: "court", lie: Lie::Floor, depth: 3.0, base: court, cover: true,
        about: "Orb Clash's 48.4-stud court drawn once over the Floor disc's top face: acid-stained sealed concrete in deep oxblood and umber, ring zones a stain apart, saw-cut control joints packed with grit, trowel swirls and hairline cracks; warm cream lines (outer and mid rings, half-court line, centre circle, a dashed pinstripe, team-tinted start pads) chipped at their edges and worn through where the orbs fight, curved orb skids and a floor scrubber's tyre arcs across it." },
];

pub fn find(name: &str) -> Option<&'static Material> {
    MATERIALS.iter().find(|m| m.name == name)
}

fn pick(pal: &[[f32; 3]], id: u32) -> [f32; 3] {
    pal[(id as usize) % pal.len()]
}

fn brick(u: f32, v: f32, s: u32) -> Sample {
    let (cols, rows) = (6.0f32, 16.0f32);
    let r = (v * rows).floor();
    let ri = r as i32;
    let off = if ri.rem_euclid(2) == 1 { 0.5 } else { 0.0 };
    let x = u * cols + off;
    let c = x.floor();
    let (lu, lv) = (x - c, v * rows - r);
    let ci = (c as i32).rem_euclid(cols as i32);
    let id = hash(ci, ri, s);
    let (bw, bh) = (1.0 / cols, 1.0 / rows);
    let (px, py) = ((lu - 0.5) * bw, (lv - 0.5) * bh);
    let mw = 0.0042;
    let hx = bw * 0.5 - mw + (rnd(ci, ri, s ^ 1) - 0.5) * 0.002;
    let hy = bh * 0.5 - mw + (rnd(ci, ri, s ^ 2) - 0.5) * 0.0014;
    let rad = 0.0022;
    let (qx, qy) = (px.abs() - hx + rad, py.abs() - hy + rad);
    let mut d = qx.max(0.0).hypot(qy.max(0.0)) + qx.max(qy).min(0.0) - rad;
    // Arrises chipped: fine crumble everywhere, a few bites out of the corners.
    // Arrises stay crisp: a fine crumble, and now and then a real chip bitten out.
    d += fbm(u, v, 192, 3, 0.55, s ^ 3) * 0.0006 + (ridged(u, v, 28, 3, s ^ 4) - 0.8).max(0.0) * 0.016;
    let inside = smoothstep(0.0005, -0.0005, d);
    let bevel = smoothstep(0.0, 0.0032, -d);
    const PAL: [[f32; 3]; 5] = [[0.47, 0.20, 0.14], [0.55, 0.26, 0.17], [0.41, 0.18, 0.13], [0.37, 0.21, 0.18], [0.58, 0.32, 0.21]];
    let mut col = pick(&PAL, id >> 3);
    if rnd(ci, ri, s ^ 9) < 0.07 {
        col = [0.21, 0.12, 0.10]; // a burnt header
    }
    // Fire flash: one end of a brick darker, the way the kiln left it.
    let flash = 1.0 - 0.18 * smoothstep(0.3, 1.0, if rnd(ci, ri, s ^ 5) < 0.5 { lu } else { 1.0 - lu });
    let tone = (0.86 + 0.26 * fbm(u, v, 64, 5, 0.5, s ^ 6)) * flash;
    // Pits: a few, of every size, from grit that burnt out in the kiln.
    let pits = worley(u, v, 150, 1.0, s ^ 7);
    let pr = 0.04 + 0.13 * ((pits.id >> 5) & 255) as f32 / 255.0;
    let pit = smoothstep(pr, pr * 0.35, pits.f1) * if (pits.id & 15) < 2 { 1.0 } else { 0.0 };
    let grit = fbm(u, v, 256, 3, 0.6, s ^ 8);
    // Spalling: frost has blown the fired skin off part of some faces, leaving a rough, paler, deeper bite.
    let spall_on = rnd(ci, ri, s ^ 12) < 0.16;
    let spall = if spall_on { smoothstep(0.18, 0.32, fbm(u, v, 28, 5, 0.55, s ^ 13 ^ id)) } else { 0.0 };
    let brick_h = 0.6 + 0.3 * bevel + 0.035 * fbm(u, v, 96, 4, 0.5, s ^ 10) - 0.09 * pit
        - spall * (0.12 + 0.04 * fbm(u, v, 160, 3, 0.6, s ^ 14));
    let mortar_h = 0.1 + 0.06 * grit + 0.04 * fbm(u, v, 40, 3, 0.5, s ^ 11);
    let mut brick_c = mul3(col, tone * (1.0 - 0.28 * pit));
    brick_c = mix3(brick_c, mul3([0.62, 0.36, 0.25], 0.9 + 0.2 * grit), 0.75 * spall);
    let sand = smoothstep(0.35, 0.6, gnoise(u, v, 700, s ^ 15));
    let mortar_c = mul3(mix3([0.43, 0.41, 0.37], [0.58, 0.55, 0.49], sand), 0.85 + 0.2 * (grit * 0.5 + 0.5));
    Sample {
        albedo: mix3(mortar_c, brick_c, inside),
        height: mortar_h + (brick_h - mortar_h) * inside,
        rough: 0.93 + (0.78 + 0.08 * grit + 0.12 * spall - 0.93) * inside,
        metal: 0.0,
        iron: 0.0,
        porous: 1.0 - 0.4 * inside,
        water: 0.0,
    }
}

fn planks(u: f32, v: f32, s: u32) -> Sample {
    let n = 5.0f32;
    let pf = (v * n).floor();
    let pi = pf as i32;
    let lv = v * n - pf;
    // Butt joints kept off the wrap line, so a joint never sits half on each edge of the tile.
    let x = u * 2.0 + 0.15 + 0.7 * rnd(pi.rem_euclid(5), 0, s ^ 1);
    let seg = x.floor();
    let lu = x - seg;
    let si = (seg as i32).rem_euclid(2);
    let id = hash(si, pi.rem_euclid(5), s);
    let seam = (lv.min(1.0 - lv) / n).min(lu.min(1.0 - lu) / 2.0 * 0.6);
    let gap = smoothstep(0.0012, 0.0026, seam); // 0 in the pitch seam
    let edge = smoothstep(0.0026, 0.007, seam); // the worn rounded plank edge
    // Grain: a flat-sawn board cuts the growth rings at a slant, so they open into cathedral arches along its length,
    // with the pith wandering per board and the rings swirling round knots.
    let knot = worley(u, v * 2.0, 5, 1.0, s ^ 2);
    let has_knot = (knot.id & 3) == 0;
    let kd = if has_knot { (-(knot.f1 * knot.f1) / 0.012).exp() } else { 0.0 };
    let swirl = if has_knot { knot.dy.atan2(knot.dx) * 0.2 * kd + kd * 1.5 } else { 0.0 };
    let centre = 0.5 + 0.7 * (rnd(si, pi, s ^ 10) - 0.5);
    let apex = rnd(si, pi, s ^ 11);
    let slant = 0.9 + 1.4 * rnd(si, pi, s ^ 12);
    let dl = (lu - apex).abs().min(1.0 - (lu - apex).abs());
    let wob = 0.06 * fbm(u, v, 6, 4, 0.5, s ^ 3 ^ id);
    let depth = 0.05 + slant * dl * 0.09 + wob * 0.5;
    let rr = ((lv - centre) * 0.9).hypot(depth);
    let rings = 16.0 + 10.0 * rnd(si, pi, s ^ 13);
    let t = rr * rings + 0.35 * fbm(u, v, 12, 3, 0.5, s ^ 14) + swirl + rnd(si, pi, s ^ 4) * 10.0;
    let ring = t - t.floor();
    let late = 0.5 * smoothstep(0.6, 0.88, ring) * (1.0 - smoothstep(0.93, 1.0, ring));
    let fibre = gnoise(u, v * 16.0, 96, s ^ 5) * 0.5 + gnoise(u, v * 8.0, 192, s ^ 6) * 0.5;
    // Open pores: dark flecks strung along the grain.
    let pore = smoothstep(0.55, 0.8, gnoise(u, v * 32.0, 256, s ^ 15)) * (0.4 + 0.6 * late);
    // Weathering silvers the dry boards; some planks newer than others.
    let silver = smoothstep(-0.1, 0.45, fbm(u, v, 3, 5, 0.55, s ^ 7)) * (0.5 + 0.5 * rnd(si, pi, s ^ 8));
    let warm = mix3([0.47, 0.37, 0.26], [0.29, 0.20, 0.13], late);
    let grey = mix3([0.47, 0.45, 0.41], [0.31, 0.29, 0.27], late);
    let mut wood = mul3(mix3(warm, grey, silver), (0.9 + 0.12 * fibre) * (0.88 + 0.24 * rnd(si, pi, s ^ 9)));
    wood = mul3(wood, (1.0 - 0.35 * kd) * (1.0 - 0.25 * pore));
    // Two nail heads at each end of a board.
    let mut nail = 0.0f32;
    for (nu, nv) in [(0.035f32, 0.3f32), (0.035, 0.7), (0.965, 0.3), (0.965, 0.7)] {
        let d = ((lu - nu) * 0.5).hypot((lv - nv) / n);
        nail = nail.max(smoothstep(0.0032, 0.0022, d));
    }
    // Dry boards wear soft between the late-wood rings, so the grain stands up in relief.
    let wood_h = 0.62 + 0.25 * edge + 0.03 * late * (0.5 + silver) - 0.02 * fibre.abs() - 0.06 * kd - 0.015 * pore;
    let pitch = [0.05, 0.045, 0.04];
    let mut a = mix3(pitch, wood, gap);
    let mut h = 0.05 + (wood_h - 0.05) * gap;
    let mut r = 0.32 + (0.72 + 0.1 * silver - 0.32) * gap;
    if nail > 0.0 {
        a = mix3(a, [0.16, 0.15, 0.14], nail);
        h += 0.06 * nail;
        r = r + (0.45 - r) * nail;
    }
    Sample { albedo: a, height: h, rough: r, metal: 0.5 * nail, iron: nail, porous: 0.5 * gap, water: 0.0 }
}

/// Granite setts as a paviour lays them: courses of one gauge (about 100 mm, 12 across a 1.2 m tile), each sett
/// 200-300 mm long and hewn a little out of true, joints 10-15 mm packed with sand and silt, butts staggered course to
/// course. Tops are domed and polished by traffic, arrises rounded, corners chipped, some setts sunk or rocked; where
/// the street dips, water stands in the joints and over the lowest setts, and moss holds the quiet joints.
fn cobbles(u: f32, v: f32, s: u32) -> Sample {
    const R: i32 = 12;
    // Courses wander slightly (hand-laid), with a periodic warp so the tile still wraps.
    let wv = v + 0.0035 * fbm(u, v, 3, 2, 0.5, s ^ 21);
    let wu = u + 0.0025 * fbm(u, v, 3, 2, 0.5, s ^ 22);
    let gauge = |i: i32| (i as f32 + 0.16 * (rnd(i.rem_euclid(R), 0, s ^ 23) - 0.5)) / R as f32;
    let mut i = (wv * R as f32).floor() as i32;
    if wv < gauge(i) {
        i -= 1;
    } else if wv >= gauge(i + 1) {
        i += 1;
    }
    let ri = i.rem_euclid(R);
    let (y0, y1) = (gauge(i), gauge(i + 1));
    // Setts per course: 4-6, so a sett is 200-300 mm; each course starts at its own stagger.
    let n = 4 + (hash(ri, 1, s ^ 24) % 3) as i32;
    let off = rnd(ri, 2, s ^ 25);
    let x = wu - off;
    let edge = |j: i32| (j as f32 + 0.45 * (rnd(ri, 10 + j.rem_euclid(n), s ^ 26) - 0.5)) / n as f32;
    let mut j = (x * n as f32).floor() as i32;
    if x < edge(j) {
        j -= 1;
    } else if x >= edge(j + 1) {
        j += 1;
    }
    let (x0, x1) = (edge(j), edge(j + 1));
    let id = hash(ri, 100 + j.rem_euclid(n), s ^ 27);
    let r1 = |k: u32| ((id >> (k * 4)) & 15) as f32 / 15.0;
    // Rounded-box distance to this sett: half-joint inset, worn corner radius, a hewn wobble along the faces.
    let jw = 0.0048 + 0.0018 * r1(0);
    let (cx, cy) = ((x0 + x1) * 0.5, (y0 + y1) * 0.5);
    let (hw, hh) = ((x1 - x0) * 0.5 - jw, (y1 - y0) * 0.5 - jw);
    let rad = 0.008 + 0.012 * r1(1);
    // Each sett sits a degree or two off square.
    let turn = 0.05 * (r1(7) - 0.5);
    let (px, py) = ((x - cx) - turn * (wv - cy) * 2.0, (wv - cy) + turn * (x - cx) * 0.5);
    // Hewn, not sawn: the ends a little out of parallel, the faces wandering at two scales.
    let taper = 0.12 * (r1(3) - 0.5) * (py / hh).clamp(-1.0, 1.0);
    let (qx, qy) = (px.abs() - hw * (1.0 + taper) + rad, py.abs() - hh + rad);
    let hewn = 0.0025 * fbm(u, v, 40, 3, 0.5, s ^ 28 ^ id) + 0.003 * fbm(u, v, 12, 2, 0.5, s ^ 41 ^ id);
    let sdf = qx.max(0.0).hypot(qy.max(0.0)) + qx.max(qy).min(0.0) - rad + hewn;
    let inside = smoothstep(0.0012, -0.0012, sdf);
    // Where the street dips: setts there have sunk, and water stands.
    let dip = smoothstep(0.0, 0.5, fbm(u, v, 3, 3, 0.5, s ^ 29));
    // Profile: quarter-round arris over about 18 mm, a domed crown, each sett sunk or rocked a little.
    let e = (-sdf / 0.016).clamp(0.0, 1.0);
    let arris = (1.0 - (1.0 - e) * (1.0 - e)).sqrt();
    let (nx, ny) = ((px / hw).clamp(-1.0, 1.0), (py / hh).clamp(-1.0, 1.0));
    let crown = 1.0 - 0.45 * (nx * nx + ny * ny);
    let sink = 0.07 * r1(2) * r1(3) + (0.1 + 0.25 * r1(4)) * dip * dip;
    let rock = 0.05 * ((r1(5) - 0.5) * nx + (r1(6) - 0.5) * ny);
    let worn = smoothstep(0.5, 0.95, crown * arris + 0.18 * fbm(u, v, 14, 3, 0.5, s ^ 40 ^ id)); // traffic polished the crowns, unevenly
    // Chipped arrises and corners: shell-shaped bites near the edge, fresher and paler stone inside them.
    let chip_n = fbm(u, v, 30, 3, 0.55, s ^ 30 ^ (id & 0xff));
    let chip = smoothstep(0.42 - 0.25 * r1(7), 0.62 - 0.25 * r1(7), chip_n) * (1.0 - smoothstep(0.25, 0.75, e));
    let pits = fbm(u, v, 160, 3, 0.5, s ^ 31);
    // Hewn faces: the sett-maker's pitching leaves broad bumps the traffic only half wore down.
    let hew = fbm(u, v, 36, 4, 0.5, s ^ 39 ^ id);
    let stone_h = 0.5 + 0.34 * arris * (0.55 + 0.45 * crown) - sink + rock - 0.16 * chip + 0.03 * hew * (1.0 - 0.7 * worn) + 0.012 * pits * (1.0 - worn);
    // Joint fill: grit and silt packed most of the way up, cupped in the middle, with the odd pebble standing in it.
    let peb = worley(u, v, 260, 1.0, s ^ 43);
    let pebble = smoothstep(0.4, 0.22, peb.f1 + 0.12 * gnoise(u, v, 900, s ^ 45)) * if (peb.id & 7) == 0 { 1.0 } else { 0.0 };
    let fill_h = 0.32 + 0.035 * fbm(u, v, 48, 3, 0.5, s ^ 32) - 0.03 * smoothstep(0.0, jw, sdf) + 0.05 * pebble;
    let h0 = fill_h + (stone_h.max(fill_h) - fill_h) * inside;
    // Granite: per-sett stone (grey, blue-grey, pink-grey, dark, pale), crystals of feldspar, quartz and mica.
    const PAL: [[f32; 3]; 6] = [[0.40, 0.40, 0.41], [0.35, 0.36, 0.38], [0.43, 0.40, 0.38], [0.30, 0.30, 0.31], [0.47, 0.46, 0.45], [0.39, 0.37, 0.36]];
    let base = mul3(pick(&PAL, id >> 20), 0.84 + 0.28 * r1(5));
    // Granite grain: interlocking angular crystals, each cell one mineral (pale feldspar, grey quartz, black biotite
    // flakes, dark hornblende), with a finer grain inside; the polished crowns show the crystals sharpest.
    let wq = gnoise(u, v, 90, s ^ 44);
    let gc = worley(u + 0.0015 * wq, v - 0.0015 * wq, 260, 1.0, s ^ 42);
    let gf = worley(u, v, 480, 1.0, s ^ 9);
    let mineral = match gc.id % 20 { 0..=2 => 0.62, 3 | 4 => 0.8, 5..=10 => 1.1, 11..=15 => 0.95, _ => 1.03 };
    let fine = 1.0 + 0.09 * (((gf.id >> 3) & 255) as f32 / 255.0 - 0.5) * 2.0;
    let seam_g = 0.93 + 0.07 * smoothstep(0.0, 0.08, gc.f2 - gc.f1);
    let grain = (1.0 + (mineral - 1.0) * (0.5 + 0.4 * worn)) * fine * seam_g;
    let tone = (0.9 + 0.14 * fbm(u, v, 24, 4, 0.5, s ^ 33 ^ id)) * grain;
    let mut stone_c = mul3(base, tone * (1.0 + 0.12 * worn) * (1.0 - 0.3 * (1.0 - arris)) * (1.0 - 0.16 * (1.0 - smoothstep(0.0, 0.04, -sdf))) * (1.0 + 0.1 * hew));
    stone_c = mix3(stone_c, mul3(base, 1.25), 0.6 * chip);
    // A few setts carry iron staining from the stone itself.
    if (id >> 28) == 0 {
        stone_c = mix3(stone_c, [0.42, 0.27, 0.16], 0.35 * smoothstep(-0.1, 0.5, fbm(u, v, 12, 3, 0.5, s ^ 34)));
    }
    let grit = mul3([0.25, 0.22, 0.18], 0.75 + 0.4 * (fbm(u, v, 96, 3, 0.5, s ^ 35) * 0.5 + 0.5));
    let sand = mix3(mul3(grit, 0.85 + 0.3 * gnoise(u, v, 700, s ^ 46).abs()), mul3(pick(&PAL, peb.id >> 4), 0.7), pebble);
    let mut a = mix3(sand, stone_c, inside);
    let mut r = 0.9 + (0.72 - 0.3 * worn - 0.9) * inside;
    // Old spills and tyre grime: dark smudges that cross setts and joints alike, a little glossier.
    let spill = smoothstep(0.5, 0.85, fbm(u, v, 5, 4, 0.55, s ^ 53));
    a = mul3(a, 1.0 - 0.3 * spill);
    r -= 0.12 * spill;
    // Moss in the joints the traffic does not reach, dark and soft.
    let moss = smoothstep(0.15, 0.55, fbm(u, v, 10, 3, 0.5, s ^ 36)) * smoothstep(0.35, 0.8, fbm(u, v, 80, 3, 0.5, s ^ 37) * 0.5 + 0.5) * (1.0 - inside);
    a = mix3(a, [0.13, 0.17, 0.07], 0.8 * moss);
    r = r.max(0.95 * moss + r * (1.0 - moss));
    // Standing water: a level that rises where the street dips; under it everything is dark and mirror-smooth.
    let level = 0.21 + 0.52 * dip.powf(1.4) + 0.012 * fbm(u, v, 6, 2, 0.5, s ^ 38);
    let depth = level - h0;
    let water = smoothstep(0.0, 0.012, depth);
    let damp = smoothstep(-0.05, 0.0, depth) * (1.0 - water);
    a = mul3(a, 1.0 - 0.28 * damp);
    // Under water the albedo is the stone itself, soaked: darker and richer in colour (water fills the micro-pores, so
    // the surface stops scattering white), with only a thin murky tint where it is deep. The water is not paint: what
    // makes it read is roughness near zero and a flat surface, so it mirrors the sky and catches lamps.
    let deep = smoothstep(0.0, 0.18, depth);
    let grey = (a[0] + a[1] + a[2]) / 3.0;
    let rich = [grey + (a[0] - grey) * 1.35, grey + (a[1] - grey) * 1.35, grey + (a[2] - grey) * 1.35];
    a = mix3(a, mix3(mul3(rich, 0.66), [0.1, 0.095, 0.08], 0.22 * deep), water);
    r = r * (1.0 - 0.5 * damp);
    // Mirror only where there is real depth: at the lip the surface still follows the stone, and a mirror on a
    // tilted lip throws pin-sharp glints that read as white specks.
    let mirror = smoothstep(0.004, 0.02, depth);
    r = r + (0.22 - r) * water;
    r = r + (0.02 - r) * mirror;
    let h = h0.max(level * water + h0 * (1.0 - water));
    Sample { albedo: a, height: h, rough: r.clamp(0.02, 1.0), metal: 0.0, iron: 0.0, porous: (0.2 + 0.3 * (1.0 - inside)) * (1.0 - water), water: mirror }
}

/// Riveted iron hull plate as it ages at sea: long strakes lapped one over the next, butts staggered, rivet rows inside
/// every seam. Rust starts where water sits and steel is worked, so it blooms from the seams and rivet heads and runs
/// down in streaks below them, thin tea-coloured trails from most rivets and heavy ones from a few; old chips have rusted
/// with short tails of their own. The paint is several ages at once: chalky and pale where the sun took it, each plate a
/// shade apart, overpaint patches rolled on in a fresher tin over old damage, which the seams are already rusting through.
fn hullplate(u: f32, v: f32, s: u32) -> Sample {
    let (pw, ph) = (1.0f32, 4.0f32);
    let strake = (v * ph + 0.5).floor() as i32;
    let shift = |k: i32| if k.rem_euclid(2) == 1 { 0.5 } else { 0.0 };
    let (x, y) = (u * pw + shift(strake), v * ph + 0.5);
    let (lu, lv) = (x - x.floor(), y - y.floor());
    let plate = (x.floor() as i32, strake.rem_euclid(ph as i32));
    let du = lu.min(1.0 - lu) / pw;
    let dv = lv.min(1.0 - lv) / ph;
    let seam_d = du.min(dv);
    let seam = smoothstep(0.0008, 0.0022, seam_d);
    let step = 1.0 / 28.0;
    let rin = 0.012;
    let near = |d: f32| (d - rin).abs();
    let along_u = |k: i32| (u / step + shift(k) / step / pw).fract() - 0.5;
    let along_v = (v / step).fract() - 0.5;
    let rr = 0.0042;
    let mut rivet = smoothstep(rr, rr * 0.6, (along_u(strake) * step).hypot(near(dv)));
    rivet = rivet.max(smoothstep(rr, rr * 0.6, (along_v * step).hypot(near(du))));
    // Rivet halos: the head and a ring of paint lifted round it.
    let halo_r = 0.0085;
    let halo = smoothstep(halo_r, rr, (along_u(strake) * step).hypot(near(dv))).max(smoothstep(halo_r, rr, (along_v * step).hypot(near(du))));
    let going = |uu: f32, vv: f32| smoothstep(-0.2, 0.4, gnoise(uu, vv, 6, s ^ 61));
    let here = going(u, v);
    // Blooms along the seams: blistered paint over rust, a band that swells and pinches along the seam.
    let band = 0.003 + 0.02 * smoothstep(0.0, 0.7, fbm(u, v, 18, 3, 0.5, s ^ 41));
    let bloom = smoothstep(band, band * 0.3, seam_d) * smoothstep(-0.3, 0.2, fbm(u, v, 64, 3, 0.5, s ^ 42)) * (0.25 + 0.75 * here);
    // Streaks: from each horizontal rivet row and lap seam above this point, running down the image.
    let mut streak = 0f32;
    let lmax = 0.22f32;
    let k_hi = (v * ph + 0.5).floor() as i32;
    for k in (k_hi - 1)..=k_hi {
        let vb = (k as f32 - 0.5) / ph; // the seam between strake k-1 (above) and k (below)
        for (row_v, owner) in [(vb - rin, k - 1), (vb + rin, k)] {
            let t = v - row_v;
            if t <= 0.0 || t > lmax {
                continue;
            }
            let a = along_u(owner);
            let m = ((u / step + shift(owner) / step / pw) - a - 0.5).round() as i32;
            let id = hash(m.rem_euclid(28), owner.rem_euclid(ph as i32) * 2 + (row_v > vb) as i32, s ^ 43);
            let g = (id & 255) as f32 / 255.0;
            let len = lmax * (0.2 + 0.8 * ((id >> 8) & 255) as f32 / 255.0);
            if t > len {
                continue;
            }
            let strength = (0.5 + 0.5 * g) * smoothstep(0.45 - 0.3 * going(u, row_v), 0.75 - 0.3 * going(u, row_v), g) * (0.3 + 0.7 * going(u, row_v)); // most rivets dry, about a third weep, a few heavily
            let tt = t / len;
            let wob = 0.0025 * gnoise(u, v, 48, s ^ 44) * tt;
            let w = 0.002 + 0.0065 * tt.sqrt();
            let lat = (a * step + wob).abs();
            let core = smoothstep(w, w * 0.25, lat).max(0.35 * smoothstep(w * 2.6, w, lat)); // a dense core in a thin haze
            let broken = 0.55 + 0.45 * smoothstep(-0.4, 0.3, gnoise(u * 3.0, v, 24, s ^ 45 ^ id));
            streak = streak.max(strength * (1.0 - tt).powf(1.4) * core * broken);
        }
        // The lap seam itself weeps a curtain of fine runs.
        let t = v - vb;
        if t > 0.0 && t < 0.11 {
            let curtain = smoothstep(0.15, 0.6, gnoise(u, vb + t * 0.05, 120, s ^ 46 ^ k.rem_euclid(4) as u32) * 0.5 + 0.5);
            // Only some lengths of a seam weep: where the caulking failed, over a plate's width or two.
            let weep = smoothstep(0.0, 0.45, gnoise(u, 0.37, 5, s ^ 58 ^ k.rem_euclid(4) as u32));
            let reach = weep * (0.02 + 0.09 * (gnoise(u, 0.37, 40, s ^ 47 ^ k.rem_euclid(4) as u32) * 0.5 + 0.5).powf(1.5));
            if reach > 0.002 {
                streak = streak.max(0.85 * curtain * (1.0 - t / reach).max(0.0).powf(1.1));
            }
        }
    }
    // Paint chips: clustered where the plate flexed or took knocks; old ones have rusted, a few fresh ones show steel.
    let warp = 0.05 * fbm(u, v, 6, 4, 0.5, s ^ 1);
    let zone = smoothstep(0.1, 0.5, fbm(u, v, 5, 4, 0.5, s ^ 10));
    let chip_at = |vv: f32| {
        let n = fbm(u + warp, vv, 40, 4, 0.55, s ^ 3);
        let seamy = 1.0 - smoothstep(0.0, 0.06, seam_d);
        smoothstep(0.58 - 0.3 * zone - 0.2 * seamy, 0.62 - 0.3 * zone - 0.2 * seamy, n)
    };
    let chip = chip_at(v);
    let fresh = smoothstep(0.55, 0.7, fbm(u, v, 9, 3, 0.5, s ^ 48));
    let mut tail = 0f32;
    for (k, d) in [0.006f32, 0.013, 0.022, 0.034, 0.05].iter().enumerate() {
        tail = tail.max(chip_at(v - d) * (1.0 - d / 0.06) * (0.8 - 0.1 * k as f32));
    }
    // Overpaint, one plate at a time: each plate has its own history, so its own patch (or none) in its own tin.
    // (one plate per strake per tile: a shifted strake's plate crosses the wrap, so its id comes from the strake alone)
    let pid = hash(plate.0.rem_euclid(1), strake.rem_euclid(ph as i32), s ^ 49);
    let pr = |k: u32| ((pid >> (k * 4)) & 15) as f32 / 15.0;
    // A patch is cut in by brush along the lap seam above it (a straight line just off the seam, the hand wavering a
    // little), rolled across the plate, and stops where the roller ran dry: feathered ends combed into vertical streaks.
    // Its foot is either cut in along the seam below or left ragged where the painter stopped.
    let wob = 0.02 * fbm(u, v, 9, 3, 0.5, s ^ 51) + 0.006 * gnoise(u, v, 40, s ^ 68);
    // The roller goes on in vertical passes a hand's width apart; each pass stops at its own length.
    let pass_w = 0.045;
    let xl = lu + wob;
    let pass = (xl / pass_w).floor() as i32;
    let ph_ = hash(pass.rem_euclid(64), strake.rem_euclid(ph as i32), s ^ 76);
    let pp = |k: u32| ((ph_ >> (k * 8)) & 255) as f32 / 255.0;
    let ax = 0.04 + 0.42 * pr(0);
    let bx = (ax + 0.24 + 0.42 * pr(1)).min(0.97);
    // past the last full pass the roller was running dry: a pass or two of thin, streaky paint
    let comb = gnoise_a(u, v, 260, 8, s ^ 69) * 0.5 + 0.5;
    let beyond = ((ax - xl).max(xl - bx) / pass_w).max(0.0);
    let across = if beyond <= 0.0 { 1.0 } else { smoothstep(0.0, 1.0, (1.0 - beyond / 2.2) - 0.55 * comb) };
    let top = 0.025 + 0.025 * pr(2) + if pr(3) > 0.8 { 0.15 * pp(0) } else { 0.0 };
    let hand = 0.003 * gnoise(u, v, 70, s ^ 70);
    let cut_top = smoothstep(top - 0.004, top + 0.004, lv + hand);
    let foot = if pr(2) < 0.5 {
        smoothstep(1.0 - top + 0.004, 1.0 - top - 0.004, lv - hand)
    } else {
        // each pass ends where the painter lifted the roller: a stepped, rounded foot
        let e = 0.42 + 0.4 * pr(3) + 0.1 * (pp(1) - 0.5) + 0.02 * fbm(u, v, 7, 3, 0.5, s ^ 71);
        let fl = (xl / pass_w).fract();
        let round = 0.025 * (1.0 - (2.0 * fl - 1.0).powi(2)).sqrt();
        smoothstep(e + round + 0.012, e + round - 0.012, lv)
    };
    let patch = if pr(4) < 0.5 { across * cut_top * foot } else { 0.0 };
    // each pass laid a slightly different film: faint vertical bands
    let film = 1.0 + 0.035 * (pp(2) - 0.5);
    let rolled = patch;
    // Touch-ups: on other plates the old chips were dabbed over by brush, a blob of new paint round each cluster,
    // its edge dragged by the bristles.
    let dab = if pr(6) < 0.5 {
        let drag = 0.06 * gnoise_a(u, v, 260, 30, s ^ 74);
        smoothstep(0.43 - 0.3 * zone, 0.5 - 0.3 * zone, fbm(u + warp, v, 40, 4, 0.55, s ^ 3) + drag)
    } else {
        0.0
    };
    let over = rolled.max(dab);
    // Where the new coat is thin (the dry ends, the ragged foot) the rust under it bleeds through, in broken spots;
    // the cut-in edge along the seam is a good edge and stays clean.
    let thin = smoothstep(0.1, 0.4, over) * smoothstep(0.75, 0.4, over);
    let bleed = thin * smoothstep(0.1, 0.5, gnoise(u, v, 110, s ^ 75)) * (0.3 + 0.7 * here) * (1.0 - cut_top * (1.0 - cut_top) * 4.0);
    // Rust coverage: seam blooms, rivet heads, rusted chips; the overpaint hides old chips but not the seams.
    // About half the rivet heads have rusted through their paint; the rest are still painted domes.
    let rivet_rust = here * smoothstep(-0.3, 0.2, gnoise(u, v, 56, s ^ 57));
    let rust_m = (bloom * (1.0 - 0.3 * over)).max(0.6 * bleed).max((rivet * 0.85 + halo * 0.35 * here * (1.0 - over)) * rivet_rust).max(chip * (1.0 - fresh) * (1.0 - over)).min(1.0);
    let bare_m = chip * fresh * (1.0 - over) * (1.0 - rust_m);
    let stain = (streak.max(0.7 * tail * (1.0 - fresh))) * (1.0 - 0.85 * over) * (1.0 - rust_m);
    // Paint: hull grey-green, chalked pale where the sun took it, each plate a shade apart, overpaint fresher and darker.
    // Sun and rain: a broad fade, washed into vertical runs where rain sheets down the plate.
    let wash = fbm_a(u, v, 48, 3, 3, s ^ 59);
    let fade = smoothstep(-0.35, 0.55, 0.75 * fbm(u, v, 2, 3, 0.5, s ^ 11) + 0.18 * wash);
    let plate_tone = 0.94 + 0.12 * pr(5);
    // each patch its own tin: a bluer or a greener grey, lighter or darker, and its own years of fade
    let tin = pr(7);
    let fresh_paint = mul3(mix3(mix3([0.10, 0.15, 0.18], [0.17, 0.19, 0.14], tin), [0.24, 0.26, 0.25], pr(5) * 0.6), 0.8 + 0.45 * pr(3));
    let patch_age = 0.25 + 0.6 * pr(0);
    let old = mix3([0.12, 0.16, 0.15], [0.30, 0.33, 0.31], 0.75 * fade);
    let chalk = smoothstep(0.2, 0.8, fbm_a(u, v, 96, 24, 3, s ^ 52) * 0.5 + 0.5) * fade;
    let mut paint = mul3(mix3(old, [0.38, 0.40, 0.38], 0.25 * chalk), plate_tone * (0.95 + 0.06 * fbm(u, v, 32, 3, 0.5, s ^ 5)));
    // The overpaint is rolled: stippled, thinner at its edges, and already weathering itself.
    let stipple = 0.94 + 0.08 * gnoise(u, v, 420, s ^ 54);
    let over_c = mix3(mix3(fresh_paint, old, 0.7 * fade * patch_age), [0.38, 0.40, 0.38], 0.12 * chalk * patch_age);
    paint = mix3(paint, mul3(over_c, stipple * film), over);
    // the chips under a patch still telegraph through it: faint darker pocks
    paint = mix3(paint, mul3(paint, 0.86), 0.5 * chip * over);
    // Brushed-on coats leave faint vertical drag marks and the odd run.
    paint = mul3(paint, 1.0 + 0.03 * gnoise(u, v, 300, s ^ 55) + 0.025 * fbm(u * 1.0, v, 160, 2, 0.5, s ^ 56));
    let lift = 0.2 * halo * (1.0 - over); // paint lifting round each rivet reads paler at its rim
    paint = mix3(paint, mul3(paint, 1.35), lift);
    let rl = ridged(u, v, 24, 5, s ^ 6);
    let rust = mix3(mix3([0.20, 0.09, 0.05], [0.47, 0.22, 0.09], rl), [0.33, 0.15, 0.07], smoothstep(0.3, 0.8, fbm(u, v, 64, 3, 0.5, s ^ 7) * 0.5 + 0.5));
    let steel = mul3([0.55, 0.55, 0.56], 0.9 + 0.12 * gnoise(u, v * 16.0, 32, s ^ 4));
    let tea = [0.40, 0.19, 0.08];
    // Trails are translucent: thin ones tint the paint, heavy ones carry real rust colour.
    let st = (stain * 1.2).min(1.0);
    let mut a = mix3(paint, mix3(mul3(paint, 0.85), tea, 0.55 + 0.4 * st), st);
    a = mix3(a, steel, bare_m);
    a = mix3(a, rust, rust_m);
    // Blisters: corrosion lifting the paint from below in pocks, thick along failing seams; the oldest have burst.
    let bl = worley(u, v, 340, 1.0, s ^ 63);
    let crowd = 1 + (here * 5.0) as u32;
    let blister = smoothstep(0.42, 0.12, bl.f1) * if (bl.id & 15) < crowd { 1.0 } else { 0.0 } * (1.0 - over);
    let burst = blister * if (bl.id >> 4) & 3 == 0 { 1.0 } else { 0.0 };
    a = mix3(a, mul3(a, 0.82), 0.6 * blister * (1.0 - smoothstep(0.0, 0.25, bl.f1)));
    a = mix3(a, rust, 0.8 * burst * smoothstep(0.25, 0.08, bl.f1));
    // Scrapes: long horizontal scores where fenders and mooring lines rubbed, cut through to grey primer.
    let sc = 1.0 - gnoise_a(u, v, 3, 220, s ^ 64).abs();
    let scrape = smoothstep(0.95, 0.99, sc) * smoothstep(0.25, 0.65, fbm(u, v, 4, 3, 0.5, s ^ 65)) * (1.0 - rust_m);
    a = mix3(a, mul3([0.40, 0.39, 0.36], 0.9 + 0.2 * gnoise(u, v, 500, s ^ 66)), 0.7 * scrape);
    let mut h = 0.36 + 0.28 * lv + 0.03 * (1.0 - rust_m) + 0.004 * over + 0.05 * bloom * rl - 0.025 * chip * (1.0 - over) - 0.008 * chip * over + 0.004 * stain;
    h = h * seam + 0.35 * (1.0 - seam);
    h += 0.25 * rivet;
    // Orange-peel in the paint film, the blisters standing proud, the scrapes cut in.
    h += 0.004 * gnoise(u, v, 640, s ^ 67) * (1.0 - rust_m) + 0.012 * blister * (1.0 - burst) - 0.006 * burst - 0.005 * scrape;
    let r = (0.5 + 0.12 * chalk - 0.1 * over + 0.2 * scrape) * (1.0 - rust_m - bare_m).max(0.0) + 0.9 * rust_m + 0.35 * bare_m + 0.08 * stain;
    let metal = bare_m + 0.5 * rivet * (1.0 - rust_m);
    Sample { albedo: a, height: h, rough: r.min(1.0), metal, iron: (bare_m + rust_m).min(1.0), porous: 0.1 + 0.6 * rust_m + 0.3 * stain, water: 0.0 }
}

fn silt(u: f32, v: f32, s: u32) -> Sample {
    let warp = fbm(u, v, 3, 4, 0.5, s ^ 1);
    let phase = v * 16.0 + 1.6 * warp + 0.3 * gnoise(u, v, 8, s ^ 2);
    let r = phase - phase.floor();
    let ripple = smoothstep(0.0, 0.72, r) * smoothstep(1.0, 0.78, r); // long stoss, short lee
    let mut h = 0.38 + 0.11 * ripple + 0.16 * fbm(u, v, 4, 6, 0.5, s ^ 3);
    let wet_c = [0.17, 0.15, 0.12];
    let silt_c = mul3([0.30, 0.26, 0.21], 0.9 + 0.15 * fbm(u, v, 128, 3, 0.5, s ^ 4));
    let dry_m = smoothstep(0.1, 0.45, fbm(u, v, 2, 5, 0.55, s ^ 5));
    let mut a = mix3(silt_c, mul3([0.42, 0.38, 0.32], 0.95 + 0.1 * gnoise(u, v, 300, s ^ 6)), dry_m);
    let mut rough = 0.5 + 0.4 * dry_m;
    // Dried patches crack into plates that curl a little at their edges.
    if dry_m > 0.0 {
        let c = worley(u, v, 22, 0.9, s ^ 7);
        let crack = smoothstep(0.035, 0.012, c.f2 - c.f1) * dry_m;
        let curl = smoothstep(0.12, 0.03, c.f2 - c.f1) * dry_m;
        h += 0.03 * curl - 0.12 * crack;
        a = mul3(a, 1.0 - 0.45 * crack);
    }
    // Shells and pebbles on the surface.
    let p = worley(u, v, 46, 1.0, s ^ 8);
    if (p.id & 31) < 2 && p.f1 < 0.13 {
        let dome = smoothstep(0.13, 0.03, p.f1);
        let shell = (p.id >> 4) & 1 == 0;
        a = mix3(a, if shell { [0.70, 0.66, 0.58] } else { [0.20, 0.20, 0.22] }, smoothstep(0.0, 0.3, dome));
        h += 0.12 * dome;
        rough = rough + ((if shell { 0.45 } else { 0.35 }) - rough) * dome;
    }
    // Water lies in the troughs of the wet part.
    let level = 0.37;
    if dry_m < 0.5 && h < level {
        let d = smoothstep(0.0, 0.04, level - h) * (1.0 - dry_m * 2.0);
        a = mix3(a, mul3(wet_c, 0.75), d);
        rough = rough + (0.03 - rough) * d;
        h = h + (level - h) * d;
    } else if dry_m < 0.5 {
        a = mix3(a, wet_c, 0.45 * (1.0 - dry_m * 2.0));
    }
    Sample { albedo: a, height: h, rough, metal: 0.0, iron: 0.0, porous: 0.9, water: 0.0 }
}

fn sailcloth(u: f32, v: f32, s: u32) -> Sample {
    let n = 256.0f32;
    // Hand-woven threads never run quite straight.
    let (x, y) = (u * n + 0.35 * gnoise(u, v, 12, s ^ 10), v * n + 0.35 * gnoise(u, v, 12, s ^ 11));
    let (i, j) = (x.floor() as i32, y.floor() as i32);
    let (lu, lv) = (x - x.floor(), y - y.floor());
    let ii = i.rem_euclid(n as i32);
    let jj = j.rem_euclid(n as i32);
    let warp_top = (ii + jj) % 2 == 0;
    // Thread thickness varies per thread and slubs along it.
    let tw = 0.42 + 0.12 * rnd(ii, 0, s ^ 1) + 0.08 * gnoise(u, v, 32, s ^ 2 ^ ii as u32);
    let tf = 0.42 + 0.12 * rnd(0, jj, s ^ 3) + 0.08 * gnoise(u, v, 32, s ^ 4 ^ jj as u32);
    let warp_prof = (1.0 - ((lu - 0.5).abs() / tw).min(1.0).powi(2)).max(0.0).sqrt();
    let weft_prof = (1.0 - ((lv - 0.5).abs() / tf).min(1.0).powi(2)).max(0.0).sqrt();
    let bulge_w = (std::f32::consts::PI * lv).sin();
    let bulge_f = (std::f32::consts::PI * lu).sin();
    let hw = warp_prof * (if warp_top { 0.55 + 0.3 * bulge_w } else { 0.3 });
    let hf = weft_prof * (if warp_top { 0.3 } else { 0.55 + 0.3 * bulge_f });
    let top = hw.max(hf);
    let thread_tone = if hw > hf { rnd(ii, 1, s ^ 5) } else { rnd(1, jj, s ^ 6) };
    let mut a = mul3([0.60, 0.55, 0.45], 0.82 + 0.25 * thread_tone + 0.18 * top);
    // Tide marks: rings where water spread and dried, each edge darker than its middle.
    // Stains: where water spread it yellowed the cloth, and the edge it dried at holds a soft brown line.
    let tide = fbm(u, v, 3, 5, 0.5, s ^ 7);
    let inside_st = smoothstep(0.02, 0.32, tide);
    let rim = smoothstep(0.07, 0.0, (tide - 0.1).abs()) * (0.5 + 0.5 * fbm(u, v, 24, 3, 0.5, s ^ 12));
    a = mix3(a, [a[0] * 0.95, a[1] * 0.88, a[2] * 0.74], 0.6 * inside_st);
    a = mix3(a, [0.40, 0.31, 0.21], 0.28 * rim);
    let mould = worley(u, v, 24, 1.0, s ^ 8);
    if (mould.id & 7) == 0 {
        let m = smoothstep(0.45, 0.05, mould.f1) * smoothstep(0.1, 0.5, gnoise(u, v, 300, s ^ 9).abs() + 0.3 * (0.45 - mould.f1));
        a = mix3(a, [0.20, 0.22, 0.17], 0.55 * m);
    }
    // Gloss wanders too: handled patches burnish smoother, stains dry stiff and dull.
    let wear = fbm(u, v, 5, 4, 0.5, s ^ 13);
    let rough = 0.8 + 0.1 * (1.0 - top) - 0.12 * smoothstep(0.1, 0.5, wear) + 0.08 * inside_st;
    Sample { albedo: a, height: 0.25 + 0.6 * top, rough, metal: 0.0, iron: 0.0, porous: 1.0, water: 0.0 }
}

/// Orb Clash's court, drawn once over the Floor disc's top face (48.4 studs across; Roblox X runs across the image and
/// +Z down it, so team 1, nearest the battle camera, owns the lower half). Every mark sits where the arena's parts put
/// it: outer line r 19.07, mid line r 11.37, half-court line along X from r 4.74 to 19.14, centre circle r 3.9-4.4,
/// start pads at (0, +-8) and (+-6, +-14), the team band between r 19.2 and 22.7. The slab is sealed concrete stained
/// a deep oxblood-umber, dark enough that every power glow outshines it; the lines are cream, not white, so they stay a
/// step below the effects. Paint wears where the orbs fight, and the orbs leave their skids.
fn court(u: f32, v: f32, s: u32) -> Sample {
    use std::f32::consts::TAU;
    const SPAN: f32 = 48.4;
    const PADS: [(f32, f32); 6] = [(0.0, 8.0), (-6.0, 14.0), (6.0, 14.0), (0.0, -8.0), (6.0, -14.0), (-6.0, -14.0)];
    let (x, z) = ((u - 0.5) * SPAN, (v - 0.5) * SPAN);
    let r = x.hypot(z);
    let ang = z.atan2(x);
    // Everything painted or driven stays inside the disc; the corners past it are plain slab under the rim wall, so
    // the map still wraps without a seam.
    let disc = smoothstep(24.0, 23.5, r);
    // Where the orbs fight: the middle of the court most, the start pads, and the lane between the two teams.
    let traffic_at = |x: f32, z: f32| {
        let mid = (-(x * x + z * z) / 150.0).exp();
        let pads = PADS.iter().map(|(px, pz)| (-((x - px).powi(2) + (z - pz).powi(2)) / 10.0).exp()).fold(0.0f32, f32::max);
        let lane = (-(x * x) / 40.0).exp() * smoothstep(17.0, 8.0, z.abs());
        (0.75 * mid + 0.55 * pads + 0.3 * lane).min(1.0)
    };
    let traffic = traffic_at(x, z);

    // ---- the slab ----
    // Acid stain takes unevenly: broad clouds between oxblood and umber, darker blooms where it pooled.
    let cloud = fbm(u, v, 3, 5, 0.55, s ^ 1);
    let pool = smoothstep(0.1, 0.55, fbm(u, v, 6, 4, 0.5, s ^ 2));
    let mut floor = mix3([0.345, 0.232, 0.167], [0.315, 0.158, 0.135], smoothstep(-0.35, 0.35, cloud));
    floor = mul3(floor, (1.0 - 0.15 * pool) * (0.96 + 0.08 * fbm(u, v, 24, 3, 0.5, s ^ 3)));
    // where the acid bit hardest it turned coppery, and it ran dark along veins in the slab
    floor = mix3(floor, [0.37, 0.22, 0.15], 0.45 * smoothstep(0.25, 0.6, fbm(u, v, 5, 5, 0.55, s ^ 25)));
    floor = mul3(floor, 1.0 - 0.12 * smoothstep(0.82, 0.95, ridged(u, v, 4, 5, s ^ 26)));
    // Ring zones a stain apart, as the old court alternated its discs; the collar under the team band darker again.
    let zone = smoothstep(7.25, 7.41, r) * smoothstep(11.45, 11.29, r) + smoothstep(15.32, 15.48, r) * smoothstep(19.15, 18.99, r);
    let collar = smoothstep(19.2, 19.35, r);
    floor = mul3(floor, 1.0 - 0.08 * zone - 0.12 * collar * disc);
    // Polished finish: the sand and the odd stone of the mix show through the cream, pale and dark.
    let agg = worley(u, v, 300, 1.0, s ^ 4);
    let agg_r = 0.12 + 0.3 * ((agg.id >> 12) & 255) as f32 / 255.0;
    let stone = smoothstep(agg_r, agg_r * 0.6, agg.f1) * if (agg.id & 7) < 2 { 1.0 } else { 0.0 };
    floor = mul3(floor, 1.0 + 0.22 * stone * (((agg.id >> 4) & 255) as f32 / 127.5 - 1.0) + 0.035 * gnoise(u, v, 640, s ^ 5));
    // Power-trowel swirls: overlapping arcs about a metre across, mostly seen as a change of sheen.
    let tw = worley(u, v, 15, 1.0, s ^ 6);
    let swirl_a = tw.dy.atan2(tw.dx) + (tw.id & 255) as f32 * 0.1;
    let swirl_k = 5.0 + 4.0 * ((tw.id >> 8) & 255) as f32 / 255.0;
    let swirl = ((tw.f1 * swirl_k + 0.5 * fbm(u, v, 30, 2, 0.5, s ^ 7)).fract() - 0.5).abs() * 2.0
        * smoothstep(-0.2, 0.8, swirl_a.sin()) * smoothstep(-0.3, 0.3, fbm(u, v, 8, 3, 0.5, s ^ 19));
    floor = mul3(floor, 1.0 + 0.02 * (swirl - 0.5));
    // Hairline shrinkage cracks, few and wandering.
    let crack = smoothstep(0.935, 0.975, ridged(u, v, 9, 4, s ^ 8)) * smoothstep(0.15, 0.55, fbm(u, v, 4, 3, 0.5, s ^ 9)) * disc;
    // Saw-cut control joints on a 12.1-stud grid, kept off the centre line, packed with grit; their arrises spalled here
    // and there.
    let jd = (x.abs() - 12.1).abs().min((z.abs() - 12.1).abs());
    let cut = smoothstep(0.05, 0.025, jd) * disc;
    let spall = smoothstep(0.16, 0.04, jd) * smoothstep(0.45, 0.65, fbm(u, v, 60, 3, 0.55, s ^ 10)) * disc * (1.0 - cut);
    let grit = 0.85 + 0.3 * (gnoise(u, v, 500, s ^ 11) * 0.5 + 0.5);

    // ---- the paint ----
    // Signed distance in studs to the painted marks (negative inside the paint).
    let ring = |r0: f32, w: f32| (r - r0).abs() - w * 0.5;
    let boxd = |qx: f32, qz: f32| qx.max(0.0).hypot(qz.max(0.0)) + qx.max(qz).min(0.0);
    let mut d = ring(19.07, 0.45).min(ring(11.37, 0.45)).min(ring(4.15, 0.5)).min(ring(23.0, 0.28));
    d = d.min(boxd((x.abs() - 11.94).abs() - 7.2, z.abs() - 0.25));
    // A dashed pinstripe where the old discs met at r 15.4: 80 dashes round.
    let fd = (ang / TAU * 80.0).rem_euclid(1.0) - 0.5;
    d = d.min(boxd(fd.abs() * TAU * 15.4 / 80.0 - 0.36, (r - 15.4).abs() - 0.11));
    // Ticks on the outer line every 7.5 degrees, pointing in.
    let ft = (ang / TAU * 48.0).rem_euclid(1.0) - 0.5;
    d = d.min(boxd(ft.abs() * TAU * 22.6 / 48.0 - 0.09, (r - 22.55).abs() - 0.4));
    // The start pads: a dashed ring each (a guide, a rank below the solid lines), tinted to its team (blue team 1,
    // rose team 2), muted.
    let (mut dp, mut team) = (9.0f32, 0.0f32);
    for (px, pz) in PADS {
        let (qx, qz) = (x - px, z - pz);
        let fp = (qz.atan2(qx) / TAU * 28.0).rem_euclid(1.0) - 0.5;
        let e = boxd(fp.abs() * TAU * 3.5 / 28.0 - 0.24, (qx.hypot(qz) - 3.5).abs() - 0.09);
        if e < dp {
            dp = e;
            team = if pz > 0.0 { 0.0 } else { 1.0 };
        }
    }
    let on_pad = if dp < d { 1.0 } else { 0.0 };
    let d_all = d.min(dp);
    // Edges: a fine crumble everywhere and real chips bitten out where the orbs clip them.
    let ragged = 0.016 * fbm(u, v, 320, 3, 0.55, s ^ 12) + 1.6 * (ridged(u, v, 40, 3, s ^ 13) - 0.8).max(0.0) * (0.4 + 0.6 * traffic);
    let de = d_all + ragged;
    let paint = smoothstep(0.02, -0.02, de) * disc;
    // Flakes where the paint lost its grip, crisp-edged holes inside the lines.
    // Flakes where the paint lost its grip: ragged holes of every size inside the lines, in clusters, most where the
    // orbs fight.
    let fl = worley(u, v, 70, 1.0, s ^ 14);
    let fl_r = 0.18 + 0.3 * ((fl.id >> 4) & 255) as f32 / 255.0;
    let fl_zone = smoothstep(0.1, 0.5, fbm(u, v, 12, 3, 0.5, s ^ 23) + 0.5 * traffic);
    let flake = smoothstep(fl_r, fl_r * 0.85, fl.f1 + 0.12 * fbm(u, v, 600, 2, 0.5, s ^ 15)) * if (fl.id & 3) == 0 { fl_zone } else { 0.0 };
    // Wear: the scrubber circling the court drags the paint thin in long arcs; where the orbs fight it is worn
    // through to the slab. The arcs come from noise laid round the centre (angle across, radius along).
    let scrub = gnoise_a(ang / TAU + 0.5, r / SPAN, 90, 70, s ^ 24) * 0.5 + 0.5;
    let wear_n = fbm(u, v, 14, 5, 0.55, s ^ 16) * 0.5 + 0.5 + 0.12 * gnoise(u, v, 180, s ^ 17) + 0.18 * (scrub - 0.5);
    let worn = smoothstep(0.72 - 0.3 * traffic, 0.76 - 0.3 * traffic, wear_n);
    let thin = smoothstep(0.5 - 0.3 * traffic, 0.72 - 0.3 * traffic, wear_n) * (1.0 - worn);
    let cover = paint * (1.0 - worn) * (1.0 - flake);
    let cream = mul3([0.60, 0.53, 0.42], 0.93 + 0.08 * fbm(u, v, 40, 3, 0.5, s ^ 18));
    let pad_c = mix3([0.40, 0.47, 0.55], [0.56, 0.37, 0.37], team);
    let paint_c = mix3(cream, mul3(pad_c, 0.93 + 0.08 * fbm(u, v, 40, 3, 0.5, s ^ 18)), on_pad);
    // Thin paint lets the slab show through it; where the paint has gone the pores keep a ghost of it.
    let mut a = mix3(floor, paint_c, cover * (1.0 - 0.35 * thin) * (1.0 - 0.25 * on_pad));
    a = mix3(a, mix3(floor, paint_c, 0.5), 0.22 * paint * worn);
    // Dirt banks against the raised paint edge on the slab side.
    let edge_dirt = smoothstep(0.1, 0.0, de) * smoothstep(-0.01, 0.02, de) * disc;
    a = mul3(a, 1.0 - 0.16 * edge_dirt);
    // Dust gathers against the rim wall, where nothing rolls.
    let rim_dust = smoothstep(21.8, 24.0, r) * (0.7 + 0.3 * fbm(u, v, 20, 3, 0.5, s ^ 27));
    a = mul3(a, 1.0 - 0.18 * rim_dust);

    // ---- what the orbs and the cleaners leave ----
    // Orb skids: short curved smears where an orb turned hard, heavy where it bit and fading out, fine striations
    // along the turn; most of them where the fighting is.
    let n = 9;
    let cell = SPAN / n as f32;
    let (gx, gz) = (u * n as f32, v * n as f32);
    let (cx, cz) = (gx.floor() as i32, gz.floor() as i32);
    let mut skid = 0f32;
    for oz in -1..=1 {
        for ox in -1..=1 {
            let (wx, wz) = ((cx + ox).rem_euclid(n), (cz + oz).rem_euclid(n));
            for k in 0..2u32 {
                let h = hash(wx, wz, s ^ 20 ^ (k * 7907));
                let r1 = |b: u32| ((h >> (b * 4)) & 15) as f32 / 15.0;
                // the feature point, in studs from this pixel
                let fx = ((cx + ox) as f32 + 0.1 + 0.8 * r1(0) - gx) * cell;
                let fz = ((cz + oz) as f32 + 0.1 + 0.8 * r1(1) - gz) * cell;
                if rnd(wx, wz, s ^ 21 ^ k) > 0.15 + 0.75 * traffic_at(x + fx, z + fz) {
                    continue;
                }
                let th = r1(2) * TAU;
                let side = if r1(3) > 0.5 { 1.0 } else { -1.0 };
                let rad = 2.0 + 7.0 * r1(4);
                let len = 1.5 + 3.5 * r1(5);
                let w = 0.4 + 0.5 * r1(6);
                let (tx, tz) = (th.cos(), th.sin());
                let (nx, nz) = (-tz * side, tx * side);
                // pixel relative to the arc's centre, and the feature point relative to it
                let (qx, qz) = (-fx - nx * rad, -fz - nz * rad);
                let (bx, bz) = (-nx * rad, -nz * rad);
                let lat = qx.hypot(qz) - rad;
                if lat.abs() > w {
                    continue;
                }
                let turn = (bx * qz - bz * qx).atan2(bx * qx + bz * qz) * side;
                let t = turn * rad / len + 0.5;
                if !(0.0..1.0).contains(&t) {
                    continue;
                }
                let along = smoothstep(0.0, 0.08, t) * (1.0 - t).powf(0.8);
                let across = smoothstep(w * 0.5, w * 0.1, lat.abs()) * (0.6 + 0.4 * smoothstep(w * 0.5, 0.0, lat.abs()));
                let li = (lat + 1.0) * 18.0;
                let (l0, l1) = (rnd(li as i32, (h & 1023) as i32, s ^ 22), rnd(li as i32 + 1, (h & 1023) as i32, s ^ 22));
                let stria = 0.45 + 0.55 * (l0 + (l1 - l0) * li.fract());
                skid = skid.max(along * across * stria * (0.5 + 0.5 * r1(7)));
            }
        }
    }
    skid *= disc;
    // The floor scrubber's tyres: a few long paired arcs circling the court, faint, with a tread beat along them.
    let mut tyre = 0f32;
    for k in 0..3u32 {
        let h = hash(k as i32, 7, s ^ 30);
        let r1 = |b: u32| ((h >> (b * 4)) & 15) as f32 / 15.0;
        let (ox, oz) = ((r1(0) - 0.5) * 6.0, (r1(1) - 0.5) * 6.0);
        let rad = 8.0 + 13.0 * r1(2);
        let (qx, qz) = (x - ox, z - oz);
        let a0 = r1(3) * TAU;
        let span = 2.2 + 2.4 * r1(4);
        let at = (qz.atan2(qx) - a0).rem_euclid(TAU);
        if at > span {
            continue;
        }
        let fade = smoothstep(0.0, 0.5, at) * smoothstep(span, span - 0.8, at);
        let lat = qx.hypot(qz) - rad;
        for off in [-0.75f32, 0.75] {
            let e = (lat - off).abs();
            let band = smoothstep(0.24, 0.16, e);
            let tread = 0.6 + 0.4 * smoothstep(0.3, 0.7, ((at * rad * 3.0 + e * 4.0).fract() - 0.5).abs() * 2.0);
            tyre = tyre.max(band * tread * fade);
        }
    }
    tyre *= disc * smoothstep(-0.2, 0.35, fbm(u, v, 10, 3, 0.5, s ^ 31));
    let rubber = [0.07, 0.055, 0.05];
    a = mix3(a, rubber, 0.55 * skid + 0.22 * tyre);
    // Cracks and joints last: they cut through everything, paint included.
    a = mix3(a, mul3(a, 0.6), crack);
    a = mix3(a, mul3(a, 0.84), 0.4 * spall);
    // the joints stay a quiet seam from the battle camera: darker, they read as floor tiles
    a = mix3(a, mul3(floor, 0.88 * grit), 0.7 * cut);

    // ---- relief and sheen ----
    let micro = 0.006 * fbm(u, v, 256, 3, 0.5, s ^ 40) + 0.004 * stone + 0.003 * swirl;
    let mut h = 0.55 + micro + 0.03 * cover * (1.0 - 0.5 * thin) - 0.05 * crack - 0.06 * spall;
    h = h * (1.0 - cut) + 0.3 * cut;
    // Sealed slab satin; paint a little glossier; scrubbed and worn-through paint rougher; skids burnished.
    let mut rough = 0.5 + 0.05 * swirl + 0.04 * cloud;
    rough += (0.37 + 0.04 * fbm(u, v, 40, 3, 0.5, s ^ 41) - rough) * cover;
    rough += 0.16 * paint * worn + 0.1 * paint * thin + 0.08 * edge_dirt + 0.12 * rim_dust;
    rough -= 0.1 * skid;
    rough = rough + (0.85 - rough) * crack.max(spall);
    rough = rough + (0.92 - rough) * cut;
    Sample { albedo: a, height: h, rough: rough.clamp(0.05, 1.0), metal: 0.0, iron: 0.0, porous: 0.15 + 0.45 * (1.0 - cover), water: 0.0 }
}

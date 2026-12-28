//! Scene nodes for one check, mirroring game_art.setup + _single_facts / _sprite_facts for a read-only look.

use crate::grid::{fake_pixel, own_size};
use crate::img::*;
use crate::measure::*;
use serde_json::{json, Map, Value};

pub struct Opts {
    pub size: i64,
    pub colours: Option<i64>,
    pub rows: i64,
    pub columns: i64,
    pub anchor: Option<String>,
    pub style: Option<String>,
    pub pad: Option<i64>,
    pub pow2: bool,
    pub key: Option<[u8; 3]>,
}

fn is_pow2(v: usize) -> bool {
    v & v.wrapping_sub(1) == 0
}

/// game_art.on_tile: a canvas engines cut tiles and sprites at; the room around the figure is meant.
fn on_tile(w: usize, h: usize) -> bool {
    const TILES: [usize; 8] = [8, 16, 24, 32, 48, 64, 96, 128];
    TILES.contains(&w) && TILES.contains(&h)
}

/// Notes setup() adds for a non-opaque input.
fn transparency_note(img: &Img, notes: &mut Vec<String>) {
    let min_a = img.px.iter().map(|p| p[3]).min().unwrap_or(255);
    if min_a < 255 {
        let (w, h) = (img.w, img.h);
        let corners = [0, w - 1, (h - 1) * w, (h - 1) * w + w - 1];
        if corners.iter().all(|&i| img.px[i][3] == 0) {
            notes.push("input already transparent".into());
        }
    }
}

/// game_art.BLIND: what can hide some facts, which ones, and the sentence that says so.
const EDGES: &[&str] = &["keySpill", "keySpillShare", "specks", "pinholes", "strayShare", "bumps", "outlineGap", "marginExcess",
    "haloShare", "haze", "bleedShare", "baselineOff", "centreOff", "scaleOff", "colourShift", "facingFlip"];
const BLIND: [(&str, &[&str], &str); 10] = [
    ("backdrop", EDGES, "Edges, margins, single pixels and how the frames line up: the picture is still on its background."),
    ("faint", EDGES, "Edges, margins, single pixels and how the frames line up: nothing in the picture is more than half opaque."),
    ("large", &["strayShare", "bumps", "outlineGap", "marginExcess"],
     "Single pixels, the outline and the margin: they are judged on pixel art up to 256 px."),
    ("scale", &["fakePixel", "overSize"],
     "Whether this is pixel art at its own size: it may be painted art with few colours, or pixels enlarged by an uneven \
factor such as 1.5. It is kept at the size it has; if it is one of these, give size."),
    ("shrunk", &[],
     "Whether this is painted art: it has few exact colours and no soft edge, as pixel art has, but is shaded like a \
painting, so it is meant to be 64 px. If it is pixel art at its own size, give its longest side as size."),
    ("palette", &["strayShare"], "Stray pixels: they are judged once the picture has no more colours than the target palette."),
    ("key", &["keySpill", "keySpillShare", "haloShare"],
     "A white, grey or black fringe: the colour this was cut out from is not known."),
    ("line", &["keySpill", "keySpillShare", "haloShare"],
     "Whether the green or magenta line around the figure belongs to it: in one exact colour it can be an outline or \
what is left of a screen. It is kept; if it is left over, cut the picture out again, closer to the figure."),
    ("touch", &["gridOff"],
     "Whether the frames were split in the right places: figures touch each other, or fewer than two stand apart. Count \
the frames; if they are wrong, give both rows and columns, or clear space between the figures."),
    ("tiles", &["uncut"],
     "Whether figures should have been cut out: no flat background with room around every figure was found, which is right for \
ground or water that fills its whole cell. If they are figures, give each some room on one plain colour."),
];

/// Null for every fact something hides (game_art.told), and the sentences for the answer (game_art.not_judged).
pub fn hide(nodes: &mut [Value]) -> Vec<&'static str> {
    let mut said = Vec::new();
    for (reason, facts, text) in BLIND {
        let mut any = false;
        for n in nodes.iter_mut() {
            if !n["attributes"]["blind"].as_array().is_some_and(|b| b.iter().any(|r| r == reason)) { continue; }
            any = true;
            let m = n["measurements"].as_object_mut().unwrap();
            for f in facts {
                if let Some(v) = m.get_mut(*f) { *v = Value::Null; }
            }
        }
        if any { said.push(text); }
    }
    said
}

/// The key and the note for what rim_key found; a line that may be drawn is no key.
fn rim_note(rim: Option<([u8; 3], bool)>, notes: &mut Vec<String>) -> Option<[u8; 3]> {
    let (k, drawn) = rim?;
    let what = if drawn { "a line in one exact colour runs around the figure and is kept" } else { "its rim still wears the screen it was cut from" };
    notes.push(format!("{what}: {},{},{}", k[0], k[1], k[2]));
    if drawn { None } else { Some(k) }
}

/// kind pixel or cutout: one image node.
pub fn single(img: &Img, kind: &str, o: &Opts) -> (Vec<Value>, Vec<String>) {
    let mut notes = Vec::new();
    let mut t = std::time::Instant::now();
    let bg = opaque_background(img);
    if bg == 0.0 { transparency_note(img, &mut notes); }
    let (w, h) = (img.w, img.h);
    let m = solid(img);
    let msum = count(&m);
    let long_side = bbox(&m, w, h).map_or(0, |(x0, y0, x1, y1)| (x1 - x0).max(y1 - y0)) as i64;
    let has_bg = bg > 0.0;
    let found = if has_bg || o.key.is_some() { None } else { rim_key(img) };
    let key = o.key.or(rim_note(found, &mut notes));
    let mut blind: Vec<&str> = Vec::new();
    if has_bg { blind.push("backdrop"); }
    let seen = seen_pixels(img);
    if seen > 0 && msum == 0 { blind.push("faint"); }
    let (halo_n, band) = if !has_bg { halo(img, key) } else { (0, 0) };
    lap("halo", &mut t);
    let specks = islands(img, if kind == "pixel" { 0.004 } else { 0.002 });
    lap("islands", &mut t);
    let sp = if !has_bg { spill(img, key) } else { 0 };
    lap("spill", &mut t);
    let mut f = Map::new();
    f.insert("width".into(), json!(w));
    f.insert("height".into(), json!(h));
    f.insert("opaqueBackground".into(), json!(bg));
    f.insert("seen".into(), json!(seen));
    f.insert("longSide".into(), json!(long_side));
    f.insert("keySpill".into(), json!(sp));
    f.insert("keySpillShare".into(), json!(pyround(sp as f64 / msum.max(1) as f64, 4)));
    f.insert("specks".into(), json!(specks));
    f.insert("pinholes".into(), json!(if !has_bg { pinholes(img) } else { 0 }));
    let side = if kind == "pixel" && on_tile(w, h) { None } else { cut_off(img) };
    f.insert("cutOff".into(), json!(side.is_some() as i64));
    f.insert("cutSide".into(), json!(side));
    if kind == "pixel" {
        let colours_target = o.colours.unwrap_or(16);
        let native = w.max(h) <= 256;
        let own = if native { Some(true) } else { own_size(img) };
        let (fake, g) = fake_pixel(img, own);
        lap("fake_pixel", &mut t);
        if !native { blind.push("large"); }
        let target = if o.size != 0 { o.size } else if own == Some(false) && fake == 0.0 { 64 } else { 0 };
        if own.is_none() && fake == 0.0 && target == 0 { blind.push("scale"); }
        let cols = colours(img) as i64;
        if own == Some(false) && fake == 0.0 && o.size == 0 && cols <= 256 && img.px.iter().all(|p| p[3] == 0 || p[3] == 255) { blind.push("shrunk"); }
        if cols > colours_target { blind.push("palette"); }
        let partial = img.px.iter().filter(|p| p[3] > 0 && p[3] < 255).count();
        let stray = if native && !has_bg && cols <= colours_target { strays(img) } else { 0 };
        let bump = if native && !has_bg { bumps(img) } else { 0 };
        let gap = if native && !has_bg { outline_gap(img) } else { 0.0 };
        lap("pixel facts", &mut t);
        f.insert("fakePixel".into(), json!(fake));
        f.insert("grid".into(), match g {
            None => Value::Null,
            Some(g) => {
                let r = |t: (f64, f64, f64)| json!([pyround(t.0, 2), pyround(t.1, 2), pyround(t.2, 2)]);
                json!({"x": r(g.x), "y": r(g.y)})
            }
        });
        f.insert("overSize".into(), json!(if target != 0 { (long_side - target).max(0) } else { 0 }));
        f.insert("targetSize".into(), json!(target));
        f.insert("colours".into(), json!(cols));
        f.insert("paletteOver".into(), json!((cols - colours_target).max(0)));
        f.insert("partialAlpha".into(), json!(partial));
        f.insert("strayShare".into(), json!(if native { pyround(stray as f64 / msum.max(1) as f64, 4) } else { 0.0 }));
        f.insert("bumps".into(), json!(bump));
        f.insert("outlineGap".into(), json!(gap));
        f.insert("marginExcess".into(), json!(if native && !has_bg && !on_tile(w, h) { margin_excess(img, 1, false) } else { 0.0 }));
    } else {
        let pad = o.pad.unwrap_or(4);
        let p2 = o.pow2 || (!has_bg && is_pow2(w) && is_pow2(h));
        let subject = if p2 { subject_pow2(o.size) - 2 * pad } else { o.size };
        f.insert("clearPixels".into(), json!(w * h - msum));
        f.insert("haloShare".into(), json!(pyround(halo_n as f64 / band.max(1) as f64, 4)));
        f.insert("haze".into(), json!(haze(img)));
        f.insert("overSize".into(), json!(if o.size != 0 { (long_side - subject).max(0) } else { 0 }));
        f.insert("marginExcess".into(), json!(if !has_bg { margin_excess(img, pad, p2) } else { 0.0 }));
        f.insert("bleedShare".into(), json!(if !has_bg { bleed_share(img) } else { 0.0 }));
        lap("cutout facts", &mut t);
        f.insert("pow2Miss".into(), json!((p2 && (!is_pow2(w) || !is_pow2(h))) as i64));
    }
    if key.is_none() && !has_bg { blind.push(if found.is_some() { "line" } else { "key" }); }
    let node = json!({"id": "image", "kind": if kind == "pixel" { "pixel-art" } else { "cutout" },
                      "attributes": {"file": "image.png", "blind": blind}, "measurements": f});
    (vec![node], notes)
}

// ------------------------------------------------------------------------------------------- sprites

type Box4 = (i64, i64, i64, i64);

struct Split {
    cells: Vec<Box4>,
    how: String,
    owner: Option<(Vec<u32>, Vec<u32>)>,
    off: Off,
}

/// game_art.refuse_grid: rows and columns that cannot be a sheet (Python answers those with a plain sentence).
pub fn refuses_grid(img: &Img, o: &Opts) -> bool {
    let (w, h, r, c) = (img.w as i64, img.h as i64, o.rows, o.columns);
    r < 0 || c < 0 || r.max(1).saturating_mul(c.max(1)) > 1000 || (r > 1 && h / r < 4) || (c > 1 && w / c < 4)
}

type Boxed = (usize, usize, usize, usize, u32);

/// What game_art.grid_off says about the asked grid; Unknown when whole frames may touch each other.
#[derive(PartialEq)]
enum Off { Fits, Unknown, Misses(String, String, i64) }

/// game_art.grid_off: how the asked grid misses the figures, when they sit in an even grid of their own.
fn grid_off(mask: &[bool], w: usize, h: usize, lines: &[Vec<Boxed>], rows: i64, columns: i64, used: bool) -> Off {
    let per = lines[0].len();
    let boxes: Vec<Boxed> = lines.iter().flatten().copied().collect();
    let r = if rows > 0 { rows as usize } else { lines.len() };
    let c = if columns > 0 { columns as usize } else { per };
    let sizes: Vec<f64> = boxes.iter().map(|b| ((b.2 - b.0) * (b.3 - b.1)) as f64).collect();
    let (least, most) = (sizes.iter().copied().fold(f64::MAX, f64::min), sizes.iter().copied().fold(0.0, f64::max));
    if (r, c) == (lines.len(), per) || lines.iter().any(|l| l.len() != per) || most > 2.5 * least { return Off::Fits; }
    let mut middles: Vec<Vec<f64>> = lines.iter().map(|l| {
        let mut at: Vec<f64> = l.iter().map(|b| (b.0 + b.2) as f64 / 2.0).collect();
        at.sort_by(|a, b| a.partial_cmp(b).unwrap());
        at
    }).collect();
    middles.push(lines.iter().map(|l| median(&l.iter().map(|b| (b.1 + b.3) as f64 / 2.0).collect::<Vec<_>>())).collect());
    for at in &middles {
        let steps: Vec<f64> = at.windows(2).map(|p| p[1] - p[0]).collect();
        let (near, far) = (steps.iter().copied().fold(f64::MAX, f64::min), steps.iter().copied().fold(f64::MIN, f64::max));
        if steps.len() > 1 && far > 1.25 * near { return Off::Fits; }
    }
    let (cw, ch) = (w / c, h / r);
    let cut = boxes.iter().any(|b| {
        (1..c).map(|n| n * cw).any(|x| b.0 < x && x < b.2
            && (b.1..b.3).filter(|y| mask[y * w + x]).count() as f64 >= 0.3 * (b.3 - b.1) as f64)
            || (1..r).map(|n| n * ch).any(|y| b.1 < y && y < b.3
                && (b.0..b.2).filter(|x| mask[y * w + x]).count() as f64 >= 0.3 * (b.2 - b.0) as f64)
    });
    let cells: std::collections::HashSet<(usize, usize)> = boxes.iter().map(|b| ((b.1 + b.3) / 2 / ch, (b.0 + b.2) / 2 / cw)).collect();
    if !cut && cells.len() == boxes.len() { return Off::Fits; }
    let mut spans = boxes.iter().flat_map(|b| [(b.2 - b.0) as f64 / cw as f64, (b.3 - b.1) as f64 / ch as f64]);
    let whole_frames = r % lines.len() == 0 && c % per == 0
        && spans.any(|n| n.round_ties_even() > 1.0 && (n - n.round_ties_even()).abs() <= 0.25);
    if (lines.len(), per) == (1, 1) || (used && whole_frames) { return Off::Unknown; }
    let said = |v: i64| if v > 0 { v.to_string() } else { "?".into() };
    Off::Misses(format!("{}x{}", said(rows), said(columns)), format!("{}x{per}", lines.len()), if cut && used { 2 } else { 1 })
}

fn figures(mask: &[bool], w: usize, h: usize, it: u32) -> (Vec<Boxed>, Vec<u32>) {
    let grown = if it > 0 { dilate(mask, w, h, it) } else { mask.to_vec() };
    let (lab, n, _) = label(&grown, w, h, false);
    let mut found = Vec::new();
    if n > 0 {
        let mut sizes = vec![0usize; n + 1];
        let mut bb = vec![(usize::MAX, usize::MAX, 0usize, 0usize); n + 1];
        for y in 0..h {
            for x in 0..w {
                let i = y * w + x;
                if mask[i] {
                    let l = lab[i] as usize;
                    sizes[l] += 1;
                    let b = &mut bb[l];
                    b.0 = b.0.min(x);
                    b.1 = b.1.min(y);
                    b.2 = b.2.max(x + 1);
                    b.3 = b.3.max(y + 1);
                }
            }
        }
        let mx = *sizes[1..].iter().max().unwrap() as f64;
        for l in 1..=n {
            if sizes[l] as f64 > 0.15 * mx {
                let b = bb[l];
                found.push((b.0, b.1, b.2, b.3, l as u32));
            }
        }
    }
    (found, lab)
}

/// game_art.split_sheet (figure split, exact grid or even grid).
fn split_sheet(img: &Img, rows: i64, columns: i64) -> Split {
    let (w, h) = (img.w, img.h);
    let bk = border_key(img);
    let cf = [bk.colour[0] as f32, bk.colour[1] as f32, bk.colour[2] as f32];
    // on an opaque sheet the figures are what differs from the colour its border has; a scene has no such colour
    let mut mask: Vec<bool> = if bk.opaque < 0.95 || bk.uniform <= 0.5 { solid(img) } else { img.px.iter().map(|&p| dist(p, cf) > 60.0).collect() };
    if mask.iter().all(|&m| m) { mask.fill(false); }
    let want = (rows * columns) as usize;
    let wide = 2.max((0.01 * w.max(h) as f64) as i64) as u32;
    let (mut boxes, mut labels) = figures(&mask, w, h, wide);
    if want > 0 && boxes.len() != want {
        let mut its: Vec<u32> = vec![wide / 2, wide / 4, 2, 1];
        its.sort_unstable_by(|a, b| b.cmp(a));
        its.dedup();
        for it in its {
            let (tried, lab) = figures(&mask, w, h, it);
            if tried.len() == want {
                boxes = tried;
                labels = lab;
                break;
            }
        }
    }
    let mut lines: Vec<Vec<Boxed>> = Vec::new();
    let mut off = Off::Fits;
    if !boxes.is_empty() {
        let heights = median(&boxes.iter().map(|b| (b.3 - b.1) as f64).collect::<Vec<_>>());
        let cy = |b: &(usize, usize, usize, usize, u32)| (b.1 + b.3) as f64 / 2.0;
        boxes.sort_by(|a, b| cy(a).partial_cmp(&cy(b)).unwrap());
        let mut cur = vec![boxes[0]];
        for b in &boxes[1..] {
            if cy(b) - cy(cur.last().unwrap()) > heights * 0.5 {
                lines.push(std::mem::take(&mut cur));
            }
            cur.push(*b);
        }
        lines.push(cur);
        for line in lines.iter_mut() {
            line.sort_by_key(|b| b.0);
        }
        off = grid_off(&mask, w, h, &lines, rows, columns, want > 0 && boxes.len() != want);
    }
    let one = boxes.len() == 1 && rows.max(columns) > 1;
    if boxes.len() < 2 && (rows, columns) != (1, 1) && off == Off::Fits && (boxes.is_empty() || (rows <= 0 && columns <= 0)) { off = Off::Unknown; }
    if !boxes.is_empty() && (want == 0 || boxes.len() == want) && !one {
        let per = lines[0].len();
        if lines.iter().all(|l| l.len() == per) && w % per == 0 && h % lines.len() == 0 {
            let (gw, gh) = (w / per, h / lines.len());
            let mut ok = true;
            let mut exact = Vec::new();
            for (r, line) in lines.iter().enumerate() {
                for (c, b) in line.iter().enumerate() {
                    let e = (c * gw, r * gh, (c + 1) * gw, (r + 1) * gh);
                    ok &= e.0 <= b.0 && b.2 <= e.2 && e.1 <= b.1 && b.3 <= e.3;
                    exact.push((e.0 as i64, e.1 as i64, e.2 as i64, e.3 as i64));
                }
            }
            if ok {
                let how = format!("{} figures on an exact {}x{} grid", exact.len(), lines.len(), per);
                return Split { cells: exact, how, owner: None, off };
            }
        }
        let cw = ((boxes.iter().map(|b| b.2 - b.0).max().unwrap() as f64 * 1.12) as i64) + 8 + 2 * wide as i64;
        let ch = ((boxes.iter().map(|b| b.3 - b.1).max().unwrap() as f64 * 1.12) as i64) + 8 + 2 * wide as i64;
        let (mut cells, mut ids) = (Vec::new(), Vec::new());
        for line in &lines {
            let cx: Vec<f64> = line.iter().map(|b| (b.0 + b.2) as f64 / 2.0).collect();
            let fit: Vec<f64> = if line.len() > 1 {
                let n = cx.len() as f64;
                let km = (n - 1.0) / 2.0;
                let ym = cx.iter().sum::<f64>() / n;
                let (mut sxy, mut sxx) = (0.0, 0.0);
                for (k, y) in cx.iter().enumerate() {
                    sxy += (k as f64 - km) * (y - ym);
                    sxx += (k as f64 - km).powi(2);
                }
                let slope = sxy / sxx;
                (0..cx.len()).map(|k| ym + slope * (k as f64 - km)).collect()
            } else {
                cx.clone()
            };
            let bottom = median(&line.iter().map(|b| b.3 as f64).collect::<Vec<_>>());
            for (b, x) in line.iter().zip(fit) {
                let x0 = (x - cw as f64 / 2.0).round_ties_even() as i64;
                let y0 = (bottom + 0.06 * ch as f64 - ch as f64).round_ties_even() as i64;
                cells.push((x0, y0, x0 + cw, y0 + ch));
                ids.push(b.4);
            }
        }
        let how = format!("{} figures found ({} rows)", cells.len(), lines.len());
        return Split { cells, how, owner: Some((labels, ids)), off };
    }
    let rows = if rows > 0 { rows } else { 1 };
    let columns = if columns > 0 { columns } else { 1.max(boxes.len() as i64) };
    let (cw, ch) = (w as i64 / columns, h as i64 / rows);
    let cells = (0..rows).flat_map(|r| (0..columns).map(move |c| (c * cw, r * ch, (c + 1) * cw, (r + 1) * ch))).collect();
    Split { cells, how: format!("even {rows}x{columns} grid"), owner: None, off }
}

const T: usize = 48;

/// game_art.thumb: the figure fit in 48x48, feet on the bottom, premultiplied float RGBA.
fn thumb(img: &Img, b: (usize, usize, usize, usize)) -> Vec<[f32; 4]> {
    let mut out = vec![[0f32; 4]; T * T];
    let (x0, y0, x1, y1) = b;
    let (bw, bh) = (x1 - x0, y1 - y0);
    let s = (T as f64 / bw as f64).min(T as f64 / bh as f64);
    let nw = 1.max((bw as f64 * s).round_ties_even() as usize);
    let nh = 1.max((bh as f64 * s).round_ties_even() as usize);
    let crop = crop_cell(img, (x0 as i64, y0 as i64, x1 as i64, y1 as i64), None);
    let small = premultiplied_resize(&crop, nw, nh);
    let ox = (T - nw) / 2;
    for y in 0..nh {
        for x in 0..nw {
            let p = small.px[y * nw + x];
            let a = p[3] as f32 / 255.0;
            out[(T - nh + y) * T + ox + x] = [p[0] as f32 / 255.0 * a, p[1] as f32 / 255.0 * a, p[2] as f32 / 255.0 * a, a];
        }
    }
    out
}

fn thumb_dist(a: &[[f32; 4]], b: &[[f32; 4]], mirror_a: bool) -> f64 {
    let (mut s, mut cover) = (0f64, 0usize);
    for y in 0..T {
        for x in 0..T {
            let pa = a[y * T + if mirror_a { T - 1 - x } else { x }];
            let pb = b[y * T + x];
            if pa[3].max(pb[3]) > 0.5 { cover += 1; }
            for c in 0..4 { s += (pa[c] - pb[c]).abs() as f64; }
        }
    }
    s / (4 * cover.max(1)) as f64
}

fn facing_flags(thumbs: &[Vec<[f32; 4]>]) -> Vec<i64> {
    let n = thumbs.len();
    let mut flags = vec![0; n];
    if n < 3 { return flags; }
    for a in 0..n {
        let others: Vec<usize> = (0..n).filter(|&b| b != a).collect();
        let own = median(&others.iter().map(|&b| thumb_dist(&thumbs[a], &thumbs[b], false)).collect::<Vec<_>>());
        let mir = median(&others.iter().map(|&b| thumb_dist(&thumbs[a], &thumbs[b], true)).collect::<Vec<_>>());
        flags[a] = (mir < 0.8 * own && own - mir > 0.015) as i64;
    }
    flags
}

fn figure_box(img: &Img) -> Option<(usize, usize, usize, usize)> {
    let m: Vec<bool> = if opaque_background(img) > 0.0 {
        let c = border_key(img).colour;
        let cf = [c[0] as f32, c[1] as f32, c[2] as f32];
        img.px.iter().map(|&p| dist(p, cf) > 60.0).collect()
    } else {
        solid(img)
    };
    bbox(&m, img.w, img.h)
}

struct Row {
    bg: f64,
    halo: f64,
    spill: f64,
    baseline: f64,
    top: f64,
    cx: f64,
    height: f64,
    area: f64,
    specks: usize,
    haze: usize,
    partial: usize,
    mean: [f64; 3],
    touches: i64,
    thumb: Option<Vec<[f32; 4]>>,
}

/// game_art.cut_off: the side where the picture's edge slices through the figure.
fn cut_off(img: &Img) -> Option<&'static str> {
    let (w, h) = (img.w, img.h);
    let m: Vec<bool> = if opaque_background(img) > 0.0 {
        let c = border_key(img).colour;
        let c = [c[0] as f32, c[1] as f32, c[2] as f32];
        img.px.iter().map(|&p| dist(p, c) > 60.0).collect()
    } else {
        img.px.iter().map(|p| p[3] > 250).collect()
    };
    let (x0, y0, x1, y1) = bbox(&m, w, h)?;
    let column = |x: usize| (0..h).filter(|y| m[y * w + x]).count();
    let row = |y: usize| (0..w).filter(|x| m[y * w + x]).count();
    let deep = |n: usize| (n - 1).min(3.max(n / 50));
    [("left", column(0), column(deep(w)), y1 - y0, w - x1, w),
     ("right", column(w - 1), column(w - 1 - deep(w)), y1 - y0, x0, w),
     ("top", row(0), row(deep(h)), x1 - x0, h - y1, h)].into_iter()
        .find(|&(_, edge, inside, tall, room, n)| {
            let least = 6f64.max(0.4 * tall as f64).max(0.6 * inside as f64);
            room as f64 >= 2f64.max(0.02 * n as f64) && edge as f64 >= least
        }).map(|s| s.0)
}

/// game_art.seen_pixels: how much there is to see, soft art included.
fn seen_pixels(img: &Img) -> usize {
    if opaque_background(img) > 0.0 {
        let c = border_key(img).colour;
        let c = [c[0] as f32, c[1] as f32, c[2] as f32];
        img.px.iter().filter(|&&p| dist(p, c) > 12.0).count()
    } else {
        img.px.iter().filter(|p| p[3] > 16).count()
    }
}

/// game_art.missing_frames: empty cells that should hold a frame.
fn missing_frames(cells: &[Box4], seen: &[usize]) -> Vec<bool> {
    let mut rows: Vec<(i64, Vec<usize>)> = Vec::new();
    for (i, c) in cells.iter().enumerate() {
        match rows.iter_mut().find(|r| r.0 == c.1) { Some(r) => r.1.push(i), None => rows.push((c.1, vec![i])) }
    }
    let last: Vec<Option<usize>> = rows.iter().map(|r| r.1.iter().rev().copied().find(|&i| seen[i] > 0)).collect();
    let mut out = vec![false; cells.len()];
    for (n, (_, row)) in rows.iter().enumerate() {
        for &i in row {
            out[i] = seen[i] == 0 && match last[n] {
                Some(l) => i < l || rows.len() == 1,
                None => last[n..].iter().any(|l| l.is_some()),
            };
        }
    }
    out
}

/// game_art.still: every frame shows the same picture in the same place.
fn still(frames: &[Img], boxes: &[Option<(usize, usize, usize, usize)>]) -> bool {
    let shots: Vec<(&Img, (usize, usize, usize, usize))> = frames.iter().zip(boxes).filter_map(|(f, b)| b.map(|b| (f, b))).collect();
    let Some((first, a)) = shots.first() else { return false };
    let at = |f: &Img, x: usize, y: usize| { let p = f.px[y * f.w + x]; if p[3] == 0 { [0; 4] } else { p } };
    shots.len() > 1 && shots[1..].iter().all(|(f, b)| {
        b.2 - b.0 == a.2 - a.0 && b.3 - b.1 == a.3 - a.1 && b.0.abs_diff(a.0) <= 1 && b.1.abs_diff(a.1) <= 1
            && (0..b.3 - b.1).all(|y| (0..b.2 - b.0).all(|x| at(f, b.0 + x, b.1 + y) == at(first, a.0 + x, a.1 + y)))
    })
}

/// game_art.tight_backdrop, for one cell: a flat colour goes around its figure with less room than border_key wants.
fn tight_backdrop(cell: &Img, colour: [u8; 3]) -> bool {
    let c = colour.map(|v| v as f32);
    let flat = |x: usize, y: usize| { let p = cell.px[y * cell.w + x]; p[3] == 255 && dist(p, c) < 12.0 };
    let (r, b) = (cell.w - 1, cell.h - 1);
    if dist([colour[0], colour[1], colour[2], 0], [255.0, 0.0, 255.0]) < 12.0 && flat(0, 0) && flat(r, 0) && flat(0, b) && flat(r, b) { return true; }
    let rest: Vec<bool> = (0..cell.w * cell.h).map(|i| !flat(i % cell.w, i / cell.w)).collect();
    let (_, _, pieces) = label(&rest, cell.w, cell.h, true);
    let main = pieces[1..].iter().max().copied().unwrap_or(0);
    if (main as f64) < 0.75 * count(&rest) as f64 { return false; }
    for depth in 0..(cell.w.min(cell.h) + 1) / 2 {
        let (x1, y1) = (cell.w - depth, cell.h - depth);
        let (mut on, mut all) = (0usize, 0usize);
        for y in depth..y1 {
            for x in depth..x1 {
                if y == depth || y + 1 == y1 || x == depth || x + 1 == x1 { all += 1; on += flat(x, y) as usize; }
            }
        }
        let share = on as f64 / all as f64;
        if share < 0.8 { return depth > 0 && share >= 0.2; }
    }
    true
}

/// kind sprites: frame nodes plus the sheet node.
pub fn sprites(img: &Img, o: &Opts) -> (Vec<Value>, Vec<String>) {
    let mut notes = Vec::new();
    if opaque_background(img) == 0.0 { transparency_note(img, &mut notes); }
    let anchor = o.anchor.clone().unwrap_or_else(|| "feet".into());
    let pixel = o.style.as_deref() == Some("pixel");
    let colours_target = o.colours.unwrap_or(24);
    let split = split_sheet(img, o.rows, o.columns);
    let bk = border_key(img);
    let mut fill = if bk.opaque > 0.95 && bk.uniform > 0.8 { Some(bk.colour) } else { None };
    let mut room = 0;
    if fill.is_none() && bk.opaque > 0.95 && split.cells.len() > 1 {
        let edge = border(img, 1).colour;
        if split.cells.iter().all(|&bx| tight_backdrop(&crop_cell(img, bx, None), edge)) { (fill, room) = (Some(edge), 8); }
    }
    let mut frames = Vec::new();
    for (i, &bx) in split.cells.iter().enumerate() {
        let mut cell = crop_cell(img, bx, fill);
        if let Some((lab, ids)) = &split.owner {
            let (x0, y0, _, _) = bx;
            for y in 0..cell.h {
                let sy = y0 + y as i64;
                if sy < 0 || sy >= img.h as i64 { continue; }
                for x in 0..cell.w {
                    let sx = x0 + x as i64;
                    if sx < 0 || sx >= img.w as i64 { continue; }
                    let l = lab[sy as usize * img.w + sx as usize];
                    if l > 0 && l != ids[i] {
                        cell.px[y * cell.w + x] = match fill { Some(f) => [f[0], f[1], f[2], 255], None => [0; 4] };
                    }
                }
            }
        }
        if room > 0 { cell = crop_cell(&cell, (-room, -room, cell.w as i64 + room, cell.h as i64 + room), fill); }
        frames.push(cell);
    }
    notes.push(format!("split: {}", split.how));
    if let Off::Misses(asked, found, _) = &split.off {
        notes.push(format!("the figures sit in {found} (rows x columns), not in the {asked} given"));
    }
    // an opaque sheet without a backdrop: nothing will be cut out of it. Pixel tiles of ground or water are meant to be so
    let uncut = if fill.is_some() || img.px.iter().any(|p| p[3] < 128) { 0 } else { frames.iter().filter(|f| opaque_background(f) == 0.0).count() };
    let tiles = uncut > 0 && o.rows > 0 && o.columns > 0 && (pixel || colours(img) <= 256);
    let rims: Vec<_> = if fill.is_some() || o.key.is_some() { Vec::new() }
        else { frames.iter().filter_map(rim_key).collect() };
    // a selection goes around some frames only: a rim is a leftover when a frame has it mixed with the figure
    let found = rims.iter().find(|r| !r.1).or(rims.first()).copied();
    let key = o.key.or(rim_note(found, &mut notes));

    let boxes: Vec<_> = frames.iter().map(figure_box).collect();
    let seen: Vec<usize> = frames.iter().map(seen_pixels).collect();
    let missing = missing_frames(&split.cells, &seen);
    let mut rows: Vec<Option<Row>> = Vec::new();
    for (f, fig) in frames.iter().zip(&boxes) {
        let mut m = solid(f);
        if let (Some((line, _)), None) = (found, key) {  // game_art.body: the figure without the line around it
            let bare: Vec<bool> = f.px.iter().zip(&m).map(|(p, &on)| on && p[..3] != line).collect();
            if bare.contains(&true) { m = bare; }
        }
        let Some(b) = bbox(&m, f.w, f.h) else { rows.push(None); continue };
        let (mut sx, mut n) = (0f64, 0usize);
        let mut mean = [0f64; 3];
        for y in 0..f.h {
            for x in 0..f.w {
                let i = y * f.w + x;
                if m[i] {
                    sx += x as f64;
                    n += 1;
                    for c in 0..3 { mean[c] += (f.px[i][c] as f32 / 255.0) as f64; }
                }
            }
        }
        mean.iter_mut().for_each(|v| *v /= n as f64);
        let bg = opaque_background(f);
        let (hn, band) = if bg == 0.0 { halo(f, key) } else { (0, 0) };
        let sp = if bg == 0.0 { spill(f, key) } else { 0 };
        rows.push(Some(Row {
            bg,
            halo: pyround(hn as f64 / band.max(1) as f64, 4),
            spill: pyround(sp as f64 / n.max(1) as f64, 4),
            baseline: b.3 as f64,
            top: b.1 as f64,
            cx: sx / n as f64,
            height: (b.3 - b.1) as f64,
            area: n as f64,
            specks: islands(f, if pixel { 0.004 } else { 0.002 }),
            haze: haze(f),
            partial: f.px.iter().filter(|p| p[3] > 0 && p[3] < 255).count(),
            mean,
            touches: (!tiles && fig.is_some_and(|b| b.0 == 0 || b.1 == 0 || b.2 == f.w || b.3 == f.h)) as i64,
            thumb: if bg == 0.0 { Some(thumb(f, b)) } else { None },
        }));
    }
    let ok: Vec<&Row> = rows.iter().flatten().collect();
    let posed = !ok.is_empty() && ok.iter().all(|r| r.thumb.is_some());
    let thumbs: Vec<Vec<[f32; 4]>> = if posed { ok.iter().map(|r| r.thumb.clone().unwrap()).collect() } else { Vec::new() };
    let flips = if posed { facing_flags(&thumbs) } else { vec![0; ok.len()] };
    let mut motion = 0.0;
    if posed && thumbs.len() >= 2 {
        let steps: Vec<f64> = (0..thumbs.len() - 1).map(|k| thumb_dist(&thumbs[k], &thumbs[k + 1], false)).collect();
        motion = pyround(median(&steps), 4);
    }
    let figs: Vec<f64> = boxes.iter().flatten().map(|b| (b.3 - b.1) as f64).collect();
    let over = if o.size != 0 && !figs.is_empty() { (median(&figs).ceil() as i64 - o.size).max(0) } else { 0 };
    let med = |f: &dyn Fn(&Row) -> f64| if ok.is_empty() { 0.0 } else { median(&ok.iter().map(|r| f(r)).collect::<Vec<_>>()) };
    let hmed = if ok.is_empty() { 1.0 } else { med(&|r| r.height) };
    let smed = if ok.is_empty() { 1.0 } else { med(&|r| r.area.sqrt()) };
    let feet = anchor == "feet";
    let ypos = |r: &Row| if feet { r.baseline } else { (r.top + r.baseline) / 2.0 };
    let base = med(&|r| ypos(r));
    let cxm = med(&|r| r.cx);
    let meanm = [med(&|r| r.mean[0]), med(&|r| r.mean[1]), med(&|r| r.mean[2])];
    let mut nodes = Vec::new();
    let mut k = 0usize;
    for (i, r) in rows.iter().enumerate() {
        let id = format!("f{i:02}");
        if seen[i] == 0 {
            nodes.push(json!({"id": id, "kind": "empty-frame", "attributes": {}, "measurements": {"empty": 1, "missing": missing[i] as i64}}));
            continue;
        }
        let Some(r) = r else {
            let mut m = Map::new();
            for k in ["empty", "opaqueBackground", "haloShare", "specks", "keySpillShare", "haze", "partialAlpha", "baselineOff", "centreOff",
                      "scaleOff", "colourShift", "touchesEdge", "facingFlip", "offPalette"] { m.insert(k.into(), json!(0)); }
            nodes.push(json!({"id": id, "kind": "frame", "attributes": {"file": format!("frames/{id}.png"), "blind": ["faint"]}, "measurements": m}));
            continue;
        };
        let none = anchor == "none";
        let mut m = Map::new();
        m.insert("empty".into(), json!(0));
        m.insert("opaqueBackground".into(), json!(r.bg));
        m.insert("haloShare".into(), json!(r.halo));
        m.insert("specks".into(), json!(r.specks));
        m.insert("keySpillShare".into(), json!(r.spill));
        m.insert("haze".into(), json!(r.haze));
        m.insert("partialAlpha".into(), json!(if pixel { r.partial } else { 0 }));
        m.insert("baselineOff".into(), json!(if !none { pyround((ypos(r) - base).abs() / hmed, 4) } else { 0.0 }));
        m.insert("centreOff".into(), json!(if !none { pyround((r.cx - cxm).abs() / hmed, 4) } else { 0.0 }));
        m.insert("scaleOff".into(), json!(pyround((r.area.sqrt() / smed - 1.0).abs(), 4)));
        let shift = (0..3).map(|c| (r.mean[c] - meanm[c]).abs()).fold(0.0, f64::max);
        m.insert("colourShift".into(), json!(pyround(shift, 4)));
        m.insert("touchesEdge".into(), json!(r.touches));
        m.insert("facingFlip".into(), json!(flips.get(k).copied().unwrap_or(0)));
        m.insert("offPalette".into(), json!(0.0));
        let blind = if r.bg > 0.0 { vec!["backdrop"] } else if key.is_none() { vec![if found.is_some() { "line" } else { "key" }] } else { vec![] };
        nodes.push(json!({"id": id, "kind": "frame", "attributes": {"file": format!("frames/{id}.png"), "blind": blind}, "measurements": m}));
        k += 1;
    }
    let mut sheet_cols = 0i64;
    if pixel && !frames.is_empty() {
        let mut seen = vec![0u64; (1 << 24) / 64];
        for f in &frames {
            for p in &f.px {
                if p[3] < 128 { continue; }
                let c = ((p[0] as usize) << 16) | ((p[1] as usize) << 8) | p[2] as usize;
                if seen[c >> 6] & (1 << (c & 63)) == 0 { seen[c >> 6] |= 1 << (c & 63); sheet_cols += 1; }
            }
        }
    }
    let mut sm = Map::new();
    sm.insert("frames".into(), json!(frames.len()));
    let mut blind = Vec::new();
    if split.off == Off::Unknown { blind.push("touch"); }
    if tiles { blind.push("tiles"); }
    let (asked, found, off) = if let Off::Misses(a, f, n) = split.off { (a, f, n) } else { Default::default() };
    sm.insert("gridAsked".into(), json!(asked));
    sm.insert("gridFound".into(), json!(found));
    sm.insert("gridOff".into(), json!(off));
    sm.insert("uncut".into(), json!(if tiles { 0 } else { uncut }));
    sm.insert("figures".into(), json!(seen.iter().filter(|&&n| n > 0).count()));
    sm.insert("still".into(), json!(still(&frames, &boxes) as i64));
    sm.insert("paletteOver".into(), json!(if pixel { (sheet_cols - colours_target).max(0) } else { 0 }));
    sm.insert("colours".into(), json!(sheet_cols));
    sm.insert("overSize".into(), json!(over));
    sm.insert("facingOffReference".into(), json!(0));
    sm.insert("loopSeam".into(), json!(0.0));
    sm.insert("motion".into(), json!(motion));
    nodes.push(json!({"id": "sheet", "kind": "sprite-sheet", "attributes": {"frames": frames.len(), "anchor": anchor, "blind": blind}, "measurements": sm}));
    (nodes, notes)
}

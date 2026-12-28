//! motion-forge: a motion description (beats: anticipate, strike, hold, settle, tremble, snap, vanish, appear, move)
//! compiled into game keyframes, with the animation rules applied and checked instead of hoped for:
//!
//!   - every strike is preceded by an anticipation that moves the other way along the strike's axis, at least 3 frames
//!   - strikes are fast (4 frames or less), stretch along their motion on the way and squash on the impact
//!   - an impact strike lands on a held frame (2-5 frames) with a white flash on its first frame
//!   - squash and stretch keep the orb's volume (sx * sy * sz near 1)
//!   - the clip settles back to rest with an overshoot, unless it loops or says it keeps its last pose
//!
//! The output is the Orb Clash clip format (src/shared/Art/Orbs/Clips.luau: channels sx sy sz air lunge side pitch yaw
//! bank blink flash, keys { time, value, ease }), so `Animator:play(id)` plays it with nothing uploaded; a 30 fps sampled
//! JSON for any other engine; and a timing strip per clip (silhouettes every other frame, beat bands, channel curves).
//!
//!   motion-forge make SPEC.json --out DIR
//!   motion-forge rules
//!
//! One JSON document on stdout; exit 0 when every clip passes, 1 when a clip fails a rule, 2 on bad input.

use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Instant;

const FPS: f32 = 30.0;
const FRAME: f32 = 1.0 / FPS;
const CH: [&str; 11] = ["sx", "sy", "sz", "air", "lunge", "side", "pitch", "yaw", "bank", "blink", "flash"];

fn rest(c: &str) -> f32 {
    match c {
        "sx" | "sy" | "sz" | "blink" => 1.0,
        _ => 0.0,
    }
}

/// The scale channel that runs along a motion axis.
fn scale_of(axis: &str) -> &'static str {
    match axis {
        "lunge" => "sz",
        "side" => "sx",
        _ => "sy",
    }
}

#[derive(Clone)]
struct Key {
    t: f32,
    v: f32,
    ease: &'static str,
}

struct Beat {
    kind: String,
    t0: f32,
    t1: f32,
    axis: &'static str,
    delta: f32,
}

struct Clip {
    id: String,
    keys: BTreeMap<&'static str, Vec<Key>>,
    beats: Vec<Beat>,
    length: f32,
    looped: bool,
    keep: bool,
}

impl Clip {
    fn set(&mut self, c: &'static str, t: f32, v: f32, ease: &'static str) {
        let ks = self.keys.entry(c).or_insert_with(|| vec![Key { t: 0.0, v: rest(c), ease: "linear" }]);
        if let Some(last) = ks.last_mut() {
            if (last.t - t).abs() < 1e-4 {
                last.v = v;
                last.ease = ease;
                return;
            }
        }
        ks.push(Key { t, v, ease });
    }
}

fn ease(name: &str, u: f32) -> f32 {
    let u = u.clamp(0.0, 1.0);
    match name {
        "in" => u * u * u,
        "out" => 1.0 - (1.0 - u).powi(3),
        "inout" => u * u * (3.0 - 2.0 * u),
        "back" => {
            let c = 1.9;
            1.0 + (c + 1.0) * (u - 1.0).powi(3) + c * (u - 1.0).powi(2)
        }
        "elastic" => {
            if u <= 0.0 || u >= 1.0 {
                u
            } else {
                2f32.powf(-9.0 * u) * ((u * 10.0 - 0.75) * std::f32::consts::TAU / 3.0).sin() + 1.0
            }
        }
        "hold" => {
            if u >= 1.0 {
                1.0
            } else {
                0.0
            }
        }
        _ => u,
    }
}

/// Exactly Clips.sample: the value of a channel at time t.
fn sample(ks: &[Key], t: f32) -> f32 {
    if t <= ks[0].t {
        return ks[0].v;
    }
    for i in 1..ks.len() {
        if t <= ks[i].t {
            let a = &ks[i - 1];
            let u = (t - a.t) / (ks[i].t - a.t).max(1e-6);
            return a.v + (ks[i].v - a.v) * ease(ks[i].ease, u);
        }
    }
    ks[ks.len() - 1].v
}

fn ease_name(s: &str) -> Result<&'static str, String> {
    Ok(match s {
        "in" => "in",
        "out" => "out",
        "inout" => "inout",
        "back" => "back",
        "elastic" => "elastic",
        "hold" => "hold",
        "linear" => "linear",
        other => return Err(format!("unknown ease {other:?}")),
    })
}

fn chan(s: &str) -> Result<&'static str, String> {
    CH.iter().find(|c| **c == s).copied().ok_or(format!("unknown channel {s:?} (channels: {})", CH.join(" ")))
}

/// Volume-keeping scales: `along` on the axis's scale channel, the other two at 1/sqrt(along).
fn squash(axis: &str, along: f32) -> [(&'static str, f32); 3] {
    let other = 1.0 / along.max(0.05).sqrt();
    let a = scale_of(axis);
    let mut out = [("sx", other), ("sy", other), ("sz", other)];
    for o in out.iter_mut() {
        if o.0 == a {
            o.1 = along;
        }
    }
    out
}

fn compile(spec: &Value) -> Result<Clip, String> {
    let id = spec["id"].as_str().ok_or("a clip needs an id")?.to_string();
    let beats = spec["beats"].as_array().ok_or(format!("{id}: beats is a list"))?;
    let mut clip = Clip { id: id.clone(), keys: BTreeMap::new(), beats: Vec::new(), length: 0.0, looped: spec["loop"].as_bool().unwrap_or(false), keep: spec["end"].as_str() == Some("keep") };
    let mut pose: BTreeMap<&'static str, f32> = CH.iter().map(|c| (*c, rest(c))).collect();
    let mut time = 0.0f32;
    let read_pose = |b: &Value| -> Result<Vec<(&'static str, f32)>, String> {
        let mut out = Vec::new();
        if let Some(p) = b["pose"].as_object() {
            for (k, v) in p {
                out.push((chan(k)?, v.as_f64().ok_or(format!("{k} is a number"))? as f32));
            }
        }
        Ok(out)
    };
    for (i, b) in beats.iter().enumerate() {
        let kind = b["do"].as_str().ok_or(format!("{id}: beat {i} needs do"))?.to_string();
        let dur = b["t"].as_f64().ok_or(format!("{id}: beat {i} needs t (seconds)"))? as f32;
        if dur <= 0.0 {
            return Err(format!("{id}: beat {i} has no length"));
        }
        let given = read_pose(b)?;
        let user_ease = b["ease"].as_str().map(ease_name).transpose()?;
        let t0 = time;
        let t1 = time + dur;
        // each beat starts from the pose the last one left: pin every animated channel there, so a later key never
        // drifts back across an earlier beat (a vanish stays gone through the snap after it)
        let keyed: Vec<&'static str> = clip.keys.keys().copied().collect();
        for c in keyed {
            if clip.keys[c].last().map(|k| k.t < t0 - 1e-4).unwrap_or(false) {
                clip.set(c, t0, pose[c], "linear");
            }
        }
        let mut axis = "air";
        let mut delta = 0.0;
        match kind.as_str() {
            "anticipate" => {
                // Coil against the strike that follows: if the beat names no position on the strike's axis, the rule
                // picks one a third of the strike's travel the other way; the scales compress along that axis.
                let next = beats[i + 1..].iter().find(|n| n["do"] == "strike");
                let strike_pose = next.map(&read_pose).transpose()?.unwrap_or_default();
                let (ax, sd) = dominant(&strike_pose, &pose);
                axis = ax;
                let mut target = given.clone();
                if !target.iter().any(|(c, _)| *c == ax) && sd.abs() > 1e-4 {
                    target.push((ax, pose[ax] - 0.33 * sd));
                }
                let coil = b["coil"].as_f64().unwrap_or(0.8) as f32;
                for (c, v) in target.iter().chain(squash(ax, coil).iter()) {
                    if given.iter().any(|(g, _)| g == c) && ["sx", "sy", "sz"].contains(c) && target.iter().all(|(t, _)| t != c) {
                        continue;
                    }
                    clip.set(c, t1, *v, user_ease.unwrap_or("inout"));
                    pose.insert(c, *v);
                }
                for (c, v) in &given {
                    clip.set(c, t1, *v, user_ease.unwrap_or("inout"));
                    pose.insert(c, *v);
                }
                delta = pose[ax] - sample_at(&clip, ax, t0);
            }
            "strike" => {
                let (ax, sd) = dominant(&given, &pose);
                axis = ax;
                delta = sd;
                let impact = beats.get(i + 1).map(|n| n["do"] == "hold").unwrap_or(false);
                let e = user_ease.unwrap_or(if impact { "in" } else { "out" });
                // stretch along the motion on the way, squash on landing if it lands on a hold
                let stretch = b["stretch"].as_f64().unwrap_or(1.32) as f32;
                let mid = t0 + dur * 0.6;
                for (c, v) in squash(ax, stretch) {
                    clip.set(c, mid, v, "out");
                }
                let land = if impact { b["squash"].as_f64().unwrap_or(0.7) as f32 } else { 1.0 };
                for (c, v) in squash(ax, land) {
                    clip.set(c, t1, v, "out");
                    pose.insert(c, v);
                }
                for (c, v) in &given {
                    clip.set(c, t1, *v, e);
                    pose.insert(c, *v);
                }
                if impact && b["flash"].as_bool().unwrap_or(true) {
                    clip.set("flash", t1 - FRAME * 0.5, pose["flash"], "linear");
                    clip.set("flash", t1, 0.65, "hold");
                    pose.insert("flash", 0.65);
                }
            }
            "hold" => {
                // the impact frame holds; the squash eases back a little and the flash dies inside it
                for c in CH {
                    if clip.keys.contains_key(c) {
                        let v = match c {
                            "flash" => 0.0,
                            "sx" | "sy" | "sz" => pose[c] + (1.0 - pose[c]) * 0.15,
                            _ => pose[c],
                        };
                        clip.set(c, t1, v, if c == "flash" { "out" } else { "linear" });
                        pose.insert(c, v);
                    }
                }
                for (c, v) in &given {
                    clip.set(c, t1, *v, user_ease.unwrap_or("linear"));
                    pose.insert(c, *v);
                }
            }
            "settle" => {
                // back to rest (or to the named pose) with an overshoot: positions "back", scales spring
                let mut target: BTreeMap<&'static str, f32> = BTreeMap::new();
                for c in CH {
                    if clip.keys.contains_key(c) {
                        target.insert(c, rest(c));
                    }
                }
                for (c, v) in &given {
                    target.insert(c, *v);
                }
                for (c, v) in target {
                    let e = user_ease.unwrap_or(if ["sx", "sy", "sz"].contains(&c) { "elastic" } else { "back" });
                    clip.set(c, t1, v, e);
                    pose.insert(c, v);
                }
            }
            "tremble" => {
                let c = chan(b["channel"].as_str().unwrap_or("side"))?;
                let amp = b["amp"].as_f64().unwrap_or(0.04) as f32;
                let base = pose[c];
                let n = (dur * FPS).round().max(2.0) as usize;
                for k in 1..=n {
                    let decay = 1.0 - k as f32 / n as f32;
                    let v = if k == n { base } else { base + amp * decay.max(0.35) * if k % 2 == 0 { 1.0 } else { -1.0 } };
                    clip.set(c, t0 + dur * k as f32 / n as f32, v, "linear");
                }
                axis = c;
            }
            "snap" => {
                // stepped: the pose jumps on the beat's last frame, no in-betweens (a cut, not a move)
                for (c, v) in &given {
                    clip.set(c, t1 - FRAME, pose[c], "linear");
                    clip.set(c, t1, *v, "hold");
                    pose.insert(c, *v);
                }
            }
            "vanish" => {
                // to a sliver on the vertical, eyes shut: the orb leaves the frame like a cut
                for (c, v) in [("sx", 0.1), ("sz", 0.1), ("sy", 1.7), ("blink", 0.0)] {
                    clip.set(c, t1, v, user_ease.unwrap_or("in"));
                    pose.insert(c, v);
                }
                for (c, v) in &given {
                    clip.set(c, t1, *v, "hold");
                    pose.insert(c, *v);
                }
            }
            "appear" => {
                // from the sliver, overshoot wide, spring to round
                let mid = t0 + dur * 0.4;
                for (c, v) in [("sx", 1.28), ("sz", 1.28), ("sy", 0.62), ("blink", 1.0)] {
                    clip.set(c, mid, v, "out");
                }
                for (c, v) in [("sx", 1.0), ("sz", 1.0), ("sy", 1.0)] {
                    clip.set(c, t1, v, "elastic");
                    pose.insert(c, v);
                }
                pose.insert("blink", 1.0);
                for (c, v) in &given {
                    clip.set(c, t1, *v, user_ease.unwrap_or("out"));
                    pose.insert(c, *v);
                }
            }
            "move" => {
                for (c, v) in &given {
                    clip.set(c, t1, *v, user_ease.unwrap_or("inout"));
                    pose.insert(c, *v);
                }
            }
            other => return Err(format!("{id}: beat {i} does {other:?}; beats are anticipate strike hold settle tremble snap vanish appear move")),
        }
        clip.beats.push(Beat { kind, t0, t1, axis, delta });
        time = t1;
    }
    clip.length = time;
    // every channel holds through to the end of the clip
    for ks in clip.keys.values_mut() {
        let last = ks[ks.len() - 1].clone();
        if last.t < time - 1e-4 {
            ks.push(Key { t: time, v: last.v, ease: "linear" });
        }
    }
    Ok(clip)
}

fn sample_at(clip: &Clip, c: &str, t: f32) -> f32 {
    clip.keys.get(c).map(|ks| sample(ks, t)).unwrap_or(rest(c))
}

/// The strike's main axis: the positional channel it moves furthest, and how far.
fn dominant(target: &[(&'static str, f32)], pose: &BTreeMap<&'static str, f32>) -> (&'static str, f32) {
    let mut best = ("air", 0.0f32);
    for (c, v) in target {
        if ["air", "lunge", "side"].contains(c) {
            let d = v - pose[c];
            if d.abs() > best.1.abs() {
                best = (c, d);
            }
        }
    }
    best
}

// ---- the rules ----------------------------------------------------------------------------------------------------
fn judge(clip: &Clip, fit: Option<f32>) -> (Vec<String>, Vec<String>) {
    let mut fails = Vec::new();
    let mut warns = Vec::new();
    for (i, b) in clip.beats.iter().enumerate() {
        if b.kind != "strike" {
            continue;
        }
        let dur = b.t1 - b.t0;
        if dur > FRAME * 4.0 + 1e-3 {
            fails.push(format!("slow strike: beat {i} takes {:.0} frames; a strike reads as a hit in 4 frames or less", dur * FPS));
        }
        match i.checked_sub(1).map(|p| &clip.beats[p]) {
            Some(a) if a.kind == "anticipate" => {
                if a.t1 - a.t0 < FRAME * 3.0 - 1e-3 {
                    fails.push(format!("short anticipation: beat {} is {:.1} frames; the eye needs 3 to read the coil", i - 1, (a.t1 - a.t0) * FPS));
                }
                if b.delta.abs() > 1e-3 && a.delta * b.delta >= 0.0 {
                    fails.push(format!("anticipation goes the same way as the strike on {} (beat {}), so it reads as a stutter", b.axis, i - 1));
                } else if b.delta.abs() > 1e-3 && a.delta.abs() < 0.15 * b.delta.abs() {
                    warns.push(format!("faint anticipation: beat {} coils {:.2} against a strike of {:.2} on {}", i - 1, a.delta.abs(), b.delta.abs(), b.axis));
                }
            }
            _ => fails.push(format!("no anticipation: strike beat {i} comes from nowhere; put an anticipate beat before it")),
        }
        match clip.beats.get(i + 1) {
            Some(h) if h.kind == "hold" => {
                let f = (h.t1 - h.t0) * FPS;
                if !(1.9..=5.1).contains(&f) {
                    fails.push(format!("impact hold of {f:.1} frames after strike {i}; 2-5 frames lets the hit land without stalling"));
                }
            }
            _ => warns.push(format!("strike {i} has no impact hold: fine for a whip, a hit needs 2-5 held frames")),
        }
    }
    // a vanish deliberately leaves the orb's volume (it becomes a sliver, then nothing) until the appear's overshoot
    let mut gone: Vec<(f32, f32)> = Vec::new();
    for (i, b) in clip.beats.iter().enumerate() {
        if b.kind == "vanish" {
            let back = clip.beats[i..].iter().find(|a| a.kind == "appear").map(|a| a.t0 + (a.t1 - a.t0) * 0.4).unwrap_or(clip.length);
            gone.push((b.t0, back));
        }
    }
    let n = (clip.length * 60.0).ceil() as usize;
    let mut worst: f32 = 1.0;
    for k in 0..=n {
        let t = k as f32 / 60.0;
        if gone.iter().any(|(a, b)| t > *a && t < *b) {
            continue;
        }
        let vol = sample_at(clip, "sx", t) * sample_at(clip, "sy", t) * sample_at(clip, "sz", t);
        if (vol - 1.0).abs() > (worst - 1.0).abs() {
            worst = vol;
        }
    }
    if !(0.8..=1.22).contains(&worst) {
        fails.push(format!("volume: the orb's volume reaches {worst:.2}x; squash and stretch should keep it near 1"));
    }
    if !clip.looped && !clip.keep {
        let off: Vec<String> = clip
            .keys
            .iter()
            .filter(|(c, ks)| {
                let mut d = ks[ks.len() - 1].v - rest(c);
                if ["pitch", "yaw", "bank"].contains(c) {
                    // a whole turn is back at rest
                    d = (d + std::f32::consts::PI).rem_euclid(std::f32::consts::TAU) - std::f32::consts::PI;
                }
                d.abs() > 0.02
            })
            .map(|(c, ks)| format!("{c}={:.2}", ks[ks.len() - 1].v))
            .collect();
        if !off.is_empty() {
            fails.push(format!("does not settle: it ends at {} instead of rest; add a settle beat or say \"end\": \"keep\"", off.join(" ")));
        }
    }
    if let Some(fit) = fit {
        if clip.length > fit + 0.02 {
            fails.push(format!("too long: {:.2} s for a cue of {fit:.2} s", clip.length));
        }
    }
    // dead air: a stretch with nothing moving that no hold or snap asked for
    let mut still = 0.0f32;
    let mut prev: Vec<f32> = CH.iter().map(|c| sample_at(clip, c, 0.0)).collect();
    let mut t = FRAME;
    while t <= clip.length {
        let now: Vec<f32> = CH.iter().map(|c| sample_at(clip, c, t)).collect();
        let moved = now.iter().zip(&prev).any(|(a, b)| (a - b).abs() > 0.002);
        let asked = clip.beats.iter().any(|b| (b.kind == "hold" || b.kind == "snap") && t > b.t0 && t <= b.t1);
        still = if moved || asked { 0.0 } else { still + FRAME };
        if still > 0.35 {
            warns.push(format!("dead air: nothing moves for {:.2} s around {t:.2} s", still));
            break;
        }
        prev = now;
        t += FRAME;
    }
    (fails, warns)
}

// ---- outputs -------------------------------------------------------------------------------------------------------
fn num(v: f32) -> String {
    let s = format!("{v:.3}");
    let s = s.trim_end_matches('0').trim_end_matches('.').to_string();
    if s == "-0" {
        "0".into()
    } else {
        s
    }
}

fn luau(clips: &[(Clip, &Value)]) -> String {
    let mut s = String::new();
    // nonstrict: each key is a mixed tuple { t, v, "ease" } that strict mode cannot type
    s.push_str("--!nonstrict\n-- Power clips compiled by Neyvia motion-forge from a motion description (beats), in the Clips.luau format.\n");
    s.push_str("-- Merge into Clips.list (for id, clip in PowerClips do Clips.list[id] = clip end) and play with Animator:play(id).\n");
    s.push_str("-- Do not hand-edit: change the description and rebuild; the rules (anticipation, impact hold, settle, volume) are checked there.\n");
    s.push_str("return {\n");
    for (c, spec) in clips {
        let name = spec["name"].as_str().unwrap_or(&c.id);
        let text = spec["text"].as_str().unwrap_or("");
        s.push_str(&format!("\t{} = {{\n", c.id));
        s.push_str(&format!("\t\tname = {:?}, kin = \"any\", length = {}, loop = {},\n", name, num(c.length), c.looped));
        if !text.is_empty() {
            s.push_str(&format!("\t\ttext = {:?},\n", text));
        }
        if let (Some(p), Some(ph)) = (spec["power"].as_str(), spec["phase"].as_str()) {
            s.push_str(&format!("\t\tpower = {:?}, phase = {:?}, plays = {:?},\n", p, ph, spec["for"].as_str().unwrap_or("owner")));
        }
        // when the blow lands (PowerFx starts the target's clip and the impact ring then) and the fast beats an
        // afterimage trails (strike, move, appear: a recoil snap stays crisp)
        let impact = c.beats.iter().find(|b| b.kind == "strike").map(|b| b.t1)
            .or_else(|| c.beats.first().filter(|b| b.kind == "snap").map(|b| b.t0));
        if let Some(t) = impact {
            s.push_str(&format!("\t\timpact = {},\n", num(t)));
        }
        let fast: Vec<String> = c.beats.iter().filter(|b| matches!(b.kind.as_str(), "strike" | "move" | "appear"))
            .map(|b| format!("{{ {}, {} }}", num(b.t0), num(b.t1))).collect();
        if !fast.is_empty() {
            s.push_str(&format!("\t\tfast = {{ {} }},\n", fast.join(", ")));
        }
        s.push_str("\t\tkeys = {\n");
        for c_name in CH {
            if let Some(ks) = c.keys.get(c_name) {
                let parts: Vec<String> = ks
                    .iter()
                    .enumerate()
                    .map(|(i, k)| if i == 0 { format!("{{ {}, {} }}", num(k.t), num(k.v)) } else { format!("{{ {}, {}, \"{}\" }}", num(k.t), num(k.v), k.ease) })
                    .collect();
                s.push_str(&format!("\t\t\t{} = {{ {} }},\n", c_name, parts.join(", ")));
            }
        }
        s.push_str("\t\t},\n\t},\n");
    }
    s.push_str("}\n");
    s
}

// ---- timing strip --------------------------------------------------------------------------------------------------
struct Canvas {
    w: usize,
    h: usize,
    px: Vec<[u8; 3]>,
}

impl Canvas {
    fn new(w: usize, h: usize, bg: [u8; 3]) -> Canvas {
        Canvas { w, h, px: vec![bg; w * h] }
    }
    fn put(&mut self, x: i64, y: i64, c: [u8; 3], a: f32) {
        if x < 0 || y < 0 || x as usize >= self.w || y as usize >= self.h || a <= 0.0 {
            return;
        }
        let p = &mut self.px[y as usize * self.w + x as usize];
        for i in 0..3 {
            p[i] = (p[i] as f32 * (1.0 - a) + c[i] as f32 * a).round() as u8;
        }
    }
    fn rect(&mut self, x0: i64, y0: i64, x1: i64, y1: i64, c: [u8; 3], a: f32) {
        for y in y0..y1 {
            for x in x0..x1 {
                self.put(x, y, c, a);
            }
        }
    }
    /// A filled, rotated ellipse with a soft edge.
    fn ellipse(&mut self, cx: f32, cy: f32, rx: f32, ry: f32, rot: f32, c: [u8; 3], a: f32) {
        let r = rx.max(ry) + 2.0;
        let (s, co) = rot.sin_cos();
        for y in (cy - r) as i64..=(cy + r) as i64 {
            for x in (cx - r) as i64..=(cx + r) as i64 {
                let (dx, dy) = (x as f32 + 0.5 - cx, y as f32 + 0.5 - cy);
                let (lx, ly) = (dx * co + dy * s, -dx * s + dy * co);
                let d = ((lx / rx.max(0.5)).powi(2) + (ly / ry.max(0.5)).powi(2)).sqrt();
                let edge = ((1.0 - d) * rx.min(ry).max(1.0)).clamp(0.0, 1.0);
                self.put(x, y, c, a * edge);
            }
        }
    }
    fn line(&mut self, x0: f32, y0: f32, x1: f32, y1: f32, c: [u8; 3], a: f32) {
        let n = ((x1 - x0).abs().max((y1 - y0).abs()) as usize).max(1);
        for i in 0..=n {
            let u = i as f32 / n as f32;
            self.put((x0 + (x1 - x0) * u) as i64, (y0 + (y1 - y0) * u) as i64, c, a);
        }
    }
    fn save(&self, path: &Path) -> Result<(), String> {
        let f = fs::File::create(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let mut enc = png::Encoder::new(std::io::BufWriter::new(f), self.w as u32, self.h as u32);
        enc.set_color(png::ColorType::Rgb);
        enc.set_depth(png::BitDepth::Eight);
        let mut wr = enc.write_header().map_err(|e| e.to_string())?;
        let flat: Vec<u8> = self.px.iter().flat_map(|p| *p).collect();
        wr.write_image_data(&flat).map_err(|e| e.to_string())
    }
}

fn beat_colour(kind: &str) -> [u8; 3] {
    match kind {
        "anticipate" => [86, 130, 255],
        "strike" => [255, 70, 70],
        "hold" => [250, 250, 250],
        "settle" => [80, 210, 130],
        "tremble" => [250, 200, 60],
        "snap" | "vanish" | "appear" => [200, 110, 255],
        _ => [150, 150, 160],
    }
}

/// Silhouettes every other frame (side view: lunge to the right, air up, pitch tilts), beat bands, channel curves.
fn strip(clip: &Clip, tint: [u8; 3], path: &Path) -> Result<(), String> {
    let cell = 92usize;
    let frames = ((clip.length * FPS / 2.0).ceil() as usize + 1).max(2);
    let (band_h, plot_h) = (12usize, 96usize);
    let w = cell * frames;
    let h = cell + band_h + plot_h + 8;
    let mut cv = Canvas::new(w, h, [20, 20, 26]);
    let r = 20.0f32;
    for f in 0..frames {
        let t = (f as f32 * 2.0 * FRAME).min(clip.length);
        let v = |c: &str| sample_at(clip, c, t);
        let x0 = (f * cell) as f32;
        if f % 2 == 1 {
            cv.rect(x0 as i64, 0, (x0 as usize + cell) as i64, cell as i64, [26, 26, 34], 1.0);
        }
        let ground = cell as f32 - 14.0;
        let cx = x0 + cell as f32 * 0.42 + v("lunge") * r * 0.9 + v("side") * r * 0.25;
        let cy = ground - r * v("sy") - v("air") * r * 0.9;
        // shadow shrinks as it lifts
        let lift = (v("air") * 0.5).clamp(0.0, 0.8);
        cv.ellipse(cx, ground + 2.0, r * v("sz") * (1.0 - lift * 0.6), 3.5, 0.0, [0, 0, 0], 0.5);
        let flash = v("flash").clamp(0.0, 1.0);
        let col = [
            (tint[0] as f32 + (255.0 - tint[0] as f32) * flash) as u8,
            (tint[1] as f32 + (255.0 - tint[1] as f32) * flash) as u8,
            (tint[2] as f32 + (255.0 - tint[2] as f32) * flash) as u8,
        ];
        let pitch = v("pitch");
        cv.ellipse(cx, cy, r * v("sz").max(0.05), r * v("sy").max(0.05), pitch, col, 1.0);
        // the eye: forward and up on the body, hidden as it yaws away, squeezed by blink
        let (s, co) = pitch.sin_cos();
        let facing = v("yaw").cos();
        if facing > 0.05 {
            let (ex, ey) = (r * v("sz") * 0.45 * facing, -r * v("sy") * 0.22);
            let (wx, wy) = (cx + ex * co - ey * s, cy + ex * s + ey * co);
            cv.ellipse(wx, wy, 2.6, 4.2 * v("blink").max(0.08), pitch, [16, 16, 22], 1.0);
        }
        // frame tick
        cv.rect(x0 as i64, (cell - 3) as i64, x0 as i64 + 1, cell as i64, [90, 90, 100], 1.0);
    }
    // beat bands under the frames, scaled to time
    let px_per_s = cell as f32 * FPS / 2.0;
    let by = cell as i64 + 2;
    for b in &clip.beats {
        let (x0, x1) = ((b.t0 * px_per_s + cell as f32 * 0.42) as i64, (b.t1 * px_per_s + cell as f32 * 0.42) as i64);
        cv.rect(x0, by, x1.max(x0 + 2), by + band_h as i64 - 2, beat_colour(&b.kind), 0.9);
    }
    // curves: air (cyan), lunge (orange), sy (white), flash (yellow)
    let py0 = (cell + band_h + 4) as f32;
    let mid = py0 + plot_h as f32 * 0.55;
    cv.line(0.0, mid, w as f32, mid, [60, 60, 72], 1.0);
    for (c, colour, scale) in [("air", [90, 220, 255], 18.0f32), ("lunge", [255, 160, 70], 18.0), ("sy", [235, 235, 235], 30.0), ("flash", [255, 230, 90], 30.0)] {
        let mut prev: Option<(f32, f32)> = None;
        let steps = (clip.length * 120.0) as usize + 1;
        for k in 0..=steps {
            let t = k as f32 / 120.0;
            let base = if c == "sy" { 1.0 } else { 0.0 };
            let y = mid - (sample_at(clip, c, t) - base) * scale;
            let x = t * px_per_s + cell as f32 * 0.42;
            if let Some((ax, ay)) = prev {
                cv.line(ax, ay.clamp(py0, py0 + plot_h as f32), x, y.clamp(py0, py0 + plot_h as f32), colour, 0.95);
            }
            prev = Some((x, y));
        }
    }
    cv.save(path)
}

fn tint_of(v: &Value) -> [u8; 3] {
    v["tint"]
        .as_array()
        .and_then(|a| if a.len() == 3 { Some([a[0].as_u64()? as u8, a[1].as_u64()? as u8, a[2].as_u64()? as u8]) } else { None })
        .unwrap_or([150, 190, 255])
}

fn make(spec_path: &Path, out: &Path) -> Result<(Value, bool), String> {
    let t0 = Instant::now();
    let text = fs::read_to_string(spec_path).map_err(|e| format!("{}: {e}", spec_path.display()))?;
    let spec: Value = serde_json::from_str(&text).map_err(|e| format!("{}: {e}", spec_path.display()))?;
    let list = spec["clips"].as_array().ok_or("the spec needs clips: [...]")?;
    fs::create_dir_all(out.join("strips")).map_err(|e| e.to_string())?;
    let mut compiled = Vec::new();
    let mut report = Vec::new();
    let mut all_ok = true;
    for c in list {
        let clip = compile(c)?;
        let (fails, warns) = judge(&clip, c["fit"].as_f64().map(|f| f as f32));
        all_ok &= fails.is_empty();
        let strip_path = out.join("strips").join(format!("{}.png", clip.id));
        strip(&clip, tint_of(c), &strip_path)?;
        let frames: Vec<Value> = (0..=(clip.length * FPS).round() as usize)
            .map(|k| {
                let t = (k as f32 * FRAME).min(clip.length);
                let mut m = serde_json::Map::new();
                m.insert("t".into(), json!(num(t).parse::<f64>().unwrap_or(0.0)));
                for ch in clip.keys.keys() {
                    m.insert(ch.to_string(), json!(num(sample_at(&clip, ch, t)).parse::<f64>().unwrap_or(0.0)));
                }
                Value::Object(m)
            })
            .collect();
        report.push(json!({
            "id": clip.id, "name": c["name"], "power": c["power"], "phase": c["phase"], "plays": c["for"],
            "length": num(clip.length).parse::<f64>().unwrap_or(0.0), "frames30": frames.len(), "loop": clip.looped,
            "beats": clip.beats.iter().map(|b| json!({"do": b.kind, "from": num(b.t0).parse::<f64>().unwrap_or(0.0), "to": num(b.t1).parse::<f64>().unwrap_or(0.0)})).collect::<Vec<_>>(),
            "ok": fails.is_empty(), "fails": fails, "warns": warns,
            "strip": strip_path.display().to_string(), "sampled": frames,
        }));
        compiled.push((clip, c));
    }
    let lua_path = out.join("PowerClips.luau");
    fs::write(&lua_path, luau(&compiled)).map_err(|e| e.to_string())?;
    let mut summary = report.clone();
    for r in summary.iter_mut() {
        if let Some(o) = r.as_object_mut() {
            o.remove("sampled");
        }
    }
    fs::write(out.join("clips.json"), serde_json::to_string_pretty(&report).unwrap_or_default()).map_err(|e| e.to_string())?;
    Ok((
        json!({"tool": "motion-forge", "version": env!("CARGO_PKG_VERSION"), "command": "make", "ok": all_ok, "ms": t0.elapsed().as_secs_f64() * 1000.0,
               "luau": lua_path.display().to_string(), "clips": summary}),
        all_ok,
    ))
}

fn rules() -> Value {
    json!({"tool": "motion-forge", "command": "rules", "fps": FPS, "channels": CH, "beats": {
        "anticipate": "coil against the next strike: if its pose leaves out the strike's axis, a third of the strike's travel the other way; scales compress along that axis (coil, default 0.8). At least 3 frames.",
        "strike": "fast (4 frames or less): stretches along its main axis on the way (stretch, default 1.32), lands squashed (squash, default 0.7) with a white flash when a hold follows. Ease in when it lands on a hold, out otherwise.",
        "hold": "the impact frame held 2-5 frames; the squash eases back 15%, the flash dies inside it.",
        "settle": "back to rest (or the named pose): positions overshoot (back), scales spring (elastic).",
        "tremble": "every frame flips one channel (channel, amp) round its value, decaying: strain, shudder, a stun.",
        "snap": "a stepped change on the beat's last frame, no in-betweens: a cut.",
        "vanish": "to a vertical sliver with eyes shut.",
        "appear": "from the sliver: overshoot wide, spring round.",
        "move": "plain move to the pose (ease, default inout)."},
        "checks": ["anticipation before every strike, the other way, 3+ frames", "strike 4 frames or less", "impact hold 2-5 frames", "volume within 0.8-1.22", "ends at rest unless loop or end=keep", "fits the cue (fit seconds)", "no unasked dead air over 0.35 s"]})
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let fail = |m: String| {
        println!("{}", json!({"tool": "motion-forge", "ok": false, "error": m}));
        ExitCode::from(2)
    };
    match args.first().map(String::as_str) {
        Some("rules") => {
            println!("{}", rules());
            ExitCode::SUCCESS
        }
        Some("make") if args.len() >= 2 => {
            let mut out = PathBuf::from("motion-out");
            let mut i = 2;
            while i < args.len() {
                if args[i] == "--out" && i + 1 < args.len() {
                    out = PathBuf::from(&args[i + 1]);
                    i += 2;
                } else {
                    return fail(format!("unknown option {}", args[i]));
                }
            }
            match make(Path::new(&args[1]), &out) {
                Ok((v, ok)) => {
                    println!("{v}");
                    if ok {
                        ExitCode::SUCCESS
                    } else {
                        ExitCode::from(1)
                    }
                }
                Err(e) => fail(e),
            }
        }
        _ => fail("usage: motion-forge make SPEC.json [--out DIR] | rules".into()),
    }
}

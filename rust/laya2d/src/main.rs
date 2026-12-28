//! laya2d: LAYA 2D game-art measurements in Rust, judged by the laya-2d CL predicates. Read-only: it measures and
//! reports, it never edits an image. Same JSON as `python -m grant_agent.scene_core.game_art <kind> --image X --check`.
//!
//!   laya2d check <pixel|cutout|sprites|animate> --image PATH [--size N] [--colours N] [--rows N] [--columns N]
//!                [--anchor feet|centre|none] [--style painted|pixel] [--pad N] [--pow2] [--key R,G,B]
//!                [--manual PATH] [--compact]
//!   laya2d palette --image PATH [--k N] [--compact]
//!
//! Exit 0 ok, 2 bad arguments, 3 cannot measure here (scan kind, unreadable or non-PNG image): fall back to Python.

mod cl;
mod facts;
mod grid;
mod img;
mod measure;

use serde_json::{json, Value};
use std::process::exit;
use std::time::Instant;

/// CRC-32 (zlib) of the sources this binary was built from, line ends aside. gameart.check knows the number of its own
/// tree and lets Python answer when it differs, so a build left behind by an older checkout never judges a picture.
fn source() -> String {
    let files: [&[u8]; 6] = [include_bytes!("cl.rs"), include_bytes!("facts.rs"), include_bytes!("grid.rs"),
                             include_bytes!("img.rs"), include_bytes!("main.rs"), include_bytes!("measure.rs")];
    let mut crc = !0u32;
    for byte in files.concat().into_iter().filter(|b| *b != b'\r') {
        crc ^= byte as u32;
        for _ in 0..8 { crc = (crc >> 1) ^ (0xEDB8_8320 & (crc & 1).wrapping_neg()); }
    }
    format!("{:08x}", !crc)
}

const USAGE: &str = "usage: laya2d check <pixel|cutout|sprites|animate> --image PATH [--size N] [--colours N] [--rows N] \
[--columns N] [--anchor feet|centre|none] [--style painted|pixel] [--pad N] [--pow2] [--key R,G,B] [--manual PATH] [--compact]\n\
       laya2d palette --image PATH [--k N] [--compact]";

fn bad(msg: &str) -> ! {
    eprintln!("laya2d: {msg}\n{USAGE}");
    exit(2)
}

fn cannot(msg: &str) -> ! {
    eprintln!("laya2d: {msg}");
    exit(3)
}

fn print(v: &Value, compact: bool) {
    if compact {
        println!("{}", serde_json::to_string(v).unwrap());
    } else {
        let mut buf = Vec::new();
        let fmt = serde_json::ser::PrettyFormatter::with_indent(b" ");
        let mut ser = serde_json::Serializer::with_formatter(&mut buf, fmt);
        serde::Serialize::serialize(v, &mut ser).unwrap();
        println!("{}", String::from_utf8(buf).unwrap());
    }
}

struct Args {
    pos: Vec<String>,
    opts: std::collections::HashMap<String, String>,
    flags: std::collections::HashSet<String>,
}

fn parse(argv: &[String]) -> Args {
    const FLAGS: [&str; 4] = ["pow2", "compact", "check", "no-outline"];
    let mut a = Args { pos: Vec::new(), opts: Default::default(), flags: Default::default() };
    let mut i = 0;
    while i < argv.len() {
        let s = &argv[i];
        if let Some(name) = s.strip_prefix("--") {
            let (name, inline) = match name.split_once('=') { Some((n, v)) => (n, Some(v.to_string())), None => (name, None) };
            if FLAGS.contains(&name) {
                a.flags.insert(name.to_string());
            } else if let Some(v) = inline {
                a.opts.insert(name.to_string(), v);
            } else {
                i += 1;
                let v = argv.get(i).unwrap_or_else(|| bad(&format!("--{name} needs a value")));
                a.opts.insert(name.to_string(), v.clone());
            }
        } else {
            a.pos.push(s.clone());
        }
        i += 1;
    }
    a
}

fn int(a: &Args, k: &str) -> Option<i64> {
    a.opts.get(k).map(|v| v.parse::<f64>().ok().filter(|f| f.is_finite()).map(|f| f as i64).unwrap_or_else(|| bad(&format!("--{k} takes a number"))))
}

fn main() {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    if argv.is_empty() || argv[0] == "--help" || argv[0] == "-h" {
        println!("{USAGE}");
        exit(if argv.is_empty() { 2 } else { 0 });
    }
    let a = parse(&argv);
    let compact = a.flags.contains("compact");
    let started = Instant::now();
    let image = a.opts.get("image").unwrap_or_else(|| bad("--image is required"));
    match a.pos.first().map(String::as_str) {
        Some("palette") => {
            let k = int(&a, "k").unwrap_or(16);
            if k < 1 { bad("--k must be at least 1"); }
            let im = img::load(image).unwrap_or_else(|e| cannot(&e));
            let px: Vec<[u8; 3]> = im.px.iter().filter(|p| p[3] >= 128).map(|p| [p[0], p[1], p[2]]).collect();
            let pal = measure::palette_of(&px, k as usize);
            let ms = started.elapsed().as_secs_f64() * 1000.0;
            print(&json!({"k": k, "palette": pal, "engine": "laya2d", "ms": img::pyround(ms, 2)}), compact);
        }
        Some("check") => {
            let kind = match a.pos.get(1).map(String::as_str) {
                Some("animate") => "sprites",
                Some(k @ ("pixel" | "cutout" | "sprites")) => k,
                Some("scan") => cannot("kind scan is not ported to Rust; use the Python check"),
                Some(k) => bad(&format!("unknown kind {k}")),
                None => bad("check needs a kind"),
            };
            for (k, allowed) in [("anchor", &["feet", "centre", "none"][..]), ("style", &["painted", "pixel"][..])] {
                if let Some(v) = a.opts.get(k) {
                    if !allowed.contains(&v.as_str()) { bad(&format!("--{k} is one of {}", allowed.join(", "))); }
                }
            }
            let key = a.opts.get("key").map(|s| {
                let v: Vec<u8> = s.split(',').map(|t| t.trim().parse::<u8>().unwrap_or_else(|_| bad("--key is R,G,B (0..255)"))).collect();
                if v.len() != 3 { bad("--key is R,G,B"); }
                [v[0], v[1], v[2]]
            });
            let o = facts::Opts {
                size: int(&a, "size").unwrap_or(0),
                colours: int(&a, "colours"),
                rows: int(&a, "rows").unwrap_or(0),
                columns: int(&a, "columns").unwrap_or(0),
                anchor: a.opts.get("anchor").cloned(),
                style: a.opts.get("style").cloned(),
                pad: int(&a, "pad"),
                pow2: a.flags.contains("pow2"),
                key,
            };
            let (rules, from) = cl::vocabulary(a.opts.get("manual").map(String::as_str)).unwrap_or_else(|e| cannot(&e));
            let mut t = Instant::now();
            img::lap("vocabulary", &mut t);
            let im = img::load(image).unwrap_or_else(|e| cannot(&e));
            img::lap("load", &mut t);
            if im.w == 0 || im.h == 0 { cannot("empty image"); }
            if im.w * im.h > 8192 * 8192 { cannot("more than 8192x8192 px; the Python check says what to do"); }
            if kind == "sprites" && facts::refuses_grid(&im, &o) { cannot("rows and columns do not fit the picture; use the Python check"); }
            let (mut nodes, notes) = if kind == "sprites" { facts::sprites(&im, &o) } else { facts::single(&im, kind, &o) };
            let not_judged = facts::hide(&mut nodes);
            let (findings, complete) = cl::judge(&nodes, &rules);
            let out_nodes: Vec<Value> = nodes.iter().map(|n| json!({"id": n["id"], "measurements": n["measurements"]})).collect();
            let ms = started.elapsed().as_secs_f64() * 1000.0;
            print(&json!({"kind": kind, "nodes": out_nodes, "findings": findings, "complete": complete,
                          "notJudged": not_judged, "setup": notes,
                          "engine": "laya2d", "source": source(), "vocabulary": from, "ms": img::pyround(ms, 2)}), compact);
        }
        Some(other) => bad(&format!("unknown command {other}")),
        None => bad("give a command"),
    }
}

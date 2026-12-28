//! vfx-forge: anime VFX flipbooks drawn by code. No model calls, no uploads, no crates.
//!
//! A sheet is a Roblox flipbook (Grid2x2/4x4/8x8 on a 256..1024 px square) holding a 4-bit palette index per pixel
//! instead of colours: 0 clear, 1..7 the rim fading in, 8..11 rim to core, 12..15 the white-hot core. Any rim/core
//! palette turns one sheet into frost, rust or a rival crew's colour at runtime. Per effect it writes a preview PNG,
//! a Luau module (indices RLE + base64) that a game decodes into an EditableImage, and a receipt with the checks.
//!
//!   vfx-forge list
//!   vfx-forge make --out DIR [--effects a,b] [--size 1024] [--grid 4] [--ss 2] [--seed N] [--rim r,g,b] [--core r,g,b]
//!   vfx-forge check FILE.luau [FILE.luau ...]
//!
//! Every command prints one JSON document on stdout; the exit code is 0 when every check passed, 1 when a sheet
//! failed a check, 2 on bad arguments.

mod codec;
mod effects;
mod powers;

use effects::{Ctx, Effect, Field};
use std::fmt::Write as _;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Instant;

const VERSION: &str = env!("CARGO_PKG_VERSION");

struct Opts {
    out: PathBuf,
    effects: Vec<&'static Effect>,
    size: usize,
    grid: usize,
    ss: usize,
    seed: u64,
    /// --rim/--core when given; otherwise each effect's own colours, else the default ember.
    rim: Option<[f32; 3]>,
    core: Option<[f32; 3]>,
}

const RIM: [f32; 3] = [1.0, 0.45, 0.25];
const CORE: [f32; 3] = [1.0, 0.97, 0.9];

fn colours(e: &Effect, o: &Opts) -> ([f32; 3], [f32; 3]) {
    (o.rim.or(e.pal.map(|p| p.0)).unwrap_or(RIM), o.core.or(e.pal.map(|p| p.1)).unwrap_or(CORE))
}

// ---- cel bands, downsample, palette -------------------------------------------------------------------------------
fn cel(h: f32) -> u8 {
    // NaN compares false everywhere and lands on clear.
    if h > 0.92 {
        15
    } else if h > 0.78 {
        14
    } else if h > 0.55 {
        10
    } else if h > 0.30 {
        7
    } else if h > 0.12 {
        5
    } else if h > 0.04 {
        2
    } else {
        0
    }
}

/// Supersampled heat to frame-size indices by the upper median of each block: thin lines survive, no in-between colours.
fn reduce(heat: &[f32], frame: usize, ss: usize) -> Vec<u8> {
    let n = frame * ss;
    let mut out = vec![0u8; frame * frame];
    let mut block = [0u8; 16];
    let m = ss * ss;
    for r in 0..frame {
        for c in 0..frame {
            let mut j = 0;
            for dy in 0..ss {
                for dx in 0..ss {
                    block[j] = cel(heat[(r * ss + dy) * n + c * ss + dx]);
                    j += 1;
                }
            }
            block[..m].sort_unstable();
            out[r * frame + c] = block[m / 2];
        }
    }
    out
}

fn palette(rim: [f32; 3], core: [f32; 3]) -> Vec<[u8; 4]> {
    let to = |v: f32| (v.clamp(0.0, 1.0) * 255.0).round() as u8;
    (0..16)
        .map(|i| match i {
            0 => [0, 0, 0, 0],
            1 => [to(0.03 + rim[0] * 0.2), to(0.03 + rim[1] * 0.2), to(0.04 + rim[2] * 0.2), 235],
            2..=7 => [to(rim[0]), to(rim[1]), to(rim[2]), to(0.12 + 0.88 * (i - 1) as f32 / 6.0)],
            8..=11 => {
                let f = (i - 7) as f32 / 4.0;
                [to(rim[0] * (1.0 - f) + core[0] * f), to(rim[1] * (1.0 - f) + core[1] * f), to(rim[2] * (1.0 - f) + core[2] * f), 255]
            }
            _ => [to(core[0]), to(core[1]), to(core[2]), 255],
        })
        .collect()
}

/// A dark outline round every shape: clear pixels within a few pixels of a lit one (rim band and up) become ink.
fn ink(px: &mut [u8], frame: usize, w: f32) {
    let r = if w > 0.0 { ((frame as f32 * w).round() as i64).max(2) } else { (frame / 110).max(2) as i64 };
    let src = px.to_vec();
    let n = frame as i64;
    for y in 0..n {
        for x in 0..n {
            let i = (y * n + x) as usize;
            if src[i] != 0 {
                continue;
            }
            'look: for dy in -r..=r {
                for dx in -r..=r {
                    if dx * dx + dy * dy > r * r {
                        continue;
                    }
                    let (xx, yy) = (x + dx, y + dy);
                    if xx >= 0 && yy >= 0 && xx < n && yy < n && src[(yy * n + xx) as usize] >= 5 {
                        px[i] = 1;
                        break 'look;
                    }
                }
            }
        }
    }
}

/// All frames of one effect, drawn on as many threads as the machine has, assembled into the sheet.
fn render(e: &Effect, o: &Opts, field: &Field) -> Vec<u8> {
    let frame = o.size / o.grid;
    let count = o.grid * o.grid;
    let threads = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4).min(count);
    let ctx = Ctx { f: field, seed: o.seed };
    let frames: Vec<(usize, Vec<u8>)> = std::thread::scope(|s| {
        let handles: Vec<_> = (0..threads)
            .map(|w| {
                let ctx = &ctx;
                s.spawn(move || {
                    (w..count)
                        .step_by(threads)
                        .map(|k| {
                            let t = if e.looped { k as f32 / count as f32 } else { k as f32 / (count - 1).max(1) as f32 };
                            let mut px = reduce(&(e.draw)(t, k, ctx), frame, o.ss);
                            if e.ink {
                                ink(&mut px, frame, e.ink_w);
                            }
                            (k, px)
                        })
                        .collect::<Vec<_>>()
                })
            })
            .collect();
        handles.into_iter().flat_map(|h| h.join().expect("frame thread")).collect()
    });
    let mut sheet = vec![0u8; o.size * o.size];
    for (k, px) in frames {
        let (gr, gc) = (k / o.grid, k % o.grid);
        for row in 0..frame {
            let dst = (gr * frame + row) * o.size + gc * frame;
            sheet[dst..dst + frame].copy_from_slice(&px[row * frame..(row + 1) * frame]);
        }
    }
    sheet
}

// ---- Luau module ----------------------------------------------------------------------------------------------------
fn luau_module(name: &str, e: &Effect, o: &Opts, sheet: &[u8]) -> (String, usize) {
    let code = codec::rle(sheet);
    let b64 = codec::b64_encode(&code);
    let rgb = |c: [f32; 3]| format!("{{{:.3}, {:.3}, {:.3}}}", c[0], c[1], c[2]);
    let (rim, core) = colours(e, o);
    let mut s = String::new();
    let _ = writeln!(s, "--!strict");
    let _ = writeln!(s, "-- {name}: anime flipbook from Neyvia vfx-forge {VERSION} ({}x{} frames on {} px, 4-bit palette indices, RLE + base64).", o.grid, o.grid, o.size);
    let _ = writeln!(s, "-- {}", e.about);
    let _ = writeln!(s, "-- Decode on the client into an EditableImage with any rim/core palette (Vfx/Sheets.luau).");
    let _ = writeln!(s, "return {{");
    let _ = writeln!(s, "\tname = \"{name}\",");
    let _ = writeln!(s, "\trole = \"{}\",", e.role);
    let _ = writeln!(s, "\tsize = {},", o.size);
    let _ = writeln!(s, "\tgrid = {},", o.grid);
    let _ = writeln!(s, "\tfps = {},", e.fps);
    let _ = writeln!(s, "\trim = {},", rgb(rim));
    let _ = writeln!(s, "\tcore = {},", rgb(core));
    let _ = writeln!(s, "\tink = {},", e.ink);
    let _ = writeln!(s, "\tlooped = {},", e.looped);
    let _ = writeln!(s, "\tface = \"{}\",", e.face);
    let _ = writeln!(s, "\tdata = table.concat({{");
    for line in b64.as_bytes().chunks(120) {
        let _ = writeln!(s, "\t\t\"{}\",", std::str::from_utf8(line).unwrap_or(""));
    }
    let _ = writeln!(s, "\t}}),");
    let _ = writeln!(s, "}}");
    (s, code.len())
}

struct Module {
    name: String,
    size: usize,
    grid: usize,
    sheet: Vec<u8>,
}

fn field_num(text: &str, key: &str) -> Result<usize, String> {
    let at = text.find(&format!("\n\t{key} = ")).ok_or(format!("no {key} field"))?;
    let rest = &text[at + key.len() + 5..];
    let end = rest.find(|c: char| !c.is_ascii_digit()).unwrap_or(rest.len());
    rest[..end].parse().map_err(|_| format!("{key} is not a number"))
}

fn read_module(path: &Path) -> Result<Module, String> {
    let text = fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?.replace("\r\n", "\n");
    let name = text
        .find("\n\tname = \"")
        .and_then(|at| text[at + 10..].split('"').next().map(str::to_string))
        .ok_or("no name field")?;
    let size = field_num(&text, "size")?;
    let grid = field_num(&text, "grid")?;
    let start = text.find("table.concat({").ok_or("no data table")? + 14;
    let end = start + text[start..].find("})").ok_or("data table not closed")?;
    let b64: String = text[start..end].split('"').skip(1).step_by(2).collect();
    let sheet = codec::unrle(&codec::b64_decode(&b64)?)?;
    if sheet.len() != size * size {
        return Err(format!("decodes to {} pixels, a {size} px sheet holds {}", sheet.len(), size * size));
    }
    if let Some(bad) = sheet.iter().find(|&&v| v > 15) {
        return Err(format!("index {bad} is outside the 16-entry palette"));
    }
    if grid == 0 || size % grid != 0 {
        return Err(format!("grid {grid} does not divide size {size}"));
    }
    Ok(Module { name, size, grid, sheet })
}

// ---- checks ---------------------------------------------------------------------------------------------------------
struct FrameStat {
    coverage: f32,
    core: f32,
    edge: usize,
}

struct Verdict {
    frames: Vec<FrameStat>,
    fails: Vec<String>,
    warns: Vec<String>,
}

/// What a sheet must be to ship: nothing cut off at a frame edge, no blank frames before the effect has played, a hot
/// core somewhere; warned when it is busy enough to read as a blob or pops between frames.
fn judge(sheet: &[u8], size: usize, grid: usize) -> Verdict {
    let frame = size / grid;
    let count = grid * grid;
    let area = (frame * frame) as f32;
    let mut frames = Vec::with_capacity(count);
    for k in 0..count {
        let (gr, gc) = (k / grid, k % grid);
        let (mut on, mut hot, mut edge) = (0usize, 0usize, 0usize);
        for row in 0..frame {
            let base = (gr * frame + row) * size + gc * frame;
            for col in 0..frame {
                let v = sheet[base + col];
                if v > 0 {
                    on += 1;
                    if v >= 12 {
                        hot += 1;
                    }
                    if row == 0 || col == 0 || row == frame - 1 || col == frame - 1 {
                        edge += 1;
                    }
                }
            }
        }
        frames.push(FrameStat { coverage: on as f32 / area, core: hot as f32 / area, edge });
    }
    let mut fails = Vec::new();
    let mut warns = Vec::new();
    let perimeter = 4 * (frame - 1);
    let clipped: Vec<String> = frames.iter().enumerate().filter(|(_, s)| s.edge * 100 > perimeter).map(|(k, _)| k.to_string()).collect();
    if !clipped.is_empty() {
        fails.push(format!("clipped: frames {} touch the frame edge over 1% of its border, so the flipbook shows a hard cut", clipped.join(",")));
    }
    let early: Vec<String> = frames[..count / 2].iter().enumerate().filter(|(_, s)| s.coverage == 0.0).map(|(k, _)| k.to_string()).collect();
    if !early.is_empty() {
        fails.push(format!("blank: frames {} are empty before the effect is half played", early.join(",")));
    }
    if frames.iter().all(|s| s.core == 0.0) {
        warns.push("flat: no frame reaches the core band, so it never reads white-hot".into());
    }
    let busy = frames.iter().filter(|s| s.coverage > 0.40).count();
    if busy > count / 4 {
        warns.push(format!("busy: {busy} of {count} frames cover over 40%, it will read as a blob in game"));
    }
    let pops: Vec<String> = frames
        .windows(2)
        .enumerate()
        .skip(2)
        .filter(|(_, w)| (w[1].coverage - w[0].coverage).abs() > 0.25)
        .map(|(k, _)| format!("{}-{}", k, k + 1))
        .collect();
    if !pops.is_empty() {
        warns.push(format!("pop: coverage jumps over 25% between frames {}", pops.join(",")));
    }
    Verdict { frames, fails, warns }
}

// ---- JSON out (hand-written, small) ---------------------------------------------------------------------------------
fn js(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    o.push('"');
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            c if (c as u32) < 0x20 => {
                let _ = write!(o, "\\u{:04x}", c as u32);
            }
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn js_list(items: &[String]) -> String {
    format!("[{}]", items.iter().map(|s| js(s)).collect::<Vec<_>>().join(","))
}

fn verdict_json(v: &Verdict) -> String {
    let frames: Vec<String> = v
        .frames
        .iter()
        .map(|s| format!("{{\"coverage\":{:.4},\"core\":{:.4},\"edge\":{}}}", s.coverage, s.core, s.edge))
        .collect();
    format!(
        "\"ok\":{},\"fails\":{},\"warns\":{},\"frames\":[{}]",
        v.fails.is_empty(),
        js_list(&v.fails),
        js_list(&v.warns),
        frames.join(",")
    )
}

// ---- contact strip --------------------------------------------------------------------------------------------------
/// Each sheet's frames in one row at half size, on the dark ground they read against in game.
fn contact(path: &Path, sheets: &[(String, Vec<u8>, [f32; 3], [f32; 3])], o: &Opts) -> std::io::Result<usize> {
    let frame = o.size / o.grid;
    let half = frame / 2;
    let count = o.grid * o.grid;
    let (w, h) = (half * count, half * sheets.len());
    let ground = [16.0, 16.0, 18.0];
    let mut pairs: Vec<([f32; 3], [f32; 3])> = Vec::new();
    let mut pal: Vec<[u8; 4]> = Vec::new();
    let mut block = Vec::with_capacity(sheets.len());
    for (_, _, rim, core) in sheets {
        let at = match pairs.iter().position(|p| p.0 == *rim && p.1 == *core) {
            Some(at) => at,
            None if pairs.len() < 16 => {
                pairs.push((*rim, *core));
                pal.extend(palette(*rim, *core).iter().map(|c| {
                    let a = c[3] as f32 / 255.0;
                    let mix = |i: usize| (c[i] as f32 * a + ground[i] * (1.0 - a)).round() as u8;
                    [mix(0), mix(1), mix(2), 255]
                }));
                pairs.len() - 1
            }
            None => 0,
        };
        block.push((at * 16) as u8);
    }
    let mut pix = vec![0u8; w * h];
    for (row, (_, sheet, _, _)) in sheets.iter().enumerate() {
        for k in 0..count {
            let (gr, gc) = (k / o.grid, k % o.grid);
            for y in 0..half {
                for x in 0..half {
                    let src = (gr * frame + y * 2) * o.size + gc * frame + x * 2;
                    // the brightest of the 2x2 block, so thin lines stay visible at half size
                    let v = sheet[src].max(sheet[src + 1]).max(sheet[src + o.size]).max(sheet[src + o.size + 1]);
                    pix[(row * half + y) * w + k * half + x] = block[row] + v;
                }
            }
        }
    }
    codec::png_indexed(path, w, h, &pix, &pal)
}

// ---- commands -------------------------------------------------------------------------------------------------------
fn rgb(s: &str) -> Result<[f32; 3], String> {
    let v: Vec<f32> = s.split(',').map(|p| p.trim().parse::<f32>()).collect::<Result<_, _>>().map_err(|_| format!("bad colour {s:?}"))?;
    if v.len() != 3 {
        return Err(format!("colour {s:?} needs three numbers"));
    }
    // 0..1 or 0..255, whichever it looks like
    let scale = if v.iter().any(|&c| c > 1.0) { 255.0 } else { 1.0 };
    Ok([v[0] / scale, v[1] / scale, v[2] / scale])
}

fn parse_make(args: &[String]) -> Result<Opts, String> {
    let mut o = Opts {
        out: PathBuf::new(),
        effects: effects::all().collect(),
        size: 1024,
        grid: 4,
        ss: 2,
        seed: 0,
        rim: None,
        core: None,
    };
    let mut i = 0;
    while i < args.len() {
        let val = args.get(i + 1).ok_or(format!("{} needs a value", args[i]))?;
        match args[i].as_str() {
            "--out" => o.out = PathBuf::from(val),
            "--effects" => {
                o.effects = val
                    .split(',')
                    .filter(|s| !s.is_empty())
                    .map(|n| effects::find(n.trim()).ok_or(format!("no effect {n:?}; vfx-forge list names them")))
                    .collect::<Result<_, _>>()?
            }
            "--size" => o.size = val.parse().map_err(|_| "size is a number")?,
            "--grid" => o.grid = val.parse().map_err(|_| "grid is a number")?,
            "--ss" => o.ss = val.parse().map_err(|_| "ss is a number")?,
            "--seed" => o.seed = val.parse().map_err(|_| "seed is a number")?,
            "--rim" => o.rim = Some(rgb(val)?),
            "--core" => o.core = Some(rgb(val)?),
            other => return Err(format!("unknown option {other}")),
        }
        i += 2;
    }
    if o.out.as_os_str().is_empty() {
        return Err("make needs --out DIR".into());
    }
    if ![256, 512, 1024].contains(&o.size) {
        return Err("size is 256, 512 or 1024 (Roblox flipbook sizes)".into());
    }
    if ![2, 4, 8].contains(&o.grid) {
        return Err("grid is 2, 4 or 8 (Grid2x2, Grid4x4, Grid8x8)".into());
    }
    if !(1..=4).contains(&o.ss) {
        return Err("ss is 1..4".into());
    }
    Ok(o)
}

fn make(o: &Opts) -> Result<(String, bool), String> {
    fs::create_dir_all(&o.out).map_err(|e| format!("{}: {e}", o.out.display()))?;
    let all = Instant::now();
    let field = Field::new(o.size / o.grid * o.ss);
    let mut entries = Vec::new();
    let mut sheets = Vec::new();
    let mut ok = true;
    for e in &o.effects {
        let t0 = Instant::now();
        let sheet = render(e, o, &field);
        let draw_ms = t0.elapsed().as_secs_f64() * 1000.0;
        let name = if o.seed == 0 { e.name.to_string() } else { format!("{}-s{}", e.name, o.seed) };
        let png = o.out.join(format!("{name}.png"));
        let lua = o.out.join(format!("{name}.luau"));
        let (rim, core) = colours(e, o);
        let png_bytes = codec::png_indexed(&png, o.size, o.size, &sheet, &palette(rim, core)).map_err(|e| format!("{}: {e}", png.display()))?;
        let (text, rle_bytes) = luau_module(&name, e, o, &sheet);
        fs::write(&lua, &text).map_err(|e| format!("{}: {e}", lua.display()))?;
        // Read the module back the way the game will and require the exact same sheet.
        let back = read_module(&lua);
        let roundtrip = matches!(&back, Ok(m) if m.sheet == sheet && m.size == o.size && m.grid == o.grid);
        let mut v = judge(&sheet, o.size, o.grid);
        if !roundtrip {
            v.fails.push(format!("roundtrip: the Luau module does not decode to the drawn sheet ({})", back.err().unwrap_or_else(|| "pixels differ".into())));
        }
        ok &= v.fails.is_empty();
        entries.push(format!(
            "{{\"effect\":{},\"name\":{},\"role\":{},\"face\":{},\"looped\":{},\"fps\":{},\"ms\":{:.1},\"hash\":\"{:016x}\",\"rleBytes\":{},\"moduleBytes\":{},\"pngBytes\":{},\"png\":{},\"luau\":{},{}}}",
            js(e.name),
            js(&name),
            js(e.role),
            js(e.face),
            e.looped,
            e.fps,
            draw_ms,
            codec::fnv64(&sheet),
            rle_bytes,
            text.len(),
            png_bytes,
            js(&png.display().to_string()),
            js(&lua.display().to_string()),
            verdict_json(&v)
        ));
        sheets.push((name, sheet, rim, core));
    }
    let strip = o.out.join("sheets.png");
    contact(&strip, &sheets, o).map_err(|e| format!("{}: {e}", strip.display()))?;
    let receipt = format!(
        "{{\"tool\":\"vfx-forge\",\"version\":{},\"command\":\"make\",\"ok\":{},\"size\":{},\"grid\":{},\"ss\":{},\"seed\":{},\"threads\":{},\"ms\":{:.1},\"contact\":{},\"sheets\":[{}]}}",
        js(VERSION),
        ok,
        o.size,
        o.grid,
        o.ss,
        o.seed,
        std::thread::available_parallelism().map(|n| n.get()).unwrap_or(1),
        all.elapsed().as_secs_f64() * 1000.0,
        js(&strip.display().to_string()),
        entries.join(",")
    );
    let path = o.out.join("receipt.json");
    fs::write(&path, &receipt).map_err(|e| format!("{}: {e}", path.display()))?;
    Ok((receipt, ok))
}

fn check(paths: &[String]) -> (String, bool) {
    let mut ok = true;
    let entries: Vec<String> = paths
        .iter()
        .map(|p| match read_module(Path::new(p)) {
            Ok(m) => {
                let v = judge(&m.sheet, m.size, m.grid);
                ok &= v.fails.is_empty();
                format!(
                    "{{\"path\":{},\"name\":{},\"size\":{},\"grid\":{},\"hash\":\"{:016x}\",{}}}",
                    js(p),
                    js(&m.name),
                    m.size,
                    m.grid,
                    codec::fnv64(&m.sheet),
                    verdict_json(&v)
                )
            }
            Err(e) => {
                ok = false;
                format!("{{\"path\":{},\"ok\":false,\"fails\":{}}}", js(p), js_list(&[format!("unreadable: {e}")]))
            }
        })
        .collect();
    (format!("{{\"tool\":\"vfx-forge\",\"version\":{},\"command\":\"check\",\"ok\":{},\"sheets\":[{}]}}", js(VERSION), ok, entries.join(",")), ok)
}

fn list() -> String {
    let items: Vec<String> = effects::all()
        .map(|e| format!("{{\"name\":{},\"role\":{},\"face\":{},\"looped\":{},\"fps\":{},\"about\":{}}}", js(e.name), js(e.role), js(e.face), e.looped, e.fps, js(e.about)))
        .collect();
    format!("{{\"tool\":\"vfx-forge\",\"version\":{},\"command\":\"list\",\"effects\":[{}]}}", js(VERSION), items.join(","))
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let fail = |msg: String| {
        println!("{{\"tool\":\"vfx-forge\",\"ok\":false,\"error\":{}}}", js(&msg));
        ExitCode::from(2)
    };
    match args.first().map(String::as_str) {
        Some("list") => {
            println!("{}", list());
            ExitCode::SUCCESS
        }
        Some("make") => match parse_make(&args[1..]).and_then(|o| make(&o)) {
            Ok((json, ok)) => {
                println!("{json}");
                if ok { ExitCode::SUCCESS } else { ExitCode::from(1) }
            }
            Err(e) => fail(e),
        },
        Some("check") if args.len() > 1 => {
            let (json, ok) = check(&args[1..]);
            println!("{json}");
            if ok { ExitCode::SUCCESS } else { ExitCode::from(1) }
        }
        _ => fail("usage: vfx-forge list | make --out DIR [--effects a,b] [--size N] [--grid N] [--ss N] [--seed N] [--rim r,g,b] [--core r,g,b] | check FILE.luau...".into()),
    }
}

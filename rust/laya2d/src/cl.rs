//! The CL side: game-art predicates read from manuals/cl/laya-2d.cl (`-- @predicate {json}` lines), judged with the
//! same bounded three-valued language as scene_core.evaluate. The manual stays the one source of thresholds.

use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};

const EMBEDDED: &str = include_str!("../../../manuals/cl/laya-2d.cl");

fn find_manual(given: Option<&str>) -> Option<PathBuf> {
    if let Some(g) = given {
        return Some(PathBuf::from(g));
    }
    if let Ok(e) = std::env::var("LAYA2D_MANUAL") {
        return Some(PathBuf::from(e));
    }
    let rel = Path::new("manuals").join("cl").join("laya-2d.cl");
    let mut starts = Vec::new();
    if let Ok(exe) = std::env::current_exe() { starts.push(exe); }
    if let Ok(cwd) = std::env::current_dir() { starts.push(cwd); }
    for s in starts {
        let mut d: Option<&Path> = Some(s.as_path());
        while let Some(dir) = d {
            let cand = dir.join(&rel);
            if cand.is_file() {
                return Some(cand);
            }
            d = dir.parent();
        }
    }
    None
}

/// (game-art predicates in manual order, where they came from).
pub fn vocabulary(given: Option<&str>) -> Result<(Vec<Value>, String), String> {
    let (text, from) = match find_manual(given) {
        Some(p) => (std::fs::read_to_string(&p).map_err(|e| format!("cannot read manual {}: {e}", p.display()))?, p.display().to_string()),
        None => (EMBEDDED.to_string(), "embedded".to_string()),
    };
    let mut rules = Vec::new();
    for line in text.lines() {
        if let Some(body) = line.strip_prefix("-- @predicate ") {
            let r: Value = serde_json::from_str(body).map_err(|e| format!("bad predicate line: {e}"))?;
            let ours = r.get("domains").and_then(|d| d.as_array()).map_or(false, |d| d.iter().any(|x| x == "game-art"));
            if ours {
                rules.push(r);
            }
        }
    }
    Ok((rules, from))
}

fn value_at<'a>(node: &'a Value, path: &str) -> Option<&'a Value> {
    let mut v = node;
    for key in path.split('.') {
        v = v.as_object()?.get(key)?;
    }
    Some(v)
}

fn num(v: &Value) -> Option<f64> {
    if v.is_boolean() { None } else { v.as_f64() }
}

/// scene_core.evaluate: Some(true/false) or None (unknown).
fn evaluate(cond: &Value, node: &Value) -> Option<bool> {
    for key in ["all", "any"] {
        if let Some(parts) = cond.get(key).and_then(|p| p.as_array()) {
            let vals: Vec<Option<bool>> = parts.iter().map(|c| evaluate(c, node)).collect();
            return if key == "all" {
                if vals.contains(&Some(false)) { Some(false) } else if vals.contains(&None) { None } else { Some(true) }
            } else if vals.contains(&Some(true)) { Some(true) } else if vals.contains(&None) { None } else { Some(false) };
        }
    }
    let field = cond.get("field")?.as_str()?;
    let value = value_at(node, field)?;
    if value.is_null() {
        return None;
    }
    let target = cond.get("value").unwrap_or(&Value::Null);
    match cond.get("op")?.as_str()? {
        "eq" => Some(match (num(value), num(target)) { (Some(a), Some(b)) => a == b, _ => value == target }),
        op @ ("lt" | "le" | "gt" | "ge") => {
            let (a, b) = (num(value)?, num(target)?);
            Some(match op { "lt" => a < b, "le" => a <= b, "gt" => a > b, _ => a >= b })
        }
        "nonempty" => Some(match value {
            Value::Bool(b) => *b,
            Value::Number(n) => n.as_f64().map_or(false, |f| f != 0.0),
            Value::String(s) => !s.is_empty(),
            Value::Array(a) => !a.is_empty(),
            Value::Object(o) => !o.is_empty(),
            Value::Null => false,
        }),
        _ => None, // `matches` (regex) is unused by game-art predicates: unknown here, never a false finding
    }
}

/// Findings in check() shape, node by node, rule by rule, and whether every rule had its facts. The `guard` rules
/// compare an edit with the picture before it; a read-only look has no edit.
pub fn judge(nodes: &[Value], rules: &[Value]) -> (Vec<Value>, bool) {
    let mut out = Vec::new();
    let mut complete = !nodes.is_empty();
    for node in nodes {
        for r in rules.iter().filter(|r| r["guard"] != true) {
            let answer = evaluate(&r["condition"], node);
            complete &= answer.is_some();
            if answer == Some(true) {
                let mut ev = Map::new();
                for k in r["evidence"].as_array().into_iter().flatten().filter_map(|k| k.as_str()) {
                    if let Some(v) = value_at(node, k) {
                        ev.insert(k.to_string(), v.clone());
                    }
                }
                out.push(json!({"predicate": r["id"], "node": node["id"], "severity": r["severity"], "fix": r["fix"]["action"],
                                "evidence": ev}));
            }
        }
    }
    (out, complete)
}

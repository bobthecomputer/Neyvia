fn main() {
    println!("cargo:rerun-if-env-changed=NEYVIA_PRIVATE_MAC_EDITION");
    write_shell_inputs();
    // Tauri tries URL deserialization before directory deserialization.
    // A Windows drive path therefore becomes a `c:` URL, opening Explorer's
    // directory listing instead of embedding the frontend into the binary.
    println!("cargo:rerun-if-env-changed=TAURI_CONFIG");
    let base = std::fs::read_to_string("tauri.conf.json").expect("read Tauri config");
    let base: serde_json::Value = serde_json::from_str(&base).expect("parse Tauri config");
    let overlay: serde_json::Value = std::env::var("TAURI_CONFIG")
        .ok()
        .map(|value| serde_json::from_str(&value).expect("parse TAURI_CONFIG"))
        .unwrap_or_default();
    let dist = overlay.pointer("/build/frontendDist")
        .or_else(|| base.pointer("/build/frontendDist"))
        .and_then(|value| value.as_str());
    if let Some(dist) = dist {
        assert!(!invalid_local_frontend_url(dist),
            "frontendDist must use a relative directory path, not a Windows drive path or file URL; otherwise Tauri opens a directory listing");
    }
    // A fresh copy of the source has no staged backend yet, and running from source uses the source itself. An empty
    // folder lets `npm run dev` and `cargo check` start; an installer still needs the real one.
    if tauri_build::is_dev() {
        std::fs::create_dir_all("target/backend-bundle").expect("create the folder for the staged backend");
    }
    tauri_build::build()
}

fn write_shell_inputs() {
    use sha2::{Digest, Sha256};
    use std::{collections::BTreeMap, path::Path};
    fn walk(path: &Path, files: &mut Vec<std::path::PathBuf>) {
        if path.is_file() { files.push(path.to_path_buf()); }
        else if path.is_dir() {
            for entry in std::fs::read_dir(path).expect("read desktop inputs") {
                let entry = entry.expect("desktop input");
                assert!(!entry.file_type().unwrap().is_symlink(), "desktop source cannot contain linked files");
                walk(&entry.path(), files);
            }
        }
    }
    let mut files = Vec::new();
    for name in ["Cargo.toml", "Cargo.lock", "build.rs", "build_frontend_guard.rs", "tauri.conf.json", "src", "icons", "capabilities"] {
        walk(Path::new(name), &mut files);
    }
    let hashes: BTreeMap<_, _> = files.into_iter().map(|path| {
        println!("cargo:rerun-if-changed={}", path.display());
        (format!("src-tauri/{}", path.to_string_lossy().replace('\\', "/")),
         format!("{:x}", Sha256::digest(std::fs::read(path).expect("hash desktop input"))))
    }).collect();
    std::fs::write(Path::new(&std::env::var("OUT_DIR").unwrap()).join("desktop-inputs.json"), serde_json::to_vec(&hashes).unwrap()).unwrap();
}

include!("build_frontend_guard.rs");

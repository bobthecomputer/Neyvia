//! Replace only this executable, after the owner accepts. The PC service is independent.
use std::{fs, path::{Path, PathBuf}, process::Command, time::{Duration, SystemTime}};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use tauri::Manager;
use std::sync::atomic::{AtomicBool, Ordering};
static RESTART_PLAN: std::sync::OnceLock<Option<PathBuf>> = std::sync::OnceLock::new();
static CLEANED: AtomicBool = AtomicBool::new(false);
static SWAPPING: AtomicBool = AtomicBool::new(false);

pub const INPUTS: &str = include_str!(concat!(env!("OUT_DIR"), "/desktop-inputs.json"));
fn hash(path: &Path) -> Result<String, String> {
    use std::io::Read;
    let mut file = fs::File::open(path).map_err(|_| "The desktop update file is unavailable.")?;
    let mut hash = Sha256::new();
    let mut buffer = [0u8; 65536];
    loop { let n = file.read(&mut buffer).map_err(|_| "The desktop update could not be checked.")?; if n == 0 { break; } hash.update(&buffer[..n]); }
    Ok(format!("{:x}", hash.finalize()))
}
fn read(path: &Path) -> Value { fs::read(path).ok().and_then(|bytes| serde_json::from_slice(&bytes).ok()).unwrap_or(Value::Null) }
fn write(path: &Path, value: &Value) -> Result<(), String> {
    fs::write(path, serde_json::to_vec_pretty(value).unwrap()).map_err(|_| "The desktop update could not save its result.".into())
}
fn checked(path: &Path, expected: &str) -> Result<(), String> {
    if expected.len() != 64 || hash(path)? != expected { return Err("The desktop update files changed. Apply update again.".into()); }
    Ok(())
}
fn candidate(manifest: &Path, expected: &Path) -> Result<(PathBuf, String), String> {
    // No arbitrary executable from a web request: only a checked local Apply artifact.
    let manifest = manifest.canonicalize().map_err(|_| "Apply update again to prepare the desktop window.")?;
    let expected = expected.canonicalize().map_err(|_| "Apply update again to prepare the desktop window.")?;
    if manifest != expected {
        return Err("Choose the desktop update prepared by Apply update.".into());
    }
    let folder = expected.parent().ok_or("Invalid desktop update.")?;
    let data = read(&manifest);
    let path = PathBuf::from(data["executable"].as_str().ok_or("The desktop update is incomplete.")?);
    let path = path.canonicalize().map_err(|_| "The prepared desktop window is missing. Apply update again.")?;
    if !path.starts_with(folder) || path.file_name().and_then(|x| x.to_str()) != Some("neyvia-desktop.exe") {
        return Err("The desktop update is outside its saved folder.".into());
    }
    let sha = data["sha256"].as_str().ok_or("The desktop update has no file check.")?.to_string();
    checked(&path, &sha)?;
    Ok((path, sha))
}

#[tauri::command]
pub fn desktop_shell_status(app: tauri::AppHandle) -> Value {
    let receipt = app.path().app_config_dir().ok().map(|path| {
        let receipt_path = path.join("desktop-update.json");
        std::env::current_exe().map(|target| confirmed_receipt(&receipt_path, &target,
            RESTART_PLAN.get().and_then(Option::as_ref).map(PathBuf::as_path), &CLEANED)).unwrap_or(Value::Null)
    }).unwrap_or(Value::Null);
    let rollback = receipt["previous"].as_str().zip(receipt["previousSha256"].as_str())
        .map(|(path, sha)| checked(Path::new(path), sha).is_ok()).unwrap_or(false);
    json!({"sourceHashes": serde_json::from_str::<Value>(INPUTS).unwrap(), "canRollBack": rollback,
           "result": receipt["state"], "error": receipt["error"]})
}

fn confirmed_receipt(receipt_path: &Path, target: &Path, plan: Option<&Path>, cleaned: &AtomicBool) -> Value {
    let saved = read(receipt_path);
    // The same executable can be applied again. Its hash cannot distinguish
    // this swap's receipt from the preceding one, so bind it to the exact plan.
    if let Some(plan) = plan {
        if saved["plan"].as_str() != plan.to_str() { return Value::Null; }
    }
    if !cleaned.swap(true, Ordering::SeqCst) {
        cleanup(receipt_path, target, plan.and_then(Path::parent));
    }
    saved
}

#[tauri::command]
pub fn desktop_shell_restart(app: tauri::AppHandle, manifest: Option<String>, rollback: Option<bool>) -> Result<(), String> {
    if SWAPPING.swap(true, Ordering::SeqCst) { return Err("A desktop restart is already being prepared.".into()); }
    let result = prepare_restart(&app, manifest, rollback);
    if result.is_err() { SWAPPING.store(false, Ordering::SeqCst); }
    result
}

fn prepare_restart(app: &tauri::AppHandle, manifest: Option<String>, rollback: Option<bool>) -> Result<(), String> {
    if !cfg!(windows) { return Err("Desktop replacement is currently available on Windows.".into()); }
    let config = app.path().app_config_dir().map_err(|_| "The desktop settings folder is unavailable.")?;
    fs::create_dir_all(&config).map_err(|_| "The desktop settings folder is unavailable.")?;
    let receipt_path = config.join("desktop-update.json");
    let target = std::env::current_exe().map_err(|_| "The running desktop window is unavailable.")?;
    let (artifact, new_hash) = if rollback == Some(true) {
        let receipt = read(&receipt_path);
        let path = PathBuf::from(receipt["previous"].as_str().ok_or("There is no previous desktop window to restore.")?);
        if path.parent() != target.parent() || !path.file_name().and_then(|x|x.to_str()).unwrap_or("").starts_with("neyvia-previous-") {
            return Err("The previous desktop window is outside the installation folder.".into());
        }
        let sha = receipt["previousSha256"].as_str().ok_or("The previous desktop has no file check.")?.to_string();
        checked(&path, &sha)?; (path, sha)
    } else {
        let ticket = read(&config.join("desktop-candidate.json"));
        if ticket["port"].as_u64() != Some(super::pc_service_port() as u64) {
            return Err("Apply update first in this Neyvia window.".into());
        }
        let expected = Path::new(ticket["manifest"].as_str().ok_or("Apply update first.")?);
        candidate(Path::new(manifest.as_deref().ok_or("Apply update first.")?), expected)?
    };
    let old_hash = hash(&target)?;
    let nonce = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap().as_nanos();
    let folder = config.join(format!("shell-swap-{nonce}"));
    fs::create_dir(&folder).map_err(|_| "The desktop update could not be staged.")?;
    let next = target.with_file_name(format!("neyvia-next-{nonce}.exe"));
    fs::copy(&artifact, &next).map_err(|_| "The desktop folder cannot be updated. The running app was not changed.")?;
    checked(&next, &new_hash)?;
    let helper = folder.join("swap-helper.exe");
    fs::copy(if rollback == Some(true) { &target } else { &artifact }, &helper).map_err(|_| "The desktop update helper could not be prepared.")?;
    checked(&helper, if rollback == Some(true) { &old_hash } else { &new_hash })?;
    let plan = folder.join("plan.json");
    write(&plan, &json!({"pid":std::process::id(), "target":target, "next":next,
        "previous":target.with_file_name(format!("neyvia-previous-{nonce}.exe")),
        "oldSha256":old_hash, "sha256":new_hash, "receipt":receipt_path, "requireReady":rollback != Some(true)}))?;
    let mut command = Command::new(&helper);
    command.arg("--neyvia-shell-swap").arg(&plan);
    #[cfg(windows)] { use std::os::windows::process::CommandExt; command.creation_flags(0x08000000); }
    command.spawn().map_err(|_| "The desktop update helper did not start. The running app was not changed.")?;
    app.exit(0);
    Ok(())
}

pub fn consume_restart_environment() -> bool {
    let restarted = std::env::var_os("NEYVIA_SHELL_RESTART").is_some();
    let plan = std::env::var_os("NEYVIA_SHELL_PLAN").map(PathBuf::from);
    std::env::remove_var("NEYVIA_SHELL_RESTART");
    std::env::remove_var("NEYVIA_SHELL_PLAN");
    let _ = RESTART_PLAN.set(plan);
    restarted
}

pub fn acknowledge(ready: bool) {
    if !ready { return; }
    if let Some(plan) = RESTART_PLAN.get().and_then(Option::as_ref) {
        let path = plan.with_extension("ready");
        let _ = fs::write(path, b"ready");
    }
}

pub fn swap_worker() -> bool {
    let args: Vec<_> = std::env::args_os().collect();
    if args.get(1).and_then(|x| x.to_str()) != Some("--neyvia-shell-swap") { return false; }
    if let Some(path) = args.get(2) {
        let path = Path::new(path);
        if let Err(error) = swap(path) {
            let plan = read(path);
            if let Some(receipt) = plan["receipt"].as_str() {
                let _ = write(Path::new(receipt), &json!({"state":"failed", "plan":path, "error":error, "previous":plan["previous"], "previousSha256":plan["oldSha256"]}));
            }
            // A refused swap must still reopen the unchanged desktop.
            if let (Some(target), Some(expected)) = (plan["target"].as_str(), plan["oldSha256"].as_str()) {
                if parent_exited(plan["pid"].as_u64().unwrap_or(0) as u32, 0).is_ok() && checked(Path::new(target), expected).is_ok() {
                    let mut command = Command::new(target);
                    command.env("NEYVIA_SHELL_RESTART", "1").env_remove("NEYVIA_SHELL_PLAN");
                    #[cfg(windows)] { use std::os::windows::process::CommandExt; command.creation_flags(0x08000000); }
                    let _ = command.spawn();
                }
            }
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn a_checked_apply_artifact_is_required_and_tampering_is_refused() {
        let root = std::env::temp_dir().join(format!("neyvia-shell-check-{}", std::process::id()));
        let folder = root.join(".agent_control/desktop-updates").join(format!("port-{}", super::super::pc_service_port()));
        fs::create_dir_all(folder.join("build")).unwrap();
        let exe = folder.join("build/neyvia-desktop.exe");
        fs::write(&exe, b"checked artifact").unwrap();
        let manifest = folder.join("pending.json");
        write(&manifest, &json!({"executable":exe,"sha256":hash(&exe).unwrap()})).unwrap();
        assert!(candidate(&manifest, &manifest).is_ok());
        fs::write(&exe, b"changed artifact").unwrap();
        assert!(candidate(&manifest, &manifest).unwrap_err().contains("changed"));
        let outside = root.join("neyvia-desktop.exe");
        fs::write(&outside, b"outside").unwrap();
        write(&manifest, &json!({"executable":outside,"sha256":hash(&outside).unwrap()})).unwrap();
        assert!(candidate(&manifest, &manifest).unwrap_err().contains("outside"));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn lookalike_manifest_in_another_checkout_is_refused() {
        let root = std::env::temp_dir().join(format!("neyvia-exact-check-{}", std::process::id()));
        let first = root.join("first/.agent_control/desktop-updates/port-48790");
        let other = root.join("other/.agent_control/desktop-updates/port-48790");
        fs::create_dir_all(&first).unwrap(); fs::create_dir_all(&other).unwrap();
        fs::write(first.join("pending.json"), b"{}").unwrap(); fs::write(other.join("pending.json"), b"{}").unwrap();
        assert!(candidate(&other.join("pending.json"), &first.join("pending.json")).unwrap_err().contains("prepared by Apply"));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn failed_restore_rename_falls_back_to_a_checked_copy_at_the_target() {
        let root = std::env::temp_dir().join(format!("neyvia-restore-check-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let previous = root.join("previous.exe"); let target = root.join("target.exe");
        fs::write(&previous, b"previous verified executable").unwrap();
        fs::write(&target, b"failed candidate").unwrap(); let sha = hash(&previous).unwrap();
        let restored = restore_with(&previous, &target, &sha, |_, _| Err(std::io::Error::from(std::io::ErrorKind::PermissionDenied))).unwrap();
        assert_eq!(restored, target); checked(&target, &sha).unwrap(); checked(&previous, &sha).unwrap();
        fs::remove_dir_all(root).unwrap();
    }
    #[cfg(windows)]
    #[test]
    fn a_still_running_window_cannot_be_relaunched_by_a_refused_swap() {
        assert!(parent_exited(std::process::id(), 0).is_err());
    }
    #[cfg(windows)]
    #[test]
    fn restart_markers_are_consumed_before_children_launch() {
        use std::os::windows::process::CommandExt;
        if std::env::var_os("NEYVIA_RESTART_ENV_TEST").is_some() {
            assert!(consume_restart_environment());
            assert!(std::env::var_os("NEYVIA_SHELL_RESTART").is_none());
            assert!(std::env::var_os("NEYVIA_SHELL_PLAN").is_none());
            let status = Command::new("cmd.exe").creation_flags(0x08000000).args(["/d", "/c", "if defined NEYVIA_SHELL_RESTART (exit /b 9) else (exit /b 0)"]).status().unwrap();
            assert!(status.success());
        } else {
            let status = Command::new(std::env::current_exe().unwrap()).creation_flags(0x08000000)
                .args(["--exact", "desktop_update::tests::restart_markers_are_consumed_before_children_launch"])
                .env("NEYVIA_RESTART_ENV_TEST", "1").env("NEYVIA_SHELL_RESTART", "1").env("NEYVIA_SHELL_PLAN", "test-plan.json")
                .status().unwrap();
            assert!(status.success());
        }
    }
    #[test]
    fn reapplying_identical_bytes_does_not_prune_from_an_older_swap_receipt() {
        let root = std::env::temp_dir().join(format!("neyvia-repeat-swap-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let target = root.join("Neyvia.exe");
        let previous = root.join("neyvia-previous-new.exe");
        let older = root.join("neyvia-previous-old.exe");
        for path in [&target, &previous, &older] { fs::write(path, b"checked bytes").unwrap(); }
        let receipt = root.join("desktop-update.json");
        let plan = root.join("shell-swap-new/plan.json");
        let saved = json!({"state":"updated", "activeSha256":hash(&target).unwrap(),
            "plan":root.join("shell-swap-old/plan.json"), "previous":older});
        write(&receipt, &saved).unwrap();
        let cleaned = AtomicBool::new(false);
        assert!(confirmed_receipt(&receipt, &target, Some(&plan), &cleaned).is_null());
        assert!(previous.is_file()); assert!(!cleaned.load(Ordering::SeqCst));
        write(&receipt, &json!({"state":"updated", "activeSha256":saved["activeSha256"],
            "plan":plan, "previous":previous})).unwrap();
        assert_eq!(confirmed_receipt(&receipt, &target, Some(&plan), &cleaned)["state"], "updated");
        assert!(previous.is_file()); assert!(!older.exists());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn cleanup_keeps_the_latest_previous_and_unrelated_files() {
        let root = std::env::temp_dir().join(format!("neyvia-prune-check-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        for name in ["neyvia-previous-old.exe", "neyvia-previous-latest.exe", "neyvia-next-old.exe", "other.exe"] { fs::write(root.join(name), b"x").unwrap(); }
        let receipt = root.join("desktop-update.json");
        write(&receipt, &json!({"state":"updated", "previous":root.join("neyvia-previous-latest.exe")})).unwrap();
        cleanup(&receipt, &root.join("Neyvia.exe"), None);
        assert!(!root.join("neyvia-previous-old.exe").exists()); assert!(!root.join("neyvia-next-old.exe").exists());
        assert!(root.join("neyvia-previous-latest.exe").is_file()); assert!(root.join("other.exe").is_file());
        fs::remove_dir_all(root).unwrap();
    }

}

fn swap(plan_path: &Path) -> Result<(), String> {
    let plan = read(plan_path);
    let field = |name: &str| -> Result<PathBuf, String> { plan[name].as_str().map(PathBuf::from).ok_or("The desktop update is incomplete.".into()) };
    let target = field("target")?; let next = field("next")?; let previous = field("previous")?; let receipt = field("receipt")?;
    let old_hash = plan["oldSha256"].as_str().ok_or("Missing desktop file check.")?;
    let new_hash = plan["sha256"].as_str().ok_or("Missing desktop file check.")?;
    // Only wait for our parent; never stop a process or process tree here.
    parent_exited(plan["pid"].as_u64().unwrap_or(0) as u32, 15000)?;
    checked(&target, old_hash)?; checked(&next, new_hash)?;
    fs::rename(&target, &previous).map_err(|_| "The previous desktop window could not be kept." )?;
    if fs::rename(&next, &target).is_err() {
        let restored = restore_previous(&previous, &target, old_hash)?;
        if restored != target { let _ = launch(&restored, None); }
        return Err("The desktop replacement failed; the previous executable was restored.".into());
    }
    let mut child = launch(&target, Some(plan_path)).ok();
    let deadline = std::time::Instant::now() + Duration::from_secs(60);
    while child.is_some() && std::time::Instant::now() < deadline {
        if plan_path.with_extension("ready").is_file() || (plan["requireReady"] == false && child.as_mut().unwrap().try_wait().ok().flatten().is_none()) {
            write(&receipt, &json!({"state":"updated", "plan":plan_path, "previous":previous, "previousSha256":old_hash, "activeSha256":new_hash}))?;
            return Ok(());
        }
        if child.as_mut().unwrap().try_wait().ok().flatten().is_some() { break; }
        std::thread::sleep(Duration::from_millis(100));
    }
    if let Some(mut child) = child { let _ = child.kill(); let _ = child.wait(); }
    let restored = restore_previous(&previous, &target, old_hash)?;
    launch(&restored, None).map_err(|_| "The previous desktop was restored but could not be opened. Open Neyvia again.")?;
    write(&receipt, &json!({"state":"rolled_back", "plan":plan_path, "previous":previous, "previousSha256":old_hash,
        "error":"The new desktop window did not open. The previous one was restored."}))?;
    Ok(())
}

fn launch(path: &Path, plan: Option<&Path>) -> std::io::Result<std::process::Child> {
    let mut command = Command::new(path);
    command.env("NEYVIA_SHELL_RESTART", "1").env_remove("NEYVIA_SHELL_PLAN");
    if let Some(plan) = plan { command.env("NEYVIA_SHELL_PLAN", plan); }
    #[cfg(windows)] { use std::os::windows::process::CommandExt; command.creation_flags(0x08000000); }
    command.spawn()
}

fn parent_exited(pid: u32, milliseconds: u32) -> Result<(), String> {
    #[cfg(windows)] unsafe {
        use windows::Win32::{System::Threading::{OpenProcess, WaitForSingleObject, PROCESS_SYNCHRONIZE}, Foundation::{CloseHandle, WAIT_OBJECT_0, ERROR_INVALID_PARAMETER}};
        match OpenProcess(PROCESS_SYNCHRONIZE, false, pid) {
            Ok(handle) => {
                let done = WaitForSingleObject(handle, milliseconds); let _ = CloseHandle(handle);
                if done == WAIT_OBJECT_0 { return Ok(()); }
            }
            Err(error) if error.code() == windows::core::HRESULT::from_win32(ERROR_INVALID_PARAMETER.0) => return Ok(()),
            Err(_) => {}
        }
        return Err("The desktop window has not closed. Keep the existing window open and try again.".into());
    }
    #[cfg(not(windows))] { let _ = (pid, milliseconds); Ok(()) }
}

// A rename can fail even in one folder (for example antivirus opens a file).
// Keep the verified backup until a checked copy exists at the normal path.
fn restore_previous(previous: &Path, target: &Path, sha: &str) -> Result<PathBuf, String> {
    restore_with(previous, target, sha, |from, to| fs::rename(from, to))
}
fn restore_with<F>(previous: &Path, target: &Path, sha: &str, rename: F) -> Result<PathBuf, String>
where F: Fn(&Path, &Path) -> std::io::Result<()> {
    checked(previous, sha)?;
    if checked(target, sha).is_ok() { return Ok(target.to_path_buf()); }
    // Windows cannot rename over an existing executable. It is our failed
    // candidate, whose child has been reaped; no other file is removed.
    if target.exists() && fs::remove_file(target).is_err() { return Ok(previous.to_path_buf()); }
    if rename(previous, target).is_err() && fs::copy(previous, target).is_err() {
        return Ok(previous.to_path_buf());
    }
    if checked(target, sha).is_ok() { Ok(target.to_path_buf()) } else { Ok(previous.to_path_buf()) }
}

fn cleanup(receipt_path: &Path, target: &Path, active: Option<&Path>) {
    let saved = read(receipt_path);
    if !matches!(saved["state"].as_str(), Some("updated" | "rolled_back")) { return; }
    let cutoff = match fs::metadata(receipt_path).and_then(|m| m.modified()) { Ok(time) => time, Err(_) => return };
    let older = |path: &Path| fs::symlink_metadata(path).and_then(|m| m.modified()).map(|time| time <= cutoff).unwrap_or(false);
    let keep = saved["previous"].as_str().map(PathBuf::from);
    if let Some(folder) = target.parent() {
        for entry in fs::read_dir(folder).into_iter().flatten().flatten() {
            let path = entry.path();
            let name = entry.file_name().to_string_lossy().into_owned();
            if entry.file_type().map(|t| t.is_file() && !t.is_symlink()).unwrap_or(false)
                && (name.starts_with("neyvia-next-") || name.starts_with("neyvia-previous-"))
                && older(&path) && name.ends_with(".exe") && keep.as_ref() != Some(&path) {
                let _ = fs::remove_file(path);
            }
        }
    }
    if let Some(folder) = receipt_path.parent() {
        for entry in fs::read_dir(folder).into_iter().flatten().flatten() {
            let path = entry.path();
            if entry.file_name().to_string_lossy().starts_with("shell-swap-")
                && older(&path) && active != Some(path.as_path())
                && entry.file_type().map(|t| t.is_dir() && !t.is_symlink()).unwrap_or(false)
                && path.canonicalize().ok().and_then(|p| p.parent().map(Path::to_path_buf)) == folder.canonicalize().ok() {
                let _ = fs::remove_dir_all(path);
            }
        }
    }
}

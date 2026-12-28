//! The first moments of the desktop program: the search path a Mac gives it, its log, and a window that cannot open.
use std::{fs, io::Write as _, path::PathBuf, sync::atomic::{AtomicBool, Ordering}};

use super::{now_utc_iso, runtime_env};

/// Set once the window is up. A problem after that is written down and does not raise a dialog over the person's work.
static OPEN: AtomicBool = AtomicBool::new(false);

pub fn is_open() {
    OPEN.store(true, Ordering::Release);
}

fn log_folder() -> Option<PathBuf> {
    let folder = runtime_env::managed_root()?.join("logs");
    fs::create_dir_all(&folder).ok()?;
    Some(folder)
}

/// The folder for the shell's log, when a log can be written there. The log plugin ends the whole start when it cannot,
/// and also when it has to put a full file aside that a second window has open, so that is done here.
pub fn writable_log_folder() -> Option<PathBuf> {
    let folder = log_folder()?;
    let path = folder.join("desktop.log");
    super::keep_log_small(&path, 2 * 1024 * 1024);
    fs::OpenOptions::new().create(true).append(true).open(path).is_ok().then_some(folder)
}

/// Write the problem to `<managed root>/logs/desktop.log`; while Neyvia opens, also say it, because nothing else can.
pub fn failed(reason: &str) {
    let path = log_folder().map(|folder| folder.join("desktop.log"));
    if let Some(mut file) = path.as_ref().and_then(|path| fs::OpenOptions::new().create(true).append(true).open(path).ok()) {
        let _ = writeln!(file, "[{}] {reason}", now_utc_iso());
    }
    // One dialog, and none for a hidden start: nobody is there to close it.
    if OPEN.swap(true, Ordering::AcqRel) || std::env::var("NEYVIA_HIDE_WINDOW").as_deref() == Ok("1") {
        return;
    }
    rfd::MessageDialog::new().set_title("Neyvia").set_level(rfd::MessageLevel::Error)
        .set_description(could_not_open(path.as_deref())).show();
}

fn could_not_open(log: Option<&std::path::Path>) -> String {
    let next = if cfg!(windows) {
        "It needs Microsoft Edge WebView2, which may be missing or damaged. Install the \"WebView2 Runtime\" from microsoft.com, then open Neyvia again."
    } else {
        "Restart the computer, then open Neyvia again. If that does not help, install Neyvia again; your chats and settings stay."
    };
    let details = log.map(|path| format!("\n\nDetails for support: {}", path.display())).unwrap_or_default();
    format!("Neyvia could not open its window. {next}{details}")
}

/// A panic in the start would end the program without a word: a release has no console.
pub fn watch_for_panics() {
    let usual = std::panic::take_hook();
    let main = std::thread::current().id();
    std::panic::set_hook(Box::new(move |panic| {
        usual(panic);
        if std::thread::current().id() == main {
            failed(&format!("stopped: {panic}"));
        } else {
            log::error!("a background task stopped: {panic}");
        }
    }));
}

/// Finder and the Dock start a program with only the system's own folders on PATH, so the agent programs a person
/// installed (Claude Code, Codex, Homebrew's tools) looked missing. Add the folders a terminal has, after the ones
/// already there: nothing that is found today is found anywhere else afterwards.
#[cfg(target_os = "macos")]
pub fn add_terminal_folders_to_path() {
    let Some(home) = super::home_dir_path() else { return };
    let system = || {
        let mut files = vec![PathBuf::from("/etc/paths")];
        let mut more: Vec<_> = fs::read_dir("/etc/paths.d").into_iter().flatten().flatten().map(|entry| entry.path()).collect();
        more.sort();
        files.extend(more);
        files.iter().filter_map(|file| fs::read_to_string(file).ok()).collect::<Vec<_>>().join("\n")
    };
    let now: Vec<PathBuf> = std::env::var_os("PATH").map(|path| std::env::split_paths(&path).collect()).unwrap_or_default();
    if let Ok(path) = std::env::join_paths(terminal_path(now, &home, &system())) {
        std::env::set_var("PATH", path);
    }
}

#[cfg(target_os = "macos")]
fn terminal_path(now: Vec<PathBuf>, home: &std::path::Path, system: &str) -> Vec<PathBuf> {
    let mut path = now;
    let own = [".local/bin", ".opencode/bin", ".bun/bin", ".npm-global/bin", ".volta/bin", ".cargo/bin"].map(|name| home.join(name));
    let shared = ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin"].map(PathBuf::from);
    let listed = system.lines().map(str::trim).filter(|line| line.starts_with('/')).map(PathBuf::from);
    for folder in own.into_iter().chain(newest_node(home)).chain(shared).chain(listed) {
        if folder.is_dir() && !path.contains(&folder) {
            path.push(folder);
        }
    }
    path
}

/// Programs installed with npm lie beside the Node version that nvm set up last.
#[cfg(target_os = "macos")]
fn newest_node(home: &std::path::Path) -> Option<PathBuf> {
    let versions = fs::read_dir(home.join(".nvm/versions/node")).ok()?;
    versions.flatten().map(|entry| entry.path()).max_by_key(|path| {
        path.file_name().unwrap_or_default().to_string_lossy().trim_start_matches('v').split('.')
            .map(|part| part.parse::<u32>().unwrap_or(0)).collect::<Vec<_>>()
    }).map(|version| version.join("bin"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_window_that_cannot_open_says_what_to_do() {
        let text = could_not_open(Some(std::path::Path::new("/logs/desktop.log")));
        assert!(text.starts_with("Neyvia could not open its window. "));
        assert!(text.contains("open Neyvia again") && text.ends_with("/logs/desktop.log"));
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn a_neyvia_opened_from_finder_finds_what_a_terminal_finds() {
        let home = std::env::temp_dir().join(format!("neyvia-path-{}", std::process::id()));
        for folder in [".local/bin", ".nvm/versions/node/v9.11.2/bin", ".nvm/versions/node/v22.3.0/bin", "listed"] {
            fs::create_dir_all(home.join(folder)).unwrap();
        }
        let finder: Vec<PathBuf> = ["/usr/bin", "/bin"].map(PathBuf::from).into();
        let path = terminal_path(finder.clone(), &home, &format!("/usr/bin\n{}\n/not/there\n", home.join("listed").display()));
        fs::remove_dir_all(&home).unwrap();
        assert_eq!(path[..2], finder[..]);
        assert_eq!(path[2..4], [home.join(".local/bin"), home.join(".nvm/versions/node/v22.3.0/bin")]);
        assert_eq!(path.last(), Some(&home.join("listed")));
        assert!(!path.contains(&home.join(".bun/bin")) && !path.contains(&PathBuf::from("/not/there")));
        assert_eq!(path.iter().filter(|folder| **folder == PathBuf::from("/usr/bin")).count(), 1);
    }
}

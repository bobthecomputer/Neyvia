//! Ending the PC service for good: "Quit and stop agents" in the tray, and removing Neyvia from a Windows PC.
//!
//! The service goes on when the window closes, and its agents with it. To end it, this program starts once more without
//! a window (`worker`), because the app itself has to be gone by then: an open one may start the service again.
//! Only this installation's own service is stopped, never one that was started from another folder.
use std::{
    collections::HashSet,
    fs,
    path::{Path, PathBuf},
    process::Stdio,
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};

use tauri::AppHandle;
use tokio::time::{sleep, timeout};

use crate::{app_update, hide_child_console, now_utc_iso, pc_service_port, runtime_env, service_owner};

/// Stop the service on this app's port.
const STOP: &str = "--neyvia-stop-service";
/// Stop this installation's service on every port. `windows/installer-hooks.nsh` starts it before it removes files.
const UNINSTALL: &str = "--neyvia-uninstall";
/// With `UNINSTALL`, on Windows: the person ticked "Delete the application data".
const DELETE_DATA: &str = "--delete-data";
/// What the uninstaller then tells the person; both can be true.
const SOME_DATA_STAYS: i32 = 1;
const OWN_WORK_STAYS: i32 = 2;

/// True when this start was only meant to stop the service.
pub fn worker() -> bool {
    let args: Vec<String> = std::env::args_os().skip(1).map(|arg| arg.to_string_lossy().into_owned()).collect();
    let uninstall = match args.first().map(String::as_str) {
        Some(STOP) => false,
        Some(UNINSTALL) => true,
        _ => return false,
    };
    let port = (!uninstall).then(pc_service_port);
    let stopped = tauri::async_runtime::block_on(stop(&own_scripts(), port));
    let mut stays = if stopped { 0 } else { SOME_DATA_STAYS };
    if uninstall && cfg!(windows) && args.iter().any(|arg| arg == DELETE_DATA) {
        stays |= delete_data();
    } else {
        note(if stopped { "stopped the PC service and its agents" } else { "the PC service did not stop" });
    }
    if !uninstall && !stopped {
        dialog("Neyvia's agents may still run", "Neyvia closed, but not everything it started could be stopped. Open Neyvia to see what still runs, or restart the computer to end it.").show();
    }
    if stays != 0 {
        std::process::exit(stays);
    }
    true
}

fn note(message: &str) {
    use std::io::Write as _;
    let log = runtime_env::managed_root().map(|managed| managed.join("logs").join("pc-service.log"));
    if let Some(mut file) = log.and_then(|path| fs::OpenOptions::new().append(true).open(path).ok()) {
        let _ = writeln!(file, "[{}] {message}", now_utc_iso());
    }
}

// ---------------------------------------------------------------- which programs those are

#[derive(Clone, Debug, PartialEq, Eq)]
struct Program {
    pid: u32,
    parent: u32,
    /// Windows never clears the number of a parent that ended, and gives it to another program later. A child is younger
    /// than its parent. 0: the system keeps the parent right by itself.
    started: u64,
    /// It has a window on the screen, so it may hold work the person has not saved.
    window: bool,
    command: String,
}

/// One program per line: number, parent's number, start, window (0 or 1), command line.
fn from_listing(listing: &str) -> Vec<Program> {
    listing.lines().filter_map(|line| {
        let mut rest = line.trim_start();
        let mut next = || {
            let (word, after) = rest.split_once(' ')?;
            rest = after.trim_start();
            word.parse::<u64>().ok()
        };
        let (pid, parent, started, window) = (next()?, next()?, next()?, next()?);
        Some(Program { pid: pid.try_into().ok()?, parent: parent.try_into().ok()?, started, window: window == 1, command: rest.trim_end().into() })
    }).collect()
}

async fn output(program: &str, args: &[&str]) -> Option<String> {
    let mut command = tokio::process::Command::new(program);
    hide_child_console(&mut command);
    command.args(args).stdin(Stdio::null()).kill_on_drop(true);
    let done = timeout(Duration::from_secs(30), command.output()).await.ok()?.ok()?;
    Some(String::from_utf8_lossy(&done.stdout).into_owned())
}

#[cfg(windows)]
async fn programs() -> Option<Vec<Program>> {
    let look = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $shown=@{}; \
        Get-Process | Where-Object { $_.MainWindowHandle -ne 0 } | ForEach-Object { $shown[[int]$_.Id]=1 }; \
        Get-CimInstance Win32_Process | ForEach-Object { '{0} {1} {2} {3} {4}' -f $_.ProcessId, $_.ParentProcessId, \
        $(if ($_.CreationDate) { $_.CreationDate.Ticks } else { 0 }), $(if ($shown[[int]$_.ProcessId]) { 1 } else { 0 }), $_.CommandLine }";
    let found = from_listing(&output("powershell.exe", &["-NoProfile", "-NonInteractive", "-Command", look]).await?);
    (!found.is_empty()).then_some(found)
}

#[cfg(not(windows))]
async fn programs() -> Option<Vec<Program>> {
    let listing = output("/bin/ps", &["-xwwo", "pid=,ppid=,command="]).await;
    #[cfg(test)]
    let listing = match listing {
        None => Some(tests::without_ps().await), // a sandbox around the tests does not let `ps` run
        found => found,
    };
    let listing = listing?;
    let found = from_listing(&listing.lines().filter_map(|line| {
        let (pid, rest) = line.trim_start().split_once(' ')?;
        let (parent, command) = rest.trim_start().split_once(' ')?;
        Some(format!("{pid} {parent} 0 0 {command}\n"))
    }).collect::<String>());
    (!found.is_empty()).then_some(found)
}

/// Which programs have a window, by its owner's number; also one that is minimised or on another desktop, but no
/// invisible one. The list of windows needs no permission. (JavaScript, because `ps` does not know.)
#[cfg(target_os = "macos")]
const WINDOWS: &str = "ObjC.import('CoreGraphics'); \
    ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo($.kCGWindowListExcludeDesktopElements, 0))) \
    .filter(w => w.kCGWindowLayer === 0 && w.kCGWindowAlpha > 0 && w.kCGWindowBounds.Width > 99 && w.kCGWindowBounds.Height > 99) \
    .map(w => w.kCGWindowOwnerPID).join(' ')";

#[cfg(target_os = "macos")]
async fn mark_windows(programs: &mut [Program]) {
    let owners = output("/usr/bin/osascript", &["-l", "JavaScript", "-e", WINDOWS]).await.unwrap_or_default();
    let owners: HashSet<u32> = owners.split_whitespace().filter_map(|pid| pid.parse().ok()).collect();
    for program in programs {
        program.window = owners.contains(&program.pid);
    }
}

/// On Windows the listing above says it.
#[cfg(not(target_os = "macos"))]
async fn mark_windows(_programs: &mut [Program]) {}

fn fold(text: &str) -> String {
    if cfg!(windows) { text.to_lowercase() } else { text.to_owned() }
}

/// The entry points of this installation: the files that came with it, and a signed base pack's when one is in use.
fn own_scripts() -> Vec<PathBuf> {
    let beside = std::env::current_exe().ok().and_then(|exe| Some(exe.parent()?.join("backend")));
    let mut roots: Vec<PathBuf> = runtime_env::bundled_backend_root().into_iter().chain(beside).collect();
    roots.dedup();
    roots.into_iter().map(|root| root.join("scripts").join("run_web_backend.py")).collect()
}

/// The services Python runs from one of these files, the way the app starts it. A program whose command only mentions the
/// file, such as an editor, is not one.
fn services(programs: &[Program], scripts: &[PathBuf], port: Option<u16>) -> Vec<Program> {
    programs.iter().filter(|program| {
        let command = fold(&program.command);
        scripts.iter().any(|script| {
            let Some((_, rest)) = command.split_once(&fold(&script.to_string_lossy())) else { return false };
            let args: Vec<&str> = rest.trim_start_matches('"').split_whitespace().collect();
            rest.trim_start_matches('"').starts_with(" --host ")
                && port.is_none_or(|port| args.windows(2).any(|pair| pair[0] == "--port" && pair[1] == port.to_string()))
        })
    }).cloned().collect()
}

/// Everything these programs started that still belongs to them, except a program with a window and what that one started.
fn helpers(programs: &[Program], services: &[Program]) -> Vec<Program> {
    let mut seen: HashSet<u32> = services.iter().map(|program| program.pid).chain([std::process::id()]).collect();
    let mut found: Vec<Program> = Vec::new();
    let mut parents = services.to_vec();
    while let Some(parent) = parents.pop() {
        for child in programs {
            if child.parent == parent.pid && child.started >= parent.started && !child.window && seen.insert(child.pid) {
                found.push(child.clone());
                parents.push(child.clone());
            }
        }
    }
    found
}

/// Codex's own servers, which are started apart from the service so that a turn outlives a restart of it. The service
/// talks to each through a helper that names the server's socket (connected_sessions/codex_host.py).
fn codex_servers(programs: &[Program], helpers: &[Program]) -> Vec<Program> {
    let sockets: Vec<String> = helpers.iter()
        .filter_map(|helper| helper.command.split_once(" --sock ").map(|(_, socket)| format!("unix://{}", socket.trim_matches(['"', ' ']))))
        .collect();
    programs.iter()
        .filter(|program| program.command.contains("app-server") && sockets.iter().any(|socket| program.command.contains(socket.as_str())))
        .cloned().collect()
}

// ---------------------------------------------------------------- stopping them

#[cfg(windows)]
async fn end(programs: &[Program], _now: bool) {
    let mut args = vec!["/F".to_owned()];
    args.extend(programs.iter().flat_map(|program| ["/PID".to_owned(), program.pid.to_string()]));
    output("taskkill.exe", &args.iter().map(String::as_str).collect::<Vec<_>>()).await;
}

#[cfg(not(windows))]
async fn end(programs: &[Program], now: bool) {
    let mut args = vec![if now { "-KILL" } else { "-TERM" }.to_owned()];
    args.extend(programs.iter().map(|program| program.pid.to_string()));
    output("/bin/kill", &args.iter().map(String::as_str).collect::<Vec<_>>()).await;
}

/// Those that still run. A number that went to another program in the meantime does not count.
async fn left(programs_before: &[Program]) -> Vec<Program> {
    let Some(now) = programs().await else { return programs_before.to_vec() };
    programs_before.iter()
        .filter(|before| now.iter().any(|now| now.pid == before.pid && now.started == before.started && now.command == before.command))
        .cloned().collect()
}

/// Ask, wait up to `patience`, then end what is left at once.
async fn end_all(mut running: Vec<Program>, patience: Duration) -> bool {
    for (now, patience) in [(false, patience), (true, Duration::from_secs(5))] {
        if running.is_empty() {
            return true;
        }
        end(&running, now).await;
        let until = Instant::now() + patience;
        loop {
            let last = Instant::now() >= until; // a look takes seconds on a busy computer, so one follows the wait
            running = left(&running).await;
            if running.is_empty() || last {
                break;
            }
            sleep(Duration::from_millis(300)).await;
        }
    }
    running.is_empty()
}

/// Stop the services that run from these files, with everything they started. True when none is left.
async fn stop(scripts: &[PathBuf], port: Option<u16>) -> bool {
    let Some(mut all) = programs().await else { return false };
    let services = services(&all, scripts, port);
    if services.is_empty() {
        return true;
    }
    mark_windows(&mut all).await;
    let mut helpers = helpers(&all, &services);
    let codex = codex_servers(&all, &helpers);
    helpers.extend(self::helpers(&all, &codex)); // the commands an agent runs there
    // On a Mac the service closes its agents and connections itself when it is asked to end; it takes up to ten seconds.
    let mut done = end_all(services, Duration::from_secs(15)).await;
    if !codex.is_empty() && !cfg!(windows) {
        end(&left(&codex).await, false).await; // Codex lets a running turn finish at the first request, and stops it at the second
        sleep(Duration::from_secs(1)).await;
    }
    let mut rest = codex;
    rest.extend(helpers);
    rest = left(&rest).await;
    done &= end_all(rest, Duration::from_secs(5)).await;
    done
}

// ---------------------------------------------------------------- "Quit and stop agents" in the tray

fn question(working: bool) -> String {
    format!("{} Until you open Neyvia again, no chat, mission or routine runs, and your phone cannot reach Neyvia on this computer.",
        if working { "An agent may be working right now. Stopping cuts off what it is doing." } else { "No agent is working right now." })
}

fn dialog(title: &str, text: &str) -> rfd::MessageDialog {
    rfd::MessageDialog::new().set_level(rfd::MessageLevel::Warning).set_title(title).set_description(text)
}

/// Says what ends, and does it only after a yes.
pub fn ask_and_quit(app: &AppHandle) {
    static ASKING: AtomicBool = AtomicBool::new(false);
    if ASKING.swap(true, Ordering::AcqRel) {
        return;
    }
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let answers = service_owner::pc_service_holder().await != service_owner::Holder::Nobody;
        let own = programs().await.map(|all| !services(&all, &own_scripts(), Some(pc_service_port())).is_empty());
        let working = timeout(Duration::from_secs(5), app_update::moment()).await.map_or(true, |moment| moment.cuts_off());
        let window = app.clone();
        let _ = app.run_on_main_thread(move || {
            if answers && own == Some(false) {
                dialog("Neyvia's agents keep running", "They were started from another folder or account, so this window does not stop them. Stop Neyvia where it was started, for example in a terminal.").show();
            } else if matches!(dialog("Stop Neyvia's agents and quit?", &question(working)).set_buttons(rfd::MessageButtons::OkCancel).show(), rfd::MessageDialogResult::Ok) {
                match start_worker() {
                    Ok(()) => window.exit(0),
                    Err(error) => {
                        dialog("Neyvia's agents keep running", &format!("They could not be stopped: {error}. Try again, or restart the computer.")).show();
                    }
                }
            }
            ASKING.store(false, Ordering::Release);
        });
    });
}

fn start_worker() -> std::io::Result<()> {
    let mut command = std::process::Command::new(std::env::current_exe()?);
    command.arg(STOP).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt as _;
        command.creation_flags(0x08000000); // no console window
    }
    command.spawn().map(drop)
}

// ---------------------------------------------------------------- "Delete the application data" in the uninstaller

/// What Neyvia keeps in a data folder: chats, accounts, memory, browser data, settings.
const DATA: [&str; 5] = [".agent_control", ".agent_runs", ".neyvia", ".neyvia-home.json", "config"];
/// What it keeps for all of them in `%LOCALAPPDATA%\Neyvia`. `Apps` holds apps the person made and installed, so it is
/// not in here.
const SHARED: [&str; 14] = ["runtime", "runtimes", "logs", "cache", "provisioning", "base-pack", "state", "taste", "models", "toolchains",
    "obscura-fonts", "owner-input-tag", "read-only-chat", "pc-service.json"];
/// What it keeps in `.neyvia` in the person's home folder: files and pictures sent in chats, what agents remember, and
/// access codes. The rest stays: other programs start Neyvia's add-ons from `mods`, and `file-cleanup` holds files that
/// were set aside for the person.
const PERSONAL: [&str; 5] = ["attachments", "claude-images", "task-memory", "kernel", "claude-mod.json"];

/// The folders the service has kept its data in: beside the program, or in `workspace` with a copy that was not
/// finished and one that was put aside.
fn homes(program: &Path, managed: &Path) -> Vec<PathBuf> {
    let mut homes = vec![program.to_path_buf()];
    homes.extend(fs::read_dir(managed).into_iter().flatten().flatten()
        .filter(|entry| {
            let name = entry.file_name().to_string_lossy().to_lowercase();
            name == "workspace" || name.starts_with("workspace.") || name.starts_with("workspace-before-")
        })
        .map(|entry| entry.path()));
    homes
}

/// What is in a folder. Nothing for a link: that is another place.
fn entries(folder: &Path) -> Vec<PathBuf> {
    let real = folder.symlink_metadata().is_ok_and(|info| info.is_dir());
    let found = real.then(|| fs::read_dir(folder).ok()).flatten();
    found.into_iter().flatten().flatten().map(|entry| entry.path()).collect()
}

/// A chat that was started without a folder, as chats are at first, works in one of its own in `.neyvia/chats`
/// (connected_sessions/projectless.py). What an agent made there for the person is their work, like a project.
fn chats_with_work(neyvia: &Path) -> Vec<PathBuf> {
    let chats = neyvia.join("chats");
    let chats = if entries(neyvia).contains(&chats) { entries(&chats) } else { Vec::new() };
    chats.into_iter()
        .filter(|chat| entries(chat).iter().any(|made| !made.file_name().unwrap_or_default().to_string_lossy().starts_with('.')))
        .collect()
}

/// Neyvia's own data, and nothing else: a data folder can also hold the person's work, in `apps`, `projects` and chats
/// without a folder.
fn own_data(program: &Path, managed: &Path, home: Option<&Path>) -> Vec<PathBuf> {
    homes(program, managed).iter().flat_map(|home| DATA.map(|name| home.join(name)).into_iter().chain(crate::pc_service::default_skills(home)))
        .chain(DATA[..3].iter().chain(SHARED.iter()).map(|name| managed.join(name)))
        .chain(home.into_iter().flat_map(|home| PERSONAL.map(|name| home.join(".neyvia").join(name))))
        .flat_map(|path| {
            let work = if path.ends_with(".neyvia") { chats_with_work(&path) } else { Vec::new() };
            if work.is_empty() {
                return vec![path];
            }
            let chats = path.join("chats");
            entries(&path).into_iter().filter(|each| *each != chats)
                .chain(entries(&chats).into_iter().filter(|chat| !work.contains(chat)))
                .collect()
        })
        .filter(|path| path.symlink_metadata().is_ok())
        .collect()
}

/// A link is removed, not what it points to. False when something could not be deleted.
fn remove(paths: &[PathBuf], patience: Duration) -> bool {
    let until = Instant::now() + patience;
    loop {
        let left = paths.iter().filter(|path| {
            let Ok(info) = path.symlink_metadata() else { return false };
            let _ = if info.is_dir() { fs::remove_dir_all(path) } else { fs::remove_file(path).or_else(|_| fs::remove_dir(path)) };
            path.symlink_metadata().is_ok()
        }).count();
        if left == 0 || Instant::now() >= until {
            return left == 0;
        }
        std::thread::sleep(Duration::from_millis(500)); // Windows lets go of the files of an ended program a little later
    }
}

/// Apps, projects or files the person made with Neyvia lie in one of its data folders.
fn holds_own_work(program: &Path, managed: &Path) -> bool {
    let list = fs::read_to_string(program.join("backend-bundle-manifest.json")).unwrap_or_default().to_lowercase();
    homes(program, managed).iter().any(|home| !chats_with_work(&home.join(".neyvia")).is_empty() || ["apps", "projects"].iter().any(|kind| {
        fs::read_dir(home.join(kind)).into_iter().flatten().flatten().any(|entry| {
            let shipped = format!("\"{kind}/{}/", entry.file_name().to_string_lossy().to_lowercase());
            // A new installation's first project is there from the start, and stays empty until something is made in it.
            // One that cannot be read counts as work.
            let empty = fs::read_dir(entry.path()).is_ok_and(|mut made| made.next().is_none());
            entry.path().is_dir() && !empty && !list.contains(&shipped)
        })
    }))
}

/// Project folders with nothing in them, and `projects` when nothing else is left there.
fn remove_empty_projects(home: &Path) {
    let projects = home.join("projects");
    for project in entries(&projects) {
        if project.symlink_metadata().is_ok_and(|info| info.is_dir()) { // not a link: Windows would remove that
            let _ = fs::remove_dir(project); // refuses a folder that holds anything
        }
    }
    let _ = fs::remove_dir(projects);
}

fn delete_data() -> i32 {
    let program = std::env::current_exe().ok().and_then(|exe| Some(exe.parent()?.join("backend")));
    let (Some(program), Some(managed)) = (program, runtime_env::managed_root()) else { return SOME_DATA_STAYS };
    let work = if holds_own_work(&program, &managed) { OWN_WORK_STAYS } else { 0 };
    let removed = remove(&own_data(&program, &managed, runtime_env::home_dir_path().as_deref()), Duration::from_secs(20));
    for home in homes(&program, &managed) {
        remove_empty_projects(&home);
        for folder in [".codex/skills", ".codex"] {
            let _ = fs::remove_dir(home.join(folder)); // only when nothing of the person's is left in it
        }
    }
    let keys = forget_saved_keys();
    if removed && keys { work } else { work | SOME_DATA_STAYS }
}

/// Access keys this program kept in the system's own store, outside any folder.
fn forget_saved_keys() -> bool {
    let providers = super::CONTROL_ROOM_PROVIDER_IDS.iter()
        .chain(super::AGENT_PROVIDER_ENV_MAPPINGS.iter().flat_map(|(_, names)| names.iter()));
    let mut forgotten = vec![super::clear_openclaw_token(), super::clear_localhost_api_token(),
        super::clear_openai_codex_oauth_credential(), super::clear_telegram_bot_token()];
    forgotten.extend(providers.map(|provider| super::clear_provider_secret(provider)));
    forgotten.iter().all(Result::is_ok)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn program(pid: u32, parent: u32, command: &str) -> Program {
        Program { pid, parent, started: 0, window: false, command: command.into() }
    }

    fn pids(programs: &[Program]) -> Vec<u32> {
        let mut pids: Vec<u32> = programs.iter().map(|program| program.pid).collect();
        pids.sort();
        pids
    }

    #[test]
    fn a_listing_is_read_with_spaces_in_the_command() {
        let found = from_listing("  12  1 0 0 /Program Files/python -m x\r\n77 12 638000000000000000 1 \r\nnot a program\n");
        assert_eq!(found, [
            Program { pid: 12, parent: 1, started: 0, window: false, command: "/Program Files/python -m x".into() },
            Program { pid: 77, parent: 12, started: 638000000000000000, window: true, command: String::new() },
        ]);
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn the_look_at_a_macs_windows_works() {
        let done = std::process::Command::new("/usr/bin/osascript").args(["-l", "JavaScript", "-e", WINDOWS]).output().unwrap();
        assert!(done.status.success(), "{}", String::from_utf8_lossy(&done.stderr));
        let owners = String::from_utf8(done.stdout).unwrap();
        assert!(owners.split_whitespace().all(|pid| pid.parse::<u32>().is_ok()), "{owners}");
        let mut all = [program(std::process::id(), 1, "the tests have no window")];
        all[0].window = true;
        tauri::async_runtime::block_on(mark_windows(&mut all));
        assert!(!all[0].window);
    }

    #[test]
    fn only_this_installations_own_service_is_found() {
        let script = Path::new("/Apps/My Neyvia/backend/scripts/run_web_backend.py");
        let all = [
            program(1, 0, "/venv/bin/python /Apps/My Neyvia/backend/scripts/run_web_backend.py --host 127.0.0.1 --port 47881 --root /data"),
            program(2, 0, "\"C:/venv/python.exe\" \"/Apps/My Neyvia/backend/scripts/run_web_backend.py\" --host 127.0.0.1 --port 5000 --root /data"),
            program(3, 0, "/venv/bin/python /other/backend/scripts/run_web_backend.py --host 127.0.0.1 --port 47881 --root /data"),
            program(4, 0, "vim /Apps/My Neyvia/backend/scripts/run_web_backend.py"),
            program(5, 0, "/venv/bin/python /Apps/My Neyvia/backend/scripts/run_web_backend.py.bak --host 127.0.0.1 --port 47881"),
        ];
        assert_eq!(pids(&services(&all, &[script.to_path_buf()], Some(47881))), [1]);
        assert_eq!(pids(&services(&all, &[script.to_path_buf()], None)), [1, 2]);
        assert!(services(&all, &[], None).is_empty());
    }

    #[test]
    fn what_the_service_started_ends_with_it_but_a_program_with_a_window_stays() {
        let mut all = vec![
            program(10, 1, "service"), program(11, 10, "agent"), program(12, 11, "command of the agent"),
            program(13, 10, "editor"), program(14, 13, "helper of the editor"), program(20, 1, "something else"),
            program(15, 10, "older than the service"),
        ];
        for one in &mut all {
            one.started = 100;
        }
        all[3].window = true;
        all[6].started = 50; // its parent ended long ago, and the service got that one's number
        assert_eq!(pids(&helpers(&all, &all[..1])), [11, 12]);
    }

    #[test]
    fn codexs_own_server_is_found_by_the_socket_the_service_uses() {
        let all = [
            program(10, 1, "service"),
            program(11, 10, "codex app-server proxy --sock \"C:\\Users\\Ann Lee\\.neyvia-codex-host\\aaaa\\s\""),
            program(30, 1, "codex app-server --listen \"unix://C:\\Users\\Ann Lee\\.neyvia-codex-host\\aaaa\\s\""),
            program(31, 1, "codex app-server --listen \"unix://C:\\Users\\Ann Lee\\.neyvia-codex-host\\bbbb\\s\""),
            program(32, 30, "a command of the agent"),
        ];
        let servers = codex_servers(&all, &helpers(&all, &all[..1]));
        assert_eq!(pids(&servers), [30]);
        assert_eq!(pids(&helpers(&all, &servers)), [32]);
        assert!(codex_servers(&all, &[]).is_empty());
    }

    /// The test's own programs and their parents.
    #[cfg(unix)]
    pub(super) async fn without_ps() -> String {
        let listing = output("/usr/bin/pgrep", &["-alf", "neyvia stop|while :"]).await.unwrap_or_default();
        let rows: Vec<(&str, &str)> = listing.lines().filter_map(|line| line.split_once(' ')).collect();
        let mut parents = std::collections::HashMap::new();
        for (pid, _) in &rows {
            for child in output("/usr/bin/pgrep", &["-a", "-P", pid]).await.unwrap_or_default().lines() {
                parents.insert(child.to_owned(), pid.to_string());
            }
        }
        // A real listing is never empty: this program is in it.
        std::iter::once(format!("{} 1 the tests\n", std::process::id()))
            .chain(rows.iter().map(|(pid, command)| format!("{pid} {} {command}\n", parents.get(*pid).map_or("1", String::as_str))))
            .collect()
    }

    #[cfg(unix)]
    #[test]
    fn stopping_ends_the_service_of_this_folder_and_what_it_started_and_no_other() {
        let root = std::env::temp_dir().join(format!("neyvia stop {}", std::process::id()));
        // A failed check must not leave the test's programs running.
        struct Ended(Vec<u32>);
        impl Drop for Ended {
            fn drop(&mut self) {
                if !std::thread::panicking() { return; }
                for pid in &self.0 {
                    let pid = pid.to_string();
                    let _ = std::process::Command::new("/usr/bin/pkill").args(["-KILL", "-P", &pid]).status();
                    let _ = std::process::Command::new("/bin/kill").args(["-KILL", &pid]).stderr(Stdio::null()).status();
                }
            }
        }
        let service = |name: &str| {
            let script = root.join(name).join("scripts").join("run_web_backend.py");
            fs::create_dir_all(script.parent().unwrap()).unwrap();
            // Starts a helper that ignores the polite request, then waits.
            fs::write(&script, "trap 'exit 0' TERM\n/bin/sh -c 'trap \"\" TERM; while :; do sleep 0.2; done' &\nwhile :; do sleep 0.2; done\n").unwrap();
            let child = std::process::Command::new("/bin/sh").arg(&script).args(["--host", "127.0.0.1", "--port", "1"]).spawn().unwrap();
            (script, child)
        };
        let (ours, mut child) = service("ours");
        let (theirs, mut other) = service("theirs");
        let _ended = Ended(vec![child.id(), other.id()]);
        tauri::async_runtime::block_on(async {
            let mut started = Vec::new();
            for _ in 0..50 {
                let all = programs().await.unwrap();
                started = helpers(&all, &services(&all, &[ours.clone()], Some(1)));
                if started.iter().any(|helper| helper.command.contains("while")) { break; }
                sleep(Duration::from_millis(100)).await;
            }
            assert!(started.iter().any(|helper| helper.command.contains("while")), "{started:?}");
            assert!(stop(&[ours.clone()], Some(2)).await, "nothing on another port");
            assert!(child.try_wait().unwrap().is_none(), "a service on another port goes on");
            // Collect it like the system does for a program whose parent ended.
            let waiting = std::thread::spawn(move || child.wait().unwrap());
            assert!(stop(&[ours.clone()], Some(1)).await);
            waiting.join().unwrap();
            assert!(left(&started).await.iter().all(|helper| !helper.command.contains("while")));
            let all = programs().await.unwrap();
            assert!(services(&all, &[ours], None).is_empty());
            assert!(!services(&all, &[theirs.clone()], None).is_empty(), "the other installation's service goes on");
            let waiting = std::thread::spawn(move || other.wait().unwrap());
            assert!(stop(&[theirs], None).await);
            waiting.join().unwrap();
        });
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn deleting_the_data_leaves_apps_projects_and_what_a_link_points_to() {
        let root = std::env::temp_dir().join(format!("neyvia-data-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let managed = root.join("Neyvia");
        let program = managed.join("backend"); // the usual place on Windows: the program lies in the shared folder
        let home = root.join("home");
        let file = |path: PathBuf| {
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(&path, "x").unwrap();
            path
        };
        let gone = [
            program.join(".agent_control/chats.sqlite3"), program.join(".neyvia/sessions.sqlite3"), program.join(".agent_runs/1/state.json"),
            program.join("config/personas.json"), managed.join("workspace/.agent_control/neyvia_admin_password.txt"),
            managed.join("workspace.moving/.agent_control/chats.sqlite3"), managed.join("workspace-before-20260101/.neyvia/x"),
            managed.join("runtime/venv/pyvenv.cfg"), managed.join("logs/pc-service.log"), managed.join("pc-service.json"),
            managed.join("read-only-chat/a1/x"), home.join(".neyvia/attachments/photo.png"), home.join(".neyvia/claude-images/a.png"),
            home.join(".neyvia/task-memory/a.sqlite3"), home.join(".neyvia/kernel/a.token"), home.join(".neyvia/claude-mod.json"),
            managed.join("workspace/.neyvia/sessions.sqlite3"), managed.join("workspace/.neyvia/chats/00aa/.git/HEAD"),
        ].map(file);
        let kept = [
            program.join("apps/shopping-notes/index.html"), program.join("projects/site/index.html"), program.join("notes.md"),
            managed.join("workspace/projects/site/index.html"), managed.join("workspace/apps/mine/index.html"),
            managed.join("Apps/shopping-notes/app.exe"), managed.join("neyvia-desktop.exe"), managed.join("workspaces-of-mine/.agent_control/x"),
            root.join("elsewhere/keep.txt"), root.join("elsewhere/chats/11bb/site.html"),
            // Made in a chat without a folder, which is how a new chat starts.
            managed.join("workspace/.neyvia/chats/11bb/site/index.html"), managed.join("workspace/.neyvia/chats/11bb/.git/HEAD"),
            home.join(".neyvia/mods/packs/claude-code/client.py"), home.join(".neyvia/file-cleanup/salvage/a/.env"),
            home.join(".neyvia/craft/links.json"),
        ].map(file);
        #[cfg(unix)]
        for link in ["cache", ".neyvia"] {
            std::os::unix::fs::symlink(root.join("elsewhere"), managed.join(link)).unwrap();
        }
        assert!(holds_own_work(&program, &managed));
        assert!(remove(&own_data(&program, &managed, Some(&home)), Duration::ZERO));
        for path in &gone {
            assert!(!path.exists(), "{} should be gone", path.display());
        }
        for path in &kept {
            assert!(path.is_file(), "{} should stay", path.display());
        }
        assert!(managed.join("cache").symlink_metadata().is_err() && managed.join(".neyvia").symlink_metadata().is_err());
        assert!(own_data(&program, &managed, Some(&home)).is_empty());
        fs::remove_dir_all(managed.join("workspace/apps")).unwrap();
        fs::remove_dir_all(managed.join("workspace/projects")).unwrap();
        fs::remove_dir_all(program.join("apps")).unwrap();
        assert!(holds_own_work(&program, &managed), "made in a project beside the program");
        fs::remove_dir_all(program.join("projects")).unwrap();
        assert!(holds_own_work(&program, &managed), "made in a chat without a folder");
        fs::remove_dir_all(managed.join("workspace")).unwrap();
        assert!(!holds_own_work(&program, &managed));
        let first = managed.join("workspace/projects/My first project");
        fs::create_dir_all(&first).unwrap();
        assert!(!holds_own_work(&program, &managed), "nothing was made in the first project");
        let site = file(managed.join("workspace/projects/site/index.html"));
        assert!(holds_own_work(&program, &managed));
        remove_empty_projects(&managed.join("workspace"));
        assert!(!first.exists() && site.is_file());
        fs::remove_file(site).unwrap();
        remove_empty_projects(&managed.join("workspace"));
        assert!(!managed.join("workspace/projects").exists());
        fs::remove_dir_all(managed.join("workspace")).unwrap();
        file(program.join("apps/shopping-notes/index.html"));
        assert!(holds_own_work(&program, &managed), "an app the person made");
        fs::write(program.join("backend-bundle-manifest.json"), r#"{"sourceHashes":{"apps/Shopping-Notes/neyvia.module.json":"0"}}"#).unwrap();
        assert!(!holds_own_work(&program, &managed), "only what came with Neyvia");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn the_question_says_whether_work_would_be_cut_off() {
        assert!(question(true).contains("cuts off"));
        assert!(!question(false).contains("cuts off"));
    }
}

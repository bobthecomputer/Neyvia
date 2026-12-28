//! Starting the PC service, keeping it running, and telling the person when it does not start.
//!
//! The service is the web backend the window loads its interface from. It outlives the window, so a new version of the
//! app finds the one an earlier version started. `grant_agent/service_handover.py` does what needs a look at running
//! programs or at the person's data; this file decides when.
use std::{
    fs,
    io::{Read as _, Seek as _, SeekFrom, Write as _},
    path::{Path, PathBuf},
    process::Stdio,
    sync::{atomic::{AtomicBool, Ordering}, Mutex},
    time::{Duration, Instant},
};

use serde_json::{json, Value};
use tokio::{io::{AsyncReadExt, AsyncWriteExt}, net::TcpStream, process::Child, sync::Notify, time::{sleep, timeout}};

use super::{app_update, hide_child_console, keep_log_small, now_utc_iso, pc_service_port, private_mac, runtime_env, service_owner};

/// In the data folder once it is the one in use. `service_handover.py` writes it after the last byte is in place.
const HOME_MARK: &str = ".neyvia-home.json";
const LOG_MAX: u64 = super::PC_SERVICE_LOG_MAX;

// ---------------------------------------------------------------- what the page shows while the service is away

/// Read by `desktop_recovery.js` with every pulse.
#[derive(Clone, Debug, PartialEq, serde::Serialize)]
pub struct Status {
    /// running, starting, installing, moving, waiting (an update waits for work in progress), choose (which of two data
    /// folders to use) or failed
    phase: &'static str,
    message: String,
    /// Where the technical details are.
    log: Option<PathBuf>,
}

static STATUS: Mutex<Option<Status>> = Mutex::new(None);
static WAKE: Notify = Notify::const_new();
/// The person chose to stop the running work and use the new version now, or, asked which data to use, the older version's.
static NOW: AtomicBool = AtomicBool::new(false);

pub fn status() -> Option<Status> {
    STATUS.lock().ok()?.clone()
}

fn show(phase: &'static str, message: impl Into<String>) {
    let status = Status { phase, message: message.into(), log: (phase == "failed").then(log_path).flatten() };
    if let Ok(mut current) = STATUS.lock() {
        *current = Some(status);
    }
}

/// "Try again", "Switch now" and the answer to `choose_data` on the page.
#[tauri::command]
pub fn desktop_service_retry(window: tauri::WebviewWindow, now: Option<bool>) {
    if window.label() == super::MAIN_WINDOW_LABEL {
        if now == Some(true) {
            NOW.store(true, Ordering::Release);
        }
        WAKE.notify_one();
    }
}

fn log_path() -> Option<PathBuf> {
    let folder = runtime_env::managed_root()?.join("logs");
    fs::create_dir_all(&folder).ok()?;
    Some(folder.join("pc-service.log"))
}

fn open_log() -> Option<fs::File> {
    fs::OpenOptions::new().create(true).append(true).open(log_path()?).ok()
}

fn note(message: &str) {
    log::info!("{message}");
    if let Some(mut file) = open_log() {
        let _ = writeln!(file, "[{}] {message}", now_utc_iso());
    }
}

// ---------------------------------------------------------------- where the program and the person's data are

/// An installed Neyvia keeps chats and settings in the person's own application-support folder, whatever happens to the
/// program's: an update, another installer or a removed app replaces that one.
pub fn data_home() -> Option<PathBuf> {
    #[cfg(target_os = "macos")]
    if std::env::var_os("NEYVIA_RUNTIME_ROOT").is_none() {
        return super::home_dir_path().map(|home| home.join("Library/Application Support/Neyvia/workspace"));
    }
    runtime_env::managed_root().map(|managed| managed.join("workspace"))
}

/// Neyvia has run with this folder. `provisioning` alone is a note about compiled files, and `.gitignore` only
/// keeps the folder out of Git (`holds_data` in Python).
fn holds_data(root: &Path) -> bool {
    fs::read_dir(root.join(".agent_control"))
        .is_ok_and(|entries| entries.flatten().any(|entry| entry.file_name() != "provisioning" && entry.file_name() != ".gitignore"))
}

/// The data folder of the installed program at `program`. Data an older version left beside the program stays in use
/// until `start` has moved it.
pub fn installed_data_root(program: &Path) -> Result<PathBuf, String> {
    match data_home() {
        Some(home) => data_root(program, home),
        None => Ok(program.to_path_buf()),
    }
}

fn data_root(program: &Path, home: PathBuf) -> Result<PathBuf, String> {
    if !home.join(HOME_MARK).is_file() && holds_data(program) {
        return Ok(program.to_path_buf());
    }
    #[cfg(unix)]
    let made = std::os::unix::fs::DirBuilderExt::mode(fs::DirBuilder::new().recursive(true), 0o700).create(&home);
    #[cfg(not(unix))]
    let made = fs::create_dir_all(&home);
    made.map_err(|error| format!("Neyvia could not create the folder for your chats and settings, {}: {error}", home.display()))?;
    Ok(home)
}

struct Places {
    /// The backend's code and interface.
    program: PathBuf,
    /// The person's chats and settings.
    data: PathBuf,
    /// The program came with this app, so this app may stop, start and restart its service. A source checkout has a
    /// launcher of its own.
    installed: bool,
}

pub fn same_folder(one: &Path, other: &Path) -> bool {
    one == other || matches!((one.canonicalize(), other.canonicalize()), (Ok(one), Ok(other)) if one == other)
}

fn places() -> Result<Places, String> {
    let data = super::resolve_workspace_root(None)?;
    let bundled = runtime_env::bundled_backend_root();
    let installed = !runtime_env::runs_in_place(&data);
    let program = if installed { bundled } else { Some(data.clone()) };
    let complete = |program: &PathBuf| program.join("scripts").join("run_web_backend.py").is_file()
        && program.join("web").join("dist").join("index.html").is_file();
    match program {
        Some(program) if complete(&program) => Ok(Places { program, data, installed }),
        program => {
            log::error!("no backend entry point or interface in {program:?}");
            Err("Some of Neyvia's program files are missing. Install Neyvia again; your chats and settings stay.".into())
        }
    }
}

// ---------------------------------------------------------------- which build runs

/// Which build the service this app last started was for.
fn record_path() -> Option<PathBuf> {
    runtime_env::managed_root().map(|managed| managed.join("pc-service.json"))
}

fn record() -> Value {
    record_path().and_then(|path| fs::read(path).ok())
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .unwrap_or(Value::Null)
}

/// The interface build a backend folder carries (`web/dist/desktop-entry.json`'s `builtAt`).
fn interface_built_at(program: &Path) -> Option<String> {
    let bytes = fs::read(program.join("web").join("dist").join("desktop-entry.json")).ok()?;
    serde_json::from_slice::<Value>(&bytes).ok()?.get("builtAt")?.as_str().map(str::to_owned)
}

/// The interface alone does not tell two versions apart: a release can change only the backend, whose files the
/// installer's list names.
fn build_of(program: &Path) -> String {
    use sha2::{Digest, Sha256};
    let list = fs::read(program.join("backend-bundle-manifest.json")).unwrap_or_default();
    format!("{} {}", interface_built_at(program).unwrap_or_default(), &format!("{:x}", Sha256::digest(list))[..16])
}

/// Whether the running service was started for another build. Asking the service would not do: it reads its interface
/// from disk, so an old one already reports the new files.
fn is_outdated(places: &Places) -> bool {
    let record = record();
    record["build"].as_str() != Some(build_of(&places.program).as_str())
        || record["root"].as_str().map(Path::new) != Some(places.program.as_path())
}

/// The start scripts whose service this app may replace: its own, and that of the installation which started the last
/// one (the app was moved, or installed again in another place). Never one of a source checkout.
fn replaceable_scripts(program: &Path, record: &Value) -> Vec<PathBuf> {
    let script = |root: &Path| root.join("scripts").join("run_web_backend.py");
    let mut scripts = vec![script(program)];
    if let Some(root) = record["root"].as_str().map(PathBuf::from) {
        if root != program && (!root.exists() || root.join("backend-bundle-manifest.json").is_file()) {
            scripts.push(script(&root));
        }
    }
    scripts
}

// ---------------------------------------------------------------- the port

async fn answers() -> bool {
    matches!(timeout(Duration::from_millis(800), TcpStream::connect(("127.0.0.1", pc_service_port()))).await, Ok(Ok(_)))
}

/// Whether Neyvia is what answers. `None`: no answer in time, as from a service that is still busy.
async fn is_neyvia() -> Option<bool> {
    let port = pc_service_port();
    let mut answer = Vec::new();
    let ask = async {
        let mut stream = TcpStream::connect(("127.0.0.1", port)).await?;
        stream.write_all(format!("GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n").as_bytes()).await?;
        stream.take(64 * 1024).read_to_end(&mut answer).await
    };
    let _ = timeout(Duration::from_secs(8), ask).await;
    (!answer.is_empty()).then(|| String::from_utf8_lossy(&answer).contains("fluxio-web"))
}

enum Port {
    Free,
    Neyvia,
    Taken(String),
}

async fn port() -> Port {
    if !answers().await {
        return Port::Free;
    }
    if service_owner::pc_service_holder().await == service_owner::Holder::Other {
        return Port::Taken("Another account or program on this computer is using the connection Neyvia needs. Close Neyvia in the other account, then try again.".into());
    }
    if is_neyvia().await != Some(false) {
        return Port::Neyvia;
    }
    let name = match places() {
        Ok(places) => ask_helper(&places.program, &["owner", "--port", &pc_service_port().to_string()]).await,
        Err(_) => None,
    };
    let name = name.and_then(|answer| answer["name"].as_str().map(|name| format!("The program \"{name}\"")))
        .unwrap_or_else(|| "Another program".into());
    Port::Taken(format!("{name} is using the connection Neyvia needs (port {}). Close it, then try again.", pc_service_port()))
}

// ---------------------------------------------------------------- the helper

/// Run `service_handover.py` with the Python the service uses and return its answer.
async fn ask_helper(program: &Path, args: &[&str]) -> Option<Value> {
    let script = program.join("src").join("grant_agent").join("service_handover.py");
    if !script.is_file() {
        return None;
    }
    let mut command = runtime_env::resolve_python().await.ok()?.command();
    hide_child_console(&mut command);
    // Not ended with this window: a copy of the data that has begun is finished, and the next start waits for it.
    let output = command.arg("-I").arg("-B").arg(script).args(args).stdin(Stdio::null()).output().await.ok()?;
    let answer = String::from_utf8_lossy(&output.stdout).lines().last().and_then(|line| serde_json::from_str(line).ok());
    if answer.is_none() {
        note(&format!("the start helper gave no answer to {}: {}", args[0], String::from_utf8_lossy(&output.stderr).trim()));
    }
    answer
}

enum HandedOver {
    Free,
    /// So many pieces of work would be cut off.
    Busy(u64),
    /// Not a service this app may stop, or it could not be stopped.
    Stays,
}

async fn hand_over(places: &Places, now: bool) -> HandedOver {
    // Only the service knows of a dictation and of the jobs on its own threads. One too old to be asked is looked at
    // from outside, by the helper.
    if !now && app_update::service_works().await == Some(true) {
        return HandedOver::Busy(0);
    }
    let port = pc_service_port().to_string();
    let scripts = replaceable_scripts(&places.program, &record());
    let mut args = vec!["stop", "--port", port.as_str()];
    let names: Vec<String> = scripts.iter().map(|path| path.to_string_lossy().into_owned()).collect();
    for name in &names {
        args.extend(["--script", name.as_str()]);
    }
    if now {
        args.push("--force");
    }
    if same_folder(&places.data, &places.program) {
        args.push("--everything"); // the data moves before the new service starts
    }
    let answer = ask_helper(&places.program, &args).await.unwrap_or(Value::Null);
    match answer["state"].as_str() {
        Some("stopped") => {
            note("stopped the service of an earlier version, so the new version can start");
            HandedOver::Free
        }
        Some("busy") => HandedOver::Busy(answer["count"].as_u64().unwrap_or(0)),
        Some("failed") => {
            note(&format!("the service of an earlier version stays: {}", answer["error"].as_str().unwrap_or("unknown reason")));
            HandedOver::Stays
        }
        _ => HandedOver::Stays,
    }
}

/// Bring the data an older version kept beside the program to the person's own folder. On any problem Neyvia goes on
/// with the old folder and the next start tries again.
async fn move_data(places: &mut Places) {
    let Some(home) = data_home() else { return };
    let beside_the_program = same_folder(&places.data, &places.program);
    if !places.installed || private_mac::enabled() || !(beside_the_program || places.data == home) {
        return;
    }
    if home.join(HOME_MARK).is_file() {
        if holds_data(&places.program) {
            choose_data(&places.program, &home).await;
        }
        return;
    }
    if beside_the_program {
        show("moving", "Neyvia is moving your chats and settings to a folder of their own, where updates cannot touch them. This happens once.");
    }
    let (program, target) = (places.program.to_string_lossy().into_owned(), home.to_string_lossy().into_owned());
    let answer = ask_helper(&places.program, &["move", "--program", &program, "--home", &target]).await.unwrap_or(Value::Null);
    if answer["state"] == "done" {
        if beside_the_program {
            note(&format!("your chats and settings are now in {target}; the earlier copy stays in {program}"));
            if answer["left"].as_u64().unwrap_or(0) > 0 {
                note(&format!("projects and apps in {program} were not moved and go on being used there; {} lists them", home.join(HOME_MARK).display()));
            }
        }
        places.data = home;
    } else {
        note(&format!("your chats and settings stay in {program} for now: {}", answer["error"].as_str().unwrap_or("the move gave no answer")));
    }
}

/// The answer of `service_handover.py move` once the data has moved: where an older version, installed again after that,
/// left newer data, and the day it was last used.
fn newer_data(answer: &Value) -> Option<(&str, &str)> {
    Some((answer["newerDataIn"].as_str()?, answer["lastUsed"].as_str().unwrap_or("a later day")))
}

fn which_data(older_version: &str, used: &str, here: &Path, trouble: &str) -> String {
    format!("{trouble}An older Neyvia was used on this computer after this version, last on {used}. The chats and settings from \
             there are in {older_version} and are not shown here yet. This version's own chats and settings are in {}. Which ones \
             should Neyvia use? Nothing is deleted: the others stay on this computer.", here.display())
}

/// An older version that was installed again goes on in the program folder, so there are two sets of chats and settings.
/// Only the person knows which one counts, so the start waits for the answer. The other set is kept.
async fn choose_data(program: &Path, home: &Path) {
    let (from, to) = (program.to_string_lossy().into_owned(), home.to_string_lossy().into_owned());
    let ask = ["move", "--program", &from, "--home", &to];
    let mut trouble = String::new();
    loop {
        let found = ask_helper(program, &ask).await.unwrap_or(Value::Null);
        let Some((older_version, used)) = newer_data(&found) else { return };
        note(&format!("an older version left newer chats and settings in {older_version} (last used {used})"));
        NOW.store(false, Ordering::Release);
        let _ = timeout(Duration::ZERO, WAKE.notified()).await; // a press from before is not the answer
        show("choose", which_data(older_version, used, home, &trouble));
        WAKE.notified().await;
        let bring = NOW.swap(false, Ordering::AcqRel);
        show("moving", if bring { "Neyvia is bringing over your chats and settings from the older version." } else { "Neyvia is starting." });
        let answer = ask_helper(program, &[&ask[..], &["--use", if bring { "program" } else { "home" }]].concat()).await.unwrap_or(Value::Null);
        if !bring {
            note(&format!("the person keeps the chats and settings in {to}; the older version's stay in {from}"));
            return;
        }
        if answer["state"] == "done" {
            note(&format!("the older version's chats and settings are now in {to}; what was there is kept in {}", answer["setAside"].as_str().unwrap_or("no other folder")));
            return;
        }
        let why = answer["error"].as_str().unwrap_or("the copy gave no answer");
        note(&format!("the older version's chats and settings were not brought over: {why}"));
        trouble = format!("That did not work, and nothing was changed: {}. To try again later, close Neyvia: it asks again at the next start. ", why.trim_end_matches('.'));
    }
}

/// Settings the backend looks for in the data folder and nowhere else. While data lay beside the program, it found the
/// ones that come with Neyvia there, and the skills in `.codex/skills`.
const DEFAULTS: [&str; 10] = ["challenge_presets.json", "connected_apps.json", "constitution.json", "design_coach.json", "modes.json",
    "neyvia_context_policy.json", "neyvia_marketplace_apps.json", "personas.json", "profiles.json", "skills.json"];

/// The files below `folder`, as `folder/a/b`.
fn files_below(root: &Path, folder: &str, found: &mut Vec<String>) {
    for entry in fs::read_dir(root.join(folder)).into_iter().flatten().flatten() {
        let name = format!("{folder}/{}", entry.file_name().to_string_lossy());
        match entry.file_type() {
            Ok(kind) if kind.is_dir() => files_below(root, &name, found),
            Ok(kind) if kind.is_file() => found.push(name),
            _ => {}
        }
    }
}

/// Give the data folder this version's default settings and skills. A file the person changed is theirs: it stays as it
/// is. So does a skill the person deleted; a missing setting comes back, because the backend needs it.
fn bring_default_settings(program: &Path, data: &Path) -> std::io::Result<()> {
    use sha2::{Digest, Sha256};
    let ours = data.join("config").join(".neyvia-defaults.json"); // name -> fingerprint of the copy an app wrote
    fs::create_dir_all(data.join("config"))?;
    let mut written: serde_json::Map<String, Value> = fs::read(&ours).ok()
        .and_then(|bytes| serde_json::from_slice(&bytes).ok()).unwrap_or_default();
    let before = written.clone();
    let mut names: Vec<String> = DEFAULTS.iter().map(|name| format!("config/{name}")).collect();
    files_below(program, ".codex/skills", &mut names);
    for name in names {
        let Ok(shipped) = fs::read(program.join(&name)) else { continue };
        let print = |bytes: &[u8]| Value::from(format!("{:x}", Sha256::digest(bytes)));
        let target = data.join(&name);
        let here = fs::read(&target).ok();
        let untouched = match &here {
            Some(here) => *here == shipped || written.get(&name) == Some(&print(here)),
            None => name.starts_with("config/") || !written.contains_key(&name),
        };
        if !untouched {
            continue;
        }
        if here.as_ref() != Some(&shipped) {
            if let Some(folder) = target.parent() {
                fs::create_dir_all(folder)?;
            }
            let part = target.with_extension("part");
            fs::write(&part, &shipped)?;
            fs::rename(&part, &target)?;
        }
        written.insert(name, print(&shipped));
    }
    if written != before {
        fs::write(ours, Value::Object(written).to_string())?;
    }
    Ok(())
}

/// The skills in this data folder that are still as an app wrote them. The others are the person's.
pub fn default_skills(data: &Path) -> Vec<PathBuf> {
    use sha2::{Digest, Sha256};
    let written: serde_json::Map<String, Value> = fs::read(data.join("config").join(".neyvia-defaults.json")).ok()
        .and_then(|bytes| serde_json::from_slice(&bytes).ok()).unwrap_or_default();
    fs::read_dir(data.join(".codex/skills")).into_iter().flatten().flatten().filter(|skill| {
        let mut files = Vec::new();
        files_below(data, &format!(".codex/skills/{}", skill.file_name().to_string_lossy()), &mut files);
        !files.is_empty() && files.iter().all(|name| fs::read(data.join(name))
            .is_ok_and(|bytes| written.get(name) == Some(&Value::from(format!("{:x}", Sha256::digest(bytes))))))
    }).map(|skill| skill.path()).collect()
}

// ---------------------------------------------------------------- starting it

/// A file can be made in the program's folder. A signed Mac app must not change, even where it could.
fn may_write_in(program: &Path) -> bool {
    if cfg!(target_os = "macos") {
        return false;
    }
    let probe = program.join(format!(".neyvia-write-{}", std::process::id()));
    let made = fs::OpenOptions::new().write(true).create_new(true).open(&probe).is_ok();
    let _ = fs::remove_file(probe);
    made
}

struct Started {
    child: Child,
    /// Length of the log before this start, to find what this one said.
    log_from: u64,
}

async fn launch(places: &mut Places) -> Result<Started, String> {
    let python = {
        let program = places.program.clone();
        let ready = runtime_env::resolve_backend_python(&program);
        tokio::pin!(ready);
        tokio::select! {
            python = &mut ready => python,
            _ = sleep(Duration::from_secs(4)) => {
                show("installing", "Neyvia is checking and setting up the packages it needs. The first time this takes a few minutes and needs the internet.");
                ready.await
            }
        }
    }?;
    move_data(places).await;
    if places.installed && !private_mac::enabled() && !same_folder(&places.data, &places.program) {
        if let Err(error) = bring_default_settings(&places.program, &places.data) {
            note(&format!("the default settings could not be copied: {error}"));
        }
    }
    show("starting", "Neyvia is starting. The first time this can take a minute.");
    let (program, data) = (&places.program, &places.data);
    if let Some(path) = log_path() {
        keep_log_small(&path, LOG_MAX);
    }
    note(&format!("starting the PC service from {} with Python {}", program.display(), python.version_text()));
    let log_from = log_path().and_then(|path| fs::metadata(path).ok()).map_or(0, |info| info.len());
    let (stdout, stderr) = match open_log().and_then(|file| file.try_clone().ok().map(|copy| (file, copy))) {
        Some((out, err)) => (Stdio::from(out), Stdio::from(err)),
        None => (Stdio::null(), Stdio::null()),
    };
    let mut command = python.command();
    hide_child_console(&mut command);
    command
        .current_dir(data)
        .arg(program.join("scripts").join("run_web_backend.py"))
        .args(["--host", "127.0.0.1", "--port", &pc_service_port().to_string()])
        .arg("--root").arg(data)
        .stdin(Stdio::null()).stdout(stdout).stderr(stderr);
    if data != program {
        command.arg("--static-root").arg(program.join("web").join("dist"));
    }
    if private_mac::enabled() {
        command.arg("--skip-runtime-auto-update");
    } else if places.installed {
        if let Some(managed) = runtime_env::managed_root() {
            command.env("NEYVIA_PROVISIONING_ROOT", managed.join("provisioning"));
            if !may_write_in(program) {
                command.env("PYTHONPYCACHEPREFIX", managed.join("cache").join("python"));
            }
        }
    }
    let child = command.spawn().map_err(|error| format!("Neyvia's service could not be started: {error}"))?;
    if let Some(path) = record_path() {
        let facts = json!({ "builtAt": interface_built_at(program), "build": build_of(program), "root": program, "data": data,
                            "pid": child.id(), "startedAt": now_utc_iso() });
        let _ = fs::write(path, facts.to_string());
    }
    Ok(Started { child, log_from })
}

/// Whether even a small file no longer fits beside the person's data. SQLite then reports only "disk I/O error" or
/// "unable to open database file", which have other causes too.
fn disk_is_full(data: &Path) -> bool {
    let probe = data.join(format!(".neyvia-space-{}", std::process::id()));
    let written = fs::File::create(&probe).and_then(|mut file| {
        let block = vec![0x5a_u8; 1 << 20];
        (0..16).try_for_each(|_| file.write_all(&block))?;
        file.sync_all()
    });
    let _ = fs::remove_file(probe);
    written.is_err_and(|error| no_space(&error))
}

fn no_space(error: &std::io::Error) -> bool {
    error.kind() == std::io::ErrorKind::StorageFull
}

const BROKEN_PACKAGES: [&str; 3] = ["ModuleNotFoundError", "ImportError", "DLL load failed"];

/// What happened, why, and what to do, from what the service wrote before it ended.
fn why_it_ended(happened: &str, said: &str, data: &Path) -> String {
    explain(happened, said, data, disk_is_full)
}

fn explain(happened: &str, said: &str, data: &Path, is_full: impl Fn(&Path) -> bool) -> String {
    let says = |words: &[&str]| words.iter().any(|word| said.contains(word));
    if says(&["Errno 28]", "WinError 112]", "disk is full", "No space left"])
        || says(&["disk I/O error", "unable to open database file"]) && is_full(data)
    {
        return format!("{happened} because this computer's disk is full. Free some space, then try again.");
    }
    let last = said.lines().rev().map(str::trim).find(|line| !line.is_empty() && !line.starts_with(['{', '}', '^', '~']));
    // The service's own sentence for the person ends with what to do, so it is shown whole (wait_for_change has the limit).
    if let Some((_, own)) = last.and_then(|line| line.split_once(": ")).filter(|(kind, own)| !kind.contains(' ') && own.starts_with("Neyvia")) {
        return format!("{happened}. {own}");
    }
    if says(&["PermissionError", "attempt to write a readonly database"]) {
        return format!("{happened} because it is not allowed to change its files in {}. Allow it in your security program or in the folder's settings, then try again.", data.display());
    }
    match last {
        Some(line) => format!("{happened}. Its last message was: {}", line.chars().take(300).collect::<String>()),
        None => format!("{happened} without saying why. Try again, or restart the computer."),
    }
}

fn said_since(from: u64) -> String {
    let mut text = Vec::new();
    if let Some(mut file) = log_path().and_then(|path| fs::File::open(path).ok()) {
        let length = file.metadata().map_or(0, |info| info.len());
        let start = if from <= length { from } else { 0 }.max(length.saturating_sub(64 * 1024));
        if file.seek(SeekFrom::Start(start)).is_ok() {
            let _ = file.read_to_end(&mut text);
        }
    }
    String::from_utf8_lossy(&text).into_owned()
}

// ---------------------------------------------------------------- keeping it running

/// How long to wait before the next start of a service that ended by itself. `None`: it keeps ending, so ask the person.
fn pause_before_restart(ended: &mut Vec<Instant>, now: Instant) -> Option<Duration> {
    ended.retain(|at| now.duration_since(*at) < Duration::from_secs(600));
    ended.push(now);
    [2, 10, 30, 60].get(ended.len() - 1).map(|seconds| Duration::from_secs(*seconds))
}

/// Say what is wrong and wait: for the person's "Try again", or for the problem to go away by itself.
async fn wait_for_change(message: String) {
    note(&message);
    // Where a Python was looked for is for the log, not for the person.
    let plain = message.split(" Searched: ").next().unwrap_or(&message);
    let short: String = plain.chars().take(700).collect();
    show("failed", if short.len() < plain.len() { short + "…" } else { short });
    let was_answering = answers().await;
    loop {
        tokio::select! {
            _ = WAKE.notified() => return show("starting", "Neyvia is starting."),
            _ = sleep(Duration::from_secs(5)) => if answers().await != was_answering { return },
        }
    }
}

/// Wait until nothing has answered for `patience`. A single missed answer is a busy computer, not an ended service.
async fn wait_until_gone(patience: Duration) {
    let mut silent: Option<Instant> = None;
    loop {
        sleep(Duration::from_secs(5)).await;
        if answers().await {
            silent = None;
        } else if silent.get_or_insert_with(Instant::now).elapsed() >= patience {
            return;
        }
    }
}

/// Something else has the port and gets ready. Its start may take a while on a slow disk.
async fn wait_until_answering(limit: Duration) -> bool {
    let until = Instant::now() + limit;
    while Instant::now() < until {
        if answers().await {
            return true;
        }
        sleep(Duration::from_millis(500)).await;
    }
    false
}

/// A service that has not answered after this long most likely hangs.
const SLOW_START: Duration = Duration::from_secs(300);

/// `scripts/start-neyvia-controller.ps1` runs. It restarts the service itself when a change is applied while Neyvia runs.
fn controller_runs() -> bool {
    runtime_env::managed_root().is_some_and(|root| root.join("controller-supervisor").join("supervisor-ready.json").is_file())
}

/// The service's exit code when another one has its port (`web_backend.main`).
const PORT_IN_USE: i32 = 98;

/// Follow a service this app started until it ends. `Ok`: it had answered. `Err`: it never did; with its exit code.
async fn follow(child: &mut Child) -> Result<(), Option<i32>> {
    let (mut answered, mut slow, since) = (false, false, Instant::now());
    loop {
        tokio::select! {
            ended = child.wait() => {
                let code = ended.ok().and_then(|status| status.code());
                // The answer may have come from the service that has the port.
                return if answered && code != Some(PORT_IN_USE) { Ok(()) } else { Err(code) };
            }
            _ = sleep(Duration::from_millis(500)), if !answered => if answers().await {
                answered = true;
                show("running", "");
            } else if !slow && since.elapsed() >= SLOW_START {
                slow = true;
                let _ = timeout(Duration::ZERO, WAKE.notified()).await; // a press from before is not about this
                note("the PC service has not answered yet");
                show("failed", "Neyvia's service takes much longer to start than it should. It may still come up by itself. To start it anew, choose Try again.");
            },
            _ = WAKE.notified(), if slow && !answered => {
                show("starting", "Neyvia is starting.");
                let _ = child.start_kill();
            }
        }
    }
}

/// Start the bundled backend as the PC service when nothing answers on its port, replace the one an earlier version of
/// the app left running, and start it again when it ends by itself. It keeps running after the window closes.
pub fn start(allow_replace: bool) {
    show("starting", "Neyvia is starting. The first time this can take a minute.");
    tauri::async_runtime::spawn(keep_running(allow_replace));
}

async fn keep_running(mut replace: bool) {
    let mut ended = Vec::new();
    let mut failed_starts = 0;
    loop {
        match port().await {
            Port::Taken(message) => {
                wait_for_change(message).await;
                continue;
            }
            Port::Neyvia => {
                // Without the program's own files nothing could take over, so what answers stays in use.
                let known = places().ok();
                let current = known.as_ref().is_some_and(|places| places.installed && !is_outdated(places));
                if let Some(places) = known.as_ref().filter(|places| replace && places.installed && !current) {
                    match hand_over(places, NOW.swap(false, Ordering::AcqRel)).await {
                        HandedOver::Free => {
                            NOW.store(false, Ordering::Release);
                            show("starting", "Neyvia was updated and is starting the new version.");
                        }
                        HandedOver::Busy(count) => {
                            let work = if count == 1 { "One task is still running" } else { "Work is still running" };
                            show("waiting", format!("Neyvia was updated. {work}, so the new version starts by itself when that is done."));
                            tokio::select! { _ = WAKE.notified() => {}, _ = sleep(Duration::from_secs(60)) => {} }
                            if NOW.load(Ordering::Acquire) {
                                show("starting", "Neyvia is switching to the new version.");
                            }
                        }
                        HandedOver::Stays => replace = false,
                    }
                    continue;
                }
                show("running", "");
                if current {
                    // From here on only the service of another installation can be a different one. Two open windows of
                    // two installations must not go on replacing each other's.
                    replace = false;
                    wait_until_gone(Duration::from_secs(if controller_runs() { 60 } else { 15 })).await;
                } else {
                    // Somebody else's launcher runs this one and may be replacing it. Starting another would show other data.
                    wait_until_gone(Duration::from_secs(60)).await;
                    wait_for_change("The Neyvia service this window was using has stopped. Try again to start it.".into()).await;
                }
                continue;
            }
            Port::Free => {}
        }

        show("starting", "Neyvia is starting. The first time this can take a minute.");
        let mut places = match places() {
            Ok(places) => places,
            Err(message) => {
                wait_for_change(message).await;
                continue;
            }
        };
        let mut started = match launch(&mut places).await {
            Ok(started) => started,
            Err(message) => {
                wait_for_change(message).await;
                continue;
            }
        };
        match follow(&mut started.child).await {
            Ok(()) => {
                failed_starts = 0;
                replace = false;
                note("the PC service ended while Neyvia was open");
                show("starting", "Neyvia's service stopped and is starting again.");
                // A checkout's own launcher, or the service itself, may already be starting the next one.
                if (!places.installed || controller_runs()) && wait_until_answering(Duration::from_secs(60)).await {
                    continue;
                }
                match pause_before_restart(&mut ended, Instant::now()) {
                    Some(pause) => sleep(pause).await,
                    None => {
                        ended.clear();
                        wait_for_change(why_it_ended("Neyvia's service keeps stopping", &said_since(started.log_from), &places.data)).await;
                    }
                }
            }
            // Another service has the port already and is getting ready.
            Err(Some(PORT_IN_USE)) => {
                if !wait_until_answering(Duration::from_secs(180)).await {
                    wait_for_change(format!("Another program holds the connection Neyvia needs (port {}) and does not answer. Restart the computer, or close that program, then try again.", pc_service_port())).await;
                }
            }
            Err(_) => {
                let said = said_since(started.log_from);
                if BROKEN_PACKAGES.iter().any(|word| said.contains(word)) {
                    wait_for_change(if runtime_env::install_packages_again() {
                        "Some of the packages Neyvia needs are damaged or missing. Try again: Neyvia then installs them anew, which takes a few minutes and needs the internet."
                    } else {
                        "Some of the parts Neyvia needs are damaged or missing. Install Neyvia again; your chats and settings stay."
                    }.into()).await;
                    continue;
                }
                failed_starts += 1;
                if failed_starts < 2 {
                    sleep(Duration::from_secs(2)).await;
                    continue;
                }
                failed_starts = 0;
                wait_for_change(why_it_ended("Neyvia's service stopped while it was starting", &said, &places.data)).await;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn folder(name: &str) -> PathBuf {
        let folder = std::env::temp_dir().join(format!("neyvia-service-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir_all(&folder).unwrap();
        folder
    }

    #[test]
    fn data_lives_in_the_persons_folder_once_it_is_there() {
        let base = folder("home");
        let (program, home) = (base.join("backend"), base.join("workspace"));
        fs::create_dir_all(program.join(".agent_control/provisioning")).unwrap();
        fs::write(program.join(".agent_control/.gitignore"), "*\n").unwrap();
        // A new installation: the program folder holds no data.
        assert_eq!(data_root(&program, home.clone()).unwrap(), home);
        // An older version kept chats beside the program: they stay in use until they are moved.
        fs::write(program.join(".agent_control/neyvia_web_admin.json"), "{}").unwrap();
        assert_eq!(data_root(&program, home.clone()).unwrap(), program);
        // Moved: the old copy is still there and is not used again.
        fs::write(home.join(HOME_MARK), "{}").unwrap();
        assert_eq!(data_root(&program, home.clone()).unwrap(), home);
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn default_settings_follow_the_version_and_changed_ones_stay() {
        let base = folder("defaults");
        let (program, data) = (base.join("program"), base.join("data"));
        fs::create_dir_all(program.join("config")).unwrap();
        let ship = |version: &str| for name in ["skills.json", "profiles.json", "neyvia_mesh.json"] {
            fs::write(program.join("config").join(name), format!("{name} {version}")).unwrap();
        };
        let skill = |root: &Path, name: &str| root.join(".codex/skills").join(name).join("SKILL.md");
        for name in ["kept", "deleted", "moved"] {
            fs::create_dir_all(skill(&program, name).parent().unwrap()).unwrap();
            fs::write(skill(&program, name), "one").unwrap();
        }
        // An older version's copy came with the person's data; it is the shipped one, not theirs.
        fs::create_dir_all(skill(&data, "moved").parent().unwrap()).unwrap();
        fs::write(skill(&data, "moved"), "one").unwrap();
        let read = |name: &str| fs::read_to_string(data.join("config").join(name)).unwrap_or_default();
        ship("1");
        bring_default_settings(&program, &data).unwrap();
        assert_eq!((read("skills.json"), read("neyvia_mesh.json")), ("skills.json 1".into(), String::new()));
        fs::write(data.join("config/profiles.json"), "mine").unwrap();
        fs::remove_dir_all(skill(&data, "deleted").parent().unwrap()).unwrap();
        for name in ["kept", "deleted", "moved"] {
            fs::write(skill(&program, name), "two").unwrap();
        }
        ship("2");
        bring_default_settings(&program, &data).unwrap();
        bring_default_settings(&program, &data).unwrap();
        assert_eq!((read("skills.json"), read("profiles.json")), ("skills.json 2".into(), "mine".into()));
        let skills = ["kept", "deleted", "moved"].map(|name| fs::read_to_string(skill(&data, name)).unwrap_or_default());
        assert_eq!(skills, ["two", "", "two"]);
        fs::write(skill(&data, "kept"), "changed by me").unwrap();
        assert_eq!(default_skills(&data), [data.join(".codex/skills/moved")]);
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn a_release_that_changes_only_the_backend_is_another_build() {
        let base = folder("build");
        fs::create_dir_all(base.join("web/dist")).unwrap();
        fs::write(base.join("web/dist/desktop-entry.json"), r#"{"builtAt":"2026-12-24T10:00:00Z"}"#).unwrap();
        fs::write(base.join("backend-bundle-manifest.json"), "one").unwrap();
        let first = build_of(&base);
        assert!(first.starts_with("2026-12-24T10:00:00Z "));
        fs::write(base.join("backend-bundle-manifest.json"), "two").unwrap();
        assert_ne!(first, build_of(&base));
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn only_installed_programs_are_replaced() {
        let base = folder("scripts");
        let (program, checkout, other) = (base.join("new"), base.join("checkout"), base.join("other"));
        for path in [&program, &checkout, &other] {
            fs::create_dir_all(path).unwrap();
        }
        fs::write(other.join("backend-bundle-manifest.json"), "{}").unwrap();
        let count = |root: &Path| replaceable_scripts(&program, &json!({ "root": root })).len();
        assert_eq!(replaceable_scripts(&program, &Value::Null), [program.join("scripts").join("run_web_backend.py")]);
        assert_eq!(count(&program), 1);
        assert_eq!(count(&checkout), 1);
        assert_eq!(count(&other), 2);
        assert_eq!(count(&base.join("moved away")), 2);
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn a_failed_start_says_why_and_what_to_do() {
        let why = |said: &str| why_it_ended("Neyvia's service stopped", said, Path::new("/home/me/data"));
        assert!(why("Traceback\nOSError: [Errno 28] No space left on device").contains("disk is full. Free some space"));
        assert!(why("PermissionError: [WinError 5] Access is denied: 'x'").contains("/home/me/data. Allow it"));
        assert_eq!(why("Traceback\nValueError: strange\n\n"), "Neyvia's service stopped. Its last message was: ValueError: strange");
        assert!(why("").starts_with("Neyvia's service stopped without saying why."));
        // SQLite's own words for a full disk have other causes too: here there is room, so they are repeated as they are.
        let base = folder("room");
        let with_room = why_it_ended("Neyvia's service stopped", "sqlite3.OperationalError: disk I/O error", &base);
        assert_eq!(with_room, "Neyvia's service stopped. Its last message was: sqlite3.OperationalError: disk I/O error");
        assert_eq!(fs::read_dir(&base).unwrap().count(), 0);
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn a_damaged_chat_file_is_told_with_what_to_do() {
        // As state_recovery.ChatsUnreadable ends the service's log, with a path as long as Windows allows.
        let path = format!("C:\\{}", "a".repeat(257));
        let own = format!("Neyvia cannot read its chats, because the file {path} is damaged. Neyvia has not deleted anything. \
            Close Neyvia and copy that file to a safe place, with the files beside it that end in -wal and -shm. \
            Then put back a copy from your own backup, or move the damaged files away to start with an empty chat list.");
        let said = format!("sqlite3.DatabaseError: file is not a database\n\nTraceback (most recent call last):\n    raise it\n\
            grant_agent.state_recovery.ChatsUnreadable: {own}\n");
        let told = why_it_ended("Neyvia's service stopped while it was starting", &said, Path::new("/home/me/data"));
        assert_eq!(told, format!("Neyvia's service stopped while it was starting. {own}"));
        assert!(told.chars().count() <= 700, "the window would cut what to do: {}", told.chars().count());
        // Another program's message is still named as one, and is still cut.
        assert_eq!(why_it_ended("It stopped", &format!("ValueError: {}", "x".repeat(900)), Path::new("/")).chars().count(), 12 + 22 + 300);
    }

    #[test]
    fn a_full_disk_is_named_whatever_the_database_says() {
        for said in ["sqlite3.OperationalError: disk I/O error", "sqlite3.OperationalError: unable to open database file",
                     "OSError: [WinError 112] There is not enough space on the disk"] {
            let told = explain("Neyvia's service stopped while it was starting", said, Path::new("/home/me/data"), |_| true);
            assert_eq!(told, "Neyvia's service stopped while it was starting because this computer's disk is full. Free some space, then try again.");
        }
        assert!(explain("It stopped", "ValueError: strange", Path::new("/"), |_| true).ends_with("ValueError: strange"));
        // The system's own numbers for a full disk: ENOSPC, and Windows' ERROR_DISK_FULL and ERROR_HANDLE_DISK_FULL.
        for code in if cfg!(windows) { vec![112, 39] } else { vec![28] } {
            assert!(no_space(&std::io::Error::from_raw_os_error(code)));
        }
        assert!(!no_space(&std::io::Error::from_raw_os_error(2)));
    }

    #[test]
    fn newer_data_of_an_older_version_is_asked_about_and_nothing_else_is() {
        assert_eq!(newer_data(&json!({ "state": "done", "already": true })), None);
        assert_eq!(newer_data(&Value::Null), None);
        let answer = json!({ "state": "done", "already": true, "newerDataIn": "/app/backend", "lastUsed": "2027-01-03" });
        let (older, used) = newer_data(&answer).unwrap();
        let question = which_data(older, used, Path::new("/home/me/workspace"), "");
        for part in ["last on 2027-01-03", "/app/backend", "/home/me/workspace", "Nothing is deleted"] {
            assert!(question.contains(part), "{question}");
        }
    }

    #[test]
    fn a_service_that_keeps_ending_is_not_started_for_ever() {
        let (mut ended, start) = (Vec::new(), Instant::now());
        let pauses: Vec<_> = (0..5).map(|n| pause_before_restart(&mut ended, start + Duration::from_secs(n))).collect();
        assert_eq!(pauses.iter().flatten().count(), 4);
        assert!(pauses[4].is_none());
        // After ten quiet minutes it is an accident again.
        assert_eq!(pause_before_restart(&mut ended, start + Duration::from_secs(700)), Some(Duration::from_secs(2)));
    }
}

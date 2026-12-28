//! Resolution and bootstrap of the Python backend runtime that Neyvia depends on.
//!
//! Neyvia's desktop shell is a thin Tauri window; every substantive command runs
//! through the `grant_agent` Python package. Historically the shell simply spawned
//! `python` and assumed the development source tree was on disk, which meant an
//! installed build silently failed on a clean machine. This module makes both of
//! those dependencies explicit, discoverable, and truthfully reportable:
//!
//! * [`bundled_backend_root`] locates the backend that ships inside the installer.
//! * [`resolve_python`] resolves a supported interpreter through an ordered chain
//!   and refuses to hand back a program that was never verified to exist.
//! * [`preflight`] reports what Neyvia needs, what was found, where it looked, and
//!   how to recover — without performing any installation.
//! * [`bootstrap`] performs the one installation step Neyvia can own itself:
//!   creating and populating its managed dependency environment.

use std::{
    path::{Path, PathBuf},
    process::Stdio,
    sync::{Mutex, OnceLock},
    time::Duration,
};

use serde::Serialize;
use std::sync::atomic::{AtomicBool, Ordering};
static SIGNED_BASE_VERIFIED: AtomicBool = AtomicBool::new(false);

pub fn confirm_base_pack_verified() { SIGNED_BASE_VERIFIED.store(true, Ordering::Release); }
use serde_json::{json, Value};
use tokio::process::Command as TokioCommand;
use tokio::sync::Mutex as AsyncMutex;

/// Lowest interpreter Neyvia's backend supports, mirroring `requires-python` in
/// `pyproject.toml`. Keep the two in sync.
pub const MIN_PYTHON: (u32, u32) = (3, 12);

/// Newest interpreter the pinned packages have builds for. pip installs exactly the builds
/// named in `backend-requirements.txt`, so a newer Python can never be filled from it. Raise
/// this only together with those pins (`tests/test_release_desktop_python.py` compares them).
pub const MAX_PYTHON: (u32, u32) = (3, 14);

/// Third-party distributions the backend imports at runtime. These mirror the
/// `dependencies` list in `pyproject.toml`; the bundled requirements file is the
/// authority used for installation, this list is what preflight verifies.
const REQUIRED_DISTRIBUTIONS: &[(&str, &str)] = &[
    ("blake3", "Content hashing for artifact and receipt lineage"),
    ("cryptography", "Signature verification for proofs and receipts"),
    ("ddgs", "Web search tool backend"),
    ("jsonschema", "Validation of mission, plan, and contract payloads"),
    ("websockets", "Installed desktop Preview can inspect Chrome or Edge without Playwright"),
    // Imported while the backend starts: an environment without them never comes up.
    ("agents", "Agent runs through the OpenAI Agents SDK"),
    ("numpy", "Numeric work in memory, routing and evaluation"),
    ("scipy", "Statistics behind evaluations and research checks"),
    ("tiktoken", "Token counting for context budgets"),
];

/// Where a resolved interpreter came from. Reported to the operator so a wrong
/// interpreter can be diagnosed without guesswork.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum PythonSource {
    /// `NEYVIA_PYTHON` pointed at it explicitly.
    EnvOverride,
    /// A project-local virtual environment beside Neyvia's source tree.
    Workspace,
    /// Neyvia's own managed virtual environment.
    Managed,
    /// Found on the host via the launcher or `PATH`.
    Host,
}

/// A Python interpreter that has been executed and confirmed to be supported.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PythonInterpreter {
    /// Program to spawn.
    pub program: String,
    /// Leading arguments required before any script arguments (e.g. `-3` for `py`).
    pub prefix_args: Vec<String>,
    /// `sys.executable` as reported by the interpreter itself.
    pub executable: String,
    pub version: (u32, u32, u32),
    /// What its packages must be built for: `win-amd64`, `win-arm64` or `win32` on Windows,
    /// the processor (`arm64`, `x86_64`) elsewhere, with `-free-threaded` after it for such a Python.
    pub platform: String,
    pub source: PythonSource,
}

impl PythonInterpreter {
    pub fn version_text(&self) -> String {
        format!("{}.{}.{}", self.version.0, self.version.1, self.version.2)
    }

    /// Build a command that invokes this interpreter. Always use this rather than
    /// `TokioCommand::new("python")` so a missing interpreter surfaces as a
    /// resolution error instead of an opaque spawn failure.
    pub fn command(&self) -> TokioCommand {
        let mut command = clean_python_command(&self.program);
        // The packaged backend is an immutable application resource. Prevent
        // normal imports from recreating __pycache__ beside those resources and
        // making a verified thin bundle dirty after its first real invocation.
        command.env("PYTHONDONTWRITEBYTECODE", "1");
        for arg in &self.prefix_args {
            command.arg(arg);
        }
        command.args(UTF8);
        command
    }
}

/// Every Python started from here speaks UTF-8, as this program reads and writes it. On Windows it would use the code page
/// of the installation, which has no letters for many names: `print(sys.executable)` below C:\Users\李伟 or C:\Users\Łukasz
/// ended the program, so a Python that was there and worked counted as missing. An option and no variable of the
/// environment, because everything the service starts, the person's own programs too, would inherit that.
const UTF8: [&str; 2] = ["-X", "utf8"];

/// Start a Python without the `PYTHONHOME` and `PYTHONPATH` another program may have set for the
/// whole account: the first stops every interpreter, the second mixes foreign packages into ours.
fn clean_python_command(program: &str) -> TokioCommand {
    let mut command = TokioCommand::new(program);
    command.env_remove("PYTHONHOME").env_remove("PYTHONPATH");
    command
}

fn python_cache() -> &'static Mutex<Option<PythonInterpreter>> {
    static CACHE: OnceLock<Mutex<Option<PythonInterpreter>>> = OnceLock::new();
    CACHE.get_or_init(|| Mutex::new(None))
}

fn backend_runtime_lock() -> &'static AsyncMutex<()> {
    static LOCK: OnceLock<AsyncMutex<()>> = OnceLock::new();
    LOCK.get_or_init(|| AsyncMutex::new(()))
}

/// Drop the cached interpreter so the next resolution re-runs the chain. Called
/// after bootstrap creates the managed environment.
pub fn invalidate_python_cache() {
    SIGNED_BASE_VERIFIED.store(false, Ordering::Release);
    if let Ok(mut cache) = python_cache().lock() {
        *cache = None;
    }
}

/// Have the next [`resolve_backend_python`] write every package again, for files that are there but damaged.
/// False when there is no managed environment to fill, as in an app that brings its own Python.
pub fn install_packages_again() -> bool {
    invalidate_python_cache();
    managed_venv_root().is_some_and(|root| root.is_dir() && std::fs::write(root.join(UNFINISHED_MARKER), b"").is_ok())
}

pub fn home_dir_path() -> Option<PathBuf> {
    std::env::var_os("USERPROFILE")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(PathBuf::from))
}

/// Per-user directory holding Neyvia's managed runtime, logs, and state. This is
/// deliberately outside the install directory so it survives upgrades and does not
/// require elevation.
pub fn managed_root() -> Option<PathBuf> {
    if let Some(root) = std::env::var_os("NEYVIA_RUNTIME_ROOT") {
        return Some(PathBuf::from(root));
    }
    #[cfg(windows)]
    {
        if let Some(local) = std::env::var_os("LOCALAPPDATA") {
            return Some(PathBuf::from(local).join("Neyvia"));
        }
    }
    home_dir_path().map(|home| home.join(".neyvia"))
}

/// Root of Neyvia's managed virtual environment.
pub fn managed_venv_root() -> Option<PathBuf> {
    managed_root().map(|root| root.join("runtime").join("venv"))
}

/// Path the interpreter takes inside a virtual environment on this platform.
fn venv_python_path(venv_root: &Path) -> PathBuf {
    if cfg!(windows) {
        venv_root.join("Scripts").join("python.exe")
    } else {
        venv_root.join("bin").join("python")
    }
}

/// Where Neyvia keeps its own Python, for a Windows PC that has none it can use. Nobody installs anything: it is
/// downloaded once, from the address pinned in `config/addon_python.json`, and kept only when its size and SHA-256 are
/// the pinned ones. Nothing in Windows changes: no registry entry and no PATH.
fn own_python_root() -> Option<PathBuf> {
    managed_root().map(|root| root.join("runtime").join("python"))
}

/// The interpreter in it. The archive holds one folder, `python`.
fn own_python_path() -> Option<PathBuf> {
    own_python_root().map(|root| root.join("python").join("python.exe"))
}

/// Address, size and SHA-256 of the Python to fetch, as shipped with this version of Neyvia.
fn own_python_pin(backend_root: &Path) -> Option<(String, u64, String)> {
    let bytes = std::fs::read(backend_root.join("config").join("addon_python.json")).ok()?;
    let pin: Value = serde_json::from_slice(&bytes).ok()?;
    let url = pin["url"].as_str()?.to_string();
    let size = pin["size"].as_u64()?;
    let digest = pin["sha256"].as_str()?.to_ascii_lowercase();
    let trusted = url.starts_with("https://github.com/astral-sh/python-build-standalone/releases/download/");
    (trusted && size > 0 && digest.len() == 64).then_some((url, size, digest))
}

/// Download the pinned Python, check it and unpack it into `root`. A half-finished download is never used.
async fn fetch_own_python(url: &str, size: u64, digest: &str, root: &Path) -> Result<(), String> {
    use sha2::{Digest, Sha256};
    use std::io::Write;

    let staging = root.with_extension("partial");
    let _ = std::fs::remove_dir_all(&staging);
    std::fs::create_dir_all(&staging).map_err(|error| error.to_string())?;
    let archive = staging.join("python.tar.gz");
    let client = reqwest::Client::builder()
        .connect_timeout(Duration::from_secs(30))
        .build()
        .map_err(|error| error.to_string())?;
    let mut response = client
        .get(url)
        .send()
        .await
        .and_then(|response| response.error_for_status())
        .map_err(|error| error.to_string())?;
    let mut file = std::fs::File::create(&archive).map_err(|error| error.to_string())?;
    let mut hasher = Sha256::new();
    let mut received = 0u64;
    loop {
        let part = tokio::time::timeout(Duration::from_secs(60), response.chunk())
            .await
            .map_err(|_| "the download stopped".to_string())?
            .map_err(|error| error.to_string())?;
        let Some(part) = part else { break };
        received += part.len() as u64;
        if received > size {
            return Err("the download is larger than it should be".to_string());
        }
        hasher.update(&part);
        file.write_all(&part).map_err(|error| error.to_string())?;
    }
    drop(file);
    if received != size || format!("{:x}", hasher.finalize()) != digest {
        return Err("the downloaded file is not the expected one".to_string());
    }

    // Windows 10 and later bring their own tar.
    let windows = std::env::var_os("SystemRoot").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("C:\\Windows"));
    let mut unpack = TokioCommand::new(windows.join("System32").join("tar.exe"));
    unpack.arg("-xzf").arg(&archive).arg("-C").arg(&staging).stdin(Stdio::null());
    #[cfg(windows)]
    {
        unpack.creation_flags(0x0800_0000);
    }
    let done = unpack.status().await.map_err(|error| format!("it could not be unpacked: {error}"))?;
    if !done.success() {
        return Err("it could not be unpacked".to_string());
    }
    let _ = std::fs::remove_file(&archive);
    let _ = std::fs::remove_dir_all(root);
    std::fs::rename(&staging, root).map_err(|error| error.to_string())
}

/// What happens when no Python on this computer will do: on Windows, Neyvia brings its own and looks again.
/// Anywhere else, `missing` is the answer (the Mac app carries its Python inside it).
async fn with_own_python(missing: String, to_build: bool) -> Result<PythonInterpreter, String> {
    if !cfg!(all(windows, target_arch = "x86_64")) {
        return Err(missing);
    }
    let (Some(backend), Some(root), Some(python)) = (bundled_backend_root(), own_python_root(), own_python_path()) else {
        return Err(missing);
    };
    let Some((url, size, digest)) = own_python_pin(&backend) else {
        return Err(missing);
    };
    if !python.is_file() {
        fetch_own_python(&url, size, &digest, &root).await.map_err(|reason| {
            format!(
                "Neyvia could not get its own copy of Python: {reason}. Check the internet connection and open \
                 Neyvia again."
            )
        })?;
    }
    search_python(to_build).await
}

/// True when `root` looks like a usable Neyvia backend root — i.e. it contains the
/// `grant_agent` package the shell invokes.
pub fn is_backend_root(root: &Path) -> bool {
    root.join("src").join("grant_agent").join("cli.py").exists()
}

fn bundled_backend_candidates(exe_dir: &Path) -> Vec<PathBuf> {
    let direct = exe_dir.join("backend");
    let resources = exe_dir.join("resources").join("backend");
    let macos_resources = exe_dir
        .parent()
        .map(|parent| parent.join("Resources").join("backend"))
        .unwrap_or_else(|| resources.clone());
    vec![direct, resources, macos_resources]
}

/// Locate the backend that ships inside the installer.
///
/// The bundle lays the backend out so that the resource directory is itself a
/// valid workspace root (`resources/backend/src/grant_agent/...`), which lets every
/// existing call site treat bundled and development installs identically. Derived
/// from the executable path rather than a Tauri `AppHandle` so it is callable from
/// synchronous helpers that have no handle available.
pub fn bundled_backend_root() -> Option<PathBuf> {
    if crate::base_pack_bridge::enabled() {
        return active_base_runtime().map(|(backend,_python)|backend);
    }
    let exe = std::env::current_exe().ok()?;
    let exe_dir = exe.parent()?;

    // A resource whose target is `backend/...` is staged directly as
    // `<exe-dir>/backend` by Tauri on Windows and Linux. Older packages used a
    // `<exe-dir>/resources/backend` wrapper, while macOS puts resources in
    // `Contents/Resources`. Keep all three layouts readable so upgrades do not
    // strand an otherwise complete installation.
    let candidates = bundled_backend_candidates(exe_dir);

    candidates
        .into_iter()
        .find(|candidate| is_backend_root(candidate))
}

/// How this program was started, for the question whose files run.
struct Start {
    exe: PathBuf,
    cwd: PathBuf,
    /// `npm run dev`, or a build without the interface inside.
    dev: bool,
    /// Neyvia's own files came with this program, even when some of them are missing now.
    packaged: bool,
    /// The person's folder of an installed Neyvia. A chat without a project works there.
    data: Option<PathBuf>,
    /// Folders somebody named: `desktop_controller_root.json`, and `NEYVIA_WORKSPACE_ROOT`.
    named: Vec<PathBuf>,
}

impl Start {
    fn runs_in_place(&self, folder: &Path) -> bool {
        use crate::pc_service::same_folder;
        let plain = |path: &Path| path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
        if !is_backend_root(folder) || self.data.as_ref().is_some_and(|data| same_folder(data, folder)) {
            return false;
        }
        !self.packaged
            || self.named.iter().any(|named| same_folder(named, folder))
            || plain(&self.exe).starts_with(plain(folder).join("src-tauri"))
            || self.dev && plain(&self.cwd).starts_with(plain(folder))
    }
}

/// Whether Neyvia's code is taken from `folder`: a source checkout that a developer started this program from, or named.
/// Every other folder can have been written by an agent or downloaded, and then only looks like one, so an installed
/// Neyvia runs the files that came with it.
pub fn runs_in_place(folder: &Path) -> bool {
    if crate::base_pack_bridge::enabled() || crate::private_mac::enabled() {
        return false;
    }
    let bundled = bundled_backend_root();
    if bundled.as_ref().is_some_and(|bundled| crate::pc_service::same_folder(bundled, folder)) {
        return false;
    }
    let exe = std::env::current_exe().unwrap_or_default();
    let dev = tauri::is_dev();
    Start {
        // A development build can have an empty folder there (`build.rs`).
        packaged: bundled.is_some()
            || !dev && exe.parent().is_some_and(|folder| bundled_backend_candidates(folder).iter().any(|own| own.is_dir())),
        exe,
        cwd: std::env::current_dir().unwrap_or_default(),
        dev,
        data: crate::pc_service::data_home(),
        named: crate::pinned_workspace_root().ok().flatten().into_iter()
            .chain(std::env::var_os("NEYVIA_WORKSPACE_ROOT").map(PathBuf::from)).collect(),
    }.runs_in_place(folder)
}

/// Activation is written only after signature, hashes and the real import probe pass.
pub fn active_base_runtime() -> Option<(PathBuf, PathBuf)> {
    let pack = managed_root()?.join("base-pack");
    let active: Value = serde_json::from_slice(&std::fs::read(pack.join("active.json")).ok()?).ok()?;
    let digest = active["manifestSha256"].as_str()?;
    if digest.len()!=64 || !digest.bytes().all(|c|c.is_ascii_hexdigit()) { return None; }
    let target = pack.join("versions").join(digest);
    if active["target"].as_str()? != target.to_string_lossy() { return None; }
    let python = active["python"].as_str()?;
    let backend = active["backend"].as_str()?;
    let safe = |s:&str| !s.contains(['\\',':']) && !s.starts_with('/') && s.split('/').all(|p| !p.is_empty() && p!=".." && p!=".");
    if !safe(python) || (backend!="." && !safe(backend)) { return None; }
    let source = if backend=="." {target.clone()} else {target.join(backend)};
    let interpreter = target.join(python);
    (is_backend_root(&source) && interpreter.is_file()).then_some((source,interpreter))
}

/// Requirements file shipped alongside the bundled backend, used by [`bootstrap`].
fn bundled_requirements_path() -> Option<PathBuf> {
    let root = bundled_backend_root()?;
    let path = root.join("backend-requirements.txt");
    path.exists().then_some(path)
}

/// Marker written inside the managed environment after a good install. It holds the SHA-256 of the
/// `backend-requirements.txt` that produced the environment, so an app update that changes the
/// pinned packages is noticed (`grant_agent/managed_environment.py` and `venv_sync.py` write it).
const REQUIREMENTS_MARKER: &str = ".neyvia-requirements.json";

/// There while packages are being written. Found at a start, it says the last set-up was cut off or failed half-way.
const UNFINISHED_MARKER: &str = ".neyvia-setup-unfinished";

/// SHA-256 of the requirements file with Windows line endings normalised.
fn requirements_hash(path: &Path) -> Option<String> {
    use sha2::{Digest, Sha256};
    let bytes = std::fs::read(path).ok()?;
    let mut normalised = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'\r' && bytes.get(index + 1) == Some(&b'\n') {
            index += 1;
            continue;
        }
        normalised.push(bytes[index]);
        index += 1;
    }
    Some(format!("{:x}", Sha256::digest(&normalised)))
}

fn recorded_requirements_hash(venv_root: &Path) -> Option<String> {
    let text = std::fs::read_to_string(venv_root.join(REQUIREMENTS_MARKER)).ok()?;
    let value: Value = serde_json::from_str(&text).ok()?;
    value["sha256"].as_str().map(str::to_string)
}

/// Build, repair or fill the managed environment, whichever it needs, and return the steps done.
///
/// The work is done by `grant_agent/managed_environment.py` in a process of its own. It holds a lock
/// from its first look until the packages are in, and finishes when Neyvia is closed meanwhile; a
/// Neyvia opened again waits for it there instead of running a second pip in the same folder.
async fn run_environment_setup() -> Result<Vec<Value>, String> {
    // The environment's own Python can fill it, but only a Python outside it can build it again.
    if let Some(own) = managed_python().await.filter(|own| unsuited_for_packages(own).is_none()) {
        match run_environment_setup_with(&own).await {
            Err((true, _)) => {}
            answer => return answer.map_err(|(_, message)| message),
        }
    }
    let base = match search_python(true).await {
        Ok(found) => found,
        Err(missing) => with_own_python(missing, true).await?,
    };
    run_environment_setup_with(&base).await.map_err(|(_, message)| message)
}

/// One run of the set-up. The error says whether another Python could do better, and why it failed.
async fn run_environment_setup_with(python: &PythonInterpreter) -> Result<Vec<Value>, (bool, String)> {
    let failed = |message: String| (false, message);
    let venv_root = managed_venv_root()
        .ok_or_else(|| failed("Could not determine a per-user directory for Neyvia's runtime.".to_string()))?;
    let backend_root = bundled_backend_root()
        .ok_or_else(|| failed("Neyvia's backend package is missing from this installation. Reinstall Neyvia.".to_string()))?;
    let requirements_path = bundled_requirements_path().ok_or_else(|| {
        failed(
            "The pinned dependency list (backend-requirements.txt) is missing from this \
             installation. Reinstall Neyvia."
                .to_string(),
        )
    })?;
    let mut command = python.command();
    command
        .arg("-I")
        .arg("-B")
        .arg(backend_root.join("src").join("grant_agent").join("managed_environment.py"))
        .arg("--venv")
        .arg(&venv_root)
        .arg("--requirements")
        .arg(&requirements_path)
        .arg("--lowest")
        .arg(format!("{}.{}", MIN_PYTHON.0, MIN_PYTHON.1))
        .arg("--highest")
        .arg(format!("{}.{}", MAX_PYTHON.0, MAX_PYTHON.1))
        .arg("--app-version")
        .arg(env!("CARGO_PKG_VERSION"))
        .arg("--needs")
        .args(REQUIRED_DISTRIBUTIONS.iter().map(|(name, _)| *name))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        command.creation_flags(0x0800_0000);
    }
    let output = command
        .output()
        .await
        .map_err(|err| failed(format!("Neyvia's Python set-up could not start: {err}")))?;
    let answer: Value = String::from_utf8_lossy(&output.stdout)
        .lines()
        .last()
        .and_then(|line| serde_json::from_str(line).ok())
        .unwrap_or(Value::Null);
    if answer["ok"] == true {
        return Ok(answer["steps"].as_array().cloned().unwrap_or_default());
    }
    Err((
        answer["needsOtherPython"] == true,
        answer["error"].as_str().map(str::to_string).unwrap_or_else(|| {
            format!("Neyvia's Python set-up stopped: {}", String::from_utf8_lossy(&output.stderr).trim())
        }),
    ))
}

/// After an app update: when the bundled requirements differ from what the managed environment
/// was built from (or nothing was recorded by an older Neyvia), install them again. `Ok(None)`
/// means nothing was needed. The recorded hash changes only after a successful install, so a
/// failure retries on the next start and leaves the working environment as it was.
pub async fn sync_managed_requirements() -> Result<Option<Value>, String> {
    let Some(venv_root) = managed_venv_root() else { return Ok(None) };
    let venv_python = venv_python_path(&venv_root);
    let Some(requirements_path) = bundled_requirements_path() else { return Ok(None) };
    if !venv_python.exists() {
        return Ok(None);
    }
    let Some(wanted) = requirements_hash(&requirements_path) else { return Ok(None) };
    let recorded = recorded_requirements_hash(&venv_root);
    if recorded.as_deref() == Some(wanted.as_str()) && !venv_root.join(UNFINISHED_MARKER).exists() {
        return Ok(None);
    }
    run_environment_setup().await?;
    invalidate_python_cache();
    Ok(Some(json!({
        "step": "sync_dependencies",
        "state": "completed",
        "previousHash": recorded,
        "requirementsHash": wanted,
    })))
}

/// Run an interpreter candidate and return it only if it actually executes and
/// reports a supported version. A candidate that cannot be spawned is not an
/// error — it simply is not the interpreter we are looking for.
async fn probe_interpreter(
    program: &str,
    prefix_args: &[&str],
    source: PythonSource,
) -> Option<PythonInterpreter> {
    let mut command = clean_python_command(program);
    // On Windows `py -3.14` may otherwise download that Python when the computer has none.
    command.env("PYTHON_MANAGER_AUTOMATIC_INSTALL", "false");
    for arg in prefix_args {
        command.arg(arg);
    }
    command
        .args(UTF8)
        .arg("-P") // nothing is imported from the folder Neyvia was started in
        .arg("-c")
        .arg(
            "import os, sys, sysconfig; print('%d %d %d' % sys.version_info[:3]); print(sys.executable); \
             print((sysconfig.get_platform() if os.name == 'nt' else os.uname().machine) \
             + ('-free-threaded' if sysconfig.get_config_var('Py_GIL_DISABLED') else ''))",
        )
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    #[cfg(windows)]
    {
        command.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }

    let output = command.output().await.ok()?;
    if !output.status.success() {
        return None;
    }

    let stdout = String::from_utf8_lossy(&output.stdout);
    let mut lines = stdout.lines();
    let version_line = lines.next()?.trim();
    let executable = lines.next().unwrap_or_default().trim().to_string();
    let platform = lines.next().unwrap_or_default().trim().to_string();

    let parts: Vec<u32> = version_line
        .split_whitespace()
        .filter_map(|part| part.parse().ok())
        .collect();
    if parts.len() < 3 {
        return None;
    }
    let version = (parts[0], parts[1], parts[2]);
    if (version.0, version.1) < MIN_PYTHON {
        return None;
    }

    Some(PythonInterpreter {
        program: program.to_string(),
        prefix_args: prefix_args.iter().map(|arg| arg.to_string()).collect(),
        executable,
        version,
        platform,
        source,
    })
}

/// "3.12, 3.13 or 3.14": the versions between [`MIN_PYTHON`] and [`MAX_PYTHON`], for people.
fn supported_versions_text() -> String {
    let older: Vec<String> = (MIN_PYTHON.1..MAX_PYTHON.1)
        .map(|minor| format!("{}.{minor}", MIN_PYTHON.0))
        .collect();
    format!("{} or {}.{}", older.join(", "), MAX_PYTHON.0, MAX_PYTHON.1)
}

/// Why the pinned packages cannot be installed for this Python, or `None` when they can.
fn unsuited_for_packages(python: &PythonInterpreter) -> Option<String> {
    let version = python.version_text();
    if (python.version.0, python.version.1) > MAX_PYTHON {
        return Some(format!("Python {version} is newer than Neyvia's packages support."));
    }
    // The pins hold no builds of some packages for free-threaded Python, for 32-bit or ARM Python on Windows, nor for
    // Intel Macs.
    if python.platform.ends_with("-free-threaded") {
        return Some(format!("Python {version} is the free-threaded version; Neyvia needs the ordinary one."));
    }
    if cfg!(windows) && python.platform != "win-amd64" {
        let found = match python.platform.as_str() {
            "win32" => "the 32-bit version",
            "win-arm64" => "the ARM version",
            _ => "a build that did not come from python.org",
        };
        return Some(format!("Python {version} is {found}; Neyvia needs the 64-bit (x86-64) version from python.org."));
    }
    if cfg!(target_os = "macos") && python.platform != "arm64" {
        return Some(format!(
            "Python {version} is made for Intel processors; Neyvia's packages need a Mac with Apple silicon \
             and a Python made for it."
        ));
    }
    // Python from the Microsoft Store writes everything below %LOCALAPPDATA% to a private copy, where
    // nothing else finds the environment it creates.
    if cfg!(windows) && python.executable.to_lowercase().contains("\\windowsapps\\pythonsoftwarefoundation.") {
        return Some(format!(
            "Python {version} comes from the Microsoft Store, which keeps its files where Neyvia cannot use them."
        ));
    }
    None
}

/// Whether this interpreter is the one inside the managed environment.
fn is_inside_managed_environment(python: &PythonInterpreter) -> bool {
    let (Some(venv_root), Some(folder)) = (managed_venv_root(), Path::new(&python.executable).parent()) else {
        return false;
    };
    let plain = |path: &Path| path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
    plain(folder).starts_with(plain(&venv_root))
}

/// Where Homebrew and the python.org installer put a Python on a Mac. A program opened from Finder gets a PATH without them.
fn mac_python_places(version: &str) -> [String; 3] {
    [
        format!("/Library/Frameworks/Python.framework/Versions/{version}/bin/python{version}"),
        format!("/opt/homebrew/bin/python{version}"),
        format!("/usr/local/bin/python{version}"),
    ]
}

/// Ordered list of the places Neyvia looks for an interpreter, used both by
/// resolution and by preflight reporting so the two can never disagree.
fn interpreter_search_plan() -> Vec<(String, Vec<String>, PythonSource, String)> {
    let mut plan = Vec::new();
    if let Some((_backend,python)) = active_base_runtime().filter(|_|crate::base_pack_bridge::enabled()) {
        plan.push((python.to_string_lossy().into(),Vec::new(),PythonSource::Managed,"Signed base-pack Python".into()));
    }

    if let Some(explicit) = std::env::var_os("NEYVIA_PYTHON") {
        let path = PathBuf::from(&explicit);
        plan.push((
            path.to_string_lossy().to_string(),
            Vec::new(),
            PythonSource::EnvOverride,
            "NEYVIA_PYTHON environment override".to_string(),
        ));
    }

    if let Some(venv_root) = managed_venv_root() {
        let python = venv_python_path(&venv_root);
        plan.push((
            python.to_string_lossy().to_string(),
            Vec::new(),
            PythonSource::Managed,
            format!("Neyvia managed environment ({})", venv_root.display()),
        ));
    }

    // Ask for every supported version by name first: `py -3`, `python3` and `python` give the newest
    // or the default one, which may be too new although a supported one is installed beside it.
    let supported = (MIN_PYTHON.1..=MAX_PYTHON.1).rev().map(|minor| format!("{}.{minor}", MIN_PYTHON.0));
    // The Windows launcher is preferred over a bare `python` because on a clean
    // Windows install `python.exe` is frequently the Microsoft Store stub, which
    // executes but is not a usable interpreter.
    if cfg!(windows) {
        // `-64` finds the 64-bit one where a 32-bit or ARM Python is the default.
        let named: Vec<String> = supported.collect();
        for version in named.iter().cloned().chain(named.iter().map(|v| format!("{v}-64"))).chain(["3".to_string()]) {
            plan.push((
                "py".to_string(),
                vec![format!("-{version}")],
                PythonSource::Host,
                format!("Windows Python launcher (py -{version})"),
            ));
        }
    } else {
        for version in supported {
            plan.push((
                format!("python{version}"),
                Vec::new(),
                PythonSource::Host,
                format!("python{version} on PATH"),
            ));
            if cfg!(target_os = "macos") {
                for place in mac_python_places(&version).into_iter().filter(|place| Path::new(place).is_file()) {
                    plan.push((place.clone(), Vec::new(), PythonSource::Host, place));
                }
            }
        }
    }
    plan.push((
        "python3".to_string(),
        Vec::new(),
        PythonSource::Host,
        "python3 on PATH".to_string(),
    ));
    plan.push((
        "python".to_string(),
        Vec::new(),
        PythonSource::Host,
        "python on PATH".to_string(),
    ));
    // Last: Neyvia's own, once it has fetched it. A Python the person already has keeps being used.
    if let Some(own) = own_python_path().filter(|own| cfg!(windows) && own.is_file()) {
        let label = format!("Neyvia's own Python ({})", own.display());
        plan.push((own.to_string_lossy().into(), Vec::new(), PythonSource::Host, label));
    }

    plan
}

/// Resolve a supported interpreter, or explain precisely why none is available.
///
/// The returned interpreter has been executed successfully, so callers can spawn it
/// without the "silently invoked a missing `python`" failure mode.
pub async fn resolve_python() -> Result<PythonInterpreter, String> {
    if let Ok(cache) = python_cache().lock() {
        if let Some(existing) = cache.as_ref() {
            return Ok(existing.clone());
        }
    }

    let interpreter = search_python(false).await?;
    remember_python(&interpreter);
    Ok(interpreter)
}

fn remember_python(interpreter: &PythonInterpreter) {
    if let Ok(mut cache) = python_cache().lock() {
        *cache = Some(interpreter.clone());
    }
}

/// Neyvia's own environment, when its Python answers.
async fn managed_python() -> Option<PythonInterpreter> {
    let python = venv_python_path(&managed_venv_root()?);
    probe_interpreter(&python.to_string_lossy(), &[], PythonSource::Managed).await
}

/// Walk the search plan. With `to_build`, find a Python that can build the managed environment and
/// whose packages exist, so never the environment's own.
async fn search_python(to_build: bool) -> Result<PythonInterpreter, String> {
    let plan = interpreter_search_plan();
    let mut unsuited: Vec<String> = Vec::new();
    for (program, prefix_args, source, _label) in &plan {
        if to_build && *source == PythonSource::Managed {
            continue;
        }
        let refs: Vec<&str> = prefix_args.iter().map(String::as_str).collect();
        let Some(interpreter) = probe_interpreter(program, &refs, *source).await else {
            continue;
        };
        // A Python named on purpose, or an environment that is already filled, may be any version that
        // runs. One merely found on the computer has to be filled first, so its packages must exist.
        if to_build || *source == PythonSource::Host {
            if to_build && is_inside_managed_environment(&interpreter) {
                continue;
            }
            if let Some(reason) = unsuited_for_packages(&interpreter) {
                if !unsuited.contains(&reason) {
                    unsuited.push(reason);
                }
                continue;
            }
        }
        return Ok(interpreter);
    }

    let searched = plan
        .iter()
        .map(|(_, _, _, label)| label.clone())
        .collect::<Vec<_>>()
        .join("; ");
    let found = unsuited.iter().map(|reason| format!("{reason} ")).collect::<String>();
    Err(format!(
        "Neyvia needs Python {versions} and could not find one on this computer. {found}Install Python \
         {newest}.{minor} from python.org (it can stay beside other versions), then open Neyvia again. \
         Searched: {searched}. A Python in another place can be named with NEYVIA_PYTHON.",
        versions = supported_versions_text(),
        newest = MAX_PYTHON.0,
        minor = MAX_PYTHON.1,
    ))
}

/// The Python this installation has now, only to read something with. It installs no packages, as `resolve_backend_python`
/// does after an update: the service of the earlier version can still be working from the same environment.
pub async fn present_backend_python(backend_root: &Path) -> Result<PythonInterpreter, String> {
    if let Some(own) = checkout_python(backend_root).filter(|_| std::env::var_os("NEYVIA_PYTHON").is_none()) {
        if let Some(found) = probe_interpreter(&own.to_string_lossy(), &[], PythonSource::Workspace).await {
            return Ok(found);
        }
    }
    resolve_python().await
}

/// Ask an interpreter which of the required distributions it can import.
async fn probe_distributions(interpreter: &PythonInterpreter, backend_root: &Path) -> Vec<String> {
    let names: Vec<&str> = REQUIRED_DISTRIBUTIONS.iter().map(|(name, _)| *name).collect();
    let script = format!(
        "import importlib.util as u\nprint(' '.join(n for n in {names:?} if u.find_spec(n) is None))",
    );

    let mut command = interpreter.command();
    command
        .arg("-P") // a folder called `agents` or `numpy` in there is not the package
        .arg("-c")
        .arg(script)
        .current_dir(backend_root)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    #[cfg(windows)]
    {
        command.creation_flags(0x0800_0000);
    }

    match command.output().await {
        Ok(output) if output.status.success() => String::from_utf8_lossy(&output.stdout)
            .split_whitespace()
            .map(str::to_string)
            .collect(),
        // If the probe itself failed we cannot claim the packages are present.
        _ => names.into_iter().map(str::to_string).collect(),
    }
}

/// The `.venv` of a source checkout. In any other folder it belongs to that project, so it is never started.
fn checkout_python(backend_root: &Path) -> Option<PathBuf> {
    let python = venv_python_path(&backend_root.join(".venv"));
    (runs_in_place(backend_root) && python.is_file()).then_some(python)
}

/// Return an interpreter that can run the bundled backend, creating Neyvia's
/// private dependency environment once when a host Python is present but the
/// backend packages are not. The lock matters because the shell can issue several
/// startup reads together; concurrent `venv`/`pip` processes would corrupt the
/// environment and turn first launch into an intermittent failure.
pub async fn resolve_backend_python(
    backend_root: &Path,
) -> Result<PythonInterpreter, String> {
    let _guard = backend_runtime_lock().lock().await;
    if crate::base_pack_bridge::enabled() {
        let (_source, python) = active_base_runtime().ok_or("Signed base pack is not activated")?;
        if !SIGNED_BASE_VERIFIED.load(Ordering::Acquire) {
            crate::base_pack::verify_active(&crate::base_pack_bridge::config()?).await?;
            confirm_base_pack_verified();
        }
        let interpreter = probe_interpreter(&python.to_string_lossy(),&[],PythonSource::Managed).await.ok_or("Signed base-pack Python cannot start")?;
        let missing = probe_distributions(&interpreter,backend_root).await;
        if !missing.is_empty() { return Err(format!("Signed base pack is incomplete: {}",missing.join(", "))); }
        return Ok(interpreter);
    }

    // A source checkout owns its dependency environment. Prefer it over PATH so
    // another product's activated virtualenv (Hermes, Conda, etc.) cannot hijack
    // desktop commands. An explicit operator override remains authoritative.
    if std::env::var_os("NEYVIA_PYTHON").is_none() {
        if let Some(workspace_candidate) = checkout_python(backend_root) {
            let program = workspace_candidate.to_string_lossy().to_string();
            if let Some(interpreter) =
                probe_interpreter(&program, &[], PythonSource::Workspace).await
            {
                let missing = probe_distributions(&interpreter, backend_root).await;
                if missing.is_empty() {
                    return Ok(interpreter);
                }
            }
        }
    }

    let mut interpreter = match resolve_python().await {
        Ok(found) => found,
        Err(missing) => with_own_python(missing, false).await?,
    };
    if interpreter.source != PythonSource::Managed {
        if probe_distributions(&interpreter, backend_root).await.is_empty() {
            return Ok(interpreter);
        }
        // NEYVIA_PYTHON names a Python without the packages: it builds the managed environment, and that
        // environment runs the backend once it is there.
        if let Some(managed) = managed_python().await {
            interpreter = managed;
        }
    }
    let mut sync_error = None;
    if interpreter.source == PythonSource::Managed {
        match sync_managed_requirements().await {
            Ok(None) => {}
            // It may have been built again from another Python.
            Ok(Some(_)) => interpreter = managed_python().await.unwrap_or(interpreter),
            // A failed sync keeps the working environment; it is retried on the next start.
            Err(error) => {
                eprintln!("Neyvia could not update its managed environment: {error}");
                sync_error = Some(error);
            }
        }
    }
    let missing = probe_distributions(&interpreter, backend_root).await;
    if missing.is_empty() {
        remember_python(&interpreter);
        return Ok(interpreter);
    }

    // The sync has just tried the same set-up; its reason stands and a second try would only take time.
    let prepared = match sync_error {
        Some(error) => Err(error),
        None => bootstrap().await,
    };
    prepared.map_err(|error| {
        format!(
            "Neyvia could not prepare its private Python environment (missing: {}): {error}",
            missing.join(", ")
        )
    })?;

    let managed = managed_python()
        .await
        .ok_or("Neyvia prepared its Python environment, but the Python in it does not start.")?;
    let still_missing = probe_distributions(&managed, backend_root).await;
    if still_missing.is_empty() {
        remember_python(&managed);
        Ok(managed)
    } else {
        Err(format!(
            "Neyvia prepared its backend environment, but these packages are still \
             unavailable: {}.",
            still_missing.join(", ")
        ))
    }
}

fn requirement(
    id: &str,
    label: &str,
    why: &str,
    state: &str,
    detail: String,
    searched: Vec<String>,
    planned_action: Option<&str>,
    recovery: Option<&str>,
) -> Value {
    json!({
        "id": id,
        "label": label,
        "why": why,
        "state": state,
        "detail": detail,
        "searchedLocations": searched,
        "plannedAction": planned_action,
        "recovery": recovery,
    })
}

/// Report what Neyvia needs to run, what is already present, and what remains.
///
/// This performs no installation and mutates nothing. Every row carries the state
/// Neyvia can actually justify — a requirement whose probe failed is reported as
/// unverified rather than assumed satisfied.
pub async fn preflight(workspace_override: Option<PathBuf>) -> Value {
    let mut requirements = Vec::new();

    // --- Backend source -----------------------------------------------------
    let bundled = bundled_backend_root();
    let backend_root = workspace_override
        .filter(|path| is_backend_root(path))
        .or_else(|| bundled.clone())
        .or_else(|| {
            std::env::var_os("NEYVIA_WORKSPACE_ROOT")
                .map(PathBuf::from)
                .filter(|path| is_backend_root(path))
        });

    let backend_searched = vec![
        "bundled installer resources (resources/backend)".to_string(),
        "NEYVIA_WORKSPACE_ROOT environment override".to_string(),
        "development source tree".to_string(),
    ];

    match &backend_root {
        Some(root) => requirements.push(requirement(
            "backend_source",
            "Neyvia backend",
            "Every Neyvia command runs through the grant_agent backend package.",
            "ready",
            format!(
                "Found at {}{}",
                root.display(),
                if bundled.as_deref() == Some(root.as_path()) {
                    " (bundled with this installation)"
                } else {
                    " (development source tree)"
                }
            ),
            backend_searched.clone(),
            None,
            None,
        )),
        None => requirements.push(requirement(
            "backend_source",
            "Neyvia backend",
            "Every Neyvia command runs through the grant_agent backend package.",
            "missing",
            "No grant_agent backend package was found.".to_string(),
            backend_searched.clone(),
            None,
            Some(
                "This installation is incomplete. Reinstall Neyvia, or set \
                 NEYVIA_WORKSPACE_ROOT to a checkout of the Neyvia repository.",
            ),
        )),
    }

    // --- Interpreter --------------------------------------------------------
    let plan = interpreter_search_plan();
    let searched: Vec<String> = plan
        .iter()
        .map(|(_, _, _, label)| label.clone())
        .collect();
    let interpreter = resolve_python().await;

    match &interpreter {
        Ok(found) => requirements.push(requirement(
            "python",
            format!("Python {}", supported_versions_text()).as_str(),
            "The Neyvia backend is a Python application; the desktop shell drives it.",
            "ready",
            format!(
                "Python {} at {} (via {})",
                found.version_text(),
                if found.executable.is_empty() {
                    found.program.clone()
                } else {
                    found.executable.clone()
                },
                found.program
            ),
            searched.clone(),
            None,
            None,
        )),
        Err(message) => requirements.push(requirement(
            "python",
            format!("Python {}", supported_versions_text()).as_str(),
            "The Neyvia backend is a Python application; the desktop shell drives it.",
            "missing",
            message.clone(),
            searched.clone(),
            None,
            Some(
                format!(
                    "Install Python {}.{} from python.org, then re-run this check. Neyvia does \
                     not install Python for you because it is a system-wide component.",
                    MAX_PYTHON.0, MAX_PYTHON.1
                )
                .as_str(),
            ),
        )),
    }

    // --- Managed environment and dependencies -------------------------------
    let venv_root = managed_venv_root();
    let venv_exists = venv_root
        .as_ref()
        .map(|root| venv_python_path(root).exists())
        .unwrap_or(false);
    let venv_display = venv_root
        .as_ref()
        .map(|root| root.display().to_string())
        .unwrap_or_else(|| "unavailable (no user profile directory)".to_string());

    requirements.push(requirement(
        "managed_environment",
        "Neyvia managed environment",
        "Neyvia installs its Python dependencies into a private environment so it \
         never modifies your system Python.",
        if venv_exists { "ready" } else { "setup_required" },
        if venv_exists {
            format!("Present at {venv_display}")
        } else {
            format!("Not created yet. Will be created at {venv_display}")
        },
        vec![venv_display.clone()],
        (!venv_exists).then_some("Create a virtual environment and install Neyvia's pinned dependencies into it."),
        None,
    ));

    match (&interpreter, &backend_root) {
        (Ok(found), Some(root)) => {
            let missing = probe_distributions(found, root).await;
            let detail = if missing.is_empty() {
                "All required packages are importable.".to_string()
            } else {
                format!("Missing or unimportable: {}", missing.join(", "))
            };
            requirements.push(requirement(
                "backend_dependencies",
                "Backend packages",
                REQUIRED_DISTRIBUTIONS
                    .iter()
                    .map(|(name, why)| format!("{name}: {why}"))
                    .collect::<Vec<_>>()
                    .join("; ")
                    .as_str(),
                if missing.is_empty() { "ready" } else { "setup_required" },
                detail,
                vec![format!("interpreter {}", found.program)],
                (!missing.is_empty())
                    .then_some("Install the pinned dependency set into Neyvia's managed environment."),
                None,
            ));
        }
        _ => requirements.push(requirement(
            "backend_dependencies",
            "Backend packages",
            "Neyvia's backend imports these packages at runtime.",
            "unverified",
            "Could not check packages because the interpreter or backend source is \
             unavailable. Resolve those first."
                .to_string(),
            Vec::new(),
            None,
            None,
        )),
    }

    let blocking: Vec<&Value> = requirements
        .iter()
        .filter(|row| row["state"] == "missing")
        .collect();
    let setup_required: Vec<&Value> = requirements
        .iter()
        .filter(|row| row["state"] == "setup_required")
        .collect();

    json!({
        "schema": "neyvia.runtime.preflight/1",
        "requirements": requirements,
        "summary": {
            "ready": blocking.is_empty() && setup_required.is_empty(),
            "blockedCount": blocking.len(),
            "setupRequiredCount": setup_required.len(),
            // Bootstrap can only create the managed environment; it cannot install
            // Python itself, so it is only offered when the interpreter resolved.
            "canBootstrap": blocking.is_empty() && !setup_required.is_empty(),
        },
        "managedRoot": managed_root().map(|path| path.display().to_string()),
        "bundledBackendRoot": bundled.map(|path| path.display().to_string()),
    })
}

/// Create or repair Neyvia's managed environment and install its pinned dependencies.
///
/// This is the only installation Neyvia performs on its own behalf, it targets a
/// private per-user directory, and it reports the real command output on failure
/// rather than reporting success for a step that did not run.
pub async fn bootstrap() -> Result<Value, String> {
    let steps = run_environment_setup().await?;
    invalidate_python_cache();
    Ok(json!({
        "schema": "neyvia.runtime.bootstrap/1",
        "ok": true,
        "steps": steps,
        "environmentRoot": managed_venv_root().map(|root| root.display().to_string()),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn checkout() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).parent().expect("the folder above src-tauri").to_path_buf()
    }

    #[test]
    fn the_shipped_address_of_neyvias_own_python_is_usable() {
        let (url, size, digest) = own_python_pin(&checkout()).expect("config/addon_python.json");
        assert!(url.ends_with("x86_64-pc-windows-msvc-install_only.tar.gz"), "{url}");
        assert!(size > 10_000_000 && digest.len() == 64);
    }

    #[cfg(windows)]
    #[tokio::test]
    #[ignore = "downloads about 45 MB; the Windows check runs it by name"]
    async fn neyvia_can_fetch_its_own_python() {
        let (url, size, digest) = own_python_pin(&checkout()).expect("config/addon_python.json");
        let root = std::env::temp_dir().join(format!("neyvia-own-python-{}", std::process::id()));
        fetch_own_python(&url, size, &digest, &root).await.expect("downloaded and unpacked");
        let python = root.join("python").join("python.exe");
        let found = probe_interpreter(&python.to_string_lossy(), &[], PythonSource::Host).await.expect("it starts");
        assert_eq!(unsuited_for_packages(&found), None);
        let venv = root.join("venv");
        let made = TokioCommand::new(&python).arg("-m").arg("venv").arg(&venv).status().await.expect("venv runs");
        assert!(made.success() && venv.join("Scripts").join("python.exe").is_file());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn venv_python_path_is_platform_correct() {
        let root = PathBuf::from("/tmp/venv");
        let python = venv_python_path(&root);
        if cfg!(windows) {
            assert!(python.ends_with("Scripts/python.exe") || python.ends_with(r"Scripts\python.exe"));
        } else {
            assert!(python.ends_with("bin/python"));
        }
    }

    #[test]
    fn backend_root_requires_the_grant_agent_package() {
        // A directory that merely exists must not be mistaken for a backend root;
        // this is the check that previously let cwd masquerade as a workspace.
        let temp = std::env::temp_dir();
        assert!(!is_backend_root(&temp));
    }

    #[test]
    fn bundled_backend_search_includes_tauri_direct_resource_layout() {
        let exe_dir = PathBuf::from("/opt/neyvia");
        let candidates = bundled_backend_candidates(&exe_dir);
        assert_eq!(candidates.first(), Some(&exe_dir.join("backend")));
        assert!(candidates.contains(&exe_dir.join("resources").join("backend")));
    }

    #[test]
    fn search_plan_prefers_managed_environment_over_path() {
        let plan = interpreter_search_plan();
        let managed = plan
            .iter()
            .position(|(_, _, source, _)| *source == PythonSource::Managed);
        let host = plan
            .iter()
            .position(|(_, _, source, _)| *source == PythonSource::Host);
        if let (Some(managed), Some(host)) = (managed, host) {
            assert!(managed < host, "managed environment must win over PATH");
        }
    }

    #[test]
    fn a_mac_app_opened_from_finder_finds_the_usual_pythons() {
        for (place, folder) in mac_python_places("3.13").iter().zip(["/Library/Frameworks/", "/opt/homebrew/bin/", "/usr/local/bin/"]) {
            assert!(place.starts_with(folder) && place.ends_with("/python3.13"), "{place}");
        }
        for minor in MIN_PYTHON.1..=MAX_PYTHON.1 {
            for place in mac_python_places(&format!("3.{minor}")) {
                let listed = interpreter_search_plan().iter().any(|(program, _, source, _)| *program == place && *source == PythonSource::Host);
                assert_eq!(listed, cfg!(target_os = "macos") && Path::new(&place).is_file(), "{place}");
            }
        }
    }

    #[test]
    fn backend_commands_never_write_bytecode_into_packaged_resources() {
        let interpreter = PythonInterpreter {
            program: "python".to_string(),
            prefix_args: vec!["-3".to_string()],
            executable: "python".to_string(),
            version: (MIN_PYTHON.0, MIN_PYTHON.1, 0),
            platform: String::new(),
            source: PythonSource::Host,
        };
        let command = interpreter.command();
        let no_bytecode = command
            .as_std()
            .get_envs()
            .find(|(key, _)| *key == std::ffi::OsStr::new("PYTHONDONTWRITEBYTECODE"))
            .and_then(|(_, value)| value);

        assert_eq!(no_bytecode, Some(std::ffi::OsStr::new("1")));
    }

    fn python(version: (u32, u32, u32), platform: &str) -> PythonInterpreter {
        PythonInterpreter {
            program: "python".to_string(),
            prefix_args: Vec::new(),
            executable: r"C:\Program Files\Python\python.exe".to_string(),
            version,
            platform: platform.to_string(),
            source: PythonSource::Host,
        }
    }

    const FITTING: &str = if cfg!(windows) { "win-amd64" } else { "arm64" };

    #[test]
    fn only_a_python_with_builds_of_the_pinned_packages_is_chosen() {
        for minor in MIN_PYTHON.1..=MAX_PYTHON.1 {
            assert_eq!(unsuited_for_packages(&python((3, minor, 9), FITTING)), None);
        }
        let newer = unsuited_for_packages(&python((MAX_PYTHON.0, MAX_PYTHON.1 + 1, 0), FITTING));
        assert!(newer.is_some_and(|reason| reason.contains("newer")));
        assert!(unsuited_for_packages(&python((3, 14, 1), &format!("{FITTING}-free-threaded"))).is_some());
        if cfg!(windows) {
            let msys2 = unsuited_for_packages(&python((3, 13, 1), "mingw_x86_64_ucrt_gnu"));
            assert!(msys2.is_some_and(|reason| !reason.contains("ARM")));
            assert!(unsuited_for_packages(&python((3, 13, 1), "win32")).is_some());
            assert!(unsuited_for_packages(&python((3, 13, 1), "win-arm64")).is_some());
            let mut store = python((3, 13, 1), FITTING);
            store.executable =
                r"C:\Users\a\AppData\Local\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.3.13_qbz5n2kfra8p0\python.exe".to_string();
            assert!(unsuited_for_packages(&store).is_some());
        }
        if cfg!(target_os = "macos") {
            assert!(unsuited_for_packages(&python((3, 13, 1), "x86_64")).is_some());
        }
    }

    #[test]
    fn every_supported_version_is_asked_for_before_the_default_python() {
        let plan = interpreter_search_plan();
        let hosts: Vec<String> = plan
            .iter()
            .filter(|(_, _, source, _)| *source == PythonSource::Host)
            .map(|(program, args, _, _)| format!("{program} {}", args.join(" ")).trim().to_string())
            .collect();
        let place = |name: String| hosts.iter().position(|host| *host == name);
        let default = place(if cfg!(windows) { "py -3" } else { "python3" }.to_string()).expect("default Python");
        for minor in MIN_PYTHON.1..=MAX_PYTHON.1 {
            let named = if cfg!(windows) { format!("py -3.{minor}") } else { format!("python3.{minor}") };
            assert!(place(named).expect("supported version") < default);
        }
        assert_eq!(supported_versions_text(), "3.12, 3.13 or 3.14");
    }

    #[test]
    fn an_installed_neyvia_runs_its_own_files_whatever_a_folder_holds() {
        let base = std::env::temp_dir().join(format!("neyvia-in-place-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let folder = |name: &str| {
            std::fs::create_dir_all(base.join(name).join("src/grant_agent")).unwrap();
            std::fs::write(base.join(name).join("src/grant_agent/cli.py"), "").unwrap();
            base.join(name)
        };
        // Every folder here looks like a checkout. An agent writes into the first two; `home` holds the installed program.
        let (data, project, checkout, home) = (folder("data"), folder("project"), folder("checkout"), folder("home"));
        let program = |path: PathBuf| {
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(&path, "").unwrap();
            path
        };
        let own = program(home.join("Apps/Neyvia/neyvia-desktop"));
        let installed = |cwd: &Path| Start {
            exe: own.clone(), cwd: cwd.into(), dev: false, packaged: true, data: Some(data.clone()), named: Vec::new(),
        };
        for cwd in [&base, &data, &project, &home] {
            for asked in [&data, &project, &checkout, &home] {
                assert!(!installed(cwd).runs_in_place(asked), "{} from {}", asked.display(), cwd.display());
            }
        }
        // Setting the data folder as the shared one, or a development build started in it, does not make it a checkout.
        assert!(!Start { named: vec![data.clone()], ..installed(&base) }.runs_in_place(&data));
        assert!(!Start { dev: true, packaged: false, ..installed(&data) }.runs_in_place(&data));

        // A developer's ways: a checkout named on purpose, a program built in it, `npm run dev`, a program without own files.
        let ways = [
            Start { named: vec![checkout.clone()], ..installed(&base) },
            Start { exe: program(checkout.join("src-tauri/target/release/neyvia-desktop")), ..installed(&base) },
            Start { dev: true, ..installed(&checkout.join("src")) },
        ];
        for start in &ways {
            assert!(start.runs_in_place(&checkout) && !start.runs_in_place(&project) && !start.runs_in_place(&base));
        }
        assert!(Start { packaged: false, ..installed(&checkout) }.runs_in_place(&checkout));
        std::fs::remove_dir_all(&base).unwrap();
    }

    #[test]
    fn only_a_source_checkouts_own_environment_is_started() {
        let folder = std::env::temp_dir().join(format!("neyvia-checkout-python-{}", std::process::id()));
        for name in ["checkout", "project"] {
            let python = venv_python_path(&folder.join(name).join(".venv"));
            std::fs::create_dir_all(python.parent().unwrap()).unwrap();
            std::fs::write(python, "").unwrap();
        }
        let package = folder.join("checkout").join("src").join("grant_agent");
        std::fs::create_dir_all(&package).unwrap();
        std::fs::write(package.join("cli.py"), "").unwrap();
        let from_checkout = checkout_python(&folder.join("checkout"));
        let from_project = checkout_python(&folder.join("project"));
        std::fs::remove_dir_all(&folder).unwrap();
        // The private Mac app and the slim installer always bring their own
        // runtime, even when a folder looks exactly like a development tree.
        if crate::private_mac::enabled() || crate::base_pack_bridge::enabled() {
            assert_eq!(from_checkout, None);
        } else {
            assert_eq!(from_checkout, Some(venv_python_path(&folder.join("checkout").join(".venv"))));
        }
        assert_eq!(from_project, None);
    }

    #[test]
    fn another_programs_python_settings_do_not_reach_neyvias_python() {
        let command = python((3, 13, 1), FITTING).command();
        for name in ["PYTHONHOME", "PYTHONPATH"] {
            let set = command.as_std().get_envs().find(|(key, _)| *key == std::ffi::OsStr::new(name));
            assert_eq!(set, Some((std::ffi::OsStr::new(name), None)), "{name} must be removed");
        }
    }

    #[test]
    fn every_command_of_ours_speaks_utf8_after_the_words_for_the_launcher() {
        let mut launcher = python((3, 13, 1), FITTING);
        launcher.prefix_args = vec!["-3.13".to_string()]; // `py` takes the version first
        let command = launcher.command();
        let args: Vec<_> = command.as_std().get_args().collect();
        assert_eq!(args, ["-3.13", "-X", "utf8"]);
        let leaked = command.as_std().get_envs().any(|(key, _)| key == "PYTHONUTF8" || key == "PYTHONIOENCODING");
        assert!(!leaked, "the person's own programs would inherit it");
    }

    /// A western locale stands in for the code page of a western Windows. (`exec -a` says what sys.executable will be.)
    #[cfg(target_os = "macos")]
    #[tokio::test]
    async fn a_python_in_a_folder_with_any_letters_is_found() {
        let found = ["python3.13", "python3.14", "python3.12", "python3"].into_iter().find_map(|name| {
            let done = std::process::Command::new(name).args(["-P", "-c", "import sys; print(sys.executable)"]).output().ok()?;
            done.status.success().then(|| String::from_utf8_lossy(&done.stdout).trim().to_string())
        });
        let Some(real) = found else { return }; // no supported Python on this computer
        let folder = std::env::temp_dir().join(format!("neyvia-李伟-Łukasz-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let program = folder.join("python");
        let script = format!("#!/bin/sh\nLC_ALL=en_US.ISO8859-1 exec -a '{}' '{real}' \"$@\"\n", program.display());
        std::fs::write(&program, script).unwrap();
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&program, std::fs::Permissions::from_mode(0o755)).unwrap();
        let answer = probe_interpreter(&program.to_string_lossy(), &[], PythonSource::Managed).await;
        std::fs::remove_dir_all(&folder).unwrap();
        assert!(answer.is_some_and(|python| python.executable.contains("李伟-Łukasz")));
    }

    #[tokio::test]
    async fn probing_a_nonexistent_interpreter_yields_none() {
        let result = probe_interpreter(
            "neyvia-definitely-not-a-real-interpreter",
            &[],
            PythonSource::Host,
        )
        .await;
        assert!(result.is_none());
    }
}

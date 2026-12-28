//! New releases of this app. It looks for one soon after the start and every few hours. What happens then is the
//! person's choice (`appAutoUpdate`, grant_agent/neyvia_settings.py): Neyvia says that one is ready, or installs it.
//!
//! An install ends this app, and the new one replaces the service with everything an agent or a dictation is doing in
//! it. So by itself it waits until nobody uses the window and nothing runs. How the last try went is kept and told.
use std::{fs, path::PathBuf, sync::Mutex, time::Duration};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{AppHandle, Manager};
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_updater::{Error, RemoteRelease, RemoteReleaseInner, Update, UpdaterExt};
use tokio::time::{sleep, timeout};
use crate::{append_audit_entry, base_pack_bridge, now_utc_iso, private_mac, runtime_env, service_owner};

const FIRST_LOOK: Duration = Duration::from_secs(20);
const LOOK_EVERY: Duration = Duration::from_secs(6 * 60 * 60);
const QUIET_CHECK: Duration = Duration::from_secs(60);
/// After this many failed installs of one release, only the person starts another.
const TRIES: u32 = 2;

static INSTALLING: Mutex<()> = Mutex::new(());

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
enum Choice { Ask, Allow, Off }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Moment {
    working: bool,
    /// All there is are words typed in the file editor and not saved. An update waits for them, but the service keeps
    /// them, so nothing is cut off when it ends.
    only_unsaved: bool,
    /// Missing while nobody can say what the person chose.
    choice: Option<Choice>,
}

impl Moment {
    /// Whether an agent, a dictation or another job would be cut off now.
    pub fn cuts_off(&self) -> bool {
        self.working && !self.only_unsaved
    }
}

/// What is known about the newest release and the last try to install it (`app-update.json` beside the app's settings).
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default, rename_all = "camelCase")]
struct Record {
    /// available, waiting, installing, installed or failed
    state: String,
    from: String,
    to: String,
    at: String,
    error: Option<String>,
    failures: u32,
    announced: Option<String>,
    check_error: Option<String>,
}

impl Record {
    fn step(&self, state: &str, from: &str, to: &str, error: Option<&str>) -> Record {
        let before = if self.to == to { self.failures } else { 0 };
        Record {
            state: state.into(),
            from: from.into(),
            to: to.into(),
            at: now_utc_iso(),
            error: error.map(str::to_owned),
            failures: before + u32::from(state == "failed"),
            ..self.clone()
        }
    }

    /// The installer ends the app that started it, so the next start says how it went: by the version it has. The person
    /// can also have installed one by hand meanwhile.
    fn settled(&self, running: &str) -> Option<Record> {
        if matches!(self.state.as_str(), "" | "installed") {
            return None;
        }
        if running != self.from {
            return Some(self.step("installed", &self.from, running, None));
        }
        (self.state == "installing")
            .then(|| self.step("failed", &self.from, &self.to, Some("The installer ended without replacing this version.")))
    }

    fn gave_up_on(&self, version: &str) -> bool {
        self.to == version && self.failures >= TRIES
    }
}

fn record_path(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_config_dir().ok().map(|dir| dir.join("app-update.json"))
}

fn load(app: &AppHandle) -> Record {
    record_path(app).and_then(|path| fs::read(path).ok())
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .unwrap_or_default()
}

fn save(app: &AppHandle, record: &Record) {
    if let (Some(path), Ok(text)) = (record_path(app), serde_json::to_vec_pretty(record)) {
        let _ = fs::write(path, text);
    }
}

fn tell(app: &AppHandle, text: String) {
    let _ = app.notification().builder().title("Neyvia").body(text).show();
}

fn running_version(app: &AppHandle) -> String {
    app.package_info().version.to_string()
}

/// Keep the failure where support can find it. The person hears of an install that did not work, and of a release that
/// is not tried again. A download that broke off is tried again at the next look.
fn failed(app: &AppHandle, record: &Record, installer_ran: bool) {
    save(app, record);
    append_audit_entry(app, "app.update.failed", json!({ "from": record.from, "to": record.to, "error": record.error }));
    if installer_ran || record.failures == TRIES {
        tell(app, format!("Neyvia {} could not be installed. You still have version {}. You can try again in Settings, under Neyvia’s version.",
            record.to, record.from));
    }
}

/// `working` is missing when something else answers: an earlier service sends its page for every address it does not know.
fn moment_from(answer: &Value) -> Option<Moment> {
    Some(Moment {
        working: answer.get("working")?.as_bool()?,
        only_unsaved: answer.get("onlyUnsaved").and_then(Value::as_bool).unwrap_or(false),
        choice: answer.get("appAutoUpdate").and_then(Value::as_str).map(|word| match word {
            "allow" => Choice::Allow,
            "off" => Choice::Off,
            _ => Choice::Ask,
        }),
    })
}

async fn ask_service() -> Option<Moment> {
    if service_owner::pc_service_holder().await == service_owner::Holder::Other {
        return None;
    }
    ask_port(crate::pc_service_port()).await
}

/// Does the service on this app's port work on something that would be cut off? `None` when it cannot be asked.
pub async fn service_works() -> Option<bool> {
    ask_service().await.map(|moment| moment.cuts_off())
}

async fn ask_port(port: u16) -> Option<Moment> {
    let url = format!("http://127.0.0.1:{port}/api/desktop-update/moment");
    let client = reqwest::Client::builder().no_proxy().timeout(Duration::from_secs(20)).build().ok()?;
    moment_from(&client.get(url).send().await.ok()?.json::<Value>().await.ok()?)
}

/// For a service that is too old to be asked, or does not answer: read what it wrote down.
async fn ask_files() -> Option<Moment> {
    let data = crate::resolve_workspace_root(None).ok()?;
    let program = runtime_env::bundled_backend_root().unwrap_or_else(|| data.clone());
    let mut command = runtime_env::present_backend_python(&program).await.ok()?.command();
    crate::hide_child_console(&mut command);
    crate::inject_agent_cli_pythonpath(&mut command, &program);
    command.current_dir(&program).args(crate::BACKEND_MODULE).args(["grant_agent.work_running", "--root"]).arg(data).kill_on_drop(true);
    let done = timeout(Duration::from_secs(90), command.output()).await.ok()?.ok()?;
    let text = String::from_utf8_lossy(&done.stdout);
    moment_from(&serde_json::from_str(text.lines().last()?).ok()?)
}

/// What an install would cut off now. When nobody can tell, something may be running.
pub async fn moment() -> Moment {
    match ask_service().await {
        Some(moment) => moment,
        None => ask_files().await.unwrap_or(Moment { working: true, only_unsaved: false, choice: None }),
    }
}

/// The person's choice, once the service is there to say it. At the first look it may still be starting. When it does not
/// start at all, the saved settings say it: the next release may be the one that starts again.
async fn choice() -> Choice {
    for _ in 0..30 {
        if let Some(choice) = ask_service().await.and_then(|moment| moment.choice) {
            return choice;
        }
        sleep(Duration::from_secs(10)).await;
    }
    moment().await.choice.unwrap_or(Choice::Ask)
}

/// The person is looking at Neyvia right now (a focused, visible main window).
fn window_in_use(app: &AppHandle) -> bool {
    app.get_webview_window(crate::MAIN_WINDOW_LABEL)
        .map(|window| window.is_visible().unwrap_or(false) && window.is_focused().unwrap_or(false))
        .unwrap_or(false)
}

/// How many looks in a row were quiet. One can fall between two turns, so an install takes two.
fn quiet_looks(before: u32, window_in_use: bool, working: bool) -> u32 {
    if window_in_use || working { 0 } else { before + 1 }
}

/// True once nobody uses the window and nothing runs. False when the person no longer wants installs by themselves.
async fn quiet(app: &AppHandle) -> bool {
    let mut looks = 0;
    loop {
        let now = moment().await;
        if now.choice.is_some_and(|choice| choice != Choice::Allow) {
            return false;
        }
        looks = quiet_looks(looks, window_in_use(app), now.working);
        if looks >= 2 {
            return true;
        }
        sleep(QUIET_CHECK).await;
    }
}

const NO_LIST: &str = "Neyvia’s list of new versions is not on its releases page right now, so this app cannot tell whether there is one. Try again later.";

/// "owner/name" when the app asks GitHub for the newest release of a repository, as every published app does.
fn repository(address: &str) -> Option<&str> {
    address.strip_prefix("https://github.com/")?.strip_suffix("/releases/latest/download/latest.json")
}

/// The tag of the newest published version of Neyvia with an update list. The same repository can hold other releases, for
/// example of add-ons, and to GitHub the newest of all is "latest", whatever is in it.
fn newest_version(releases: &[Value]) -> Option<&str> {
    let numbers = |tag: &str| -> Option<Vec<u64>> {
        let numbers = tag.strip_prefix("neyvia-v")?.split('.').map(|part| part.parse().ok()).collect::<Option<Vec<u64>>>()?;
        (numbers.len() == 3).then_some(numbers)
    };
    releases.iter()
        .filter(|release| ["draft", "prerelease"].iter().all(|mark| release[*mark] == false))
        .filter(|release| release["assets"].as_array().is_some_and(|files| files.iter().any(|file| file["name"] == "latest.json")))
        .filter_map(|release| release["tag_name"].as_str())
        .filter_map(|tag| Some((numbers(tag)?, tag)))
        .max().map(|(_, tag)| tag)
}

/// `None` when the releases cannot be read: no internet, or GitHub has answered too many questions from this network.
async fn read_releases(address: &str) -> Option<Vec<Value>> {
    let client = reqwest::Client::builder().user_agent("Neyvia").timeout(Duration::from_secs(20)).build().ok()?;
    let answer = client.get(address).header("Accept", "application/vnd.github+json").send().await.ok()?;
    if !answer.status().is_success() { return None; }
    answer.json().await.ok()
}

/// Where the update list of Neyvia's own newest version is. `None` leaves the address in the app's settings.
async fn own_list(app: &AppHandle) -> Result<Option<tauri::Url>, String> {
    let address = app.config().plugins.0.get("updater").and_then(|updater| updater["endpoints"][0].as_str());
    let Some(repository) = address.and_then(repository) else { return Ok(None) };
    let Some(releases) = read_releases(&format!("https://api.github.com/repos/{repository}/releases?per_page=100")).await else { return Ok(None) };
    let tag = newest_version(&releases).ok_or(NO_LIST)?;
    Ok(format!("https://github.com/{repository}/releases/download/{tag}/latest.json").parse().ok())
}

/// The file name inside a signature. The signature covers it, and a download is used only when its signature is right.
fn signed_file(signature: &str) -> Option<String> {
    use base64::Engine;
    let text = String::from_utf8(base64::engine::general_purpose::STANDARD.decode(signature).ok()?).ok()?;
    let signature = minisign_verify::Signature::decode(&text).ok()?;
    signature.trusted_comment().split('\t').find_map(|part| part.strip_prefix("file:")).map(str::to_owned)
}

/// The update list is not signed, only the files in it are. Without this, somebody who can change the list but has no key
/// could offer an old Neyvia with a known fault as a new one. The release scripts sign files under these names.
fn signed_for(signature: &str, version: &str) -> bool {
    signed_file(signature).is_some_and(|name| name.starts_with(&format!("Neyvia_{version}_")))
}

/// The same check for the updater itself, which the interface can also ask: is this computer's file the version it is offered as?
pub fn is_what_it_says(release: &RemoteRelease) -> bool {
    let version = release.version.to_string();
    let system = tauri_plugin_updater::target().unwrap_or_default();
    let honest = match &release.data {
        RemoteReleaseInner::Dynamic(file) => signed_for(&file.signature, &version),
        RemoteReleaseInner::Static { platforms } => platforms.iter()
            .filter(|(name, _)| name.strip_prefix(system.as_str()).is_some_and(|rest| rest.is_empty() || rest.starts_with('-')))
            .all(|(_, file)| signed_for(&file.signature, &version)),
    };
    if !honest {
        log::error!("The update list offers Neyvia {version}, but its file is not signed as that version. It is ignored.");
    }
    honest
}

fn in_plain_words(error: Error) -> String {
    match error {
        Error::ReleaseNotFound => NO_LIST.into(),
        // An answer that is not a list: a damaged file, or the page of a network that wants a sign-in first.
        Error::Reqwest(error) if error.is_decode() => "What came back is not Neyvia’s list of new versions, so this app cannot tell whether there is one. Try again later.".into(),
        Error::Reqwest(error) => format!("Neyvia could not ask GitHub for a new version. Check the internet connection and try again. ({error})"),
        Error::TargetNotFound(_) | Error::TargetsNotFound(_) => "The newest version of Neyvia has no file for this kind of computer yet.".into(),
        other => other.to_string(),
    }
}

/// The newest release, when it is newer than this app and its file really is the version the list says.
async fn newer(app: &AppHandle) -> Result<Option<Update>, String> {
    let mut updater = app.updater_builder().version_comparator(|running, release| release.version > running);
    if let Some(list) = own_list(app).await? {
        updater = updater.endpoints(vec![list]).map_err(in_plain_words)?;
    }
    let Some(update) = updater.build().map_err(in_plain_words)?.check().await.map_err(in_plain_words)? else { return Ok(None) };
    if signed_for(&update.signature, &update.version) {
        return Ok(Some(update));
    }
    Err(format!("The update list offers Neyvia {}, but the file in it is not signed as that version{}. Nothing was installed, and you keep version {}.",
        update.version, signed_file(&update.signature).map(|name| format!(" (it is {name})")).unwrap_or_default(), update.current_version))
}

async fn find(app: &AppHandle) -> Result<Option<Update>, String> {
    let found = newer(app).await;
    let record = load(app);
    let error = found.as_ref().err().cloned();
    if record.check_error != error {
        // Only a change: a PC that is offline would add the same line every few hours.
        if let Some(error) = &error {
            append_audit_entry(app, "app.update.check_failed", json!({ "error": error }));
        }
        save(app, &Record { check_error: error, ..record });
    }
    found
}

/// Returns only when it failed. On Windows the installer takes over and this program ends inside `install`.
fn install(app: &AppHandle, update: &Update, bytes: &[u8]) -> String {
    let Ok(_one) = INSTALLING.try_lock() else { return "This update is already being installed.".into() };
    let record = load(app).step("installing", &update.current_version, &update.version, None);
    save(app, &record);
    append_audit_entry(app, "app.update.installing", json!({ "from": record.from, "to": record.to }));
    let error = match update.install(bytes) {
        Ok(()) => app.restart(),
        Err(err) => err.to_string(),
    };
    failed(app, &record.step("failed", &record.from, &record.to, Some(&error)), true);
    error
}

async fn download(app: &AppHandle, update: &Update) -> Result<Vec<u8>, String> {
    update.download(|_, _| {}, || {}).await.map_err(|err| {
        let error = err.to_string();
        failed(app, &load(app).step("failed", &update.current_version, &update.version, Some(&error)), false);
        error
    })
}

async fn look(app: &AppHandle) {
    let choice = choice().await;
    if choice == Choice::Off {
        return;
    }
    let Ok(Some(update)) = find(app).await else { return };
    let record = load(app);
    if record.gave_up_on(&update.version) {
        return;
    }
    if choice == Choice::Ask {
        if record.announced.as_deref() != Some(update.version.as_str()) {
            let mut record = record.step("available", &update.current_version, &update.version, None);
            record.announced = Some(update.version.clone());
            save(app, &record);
            tell(app, format!("Neyvia {} is ready. You can install it in Settings, under Neyvia’s version.", update.version));
        }
        return;
    }
    save(app, &record.step("waiting", &update.current_version, &update.version, None));
    if !quiet(app).await {
        return;
    }
    let Ok(bytes) = download(app, &update).await else { return };
    // A download can take long enough for the person to come back or a turn to start.
    if quiet(app).await {
        install(app, &update, &bytes);
    }
}

pub fn start(app: &AppHandle) {
    if let Some(record) = load(app).settled(&running_version(app)) {
        if record.state == "failed" {
            failed(app, &record, true);
        } else {
            save(app, &record);
            append_audit_entry(app, "app.update.installed", json!({ "from": record.from, "to": record.to }));
        }
    }
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        sleep(FIRST_LOOK).await;
        loop {
            look(&app).await;
            sleep(LOOK_EVERY).await;
        }
    });
}

/// For Settings: the running version, the choice, whether something runs now, and how the last try went.
#[tauri::command]
pub async fn app_update_status(app: AppHandle) -> Value {
    let now = moment().await;
    let mut status = serde_json::to_value(load(&app)).unwrap_or_default();
    status["version"] = json!(running_version(&app));
    status["working"] = json!(now.working);
    status["onlyUnsaved"] = json!(now.only_unsaved);
    status["choice"] = json!(now.choice.unwrap_or(Choice::Ask));
    status
}

fn waits(moment: &Moment) -> Value {
    json!({ "state": "working", "onlyUnsaved": moment.only_unsaved })
}

/// The person's own Install button. While something runs it answers `working` and installs nothing, unless `now` says
/// that the person was told and wants it all the same. `onlyUnsaved`: no agent works, only words in the file editor are
/// not saved yet.
#[tauri::command]
pub async fn app_update_install(app: AppHandle, now: Option<bool>) -> Result<Value, String> {
    if private_mac::enabled() || base_pack_bridge::enabled() {
        return Err("This edition of Neyvia is updated in another way.".into());
    }
    let now = now.unwrap_or(false);
    if !now {
        let before = moment().await;
        if before.working {
            return Ok(waits(&before));
        }
    }
    let Some(update) = find(&app).await? else { return Ok(json!({ "state": "current" })) };
    let bytes = download(&app, &update).await?;
    if !now {
        let after = moment().await;
        if after.working {
            return Ok(waits(&after));
        }
    }
    Err(install(&app, &update, &bytes))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_restart_waits_for_two_quiet_looks_in_a_row() {
        assert_eq!(quiet_looks(0, false, false), 1);
        assert_eq!(quiet_looks(1, false, false), 2);
        assert_eq!(quiet_looks(1, true, false), 0);
        assert_eq!(quiet_looks(1, false, true), 0);
    }

    #[test]
    fn the_service_says_whether_it_works_and_what_the_person_chose() {
        let said = |answer: Value| moment_from(&answer).map(|moment| (moment.working, moment.choice));
        assert_eq!(said(json!({ "ok": true, "working": false, "appAutoUpdate": "allow" })), Some((false, Some(Choice::Allow))));
        assert_eq!(said(json!({ "working": true, "appAutoUpdate": "off" })), Some((true, Some(Choice::Off))));
        // A word this version does not know installs nothing by itself, and an answer without `working` is no answer.
        assert_eq!(said(json!({ "working": false, "appAutoUpdate": "nightly" })), Some((false, Some(Choice::Ask))));
        assert_eq!(said(json!({ "working": false })), Some((false, None)));
        assert_eq!(said(json!({ "ok": false, "error": "Unknown" })), None);
        assert_eq!(said(Value::Null), None);
    }

    #[test]
    fn unsaved_words_put_off_an_update_but_are_no_agent_at_work() {
        let said = |answer: Value| moment_from(&answer).map(|moment| (moment.working, moment.cuts_off(), waits(&moment)["onlyUnsaved"] == true));
        assert_eq!(said(json!({ "working": true, "onlyUnsaved": true })), Some((true, false, true)));
        assert_eq!(said(json!({ "working": true })), Some((true, true, false))); // also an earlier service, which does not say
        assert_eq!(said(json!({ "working": false })), Some((false, false, false)));
    }

    #[tokio::test]
    async fn an_earlier_service_that_sends_its_page_gives_no_answer() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let service = tokio::net::TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
        let port = service.local_addr().unwrap().port();
        let answers = tokio::spawn(async move {
            for body in ["<!doctype html><title>Neyvia</title>", r#"{"ok":true,"working":true,"appAutoUpdate":"allow"}"#] {
                let (mut connection, _) = service.accept().await.unwrap();
                let mut request = [0u8; 2048];
                let read = connection.read(&mut request).await.unwrap();
                assert!(request[..read].starts_with(b"GET /api/desktop-update/moment "));
                let answer = format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len());
                connection.write_all(answer.as_bytes()).await.unwrap();
            }
        });
        assert_eq!(ask_port(port).await, None);
        assert_eq!(ask_port(port).await, Some(Moment { working: true, only_unsaved: false, choice: Some(Choice::Allow) }));
        answers.await.unwrap();
        assert_eq!(ask_port(port).await, None); // it has ended
    }

    /// A signature as the update list holds it, made for a file with this name. Only the note in it matters here.
    fn signature(file: &str) -> String {
        use base64::{engine::general_purpose::STANDARD, Engine};
        let first = STANDARD.encode([b"ED".as_slice(), &[0; 72]].concat());
        STANDARD.encode(format!("untrusted comment: x\n{first}\ntrusted comment: timestamp:1\tfile:{file}\n{}\n", STANDARD.encode([0; 64])))
    }

    #[test]
    fn an_old_installer_is_not_taken_for_the_version_the_list_claims() {
        assert!(signed_for(&signature("Neyvia_0.2.3_x64-setup.exe"), "0.2.3"));
        assert!(signed_for(&signature("Neyvia_0.2.3_aarch64.app.tar.gz"), "0.2.3"));
        for (file, version) in [("Neyvia_0.1.9_x64-setup.exe", "9.9.9"), ("Neyvia_0.2.3_x64-setup.exe", "0.2.30"),
            ("Neyvia_0.2.30_x64-setup.exe", "0.2.3"), ("sample.txt", "0.2.3"), ("", "0.2.3")] {
            assert!(!signed_for(&signature(file), version), "{file} as {version}");
        }
        for broken in ["", "nonsense", "bm9uc2Vuc2U="] { assert!(!signed_for(broken, "0.2.3")); }
        // The updater asks the same for the file of this computer, and leaves the others to theirs.
        let system = tauri_plugin_updater::target().unwrap();
        let list = |ours: &str, other: &str| -> RemoteRelease {
            let file = |name: &str| json!({ "url": "https://example.invalid/file", "signature": signature(name) });
            serde_json::from_value(json!({ "version": "9.9.9", "platforms": { system.clone(): file(ours), "other-system": file(other) } })).unwrap()
        };
        assert!(is_what_it_says(&list("Neyvia_9.9.9_x64-setup.exe", "anything")));
        assert!(!is_what_it_says(&list("Neyvia_0.1.9_x64-setup.exe", "Neyvia_9.9.9_x64-setup.exe")));
    }

    #[test]
    fn only_published_versions_of_neyvia_itself_are_looked_at() {
        let release = |tag: &str, draft: bool, prerelease: bool, file: &str|
            json!({ "tag_name": tag, "draft": draft, "prerelease": prerelease, "assets": [{ "name": "notes.txt" }, { "name": file }] });
        let releases = [
            release("laya-model-1", false, false, "latest.json"),
            release("addons-2026-10-26", false, false, "dictation.zip"),
            release("neyvia-v0.2.9", false, false, "latest.json"),
            release("neyvia-v0.2.10", false, false, "latest.json"),
            release("neyvia-v0.2.11", false, false, "setup.exe"), // without a list nobody can update to it
            release("neyvia-v0.3.0", false, true, "latest.json"),
            release("neyvia-v0.4.0", true, false, "latest.json"),
            release("neyvia-v1.0", false, false, "latest.json"),
        ];
        assert_eq!(newest_version(&releases), Some("neyvia-v0.2.10"));
        assert_eq!(newest_version(&releases[..2]), None);
        assert_eq!(newest_version(&[json!({}), json!("x")]), None);
        assert_eq!(repository("https://github.com/some/one/releases/latest/download/latest.json"), Some("some/one"));
        assert_eq!(repository("http://127.0.0.1:1/latest.json"), None);
        // The address built into the app is the one this looks up.
        let config: Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        assert!(repository(config["plugins"]["updater"]["endpoints"][0].as_str().unwrap()).is_some());
    }

    #[tokio::test]
    async fn releases_that_cannot_be_read_leave_the_address_built_into_the_app() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let github = tokio::net::TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
        let address = format!("http://{}/repos/some/one/releases", github.local_addr().unwrap());
        let answers = tokio::spawn(async move {
            for (status, body) in [("200 OK", r#"[{"tag_name":"neyvia-v1.2.3"}]"#), ("403 rate limit exceeded", "[]"), ("200 OK", r#"{"message":"moved"}"#)] {
                let (mut connection, _) = github.accept().await.unwrap();
                let mut request = [0u8; 2048];
                let read = connection.read(&mut request).await.unwrap();
                assert!(String::from_utf8_lossy(&request[..read]).to_lowercase().contains("user-agent: neyvia")); // GitHub wants a name
                let answer = format!("HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len());
                connection.write_all(answer.as_bytes()).await.unwrap();
            }
        });
        assert_eq!(read_releases(&address).await.unwrap()[0]["tag_name"], "neyvia-v1.2.3");
        assert_eq!(read_releases(&address).await, None);
        assert_eq!(read_releases(&address).await, None);
        answers.await.unwrap();
    }

    #[test]
    fn a_missing_list_is_said_in_plain_words() {
        assert_eq!(in_plain_words(Error::ReleaseNotFound), NO_LIST);
        assert!(in_plain_words(Error::TargetsNotFound(vec!["linux-x86_64".into()])).contains("no file for this kind of computer"));
    }

    #[test]
    fn the_next_start_knows_whether_the_installer_replaced_the_app() {
        let installing = Record::default().step("installing", "0.2.2", "0.2.3", None);
        let failed = installing.settled("0.2.2").unwrap();
        assert_eq!((failed.state.as_str(), failed.failures), ("failed", 1));
        assert!(failed.error.is_some());
        let installed = installing.settled("0.2.3").unwrap();
        assert_eq!(installed.settled("0.2.3"), None); // said once
        assert_eq!((installed.state.as_str(), installed.failures, installed.error), ("installed", 0, None));
        assert_eq!(failed.settled("0.2.2"), None);
    }

    #[test]
    fn a_version_the_person_installed_by_hand_is_no_longer_offered() {
        let offered = Record::default().step("available", "0.2.2", "0.2.3", None);
        assert_eq!(offered.settled("0.2.2"), None); // still waits for the person
        for running in ["0.2.3", "0.2.4"] {
            let settled = offered.settled(running).unwrap();
            assert_eq!((settled.state.as_str(), settled.to.as_str()), ("installed", running));
        }
    }

    #[test]
    fn a_release_that_fails_twice_waits_for_the_person_and_a_newer_one_does_not() {
        let mut record = Record::default();
        for _ in 0..TRIES {
            assert!(!record.gave_up_on("0.2.3"));
            record = record.step("installing", "0.2.2", "0.2.3", None).step("failed", "0.2.2", "0.2.3", Some("disk full"));
        }
        assert!(record.gave_up_on("0.2.3"));
        assert!(!record.gave_up_on("0.2.4"));
        assert_eq!(record.step("installing", "0.2.2", "0.2.4", None).failures, 0);
    }
}

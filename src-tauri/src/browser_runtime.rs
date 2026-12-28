//! Owned child WebView2 tabs. Backend capabilities never enter page JavaScript.
use serde_json::{json, Value};
use std::{
    collections::{HashMap, HashSet, VecDeque},
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    time::{Duration, Instant},
};
use tauri::webview::{Color, DownloadEvent, PageLoadEvent, WebviewBuilder};
use tauri::{AppHandle, LogicalPosition, LogicalSize, Manager, Webview, WebviewUrl};

#[path = "browser_popup.rs"] // named, so that scripts/browser-probe finds it too
mod browser_popup;
#[cfg(target_os = "macos")]
#[path = "browser_local_mac.rs"]
mod browser_local_mac;
#[cfg(any(target_os = "macos", test))]
#[path = "browser_mac.rs"]
mod browser_mac;

#[derive(Default)]
pub struct BrowserRuntime {
    connection: Mutex<Option<Arc<Connection>>>,
}
struct Connection {
    token: String,
    endpoint: String,
    stop: AtomicBool,
    sender: std::sync::mpsc::Sender<Value>,
    tabs: Mutex<HashMap<String, String>>,
    pending: Mutex<HashMap<String, (String, Instant, Value)>>,
    shields: Mutex<HashMap<String, Value>>,
    private_profiles: Mutex<HashMap<String, PathBuf>>,
    permissions: Mutex<HashMap<String, Value>>,
    navigation_epochs: Mutex<HashMap<String, u64>>,
    downloads: Mutex<HashMap<String, DownloadState>>,
    /// Tabs that identify as automation (agent-opened or agent-granted): links there are never rewritten.
    automation: Mutex<HashSet<String>>,
    /// Hidden tabs WebView2 was asked to suspend (TrySuspend + low memory target); shown again, they resume.
    frozen: Mutex<HashSet<String>>,
    /// Which click or key was behind each window a page asked for, if any, in their order (Windows, attach_page_guards).
    #[cfg(windows)]
    clicks: Mutex<HashMap<String, VecDeque<Option<u64>>>>,
    /// What each tab's page was opened without (Tries).
    tries: Mutex<HashMap<String, Tries>>,
    /// Which click was behind the newest window a page asked for, in any tab.
    #[cfg(any(windows, target_os = "macos"))]
    clicked: Mutex<browser_popup::Clicks>,
    /// Tabs on screen, where the person can act: off Windows the shell asks these for news (collect_page_events).
    shown: Mutex<HashSet<String>>,
}
/// What this system's web view can do for the service, and the steps it cannot do yet. The service refuses those itself,
/// in plain words, instead of sending them here to fail.
#[cfg(windows)]
const CAPABILITIES: &[&str] = &["vault.fill", "vault.verify", "marks", "evaluate"];
#[cfg(not(windows))]
const CAPABILITIES: &[&str] = &[];
#[cfg(windows)]
const UNSUPPORTED: &[&str] = &[];
#[cfg(not(windows))]
const UNSUPPORTED: &[&str] = &["annotate", "capture", "dom", "download_grant", "evaluate", "export", "footprint",
    "history_clear", "marks", "mute", "vault.fill", "vault.verify"];
#[derive(Default)]
struct DownloadState {
    granted: bool, count: u32, hooked: bool, navigation_id: String,
    /// Where each file goes that is still coming, by its address. None: it was refused, and WebKit reports that too.
    files: Vec<(String, Option<PathBuf>)>,
}
impl DownloadState {
    /// The file that ended. A Mac does not say which one it was (its news has no path), only the address it came from.
    fn ended(&mut self, url: &str, path: Option<PathBuf>, success: bool) -> Option<PathBuf> {
        let find = |wanted: &dyn Fn(&Option<PathBuf>) -> bool| self.files.iter().position(|(from, to)| from == url && wanted(to));
        let known = match &path {
            Some(_) => find(&|to| *to == path),
            None if success => find(&Option::is_some),
            None => find(&Option::is_none).or_else(|| find(&Option::is_some)),
        };
        let known = known.and_then(|at| self.files.remove(at).1);
        path.or(known)
    }
}
/// A name for a file from the web, in any alphabet, without what a folder or a Windows disk would read differently. With
/// the id in front of it, it fits in the 255 bytes a name may have.
fn download_name(suggested: &str) -> String {
    // Many alphabets write vowels and tones as marks, which are no letters of their own. Signs nobody sees stay out: some
    // turn the text around them, so that a program looks like a picture.
    let unseen = |x: char| x.is_control() || x.is_whitespace() || matches!(x, '\u{ad}' | '\u{61c}' | '\u{180e}' | '\u{200b}'..='\u{200f}'
        | '\u{202a}'..='\u{202e}' | '\u{2060}'..='\u{206f}' | '\u{e000}'..='\u{f8ff}' | '\u{feff}' | '\u{fff0}'..='\u{ffff}' | '\u{e0000}'..);
    let safe: String = suggested.chars().filter(|x| if x.is_ascii() { x.is_alphanumeric() || "._-".contains(*x) } else { !unseen(*x) }).collect();
    let (name, kind) = safe.rsplit_once('.').filter(|(_, kind)| kind.len() <= 16).map_or((safe.as_str(), String::new()), |(name, kind)| (name, format!(".{kind}")));
    let mut end = name.len().min(180);
    while !name.is_char_boundary(end) { end -= 1; }
    format!("{}{kind}", &name[..end])
}
fn send(c: &Connection, event: Value) {
    let _ = c.sender.send(event);
}
fn completion(c: &Connection, a: &Value, result: Result<Value, String>) {
    if let Some(id) = a["id"].as_str() {
        c.pending.lock().unwrap().remove(id);
    }
    let event = match result {
        Ok(result) => {
            json!({"type":"action","actionId":a["id"],"tabId":a["tabId"],"ok":true,"result":result})
        }
        Err(error) => {
            json!({"type":"action","actionId":a["id"],"tabId":a["tabId"],"ok":false,"error":error})
        }
    };
    send(c, event);
}
/// The Neyvia theme's page colour ("#rrggbb") for what shows behind a page before it paints, so a dark theme never
/// flashes white. WebView2 takes only opaque (or fully clear) backgrounds.
fn theme_color(value: &Value) -> Option<Color> {
    let hex = value.as_str()?.strip_prefix('#')?;
    if hex.len() != 6 || !hex.chars().all(|c| c.is_ascii_hexdigit()) { return None; }
    let byte = |i: usize| u8::from_str_radix(&hex[i..i + 2], 16).ok();
    Some(Color(byte(0)?, byte(2)?, byte(4)?, 255))
}
fn tab_label(tab: &str) -> String {
    format!("browser-{}", tab)
}
/// The addresses under which WebView2 shows this program's own window (tauri's custom protocols). It answers them in every
/// web view, so also in a tab, and the window's page signs in as the owner by itself: no website may open or frame it.
fn own_window(url: &tauri::Url) -> bool {
    matches!(url.host_str().map(|host| host.trim_end_matches('.')), Some("tauri.localhost" | "ipc.localhost" | "asset.localhost"))
}
/// Local only, as the service said on the last poll. No tab, and no frame inside one, then goes to the internet.
static LOCAL_ONLY: AtomicBool = AtomicBool::new(false);
/// Local only is on and this address is not on this computer. The same rule as the service's (browser_site_policy.is_this_pc).
fn leaves(url: &tauri::Url) -> bool {
    let Some(host) = url.host_str().map(|host| host.trim_matches(['[', ']']).trim_end_matches('.')) else { return false };
    let here = host == "localhost" || host.ends_with(".localhost") || host.parse::<std::net::IpAddr>().is_ok_and(|ip| match ip {
        std::net::IpAddr::V4(ip) => ip.is_loopback(),
        std::net::IpAddr::V6(ip) => ip.is_loopback() || ip.to_ipv4_mapped().is_some_and(|ip| ip.is_loopback()),
    });
    !here && LOCAL_ONLY.load(Ordering::Relaxed)
}
/// An address a tab may be sent to.
fn website(address: &Value) -> Result<tauri::Url, String> {
    let url = tauri::Url::parse(address.as_str().ok_or("Missing URL")?).map_err(|e| e.to_string())?;
    if !matches!(url.scheme(), "http" | "https") { return Err("HTTP(S) pages required".into()); }
    if own_window(&url) { return Err("This address is Neyvia's own window, not a website".into()); }
    Ok(url)
}
pub fn page_isolated(invoke: &tauri::ipc::Invoke<tauri::Wry>) -> bool {
    invoke.message.webview_ref().label().starts_with("browser-")
        && invoke.message.command() != "browser_page_event"
}
#[tauri::command]
pub async fn browser_runtime_start(
    app: AppHandle,
    webview: Webview,
    base_url: String,
    token: String,
) -> Result<Value, String> {
    if webview.label() != "main" {
        return Err("Only the shell may attach the browser runtime".into());
    }
    // A user can turn Local only on at any point in an existing tab. Never
    // start an unfilterable browser, even when the initial setting is off.
    #[cfg(target_os = "macos")]
    {
        let cache = app.path().app_cache_dir().map_err(|e| e.to_string())?.join("browser-rules");
        std::fs::create_dir_all(&cache).map_err(|e| format!("Cannot prepare the Local only cache: {e}"))?;
        let (ready, waiting) = tokio::sync::oneshot::channel();
        app.run_on_main_thread(move || browser_local_mac::prepare(&cache, move |result| {
            let _ = ready.send(result);
        })).map_err(|e| e.to_string())?;
        tokio::time::timeout(Duration::from_secs(8), waiting).await
            .map_err(|_| "WebKit took too long to prepare Local only")?
            .map_err(|_| "WebKit closed before Local only was ready")??;
    }
    start(&app, &base_url, token)
}
pub fn start(app: &AppHandle, base_url: &str, token: String) -> Result<Value, String> {
    let url = tauri::Url::parse(base_url).map_err(|e| e.to_string())?;
    if url.scheme() != "http"
        || !matches!(url.host_str(), Some("127.0.0.1") | Some("localhost"))
        || url.port().unwrap_or(0) == 0
        || url.username() != ""
        || url.password().is_some()
    {
        return Err(
            "Browser runtime requires an explicitly configured loopback backend port".into(),
        );
    }
    if token.len() < 24 {
        return Err("Invalid runtime capability".into());
    }
    let state = app.state::<BrowserRuntime>();
    let mut slot = state.connection.lock().unwrap();
    if slot.is_some() {
        return Err("Stop the previous browser runtime before reconnecting".into());
    }
    let (sender, receiver) = std::sync::mpsc::channel();
    let c = Arc::new(Connection {
        token,
        endpoint: format!("{}/api/ui/browser/runtime", base_url.trim_end_matches('/')),
        stop: AtomicBool::new(false),
        sender,
        tabs: Mutex::new(HashMap::new()),
        downloads: Mutex::new(HashMap::new()),
        pending: Mutex::new(HashMap::new()),
        shields: Mutex::new(HashMap::new()),
        private_profiles: Mutex::new(HashMap::new()),
        permissions: Mutex::new(HashMap::new()),
        navigation_epochs: Mutex::new(HashMap::new()),
        automation: Mutex::new(HashSet::new()),
        frozen: Mutex::new(HashSet::new()),
        #[cfg(windows)]
        clicks: Mutex::new(HashMap::new()),
        tries: Mutex::new(HashMap::new()),
        #[cfg(any(windows, target_os = "macos"))]
        clicked: Mutex::default(),
        shown: Mutex::new(HashSet::new()),
    });
    *slot = Some(c.clone());
    let handle = app.clone();
    std::thread::spawn(move || {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        runtime.block_on(async move {
            // This capability is loopback-only; ambient OS/HTTP proxies must
            // never intercept the bridge or receive its memory-only token.
            let client = reqwest::Client::builder().no_proxy().timeout(Duration::from_secs(5)).build().unwrap();
            let mut outbox = VecDeque::<Value>::new();
            let mut refused = 0; // how often the service answered a poll right after it did not take the front event
            let mut active_until = Instant::now();
            #[cfg(not(windows))]
            let mut asked = Instant::now();
            while !c.stop.load(Ordering::Relaxed) {
                #[cfg(windows)]
                cancel_permissions(&handle, &c, None, "Request expired; ask again", true);
                #[cfg(not(windows))]
                {
                    let everything = asked.elapsed() > Duration::from_millis(500);
                    if everything { asked = Instant::now(); }
                    let waiting: HashSet<String> = c.pending.lock().unwrap().values().map(|(tab, _, _)| tab.clone()).collect();
                    let tabs: Vec<String> = c.tabs.lock().unwrap().values().cloned().collect();
                    for tab in tabs {
                        if waiting.contains(&tab) || everything && c.shown.lock().unwrap().contains(&tab) {
                            if let Some(view) = handle.get_webview(&tab_label(&tab)) { collect_page_events(&view, &c, &tab); }
                        }
                    }
                }
                while let Ok(event) = receiver.try_recv() {
                    active_until = Instant::now() + Duration::from_millis(500);
                    if event["type"] == "projection" && event["actionId"].is_null() {
                        // Coalesce adjacent pictures only. Moving a picture past an action receipt
                        // can acknowledge a fill before the service sees the new field value.
                        if outbox.back().map(|old|old["type"]=="projection" && old["actionId"].is_null() && old["tabId"]==event["tabId"]).unwrap_or(false){outbox.pop_back();}
                    }
                    outbox.push_back(event);
                }
                let mut stuck = false;
                while let Some(event) = outbox.front() {
                    match client.post(&c.endpoint).json(&json!({"token":c.token,"op":"report","event":event})).send().await {
                        Ok(response) if response.status().is_success() || response.status().is_client_error() => { outbox.pop_front(); refused = 0; },
                        _ => { stuck = true; break },
                    }
                }
                let expired:Vec<_> = c.pending.lock().unwrap().iter().filter(|(_,(_,started,_))| started.elapsed() > Duration::from_secs(15)).map(|(id,(tab,_,_))|(id.clone(),tab.clone())).collect();
                for (id,tab) in expired {
                    c.pending.lock().unwrap().remove(&id);
                    send(&c,json!({"type":"action","actionId":id,"tabId":tab,"ok":false,"error":"Page bridge did not acknowledge within 15 seconds; effect is unconfirmed"}));
                }
                let response = client.post(&c.endpoint).json(&json!({"token":c.token,"op":"poll","capabilities":CAPABILITIES,"unsupported":UNSUPPORTED})).send().await;
                if let Ok(response) = response {
                    // The service answers, only not to this event: a page may have made one it cannot read. The news of
                    // every other tab waits behind it. While the service is away nothing is counted, so nothing is lost.
                    if stuck && response.status().is_success() { refused += 1; }
                    if refused >= 5 {
                        refused = 0;
                        if let Some(event) = outbox.pop_front() { eprintln!("Browser event dropped, the service could not take it: {}", event["type"]); }
                    }
                    if !response.status().is_success() { eprintln!("Browser bridge poll returned HTTP {}",response.status()); }
                    if let Ok(data) = response.json::<Value>().await {
                        if let Some(on) = data["localOnly"].as_bool() {
                            #[cfg(target_os = "macos")]
                            if LOCAL_ONLY.swap(on, Ordering::Relaxed) != on {
                                // Queue the change before any actions from this poll. Read
                                // the tab map on the UI thread, after earlier opens finish.
                                let (app, connection) = (handle.clone(), c.clone());
                                if handle.run_on_main_thread(move || update_mac_tabs(&app, &connection, on)).is_err() {
                                    break;
                                }
                            }
                            #[cfg(not(target_os = "macos"))]
                            LOCAL_ONLY.store(on, Ordering::Relaxed);
                        }
                        if let Some(actions) = data["actions"].as_array() {
                            if !actions.is_empty() { active_until = Instant::now() + Duration::from_millis(500); }
                            for action in actions {
                                if action["op"] == "action" || action["op"] == "evaluate" || action["op"] == "permission.answer" || action["op"] == "annotate" || action["op"] == "vault.fill" || action["op"] == "vault.verify" {
                                    let grant = client.post(&c.endpoint).json(&json!({"token":c.token,"op":"authorize","actionId":action["id"]})).send().await;
                                    let authorization = match grant { Ok(r) => r.json::<Value>().await.unwrap_or_else(|_|json!({"authorized":false,"status":"authorization_unavailable"})), Err(_) => json!({"authorized":false,"status":"authorization_unavailable"}) };
                                    if authorization["authorized"] != true {
                                        let status=authorization["status"].as_str().unwrap_or("authorization_refused");
                                        send(&c,json!({"type":"action","actionId":action["id"],"tabId":action["tabId"],"ok":false,"result":{"ok":false,"status":status,"dispatched":false,"verification":{"verified":false,"check":"authorization_before_dispatch"}}}));
                                        continue;
                                    }
                                }
                                execute(&handle, &c, action.clone());
                            }
                        }
                    } else {
                        eprintln!("Browser bridge poll returned invalid JSON");
                    }
                } else if let Err(error) = response {
                    eprintln!("Browser loopback bridge unavailable: {}",error);
                }
                tokio::time::sleep(Duration::from_millis(if Instant::now() < active_until {20} else {100})).await;
            }
        });
    });
    Ok(json!({"ok":true,"engine":"WebView2","connected":true}))
}
#[tauri::command]
pub async fn browser_runtime_stop(app: AppHandle, webview: Webview) -> Result<Value, String> {
    if webview.label() != "main" {
        return Err("Only the shell may stop the browser runtime".into());
    }
    stop(&app)
}
pub fn stop(app: &AppHandle) -> Result<Value, String> {
    if let Some(c) = app
        .state::<BrowserRuntime>()
        .connection
        .lock()
        .unwrap()
        .take()
    {
        c.stop.store(true, Ordering::Relaxed);
        #[cfg(windows)]
        cancel_permissions(app, &c, None, "Browser runtime stopped", false);
        for label in c.tabs.lock().unwrap().keys() {
            if let Some(w) = app.get_webview(label) {
                let _ = w.close();
            }
        }
    }
    Ok(json!({"ok":true,"connected":false}))
}
#[tauri::command]
pub fn browser_page_event(
    app: AppHandle,
    webview: Webview,
    event: Value,
) -> Result<(), String> {
    let state = app.state::<BrowserRuntime>();
    let slot = state.connection.lock().unwrap();
    let c = slot.as_ref().ok_or("Browser runtime disconnected")?;
    let tab = c
        .tabs
        .lock()
        .unwrap()
        .get(webview.label())
        .cloned()
        .ok_or("Unknown browser sender")?;
    accept_page_event(c, tab, event)
}

fn accept_page_event(c: &Connection, tab: String, mut event: Value) -> Result<(), String> {
    let kind = event["type"].as_str().unwrap_or("");
    if !matches!(kind, "projection" | "reader" | "action" | "user_input") {
        return Err("Invalid page event".into());
    }
    if event.to_string().len() > 512_000 {
        return Err("Projection too large".into());
    }
    if let Some(id) = event["actionId"].as_str() {
        if c.pending.lock().unwrap().get(id).map(|(tab, _, _)| tab) != Some(&tab) {
            return Err("Action does not belong to this page".into());
        }
        c.pending.lock().unwrap().remove(id);
    } else if matches!(kind, "action" | "reader") {
        return Err("Action ID required".into());
    }
    event["tabId"] = json!(tab);
    // Page IPC is untrusted. Durable app checkpoints come only from native
    // ExecuteScript readback for this actual webview, never page-supplied IPC.
    if let Some(projection)=event.get_mut("projection").and_then(Value::as_object_mut){projection.remove("localAppStorage");}
    send(c, event);
    Ok(())
}
/// Off Windows a website has no way to call the shell, and gets none: tauri refuses every command from a page that is not
/// ours. The page's reader keeps its events and the shell asks for them. They are as untrusted as any page's word, so
/// they pass the same checks.
///
/// The system's bridge aborts the whole app on an answer it cannot write as JSON: half a character, or anything but
/// text. A page our reader did not reach could answer with that, so only sound text of a bounded length leaves the page,
/// checked with nothing a page can replace (no method is called on it).
#[cfg(not(windows))]
const PAGE_EVENTS: &str = r"(() => {
    const text = window.__neyviaBrowser ? '' + window.__neyviaBrowser.drain() : '[]';
    if (text.length > 4000000) return '[]';
    for (let i = 0; i < text.length; i++) {
        if (text[i] < '\ud800' || text[i] > '\udfff') continue;
        if (text[i] > '\udbff' || i + 1 === text.length || text[i + 1] < '\udc00' || text[i + 1] > '\udfff') return '[]';
        i++;
    }
    return text;
})()";
#[cfg(not(windows))]
fn collect_page_events(view: &Webview, c: &Arc<Connection>, tab: &str) {
    let (c, tab) = (c.clone(), tab.to_string());
    let _ = view.eval_with_callback(PAGE_EVENTS, move |raw| {
        let events = serde_json::from_str::<String>(&raw).ok().and_then(|text| serde_json::from_str::<Vec<Value>>(&text).ok());
        for event in events.unwrap_or_default() {
            let _ = accept_page_event(&c, tab.clone(), event);
        }
    });
}
/// WebKit's own name for a profile's cookies and storage: the same 16 bytes on every start (FNV-1a, 128 bit). The first
/// profile stays in the app's own store, where every tab was before, so nobody is signed out.
#[cfg(any(target_os = "macos", test))]
fn profile_store(profile: &str) -> Option<[u8; 16]> {
    if profile == "default" { return None; }
    let hash = profile.bytes().fold(0x6c62272e07bb014262b821756295c58d_u128, |hash, byte| {
        (hash ^ byte as u128).wrapping_mul(0x0000000001000000000000000000013b)
    });
    Some(hash.to_be_bytes())
}
fn execute(app: &AppHandle, c: &Arc<Connection>, a: Value) {
    let app_handle = app.clone();
    let connection = c.clone();
    let failure = a.clone();
    if let Err(e) = app.run_on_main_thread(move || {
        let result = execute_main(&app_handle, &connection, &a);
        if result
            .as_ref()
            .map(|v| v["awaitingNativeCallback"] == true)
            .unwrap_or(false)
        {
            return;
        }
        if !matches!(a["op"].as_str(), Some("observe" | "reader" | "action")) || result.is_err() {
            completion(&connection, &a, result);
        }
    }) {
        completion(c, &failure, Err(e.to_string()));
    }
}
fn execute_main(app: &AppHandle, c: &Arc<Connection>, a: &Value) -> Result<Value, String> {
    let id = a["tabId"].as_str().unwrap_or("");
    let label = tab_label(id);
    let op = a["op"].as_str().ok_or("Missing native op")?;
    if op == "open" {
        if app.get_webview(&label).is_some() {
            return Ok(json!({"live":true}));
        }
        let url = website(&a["url"])?;
        let profile = PathBuf::from(
            a["profilePath"]
                .as_str()
                .ok_or("Missing owned profile directory")?,
        );
        let downloads = PathBuf::from(
            a["downloadRoot"]
                .as_str()
                .ok_or("Missing download directory")?,
        );
        if !profile.is_absolute() || !downloads.is_absolute() {
            return Err("Owned directories must be absolute".into());
        }
        // One engine for every space (11 Nov): each browser profile is a WebView2 profile inside one shared user data
        // folder, so spaces share one browser process set while their cookies and storage stay apart, and a private
        // tab is an InPrivate profile of its own inside it. Without engineRoot (or off Windows) a profile keeps its own
        // user data folder, as before.
        #[cfg(windows)]
        let shared = shared_target(a, id)?;
        #[cfg(not(windows))]
        let shared: Option<(PathBuf, String)> = None;
        let private = a["private"] == true;
        // On a Mac a private tab lives in memory only (incognito below), so it has no folder to make or to delete.
        let in_memory = cfg!(target_os = "macos") && private;
        if private && !in_memory {
            let disposable = match &shared {
                Some((root, name)) => root.join("EBWebView").join(name),
                None => {
                    validate_private_profile(&profile, id)?;
                    profile.clone()
                }
            };
            c.private_profiles.lock().unwrap().insert(label.clone(), disposable);
        }
        c.shields
            .lock()
            .unwrap()
            .insert(id.into(), a["shield"].clone());
        match &shared {
            Some((root, _)) => std::fs::create_dir_all(root).map_err(|e| e.to_string())?,
            None if in_memory => {}
            None => std::fs::create_dir_all(&profile).map_err(|e| e.to_string())?,
        }
        std::fs::create_dir_all(&downloads).map_err(|e| e.to_string())?;
        c.tabs.lock().unwrap().insert(label.clone(), id.to_string());
        if a["automation"] != false {
            c.automation.lock().unwrap().insert(id.to_string());
        }
        let url = plain_visit(c, id, url);
        c.frozen.lock().unwrap().remove(id);
        c.downloads.lock().unwrap().insert(id.to_string(), DownloadState::default());
        let navigation = c.clone();
        #[cfg(any(windows, target_os = "macos"))]
        let navigation_app = app.clone();
        let tab = id.to_string();
        let page = c.clone();
        let ptab = id.to_string();
        let title = c.clone();
        let ttab = id.to_string();
        let download = c.clone();
        let dtab = id.to_string();
        let popup = c.clone();
        let popup_tab = id.to_string();
        let import = a.get("importState").filter(|v| v.is_object()).cloned();
        let imported_script=import.as_ref().map(|state|format!(r#"(() => {{
            const state={};
            if(location.origin==='null')return;
            const marker='__neyviaImported_'+state.importId;
            try{{if(sessionStorage.getItem(marker))return;sessionStorage.setItem(marker,'1');}}catch(_){{}}
            const storage=(state.origins||[]).find(row=>row.origin===location.origin);
            if(storage)for(const item of storage.localStorage||[]){{try{{localStorage.setItem(item.name,item.value);}}catch(_){{}}}}
            document.addEventListener('DOMContentLoaded',()=>{{
                for(const item of state.forms||[]){{
                    if(state.formOrigin!==location.origin || (item.origin && item.origin!==location.origin))continue;
                    let element;try{{element=document.querySelector(item.selector);}}catch(_){{continue;}}
                    if(!element || element.type==='password' || /password|cc-number|cc-csc|one-time-code/.test(element.autocomplete||''))continue;
                    if('value' in element){{element.value=String(item.value??'');element.dispatchEvent(new Event('input',{{bubbles:true}}));}}
                    if(typeof item.checked==='boolean' && 'checked' in element)element.checked=item.checked;
                }}
            }},{{once:true}});
        }})();"#,json!({"origins":state["origins"],"forms":state["forms"],"formOrigin":url.origin().ascii_serialization(),"importId":uuid::Uuid::new_v4().to_string()}))).unwrap_or_default();
        let checkpoints=a.get("localAppCheckpoints").cloned().unwrap_or(json!({}));
        let checkpoint_script=format!(r#"(() => {{const origins={};const values=origins[location.origin]||{{}};for(const [key,value] of Object.entries(values)){{if(/^neyvia\.app-factory\.[A-Za-z0-9._-]+\.(items\.v1|capability-runs\.v2)$/.test(key)&&typeof value==='string'&&value.length<=512000){{try{{if(Array.isArray(JSON.parse(value)))localStorage.setItem(key,value);}}catch{{}}}}}}}})();"#,checkpoints);
        // Attach native filters before the first external request.
        let initial_url = tauri::Url::parse("about:blank").unwrap();
        // An agent or Paul may open a page while he types elsewhere: the new page never takes keyboard focus (it gets it
        // when he clicks it), and its backdrop is the theme's page colour.
        let data_directory = shared.as_ref().map(|(root, name)| root.join("EBWebView").join(name)).unwrap_or_else(|| profile.clone());
        let mut builder=WebviewBuilder::new(&label,WebviewUrl::External(initial_url)).focused(false)
            .disable_drag_drop_handler(); // or the page never hears of a drag: the library keeps each one for the program
        if !in_memory { builder=builder.data_directory(data_directory); }
        if let Some(color)=theme_color(&a["background"]) { builder=builder.background_color(color); }
        builder = builder.additional_browser_args(ENGINE_OPTIONS); // for a tab with an engine of its own; a shared one has them
        #[cfg(windows)]
        if let Some((root, _)) = &shared {
            builder = builder.with_environment(shared_environment(root)?).incognito(private);
        }
        // WKWebView takes no data directory: without this every tab, private or not, shared one permanent store.
        #[cfg(target_os = "macos")]
        {
            if private {
                builder = builder.incognito(true);
            } else if let Some(store) = profile_store(a["profileId"].as_str().ok_or("Missing browser profile")?) {
                builder = builder.data_store_identifier(store);
            }
        }
        // A tab woken from sleep goes back to where Paul left it on that page (once, and only on the same address).
        let restore_script = a.get("restoreScroll").filter(|r| r["url"].is_string()).map(|r| format!(
            r#"(() => {{const r={};if(location.href!==r.url)return;try{{if(sessionStorage.getItem('__neyviaRestored'))return;sessionStorage.setItem('__neyviaRestored','1');}}catch(_){{}}addEventListener('load',()=>setTimeout(()=>scrollTo(r.x,r.y),0),{{once:true}});}})();"#,
            json!({"url": r["url"], "x": r["x"].as_f64().unwrap_or(0.), "y": r["y"].as_f64().unwrap_or(0.)}))).unwrap_or_default();
        let shield_script = format!("const __neyviaShieldConfig={};\n{}", json!({"enabled": a["shield"]["enabled"].as_bool().unwrap_or(true), "allowSites": a["shield"]["allowSites"].clone(),
            "cleanLinks": CLEANS_CLICKED_LINKS && a["automation"] == false, "tracking": TRACKING, "signatures": SIGNATURES}), include_str!("browser_shield.js"));
        // A website that asks for the microphone, the camera or anything else gets no. Without an answer of ours the
        // system's web view says yes for the whole app, also where the person only allowed dictation. (On Windows
        // attach_permissions refuses and asks. The shell's own page, which dictates, is another web view.)
        #[cfg(not(windows))]
        let builder = builder.on_permission_request(|_, _| tauri::webview::PermissionResponse::Deny);
        // Keep WebView2's native browser identity for every tab. Control grants belong to Neyvia's
        // runtime; granting or taking over a page must not change its identity or recreate it.
        let builder=builder
            .initialization_script(checkpoint_script)
            .initialization_script(imported_script)
            .initialization_script(restore_script)
            .initialization_script(format!("(() => {{{}}})();", shield_script))
            // On Windows every init script also runs inside each frame (wry ignores "main frame only"). Neyvia's page
            // reader stays out of other sites' frames: Cloudflare's "Verify you are human" box is one, and a foreign
            // script inside it keeps the check spinning forever (12 Nov). Same-origin frames are read from the top page.
            .initialization_script(format!("if(window===window.top){{\n{}\n{}\n}}", include_str!("../../src/grant_agent/browser_dom.js"), include_str!("browser_projection.js")))
            .on_navigation(move|url|{
                if url.as_str()=="about:blank"{return true;}
                // WebKit asks for every frame; WebView2 only for the page itself. Only the page's own address is the tab's.
                #[cfg(target_os = "macos")]
                let going=browser_mac::going();
                #[cfg(target_os = "macos")]
                match going {
                    browser_mac::Going::Elsewhere => return browser_mac::frame_may_open(url.scheme())&&!leaves(url),
                    browser_mac::Going::SamePage => {
                        let epoch=navigation.navigation_epochs.lock().unwrap().get(&tab).copied().unwrap_or(0);
                        send(&navigation,json!({"type":"navigation","tabId":tab,"url":url.as_str(),"loading":false,"navigationEpoch":epoch}));
                        return true;
                    }
                    browser_mac::Going::Page | browser_mac::Going::Sent | browser_mac::Going::Again => {}
                }
                if !matches!(url.scheme(),"http"|"https")||own_window(url){return false;}
                if leaves(url){send(&navigation,json!({"type":"stays_here","tabId":tab}));return false;}
                // Copy-clean links, applied to the page Paul opens (CleanLink.swift): a tracking-only parameter is taken
                // out before the request leaves. Never in a tab an agent was granted, so agents see the exact
                // address they asked for. Never a form that is sent: opened anew, it would arrive empty. Only WebKit says
                // which is which; elsewhere browser_shield.js cleans the link that is clicked, and `plain_visit` the rest.
                #[cfg(target_os = "macos")]
                if let Some((clean, removed)) = clean_link(url).filter(|_| going == browser_mac::Going::Page) {
                    if cleans_links(&navigation, &tab, url.host_str().unwrap_or(""))
                        && navigation.tries.lock().unwrap().entry(tab.clone()).or_default().without(&clean) {
                        let app = navigation_app.clone();
                        let label = tab_label(&tab);
                        let target = clean.clone();
                        let _ = navigation_app.run_on_main_thread(move || { if let Some(view) = app.get_webview(&label) { let _ = view.navigate(target); } });
                        send(&navigation, json!({"type":"shield_clean","tabId":tab,"removed":removed,"url":clean.as_str()}));
                        browser_mac::comes();
                        return false;
                    }
                }
                let navigation_id=uuid::Uuid::new_v4().to_string();
                if let Some(state)=navigation.downloads.lock().unwrap().get_mut(&tab){state.granted=false;state.count=0;state.navigation_id=navigation_id.clone();}
                let epoch={let mut epochs=navigation.navigation_epochs.lock().unwrap();let epoch=epochs.entry(tab.clone()).or_default();*epoch+=1;*epoch};
                #[cfg(windows)] cancel_permissions(&navigation_app,&navigation,Some(tab.clone()),"Page navigated; ask again",false);
                send(&navigation,json!({"type":"navigation","tabId":tab,"url":url.as_str(),"loading":true,"navigationEpoch":epoch,"navigationId":navigation_id}));
                #[cfg(target_os = "macos")]
                browser_mac::comes();
                true
            })
            .on_page_load(move|view,payload|{
                if payload.url().as_str()=="about:blank"{return;}
                #[cfg(target_os = "macos")]
                let Some(open)=browser_mac::stands() else{return;};
                #[cfg(not(target_os = "macos"))]
                let open=payload.url();
                if matches!(payload.event(),PageLoadEvent::Started){if let Some(tries)=page.tries.lock().unwrap().get_mut(&ptab){tries.ended();}}
                let epoch=page.navigation_epochs.lock().unwrap().get(&ptab).copied().unwrap_or(0);
                send(&page,json!({"type":"navigation","tabId":ptab,"url":open.as_str(),"loading":matches!(payload.event(),PageLoadEvent::Started),"navigationEpoch":epoch}));
                                if matches!(payload.event(),PageLoadEvent::Finished){
                    let _ = view.eval(tell_shield(&page, &ptab, open.host_str().unwrap_or("")));
                    #[cfg(windows)]
                    let _=readback_native(&view,&page,&json!({"op":"observe","tabId":ptab}));
                    #[cfg(not(windows))]
                    {let _=view.eval("window.__neyviaBrowser && window.__neyviaBrowser.observe()");collect_page_events(&view,&page,&ptab);}
                    // A click may destroy its document before it can acknowledge.
                    // Verify the new document against the original pending action;
                    // never repeat the click or manufacture a completion.
                    let actions:Vec<Value>=page.pending.lock().unwrap().values()
                        .filter(|(tab,_,action)|tab==&ptab&&action["op"]=="action")
                        .map(|(_,_,action)|action.clone()).collect();
                    for mut action in actions {
                        #[cfg(windows)]
                        {action["verifyNavigation"]=json!(true);let _=evaluate_native(&view,&page,&action);}
                        #[cfg(not(windows))]
                        {let _=view.eval(&format!("window.__neyviaBrowser && window.__neyviaBrowser.verifyNavigation({})",action));}
                    }
                }
            })
            .on_document_title_changed(move|_,value|send(&title,json!({"type":"title","tabId":ttab,"title":value})))
            .on_new_window(move|url,features|{
                #[cfg(windows)]
                let click=popup.clicks.lock().unwrap().get_mut(&popup_tab).and_then(VecDeque::pop_front);
                #[cfg(target_os = "macos")]
                let click=Some((popup.shown.lock().unwrap().contains(&popup_tab)&&browser_mac::person_just_acted())
                    .then(||popup.clicked.lock().unwrap().number(Some(browser_mac::last_press()),Instant::now())));
                #[cfg(not(any(windows, target_os = "macos")))]
                let click=None;
                send(&popup,browser_popup::event(&popup_tab,&url,features.size().is_some()||features.position().is_some(),click));
                tauri::webview::NewWindowResponse::Deny
            })
            .on_download(move|_,event|{match event{
                DownloadEvent::Requested{url,destination}=>{
                    let name=destination.file_name().and_then(|x|x.to_str()).unwrap_or("download.bin");
                    *destination=downloads.join(format!("{}-{}",uuid::Uuid::new_v4(),download_name(name)));
                    {
                        let mut states=download.downloads.lock().unwrap();
                        let state=states.entry(dtab.clone()).or_default();
                        if state.count>0 && !state.granted {
                            if cfg!(target_os = "macos") { state.files.push((url.to_string(),None)); }
                            send(&download,json!({"type":"download","tabId":dtab,"url":url.as_str(),"path":destination.to_string_lossy(),"status":"cancelled","bytes":0}));
                            return false;
                        }
                        state.count+=1;
                        state.files.push((url.to_string(),Some(destination.clone())));
                    }
                    send(&download,json!({"type":"download","tabId":dtab,"url":url.as_str(),"path":destination.to_string_lossy(),"status":"started","bytes":0}));true
                },
                DownloadEvent::Finished{url,path,success}=>{
                    let path=download.downloads.lock().unwrap().get_mut(&dtab).and_then(|state|state.ended(url.as_str(),path,success));
                    if let Some(path)=path {
                        let bytes=std::fs::metadata(&path).map(|m|m.len()).unwrap_or(0);
                        send(&download,json!({"type":"download","tabId":dtab,"url":url.as_str(),"path":path.to_string_lossy(),"status":if success{"completed"}else{"failed"},"bytes":bytes}));
                    }
                    true
                },_=>false}});
        let window = app.get_window("main").ok_or("Main shell window missing")?;
        let view = window
            .add_child(
                builder,
                LogicalPosition::new(180., 50.),
                LogicalSize::new(1050., 700.),
            )
            .map_err(|e| e.to_string())?;
        let _ = view.hide();
        #[cfg(windows)]
        install_page_events(&view,c,id)?;
        #[cfg(windows)]
        configure_native(&view, c, a, &url, import.is_none())?;
        #[cfg(windows)]
        install_download_permissions(&view,c,id)?;
        #[cfg(windows)]
        if let Some(import) = import {
            import_native(&view, c, a, &url, import)?;
            return Ok(json!({"awaitingNativeCallback":true}));
        }
        #[cfg(target_os = "macos")]
        if let Err(why) = attach_mac(&view, c, id) {
            let _ = view.close();
            c.tabs.lock().unwrap().remove(&label);
            return Err(why);
        }
        #[cfg(not(windows))]
        {
            view.navigate(url).map_err(|e| e.to_string())?;
            return Ok(json!({"live":true,"engine":"native-webview"}));
        }
        #[cfg(windows)]
        return Ok(json!({"awaitingNativeCallback":true}));
    }
    if op == "layout" {
        for item in a["tabs"].as_array().ok_or("Missing layout tabs")? {
            if let Some(view) = app.get_webview(&tab_label(item["tabId"].as_str().unwrap_or(""))) {
                if item["visible"] == true {
                    let n = |key: &str| {
                        item[key]
                            .as_f64()
                            .ok_or_else(|| format!("Invalid layout {}", key))
                    };
                    let x = n("x")?;
                    let y = n("y")?;
                    let width = n("width")?;
                    let height = n("height")?;
                    if ![x, y, width, height].iter().all(|v| v.is_finite())
                        || x < 0.
                        || y < 0.
                        || width < 1.
                        || height < 1.
                        || width > 10000.
                        || height > 10000.
                    {
                        return Err("Invalid native bounds".into());
                    }
                    view.set_position(LogicalPosition::new(x, y))
                        .map_err(|e| e.to_string())?;
                    view.set_size(LogicalSize::new(width, height))
                        .map_err(|e| e.to_string())?;
                    if let Some(color) = theme_color(&item["background"]) {
                        let _ = view.set_background_color(Some(color));
                    }
                    view.show().map_err(|e| e.to_string())?;
                    // Shown again: a frozen page gets its normal memory back (WebView2 resumes it on show).
                    let tab = item["tabId"].as_str().unwrap_or("").to_string();
                    c.shown.lock().unwrap().insert(tab.clone());
                    if c.frozen.lock().unwrap().remove(&tab) {
                        #[cfg(windows)]
                        let _ = freeze_native(&view, c, &tab, false);
                        send(c, json!({"type":"frozen","tabId":tab,"frozen":false}));
                    }
                } else {
                    c.shown.lock().unwrap().remove(item["tabId"].as_str().unwrap_or(""));
                    view.hide().map_err(|e| e.to_string())?;
                }
            }
        }
        return Ok(json!({"laidOut":true}));
    }
    if op == "download_grant" {
        let mut states=c.downloads.lock().unwrap();
        let state=states.get_mut(id).ok_or("Native tab missing download state")?;
        if !state.hooked{return Err("Native download permission hook unavailable".into());}
        if state.navigation_id.is_empty() || a["navigationId"].as_str()!=Some(state.navigation_id.as_str()) {
            return Err("Stale native navigation download grant".into());
        }
        state.granted=a["enabled"]==true;
        return Ok(json!({"multipleDownloads":state.granted}));
    }
    #[cfg(windows)]
    if op == "footprint" {
        footprint_native(app, c, a)?;
        return Ok(json!({"awaitingNativeCallback":true}));
    }
    let view = app
        .get_webview(&label)
        .ok_or("Tab has no live native webview")?;
    match op {
        #[cfg(windows)]
        "permission.answer" => return answer_permission(c, a),
        "shield_config" => {
            c.shields
                .lock()
                .unwrap()
                .insert(id.into(), a["shield"].clone());
            let host = view.url().ok().and_then(|u| u.host_str().map(str::to_owned)).unwrap_or_default();
            let _ = view.eval(tell_shield(c, id, &host));
            return Ok(json!({"configured":true,"shield":a["shield"]}));
        }
        "sleep" => {
            // Search-style sleep: keep the address, the scroll and a last picture, then give the engine its memory
            // back. Refused (not an error) while the page holds text Paul typed and has not sent.
            #[cfg(windows)]
            {
                sleep_native(&view, c, a)?;
                return Ok(json!({"awaitingNativeCallback":true}));
            }
            #[cfg(not(windows))]
            {
                sleep_page(app, &view, c, a)?;
                return Ok(json!({"awaitingNativeCallback":true}));
            }
        }
        "freeze" => {
            // Edge-style first step for a page out of sight: suspend its scripts and lower its memory target, without
            // closing it. Showing the tab again undoes both.
            #[cfg(windows)]
            freeze_native(&view, c, id, true)?;
            c.frozen.lock().unwrap().insert(id.to_string());
            return Ok(json!({"frozen":true}));
        }
        #[cfg(windows)]
        "mute" => {
            mute_native(&view, a["enabled"] == true)?;
            return Ok(json!({"muted":a["enabled"] == true}));
        }
        #[cfg(windows)]
        "history_clear" => {
            clear_history_native(&view, c, a)?;
            return Ok(json!({"awaitingNativeCallback":true}));
        }
        "grant" => {
            // The grant only tells CleanLink to leave this tab's addresses alone; the page keeps its identity.
            if a["enabled"] == true {
                c.automation.lock().unwrap().insert(id.to_string());
                let host = view.url().ok().and_then(|u| u.host_str().map(str::to_owned)).unwrap_or_default();
                let _ = view.eval(tell_shield(c, id, &host));
            }
            view.eval(&format!("window.__neyviaBrowser.grant({})", a))
                .map_err(|e| e.to_string())?
        }
        #[cfg(windows)]
        "capture" => {
            capture_native(&view, c, a)?;
            return Ok(json!({"awaitingNativeCallback":true}));
        }
        "navigate" => {
            let url = website(&a["url"])?;
            view.navigate(plain_visit(c, id, url)).map_err(|e| e.to_string())?;
        }
        #[cfg(target_os = "macos")]
        "back" => {
            let (said, heard) = std::sync::mpsc::channel();
            view.with_webview(move |platform| {
                // Safety: tauri hands out the tab's live WKWebView, on the main thread.
                let _ = said.send(unsafe { browser_mac::back_to_the_page_before(platform.inner()) });
            }).map_err(|e| e.to_string())?;
            // Not from inside with_webview: the library holds the view there, and asking it for anything more waits for ever.
            if !heard.try_recv().unwrap_or(false) { view.eval("history.back()").map_err(|e| e.to_string())? }
        }
        #[cfg(not(target_os = "macos"))]
        "back" => view.eval("history.back()").map_err(|e| e.to_string())?,
        "forward" => view.eval("history.forward()").map_err(|e| e.to_string())?,
        "reload" => view.eval("location.reload()").map_err(|e| e.to_string())?,
        "close" => {
            #[cfg(windows)]
            deny_permissions(c, Some(id), "Tab closed", false);
            view.close().map_err(|e| e.to_string())?;
            c.tabs.lock().unwrap().remove(&label);
            c.downloads.lock().unwrap().remove(id);
            c.shields.lock().unwrap().remove(id);
            c.navigation_epochs.lock().unwrap().remove(id);
            c.automation.lock().unwrap().remove(id);
            c.frozen.lock().unwrap().remove(id);
            #[cfg(windows)]
            c.clicks.lock().unwrap().remove(id);
            c.tries.lock().unwrap().remove(id);
            c.shown.lock().unwrap().remove(id);
            if let Some(path) = c.private_profiles.lock().unwrap().remove(&label) {
                cleanup_private(c.clone(), a.clone(), path);
                return Ok(json!({"awaitingNativeCallback":true}));
            }
        }
        #[cfg(windows)]
        "export" => {
            export_native(&view, c, a)?;
            return Ok(json!({"awaitingNativeCallback":true}));
        }
        "evaluate" => {
            #[cfg(windows)]
            { evaluate_native(&view,c,a)?;return Ok(json!({"awaitingNativeCallback":true})); }
            #[cfg(not(windows))]
            return Err("Page-script evaluation is not supported by this native runtime".into());
        }
        "dom" | "annotate" | "vault.fill" | "vault.verify" | "marks" => {
            #[cfg(windows)]
            {readback_native(&view,c,a)?;return Ok(json!({"awaitingNativeCallback":true}));}
            #[cfg(not(windows))]
            {return Err("Native DOM readback/annotation is not available on this platform".into());}
        }
        "observe" | "reader" | "action" => {
            #[cfg(windows)]
            if op=="observe" {readback_native(&view,c,a)?;return Ok(json!({"awaitingNativeCallback":true}));}
            #[cfg(windows)]
            if matches!(op,"action"|"reader") {
                if let Some(action_id)=a["id"].as_str(){c.pending.lock().unwrap().insert(action_id.into(),(id.into(),Instant::now(),a.clone()));}
                evaluate_native(&view,c,a)?;
                return Ok(json!({"awaitingNativeCallback":true}));
            }
            let action_id = a["id"].as_str().ok_or("Missing action ID")?;
            c.pending
                .lock()
                .unwrap()
                .insert(action_id.into(), (id.into(), Instant::now(), a.clone()));
            let script = if matches!(op, "observe" | "reader") {
                format!("window.__neyviaBrowser.{}({})", op, json!(action_id))
            } else {
                format!("window.__neyviaBrowser.perform({})", a)
            };
            view.eval(script).map_err(|e| e.to_string())?;
        }
        _ => return Err(format!("Unknown native browser op {}", op)),
    }
    Ok(json!({"ok":true}))
}

#[cfg(target_os = "macos")]
fn update_mac_tabs(app: &AppHandle, c: &Arc<Connection>, on: bool) {
    if c.stop.load(Ordering::Relaxed) { return; }
    let tabs = c.tabs.lock().unwrap().clone();
    for (label, id) in tabs {
        let Some(view) = app.get_webview(&label) else { continue };
        let (said, heard) = std::sync::mpsc::channel();
        let updated = view.with_webview(move |platform| {
            // Safety: the live WKWebView is borrowed only in this main-thread callback.
            let _ = said.send(unsafe { browser_local_mac::apply(platform.inner(), on) });
        });
        if updated.is_err() || !matches!(heard.try_recv(), Ok(Ok(()))) {
            // No unfiltered tab may stay alive when the switch is on.
            let _ = execute_main(app, c, &json!({"op":"close","tabId":id}));
            send(c, json!({"type":"navigation_ended", "tabId":id, "reason":"The tab closed because WebKit could not update Local only."}));
        }
    }
}

/// The news and questions of a tab's page that only WebKit's own delegates bring (browser_mac.rs).
#[cfg(target_os = "macos")]
fn attach_mac(view: &Webview, c: &Arc<Connection>, tab: &str) -> Result<(), String> {
    use browser_mac::{Ending, Hooks};
    let (news, asked, tab, tab2) = (c.clone(), c.clone(), tab.to_string(), tab.to_string());
    let (said, heard) = std::sync::mpsc::channel();
    view.with_webview(move |platform| {
        let hooks = Hooks {
            ended: Box::new(move |wanted, open, ending| {
                let reason = match ending { Ending::Replaced => return, Ending::Stayed => None, Ending::Failed(why) => Some(why) };
                if let Some(tries) = news.tries.lock().unwrap().get_mut(&tab) { tries.ended(); }
                let epoch = news.navigation_epochs.lock().unwrap().get(&tab).copied().unwrap_or(0);
                send(&news, json!({"type":"navigation_ended","tabId":tab,"wanted":wanted,"url":open,"reason":reason,"navigationEpoch":epoch}));
            }),
            // The person answers what a page on the screen asks. During an agent's own step the agent hears the question
            // instead, and a page out of sight never brings a box over the person's work.
            ask: Box::new(move |kind, site, text, on_screen| {
                let agent = asked.pending.lock().unwrap().values().any(|(tab, _, action)| *tab == tab2 && action["op"] == "action");
                let person = !agent && on_screen && asked.shown.lock().unwrap().contains(&tab2);
                if !person && !text.is_empty() {
                    send(&asked, json!({"type":"page_question","tabId":tab2,"kind":kind.name(),"site":site,"text":text,"duringStep":agent}));
                }
                person
            }),
        };
        // Safety: tauri hands out the tab's live WKWebView, on the main thread.
        let result = unsafe {
            browser_local_mac::apply(platform.inner(), LOCAL_ONLY.load(Ordering::Relaxed))
                .and_then(|_| browser_mac::attach(platform.inner(), hooks))
        };
        let _ = said.send(result);
    }).map_err(|e| e.to_string())?;
    heard.try_recv().map_err(|_| "The tab's web view did not answer".to_string())?
}

fn validate_private_profile(path: &std::path::Path, tab: &str) -> Result<(), String> {
    if !path.is_absolute()
        || path.file_name().and_then(|x| x.to_str()) != Some(tab)
        || path
            .parent()
            .and_then(|x| x.file_name())
            .and_then(|x| x.to_str())
            != Some("private")
        || path
            .parent()
            .and_then(|x| x.parent())
            .and_then(|x| x.file_name())
            .and_then(|x| x.to_str())
            != Some("browser")
        || path
            .components()
            .any(|x| matches!(x, std::path::Component::ParentDir))
    {
        return Err(
            "Private profile must be an exact owned browser/private/<tabId> directory".into(),
        );
    }
    no_links(path)
}

/// The InPrivate profile folder of a private tab inside the shared engine: exactly <root>/EBWebView/private-<tabId>.
fn validate_shared_private(path: &std::path::Path, tab: &str) -> Result<(), String> {
    if !path.is_absolute()
        || path.file_name().and_then(|x| x.to_str()) != Some(format!("private-{}", tab).as_str())
        || path.parent().and_then(|x| x.file_name()).and_then(|x| x.to_str()) != Some("EBWebView")
        || path.components().any(|x| matches!(x, std::path::Component::ParentDir))
    {
        return Err("Private profile must be an exact owned EBWebView/private-<tabId> directory".into());
    }
    no_links(path)
}

fn no_links(path: &std::path::Path) -> Result<(), String> {
    for ancestor in path.ancestors().filter(|x| x.exists()) {
        let metadata = std::fs::symlink_metadata(ancestor).map_err(|e| e.to_string())?;
        #[cfg(windows)]
        {
            use std::os::windows::fs::MetadataExt;
            if metadata.file_attributes() & 0x400 != 0 {
                return Err("Private profile cannot traverse a reparse point".into());
            }
        }
        if metadata.file_type().is_symlink() {
            return Err("Private profile cannot traverse a link".into());
        }
    }
    Ok(())
}

fn cleanup_private(c: Arc<Connection>, a: Value, path: PathBuf) {
    std::thread::spawn(move || {
        let result = (|| -> Result<Value, String> {
            let tab = a["tabId"].as_str().ok_or("Missing private tab")?;
            validate_private_profile(&path, tab).or_else(|_| validate_shared_private(&path, tab))?;
            for _ in 0..100 {
                if !path.exists() {
                    return Ok(json!({"privateProfileDeleted":true}));
                }
                if std::fs::remove_dir_all(&path).is_ok() {
                    return Ok(json!({"privateProfileDeleted":true}));
                }
                std::thread::sleep(Duration::from_millis(100));
            }
            Err("Private tab closed; profile cleanup is blocked by live file handles".into())
        })();
        completion(&c, &a, result);
    });
}

#[cfg(windows)]
struct NativePermission {
    args: webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2PermissionRequestedEventArgs,
    deferral: webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2Deferral,
    core: webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2,
    request: Value,
}
#[cfg(windows)]
thread_local! {
    // COM deferrals stay on the WebView2 UI thread; only metadata crosses threads.
    static PERMISSION_DEFERRALS: std::cell::RefCell<HashMap<String,NativePermission>> = std::cell::RefCell::new(HashMap::new());
}
fn permission_time() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs_f64()
}
fn permission_origin(value: &str) -> Option<String> {
    tauri::Url::parse(value).ok().filter(|url|matches!(url.scheme(),"http"|"https")).map(|url|url.origin().ascii_serialization())
}
#[cfg(windows)]
fn finish_permission(c:&Connection, mut pending:NativePermission, allow:bool, reason:&str) -> Result<Value,String> {
    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    let result=unsafe {
        pending.args.SetState(if allow {COREWEBVIEW2_PERMISSION_STATE_ALLOW}else{COREWEBVIEW2_PERMISSION_STATE_DENY})
            .and_then(|_|pending.deferral.Complete()).map_err(|e|e.to_string())
    };
    c.permissions.lock().unwrap().remove(pending.request["requestId"].as_str().unwrap_or(""));
    pending.request["state"]=json!(if allow && result.is_ok(){"allowed"}else{"denied"});
    pending.request["reason"]=json!(reason);
    pending.request["nativeAcknowledged"]=json!(result.is_ok());
    send(c,pending.request.clone());
    result.map(|_|json!({"requestId":pending.request["requestId"],"state":pending.request["state"],"nativeAcknowledged":true}))
}
#[cfg(windows)]
fn deny_permissions(c:&Connection, tab:Option<&str>, reason:&str, expired_only:bool) {
    let ids:Vec<String>=c.permissions.lock().unwrap().iter().filter(|(_,row)|
        tab.map(|tab|row["tabId"].as_str()==Some(tab)).unwrap_or(true)
        && (!expired_only || row["expiresAt"].as_f64().unwrap_or(0.)<=permission_time()))
        .map(|(id,_)|id.clone()).collect();
    for id in ids { let pending=PERMISSION_DEFERRALS.with(|rows|rows.borrow_mut().remove(&id));
        if let Some(pending)=pending {let _=finish_permission(c,pending,false,reason);}
    }
}
#[cfg(windows)]
fn cancel_permissions(app:&AppHandle,c:&Arc<Connection>,tab:Option<String>,reason:&'static str,expired_only:bool) {
    let needed=c.permissions.lock().unwrap().values().any(|row|
        tab.as_ref().map(|tab|row["tabId"].as_str()==Some(tab.as_str())).unwrap_or(true)
        && (!expired_only || row["expiresAt"].as_f64().unwrap_or(0.)<=permission_time()));
    if !needed{return;} let c=c.clone();
    let _=app.run_on_main_thread(move||deny_permissions(&c,tab.as_deref(),reason,expired_only));
}
#[cfg(windows)]
fn answer_permission(c:&Connection,a:&Value)->Result<Value,String> {
    use windows::core::PWSTR;
    let id=a["requestId"].as_str().ok_or("Exact permission requestId required")?;
    let valid=PERMISSION_DEFERRALS.with(|rows|rows.borrow().get(id).map(|pending|
        ["tabId","profileId","origin","navigationEpoch"].iter().all(|key|pending.request[*key]==a[*key]))).unwrap_or(false);
    if !valid{return Err("Permission request is missing or scope differs; inspect pending requests".into());}
    let pending=PERMISSION_DEFERRALS.with(|rows|rows.borrow_mut().remove(id)).unwrap();
    let mut source=PWSTR::null();
    let source=unsafe{pending.core.Source(&mut source).map(|_|webview2_com::take_pwstr(source)).map_err(|e|e.to_string())};
    let current_epoch=c.navigation_epochs.lock().unwrap().get(a["tabId"].as_str().unwrap_or("")).copied().unwrap_or(0);
    let live=c.tabs.lock().unwrap().get(&tab_label(a["tabId"].as_str().unwrap_or(""))).is_some();
    let fresh=live && !c.stop.load(Ordering::Relaxed) && pending.request["expiresAt"].as_f64().unwrap_or(0.)>permission_time()
        && pending.request["navigationEpoch"].as_u64()==Some(current_epoch)
        && source.ok().and_then(|s|permission_origin(&s)).as_deref()==pending.request["origin"].as_str();
    if !fresh {let _=finish_permission(c,pending,false,"Request became stale; ask again");return Err("Permission request became stale; navigate to the page and ask again".into());}
    match a["decision"].as_str(){Some("allow")=>finish_permission(c,pending,true,"Owner allowed this request only"),Some("deny")=>finish_permission(c,pending,false,"Owner denied this request"),_=>{let _=finish_permission(c,pending,false,"Invalid decision");Err("Allow or deny required".into())}}
}
#[cfg(windows)]
fn attach_permissions(core:&webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2,c:&Arc<Connection>,a:&Value)->Result<(),String> {
    use webview2_com::{PermissionRequestedEventHandler,Microsoft::Web::WebView2::Win32::*};
    use windows::core::{Interface,PWSTR};
    let c=c.clone();let a=a.clone();
    let handler=PermissionRequestedEventHandler::create(Box::new(move|sender,args|{unsafe{
        let (Some(core),Some(args))=(sender,args) else{return Ok(());};
        // Refuse by default before any fallible inspection. Never save a grant in the profile.
        args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY)?;
        if let Ok(modern)=args.cast::<ICoreWebView2PermissionRequestedEventArgs2>(){modern.SetHandled(true)?;}
        let persistence=args.cast::<ICoreWebView2PermissionRequestedEventArgs3>().and_then(|modern|modern.SetSavesInProfile(false));
        let mut uri=PWSTR::null();args.Uri(&mut uri)?;let origin=permission_origin(&webview2_com::take_pwstr(uri));
        let mut source=PWSTR::null();core.Source(&mut source)?;let top_origin=permission_origin(&webview2_com::take_pwstr(source));
        let mut kind=COREWEBVIEW2_PERMISSION_KIND(0);args.PermissionKind(&mut kind)?;
        let tab=a["tabId"].as_str().unwrap_or("");let epoch=c.navigation_epochs.lock().unwrap().get(tab).copied().unwrap_or(0);
        let notification=kind==COREWEBVIEW2_PERMISSION_KIND_NOTIFICATIONS;
        let bounded=c.permissions.lock().unwrap().len()<20;
        let eligible=notification && origin.is_some() && origin==top_origin && persistence.is_ok() && bounded && !c.stop.load(Ordering::Relaxed);
        let mut user=windows::core::BOOL(0);args.IsUserInitiated(&mut user)?;
        let request=json!({"type":"permission","requestId":format!("permission-{}",uuid::Uuid::new_v4()),"tabId":tab,"profileId":a["profileId"],"private":a["private"].as_bool().unwrap_or(false),"origin":origin.unwrap_or_default(),"navigationEpoch":epoch,"kind":if notification{"notifications"}else{"unsupported"},"state":if eligible{"pending"}else{"denied"},"reason":if eligible{"Owner decision required; this request expires in 30 seconds"}else{if persistence.is_err(){"This WebView2 runtime cannot disable profile permission persistence; request denied. Update the app runtime before requesting consent."}else{"This capability or origin is unsupported; native permission was denied"}},"expiresAt":permission_time()+30.,"nativeAcknowledged":!eligible,"userInitiated":user.as_bool(),"savedInProfile":persistence.is_err()});
        if eligible {
            let deferral=args.GetDeferral()?;let id=request["requestId"].as_str().unwrap().to_string();
            c.permissions.lock().unwrap().insert(id.clone(),request.clone());
            PERMISSION_DEFERRALS.with(|rows|rows.borrow_mut().insert(id,NativePermission{args,deferral,core,request:request.clone()}));
        }
        send(&c,request);Ok(())
    }}));
    let mut token=0;unsafe{core.add_PermissionRequested(&handler,&mut token).map_err(|e|e.to_string())}
}

/// What WebView2 tells and the web view library does not pass on: where a page's frames go (`on_navigation` hears only of
/// the page itself), and whether a click was behind a window it asks for. The library asks `on_new_window` after this.
#[cfg(windows)]
fn attach_page_guards(core:&webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2,c:&Arc<Connection>,tab:&str)->Result<(),String> {
    use webview2_com::{take_pwstr,NavigationStartingEventHandler,NewWindowRequestedEventHandler};
    use windows::core::PWSTR;
    let frames=NavigationStartingEventHandler::create(Box::new(|_,args|{unsafe{
        let Some(args)=args else{return Ok(());};
        let mut uri=PWSTR::null();args.Uri(&mut uri)?;
        if tauri::Url::parse(&take_pwstr(uri)).is_ok_and(|url|own_window(&url)||leaves(&url)){args.SetCancel(true)?;}
        Ok(())
    }}));
    let (c,tab)=(c.clone(),tab.to_string());
    let opened=NewWindowRequestedEventHandler::create(Box::new(move|_,args|{unsafe{
        let Some(args)=args else{return Ok(());};
        let mut clicked=windows::core::BOOL(0);let known=args.IsUserInitiated(&mut clicked).is_ok();
        let click=(known&&clicked.as_bool()).then(||c.clicked.lock().unwrap().number(None,Instant::now()));
        c.clicks.lock().unwrap().entry(tab.clone()).or_default().push_back(click);
        Ok(())
    }}));
    let mut token=0;
    unsafe{core.add_FrameNavigationStarting(&frames,&mut token).and_then(|_|core.add_NewWindowRequested(&opened,&mut token)).map_err(|e|e.to_string())}
}

#[cfg(windows)]
fn configure_native(
    view: &Webview,
    c: &Arc<Connection>,
    a: &Value,
    url: &tauri::Url,
    navigate: bool,
) -> Result<(), String> {
    use webview2_com::{
        FaviconChangedEventHandler, Microsoft::Web::WebView2::Win32::*,
        WebResourceRequestedEventHandler,
    };
    use windows::core::{Interface, PCWSTR, PWSTR};
    let c = c.clone();
    let a = a.clone();
    let url = url.to_string();
    view.with_webview(move |platform| {
        let result = (|| -> Result<Value, String> { unsafe {
            let core = platform.controller().CoreWebView2().map_err(|e|e.to_string())?;
            attach_permissions(&core,&c,&a)?;
            attach_page_guards(&core,&c,a["tabId"].as_str().unwrap_or(""))?;
            let environment = core.cast::<ICoreWebView2_2>().and_then(|x|x.Environment()).map_err(|e|e.to_string())?;
            let filter_c = c.clone(); let tab = a["tabId"].as_str().unwrap_or("").to_string();
            let count = Arc::new(Mutex::new(0_u64));
            let filter = WebResourceRequestedEventHandler::create(Box::new(move |sender, args| {
                let (Some(sender), Some(args)) = (sender, args) else { return Ok(()); };
                let config = filter_c.shields.lock().unwrap().get(&tab).cloned().unwrap_or(Value::Null);
                let enabled = config["enabled"].as_bool().unwrap_or(true);
                let mut source = PWSTR::null(); sender.Source(&mut source)?;
                let site = tauri::Url::parse(&webview2_com::take_pwstr(source)).ok().and_then(|u|u.host_str().map(str::to_owned)).unwrap_or_default();
                let allowed = config["allowSites"].as_array().map(|rows|rows.iter().any(|x|x.as_str()==Some(&site))).unwrap_or(false);
                let mut uri = PWSTR::null(); args.Request()?.Uri(&mut uri)?;
                let request = webview2_com::take_pwstr(uri);
                let stays = tauri::Url::parse(&request).is_ok_and(|request|leaves(&request)); // whatever the shield allows
                if !stays && (!enabled || allowed) { return Ok(()); }
                let extra: Vec<&str> = config["filterHosts"].as_array().map(|rows|rows.iter().filter_map(Value::as_str).take(500).collect()).unwrap_or_default();
                if stays || tauri::Url::parse(&request).map(|request| shield_blocks(&site, &request, &extra)).unwrap_or(false) {
                    let reason:Vec<u16>="Blocked by Neyvia shield".encode_utf16().chain(Some(0)).collect();
                    let headers:Vec<u16>="Content-Length: 0\r\n".encode_utf16().chain(Some(0)).collect();
                    let response = environment.CreateWebResourceResponse(None,403,PCWSTR(reason.as_ptr()),PCWSTR(headers.as_ptr()))?;
                    args.SetResponse(&response)?;
                    if stays { return Ok(()); }
                    let mut count = count.lock().unwrap(); *count += 1;
                    send(&filter_c,json!({"type":"shield","tabId":tab,"blockedCount":*count,"enabled":enabled,"siteAllowed":false}));
                }
                Ok(())
            }));
            let mut token=0;
            core.AddWebResourceRequestedFilter(PCWSTR([42_u16,0].as_ptr()),COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL).map_err(|e|e.to_string())?;
            core.add_WebResourceRequested(&filter,&mut token).map_err(|e|e.to_string())?;
            let modern:ICoreWebView2_15 = core.cast().map_err(|e|e.to_string())?;
            let favicon_c=c.clone(); let favicon_tab=a["tabId"].clone();
            let favicon = FaviconChangedEventHandler::create(Box::new(move |sender,_| {
                if let Some(sender)=sender { let modern:ICoreWebView2_15=sender.cast()?; let mut value=PWSTR::null(); modern.FaviconUri(&mut value)?;
                    send(&favicon_c,json!({"type":"favicon","tabId":favicon_tab,"url":webview2_com::take_pwstr(value)})); }
                Ok(())
            }));
            modern.add_FaviconChanged(&favicon,&mut token).map_err(|e|e.to_string())?;
            // Sound: the tab row shows a speaker (and Mute), and a page playing sound never sleeps.
            if let Ok(sound) = core.cast::<ICoreWebView2_8>() {
                let audio_c=c.clone(); let audio_tab=a["tabId"].clone();
                let audio = webview2_com::IsDocumentPlayingAudioChangedEventHandler::create(Box::new(move |sender,_| {
                    if let Some(sender)=sender { let sound:ICoreWebView2_8=sender.cast()?; let mut playing=windows::core::BOOL(0); let mut muted=windows::core::BOOL(0);
                        sound.IsDocumentPlayingAudio(&mut playing)?; sound.IsMuted(&mut muted)?;
                        send(&audio_c,json!({"type":"audio","tabId":audio_tab,"playing":playing.as_bool(),"muted":muted.as_bool()})); }
                    Ok(())
                }));
                let _ = sound.add_IsDocumentPlayingAudioChanged(&audio,&mut token);
            }
            // Which profile folder WebView2 really opened (the shared engine names it after the profile).
            let profile_path = core.cast::<ICoreWebView2_13>().and_then(|x|x.Profile()).ok().and_then(|profile| { let mut value=PWSTR::null(); profile.ProfilePath(&mut value).ok().map(|_|webview2_com::take_pwstr(value)) });
            if navigate && a["clearHistoryOnOpen"] == true {
                let profile:ICoreWebView2Profile2=core.cast::<ICoreWebView2_13>().and_then(|x|x.Profile()).and_then(|x|x.cast()).map_err(|e|e.to_string())?;
                let callback_c=c.clone();let action=a.clone();let target=url.clone();let kept=core.clone();
                let callback=webview2_com::ClearBrowsingDataCompletedHandler::create(Box::new(move |status| {
                    let result=status.and_then(|_| {
                        send(&callback_c,json!({"type":"history_cleared","tabId":action["tabId"],"profileId":action["profileId"]}));
                        let wide:Vec<_>=target.encode_utf16().chain(Some(0)).collect();kept.Navigate(PCWSTR(wide.as_ptr()))
                    }).map(|_|json!({"live":true,"engine":"WebView2","historyCleared":true,"shieldAttached":true,"profileDirectory":profile_path})).map_err(|e|e.to_string());
                    completion(&callback_c,&action,result);Ok(())
                }));
                profile.ClearBrowsingData(COREWEBVIEW2_BROWSING_DATA_KINDS_BROWSING_HISTORY,&callback).map_err(|e|e.to_string())?;
                return Ok(json!({"awaitingNativeCallback":true}));
            }
            if navigate { let wide:Vec<_>=url.encode_utf16().chain(Some(0)).collect(); core.Navigate(PCWSTR(wide.as_ptr())).map_err(|e|e.to_string())?; }
            Ok(json!({"live":true,"engine":"WebView2","shieldAttached":true,"profileDirectory":profile_path,"sharedEngine":a["engineRoot"].is_string()}))
        }})();
        if (navigate && !result.as_ref().map(|r|r["awaitingNativeCallback"]==true).unwrap_or(false)) || result.is_err() { completion(&c,&a,result); }
    }).map_err(|e|e.to_string())
}

#[cfg(windows)]
fn clear_history_native(view: &Webview, c: &Arc<Connection>, a: &Value) -> Result<(), String> {
    use webview2_com::{ClearBrowsingDataCompletedHandler, Microsoft::Web::WebView2::Win32::*};
    use windows::core::Interface;
    let c = c.clone();
    let a = a.clone();
    view.with_webview(move |platform| {
        let result=(|| -> Result<(),String> { unsafe {
            let core:ICoreWebView2_13=platform.controller().CoreWebView2().and_then(|x|x.cast()).map_err(|e|e.to_string())?;
            let profile:ICoreWebView2Profile2=core.Profile().and_then(|x|x.cast()).map_err(|e|e.to_string())?;
            let callback_c=c.clone();let action=a.clone();
            let callback=ClearBrowsingDataCompletedHandler::create(Box::new(move |status| {
                let result=status.map(|_|{send(&callback_c,json!({"type":"history_cleared","tabId":action["tabId"],"profileId":action["profileId"]}));json!({"historyCleared":true,"profileId":action["profileId"]})}).map_err(|e|e.to_string());
                completion(&callback_c,&action,result);Ok(())
            }));
            profile.ClearBrowsingData(COREWEBVIEW2_BROWSING_DATA_KINDS_BROWSING_HISTORY,&callback).map_err(|e|e.to_string())?;
            Ok(())
        }})();if let Err(error)=result{completion(&c,&a,Err(error));}
    }).map_err(|e|e.to_string())
}

#[cfg(windows)]
fn install_download_permissions(view: &Webview,c: &Arc<Connection>,tab: &str)->Result<(),String>{
    use webview2_com::{PermissionRequestedEventHandler,Microsoft::Web::WebView2::Win32::*};
    use windows::core::Interface;
    let c=c.clone();let tab=tab.to_string();
    view.with_webview(move|platform| unsafe {
        if let Ok(core)=platform.controller().CoreWebView2(){
            let permission=c.clone();let permission_tab=tab.clone();
            let callback=PermissionRequestedEventHandler::create(Box::new(move|_,args|{
                if let Some(args)=args {
                    let mut kind=COREWEBVIEW2_PERMISSION_KIND::default();
                    args.PermissionKind(&mut kind)?;
                    if kind==COREWEBVIEW2_PERMISSION_KIND_MULTIPLE_AUTOMATIC_DOWNLOADS {
                        let requested=permission.downloads.lock().unwrap().get(&permission_tab).map(|s|s.granted).unwrap_or(false);
                        let ephemeral=match args.cast::<ICoreWebView2PermissionRequestedEventArgs3>() {
                            Ok(modern)=>modern.SetSavesInProfile(false).is_ok(),
                            Err(_)=>false,
                        };
                        let allowed=requested && ephemeral;
                        args.SetState(if allowed{COREWEBVIEW2_PERMISSION_STATE_ALLOW}else{COREWEBVIEW2_PERMISSION_STATE_DENY})?;
                        send(&permission,json!({"type":"permission","tabId":permission_tab,"kind":"multiple_automatic_downloads","allowed":allowed}));
                    }
                }
                Ok(())
            }));
            let mut registration=0;
            if core.add_PermissionRequested(&callback,&mut registration).is_ok(){
                if let Some(state)=c.downloads.lock().unwrap().get_mut(&tab){state.hooked=true;}
            }
        }
    }).map_err(|e|e.to_string())
}

#[cfg(windows)]
fn install_page_events(view: &Webview, c: &Arc<Connection>, tab: &str) -> Result<(), String> {
    use webview2_com::{take_pwstr, WebMessageReceivedEventHandler};
    use windows::core::PWSTR;
    let connection = c.clone();
    let tab = tab.to_string();
    view.with_webview(move |platform| unsafe {
        let Ok(core) = platform.controller().CoreWebView2() else { return; };
        let handler = WebMessageReceivedEventHandler::create(Box::new(move |_, args| {
            let Some(args) = args else { return Ok(()); };
            let mut raw = PWSTR::null();
            args.WebMessageAsJson(&mut raw)?;
            let raw = take_pwstr(raw);
            if raw.len() <= 512_000 {
                if let Ok(mut message) = serde_json::from_str::<Value>(&raw) {
                    // Wry's earlier handler reads string messages. Sending an object makes that
                    // handler fail before WebView2 reaches this listener, dropping every event.
                    if let Some(text)=message.as_str(){message=serde_json::from_str(text).unwrap_or(Value::Null);}
                    if let Some(event) = message.as_object_mut().and_then(|row|row.remove("neyviaBrowserEvent")) {
                        // Native main-frame sender, same event allowlist and pending-action checks as the IPC route.
                        // This grants no shell command, profile access or permission consent to a website.
                        if matches!(event["type"].as_str(),Some("projection"|"user_input")) {
                            let _ = accept_page_event(&connection, tab.clone(), event);
                        }
                    }
                }
            }
            Ok(())
        }));
        let mut registration = 0;
        if let Err(error)=core.add_WebMessageReceived(&handler, &mut registration){eprintln!("Native browser event channel could not attach: {}",error);}
    }).map_err(|e|e.to_string())
}

#[cfg(windows)]
fn evaluate_native(view: &Webview, c: &Arc<Connection>, a: &Value) -> Result<(), String> {
    use webview2_com::CallDevToolsProtocolMethodCompletedHandler;
    use windows::core::PCWSTR;
    let connection = c.clone();
    let action = a.clone();
    view.with_webview(move |platform| {
        let started = (|| -> Result<(), String> { unsafe {
            let mut request = action.clone();
            request["native"] = json!(true);
            let expression = if action["op"]=="action" {
                let method=if action["verifyNavigation"]==true {"verifyNavigation"}else{"perform"};
                format!("(async()=>{{const result=await window.__neyviaBrowser.{}({},true);return {{ok:result.ok,result,projection:window.__neyviaBrowser.snapshot()}};}})()",method,request)
            } else if action["op"]=="reader" {
                format!("window.__neyviaBrowser.reader({},true)",action["id"])
            } else {format!("({})({})",include_str!("../../src/grant_agent/browser_evaluate.js"),request)};
            let params = json!({"expression":expression,"awaitPromise":true,"returnByValue":true,"timeout":action["timeoutMs"].as_u64().unwrap_or(5000)}).to_string();
            let params: Vec<u16> = params.encode_utf16().chain(Some(0)).collect();
            let method: Vec<u16> = "Runtime.evaluate".encode_utf16().chain(Some(0)).collect();
            let reply_connection = connection.clone();
            let reply_action = action.clone();
            let callback = CallDevToolsProtocolMethodCompletedHandler::create(Box::new(move |status, raw| {
                let result = status.map_err(|e|e.to_string()).and_then(|_|serde_json::from_str::<Value>(&raw).map_err(|e|e.to_string()));
                match result {
                    Ok(value) if reply_action["op"]=="reader" && value["result"]["value"]["type"]=="reader" => {
                        let mut event=value["result"]["value"].clone();event["tabId"]=reply_action["tabId"].clone();
                        if let Some(id)=reply_action["id"].as_str(){reply_connection.pending.lock().unwrap().remove(id);}
                        send(&reply_connection,event);
                    },
                    Ok(value) if value["exceptionDetails"].is_null() && value["result"]["value"]["ok"].is_boolean() => {
                        let envelope=&value["result"]["value"];
                        let result=if reply_action["op"]=="action" {&envelope["result"]}else{envelope};
                        if reply_action["op"]=="action" {
                            send(&reply_connection,json!({"type":"projection","tabId":reply_action["tabId"],"projection":envelope["projection"]}));
                        }
                        if let Some(id)=reply_action["id"].as_str(){reply_connection.pending.lock().unwrap().remove(id);}
                        send(&reply_connection,json!({"type":"action","actionId":reply_action["id"],"tabId":reply_action["tabId"],"ok":result["ok"],"result":result,"error":result["message"]}));
                    },
                    _ if reply_action["op"]=="action" && reply_connection.pending.lock().unwrap().contains_key(reply_action["id"].as_str().unwrap_or("")) => {}, // Navigation may destroy the old document; its new document verifies the pending action.
                    _ => completion(&reply_connection,&reply_action,Err("Page-script evaluation failed or timed out; inspect the page before retrying".into())),
                }
                Ok(())
            }));
            platform.controller().CoreWebView2().map_err(|e|e.to_string())?.CallDevToolsProtocolMethod(PCWSTR(method.as_ptr()),PCWSTR(params.as_ptr()),&callback).map_err(|e|e.to_string())?;
            Ok(())
        }})();
        if let Err(error) = started { completion(&connection,&action,Err(error)); }
    }).map_err(|e|e.to_string())
}

#[cfg(windows)]
fn readback_native(view: &Webview, c: &Arc<Connection>, a: &Value) -> Result<(), String> {
    use webview2_com::ExecuteScriptCompletedHandler;
    use windows::core::PCWSTR;
    let c = c.clone();
    let a = a.clone();
    view.with_webview(move |platform| {
        let result = (|| -> Result<(), String> { unsafe {
            let script = if a["op"] == "vault.fill" || a["op"] == "vault.verify" {
                format!("({})({})", include_str!("../../src/grant_agent/browser_login.js"), a["credentials"])
            } else if a["op"] == "dom" {
                format!("window.__neyviaBrowser && window.__neyviaBrowser.dom({})",a)
            } else if a["op"] == "observe" {
                "window.__neyviaBrowser && window.__neyviaBrowser.snapshot()".to_string()
            } else if a["op"] == "marks" {
                // Paul's own marks on this page (plan 41 L4): an owner op, never an agent's.
                format!("window.__neyviaBrowser && window.__neyviaBrowser.marks ? window.__neyviaBrowser.marks({}) : null",a)
            } else if a["op"] == "annotate" {
                format!("(() => {{if(!window.__neyviaBrowser)return null;const result=window.__neyviaBrowser.annotate({});return {{ok:result.ok,result,projection:window.__neyviaBrowser.snapshot()}};}})()",a)
            } else {
                format!("(() => {{if(!window.__neyviaBrowser)return null;const result=window.__neyviaBrowser.perform({},true);return {{ok:result.ok,result,projection:window.__neyviaBrowser.snapshot()}};}})()", a)
            };
            let script: Vec<u16> = script.encode_utf16().chain(Some(0)).collect();
            let connection = c.clone();
            let action = a.clone();
            let callback = ExecuteScriptCompletedHandler::create(Box::new(move |status, raw| {
                let result = status.map_err(|e| e.to_string()).and_then(|_| serde_json::from_str::<Value>(&raw).map_err(|e| e.to_string()));
                match result {
                    Ok(value) if action["op"] == "observe" && value["elements"].is_array() && value["revision"].is_string() => {
                        send(&connection, json!({"type":"projection","actionId":action["id"],"tabId":action["tabId"],"projection":value}));
                    },
                    Ok(value) if (action["op"] == "action" || action["op"] == "annotate") && value["ok"] == true => {
                        send(&connection,json!({"type":"projection","tabId":action["tabId"],"projection":value["projection"]}));
                        completion(&connection,&action,Ok(value["result"].clone()));
                    },
                    Ok(value) if (action["op"] == "dom" || action["op"] == "marks" || action["op"] == "vault.fill" || action["op"] == "vault.verify") && value["ok"] == true => completion(&connection,&action,Ok(value)),
                    Ok(value) => completion(&connection,&action,Err(format!("Native page readback unavailable or refused: {}",value))),
                    Err(error) => completion(&connection,&action,Err(error)),
                }
                Ok(())
            }));
            platform.controller().CoreWebView2().map_err(|e| e.to_string())?.ExecuteScript(PCWSTR(script.as_ptr()),&callback).map_err(|e| e.to_string())?;
            Ok(())
        }})();
        if let Err(error) = result { completion(&c,&a,Err(error)); }
    }).map_err(|e| e.to_string())
}

#[cfg(windows)]
fn import_native(
    view: &Webview,
    c: &Arc<Connection>,
    a: &Value,
    url: &tauri::Url,
    state: Value,
) -> Result<(), String> {
    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    use windows::core::{Interface, PCWSTR};
    let c = c.clone();
    let a = a.clone();
    let url = url.to_string();
    view.with_webview(move |platform| {
        let result = (|| -> Result<Value, String> {
            unsafe {
                let core = platform
                    .controller()
                    .CoreWebView2()
                    .map_err(|e| e.to_string())?;
                let modern: ICoreWebView2_2 = core.cast().map_err(|e| e.to_string())?;
                let manager = modern.CookieManager().map_err(|e| e.to_string())?;
                for row in state["cookies"].as_array().into_iter().flatten() {
                    let wide = |key: &str| {
                        row[key]
                            .as_str()
                            .unwrap_or("")
                            .encode_utf16()
                            .chain(Some(0))
                            .collect::<Vec<_>>()
                    };
                    let name = wide("name");
                    let value = wide("value");
                    let domain = wide("domain");
                    let path = wide("path");
                    let cookie = manager
                        .CreateCookie(
                            PCWSTR(name.as_ptr()),
                            PCWSTR(value.as_ptr()),
                            PCWSTR(domain.as_ptr()),
                            PCWSTR(path.as_ptr()),
                        )
                        .map_err(|e| e.to_string())?;
                    cookie
                        .SetIsHttpOnly(row["httpOnly"] == true)
                        .map_err(|e| e.to_string())?;
                    cookie
                        .SetIsSecure(row["secure"] == true)
                        .map_err(|e| e.to_string())?;
                    let same = match row["sameSite"].as_str() {
                        Some("Strict") => COREWEBVIEW2_COOKIE_SAME_SITE_KIND_STRICT,
                        Some("Lax") => COREWEBVIEW2_COOKIE_SAME_SITE_KIND_LAX,
                        _ => COREWEBVIEW2_COOKIE_SAME_SITE_KIND_NONE,
                    };
                    cookie.SetSameSite(same).map_err(|e| e.to_string())?;
                    if let Some(expires) = row["expires"].as_f64().filter(|x| *x > 0.) {
                        cookie.SetExpires(expires).map_err(|e| e.to_string())?;
                    }
                    manager
                        .AddOrUpdateCookie(&cookie)
                        .map_err(|e| e.to_string())?;
                }
                let requested: Vec<_> = url.encode_utf16().chain(Some(0)).collect();
                core.Navigate(PCWSTR(requested.as_ptr()))
                    .map_err(|e| e.to_string())?;
                Ok(json!({"live":true,"engine":"WebView2","importedState":true}))
            }
        })();
        completion(&c, &a, result);
    })
    .map_err(|e| e.to_string())
}

/// Hand back (Search -> Obscura): the cookies this page's address would send, plus its origin's localStorage, so the
/// agent's engine continues signed in. Only the page's own site, never the whole profile; the result goes to the
/// service once and is never kept in receipts.
#[cfg(windows)]
fn export_native(view: &Webview, c: &Arc<Connection>, a: &Value) -> Result<(), String> {
    use webview2_com::{ExecuteScriptCompletedHandler, GetCookiesCompletedHandler, Microsoft::Web::WebView2::Win32::*};
    use windows::core::{Interface, PCWSTR, PWSTR, BOOL};
    let c = c.clone();
    let a = a.clone();
    view.with_webview(move |platform| {
        let result = (|| -> Result<(), String> { unsafe {
            let core = platform.controller().CoreWebView2().map_err(|e| e.to_string())?;
            let mut source = PWSTR::null();
            core.Source(&mut source).map_err(|e| e.to_string())?;
            let url = webview2_com::take_pwstr(source);
            if !(url.starts_with("https://") || url.starts_with("http://")) {
                return Err("Only a web page can be handed back".into());
            }
            let modern: ICoreWebView2_2 = core.cast().map_err(|e| e.to_string())?;
            let manager = modern.CookieManager().map_err(|e| e.to_string())?;
            let wide: Vec<u16> = url.encode_utf16().chain(Some(0)).collect();
            let connection = c.clone();
            let action = a.clone();
            let page = core.clone();
            let address = url.clone();
            let callback = GetCookiesCompletedHandler::create(Box::new(move |status, list| {
                let cookies = (|| -> Result<Vec<Value>, String> {
                    status.map_err(|e| e.to_string())?;
                    let list = list.ok_or("No cookie list")?;
                    let mut count = 0u32;
                    list.Count(&mut count).map_err(|e| e.to_string())?;
                    let mut rows = Vec::new();
                    for index in 0..count.min(400) {
                        let cookie = list.GetValueAtIndex(index).map_err(|e| e.to_string())?;
                        let text = |read: &dyn Fn(*mut PWSTR) -> windows::core::Result<()>| -> String {
                            let mut value = PWSTR::null();
                            if read(&mut value).is_ok() { webview2_com::take_pwstr(value) } else { String::new() }
                        };
                        let flag = |read: &dyn Fn(*mut BOOL) -> windows::core::Result<()>| -> bool {
                            let mut value = BOOL(0);
                            read(&mut value).is_ok() && value.as_bool()
                        };
                        let mut expires = 0f64;
                        let _ = cookie.Expires(&mut expires);
                        let mut same = COREWEBVIEW2_COOKIE_SAME_SITE_KIND_LAX;
                        let _ = cookie.SameSite(&mut same);
                        let session = flag(&|v| cookie.IsSession(v));
                        rows.push(json!({
                            "name": text(&|v| cookie.Name(v)), "value": text(&|v| cookie.Value(v)),
                            "domain": text(&|v| cookie.Domain(v)), "path": text(&|v| cookie.Path(v)),
                            "httpOnly": flag(&|v| cookie.IsHttpOnly(v)), "secure": flag(&|v| cookie.IsSecure(v)),
                            "sameSite": if same == COREWEBVIEW2_COOKIE_SAME_SITE_KIND_STRICT { "Strict" } else if same == COREWEBVIEW2_COOKIE_SAME_SITE_KIND_NONE { "None" } else { "Lax" },
                            "expires": if session || expires <= 0. { -1. } else { expires },
                        }));
                    }
                    Ok(rows)
                })();
                let cookies = match cookies { Ok(rows) => rows, Err(error) => { completion(&connection, &action, Err(error)); return Ok(()); } };
                let script: Vec<u16> = "(() => {const items=[];try{for(let i=0;i<localStorage.length&&i<500;i++){const name=localStorage.key(i);const value=localStorage.getItem(name)||'';if(value.length<=200000)items.push({name,value});}}catch(_){}return {origin:location.origin,localStorage:items};})()"
                    .encode_utf16().chain(Some(0)).collect();
                let done = connection.clone();
                let finished = action.clone();
                let url = address.clone();
                let storage = ExecuteScriptCompletedHandler::create(Box::new(move |status, raw| {
                    let origin = status.ok().and_then(|_| serde_json::from_str::<Value>(&raw).ok()).filter(|v| v["origin"].is_string());
                    completion(&done, &finished, Ok(json!({"url": url, "cookies": cookies, "origins": origin.map(|v| vec![v]).unwrap_or_default()})));
                    Ok(())
                }));
                if let Err(error) = page.ExecuteScript(PCWSTR(script.as_ptr()), &storage) {
                    completion(&connection, &action, Err(error.to_string()));
                }
                Ok(())
            }));
            manager.GetCookies(PCWSTR(wide.as_ptr()), &callback).map_err(|e| e.to_string())?;
            Ok(())
        }})();
        if let Err(error) = result { completion(&c, &a, Err(error)); }
    }).map_err(|e| e.to_string())
}

#[cfg(windows)]
fn capture_native(view: &Webview, c: &Arc<Connection>, a: &Value) -> Result<(), String> {
    use webview2_com::{
        CapturePreviewCompletedHandler,
        Microsoft::Web::WebView2::Win32::COREWEBVIEW2_CAPTURE_PREVIEW_IMAGE_FORMAT_PNG,
    };
    use windows::{
        core::PCWSTR,
        Win32::{
            System::Com::{STGC_DEFAULT, STGM_CREATE, STGM_WRITE},
            UI::Shell::SHCreateStreamOnFileEx,
        },
    };
    let path = PathBuf::from(a["path"].as_str().ok_or("Missing owned capture path")?);
    if !path.is_absolute()
        || path.extension().and_then(|x| x.to_str()) != Some("png")
        || path.exists()
    {
        return Err("Capture needs a new absolute PNG path".into());
    }
    std::fs::create_dir_all(path.parent().ok_or("Capture directory missing")?)
        .map_err(|e| e.to_string())?;
    let c = c.clone();
    let a = a.clone();
    view.with_webview(move|platform|{
        let result=(||->Result<(),String>{unsafe{
            let filename:Vec<_>=path.to_string_lossy().encode_utf16().chain(Some(0)).collect();
            let stream=SHCreateStreamOnFileEx(PCWSTR(filename.as_ptr()),STGM_CREATE.0|STGM_WRITE.0,0,true,None).map_err(|e|e.to_string())?;
            let kept=stream.clone();let callback_connection=c.clone();let action=a.clone();let target=path.clone();
            let callback=CapturePreviewCompletedHandler::create(Box::new(move|status|{
                let result=status.and_then(|_|kept.Commit(STGC_DEFAULT)).map_err(|e|e.to_string()).and_then(|_|{
                    std::fs::metadata(&target).map(|m|json!({"path":target.to_string_lossy(),"bytes":m.len(),"format":"png","engine":"WebView2"})).map_err(|e|e.to_string())
                });completion(&callback_connection,&action,result);Ok(())
            }));
            platform.controller().CoreWebView2().map_err(|e|e.to_string())?.CapturePreview(COREWEBVIEW2_CAPTURE_PREVIEW_IMAGE_FORMAT_PNG,&stream,&callback).map_err(|e|e.to_string())?;Ok(())
        }})();
        if let Err(error)=result{completion(&c,&a,Err(error));}
    }).map_err(|e|e.to_string())
}

// ---------------------------------------------------------------- shared engine, shield, sleep (Search port, 11 Nov)

/// Where a tab opens in the shared engine: the user data folder every profile lives in and this tab's WebView2 profile
/// name. A private tab's profile is `private-<tabId>` (InPrivate, gone when it closes); a normal profile never starts so.
#[cfg(windows)]
fn shared_target(a: &Value, tab: &str) -> Result<Option<(PathBuf, String)>, String> {
    let (Some(root), Some(name)) = (a["engineRoot"].as_str(), a["engineProfile"].as_str()) else { return Ok(None) };
    let root = PathBuf::from(root);
    if !root.is_absolute() || root.components().any(|x| matches!(x, std::path::Component::ParentDir)) {
        return Err("The shared engine folder must be an absolute owned directory".into());
    }
    let shaped = !name.is_empty() && name.len() <= 64 && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_');
    let private_name = format!("private-{}", tab);
    let fits = if a["private"] == true { name == private_name } else { !name.starts_with("private-") };
    if !shaped || !fits {
        return Err("Invalid shared engine profile name".into());
    }
    no_links(&root)?;
    Ok(Some((root, name.to_string())))
}

#[cfg(windows)]
thread_local! {
    // COM objects stay on the UI thread that made them; one environment per shared user data folder.
    static SHARED_ENVIRONMENTS: std::cell::RefCell<HashMap<PathBuf, webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2Environment>> = std::cell::RefCell::new(HashMap::new());
}

/// How the browser's own tabs start WebView2 (Windows only). wry's default for an app's own pages also switches off
/// SmartScreen, Microsoft's warning for phishing and malware pages; these tabs open any site, so they keep it.
const ENGINE_OPTIONS: &str = "--disable-features=msWebOOUI,msPdfOOUI";

/// The one WebView2 environment (one browser process set) every browser profile shares.
#[cfg(windows)]
fn shared_environment(root: &std::path::Path) -> Result<webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2Environment, String> {
    use webview2_com::{CoreWebView2EnvironmentOptions, CreateCoreWebView2EnvironmentCompletedHandler, Microsoft::Web::WebView2::Win32::*};
    use windows::core::{HSTRING, PCWSTR};
    if let Some(environment) = SHARED_ENVIRONMENTS.with(|rows| rows.borrow().get(root).cloned()) {
        return Ok(environment);
    }
    let (tx, rx) = std::sync::mpsc::channel();
    let options = CoreWebView2EnvironmentOptions::default();
    unsafe {
        options.set_additional_browser_arguments(ENGINE_OPTIONS.to_string());
        CreateCoreWebView2EnvironmentWithOptions(
            PCWSTR::null(),
            &HSTRING::from(root.as_os_str()),
            &ICoreWebView2EnvironmentOptions::from(options),
            &CreateCoreWebView2EnvironmentCompletedHandler::create(Box::new(move |status, environment| {
                let result = status.and_then(|_| environment.ok_or_else(|| windows::core::Error::from(windows::Win32::Foundation::E_POINTER)));
                let _ = tx.send(result);
                Ok(())
            })),
        ).map_err(|e| e.to_string())?;
    }
    let environment = webview2_com::wait_with_pump(rx).map_err(|e| format!("{:?}", e))?.map_err(|e| e.to_string())?;
    SHARED_ENVIRONMENTS.with(|rows| rows.borrow_mut().insert(root.to_path_buf(), environment.clone()));
    Ok(environment)
}

/// Whether the shield acts for this tab on `host`: on, and the site not allowed.
fn shield_on(c: &Connection, tab: &str, host: &str) -> bool {
    let config = c.shields.lock().unwrap().get(tab).cloned().unwrap_or(Value::Null);
    config["enabled"].as_bool().unwrap_or(true)
        && !config["allowSites"].as_array().map(|rows| rows.iter().any(|x| x.as_str() == Some(host))).unwrap_or(false)
}

/// Third parties whose only job is to watch or to sell (Search, Shield.swift `unwanted`, MIT, Copyright (c) 2026 Office
/// Commun). A site's own requests are never blocked: a request is blocked only when the page is not that site itself.
#[cfg_attr(not(windows), allow(dead_code))] // request filtering and capture are WebView2-only
const SHIELD_HOSTS: [&str; 44] = [
    "doubleclick.net", "googlesyndication.com", "googleadservices.com",
    "googletagservices.com", "google-analytics.com", "googletagmanager.com",
    "adservice.google.com", "amazon-adsystem.com", "adnxs.com", "adsrvr.org",
    "criteo.com", "criteo.net", "taboola.com", "outbrain.com",
    "rubiconproject.com", "pubmatic.com", "openx.net", "casalemedia.com",
    "smartadserver.com", "sharethrough.com", "indexww.com", "bidswitch.net",
    "33across.com", "teads.tv", "moatads.com", "adroll.com",
    "scorecardresearch.com", "quantserve.com", "chartbeat.com",
    "hotjar.com", "mouseflow.com", "fullstory.com", "clarity.ms",
    "mixpanel.com", "amplitude.com", "segment.com", "segment.io",
    "branch.io", "appsflyer.com", "adjust.com", "analytics.tiktok.com",
    "connect.facebook.net", "ads-twitter.com", "analytics.twitter.com",
];
/// Where YouTube's player reports and fetches ads, never the video (Search, YouTubeAds.swift `paths`, MIT).
#[cfg_attr(not(windows), allow(dead_code))] // request filtering and capture are WebView2-only
const YOUTUBE_AD_PATHS: [&str; 6] = ["/api/stats/ads", "/pagead/", "/ptracking", "/get_midroll_info", "/youtubei/v1/player/ad_break", "/pcs/activeview"];

fn under(host: &str, rule: &str) -> bool {
    host == rule || host.ends_with(&format!(".{}", rule))
}

/// Whether tracking parameters are taken out of links to this site in this tab.
fn cleans_links(c: &Connection, tab: &str, host: &str) -> bool {
    !c.automation.lock().unwrap().contains(tab) && shield_on(c, tab, host)
}
/// Where the page itself cleans the link that is clicked: on_navigation cannot tell a link from a form there.
const CLEANS_CLICKED_LINKS: bool = cfg!(not(target_os = "macos"));
fn tell_shield(c: &Connection, tab: &str, host: &str) -> String {
    format!("window.__neyviaShield && window.__neyviaShield({},{})", shield_on(c, tab, host), CLEANS_CLICKED_LINKS && cleans_links(c, tab, host))
}
/// An address the person opened, or that opens in a tab of its own: no form is sent with it, so it can be cleaned.
fn plain_visit(c: &Connection, tab: &str, url: tauri::Url) -> tauri::Url {
    let mut tries = c.tries.lock().unwrap();
    let tries = tries.entry(tab.to_string()).or_default();
    *tries = Tries::default();
    match clean_link(&url) {
        Some((clean, removed)) if cleans_links(c, tab, url.host_str().unwrap_or("")) && tries.without(&clean) => {
            send(c, json!({"type":"shield_clean","tabId":tab,"removed":removed,"url":clean.as_str()}));
            clean
        }
        _ => url,
    }
}
/// Some sites insist on their tracking parameters: they send the page back to the address with them, again and again.
/// So a site gets one try without them on the way to a page, and then the address as it is, as in any other browser.
/// A page may also send itself back for them once it is there, over other pages too: each address gets one try as well.
#[derive(Default)]
struct Tries {
    /// The sites that had their try on the way to the page that is not there yet.
    sites: Vec<String>,
    /// The newest addresses that had their try since somebody opened an address in this tab.
    pages: VecDeque<String>,
}
#[cfg_attr(not(target_os = "macos"), allow(dead_code))] // elsewhere only the first address of a visit is cleaned
impl Tries {
    /// Whether the page may be tried at this address, which lost its parameters. That was its try.
    fn without(&mut self, clean: &tauri::Url) -> bool {
        let site = clean.host_str().unwrap_or("");
        // Many sites that send the page on to each other are a loop too. Left alone, it ends as in any other browser.
        let first = self.sites.len() < 5 && !self.sites.iter().any(|tried| tried == site) && !self.pages.iter().any(|tried| tried == page_of(clean));
        if first {
            self.sites.push(site.into());
            if self.pages.len() == 100 { self.pages.pop_front(); }
            self.pages.push_back(page_of(clean).into());
        }
        first
    }
    /// The way ended, with a page or without.
    fn ended(&mut self) { self.sites.clear(); }
}
fn page_of(url: &tauri::Url) -> &str {
    url.as_str().split('#').next().unwrap_or("")
}
/// Whether a request from a page on `site` is blocked: a listed tracker or ad host that is a third party there, an
/// owner-configured host, or one of YouTube's ad paths (and Google's ad SDK only on YouTube's own pages).
#[cfg_attr(not(windows), allow(dead_code))] // request filtering and capture are WebView2-only
fn shield_blocks(site: &str, request: &tauri::Url, extra: &[&str]) -> bool {
    let host = request.host_str().unwrap_or("");
    if extra.iter().any(|rule| under(host, rule)) {
        return true;
    }
    if SHIELD_HOSTS.iter().any(|rule| under(host, rule) && !under(site, rule)) {
        return true;
    }
    let on_youtube = under(site, "youtube.com") || under(site, "youtube-nocookie.com");
    if under(host, "youtube.com") {
        let path = request.path();
        if YOUTUBE_AD_PATHS.iter().any(|prefix| path.starts_with(prefix)) {
            return true;
        }
        if path.starts_with("/api/stats/qoe") && request.query().map(|q| q.contains("adformat=")).unwrap_or(false) {
            return true;
        }
    }
    on_youtube && ((under(host, "google.com") && request.path().starts_with("/pagead/")) || host == "imasdk.googleapis.com")
}

/// The address without the parameters that only say where a click came from (Search, CleanLink.swift, MIT, Copyright
/// (c) 2026 Office Commun): every utm_*, the click IDs, and `si` on YouTube and Spotify. A signed address is left as
/// it is; the other parameters keep their order and encoding, and the fragment stays. -> (clean URL, parameters removed)
const TRACKING: [&str; 15] = ["fbclid", "gclid", "dclid", "gbraid", "wbraid", "msclkid", "yclid", "twclid", "ttclid", "mc_eid", "igshid", "igsh", "_hsenc", "_hsmi", "mkt_tok"];
const SIGNATURES: [&str; 4] = ["x-amz-signature", "x-goog-signature", "signature", "sig"];
fn clean_link(url: &tauri::Url) -> Option<(tauri::Url, usize)> {
    if !matches!(url.scheme(), "http" | "https") {
        return None;
    }
    let query = url.query().filter(|q| !q.is_empty())?;
    let host = url.host_str().unwrap_or("").to_ascii_lowercase();
    let pieces: Vec<&str> = query.split('&').collect();
    let name_of = |piece: &str| {
        let raw = piece.split('=').next().unwrap_or("").replace('+', " ");
        percent_decode(&raw).to_lowercase()
    };
    let names: Vec<String> = pieces.iter().map(|piece| name_of(piece)).collect();
    if names.iter().any(|name| SIGNATURES.contains(&name.as_str())) {
        return None;
    }
    let tracks = |name: &str| name.starts_with("utm_") || TRACKING.contains(&name)
        || (name == "si" && ["youtube.com", "youtu.be", "spotify.com"].iter().any(|site| under(&host, site)));
    let kept: Vec<&str> = pieces.iter().zip(&names).filter(|(_, name)| !tracks(name)).map(|(piece, _)| *piece).collect();
    if kept.len() == pieces.len() {
        return None;
    }
    let mut clean = url.clone();
    let joined = kept.join("&");
    clean.set_query(if kept.is_empty() { None } else { Some(&joined) });
    Some((clean, pieces.len() - kept.len()))
}

fn percent_decode(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let Ok(value) = u8::from_str_radix(&text[i + 1..i + 3], 16) {
                out.push(value);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// Forget a tab's native page and everything held for it, keeping the tab itself (sleep).
fn discard(c: &Connection, view: &Webview, tab: &str) {
    #[cfg(windows)]
    deny_permissions(c, Some(tab), "Tab went to sleep", false);
    let _ = view.close();
    c.tabs.lock().unwrap().remove(&tab_label(tab));
    c.downloads.lock().unwrap().remove(tab);
    c.navigation_epochs.lock().unwrap().remove(tab);
    c.frozen.lock().unwrap().remove(tab);
    c.tries.lock().unwrap().remove(tab);
    c.shown.lock().unwrap().remove(tab);
}

/// What the page says before it sleeps: where it is scrolled, and whether it holds text Paul typed and has not sent
/// (Search, Forms.swift `unsaved`: a changed non-empty text field or textarea, or a contenteditable he typed in).
const SLEEP_SCRIPT: &str = r#"(() => {
  const typed = window.__neyviaBrowser && window.__neyviaBrowser.unsaved ? window.__neyviaBrowser.unsaved() : false;
  const fields = [...document.querySelectorAll('textarea,input')].some(e => {
    if (e.tagName === 'TEXTAREA') return e.value.trim() !== '' && e.value !== e.defaultValue;
    return ['text','email','url','tel','number'].includes((e.type || 'text').toLowerCase()) && e.value.trim() !== '' && e.value !== e.defaultValue;
  });
  return {url: location.href, x: scrollX, y: scrollY, unsaved: Boolean(typed || fields)};
})()"#;

/// Why a page stays awake after it was asked: it holds typed words, or it gave no answer and may hold some (no reason named).
#[cfg(any(windows, test))]
fn stays_awake(said: &Value) -> Option<Value> {
    match said["unsaved"].as_bool() {
        Some(false) => None,
        Some(true) => Some(json!("unsaved_input")),
        None => Some(Value::Null),
    }
}

/// Off Windows the page is asked the same before it goes, without a last picture. It answers in plain text only (see
/// PAGE_EVENTS: a number a page made up would end the app), and a page that does not answer stays awake.
#[cfg(not(windows))]
fn sleep_page(app: &AppHandle, view: &Webview, c: &Arc<Connection>, a: &Value) -> Result<(), String> {
    let (app, kept, c, a) = (app.clone(), view.clone(), c.clone(), a.clone());
    let ask = format!("(() => {{const said={};return (said.unsaved?'typed ':'done ')+(+said.x||0)+' '+(+said.y||0)+' '+said.url;}})()", SLEEP_SCRIPT);
    view.eval_with_callback(ask, move |raw| {
        let text = serde_json::from_str::<String>(&raw).unwrap_or_default();
        let said: Vec<&str> = text.splitn(4, ' ').collect();
        if said.len() < 4 || said[0] != "done" {
            let reason = if said[0] == "typed" { json!("unsaved_input") } else { Value::Null };
            completion(&c, &a, Ok(json!({"slept":false,"reason":reason})));
            return;
        }
        let at = |i: usize| said[i].parse::<f64>().ok().filter(|n| n.is_finite()).unwrap_or(0.);
        let scroll = json!({"url":said[3],"x":at(1),"y":at(2)});
        let (main, kept, c, a) = (app.clone(), kept.clone(), c.clone(), a.clone());
        // Later, not from inside the page's own answer: closing it here would free the page that is still speaking.
        std::thread::spawn(move || main.run_on_main_thread(move || {
            discard(&c, &kept, a["tabId"].as_str().unwrap_or(""));
            completion(&c, &a, Ok(json!({"slept":true,"scroll":scroll,"frame":null})));
        }));
    }).map_err(|e| e.to_string())
}

#[cfg(windows)]
fn sleep_native(view: &Webview, c: &Arc<Connection>, a: &Value) -> Result<(), String> {
    use webview2_com::{CapturePreviewCompletedHandler, ExecuteScriptCompletedHandler, Microsoft::Web::WebView2::Win32::*};
    use windows::{core::PCWSTR, Win32::{System::Com::{STGC_DEFAULT, STGM_CREATE, STGM_WRITE}, UI::Shell::SHCreateStreamOnFileEx}};
    let frame = a["framePath"].as_str().map(PathBuf::from);
    if let Some(path) = &frame {
        if !path.is_absolute() || path.extension().and_then(|x| x.to_str()) != Some("jpg")
            || path.parent().and_then(|x| x.file_name()).and_then(|x| x.to_str()) != Some("frames") {
            return Err("A sleep picture needs an absolute .jpg path in the browser's frames folder".into());
        }
        std::fs::create_dir_all(path.parent().unwrap()).map_err(|e| e.to_string())?;
    }
    let c = c.clone();
    let a = a.clone();
    let kept = view.clone();
    let id = a["tabId"].as_str().unwrap_or("").to_string();
    if c.frozen.lock().unwrap().remove(&id) {
        // A frozen page cannot say anything, so it runs again while it is asked. If it stays awake it is frozen again later.
        let _ = freeze_native(view, &c, &id, false);
        send(&c, json!({"type":"frozen","tabId":id,"frozen":false}));
    }
    view.with_webview(move |platform| {
        let failure = (c.clone(), a.clone());
        let result = (|| -> Result<(), String> { unsafe {
            let core = platform.controller().CoreWebView2().map_err(|e| e.to_string())?;
            let page = core.clone();
            let script: Vec<u16> = SLEEP_SCRIPT.encode_utf16().chain(Some(0)).collect();
            let callback = ExecuteScriptCompletedHandler::create(Box::new(move |status, raw| {
                let said = status.ok().and_then(|_| serde_json::from_str::<Value>(&raw).ok()).unwrap_or(Value::Null);
                if let Some(reason) = stays_awake(&said) {
                    completion(&c, &a, Ok(json!({"slept":false,"reason":reason})));
                    return Ok(());
                }
                let scroll = if said["url"].is_string() { json!({"url":said["url"],"x":said["x"],"y":said["y"]}) } else { Value::Null };
                let tab = a["tabId"].as_str().unwrap_or("").to_string();
                // Called once: by the capture's handler, or right here when the capture can't start.
                type Finish = std::rc::Rc<std::cell::RefCell<Option<Box<dyn FnOnce(Option<String>)>>>>;
                let finish: Finish = std::rc::Rc::new(std::cell::RefCell::new(Some(Box::new(move |picture: Option<String>| {
                    discard(&c, &kept, &tab);
                    completion(&c, &a, Ok(json!({"slept":true,"scroll":scroll,"frame":picture})));
                }))));
                let run = |finish: &Finish, picture: Option<String>| { if let Some(f) = finish.borrow_mut().take() { f(picture) } };
                let Some(path) = frame else { run(&finish, None); return Ok(()); };
                let wide: Vec<u16> = path.to_string_lossy().encode_utf16().chain(Some(0)).collect();
                let stream = match SHCreateStreamOnFileEx(PCWSTR(wide.as_ptr()), STGM_CREATE.0 | STGM_WRITE.0, 0, true, None) {
                    Ok(stream) => stream,
                    Err(_) => { run(&finish, None); return Ok(()); }
                };
                let written = stream.clone();
                let target = path.to_string_lossy().to_string();
                let later = finish.clone();
                let captured = CapturePreviewCompletedHandler::create(Box::new(move |status| {
                    let saved = status.and_then(|_| written.Commit(STGC_DEFAULT)).is_ok();
                    if let Some(f) = later.borrow_mut().take() { f(saved.then_some(target)) }
                    Ok(())
                }));
                if page.CapturePreview(COREWEBVIEW2_CAPTURE_PREVIEW_IMAGE_FORMAT_JPEG, &stream, &captured).is_err() {
                    run(&finish, None);
                }
                Ok(())
            }));
            core.ExecuteScript(PCWSTR(script.as_ptr()), &callback).map_err(|e| e.to_string())?;
            Ok(())
        }})();
        if let Err(error) = result { completion(&failure.0, &failure.1, Err(error)); }
    }).map_err(|e| e.to_string())
}

/// Freeze a hidden page (TrySuspend, low memory target) or give it back its normal memory when it shows again.
#[cfg(windows)]
fn freeze_native(view: &Webview, c: &Arc<Connection>, tab: &str, freeze: bool) -> Result<(), String> {
    use webview2_com::{Microsoft::Web::WebView2::Win32::*, TrySuspendCompletedHandler};
    use windows::core::Interface;
    let c = c.clone();
    let tab = tab.to_string();
    view.with_webview(move |platform| unsafe {
        let Ok(core) = platform.controller().CoreWebView2() else { return };
        if let Ok(memory) = core.cast::<ICoreWebView2_19>() {
            let _ = memory.SetMemoryUsageTargetLevel(if freeze { COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL_LOW } else { COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL_NORMAL });
        }
        if let Ok(suspend) = core.cast::<ICoreWebView2_3>() {
            if freeze {
                let report = c.clone();
                let row = tab.clone();
                let done = TrySuspendCompletedHandler::create(Box::new(move |status, suspended| {
                    send(&report, json!({"type":"frozen","tabId":row,"frozen":status.is_ok() && suspended}));
                    Ok(())
                }));
                let _ = suspend.TrySuspend(&done);
            } else {
                let _ = suspend.Resume();
            }
        }
    }).map_err(|e| e.to_string())
}

#[cfg(windows)]
fn mute_native(view: &Webview, muted: bool) -> Result<(), String> {
    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    use windows::core::Interface;
    view.with_webview(move |platform| unsafe {
        if let Ok(sound) = platform.controller().CoreWebView2().and_then(|core| core.cast::<ICoreWebView2_8>()) {
            let _ = sound.SetIsMuted(muted);
        }
    }).map_err(|e| e.to_string())
}

/// Private memory of one process in bytes (0 when it can't be read).
#[cfg(windows)]
fn private_bytes(pid: u32) -> u64 {
    use windows::Win32::{Foundation::CloseHandle, System::{ProcessStatus::{K32GetProcessMemoryInfo, PROCESS_MEMORY_COUNTERS, PROCESS_MEMORY_COUNTERS_EX}, Threading::{OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION}}};
    unsafe {
        let Ok(handle) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else { return 0 };
        let mut counters = PROCESS_MEMORY_COUNTERS_EX::default();
        let read = K32GetProcessMemoryInfo(handle, &mut counters as *mut PROCESS_MEMORY_COUNTERS_EX as *mut PROCESS_MEMORY_COUNTERS, std::mem::size_of::<PROCESS_MEMORY_COUNTERS_EX>() as u32).as_bool();
        let _ = CloseHandle(handle);
        if read { counters.PrivateUsage as u64 } else { 0 }
    }
}

/// What Neyvia's own WebView2 costs right now, measured: every engine (environment) behind every webview of the app
/// (the window and each tab), its processes by kind (ICoreWebView2Environment8::GetProcessInfos) and each process's
/// private memory (GetProcessMemoryInfo PrivateUsage).
#[cfg(windows)]
fn footprint_native(app: &AppHandle, c: &Arc<Connection>, a: &Value) -> Result<(), String> {
    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    use windows::core::Interface;
    struct Tally { remaining: usize, processes: HashMap<u32, (String, u32)>, webviews: HashMap<u32, Vec<String>>, failures: Vec<String> }
    let views: Vec<Webview> = app.webviews().into_values().collect();
    if views.is_empty() {
        return Err("No webview is open".into());
    }
    let tally = Arc::new(Mutex::new(Tally { remaining: views.len(), processes: HashMap::new(), webviews: HashMap::new(), failures: Vec::new() }));
    let done = {
        let c = c.clone();
        let a = a.clone();
        Arc::new(move |tally: &mut Tally| {
            tally.remaining -= 1;
            if tally.remaining > 0 { return; }
            let mut kinds: HashMap<String, (u32, u64)> = HashMap::new();
            let mut engines: HashMap<u32, (u32, u64)> = HashMap::new();
            let mut total = 0u64;
            for (pid, (kind, engine)) in &tally.processes {
                let bytes = private_bytes(*pid);
                total += bytes;
                let row = kinds.entry(kind.clone()).or_default(); row.0 += 1; row.1 += bytes;
                let row = engines.entry(*engine).or_default(); row.0 += 1; row.1 += bytes;
            }
            let engines: Vec<Value> = engines.iter().map(|(browser, (count, bytes))| json!({"browserPid":browser,"processes":count,"privateBytes":bytes,
                "webviews":tally.webviews.get(browser).cloned().unwrap_or_default()})).collect();
            completion(&c, &a, Ok(json!({"measuredBy":"ICoreWebView2Environment8.GetProcessInfos + GetProcessMemoryInfo.PrivateUsage",
                "engines":engines.len(),"processes":tally.processes.len(),"privateBytes":total,
                "byKind":kinds.iter().map(|(kind,(count,bytes))|(kind.clone(),json!({"processes":count,"privateBytes":bytes}))).collect::<serde_json::Map<_,_>>(),
                "byEngine":engines,"failures":tally.failures})));
        })
    };
    for view in views {
        let label = view.label().to_string();
        let row = tally.clone();
        let finish = done.clone();
        let scheduled = view.with_webview(move |platform| {
            let read = (|| -> Result<Vec<(u32, String)>, String> { unsafe {
                let environment: ICoreWebView2Environment8 = platform.environment().cast().map_err(|e| e.to_string())?;
                let list = environment.GetProcessInfos().map_err(|e| e.to_string())?;
                let mut count = 0u32;
                list.Count(&mut count).map_err(|e| e.to_string())?;
                let mut out = Vec::new();
                for index in 0..count {
                    let info = list.GetValueAtIndex(index).map_err(|e| e.to_string())?;
                    let mut pid = 0i32;
                    info.ProcessId(&mut pid).map_err(|e| e.to_string())?;
                    let mut kind = COREWEBVIEW2_PROCESS_KIND::default();
                    info.Kind(&mut kind).map_err(|e| e.to_string())?;
                    let name = match kind {
                        COREWEBVIEW2_PROCESS_KIND_BROWSER => "browser", COREWEBVIEW2_PROCESS_KIND_RENDERER => "renderer",
                        COREWEBVIEW2_PROCESS_KIND_GPU => "gpu", COREWEBVIEW2_PROCESS_KIND_UTILITY => "utility",
                        _ => "other",
                    };
                    out.push((pid as u32, name.to_string()));
                }
                Ok(out)
            }})();
            let mut tally = row.lock().unwrap();
            match read {
                Ok(rows) => {
                    let browser = rows.iter().find(|(_, kind)| kind == "browser").map(|(pid, _)| *pid).unwrap_or(0);
                    tally.webviews.entry(browser).or_default().push(label.clone());
                    for (pid, kind) in rows { tally.processes.insert(pid, (kind, browser)); }
                }
                Err(error) => tally.failures.push(format!("{}: {}", label, error)),
            }
            finish(&mut tally);
        });
        if let Err(error) = scheduled {
            let mut tally = tally.lock().unwrap();
            tally.failures.push(error.to_string());
            done(&mut tally);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_profile_but_the_first_has_a_store_of_its_own_that_stays_the_same() {
        assert_eq!(profile_store("default"), None);
        let work = profile_store("profile-0123456789abcdef0123").unwrap();
        assert_eq!(Some(work), profile_store("profile-0123456789abcdef0123"));
        assert_ne!(Some(work), profile_store("profile-0123456789abcdef0124"));
        // The published value for "a": a change here would sign people out of every extra profile.
        assert_eq!(profile_store("a").unwrap(), 0xd228cb696f1a8caf78912b704e4a8964_u128.to_be_bytes());
    }

    #[test]
    fn a_page_sleeps_only_after_it_said_that_it_holds_no_typed_words() {
        assert_eq!(stays_awake(&json!({"url":"https://a.test/","x":0,"y":0,"unsaved":false})), None);
        assert_eq!(stays_awake(&json!({"unsaved":true})), Some(json!("unsaved_input")));
        for silent in [Value::Null, json!({}), json!({"unsaved":null}), json!("no")] {
            assert_eq!(stays_awake(&silent), Some(Value::Null));
        }
    }

    #[test]
    fn a_step_is_either_offered_or_refused() {
        assert!(CAPABILITIES.iter().all(|step| !UNSUPPORTED.contains(step)));
        assert!(cfg!(windows) != UNSUPPORTED.contains(&"capture"));
    }

    #[test]
    fn a_file_that_ended_is_known_by_its_address_where_the_system_names_no_path() {
        let (a, b) = (PathBuf::from("/downloads/1-a.pdf"), PathBuf::from("/downloads/2-a.pdf"));
        let mut state = DownloadState::default();
        state.files = vec![("https://a.example/a.pdf".into(), Some(a.clone())), ("https://a.example/a.pdf".into(), None)];
        // The page asked for the same file twice: the second one was refused, and that is not the end of the first.
        assert_eq!(state.ended("https://a.example/a.pdf", None, false), None);
        assert_eq!(state.ended("https://other.example/", None, true), None);
        assert_eq!(state.ended("https://a.example/a.pdf", None, true), Some(a.clone()));
        state.files = vec![("https://a.example/a.pdf".into(), Some(a)), ("https://a.example/a.pdf".into(), Some(b.clone()))];
        assert_eq!(state.ended("https://a.example/a.pdf", Some(b.clone()), true), Some(b.clone())); // Windows names it
        assert_eq!(state.files.len(), 1);
        assert_eq!(state.ended("https://a.example/a.pdf", Some(b.clone()), true), Some(b)); // and is believed
    }

    #[test]
    fn a_downloaded_file_keeps_its_name_in_any_alphabet() {
        assert_eq!(download_name("報告.pdf"), "報告.pdf");
        assert_eq!(download_name("Größe_2.tar.gz"), "Größe_2.tar.gz");
        assert_eq!(download_name("हिन्दी.pdf"), "हिन्दी.pdf");
        assert_eq!(download_name("e\u{301}t\u{e9}.txt"), "e\u{301}t\u{e9}.txt"); // a Mac may write the accent apart
        assert_eq!(download_name("photo\u{202e}gpj\u{200b} .exe"), "photogpj.exe");
        assert_eq!(download_name("../..\\a:b?.exe"), "....ab.exe");
        assert_eq!(download_name(""), "");
        let long = download_name(&format!("{}.pdf", "報".repeat(200)));
        assert!(long.ends_with("報.pdf") && long.len() <= 255 - 37, "{}", long.len());
    }

    #[test]
    fn no_website_opens_neyvias_own_window() {
        for own in ["http://tauri.localhost/", "https://TAURI.localhost/control", "http://tauri.localhost.:80/", "http://ipc.localhost/x", "http://tauri.localhost:8080/"] {
            assert!(own_window(&tauri::Url::parse(own).unwrap()), "{own}");
            assert!(website(&json!(own)).is_err(), "{own}");
        }
        for other in ["http://localhost:5173/", "https://example.com/?a=http://tauri.localhost/", "http://tauri.localhost.example/"] {
            assert!(website(&json!(other)).is_ok(), "{other}");
        }
        assert!(website(&json!("file:///etc/passwd")).is_err() && website(&Value::Null).is_err());
    }

    #[test]
    fn with_local_only_on_only_addresses_on_this_computer_open() {
        let away = |address: &str| leaves(&tauri::Url::parse(address).unwrap());
        assert!(!away("https://example.com/")); // off: as before
        LOCAL_ONLY.store(true, Ordering::Relaxed);
        let (internet, here) = (["https://example.com/", "http://localhost.example/", "http://192.168.1.4/", "http://[2001:db8::1]/", "wss://example.com/x", "http://127.0.0.1.nip.io/", "http://0.0.0.0/"].map(away),
            ["http://localhost:5173/", "http://app.localhost./", "http://127.0.0.1:8080/a", "http://127.1/", "http://[::1]:3000/", "http://[::ffff:127.0.0.1]/", "ws://localhost/x", "about:blank", "data:text/html,x"].map(away));
        LOCAL_ONLY.store(false, Ordering::Relaxed);
        assert_eq!((internet, here), ([true; 7], [false; 9]));
    }

    fn connection() -> (Connection, std::sync::mpsc::Receiver<Value>) {
        let (sender, news) = std::sync::mpsc::channel();
        (Connection { token: String::new(), endpoint: String::new(), stop: AtomicBool::new(false), sender, tabs: Default::default(), pending: Default::default(),
            shields: Default::default(), private_profiles: Default::default(), permissions: Default::default(), navigation_epochs: Default::default(),
            downloads: Default::default(), automation: Default::default(), frozen: Default::default(), #[cfg(windows)] clicks: Default::default(),
            tries: Default::default(), #[cfg(any(windows, target_os = "macos"))] clicked: Default::default(), shown: Default::default() }, news)
    }

    #[test]
    fn an_opened_address_is_cleaned_except_for_an_agent_or_a_site_the_person_allowed() {
        let (c, news) = connection();
        let opened = |tab: &str| plain_visit(&c, tab, tauri::Url::parse("https://a.example/x?utm_source=letter&id=1").unwrap()).to_string();
        c.shields.lock().unwrap().insert("allowed".into(), json!({"enabled": true, "allowSites": ["a.example"]}));
        c.automation.lock().unwrap().insert("agents".into());
        assert_eq!(opened("mine"), "https://a.example/x?id=1");
        assert_eq!(news.try_recv().unwrap()["removed"], 1);
        for kept in ["allowed", "agents"] {
            assert_eq!(opened(kept), "https://a.example/x?utm_source=letter&id=1");
        }
        assert!(news.try_recv().is_err());
    }

    #[test]
    fn a_site_that_insists_on_a_tracking_parameter_gets_one_try_without_it() {
        let at = |url: &str| tauri::Url::parse(url).unwrap();
        let (c, _news) = connection();
        // Opened by the person: that was the try. The site sends the page back to the address with the parameter.
        assert_eq!(plain_visit(&c, "t", at("https://shop.example/campaign?utm_source=mail")).as_str(), "https://shop.example/campaign");
        let mut tabs = c.tries.lock().unwrap();
        let tries = tabs.get_mut("t").unwrap();
        assert!(!tries.without(&at("https://shop.example/campaign")));
        assert!(!tries.without(&at("https://shop.example/other")));
        assert!(tries.without(&at("https://other.example/"))); // it sends the page on to another site
        tries.ended();
        assert!(tries.without(&at("https://shop.example/next"))); // the next link is cleaned again
        tries.ended();
        // This page came without them, and sends itself back for them, at once or over another page that sends it back.
        assert!(!tries.without(&at("https://shop.example/next#top")));
        assert!(tries.without(&at("https://shop.example/gate")));
        tries.ended();
        assert!(!tries.without(&at("https://shop.example/next")) && !tries.without(&at("https://shop.example/gate")));
        drop(tabs);
        // Somebody opens the address again: a new try.
        assert_eq!(plain_visit(&c, "t", at("https://shop.example/next?utm_source=mail")).as_str(), "https://shop.example/next");
    }

    #[test]
    fn sites_that_send_a_page_on_to_each_other_are_no_endless_loop() {
        let mut tries = Tries::default();
        let tried = (0..100).filter(|n| tries.without(&tauri::Url::parse(&format!("https://n{n}.example/")).unwrap())).count();
        assert_eq!(tried, 5);
    }
}

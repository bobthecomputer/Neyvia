//! Private owner edition. The application is sealed, the state directory is writable,
//! and the public updater is never consulted. Standard builds don't take this branch.
pub fn enabled() -> bool {
    cfg!(target_os = "macos") && option_env!("NEYVIA_PRIVATE_MAC_EDITION") == Some("1")
}

pub fn state() -> Result<std::path::PathBuf, String> {
    crate::runtime_env::managed_root()
        .map(|root| root.join("Workspace"))
        .ok_or_else(|| "No writable Neyvia user directory.".into())
}

/// Only open the provider workspace discovered by this Mac. The webview
/// cannot pass an arbitrary URL or add a path, query, credentials or code.
fn workspace_link(entry: &str, requested: &str) -> Option<String> {
    let mut url = reqwest::Url::parse(entry).ok()?;
    if url.scheme() != "https"
        || !url.host_str()?.ends_with(".ts.net")
        || !url.username().is_empty()
        || url.password().is_some()
        || !matches!(url.port(), None | Some(8443))
        || url.path() != "/phone"
        || url.query().is_some()
        || url.fragment().is_some()
        || url.as_str() != entry
    {
        return None;
    }
    url.set_query(Some("nas=work"));
    (url.as_str() == requested).then(|| url.to_string())
}

pub fn provider_workspace(requested: &str) -> Result<String, String> {
    let unavailable = "Refresh Other PCs and phones to discover your NAS again.";
    if !enabled() { return Err(unavailable.into()); }
    let file = state()?.join("phone_entry_address.json");
    let bytes = std::fs::read(file).map_err(|_| unavailable)?;
    let saved: serde_json::Value = serde_json::from_slice(&bytes).map_err(|_| unavailable)?;
    let entry = saved["url"].as_str().ok_or(unavailable)?;
    workspace_link(entry, requested).ok_or_else(|| unavailable.into())
}

/// The app's window hands off only HTTPS login pages of the provider the
/// person chose. Authentication parameters must never be copied into receipts.
/// A connector signs in at its own maker's address, which no list can know:
/// the same rule as for a link the person clicked.
fn signin_host(provider: &str, value: &str) -> Option<String> {
    if provider.starts_with("connector:") {
        let url = reqwest::Url::parse(&web_link(value)?).ok()?;
        return url.host_str().map(str::to_owned);
    }
    if value.len() > 8192 || value.chars().any(|c| c.is_control() || c == '\\') {
        return None;
    }
    let url = reqwest::Url::parse(value).ok()?;
    if url.scheme() != "https" || url.port().is_some() || !url.username().is_empty() || url.password().is_some() {
        return None;
    }
    let host = url.host_str()?;
    let allowed: &[&str] = match provider {
        "antigravity" | "key-gemini" => &["accounts.google.com"],
        "claude-code" => &["claude.ai", "claude.com", "console.anthropic.com", "auth.anthropic.com"],
        "codex" | "opencode" => &["auth.openai.com"],
        "github" => &["github.com"],
        "key-openrouter" => &["openrouter.ai"],
        "hermes" | "openclaw" if host == "auth.openai.com" => &["auth.openai.com"],
        "hermes" | "openclaw" | "key-minimax" => &["platform.minimax.io", "platform.minimaxi.com", "minimax.io", "minimaxi.com", "minimax.chat"],
        "kimi-code" => &["kimi.com", "www.kimi.com", "auth.kimi.com", "moonshot.cn", "moonshot.ai"],
        "grok-build" => &["x.ai", "accounts.x.ai", "auth.x.ai", "x.com"],
        "cursor" => &["cursor.com", "www.cursor.com", "auth.cursor.com", "cursor.sh", "cursorapi.com"],
        _ => return None,
    };
    allowed.contains(&host).then(|| host.to_owned())
}

/// A link the person clicked. Web pages only: never a file, an app scheme or an address carrying credentials.
fn web_link(value: &str) -> Option<String> {
    if value.len() > 8192 || value.chars().any(|c| c.is_control() || c == '\\') {
        return None;
    }
    let url = reqwest::Url::parse(value).ok()?;
    (url.scheme() == "https" && url.host_str().is_some_and(|host| !host.is_empty())
        && url.username().is_empty() && url.password().is_none()).then(|| url.to_string())
}

/// A page on this computer that the person wants in their own browser: an app preview, or a file Neyvia made.
fn local_page(value: &str) -> Option<String> {
    if value.len() > 8192 || value.chars().any(|c| c.is_control() || c == '\\') {
        return None;
    }
    let url = reqwest::Url::parse(value).ok()?;
    (url.scheme() == "http" && matches!(url.host_str(), Some("127.0.0.1" | "localhost" | "[::1]"))
        && url.username().is_empty() && url.password().is_none()).then(|| url.to_string())
}

/// The address that opens for a link. In every edition: no window of the app can open a new one by itself.
fn link_to_open(url: &str) -> Result<String, String> {
    web_link(url).or_else(|| local_page(url)).ok_or_else(|| "This link is not a web page.".into())
}

/// The provider's host, for the receipt, and the address that opens.
fn signin_to_open(provider: &str, url: &str) -> Result<(String, String), String> {
    let refused = "This sign-in page does not match the selected provider.";
    let host = signin_host(provider, url).ok_or(refused)?;
    Ok((host, reqwest::Url::parse(url).map_err(|_| refused)?.to_string()))
}

pub async fn open_web_link(url: &str) -> Result<(), String> {
    crate::open_url_in_browser(&link_to_open(url)?).await.map_err(|_| "Could not open your browser.".into())
}

pub async fn open_signin(provider: &str, url: &str) -> Result<String, String> {
    let (host, target) = signin_to_open(provider, url)?;
    crate::open_url_in_browser(&target).await.map_err(|_| "Could not open the sign-in page in your default browser.")?;
    Ok(host)
}

#[cfg(test)]
mod tests {
    #[test]
    fn only_web_pages_open_from_links() {
        assert_eq!(super::web_link("https://opencode.ai/console").as_deref(), Some("https://opencode.ai/console"));
        for bad in ["http://example.com/", "file:///etc/passwd", "javascript:alert(1)", "x-apple.systempreferences:x",
                    "https://me@example.com/", "https://a:b@example.com/", "https://", "-a Calculator", "https://a.com/\nb"] {
            assert!(super::web_link(bad).is_none(), "{bad}");
        }
    }

    #[test]
    fn links_and_sign_in_pages_open_in_every_edition() {
        use super::{link_to_open, signin_to_open};
        let page = "https://github.com/example/project/pull/7?tab=files#top";
        assert_eq!(link_to_open(page).as_deref(), Ok(page));
        // A preview, and a page the service made, are plain http on this computer.
        for local in ["http://127.0.0.1:5173/", "http://localhost:3000/a?b=1", "http://[::1]:8080/"] {
            assert_eq!(link_to_open(local).as_deref(), Ok(local));
        }
        for bad in ["http://example.com/", "http://127.0.0.1.example.com/", "http://me@127.0.0.1:80/", "http://10.0.0.2/",
                    "file:///C:/Windows/System32/calc.exe", "ms-settings:privacy", "-a Calculator", "http://127.0.0.1/\\a", ""] {
            assert!(link_to_open(bad).is_err(), "{bad}");
        }
        let device = "https://auth.openai.com/codex/device";
        assert_eq!(signin_to_open("codex", device), Ok(("auth.openai.com".into(), device.into())));
        assert!(signin_to_open("codex", "https://auth.openai.com.example.org/codex/device").is_err());
        // Nothing that reaches the system's opener can hold a quote or a space, which would start another argument there.
        let (_, target) = signin_to_open("codex", "https://auth.openai.com/a b\"c?d=\"e f\"#\"g h").unwrap();
        assert!(!target.contains(['"', ' ']), "{target}");
    }

    use super::{signin_host, workspace_link};

    #[test]
    fn a_connector_opens_its_own_login_page() {
        let url = "https://mcp.linear.app/authorize?client_id=x&redirect_uri=http%3A%2F%2F127.0.0.1%3A1455%2Fcallback";
        for provider in ["connector:mcp:linear", "connector:plugin:x"] {
            assert_eq!(signin_host(provider, url).as_deref(), Some("mcp.linear.app"));
            for bad in ["http://mcp.linear.app/", "https://me@mcp.linear.app/", "file:///tmp/test", "https://mcp.linear.app/a\nb"] {
                assert!(signin_host(provider, bad).is_none(), "{bad}");
            }
        }
        assert!(signin_host("mcp:linear", url).is_none());
    }

    #[test]
    fn only_a_selected_providers_own_login_page_opens() {
        for (provider, host) in [
            ("antigravity", "accounts.google.com"), ("key-gemini", "accounts.google.com"),
            ("codex", "auth.openai.com"), ("opencode", "auth.openai.com"),
            ("claude-code", "claude.ai"), ("github", "github.com"),
            ("hermes", "auth.openai.com"), ("openclaw", "platform.minimax.io"),
            ("key-openrouter", "openrouter.ai"), ("key-minimax", "minimax.chat"),
            ("kimi-code", "www.kimi.com"), ("grok-build", "accounts.x.ai"), ("cursor", "cursor.com"),
        ] {
            let url = format!("https://{host}/login?state=example&redirect_uri=http%3A%2F%2Flocalhost#test");
            assert_eq!(signin_host(provider, &url).as_deref(), Some(host));
            assert!(signin_host("unknown", &url).is_none());
        }
        for bad in [
            "https://accounts.google.com.example.org/", "http://accounts.google.com/",
            "https://accounts.google.com:444/", "https://accounts.google.com@elsewhere.com/",
            "https://elsewhere@accounts.google.com/", "https://auth.openai.com/",
            "file:///tmp/test", "https://accounts.google.com/a\nb", "https://accounts.google.com\\bad",
        ] {
            assert!(signin_host("antigravity", bad).is_none());
        }
    }

    #[test]
    fn only_the_discovered_provider_workspace_can_open() {
        for entry in ["https://pc.tail.ts.net/phone", "https://pc.tail.ts.net:8443/phone"] {
            let exact = format!("{entry}?nas=work");
            assert_eq!(workspace_link(entry, &exact).as_deref(), Some(exact.as_str()));
            assert!(workspace_link(entry, &(exact + "&extra=1")).is_none());
            assert!(workspace_link(entry, "https://other.tail.ts.net/phone?nas=work").is_none());
        }
        for bad in [
            "https://pc.tail.ts.net.example.org/phone", "https://pc.tail.ts.net:445/phone",
            "https://fake@pc.tail.ts.net/phone", "http://pc.tail.ts.net/phone",
            "https://pc.tail.ts.net/phone#fragment", "https://pc.tail.ts.net/other",
            "https://pc.tail.ts.net/phone?next=1", "file:///phone",
        ] {
            assert!(workspace_link(bad, &format!("{bad}?nas=work")).is_none());
        }
    }

    use super::{not_installed, own_runtime};

    #[test]
    fn a_standard_mac_app_uses_the_python_and_node_it_brings() {
        let root = std::env::temp_dir().join(format!("neyvia-own-runtime-{}", std::process::id()));
        let (resources, managed) = (root.join("Resources"), root.join("home"));
        let tools = resources.join("runtime").join("bin");
        std::fs::create_dir_all(&tools).unwrap();
        let inherited = std::env::join_paths([root.join("one"), "relative".into(), root.join("two")]).unwrap();
        // Built without them: nothing changes, and the usual search for a Python goes on.
        assert!(own_runtime(&resources, &managed, Some(inherited.clone()), false).is_empty());

        std::fs::write(tools.join("python3.13"), b"").unwrap();
        let read = |named| own_runtime(&resources, &managed, Some(inherited.clone()), named)
            .into_iter().collect::<std::collections::HashMap<_, _>>();
        let set = read(false);
        assert_eq!(set["NEYVIA_PYTHON"], tools.join("python3.13").into_os_string());
        assert_eq!(set["PYTHONNOUSERSITE"], "1");
        assert!(std::path::Path::new(&set["PYTHONPYCACHEPREFIX"]).starts_with(&managed));
        assert_eq!(std::env::split_paths(&set["PATH"]).collect::<Vec<_>>(), [tools.clone(), root.join("one"), root.join("two")]);
        // A Python the person named stays the one that is used, with its own packages.
        let named = read(true);
        assert!(!named.contains_key("NEYVIA_PYTHON") && !named.contains_key("PYTHONNOUSERSITE") && named.contains_key("PATH"));
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn an_app_opened_before_it_was_installed_says_where_to_put_it() {
        let read = |path: &str, read_only| not_installed(std::path::Path::new(path), read_only);
        let image = read("/Volumes/Neyvia/Neyvia.app/Contents/MacOS/neyvia", true).unwrap();
        let moved = read("/private/var/folders/x/AppTranslocation/1-2/d/Neyvia.app/Contents/MacOS/neyvia", true).unwrap();
        assert!([image, moved].iter().all(|text| text.contains("drag Neyvia into the Applications folder, then open it from there")));
        // Installed, or on a disk of the person's own that can be written to; and a program that is no app at all.
        assert!(read("/Applications/Neyvia.app/Contents/MacOS/neyvia", false).is_none());
        assert!(read("/Volumes/Work/Neyvia.app/Contents/MacOS/neyvia", false).is_none());
        assert!(read("/work/target/debug/neyvia", true).is_none());
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn a_volume_that_cannot_be_written_to_is_told_from_one_that_can() {
        assert!(super::on_a_read_only_volume(std::path::Path::new("/System/Library/CoreServices")));
        assert!(!super::on_a_read_only_volume(&std::env::temp_dir()));
    }
}

/// One small startup diagnostic per milestone. Never retain a prompt, identity or credential.
pub fn readiness(mounted: bool, connected: bool) {
    use std::sync::atomic::{AtomicU8, Ordering};
    static SENT: AtomicU8 = AtomicU8::new(0);
    let level = if !mounted { 1 } else if !connected { 2 } else { 3 };
    if SENT.fetch_max(level, Ordering::Relaxed) >= level { return; }
    if let Some(root) = crate::runtime_env::managed_root() {
        let path = root.join("logs/desktop-start.json");
        let data = serde_json::json!({ "pid": std::process::id(), "time": crate::now_utc_iso(),
                                      "mounted": mounted, "serviceAnswered": connected });
        let tmp = path.with_extension("tmp");
        if std::fs::write(&tmp, data.to_string()).is_ok() { let _ = std::fs::rename(tmp, path); }
    }
}

/// What a standard Mac app that brings its own Python, Node and uv (scripts/build_mac_app.mjs) sets for itself and the
/// service it starts, so nobody has to install them. Nothing for an app built without them: it looks for a Python on the Mac.
#[cfg(any(target_os = "macos", test))]
fn own_runtime(resources: &std::path::Path, managed: &std::path::Path, path: Option<std::ffi::OsString>, python_named: bool)
    -> Vec<(&'static str, std::ffi::OsString)> {
    let tools = resources.join("runtime").join("bin");
    let python = tools.join("python3.13");
    if !python.is_file() {
        return Vec::new();
    }
    // The app is signed as a whole: a compiled file written into it would make the signature invalid.
    let mut set = vec![("PYTHONPYCACHEPREFIX", managed.join("cache").join("python").into_os_string())];
    if !python_named {
        set.push(("NEYVIA_PYTHON", python.into_os_string()));
        // Packages the person installed for a Python 3.13 of their own would be loaded instead of the app's.
        set.push(("PYTHONNOUSERSITE", "1".into()));
    }
    let inherited = path.iter().flat_map(std::env::split_paths).filter(|folder| folder.is_absolute());
    if let Ok(joined) = std::env::join_paths(std::iter::once(tools.clone()).chain(inherited)) {
        set.push(("PATH", joined));
    }
    set
}

/// Why Neyvia cannot stay where it was opened. In the downloaded disk image nothing can replace the app, so it would never
/// update, and the image could not be ejected while Neyvia works in the background. macOS also runs a downloaded app from
/// a hidden place that changes with every start, until the person moves the app in Finder.
#[cfg(any(target_os = "macos", test))]
fn not_installed(program: &std::path::Path, read_only: bool) -> Option<&'static str> {
    let path = program.to_str()?;
    if !path.contains(".app/Contents/MacOS/") {
        return None;
    }
    if path.contains("/AppTranslocation/") {
        return Some("Neyvia has not been installed yet. In Finder, drag Neyvia into the Applications folder, then open it from there. \
If it already is in Applications, drag it to the desktop and back once. Your chats and settings stay.");
    }
    read_only.then_some("Neyvia was opened from the disk image, where it cannot be updated. In the window of the disk image, \
drag Neyvia into the Applications folder, then open it from there. Your chats and settings stay.")
}

#[cfg(target_os = "macos")]
fn on_a_read_only_volume(program: &std::path::Path) -> bool {
    use std::os::unix::ffi::OsStrExt;
    let Ok(path) = std::ffi::CString::new(program.as_os_str().as_bytes()) else { return false };
    let mut volume = std::mem::MaybeUninit::<libc::statfs>::uninit();
    unsafe { libc::statfs(path.as_ptr(), volume.as_mut_ptr()) == 0 && volume.assume_init().f_flags & libc::MNT_RDONLY as u32 != 0 }
}

/// Whether this Neyvia was opened before it was installed. It then says what to do and must not start: a service, agent
/// packs and saved paths would all point into a place that goes away.
#[cfg(target_os = "macos")]
pub fn opened_before_it_was_installed() -> bool {
    let Ok(program) = std::env::current_exe() else { return false };
    if enabled() {
        return false;
    }
    let Some(text) = not_installed(&program, on_a_read_only_volume(&program)) else { return false };
    eprintln!("[neyvia] not started: {text}");
    // None for a hidden start: nobody is there to close it.
    if std::env::var("NEYVIA_HIDE_WINDOW").as_deref() != Ok("1") {
        rfd::MessageDialog::new().set_title("Move Neyvia to Applications first").set_description(text)
            .set_level(rfd::MessageLevel::Info).show();
    }
    true
}

#[cfg(not(target_os = "macos"))]
pub fn prepare() -> Result<(), String> {
    Ok(())
}

#[cfg(target_os = "macos")]
pub fn prepare() -> Result<(), String> {
    use std::{env, fs, os::unix::fs::DirBuilderExt, path::PathBuf};
    if !enabled() {
        let backend = crate::runtime_env::bundled_backend_root();
        if let (Some(resources), Some(managed)) = (backend.as_deref().and_then(std::path::Path::parent), crate::runtime_env::managed_root()) {
            for (name, value) in own_runtime(resources, &managed, env::var_os("PATH"), env::var_os("NEYVIA_PYTHON").is_some()) {
                env::set_var(name, value);
            }
        }
        return Ok(());
    }
    let home = PathBuf::from(env::var_os("HOME").ok_or("This Mac has no home directory.")?);
    let managed = home.join("Library/Application Support/Neyvia Private");
    let backend = crate::runtime_env::bundled_backend_root().ok_or("The Neyvia backend is missing.")?;
    let resources = backend.parent().ok_or("The private runtime is missing.")?;
    let python = resources.join("runtime/bin/python3.13");
    let engine = backend.join("bin/neyvia-metal");
    let vault = backend.join("bin/neyvia-peer-vault");
    for required in [&python, &engine, &vault] {
        if !required.is_file() {
            return Err(format!("Missing a component of the private build: {}", required.display()));
        }
    }
    for name in ["Workspace", "Cache", "Provisioning", "Shared", "Inbox", "logs"] {
        fs::DirBuilder::new().recursive(true).mode(0o700).create(managed.join(name))
            .map_err(|e| format!("Could not create Neyvia's {} directory: {}", name, e))?;
    }

    // Configure the private process before Tauri starts runtime threads. App bundles
    // are not workspaces. In particular, never put a session or bytecode in Resources.
    env::set_var("NEYVIA_PRIVATE_MAC", "1");
    env::set_var("NEYVIA_RUNTIME_ROOT", &managed);
    env::set_var("NEYVIA_PC_SERVICE_PORT", "47926");
    env::set_var("NEYVIA_UI_BACKEND_URL", "http://127.0.0.1:47926");
    env::set_var("NEYVIA_PYTHON", &python);
    env::set_var("NEYVIA_METAL_EXECUTABLE", &engine);
    env::set_var("NEYVIA_Q6_DIRECTORY", home.join("Library/Application Support/Neyvia/Models/Qwen4-35B-A3B-Unbound-v1.4/Q6_K"));
    env::set_var("NEYVIA_PEER_DEFAULT_SHARE", managed.join("Shared"));
    env::set_var("NEYVIA_PEER_DEFAULT_INBOX", managed.join("Inbox"));
    env::set_var("NEYVIA_PROVISIONING_ROOT", managed.join("Provisioning"));
    env::set_var("NEYVIA_SUMMARY_FILL", "0");
    // These are bundled by their vendor apps. Do not modify global CLIs,
    // other workspaces or existing agent integrations on private launch.
    env::set_var("NEYVIA_TOOL_AUTO_UPDATE", "0");
    env::set_var("NEYVIA_NO_COMPONENT_SYNC", "1");
    env::set_var("TIKTOKEN_CACHE_DIR", resources.join("runtime/tiktoken"));
    env::set_var("PYTHONPYCACHEPREFIX", managed.join("Cache/Python"));
    env::set_var("PYTHONNOUSERSITE", "1");
    env::set_var("PYTHONUTF8", "1");
    env::remove_var("PYTHONHOME");
    env::remove_var("PYTHONPATH");

    // Reuse signed CLIs installed by the desktop applications, without copying
    // provider credentials or modifying the user's login-shell configuration.
    let mut paths = vec![backend.join("bin"), resources.join("runtime/bin")];
    let codex = PathBuf::from("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS");
    if codex.join("codex").is_file() {
        paths.push(codex);
    }
    let claude = home.join("Library/Application Support/Claude/claude-code-fixed/a/claude.app/Contents/MacOS");
    if claude.join("claude").is_file() {
        paths.push(claude);
    }
    if let Some(path) = env::var_os("PATH") {
        paths.extend(env::split_paths(&path).filter(|p| p.is_absolute()));
    }
    env::set_var("PATH", env::join_paths(paths).map_err(|e| e.to_string())?);
    env::set_current_dir(state()?).map_err(|e| e.to_string())?;
    Ok(())
}

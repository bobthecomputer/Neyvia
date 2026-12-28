//! Native liveness supervision survives a stopped/crashed page JavaScript VM.
use std::{sync::Mutex, time::{Duration, Instant, SystemTime}};
use tauri::{AppHandle, Manager};

pub struct RecoveryState(pub Mutex<Instant>);
impl Default for RecoveryState {
    fn default() -> Self { Self(Mutex::new(Instant::now())) }
}

#[tauri::command]
pub fn desktop_window_alive(window: tauri::WebviewWindow, state: tauri::State<'_, RecoveryState>, ready: Option<bool>, service_ready: Option<bool>) {
    if window.label() == super::MAIN_WINDOW_LABEL {
        if let Ok(mut last) = state.0.lock() { *last = Instant::now(); }
        if super::private_mac::enabled() {
            super::private_mac::readiness(ready == Some(true), service_ready == Some(true));
        } else {
            super::desktop_update::acknowledge(ready == Some(true));
        }
    }
}

pub fn script() -> String {
    format!("window.__NEYVIA_RECOVERY_SERVICE__ = {};\n{}", serde_json::json!(format!("http://127.0.0.1:{}", super::pc_service_port())), include_str!("desktop_recovery.js"))
}

// A sleep/resume or suspended shell pauses the supervisor too. Give the page
// a fresh heartbeat window instead of judging the time asleep as a dead VM.
fn resumed_after_gap(tick: Duration, wall: Result<Duration, std::time::SystemTimeError>) -> bool {
    tick > Duration::from_secs(10) || wall.map(|gap| gap > Duration::from_secs(10)).unwrap_or(true)
}

pub fn watch(app: AppHandle) {
    // Vite's development server has a separate lifecycle and HMR recovery.
    if tauri::is_dev() { return; }
    #[cfg(windows)]
    if let Some(window) = app.get_webview_window(super::MAIN_WINDOW_LABEL) {
        // A confirmed dead renderer cannot flush anything. Input-time persistence
        // already saved the draft; reload immediately instead of waiting 22 s.
        let owned = window.clone();
        let _ = window.set_background_color(Some(tauri::window::Color(13, 22, 18, 255)));
        let _ = window.with_webview(move |platform| unsafe {
            use webview2_com::{ProcessFailedEventHandler, Microsoft::Web::WebView2::Win32::{COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED, COREWEBVIEW2_PROCESS_FAILED_KIND}};
            use windows::core::{PCWSTR, PWSTR};
            if let Ok(core) = platform.controller().CoreWebView2() {
                let handler = ProcessFailedEventHandler::create(Box::new(move |sender, args| {
                    if let Some(args) = args {
                        let mut kind = COREWEBVIEW2_PROCESS_FAILED_KIND(0);
                        args.ProcessFailedKind(&mut kind)?;
                        if kind == COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED {
                            let state = owned.state::<RecoveryState>();
                            if let Ok(mut last) = state.0.lock() { *last = Instant::now(); }
                            // This callback already owns the WebView UI thread.
                            // Tauri's synchronous url() would dispatch back to
                            // that same thread and deadlock it after the crash.
                            if let Some(core) = sender {
                                let mut source = PWSTR::null();
                                core.Source(&mut source)?;
                                if let Ok(mut url) = tauri::Url::parse(&webview2_com::take_pwstr(source)) {
                                    url.query_pairs_mut().append_pair("neyvia-reconnecting", "1");
                                    let wide: Vec<_> = url.as_str().encode_utf16().chain(Some(0)).collect();
                                    core.Navigate(PCWSTR(wide.as_ptr()))?;
                                } else { core.Reload()?; }
                            }
                        }
                    }
                    Ok(())
                }));
                let mut token = 0;
                let _ = core.add_ProcessFailed(&handler, &mut token);
            }
        });
    }
    tauri::async_runtime::spawn(async move {
        let mut tick = Instant::now();
        let mut wall = SystemTime::now();
        loop {
            tokio::time::sleep(Duration::from_secs(3)).await;
            let now = Instant::now();
            let wall_now = SystemTime::now();
            let resumed = resumed_after_gap(now.duration_since(tick), wall_now.duration_since(wall));
            tick = now;
            wall = wall_now;
            let Some(window) = app.get_webview_window(super::MAIN_WINDOW_LABEL) else { break };
            let state = app.state::<RecoveryState>();
            if resumed {
                if let Ok(mut last) = state.0.lock() { *last = now; }
            }
            let stale = state.0.lock().map(|last| last.elapsed() >= Duration::from_secs(20)).unwrap_or(false);
            if stale {
                let probe = Instant::now();
                let probe_wall = SystemTime::now();
                let _ = window.eval("window.__neyviaDesktopRecovery?.recover()");
                tokio::time::sleep(Duration::from_secs(2)).await;
                if resumed_after_gap(probe.elapsed(), SystemTime::now().duration_since(probe_wall)) {
                    if let Ok(mut last) = state.0.lock() { *last = Instant::now(); }
                    continue;
                }
                let unanswered = state.0.lock().map(|last| *last <= probe).unwrap_or(false);
                if unanswered {
                    log::warn!("Desktop renderer stopped answering; reloading the owned window");
                    if let Ok(mut last) = state.0.lock() { *last = Instant::now(); }
                    // A dead VM cannot flush text; input-time persistence keeps
                    // the last draft it accepted before the crash.
                    let _ = window.reload();
                }
            } else {
                let status = serde_json::to_string(&super::pc_service::status()).unwrap_or_else(|_| "null".into());
                let _ = window.eval(format!("window.__neyviaDesktopRecovery?.pulse({status})"));
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sleep_gap_gets_a_fresh_heartbeat_window() {
        assert!(resumed_after_gap(Duration::from_secs(3600), Ok(Duration::from_secs(3600))));
        // Some monotonic clocks exclude suspended time; wall time still detects it.
        assert!(resumed_after_gap(Duration::from_secs(3), Ok(Duration::from_secs(3600))));
        assert!(!resumed_after_gap(Duration::from_secs(3), Ok(Duration::from_secs(3))));
    }

    #[test]
    fn wall_clock_adjustment_is_not_a_renderer_failure() {
        let backwards = SystemTime::UNIX_EPOCH.duration_since(SystemTime::now());
        assert!(resumed_after_gap(Duration::from_secs(3), backwards));
    }
}

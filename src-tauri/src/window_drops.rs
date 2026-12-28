//! Neyvia's own window stays Neyvia, whatever is dropped on it.
//!
//! Its page takes files, links and text itself (`dragDropEnabled` is off, or it would never hear of them), and a web view
//! opens what no part of the page took. window_drops.js stops that in the page. What gets past it, such as a drop on a
//! frame, stops here.
use tauri::{plugin::{Builder, TauriPlugin}, webview::PageLoadEvent, Manager, Url, Wry};

const SCRIPT: &str = include_str!("window_drops.js");

/// Whether the window may show this address: its own pages, and this PC's service, which answers downloads.
fn may_show(url: &Url) -> bool {
    match url.scheme() {
        "file" => false,
        "http" | "https" => matches!(url.host_str(), Some("tauri.localhost" | "localhost" | "127.0.0.1")),
        _ => true,
    }
}

pub fn guard() -> TauriPlugin<Wry> {
    Builder::new("neyvia-window-drops")
        .on_navigation(|webview, url| {
            if webview.label() != super::MAIN_WINDOW_LABEL { return true; }
            // WebKit asks about every frame too, and a preview in a frame may be any website. There only files stop here.
            if cfg!(target_os = "macos") { url.scheme() != "file" } else { may_show(url) }
        })
        .on_page_load(|webview, payload| {
            if webview.label() != super::MAIN_WINDOW_LABEL { return; }
            if payload.event() == PageLoadEvent::Finished {
                let _ = webview.eval(SCRIPT);
            } else if cfg!(target_os = "macos") && !may_show(payload.url()) {
                // This is the page itself, never a frame: go back to Neyvia.
                if let Some(home) = webview.app_handle().config().build.dev_url.clone().filter(|_| tauri::is_dev()).or_else(|| Url::parse("tauri://localhost").ok()) {
                    let _ = webview.navigate(home);
                }
            }
        })
        .build()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_window_shows_neyvia_and_nothing_that_was_dropped_on_it() {
        let may = |url: &str| may_show(&Url::parse(url).unwrap());
        assert!(["tauri://localhost/", "http://tauri.localhost/control", "http://127.0.0.1:47880/file", "http://localhost:1420/", "about:blank", "blob:tauri://localhost/1"].into_iter().all(may));
        assert!(!["file:///C:/Users/a/photo.png", "https://example.com/", "http://127.0.0.1.evil.example/", "http://tauri.localhost.evil.example/"].into_iter().any(may));
    }

    #[test]
    fn the_page_hears_of_what_is_dragged_over_it() {
        let config: serde_json::Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        assert!(config["app"]["windows"].as_array().unwrap().iter().all(|window| window["dragDropEnabled"] == false));
    }
}

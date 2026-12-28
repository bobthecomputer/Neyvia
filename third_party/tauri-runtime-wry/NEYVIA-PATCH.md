# Neyvia patch to tauri-runtime-wry 2.12.2

Upstream: https://crates.io/crates/tauri-runtime-wry/2.12.2 (MIT OR Apache-2.0, licence files kept here).
Wired in by `[patch.crates-io]` in `src-tauri/Cargo.toml`.

One change, in `src/lib.rs` where `webview_attributes.environment` is applied (Windows only):
when a webview is created with a shared WebView2 environment (`WebviewBuilder::with_environment`), the last
component of its `data_directory` is passed to wry's `with_profile_name` (`ICoreWebView2ControllerOptions::
SetProfileName`), unless it is `Default`.

Why: WebView2 keeps several profiles (separate cookies, storage, history) inside one user data folder and one
browser process set. wry 0.57 supports the profile name, but Tauri 2.12's `WebviewBuilder` does not forward it,
so without this every Neyvia browser profile needed its own user data folder and therefore its own engine
processes. Drop this patch once Tauri exposes the profile name itself.

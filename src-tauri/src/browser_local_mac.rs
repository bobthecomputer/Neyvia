//! A navigation delegate sees page loads, but not a page's images, scripts or styles.
//! Compile once before accepting tabs, then change the WebKit rule on the main thread.
use block2::RcBlock;
use objc2::{rc::Retained, MainThreadMarker};
use objc2_foundation::{NSError, NSString, NSURL};
use objc2_web_kit::{WKContentRuleList, WKContentRuleListStore, WKWebView};
use std::cell::{Cell, OnceCell};

thread_local! {
    static FILTER: OnceCell<Retained<WKContentRuleList>> = const { OnceCell::new() };
}

pub fn prepare(directory: &std::path::Path, done: impl FnOnce(Result<(), String>) + 'static) {
    let Some(main) = MainThreadMarker::new() else {
        return done(Err("WebKit filters need the main thread".into()));
    };
    if FILTER.with(|filter| filter.get().is_some()) {
        return done(Ok(()));
    }
    // Safety: the store and its completion run on the main thread. Retain the
    // immutable list there, never sending a WebKit object to the poll thread.
    unsafe {
        let Some(path) = directory.to_str() else {
            return done(Err("WebKit cannot open this cache path".into()));
        };
        let url = NSURL::fileURLWithPath_isDirectory(&NSString::from_str(path), true);
        let Some(store) = WKContentRuleListStore::storeWithURL(Some(&url), main) else {
            return done(Err("WebKit could not open the Local only filter store".into()));
        };
        let done = Cell::new(Some(done));
        let answer = RcBlock::new(move |list: *mut WKContentRuleList, _: *mut NSError| {
            let Some(done) = done.take() else { return };
            let Some(list) = Retained::retain(list) else {
                return done(Err("WebKit could not prepare Local only. Try opening Browser again.".into()));
            };
            FILTER.with(|filter| { let _ = filter.set(list); });
            done(Ok(()));
        });
        store.compileContentRuleListForIdentifier_encodedContentRuleList_completionHandler(
            Some(&NSString::from_str("com.neyvia.browser.local-only")),
            Some(&NSString::from_str(include_str!("browser_local_mac.json"))),
            Some(&answer),
        );
    }
}

/// # Safety
/// `view` must be a live browser tab's WKWebView on the main thread.
pub unsafe fn apply(view: *mut std::ffi::c_void, on: bool) -> Result<(), String> {
    let _main = MainThreadMarker::new().ok_or("WebKit filters need the main thread")?;
    let view = (view as *const WKWebView).as_ref().ok_or("No browser view")?;
    FILTER.with(|filter| {
        let list = filter.get().ok_or("WebKit has no Local only filter")?;
        let controller = view.configuration().userContentController();
        if on {
            controller.addContentRuleList(list);
        } else {
            // Other rules belong to the browser. Never clear the whole controller.
            controller.removeContentRuleList(list);
        }
        Ok(())
    })
}

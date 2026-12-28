//! What WebKit asks about a page in Neyvia's browser and the web view library leaves out (macOS): which frame of the page
//! goes to an address, why a page did not open, and the page's own questions (`alert`, `confirm`, `prompt`).
//!
//! Two small delegates stand in front of the library's own ones and hand everything else on to them.
#[cfg(target_os = "macos")]
pub use native::*;

/// Where the address goes that WebKit asks about right now.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Going {
    /// The tab's own page.
    Page,
    /// The tab's own page, with a form the person sent. Opened anew, it would arrive empty.
    Sent,
    /// A page of the tab's history, or the open page anew: it has its address already, and opens under that one.
    Again,
    /// Another place in the page that is already open (a `#` link): nothing loads.
    SamePage,
    /// A frame inside the page, or a window the page opens. Never the tab's address.
    Elsewhere,
}

/// Addresses a frame inside a page may have. A page writes a frame's contents itself with the last three.
pub fn frame_may_open(scheme: &str) -> bool {
    matches!(scheme, "http" | "https" | "about" | "blob" | "data")
}

/// A `#` link in the page that is open. `reload`: the person or the page asked for the same address anew.
///
/// `open` is the page that stands in the tab (`standing`). A page that is only on its way and never arrives must not count
/// as open, with its site's permission, after a `#` link to it. `asking` is the page WebKit names as asking; it names none
/// for a link that stays in the page.
pub fn same_page(asking: &str, open: &str, to: &str, reload: bool) -> bool {
    let page = |url: &str| url.split_once('#').map_or(url, |(page, _)| page).to_string();
    !reload && to.contains('#') && page(open) == page(to) && site(asking).is_none_or(|asking| Some(asking) == site(to))
}

/// The site of an address, for an address of the web.
fn site(url: &str) -> Option<String> {
    tauri::Url::parse(url).ok().map(|url| url.origin()).filter(|site| site.is_tuple()).map(|site| site.ascii_serialization())
}

/// The address of the page that stands in the tab. WebKit has no sure word for it: the view's own address is already the
/// new one while a page is on its way, and the place in the tab's history moves as soon as a page asks to go back, and
/// stays there when the page before never comes. But a page changes its own address only within its site, so neither is
/// believed about another site than that of the page that last arrived (`came`).
pub fn standing(came: Option<&str>, on_its_way: bool, view: Option<String>, history: Option<String>) -> Option<String> {
    let came = came?;
    let now = if on_its_way { history } else { view };
    now.filter(|now| site(now).is_some_and(|now| Some(now) == site(came))).or_else(|| Some(came.into()))
}

/// How a page's way to an address ended without a page.
#[derive(Debug, PartialEq)]
pub enum Ending {
    /// Something newer took its place, and says how it goes itself.
    Replaced,
    /// Nothing went wrong and there is no new page: a file came, the site had nothing to show, or the loading was stopped.
    Stayed,
    /// It could not open, and why.
    Failed(String),
}

/// The way of the tab's page to an address, step by step:
///
/// asked for -> set out -> (sent on by the site: asked for again -> set out again) -> arrived, or ended without a page.
/// A page that takes its wish back at once never sets out, and WebKit says nothing of that.
///
/// A newer way may be asked for at any time. It takes the place of the one before, and WebKit tells the end of the old way
/// before the new one sets out. An end heard in between is therefore never about the newest address.
#[derive(Default)]
pub struct Way {
    /// Where the page goes, for the news that it did not arrive.
    pub to: String,
    /// The page will go there and has not set out yet.
    next: bool,
    /// The address of the newest way that did set out: the one a page arrives from.
    out: String,
}

impl Way {
    /// The page goes to this address. Only for an address that was not refused: nothing sets out to a refused one.
    pub fn asked(&mut self, to: String) { (self.to, self.next) = (to, true); }
    /// WebKit has set out, or follows where the site sent it on to. It tells the two apart, and says only one of them.
    pub fn set_out(&mut self) { (self.out, self.next) = (self.to.clone(), false); }
    /// It never set out.
    pub fn given_up(&mut self) { self.next = false; }
    /// The address of the page that arrives just now. The view already names the next one if somebody asked for it in this
    /// very moment, and the tab's history the one before if the page asked to go back.
    pub fn arrived(&self, view: Option<String>, history: Option<String>) -> Option<String> {
        let ours = |url: &str| site(url).is_some_and(|url| Some(url) == site(&self.out));
        let view = view?;
        Some(if ours(&view) { view } else { history.filter(|url| ours(url)).unwrap_or(view) })
    }
    /// Whether the newest way has not set out yet, so that whatever is heard now is about the one before it.
    pub fn replaced(&self) -> bool { self.next }
    pub fn ended(&self, domain: &str, code: isize, still_loading: bool) -> Ending {
        if self.next { Ending::Replaced } else { ending(domain, code, still_loading, &self.to) }
    }
}

fn ending(domain: &str, code: isize, still_loading: bool, address: &str) -> Ending {
    if domain == "WebKitErrorDomain" && matches!(code, 102 | 204) {
        return Ending::Stayed;
    }
    if domain == "NSURLErrorDomain" && code == -999 {
        return if still_loading { Ending::Replaced } else { Ending::Stayed };
    }
    let host = tauri::Url::parse(address).ok().and_then(|url| url.host_str().map(str::to_owned)).unwrap_or_else(|| "This site".into());
    Ending::Failed(match (domain, code) {
        ("NSURLErrorDomain", -1009) => "This Mac is not connected to the internet. Connect it, then try again.".into(),
        ("NSURLErrorDomain", -1003 | -1006) => format!("No website was found at {host}. Check the address, then try again."),
        ("NSURLErrorDomain", -1001) => format!("{host} took too long to answer. Try again in a moment."),
        ("NSURLErrorDomain", -1004 | -1005) => format!("{host} did not answer. It may be down for a moment. Try again later."),
        ("NSURLErrorDomain", -1007) => format!("{host} keeps sending the page on to another address, so it never opens."),
        ("NSURLErrorDomain", -1206..=-1200) => format!("{host} could not prove that it is the real site, so Neyvia did not open it."),
        _ => format!("{host} could not be opened ({domain} {code}). Try again in a moment."),
    })
}

/// What the tab shows instead of an empty page. The address comes from a page, so nothing of it may become markup.
pub fn instead_of_a_page(title: &str, text: &str, address: &str) -> String {
    let plain = |text: &str| text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;");
    format!("<!doctype html><meta charset=\"utf-8\"><meta name=\"color-scheme\" content=\"light dark\"><title>{title}</title>\
<style>body{{font:15px/1.5 -apple-system,sans-serif;max-width:34em;margin:18vh auto 0;padding:0 24px}}h1{{font-size:20px}}p{{overflow-wrap:anywhere}}</style>\
<h1>{title}</h1><p>{text}</p><p><a href=\"{address}\">Try again</a></p>",
        title = plain(title), text = plain(text), address = plain(address))
}

/// A question of the page: `alert` only tells something, `confirm` asks yes or no, `prompt` asks for words.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Kind { Alert, Confirm, Prompt }

impl Kind {
    pub fn name(self) -> &'static str {
        match self { Kind::Alert => "alert", Kind::Confirm => "confirm", Kind::Prompt => "prompt" }
    }
}

/// Who speaks, said by the program and never by the page.
pub fn speaker(site: &str, kind: Kind) -> String {
    let site = if site.is_empty() { "This page" } else { site };
    format!("{site} {}", if kind == Kind::Alert { "says" } else { "asks" })
}

/// Whether the questions of a new site are counted anew. A box holds the whole window, so pages that send the tab back and
/// forth between two sites must not start again each time; `since`: how long ago the person answered the last one.
pub fn new_count(since: Option<std::time::Duration>) -> bool {
    since.is_none_or(|since| since.as_secs() >= 10)
}

/// The page's own words, short enough for a box that must fit on the screen.
pub fn bounded(text: &str) -> String {
    let mut short: String = text.chars().take(1000).collect();
    if short.len() < text.len() { short.push('…'); }
    short
}

#[cfg(target_os = "macos")]
mod native {
    use super::*;
    use block2::{Block, RcBlock};
    use objc2::rc::{Retained, Weak};
    use objc2::runtime::{AnyObject, Bool, NSObject, ProtocolObject, Sel};
    use objc2::{class, define_class, msg_send, DefinedClass, MainThreadMarker, MainThreadOnly};
    use objc2_app_kit::{NSAlert, NSAlertFirstButtonReturn, NSControlStateValueOn, NSModalResponse, NSTextField};
    use objc2_foundation::{NSError, NSObjectProtocol, NSPoint, NSRect, NSSize, NSString};
    use objc2_web_kit::{WKFrameInfo, WKNavigation, WKNavigationAction, WKNavigationActionPolicy, WKNavigationDelegate, WKNavigationType, WKUIDelegate, WKWebView};
    use std::cell::{Cell, RefCell};

    thread_local! {
        static GOING: Cell<Going> = const { Cell::new(Going::Page) };
        static COMES: Cell<bool> = const { Cell::new(false) };
        static STANDS: RefCell<Option<String>> = const { RefCell::new(None) };
    }

    /// Only meaningful inside the tab's `on_navigation`, which WebKit's question reaches through the delegate below.
    pub fn going() -> Going { GOING.with(Cell::get) }

    /// The tab's `on_navigation` says that the page goes on: to the address it was asked about, or to the same without its
    /// tracking parameters. Without this word the address was refused.
    pub fn comes() { COMES.with(|comes| comes.set(true)); }

    /// The page that arrived or is complete, inside the tab's `on_page_load`. The address the library gives there is the
    /// view's, which is already the next one if the page is about to go elsewhere. None: no page of the web stands there.
    pub fn stands() -> Option<tauri::Url> { STANDS.with(|stands| stands.borrow().as_deref().and_then(|url| tauri::Url::parse(url).ok())) }

    #[link(name = "CoreGraphics", kind = "framework")]
    unsafe extern "C" {
        fn CGEventSourceSecondsSinceLastEventType(state: i32, event: u32) -> f64;
        fn CGEventSourceCounterForEventType(state: i32, event: u32) -> u32;
    }

    /// Whether the person clicked or pressed a key in this app a moment ago, as long as a click counts for a page in other
    /// browsers. A page cannot pretend this one.
    pub fn person_just_acted() -> bool {
        let active: bool = unsafe {
            let app: Retained<AnyObject> = msg_send![class!(NSApplication), sharedApplication];
            msg_send![&*app, isActive]
        };
        if !active { return false; } // the click or key was for another program
        // Mouse button down and up, left, right and other, and a key down, in this session.
        [1, 2, 3, 4, 25, 26, 10].into_iter().any(|event| unsafe { CGEventSourceSecondsSinceLastEventType(0, event) } < 5.0)
    }

    /// The newest click or key, as the system counts them: by the mouse buttons that went down and the keys that went up,
    /// because a key that is held goes down again and again.
    pub fn last_press() -> super::super::browser_popup::Press {
        let count = |event| unsafe { CGEventSourceCounterForEventType(0, event) };
        let ago = |event| unsafe { CGEventSourceSecondsSinceLastEventType(0, event) };
        super::super::browser_popup::Press {
            buttons: [1, 3, 25].into_iter().fold(0, |sum: u32, event| sum.wrapping_add(count(event))),
            keys: count(11),
            button_down: [1, 3, 25].into_iter().map(ago).fold(f64::INFINITY, f64::min),
            key_down: ago(10),
        }
    }

    pub struct Hooks {
        /// The way to `address` ended without a page. The second address is the page that is still open, if any.
        pub ended: Box<dyn Fn(&str, Option<&str>, Ending)>,
        /// Whether the person can answer this question of `site` now. When not, the page hears "no". The last word says
        /// whether the window itself is on the screen.
        pub ask: Box<dyn Fn(Kind, &str, &str, bool) -> bool>,
    }

    /// The address the view shows. While a page is on its way that is already the new one.
    fn address(view: &WKWebView) -> Option<String> {
        unsafe { view.URL() }.and_then(|url| url.absoluteString()).map(|url| url.to_string()).filter(|url| url.starts_with("http"))
    }

    /// The tab's place in its history.
    fn history(view: &WKWebView) -> Option<String> {
        unsafe { view.backForwardList().currentItem()?.URL().absoluteString() }.map(|url| url.to_string()).filter(|url| url.starts_with("http"))
    }

    pub struct GoingIvars {
        theirs: Weak<AnyObject>,
        hooks: std::rc::Rc<Hooks>,
        way: RefCell<Way>,
        view: Weak<WKWebView>,
        /// The address of the page that last arrived. None: what stands there says that a page did not open, or nothing does.
        came: RefCell<Option<String>>,
    }

    define_class!(
        #[unsafe(super(NSObject))]
        #[thread_kind = MainThreadOnly]
        #[ivars = GoingIvars]
        struct NeyviaPageDelegate;

        unsafe impl NSObjectProtocol for NeyviaPageDelegate {}

        impl NeyviaPageDelegate {
            /// The page may have stopped before it set out. If it was only slow, its news still comes.
            #[unsafe(method(neyviaDidItSetOut))]
            fn did_it_set_out(&self) {
                let Some(view) = self.ivars().view.load() else { return };
                if !self.ivars().way.borrow().replaced() || unsafe { view.isLoading() } { return; }
                self.ivars().way.borrow_mut().given_up();
                let wanted = self.ivars().way.borrow().to.clone();
                (self.ivars().hooks.ended)(&wanted, self.open_page(&view).as_deref(), Ending::Stayed);
            }
            #[unsafe(method(respondsToSelector:))]
            fn responds(&self, selector: Sel) -> Bool {
                let own: Bool = unsafe { msg_send![super(self), respondsToSelector: selector] };
                Bool::new(own.as_bool() || self.ivars().theirs.load().is_some_and(|theirs| unsafe { msg_send![&*theirs, respondsToSelector: selector] }))
            }
            #[unsafe(method_id(forwardingTargetForSelector:))]
            fn hand_on(&self, _selector: Sel) -> Option<Retained<AnyObject>> { self.ivars().theirs.load() }
        }

        unsafe impl WKNavigationDelegate for NeyviaPageDelegate {
            #[unsafe(method(webView:decidePolicyForNavigationAction:decisionHandler:))]
            fn decide(&self, view: &WKWebView, action: &WKNavigationAction, answer: &Block<dyn Fn(WKNavigationActionPolicy)>) {
                let to = unsafe { action.request().URL() }.and_then(|url| url.absoluteString()).map(|url| url.to_string()).unwrap_or_default();
                let going = unsafe {
                    match action.targetFrame() {
                        Some(frame) if frame.isMainFrame() => {
                            let again = action.navigationType() == WKNavigationType::Reload;
                            let asking = frame.request().URL().and_then(|url| url.absoluteString()).map(|url| url.to_string()).unwrap_or_default();
                            if self.open_page(view).is_some_and(|open| same_page(&asking, &open, &to, again)) { Going::SamePage } else {
                                let method = action.request().HTTPMethod().map(|method| method.to_string());
                                if method.is_some_and(|method| method != "GET") { Going::Sent }
                                else if again || action.navigationType() == WKNavigationType::BackForward { Going::Again }
                                else { Going::Page }
                            }
                        }
                        _ => Going::Elsewhere,
                    }
                };
                match self.ivars().theirs.load() {
                    Some(theirs) => {
                        GOING.with(|now| now.set(going));
                        COMES.with(|comes| comes.set(false));
                        let _: () = unsafe { msg_send![&*theirs, webView: view, decidePolicyForNavigationAction: action, decisionHandler: answer] };
                        GOING.with(|now| now.set(Going::Page));
                        if COMES.with(Cell::take) {
                            self.ivars().way.borrow_mut().asked(to);
                            let look = objc2::sel!(neyviaDidItSetOut);
                            let nothing: Option<&AnyObject> = None;
                            let _: () = unsafe { msg_send![class!(NSObject), cancelPreviousPerformRequestsWithTarget: self, selector: look, object: nothing] };
                            let _: () = unsafe { msg_send![self, performSelector: look, withObject: nothing, afterDelay: 2.0f64] };
                        }
                    }
                    None => answer.call((WKNavigationActionPolicy::Cancel,)), // the tab is closing
                }
            }
            #[unsafe(method(webView:didStartProvisionalNavigation:))]
            fn sets_out(&self, _view: &WKWebView, _navigation: Option<&WKNavigation>) { self.ivars().way.borrow_mut().set_out(); }
            // The library's delegate does not listen to this one, so there is nobody to hand it on to.
            #[unsafe(method(webView:didReceiveServerRedirectForProvisionalNavigation:))]
            fn is_sent_on(&self, _view: &WKWebView, _navigation: Option<&WKNavigation>) { self.ivars().way.borrow_mut().set_out(); }
            #[unsafe(method(webView:didCommitNavigation:))]
            fn arrives(&self, view: &WKWebView, navigation: Option<&WKNavigation>) {
                let came = self.ivars().way.borrow().arrived(address(view), history(view));
                STANDS.with(|stands| stands.replace(came.clone()));
                self.ivars().came.replace(came);
                let Some(theirs) = self.ivars().theirs.load() else { return };
                if unsafe { msg_send![&*theirs, respondsToSelector: objc2::sel!(webView:didCommitNavigation:)] } {
                    let _: () = unsafe { msg_send![&*theirs, webView: view, didCommitNavigation: navigation] };
                }
            }
            #[unsafe(method(webView:didFinishNavigation:))]
            fn is_complete(&self, view: &WKWebView, navigation: Option<&WKNavigation>) {
                STANDS.with(|stands| stands.replace(self.open_page(view)));
                let Some(theirs) = self.ivars().theirs.load() else { return };
                if unsafe { msg_send![&*theirs, respondsToSelector: objc2::sel!(webView:didFinishNavigation:)] } {
                    let _: () = unsafe { msg_send![&*theirs, webView: view, didFinishNavigation: navigation] };
                }
            }
            #[unsafe(method(webView:didFailProvisionalNavigation:withError:))]
            fn did_not_open(&self, view: &WKWebView, _navigation: Option<&WKNavigation>, error: &NSError) {
                self.ended(view, error);
            }
            #[unsafe(method(webView:didFailNavigation:withError:))]
            fn broke_off(&self, view: &WKWebView, _navigation: Option<&WKNavigation>, error: &NSError) {
                // The page is there, only not all of it: it stays, and it is no longer loading, unless it goes elsewhere.
                let open = self.open_page(view);
                if !self.ivars().way.borrow().replaced() && !unsafe { view.isLoading() } {
                    (self.ivars().hooks.ended)(open.as_deref().unwrap_or(""), open.as_deref(), Ending::Stayed);
                }
                log::info!("a page in the browser broke off: {} {}", error.domain(), error.code());
            }
        }
    );

    impl NeyviaPageDelegate {
        fn open_page(&self, view: &WKWebView) -> Option<String> {
            standing(self.ivars().came.borrow().as_deref(), unsafe { view.isLoading() }, address(view), history(view))
        }
        fn ended(&self, view: &WKWebView, error: &NSError) {
            let wanted = self.ivars().way.borrow().to.clone();
            let open = self.open_page(view);
            let ending = self.ivars().way.borrow().ended(&error.domain().to_string(), error.code(), unsafe { view.isLoading() });
            let instead = match &ending {
                Ending::Failed(why) => Some(("This page did not open", why.as_str())),
                Ending::Stayed if open.is_none() => Some(("There is no page here", "This address has no page to show. If it is a file, it is among your downloads.")),
                _ => None,
            };
            if let Some((title, text)) = instead {
                let page = instead_of_a_page(title, text, &wanted);
                unsafe { view.loadHTMLString_baseURL(&NSString::from_str(&page), None) };
            }
            (self.ivars().hooks.ended)(&wanted, open.as_deref(), ending);
        }
    }

    pub struct AskIvars {
        theirs: Weak<AnyObject>,
        hooks: std::rc::Rc<Hooks>,
        /// How often the page of this site asked, its frames included, and whether the person has had enough of it.
        site: RefCell<String>,
        asked: Cell<u32>,
        answered: std::rc::Rc<Cell<Option<std::time::Instant>>>,
        enough: std::rc::Rc<Cell<bool>>,
    }

    define_class!(
        #[unsafe(super(NSObject))]
        #[thread_kind = MainThreadOnly]
        #[ivars = AskIvars]
        struct NeyviaQuestionDelegate;

        unsafe impl NSObjectProtocol for NeyviaQuestionDelegate {}

        impl NeyviaQuestionDelegate {
            #[unsafe(method(respondsToSelector:))]
            fn responds(&self, selector: Sel) -> Bool {
                let own: Bool = unsafe { msg_send![super(self), respondsToSelector: selector] };
                Bool::new(own.as_bool() || self.ivars().theirs.load().is_some_and(|theirs| unsafe { msg_send![&*theirs, respondsToSelector: selector] }))
            }
            #[unsafe(method_id(forwardingTargetForSelector:))]
            fn hand_on(&self, _selector: Sel) -> Option<Retained<AnyObject>> { self.ivars().theirs.load() }
        }

        unsafe impl WKUIDelegate for NeyviaQuestionDelegate {
            #[unsafe(method(webView:runJavaScriptAlertPanelWithMessage:initiatedByFrame:completionHandler:))]
            fn alert(&self, view: &WKWebView, text: &NSString, frame: &WKFrameInfo, done: &Block<dyn Fn()>) {
                let done = done.copy();
                self.question(view, Kind::Alert, text, None, frame, move |_| done.call(()));
            }
            #[unsafe(method(webView:runJavaScriptConfirmPanelWithMessage:initiatedByFrame:completionHandler:))]
            fn confirm(&self, view: &WKWebView, text: &NSString, frame: &WKFrameInfo, done: &Block<dyn Fn(Bool)>) {
                let done = done.copy();
                self.question(view, Kind::Confirm, text, None, frame, move |answer| done.call((Bool::new(answer.is_some()),)));
            }
            #[unsafe(method(webView:runJavaScriptTextInputPanelWithPrompt:defaultText:initiatedByFrame:completionHandler:))]
            fn prompt(&self, view: &WKWebView, text: &NSString, usual: Option<&NSString>, frame: &WKFrameInfo, done: &Block<dyn Fn(*mut NSString)>) {
                let done = done.copy();
                self.question(view, Kind::Prompt, text, usual, frame, move |answer| {
                    done.call((answer.as_ref().map_or(std::ptr::null_mut(), |words| Retained::as_ptr(words).cast_mut()),));
                });
            }
        }
    );

    impl NeyviaQuestionDelegate {
        /// `answer` hears the person's words (empty for a plain yes), or nothing for "no". WebKit needs exactly one answer.
        fn question(&self, view: &WKWebView, kind: Kind, text: &NSString, usual: Option<&NSString>, frame: &WKFrameInfo,
                    answer: impl Fn(Option<Retained<NSString>>) + 'static) {
            let own = self.ivars();
            let site = unsafe { frame.securityOrigin().host() }.to_string();
            let text = bounded(&text.to_string());
            let page = address(view).and_then(|page| tauri::Url::parse(&page).ok()?.host_str().map(str::to_owned)).unwrap_or_default();
            if *own.site.borrow() != page {
                own.site.replace(page);
                if new_count(own.answered.get().map(|at| at.elapsed())) {
                    own.asked.set(0);
                    own.enough.set(false);
                }
            }
            own.asked.set(own.asked.get().saturating_add(1));
            // A page can ask without end: after the person had enough nothing more is shown or reported.
            let on_screen = view.window().is_some_and(|window| window.isVisible());
            if own.enough.get() || !(own.hooks.ask)(kind, &site, if own.asked.get() > 20 { "" } else { &text }, on_screen) {
                return answer(None);
            }
            let (Some(window), Some(main)) = (view.window(), MainThreadMarker::new()) else { return answer(None) };
            let alert = NSAlert::new(main);
            alert.setMessageText(&NSString::from_str(&speaker(&site, kind)));
            alert.setInformativeText(&NSString::from_str(&text));
            alert.addButtonWithTitle(&NSString::from_str("OK"));
            if kind != Kind::Alert { alert.addButtonWithTitle(&NSString::from_str("Cancel")); }
            let field = (kind == Kind::Prompt).then(|| {
                let field = NSTextField::textFieldWithString(usual.unwrap_or(&NSString::new()), main);
                field.setFrame(NSRect::new(NSPoint::new(0., 0.), NSSize::new(260., 24.)));
                alert.setAccessoryView(Some(&field));
                alert.window().setInitialFirstResponder(Some(&field));
                field
            });
            if own.asked.get() > 1 {
                alert.setShowsSuppressionButton(true);
                if let Some(button) = alert.suppressionButton() { button.setTitle(&NSString::from_str("Don't show more messages from this page")); }
            }
            let (kept, enough, answered) = (alert.clone(), own.enough.clone(), own.answered.clone());
            let closed = RcBlock::new(move |response: NSModalResponse| {
                if kept.suppressionButton().is_some_and(|button| button.state() == NSControlStateValueOn) { enough.set(true); }
                answered.set(Some(std::time::Instant::now()));
                let yes = response == NSAlertFirstButtonReturn;
                answer(yes.then(|| field.as_ref().map_or_else(NSString::new, |field| field.stringValue())));
            });
            alert.beginSheetModalForWindow_completionHandler(&window, Some(&closed));
        }
    }

    /// Stand in front of the library's delegates for this tab. They hold the view, so they are only looked up here: held,
    /// a closed tab would never go away.
    ///
    /// # Safety
    /// `view` is the tab's live WKWebView, and this runs on the main thread.
    pub unsafe fn attach(view: *mut std::ffi::c_void, hooks: Hooks) -> Result<(), String> {
        static PAGE: u8 = 0;
        static QUESTION: u8 = 1;
        let main = MainThreadMarker::new().ok_or("The browser works on the main thread only")?;
        let view: &WKWebView = (view as *const WKWebView).as_ref().ok_or("The tab has no web view")?;
        // Like other browsers: no window that nobody clicked for.
        view.configuration().preferences().setJavaScriptCanOpenWindowsAutomatically(false);
        let hooks = std::rc::Rc::new(hooks);
        let theirs: Option<Retained<AnyObject>> = msg_send![view, navigationDelegate];
        let theirs = theirs.ok_or("The tab's web view does not report where it goes")?;
        let page = NeyviaPageDelegate::alloc(main).set_ivars(GoingIvars { theirs: Weak::from_retained(&theirs), hooks: hooks.clone(), way: RefCell::default(),
            view: Weak::from_retained(&objc2::Message::retain(view)), came: RefCell::default() });
        let page: Retained<NeyviaPageDelegate> = msg_send![super(page), init];
        let theirs: Option<Retained<AnyObject>> = msg_send![view, UIDelegate];
        let theirs = theirs.ok_or("The tab's web view does not report what it asks")?;
        let question = NeyviaQuestionDelegate::alloc(main).set_ivars(AskIvars { theirs: Weak::from_retained(&theirs), hooks,
            site: RefCell::default(), asked: Cell::new(0), answered: std::rc::Rc::default(), enough: std::rc::Rc::default() });
        let question: Retained<NeyviaQuestionDelegate> = msg_send![super(question), init];
        // The view does not keep its delegates alive, so they are tied to its life.
        let tie = |key: &'static u8, value: *const AnyObject| objc2::ffi::objc_setAssociatedObject(
            (view as *const WKWebView).cast_mut().cast(), (key as *const u8).cast(), value.cast_mut(), objc2::ffi::OBJC_ASSOCIATION_RETAIN_NONATOMIC);
        tie(&PAGE, Retained::as_ptr(&page).cast());
        tie(&QUESTION, Retained::as_ptr(&question).cast());
        view.setNavigationDelegate(Some(ProtocolObject::from_ref(&*page)));
        view.setUIDelegate(Some(ProtocolObject::from_ref(&*question)));
        Ok(())
    }

    /// The person's way back from a page that did not open: the page before it is still the current one in the tab's
    /// history, because what stands there instead is no page. False: go back as usual.
    ///
    /// # Safety
    /// `view` is the tab's live WKWebView, and this runs on the main thread.
    pub unsafe fn back_to_the_page_before(view: *mut std::ffi::c_void) -> bool {
        let Some(view) = (view as *const WKWebView).as_ref() else { return false };
        if address(view).is_some() { return false; }
        let Some(item) = view.backForwardList().currentItem() else { return false };
        let address = item.URL();
        view.loadRequest(&objc2_foundation::NSURLRequest::requestWithURL(&address)).is_some()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_frame_shows_web_pages_and_what_its_page_wrote_and_nothing_of_this_mac() {
        assert!(["http", "https", "about", "blob", "data"].into_iter().all(frame_may_open));
        assert!(!["file", "javascript", "ftp", "tauri", "neyvia", "x-apple.systempreferences"].into_iter().any(frame_may_open));
    }

    #[test]
    fn only_a_link_within_the_page_loads_nothing() {
        for asking in ["about:blank", "", "https://a.example/other"] {
            assert!(same_page(asking, "https://a.example/x", "https://a.example/x#part", false));
            assert!(same_page(asking, "https://a.example/x#one", "https://a.example/x#two", false));
            assert!(!same_page(asking, "https://a.example/x", "https://a.example/y#part", false));
            assert!(!same_page(asking, "https://a.example/x", "https://a.example/x", false));
            assert!(!same_page(asking, "https://a.example/x#one", "https://a.example/x#one", true));
        }
    }

    /// Until `url` 2.5.9 such an address used up the stack, which ended the whole program.
    #[test]
    fn an_address_made_of_very_many_blobs_does_not_end_the_program() {
        let nested = format!("{}https://a.example/", "blob:".repeat(200_000));
        assert_ne!(site(&nested).as_deref(), Some("https://bank.example"));
    }

    #[test]
    fn a_page_of_another_site_never_counts_as_being_on_the_address_it_asks_for() {
        for asking in ["https://bad.example/", "http://bank.example/", "https://bank.example:8443/"] {
            assert!(!same_page(asking, "https://bank.example/slow", "https://bank.example/slow#x", false), "{asking}");
        }
    }

    #[test]
    fn a_page_that_does_not_come_says_why() {
        let end = |domain: &str, code| ending(domain, code, false, "https://shop.example/a?token=1");
        assert_eq!(end("WebKitErrorDomain", 102), Ending::Stayed); // a file came instead
        assert_eq!(end("WebKitErrorDomain", 204), Ending::Stayed);
        assert_eq!(end("NSURLErrorDomain", -999), Ending::Stayed);
        assert_eq!(ending("NSURLErrorDomain", -999, true, "https://shop.example/"), Ending::Replaced);
        for code in [-1001, -1003, -1004, -1007, -1202, -1] {
            let Ending::Failed(why) = end("NSURLErrorDomain", code) else { panic!("{code}") };
            assert!(why.contains("shop.example") && !why.contains("token"), "{why}");
        }
        assert!(matches!(end("NSURLErrorDomain", -1009), Ending::Failed(why) if why.contains("not connected to the internet")));
        assert!(matches!(ending("X", 1, false, "nonsense"), Ending::Failed(why) if why.starts_with("This site")));
    }

    #[test]
    fn an_end_is_told_about_the_way_it_belongs_to_and_every_way_has_one() {
        let (stopped, policy): (&str, &str) = ("NSURLErrorDomain", "WebKitErrorDomain");
        let mut way = Way::default();
        way.asked("https://a.example/go".into());
        way.set_out();
        assert_eq!(way.ended(stopped, -999, false), Ending::Stayed); // the page or the person stopped it
        // The site sends it on, and it is stopped after that: still told.
        way.asked("https://b.example/".into());
        way.set_out();
        assert_eq!(way.ended(stopped, -999, false), Ending::Stayed);
        assert_eq!(way.ended(policy, 102, false), Ending::Stayed); // or a file came there
        assert!(matches!(way.ended(stopped, -1004, false), Ending::Failed(why) if why.starts_with("b.example")));
        // Sent on to an address that is opened without its parameters, or another link is clicked: whatever the old way
        // still says, it is not the end of the new one.
        way.asked("https://c.example/?utm_source=x".into());
        for (domain, code) in [(policy, 102), (policy, 204), (stopped, -999), (stopped, -1001)] {
            assert_eq!(way.ended(domain, code, false), Ending::Replaced);
        }
        way.asked("https://c.example/".into());
        way.set_out();
        assert!(!way.replaced() && way.to == "https://c.example/");
        assert_eq!(way.ended(policy, 102, false), Ending::Stayed);
        // Sent on to an address that Neyvia refuses: nothing is asked for, so the end is told.
        way.asked("https://d.example/".into());
        way.set_out();
        assert_eq!(way.ended(policy, 102, false), Ending::Stayed);
        // It takes the wish back before it sets out: whoever looks a moment later sees that nothing set out.
        way.asked("https://e.example/".into());
        assert!(way.replaced());
        way.given_up();
        assert!(!way.replaced());
    }

    #[test]
    fn a_page_arrives_under_its_own_address_whatever_was_asked_for_meanwhile() {
        let (shop, bank) = ("https://shop.example/a", "https://bank.example/");
        let mut way = Way::default();
        way.asked(shop.into());
        way.set_out();
        let at = |way: &Way, view: &str, history: &str| way.arrived(Some(view.into()), Some(history.into())).unwrap();
        assert_eq!(at(&way, shop, shop), shop);
        way.asked(bank.into());
        assert_eq!(at(&way, bank, shop), shop); // somebody opens the bank while the shop's page comes
        way.given_up();
        assert_eq!(at(&way, shop, bank), shop); // the page asked to go back to the bank while it was coming
        assert_eq!(way.arrived(None, Some(bank.into())), None); // what stands there says that a page did not open
        assert_eq!(at(&way, "https://www.shop.example/a", "https://www.shop.example/a"), "https://www.shop.example/a");
    }

    #[test]
    fn the_page_that_stands_there_is_never_one_of_another_site_that_did_not_arrive() {
        let (shop, bank) = ("https://shop.example/a", "https://bank.example/");
        let at = |on_its_way, view: &str, history: &str| standing(Some(shop), on_its_way, Some(view.into()), Some(history.into())).unwrap();
        // The page asks to go back to the bank and takes that back, or a file comes: the history already says the bank.
        assert_eq!(at(false, shop, bank), shop);
        assert_eq!(at(true, bank, bank), shop);
        assert_eq!(at(true, bank, shop), shop); // the bank's page is on its way
        assert_eq!(at(true, "https://shop.example.evil.example/", "http://shop.example/a"), shop);
        // The page gave itself another address, as many do without loading anything.
        assert_eq!(at(false, "https://shop.example/b", "https://shop.example/b"), "https://shop.example/b");
        assert_eq!(at(true, bank, "https://shop.example/b"), "https://shop.example/b");
        assert_eq!(standing(Some(shop), false, None, None).as_deref(), Some(shop));
        // Nothing arrived yet, or what stands there says that a page did not open.
        assert_eq!(standing(None, false, None, Some(bank.into())), None);
    }

    #[test]
    fn an_address_never_becomes_part_of_the_page_that_says_it_did_not_open() {
        let page = instead_of_a_page("Not open", "a <b> & c", "https://x.example/\"><script>alert(1)</script>");
        assert!(!page.contains("<script>") && !page.contains("<b>"));
        assert!(page.contains("a &lt;b&gt; &amp; c") && page.contains("href=\"https://x.example/&quot;&gt;&lt;script&gt;"));
    }

    #[test]
    fn a_question_names_its_site_and_fits_in_a_box() {
        assert_eq!(speaker("bank.example", Kind::Confirm), "bank.example asks");
        assert_eq!(speaker("bank.example", Kind::Alert), "bank.example says");
        assert_eq!(speaker("", Kind::Prompt), "This page asks");
        assert!(new_count(None) && new_count(Some(std::time::Duration::from_secs(60))));
        assert!(!new_count(Some(std::time::Duration::from_secs(1))));
        assert_eq!(bounded("short"), "short");
        assert_eq!(bounded(&"é".repeat(5000)).chars().count(), 1001);
    }
}

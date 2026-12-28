//! What a page in Neyvia's browser gets when it opens a window (`window.open`, a link for a new window).
//!
//! It never gets a real one. A web address opens as a tab of its own, without a tie to the page that asked: a sign-in or
//! payment that has to report back does not finish there. Anything else, such as an empty window the page wants to fill
//! for printing, is not opened. The service keeps a sentence for the person in both cases (`neyvia_browser.py`).
use serde_json::{json, Value};
use std::time::Instant;

/// `own_window`: the page asked for a window of a certain size or place, as sign-in and payment pages do. `click`: which
/// click or key of the person was behind it (`Clicks`), or that there was none, if the system says so. The service opens
/// nothing that nobody asked for, and one window for each click.
pub fn event(tab: &str, url: &tauri::Url, own_window: bool, click: Option<Option<u64>>) -> Value {
    if matches!(url.scheme(), "http" | "https") {
        json!({"type": "new_tab", "tabId": tab, "url": url.as_str(), "ownWindow": own_window, "clicked": click.map(|click| click.is_some()), "click": click.flatten()})
    } else {
        json!({"type": "popup_blocked", "tabId": tab})
    }
}

/// What a Mac says about the newest click or key: how many mouse buttons went down and how many keys went up since it
/// started, and how many seconds ago a button and a key last went down.
#[cfg_attr(windows, allow(dead_code))]
pub struct Press { pub buttons: u32, pub keys: u32, pub button_down: f64, pub key_down: f64 }

/// Gives every click or key a number of its own, so that the windows a page asks for can be counted by click. The number is
/// the time it was first seen, in milliseconds: it does not come again after Neyvia was opened anew.
#[derive(Default)]
#[cfg_attr(not(any(windows, target_os = "macos")), allow(dead_code))]
pub struct Clicks {
    /// The newest number, when a window was last asked for with it, and what the system said when it was new.
    last: Option<(u64, Instant, Option<Press>)>,
}

#[cfg_attr(not(any(windows, target_os = "macos")), allow(dead_code))]
impl Clicks {
    /// The number of the click behind a window that a page asks for `now`. Without a `press` the system itself lets a page
    /// have one window for each click (Windows), and only what comes in one go, faster than anyone clicks, is one click.
    pub fn number(&mut self, press: Option<Press>, now: Instant) -> u64 {
        if let Some((number, at, first)) = &mut self.last {
            let since = now.saturating_duration_since(*at).as_secs_f64();
            let same = match (first, &press) {
                // A key that went down since then is a new press, unless it is the same key, held and not let go yet.
                (Some(first), Some(press)) => first.buttons == press.buttons
                    && (press.key_down >= since || first.key_down < first.button_down && first.keys == press.keys),
                _ => since < 0.05,
            };
            if same {
                *at = now;
                return *number;
            }
        }
        let time = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |time| time.as_millis() as u64);
        let number = self.last.as_ref().map_or(time, |(number, ..)| time.max(number + 1));
        self.last = Some((number, now, press));
        number
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_window_a_page_asks_for_is_a_tab_or_is_reported_never_dropped_in_silence() {
        let of = |url: &str, own| event("tab-1", &tauri::Url::parse(url).unwrap(), own, Some(Some(7)));
        assert_eq!(of("https://signin.example/start?state=1", true),
            json!({"type": "new_tab", "tabId": "tab-1", "url": "https://signin.example/start?state=1", "ownWindow": true, "clicked": true, "click": 7}));
        let none = |click| event("tab-1", &tauri::Url::parse("https://a.example/").unwrap(), false, click);
        assert_eq!((none(Some(None))["clicked"].clone(), none(Some(None))["click"].clone()), (json!(false), Value::Null));
        assert_eq!(none(None)["clicked"], Value::Null); // a system that does not say
        assert_eq!(of("https://news.example/2", false)["ownWindow"], false);
        for other in ["about:blank", "blob:https://bank.example/1b2c", "data:text/html,secret", "mailto:a@b.example"] {
            assert_eq!(of(other, true), json!({"type": "popup_blocked", "tabId": "tab-1"}), "{other}");
        }
    }

    #[test]
    fn windows_are_counted_by_click_however_fast_the_clicks_come() {
        let start = Instant::now();
        let at = |ms: u64| start + std::time::Duration::from_millis(ms);
        let mut clicks = Clicks::default();
        // (when, buttons that went down, keys that went up, seconds since a button and since a key last went down)
        let mut mac = |ms, buttons, keys, button_down, key_down| clicks.number(Some(Press { buttons, keys, button_down, key_down }), at(ms));
        let first = mac(0, 1, 0, 0.1, 90.);
        assert_eq!(mac(1, 1, 0, 0.101, 90.), first);
        assert_eq!(mac(4900, 1, 0, 5., 95.), first); // the page waits and tries once more with the same click
        let second = mac(5000, 2, 0, 0.1, 95.);
        assert!(second > first);
        let third = mac(5150, 3, 0, 0.1, 95.); // the next link, a moment later
        assert!(third > second);
        // A key: when it goes down, while it is held, and when it goes up. Then the next one, also one no window was asked for before.
        let key = mac(9000, 3, 0, 4., 0.01);
        assert!(key > third);
        for (ms, keys, down) in [(9100, 0, 0.11), (9600, 0, 0.01), (9630, 0, 0.01), (9700, 1, 0.08), (9720, 1, 0.1)] {
            assert_eq!(mac(ms, 3, keys, 5., down), key, "{ms}");
        }
        let next = mac(9900, 3, 1, 5., 0.01);
        assert!(next > key && mac(10200, 3, 2, 5., 0.01) > next);

        let mut clicks = Clicks::default();
        let mut windows = |ms| clicks.number(None, at(ms));
        let first = windows(0);
        assert_eq!([windows(2), windows(30), windows(60)], [first; 3]); // one go
        let second = windows(360);
        assert!(second > first && windows(660) > second);
    }
}

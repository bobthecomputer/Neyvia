"""Explicit host integration for reviewed static apps, without editing their snapshots."""
import json
import re

SCROLL_DEVICE = b'''// Scroll Study in Neyvia keeps its real IndexedDB courses and progress.
// Online sync is unavailable in this host. Refuse it without sending dead API calls.
(() => {
  const cloud = window.SSCloud;
  if (!cloud) throw new Error("This Scroll Study version has no device library integration");
  const unavailable = async () => { throw new Error("Online sync is not connected in Neyvia. Your courses and progress stay on this device."); };
  cloud.account = async () => ({ available: false }); // the app's own device-library screen
  cloud.remembered = () => "";
  for (const action of ["auto", "list", "get", "save", "flush", "sync", "signIn", "signUp", "signOut", "pushProgress", "pullProgress"]) cloud[action] = unavailable;
  // cloud.queue still writes the real device outbox; there is no success response for sync.
  document.addEventListener("DOMContentLoaded", () => {
    const note = document.createElement("p");
    note.className = "ss-neyvia-device";
    note.textContent = "Saved on this device. Online sync is not connected.";
    note.style.cssText = "margin:0;padding:6px 16px;font:12px/1.5 system-ui;color:inherit;opacity:.8";
    document.querySelector(".ss-top")?.appendChild(note);
  }, { once: true });
})();'''

# An app that runs apart has an opaque origin: reading localStorage there throws. This puts a working one in its place,
# before the app's own scripts. Neyvia keeps the saved texts for this app and account only (SourceMarketplace.app_data).
APART_STORAGE = b"""(() => {
  const LIMIT = 5000000, PAUSE = 200, LEFT = "neyvia-left:";
  const storage = (data, changed) => {
    let size = 0;
    for (const [name, text] of data) size += name.length + text.length;
    const put = (name, text) => {
      const old = data.has(name) ? name.length + data.get(name).length : 0, next = text === null ? 0 : name.length + text.length;
      if (text !== null && size - old + next > LIMIT) throw new DOMException("This app's storage is full", "QuotaExceededError");
      if (text === null) data.delete(name); else data.set(name, text);
      size += next - old;
      changed(name, text);
    };
    const api = {
      getItem: name => data.get(String(name)) ?? null,
      setItem: (name, text) => put(String(name), String(text)),
      removeItem: name => { if (data.has(String(name))) put(String(name), null); },
      clear: () => { for (const name of [...data.keys()]) put(name, null); },
      key: index => [...data.keys()][index] ?? null,
    };
    Object.defineProperty(api, "length", { get: () => data.size, configurable: true });
    return new Proxy(api, {
      get: (target, name) => name in target ? target[name] : data.get(name),
      set: (target, name, text) => { put(String(name), String(text)); return true; },
      has: (target, name) => name in target || data.has(name),
      deleteProperty: (target, name) => { if (data.has(name)) put(name, null); return true; },
      ownKeys: () => [...data.keys()],
      getOwnPropertyDescriptor: (target, name) => data.has(name)
        ? { value: data.get(name), writable: true, enumerable: true, configurable: true } : undefined,
    });
  };
  const address = new URL(__ADDRESS__, location.href).href, saved = new Map(__SAVED__);
  let waiting = new Map(), session = new Map(), sending = null, timer = 0, pause = PAUSE;
  // When a page hears that it ends, the app's next page is already loaded. What it changed last, and its sessionStorage,
  // reach that page in the window's name, the one thing the two share.
  if (window.name.startsWith(LEFT)) try {
    const [name, changes, texts] = JSON.parse(window.name.slice(LEFT.length));
    window.name = name; waiting = new Map(changes); session = new Map(texts);
    for (const [key, text] of waiting) if (text === null) saved.delete(key); else saved.set(key, text);
  } catch { window.name = ""; }
  const send = (changes, leaving) => {
    const body = new TextEncoder().encode(JSON.stringify([...changes]));
    return fetch(address, { method: "POST", headers: { "Content-Type": "text/plain" }, body, keepalive: leaving && body.length < 60000 });
  };
  const soon = () => { if (!timer) timer = setTimeout(save, pause); };
  const save = () => {
    timer = 0;
    if (!waiting.size || sending) return;
    const part = sending = waiting;
    waiting = new Map();
    send(part, false)
      .then(answer => { if (!answer.ok && answer.status !== 400) throw new Error("not saved"); pause = PAUSE; })
      .catch(() => { waiting = new Map([...part, ...waiting]); pause = Math.min(pause * 2, 30000); })
      .finally(() => { sending = null; if (waiting.size) soon(); });
  };
  const put = (name, value) => { try { Object.defineProperty(window, name, { value, configurable: true }); } catch { /* the app sees none */ } };
  put("localStorage", storage(saved, (name, text) => { waiting.set(name, text); soon(); }));
  put("sessionStorage", storage(session, () => {}));
  if (waiting.size) soon();
  addEventListener("pagehide", () => {
    const left = new Map([...(sending || []), ...waiting]);
    if (left.size) send(left, true).catch(() => {});
    if (left.size || session.size) window.name = LEFT + JSON.stringify([window.name, [...left], [...session]]);
  });
  addEventListener("pageshow", event => { if (event.persisted) location.reload(); });  // shown again from memory, with old texts
})();"""


# Neyvia's own page between the interface and an App Factory preview. Previews used to run on the owner's origin and kept
# their data in that browser's localStorage; the preview's own page cannot read it, so this one brings it over, once.
# An app that returns results to the interface stays in a frame of this page, which passes on that one message: the
# interface takes it only from Neyvia's own origin.
BRING_OVER = b"""(() => {
  const own = new URL(__ADDRESS__, location.href), kept = new Map(__KEPT__), start = __NAMES__, done = __DONE__;
  own.search = location.search; own.hash = location.hash;
  const open = () => {
    if (!__RETURNS__ || parent === window) return location.replace(own.href);
    const frame = Object.assign(document.createElement("iframe"), { src: own.href, title: "App" });
    frame.style.cssText = "position:fixed;inset:0;width:100%;height:100%;border:0";
    addEventListener("message", event => {
      if (event.source === frame.contentWindow && event.data?.type === __RETURNS__) parent.postMessage(event.data, location.origin);
    });
    document.body.replaceChildren(frame);
  };
  const finish = () => { try { localStorage.setItem(done, "1"); } catch { /* asked again next time */ } open(); };
  const old = [];
  try {
    if (localStorage.getItem(done)) return open();
    for (const name of Object.keys(localStorage)) {
      if (name.startsWith(start) && /^[^.]+[.]v\\d+$/.test(name.slice(start.length))) old.push([name, localStorage.getItem(name)]);
    }
  } catch { return open(); }
  const other = old.filter(([name, text]) => kept.get(name) !== text && text !== "[]");
  if (!other.length) return old.length ? finish() : open();
  const bring = () => fetch(__STORAGE__, { method: "POST", headers: { "Content-Type": "text/plain" }, body: JSON.stringify(other) })
    .then(answer => { if (!answer.ok) throw new Error("not saved"); finish(); })
    .catch(() => ask("Neyvia could not bring over what this browser kept for this app. It is still in this browser.", ["Try again", bring], ["Open the app without it", open]));
  const ask = (text, ...choices) => {
    document.body.replaceChildren(Object.assign(document.createElement("p"), { textContent: text }),
      ...choices.map(([label, run]) => Object.assign(document.createElement("button"), { textContent: label, onclick: run })));
  };
  if (other.some(([name]) => kept.has(name))) ask("This browser kept different data for this app from an earlier version of Neyvia. Which should the app use? Using this browser's replaces what the app shows now.",
    ["What the app shows now", finish], ["What this browser kept", bring]);
  else bring();
})();"""


def _filled(script, **values):
    """The script with these values in it, each only where the script names it: a value may itself hold such a name (an app
    chooses its files' names and its data), and no text can end the script element."""
    words = {name.encode(): json.dumps(value).replace("<", "\\u003c").encode() for name, value in values.items()}
    return re.sub(rb"__(" + b"|".join(words) + rb")__", lambda found: words[found[1]], script)


def data_script(address, saved):
    return _filled(APART_STORAGE, ADDRESS=address, SAVED=list(saved.items()))


def keep_data(address, saved, body):
    """The page of an app that runs apart, with the storage above ahead of everything the app loads."""
    return with_script(data_script(address, saved), body)


def with_script(script, body):
    script = b"<script>" + script + b"</script>"
    for pattern in (rb"<head(?:\s[^>]*)?>", rb"<html(?:\s[^>]*)?>", rb"<!doctype[^>]*>"):
        found = re.search(pattern, body, re.IGNORECASE)
        if found:
            return body[:found.end()] + script + body[found.end():]
    return script + body


def bring_over_page(address, storage, kept, app_id, moved, returns=""):
    """(the page above, its script) for one preview: only the names App Factory itself gives that app's data. `moved` names
    the job and the account, since every account that used this browser saw that data and may bring it over once.
    `returns` is the kind of message this app may send to the interface."""
    script = _filled(BRING_OVER, ADDRESS=address, STORAGE=storage, KEPT=list(kept.items()), NAMES=f"neyvia.app-factory.{app_id}.",
                     DONE=f"neyvia.app-factory-moved.{moved}", RETURNS=returns)
    return (b'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Opening the app</title>'
            b"<style>body{font:15px/1.5 system-ui;margin:12vh auto;padding:0 24px;max-width:30rem;color-scheme:light dark}"
            b"button{font:inherit;margin:0 8px 8px 0;padding:8px 14px}</style><body><script>" + script + b"</script>"), script


def adapt_html(identity, item, body):
    if item.get("hostAdapter") != "scroll-study-device":
        return body
    marker = b'<script src="cloud.js"></script>'
    if marker not in body:
        raise ValueError("This Scroll Study screen no longer supports the device-library adapter")
    script = ('<script src="/api/application/' + identity + '/__neyvia_device__.js"></script>').encode()
    return body.replace(marker, marker + script, 1)


def adapt_script(item, body):
    """Use the app's device library when accounts are unavailable in this host.

    The reviewed upstream versions only select it for a configured-but-unready
    account server. No snapshot is rewritten and no account result is fabricated.
    """
    if item.get("hostAdapter") != "scroll-study-device":
        return body
    marker = b"if(acct.available && !acct.ready && !acct.offline)"
    if marker not in body:
        raise ValueError("This Scroll Study version no longer supports the device library")
    worker = b'if ("serviceWorker" in navigator && !navigator.webdriver &&'
    if worker not in body:
        raise ValueError("This Scroll Study version no longer supports host-managed updates")
    # A worker's cached files would bypass the host's enable/hash/update checks.
    # Neyvia owns installation; keep the device database and leave PWA installation off.
    return body.replace(marker, b"if(!acct.available || (!acct.ready && !acct.offline))", 1).replace(worker, b"if (false &&", 1)

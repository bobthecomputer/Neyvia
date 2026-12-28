// Neyvia shield, page side: ad slots hidden and YouTube's ads skipped. Ported from Search
// (https://github.com/driceroland/Search, Sources/Search/Shield.swift and YouTubeAds.swift).
//
// MIT License. Copyright (c) 2026 Office Commun
// Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
// documentation files (the "Software"), to deal in the Software without restriction, including without limitation
// the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to
// permit persons to whom the Software is furnished to do so, subject to the following conditions:
// The above copyright notice and this permission notice shall be included in all copies or substantial portions of
// the Software.
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
// WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
// COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
// OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
//
// The native side prefixes this file with `const __neyviaShieldConfig={enabled,allowSites,cleanLinks,tracking,signatures}`
// for the tab.
(() => {
  if (window !== window.top && !/(^|\.)youtube(-nocookie)?\.com$/.test(location.hostname)) return;
  const config = typeof __neyviaShieldConfig === "object" && __neyviaShieldConfig ? __neyviaShieldConfig : { enabled: true, allowSites: [] };
  const host = location.hostname;
  const on = () => config.enabled !== false && !(config.allowSites || []).includes(host);
  // The few slots that are reliably an advertisement and nothing else (Shield.slots).
  const slots = [
    ".adsbygoogle", "ins.adsbygoogle", '[id^="google_ads_"]', '[id^="div-gpt-ad"]', '[id^="taboola-"]', "#taboola-below-article",
    'iframe[src*="doubleclick.net"]', 'iframe[src*="googlesyndication"]', 'iframe[src*="amazon-adsystem"]',
    ".ad-slot", ".ad-slot-container", ".top-banner-ad-container", ".ad-leaderboard", ".ad-billboard", ".ad-giga", ".ad-mpu",
    ".ad-mrec", ".ad-unit", ".adunit", ".adslot", ".dfp-ad", ".gpt-ad", ".w_ad",
  ];
  // Slots too plain to hide everywhere, hidden only on their own sites (Shield.slotsBySite).
  const bySite = [
    [["as.com", "elpais.com"], ".ad"],
    [["theguardian.com"], ".top-fronts-banner-ad-container"],
    [["independent.co.uk", "the-independent.com"], "#billboard-wrapper"],
    [["cnn.com"], ".ad-slot-header__wrapper"],
  ];
  const mine = site => host === site || host.endsWith("." + site);
  const selectors = [...slots, ...bySite.filter(([sites]) => sites.some(mine)).map(([, selector]) => selector)];
  const put = () => {
    if (document.getElementById("__neyvia-shield") || !document.documentElement) return;
    const style = document.createElement("style");
    style.id = "__neyvia-shield";
    style.textContent = selectors.join(",") + "{display:none!important}";
    (document.head || document.documentElement).appendChild(style);
  };
  const drop = () => document.getElementById("__neyvia-shield")?.remove();
  // The native side calls this after a load and when Paul turns protection on or off for the tab.
  Object.defineProperty(window, "__neyviaShield", { value: (enabled, links) => { config.enabled = enabled; config.allowSites = []; config.cleanLinks = links === true; (on() ? put : drop)(); }, configurable: false });
  // A clicked link loses its tracking-only parameters here where the native side cannot tell a link from a form that is
  // sent (clean_link in browser_runtime.rs has the same rules). Only the person's own click, never an agent's.
  const trusted = [...(config.allowSites || [])];
  const under = (at, site) => at === site || at.endsWith("." + site);
  const cleaned = href => {
    let url; try { url = new URL(href); } catch (_) { return href; }
    if (!/^https?:$/.test(url.protocol) || trusted.includes(url.hostname)) return href;
    const pieces = url.search.slice(1).split("&");
    const names = pieces.map(piece => { const raw = piece.split("=")[0].replace(/\+/g, " "); try { return decodeURIComponent(raw).toLowerCase(); } catch (_) { return raw.toLowerCase(); } });
    if (names.some(name => config.signatures.includes(name))) return href;
    const share = ["youtube.com", "youtu.be", "spotify.com"].some(site => under(url.hostname, site));
    const kept = pieces.filter((_, i) => !(names[i].startsWith("utm_") || config.tracking.includes(names[i]) || names[i] === "si" && share));
    if (kept.length === pieces.length) return href;
    url.search = kept.join("&");
    return url.href;
  };
  for (const type of ["click", "auxclick"]) document.addEventListener(type, event => {
    if (!config.cleanLinks || !on() || !event.isTrusted) return;
    const link = event.composedPath().find(node => node.localName === "a" && typeof node.href === "string" && node.href);
    const to = link && cleaned(link.href);
    if (to && to !== link.href) link.href = to;
  }, true);
  if (!on()) return;
  if (document.documentElement) put(); else document.addEventListener("DOMContentLoaded", put, { once: true });

  if (!/(^|\.)youtube(-nocookie)?\.com$/.test(host)) return;
  // YouTubeAds.page: drop the ad keys from the player's data, before the page's own scripts read it.
  const apply = Reflect.apply, owns = Object.prototype.hasOwnProperty, define = Object.defineProperty, isArray = Array.isArray;
  const ads = ["adPlacements", "adSlots", "playerAds", "adBreakHeartbeatParams"];
  const marks = ["responseContext", "playabilityStatus", "streamingData", "videoDetails"];
  const plain = o => o !== null && typeof o === "object" && !isArray(o);
  const youtubes = o => marks.some(mark => apply(owns, o, [mark]));
  const strip = o => { if (plain(o) && youtubes(o)) for (const key of ads) if (apply(owns, o, [key])) delete o[key]; };
  const one = o => { if (!plain(o)) return; strip(o); if (apply(owns, o, ["playerResponse"])) strip(o.playerResponse); };
  const prune = value => { try { if (isArray(value)) for (let i = 0; i < value.length && i < 8; i++) one(value[i]); else one(value); } catch (_) {} return value; };
  try {
    const parse = JSON.parse;
    define(JSON, "parse", { value: ({ parse(text, reviver) { return prune(apply(parse, JSON, arguments)); } }).parse, writable: true, enumerable: false, configurable: true });
  } catch (_) {}
  try {
    const json = typeof Response === "function" && Response.prototype.json, then = Promise.prototype.then;
    if (typeof json === "function") define(Response.prototype, "json", { value: ({ json() { return apply(then, apply(json, this, []), [prune]); } }).json, writable: true, enumerable: true, configurable: true });
  } catch (_) {}
  for (const name of ["ytInitialPlayerResponse", "ytInitialData"]) {
    try {
      if (apply(owns, window, [name])) continue;
      let held;
      define(window, name, { get: () => held, set: value => { held = prune(value); }, enumerable: true, configurable: true });
    } catch (_) {}
  }
  // YouTubeAds.skipper: an ad that plays all the same goes by muted and fast; the video comes back as it was.
  const kept = new WeakMap();
  const look = event => {
    const video = event.target;
    if (!(video instanceof HTMLVideoElement)) return;
    const player = video.closest(".html5-video-player");
    const ad = !!player && player.classList.contains("ad-showing");
    let was = kept.get(video);
    try {
      if (ad) {
        if (!was) { was = { muted: video.muted, rate: video.playbackRate }; kept.set(video, was); video.muted = true; }
        if (video.playbackRate !== 16) video.playbackRate = 16;
      } else if (was) { kept.delete(video); video.playbackRate = was.rate; video.muted = was.muted; }
    } catch (_) {}
  };
  for (const type of ["playing", "timeupdate", "durationchange", "emptied"]) document.addEventListener(type, look, true);
})();

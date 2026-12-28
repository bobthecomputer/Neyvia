/* Neyvia project preview bridge. Added by the preview's loopback proxy to the HTML pages of a dev server shown beside
   a chat (project_preview.py). It talks to Neyvia only by postMessage, with the preview's own key, and does four
   things: marks (Paul taps an element or draws a box, numbered pins stay on the page; each mark reports the element,
   its place and the compiler's source tag), feel tuning (density,
   motion speed, contrast applied to this page), notices (loaded, updated, build error, server down, runtime error)
   and step recording for demo clips. It reads no cookies (it keeps only the feel in this tab's sessionStorage), posts
   only to the Neyvia origins the service named for this preview and accepts messages only from them, and normal page
   use is untouched unless the person turns pointing or recording on. */
(function () {
  "use strict";
  var config = window.__NX_PREVIEW__ || {};
  if (window.__nxPreviewBridge || !config.key) return;
  window.__nxPreviewBridge = true;
  var key = config.key || "";
  var hosts = (config.hosts || []).filter(function (origin) { return typeof origin === "string" && origin; });
  var post = function (message) {
    message.source = "nx-preview"; message.key = key; message.at = Date.now();
    // Never "*": a page that framed this one could read it. Each named Neyvia origin gets it; others drop it.
    hosts.forEach(function (origin) { try { window.parent.postMessage(message, origin); } catch (error) { /* parent gone */ } });
  };

  // ---- feel -----------------------------------------------------------------------------------------------------
  var feel = { density: "comfortable", motion: 1, contrast: "normal" };
  try { feel = Object.assign(feel, JSON.parse(sessionStorage.getItem("nx-preview-feel") || "{}")); } catch (error) { /* no storage */ }
  var nativeMatch = window.matchMedia ? window.matchMedia.bind(window) : null;
  if (nativeMatch) {
    // A page's own reduced-motion check answers what the person chose here.
    window.matchMedia = function (query) {
      var text = String(query);
      if (feel.motion === 0 && /prefers-reduced-motion\s*:\s*reduce/i.test(text)) return nativeMatch("all");
      if (feel.motion === 0 && /prefers-reduced-motion\s*:\s*no-preference/i.test(text)) return nativeMatch("not all");
      return nativeMatch(query);
    };
  }
  var feelStyle = null;
  var rateTimer = 0;
  function applyFeel() {
    if (!document.documentElement) return;
    if (!feelStyle) { feelStyle = document.createElement("style"); feelStyle.setAttribute("data-nx-preview", "feel"); }
    var css = "";
    var zoom = feel.density === "compact" ? 0.88 : feel.density === "spacious" ? 1.12 : 1;
    if (zoom !== 1) css += "html{zoom:" + zoom + "}";
    if (feel.contrast === "high") css += "html{filter:contrast(1.28) saturate(1.06)}";
    if (feel.contrast === "soft") css += "html{filter:contrast(.86)}";
    if (feel.motion === 0) css += "*,*::before,*::after{animation-duration:0s!important;animation-delay:0s!important;animation-iteration-count:1!important;transition-duration:0s!important;transition-delay:0s!important;scroll-behavior:auto!important}";
    feelStyle.textContent = css;
    if (!feelStyle.isConnected) (document.head || document.documentElement).appendChild(feelStyle);
    document.documentElement.setAttribute("data-nx-feel", feel.density + " " + feel.motion + " " + feel.contrast);
    clearInterval(rateTimer);
    var setRates = function () {
      if (!document.getAnimations) return;
      document.getAnimations().forEach(function (animation) {
        var rate = feel.motion > 0 ? feel.motion : 1;
        if (animation.playbackRate !== rate) animation.playbackRate = rate;
      });
    };
    setRates();
    if (feel.motion > 0 && feel.motion !== 1) rateTimer = setInterval(setRates, 200);
  }

  // ---- point and ask -------------------------------------------------------------------------------------------
  var pointing = false;
  var recording = false;
  var host = null, box = null, label = null;
  function overlay() {
    if (host) return;
    host = document.createElement("div");
    host.setAttribute("data-nx-preview", "overlay");
    host.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:2147483647";
    var root = host.attachShadow ? host.attachShadow({ mode: "open" }) : host;
    box = document.createElement("div");
    box.style.cssText = "position:fixed;border:2px solid #2f9e6b;background:rgba(47,158,107,.12);border-radius:3px;display:none;transition:all 60ms linear";
    label = document.createElement("div");
    label.style.cssText = "position:fixed;font:600 11px/1.4 system-ui,sans-serif;color:#fff;background:#1f6f4b;padding:2px 6px;border-radius:4px;display:none;white-space:nowrap;max-width:60vw;overflow:hidden;text-overflow:ellipsis";
    root.appendChild(box); root.appendChild(label);
    document.documentElement.appendChild(host);
  }
  function ours(node) { return host && (node === host || host.contains(node)); }
  // A mutation the preview made itself (feel style, overlay), which is not an update of the page.
  function own(node) {
    if (node && node.nodeType === 3) node = node.parentNode;
    return Boolean(node && (ours(node) || (node.closest && node.closest("[data-nx-preview]"))));
  }
  function ownRecord(record) {
    if (record.type === "attributes") return record.target === document.documentElement && record.attributeName === "data-nx-feel" || own(record.target);
    if (record.type === "childList") {
      var nodes = Array.prototype.slice.call(record.addedNodes).concat(Array.prototype.slice.call(record.removedNodes));
      return own(record.target) || (nodes.length > 0 && nodes.every(own));
    }
    return own(record.target);
  }
  // Elements rendered from one line of source (a list) share its tag: the index tells them apart.
  function srcIndex(tagged) {
    if (!tagged) return -1;
    var same = document.querySelectorAll('[data-nx-src="' + String(tagged.getAttribute("data-nx-src")).replace(/"/g, '\\"') + '"]');
    return Array.prototype.indexOf.call(same, tagged);
  }
  function cssPath(element) {
    if (element.id && document.querySelectorAll("#" + CSS.escape(element.id)).length === 1) return "#" + CSS.escape(element.id);
    var test = element.getAttribute && element.getAttribute("data-testid");
    if (test) return '[data-testid="' + test.replace(/"/g, '\\"') + '"]';
    var parts = [];
    var node = element;
    while (node && node.nodeType === 1 && node !== document.documentElement && parts.length < 6) {
      var part = node.tagName.toLowerCase();
      if (node.id && document.querySelectorAll("#" + CSS.escape(node.id)).length === 1) { parts.unshift("#" + CSS.escape(node.id)); break; }
      var parent = node.parentElement;
      if (parent) {
        var same = Array.prototype.filter.call(parent.children, function (child) { return child.tagName === node.tagName; });
        if (same.length > 1) part += ":nth-of-type(" + (same.indexOf(node) + 1) + ")";
      }
      parts.unshift(part);
      node = parent;
    }
    return parts.join(" > ");
  }
  function info(element) {
    var tagged = element.closest ? element.closest("[data-nx-src]") : null;
    var rect = element.getBoundingClientRect();
    var frame = "";
    if (element.tagName === "IFRAME") {
      try { frame = element.contentDocument ? "same-origin" : "cross-origin"; } catch (error) { frame = "cross-origin"; }
    }
    var style = getComputedStyle(element);
    return {
      tag: element.tagName.toLowerCase(),
      text: String(element.innerText || element.textContent || "").replace(/\s+/g, " ").trim().slice(0, 160),
      id: element.id || "", testId: element.getAttribute("data-testid") || "",
      classes: Array.prototype.slice.call(element.classList || [], 0, 6),
      role: element.getAttribute("role") || "", ariaLabel: element.getAttribute("aria-label") || "",
      href: element.getAttribute("href") || "", alt: element.getAttribute("alt") || "",
      selector: cssPath(element),
      src: tagged ? tagged.getAttribute("data-nx-src") : "", srcFrom: tagged === element ? "self" : tagged ? "ancestor" : "",
      srcTag: tagged ? tagged.tagName.toLowerCase() : "", srcIndex: srcIndex(tagged),
      kind: element instanceof SVGElement ? "svg" : element.tagName === "CANVAS" ? "canvas" : element.tagName === "IFRAME" ? "iframe" : "",
      frame: frame,
      style: { color: style.color, background: style.backgroundColor, fontSize: style.fontSize, padding: style.padding, borderRadius: style.borderRadius },
      rect: { x: Math.round(rect.left), y: Math.round(rect.top), w: Math.round(rect.width), h: Math.round(rect.height) },
      page: location.pathname + location.search, viewport: innerWidth + "x" + innerHeight,
    };
  }

  // Model-facing references belong to this document. DOM identity survives
  // ordinary renders; unique semantic keys can rebind a replaced host node.
  // A positional-only reference is never rebound to a different list item.
  var documentId = "d" + crypto.getRandomValues(new Uint32Array(2)).join("-");
  var serial = 0, nodes = new WeakMap(), references = new Map(), semantic = new Map();
  function identity(element) {
    var attributes = ["id", "data-testid", "data-nx-key", "name"];
    for (var attr of attributes) {
      var value = element.getAttribute(attr);
      if (!value) continue;
      var selector = element.tagName.toLowerCase() + "[" + attr + "=" + JSON.stringify(value) + "]";
      if (document.querySelectorAll(selector).length === 1) return selector;
    }
    var role = element.getAttribute("role") || element.tagName.toLowerCase();
    var name = element.getAttribute("aria-label") || (element.labels && element.labels[0] && element.labels[0].textContent) || (/^(BUTTON|A)$/.test(element.tagName) ? element.textContent : "");
    if (!name || !name.trim()) return "";
    // Names are compared again on every use; labels shared by several controls
    // cannot silently inherit one another's reference after a list reorders.
    var key = JSON.stringify([role, name.trim()]);
    var peers = Array.from(document.querySelectorAll("button,a,input,textarea,select,[role],[contenteditable=true]"))
      .filter(function (node) { return (node.getAttribute("role") || node.tagName.toLowerCase()) === role &&
        (node.getAttribute("aria-label") || (node.labels && node.labels[0] && node.labels[0].textContent) || (/^(BUTTON|A)$/.test(node.tagName) ? node.textContent : "")).trim() === name.trim(); });
    return peers.length === 1 ? "name:" + key : "";
  }
  function reference(element) {
    var match = identity(element), ref = nodes.get(element) || (match && semantic.get(match));
    if (!ref) ref = documentId + ":e" + (++serial);
    nodes.set(element, ref);
    references.set(ref, { element: element, identity: match });
    if (match) semantic.set(match, ref);
    return ref;
  }
  function resolve(ref) {
    var saved = references.get(ref);
    if (!saved) return null;
    if (saved.element.isConnected && (!saved.identity || identity(saved.element) === saved.identity)) return saved.element;
    if (!saved.identity) return null;
    var candidates = Array.from(document.querySelectorAll("button,a,input,textarea,select,img,canvas,[role],[contenteditable=true],[data-nx-key],[data-testid],[id]"))
      .filter(function (node) { return identity(node) === saved.identity; });
    if (candidates.length !== 1) return null;
    saved.element = candidates[0]; nodes.set(saved.element, ref);
    return saved.element;
  }
  // What a drawn box encloses (viewport box): the readable elements fully inside it, and the smallest element that
  // holds them all (unless that is the whole page, then the element at the box's centre).
  var READABLE = "a,button,input,select,textarea,img,svg,h1,h2,h3,h4,h5,h6,p,li,label,td,th,figcaption,blockquote,[role=button],[role=link],[role=img]";
  function words(node) { return String(node.getAttribute("aria-label") || node.getAttribute("alt") || node.innerText || node.textContent || "").replace(/\s+/g, " ").trim().slice(0, 80); }
  function covered(area) {
    var inside = Array.prototype.filter.call(document.querySelectorAll(READABLE), function (node) {
      if (own(node)) return false;
      var r = node.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && r.left >= area.x - 2 && r.top >= area.y - 2 && r.right <= area.x + area.w + 2 && r.bottom <= area.y + area.h + 2;
    });
    // Outermost readable elements only: a list item's words, not again its inner span's.
    var outer = inside.filter(function (node) { return !inside.some(function (other) { return other !== node && other.contains(node); }); });
    var labels = [];
    outer.forEach(function (node) { var value = words(node); if (value && labels.indexOf(value) < 0 && labels.length < 8) labels.push(value); });
    var holder = outer[0] || null;
    while (holder && !outer.every(function (node) { return holder.contains(node); })) holder = holder.parentElement;
    if (!holder || holder === document.body || holder === document.documentElement) {
      var middle = document.elementFromPoint(area.x + area.w / 2, area.y + area.h / 2);
      holder = middle && !own(middle) && middle !== document.documentElement && middle !== document.body ? middle : null;
    }
    return { labels: labels, element: holder };
  }
  function text(node) { return String(node.innerText || node.textContent || "").replace(/\s+/g, " ").trim().slice(0, 160); }
  window.__nxPreviewDOM = {
    documentId: documentId,
    resolve: resolve,
    // The service finds Paul's mark again in its own render: by the selector he hit (with the same words), else at
    // the same page spot. Scrolls so the element or spot is in view and says where it is now.
    markAt: function (spec) {
      var element = null, how = "none";
      if (spec.selector) {
        try {
          var want = String(spec.text || "");
          element = Array.prototype.find.call(document.querySelectorAll(spec.selector), function (node) { return !want || text(node) === want; }) || null;
        } catch (error) { element = null; }
      }
      if (element) {
        element.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
        how = "selector";
      } else if (spec.page) {
        scrollTo({ left: Math.max(0, spec.page.x - innerWidth / 2), top: Math.max(0, spec.page.y - innerHeight / 2), behavior: "instant" });
        var hit = document.elementFromPoint(spec.page.x - scrollX, spec.page.y - scrollY);
        if (hit && !own(hit) && hit !== document.documentElement && hit !== document.body) { element = hit; how = "point"; }
      }
      var result = { how: how, scroll: { x: scrollX, y: scrollY }, viewport: { w: innerWidth, h: innerHeight } };
      if (spec.area) {
        var found = covered({ x: spec.area.x - scrollX, y: spec.area.y - scrollY, w: spec.area.w, h: spec.area.h });
        result.covered = found.labels;
        if (how !== "selector" && found.element) { element = found.element; how = result.how = "area"; }
      }
      if (element) result.element = info(element);
      return result;
    },
    snapshot: function () {
      var all = Array.from(document.querySelectorAll("button,a,input,textarea,select,img,canvas,[role],[contenteditable=true],h1,h2,h3"));
      var visible = all.filter(function (node) { var rect = node.getBoundingClientRect(), style = getComputedStyle(node);
        return !own(node) && rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" && style.display !== "none"; });
      return { documentId: documentId, url: location.href, title: document.title, observationKind: "rendered-dom",
        text: String(document.body && document.body.innerText || "").slice(0, 20000),
        elements: visible.slice(0, 400).map(function (node) { return Object.assign(info(node), { ref: reference(node),
          disabled: Boolean(node.disabled), editable: node.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(node.tagName),
          image: node.tagName === "IMG" ? { src: node.currentSrc || node.src, alt: node.alt, loaded: node.complete && node.naturalWidth > 0,
            width: node.naturalWidth, height: node.naturalHeight } : null }); }), truncated: visible.length > 400 };
    }
  };
  function show(element) {
    overlay();
    if (!element) { box.style.display = "none"; label.style.display = "none"; return; }
    var rect = element.getBoundingClientRect();
    box.style.display = "block";
    box.style.left = rect.left + "px"; box.style.top = rect.top + "px"; box.style.width = rect.width + "px"; box.style.height = rect.height + "px";
    var tagged = element.closest("[data-nx-src]");
    label.textContent = "<" + element.tagName.toLowerCase() + ">" + (tagged && tagged === element ? "  " + tagged.getAttribute("data-nx-src").split(/[\\/]/).pop() : "");
    label.style.display = "block";
    label.style.left = Math.max(0, rect.left) + "px";
    label.style.top = (rect.top > 20 ? rect.top - 20 : rect.bottom + 2) + "px";
  }
  function under(event) {
    var element = document.elementFromPoint(event.clientX, event.clientY);
    return element && !ours(element) && element !== document.documentElement ? element : null;
  }
  function block(event) {
    if (!pointing) return;
    event.preventDefault(); event.stopPropagation(); event.stopImmediatePropagation();
  }
  // Numbered pins for the marks Paul has made, in page coordinates so they scroll with the page.
  var pinsHost = null;
  function pins(list) {
    if (!pinsHost) {
      pinsHost = document.createElement("div");
      pinsHost.setAttribute("data-nx-preview", "pins");
      pinsHost.style.cssText = "position:absolute;left:0;top:0;width:0;height:0;pointer-events:none;z-index:2147483646";
      document.documentElement.appendChild(pinsHost);
    }
    pinsHost.textContent = "";
    (list || []).forEach(function (row) {
      if (row.area) {
        var frame = document.createElement("div");
        frame.style.cssText = "position:absolute;border:2px solid #e8781e;border-radius:4px;background:rgba(232,120,30,.08);left:" + row.area.x + "px;top:" + row.area.y + "px;width:" + row.area.w + "px;height:" + row.area.h + "px";
        pinsHost.appendChild(frame);
      }
      var pin = document.createElement("div");
      pin.textContent = String(row.n);
      pin.style.cssText = "position:absolute;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;background:#e8781e;color:#fff;border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.35);font:700 12px/18px system-ui,sans-serif;text-align:center;left:" + (row.area ? row.area.x : row.x) + "px;top:" + (row.area ? row.area.y : row.y) + "px";
      pinsHost.appendChild(pin);
    });
  }
  // A tap marks one element; a drag draws a box around an area. Finger, pen and mouse alike; the page's own clicks
  // and scrolling wait while marking is on.
  var start = null, drawn = null;
  function drawBox(area) {
    overlay();
    if (!drawn) { drawn = document.createElement("div"); drawn.style.cssText = "position:fixed;border:2px dashed #e8781e;background:rgba(232,120,30,.10);border-radius:4px;display:none"; box.parentNode.appendChild(drawn); }
    drawn.style.display = area ? "block" : "none";
    if (area) { drawn.style.left = area.x + "px"; drawn.style.top = area.y + "px"; drawn.style.width = area.w + "px"; drawn.style.height = area.h + "px"; }
  }
  function between(a, b) { return { x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) }; }
  function mark(event) {
    var end = { x: event.clientX, y: event.clientY };
    var area = start && Math.hypot(end.x - start.x, end.y - start.y) > 10 ? between(start, end) : null;
    var base = { scroll: { x: scrollX, y: scrollY }, viewport: { w: innerWidth, h: innerHeight }, url: location.href, title: document.title };
    if (area) {
      var found = covered(area);
      if (found.element) show(found.element);
      post({ type: "mark", mark: Object.assign(base, { kind: "area", area: area, element: found.element ? info(found.element) : null, covered: found.labels }) });
    } else {
      var element = under(event);
      if (element) { show(element); post({ type: "mark", mark: Object.assign(base, { kind: "point", point: end, element: info(element) }) }); }
    }
    start = null; drawBox(null);
  }
  addEventListener("pointerdown", function (event) {
    if (!pointing) return;
    block(event);
    start = { x: event.clientX, y: event.clientY };
  }, { capture: true, passive: false });
  addEventListener("pointermove", function (event) {
    if (!pointing) return;
    if (start && (event.buttons !== 0 || event.pointerType !== "mouse")) drawBox(between(start, { x: event.clientX, y: event.clientY }));
    else show(under(event));
  }, true);
  ["mousedown", "mouseup", "touchstart", "touchmove", "touchend", "dblclick", "contextmenu", "submit"].forEach(function (name) {
    addEventListener(name, block, { capture: true, passive: false });
  });
  addEventListener("pointerup", function (event) {
    if (!pointing) return;
    block(event);
    if (start) mark(event);
  }, { capture: true, passive: false });
  addEventListener("pointercancel", function () { start = null; drawBox(null); }, true);
  addEventListener("click", function (event) {
    if (pointing) {
      block(event);
      return;
    }
    if (recording) {
      var target = event.target && event.target.closest ? event.target.closest("a,button,input,select,textarea,label,[role=button],[onclick],[data-testid]") || event.target : event.target;
      if (target && target.nodeType === 1 && !ours(target)) post({ type: "step", step: { kind: "click", selector: cssPath(target), label: String(target.innerText || target.value || "").trim().slice(0, 60) } });
    }
  }, true);
  addEventListener("change", function (event) {
    var target = event.target;
    if (!recording || !target || !/^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName) || target.type === "password") return;
    post({ type: "step", step: { kind: "type", selector: cssPath(target), text: String(target.value || "").slice(0, 200) } });
  }, true);
  addEventListener("keydown", function (event) {
    if (pointing && event.key === "Escape") { pointing = false; show(null); post({ type: "point-cancel" }); event.preventDefault(); return; }
    if (recording && event.key === "Enter" && !(event.target && event.target.tagName === "TEXTAREA")) post({ type: "step", step: { kind: "key", key: "Enter" } });
  }, true);
  addEventListener("scroll", function () { if (pointing && !start) show(null); }, true);

  // ---- notices --------------------------------------------------------------------------------------------------
  // A new document says once that it has no error: after a fix the dev server often reloads the whole page, and the
  // host must hear "ok" from the new page, which never saw the old one's error.
  var lastError = "new-document";
  function errorState() {
    var down = document.querySelector("[data-nx-preview-down]");
    if (down) { if (lastError !== "down") { lastError = "down"; post({ type: "server-down", detail: down.textContent.trim().slice(0, 400) }); } return true; }
    var overlayElement = document.querySelector("vite-error-overlay");
    if (overlayElement) {
      var root = overlayElement.shadowRoot;
      var read = function (selector) { var node = root && root.querySelector(selector); return node ? node.textContent.trim() : ""; };
      var message = (read(".message-body") || read(".message") || "Build error").slice(0, 1200);
      var file = read(".file").slice(0, 300);
      var signature = "build:" + file + message;
      if (lastError !== signature) { lastError = signature; post({ type: "build-error", message: message, file: file, frame: read(".frame").slice(0, 1200) }); }
      return true;
    }
    if (lastError) { lastError = ""; post({ type: "build-ok" }); }
    return false;
  }
  var updateTimer = 0;
  // The page's own first render is not an update: changes count once it has held still after load.
  var settledAt = Infinity;
  var observer = new MutationObserver(function (records) {
    var real = records.some(function (record) { return !ownRecord(record); });
    if (!real) return;
    if (Date.now() < settledAt) { setTimeout(errorState, 250); return; }
    clearTimeout(updateTimer);
    updateTimer = setTimeout(function () { if (!errorState()) post({ type: "updated", title: document.title }); }, 250);
  });
  var errors = 0;
  addEventListener("error", function (event) { if (errors++ < 5) post({ type: "runtime-error", message: String(event.message || "Error").slice(0, 600), file: String(event.filename || "").slice(0, 300), line: event.lineno || 0 }); });
  addEventListener("unhandledrejection", function (event) { if (errors++ < 5) post({ type: "runtime-error", message: String(event.reason && event.reason.message || event.reason || "Unhandled rejection").slice(0, 600) }); });

  // ---- what Neyvia asks ------------------------------------------------------------------------------------------
  addEventListener("message", function (event) {
    var data = event.data;
    if (event.source !== window.parent || hosts.indexOf(event.origin) < 0 || !data || data.source !== "nx-preview-host" || data.key !== key) return;
    if (data.type === "point") {
      pointing = Boolean(data.on); if (pointing) overlay(); show(null);
      // Marking owns touch drags (a box), so the page does not scroll under the finger meanwhile.
      document.documentElement.style.touchAction = pointing ? "none" : "";
    }
    if (data.type === "pins") pins(data.pins);
    if (data.type === "record") { recording = Boolean(data.on); }
    if (data.type === "feel") {
      feel = { density: data.feel.density, motion: Number(data.feel.motion), contrast: data.feel.contrast };
      try { sessionStorage.setItem("nx-preview-feel", JSON.stringify(feel)); } catch (error) { /* no storage */ }
      applyFeel();
      post({ type: "feel-applied", feel: feel, reducedMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches });
    }
    if (data.type === "find") {
      var found = null;
      try {
        // The same element again: by its selector when that still lands on an element from the same source line,
        // else by its place among the elements from that line, else by selector alone (no compiler tag).
        var bySelector = data.selector ? document.querySelector(data.selector) : null;
        if (data.src) {
          var same = document.querySelectorAll('[data-nx-src="' + String(data.src).replace(/"/g, '\\"') + '"]');
          found = bySelector && bySelector.getAttribute("data-nx-src") === data.src ? bySelector
            : same[data.srcIndex >= 0 ? data.srcIndex : 0] || (same.length === 1 ? same[0] : null);
        } else {
          found = bySelector;
        }
      } catch (error) { found = null; }
      post({ type: "found", request: data.request, element: found ? info(found) : null });
      if (found && data.highlight) { overlay(); show(found); setTimeout(function () { if (!pointing) show(null); }, 2400); }
    }
  });

  function ready() {
    applyFeel();
    observer.observe(document.documentElement, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["class", "style", "src", "href", "data-nx-feel"] });
    post({ type: "ready", url: location.href, title: document.title, width: innerWidth, height: innerHeight, sourceTags: Boolean(document.querySelector("[data-nx-src]")) });
    errorState();
  }
  applyFeel();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready); else ready();
  addEventListener("load", function () {
    settledAt = Date.now() + 1200;
    setTimeout(function () { post({ type: "loaded", title: document.title, sourceTags: Boolean(document.querySelector("[data-nx-src]")) }); errorState(); }, 300);
  });
})();

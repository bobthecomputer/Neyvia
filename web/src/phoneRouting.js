// A frame is permanently bound to one PC. A switch creates a new frame; no
// selected-PC cookie can send an older tab's action to a different machine.
export function phoneScopedUrl(value, w = globalThis.window) {
  const id = w?.__NEYVIA_PHONE_PC__;
  if (!id || !value) return value;
  const url = new URL(value, w.location.href);
  if (url.origin !== w.location.origin || url.pathname.startsWith('/pc/')) return value;
  url.pathname = `/pc/${encodeURIComponent(id)}${url.pathname}`;
  return url.toString();
}

export function scopedStorage(storage, id) {
  const prefix = `neyvia:pc:${id}:`;
  return new Proxy({}, {
    get(_, key) {
      const target = storage;
      const keys = () => Object.keys(target).filter(item => item.startsWith(prefix));
      if (key === 'getItem') return name => target.getItem(prefix + name);
      if (key === 'setItem') return (name, value) => target.setItem(prefix + name, value);
      if (key === 'removeItem') return name => target.removeItem(prefix + name);
      if (key === 'clear') return () => keys().forEach(name => target.removeItem(name));
      if (key === 'key') return index => keys()[index]?.slice(prefix.length) ?? null;
      if (key === 'length') return keys().length;
      if (typeof key === 'symbol') return Reflect.get(target, key);
      return target.getItem(prefix + key) ?? undefined;
    },
    set(_, key, value) { storage.setItem(prefix + String(key), value); return true; },
    deleteProperty(_, key) { storage.removeItem(prefix + String(key)); return true; },
    ownKeys() { return Object.keys(storage).filter(key => key.startsWith(prefix)).map(key => key.slice(prefix.length)); },
    getOwnPropertyDescriptor() { return { configurable: true, enumerable: true }; },
  });
}

export function installPhoneRouting(w) {
  // The private entry's own page carries a notification's phonePC only to choose its frame.
  if (w.top === w && w.location.pathname === '/phone') return;
  const id = new URL(w.location.href).searchParams.get('phonePC');
  if (!id || !/^[a-zA-Z0-9_-]{1,64}$/.test(id)) return;
  const origin = w.location.origin;
  const boundUrl = value => {
    const url = new URL(String(value), w.location.href);
    if (url.origin === origin) url.searchParams.set('phonePC', id);
    return url;
  };
  const original = w.fetch.bind(w);
  w.fetch = (input, options) => {
    const request = new Request(input, options);
    if (new URL(request.url).origin !== origin) return original(request);
    const headers = new Headers(request.headers);
    headers.set('X-Neyvia-Phone-PC', id);
    return original(new Request(request, { headers }));
  };
  const Source = w.EventSource;
  if (Source) w.EventSource = class extends Source {
    constructor(url, options) { super(boundUrl(url), options); }
  };
  const xhr = w.XMLHttpRequest?.prototype;
  if (xhr) {
    const open = xhr.open, send = xhr.send;
    xhr.open = function(method, url, ...rest) {
      this.__neyviaPhoneLocal = new URL(String(url), w.location.href).origin === origin;
      return open.call(this, method, url, ...rest);
    };
    xhr.send = function(body) {
      if (this.__neyviaPhoneLocal) this.setRequestHeader('X-Neyvia-Phone-PC', id);
      return send.call(this, body);
    };
  }
  for (const method of ['pushState', 'replaceState']) {
    const native = w.history[method].bind(w.history);
    w.history[method] = (state, title, url) => native(state, title, url == null ? url : boundUrl(url));
  }
  for (const name of ['localStorage', 'sessionStorage']) {
    Object.defineProperty(w, name, { configurable: true, value: scopedStorage(w[name], id) });
  }
  w.__NEYVIA_PHONE_PC__ = id;
}

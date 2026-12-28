import { useCallback, useEffect, useRef, useState } from "react";

import { callNx } from "./nxApi.js";
import { local } from "./nxPrimitives.jsx";

// While the person types (plan 40 #34): one quiet request per typing pause asks this PC to keep the chat's project
// warm and read the files the draft names (typing_prepare.py). Nothing goes to a model and nothing is written; a
// newer draft aborts the older request, leaving the chat stops the work, and the + menu turns it off.
const PAUSE_MS = 700;
const MIN_GAP_MS = 10000; // the same chat asks again at most this often, unless the draft names other files
const FILE_WORD = /[A-Za-z0-9_][A-Za-z0-9_.\-/\\]*\.[A-Za-z0-9]{1,8}\b/g;
const KEY = "composer.prepare";
const EVENT = "nx:composer-prepare";

export function usePrepareSetting() {
  const [on, setOn] = useState(() => local.get(KEY, true) !== false);
  useEffect(() => {
    const onChange = event => setOn(event.detail !== false);
    window.addEventListener(EVENT, onChange);
    return () => window.removeEventListener(EVENT, onChange);
  }, []);
  const set = useCallback(next => {
    local.set(KEY, next ? null : false);
    window.dispatchEvent(new CustomEvent(EVENT, { detail: Boolean(next) }));
  }, []);
  return [on, set];
}

const namedFiles = text => [...new Set((String(text).match(FILE_WORD) || []).map(word => word.toLowerCase()))].sort().join("|");

export function useTypingPrepare({ sessionId, draft, enabled }) {
  const asked = useRef(false);
  const controller = useRef(null);
  const last = useRef({ at: 0, files: "" });
  const text = String(draft || "");

  useEffect(() => {
    controller.current?.abort(); // an edit makes the request still in flight stale
    controller.current = null;
    if (!enabled || !sessionId || !text.trim()) {
      if (sessionId && asked.current) callNx("connected_session_prepare_command", { id: sessionId, stop: true }).catch(() => {});
      asked.current = false;
      last.current = { at: 0, files: "" };
      return undefined;
    }
    const timer = setTimeout(() => {
      const files = namedFiles(text);
      if (Date.now() - last.current.at < MIN_GAP_MS && files === last.current.files) return;
      last.current = { at: Date.now(), files };
      const request = new AbortController();
      controller.current = request;
      asked.current = true;
      // The time is the draft's generation: newer always wins, across reloads too.
      callNx("connected_session_prepare_command", { id: sessionId, draft: text, generation: Date.now() }, { signal: request.signal })
        .catch(() => {}); // getting ready is best effort; Send never waits for it
    }, PAUSE_MS);
    return () => clearTimeout(timer);
  }, [sessionId, text, enabled]);

  // Another chat, the setting turned off, or the box left: the PC stops what it still does for this chat.
  useEffect(() => {
    if (!enabled || !sessionId) return undefined;
    return () => {
      controller.current?.abort();
      controller.current = null;
      last.current = { at: 0, files: "" };
      if (asked.current) callNx("connected_session_prepare_command", { id: sessionId, stop: true }).catch(() => {});
      asked.current = false;
    };
  }, [sessionId, enabled]);
}

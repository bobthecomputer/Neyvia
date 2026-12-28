import { useCallback, useLayoutEffect, useRef } from "react";
import { callNx } from "./nxApi.js";

// Keep one ordered stream for the window the owner took over. In particular,
// never look up a new accessibility element between a click and its text.
export function usePreviewInput(call, windowId, enabled, onFailure) {
  const input = useRef(null);
  const push = useCallback(event => input.current?.(event), []);
  useLayoutEffect(() => {
    if (!enabled) return undefined;
    const viewer = Math.random().toString(36).slice(2);
    const queue = [];
    let active = true;
    let busy = false;
    let id;
    let lastSent = 0;
    const command = (action, args) => callNx("connected_live_command", { id, action, viewer, ...args }, { priority: "high" });
    const release = () => {
      if (id) void command("live_off").catch(() => {});
      id = undefined;
    };
    const flush = async () => {
      if (busy || !active || !queue.length) return;
      busy = true;
      try {
        // The relay can expire after 20s idle. Reclaim it on demand, so a
        // pause while reading a sign-in prompt doesn't cost the next letter.
        if (!id || performance.now() - lastSent > 12000) {
          const opened = await call("live", { windowId });
          if (!active) return;
          if (!opened?.key) throw new Error("Window unavailable");
          id = opened.key;
          const result = await command("live_on");
          if (!result?.connected || result.closed) throw new Error("Window disconnected");
        }
        while (active && queue.length) {
          const events = queue.splice(0, 64);
          lastSent = performance.now();
          const result = await command("input", { events });
          if (result?.sent !== events.length || result.note) throw new Error("Input interrupted");
        }
      } catch {
        // A request may have partially succeeded. Never replay it or send
        // the remaining text to another field.
        queue.length = 0;
        release();
        if (active) onFailure();
      } finally {
        busy = false;
      }
    };
    input.current = event => {
      const last = queue.at(-1);
      if (last?.pointer?.type === "move" && event.pointer?.type === "move") queue.pop();
      if (last?.text && event.text && last.text.length + event.text.length <= 2000) last.text += event.text;
      else queue.push(event);
      queueMicrotask(flush);
    };
    return () => {
      active = false;
      queue.length = 0;
      input.current = null;
      release();
    };
  }, [call, windowId, enabled, onFailure]);
  return enabled ? push : null;
}

export function previewText(push, text) {
  // The relay accepts 2000 characters at a time. Keep surrogate pairs intact.
  const chars = Array.from(text);
  for (let i = 0; i < chars.length; i += 2000) push({ text: chars.slice(i, i + 2000).join("") });
}

export function previewKey(push, event) {
  const { key, code, ctrlKey: ctrl, shiftKey: shift, altKey: alt, metaKey: meta } = event;
  event.stopPropagation();
  if (event.nativeEvent.isComposing || ["Process", "Dead", "Shift", "Control", "Alt", "AltGraph", "Meta"].includes(key)) return;
  if ((ctrl || meta) && !alt && code === "KeyV") return; // the paste event owns this text
  event.preventDefault();
  // Chrome can discard standalone characters after Escape dismisses its
  // suggestions. Give letters a real key down/up. Keep layout-specific text
  // literal, including AltGr + 0 for @ on a French keyboard.
  const letter = /^[a-z]$/i.test(key) && !ctrl && !alt && !meta && !event.getModifierState("CapsLock");
  if (!letter && Array.from(key).length === 1 && !meta && ((!ctrl && !alt) || (ctrl && alt) || event.getModifierState("AltGraph"))) {
    push({ text: key });
    return;
  }
  // For letter shortcuts let the app resolve the logical key. A US KeyA
  // position is Q on AZERTY, which could turn Select All into Quit.
  const position = /^[a-z0-9]$/i.test(key) ? "" : code;
  push({ key: { type: "down", key, code: position, ctrl, shift, alt, meta } });
  push({ key: { type: "up", key, code: position } });
}

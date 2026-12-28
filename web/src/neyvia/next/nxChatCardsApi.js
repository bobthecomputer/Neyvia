import { useCallback, useEffect, useRef, useState } from "react";

import { callNx } from "./nxApi.js";
import { rawUrl } from "./nxDocsApi.js";
import { openOutput, outputsCall } from "./nxOutputsApi.js";
import { useOs } from "./nxOsStore.js";
import { isFixtureId, useNx } from "./nxStore.js";

// What the chat's side cards read (NxChatCards): the Context card's facts from the PC
// (connected_session_context_command: this chat's runs' tokens, compaction summary, fading
// history) and the Outputs card's files from the outputs registry, filtered to this chat.

const IMAGE = /\.(png|jpe?g|gif|webp|avif|bmp|svg)$/i;

/** The Context card's facts: read once for the card's header line, again on open and when this chat's run ends. */
export function useChatContext(sessionId, active) {
  const [state, setState] = useState({ status: "idle", data: null, error: "" });
  const runState = useNx(state => state.runs[sessionId]?.state);
  const seq = useRef(0);
  const load = useCallback(async () => {
    if (!sessionId || isFixtureId(sessionId)) return;
    const mine = ++seq.current;
    setState(current => ({ ...current, status: current.data ? "refreshing" : "loading" }));
    try {
      const data = await callNx("connected_session_context_command", { id: sessionId });
      if (mine === seq.current) setState({ status: "ready", data, error: "" });
    } catch (failure) {
      if (mine !== seq.current) return;
      // A PC service from before this card answers "unknown command": say what to do, keep what the thread knows.
      const error = /unknown/i.test(`${failure?.code || ""} ${failure?.message || ""}`) ? "Token totals for this chat need the updated Neyvia on the PC (restart it after updating)."
        : failure?.message || "This chat's usage couldn't be read.";
      setState(current => ({ ...current, status: "error", error }));
    }
  }, [sessionId]);
  useEffect(() => { setState({ status: "idle", data: null, error: "" }); }, [sessionId]);
  useEffect(() => { void load(); }, [active, load, runState]);
  return { ...state, refresh: load };
}

/** One row of the Outputs card from a published output (files, images, reports, diffs, receipts). */
function outputRow(row) {
  const path = String(row.path || "");
  const image = row.kind === "image" || (row.mediaType || "").startsWith("image/") || IMAGE.test(path);
  return {
    key: `out:${row.id}`, kind: image ? "image" : row.kind || "file", title: row.title || row.name || path.split(/[\\/]/).pop() || "Output", path,
    detail: row.createdAt ? new Date(row.createdAt).toLocaleDateString("en-GB", { month: "short", day: "numeric" }) : "",
    thumb: image && path ? rawUrl(path) : "", open: () => openOutput(row.id),
  };
}

/** The Outputs card: this chat's published outputs (newest first) and the images the agent posted in the thread. */
export function useChatOutputs(session, active) {
  const sessionId = session?.id || "";
  const signal = useOs(state => state.appSignals.outputs);
  const items = useNx(state => state.threads[sessionId]?.items);
  const [state, setState] = useState({ status: "idle", rows: [], error: "" });
  useEffect(() => {
    if (!sessionId || isFixtureId(sessionId)) return undefined;
    let alive = true;
    setState(current => ({ ...current, status: current.rows.length ? "refreshing" : "loading" }));
    outputsCall("list", { sessionId, limit: 40, offset: 0 })
      .then(data => { if (alive) setState({ status: "ready", rows: (data?.artifacts || []).map(outputRow), error: "" }); })
      .catch(failure => { if (alive) setState(current => ({ ...current, status: "error", error: failure?.message || "This chat's outputs couldn't be read." })); });
    return () => { alive = false; };
    // Read again when the card opens and when something new is published.
  }, [sessionId, active, signal?.seq]);
  // Images the agent showed in the conversation (tool and assistant attachments, not Paul's own uploads).
  const posted = [];
  for (const item of items || []) {
    if (item.kind === "user") continue;
    for (const attachment of item.data?.attachments || []) if (attachment?.kind === "image") posted.push(attachment);
  }
  return { status: state.status === "refreshing" ? "ready" : state.status, items: state.rows, error: state.error, posted, sessionId };
}

import { useEffect, useState } from "react";
import { Button, CloseButton, local } from "./nxPrimitives.jsx";
import { onTheWay } from "./nxComposerKept.js";
import { matchStart } from "./nxNewDraft.js";
import { isRetry } from "./nxDeviceContinuity.js";
import { useNx } from "./nxStore.js";
import { sessionForRun } from "./nxTurnControl.js";
import { folderName } from "./nxNewChatFolders.js";

const BOX = "new-chat";

/** Before the first answer there is no chat id. Remember only the destination,
 * words and attachment count. Never restore an access grant from a draft. */
export function useInterruptedStarts({ app, draft, folder, folderMode, branch, setFolder, setFolderMode }) {
  const [rows, setRows] = useState([]);
  useEffect(() => {
    let active = true;
    const read = async () => {
      const saved = (await onTheWay.left(BOX)).filter(row => row.start);
      if (!active) return;
      setRows(saved);
      const prior = saved.findLast(row => row.text === draft.trim() && row.start.app === app && isRetry(row.at));
      if (!prior || folder || folderMode || local.get("draft.new", "").trim() !== prior.text) return;
      if (prior.start.path) setFolder(current => current || { path: prior.start.path, name: folderName(prior.start.path) });
      if (prior.start.mode === "none") setFolderMode(current => current || "none");
    };
    void read();
    return () => { active = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- restore only at entry, never change a later folder choice

  const target = { app, path: folder?.path || "", mode: folderMode || "", branch };
  const retry = matchStart(rows, { ...target, text: draft.trim() });
  const runs = useNx(state => rows.length ? state.runs : null);
  const shown = rows.map(row => {
    const chat = row.run && sessionForRun(runs, row.run);
    return { ...row, chat, completed: Boolean(chat && runs[chat].state === "completed") };
  });
  const received = shown.some(row => row.chat && row.text === draft.trim() && row.start.app === app);
  const remove = id => {
    onTheWay.drop(BOX, id);
    setRows(old => old.filter(row => row.id !== id));
  };
  const keep = (run, text, count, routeId) => {
    const id = onTheWay.keep(BOX, text, { run, with: count, start: { ...target, routeId } });
    if (retry) remove(retry.id);
    return id;
  };
  const settle = (id, failure) => {
    if (!id) return;
    if (!failure) return remove(id);
    const row = onTheWay.release(BOX, id);
    if (!row) return;
    // A definite refusal leaves the original message in the box. If the
    // person already wrote something else, keep the first one separately.
    const refused = failure.status >= 400 && failure.status < 500 && failure.code !== "action_uncertain";
    if (refused && local.get("draft.new", "").trim() === row.text) return remove(id);
    setRows(old => [...old, row]);
  };
  return { rows: shown, retry, received, keep, settle, remove };
}

export function InterruptedStart({ row, draft, remove, restore, open }) {
  const inBox = draft.trim() === row.text;
  return <section className="nx-interrupted-start" aria-label="Interrupted new chat">
    <div role="status">{row.chat ? "The chat opened. Check the first message there." : "The first message may have arrived. Check Chats before sending it again."}
      {row.with && !row.chat ? " Check that its pictures and files are attached." : null}</div>
    {!inBox && row.text ? <p>{row.text}</p> : null}
    {row.chat ? <Button variant="outline" onClick={() => {
      if (row.completed || inBox) remove(row.id);
      open(row.chat, inBox && row.completed);
    }}>Open chat</Button>
      : !inBox && row.text ? <Button variant="outline" onClick={() => { restore(row.text); remove(row.id); }}>Put in message box</Button> : null}
    <CloseButton label="Dismiss interrupted message" onClick={() => remove(row.id)} />
  </section>;
}

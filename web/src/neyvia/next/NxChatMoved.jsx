import { useState } from "react";
import { callNx } from "./nxApi.js";
import { chatMoved } from "./nxChatMovedModel.js";
import { chatRead, loadList, retryThread } from "./nxStore.js";
import { Spinner } from "./nxPrimitives.jsx";

/** Above the message box: this chat is held by another app now, with one button that brings it back. */
export function ChatMoved({ session, appName }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const moved = chatMoved(session, appName);
  if (!moved) return null;
  const bringBack = async () => {
    setBusy(true); setError("");
    try {
      const { id } = session;
      const result = await callNx("connected_session_reclaim_command", { id });
      if (!result?.released) throw new Error("Codex still holds this chat. Try again when it's free.");
      // An in-flight read can still describe the old writer. Follow it with
      // the new owner before letting the composer send another message.
      await chatRead(id);
      await Promise.all([retryThread(id), loadList({ fresh: true })]);
    }
    catch (reason) { setError(reason?.message || "The chat couldn't be brought back. Try again."); }
    finally { setBusy(false); }
  };
  return (
    <div className="nx-composer-queued" role="status">
      <span>{error || moved.text}</span>
      {moved.canBringBack ? (
        <button type="button" className="nx-composer-switch" disabled={busy} onClick={() => void bringBack()} title={`Closes the ${appName} app on the Mac, then this chat continues here.`}>
          {busy ? <><Spinner size={13} /> Bringing it back…</> : "Quit Codex and return here"}
        </button>
      ) : null}
    </div>
  );
}

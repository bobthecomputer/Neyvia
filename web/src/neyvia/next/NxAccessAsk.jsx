import { Button } from "./nxPrimitives.jsx";
import "./nxAccess.css";

/** One inline choice for a Read only chat: allow edits for this chat, or keep it read only. */
export function NxAccessAsk({ text, onAllow, onKeep, allowLabel = "Allow edits", keepLabel = "Keep read only", busy = false }) {
  return (
    <div className="nx-access-ask" role="alert" data-nx-access-ask="">
      <span>{text}</span>
      <span className="nx-access-ask-actions">
        <Button size="sm" variant="ghost" disabled={busy} onClick={onKeep}>{keepLabel}</Button>
        <Button size="sm" variant="primary" disabled={busy} onClick={onAllow}>{allowLabel}</Button>
      </span>
    </div>
  );
}

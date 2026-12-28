import { useEffect, useRef, useState } from "react";

import { plainSentence } from "./nxErrorModel.js";
import { Button } from "./nxPrimitives.jsx";

// One provider key, pasted straight into Neyvia. The backend checks it with that provider's free key check before it
// saves it in Neyvia's own key store, so an expired or mistyped key is refused here instead of failing a chat later.
// The field is a password field, cleared once the provider said yes or no to the key. When nobody answered it is kept, as
// dots, for another try: some providers show a key only once. It goes with the row; the key never comes back to the screen.
// Not a <form>: the model picker sits inside the message box's form, and a browser never tells the page about a submit
// from a form inside a form. It reloaded the app instead, with the pasted key in the address. No ``name`` either.
// ``card`` is the provider's key card (kind "key"): its state, where the key was found, and the provider's key page.

const siteOf = url => { try { return new URL(url).hostname; } catch { return url; } };

export function NxKeyField({ api, card, focus, onSaved }) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const input = useRef(null);
  useEffect(() => {
    if (!focus) return;
    input.current?.closest(".nx-page-row")?.scrollIntoView?.({ block: "center" });
    input.current?.focus();
  }, [focus]);
  const label = card.label;

  async function save(event) {
    event.preventDefault();
    event.stopPropagation();
    const secret = value.trim();
    if (!secret || busy) return;
    setBusy(true);
    setResult(null);
    try {
      const done = await api({ operation: "save-key", provider: card.provider, secret, fromClick: true });
      if (done.saved || ["ok", "expired", "refused"].includes(done.verdict)) setValue("");
      setResult({ ok: Boolean(done.saved), text: done.why });
      if (done.saved) await onSaved?.(card.provider);
    } catch (failure) {
      setResult({ ok: false, text: plainSentence(failure) || "Neyvia could not confirm that the key was saved. Try again in a moment." });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="nx-cn-keyfield" role="group" data-key-field={card.provider} aria-label={`${label} key`}>
      <div className="nx-set-add">
        <input ref={input} className="nx-input" type="password" autoComplete="off" onKeyDown={event => { if (event.key === "Enter" && !event.nativeEvent.isComposing) void save(event); }} spellCheck={false}
          placeholder={card.state === "connected" ? `Paste another ${label} key` : `Paste your ${label} key`} aria-label={`${label} key`} value={value} onChange={event => setValue(event.target.value)} />
        <Button variant="outline" type="button" onClick={save} loading={busy} disabled={!value.trim()}>Check and save</Button>
      </div>
      <p>Make one at <a href={card.keyPage} target="_blank" rel="noreferrer">{siteOf(card.keyPage)}</a>{card.keyHint ? `: ${card.keyHint}` : ""}. It stays on this PC and is never shown again.</p>
      {result ? <p className={result.ok ? undefined : "nx-notice is-error"} role={result.ok ? "status" : "alert"}>{result.text}</p> : null}
    </div>
  );
}

export default NxKeyField;

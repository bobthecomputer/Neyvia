import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useState } from "react";
import { callTool } from "./nxBus.js";
import { Button, Spinner } from "./nxPrimitives.jsx";

export function SystemPromptPreview({ item, onClose }) {
  const [state, setState] = useState({ text: null, error: "" });
  useEffect(() => {
    let current = true;
    setState({ text: null, error: "" });
    callTool("neyvia.system_prompts.read", { id: item.id }).then(receipt => {
      const result = receipt?.result ?? receipt;
      if (!current) return;
      setState(result?.exists ? { text: result.text, error: "" }
        : { text: null, error: "This saved prompt is no longer available." });
    }, error => { if (current) setState({ text: null, error: error.message || "The prompt couldn't be read." }); });
    return () => { current = false; };
  }, [item.id]);
  return <div className="nx-sp-full">
    <div><strong>{item.name}</strong><Button size="sm" onClick={onClose}>Close preview</Button></div>
    {state.error ? <p role="alert" className="nx-sp-error">{(<ErrorNotice error={state.error} />)}</p>
      : state.text === null ? <p className="nx-sp-quiet"><Spinner /> Reading the full prompt…</p>
        : <textarea className="nx-input" aria-label={`${item.name} system prompt`} value={state.text} readOnly rows={8} spellCheck={false} />}
    <p className="nx-sp-quiet">Reading this prompt does not select it.</p>
  </div>;
}

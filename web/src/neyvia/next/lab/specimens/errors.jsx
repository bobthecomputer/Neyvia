import { useState } from "react";
import { ErrorNotice, PanelError, ChatError, ToastError } from "../../NxErrorNotice.jsx";
import { ERROR_KINDS } from "../../nxErrorModel.js";
import { callNx } from "../../nxApi.js";

export const title = "Errors and recovery";
export default function Errors() {
  const [error, setError] = useState(null);
  const [kind, setKind] = useState("crash");
  const read = async () => {
    setError(null);
    try { await callNx("n6_unknown_error_command"); }
    catch (failure) { setError(failure); }
  };
  return <div>
    <p>Production error components. The first button makes a real request; the selector is a presentation-only sample.</p>
    <button type="button" onClick={read}>Request an unsupported command</button>
    {error ? <PanelError error={error} onRetry={read} /> : null}
    <label>Sample kind <select value={kind} onChange={event => setKind(event.target.value)}>{ERROR_KINDS.map(value => <option key={value}>{value}</option>)}</select></label>
    <ErrorNotice error={{ kind, message: `Technical example: ${kind}`, status: 500 }} />
    <PanelError error={{ kind, message: `Technical example: ${kind}`, status: 500 }} onRetry={read} />
    <ChatError error={{ kind, message: `Technical example: ${kind}`, status: 500 }} />
    <ToastError error={{ kind, message: `Technical example: ${kind}`, status: 500 }} />
  </div>;
}

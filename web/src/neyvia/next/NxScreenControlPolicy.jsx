import { useEffect, useState } from "react";
import { projectScreenControl } from "./nxScreenControlPolicy.js";
import { noticeWords } from "./nxErrorModel.js";
import "./nxScreenControlPolicy.css";

// Owner-only project choice. Unset projects inherit the effective chat mode.
export function NxScreenControlPolicy({ folder }) {
  const [state, setState] = useState({ policy: "", loading: true, saving: false, error: "" });
  useEffect(() => {
    let alive = true;
    setState({ policy: "", loading: true, saving: false, error: "" });
    if (folder) projectScreenControl(folder).then(reply => {
      if (alive) setState({ policy: reply.policy || "", loading: false, saving: false, error: "" });
    }).catch(error => { if (alive) setState(current => ({ ...current, loading: false, error: error.message })); });
    return () => { alive = false; };
  }, [folder]);
  if (!folder) return null;
  const choose = async policy => {
    setState(current => ({ ...current, saving: true, error: "" }));
    try {
      const reply = await projectScreenControl(folder, policy);
      setState({ policy: reply.policy, loading: false, saving: false, error: "" });
    } catch (error) { setState(current => ({ ...current, saving: false, error: error.message })); }
  };
  return <div className="nx-screen-policy">
    <label>Screen control
      <select aria-label="Screen control for this project" value={state.policy} disabled={state.loading || state.saving} onChange={event => void choose(event.target.value)}>
        <option value="" disabled>Use chat access mode</option>
        <option value="ask_each_time">Ask each time</option>
        <option value="agent_desktop">Allowed on the agent desktop</option>
      </select>
    </label>
    <p>{state.policy ? "Saved for every chat in this project, whatever its mode." : "Full-access chats can use their own agent desktop. Choose once to set this project’s rule."} Your desktop stays private. Sending, publishing and purchases keep their existing approval rules.</p>
    {state.error ? <p role="alert">{noticeWords(state.error)}</p> : null}
  </div>;
}

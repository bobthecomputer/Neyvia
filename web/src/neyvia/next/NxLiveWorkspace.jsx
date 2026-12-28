import { useEffect, useState } from "react";
import { NxLivePreview } from "./NxLivePreview.jsx";
import { NxPreviewPane } from "./NxPreviewPane.jsx";
import { NxPerception } from "./NxPerception.jsx";
import { CommentsLayer, StageTools } from "./NxComments.jsx";
import { cuaClient } from "./nxCuaApi.js";
import { useHistoryRecording } from "./useHistoryRecording.js";
import { Button } from "./nxPrimitives.jsx";
import "./nxLiveWorkspace.css";

export function useChatScreens(sessionId) {
  const recording = useHistoryRecording(sessionId);
  const [screens, setScreens] = useState([]);
  useEffect(() => {
    let alive = true;
    const read = async () => {
      try {
        const client = await cuaClient(); const state = await client.state("");
        const own = (state.sessions || []).filter(row => row.owner?.chatId && [sessionId, String(sessionId).split(":").pop()].includes(row.owner.chatId));
        if (alive) setScreens(own);
      } catch { /* Live output retains its own read error; no unrelated screen is substituted. */ }
    };
    void read(); const timer = setInterval(() => { if (!document.hidden) void read(); }, 8000);
    return () => { alive = false; clearInterval(timer); };
  }, [sessionId]);
  return { screens, recording };
}

export function NxLiveWorkspace({ session, mini = false }) {
  const { screens, recording } = useChatScreens(session?.id);
  const [chosen, setChosen] = useState("");
  const [source, setSource] = useState("screen");
  const [perception, setPerception] = useState("");
  const screen = screens.find(row => row.id === chosen) || screens.find(row => row.status === "active") || screens[0];
  const screenId = screen?.id || recording.run?.cuaSession || "";
  const stage = { type: "pane", kind: "live", target: session?.id || "" };
  return <section className={`nx-live-workspace nx-stage${mini ? " is-mini" : ""}`} aria-label="Live: screens, notes and checks">
    {!mini ? <header className="nx-live-workspace-tools"><div className="nx-live-sources" role="group" aria-label="Live source">{screenId ? <Button size="sm" active={source === "screen"} onClick={() => setSource("screen")}>The screen</Button> : null}<Button size="sm" active={!screenId || source === "output"} onClick={() => setSource("output")}>Commands and pages</Button></div>{screens.length > 1 ? <select aria-label="Screen session" value={screen?.id || ""} onChange={e => setChosen(e.target.value)}>{screens.map(row => <option key={row.id} value={row.id}>{row.owner?.title || row.id}</option>)}</select> : null}<StageTools stage={stage} session={session} title="Live" phone /></header> : null}
    <div className="nx-stage-body nx-live-workspace-body">
      {screenId && source === "screen" ? <NxPreviewPane target={screenId} session={session} embedded onPerception={setPerception} /> : <NxLivePreview sessionId={session?.id} />}
      {perception && !mini ? <aside className="nx-live-perception" aria-label="What the agent reads"><Button size="sm" onClick={() => setPerception("")}>Close what it reads</Button><NxPerception target={perception} embedded /></aside> : null}
    </div>
    {!mini ? <CommentsLayer stage={stage} session={session} title="Live" /> : null}
  </section>;
}

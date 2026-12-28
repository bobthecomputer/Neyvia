import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useState } from "react";
import { ServiceImg } from "./NxServiceImg.jsx";
import { keyframeUrl } from "./agentview/nxAgentViewApi.js";
import { framePair } from "./nxHistoryModel.js";

export function NxHistoryFrames({ recording, at, compare = false, onMoment }) {
  const [surface, setSurface] = useState("");
  const [split, setSplit] = useState(50);
  const { before, after } = framePair(recording.data?.keyframes, at, surface);
  const surfaces = recording.data?.surfaces || [];
  return <div className="nx-history-frames">
    {surfaces.length > 1 ? <select aria-label="Recorded screen" value={surface} onChange={e => setSurface(e.target.value)}><option value="">Follow the recorded work</option>{surfaces.map(row => <option key={row.id} value={row.id}>{row.label}</option>)}</select> : null}
    {!after ? <p className="nx-rp-line is-faint">{(recording.error ? (<ErrorNotice error={recording.error} />) : "No picture was recorded at this moment. Move along the timeline to find one.")}</p> : <>
      <div className="nx-history-picture" style={{ aspectRatio: `${after.w || 16} / ${after.h || 9}` }}>
        <ServiceImg src={keyframeUrl(recording.run.key, after.id)} alt="After: recorded screen at the selected moment" />
        {compare && before ? <div className="nx-history-before" style={{ clipPath: `inset(0 ${100 - split}% 0 0)` }}><ServiceImg src={keyframeUrl(recording.run.key, before.id)} alt="Before: previous recorded picture of this screen" /></div> : null}
        {compare && before ? <span className="nx-history-divider" style={{ left: `${split}%` }} /> : null}
      </div>
      {!compare && onMoment ? <div className="nx-history-filmstrip" aria-label="Recorded moments">{(recording.data?.keyframes || []).filter(row => !surface || row.surface === surface).map(row => <button type="button" key={row.id} aria-label={`Go to recorded picture at ${new Date(row.t * 1000).toLocaleTimeString("en-GB")}`} aria-pressed={after?.id === row.id} onClick={() => onMoment(row.t * 1000)}><ServiceImg src={keyframeUrl(recording.run.key, row.id)} alt="" loading="lazy" /></button>)}</div> : null}
      {compare ? before ? <label className="nx-history-comparison">Before<input aria-label="Before and after comparison" type="range" min="0" max="100" value={split} onChange={e => setSplit(Number(e.target.value))} />After</label> : <p className="nx-rp-line is-faint">This is the first picture of this screen; there is no earlier picture to compare.</p> : null}
    </>}
  </div>;
}

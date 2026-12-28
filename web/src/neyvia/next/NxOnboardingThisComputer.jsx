import { useEffect, useState } from "react";

import { callNx } from "./nxApi.js";
import { Button, Segmented } from "./nxPrimitives.jsx";
import { pcSystem } from "./nxMachine.js";
import { speechHere } from "./nxOnboardingModel.js";

/** Setup's question about this computer: what runs on it, with the recommended choice already picked. */
export function ThisComputer({ laya, onLaya, onGetSpeech, onChooseSpeech }) {
  const [speechRow, setSpeechRow] = useState(undefined);
  useEffect(() => {
    let live = true;
    callNx("components_status_command", { component: "dictation" }, { signal: AbortSignal.timeout(4000) })
      .then(answer => { if (live) setSpeechRow(answer?.components?.find(row => row.id === "dictation") || null); })
      .catch(() => { if (live) setSpeechRow(null); });
    return () => { live = false; };
  }, []);
  const speech = speechRow === undefined ? null : speechHere(speechRow, pcSystem());
  if (!laya?.here && !speech) return null;
  return (
    <section className="nx-onb-here" aria-labelledby="nx-onb-here-title">
      <h3 id="nx-onb-here-title">What runs on this computer</h3>
      {laya?.here ? (
        <div className="nx-onb-here-row">
          <p><strong>Quick answers</strong><span>LAYA, already included. Works offline.</span></p>
          <Segmented label="Quick answers on this computer" size="sm" value={laya.on ? "on" : "off"}
            options={[{ value: "on", label: "On (recommended)" }, { value: "off", label: "Off" }]} onChange={value => onLaya(value === "on")} />
        </div>
      ) : null}
      {speech ? (
        <div className="nx-onb-here-row" data-speech={speech.state}>
          <p><strong>Talking instead of typing</strong><span>{speech.line}</span></p>
          {speech.state === "download" ? <Button variant="outline" onClick={onGetSpeech}>Get offline speech</Button>
            : <Button onClick={onChooseSpeech}>Other choices</Button>}
        </div>
      ) : null}
    </section>
  );
}

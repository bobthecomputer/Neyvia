import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useState } from "react";
import { Film } from "lucide-react";

import { Icon, Spinner, local } from "./nxPrimitives.jsx";
import { ServiceMedia } from "./NxPageAddress.jsx";
import { landingClipUrl, readLandingClips } from "./nxChangesApi.js";
import { whileVisible } from "./nxVisibleStream.js";
import "./nxToday.css";

// Idea 57: when a change from this chat lands (the merge desk's Accept, or a release), Neyvia records a short demo clip
// of it in a hidden browser and it shows here, as the landing's finish card: what landed, playable, with its poster.
// Recording takes about a minute; until then the card says so. Off: localStorage nx.landingClips.off.

const KIND = { "merge-desk": "Accepted change", release: "Release", feature: "Feature" };

export function NxLandingClips({ sessionId }) {
  const [data, setData] = useState(null);
  const off = local.get("landingClips.off", false);
  useEffect(() => !sessionId || off ? undefined : whileVisible(() => {
    let alive = true;
    let timer = 0;
    const read = async () => {
      try {
        const next = await readLandingClips(sessionId);
        if (!alive) return;
        setData(next);
        const busy = (next?.landings || []).some(row => row.state === "recording");
        timer = setTimeout(read, busy ? 4000 : 30000);
      } catch {
        if (alive) timer = setTimeout(read, 30000);
      }
    };
    void read();
    return () => { alive = false; clearTimeout(timer); };
  }), [sessionId, off]);
  const rows = data?.landings || [];
  if (off || !rows.length) return null;
  return <section className="nx-landing-clips" data-landing-clips={sessionId} aria-label="Demo clips of what landed">
    {rows.slice(0, 3).map(row => (
      <article key={row.id} className="nx-landing" data-landing={row.id} data-landing-state={row.state}>
        <header><Icon as={Film} size={14} /><strong>{KIND[row.kind] || "Landed"}{row.commit ? ` · ${String(row.commit).slice(0, 8)}` : ""}</strong>
          <span>{row.state === "recording" ? <><Spinner size={10} /> Recording a demo clip in a hidden browser…</>
            : row.clips?.length ? `${row.clips.length} demo ${row.clips.length === 1 ? "clip" : "clips"}` : "No clip recorded"}</span></header>
        {(row.clips || []).map(clip => (
          <figure key={clip.clip} className="nx-landing-clip" data-clip={clip.clip}>
            {clip.file ? <ServiceMedia src={landingClipUrl(clip.file)} poster={clip.poster ? landingClipUrl(clip.poster) : undefined}
              controls muted playsInline preload="metadata" aria-label={`Demo clip: ${clip.label}`} /> : null}
            <figcaption>{clip.label}{clip.seconds ? ` · ${Math.round(clip.seconds)} s` : ""}</figcaption>
          </figure>
        ))}
        {(row.failed || []).map(fail => <p key={fail.feature} className="nx-today-note">Clip for {fail.feature} not recorded: {(<ErrorNotice error={fail.error} />)}</p>)}
      </article>
    ))}
  </section>;
}

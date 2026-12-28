import { ErrorNotice } from "../NxErrorNotice.jsx";
import { useEffect, useState } from "react";
import { MonitorPlay } from "lucide-react";
import { useFrameStream } from "../NxBrowserParts.jsx";
import { Icon, StatusDot } from "../nxPrimitives.jsx";
import { keyframeUrl } from "./nxAgentViewApi.js";
import { useServiceImageSrc } from "../NxServiceImg.jsx";

/** Browser tiles follow the owned tab without changing its viewport or input authority. The tile says which picture it
 * shows: "Live" only for the live page stream, "Recorded" for the run's last saved picture (the past, never shown as live). */
export function AgentCardPreview({ run, surface }) {
  const [failed, setFailed] = useState("");
  const [loaded, setLoaded] = useState("");
  const tabId = surface?.source === "browser" ? surface.id.slice(1) : "";
  const { frame, error } = useFrameStream({ id: tabId }, { enabled: Boolean(tabId && run.status !== "ended") });
  const src = frame?.dataUrl || (run.lastKeyframe ? keyframeUrl(run.key, run.lastKeyframe) : "");
  const shown = useServiceImageSrc(src);
  useEffect(() => setFailed(""), [src]);
  const title = surface?.title || surface?.label || run.title || "Agent screen";
  const available = !error && src && shown && failed !== src;
  const live = Boolean(frame?.dataUrl) && run.status !== "ended";
  return <span className="nx-av-card-picture">
    {available && loaded === src ? (live
      ? <span className="nx-av-card-live"><StatusDot tone="live" pulse />Live</span>
      : <span className="nx-av-card-live is-recorded" title="The last picture the agent's run recorded, not a live view">Recorded</span>) : null}
    {!available || loaded !== src ? <span className="nx-av-card-wait" role="status"><Icon as={MonitorPlay} size={20} /><strong>{title}</strong><span>{(error ? (<ErrorNotice error={error} />) : run.status === "ended" ? "No saved picture is available" : "Waiting for the live picture")}</span></span> : null}
    {available ? <img src={shown} alt={title} style={{ visibility: loaded === src ? "visible" : "hidden" }} onLoad={() => setLoaded(src)} onError={() => setFailed(src)} /> : null}
  </span>;
}

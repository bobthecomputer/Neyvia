import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { rawUrl } from "./nxDocsApi.js";
import { useMediaAddress } from "./NxPageAddress.jsx";
import { phoneScopedUrl } from "../../phoneRouting.js";
import { ObservedImage, usePaneObservation } from "./NxPaneObserver.jsx";

let sequence = 0;

/** Decode from the guarded disk stream. Observation contains identity, never media bytes. */
export function NxMediaPreview({ file, version = "", time = "" }) {
  const observation = usePaneObservation();
  const runtime = useMemo(() => `disk-media:${++sequence}`, []);
  const url = `${phoneScopedUrl(rawUrl(file.path))}${file.media?.version ? `&version=${encodeURIComponent(file.media.version)}` : `&v=${encodeURIComponent(version)}`}${time}`;
  const player = useRef(null);
  const media = useMediaAddress(url), src = media.src;
  const shown = useRef(src);
  const resume = useRef(null);
  const [error, setError] = useState("");
  const kind = file.media?.kind || file.kind;
  const Player = kind === "audio" ? "audio" : kind === "video" ? "video" : null;
  useLayoutEffect(() => {
    setError("");
    if (!src || shown.current === src) return;
    observation.withdraw();
    const element = player.current;
    if (element) {
      resume.current = { time: element.currentTime, playing: !element.paused };
      element.src = src;
      element.load();
    }
    shown.current = src;
  }, [src, observation]);
  useLayoutEffect(() => () => observation.withdraw(), [observation]);
  const fail = event => {
    if (event && Player && media.renew()) return; // its address ran out while it was paused: the next one goes on from here
    const message = Player ? `This ${kind} could not be played. Its format may not be supported.` : "This image could not be loaded.";
    setError(message);
    observation.fail(message);
  };
  useLayoutEffect(() => { if (media.error) fail(); }, [media.error]); // eslint-disable-line react-hooks/exhaustive-deps
  const loaded = event => {
    const element = event.currentTarget;
    if (element.readyState < 2 || (kind === "video" && !element.videoWidth) || element.error) return;
    const decoded = kind === "audio" ? element.duration : `${element.videoWidth}x${element.videoHeight}`;
    void observation.report({ runtimeId: runtime, content: file.media?.identity || `${kind}\n${url}\n${decoded}` });
  };
  const metadata = event => {
    const at = resume.current;
    if (!at) return;
    resume.current = null;
    const element = event.currentTarget;
    try { element.currentTime = Math.min(at.time, Math.max(0, (element.duration || at.time) - 0.05)); } catch { /* Wait for a seekable frame. */ }
    if (at.playing) void element.play().catch(() => {});
  };
  return <div className="nx-media-preview">
    {error ? <p role="alert" className="nx-fp-note">{(<ErrorNotice error={error} />)}</p> : null}
    <div className="nx-pane-image">
      {Player ? <Player ref={player} src={shown.current || undefined} controls playsInline preload={observation.active ? "auto" : "metadata"} aria-label={file.name} onLoadedData={loaded} onCanPlay={loaded} onLoadedMetadata={metadata} onError={fail} />
        : <ObservedImage src={url} alt={file.name} runtime={runtime} content={file.media?.identity} onError={fail} />}
    </div>
  </div>;
}

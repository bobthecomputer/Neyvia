import { useEffect, useRef, useState } from "react";
import { backendBase, isDesktopApp } from "./nxApi.js";
import { needsServiceFetch, serviceStreamSrc } from "./nxServiceAuth.js";

export function StoryVideo({ asset, sessionId, onVideoPlay }) {
  const route = asset.url || `/api/connected/media?session=${encodeURIComponent(sessionId)}&media=${encodeURIComponent(asset.mediaRef)}`;
  const url = route.startsWith("/") ? `${backendBase()}${route}` : route;
  const [src, setSrc] = useState(null);
  const [failed, setFailed] = useState(false);
  const renew = useRef(null);
  const position = useRef({ time: 0, playing: false, restore: false });
  useEffect(() => {
    let active = true;
    let renewing = false;
    let failures = [];
    position.current = { time: 0, playing: false, restore: false };
    setFailed(false);
    setSrc(null);
    const load = async (retry = false) => {
      if (!active || renewing) return;
      if (retry) {
        const now = Date.now();
        failures = failures.filter(at => now - at < 10000);
        if (!needsServiceFetch(url) || failures.length >= 1) { setFailed(true); return; }
        failures.push(now);
        position.current.restore = true;
      }
      renewing = true;
      try {
        const source = await serviceStreamSrc(url);
        if (active) setSrc(source);
      } catch { if (active) setFailed(true); }
      finally { renewing = false; }
    };
    renew.current = () => void load(true);
    void load();
    return () => { active = false; renew.current = null; };
  }, [url]);
  const restore = event => {
    const video = event.currentTarget;
    if (!position.current.restore) return;
    position.current.restore = false;
    video.currentTime = position.current.time;
    if (position.current.playing) void video.play().catch(() => {});
  };
  const label = asset.name || "Recorded clip";
  const Player = asset.kind === "audio" ? "audio" : "video";
  return failed ? <p className="nx-story-unavailable">{label} is unavailable.</p> : <figure className="nx-story-media"><Player src={src || undefined} crossOrigin={isDesktopApp() ? "anonymous" : undefined} controls playsInline preload="metadata" aria-label={label}
    onLoadedMetadata={restore}
    onTimeUpdate={event => { if (!position.current.restore && !event.currentTarget.error && event.currentTarget.readyState > 0) position.current.time = event.currentTarget.currentTime; }}
    onSeeking={event => { if (!position.current.restore) position.current.time = event.currentTarget.currentTime; }}
    onPlay={event => { position.current.playing = true; onVideoPlay?.(event); }}
    onPause={event => { if (!event.currentTarget.error && !position.current.restore) position.current.playing = false; }}
    onError={() => renew.current?.()} /><figcaption>{label}</figcaption></figure>;
}


import { useEffect, useRef, useState } from "react";
import { frameLoader } from "./nxFrameLoader.js";
import { serviceImageSrc } from "./nxServiceAuth.js";

const revokeLater = src => { if (String(src || "").startsWith("blob:")) setTimeout(() => URL.revokeObjectURL(src), 2000); };

export function useFrameImage(client, sessionId, windowId, frame) {
  const [shown, setShown] = useState(null);
  const queue = useRef(null);
  useEffect(() => {
    if (!client || !sessionId || windowId == null) return undefined;
    let current = "";
    const loader = frameLoader(async next => {
      // In the desktop app the frame arrives as a blob: URL (see serviceImageSrc); preload it either way.
      next.src = await serviceImageSrc(next.src);
      await new Promise((resolve, reject) => {
        const image = new Image();
        image.onload = resolve;
        image.onerror = () => { revokeLater(next.src); reject(new Error("Preview image could not be loaded.")); };
        image.src = next.src;
      });
    }, next => { revokeLater(current); current = next.src; setShown(next); }, error => setShown(previous => ({
      ...(previous?.sessionId === sessionId && previous?.windowId === windowId ? previous : {}),
      sessionId, windowId, error: error.message,
    })));
    queue.current = loader;
    return () => { loader.close(); revokeLater(current); if (queue.current === loader) queue.current = null; };
  }, [client, sessionId, windowId]);
  useEffect(() => {
    if (!frame || frame.unavailable || !queue.current) return;
    queue.current.push({ src: client.frameUrl(sessionId, windowId, frame.seq), frame, sessionId, windowId });
  }, [client, sessionId, windowId, frame?.seq, frame?.unavailable]);
  return shown?.sessionId === sessionId && shown?.windowId === windowId ? shown : null;
}

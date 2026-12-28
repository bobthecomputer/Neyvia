import { useEffect, useState } from "react";
import { needsServiceFetch, serviceImageSrc } from "./nxServiceAuth.js";

/** The src to show for an image the PC service guards. In the desktop app that is a blob: URL fetched with
 *  the session (an <img> carries no credentials across sites); everywhere else it is the URL itself. */
export function useServiceImageSrc(url) {
  const fetched = needsServiceFetch(url);
  const [shown, setShown] = useState({ url: "", src: "" });
  useEffect(() => {
    if (!fetched) return undefined;
    let live = true, src = "";
    // A failed fetch shows the plain URL, so the <img>'s own onError (each caller's fallback) still runs.
    serviceImageSrc(url).then(next => { src = next; if (live) setShown({ url, src: next }); else URL.revokeObjectURL(next); }, () => { if (live) setShown({ url, src: url }); });
    return () => { live = false; if (src.startsWith("blob:")) setTimeout(() => URL.revokeObjectURL(src), 2000); };
  }, [url, fetched]);
  if (!fetched) return url;
  return shown.url === url ? shown.src : "";
}

export function ServiceImg({ src, alt = "", ...rest }) {
  const shown = useServiceImageSrc(src);
  return shown ? <img src={shown} alt={alt} {...rest} /> : null;
}

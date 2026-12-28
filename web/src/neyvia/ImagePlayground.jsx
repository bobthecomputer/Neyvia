import { useEffect, useState } from "react";

/**
 * A library thumbnail that is honest about loading: a soft shimmer while the file arrives, the
 * picture fading in once decoded, and a quiet card saying the file isn't on this PC when it can't
 * be read (receipts can outlive their images).
 */
export function ArtifactThumb({ src, alt, onMissing }) {
  const [state, setState] = useState(src ? "loading" : "missing");
  useEffect(() => { setState(src ? "loading" : "missing"); }, [src]);
  useEffect(() => { if (state === "missing") onMissing?.(); }, [state]);
  return (
    <div className="image-thumb" data-state={state}>
      {src && state !== "missing" ? (
        <img alt={alt} src={src} loading="lazy" decoding="async" onLoad={() => setState("ready")} onError={() => setState("missing")} />
      ) : null}
      {state === "missing" ? (
        <span className="image-thumb-missing">
          <svg aria-hidden="true" viewBox="0 0 64 44" width="64" height="44"><rect x="1" y="1" width="62" height="42" rx="5" fill="none" stroke="currentColor" strokeOpacity=".35" /><circle cx="46" cy="13" r="5" fill="currentColor" fillOpacity=".35" /><path d="M4 38 L22 18 L34 30 L42 23 L60 38 Z" fill="currentColor" fillOpacity=".22" /></svg>
          <small>Image file not on this PC</small>
        </span>
      ) : null}
    </div>
  );
}

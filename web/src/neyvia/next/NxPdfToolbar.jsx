import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Highlighter, MessageSquareQuote, ZoomIn, ZoomOut } from "lucide-react";

import { Button, IconButton } from "./nxPrimitives.jsx";

// The PDF app's tool line: which page, how big, and what to do with the words you selected.

function PageField({ page, pages, onGo }) {
  const [draft, setDraft] = useState(String(page));
  useEffect(() => setDraft(String(page)), [page]);
  return (
    <label className="nx-pdf-pagefield">
      <input aria-label="Page" inputMode="numeric" value={draft} onChange={event => setDraft(event.target.value.replace(/\D/g, ""))} onFocus={event => event.target.select()}
        onKeyDown={event => { if (event.key === "Enter") onGo(Number(draft)); }} onBlur={() => setDraft(String(page))} />
      <span>of {pages}</span>
    </label>
  );
}

export function NxPdfToolbar({ page, pages, scale, onGo, onZoom, onFit, query, hits, activeHit, onStepHit, searching, canHighlight, onHighlight, onAsk, askLabel }) {
  if (!pages) return null;
  return (
    <div className="nx-pdf-bar" role="toolbar" aria-label="PDF">
      {canHighlight ? <Button variant="outline" icon={Highlighter} aria-label="Highlight" title="Highlight the selected words (H)" onClick={onHighlight}>Highlight</Button> : null}
      {query ? (
        <span className="nx-pdf-matchnav">
          <span className="nx-pdf-hits" role="status">{searching ? "Searching" : hits ? `${activeHit + 1} of ${hits} found` : "Not found"}</span>
          {hits > 1 ? <><IconButton icon={ChevronLeft} label="Previous match" onClick={() => onStepHit(-1)} /><IconButton icon={ChevronRight} label="Next match" onClick={() => onStepHit(1)} /></> : null}
        </span>
      ) : (
        <span className="nx-pdf-pages">
          <IconButton icon={ChevronLeft} label="Previous page" disabled={page <= 1} onClick={() => onGo(page - 1)} />
          <PageField page={page} pages={pages} onGo={onGo} />
          <IconButton icon={ChevronRight} label="Next page" disabled={page >= pages} onClick={() => onGo(page + 1)} />
        </span>
      )}
      <span className="nx-pdf-zoomgroup">
        <IconButton icon={ZoomOut} label="Smaller" onClick={() => onZoom(-1)} />
        <button type="button" className="nx-pdf-zoom" title="Fit to the width" aria-label={`${Math.round(scale * 100)}%, fit to the width`} onClick={onFit}>{Math.round(scale * 100)}%</button>
        <IconButton icon={ZoomIn} label="Bigger" onClick={() => onZoom(1)} />
      </span>
      {onAsk ? <Button className="nx-pdf-ask" icon={MessageSquareQuote} aria-label={askLabel || "Ask about this PDF"} title={askLabel} onClick={onAsk}>Ask about this page</Button> : null}
    </div>
  );
}

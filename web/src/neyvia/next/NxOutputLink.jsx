import { useState } from "react";
import { PlayableLink, showFile, Viewer, useSource } from "./NxMedia.jsx";
import { playableKind } from "./nxOutputLinks.js";
import { assetAttachment, assetSource } from "./nxRunViewModel.js";

export function outputGallery(assets, view) {
  return assets.filter(row => row.kind === "image" && row.mediaRef).map(row => ({ key: row.mediaRef, attachment: assetAttachment(row), alt: row.name, caption: `${row.name} · ${assetSource(row, view)}` }));
}

// Shared by Markdown and the Outputs tab; opening a filename never needs the panel.
export function OutputLink({ asset, sessionId, view, children }) {
  const [open, setOpen] = useState(false);
  const src = useSource(open && asset.kind === "image" ? sessionId : null, open && asset.kind === "image" ? assetAttachment(asset) : null);
  if (playableKind(asset)) return <PlayableLink asset={asset} sessionId={sessionId}>{children}</PlayableLink>;
  const images = outputGallery(view?.assets || [asset], view);
  return <><a href={`#output-${encodeURIComponent(asset.mediaRef || asset.path)}`} onClick={event => { event.preventDefault(); event.stopPropagation(); if (asset.kind === "image") setOpen(true); else showFile("file", asset.path, sessionId); }}>{children || asset.name}</a>
    {open && <Viewer src={src} caption={`${asset.name} · ${assetSource(asset, view)}`} sessionId={sessionId} items={images} index={Math.max(0, images.findIndex(row => row.key === asset.mediaRef))} alt={asset.name} onClose={() => setOpen(false)} />}</>;
}

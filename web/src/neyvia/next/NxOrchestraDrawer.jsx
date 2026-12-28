import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";

import { CloseButton } from "./nxPrimitives.jsx";
import { SubAgentDetail } from "./NxSubAgents.jsx";
import { modelLabel } from "./nxSubAgentModel.js";

/** Native dialog supplies focus trapping and Escape; closing restores the parent row. */
export function NxOrchestraDrawer({ row, parentId, ThreadItems, onClose, onSend }) {
  const dialog = useRef(null);
  useEffect(() => {
    const previous = document.activeElement;
    dialog.current?.showModal();
    return () => { dialog.current?.close(); if (previous?.isConnected) previous.focus(); };
  }, []);
  return createPortal(
    <dialog ref={dialog} className="nx-orchestra-drawer" aria-label={`${row.title}: worker chat`}
      onCancel={event => { event.preventDefault(); onClose(); }}
      onClick={event => { if (event.target === event.currentTarget) { const box = event.currentTarget.getBoundingClientRect(); if (event.clientX < box.left) onClose(); } }}>
      <div className="nx-orchestra-drawer-head">
        <div><span className="nx-oc-eyebrow">Worker chat · {modelLabel(row.model)}</span><h2>{row.title}</h2></div>
        <CloseButton label="Close worker chat" onClick={onClose} />
      </div>
      <SubAgentDetail row={row} parentId={parentId} lead="Neyvia" ThreadItems={ThreadItems} appName="Neyvia" onSend={onSend} />
    </dialog>, document.querySelector(".nx") || document.body,
  );
}

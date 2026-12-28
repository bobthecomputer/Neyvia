import { CHAT_TABS, SurfaceSlot } from "./NxPlacement.jsx";
import { NxPanelViewPicker } from "./NxPanelAppTabs.jsx";
import { useOs, os } from "./nxOsStore.js";
import { Button, useMedia } from "./nxPrimitives.jsx";

/** The place beside a chat that an app fills. Its bar (NxStage) holds the tabs; a phone, where the app covers the chat,
 *  keeps a way back and a picker above it. */
export function NxAppPanel({ session, onTab }) {
  const phone = useMedia("(max-width:760px)");
  const window = useOs(s => s.windows.find(win => win.placement === "side"));
  return <section className="nx-chat-panel nx-app-panel" aria-label="Beside the chat">
    {phone && session ? <header className="nx-chat-panel-head"><Button size="sm" onClick={() => { os.parkWindow(window.id); }}>Chat</Button><NxPanelViewPicker nativeTabs={CHAT_TABS} selected={window?.id || ""} onTab={onTab} /></header> : null}
    <div className="nx-app-panel-slot" role="tabpanel" id={`nx-app-${window?.id}`}><SurfaceSlot name="side" /></div>
  </section>;
}

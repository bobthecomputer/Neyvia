
import { os, useOs, getOs } from "./nxOsStore.js";
import { useApps } from "./nxApps.js";
import { stageName } from "./NxStage.jsx";
import { CloseButton } from "./nxPrimitives.jsx";

export function showChatPanelTab(tab, onTab) {
  return () => { const open = getOs().windows.find(win => win.placement === "side"); if (open) os.parkWindow(open.id); onTab(tab); };
}

/** What can stand beside this chat: its history and details, and the apps opened with it. The app in front is closed by
 *  its own bar, so only the others carry a close here. */
export function NxPanelAppTabs({ nativeTabs = [], selected, onTab }) {
  const windows = useOs(s => s.windows);
  const { suites } = useApps();
  const apps = windows.filter(win => win.tabbed);
  return <div className="nx-chat-panel-tabs" role="tablist" aria-label="This chat’s work">
    {nativeTabs.map(tab => <button type="button" role="tab" key={tab.id} aria-selected={selected === tab.id} aria-controls={`nx-panel-${tab.id}`} id={`nx-panel-tab-${tab.id}`} onClick={showChatPanelTab(tab.id, onTab)}>{tab.label}</button>)}
    {apps.map(win => <span className="nx-panel-app-tab" key={win.id}><button type="button" role="tab" aria-selected={win.placement === "side" || win.placement === "full"} aria-controls={`nx-app-${win.id}`} onClick={() => { os.placeWindow(win.id, "side"); os.peekWindow(win.id, false); }}>{stageName(win.desc, suites)}</button>{win.placement === "side" ? null : <CloseButton label={`Close ${stageName(win.desc, suites)}`} onClick={() => os.closeWindow(win.id)} />}</span>)}
  </div>;
}

export function NxPanelViewPicker({ nativeTabs = [], selected, onTab }) {
  const windows = useOs(s => s.windows);
  const { suites } = useApps();
  return <select aria-label="View beside the chat" value={selected} onChange={event => {
    const win = windows.find(row => row.id === event.target.value);
    if (win) { os.placeWindow(win.id, "side"); os.peekWindow(win.id, false); }
    else showChatPanelTab(event.target.value, onTab)();
  }}>{nativeTabs.map(tab => <option key={tab.id} value={tab.id}>{tab.label}</option>)}{windows.filter(win => win.tabbed).map(win => <option key={win.id} value={win.id}>{stageName(win.desc, suites)}</option>)}</select>;
}

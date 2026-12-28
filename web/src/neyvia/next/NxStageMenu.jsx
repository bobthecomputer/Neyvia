import { Columns2, Maximize2, MessageCirclePlus, MessageSquare, MessageSquareText, Minimize2, PanelTop, PictureInPicture2 } from "lucide-react";

import { Menu } from "./NxPage.jsx";
import { startCommenting, useStageComments } from "./NxComments.jsx";
import { setCommentUi } from "./nxComments.js";
import { keys } from "./nxMachine.js";
import { windowKey } from "./nxPlacementModel.js";

// The one menu of an app's title bar: where the app sits, the chat beside it, and comments. Each line
// has its name and, at the right, the key that does the same from anywhere inside the app (NxPlacement placementKey).

const chatOpen = () => Boolean(new URLSearchParams(globalThis.location?.search || "").get("chat"));

/** The places an app can go from where it is. A phone has one: the whole screen. */
export function placeItems({ placement, onPlace, onRestore }) {
  const items = [
    placement === "full" ? { id: "restore", label: "Leave whole window", icon: Minimize2, note: "Esc", hint: "Or double-click the title bar", onSelect: onRestore }
      : { id: "full", label: "Whole window", icon: Maximize2, note: "Double-click title", hint: `Or ${keys("Alt Shift \u2191")}`, onSelect: () => onPlace("full") },
    { id: "main", label: "Main area", icon: PanelTop, note: keys("Alt Shift Home"), onSelect: () => onPlace("main") },
    { id: "side", label: chatOpen() ? "Beside the chat" : "At the side", icon: Columns2, note: keys("Alt Shift \u2192"), onSelect: () => onPlace("side") },
    { id: "bubble", label: "Float on top", icon: PictureInPicture2, note: keys("Alt Shift \u2193"), onSelect: () => onPlace("bubble") },
  ];
  return items.filter(item => item.id !== placement);
}

export function StageMenu({ stage, title, phone = false, placement = "", onPlace = null, onRestore = null, onShowChat = null, appItems = [] }) {
  const winId = windowKey(stage);
  const { ui, counts } = useStageComments(stage);
  // The app's own items first (what it does), then where its window goes and comments.
  const own = appItems.some(item => item && item !== "-");
  const items = [
    ...(own ? [...appItems, "-"] : []),
    ...(phone || !onPlace ? [] : placeItems({ placement, onPlace, onRestore })),
    onShowChat && chatOpen() ? { id: "chat", label: "Show the chat", icon: MessageSquare, onSelect: onShowChat } : null,
    "-",
    { id: "comment", tour: "comment", label: ui.mode ? "Finish commenting" : "Comment on this", icon: MessageCirclePlus, note: phone || stage.app === "mobile-studio" ? "" : "C", onSelect: () => startCommenting(winId, !ui.mode) },
    counts.total ? { id: "comments", label: ui.list ? "Hide the comments" : "Show the comments", icon: MessageSquareText, note: String(counts.total), onSelect: () => setCommentUi(winId, { list: !ui.list }) } : null,
  ];
  return <Menu items={items} label={`Menu for ${title}`} width={own ? 300 : 272} data-nx-tour="window-menu" />;
}

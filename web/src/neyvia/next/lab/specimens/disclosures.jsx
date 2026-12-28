import { DisclosureIcon, DisclosureSummary } from "../../NxDisclosure.jsx";
import { useRef, useState } from "react";
import { FolderOpen } from "lucide-react";
import { Button, IconButton, Popover } from "../../nxPrimitives.jsx";
import { OpenRow, SettingMore } from "../../NxSettingsKit.jsx";

import { ChatCard } from "../../NxChatCards.jsx";
import { Section } from "../../NxSidebarParts.jsx";
import { ReasoningGroup } from "../../NxThreadReasoning.jsx";
import "../../nxSettings.css";

export const title = "Expand and collapse";
export default function Disclosures() {
  const menuAnchor = useRef(null);
  const [menu, setMenu] = useState(false);
  const [folders, setFolders] = useState(false);
  const [card, setCard] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [settings, setSettings] = useState(false);
  return <div className="nx-lab-sheet">
    <p>Open a row to see more. Close it to return to the overview.</p>
    <ChatCard id="disclosure-proof" icon={FolderOpen} title="Project files" value="3 files" open={card} onToggle={() => setCard(!card)}><p>Your files stay here when this card is closed.</p></ChatCard>
    <ReasoningGroup items={[{ id: "note", data: { text: "I’ll check the saved changes before continuing." } }]} open={thinking} onToggle={() => setThinking(!thinking)} groupKey="proof" />
    <Section id="disclosure-proof" title="Pinned" count={2} defaultOpen={false}><p>Two saved chats.</p></Section>
    <OpenRow title="Claude Code" line="A row that opens, with a button of its own" button={<Button variant="outline">Connect</Button>} open={settings} onToggle={() => setSettings(!settings)}><p>What belongs to this row.</p></OpenRow>
    <div className="nx-lab-row">
      <button ref={menuAnchor} type="button" className="nx-chip" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(!menu)}>Choose a view<DisclosureIcon open={menu} direction="down" /></button>
      <Popover anchor={menuAnchor} open={menu} onClose={() => setMenu(false)} label="View choices" placement="bottom-start"><button type="button" onClick={() => setMenu(false)}>Use compact view</button></Popover>
      <IconButton label="Show folders" aria-expanded={folders} onClick={() => setFolders(!folders)}><DisclosureIcon open={folders} /></IconButton>
      {folders ? <span>Your folders are visible.</span> : null}
    </div>
    <details><DisclosureSummary>What changed</DisclosureSummary><p>Three files were updated.</p><details><DisclosureSummary>File details</DisclosureSummary><p>The original file remains available.</p></details></details>
    <details open><DisclosureSummary>Already open</DisclosureSummary><p>This row starts open.</p></details>
    <SettingMore title="A setting with more behind it" value="Two websites"><p>What opens under it.</p></SettingMore>
  </div>;
}

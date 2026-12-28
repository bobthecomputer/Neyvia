import { Archive, FileText, FolderOpen, Inbox, Pin, Plus, Search, Trash2 } from "lucide-react";
import { Button, Icon } from "../../nxPrimitives.jsx";
import { ProviderMark } from "../../ProviderMark.jsx";
import { Empty, Fold, Menu, Page, Row, Section } from "../../NxPage.jsx";

export const title = "Screen layout: page, section, row, menu, fold, empty";

const menu = <Menu size="sm" items={[{ id: "pin", label: "Pin", icon: Pin }, { id: "archive", label: "Archive", icon: Archive, note: "kept" }, "-", { id: "delete", label: "Delete", icon: Trash2, danger: true }]} />;

export default function PageKit() {
  return (
    <div style={{ display: "grid", gap: 24 }}>
      <Page tools={<><span data-grow><Button icon={Search}>Find</Button></span><span data-end><Button variant="primary" icon={Plus}>New note</Button></span></>}>
        <Section title="Needs you" count={1}>
          <Row tone="needs" mark={<ProviderMark id="codex" size={16} />} title="Redesign browser access" where="Neyvia" line="Asks whether the old profile may be removed" meta="Answer" onOpen={() => {}} actions={menu} />
        </Section>
        <Section title="Working" count={2} action={<Button size="sm">See all</Button>}>
          <Row tone="running" mark={<ProviderMark id="claude-code" size={16} />} title="Topology exam exercises with a long name that has to end somewhere before the time on the right" where="Scratch, 17 Dec" line="Writing exercise 4 of 9" meta="12m" onOpen={() => {}} actions={menu} />
          <Row mark={<Icon as={FileText} size={16} />} title="notes.md" where="Desktop" meta="2 KB" onOpen={() => {}} current />
          <Row mark={<Icon as={FolderOpen} size={16} />} title="No click on this one" line="It only informs" meta="3 files" />
        </Section>
        <Fold label="4 older questions"><Row title="An older one" meta="3d" onOpen={() => {}} /></Fold>
      </Page>
      <Page><Empty icon={Inbox} title="No files yet" line="What agents save for you shows up here." action={<Button icon={Plus}>Add a file</Button>} /></Page>
    </div>
  );
}

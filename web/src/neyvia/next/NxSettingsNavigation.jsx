import { useRef } from "react";

import { DisclosureIcon } from "./NxDisclosure.jsx";
import { Icon, useRovingKeys } from "./nxPrimitives.jsx";
import { PAGE_OF_GROUP, SETTINGS_PAGES } from "./nxSettingsIndex.js";
import { SETTING_ICONS } from "./NxSettingsFind.jsx";

/** The pages of Settings, each named for what is inside. Arrow keys move, Enter opens a page at its first part. */
export function SettingsNavigation({ group, onSelect }) {
  const list = useRef(null);
  const onKeyDown = useRovingKeys(list);
  return (
    <nav ref={list} className="nx-settings-pages" aria-label="Settings pages" onKeyDown={onKeyDown}>
      {SETTINGS_PAGES.map(entry => (
        <button key={entry.id} type="button" data-roving data-group-link={entry.groups[0]} className={entry.line ? "is-after-line" : undefined}
          aria-current={PAGE_OF_GROUP[group]?.id === entry.id ? "page" : undefined} onClick={() => onSelect(entry.groups[0])}>
          <Icon as={SETTING_ICONS[entry.icon]} size={16} /><span>{entry.label}</span><DisclosureIcon open={false} />
        </button>
      ))}
    </nav>
  );
}

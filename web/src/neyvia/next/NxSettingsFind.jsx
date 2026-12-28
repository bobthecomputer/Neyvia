import { useEffect, useId, useMemo, useRef, useState } from "react";
import { ArrowUpRight, Bell, Brain, ChartColumn, Compass, Download, Eye, Image, Keyboard, KeyRound, Leaf, Lightbulb, Mic, MonitorSmartphone, Moon, Palette, PanelsTopLeft, Plug, Power, RefreshCw, Repeat, ScrollText, Search, ShieldCheck, SlidersHorizontal, Sparkles, SunMoon, Type, ALargeSmall, CloudRain, UsersRound, Waves } from "lucide-react";

import { Find } from "./NxPage.jsx";
import { Icon } from "./nxPrimitives.jsx";
import { useOs } from "./nxOsStore.js";
import { searchSettings, settingAway } from "./nxSettingsIndex.js";

export { goToSetting, spotlight } from "./nxSettingsOpen.js";

// The one search field of Settings: type what you want to change, press Enter, land on the control.

export const SETTING_ICONS = {
  sliders: SlidersHorizontal, palette: Palette, panels: PanelsTopLeft, type: Type, "text-size": ALargeSmall, image: Image, "sun-moon": SunMoon, rain: CloudRain,
  light: Lightbulb, motion: Waves, keyboard: Keyboard, mic: Mic, users: UsersRound, devices: MonitorSmartphone, plug: Plug, key: KeyRound, bell: Bell,
  shield: ShieldCheck, download: Download, refresh: RefreshCw, sparkles: Sparkles, eye: Eye, scroll: ScrollText, leaf: Leaf,
  compass: Compass, moon: Moon, chart: ChartColumn, power: Power, repeat: Repeat, brain: Brain,
};

/** Arrow keys move through results, Enter goes to the setting, Esc clears. */
export function SettingsSearch({ inputRef, onPick }) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const listId = useId();
  const box = useRef(null);
  const theme = useOs(state => state.theme);
  const background = useOs(state => state.look.background.kind);
  const hits = useMemo(() => searchSettings(query).map(entry => ({ entry, away: settingAway(entry, { theme, background }) }))
    .filter(hit => !hit.away?.hidden).slice(0, 8), [query, theme, background]);
  useEffect(() => setActive(0), [query]);
  useEffect(() => {
    if (!query) return undefined;
    const away = event => { if (!box.current?.contains(event.target)) setQuery(""); };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [query]);
  const pick = entry => { setQuery(""); onPick(entry); };
  const onKeyDown = event => {
    if (event.key === "Escape" && query) { event.preventDefault(); event.stopPropagation(); setQuery(""); return; }
    if (!hits.length) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setActive(index => (index + (event.key === "ArrowDown" ? 1 : -1) + hits.length) % hits.length);
    } else if (event.key === "Enter") { event.preventDefault(); pick((hits[active] || hits[0]).entry); }
  };
  return (
    <div ref={box} className="nx-set-find">
      <Find inputRef={inputRef} value={query} onChange={setQuery} label="Search settings" onKeyDown={onKeyDown}
        role="combobox" aria-expanded={Boolean(query && hits.length)} aria-controls={query && hits.length ? listId : undefined} aria-autocomplete="list"
        aria-activedescendant={hits.length ? `${listId}-${active}` : undefined} />
      {query ? (
        <div className="nx-set-hits" role="presentation">
          {hits.length ? (
            <ul id={listId} role="listbox" aria-label="Matching settings">
              {hits.map(({ entry, away }, index) => (
                <li key={entry.id} id={`${listId}-${index}`} role="option" aria-selected={index === active} className="nx-set-hit" data-away={away ? "" : undefined}
                  onMouseMove={() => setActive(index)} onMouseDown={event => event.preventDefault()} onClick={() => pick(entry)}>
                  <Icon as={SETTING_ICONS[entry.icon] || Search} size={16} />
                  <strong>{entry.label}</strong>
                  <small>{away?.where || entry.where}{entry.open ? <Icon as={ArrowUpRight} size={12} /> : null}</small>
                </li>
              ))}
            </ul>
          ) : <p className="nx-set-nohit" role="status">Nothing called “{query}”. Try another word for it.</p>}
        </div>
      ) : null}
    </div>
  );
}

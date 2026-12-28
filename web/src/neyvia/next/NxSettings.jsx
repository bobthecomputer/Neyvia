import { Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { lazyScreen as group, SurfaceBoundary } from "./nxLazyScreen.jsx";
import { ChevronLeft } from "lucide-react";

import { Page } from "./NxPage.jsx";
import { Button, Segmented, useMedia } from "./nxPrimitives.jsx";
import { innerOf, useInnerStep } from "./nxTrail.js";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { SettingError } from "./NxSettingsKit.jsx";
import { OwnerOnly, useGuest } from "./NxOwnerOnly.jsx";
import { SettingsNavigation } from "./NxSettingsNavigation.jsx";
import { SettingsSearch } from "./NxSettingsFind.jsx";
import { BasicsGroup } from "./NxSettingsBasics.jsx";
import { GROUP_BY_ID, PAGE_OF_GROUP, readTarget } from "./nxSettingsIndex.js";
import { goToSetting } from "./nxSettingsOpen.js";
import { useSettingsPoll } from "./nxSettingsApi.js";
import { useOs } from "./nxOsStore.js";

// Settings: everything a person sets up once. Search and five pages on the left, the page's settings on the right (a page
// with several parts switches between them at its top); on a phone the basics come first with the pages under them,
// and a page opens over that with a way back.
// What is in which group, and the words that find it, live in nxSettingsIndex.js. The stage's accounts, runtime and usage
// panes are this same screen at their own group.

const GROUPS = {
  basics: BasicsGroup,
  fonts: group(() => import("./NxSettingsBasics.jsx"), "FontsGroup"),
  speech: group(() => import("./NxSettingsBasics.jsx"), "SpeechGroup"),
  agents: group(() => import("./NxSettingsAgents.jsx"), "AgentsGroup"),
  privacy: group(() => import("./NxSettingsPrivacy.jsx"), "PrivacyGroup"),
  notify: group(() => import("./NxNotificationSettings.jsx"), "NotificationSettings"),
  tidying: group(() => import("./NxSettingsTidying.jsx"), "TidyingGroup"),
  help: group(() => import("./NxSettingsHelp.jsx"), "HelpGroup"),
  account: group(() => import("./NxAccounts.jsx"), "AccountGroup"),
  connections: group(() => import("./NxRuntime.jsx"), "ConnectionsGroup"),
  usage: group(() => import("./NxUsage.jsx"), "NxUsage"),
  pcs: group(() => import("./NxOtherPcs.jsx"), "OtherPcsGroup"),
};

// What another person's account can still use: how this screen looks, their own account, and the help.
const ON_SCREEN = new Set(["basics", "fonts"]);

/** `home` is the group this screen opens at when nothing more exact was asked for. */
export function NxSettings({ target = "", home = "basics", rows = [] }) {
  const pollError = useSettingsPoll(true);
  const guest = useGuest();
  const prefs = useOs(state => state.prefs);
  const root = useRef(null);
  const body = useRef(null);
  const search = useRef(null);
  const [open, setOpen] = useState(() => innerOf("settings") || (target ? readTarget(target).group : home));
  const moved = useRef(false);

  const show = useCallback(id => { moved.current = true; setOpen(id); }, []);
  // On a phone a group is one step inside Settings: Back, and the arrow in the title bar, lead to the list first.
  useInnerStep("settings", open === "basics" ? "" : open, at => show(at || "basics"), useMedia("(max-width: 760px)"));
  // A new group starts at its top, and in a narrow window (where the list just went away) at its own back button, or its name.
  useLayoutEffect(() => {
    if (!moved.current) return;
    root.current?.closest(".nx-stage-body")?.scrollTo?.({ top: 0 });
    const start = [...body.current?.querySelectorAll(".nx-settings-back, .nx-settings-head h2") || []].find(element => element.offsetParent);
    start?.focus({ preventScroll: true });
  }, [open]);

  const goTo = useCallback(entry => void goToSetting(entry, { reveal: show, root }), [show]);
  const ask = useCallback(id => {
    const { group: next, entry } = readTarget(id);
    if (entry) goTo(entry); else show(next);
  }, [goTo, show]);
  // Someone asked for a particular setting: a link, a menu, a badge, Ctrl+K or an agent.
  useEffect(() => { if (target && !innerOf("settings") && readTarget(target).entry) ask(target); }, [target, ask]);
  useEffect(() => {
    const onGo = event => ask(event.detail);
    window.addEventListener("nx:go-setting", onGo);
    return () => window.removeEventListener("nx:go-setting", onGo);
  }, [ask]);

  // "/" searches settings while this screen has the focus, or had the last click.
  useEffect(() => {
    let pointed = false;
    const onPointer = event => { pointed = Boolean(root.current?.contains(event.target)); };
    const onKey = event => {
      if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey || event.target?.closest?.("input, textarea, select, [contenteditable=true]")) return;
      if (!root.current?.contains(document.activeElement) && !(pointed && document.activeElement === document.body)) return;
      event.preventDefault(); event.stopPropagation();
      if (!search.current?.offsetParent) show("basics");
      requestAnimationFrame(() => { search.current?.focus(); search.current?.select(); });
    };
    window.addEventListener("pointerdown", onPointer, true);
    window.addEventListener("keydown", onKey, true);
    return () => { window.removeEventListener("pointerdown", onPointer, true); window.removeEventListener("keydown", onKey, true); };
  }, [show]);

  const Group = GROUPS[open];
  const page = PAGE_OF_GROUP[open];
  const parts = page && page.parts !== false && page.groups.length > 1;
  return (
    <div ref={root} className="nx-set" data-group={open}>
      <Page width="work" label="Settings">
        <div className="nx-settings-layout">
          <div className="nx-settings-side">
            <SettingsSearch inputRef={search} onPick={goTo} />
            <SettingsNavigation group={open} onSelect={show} />
          </div>
          <div ref={body} className="nx-settings-body" role="region" aria-label={GROUP_BY_ID[open].label}>
            <div className="nx-settings-head"><Button className="nx-settings-back" icon={ChevronLeft} aria-label="All settings" onClick={() => show("basics")}>Settings</Button><h2 tabIndex={-1}>{parts ? page.label : GROUP_BY_ID[open].label}</h2></div>
            {parts ? <div className="nx-settings-parts"><Segmented label={`${page.label}: which part`} value={open} onChange={show} options={page.groups.map(id => ({ value: id, label: GROUP_BY_ID[id].label }))} /></div> : null}
            {guest && open !== "account" ? <OwnerOnly>{ON_SCREEN.has(open) ? "This changes how Neyvia looks on this screen only. " : ""}Only the owner of this PC can change its settings.</OwnerOnly> : null}
            {pollError && !prefs ? <SettingError error={pollError.message} /> : null}
            {guest && !ON_SCREEN.has(open) && !["account", "help"].includes(open) ? null : <SurfaceBoundary key={open} name={GROUP_BY_ID[open].label}>
              <Suspense fallback={<PaneLoading what={GROUP_BY_ID[open].label} shape="rows" compact />}>
                <Group rows={rows} tidyFirst={target === "tidy"} onShow={show} />
              </Suspense>
            </SurfaceBoundary>}
          </div>
        </div>
      </Page>
    </div>
  );
}

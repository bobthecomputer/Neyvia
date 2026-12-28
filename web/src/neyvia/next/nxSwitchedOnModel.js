// What's running › Switched on (plan 37): everything Neyvia keeps on for the person, grouped, in plain words, each
// with the one control that turns it off. Pure: the pane and the contract (manage.switched-on.model) use the same code.

export const GROUP_ORDER = ["services", "jobs", "scheduled", "sharing", "switches"];
export const GROUP_NAMES = {
  services: "Running in the background",
  jobs: "Jobs in progress",
  scheduled: "Scheduled for later",
  sharing: "Shared with other PCs",
  switches: "Switched on in Settings",
};

/** How a control is carried out: "service" asks the owner (neyvia.agents.switch), "settings" saves the person's own
 * setting through Settings, "pane" opens the Settings card. Anything else is not a control. */
export function controlKind(item) {
  const by = item?.control?.by;
  return by === "service" || by === "settings" || by === "pane" ? by : null;
}

/**
 * Items that are on, grouped in a fixed order, plus what is off (folded under them). Every on item keeps a control,
 * or says why it has none; an item never appears twice. `removed` is What's running's Removed list (restorable).
 */
export function switchedOnView(data) {
  const items = Array.isArray(data?.items) ? data.items.filter(item => item && typeof item.id === "string") : [];
  const seen = new Set();
  const unique = items.filter(item => (seen.has(item.id) ? false : seen.add(item.id)));
  const groups = GROUP_ORDER.map(key => ({
    key, name: GROUP_NAMES[key],
    items: unique.filter(item => item.on && (GROUP_ORDER.includes(item.group) ? item.group : "switches") === key),
  })).filter(group => group.items.length);
  const off = unique.filter(item => !item.on);
  const on = unique.length - off.length;
  const summary = !data ? "Reading what is switched on…"
    : on ? `${on} thing${on === 1 ? " is" : "s are"} on.`
      : "Nothing extra is switched on.";
  return { groups, off, on, summary, errors: Array.isArray(data?.errors) ? data.errors : [] };
}

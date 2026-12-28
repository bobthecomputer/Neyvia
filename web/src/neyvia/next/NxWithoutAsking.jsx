import { useCallback, useEffect, useState } from "react";
import { X } from "lucide-react";

import { IconButton } from "./nxPrimitives.jsx";
import { SettingError, SettingMore } from "./NxSettingsKit.jsx";
import { callNx } from "./nxApi.js";
import { browserCall } from "./nxBrowserApi.js";

// Settings > Privacy (wave 42, lead's ask): what Neyvia now does without asking, learned from the person's own answers.
// Standing permissions come from owner_trust (two approvals of the same kind in one project); learned sites from
// browser_site_policy (two "Allow for this chat" answers for one site). Each row says where it came from and has Remove.

const day = value => {
  const time = typeof value === "number" ? value * (value < 1e12 ? 1000 : 1) : Date.parse(value || "");
  // "2 nov." in French: the trailing dot is dropped so a sentence never ends in "nov..".
  return Number.isFinite(time) ? new Date(time).toLocaleDateString("en-GB", { day: "numeric", month: "short" }).replace(/\.$/, "") : "";
};
const folderName = path => String(path || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || String(path || "");

function sourceLine(rule) {
  const from = (rule.from || []).filter(Boolean);
  if (!from.length) return "";
  const dates = [...new Set(from.map(row => day(row.at)).filter(Boolean))];
  const what = from.map(row => row.what).find(Boolean);
  return `You approved this ${from.length === 1 ? "once" : `${from.length} times`}${dates.length ? ` (${dates.join(" and ")})` : ""}${what ? `, last for: ${what}` : ""}.`;
}

export function WithoutAskingSetting() {
  const [trust, setTrust] = useState(null);
  const [sites, setSites] = useState([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const read = useCallback(async () => {
    const [rules, policy] = await Promise.allSettled([callNx("standing_permissions_command", { action: "list" }), browserCall("site.policy")]);
    if (rules.status === "fulfilled") setTrust(rules.value); else setError(rules.reason?.message || "This list isn't available right now.");
    if (policy.status === "fulfilled") setSites((policy.value?.always || []).filter(row => row?.via === "learned"));
  }, []);
  useEffect(() => { void read(); }, [read]);
  const removeRule = async rule => {
    setBusy(rule.id); setError("");
    try { setTrust(await callNx("standing_permissions_command", { action: "remove", id: rule.id })); }
    catch (failure) { setError(failure.message || "That didn't save. Try again."); }
    finally { setBusy(""); }
  };
  const forgetSite = async host => {
    setBusy(host); setError("");
    try { const policy = await browserCall("site.policy", { forget: host }); setSites((policy?.always || []).filter(row => row?.via === "learned")); }
    catch (failure) { setError(failure.message || "That didn't save. Try again."); }
    finally { setBusy(""); }
  };
  const rules = trust?.rules || [];
  const still = Object.values(trust?.stillAsks || {});
  const count = rules.length + sites.length;
  return (
    <SettingMore id="nx-set-sec-without-asking" title="Things they may do without asking" line="Approve exactly the same thing twice in a project and it stops asking there." value={trust ? (count ? String(count) : "None") : ""} eager aria-busy={Boolean(busy)}>
      <div id="nx-set-without-asking">
        {count ? <ul className="nx-set-lines">
          {rules.map(rule => (
            <li key={rule.id} data-standing-permission="">
              <span title={rule.project}>{rule.label} in {folderName(rule.project)}<small>{sourceLine(rule)}</small></span>
              <IconButton icon={X} label={`Ask again before: ${rule.label} in ${folderName(rule.project)}`} disabled={Boolean(busy)} onClick={() => void removeRule(rule)} />
            </li>
          ))}
          {sites.map(row => (
            <li key={row.host} data-learned-site="">
              <span title={row.host}>{row.host}<small>{row.detail || "You allowed it for a chat twice, so it is always allowed now."}{row.at ? ` Since ${day(row.at)}.` : ""}</small></span>
              <IconButton icon={X} label={`Ask again before opening ${row.host}`} disabled={Boolean(busy)} onClick={() => void forgetSite(row.host)} />
            </li>
          ))}
        </ul> : <p>{trust ? "Nothing yet." : "Reading…"}</p>}
        {still.length ? <p>These always ask: {still.join("; ")}.</p> : null}
        <SettingError error={error} />
      </div>
    </SettingMore>
  );
}

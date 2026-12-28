import { useState } from "react";

import { Pick, Setting } from "./NxSettingsKit.jsx";
import { prettyModel } from "./nxModelLabel.js";
import { ageText, fmtUsd, resetWords } from "./nxUsageModel.js";

// OpenCode Go has no "how full" answer of its own: what is spent is added up from OpenCode's records on this PC, and the
// limits are the ones its site documents for the plan the person says they have.

const KEY = "neyvia.usage.opencodeGoTier";
const WINDOWS = { "5h": "5 hours", "7d": "7 days", "30d": "30 days" };
const month = row => row.windows.find(window => window.window === "30d") || row.windows.at(-1);

/** The one fact for the closed row. */
export function goSummary(data) {
  if (data.models.some(row => row.windows.some(window => window.source === "provider"))) return "Limit reached";
  return `${fmtUsd(data.models.reduce((sum, row) => sum + (month(row)?.usedUsd || 0), 0))} in 30 days`;
}

export function GoCard({ data }) {
  const [tier, setTier] = useState(() => {
    try { return localStorage.getItem(KEY) || ""; } catch { return ""; }
  });
  const selected = data?.tiers?.[tier];
  const pickTier = value => {
    setTier(value);
    try { localStorage.setItem(KEY, value); } catch { /* it still holds until this closes */ }
  };
  return (
    <>
      <Setting title="Your OpenCode Go plan" line="Sets the limits below.">
        <Pick label="Your OpenCode Go plan" value={selected ? tier : ""} onChange={pickTier} options={[{ value: "", label: "Not set" }, ...Object.entries(data?.tiers || {}).map(([key, value]) => ({ value: key, label: `${value.label}, ${fmtUsd(value.monthlyPriceUsd)} a month` }))]} />
      </Setting>
      <ul className="nx-us-go">{(data?.models || []).map(row => {
        const monthly = selected?.monthlyLimits?.[row.model];
        const refused = row.providerLimit && !row.windows.some(window => window.source === "provider") ? row.providerLimit : null;
        return (
          <li key={row.model}>
            <strong>{prettyModel(row.model)}</strong>
            {row.windows.map(window => {
              const limit = typeof monthly === "number" ? monthly * window.fraction : null;
              const said = window.source === "provider" ? window.provider : null;
              return (
                <span key={window.window} data-source={window.source || "local"}>
                  <small>Last {WINDOWS[window.window] || window.window}</small>
                  {said ? "Limit reached" : `${fmtUsd(window.usedUsd)}${limit != null ? ` of ${fmtUsd(limit)}` : ""}`}
                  {said ? <small>OpenCode Go said so {ageText(said.at)}{said.resetsAt ? `, ${resetWords(said.resetsAt)}` : ", with no reset time"}. {fmtUsd(window.usedUsd)} recorded here.</small> : null}
                  {window.missingCosts ? <small>{window.missingCosts} costs missing</small> : null}
                </span>
              );
            })}
            {refused ? <small title={refused.message}>{refused.active ? "OpenCode Go refused a request for a limit" : "It last refused a request for a limit"} {ageText(refused.at)}{refused.resetsAt ? `, ${resetWords(refused.resetsAt)}` : ""}: {refused.message}</small> : null}
            {selected && monthly == null ? <small>{Object.hasOwn(selected.monthlyLimits, row.model) ? "No limit while its promotion lasts" : "Its limit is not documented"}</small> : null}
          </li>
        );
      })}</ul>
      <p data-source={data?.source?.kind || "local"}>{data?.source?.label || "Computed on this PC from the cost OpenCode recorded"}, read {ageText(data?.source?.readAt) || "at an unknown time"}. {data?.source?.providerCheck} Other devices are not counted, and OpenCode Go only names a limit when it refuses a request.</p>
      {data?.balance ? <p>{data.balance}</p> : null}
      <p><a href={data?.sourceUrl || "https://opencode.ai/docs/go/"} target="_blank" rel="noreferrer">The limits of every model</a>{data?.checked ? `, checked ${data.checked}` : ""}</p>
    </>
  );
}

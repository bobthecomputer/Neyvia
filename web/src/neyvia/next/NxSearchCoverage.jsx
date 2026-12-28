import { DisclosureSummary } from "./NxDisclosure.jsx";
import { searchCoverageView } from "./nxSearchCoverageModel.js";

/** The line above the results: whether every message was searched, and inside it the two ways to search more exactly. */
export function NxSearchCoverage({ coverage, sources, query, onQuery }) {
  const view = searchCoverageView(coverage, sources);
  if (!coverage) return <p className="nx-search-coverage">{view.head}</p>;
  const toggle = prefix => onQuery(new RegExp(`^${prefix}:\\s*`, "i").test(query) ? query.replace(new RegExp(`^${prefix}:\\s*`, "i"), "") : `${prefix}: ${query.replace(/^(decisions|tool):\s*/i, "")}`);
  return <details className="nx-search-coverage">
    <DisclosureSummary>{view.head}</DisclosureSummary>
    {coverage.queryValid === false ? <p role="status">These words could not be searched in messages. Check the quotes. Chat names were still searched.</p> : null}
    {view.state === "titles" ? <p>To search messages, use up to 16 words of letters or numbers.</p> : null}
    {view.rows.length ? <dl>{view.rows.map(row => <div key={row.app}><dt>{row.name}</dt><dd>{row.text}</dd></div>)}</dl> : null}
    {coverage.providers ? <>
      <p>Put quotes around words to find that exact phrase, or backticks around code and file paths.</p>
      <div className="nx-search-filters" role="group" aria-label="Search only in">
        <button type="button" aria-pressed={/^decisions:/i.test(query)} onClick={() => toggle("decisions")}>Decisions</button>
        <button type="button" aria-pressed={/^tool:/i.test(query)} onClick={() => toggle("tool")}>Tool results</button>
      </div>
    </> : null}
  </details>;
}

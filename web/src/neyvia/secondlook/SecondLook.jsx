import { DisclosureSummary } from "../next/NxDisclosure.jsx";
import "./secondLook.css";

export function SecondLookNote({ receipt }) {
  if (!receipt?.draft || !receipt?.final) return null;
  return <details className="nx-second-look" data-second-look="revised">
    <DisclosureSummary>{receipt.explanation || "Checked before you saw it: it took another look at your request."}</DisclosureSummary>
    <div className="nx-second-look-detail">
      {receipt.unresolvedClaims?.length ? <p><strong>Still unverified</strong><br />{receipt.unresolvedClaims.join(" ")}</p> : null}
      <p><strong>What changed</strong><br />{receipt.changes || "It revised the reply."}</p>
      <strong>First draft</strong>
      <pre>{receipt.draft}</pre>
      <strong>Reply after the check</strong>
      <pre>{receipt.final}</pre>
    </div>
  </details>;
}

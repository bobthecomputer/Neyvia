import { useEffect, useState } from "react";

import { callNx } from "./nxApi.js";
import { Row, Section } from "./NxPage.jsx";
import { Button, compactTokens } from "./nxPrimitives.jsx";
import { PlanText, usePlans } from "./NxPlanLines.jsx";
import "./nxPacks.css";

// The overseer's view (overseer.py): each pack of sessions one chat started, the single thing that waits on the person,
// what every session used, the plans in used and left, and at the end one recap with before and after pictures.

const WORDS = {
  starting: "Starting", running: "Working", queued: "Queued", held: "Waiting to start", waiting_approval: "Needs your yes",
  waiting_input: "Needs your answer", completed: "Finished", failed: "Failed", stopped: "Stopped",
};
const tone = status => status === "failed" ? "error" : status?.startsWith("waiting") ? "needs" : "";

function Pictures({ pictures }) {
  const sides = [["before", "Before"], ["after", "After"]].filter(([side]) => pictures?.[side]?.length);
  if (!sides.length) return null;
  return (
    <div className="nx-packs-pictures">
      {sides.map(([side, label]) => (
        <figure key={side}>
          <figcaption>{label}</figcaption>
          {pictures[side].map(picture => <img key={picture.title} src={picture.src} alt={picture.title} />)}
        </figure>
      ))}
    </div>
  );
}

function Pack({ pack, onOpenChat }) {
  const plans = usePlans();
  const done = pack.state === "done";
  const finished = pack.sessions.filter(row => row.status === "completed").length;
  return (
    <Section title={done ? "Pack finished" : "Pack"} count={pack.sessions.length} data-pack={pack.id}
      hint={done ? pack.recap : `${finished} of ${pack.sessions.length} finished.`}>
      {pack.waiting ? (
        <Row className="nx-packs-waiting" tone="needs" title={`Waiting on you: ${pack.waiting.title}`}
          line={`${pack.waiting.words}${pack.waiting.more ? ` (${pack.waiting.more} more wait behind it)` : ""}`}
          actions={<Button size="sm" onClick={() => onOpenChat?.(pack.waiting.sessionId || pack.mainChatId)}>Open</Button>} />
      ) : null}
      {pack.sessions.map(row => (
        <Row key={row.id} title={row.title} where={row.app} line={row.why || ""} tone={tone(row.status)}
          meta={<span>{WORDS[row.status] || row.status}{row.tokens ? ` · ${compactTokens(row.tokens)} tokens` : ""}</span>}
          onOpen={row.sessionId && !row.sessionId.includes("pending") ? () => onOpenChat?.(row.sessionId) : undefined} />
      ))}
      <div className="nx-launch-plans">
        {Object.values(plans?.apps || {}).filter(plan => pack.sessions.some(row => row.app === plan.name)).map(plan => <PlanText key={plan.name} plan={plan} />)}
      </div>
      <Pictures pictures={pack.pictures} />
    </Section>
  );
}

/** Reads the packs while the screen is open. Nothing is drawn while there is no pack. */
export function NxPacks({ onOpenChat, every = 15000 }) {
  const [packs, setPacks] = useState([]);
  useEffect(() => {
    let live = true;
    const read = () => { if (!document.hidden) callNx("neyvia_packs_command", {}).then(result => { if (live) setPacks(result.packs || []); }, () => { /* the list below still shows the chats */ }); };
    read();
    const timer = setInterval(read, every);
    document.addEventListener("visibilitychange", read);
    return () => { live = false; clearInterval(timer); document.removeEventListener("visibilitychange", read); };
  }, [every]);
  // Open packs, and the newest finished one for its recap.
  const shown = packs.filter(pack => pack.state === "open" || pack === packs.find(other => other.state === "done"));
  return shown.map(pack => <Pack key={pack.id} pack={pack} onOpenChat={onOpenChat} />);
}

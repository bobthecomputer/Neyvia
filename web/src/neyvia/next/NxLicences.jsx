import { useEffect, useState } from "react";

import { Button } from "./nxPrimitives.jsx";

// The licences of everything Neyvia includes, as one text the build writes beside the page (vite.config.mjs, licences).
// It is read when the row is opened, and shown here because a link to a file does not open in the desktop window.
const parts = text => {
  const [, ...rest] = text.split(/^={72}\n(.+)\n={72}\n+/m);
  return rest.flatMap((value, index) => (index % 2 ? [] : [{ name: value, text: rest[index + 1]?.trim() || "" }]));
};

export function NxLicences() {
  const [licences, setLicences] = useState(null);
  const [failed, setFailed] = useState(0); // how many tries did not work
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    fetch("./licences.txt", { cache: "no-cache" })
      .then(async response => {
        const read = response.ok ? parts(await response.text()) : [];
        if (!read.length) throw new Error("no licences"); // the service answers an unknown file with the page itself
        if (live) { setLicences(read); setFailed(0); }
      })
      .catch(() => { if (live) setFailed(attempt + 1); });
    return () => { live = false; };
  }, [attempt]);
  if (licences) return (
    <div className="nx-set-licences nx-scroll" tabIndex={0} role="region" aria-label="Licences">
      {licences.map(item => <section key={item.name}><h4>{item.name}</h4><pre>{item.text}</pre></section>)}
    </div>
  );
  if (failed > attempt) return <p className="nx-set-about" role="status">The licences did not load. <Button onClick={() => setAttempt(tries => tries + 1)}>Try again</Button></p>;
  return <p className="nx-set-about" role="status">Reading the licences…</p>;
}

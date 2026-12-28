import { useEffect, useState } from "react";
import "./nxLaunch.css";
import { callNx } from "./nxApi.js";

/** What is left of each plan and what a choice costs, from one source, so every screen says it the same way. */
export function usePlans(app = "", model = "") {
  const [data, setData] = useState(null);
  useEffect(() => {
    let live = true;
    const read = () => callNx("neyvia_plans_command", app ? { app, model: model || "" } : {})
      .then(value => { if (live) setData(value); })
      .catch(() => { if (live) setData(current => current || { failed: true }); });
    read();
    const timer = setInterval(read, 60000);
    return () => { live = false; clearInterval(timer); };
  }, [app, model]);
  return data;
}

export function PlanText({ plan, named = true }) {
  return (
    <span className="nx-plan-line">
      {named ? <strong>{plan.name}</strong> : null}
      {plan.lines.map(line => <span key={line.text} className={`is-${line.tone}`}>{line.text}</span>)}
    </span>
  );
}

/** One app's plan and the price of the chosen model. It always says something, also when nothing has been read. */
// `noted`: the screen says elsewhere how the chat is billed, so a price inside the plan drops its own aside about that.
export function PlanLines({ app, model = "", named = false, noted = false }) {
  const data = usePlans(app, model);
  if (!data) return <span className="nx-plan-line"><span className="is-old">Reading the plan…</span></span>;
  if (data.failed) return <span className="nx-plan-line"><span className="is-old">The plan could not be read just now.</span></span>;
  const plan = data.apps?.[app];
  const price = model && data.price ? { ...data.price, text: noted && !data.price.paid ? data.price.text.replace(/ \(.*\)$/, "") : data.price.text } : null;
  return (
    <>
      {plan ? <PlanText plan={plan} named={named} /> : null}
      {price ? <span className="nx-plan-line"><span className={price.paid ? "is-low" : "is-ok"}>{price.text}</span></span> : null}
    </>
  );
}

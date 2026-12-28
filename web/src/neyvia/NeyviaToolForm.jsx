// What a tool asks for, as plain fields (shared by Tools agents made and Tool servers), and what it answered.
import { Facts } from "./next/NxDesk.jsx";
import { Fold, Section } from "./next/NxPage.jsx";

const LISTS = ["object", "array"];

/** One field per thing the tool takes; anything else it accepts goes in a folded box. */
export function ToolFields({ properties, required, values, onChange, extra, onExtra }) {
  const set = (name, value) => onChange(current => ({ ...current, [name]: value }));
  return (
    <>
      {properties.map(([name, schema]) => {
        const type = String(schema?.type || "string");
        const label = `${schema?.title || name}${required.has(name) ? "" : " (optional)"}`;
        if (type === "boolean") {
          return <label className="nx-desk-check" key={name}><input type="checkbox" checked={Boolean(values[name])} onChange={event => set(name, event.target.checked)} /><span>{label}</span></label>;
        }
        return (
          <label className="nx-desk-field" key={name}>
            <span>{label}</span>
            {LISTS.includes(type)
              ? <textarea className="nx-input" onChange={event => set(name, event.target.value)} placeholder={type === "array" ? "[]" : "{}"} required={required.has(name)} rows={3} value={values[name] || ""} />
              : <input className="nx-input" onChange={event => set(name, event.target.value)} required={required.has(name)} type={type === "number" || type === "integer" ? "number" : "text"} value={values[name] || ""} />}
            {schema?.description ? <small>{schema.description}</small> : null}
          </label>
        );
      })}
      <Fold label="Send something else as well">
        <label className="nx-desk-field"><span>Extra values, as JSON</span>
          <textarea className="nx-input" onChange={event => onExtra(event.target.value)} placeholder="{}" rows={3} value={extra} /></label>
      </Fold>
    </>
  );
}

/** What came back: one sentence, then everything the tool said. */
export function ToolAnswer({ answer, line }) {
  if (!answer) return null;
  return (
    <Section title={answer.ok ? "It worked" : "It did not work"} data-status={answer.ok ? "success" : "failed"}>
      <Facts rows={[["What happened", line]]} />
      <Fold label="Everything it answered"><pre className="nx-desk-pre">{JSON.stringify(answer, null, 2)}</pre></Fold>
    </Section>
  );
}

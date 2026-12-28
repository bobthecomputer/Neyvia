import { callNx } from "./next/nxApi.js";
import { useState } from "react";
import { MessageSquarePlus } from "lucide-react";
import { Facts, Problem } from "./next/NxDesk.jsx";
import { Button } from "./next/nxPrimitives.jsx";

import {
  domainExperienceById,
  domainStarterPrompt,
} from "./neyviaDomainExperiences.js";

/** One kind of work from the Library: what it uses and makes, and a chat that starts with your own words. */
export function NeyviaDomainExperiencePanel({
  experienceId = "student",
  onApplyExperience,
  onRequestAction,
  onSelectPrompt,
  onSetSurface,
}) {
  const [specificIntent, setSpecificIntent] = useState("");
  const [state, setState] = useState("idle");
  const [error, setError] = useState("");
  const selected = domainExperienceById(experienceId);

  const prepareInChat = async () => {
    setState("loading");
    setError("");
    try {
      const prompt = domainStarterPrompt(selected, specificIntent);
      const contract = await callNx("build_neyvia_ecosystem_context_pack_command", {
        prompt,
        taskProfile: selected.profile,
        silentRewrite: true,
        taskContext: {
          scope: selected.intent,
          constraints: selected.approvals,
          success: `Return one or more of: ${selected.artifacts.join(", ")}`,
          currentState: selected.reality,
        },
      });
      const prepared = String(contract?.rewrite?.prompt || prompt);
      if (typeof onSelectPrompt !== "function") {
        throw new Error("No chat could be opened to write in.");
      }
      await onApplyExperience?.({
        domainId: selected.id,
        label: selected.label,
        profile: selected.profile,
        ...selected.adaptive,
        source: "explicit-domain-launch",
      });
      onSetSurface?.("agent");
      onSelectPrompt(prepared);
      onRequestAction?.("neyvia:domain:start", {
        domainId: selected.id,
        profile: selected.profile,
        adaptive: selected.adaptive,
      });
      setState("ready");
    } catch (nextError) {
      setState("error");
      setError(nextError instanceof Error ? nextError.message : "The chat could not be prepared.");
    }
  };

  return (
    <section className="nx-desk-group neyvia-domain-detail" data-neyvia-domain-experiences="true">
      <p className="nx-desk-copy">{selected.intent}</p>
      <form className="nx-desk-form" onSubmit={event => { event.preventDefault(); void prepareInChat(); }}>
        <label className="nx-desk-field">
          <span>What do you want to do?<small> optional, your words are kept</small></span>
          <textarea className="nx-input" onChange={event => setSpecificIntent(event.target.value)} rows={3} value={specificIntent} />
        </label>
        <div><Button type="submit" variant="primary" icon={MessageSquarePlus} busy={state === "loading"}>Start a chat for this</Button></div>
      </form>
      <Problem text={error} />
      <Facts rows={[["Uses", selected.composed.join(", ")], ["Can make", selected.artifacts.join(", ")], ["Asks you first", selected.approvals], ["Works today", selected.reality]]} />
    </section>
  );
}

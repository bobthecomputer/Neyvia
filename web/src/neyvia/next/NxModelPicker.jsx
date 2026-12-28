import { DisclosureIcon } from "./NxDisclosure.jsx";
import { PlanLines } from "./NxPlanLines.jsx";
import { useMemo, useRef, useState } from "react";
import { Check, Clock, RotateCcw, Search } from "lucide-react";

import { ProviderMark, resolveProviderMarkId } from "./ProviderMark.jsx";
import { Button, Icon, Popover, Segmented, Spinner, local, useRovingKeys } from "./nxPrimitives.jsx";

const EFFORT_LABELS = { minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max", persistent: "Persistent" };
export const effortLabel = value => EFFORT_LABELS[value] || value;

const PROVIDERS = {
  "openai-codex": { label: "OpenAI", mark: "codex" },
  openai: { label: "OpenAI", mark: "codex" },
  "opencode-go": { label: "OpenCode Go", mark: "opencode" },
  anthropic: { label: "Anthropic", mark: "claude" },
  openrouter: { label: "OpenRouter", mark: "openrouter" },
  minimax: { label: "MiniMax", mark: "minimax" },
  "kimi-code": { label: "Kimi", mark: "kimi" },
  zai: { label: "Z.ai (GLM)", mark: "glm" },
  "z-ai": { label: "Z.ai (GLM)", mark: "glm" },
  deepseek: { label: "DeepSeek", mark: "deepseek" },
  google: { label: "Google", mark: "gemini" },
  gemini: { label: "Gemini", mark: "gemini" },
  xai: { label: "xAI", mark: "grok" },
  local: { label: "On this computer", mark: null },
};
const RUNTIMES = { "neyvia-agent": "Neyvia", codex: "Codex", "claude-code": "Claude Code", hermes: "Hermes", opencode: "OpenCode", gptme: "gptme", "kimi-code": "Kimi Code", "grok-build": "Grok Build", openclaw: "OpenClaw", cursor: "Cursor" };

// Neyvia model ids are "<runtime>|<provider>|<model>"; other apps use plain ids (OpenCode's carry their provider and group).
// Returns the group heading, its mark, and for an agent listed without a model of its own, the row's name.
function describe(model, app) {
  const parts = String(model.id || "").split("|");
  if (parts.length === 3) {
    const [runtime, provider] = parts;
    const runtimeName = RUNTIMES[runtime] || String(model.group || "").split(" · ")[0] || runtime;
    const runtimeMark = resolveProviderMarkId(runtime);
    const vendor = PROVIDERS[provider] || { label: provider, mark: resolveProviderMarkId(provider) };
    if (runtime === "neyvia-agent") return { group: vendor.label, mark: vendor.mark };
    if (!provider) return { group: OTHER_AGENTS, mark: null, label: runtimeName, rowMark: runtimeMark };
    // Claude Code, Kimi Code, Grok Build: the agent is the provider, so its name alone heads the group.
    if (provider === runtime || !PROVIDERS[provider]) return { group: runtimeName, mark: runtimeMark || vendor.mark };
    return { group: `${runtimeName} · ${vendor.label}`, mark: runtimeMark || vendor.mark };
  }
  return { group: model.group || null, mark: (model.provider && resolveProviderMarkId(model.provider)) || (app === "claude-code" ? "claude" : app) };
}
const OTHER_AGENTS = "Other agents, each on its own default model";
// The measured toolbelt (model_toolbelt.py) as a few words on the row: only from this model's or its family's own calls.
const beltWords = model => {
  const rec = model.recommendation;
  return rec && ["own", "family"].includes(rec.basis) && rec.tools?.length ? `Best tools: ${rec.tools.slice(0, 3).join(", ")}` : "";
};

export { prettyModel } from "./nxModelLabel.js";
import { prettyModel } from "./nxModelLabel.js";

const labelOf = model => describe(model).label || (model.label && model.label !== model.id ? model.label : prettyModel(model.id));
const whyUnavailable = model => model.reason || "This model isn't available from Neyvia.";

function markOf(app) {
  return app === "claude-code" ? "claude" : resolveProviderMarkId(app) || app;
}

/** Ordered, searchable model chooser with effort, grouped by provider. Effort has its own chip, one click from
 *  every level, and sits pinned at the top of the model list so it never needs a scroll. */
const SHORT_LIST = 5;

export function ModelPicker({ app, models, value, effort, onChange, billing, note, loading = false, unavailable = false, onRetry = null, separateEffort = false, inline = false }) {
  const [all, setAll] = useState(false);
  const anchor = useRef(null);
  const listRef = useRef(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const onKeyDown = useRovingKeys(listRef);
  const current = value ? models.find(model => model.id === value) : models.find(model => model.default);
  const efforts = current?.available === false ? [] : current?.efforts || [];
  const localQ6 = current?.id?.endsWith("|local|Qwen4-35B-A3B-Unbound-Q6_K");
  const recentKey = `models.recent.${app}`;

  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const visible = models.filter(model => !needle || `${model.label} ${model.id} ${model.modelDetail || ""} ${model.description || ""}`.toLowerCase().includes(needle));
    const result = [];
    const recent = needle ? [] : local.get(recentKey, []).map(id => visible.find(model => model.id === id)).filter(Boolean).slice(0, 3);
    if (recent.length && visible.length > 6) result.push({ key: "recent", label: "Recent", icon: Clock, models: recent });
    const byGroup = new Map();
    for (const model of visible) {
      const { group, mark } = describe(model, app);
      const key = group || "Models";
      if (!byGroup.has(key)) byGroup.set(key, { key, label: group, mark, models: [] });
      byGroup.get(key).models.push(model);
    }
    return [...result, ...byGroup.values()];
  }, [models, query, app, recentKey]);

  const pick = model => {
    local.set(recentKey, [model.id, ...local.get(recentKey, []).filter(id => id !== model.id)].slice(0, 6));
    onChange({ model: model.id, effort: model.efforts?.includes(effort) ? effort : model.defaultEffort || null });
    if (separateEffort || !model.efforts?.length) setOpen(false);
  };

  const chipMark = current ? describe(current, app).mark || markOf(app) : markOf(app);
  const shownEffort = effort || current?.defaultEffort || null;
  const chooseEffort = next => onChange({ model: current?.id || value, effort: next });
  const effortRow = efforts.length ? (
    <div className="nx-picker-effort is-top">
      <div className="nx-picker-head">Thinking time</div><p className="nx-picker-foot">{localQ6 ? "Low replies directly. High lets Q6 reason before answering." : "Higher effort can improve difficult answers, but takes longer."}</p>
      <Segmented size="sm" label="Effort" value={shownEffort} options={efforts.map(level => ({ value: level, label: effortLabel(level) }))} onChange={chooseEffort} />
    </div>
  ) : null;
  const row = (model, key, mark = null, plain = false) => (
    <button key={key} type="button" role="option" aria-selected={model.id === current?.id}
      aria-disabled={model.available === false || undefined} title={model.available === false ? model.reason || "Not available from Neyvia" : [plain ? model.description : "", model.modelCode].filter(Boolean).join("\n") || undefined}
      className={`nx-picker-row${model.id === current?.id ? " is-on" : ""}${model.available === false ? " is-off" : ""}`}
      onClick={() => { if (model.available !== false) pick(model); }}>
      {mark ? <ProviderMark id={mark} size={14} /> : null}
      <span className="nx-picker-main">
        <strong>{labelOf(model)}</strong>
        {model.modelDetail && model.modelDetail !== labelOf(model) ? <span className="nx-model-id">{model.modelDetail}</span> : null}
        {plain ? null : model.available === false ? <span>{whyUnavailable(model)}</span>
          : model.description ? <span>{model.description}</span>
          : beltWords(model) ? <span className="nx-picker-belt">{beltWords(model)}</span> : null}
      </span>
      {model.default ? <small className="nx-model-default">Default</small> : null}
      {model.id === current?.id ? <Icon as={Check} size={14} className="nx-picker-check" /> : null}
    </button>
  );
  const plan = <PlanLines app={app} model={current?.id || value || ""} noted={Boolean(note)} />;
  const body = (
        <div className="nx-picker is-models">
          {plan}
          {value && !current && !loading && models.length > 0 ? (
            <p className="nx-picker-foot">{prettyModel(value)} is saved for this chat. The provider no longer lists it.</p>
          ) : null}
          {unavailable && models.length > 0 ? <p className="nx-picker-foot">Showing the last model list. Retrying automatically.</p> : null}
          {models.length > 8 ? (
            <label className="nx-search is-pop">
              <Icon as={Search} size={14} />
              <input data-autofocus value={query} onChange={event => setQuery(event.target.value)} placeholder="Search models" aria-label="Search models" />
            </label>
          ) : null}
          {separateEffort ? null : effortRow}
          {inline || models.length > 8 ? null : <div className="nx-picker-head">Model</div>}
          <div role="listbox" ref={listRef} onKeyDown={onKeyDown} className="nx-picker-list nx-scroll">
            {!models.length && loading ? <p className="nx-picker-empty"><Spinner size={12} /> Loading models…</p> : null}
            {!models.length && !loading ? (
              <div className="nx-picker-empty">
                <p>{unavailable ? "The models could not be loaded. The agent uses the one it is set to." : "This agent doesn't list its models. It uses the one it is set to."}</p>
                {onRetry ? <Button size="sm" variant="ghost" icon={RotateCcw} onClick={onRetry}>Try again</Button> : null}
              </div>
            ) : null}
            {models.length && !groups.length ? <p className="nx-picker-empty">No model matches “{query}”.</p> : null}
            {groups.map(group => (
              <div key={group.key} className="nx-picker-group">
                {group.label && (groups.length > 1 || group.key === "recent") ? (
                  <div className="nx-picker-group-head">
                    {group.icon ? <Icon as={group.icon} size={12} /> : group.mark ? <ProviderMark id={group.mark} size={12} /> : null}
                    <span>{group.label}</span>
                  </div>
                ) : null}
                {group.models.map(model => row(model, `${group.key}:${model.id}`, group.key === OTHER_AGENTS ? describe(model, app).rowMark : null))}
              </div>
            ))}
          </div>
          {current?.recommendation?.line ? <p className="nx-picker-foot nx-picker-belt-line" data-basis={current.recommendation.basis}>{current.recommendation.line}</p> : null}
          {note ? <p className="nx-picker-foot">{note}</p> : billing === "agent-sdk-credits" ? (
            <p className="nx-picker-foot">Messages sent from Neyvia run through Claude Code's print mode and use your monthly Agent SDK credits.</p>
          ) : null}
        </div>
  );
  // In the chat's settings the models are there to press: the one in use, the last ones used, then the app's own order.
  if (inline && !all && models.length) {
    const recent = local.get(recentKey, []).map(id => models.find(model => model.id === id));
    const short = [...new Set([current, ...recent, ...models])].filter(model => model && model.available !== false).slice(0, SHORT_LIST);
    const order = short.sort((a, b) => models.indexOf(a) - models.indexOf(b)); // picking one never moves the rows
    return <>
      <div role="listbox" aria-label="Choose a model" ref={listRef} onKeyDown={onKeyDown} className="nx-picker-list is-inline">
        {current?.available === false ? <p className="nx-picker-foot">{labelOf(current)} — {whyUnavailable(current)}</p> : null}
        {value && !current && !loading ? <p className="nx-picker-foot">{prettyModel(value)} is saved for this chat. The provider no longer lists it.</p> : null}
        {order.map(model => row(model, model.id, null, true))}
      </div>
      {models.length > order.length ? <button type="button" className="nx-link" onClick={() => setAll(true)}>All {models.length} models</button> : null}
      {plan}
    </>;
  }
  if (inline) return <div className="nx-picker-inline" role="group" aria-label="Choose a model">{body}</div>;
  return (
    <>
      <button ref={anchor} type="button" className="nx-chip" aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(!open)} title={separateEffort ? "Choose a model" : "Choose a model and thinking time"}>
        <ProviderMark id={chipMark} size={14} />
        {loading && !current && !value ? <Spinner size={11} /> : null}
        <span className="nx-chip-label">Model: {current ? labelOf(current) : value ? prettyModel(value) : loading ? "Loading models..." : "Default"}</span>
        <DisclosureIcon open={open} direction="down" />
      </button>
      <Popover anchor={anchor} open={open} onClose={() => { setOpen(false); setQuery(""); }} width={340} label="Choose a model">
        {body}
      </Popover>
    </>
  );
}

export function EffortPicker({ models = [], model, effort, onChange }) {
  const current = models.find(item => item.id === model) || (!model ? models.find(item => item.default) : null);
  const levels = current?.efforts || [];
  if (!levels.length || current?.available === false) return null;
  // An unreported default is not the first (usually lowest) supported effort.
  return <label className="nx-effort-select" title="Higher effort thinks longer and uses more of your plan. Automatic fits it to the task."><span>Effort</span>
    <select aria-label="Model effort" value={levels.includes(effort) ? effort : ""}
      onChange={event => onChange({ model: current.id, effort: event.target.value || null })}>
      <option value="">Automatic</option>
      {levels.map(level => <option key={level} value={level}>{effortLabel(level)}</option>)}
    </select>
  </label>;
}

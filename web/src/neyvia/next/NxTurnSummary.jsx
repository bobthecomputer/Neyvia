import { DisclosureSummary } from "./NxDisclosure.jsx";
import { memo } from 'react';
import { CopyButton } from './details/nxDetails.jsx';
import { answerRate, checkWords, compactTokens, costWords, spokenDuration, usageWords, wholeTurnRate } from './nxTurnSummary.js';
import { useTick } from './nxPrimitives.jsx';
import { NxTaskFeedback } from './NxTaskFeedback.jsx';
import { asksFeedback } from './nxFeedbackModel.js';

/** Where a turn's tokens went: cache reads, fresh input (cache writes included), output, and the cost when the app
 * reported one. The bar shows the shares; the words give the numbers. */
// 11 Dec: a file in the chat's own folder (…\.neyvia\chats\<id>\name) is shown by its name, not the whole path with
// the user's name in it; any other file keeps its full path.
const inChatFolder = file => String(file).replace(/^.*[\\/]\.neyvia[\\/]chats[\\/][a-f0-9]{24}[\\/]/i, "");

export function UsageGlance({ usage }) {
  if (!usage) return null;
  const words = usageWords(usage);
  const parts = usage.split ? [['cache', usage.cache, 'cache'], ['fresh', usage.fresh + usage.write, 'fresh'], ['out', usage.output, 'out']] : [];
  return <span className="nx-usage" title={words} aria-label={words}>
    {parts.length ? <span className="nx-usage-bar" aria-hidden="true">{parts.map(([key, value]) => <i key={key} className={`is-${key}`} style={{ flexGrow: value }} />)}</span> : null}
    <span className="nx-usage-total">{compactTokens(usage.total)} tokens</span>
    {parts.map(([key, value, word]) => <span key={key} className="nx-usage-part" aria-hidden="true"><i className={`is-${key}`} />{compactTokens(value)} {word}</span>)}
    {usage.cost != null ? <span className="nx-usage-cost" aria-hidden="true">{costWords(usage.cost)}</span> : null}
  </span>;
}

/** The only ticking part of the turn; never make the transcript clock-driven. */
export function TurnClock({ turn }) {
  const known = Number.isFinite(turn?.startedAt);
  useTick(known);
  return known ? <time className="nx-turn-clock">{spokenDuration(Math.max(0, Date.now() - turn.startedAt))}</time> : null;
}

const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;
function Fact({ name, children, ...rest }) { return <div {...rest}><dt>{name}</dt><dd>{children}</dd></div>; }
// The record keeps the first couple of hundred letters of a report: one that stops mid-sentence ends at its last whole word.
const whole = line => typeof line !== 'string' || line.length < 120 || /[.!?)\]"'`:;\u2026]$/.test(line.trim()) ? line : `${line.trim().replace(/\s+\S*$/, '')}\u2026`;
const lines = rows => rows.length === 1 ? rows[0] : <ul>{rows.map((line, i) => <li key={i}>{line}</li>)}</ul>;

/** One quiet line under an answer: how long it took, what changed and what was checked. The rest opens on press.
 * `run`: only on the answer that can be rated, its run. */
export const NxTurnSummary = memo(function NxTurnSummary({ turn, copy = '', run = null, sessionId = '' }) {
  if (!turn) return null;
  const metal = turn.metal;
  const firstOutput = metal?.firstBatchTokens != null ? 'first batch' : 'first token';
  const doc = turn.drafts?.delivered === true && Number.isSafeInteger(turn.drafts.parts) &&
    turn.drafts.parts >= 2 && turn.drafts.parts <= 16 && turn.drafts.parts === turn.drafts.calls &&
    Number.isSafeInteger(turn.drafts.visibleTokens) && turn.drafts.visibleTokens > 0 &&
    Number.isSafeInteger(turn.drafts.wallMs) && turn.drafts.wallMs > 0 ? turn.drafts : null;
  const combinedRate = doc && Number.isFinite(turn.durationMs) && turn.durationMs >= doc.wallMs && !turn.observed
    ? doc.visibleTokens * 1000 / turn.durationMs : null;
  const turnRate = doc ? null : wholeTurnRate(turn);
  const visibleRate = answerRate(turn);
  const duration = spokenDuration(turn.durationMs);
  const took = duration ? `${turn.observed ? 'about ' : ''}${duration}` : '';
  const state = turn.state === 'failed' ? (took ? `Failed after ${took}` : 'Failed')
    : ['interrupted', 'cancelled', 'stop_unconfirmed'].includes(turn.state) ? `Stopped${turn.stoppedByYou ? ' by you' : ''}${took ? ` after ${took}` : ''}` : (took ? `Finished in ${took}` : 'Finished');
  const changed = turn.files.length || turn.scanned?.length || 0;
  const checks = checkWords(turn);
  const copyButton = copy ? <CopyButton text={copy} label="Copy answer" /> : null;
  const rate = asksFeedback(run) ? <NxTaskFeedback sessionId={sessionId} run={run} /> : null;
  // A short answer that changed nothing, with no time or tokens on record: there is nothing to say under it.
  if (state === 'Finished' && !changed && !turn.edits && !turn.commands && !checks && !turn.usage && !metal && !turn.models && !turn.notChecked.length) return copyButton || rate ? <div className="nx-turn-summary is-bare">{rate}{copyButton}</div> : null;
  const files = turn.files.length ? turn.files : turn.scanned || [];
  return <div className="nx-turn-summary">
    <details className="nx-effect-finish" data-turn-finish={turn.id}>
      <DisclosureSummary>
        <span className="nx-turn-facts">{checks && turn.failed.length ? <span data-check="failed">{checks}</span> : null}<span>{state}</span>
          {doc ? <span>{count(doc.parts, "draft", "drafts")}</span>
            : visibleRate != null ? <span title="Final answer tokens over the full turn, including preparation, thinking and tools">{visibleRate.toFixed(1)} answer tok/s</span>
            : metal?.tokensPerSecond != null ? <span title={`Model speed after the ${firstOutput} of each call, including thinking and tool calls`}>{metal.tokensPerSecond.toFixed(1)} model tok/s</span> : null}
          {changed ? <span>{count(changed, 'file', 'files')} changed</span> : turn.edits ? <span>{count(turn.edits, 'edit', 'edits')}</span> : null}
          {checks && !turn.failed.length ? <span>{checks}</span> : null}</span>
      </DisclosureSummary>
      <dl className="nx-turn-details">
        {turn.failed.length ? <Fact name="Failed">{lines(turn.failed)}</Fact> : null}
        {turn.checked.length ? <Fact name={turn.seen ? 'Checked, seen by Neyvia' : turn.reported ? 'Checked, in the agent\u2019s words' : 'Checked'}>{lines(turn.checked.map(whole))}</Fact> : null}
        {turn.recordedChecks?.length ? <Fact name="Seen to pass">{lines(turn.recordedChecks)}</Fact> : null}
        {turn.notChecked.length ? <Fact name="Not checked">{lines(turn.notChecked)}</Fact> : null}
        {!turn.checked.length && !turn.recordedChecks?.length && !turn.failed.length && (changed || turn.edits) ? <Fact name="Checked">Nothing on record</Fact> : null}
        {files.length ? <Fact name="Changed"><ul>{files.map(file => <li key={file} title={file}><code>{inChatFolder(file)}</code></li>)}</ul></Fact> : null}
        {turn.commands ? <Fact name="Ran">{count(turn.commands, 'command', 'commands')}</Fact> : null}
        {turn.usage ? <Fact name="Tokens"><UsageGlance usage={turn.usage} /></Fact> : null}
        {metal ? <>
          {visibleRate != null ? <Fact name="Final answer">{count(metal.answerTokens, "token", "tokens")} in {(turn.durationMs / 1000).toFixed(2)} s,
            including preparation, thinking and tools. Only the answer counts.</Fact> : null}
          <Fact name="On this Mac">{count(metal.generated, "token", "tokens")} across {count(metal.calls, "call", "calls")}, including any thinking and tool calls.</Fact>
          {doc ? <Fact name="Parallel drafts">{doc.visibleTokens.toLocaleString()} visible tokens across {doc.parts} parts,
            drafted together in {(doc.wallMs / 1000).toFixed(2)} s. Calls overlap. Check that the parts agree.</Fact>
            : metal.tokensPerSecond != null
            ? <Fact name="Generation">{metal.tokensPerSecond.toFixed(1)} tok/s · {metal.intervals.toLocaleString()} tokens in {(metal.decodeMs / 1000).toFixed(2)} s after the {firstOutput} of each call</Fact>
            : <Fact name="Generation">Each call finished in one batch.</Fact>}
          {combinedRate != null ? <Fact name="Whole turn">{combinedRate.toFixed(1)} visible tok/s combined across all drafts,
            including input processing and waiting.</Fact> : null}
          {turnRate != null ? <Fact name="All model tokens">{turnRate.toFixed(1)} tok/s over the full turn, including tokens used for thinking and tool calls</Fact> : null}
          <Fact name="Input">{metal.cached.toLocaleString()} tokens reused · {metal.evaluated.toLocaleString()} evaluated in {(metal.promptMs / 1000).toFixed(2)} s</Fact>
        </> : null}
        {turn.models ? <Fact name="Models" data-model-routing="receipt">{turn.models.replace(/^Models: /, '')}</Fact> : null}
        {Number.isFinite(Date.parse(turn.at)) ? <Fact name="Ended"><time dateTime={turn.at}>{new Date(turn.at).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</time></Fact> : null}
      </dl>
      {turn.sentBack ? <p className="nx-turn-note">Neyvia asked for proof once before this answer.</p> : null}
      {turn.partial ? <p className="nx-turn-note">Some steps are in earlier messages that are not loaded, so these counts may be low.</p> : null}
    </details>
    {rate}
    {copyButton}
  </div>;
});

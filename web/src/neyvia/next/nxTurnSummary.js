import { displayData } from './nxThreadActivityModel.js';
import { MAC_Q6_MODEL, MAC_Q6_ROUTE, prettyModel } from './nxModelLabel.js';
import { answerBody, isFinalAnswer } from './nxTurnMessages.js';
import { toolFailed, toolSucceeded } from './nxTransparencyModel.js';
import { reportText } from './nxSummaryMeaning.js';
import { isCapacityContinue, isTurnLoopSendBack, isRoutedStep } from './nxTurnControl.js';

const count = value => Number.isFinite(value) && value >= 0;
const timestamp = value => typeof value === 'number' && Number.isFinite(value)
  ? value * (value < 1e12 ? 1000 : 1) : Date.parse(value);
const steered = item => item.data?.steered || /#steer-\d+$/.test(item.id || '');
const filePath = file => typeof file === 'string' ? file : file?.path;
/** Files Neyvia's own folder scan saw change in the turn's last round (turn_loop.py), shell writes included. */
const scannedFiles = loop => {
  const rounds = Array.isArray(loop?.rounds) ? loop.rounds : [];
  const last = rounds[rounds.length - 1];
  return Array.isArray(last?.changedFiles) ? last.changedFiles.filter(file => typeof file === 'string') : [];
};

export function turnDuration(ms) {
  if (!count(ms)) return '';
  const seconds = Math.floor(ms / 1000);
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes}m ${seconds % 60}s` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

/** The same length, as it is said: "7 min 14 s". */
/** "1 min", "40 s", "2 min 10 s": a part that is zero is left out ("1 min 0 s" reads as a stopwatch, not as speech). */
export function spokenDuration(ms) {
  return turnDuration(ms).replace(/(\d)h\b/, '$1 h').replace(/(\d)m\b/, '$1 min').replace(/(\d)s\b/, '$1 s').replace(/ 0 (?:min|s)\b/g, '');
}

/**
 * What was checked, in a few plain words for the line under an answer. A check that names files, code or a whole
 * paragraph is counted instead ("3 checks"); its own words are one press away.
 */
export function checkWords(turn) {
  if (turn.failed.length) return 'a check failed';
  const checked = turn.reported && turn.verdict !== 'unproven' ? turn.checked : [];
  if (checked.length) {
    const first = checked[0].replace(/^\s*(?:measured|checked|verified|tested|proof|artifact)\s*[:,]\s*/i, '').replace(/[.\s]+$/, '').trim();
    const plain = first.length > 3 && first.length <= 60 && !/[\\/`\u00a7{}<>|=$]|::|\w\.\w|\(\)/.test(first);
    if (plain && checked.length === 1) return `checked: ${first[0].toLowerCase()}${first.slice(1)}`;
    return `${checked.length} ${checked.length === 1 ? 'check' : 'checks'}`;
  }
  if (turn.recordedChecks?.length || !turn.reported && turn.checked.length) return (turn.recordedChecks?.length ? turn.recordedChecks : turn.checked)[0].replace(/^Build command exited successfully$/, 'the build passed').replace(/^Code check command exited successfully$/, 'the code check passed');
  return /Says done, no checks shown/.test(turn.line || '') && (turn.files.length || turn.edits || turn.scanned?.length) ? 'nothing checked' : '';
}

/** Only the turn's own counters. A context window or cumulative thread total is not turn spend. */
const whole = value => Number.isFinite(value) && value >= 0 ? Math.round(value) : null;

/** A turn's tokens split the way they cost: cache reads (cheap, mostly the re-sent history), fresh input,
 * cache writes and output. Every app reports cache reads and writes inside inputTokens (model_usage.claude_receipt,
 * usage_report._codex_counts), so fresh = input - read - write. Cost only when the app reported it (Claude Code). */
export function metalStats(usage) {
  const m = usage?.metal;
  if (!m || !Number.isSafeInteger(m.calls) || m.calls < 1 || !Number.isSafeInteger(m.generated) ||
      !count(m.promptMs) || !count(m.cached) || !count(m.evaluated)) return null;
  // Standard Q6 starts each call with one token. A verified draft can
  // deliver several tokens before the generation clock starts.
  const batched = m.firstBatchTokens !== undefined;
  const initial = batched ? m.firstBatchTokens : m.calls;
  if (!Number.isSafeInteger(initial) || initial < m.calls || initial > m.generated ||
      m.intervals !== m.generated - initial) return null;
  if (!m.intervals) return batched && m.tokensPerSecond === null && m.decodeMs === 0 ? m : null;
  if (!count(m.tokensPerSecond) || !m.tokensPerSecond || !count(m.decodeMs) || !m.decodeMs) return null;
  if (batched) {
    // The worker rounds time to .001 ms and the rate to .01 tok/s.
    const expected = 1000 * m.intervals;
    const tolerance = 0.0051 * m.decodeMs + 0.00051 * m.tokensPerSecond;
    if (Math.abs(m.tokensPerSecond * m.decodeMs - expected) > tolerance) return null;
  }
  return m;
}

// Use the measured turn duration. A timestamp inferred from chat history
// can include time before work began or omit the end of a tool round.
export function wholeTurnRate(turn) {
  const { durationMs, observed, state, metal } = turn;
  if (!metal || observed || state !== 'completed' || !Number.isFinite(durationMs) || durationMs <= 0) return null;
  if (durationMs + 1 < metal.promptMs + metal.decodeMs) return null;
  return 1000 * metal.generated / durationMs;
}

// Count only the answer attached to this measured turn. An older client can
// record model work alone, including hidden reasoning and intermediate calls.
export function answerRate(turn) {
  const { metal, answerUnits } = turn;
  if (turn.drafts || wholeTurnRate(turn) == null || !Number.isSafeInteger(answerUnits) ||
      answerUnits <= 0 || answerUnits !== metal.answerUnits ||
      !Number.isSafeInteger(metal.answerTokens) || metal.answerTokens < 1 ||
      metal.answerTokens > Math.min(65536, 3 * answerUnits)) return null;
  return 1000 * metal.answerTokens / turn.durationMs;
}

export function turnUsage(usage) {
  if (!usage || usage.coverage === 'thread_total_only' || usage.reportedByTransport === false) return null;
  const total = whole(usage.totalTokens);
  if (total == null) return null;
  const input = whole(usage.inputTokens), output = whole(usage.outputTokens);
  const cache = whole(usage.cachedInputTokens), write = whole(usage.cacheCreationInputTokens) ?? 0;
  const split = input != null && output != null && cache != null && cache + write <= input;
  const cost = Number.isFinite(usage.costUsd) && usage.costUsd >= 0 ? usage.costUsd : null;
  return { total, cost, split, cache, write, output: split ? output : null, fresh: split ? input - cache - write : null };
}

export const compactTokens = value => value >= 1e6 ? `${(value / 1e6).toFixed(value >= 1e7 ? 0 : 1)}M`
  : value >= 1e3 ? `${(value / 1e3).toFixed(value >= 1e4 ? 0 : 1)}k` : String(value);
export const costWords = cost => cost == null ? '' : cost < 0.01 ? 'under $0.01' : `$${cost.toFixed(2)}`;

/** One line for tooltips and screen readers. */
export function usageWords(usage) {
  if (!usage) return '';
  const parts = usage.split ? [`${compactTokens(usage.cache)} from cache`, `${compactTokens(usage.fresh)} fresh`,
    ...(usage.write ? [`${compactTokens(usage.write)} written to cache`] : []), `${compactTokens(usage.output)} written out`] : [];
  return [`${compactTokens(usage.total)} tokens`, ...parts, costWords(usage.cost)].filter(Boolean).join(' · ');
}

/** A routed turn (model_router.py): which model did which step, e.g. "Haiku 5.5 did the work → Opus 5.5 final check: passed". */
const STEP_WORDS = { work: 'did the work', repair: 'retried', 'step-up': 'stepped in', 'hand-back': 'finished', 'final-check': 'final check' };
export function routingLine(routing) {
  const steps = Array.isArray(routing?.steps) ? routing.steps : [];
  if (!steps.length) return '';
  const label = step => {
    const name = step.label || step.model || 'model';
    return name === MAC_Q6_ROUTE || name === MAC_Q6_MODEL ? prettyModel(name) : name;
  };
  const parts = steps.map(step => `${label(step)} ${STEP_WORDS[step.step] || step.step}${step.verdict && step.verdict !== 'unclear' ? `: ${step.verdict}` : ''}${step.stuck ? ' (stuck, so it stepped up)' : ''}`);
  const cost = Number.isFinite(routing.costUsd) ? ` · $${routing.costUsd.toFixed(2)}` : '';
  return `Models: ${parts.join(' → ')}${cost}`;
}

function activityFacts(items) {
  const files = new Set(), checked = [], failed = [];
  let commands = 0, edits = 0;
  const seen = new Set();
  for (const item of items) {
    if (seen.has(item.id)) continue;
    seen.add(item.id);
    if (item.kind === 'diff') {
      for (const file of item.data?.files || []) if (filePath(file)) files.add(filePath(file));
    }
    if (item.kind !== 'tool') continue;
    const data = displayData(item.data || {});
    const complete = toolSucceeded(data);
    if (data.category === 'edit' && complete) {
      edits++;
      for (const file of data.files || []) if (filePath(file)) files.add(filePath(file));
    }
    if (data.category !== 'command') continue;
    commands++;
    if (data.status === 'running') continue;
    // Name only recorded check commands, never turn arbitrary shell success into verification.
    const command = String(data.command || '').trim();
    const kind = /^(?:(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:frontend:)?build\b|cargo\s+(?:build|check)\b)/.test(command) ? 'Build'
      : /^(?:(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:test(?::frontend)?|lint|typecheck|check)\b|node\s+--test\b|tsc\s+--noEmit\b|cargo\s+test\b)/.test(command) ? 'Code check' : null;
    if (kind && !data.inputTruncated && !data.commandTruncated) {
      // Compound shell commands can print or swallow a check's failure; require its own exit code.
      if (complete && data.exitCode === 0 && !/[;&|\n]|\becho\b|\b(?:Write-Output|Get-Content)\b/i.test(command)) checked.push(`${kind} command exited successfully`);
      else if (toolFailed(data)) failed.push(`${kind} command failed`);
    }
  }
  return { files: [...files], commands, edits, checked: [...new Set(checked)], failed: [...new Set(failed)] };
}

function proofFacts(proof, facts, text) {
  const strings = rows => Array.isArray(rows) ? rows.filter(value => typeof value === 'string' && value.trim()) : [];
  if (proof && ['shown', 'partial', 'unproven', 'none'].includes(proof.verdict)) {
    const descriptions = strings(proof.checked);
    // A reporter may strip an inline-code artifact name; never promote that broken fragment into a receipt.
    const checked = descriptions.filter(line => !/^\s*artifact:\s*[-\u2013\u2014]+\s+/i.test(line));
    const notChecked = strings(proof.notChecked), omittedChecks = descriptions.length - checked.length;
    const recorded = [...facts.failed, ...facts.checked].length ? `Recorded: ${[...facts.failed, ...facts.checked].join(' · ')}` : '';
    return { checked, notChecked, omittedChecks, recordedChecks: facts.checked, verdict: proof.verdict, seen: proof.source === 'observed', sentBack: proof.sentBack === true, line: !checked.length && recorded ? recorded : proof.verdict === 'unproven' ? 'Says done, no checks shown'
      : omittedChecks && !checked.length ? 'Check description incomplete' : (typeof proof.line === 'string' && proof.line) || (checked.length ? 'Checks reported' : 'No checks shown'), reported: true };
  }
  const claimsDone = /(?:^|[.!?\n]\s*)(?:(?:i|we)(?:'ve| have)?\s+)?(?:done|completed|finished|implemented)\b|\b(?:task|work|fix|implementation) is (?:done|complete)\b/i.test(reportText(text));
  return { checked: facts.checked, notChecked: [], reported: false,
    line: facts.failed.length ? facts.failed.join(' · ') : facts.checked.length ? facts.checked.join(' · ') : claimsDone ? 'Says done, no checks shown' : 'No checks shown' };
}

/** One finish per user turn, not per assistant fragment or spawned worker. Read unfiltered activity. */
export function turnSummaries(items, { run = null, working = false, cache = null } = {}) {
  const turns = [];
  let current = { items: [], user: null };
  for (const item of items) {
    if (item.kind === 'user' && !steered(item) && !item.data?.brief && !isCapacityContinue(item.data) && !isTurnLoopSendBack(item.data) && !isRoutedStep(item.data) && !/^<side-sessions-event>/.test(item.data?.text || '')) {
      if (current.items.length) turns.push(current);
      current = { items: [], user: item };
    }
    current.items.push(item);
  }
  if (current.items.length) turns.push(current);
  const finished = new Map();
  let live = null, rated = null; // rated: the answer the current run gave, the one that can be rated
  turns.forEach((turn, index) => {
    const latest = index === turns.length - 1;
    const start = timestamp(turn.user?.at);
    // The latest saved run may belong to an earlier turn while a new message is optimistic.
    const runStart = timestamp(run?.startedAt);
    // Claude Code writes the person's message to its transcript only once the CLI is up, often 10-20 s after the
    // run started; a run that began after the previous turn's last item is still this turn's.
    const priorEnd = index ? Math.max(...turns[index - 1].items.map(item => timestamp(item.at)).filter(Number.isFinite), -Infinity) : -Infinity;
    const routedSpan = Boolean(run?.modelRouting) && Number.isFinite(start) && runStart < start && start - runStart < 120000
      && start <= timestamp(run?.finishedAt || run?.updatedAt);
    let ownRun = latest && Number.isFinite(runStart) && (!Number.isFinite(start) || runStart >= start - 1000 || runStart > priorEnd || routedSpan) ? run : null;
    if (latest && working) {
      const activeRun = ownRun && ['queued', 'running', 'waiting_approval', 'waiting_input'].includes(ownRun.state) ? ownRun : null;
      const inFlight = turn.items.some(item => item.streaming || item.data?.status === 'running');
      const answered = turn.items.some(item => isFinalAnswer(item) || /#outcome$/.test(item.id || '') || (item.kind === 'notice' && item.data?.level === 'error'));
      const previousEnd = timestamp(run?.finishedAt || run?.updatedAt);
      const inferredStart = !activeRun && Number.isFinite(previousEnd) && start <= previousEnd ? NaN : start;
      live = { startedAt: activeRun ? runStart : inFlight || !answered ? inferredStart : NaN,
        usage: turnUsage(activeRun?.usage) };
      return;
    }
    const answer = turn.items.findLast(item => isFinalAnswer(item) && !item.streaming);
    const outcome = turn.items.findLast(item => item.kind === 'notice' && (item.data?.level === 'error' || /#outcome$/.test(item.id)));
    // The person stopped it: the chat's own "Stopped by you." becomes this line's first words, said once.
    const stopped = /^(?:Stopped(?: by you)?|Turn stopped|Interrupted)\.?$/.test(String(outcome?.data?.text || '').trim());
    const anchor = outcome && turn.items.indexOf(outcome) > turn.items.indexOf(answer) ? outcome : answer;
    if (!anchor || turn.items.some(item => item.kind === 'assistant' && item.streaming)) return;
    if (Number.isFinite(timestamp(anchor.at)) && timestamp(anchor.at) + 1000 < runStart) ownRun = null;
    // Immutable transport updates keep old item identities. Reuse their summary too,
    // so one new packet cannot re-render hundreds of already settled finishes.
    const prior = cache?.get(anchor);
    if (!ownRun && prior?.run) ownRun = prior.run; // Keep this turn's spend when another run starts or a send rolls back.
    if (run?.runId && ownRun?.runId === run.runId) rated = anchor.id;
    if (prior && prior.run === ownRun && prior.items.length === turn.items.length && prior.items.every((item, i) => item === turn.items[i])) {
      finished.set(anchor.id, prior.summary);
      return;
    }
    const facts = activityFacts(turn.items);
    const proof = proofFacts(anchor.data?.proof || ownRun?.proof, facts, answer?.data?.text);
    // A failed turn's own error is already the red line above the finish; it is never also listed as a "check".
    const failure = String(outcome?.data?.level === 'error' ? outcome.data.text || '' : ownRun?.state === 'failed' ? ownRun.error || '' : '').trim();
    if (failure) {
      const isError = line => { const head = String(line).trim().slice(0, 60); return Boolean(head) && failure.includes(head); };
      proof.checked = proof.checked.filter(line => !isError(line));
      if (isError(proof.line)) proof.line = '';
    }
    const end = timestamp(ownRun?.finishedAt || ownRun?.updatedAt || anchor.at);
    const began = ownRun ? timestamp(ownRun.startedAt) : start;
    const durationMs = count(anchor.data?.durationMs) ? anchor.data.durationMs
      : Number.isFinite(began) && Number.isFinite(end) && end >= began ? end - began : null;
    finished.set(anchor.id, { ...proof, ...facts, checked: proof.checked, notChecked: proof.notChecked,
      scanned: scannedFiles(anchor.data?.turnLoop || ownRun?.turnLoop),
      id: anchor.id, durationMs, observed: !count(anchor.data?.durationMs) && !ownRun,
      partial: !turn.user || turn.items.some(item => item.data?.more?.count > 0),
      stoppedByYou: stopped && anchor === outcome, at: anchor.at,
      state: stopped ? 'cancelled' : ownRun?.state || (outcome?.data?.level === 'error' ? 'failed' : 'completed'),
      metal: metalStats(anchor.data?.usage) || metalStats(ownRun?.usage),
      answerUnits: anchor === answer && typeof answer?.data?.text === 'string' &&
        anchor.data.usage?.metal && !anchor.data.usage.sourceReply &&
        !answer.data.text.includes('```neyvia-ui') ? answerBody(answer.data).length : 0,
      drafts: anchor.data?.usage?.parallelDrafts || ownRun?.usage?.parallelDrafts,
      usage: turnUsage(ownRun?.usage || anchor.data?.usage), models: routingLine(ownRun?.modelRouting) });
    cache?.set(anchor, { run: ownRun, items: turn.items, summary: finished.get(anchor.id) });
  });
  if (working && !live) live = { startedAt: timestamp(run?.startedAt), usage: turnUsage(run?.usage) };
  return { finished, live, rated };
}

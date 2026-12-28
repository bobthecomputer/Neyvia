/** Keep a terminal error once, with its retry control still available. */
export function runFailureInThread(items, run) {
  if (run?.state !== 'failed' || !run.error) return false;
  const start = items.findLastIndex(item => item.kind === 'user');
  return items.slice(start + 1).some(item => item.kind === 'notice' && item.data?.level === 'error' && item.data.text === run.error);
}

// Never overlap a replacement turn with one whose stop is unconfirmed.
export async function interruptAndSend({ id, runId, message, options, stop, read, send, onWaiting, now = Date.now, pause = ms => new Promise(resolve => setTimeout(resolve, ms)), waitMs = 45000 }) {
  onWaiting?.('Stopping the current turn before sending your correction…');
  await stop(id);
  const began = now();
  for (;;) {
    const page = await read(id);
    const run = page?.run;
    if (!run || run.runId !== runId) throw new Error('The active turn changed. Your correction is kept; review the chat and send again.');
    if (!['queued', 'starting', 'running', 'working', 'waiting_approval', 'waiting_input'].includes(run.state)) {
      if (!/unconfirmed|could not be confirmed|could not.*stop/i.test(run.error || '')) return send(id, message, options);
      onWaiting?.('Waiting for the runtime to confirm it stopped…');
    }
    if (now() - began >= waitMs) throw new Error('Stop has not been confirmed after 45 seconds. Your correction is kept; retry when the turn has settled.');
    await pause(500);
  }
}

// Neyvia's own continuation after a capacity wait (grant_agent.model_capacity.CONTINUE_TEXT): shown as a
// line of status, never as something the person wrote.
export const CAPACITY_CONTINUE_PREFIX = 'Continue the existing task from the progress already saved in this conversation.';
export const isCapacityContinue = data => Boolean(data?.capacityContinue) || String(data?.text || '').startsWith(CAPACITY_CONTINUE_PREFIX);
// Neyvia's one send-back when a turn's proof is missing (grant_agent.turn_loop.SENDBACK_HEAD): part of the same turn, not Paul's words.
export const TURN_LOOP_SENDBACK_PREFIX = 'Neyvia sent this turn back once before it reaches the person.';
export const isTurnLoopSendBack = data => {
  const text = String(data?.text || '');
  return text.startsWith(TURN_LOOP_SENDBACK_PREFIX) || text.startsWith('[Neyvia file check]\n');
};
// Model routing's own messages in the chat (grant_agent.model_router: repair, step-up, hand-back, final check): the
// next step of the same turn, not Paul's words.
const ROUTED_STEP = /^(Neyvia note \(not from the person\): |Neyvia check before this is finished:|Neyvia step-up: |Neyvia final check, by the stronger model\.|Neyvia: the stronger model has worked|Neyvia: \S.{0,40} worked on this in the same folder)/;
export const isRoutedStep = data => ROUTED_STEP.test(String(data?.text || ''));

/** "Waiting for model capacity, retrying in 12s (attempt 2)" while a run waits on a busy model; null otherwise. */
export function capacityWait(run, now = Date.now()) {
  const wait = run?.waiting;
  if (!wait || wait.reason !== 'capacity') return null;
  const since = wait.since ? Date.parse(wait.since) : NaN;
  const left = Number.isFinite(since) ? Math.max(0, Math.round(wait.retryInSeconds - (now - since) / 1000)) : Math.round(wait.retryInSeconds || 0);
  if (left <= 0) return `Model was busy; retrying the same model now (attempt ${wait.attempt || 1})`;
  return `Waiting for model capacity, retrying in ${left}s (attempt ${wait.attempt || 1})`;
}

/** A stop or pause the person asked for is no failure: its one quiet line. "" for everything else. The PC's own sentence
 *  ("termination is still unconfirmed") stays on the run, where the queue reads it. */
export function stopLine(run) {
  const said = String(run?.error || '');
  if (!/^(?:Stopped (?:by you|before the app started)|Paused by you|Pause requested by you)\b/.test(said)) return '';
  if (!/unconfirmed/.test(said)) return said;
  return `${/^Pause/.test(said) ? 'Paused' : 'Stopped'} by you. The agent may still finish its last step.`;
}

export const LIVE_TOOL = new Set(['running', 'started', 'in_progress']);
const ACTIVE_RUN = new Set(['queued', 'starting', 'running', 'working', 'waiting_approval', 'waiting_input']);
const CLOSED_REQUEST = new Set(['answered', 'closed', 'cancelled', 'withdrawn', 'resolved']);
const answerTime = value => typeof value === "number" ? (value < 1e12 ? value * 1000 : value) : Date.parse(value);

/** The question a chat shows. A live local run owns its request: only its own open approval/input request counts, so
 *  an older stored question never carries into a new running turn. Without a live local run (idle, or working in
 *  another app) a still-open stored request shows. An answer receipt, answer time or closed status removes it. */
export function openPending({ thread = {}, run = null } = {}) {
  const request = ACTIVE_RUN.has(run?.state)
    ? (['waiting_approval', 'waiting_input'].includes(run.state) ? run.pendingRequest : null)
    : run?.pendingRequest || thread?.pendingRequest;
  if (!request?.requestId || request.answeredAt || CLOSED_REQUEST.has(request.status)) return null;
  const owner = request === run?.pendingRequest ? run : null;
  const turn = owner?.runId || request.runId;
  const since = answerTime(request.createdAt || request.at || owner?.startedAt);
  if ((thread?.answeredRequests || []).some(receipt => {
    if (receipt.requestId !== request.requestId) return false;
    if (receipt.runId && turn) return receipt.runId === turn;
    return !(answerTime(receipt.at) < since);
  })) return null;
  return request;
}

export function runActivity(run, items = []) {
  const waiting = capacityWait(run);
  if (waiting) return waiting;
  // A message sent while the Codex or Claude app was using this chat waits in Neyvia until that app lets go.
  if (run?.waiting?.reason === 'elsewhere') return run.waiting.message || 'Waiting for the other app to finish; your message goes in then';
  if (run?.state === 'waiting_approval') return 'Waiting for your approval';
  if (run?.state === 'waiting_input') return 'Waiting for your answer';
  if (run?.state === 'queued') return 'Queued';
  if (run?.state === 'starting') return 'Starting';
  const tools = items.slice(items.map(item => item.kind).lastIndexOf('user') + 1);
  // Codex reports a live command as in_progress, with its command line on the item itself.
  const tool = [...tools].reverse().find(item => item.kind === 'tool' && LIVE_TOOL.has(item.data?.status));
  if (!tool) return 'Working';
  const { title, name, input, category } = tool.data;
  const command = typeof tool.data.command === 'string' ? tool.data.command : typeof input === 'string' ? input : String(input?.command || input?.cmd || input?.code || '');
  // Match executable invocations, not a prose mention of a future build.
  if (category === 'command' && /(?:^|[\s;&|])(?:npm(?:\.cmd)?\s+run\s+(?:frontend:)?build|npx\s+vite\s+build|cargo\s+build|dotnet\s+build|cmake\s+--build|(?:gcc|g\+\+|rustc|tsc)\b)/i.test(command)) return 'Compiling / building';
  return ({ command: 'Running a command', edit: 'Editing files', read: 'Reading files', search: 'Searching', web: 'Using the browser', agent: 'Coordinating' })[category] || title || name || 'Using a tool';
}


export function cancelledSteer() {
  return Object.assign(new Error('Stopped. Your queued message was not sent; it is kept in the box.'), { code: 'steer_cancelled' });
}

// Unsupported images, stale bindings and provider errors are not a queue.
// Only an explicit readiness refusal is safe to wait for and resend.
export const steerCanWait = error => ['turn_not_ready', 'turn_not_steerable'].includes(error?.code);

/** A queued HTTP response can arrive after its model-step delivery event. */
export function mergeSteerReceipt(previous, incoming) {
  return previous?.id && previous.id === incoming?.id && previous.delivery === 'accepted' && incoming.delivery === 'queued' ? previous : incoming;
}

function steerPause(ms, signal) {
  if (signal?.aborted) return Promise.resolve();
  return new Promise(resolve => {
    const done = () => { clearTimeout(timer); signal?.removeEventListener('abort', done); resolve(); };
    const timer = setTimeout(done, ms);
    signal?.addEventListener('abort', done, { once: true });
  });
}

/** A correction follows a confirmed natural completion, never a Stop or uncertain delivery. */
export async function steerUntilReady({ runId, readRun, refreshRun, steer, send, onWaiting, retryable, signal,
  patience = 10 * 60_000, now = Date.now, pause = steerPause }) {
  const started = now();
  for (let attempt = 0; ; attempt += 1) {
    const run = readRun();
    if (signal?.aborted || !run || run.runId !== runId || ['interrupted', 'cancelled', 'failed'].includes(run.state)) throw cancelledSteer();
    if (run.state === 'completed') return send();
    try {
      const result = await steer();
      if (signal?.aborted) throw cancelledSteer();
      return result;
    } catch (error) {
      if (signal?.aborted) throw cancelledSteer();
      if (error?.code === 'run_not_active' && refreshRun) {
        // The provider can finish between our active-state check and turn/steer.
        // Its explicit refusal means nothing was delivered. Allow the terminal
        // event's local writes to settle on a busy PC (separately from delivery
        // acknowledgement), using the same patience as a queued steer. Only that same
        // run's terminal event permits one send through normal admission.
        // Never turn a timeout, transport error, Stop or changed binding into Send.
        onWaiting?.();
        for (;;) {
          const current = readRun();
          if (signal?.aborted || !current || current.runId !== runId || ['interrupted', 'cancelled', 'failed'].includes(current.state)) throw cancelledSteer();
          const fresh = await refreshRun();
          if (signal?.aborted || !fresh || fresh.runId !== runId || ['interrupted', 'cancelled', 'failed'].includes(fresh.state)) throw cancelledSteer();
          if (fresh.state === 'completed') return send();
          if (now() - started >= patience) throw error;
          await pause(500, signal);
        }
      }
      if (!retryable(error) || now() - started > patience) throw error;
      if (!attempt) onWaiting?.();
      await pause(Math.min(4000, 800 + attempt * 400), signal);
    }
  }
}

/** Ignore pre-chat events stored without a real connected chat address. */
export function sessionForRun(runs, runId) {
  return Object.entries(runs).find(([id, run]) => id.startsWith("external:") && run?.runId === runId)?.[0] || null;
}

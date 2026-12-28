// The JSON attribute lets the API layer load this under node (chat-feel contracts) as well as in the bundle.
import neyviaPackage from "../../../../package.json" with { type: "json" };
const UI_VERSION = neyviaPackage.version;
// Device identity and request receipts survive page reloads and network drops.
// No transport retry ever creates a second request id for an uncertain action.
const DEVICE_KEY = 'nx.device.identity.v1';
const PENDING_KEY = 'nx.device.pending.v1';
export const CONTROL_DEFAULTS = { controller: false, voice: true, focus: true, reader: true };
export const SETTINGS_KEY = 'nx.device.controls.v1';
const uid = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
export function stored(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
}
export function save(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* The current page still has its identity. */ }
}
let identity;
/** What this device is called until the person names it. Safari on an iPad says it is a Mac; only its touch screen tells. */
export function deviceName(nav = globalThis.navigator) {
  const agent = nav?.userAgent || '';
  if (/iPad/i.test(agent) || nav?.platform === 'MacIntel' && nav.maxTouchPoints > 1) return 'My iPad';
  return /Android|iPhone/i.test(agent) ? 'My phone' : /Macintosh/i.test(agent) ? 'My Mac' : 'My PC';
}
export function deviceIdentity(clientId) {
  identity ||= stored(DEVICE_KEY, null) || { id: `device:${uid()}`, label: deviceName() };
  if (clientId) identity.clientId = clientId;
  identity = { ...identity, version: UI_VERSION, protocol: 1 };
  save(DEVICE_KEY, identity);
  return { ...identity };
}
export function renameDevice(label) {
  identity = { ...deviceIdentity(), label: String(label).trim().slice(0, 100) || 'My device' };
  save(DEVICE_KEY, identity);
  return identity;
}
const MUTATIONS = new Set([
  'send', 'steer', 'stop', 'answer', 'compact', 'goal', 'recover', 'git_action', 'prepare', 'options',
].map(name => `connected_session_${name}_command`).concat(['connected_subagent_message_command', 'connected_session_new_command', 'conductor_plan_command', 'conductor_control_command', 'conductor_review_command']));
/** How long the same request is a retry of the press that got no answer. The PC gives a request id it knows its old answer and
 *  does nothing, so an id that stood for ever made the same words, or a Push, sent days later vanish without a word. */
export const RETRY_MS = 5 * 60000;
export const isRetry = (at, now = Date.now()) => Number.isFinite(at) && Math.abs(now - at) < RETRY_MS;
const flying = new Set(); // requests of this page without an answer yet
const targetOf = payload => String(payload?.id || payload?.sessionId || payload?.runId || '');
let pending = Object.fromEntries(Object.entries(stored(PENDING_KEY, {}) || {}).filter(([, entry]) => isRetry(entry?.at)));
/** What got no answer in these chats (or runs) is settled: the chat shows it, or the person moved on. The next press is a new one. */
export function forgetPending(targets, command = '') {
  const gone = Object.keys(pending).filter(key => !flying.has(key) && targets.includes(pending[key].target) && (!command || pending[key].command === command));
  if (!gone.length) return;
  for (const key of gone) delete pending[key];
  save(PENDING_KEY, pending);
}
export const ownershipEpochs = new Map();
export function rememberOwnership(id, ownership) {
  if (ownership) ownershipEpochs.set(id, ownership.epoch);
}
const flights = new Map();
const stable = value => Array.isArray(value) ? value.map(stable) : value && typeof value === 'object'
  ? Object.fromEntries(Object.keys(value).sort().map(key => [key, stable(value[key])])) : value;

export function deviceRequest(command, payload, invoke) {
  if (!MUTATIONS.has(command) || payload?.deviceControl) return invoke(command, payload);
  const { requestId: transportRequestId, ...semanticPayload } = payload;
  const identityKey = JSON.stringify(stable([command, semanticPayload]));
  if (flights.has(identityKey)) return flights.get(identityKey);
  const flight = admitDeviceRequest(command, payload, transportRequestId, identityKey, invoke)
    .finally(() => flights.delete(identityKey));
  flights.set(identityKey, flight);
  return flight;
}
async function admitDeviceRequest(command, payload, transportRequestId, identityKey, invoke) {
  // Persist only a digest and identifiers, never another copy of chat text/images.
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(identityKey));
  const key = Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('');
  const entry = isRetry(pending[key]?.at) ? pending[key] : null;
  flying.add(key);
  try { return await sendDeviceRequest(command, payload, transportRequestId, entry, key, invoke); } finally { flying.delete(key); }
}
async function sendDeviceRequest(command, payload, transportRequestId, known, key, invoke) {
  let entry = known;
  if (!entry) {
    entry = { requestId: uid(), device: deviceIdentity(), transportRequestId, command, target: targetOf(payload) };
    if (!['connected_session_new_command', 'conductor_plan_command'].includes(command)) {
      const target = payload.id ? { id: payload.id } : payload.sessionId ? { id: payload.sessionId } : { runId: payload.runId };
      const state = await invoke('connected_network_chats_command', { continuity: 'status', ...target, device: deviceIdentity() });
      if (!state?.ownership || state.continuityProtocol !== 1) throw Object.assign(new Error('Update Neyvia before using device controls.'), { code: 'device_version', status: 426 });
      entry.epoch = state.ownership.epoch;
    }
    pending[key] = { ...entry, at: Date.now() };
    save(PENDING_KEY, pending); // before the mutation, including its original ownership epoch
  }
  try {
    const { transportRequestId: originalRequestId, requestId, device, epoch } = entry, envelope = { requestId, device, ...(epoch === undefined ? {} : { epoch }) };
    const result = await invoke(command, { ...payload, ...(originalRequestId ? { requestId: originalRequestId } : {}), deviceControl: envelope });
    delete pending[key]; save(PENDING_KEY, pending);
    if (entry.target) forgetPending([entry.target], command); // the chat went on after it
    return result;
  } catch (error) {
    if (error?.status >= 400 && error.status < 500 && error.code !== 'action_uncertain') {
      delete pending[key]; save(PENDING_KEY, pending);
    } else if (pending[key]) { pending[key].at = Date.now(); save(PENDING_KEY, pending); }
    throw error;
  }
}

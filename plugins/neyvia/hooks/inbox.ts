// Full, attributed cross-chat messages. Persist before submitting, acknowledge
// the actual accepted turn, and never resubmit an uncertain prompt after a crash.
import { type Io, type Loose, MOD_PATH, asArray, query, request } from './client'
import { isAdhoc, mod } from './session'

type Mail = { id: string; text: string; durable: boolean }
type Group = { messages: Mail[]; prompt: string; turnId: string; failed?: boolean; completion?: Loose }
type Inbox = { cursor: string; pending: Mail[]; inflight: Group | null; active: Group[] }
const key = (): string => `neyvia:mail:${mod.session}`
let serial: Promise<unknown> = Promise.resolve()
function locked<T>(fn: () => Promise<T>): Promise<T> {
  const result = serial.then(fn, fn)
  serial = result.catch(() => undefined)
  return result
}
async function load(io: Io): Promise<Inbox> {
  const saved = await io.get(key()) as Partial<Inbox> | undefined
  return { cursor: typeof saved?.cursor === 'string' ? saved.cursor : '',
    pending: Array.isArray(saved?.pending) ? saved.pending : [],
    inflight: saved?.inflight || null, active: Array.isArray(saved?.active) ? saved.active : [] }
}
const note = (group: Group): string => group.messages.map(row => row.text).join('\n\n')
const ids = (group: Group): string => group.messages.filter(row => row.durable).map(row => row.id).join(',')

async function pull(io: Io, event: string): Promise<Inbox | null> {
  if (!isAdhoc() || !mod.session) return null
  const saved = await load(io)
  await flushReplies(io, saved)
  if (saved.inflight?.failed && await ack(io, saved, saved.inflight, true)) saved.inflight = null
  const answer = await request(io, 'GET', `${MOD_PATH}/inbox${query({ session: mod.session, since: saved.cursor })}`, { event })
  if (!answer || answer.status !== 200 || !answer.json) return saved
  const known = new Set([...saved.pending, ...(saved.inflight?.messages || []), ...saved.active.flatMap(group => group.messages)].map(row => row.id))
  for (const row of asArray(answer.json.events)) {
    if (row.kind === 'message' && typeof row.text === 'string' && typeof row.id === 'string' && !known.has(row.id)) {
      const writer = row.sender as Loose | undefined
      const identity = typeof writer?.identity === 'string' ? writer.identity : String(row.from || 'another agent')
      const channel = typeof writer?.channel === 'string' ? ` (${writer.channel})` : ''
      saved.pending.push({ id: row.id, durable: row.durable === true,
        text: `Message ${row.id} from ${identity}${channel}, author ${String(row.author || row.from || 'unknown')}, via Neyvia:\n${row.text}` })
      known.add(row.id)
    } else if (row.kind === 'claims' && mod.boot) {
      mod.boot.claims = asArray(row.claims).map((claim: Loose) => ({ path: String(claim.path || ''), holder: String(claim.holder || '') })).filter(claim => claim.path)
    }
  }
  if (typeof answer.json.next === 'string') saved.cursor = answer.json.next
  await io.set(key(), saved)
  return saved
}

export function inboxNote(io: Io, prompt = '', turnId = ''): Promise<string | null> {
  return locked(async () => {
    const saved = await pull(io, 'prompt.submit')
    if (!saved || saved.inflight || !saved.pending.length) return null
    if (prompt && saved.active.some(group => !group.turnId && group.prompt === prompt)) return null
    const group = { messages: saved.pending.splice(0, 20), prompt, turnId }
    if (!prompt) group.prompt = note(group)
    saved.inflight = group
    await io.set(key(), saved)
    return note(group)
  })
}

async function ack(io: Io, saved: Inbox, group: Group, failed = false): Promise<boolean> {
  if (!ids(group)) return true
  if (!group.turnId && !failed) return false
  const answer = await request(io, 'GET', `${MOD_PATH}/inbox${query({ session: mod.session, since: saved.cursor,
    ...(failed ? { failed: ids(group) } : { ack: ids(group), turnId: group.turnId }) })}`, { event: 'prompt.accepted' })
  return answer !== null && answer.status === 200
}

export function acknowledgeInbox(io: Io, result: Loose): Promise<void> {
  return locked(async () => {
    if (!isAdhoc() || !mod.session) return
    const saved = await load(io)
    const group = saved.inflight
    if (!group) return
    const body = note(group)
    const accepted = result.drop === undefined && (result.text === body || Array.isArray(result.context) && result.context.includes(body))
    if (!accepted) {
      group.failed = true
      await io.set(key(), saved)
      if (await ack(io, saved, group, true)) saved.inflight = null
    } else {
      saved.active.push(group)
      saved.inflight = null
      await ack(io, saved, group)
    }
    await io.set(key(), saved)
  })
}

export function bindInboxTurn(io: Io, turnId: string, prompt: string): Promise<void> {
  return locked(async () => {
    if (!isAdhoc()) return
    const saved = await load(io)
    if (saved.inflight && saved.inflight.prompt === prompt && !saved.inflight.turnId) saved.inflight.turnId = turnId
    for (const group of saved.active) {
      if (!group.turnId && group.prompt === prompt) group.turnId = turnId
      if (group.turnId === turnId) await ack(io, saved, group)
    }
    await io.set(key(), saved)
  })
}

export function completeInbox(io: Io, event: Loose): Promise<void> {
  return locked(async () => {
    if (!isAdhoc()) return
    const saved = await load(io)
    for (const group of saved.active.filter(group => group.turnId === event.turnId)) {
      group.completion = {
        session: mod.session, messageIds: group.messages.filter(row => row.durable).map(row => row.id),
        turnId: event.turnId, answer: typeof event.answer === 'string' ? event.answer : '', reason: event.reason,
      }
    }
    await io.set(key(), saved) // A network failure cannot lose the actual final answer.
    await flushReplies(io, saved)
    await io.set(key(), saved)
  })
}

async function flushReplies(io: Io, saved: Inbox): Promise<void> {
  for (const group of [...saved.active]) {
    if (!group.completion || !(await ack(io, saved, group))) continue
    if (!ids(group)) { saved.active = saved.active.filter(row => row !== group); continue }
    const answer = await request(io, 'POST', `${MOD_PATH}/inbox_reply`, {
      event: 'turn.complete.message', body: group.completion,
    })
    if (answer?.status === 200) saved.active = saved.active.filter(row => row !== group)
  }
}

// This must not await the new turn from inside the current turn's hook.
export async function scheduleInbox(io: Io, submit: (text: string) => Promise<Loose>): Promise<void> {
  const body = await inboxNote(io)
  if (body) void submit(body).then(result => acknowledgeInbox(io, result)).catch(() => undefined)
}

export async function afterTurn(io: Io): Promise<void> {
  const saved = await locked(() => pull(io, 'turn.complete'))
  if (saved?.pending.length) await io.toast(`Neyvia: ${saved.pending.length} new message${saved.pending.length === 1 ? '' : 's'} for this session`)
}

let poll: AbortController | null = null
export function startInboxPolling(io: Io, submit: (text: string) => Promise<Loose>): void {
  if (!isAdhoc() || poll) return
  const controller = new AbortController()
  poll = controller
  void (async () => {
    while (!controller.signal.aborted) {
      await scheduleInbox(io, submit).catch(() => undefined)
      await io.sleep(1500, controller.signal).catch(() => undefined)
    }
  })().finally(() => { if (poll === controller) poll = null })
}

export function stopInboxPolling(): void {
  poll?.abort()
}

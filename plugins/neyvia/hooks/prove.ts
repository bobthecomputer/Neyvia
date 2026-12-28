// The change itself (grant_agent/prove/turn.py). The agent gets one line when it reads or edits a line an earlier
// promise rests on, and when its check would pass without part of its change. Nothing waits for Neyvia: a read is asked
// about while it runs, and a service that answers late is left alone for a minute.
import { type Io, type Loose, MOD_PATH, request } from './client'
import { turnIntent } from './report'
import { identify, mod } from './session'

const EDITS = new Set(['Edit', 'Write', 'MultiEdit'])
const SHELLS = new Set(['Bash', 'PowerShell'])
const ANSWER_MS = 600
const REST_MS = 60000
const turn = { mode: '', restUntil: 0, missed: false }

// How this chat decides what may run, as Claude Code says it with each prompt: only a chat that never asks has its check run again.
export function notePermission(mode: unknown): void {
  if (typeof mode === 'string') turn.mode = mode
  turn.missed = false
}

async function tell(io: Io, body: Loose): Promise<string[]> {
  if (Date.now() < turn.restUntil) {
    turn.missed ||= body.kind === 'edit'
    return []
  }
  await identify(io)
  const answer = await request(io, 'POST', `${MOD_PATH}/prove`, {
    body: { session: mod.session, folder: mod.cwd, mode: turn.mode, title: turnIntent(), ...body }, timeoutMs: ANSWER_MS, event: 'prove',
  })
  if (!answer || answer.status !== 200) {
    turn.restUntil = Date.now() + REST_MS
    turn.missed ||= body.kind === 'edit'
    return []
  }
  return Array.isArray(answer.json?.notes) ? (answer.json.notes as unknown[]).map(String) : []
}

// Asked while the read runs, so it costs the agent nothing.
export function onRead(io: Io, e: Loose): Promise<string[]> {
  if (e.tool !== 'Read' || typeof e.file_path !== 'string') return Promise.resolve([])
  const first = Number(e.offset) || 1
  return tell(io, { kind: 'read', path: e.file_path, first, ...(Number(e.limit) ? { last: first + Number(e.limit) - 1 } : {}) }).catch(() => [])
}

type Hunk = { oldStart: number; oldLines: number; newStart: number; newLines: number; lines: string[] }

export async function afterChange(io: Io, e: Loose, ran: Loose, ms: number): Promise<string[]> {
  const tool = String(e.tool)
  if (ran.deny !== undefined || ran.isError === true) return []
  if (EDITS.has(tool)) {
    const made = (ran.result ?? {}) as Loose
    const hunks = (Array.isArray(made.structuredPatch) ? made.structuredPatch : []) as Hunk[]
    const diff = hunks.map(row => `@@ -${row.oldStart},${row.oldLines} +${row.newStart},${row.newLines} @@\n${row.lines.join('\n')}`).join('\n')
    return tell(io, { kind: 'edit', edits: [{ path: String(e.file_path || ''), ...(made.type === 'create' ? { created: true } : { diff }) }] })
  }
  // An edit Neyvia never heard of would make its answer about the check wrong: then it says nothing this turn.
  if (SHELLS.has(tool) && e.run_in_background !== true && !turn.missed) {
    return tell(io, { kind: 'ran', command: String(e.command || ''), ok: true, ms, shell: tool === 'Bash' ? 'bash' : 'powershell' })
  }
  return []
}

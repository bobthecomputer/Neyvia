// Media review alerts (scripts/media_review_watch.py) reach a Claude Code session as they reach the Neyvia app: the
// watcher publishes each problem report to Outputs, and this module reads the newest reports through Neyvia's own
// neyvia.artifact.list tool. A new alert is a toast after the turn and a short note for the agent at its next prompt.
// Read-only; no timers and no long poll: it reads when a prompt is submitted and when a turn completes.
import { type Io, type Loose, MOD_PATH, asArray, request, runId, text } from './client'
import { mod } from './session'

const SOURCE = 'media_review_watch'
const FIRST_LOOK_MS = 6 * 3600 * 1000  // a new session hears about alerts from the last six hours
const fresh: Loose[] = []

async function pull(io: Io, event: string): Promise<void> {
  if (!mod.session) return
  const key = `neyvia:media-review:${mod.session}`
  const since = ((await io.get(key)) as string | undefined) || new Date(Date.now() - FIRST_LOOK_MS).toISOString()
  const answer = await request(io, 'POST', `${MOD_PATH}/tool`, {
    body: { session: mod.session, run: await runId(io), tool: 'neyvia.artifact.list', args: { kind: 'report', limit: 20 } }, event,
  })
  if (!answer || answer.status !== 200 || !answer.json || answer.json.ok === false) return
  const rows = asArray((answer.json.result as Loose | undefined)?.artifacts)
    .filter(row => (row.metadata as Loose | undefined)?.source === SOURCE && String(row.createdAt || '') > since)
  if (!rows.length) return
  fresh.push(...rows.reverse())
  await io.set(key, String(rows[rows.length - 1]?.createdAt || since))
}

function line(row: Loose): string {
  const meta = (row.metadata || {}) as Loose
  return `${text(row.title, 160)}: ${Number(meta.errors) || 0} problem(s), ${Number(meta.warnings) || 0} warning(s). Report: ${text(row.path, 400)}`
}

// New alerts as one model-only note (or null): the agent reads the report before it carries on with that media.
export async function mediaReviewNote(io: Io): Promise<string | null> {
  await pull(io, 'prompt.submit')
  if (!fresh.length) return null
  const rows = fresh.splice(0, fresh.length)
  return ['Neyvia media review found problems in a render or cut. Read the report before you use or present that file:',
    ...rows.slice(-5).map(row => `- ${line(row)}`)].join(String.fromCharCode(10)).slice(0, 1500)
}

export async function afterTurnMediaReview(io: Io): Promise<void> {
  await pull(io, 'turn.complete')
  if (!fresh.length) return
  const last = fresh[fresh.length - 1]
  if (!last) return
  await io.toast(fresh.length === 1 ? `Neyvia ${line(last).slice(0, 220)}` : `Neyvia media review: ${fresh.length} new alerts, latest ${text(last.title, 120)}`)
}

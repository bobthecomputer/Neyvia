// The task loop inside Claude Code (src/grant_agent/task_loop.py). Each prompt the user typed opens a task: Neyvia reads
// what it says about the previous answer (thanks, moving on, a correction, the same ask again) and answers with the
// learned playbook for this kind of task, which reaches the model as a context note. When the turn ends, its answer,
// tokens, model and time close the task. A turn a notification or another session started adds its work to the open task.
// Nothing here changes the prompt, the model or a tool call; when Neyvia is slow or absent the prompt passes untouched.
import { type Io, type Loose, MOD_PATH, isEnabled, request, text } from './client'
import { mod } from './session'

// Origins a person typed: the terminal, Remote Control, and the desktop app (an SDK host). Notifications, peers, schedules,
// channels and plugins are not a new task. `claude -p` and the Agent SDK are SDK hosts too, but there a program wrote the
// prompt: only an app with a composer of its own (claude-desktop, claude-vscode) counts. An agent's own `claude` inherits
// the app's name; CLAUDECODE is set in every command an agent runs.
const PERSON = new Set(['composer', 'bridge', 'sdk'])

async function typedByPerson(io: Io, kind: string): Promise<boolean> {
  if (!PERSON.has(kind) || (await io.runId()) || (await io.env('CLAUDECODE'))) return false
  return kind !== 'sdk' || /^claude-(?!code-github-action)/.test((await io.env('CLAUDE_CODE_ENTRYPOINT')) || '')
}
const state = { open: false, typed: false }

export async function learnBegin(io: Io, e: Loose): Promise<string | null> {
  state.typed = await typedByPerson(io, String((e.origin as Loose | undefined)?.kind || ''))
  if (!state.typed || !mod.session || !(await isEnabled(io))) return null
  const answer = await request(io, 'POST', `${MOD_PATH}/learn`, {
    body: { phase: 'begin', session: mod.session, text: text(e.text, 6000), origin: 'user' }, event: 'prompt.submit',
  })
  if (!answer || answer.status !== 200 || !answer.json || answer.json.ok === false) return null
  state.open = true
  const note = String(answer.json.note || '')
  return note ? note.slice(0, 1500) : null
}

export async function learnFinish(io: Io, e: Loose): Promise<void> {
  if (!mod.session || (state.typed && !state.open) || !(await isEnabled(io))) return  // a typed task Neyvia never opened
  const more = !state.open  // no task opened by this turn's prompt: its work belongs to the task already open
  state.open = false
  const usage: Loose = {}
  for (const [key, value] of Object.entries((e.usage ?? {}) as Loose)) if (typeof value === 'number' || key === 'model') usage[key] = value
  await request(io, 'POST', `${MOD_PATH}/learn`, {
    body: { phase: 'finish', session: mod.session, answer: text(e.answer, 4000), usage, durationMs: e.durationMs, reason: e.reason, more },
    event: 'turn.complete',
  })
}

// Neyvia mod 0.2.0: Neyvia's side of a Claude Code session. Neyvia keeps the plan-limits loop inside Claude Code
// itself; this module gives that loop Neyvia's tools, rules, contracts and awareness, and reports back.
// Everything talks to the local Neyvia app only (loopback), races a 2 s timer, and passes through when Neyvia is
// slow or absent. It never reads or sends a Claude credential and never approves anything.
//
// Claude Code's validator follows `$` only inside the file it is handed to, and refuses two unmatched hooks on one
// event. So this file holds every `on(...)` and every `$.noun.verb` call, as one hook per event, and the other
// modules are plain logic over the small `Io` set of closures that `makeIo` builds here.
import type { EngineInterface, Register } from 'claude-code'
import { type Io, type Loose, configure } from './client'
import { loadBootstrap, stateDiff, withContext, withSection } from './context'
import { stopBlock } from './gate'
import { inboxNote, acknowledgeInbox, bindInboxTurn, completeInbox, scheduleInbox, startInboxPolling, stopInboxPolling, afterTurn } from './inbox'
import { learnBegin, learnFinish } from './learn'
import { afterTurnMediaReview, mediaReviewNote } from './media_review'
import { afterChange, notePermission, onRead } from './prove'
import { afterTool, noteTool, report, onEnd, onMeasure, onTurnComplete, onTurnStart } from './report'
import { registerRoles, spawnRefusal } from './roles'
import { askIfHeld, guardTool, guardFailure } from './rules'
import { identify, mod } from './session'
import { bridgeFailed, registerTools, serveTool } from './tools'

let storeWarned = false
async function storeSafe<T>($: EngineInterface, work: () => Promise<T>, fallback: T): Promise<T> {
  try {
    return await work()
  } catch (error) {
    if (!storeWarned) {
      storeWarned = true
      Promise.resolve($.ui.log(`neyvia: the plugin store could not be read or written; going on without it (${String(error).slice(0, 160)})`, { to: 'debug' })).catch(() => undefined)
    }
    return fallback
  }
}

function makeIo($: EngineInterface): Io {
  return {
    backend: () => $.env.get('NEYVIA_BACKEND'),
    legacyBackend: () => $.env.get('NEYVIA_UI_BACKEND_URL'),
    runId: () => $.env.get('NEYVIA_RUN_ID'),
    // $.env.get takes a literal name (the validator reads which variables a mod touches), so each one is spelled out.
    env: name => name === 'NEYVIA_MOD_TOKEN' ? $.env.get('NEYVIA_MOD_TOKEN')
      : name === 'NEYVIA_MOD_TOKEN_FILE' ? $.env.get('NEYVIA_MOD_TOKEN_FILE')
      : name === 'CLAUDECODE' ? $.env.get('CLAUDECODE')
      : name === 'CLAUDE_CODE_ENTRYPOINT' ? $.env.get('CLAUDE_CODE_ENTRYPOINT')
      : name === 'USERPROFILE' ? $.env.get('USERPROFILE')
      : $.env.get('HOME'),
    readText: async path => String(await $.fs.read(path)),
    fetch: (url, init) => $.http.fetch(url, init),
    sleep: (ms, signal) => $.clock.sleep(ms, signal ? { signal } : undefined),
    status: line => Promise.resolve($.ui.status(line)),
    log: line => Promise.resolve($.ui.log(line, { to: 'debug' })),
    toast: line => Promise.resolve($.ui.toast(line)),
    // The store is a cache: a broken store file must never cost the session its bootstrap (18 Nov: a store of
    // zero bytes from 1 Nov made every get throw, so the stop gate and the mod's tools were gone for 16 days).
    get: key => storeSafe($, () => $.store.get(key), undefined),
    set: (key, value) => storeSafe($, () => $.store.set(key, value as never), undefined),
    keys: () => storeSafe($, async () => (await $.store.keys()) as string[], [] as string[]),
    remove: key => storeSafe($, () => $.store.delete(key), undefined),
    sessionId: async () => String(await $.session.id()),
    stat: async path => ((await $.fs.stat(path, { resolve: true })) as unknown as { realPath?: string }),
    exists: async path => Boolean(await $.fs.exists(path)),
    registerTool: spec => $.tool.register(spec),
    registerAgent: spec => $.agent.register(spec),
  }
}

export const register: Register = (on, options) => {
  configure(options)

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    const io = makeIo($)
    mod.cwd = e.cwd
    try {
      mod.version = (await $.session.version()).version
    } catch { /* the version is a nicety */ }
    await identify(io)
    const boot = await loadBootstrap(io, 'session.start')
    if (boot) {
      await registerTools(io, boot)
      await report(io, 'session', { cwd: e.cwd, version: mod.version, runId: mod.run })
      await registerRoles(io, boot)
    }
    startInboxPolling(io, text => $.prompt.submit({ text }) as unknown as Promise<Loose>)
    return started
  }).catch(($, e, next) => next(e))

  on('prompt.compose', async ($, e, next) => withSection(await next(e))).catch(($, e, next) => next(e))

  on('prompt.context', async ($, e, next) => withContext(makeIo($), await next(e))).catch(($, e, next) => next(e))

  on('turn.start', async ($, e, next) => {
    // A Neyvia stream-mode launch can reach its first turn with no bootstrap from session.start (18 Nov: no stop-gate
    // receipt since 2 Nov, so the contract gate and the end-of-turn question never ran). Bootstrap once here instead.
    if (!mod.boot) {
      try {
        const io = makeIo($)
        await identify(io)
        const boot = await loadBootstrap(io, 'turn.start')
        if (boot) {
          await registerTools(io, boot)
          await report(io, 'session', { cwd: mod.cwd, version: mod.version, runId: mod.run })
          await registerRoles(io, boot)
        }
      } catch { /* the turn goes on without Neyvia's extras */ }
    }
    await bindInboxTurn(makeIo($), e.turnId, e.text)
    await onTurnStart(makeIo($), e)
    return next(e)
  }).catch(($, e, next) => next(e))

  on('prompt.submit', async ($, e, next) => {
    const io = makeIo($)
    const notes: string[] = []
    const diff = await stateDiff(io)
    if (diff) notes.push(`Neyvia update: ${diff}`)
    const mail = await inboxNote(io, e.text, e.turnId)
    if (mail) notes.push(mail)
    const review = await mediaReviewNote(io).catch(() => null)
    if (review) notes.push(review)
    const playbook = await learnBegin(io, e as unknown as Loose).catch(() => null)
    if (playbook) notes.push(playbook)
    const submitted = await next(notes.length ? { ...e, context: [...(e.context ?? []), ...notes] } : e)
    await acknowledgeInbox(io, submitted as unknown as Loose).catch(() => null)
    return submitted
  }).catch(($, e, next) => next(e))

  // Neyvia's own tools: answered here, never reaching the engine.
  on('tool.call', { tool: /^mcp__neyvia__/ }, async ($, e, next) => {
    const served = await serveTool(makeIo($), e as unknown as Loose)
    noteTool(String(e.tool), (served as Loose | null)?.isError === true, true)
    return served ?? next(e)
  }).catch(($, e, next) => (next.called ? next(e) : bridgeFailed()))

  // Every other tool: refuse first, run, then observe. Edits fail closed if the guard itself fails.
  on('tool.call', async ($, e, next) => {
    const io = makeIo($)
    const refusal = await guardTool(io, e as unknown as Loose).catch(error => guardFailure(String(e.tool), error))
    if (refusal) return { deny: refusal }
    const began = Date.now()
    const reading = onRead(io, e as unknown as Loose)
    const ran = await next(e)
    const proving = afterChange(io, e as unknown as Loose, ran as unknown as Loose, Date.now() - began).catch(() => [] as string[])
    noteTool(String(e.tool), (ran as unknown as Loose).deny !== undefined || (ran as unknown as Loose).isError === true, false)
    await afterTool(io, e as unknown as Loose, ran as unknown as Loose).catch(() => undefined)
    await scheduleInbox(io, text => $.prompt.submit({ text }) as unknown as Promise<Loose>).catch(() => undefined)
    const notes = [...(await reading), ...(await proving)]
    return notes.length && ran.deny === undefined ? { ...ran, context: [...(ran.context ?? []), ...notes] } : ran
  }).catch(($, e, next) => {
    const refusal = guardFailure(String(e.tool))
    return refusal ? { deny: refusal } : next(e)
  })

  on('classic.UserPromptSubmit', async ($, e, next) => {
    notePermission(e.permission_mode)
    return next(e)
  }).catch(($, e, next) => next(e))

  on('tool.check', async ($, e, next) => askIfHeld(makeIo($), e, await next(e))).catch(($, e, next) => next(e))

  // The stop gate. A block is returned WITHOUT next, so Neyvia's settings Stop hook never sees the stop.
  on('classic.Stop', async ($, e, next) => {
    const block = await stopBlock(makeIo($), e)
    return block ? { block } : next(e)
  }).catch(($, e, next) => next(e))

  on('turn.complete', async ($, e, next) => {
    if (!e.agentId) {
      const io = makeIo($)
      await onTurnComplete(io, e as unknown as Loose)
      await learnFinish(io, e as unknown as Loose).catch(() => undefined)
      await completeInbox(io, e as unknown as Loose)
      await afterTurn(io)
      await scheduleInbox(io, text => $.prompt.submit({ text }) as unknown as Promise<Loose>)
      await afterTurnMediaReview(io).catch(() => undefined)
    }
    return next(e)
  }).catch(($, e, next) => next(e))

  on('agent.spawn', async ($, e, next) => {
    const why = spawnRefusal()
    return why ? { deny: why } : next(e)
  }).catch(($, e, next) => next(e))

  on('session.measure', async ($, e, next) => {
    await onMeasure(makeIo($), e as unknown as Loose)
    return next(e)
  }).catch(($, e, next) => next(e))

  on('session.end', async ($, e, next) => {
    stopInboxPolling()
    await onEnd(makeIo($), e.reason)
    return next(e)
  }).catch(($, e, next) => next(e))
}

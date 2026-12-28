// Local rules from the bootstrap: paths Neyvia keeps off limits, and files another agent is working in.
// Deny paths are local; edits inside a git repository acquire a server-side ownership claim, with the board file as
// the judge when the claim answers late. Paths use the resolved real path where the file exists, and on the spelling
// otherwise; a Bash/PowerShell command is checked as text: the full path anywhere in it, and each of its words with ~,
// $HOME, its own variables and an earlier cd filled in, also in code given to python or node. That stops careless reads,
// not a script that builds the path itself.
import { type Io, type Loose, MOD_PATH, asArray, request, runId } from './client'
import { isAdhoc, mod } from './session'

const WRITE_TOOLS = new Set(['Edit', 'Write', 'MultiEdit', 'NotebookEdit'])
const SHELL_TOOLS = new Set(['Bash', 'PowerShell'])

export const norm = (path: string): string => path.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()

// A rule is a folder or file (prefix on a path boundary) or a pattern with * and ?.
export function ruleHits(rule: string, path: string): boolean {
  const r = norm(rule)
  const p = norm(path)
  if (!r || !p) return false
  if (/[*?]/.test(r)) {
    const body = r.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*\*/g, '\u0000').replace(/\*/g, '[^/]*').replace(/\u0000/g, '.*').replace(/\?/g, '[^/]')
    return new RegExp('^' + body + '$').test(p)
  }
  return p === r || p.startsWith(r + '/')
}

function pathsOf(input: Loose): string[] {
  const out: string[] = []
  for (const key of ['file_path', 'notebook_path', 'path']) if (typeof input[key] === 'string' && input[key]) out.push(input[key] as string)
  return out
}

async function spellings(io: Io, path: string): Promise<string[]> {
  const found = new Set([path])
  try {
    const stat = (await io.stat(path)) as unknown as Loose
    if (typeof stat.realPath === 'string') found.add(stat.realPath)
  } catch {
    // The file may not exist yet (a Write): resolve its folder instead.
    const cut = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'))
    if (cut > 0) {
      try {
        const stat = (await io.stat(path.slice(0, cut))) as unknown as Loose
        if (typeof stat.realPath === 'string') found.add(stat.realPath.replace(/[\\/]+$/, '') + path.slice(cut))
      } catch { /* leave the spelling alone */ }
    }
  }
  return [...found]
}

// The home folder as a shell writes it: ~ at the start of a word outside quotes, a variable anywhere but in single quotes.
const HOME_NAMES = /\$\{home\}|\$home\b|\$\{env:(?:userprofile|home)\}|\$env:(?:userprofile|home)\b|%userprofile%|(?:%homedrive%)?%homepath%/g
const SHELLS = /^(?:(?:ba|z|da|k)?sh|eval|powershell|pwsh|cmd)$/
const CODE = /^(?:python[\d.]*|py|node|bun|deno|tsx|ruby|perl|php)$/
const RUNS_CODE = /\b(?:python[\d.]*|py|node|bun|deno|tsx|ruby|perl|php)\b/
const SPEAKS = /^(?:echo|printf)$/
const LOOKS = /^(?:ls|stat|test|\[|\[\[)$/ // they say whether a file is there, not what is in it
const CODE_HOME = /expanduser|homedir|path\.home|dir\.home|\bhome\b|userprofile/i
// ~/.ssh also holds what every remote command needs. With a short spelling only a private key that is read is refused.
const SSH_PROGRAMS = /^(?:ssh|sftp|ssh-add|ssh-keygen|ssh-copy-id|ssh-keyscan|git|cd|mkdir|chmod|touch)$/
const SSH_KEY_OPTION = /^(?:-[iFf]|--[\w-]*(?:key|identity)[\w-]*)$/
const SSH_PUBLIC = /(?:\.pub|\/config|\/known_hosts[^/]*|\/authorized_keys)$/

// {a,b} as the words it stands for.
function braces(word: string): string[] {
  const found = word[0] === "'" ? null : /(?<!\$)\{([^{}\s]*,[^{}\s]*)\}/.exec(word)
  if (!found || word.length > 1000) return [word]
  return (found[1] ?? '').split(',').slice(0, 20).flatMap(part => braces(word.slice(0, found.index) + part + word.slice(found.index + found[0].length))).slice(0, 100)
}

// The rule a path falls under; cat ~/.codex/* reaches every rule its pattern matches.
function ruleFor(rules: string[], path: string): string | undefined {
  const hit = rules.find(rule => ruleHits(rule, path))
  if (hit || !/[*?]/.test(path)) return hit
  const pattern = path.split('/').map(part => (/^[*?]/.test(part) ? '(?!\\.)' : '') + part.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*+/g, '[^/]*').replace(/\?/g, '[^/]')).join('/')
  const matches = new RegExp(`^${pattern}$`)
  return rules.find(rule => matches.test(norm(rule)))
}

// Code for python, node and the like: its texts that begin with ~, or that it puts behind the home folder.
function codeHit(rules: string[], code: string, home: string): string | null {
  const joined = code.replace(/\\(?=["'])/g, '').replace(/(["'])\s*[/,+]\s*(["'])/g, '/')
  for (const [, , literal] of joined.matchAll(/(["'])((?:(?!\1)[^\n]){1,300})\1/g)) {
    const text = (literal ?? '').replace(/\\/g, '/').replace(/\/{2,}/g, '/').toLowerCase()
    const path = /^~\//.test(text) ? home + text.slice(1) : CODE_HOME.test(code) ? `${home}/${text.replace(/^\//, '')}` : ''
    const hit = path && ruleFor(rules, path)
    if (hit && !SSH_PUBLIC.test(path)) return hit
  }
  return null
}

// The off-limits path a command's words lead to when it starts in `folder`, or null.
export function wordsHit(rules: string[], command: string, home: string, folder: string, depth = 0): string | null {
  let dir = norm(folder)
  const variables = new Map<string, string>()
  let inCode: string | null = null
  // Text for a file (cat > notes <<EOF) is not a path; text for a shell (bash <<EOF) is a command, and for python it is code.
  const text = command.replace(/^(.*)<<-?[ \t]*(['"]?)([\w.-]+)\2(.*)\n([\s\S]*?)\n[ \t]*\3(?=[\s)"'`]|$)/gm,
    (whole, before: string, _quote, _word, after: string, body: string) => {
      if (/\b(?:ba|z|da|k)?sh\b/.test(before + after)) return whole
      if (RUNS_CODE.test(before)) inCode ??= codeHit(rules, body, home)
      return before + after
    })
    // Comments (an apostrophe in one is no quote), a line that goes on, ${CODEX_HOME:-$HOME/.codex} and $($env:USERPROFILE).
    .replace(/(\\[\s\S]|"(?:[^"\\]|\\[\s\S])*"|'[^']*')|(^|\s)#[^\n]*/g, (all, kept: string | undefined, lead: string | undefined) => kept === '\\\n' ? ' ' : kept ?? lead ?? all)
    .replace(/\$\{\w+:?-((?:[^{}]|\$\{\w+\})*)\}/g, '$1').replace(/\$\((\$(?:env:)?\w+)\)/g, '$1')
  if (inCode) return inCode
  const fill = (word: string): string => {
    let path = word.replace(/\\/g, '/').toLowerCase()
    if (path[0] !== "'") {
      path = path.replace(/^((?:-{0,2}[\w-]+[=:])?@?)~(?=\/|$)/, (_all, lead: string) => lead + home).replace(HOME_NAMES, home)
      if (variables.size) path = path.replace(/\$\{?(?:env:)?(\w+)\}?/g, (all, name: string) => variables.get(name) ?? all)
    }
    return path.replace(/["']/g, '')
  }
  const resolve = (word: string): string => {
    let path = fill(word).replace(/^(?:-{0,2}[\w-]+=|-[\w-]+:)?@?/, '')
    if (/^[a-z]:/.test(home)) path = path.replace(/^\/([a-z])(?=\/)/, '$1:')
    if (!/^(?:[a-z]:)?\//.test(path)) path = dir ? `${dir}/${path}` : ''
    const parts: string[] = []
    for (const part of path.split('/')) if (part === '..') parts.pop(); else if (part && part !== '.') parts.push(part)
    return path && (/^[a-z]:/.test(path) ? '' : '/') + parts.join('/')
  }
  for (const [, inside] of depth < 4 ? text.matchAll(/\$\(([^()]+)\)/g) : []) { // "$(cat ~/...)" inside a quoted word
    const inner = wordsHit(rules, inside ?? '', home, dir, depth + 1)
    if (inner) return inner
  }
  for (const step of text.match(/(?:"[^"]*"|'[^']*'|[^;&|\n()`"'])+/g) ?? []) {
    let words = (step.match(/(?:"[^"]*"|'[^']*'|[^\s"'<>])+|[<>]+/g) ?? []).flatMap(braces)
    if (/^\$[\w:]+$/.test(words[0] ?? '') && words[1] === '=') words = [`${words[0]}=${words[2] ?? ''}`, ...words.slice(3)] // $p = "..."
    while (words[0] && /^(?:\$?(?:env:)?\w+=.*|export|local|declare|readonly|sudo|env|command|time|then|do|else|if|while|until|!|\{|\$)$/is.test(words[0])) {
      const set = /^\$?(?:env:)?(\w+)=(.*)$/is.exec(words.shift() ?? '')
      if (set) variables.set((set[1] ?? '').toLowerCase(), fill(set[2] ?? ''))
    }
    const program = (words[0] ?? '').replace(/["'\\]/g, '').replace(/^.*\//, '').replace(/\.exe$/i, '').toLowerCase()
    if (SPEAKS.test(program) || LOOKS.test(program)) continue
    if (program === 'join-path') words = [words[0] ?? '', words.slice(1).filter(word => !/^-/.test(word)).join('/')]
    if (program === 'for' && words[2] === 'in') variables.set((words[1] ?? '').toLowerCase(), fill(words[3] ?? ''))
    for (const [at, word] of words.entries()) {
      if (/\s/.test(word) && SHELLS.test(program) && depth < 4) {
        const inner = wordsHit(rules, word.replace(/^["']|["']$/g, ''), home, dir, depth + 1)
        if (inner) return inner
      }
      if (CODE.test(program) && /[\s(]/.test(word)) {
        const inner = codeHit(rules, word.replace(/^(-\w+)?(["'])([\s\S]*)\2$/, '$3'), home)
        if (inner) return inner
      }
      const path = resolve(word)
      const hit = path && ruleFor(rules, path)
      const ssh = hit && /\/\.ssh$/.test(norm(hit)) && words[at - 1] !== '<' && (SSH_PROGRAMS.test(program) || SSH_KEY_OPTION.test(words[at - 1] ?? '') || /^--[\w-]*key[\w-]*=/.test(word))
      if (hit && !ssh && !(/\/\.ssh$/.test(norm(hit)) && SSH_PUBLIC.test(path))) return hit
    }
    if (/^(?:cd|pushd|set-location|sl|chdir)$/.test(program)) dir = resolve(words.slice(1).find(word => !/^-/.test(word)) ?? '~')
  }
  return null
}

const homeOf = async (io: Io): Promise<string> => norm((await io.env('USERPROFILE').catch(() => '')) || (await io.env('HOME').catch(() => '')) || '')

export async function judgePaths(io: Io, tool: string, input: Loose): Promise<string | null> {
  const rules = mod.boot?.denyPaths ?? []
  if (!rules.length) return null
  if (SHELL_TOOLS.has(tool)) {
    const command = norm(String(input.command || ''))
    const hit = rules.find(rule => norm(rule) && command.includes(norm(rule))) ?? wordsHit(rules, String(input.command || ''), await homeOf(io), mod.cwd)
    if (hit) return `Neyvia keeps ${hit} off limits here.`
  }
  for (const named of pathsOf(input)) {
    const path = /^~(?=[\\/]|$)/.test(named) ? (await homeOf(io)) + named.slice(1) : named
    for (const spelling of await spellings(io, path)) {
      const hit = rules.find(rule => ruleHits(rule, spelling))
      if (hit) return `Neyvia keeps ${hit} off limits here.`
    }
  }
  return null
}

// Another agent holds the file: { holder } or null. Own claims (holder names this session) never block.
export async function heldBy(io: Io, tool: string, input: Loose): Promise<{ path: string; holder: string } | null> {
  const claims = mod.boot?.claims ?? []
  if (!claims.length || !WRITE_TOOLS.has(tool)) return null
  for (const path of pathsOf(input)) {
    for (const spelling of await spellings(io, path)) {
      const claim = claims.find(row => ruleHits(row.path, spelling) && !(mod.session && row.holder.includes(mod.session)))
      if (claim) return { path, holder: claim.holder }
    }
  }
  return null
}

const heldMessage = (held: { path: string; holder: string }): string =>
  `${held.path} is held by ${held.holder}. Use the neyvia activity tool to see what they are doing, or the neyvia message tool to ask.`

// Ownership is for shared source. A target outside every git repository and worktree (scratch, %TEMP%, a session
// scratchpad, ~/.claude plans) needs no claim (4 Dec: scratch writes were refused). The repository comes from the
// target's own path, never from the session's working folder, so a shell whose folder reset elsewhere changes nothing.
const repoMemo = new Map<string, string | null>()
const ABSOLUTE = /^([A-Za-z]:[\\/]|[\\/])/
export async function repoOf(io: Io, path: string): Promise<string | null> {
  let dir = path.replace(/\\/g, '/').replace(/\/+$/, '')
  dir = dir.slice(0, Math.max(dir.lastIndexOf('/'), 0))
  const seen: string[] = []
  let found: string | null = null
  for (let depth = 0; dir && depth < 64; depth++) {
    const key = dir.toLowerCase()
    if (repoMemo.has(key)) { found = repoMemo.get(key) ?? null; break }
    seen.push(key)
    if (await io.exists(`${dir}/.git`).catch(() => false)) { found = dir; break }
    const cut = dir.lastIndexOf('/')
    if (cut <= 0) break
    dir = dir.slice(0, cut)
  }
  for (const key of seen) repoMemo.set(key, found)
  return found
}

// Board claims and targets compared the way the board compares them: resolved, case-folded, one a folder of the other.
const canon = (path: string, root: string): string => {
  const spelled = path.replace(/\\/g, '/').replace(/\/\*$/, '').replace(/\/+$/, '')
  return (ABSOLUTE.test(spelled) || !root ? spelled : `${root.replace(/\\/g, '/').replace(/\/+$/, '')}/${spelled.replace(/^\.\//, '')}`).toLowerCase()
}
const nested = (a: string, b: string): boolean => a === b || a.startsWith(b + '/') || b.startsWith(a + '/')

// One owner, as the board counts it: this chat under its raw or canonical id, or this Neyvia run under another chat id.
function ownRow(row: Loose, run: string): boolean {
  const chat = String(row.chat || '')
  const session = mod.session
  const sameChat = Boolean(chat && session && (chat === session || chat.endsWith(':' + session) || session.endsWith(':' + chat)))
  return sameChat || Boolean(run && run !== 'adhoc' && row.runId === run)
}

const describeHolder = (row: Loose, files: string[]): string => {
  const since = String(row.since || '')
  const chat = row.chat ? String(row.chat) : ''
  return `${files.join(', ')} is held by ${String(row.agent || 'an agent')}${chat ? ` in chat ${chat}` : ''} since ${since.slice(11, 16) || '?'} UTC, `
    + `claim ${String(row.id)}: "${String(row.intent || '').slice(0, 120)}". Ask the holder with neyvia.message${chat ? ` to=${chat}` : ''}; `
    + `if that chat has finished, free the files with neyvia.work.release id=${String(row.id)}.`
}

export const CLAIM_MS = 5000
const RECENT_MS = 10 * 60 * 1000
const granted = new Map<string, number>()

// The claim did not land in time or the service could not place it: the board file (the same one neyvia.work.list
// reads) decides. No other owner on the files: the write goes through, since a late claim lands as this chat's own
// (4 Dec: claims answered in 9-33 s against a 2 s timer and every write was refused for an hour while the board
// showed this chat's claim). Another owner: refused, naming the holder.
async function fromBoard(io: Io, files: string[], why: string, run: string): Promise<string | null> {
  const recent = files.every(file => Date.now() - (granted.get(canon(file, '')) ?? 0) < RECENT_MS)
  const board = mod.boot?.board
  let rows: Loose[] | null = null
  let unread = 'this Neyvia names no board file'
  if (board) {
    try {
      rows = asArray((JSON.parse(await io.readText(board)) as Loose).claims)
    } catch (error) {
      unread = `the board file ${board} could not be read (${String(error).slice(0, 120)})`
    }
  }
  if (rows === null) {
    if (recent) return null
    return `${why}, and ${unread}, so who owns ${files.join(', ')} is unknown; nothing was changed. Retry in a moment; neyvia.work.list shows the board.`
  }
  const root = mod.boot?.boardRoot ?? ''
  const targets: string[] = []
  for (const file of files) for (const spelling of await spellings(io, file)) targets.push(canon(spelling, root))
  const held: string[] = []
  for (const row of rows) {
    if (ownRow(row, run)) continue
    const overlap = (Array.isArray(row.files) ? row.files.map(String) : []).filter(path => targets.some(target => nested(canon(path, root), target)))
    if (overlap.length) held.push(describeHolder(row, overlap))
  }
  if (held.length) return `File ownership conflict; no write allowed (${why}; read from the board file). ${held.join(' ')}`
  Promise.resolve(io.log(`neyvia: ${why}; the board shows no other owner of ${files.join(', ')}, so the write goes through`)).catch(() => undefined)
  return null
}

// The refusal for a tool call, or null to let it through. Called from the one tool.call hook in register.ts.
export async function guardTool(io: Io, e: Loose): Promise<string | null> {
  const tool = String(e.tool)
  const input = (e.input ?? e) as Loose
  const denied = await judgePaths(io, tool, input)
  if (denied) return denied
  if (!WRITE_TOOLS.has(tool)) return null
  const named = pathsOf(input)
  if (!named.length) return 'Neyvia could not identify the write target; no file was changed.'
  // Neyvia never answered this session (no bootstrap): it coordinates nothing here, so it blocks nothing.
  if (!mod.boot) return null
  const files: string[] = []
  for (const file of named) if (!ABSOLUTE.test(file) || (await repoOf(io, file)) !== null) files.push(file)
  if (!files.length) return null
  const run = await runId(io)
  const answer = await request(io, 'POST', `${MOD_PATH}/tool`, {
    body: { session: mod.session, run, tool: 'neyvia.work.claim',
      // Same identity as report.ts claimEdited and the Claude Code pack (CLAUDE_CODE_SESSION_ID): the board excuses
      // a holder by chat, so every claim this chat makes counts as its own.
      args: { files, intent: 'Edit files for this turn', agent: 'Claude Code', chat: mod.session, app: 'claude-code' } },
    event: 'tool.claim',
    timeoutMs: CLAIM_MS,
  })
  const json = answer?.json ?? null
  if (answer && answer.status < 400 && json?.ok === true) {
    for (const file of files) granted.set(canon(file, ''), Date.now())
    return null
  }
  const error = String(json?.error || '')
  if (json?.conflict === true || error.startsWith('File ownership conflict')) return error
  const why = answer === null
    ? `Neyvia's work board did not answer the claim within ${CLAIM_MS / 1000} s`
    : `the claim service answered ${answer.status}${error || json?.status ? `: ${error || String(json?.status)}` : ''}`
  return fromBoard(io, files, why.slice(0, 400), run)
}

// In a person's own interactive session a held file is a question, not a wall.
export async function askIfHeld<V extends { decision: string; reason?: string }>(io: Io, e: { tool: string; input?: unknown }, verdict: V): Promise<V> {
  if (!isAdhoc() || verdict.decision === 'deny') return verdict
  const held = await heldBy(io, String(e.tool), (e.input ?? {}) as Loose)
  return held ? { ...verdict, decision: 'ask', reason: heldMessage(held) } : verdict
}

// Edits cannot pass through when the guard itself fails; the refusal says why.
export const guardFailure = (tool: string, error?: unknown): string | null => WRITE_TOOLS.has(tool)
  ? `Neyvia's edit guard failed before it could check file ownership${error ? ` (${String(error).slice(0, 200)})` : ''}; nothing was changed. Retry the edit; neyvia.work.list shows the board.` : null

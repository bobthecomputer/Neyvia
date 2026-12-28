// Runs inside the checked program's own Node process (neyvia.prove passes it with --require). It always writes down what
// the program does outside its copy (outside.cjs). When asked it also wraps what the changed files export and writes down
// what each call was given and gave back; that part needs Node 22.15 or later, for module.registerHooks. Nothing is
// printed, and any trouble here leaves the program running as it was.
'use strict'
const fs = require('node:fs')
const path = require('node:path')
const nodeModule = require('node:module')
const { fileURLToPath } = require('node:url')
const { performance } = require('node:perf_hooks')

const SECRET = /pass(?:word|wd|phrase)|secret|token|api_?key|authorization|credential|cookie|private_?key/i
const MARK = 'neyvia-prove'
const KEY = Symbol.for('neyvia.prove')

function short(value, depth = 0) {
  if (value === null || value === undefined || typeof value === 'number' || typeof value === 'boolean') return Object.is(value, -0) ? '-0' : String(value)
  if (typeof value === 'bigint') return `${value}n`
  if (typeof value === 'string') return JSON.stringify(value.length > 120 ? `${value.slice(0, 120)}...(${value.length} characters)` : value)
  if (typeof value === 'symbol') return value.toString()
  if (typeof value === 'function') return value.name || 'function'
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? 'Invalid Date' : `Date(${value.toISOString()})`
  if (value instanceof RegExp) return String(value)
  if (value instanceof Error) return `${value.name}: ${String(value.message).slice(0, 200)}`
  if (typeof value.then === 'function') return 'Promise'
  if (ArrayBuffer.isView(value) && !(value instanceof DataView)) return `${value.constructor.name}(${value.length})`
  if (depth >= 3) return Array.isArray(value) ? `[...${value.length} items]` : '{...}'
  const list = (rows, total) => rows.join(', ') + (total > rows.length ? `, ...(${total})` : '')
  if (Array.isArray(value)) return `[${list(value.slice(0, 12).map(row => short(row, depth + 1)), value.length)}]`
  if (value instanceof Set) return `Set{${list([...value].slice(0, 12).map(row => short(row, depth + 1)), value.size)}}`
  if (value instanceof Map) return `Map{${list([...value].slice(0, 12).map(([key, row]) => `${short(key, depth + 1)}: ${SECRET.test(String(key)) ? '[hidden]' : short(row, depth + 1)}`), value.size)}}`
  const keys = Object.keys(value)
  const rows = keys.slice(0, 12).map(key => {
    const own = Object.getOwnPropertyDescriptor(value, key)
    return `${key}: ${SECRET.test(key) ? '[hidden]' : own && own.get ? '[computed]' : short(value[key], depth + 1)}`
  })
  const name = value.constructor && value.constructor !== Object ? `${value.constructor.name} ` : ''
  return `${name}{${list(rows, keys.length)}}`
}
const safe = value => { try { return short(value) } catch { return `<${typeof value}>` } }

function begin(config) {
  const fold = name => (process.platform === 'win32' ? path.resolve(name).toLowerCase() : path.resolve(name))
  const files = new Map((config.files || []).map(name => [fold(path.join(config.root, name)), name]))
  const out = fs.openSync(path.join(config.out, `${process.pid}-${Math.random().toString(36).slice(2, 8)}.jsonl`), 'a')
  const write = row => { try { fs.writeSync(out, `${JSON.stringify(row)}\n`) } catch { /* the program matters more */ } }
  const limit = config.limit || 400
  const counts = new Map()
  const stack = []
  let order = 0

  function call(file, name, fn, self, args) {
    const key = `${file}\n${name}`
    const seen = (counts.get(key) || 0) + 1
    counts.set(key, seen)
    if (seen > limit) return Reflect.apply(fn, self, args)
    const row = { k: 'call', n: ++order, up: stack.at(-1) || 0, f: file, q: name, given: [...args].map((value, index) => [String(index), safe(value)]), yields: [], changed: [] }
    const at = performance.now()
    const end = (how, value) => {
      const changed = [...args].flatMap((item, index) => (item && typeof item === 'object' && safe(item) !== row.given[index][1] ? [[String(index), safe(item)]] : []))
      write({ ...row, how, value: safe(value), changed, ms: Math.round((performance.now() - at) * 1000) / 1000 })
    }
    stack.push(row.n)
    let value
    try {
      value = Reflect.apply(fn, self, args)
    } catch (error) {
      end('raised', error)
      throw error
    } finally {
      stack.pop()
    }
    if (value && typeof value === 'object' && typeof value.then === 'function') value.then(done => end('returned', done), error => end('raised', error))
    else end('returned', value)
    return value
  }
  const isClass = fn => typeof fn === 'function' && /^class[\s{]/.test(Function.prototype.toString.call(fn))
  function methods(type, file) {
    for (const target of [type.prototype, type]) {
      for (const name of Object.getOwnPropertyNames(target)) {
        const own = Object.getOwnPropertyDescriptor(target, name)
        if (name === 'constructor' || !own.writable || typeof own.value !== 'function' || isClass(own.value)) continue
        const original = own.value
        Object.defineProperty(target, name, { ...own, value: { [name](...args) { return call(file, `${type.name}.${name}`, original, this, args) } }[name] })
      }
    }
  }
  function wrap(fn, name, file) {
    if (typeof fn !== 'function') return fn
    if (isClass(fn)) { methods(fn, file); return fn }
    return new Proxy(fn, { apply: (target, self, args) => call(file, name, target, self, args) })
  }
  function all(exported, file) {
    if (typeof exported === 'function') return wrap(exported, exported.name || 'module.exports', file)
    if (!exported || typeof exported !== 'object') return exported
    for (const name of Object.keys(exported)) {
      const own = Object.getOwnPropertyDescriptor(exported, name)
      if (own.writable && typeof own.value === 'function') exported[name] = wrap(own.value, name, file)
    }
    return exported
  }
  function classes(space, file) { for (const name of Object.keys(space)) if (isClass(space[name])) methods(space[name], file) }
  globalThis[KEY] = { call, wrap, all, classes }

  // A module cannot be changed from outside, so the changed file is served as a small front that passes everything on
  // and stands before its exported functions. The wrappers are function declarations, so circular imports still work.
  function front(url, source, file) {
    const real = JSON.stringify(`${url}${url.includes('?') ? '&' : '?'}${MARK}`)
    const declared = new Set([...source.matchAll(/(?:^|[\n;}])\s*(?:export\s+)?(?:async\s+)?function\s*\*?\s+([\w$]+)/g)].map(row => row[1]))
    for (const row of source.matchAll(/(?:^|[\n;}])\s*(?:export\s+)?(?:const|let|var)\s+([\w$]+)\s*(?::[^=\n]+)?=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*(?::[^=\n]+)?=>|[\w$]+\s*=>)/g)) declared.add(row[1])
    const exported = new Map()
    for (const row of source.matchAll(/(?:^|[\n;}])\s*export\s+(?:async\s+)?(?:function\s*\*?|const|let|var)\s+([\w$]+)/g)) if (declared.has(row[1])) exported.set(row[1], row[1])
    for (const row of source.matchAll(/(?:^|[\n;}])\s*export\s*\{([^}]*)\}(?!\s*from)/g)) {
      for (const part of row[1].split(',')) {
        const [own, as = own] = part.trim().split(/\s+as\s+/)
        if (declared.has(own) && as !== 'default') exported.set(as, own)
      }
    }
    const at = JSON.stringify(file)
    const lines = [`import * as real from ${real}`, `const tool = globalThis[Symbol.for('neyvia.prove')]`, `export * from ${real}`]
    for (const name of exported.keys()) lines.push(`export function ${name}(...args) { return globalThis[Symbol.for('neyvia.prove')].call(${at}, ${JSON.stringify(name)}, real.${name}, this, args) }`)
    if (/(?:^|[\n;}])\s*export\s+default\b|\bas\s+default\b/.test(source)) lines.push(`export default tool.wrap(real.default, 'default', ${at})`)
    lines.push(`tool.classes(real, ${at})`)
    return lines.join('\n')
  }
  nodeModule.registerHooks({
    load(url, context, next) {
      const found = next(url, context)
      if (!url.startsWith('file:')) return found
      const query = url.split('?')[1] || ''
      const full = fileURLToPath(url.split('?')[0])
      const file = query.split('&').includes(MARK) ? null : files.get(fold(full))
      if (!file) return found
      write({ k: 'loaded', f: file })
      const format = String(found.format || '')
      if (format.startsWith('module')) return { format: 'module', source: front(url, fs.readFileSync(full, 'utf8'), file), shortCircuit: true }
      if (format.startsWith('commonjs')) {
        const source = found.source == null ? fs.readFileSync(full, 'utf8') : String(found.source)
        return { ...found, source: `${source}\n;module.exports = globalThis[Symbol.for('neyvia.prove')].all(module.exports, ${JSON.stringify(file)});`, shortCircuit: true }
      }
      return found
    },
  })
}

try {
  const at = process.env.NEYVIA_PROVE_PROBE
  if (at) {
    const config = JSON.parse(fs.readFileSync(at, 'utf8'))
    require('./outside.cjs')(config)
    if (nodeModule.registerHooks && config.calls && (config.files || []).some(name => /\.[cm]?[jt]s$/.test(name))) begin(config)
  }
} catch { /* the program runs as it would have */ }

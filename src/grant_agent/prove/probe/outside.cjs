// Says when this program reaches outside its copy (neyvia.prove): a connection that leaves this PC, or a write
// elsewhere. Each is written down once in <process>.outside; that file being there also says this program is watched.
// With `stay` it is refused, in the way a missing network or a folder without rights would refuse it.
'use strict'
const fs = require('node:fs')
const path = require('node:path')
const { fileURLToPath } = require('node:url')

// Which arguments name what is written. `open` counts only when its flags ask to write.
const WRITES = {
  open: [0], writeFile: [0], appendFile: [0], truncate: [0], mkdir: [0], mkdtemp: [0], rm: [0], rmdir: [0], unlink: [0], chmod: [0], utimes: [0],
  lutimes: [0], rename: [0, 1], copyFile: [1], cp: [1], symlink: [1], link: [1],
}
const { O_WRONLY, O_RDWR, O_APPEND, O_CREAT, O_TRUNC } = fs.constants
const asksToWrite = flags => (typeof flags === 'number' ? (flags & (O_WRONLY | O_RDWR | O_APPEND | O_CREAT | O_TRUNC)) !== 0 : typeof flags === 'string' && /[wa+]/.test(flags))

const stays = host => {
  const name = String(host ?? '').replace(/^\[|\]$/g, '').toLowerCase().split('%')[0].replace(/\.$/, '')
  return ['', 'localhost', '0.0.0.0', '::', '::1'].includes(name) || /^(?:127\.|::ffff:127\.)|\.localhost$/.test(name)
}

module.exports = function begin(config) {
  const { appendFileSync, existsSync, realpathSync } = fs
  const fold = name => (process.platform === 'win32' ? name.toLowerCase() : name)
  const area = fold(path.resolve(config.area)) + path.sep
  const realArea = fold(realpathSync(config.area)) + path.sep
  const out = path.join(config.out, `${process.pid}.outside`)
  const said = new Set()
  const folders = new Map()
  const tell = (kind, what) => {
    const row = JSON.stringify([kind, what])
    if (said.has(row) || said.size >= 40) return
    said.add(row)
    try { appendFileSync(out, `${row}\n`) } catch { /* the program matters more */ }
  }
  const refusal = (code, text, more) => Object.assign(new Error(`${code}: Neyvia keeps this run ${text}`), { code, ...more })

  // -- files
  function name(target) {
    if (typeof target === 'string') return target
    if (target instanceof URL) return fileURLToPath(target)
    return Buffer.isBuffer(target) ? target.toString() : null  // a number is a file that is open already
  }
  function real(folder) {
    for (let at = folder; ; at = path.dirname(at)) {
      try { return fold(realpathSync(at)) + path.sep } catch { if (at === path.dirname(at)) return '' }
    }
  }
  function inside(target) {
    const text = name(target)
    if (text === null || /^(?:nul|con)$|^[\\/]{2}[.?][\\/]pipe[\\/]|^\\\\\.\\|^\/dev\//i.test(text)) return true
    const full = path.resolve(text.replace(/^\\\\\?\\/, ''))
    const folder = path.dirname(full)
    if (!folders.has(folder)) folders.set(folder, (fold(folder) + path.sep).startsWith(area) && real(folder).startsWith(realArea))
    return folders.get(folder) || fold(full) + path.sep === area
  }
  function wrote(kind, args) {
    if (kind === 'open' && !asksToWrite(args[1])) return null
    for (const index of WRITES[kind]) {
      if (inside(args[index])) continue
      const full = path.resolve(name(args[index]))
      const there = existsSync(full)
      if (kind === 'mkdir' ? there : /^(?:rm|rmdir|unlink)$/.test(kind) && !there) continue  // already so
      tell('file', full)
      if (config.stay) return refusal('EACCES', 'inside its copy', { syscall: kind, path: full })
    }
    return null
  }
  function guard(target, key, kind, refuse) {
    const own = target[key]
    if (typeof own !== 'function') return
    const front = function (...args) {
      const error = wrote(kind, args)
      return error ? refuse(error, args) : Reflect.apply(own, this, args)
    }
    Object.defineProperties(front, Object.getOwnPropertyDescriptors(own))
    target[key] = front
  }
  for (const kind of Object.keys(WRITES)) {
    guard(fs, `${kind}Sync`, kind, error => { throw error })
    guard(fs.promises, kind, kind, error => Promise.reject(error))
    guard(fs, kind, kind, (error, args) => {
      const done = args.at(-1)
      if (typeof done !== 'function') throw error
      process.nextTick(done, error)
    })
  }

  // -- connections
  const net = require('node:net')
  const dns = require('node:dns')
  const dgram = require('node:dgram')
  const own = require('node:os').hostname().toLowerCase()
  const noNetwork = host => refusal('ECONNREFUSED', 'on this PC', { syscall: 'connect', address: String(host) })
  const connect = net.Socket.prototype.connect
  net.Socket.prototype.connect = function (...args) {
    const first = Array.isArray(args[0]) ? args[0][0] : args[0]
    const options = first && typeof first === 'object' ? first : { port: first, host: typeof args[1] === 'string' ? args[1] : undefined }
    if (!options.path && (config.live || []).includes(Number(options.port))) {  // the open Neyvia: never, also when asked
      tell('live', String(options.port))
      process.nextTick(() => this.destroy(noNetwork(options.host || 'localhost')))
      return this
    }
    if (options.path || (typeof first === 'string' && Number.isNaN(Number(first))) || stays(options.host)) return Reflect.apply(connect, this, args)
    tell('host', net.isIP(options.host) ? `${options.host}:${options.port}` : String(options.host))
    if (!config.stay) return Reflect.apply(connect, this, args)
    process.nextTick(() => this.destroy(noNetwork(options.host)))
    return this
  }
  function asks(target, key, refuse) {
    const real = target[key]
    if (typeof real !== 'function') return
    const front = function (host, ...rest) {
      if (stays(host) || String(host).toLowerCase() === own || net.isIP(String(host))) return Reflect.apply(real, this, [host, ...rest])
      tell('host', String(host))
      return config.stay ? refuse(Object.assign(noNetwork(host), { code: 'ENOTFOUND', syscall: 'getaddrinfo', hostname: String(host) }), rest) : Reflect.apply(real, this, [host, ...rest])
    }
    Object.defineProperties(front, Object.getOwnPropertyDescriptors(real))
    target[key] = front
  }
  const later = (error, args) => { if (typeof args.at(-1) === 'function') process.nextTick(args.at(-1), error) }
  const askers = target => Object.getOwnPropertyNames(target).filter(key => /^(?:lookup$|resolve)/.test(key))
  for (const target of [dns, dns.Resolver.prototype, Object.getPrototypeOf(dns.Resolver.prototype)]) for (const key of askers(target)) asks(target, key, later)
  for (const target of [dns.promises, dns.promises.Resolver.prototype]) for (const key of askers(target)) asks(target, key, error => Promise.reject(error))
  for (const key of ['send', 'connect']) {
    const real = dgram.Socket.prototype[key]
    dgram.Socket.prototype[key] = function (...args) {
      const host = args.slice(1).find(arg => typeof arg === 'string')
      if (stays(host)) return Reflect.apply(real, this, args)
      tell('host', host)
      return config.stay ? later(noNetwork(host), args) : Reflect.apply(real, this, args)
    }
  }
  require('node:module').syncBuiltinESMExports()
  appendFileSync(out, '')
}

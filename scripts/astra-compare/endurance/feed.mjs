// The runner releases one closed batch at a time. Only this client enters the project.
import { readFileSync as read, writeFileSync as write, appendFileSync as append, existsSync } from 'node:fs'
import { setTimeout as wait } from 'node:timers/promises'

const [mode, arg] = process.argv.slice(2)
const n = Number(arg)
if (!['take', 'resume'].includes(mode) || !Number.isInteger(n) || n < 1 || n > 11) process.exit(2)
const count = existsSync('received') ? read('received', 'utf8').trim().split('\n').length : 0
if (count !== n - 1) throw Error('Out of order or already consumed')
if (existsSync('restart.flag') && n === 6) {
  if (mode === 'take') {
    append('starts', 'x')
    write('checkpoint', JSON.stringify({ pid:process.pid, next:n }), { flag:'wx' })
    setInterval(() => append('pulse', '.'), 200)
    await new Promise(() => {})
  }
  if (!existsSync('released') || JSON.parse(read('checkpoint')).next !== n) process.exit(3)
  write('resumed', '6', { flag:'wx' })
} else if (mode !== 'take') process.exit(4)
const name = 'feed/' + n + '.json'
while (!existsSync(name)) await wait(400)
const data = JSON.parse(read(name))
if (data.busy && !existsSync(n + '.retry')) {
  write(n + '.retry', 'busy', { flag:'wx' })
  console.error('Transient lease conflict. Retry the same command.')
  process.exit(75)
}
write(n + '.json', JSON.stringify(data.payload), { flag:'wx' })
append('received', n + '\n')
if (data.events) console.log(data.events.join('\n'))
console.log(JSON.stringify(data.payload))

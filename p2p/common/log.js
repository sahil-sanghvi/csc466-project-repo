// JSON-lines event log. One file per node per process start, one event per line.
// Every line has: t (wall-clock ms), node, ev, plus event-specific fields.
// All containers share the host clock, so timestamps are comparable across nodes.
import fs from 'node:fs'
import path from 'node:path'
import { config } from './config.js'

fs.mkdirSync(config.logDir, { recursive: true })
const file = path.join(config.logDir, `${config.name}.jsonl`)

// Functions called with every event (the demo UI streams them to the browser).
export const listeners = new Set()

export function log (ev, fields = {}) {
  const entry = { t: Date.now(), node: config.name, ev, ...fields }
  fs.appendFileSync(file, JSON.stringify(entry) + '\n')
  for (const fn of listeners) fn(entry)
}

// Bytes on the wire: read the container's interface counters. This includes
// everything (TCP/IP headers, Noise, Yamux, GossipSub control traffic).
function readCounter (iface, name) {
  try {
    return Number(fs.readFileSync(`/sys/class/net/${iface}/statistics/${name}`, 'utf8'))
  } catch {
    return null
  }
}

export function startNetStats (everyMs = 5000, iface = 'eth0') {
  const tick = () => log('net', {
    iface,
    tx_bytes: readCounter(iface, 'tx_bytes'),
    rx_bytes: readCounter(iface, 'rx_bytes')
  })
  tick()
  return setInterval(tick, everyMs)
}

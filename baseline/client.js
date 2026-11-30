// Client-server baseline: a client that runs the exact same workload as the
// P2P peer (same seed -> same messages, recipients and send times, same
// location path) but sends everything through the central server.
//   - messages are E2E-encrypted with the same tweetnacl box scheme
//   - if the server is unreachable, messages wait in a local outbox
//     (persisted) and are sent after reconnecting
import fs from 'node:fs'
import path from 'node:path'
import WebSocket from 'ws'
import { config, peerNames } from '../p2p/common/config.js'
import { log, startNetStats } from '../p2p/common/log.js'
import { boxKeyPair, groupKey, sealFor, openFrom, sealGroup, openGroup, rotatingId } from '../p2p/common/crypto.js'
import { sendSchedule, runSchedule, msgId, positionAt, prng } from '../p2p/common/workload.js'

const boxPub = Object.fromEntries(peerNames().map((n) => [n, boxKeyPair(n).publicKey]))
const myBox = boxKeyPair(config.name)
const gKey = groupKey(config.group)

fs.mkdirSync(config.dataDir, { recursive: true })
const outboxFile = path.join(config.dataDir, `${config.name}-outbox.json`)
const outbox = new Map(fs.existsSync(outboxFile) ? JSON.parse(fs.readFileSync(outboxFile, 'utf8')) : [])
const saveOutbox = () => fs.writeFileSync(outboxFile, JSON.stringify([...outbox]))
const seen = new Set()

let ws = null
function connect () {
  const sock = new WebSocket(`${config.server}?name=${config.name}`, { handshakeTimeout: config.dialTimeoutMs })
  sock.on('open', () => {
    ws = sock
    log('server_connect', { outbox: outbox.size })
    for (const env of outbox.values()) sock.send(JSON.stringify({ type: 'msg', env }))
  })
  sock.on('message', (raw) => onFrame(JSON.parse(raw), raw.length))
  // Heartbeat: ping every 5 s; if no pong for 10 s the connection is dead (e.g.
  // a partition silently drops packets), so drop it and reconnect.
  let lastPong = Date.now()
  sock.on('pong', () => { lastPong = Date.now() })
  const hb = setInterval(() => {
    if (Date.now() - lastPong > 10000) { log('heartbeat_timeout', {}); sock.terminate(); return }
    if (sock.readyState === WebSocket.OPEN) sock.ping()
  }, 5000)
  sock.on('close', () => clearInterval(hb))
  sock.on('close', () => {
    if (ws === sock) { ws = null; log('server_disconnect', {}) }
    setTimeout(connect, 1000)
  })
  sock.on('error', () => {}) // 'close' follows and schedules the reconnect
}

function onFrame (frame, bytes) {
  if (frame.type === 'accepted') {
    // The server now holds the message; it is no longer my job.
    if (outbox.delete(frame.id)) saveOutbox()
    log('send_ok', { id: frame.id })
  } else if (frame.type === 'msg') {
    const env = frame.env
    ws?.send(JSON.stringify({ type: 'ack', id: env.id }))
    const text = openFrom(env.sealed, boxPub[env.from], myBox.secretKey)
    if (text === null) return log('recv_error', { id: env.id, err: 'decrypt failed' })
    if (seen.has(env.id)) return log('dup', { id: env.id, from: env.from, via: 'server' })
    seen.add(env.id)
    log('deliver', { id: env.id, from: env.from, sent_at: env.sent_at, latency_ms: Date.now() - env.sent_at, via: 'server', bytes })
  } else if (frame.type === 'loc') {
    const tr = Date.now()
    const inner = openGroup(frame.sealed, gKey)
    if (!inner || inner.name === config.name) return
    log('loc_recv', { from: inner.name, rid: frame.rid, seq: inner.seq, ts: inner.ts, staleness_ms: tr - inner.ts, bytes })
  }
}

function sendMessage ({ to, seq }) {
  const id = msgId(config.name, seq)
  const sealed = sealFor(`hello ${to}, this is ${config.name} #${seq}`, boxPub[to], myBox.secretKey)
  const env = { id, from: config.name, to, sent_at: Date.now(), sealed }
  log('send', { id, to, payload_bytes: JSON.stringify(env).length })
  outbox.set(id, env) // removed when the server says 'accepted'
  saveOutbox()
  if (ws) ws.send(JSON.stringify({ type: 'msg', env }))
  else log('direct_fail', { id, to, err: 'server unreachable' })
}

// Resend anything the server has not accepted yet (e.g. lost while it was down).
setInterval(() => {
  if (!ws) return
  for (const env of outbox.values()) if (Date.now() - env.sent_at > config.retryMs) ws.send(JSON.stringify({ type: 'msg', env }))
}, config.retryMs)

let locSeq = 0
function publishLocation () {
  const ts = Date.now()
  const rid = rotatingId(gKey, config.name, ts, config.rotateS)
  const data = JSON.stringify({ type: 'loc', rid, sealed: sealGroup({ name: config.name, seq: locSeq, ts, ...positionAt(ts) }, gKey) })
  if (ws) ws.send(data)
  log('loc_pub', { seq: locSeq++, ts, rid, bytes: data.length, mesh_peers: ws ? 1 : 0 })
}

connect()
startNetStats(5000)
const rand = prng(config.seed * 31 + config.index + Date.now())
setTimeout(() => {
  publishLocation()
  setInterval(publishLocation, config.locIntervalMs)
}, Math.floor(rand() * config.locIntervalMs))
runSchedule(sendSchedule(), sendMessage)

process.on('SIGTERM', () => { log('stop', { outbox: outbox.size }); saveOutbox(); process.exit(0) })

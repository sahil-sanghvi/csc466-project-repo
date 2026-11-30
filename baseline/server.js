// Client-server baseline: a WebSocket relay server.
//   - relays E2E-encrypted direct messages (it cannot read them)
//   - queues messages for offline clients and pushes them on reconnect
//     (its own store-and-forward, persisted to disk like a real server's DB)
//   - fans out encrypted location updates to every other connected client
// Logs use the same JSON-lines format as the P2P peer.
import fs from 'node:fs'
import path from 'node:path'
import { WebSocketServer } from 'ws'
import { config } from '../p2p/common/config.js'
import { log, startNetStats } from '../p2p/common/log.js'

const PORT = 8080
fs.mkdirSync(config.dataDir, { recursive: true })
const storeFile = path.join(config.dataDir, 'server-store.json')
// message id -> env, kept until the recipient acknowledges it
const queue = new Map(fs.existsSync(storeFile) ? JSON.parse(fs.readFileSync(storeFile, 'utf8')) : [])
const save = () => fs.writeFileSync(storeFile, JSON.stringify([...queue]))
const clients = new Map() // name -> ws

const wss = new WebSocketServer({ port: PORT })
log('start', { restored: queue.size })

// Send queued messages to a connected recipient. A message is re-pushed only
// if it is still un-acked retryMs after the last push (avoids duplicates).
const lastPush = new Map() // message id -> time of last push
function push (to, force = false) {
  const ws = clients.get(to)
  if (!ws) return
  for (const env of queue.values()) {
    if (env.to !== to) continue
    if (!force && Date.now() - (lastPush.get(env.id) ?? 0) < config.retryMs) continue
    lastPush.set(env.id, Date.now())
    ws.send(JSON.stringify({ type: 'msg', env }))
  }
}

wss.on('connection', (ws, req) => {
  const name = new URL(req.url, 'http://x').searchParams.get('name')
  clients.set(name, ws)
  log('client_connect', { client: name, online: clients.size })
  push(name, true) // deliver anything queued while it was offline

  ws.on('message', (raw) => {
    const frame = JSON.parse(raw)
    if (frame.type === 'msg') {
      const env = frame.env
      if (queue.has(env.id)) { ws.send(JSON.stringify({ type: 'accepted', id: env.id })); return } // client resend
      queue.set(env.id, env)
      save()
      ws.send(JSON.stringify({ type: 'accepted', id: env.id }))
      log('relay', { id: env.id, from: env.from, to: env.to, online: clients.has(env.to), bytes: raw.length })
      push(env.to)
    } else if (frame.type === 'ack') {
      if (queue.delete(frame.id)) { lastPush.delete(frame.id); save() }
    } else if (frame.type === 'loc') {
      for (const [other, ows] of clients) {
        if (other !== name) ows.send(JSON.stringify(frame))
      }
    }
  })
  // Drop clients that stopped answering pings (same 10 s rule as the client).
  let lastSeen = Date.now()
  ws.on('pong', () => { lastSeen = Date.now() })
  ws.on('ping', () => { lastSeen = Date.now() })
  const hb = setInterval(() => {
    if (Date.now() - lastSeen > 10000) ws.terminate()
    else ws.ping()
  }, 5000)
  ws.on('close', () => {
    clearInterval(hb)
    if (clients.get(name) === ws) clients.delete(name)
    log('client_disconnect', { client: name, online: clients.size })
  })
})

// Re-push un-acked messages periodically (covers lost pushes).
setInterval(() => { for (const to of clients.keys()) push(to) }, config.retryMs)
setInterval(() => log('server_load', { queued: queue.size, online: clients.size }), 5000)
startNetStats(5000)

process.on('SIGTERM', () => { log('stop', { queued: queue.size }); save(); process.exit(0) })

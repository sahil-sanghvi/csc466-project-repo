// Headless js-libp2p peer for the CSC 466 project.
//
//   Transport: TCP, secured with Noise, multiplexed with Yamux.
//   Discovery: static contact list (all peer IDs are known) + dial the
//              bootstrap peer (peer0) and a few random contacts at start.
//   Layer 1:   direct E2E-encrypted messages on protocol /csc466/chat/1.0.0,
//              with store-and-forward on k custodian peers when the recipient
//              is unreachable.
//   Layer 2:   E2E-encrypted location updates on a GossipSub group topic,
//              with a rotating sender identifier.
// Every event is written to a JSON-lines log (see common/log.js).
import fs from 'node:fs'
import path from 'node:path'
import dns from 'node:dns/promises'
import { createLibp2p } from 'libp2p'
import { tcp } from '@libp2p/tcp'
import { noise } from '@libp2p/noise'
import { yamux } from '@libp2p/yamux'
import { identify } from '@libp2p/identify'
import { gossipsub } from '@libp2p/gossipsub'
import { generateKeyPairFromSeed } from '@libp2p/crypto/keys'
import { peerIdFromPrivateKey } from '@libp2p/peer-id'
import { lpStream } from '@libp2p/utils'
import { multiaddr } from '@multiformats/multiaddr'

import { config, peerNames } from './common/config.js'
import { log, startNetStats, listeners } from './common/log.js'
import { boxKeyPair, groupKey, sealFor, openFrom, sealGroup, openGroup, rotatingId, sha256 } from './common/crypto.js'
import { sendSchedule, runSchedule, msgId, positionAt, prng } from './common/workload.js'

const CHAT = '/csc466/chat/1.0.0'
const TOPIC = `loc/${config.group}`
const PORT = 4001
const enc = (obj) => new TextEncoder().encode(JSON.stringify(obj))
const dec = (buf) => JSON.parse(new TextDecoder().decode(buf.subarray()))

// ---------- identities: the static contact list ----------
// Each node's libp2p key and box key are derived from its name (testbed
// stand-in for exchanging keys out of band).
const contacts = {} // name -> { peerId, boxPub }
for (const name of peerNames()) {
  const key = await generateKeyPairFromSeed('Ed25519', sha256(`libp2p:${name}`))
  contacts[name] = { key, peerId: peerIdFromPrivateKey(key), boxPub: boxKeyPair(name).publicKey }
}
const nameOf = (peerIdStr) => Object.keys(contacts).find((n) => contacts[n].peerId.toString() === peerIdStr)
const me = contacts[config.name]
const myBox = boxKeyPair(config.name)
const gKey = groupKey(config.group)

// Containers can get a new IP after restart, so resolve the name on every dial.
async function addrOf (name) {
  const { address } = await dns.lookup(name, { family: 4 })
  return multiaddr(`/ip4/${address}/tcp/${PORT}/p2p/${contacts[name].peerId}`)
}

// ---------- persistent store (outbox + custodian copies) ----------
// Survives container restarts, like storage on a phone that goes offline.
fs.mkdirSync(config.dataDir, { recursive: true })
const storeFile = path.join(config.dataDir, `${config.name}-store.json`)
// key: message id -> { env, role: 'sender' | 'custodian' }
const held = new Map(fs.existsSync(storeFile) ? JSON.parse(fs.readFileSync(storeFile, 'utf8')) : [])
const saveStore = () => fs.writeFileSync(storeFile, JSON.stringify([...held]))
const seen = new Set() // message ids already delivered to this node (dedupe)

// ---------- libp2p node ----------
const node = await createLibp2p({
  privateKey: me.key,
  addresses: { listen: [`/ip4/0.0.0.0/tcp/${PORT}`] },
  transports: [tcp()],
  connectionEncrypters: [noise()],
  streamMuxers: [yamux()],
  connectionManager: { dialTimeout: config.dialTimeoutMs },
  services: {
    identify: identify(),
    // StrictNoSign: GossipSub messages carry no author peer ID or signature,
    // otherwise the libp2p signature would defeat the rotating identifier.
    pubsub: gossipsub({
      allowPublishToZeroTopicPeers: true,
      globalSignaturePolicy: 'StrictNoSign',
      msgIdFn: (msg) => sha256(Buffer.from(msg.data).toString('base64')) // content hash, since there is no author/seqno
    })
  }
})
await node.start()
log('start', { peer_id: node.peerId.toString(), restored: held.size })

// Open one stream, send one JSON frame, wait for one JSON reply.
async function request (name, frame) {
  const signal = AbortSignal.timeout(config.dialTimeoutMs)
  const stream = await node.dialProtocol(await addrOf(name), CHAT, { signal })
  const lp = lpStream(stream)
  const bytes = enc(frame)
  await lp.write(bytes, { signal })
  const reply = dec(await lp.read({ signal }))
  await stream.close().catch(() => {})
  return { reply, bytes: bytes.length }
}

// ---------- receiving ----------
await node.handle(CHAT, async (stream, connection) => {
  const lp = lpStream(stream)
  try {
    const raw = await lp.read({ signal: AbortSignal.timeout(10000) })
    const frame = dec(raw)
    const env = frame.env
    if (frame.type === 'msg') {
      // A message for me, either from the sender or from a custodian.
      const text = openFrom(env.sealed, contacts[env.from].boxPub, myBox.secretKey)
      if (text === null) throw new Error('decrypt failed')
      const via = frame.via // 'direct' (from sender) or the custodian's name
      if (seen.has(env.id)) {
        log('dup', { id: env.id, from: env.from, via })
      } else {
        seen.add(env.id)
        log('deliver', { id: env.id, from: env.from, sent_at: env.sent_at, latency_ms: Date.now() - env.sent_at, via, retry: frame.retry, bytes: raw.byteLength, ...(config.demo ? { text } : {}) })
      }
    } else if (frame.type === 'store') {
      // Someone asks me to hold a message for an offline recipient. I cannot
      // read it (encrypted for the recipient); I only see from/to/id.
      if (!held.has(env.id)) {
        held.set(env.id, { env, role: 'custodian' })
        saveStore()
      }
      log('custody', { id: env.id, from: env.from, to: env.to, bytes: raw.byteLength, sealed_preview: String(env.sealed?.ct ?? "").slice(0, 24) })
    }
    await lp.write(enc({ ok: true }))
    await stream.close()
  } catch (err) {
    log('recv_error', { err: String(err.message || err), remote: nameOf(connection.remotePeer.toString()) })
    stream.abort?.(err)
  }
})

// ---------- sending ----------
// Custodians: the k peers whose hashed peer ID is closest (XOR) to the
// recipient's hashed peer ID, skipping sender and recipient. Deterministic,
// so anyone can work out who is likely to hold mail for a given recipient.
function custodianRanking (to) {
  const target = sha256(contacts[to].peerId.toString())
  const dist = (name) => {
    const h = sha256(contacts[name].peerId.toString())
    return Buffer.from(h.map((b, i) => b ^ target[i])).toString('hex')
  }
  return peerNames().filter((n) => n !== to && n !== config.name).sort((a, b) => dist(a).localeCompare(dist(b)))
}

async function sendMessage ({ to, seq, text }) {
  const id = msgId(config.name, seq)
  const sealed = sealFor(text ?? `hello ${to}, this is ${config.name} #${seq}`, contacts[to].boxPub, myBox.secretKey)
  const env = { id, from: config.name, to, sent_at: Date.now(), sealed }
  log('send', { id, to, payload_bytes: JSON.stringify(env).length })
  try {
    const t0 = Date.now()
    await request(to, { type: 'msg', env, via: 'direct', retry: 0 })
    log('send_ok', { id, to, rtt_ms: Date.now() - t0 })
    return
  } catch (err) {
    log('direct_fail', { id, to, err: String(err.message || err).slice(0, 80) })
  }
  // Recipient unreachable: keep it in my own outbox (retried while I am
  // online) and replicate it on up to k custodians.
  held.set(id, { env, role: 'sender' })
  saveStore()
  let stored = 0
  for (const c of custodianRanking(to)) {
    if (stored >= config.k) break
    try {
      const { bytes } = await request(c, { type: 'store', env })
      stored++
      log('store_ok', { id, to, custodian: c, bytes })
    } catch {
      log('store_fail', { id, to, custodian: c })
    }
  }
  log('stored', { id, to, copies: stored, k: config.k })
}

// ---------- retry loop: outbox + custodian copies ----------
const inFlight = new Set() // recipients with a delivery attempt in progress
async function flush (onlyTo = null) {
  if (node.status !== 'started') return
  const byRecipient = new Map()
  for (const [id, h] of held) {
    if (onlyTo && h.env.to !== onlyTo) continue
    if (!byRecipient.has(h.env.to)) byRecipient.set(h.env.to, [])
    byRecipient.get(h.env.to).push([id, h])
  }
  await Promise.all([...byRecipient].map(async ([to, items]) => {
    if (inFlight.has(to)) return
    inFlight.add(to)
    try {
      for (const [id, h] of items) {
        await request(to, { type: 'msg', env: h.env, via: h.role === 'sender' ? 'direct' : config.name, retry: 1 })
        held.delete(id)
        saveStore()
        log('forward', { id, to, role: h.role, held_ms: Date.now() - h.env.sent_at })
      }
    } catch {
      // still unreachable, try again later
    } finally {
      inFlight.delete(to)
    }
  }))
}
setInterval(() => flush(), config.retryMs)
// Push as soon as a recipient shows up (e.g. it reconnected to us).
node.addEventListener('peer:connect', (evt) => {
  const name = nameOf(evt.detail.toString())
  if (name) flush(name)
})

// ---------- layer 2: location sharing over GossipSub ----------
const pubsub = node.services.pubsub
pubsub.subscribe(TOPIC)
pubsub.addEventListener('message', (evt) => {
  if (evt.detail.topic !== TOPIC) return
  const tr = Date.now()
  const outer = dec(evt.detail.data)
  const inner = openGroup(outer.sealed, gKey)
  if (!inner || inner.name === config.name) return
  log('loc_recv', { from: inner.name, rid: outer.rid, seq: inner.seq, ts: inner.ts, staleness_ms: tr - inner.ts, bytes: evt.detail.data.length, ...(config.demo ? { lat: inner.lat, lon: inner.lon } : {}) })
})

let locSeq = 0
async function publishLocation () {
  const ts = Date.now()
  const pos = positionAt(ts)
  const rid = rotatingId(gKey, config.name, ts, config.rotateS)
  const data = enc({ rid, sealed: sealGroup({ name: config.name, seq: locSeq, ts, ...pos }, gKey) })
  let peers = 0
  try {
    const res = await pubsub.publish(TOPIC, data)
    peers = res?.recipients?.length ?? 0
  } catch (err) {
    log('loc_pub_error', { err: String(err.message || err).slice(0, 80) })
  }
  log('loc_pub', { seq: locSeq++, ts, rid, bytes: data.length, mesh_peers: peers, ...(config.demo ? pos : {}) })
}

// ---------- connectivity upkeep ----------
// Keep a few connections open so the GossipSub mesh can form: the bootstrap
// peer (peer0) plus random contacts.
const rand = prng(config.seed * 31 + config.index + Date.now())
async function keepConnected () {
  if (node.status !== 'started') return // offline (demo switch)
  const want = [peerNames()[0], ...peerNames().filter((n) => n !== config.name).sort(() => rand() - 0.5).slice(0, 3)]
  for (const name of want) {
    if (name === config.name) continue
    if (node.getConnections(contacts[name].peerId).length > 0) continue
    try {
      node.dial(await addrOf(name), { signal: AbortSignal.timeout(config.dialTimeoutMs) }).catch(() => {})
    } catch {} // name not resolvable: that peer is offline right now
  }
  log('conns', { n: node.getConnections().length, mesh: pubsub.getMeshPeers?.(TOPIC)?.length ?? null })
}
await keepConnected()
setInterval(keepConnected, 5000) // also redials after a partition heals (no autodialer in libp2p v3)

// ---------- start the workload ----------
startNetStats(5000)
setTimeout(() => {
  publishLocation()
  setInterval(publishLocation, config.locIntervalMs)
}, Math.floor(rand() * config.locIntervalMs)) // random phase so peers do not publish in lockstep
if (config.demo) {
  // Interactive demo: messages come from the chat UI, and the UI can take
  // this node off the network (libp2p stopped) and back.
  const { startDemoServer } = await import('./demo/server.js')
  let demoSeq = 0
  let online = true
  startDemoServer({
    listeners,
    send: (to, text) => sendMessage({ to, seq: `${Date.now()}-${demoSeq++}`, text }),
    isOnline: () => online,
    setOnline: async (want) => {
      if (want === online) return
      if (want) {
        await node.start()
        online = true
        log('status', { online: true })
        await keepConnected()
        flush()
      } else {
        online = false
        log('status', { online: false })
        await node.stop()
      }
    }
  })
} else {
  runSchedule(sendSchedule(), sendMessage)
}

async function shutdown (sig) {
  log('stop', { sig, held: held.size })
  saveStore()
  await node.stop().catch(() => {})
  process.exit(0)
}
process.on('SIGTERM', () => shutdown('SIGTERM'))
process.on('SIGINT', () => shutdown('SIGINT'))

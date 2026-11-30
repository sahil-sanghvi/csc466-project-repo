// Shared, seeded workload used by both the P2P peer and the baseline client.
// Given the same SEED, a node sends the same sequence of messages to the same
// recipients at the same offsets in both systems.
import { config, peerNames } from './config.js'

// mulberry32: tiny deterministic PRNG.
export function prng (seed) {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6D2B79F5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

// Precompute this node's send schedule for the whole run: list of
// { at (epoch ms), to, seq }. Gaps are exponential with mean msgIntervalMs.
export function sendSchedule () {
  const rand = prng(config.seed * 1000 + config.index)
  const others = peerNames().filter((n) => n !== config.name)
  const start = config.runStart + config.warmupS * 1000
  const end = start + config.measureS * 1000
  const out = []
  let t = start + rand() * config.msgIntervalMs
  let seq = 0
  while (t < end) {
    out.push({ at: Math.round(t), to: others[Math.floor(rand() * others.length)], seq: seq++ })
    t += -Math.log(1 - rand()) * config.msgIntervalMs
  }
  return out
}

// Run the schedule. Entries whose time already passed (e.g. this node was
// offline because of churn) are skipped: an offline user does not send.
export function runSchedule (schedule, sendFn) {
  const now = Date.now()
  for (const item of schedule) {
    const delay = item.at - now
    if (delay < 0) continue
    setTimeout(() => sendFn(item), delay)
  }
}

export const msgId = (from, seq) => `${config.seed}-${from}-${seq}`

// Random walk around downtown Victoria, BC. Deterministic per node and time
// step, so a restarted node continues the same path.
const HOME = { lat: 48.4284, lon: -123.3656 }
export function positionAt (nowMs) {
  const step = Math.floor(nowMs / 1000) // 1 s steps
  const rand = prng(config.seed * 7919 + config.index)
  const offset = rand() * 1e6 // per-node phase so paths differ
  // smooth pseudo-random path built from a few sines: cheap, stateless
  const s = step + offset
  const lat = HOME.lat + 0.01 * Math.sin(s / 97) + 0.004 * Math.sin(s / 13)
  const lon = HOME.lon + 0.015 * Math.cos(s / 89) + 0.005 * Math.cos(s / 17)
  return { lat: +lat.toFixed(6), lon: +lon.toFixed(6) }
}

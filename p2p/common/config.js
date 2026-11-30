// Run configuration, read from environment variables set by the testbed.
// The same variables drive the P2P peer and the client-server baseline client,
// so both systems run the exact same workload.

const env = (name, def) => (process.env[name] !== undefined ? process.env[name] : def)
const num = (name, def) => Number(env(name, def))

export const config = {
  name: env('NAME', 'peer0'), // container / node name, e.g. peer3
  index: num('INDEX', 0), // 0..N-1
  n: num('N', 10), // number of peers / clients in the run
  seed: num('SEED', 1), // run seed (workload + mobility)
  runStart: num('RUN_START', Date.now()), // epoch ms when the run starts (shared clock)
  warmupS: num('WARMUP_S', 20), // no messages are sent during warm-up
  measureS: num('MEASURE_S', 60), // messages are sent during this window
  msgIntervalMs: num('MSG_INTERVAL_MS', 2000), // mean gap between messages sent by one node
  locIntervalMs: num('LOC_INTERVAL_MS', 2000), // location update interval T
  rotateS: num('ROTATE_S', 60), // sender identifier rotation period R
  k: num('K', 3), // store-and-forward replication factor (P2P only)
  retryMs: num('RETRY_MS', 2000), // how often custodians / outboxes retry delivery
  dialTimeoutMs: num('DIAL_TIMEOUT_MS', 3000),
  logDir: env('LOG_DIR', './logs'),
  dataDir: env('DATA_DIR', './data'), // persistent store (survives container restart)
  server: env('SERVER', 'ws://server:8080'), // baseline only
  group: env('GROUP', 'friends'), // location sharing group name
  demo: env('DEMO', '0') === '1', // interactive demo: chat UI instead of the scripted workload
  demoPort: num('DEMO_PORT', 8080),
  demoPeers: env('DEMO_PEERS', '') // name=url,name=url: where the browser reaches each peer's UI
}

// Node names: peer0..peerN-1 in experiments, or a NAMES list (alice,bob,...) in the demo.
export const peerNames = () => process.env.NAMES
  ? process.env.NAMES.split(',').map((s) => s.trim()).filter(Boolean)
  : Array.from({ length: config.n }, (_, i) => `peer${i}`)

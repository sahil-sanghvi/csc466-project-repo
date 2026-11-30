// Small HTTP server for the interactive demo (DEMO=1). Plain node:http, no framework.
//   GET  /         chat + network view (index.html)
//   GET  /config   { me, peers: [{ name, url }] } so the page can reach every peer
//   GET  /events   Server-Sent Events: this node's log events (recent backlog, then live)
//   POST /send     { to, text }  send a chat message from this node
//   POST /online   { online }    take this node off the P2P network or back on
import http from 'node:http'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { config, peerNames } from '../common/config.js'

const here = path.dirname(fileURLToPath(import.meta.url))
// Events the page draws. Location and traffic counters are left out to keep it readable.
const SHOWN = new Set(['start', 'status', 'send', 'send_ok', 'direct_fail', 'store_ok', 'store_fail', 'stored',
  'custody', 'forward', 'deliver', 'dup', 'conns', 'loc_pub', 'loc_recv'])
const LIVE_ONLY = new Set(['loc_pub', 'loc_recv']) // frequent; streamed live but not kept in the backlog

function peerUrls () {
  const map = Object.fromEntries(config.demoPeers.split(',').filter(Boolean).map((kv) => kv.split('=')))
  return peerNames().map((name) => ({ name, url: map[name] || null }))
}

function readJson (req) {
  return new Promise((resolve, reject) => {
    let body = ''
    req.on('data', (c) => { body += c })
    req.on('end', () => { try { resolve(JSON.parse(body || '{}')) } catch (e) { reject(e) } })
  })
}

export function startDemoServer ({ listeners, send, isOnline, setOnline }) {
  const backlog = [] // last events, so a page opened late still sees recent history
  const clients = new Set()
  listeners.add((entry) => {
    if (!SHOWN.has(entry.ev)) return
    if (!LIVE_ONLY.has(entry.ev)) {
      backlog.push(entry)
      if (backlog.length > 200) backlog.shift()
    }
    for (const res of clients) res.write(`data: ${JSON.stringify(entry)}\n\n`)
  })

  const server = http.createServer(async (req, res) => {
    res.setHeader('Access-Control-Allow-Origin', '*') // the page also reads other peers' /events
    res.setHeader('Access-Control-Allow-Headers', 'content-type')
    if (req.method === 'OPTIONS') return res.end()
    const url = new URL(req.url, 'http://x')
    try {
      if (req.method === 'GET' && url.pathname === '/') {
        res.setHeader('content-type', 'text/html; charset=utf-8')
        return res.end(fs.readFileSync(path.join(here, 'index.html')))
      }
      if (req.method === 'GET' && url.pathname === '/config') {
        res.setHeader('content-type', 'application/json')
        return res.end(JSON.stringify({ me: config.name, online: isOnline(), k: config.k, peers: peerUrls() }))
      }
      if (req.method === 'GET' && url.pathname === '/events') {
        res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache', connection: 'keep-alive' })
        res.write(`data: ${JSON.stringify({ t: Date.now(), node: config.name, ev: 'hello', online: isOnline() })}\n\n`)
        for (const e of backlog) res.write(`data: ${JSON.stringify(e)}\n\n`)
        clients.add(res)
        const ping = setInterval(() => res.write(': ping\n\n'), 15000)
        req.on('close', () => { clients.delete(res); clearInterval(ping) })
        return
      }
      if (req.method === 'POST' && url.pathname === '/send') {
        const { to, text } = await readJson(req)
        if (!peerNames().includes(to) || to === config.name || !text) {
          res.statusCode = 400
          return res.end('bad request')
        }
        if (!isOnline()) {
          res.statusCode = 409
          return res.end('this peer is offline')
        }
        send(to, String(text).slice(0, 500)) // runs in the background; progress arrives as events
        return res.end('ok')
      }
      if (req.method === 'POST' && url.pathname === '/online') {
        const { online } = await readJson(req)
        await setOnline(Boolean(online))
        return res.end('ok')
      }
      res.statusCode = 404
      res.end('not found')
    } catch (err) {
      res.statusCode = 500
      res.end(String(err.message || err))
    }
  })
  server.listen(config.demoPort, '0.0.0.0')
}

// End-to-end encryption helpers (tweetnacl).
//
// Direct messages: nacl.box = X25519 key agreement + XSalsa20-Poly1305.
//   Only the recipient can decrypt. Custodians that store a message for an
//   offline recipient see only ciphertext plus routing metadata (from, to, id).
// Location updates: nacl.secretbox with a shared group key, so every group
//   member (and nobody else) can read them, even though GossipSub relays them.
// Rotating identifier: HMAC(groupKey, realName || epoch) so relays cannot link
//   updates from the same sender across epochs.
//
// Testbed shortcut: keys are derived deterministically from node names, which
// stands in for contacts exchanging public keys out of band (e.g. QR code).
import nacl from 'tweetnacl'
import { createHash, createHmac } from 'node:crypto'

const sha256 = (s) => new Uint8Array(createHash('sha256').update(s).digest())
const b64 = (u8) => Buffer.from(u8).toString('base64')
const unb64 = (s) => new Uint8Array(Buffer.from(s, 'base64'))

export function boxKeyPair (name) {
  return nacl.box.keyPair.fromSecretKey(sha256(`box:${name}`))
}

export function groupKey (group) {
  return sha256(`group:${group}`)
}

// Encrypt a text message for one recipient.
export function sealFor (text, recipientPub, senderSecret) {
  const nonce = nacl.randomBytes(nacl.box.nonceLength)
  const ct = nacl.box(new TextEncoder().encode(text), nonce, recipientPub, senderSecret)
  return { nonce: b64(nonce), ct: b64(ct) }
}

// Decrypt; returns null if the ciphertext was tampered with or the keys are wrong.
export function openFrom (sealed, senderPub, recipientSecret) {
  const pt = nacl.box.open(unb64(sealed.ct), unb64(sealed.nonce), senderPub, recipientSecret)
  return pt ? new TextDecoder().decode(pt) : null
}

export function sealGroup (obj, key) {
  const nonce = nacl.randomBytes(nacl.secretbox.nonceLength)
  const ct = nacl.secretbox(new TextEncoder().encode(JSON.stringify(obj)), nonce, key)
  return { nonce: b64(nonce), ct: b64(ct) }
}

export function openGroup (sealed, key) {
  const pt = nacl.secretbox.open(unb64(sealed.ct), unb64(sealed.nonce), key)
  return pt ? JSON.parse(new TextDecoder().decode(pt)) : null
}

// Rotating sender identifier: changes every rotateS seconds.
export function rotatingId (key, name, nowMs, rotateS) {
  const epoch = Math.floor(nowMs / 1000 / rotateS)
  return createHmac('sha256', key).update(`${name}|${epoch}`).digest('hex').slice(0, 16)
}

export { sha256 }

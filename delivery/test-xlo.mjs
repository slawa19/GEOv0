// Run from GEOv0 with an adjacent XLO checkout. See README.md for bundling and TLS.
// No operator token, manual clearing endpoint or direct database access.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { randomBytes, randomUUID } from 'node:crypto'
import { deriveGeoIdentity } from '../../XLO/client/src/core/crypto.ts'
import {
  buildSignedPaymentBody, createTrustLine, discoverHub, getPayment,
  loginV2, registerParticipant, sendRawPayment,
} from '../../XLO/client/src/services/geoClient.ts'

const { hub_id, api_endpoints, origin } = JSON.parse(readFileSync('.local-run/geo059/connection.json'))
const [primary, secondary] = api_endpoints
const clientOrigin = origin.split(',')[0]
const request = async (url, init) => {
  const headers = new Headers(init.headers)
  headers.set('Origin', clientOrigin)
  const response = await fetch(url, { ...init, headers })
  const discovery = new URL(url).pathname === '/api/v1/hub-info'
  assert.equal(response.headers.get('access-control-allow-origin'), discovery ? '*' : clientOrigin)
  return response
}
function check(result, operation) {
  assert.ok(result.ok, [operation, result.status, result.errorCode, result.networkError && result.errorMessage].join(' '))
  return result.data
}
for (const endpoint of api_endpoints) {
  assert.equal(check(await discoverHub(endpoint, request), 'hub-info').hub_id, hub_id)
}
const members = []
const amounts = ['10', '13', '16']
for (const i of amounts.keys()) {
  const identity = deriveGeoIdentity(randomBytes(32), hub_id)
  check(await registerParticipant(primary, identity, {
    displayName: 'Pair member ' + i, fetchImpl: request,
  }), 'register')
  const { accessToken } = await loginV2(primary, hub_id, identity, request)
  assert.ok(accessToken, 'loginV2')
  members.push({ identity, accessToken })
}
const payments = []
for (const [i, amount] of amounts.entries()) {
  const payer = members[i]
  const recipient = members[(i + 1) % members.length]
  check(await createTrustLine(primary, recipient.accessToken, recipient.identity,
    payer.identity.geoPid, 'UAH', '100', request), 'trustline')
  const tx_id = randomUUID()
  const body = buildSignedPaymentBody(payer.identity, {
    tx_id, to: recipient.identity.geoPid, equivalent: 'UAH', amount,
  })
  const payment = check(await sendRawPayment(primary, payer.accessToken, body, request), 'payment')
  assert.equal(payment.tx_id, tx_id)
  assert.equal(payment.status, 'COMMITTED')
  const read = check(await getPayment(secondary, payer.accessToken, tx_id, request), 'read')
  assert.equal(read.tx_id, tx_id)
  assert.equal(read.status, 'COMMITTED')
  payments.push(tx_id)
}
// Only public identifiers cross into the ledger verifier.
console.log(JSON.stringify({ pids: members.map(m => m.identity.geoPid), payments }))

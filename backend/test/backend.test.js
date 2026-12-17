// Run with:  npm test
// Needs the project database (python scripts/project_database.py start). Uses its test
// database only. The model service and the broker are stand-ins.
import assert from 'node:assert/strict'
import { EventEmitter, once } from 'node:events'
import { createServer, request as httpRequest } from 'node:http'
import { after, before, beforeEach, test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createApp } from '../src/app.js'
import { Control } from '../src/control.js'
import { Database } from '../src/db.js'
import { Live } from '../src/live.js'
import { ModelService } from '../src/model.js'

process.loadEnvFile(fileURLToPath(new URL('../.env', import.meta.url)))
const TOPIC = 'biogas/hainan/'

let db, live, control, broker, base, server, modelServer, modelUrl, asked, answers

class FakeBroker extends EventEmitter {
  sent = [] // feed orders
  alive = [] // signs of life
  subscribe(topics, _options, done) {
    this.topics = topics
    done()
  }
  publish(topic, payload) {
    const message = JSON.parse(payload)
    if (topic.endsWith('orders/alive')) this.alive.push(message)
    else this.sent.push([topic, message])
  }
  async endAsync() {}
}

function advice(level = 'normal', change = 5) {
  return { issue_day: '2016-04-01', safety_level: level, feed_change_pct: change, gas_m3_day: 9000, reasons: [],
    feed_plan: { '2016-04-02': { cassava: 5 } } }
}

const wait = (ms) => new Promise((done) => setTimeout(done, ms))
const decide = (id, action = 'accepted') =>
  call('/api/decisions', { method: 'POST', body: { advice_id: id, action } })
const setControl = (automatic) => call('/api/control', { method: 'PUT', body: { automatic } })

// The plant takes orders and the broker is there.
async function plantThatFollows(target = 9000) {
  control.possible = true
  broker.emit('connect')
  if (target) await call('/api/target', { method: 'PUT', body: { target_m3_day: target } })
}

function say(sensor, body) {
  return live.receive(TOPIC + sensor, typeof body === 'string' ? body : JSON.stringify(body))
}

async function call(path, options = {}) {
  const headers = options.body ? { 'Content-Type': 'application/json' } : {}
  const response = await fetch(base + path, { headers, ...options, body: options.body && JSON.stringify(options.body) })
  return { status: response.status, body: await response.json() }
}

before(async () => {
  modelServer = createServer(async (request, response) => {
    asked.push(request.url)
    const found = answers[request.url.split('?')[0]]
    response.writeHead(found?.fail ?? 200, { 'Content-Type': 'application/json' })
    response.end(JSON.stringify(found?.fail ? { detail: 'no' } : found))
  }).listen(0, '127.0.0.1')
  await once(modelServer, 'listening')
  modelUrl = `http://127.0.0.1:${modelServer.address().port}`
  db = new Database(process.env.TEST_DATABASE_URL)
  await db.prepare()
})

beforeEach(async () => {
  server?.closeAllConnections()
  server?.close()
  await db.pool.query('TRUNCATE readings, decisions, settings')
  asked = []
  answers = {
    '/health': { run_id: 7, mqtt_connected: true, model: 'm', model_trained_until: '2016-03-31' },
    '/status': { plant_time: '2016-04-01T05:00:00', last_closed_day: '2016-03-31', safety_level: 'normal' },
    '/sensors': { ph: { unit: 'pH', low: 3, high: 11 }, heartbeat: { unit: '', low: 0, high: 1 } },
    '/advice': advice(),
  }
  const model = new ModelService(modelUrl, 2000)
  live = new Live({ db, model, mqttUrl: '', connect: () => (broker = new FakeBroker()) })
  await live.watch()
  control = new Control({ db, model, live })
  const app = createApp({ db, model, live, control, dashboard: fileURLToPath(new URL('.', import.meta.url)) })
  server = app.listen(0, '127.0.0.1')
  await once(server, 'listening')
  base = `http://127.0.0.1:${server.address().port}`
})

after(async () => {
  server.closeAllConnections()
  server.close()
  modelServer.closeAllConnections()
  modelServer.close()
  await db.close()
})

test('readings are stored once and come back in plant time', async () => {
  assert.ok(say('ph', { time: '2016-04-01T03:00:00', value: 7.1, source: 'simulated' }))
  assert.ok(say('ph', { time: '2016-04-01T04:00:00', value: 7.2 }))
  assert.ok(say('ph', { time: '2016-04-01T04:00:00', value: 7.3 })) // sent again with a correction
  await live.flush()
  const { body } = await call('/api/readings?sensor=ph&hours=24')
  assert.deepEqual(body.readings, [
    { time: '2016-04-01T03:00:00', value: 7.1, source: 'simulated' },
    { time: '2016-04-01T04:00:00', value: 7.3, source: 'unknown' },
  ])
  assert.equal(body.unit, 'pH')
})

test('unbelievable messages are ignored', async () => {
  const time = '2016-04-01T04:00:00'
  const bad = ['garbage', 'null', '5', { value: 7 }, { time: 'soon', value: 7 }, { time, value: '7' },
    { time, value: 14.5 }, { time, value: null }, { time: '2099-01-01T00:00:00', value: 7 },
    { time: '2016-04-03T00:00:00', value: 7 }]
  for (const body of bad) assert.equal(say('ph', body), false, JSON.stringify(body))
  assert.equal(say('humidity', { time, value: 5 }), false)
  assert.equal(say('constructor', { time, value: 5 }), false)
  assert.equal(say('heartbeat', { time: '2099-01-01T00:00:00', value: 1 }), false)
  assert.equal(live.plantTime, '2016-04-01T05:00:00')
  assert.equal(live.waiting.length, 0)
})

test('readings wait while the database is away', async () => {
  const { addReadings } = db
  db.addReadings = async () => { throw new Error('away') }
  say('ph', { time: '2016-04-01T04:00:00', value: 7 })
  await live.flush()
  db.addReadings = addReadings
  await live.flush()
  assert.equal((await db.readings(7, 'ph', '2016-04-01T05:00:00', 24)).length, 1)
})

test('a fresh start of the model service begins a new run', async () => {
  say('ph', { time: '2016-04-01T04:00:00', value: 7 })
  await live.flush()
  answers['/health'].run_id = 8
  await live.watch()
  assert.equal(live.runId, 8)
  assert.deepEqual((await call('/api/readings?sensor=ph')).body.readings, [])
})

test('the gas target is checked, kept and used for the advice', async () => {
  for (const bad of [-5, 0, 'a lot', 1e9, true]) {
    assert.equal((await call('/api/target', { method: 'PUT', body: { target_m3_day: bad } })).status, 400)
  }
  assert.equal((await call('/api/target', { method: 'PUT', body: { target_m3_day: 9000 } })).status, 200)
  await call('/api/advice')
  assert.ok(asked.includes('/advice?target_m3_day=9000'))
  await call('/api/target', { method: 'PUT', body: { target_m3_day: null } })
  await call('/api/advice')
  assert.equal(asked.at(-1), '/advice')
})

test('a decision is saved with the advice that was shown, only once', async () => {
  const shown = (await call('/api/advice')).body
  answers['/advice'] = advice('normal', -10) // newer advice does not change the old one
  const decide = (action) => call('/api/decisions', { method: 'POST', body: { advice_id: shown.id, action, note: ' ok ' } })
  const first = await decide('accepted')
  assert.equal(first.status, 201)
  assert.equal(first.body.feed_change_pct, 5)
  assert.equal(first.body.note, 'ok')
  assert.equal((await decide('rejected')).status, 409)
  const { rows } = await db.pool.query('SELECT advice FROM decisions')
  assert.equal(rows[0].advice.gas_m3_day, 9000)
  assert.equal((await call('/api/decisions')).body.length, 1)
})

for (const [before, now] of [['normal', 'reduce'], ['reduce', 'stop']]) {
  test(`${before} advice cannot be accepted when the digester got worse (${now})`, async () => {
    answers['/advice'] = advice(before, -15)
    const shown = (await call('/api/advice')).body
    answers['/status'].safety_level = now
    const decide = (action) => call('/api/decisions', { method: 'POST', body: { advice_id: shown.id, action } })
    const refused = await decide('accepted')
    assert.equal(refused.status, 409)
    assert.match(refused.body.error, /worse/)
    assert.equal((await decide('rejected')).status, 201)
  })
}

test('accepted advice becomes a feed order and the plant answers', async () => {
  await plantThatFollows()
  const { id } = (await call('/api/advice')).body
  assert.equal((await decide(id)).status, 201)
  assert.deepEqual(broker.sent, [['biogas/hainan/orders/feed',
    { id, time: '2016-04-01T05:00:00', automatic: false, days: { '2016-04-02': { cassava: 5 } } }]])
  const saved = async () => (await call('/api/decisions')).body[0]
  assert.equal((await saved()).answer, null)
  for (const bad of ['garbage', 'null', '{"id": 5}', '{"id": "unknown", "accepted": true}']) {
    broker.emit('message', 'biogas/hainan/orders/reply', bad)
  }
  await wait(50)
  assert.equal((await saved()).answer, null)
  broker.emit('message', 'biogas/hainan/orders/reply', JSON.stringify({ id, accepted: true }))
  await wait(50)
  assert.equal((await saved()).answer, 'followed')
  broker.emit('message', 'biogas/hainan/orders/reply', JSON.stringify({ id, accepted: false, reason: 'too much' }))
  await wait(50)
  assert.equal((await saved()).answer, 'refused: too much')
})

test('no order goes out for rejected advice, old advice or a lost broker', async () => {
  await plantThatFollows()
  const newest = async () => (await call('/api/advice')).body.id
  assert.equal((await decide(await newest(), 'rejected')).status, 201)
  answers['/status'].last_closed_day = '2016-04-02' // one day later is still fine
  assert.equal((await decide(await newest())).status, 201)
  answers['/status'].last_closed_day = '2016-04-03'
  assert.match((await decide(await newest())).body.error, /one day old/)
  answers['/status'].last_closed_day = '2016-04-01'
  broker.emit('close')
  assert.equal((await decide(await newest())).status, 503)
  assert.equal(broker.sent.length, 1)
  assert.equal((await call('/api/decisions')).body.length, 2)
})

test('a replay of old days gets no orders', async () => {
  broker.emit('connect')
  assert.equal((await decide((await call('/api/advice')).body.id)).status, 201)
  await call('/api/target', { method: 'PUT', body: { target_m3_day: 9000 } })
  assert.equal((await setControl(true)).status, 409)
  await control.step()
  assert.equal(broker.sent.length, 0)
  assert.deepEqual((await call('/api/overview')).body.control, { possible: false, automatic: false, problem: null })
})

test('a stop order without an answer is sent again and shown as a problem', async () => {
  await plantThatFollows()
  await setControl(true)
  answers['/status'].safety_level = 'stop'
  answers['/status'].last_closed_day = '2016-04-01'
  answers['/advice'] = advice('stop', -100)
  await live.watch()
  await wait(50)
  const problem = async () => (await call('/api/overview')).body.control.problem
  assert.equal(broker.sent.length, 1)
  await control.step()
  assert.equal(broker.sent.length, 1) // not every second
  control.lastSent.at -= 11000
  await control.step()
  assert.deepEqual(broker.sent[1], broker.sent[0])
  assert.equal(await problem(), null)
  await db.pool.query(`UPDATE decisions SET decided_at = now() - interval '1 minute'`)
  await control.step()
  assert.match(await problem(), /not confirmed/)
  control.lastSent = undefined // the backend started again
  await control.step()
  assert.equal(broker.sent.length, 3)
  broker.emit('message', 'biogas/hainan/orders/reply', JSON.stringify({ id: broker.sent[0][1].id, accepted: true }))
  await wait(50)
  control.lastSent.at -= 11000
  await control.step()
  assert.equal(broker.sent.length, 3)
  assert.equal(await problem(), null)
})

test('an old order is not sent again, but the problem stays visible', async () => {
  await plantThatFollows()
  await decide((await call('/api/advice')).body.id)
  await db.pool.query(`UPDATE decisions SET decided_at = now() - interval '1 minute'`)
  control.lastSent.at -= 11000
  live.status.last_closed_day = '2016-04-04'
  await control.step()
  assert.equal(broker.sent.length, 1)
  assert.match(control.problem(), /not confirmed/)
})

test('the plant gets a sign of life only while everything works', async () => {
  await plantThatFollows()
  await control.step()
  await control.step()
  assert.deepEqual(broker.alive, [{ time: '2016-04-01T05:00:00', automatic: false }]) // once for each time
  const next = async (time, change, undo) => {
    say('heartbeat', { time, value: 1 })
    change()
    await control.step()
    const { length } = broker.alive
    undo()
    return length
  }
  const { health } = live
  assert.equal(await next('2016-04-01T05:01:00', () => { live.health = null }, () => { live.health = health }), 1)
  assert.equal(await next('2016-04-01T05:02:00', () => { live.databaseUp = false }, () => { live.databaseUp = true }), 1)
  assert.equal(await next('2016-04-01T05:03:00', () => {}, () => {}), 2)
})

test('a digester that lost contact is shown until it gets an order', async () => {
  await plantThatFollows()
  const state = (raw) => broker.emit('message', 'biogas/hainan/orders/state', raw)
  state('garbage')
  state('null')
  assert.equal(control.problem(), null)
  state('{"alone": true}')
  assert.match((await call('/api/overview')).body.control.problem, /half of its feed/)
  state('{"alone": false}')
  assert.equal(control.problem(), null)
})

test('only the model service decides about a large jump of the clock', async () => {
  assert.equal(say('heartbeat', { time: '2016-04-09T00:00:00', value: 1 }), false)
  answers['/status'].plant_time = '2016-04-09T00:01:00'
  await live.watch()
  assert.equal(live.plantTime, '2016-04-09T00:01:00')
})

test('automatic control needs a target and a yes or no', async () => {
  await plantThatFollows(null)
  assert.match((await setControl(true)).body.error, /gas target/)
  assert.equal((await setControl('yes')).status, 400)
  await call('/api/target', { method: 'PUT', body: { target_m3_day: 9000 } })
  assert.equal((await setControl(true)).status, 200)
  const clear = () => call('/api/target', { method: 'PUT', body: { target_m3_day: null } })
  assert.equal((await clear()).status, 409)
  assert.equal((await setControl(false)).status, 200)
  assert.equal((await clear()).status, 200)
})

test('automatic control sends one order a day, and one more when an alarm gets stricter', async () => {
  await plantThatFollows()
  await setControl(true)
  const dayCloses = async (day, level, change) => {
    Object.assign(answers['/status'], { last_closed_day: day, safety_level: level })
    answers['/advice'] = { ...advice(level, change), issue_day: day }
    await live.watch()
    await wait(60)
    for (let i = 0; i < 3; i += 1) await control.step() // nothing new, so nothing to send
  }
  await dayCloses('2016-04-01', 'normal', 5)
  assert.equal(broker.sent.length, 1)
  assert.equal(broker.sent[0][1].automatic, true)
  await dayCloses('2016-04-01', 'stop', -100) // the same day gets worse
  assert.equal(broker.sent.length, 2)
  await dayCloses('2016-04-01', 'normal', 5) // a better reading waits for the next day
  assert.equal(broker.sent.length, 2)
  await dayCloses('2016-04-02', 'hold', 0)
  assert.equal(broker.sent.length, 3)
  const made = (await call('/api/decisions')).body
  assert.deepEqual(made.map((d) => [d.issue_day, d.safety_level, d.automatic]),
    [['2016-04-02', 'hold', true], ['2016-04-01', 'stop', true], ['2016-04-01', 'normal', true]])
})

test('automatic control tries again after a failure and ends with the run', async () => {
  await plantThatFollows()
  await setControl(true)
  answers['/advice'] = { fail: 500 }
  await control.step()
  assert.equal(broker.sent.length, 0)
  answers['/advice'] = advice()
  await control.step()
  assert.equal(broker.sent.length, 1)
  answers['/health'].run_id = 8 // a new run starts by hand
  await live.watch()
  broker.emit('connect')
  await control.step()
  assert.equal(broker.sent.length, 0)
  assert.equal((await call('/api/overview')).body.control.automatic, false)
})

test('the other recommendations are passed on from the model service', async () => {
  answers['/recommendations'] = { safety_level: 'normal', items: [{ domain: 'heating', level: 'ok' }], not_measured: [] }
  const { status, body: got } = await call('/api/recommendations')
  assert.equal(status, 200)
  assert.equal(got.items[0].domain, 'heating')
  answers['/recommendations'] = { fail: 500 }
  assert.equal((await call('/api/recommendations')).status, 502)
})

test('wrong decisions are refused', async () => {
  const id = (await call('/api/advice')).body.id
  const post = (body) => call('/api/decisions', { method: 'POST', body })
  assert.equal((await post({ advice_id: id, action: 'maybe' })).status, 400)
  assert.equal((await post({ advice_id: id, action: 'accepted', note: 'x'.repeat(501) })).status, 400)
  assert.equal((await post({ advice_id: 'made up', action: 'accepted' })).status, 409)
  assert.equal((await call('/api/decisions')).body.length, 0)
})

test('without the model service the overview still answers', async () => {
  answers['/health'] = answers['/advice'] = { fail: 500 }
  await live.watch()
  const overview = await call('/api/overview')
  assert.equal(overview.status, 200)
  assert.deepEqual(overview.body.connections, { model: false, sensors: false, database: true })
  assert.equal((await call('/api/advice')).status, 502)
})

test('a lost database is reported at once and in plain words', async () => {
  let news = 0
  await live.watch()
  live.on('changed', () => { news += 1 })
  const { pool } = db
  db.pool = { query: async () => { throw new Error('connect ECONNREFUSED') } }
  try {
    await live.watch()
    assert.equal(news, 1)
    assert.equal((await call('/api/overview')).body.connections.database, false)
    const answer = await call('/api/decisions')
    assert.equal(answer.status, 503)
    assert.equal(answer.body.error, 'The database does not answer.')
  } finally {
    db.pool = pool
  }
  await live.watch()
  assert.equal(news, 2)
})

test('open dashboards are told about news', async () => {
  const response = await fetch(`${base}/api/stream`)
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  assert.match((await reader.read()).value, /event: changed/)
  say('ph', { time: '2016-04-01T04:00:00', value: 7 })
  await live.flush()
  assert.match((await reader.read()).value, /event: readings\ndata: {.*"ph":{"value":7/)
  await reader.cancel()
  await new Promise((done) => setTimeout(done, 50))
  assert.equal(live.listenerCount('readings'), 0)
})

test('the clock on the dashboard moves without new readings', async () => {
  await live.flush()
  const told = []
  live.on('readings', (news) => told.push(news.plant_time))
  await live.flush()
  say('heartbeat', { time: '2016-04-01T05:01:00', value: 1 })
  await live.flush()
  await live.flush()
  assert.deepEqual(told, ['2016-04-01T05:01:00'])
})

test('other computers and foreign web pages are kept out', async () => {
  const status = await new Promise((done, failed) => {
    httpRequest(`${base}/api/overview`, { headers: { Host: 'evil.example' } }, (r) => done(r.statusCode)).on('error', failed).end()
  })
  assert.equal(status, 403)
  // A foreign page can only send plain text without asking first.
  const trick = await fetch(`${base}/api/decisions`, { method: 'POST', headers: { 'Content-Type': 'text/plain' }, body: '{}' })
  assert.equal(trick.status, 400)
  assert.equal((await call('/api/nothing')).status, 404)
  assert.equal((await call('/api/readings?sensor=__proto__')).status, 400)
  assert.equal((await call('/api/history?days=abc')).status, 400)
})

// The main page shows the real digester, /simulated/ the simulated one.
async function twoSites(withReal) {
  const model = new ModelService(modelUrl, 2000)
  let farmBroker
  const farm = new Live({ db, model, mqttUrl: '', plant: 'farm', connect: () => (farmBroker = new FakeBroker()) })
  const real = withReal ? { model, live: farm, control: new Control({ db, model, live: farm, prefix: 'real.' }) } : null
  if (withReal) await farm.watch()
  const app = createApp({ db, real, simulated: { model, live, control }, dashboard: fileURLToPath(new URL('.', import.meta.url)) })
  const site = app.listen(0, '127.0.0.1')
  await once(site, 'listening')
  const at = `http://127.0.0.1:${site.address().port}`
  const get = async (path, options = {}) => {
    const headers = options.body ? { 'Content-Type': 'application/json' } : {}
    const response = await fetch(at + path, { headers, redirect: 'manual', ...options, body: options.body && JSON.stringify(options.body) })
    return { status: response.status, response, body: response.status === 301 ? null : await response.json().catch(() => null) }
  }
  const close = async () => { site.closeAllConnections(); site.close(); if (withReal) await farm.stop() }
  return { get, close, farmBroker: () => farmBroker }
}

test('without a real digester the main page gets no data, the simulated one does', async () => {
  const { get, close } = await twoSites(false)
  try {
    assert.deepEqual((await get('/api/overview')).body, { configured: false, site: 'real', connections: {} })
    for (const path of ['/api/advice', '/api/history', '/api/sensors']) {
      const answer = await get(path)
      assert.equal(answer.status, 503)
      assert.match(answer.body.error, /No real digester/)
    }
    const simulated = (await get('/simulated/api/overview')).body
    assert.equal(simulated.configured, true)
    assert.equal(simulated.site, 'simulated')
    assert.equal((await get('/simulated')).response.headers.get('location'), '/simulated/')
  } finally {
    await close()
  }
})

test('a real digester has its own topic and its own settings', async () => {
  const { get, close, farmBroker } = await twoSites(true)
  try {
    farmBroker().emit('connect')
    assert.ok(farmBroker().topics.every((topic) => topic.startsWith('biogas/farm/')))
    assert.equal((await get('/api/overview')).body.site, 'real')
    await get('/api/target', { method: 'PUT', body: { target_m3_day: 5000 } })
    await get('/simulated/api/target', { method: 'PUT', body: { target_m3_day: 9000 } })
    assert.equal(await db.setting('real.target_m3_day'), 5000)
    assert.equal(await db.setting('target_m3_day'), 9000)
    const refused = await get('/api/control', { method: 'PUT', body: { automatic: true } })
    assert.equal(refused.status, 409)
  } finally {
    await close()
  }
})

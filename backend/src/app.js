// HTTP interface for the dashboard.
import express from 'express'

const OWN_NAMES = new Set(['127.0.0.1', 'localhost'])

class BadRequest extends Error {
  constructor(message, status = 400) {
    super(message)
    this.status = status
  }
}

function integer(value, fallback, low, high, name) {
  if (value === undefined) return fallback
  const number = Number(value)
  if (!Number.isInteger(number) || number < low || number > high) {
    throw new BadRequest(`${name} must be a whole number from ${low} to ${high}`)
  }
  return number
}

function body(request) {
  if (!request.body || typeof request.body !== 'object') throw new BadRequest('JSON is missing')
  return request.body
}

// The API of one digester. The dashboard asks the real one at /api and the simulated one at /simulated/api.
export function createApi({ db, model, live, control, site = 'simulated' }) {
  const api = express.Router()
  const shown = new Map() // advice by id, so a decision always refers to what was on the screen

  api.get('/overview', async (_request, response) => {
    const { health, status } = live
    response.json({
      configured: true,
      site,
      connections: {
        model: health !== null,
        sensors: live.listening && (health?.mqtt_connected ?? false),
        database: await db.isUp(),
      },
      model: health && { name: health.model, trained_until: health.model_trained_until },
      run_id: live.runId,
      control: {
        possible: control.possible,
        automatic: await control.isAutomatic().catch(() => false),
        problem: control.problem(),
      },
      ...(status ?? {}),
    })
  })

  api.get('/sensors', (_request, response) => {
    response.json(live.sensors ?? {})
  })

  api.get('/history', async (request, response) => {
    response.json(await model.get('/history', { days: integer(request.query.days, 90, 1, 1000, 'days') }))
  })

  api.get('/forecast', async (_request, response) => {
    response.json(await model.get('/forecast'))
  })

  api.get('/forecast/past', async (request, response) => {
    const horizon = integer(request.query.horizon, 7, 1, 28, 'horizon')
    const days = integer(request.query.days, 120, 1, 1000, 'days')
    response.json(await model.get('/forecast/past', { horizon, days }))
  })

  api.get('/performance', async (_request, response) => {
    response.json(await model.get('/performance'))
  })

  api.get('/readings', async (request, response) => {
    const { sensor } = request.query
    if (typeof sensor !== 'string' || !live.sensors || !Object.hasOwn(live.sensors, sensor)) {
      throw new BadRequest('unknown sensor')
    }
    const hours = integer(request.query.hours, 72, 1, 24 * 366, 'hours')
    const rows = live.plantTime ? await db.readings(live.runId, sensor, live.plantTime, hours) : []
    response.json({ sensor, unit: live.sensors[sensor].unit, readings: rows })
  })

  // ---------------------------------------------------------------- advice and decisions
  api.get('/advice', async (_request, response) => {
    const advice = await control.newAdvice()
    shown.set(advice.id, { advice, runId: live.runId })
    if (shown.size > 500) shown.delete(shown.keys().next().value)
    response.json(advice)
  })

  // Heating, acid buffer, gas and sensors. Advice for a person: only the feed is sent as an order.
  api.get('/recommendations', async (_request, response) => {
    response.json(await model.get('/recommendations'))
  })

  api.put('/target', async (request, response) => {
    const target = body(request).target_m3_day ?? null
    if (target !== null && !(typeof target === 'number' && target > 0 && target <= 100000)) {
      throw new BadRequest('The gas target must be a number from 1 to 100,000 m³ per day')
    }
    await control.setTarget(target)
    response.json({ target_m3_day: target })
  })

  api.put('/control', async (request, response) => {
    const { automatic } = body(request)
    if (typeof automatic !== 'boolean') throw new BadRequest('automatic must be true or false')
    await control.setAutomatic(automatic)
    response.json({ automatic })
  })

  api.post('/what-if', async (request, response) => {
    const { feed_change_pct, horizon = 7 } = body(request)
    response.json(await model.post('/what-if', { feed_change_pct, horizon }))
  })

  api.get('/decisions', async (_request, response) => {
    response.json(live.runId === null ? [] : await db.decisions(live.runId))
  })

  api.post('/decisions', async (request, response) => {
    const { advice_id, action, note = '' } = body(request)
    if (action !== 'accepted' && action !== 'rejected') throw new BadRequest('action must be accepted or rejected')
    if (typeof note !== 'string' || note.length > 500) throw new BadRequest('The note is too long')
    const known = shown.get(advice_id)
    if (!known || known.runId !== live.runId) {
      throw new BadRequest('This advice is no longer available. Look at the newest advice.', 409)
    }
    response.status(201).json(await control.decide(known, action, note.trim()))
  })

  // ---------------------------------------------------------------- live updates
  api.get('/stream', (request, response) => {
    response.set({ 'Content-Type': 'text/event-stream', Connection: 'keep-alive' })
    response.flushHeaders()
    const readings = (data) => response.write(`event: readings\ndata: ${JSON.stringify(data)}\n\n`)
    const changed = () => response.write('event: changed\ndata: {}\n\n')
    const alive = setInterval(() => response.write(': alive\n\n'), 15000)
    live.on('readings', readings)
    live.on('changed', changed)
    changed()
    request.on('close', () => {
      clearInterval(alive)
      live.off('readings', readings)
      live.off('changed', changed)
    })
  })

  api.use(() => {
    throw new BadRequest('This address does not exist', 404)
  })
  return api
}

// The real digester before one is set up: the page says so instead of showing any data.
export function notConnected(site = 'real') {
  const api = express.Router()
  api.get('/overview', (_request, response) => {
    response.json({ configured: false, site, connections: {} })
  })
  api.get('/stream', (request, response) => {
    response.set({ 'Content-Type': 'text/event-stream', Connection: 'keep-alive' })
    response.flushHeaders()
    response.write('event: changed\ndata: {}\n\n')
    const alive = setInterval(() => response.write(': alive\n\n'), 15000)
    request.on('close', () => clearInterval(alive))
  })
  api.use(() => {
    throw new BadRequest('No real digester is connected.', 503)
  })
  return api
}

// real and simulated: { model, live, control }, or null when that digester is not set up.
// Called with model, live and control alone, they are one simulated digester at /api (tests).
export function createApp({ db, dashboard, real, simulated, model, live, control }) {
  const app = express()
  app.disable('x-powered-by')

  app.use((request, response, next) => {
    // There is no login, so only this computer may ask, also when a web page tries a trick.
    if (!OWN_NAMES.has(request.hostname)) throw new BadRequest('not allowed from here', 403)
    response.set({
      'Content-Security-Policy': "default-src 'self'; frame-ancestors 'none'",
      'X-Content-Type-Options': 'nosniff',
      'Cache-Control': 'no-store',
    })
    next()
  })
  app.use(express.json({ limit: '10kb' }))

  if (live) {
    app.use('/api', createApi({ db, model, live, control, site: 'simulated' }))
  } else {
    app.use('/api', real ? createApi({ db, ...real, site: 'real' }) : notConnected('real'))
    app.use('/simulated/api', simulated ? createApi({ db, ...simulated, site: 'simulated' }) : notConnected('simulated'))
  }
  app.use((request, response, next) => {
    // Without the last slash the page would ask the wrong API.
    if (request.path === '/simulated') return response.redirect(301, '/simulated/')
    return next()
  })
  app.use('/simulated', express.static(dashboard))
  app.use(express.static(dashboard))

  app.use(async (error, _request, response, _next) => {
    if (error.status) return response.status(error.status).json({ error: error.message })
    if (!await db.isUp()) return response.status(503).json({ error: 'The database does not answer.' })
    console.error(error)
    return response.status(500).json({ error: 'Something failed in the backend.' })
  })
  return app
}

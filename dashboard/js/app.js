import { Chart, Instrument, linePath } from './chart.js'
import { DAY, FEEDS, change, date, el, fillTable, isoDay, millis, number, range, say } from './format.js'
import { drawPlant, feedingItem, showLoops, showUnwatched } from './plant.js'

const $ = (id) => document.getElementById(id)
const HOURS = 72 // shown by the instruments
const HISTORY = 30 // days of measured gas and feed next to the forecasts
const AHEAD = { 1: 'Today', 7: 'Next 7 days', 14: 'Week 2', 28: 'Week 4' }
// possible: the plant follows feed orders. For the simulated digester: not a replay of real days
let control = { possible: false, automatic: false }
let recentGas = null // average of the last 7 days, a first idea for a gas target

// The main page shows the real digester, /simulated/ the simulated one. Each has its own API.
const SIMULATED = window.location.pathname.startsWith('/simulated')
const BASE = SIMULATED ? '/simulated/api' : '/api'
$(SIMULATED ? 'to-simulated' : 'to-real').setAttribute('aria-current', 'page')
document.title = `${SIMULATED ? 'Simulated digester' : 'Real digester'} · AgroDigest Control`

async function api(path, method = 'GET', body = undefined) {
  const response = await fetch(`${BASE}${path}`, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body && JSON.stringify(body),
  })
  const answer = await response.json()
  if (!response.ok) throw new Error(answer.error)
  return answer
}

// ------------------------------------------------------------------ instruments
const instruments = [
  { sensor: 'ph', name: 'pH', unit: '', digits: 2, scale: [5.5, 9] },
  { sensor: 'temperature_c', name: 'Temperature', unit: '°C', digits: 1, scale: [28, 45] },
  { sensor: 'vfa_mg_l', name: 'Acids', unit: 'mg/L', digits: 0, scale: [0, 6000] },
  { sensor: 'vfa_alkalinity', name: 'Acid to alkalinity', unit: '', digits: 2, scale: [0, 0.8] },
].map((options) => new Instrument($('instruments'), { ...options, hours: HOURS }))

async function showInstruments(limits, plantTime, sensors = {}) {
  if (!plantTime || !limits.ph) return
  await Promise.all(instruments.map(async (instrument) => {
    const { readings } = await api(`/readings?sensor=${instrument.sensor}&hours=${HOURS}`)
    instrument.stuck = sensors[instrument.sensor]?.stuck ?? false
    instrument.show({
      limits: limits[instrument.sensor],
      now: millis(plantTime),
      points: readings.map((r) => [millis(r.time), r.value]),
    })
  }))
}

// ------------------------------------------------------------------ process panel
const plant = { sensors: {}, history: [], recommendations: null, levels: {} }

function drawing() {
  const value = (sensor) => plant.sensors[sensor]?.value ?? null
  const last = plant.history.at(-1)
  const methane = plant.recommendations?.items.find((i) => i.domain === 'gas')
    ?.based_on.find((v) => v.name.startsWith('Methane'))?.value
  const temperature = value('temperature_c')
  const ph = value('ph')
  const ratio = value('vfa_alkalinity')
  drawPlant($('plant-drawing'), {
    feed: last ? `${number(feedTotal(last), 1)} t` : 'no data',
    temperature: temperature == null ? 'no reading' : `${number(temperature, 1)} °C`,
    chemistry: ph == null && ratio == null ? 'no pH or acid values'
      : `pH ${number(ph, 2)}   acid ratio ${number(ratio, 2)}`,
    gas: last ? `${number(last.gas_m3)} m³ last day` : 'no gas data',
    methane: methane == null ? '' : `methane ${number(methane)} %`,
  }, plant.levels)
}

function showProcess(next, recommendations, reason) {
  plant.recommendations = recommendations
  say($('process-note'), control.possible
    ? 'The system sends the feed orders. For the other parts it tells a person what to do.'
    : SIMULATED ? 'This replay takes no orders. Every tile is advice for a person.'
      : 'Feed orders are switched off for this digester. Every tile is advice for a person.')
  const [title] = next ? inWords(next) : []
  plant.levels = showLoops($('loops'), feedingItem(next, title, control, reason), recommendations)
  showUnwatched($('unwatched'), recommendations?.not_measured)
  drawing()
}

// New readings arrive between two refreshes and move the pointers.
function showReadings({ plant_time: plantTime, sensors }) {
  if (!plantTime) return
  plant.sensors = { ...plant.sensors, ...sensors }
  drawing()
  say($('plant-time'), date(plantTime, 'clock'))
  for (const instrument of instruments.filter((i) => i.limits)) {
    const news = sensors[instrument.sensor]
    const last = instrument.points.at(-1)?.[0] ?? -Infinity
    const points = news && millis(news.time) > last
      ? [...instrument.points, [millis(news.time), news.value]] : instrument.points
    instrument.show({ limits: instrument.limits, now: millis(plantTime), points })
  }
}

// ------------------------------------------------------------------ overview
function showOverview(overview) {
  // Only a lost connection is shown, because then the values on this page are old.
  const names = { sensors: 'Sensors', model: 'Model', database: 'Database' }
  $('connections').replaceChildren(...Object.entries(names)
    .filter(([key]) => !overview.connections[key])
    .map(([, name]) => el('li', { class: 'off' }, `${name} not connected`)))
  if (overview.plant_time) say($('plant-time'), date(overview.plant_time, 'clock'))

  const level = overview.connections.model ? overview.safety_level : 'normal'
  const bar = $('safety')
  bar.hidden = !level || level === 'normal'
  bar.dataset.level = level
  if (!bar.hidden) {
    const order = { stop: 'Stop feeding', reduce: 'Reduce the feed', hold: 'Do not raise the feed' }
    say(bar, `${order[level]}: ${overview.reasons.join('; ')}`)
  }

  const { problem } = overview.control ?? {}
  $('problem').hidden = !problem
  if (problem) say($('problem'), problem)
  showControl()
}

// ------------------------------------------------------------------ who decides
function showControl() {
  const { possible, automatic } = control
  const digester = SIMULATED ? 'the simulated digester' : 'the digester'
  if (SIMULATED) say($('mode'), possible ? 'Simulation' : 'Recorded plant data')
  else say($('mode'), possible ? 'Real digester, feed orders on' : 'Real digester, advice only')
  let effect = 'This saves your decision. The plant replays old days, so nothing else changes.'
  if (possible) effect = `Accept sends this feed to ${digester}. After Reject it goes on as before.`
  else if (!SIMULATED) effect = 'This saves your decision. No order is sent: change the feed at the digester yourself.'
  say($('decision-effect'), effect)
  $('control').hidden = !possible
  $('control').elements.control.value = automatic ? 'automatic' : 'hand'
  say($('control-effect'), automatic
    ? `Every new advice is accepted and sent to ${digester} for you.`
    : 'The digester goes on as before until you accept new advice, also during an alarm.')
}

// The real digester before one is set up: no data, only what to do next.
function showEmpty(empty) {
  $('no-plant').hidden = !empty
  $('plant-view').hidden = empty
  for (const id of ['safety', 'problem']) if (empty) $(id).hidden = true
  if (empty) {
    say($('plant-time'), 'No real digester connected')
    say($('mode'), '')
    $('connections').replaceChildren()
  }
}

$('control').addEventListener('change', async (event) => {
  const automatic = event.target.value === 'automatic'
  try {
    await api('/control', 'PUT', { automatic })
    tell(automatic ? 'Automatic control is on.' : 'You decide now. The digester goes on with its last order.')
  } catch (error) {
    const idea = automatic && recentGas && !$('target-value').value
      ? ` The last 7 days gave ${number(recentGas)} m³ a day.` : ''
    tell(error.message + idea, true)
  }
  refresh()
})

// ------------------------------------------------------------------ advice
let advice = null

function tell(text, bad = false) {
  say($('message'), text)
  $('message').classList.toggle('bad', bad)
}

function hideAdvice(reason) {
  advice = null
  say($('advice-title'), 'No advice right now')
  say($('advice-detail'), reason)
  say($('advice-gas'), '')
  $('decision').hidden = true
  $('decided').hidden = true
}

// What to do, as a title and one sentence.
function inWords({ feed_change_pct: pct, feed_plan: plan, safety_level: level, restart, target_m3_day: target }) {
  const totals = Object.values(plan).map((day) => Object.values(day).reduce((a, b) => a + b, 0))
  const after = totals.at(-1)
  if (level === 'stop') return ['Stop feeding', 'Give no feed today. Measure the acids again tomorrow.']
  if (restart) {
    return ['Start feeding again',
      `Begin with ${number(totals[0], 1)} tonnes a day. This is a small part of the usual feed, so the bacteria can recover.`]
  }
  if (after === 0) {
    return ['Do not feed yet', level === 'normal'
      ? 'Nothing was fed in the last 7 days. Set a gas target to get advice on starting again.'
      : 'Nothing was fed in the last 7 days. Wait until all readings are normal.']
  }
  if (pct === 0) {
    return ['Keep the feed as it is', `Stay at ${number(after, 1)} tonnes a day, the average of the last 7 days.`
      + (level === 'normal' && target == null ? ' Without a gas target the advice never raises the feed.' : '')]
  }
  // No steps in an alarm, or when the last days already had about this much.
  const atOnce = Math.abs(totals[0] - after) < 0.1
  return [`Feed ${change(pct)}`,
    `Go from ${number(after / (1 + pct / 100), 1)} to ${number(after, 1)} tonnes a day, ${atOnce ? 'starting today' : 'in three daily steps'}.`]
}

const inShort = ({ feed_change_pct: pct, safety_level: level, restart }) =>
  (level === 'stop' ? 'stop feeding' : restart ? 'start feeding again' : change(pct))

function answerOf({ action, answer }) {
  if (!control.possible || action === 'rejected') return ''
  if (answer === 'followed') return ' The digester follows this order.'
  return answer ? ` The digester ${answer}.` : ' The digester has not confirmed this order yet.'
}

function showAdvice(next, decisions) {
  const pct = next.feed_change_pct
  // A click must never land on advice that changed under the pointer.
  if (advice && (advice.feed_change_pct !== pct || advice.safety_level !== next.safety_level)) {
    const buttons = document.querySelectorAll('#decision button')
    buttons.forEach((button) => { button.disabled = true })
    setTimeout(() => buttons.forEach((button) => { button.disabled = false }), 500)
  }
  advice = next

  const [title, detail] = inWords(next)
  say($('advice-title'), title)
  say($('advice-detail'), detail)

  const target = next.target_m3_day
  let gas = 'There is not enough recent gas data to say how much gas this gives.'
  if (next.gas_m3_day != null) {
    gas = `Expected gas, average of the next 7 days: ${number(next.gas_m3_day)} m³ a day, likely ${range(next.gas_low, next.gas_high)}.`
    if (target != null && next.target_met) gas += ` This reaches your target of ${number(target)}.`
    if (target != null && next.target_met === false) {
      gas += ` Your target of ${number(target)} is out of reach within the safe feed limits. This is the closest.`
    }
    if (['reduce', 'stop'].includes(next.safety_level)) {
      gas += ' It can be much less: the model cannot see that the bacteria are sick.'
    }
  }
  say($('advice-gas'), gas)
  if (document.activeElement !== $('target-value')) $('target-value').value = target ?? ''

  const last = decisions[0]
  const done = last?.issue_day === next.issue_day && last.feed_change_pct === pct
    && last.safety_level === next.safety_level
  $('decision').hidden = done || control.automatic
  $('decided').hidden = !done && !control.automatic
  if (control.automatic) {
    say($('decided'), last?.automatic
      ? `Last automatic order: ${inShort(last)}, after plant day ${date(last.issue_day)}.${answerOf(last)}`
      : 'The first automatic order comes in a moment.')
  } else if (done) {
    say($('decided'), `${last.automatic ? 'Automatic control' : 'You'} ${last.action} this advice on plant day ${date(last.issue_day)}.`
      + `${answerOf(last)} New advice comes when the next day closes.`)
  }
}

$('decision').addEventListener('submit', async (event) => {
  event.preventDefault()
  if (!advice) return
  const action = event.submitter?.value ?? 'accepted'
  try {
    const saved = await api('/decisions', 'POST', { advice_id: advice.id, action, note: $('note').value })
    $('note').value = ''
    tell(`${saved.action === 'accepted' ? 'Accepted' : 'Rejected'} and saved: ${inShort(saved)}.`)
  } catch (error) {
    tell(error.message, true)
  }
  refresh()
})

async function setTarget(value) {
  try {
    await api('/target', 'PUT', { target_m3_day: value })
    tell(value === null ? 'Target cleared.' : `Target set to ${number(value)} m³ a day.`)
  } catch (error) {
    tell(error.message, true)
  }
  refresh()
}
$('target').addEventListener('submit', (event) => {
  event.preventDefault()
  const { value } = $('target-value')
  setTarget(value === '' ? null : Number(value))
})
$('target-clear').addEventListener('click', () => {
  $('target-value').value = ''
  setTarget(null)
})

// ------------------------------------------------------------------ charts
const gasChart = new Chart($('gas-chart'), 300)
const feedChart = new Chart($('feed-chart'), 150)

const feedTotal = (row) => {
  const amounts = FEEDS.map((feed) => row[feed])
  return amounts.includes(null) ? null : amounts.reduce((sum, amount) => sum + amount, 0)
}

// A day's forecast is a dot with its range. A week's average is a flat line over that week.
function forecastMark(f, { x, y, dayWidth }) {
  const end = x(millis(f.target_day))
  const single = f.horizon === 1
  const start = single ? end : end - 6 * dayWidth
  const half = single ? Math.max(dayWidth / 4, 1.5) : 0
  const middle = y(f.gas_m3_day)
  return el('g', {},
    f.gas_low != null && el('rect', {
      class: 'range', x: start - half, width: end - start + 2 * half, y: y(f.gas_high), height: y(f.gas_low) - y(f.gas_high),
    }),
    single
      ? el('circle', { class: 'forecast', cx: end, cy: middle, r: 5 })
      : el('line', { class: 'forecast', x1: start, x2: end, y1: middle, y2: middle }),
    end - start > 40 && el('text', {
      class: 'label', x: (start + end) / 2, y: middle - 7, 'text-anchor': 'middle',
    }, number(f.gas_m3_day)))
}

function feedBar(time, value, { x, y, dayWidth, bottom }) {
  const wide = Math.min(Math.max(dayWidth - 2, 1), 24)
  const [left, right, high] = [x(time) - wide / 2, x(time) + wide / 2, y(value)]
  const r = Math.min(wide / 2, 4, bottom - high)
  return el('path', {
    class: 'fed',
    d: `M${left} ${bottom}V${high + r}q0 ${-r} ${r} ${-r}H${right - r}q${r} 0 ${r} ${r}V${bottom}z`,
  })
}

function showGas(history, forecasts) {
  if (!history.length) return
  const points = history.map((row) => [millis(row.date), row.gas_m3])
  const last = points.at(-1)[0]
  const span = { start: points[0][0], end: last + 28 * DAY }
  const made = forecasts.filter((f) => f.gas_m3_day != null)

  say($('gas-basis'), forecasts.every((f) => f.feed_plan === 'known')
    ? `These forecasts follow the ${control.possible ? 'feed orders the digester had so far' : 'feed plan the plant sent'}. `
      + 'The advice at the top assumes its own feed, so its number can differ.'
    : 'The plant has not sent a complete feed plan for the days ahead. Those forecasts assume recent feeding goes on and are less certain.')

  const rows = new Map(history.map((row) => [row.date, [['measured', 'm³ measured', number(row.gas_m3)]]]))
  for (const f of made) {
    const single = f.horizon === 1
    for (let i = single ? 0 : 6; i >= 0; i -= 1) {
      const day = isoDay(millis(f.target_day) - i * DAY)
      rows.set(day, [
        ...(rows.get(day) ?? []),
        ['forecast', single ? 'm³ forecast for this day' : 'm³ a day forecast for this week', number(f.gas_m3_day)],
        ['range', 'likely range', range(f.gas_low, f.gas_high)],
      ])
    }
  }
  gasChart.show({
    ...span,
    top: Math.max(...points.map(([, value]) => value ?? 0), ...made.map((f) => f.gas_high ?? f.gas_m3_day)),
    label: `Gas per day until ${date(last, 'full')} and forecasts for the next 28 days`,
    legend: [['measured', 'Measured, m³ a day'], ['forecast', 'Forecast (flat line: average of that week)'],
      ['range', 'Likely range, right about 8 times in 10']],
    rows,
    marks: (plot) => [
      el('line', { class: 'axis', x1: plot.x(last), x2: plot.x(last), y1: plot.top, y2: plot.bottom }),
      ...made.map((f) => forecastMark(f, plot)),
      el('path', { class: 'measured', d: linePath(points, plot.x, plot.y) }),
    ],
  })

  const fed = history.map((row) => [millis(row.date), feedTotal(row)])
  feedChart.show({
    ...span,
    top: Math.max(...fed.map(([, value]) => value ?? 0)),
    label: 'Feed per day in tonnes',
    legend: [],
    rows: new Map(history.map((row, i) => [row.date, [['fed', 'tonnes of feed', number(fed[i][1], 1)]]])),
    marks: (plot) => fed.filter(([, value]) => value).map(([time, value]) => feedBar(time, value, plot)),
  })

  fillTable($('forecast-table'),
    ['Forecast', 'Gas, m³ a day', 'Likely range', 'Methane, m³ a day', 'Feed plan', 'Confidence'],
    forecasts.map((f) => [
      el('span', {}, AHEAD[f.horizon] ?? `${f.horizon} days`, el('small', {}, f.horizon === 1
        ? date(f.target_day) : `${date(millis(f.target_day) - 6 * DAY)} to ${date(f.target_day)}`)),
      number(f.gas_m3_day), range(f.gas_low, f.gas_high), number(f.methane_m3_day),
      f.feed_plan === 'known' ? 'Known' : 'Not known',
      f.confidence === 'low' ? `Low: ${f.reasons.join('; ')}` : 'Normal',
    ]))
  fillTable($('daily-table'),
    ['Day', 'Gas, m³', 'Purified gas, m³', 'Feed, t'],
    [...history].reverse().map((row) =>
      [date(row.date, 'full'), number(row.gas_m3), number(row.biocng_m3), number(feedTotal(row), 1)]))
}

// ------------------------------------------------------------------ keeping up to date
let busy = false
let again = false

async function refresh() {
  if (busy) {
    again = true
    return
  }
  busy = true
  let overview
  try {
    overview = await api('/overview')
    showEmpty(overview.configured === false)
    if (overview.configured === false) return
    control = overview.control ?? control // a backend started before this page does not send it
    if (!overview.connections.model) {
      throw new Error('The model service does not answer. The charts show the last known values.')
    }
    const [limits, history, forecasts, decisions, next, recommendations] = await Promise.all([
      api('/sensors'), api(`/history?days=${HISTORY}`), api('/forecast'), api('/decisions'),
      // A new digester has no advice before its first whole day. The rest must still show.
      api('/advice').catch((error) => ({ error: error.message })),
      api('/recommendations').catch(() => null), // the other loops must not hide the feed advice
    ])
    plant.history = history
    plant.sensors = overview.sensors ?? {}
    const week = history.slice(-7).map((row) => row.gas_m3).filter((gas) => gas != null)
    recentGas = week.length ? week.reduce((a, b) => a + b, 0) / week.length : null
    showGas(history, forecasts)
    // The alarm bar and the advice change in the same moment, so they never contradict.
    showOverview(overview)
    if (next.error) {
      hideAdvice(next.error)
      showProcess(null, recommendations, next.error)
    } else {
      showAdvice(next, decisions)
      showProcess(next, recommendations)
      if (overview.safety_level !== next.safety_level) again = true
    }
    await showInstruments(limits, overview.plant_time, overview.sensors)
  } catch (error) {
    if (overview) showOverview(overview) // an alarm must show even when the advice fails
    hideAdvice(error instanceof TypeError ? 'The backend does not answer.' : error.message)
    showProcess(null, null)
  } finally {
    busy = false
    if (again) {
      again = false
      setTimeout(refresh, 250)
    }
  }
}

function listen() {
  const stream = new EventSource(`${BASE}/stream`)
  stream.addEventListener('open', () => { $('lost').hidden = true })
  stream.addEventListener('changed', refresh)
  stream.addEventListener('readings', (event) => showReadings(JSON.parse(event.data)))
  stream.addEventListener('error', () => {
    if ($('lost').hidden) {
      say($('lost'), `No connection to the backend since ${new Date().toLocaleTimeString('en-GB')}. Everything below is old.`)
      $('lost').hidden = false
      hideAdvice('The advice comes back when the backend answers again.')
    }
    // The browser reconnects by itself, except after an error answer.
    if (stream.readyState === EventSource.CLOSED) setTimeout(listen, 3000)
  })
}
listen()

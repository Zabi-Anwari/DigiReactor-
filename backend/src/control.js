// Turns accepted advice into feed orders for the plant.
//
// By hand     an order goes out when the operator accepts the advice.
// Automatic   the advice is accepted here: once when a day closes, and once more if the
//             safety level becomes stricter during the day.
//
// The plant answers every order. Without an answer the order is sent again, and the dashboard says
// so. Without a new order the plant goes on with the last one.
//
// While everything here works, the plant gets its own time back as a sign of life. When that
// stops for more than a day, the plant feeds only half, until the next order.
import { randomUUID } from 'node:crypto'

export const STRICTNESS = { normal: 0, hold: 1, reduce: 2, stop: 3 }
const DAY = 24 * 3600 * 1000
const AGAIN_MS = 10000 // between two tries to deliver an order
const LATE_SECONDS = 30 // an order without an answer for this long is a problem to show

export class Refused extends Error {
  constructor(message, status = 409) {
    super(message)
    this.status = status
  }
}

export class Control {
  // possible: false while real days are replayed, because history cannot follow orders
  // prefix: keeps the settings of two digesters apart, for example 'real.'
  // whyNot: what to say when automatic control is asked for but orders cannot be sent
  constructor({ db, model, live, possible = false, prefix = '',
    whyNot = 'This plant replays old days and cannot follow orders.' }) {
    Object.assign(this, { db, model, live, possible, prefix, whyNot })
    this.delivery = null // what is wrong with the newest order, in words
    live.on('watched', () => this.step())
    live.on('answer', (answer) => this.#answered(answer))
  }

  target() {
    return this.db.setting(`${this.prefix}target_m3_day`)
  }

  async newAdvice() {
    const advice = await this.model.get('/advice', { target_m3_day: await this.target() })
    advice.id = randomUUID()
    return advice
  }

  // ---------------------------------------------------------------- settings
  // Automatic control belongs to one run, so a new run always starts by hand.
  async isAutomatic() {
    const { runId } = this.live
    return this.possible && runId !== null && await this.db.setting(`${this.prefix}automatic_run`) === runId
  }

  async setAutomatic(on) {
    if (on && !this.possible) throw new Refused(this.whyNot)
    if (on && this.live.runId === null) throw new Refused('The model service does not answer.', 503)
    if (on && await this.target() === null) {
      throw new Refused('Set a gas target first. Without a target the feed would never rise again after an alarm.')
    }
    await this.db.setSetting(`${this.prefix}automatic_run`, on ? this.live.runId : null)
    this.live.emit('changed')
  }

  async setTarget(target) {
    if (target === null && await this.isAutomatic()) {
      throw new Refused('Automatic control needs a gas target. Switch to control by hand first.')
    }
    await this.db.setSetting(`${this.prefix}target_m3_day`, target)
  }

  // ---------------------------------------------------------------- contact with the plant
  problem() {
    if (!this.possible) return null
    return this.live.alone
      ? 'The digester had no contact with this system, so it gets only half of its feed. The next accepted advice ends this.'
      : this.delivery
  }

  #order(id, automatic, plan) {
    this.lastSent = { id, at: Date.now() }
    this.live.send('orders/feed', { id, time: this.live.plantTime, automatic, days: plan })
  }

  // Not sent while a part is missing here, because then nobody watches the digester.
  async #signOfLife() {
    const { runId, health, listening, databaseUp, plantTime } = this.live
    if (!health || !listening || !databaseUp || !plantTime) return
    const sign = JSON.stringify([runId, plantTime])
    if (sign === this.sign) return
    const automatic = await this.isAutomatic()
    this.live.send('orders/alive', { time: plantTime, automatic })
    this.sign = sign
  }

  async #checkDelivery() {
    const { runId, listening, status } = this.live
    const order = await this.db.newestOrder(runId)
    let problem = null
    if (order?.answer?.startsWith('refused')) {
      problem = `The digester ${order.answer}.`
    } else if (order && !order.answer) {
      const old = Date.parse(status?.last_closed_day) - Date.parse(order.issue_day) > DAY
      const waited = this.lastSent?.id !== order.advice_id || Date.now() - this.lastSent.at >= AGAIN_MS
      if (listening && !old && waited) this.#order(order.advice_id, order.automatic, order.feed_plan)
      if (order.age_seconds > LATE_SECONDS) problem = 'The digester has not confirmed the last feed order.'
    }
    if (problem !== this.delivery) {
      this.delivery = problem
      this.live.emit('changed')
    }
  }

  // ---------------------------------------------------------------- decisions
  async decide({ advice, runId }, action, note = '', automatic = false) {
    const order = this.possible && action === 'accepted'
    if (action === 'accepted') {
      const { safety_level: level, last_closed_day: today } = await this.model.get('/status')
      if (STRICTNESS[level] > STRICTNESS[advice.safety_level]) {
        throw new Refused('The digester state has become worse since this advice. Look at the newest advice.')
      }
      if (order && Date.parse(today) - Date.parse(advice.issue_day) > DAY) {
        throw new Refused('This advice is more than one day old. Look at the newest advice.')
      }
      if (order && !this.live.listening) {
        throw new Refused('There is no connection to the broker, so the order cannot be sent.', 503)
      }
    }
    const saved = await this.db.addDecision(runId, advice, action, note, automatic)
    if (!saved) throw new Refused('This advice was already decided.')
    if (order) this.#order(advice.id, automatic, advice.feed_plan)
    this.live.emit('changed')
    return saved
  }

  // Runs every second. The saved decisions say what is already done, also after a restart.
  async step() {
    if (this.busy || !this.possible || this.live.runId === null) return
    this.busy = true
    try {
      await this.#signOfLife()
      await this.#checkDelivery()
      const { runId, health, status, listening } = this.live
      if (!health || !listening || !status?.last_closed_day || !await this.isAutomatic()) return
      const [last] = await this.db.decisions(runId, 1)
      const done = last && last.issue_day >= status.last_closed_day
        && STRICTNESS[status.safety_level] <= STRICTNESS[last.safety_level]
      if (done) return
      const advice = await this.newAdvice()
      if (this.live.runId === runId) await this.decide({ advice, runId }, 'accepted', '', true)
    } catch (error) {
      console.error(`automatic control: ${error.message}`) // the next second tries again
    } finally {
      this.busy = false
    }
  }

  async #answered({ id, accepted, reason }) {
    try {
      const text = accepted === true ? 'followed' : `refused: ${String(reason ?? 'no reason given').slice(0, 200)}`
      if (await this.db.saveAnswer(this.live.runId, String(id), text)) this.live.emit('changed')
    } catch (error) {
      console.error(`answer of the plant: ${error.message}`)
    }
  }
}

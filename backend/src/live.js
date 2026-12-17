// Follows the plant: stores sensor messages and tells the dashboards what changed.
//
//   event 'readings'   newest values, at most twice a second
//   event 'changed'    a day closed, the safety level changed, or a connection came or went
//   event 'watched'    the model service was asked again, once a second
//   event 'answer'     the plant answered a feed order
import { EventEmitter } from 'node:events'
import mqtt from 'mqtt'

const DAY = 24 * 3600 * 1000
const MAX_WAITING = 50000 // readings kept in memory while the database is away
const PLANT_TIME = /^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?$/

// Plant time has no time zone. Reading it as UTC keeps differences correct.
const toMillis = (time) => Date.parse(`${time}Z`)

export class Live extends EventEmitter {
  constructor({ db, model, mqttUrl, plant = 'hainan', connect = mqtt.connect }) {
    super()
    this.setMaxListeners(0) // one listener per open dashboard
    Object.assign(this, { db, model, mqttUrl, plant, connect })
    this.health = null // last answer of the model service, null when it is away
    this.status = null
    this.sensors = null
    this.runId = null
    this.plantTime = null
    this.listening = false // subscribed at the broker
    this.alone = false // the plant says that it has lost contact and feeds less
    this.waiting = []
    this.fresh = {}
  }

  async start() {
    await this.watch()
    this.timers = [
      setInterval(() => this.watch(), 1000),
      setInterval(() => this.flush(), 500),
    ]
  }

  async stop() {
    this.timers?.forEach(clearInterval)
    await this.client?.endAsync(true)
    await this.flush()
  }

  // ---------------------------------------------------------------- model service
  async watch() {
    if (this.watching) return
    this.watching = true
    try {
      const [health, status] = await Promise.all([this.model.get('/health'), this.model.get('/status')])
      if (health.run_id !== this.runId) await this.#newRun(health, status)
      this.health = health
      this.status = status
      // After an outage the model service alone decides when a jump of the clock is believable.
      if (status.plant_time && status.plant_time > (this.plantTime ?? '')) this.plantTime = status.plant_time
    } catch (error) {
      if (this.health) console.error(`model service: ${error.message}`)
      this.health = null
    }
    this.databaseUp = await this.db.isUp()
    this.watching = false
    const now = JSON.stringify([
      this.databaseUp,
      this.runId, this.listening, this.health?.mqtt_connected, this.status?.last_closed_day, this.status?.safety_level,
    ])
    if (now !== this.before) this.emit('changed')
    this.before = now
    this.emit('watched')
  }

  async #newRun(health, status) {
    this.sensors = await this.model.get('/sensors')
    await this.client?.endAsync(true)
    this.runId = health.run_id
    this.plantTime = status.plant_time ?? (status.last_closed_day && `${status.last_closed_day}T23:00:00`)
    this.fresh = {}
    this.alone = false
    // The broker keeps messages for this name while the backend restarts.
    this.client = this.connect(this.mqttUrl, { clientId: `backend-${this.runId}`, clean: false })
    this.client.on('connect', () => {
      const topics = [`biogas/${this.plant}/+`, this.#topic('orders/reply'), this.#topic('orders/state')]
      this.client.subscribe(topics, { qos: 1 }, (error) => { this.listening = !error })
    })
    this.client.on('close', () => { this.listening = false })
    this.client.on('message', (topic, payload) => {
      if (topic === this.#topic('orders/reply')) this.#answer(payload)
      else if (topic === this.#topic('orders/state')) this.#state(payload)
      else this.receive(topic, payload)
    })
    this.client.on('error', (error) => console.error(`sensors: ${error.message}`))
    console.log(`following run ${this.runId}`)
  }

  // ---------------------------------------------------------------- feed orders
  #topic(name) {
    return `biogas/${this.plant}/${name}`
  }

  send(name, message) {
    this.client.publish(this.#topic(name), JSON.stringify(message), { qos: 1 }, (error) => {
      if (error) console.error(`order not sent: ${error.message}`)
    })
  }

  #answer(payload) {
    try {
      const answer = JSON.parse(payload)
      if (typeof answer?.id === 'string') this.emit('answer', answer)
    } catch {
      console.error('the plant sent an answer that cannot be read')
    }
  }

  #state(payload) {
    try {
      const alone = JSON.parse(payload)?.alone === true
      if (alone === this.alone) return
      this.alone = alone
      this.emit('changed')
    } catch {
      console.error('the plant sent a state that cannot be read')
    }
  }

  // ---------------------------------------------------------------- sensor messages
  // The limits come from the model service, so both always agree on what is believable.
  // Turned-down messages are counted there and need no second report here.
  receive(topic, payload) {
    const sensor = topic.split('/').at(-1)
    const known = Object.hasOwn(this.sensors, sensor) ? this.sensors[sensor] : null
    if (!known) return false
    let message
    try {
      message = JSON.parse(payload)
    } catch {
      return false
    }
    const { time, value, source } = message ?? {}
    if (typeof time !== 'string' || !PLANT_TIME.test(time) || Number.isNaN(toMillis(time))) return false
    if (typeof value !== 'number' || value < known.low || value > known.high) return false
    if (this.plantTime && toMillis(time) > toMillis(this.plantTime) + DAY) return false
    if (sensor === 'heartbeat') {
      if (!this.plantTime || time > this.plantTime) this.plantTime = time
      return true
    }
    const row = { runId: this.runId, sensor, time, value, source: String(source ?? 'unknown').slice(0, 40) }
    this.waiting.push(row)
    if (!this.fresh[sensor] || time >= this.fresh[sensor].time) {
      this.fresh[sensor] = { value, time, source: row.source }
    }
    return true
  }

  async flush() {
    if (Object.keys(this.fresh).length || this.toldTime !== this.plantTime) {
      this.emit('readings', { plant_time: this.plantTime, sensors: this.fresh })
      this.fresh = {}
      this.toldTime = this.plantTime
    }
    if (this.flushing || !this.waiting.length) return
    this.flushing = true
    const rows = this.waiting
    this.waiting = []
    try {
      await this.db.addReadings(rows)
    } catch (error) {
      console.error(`database: ${error.message}. ${rows.length} readings wait for the next try.`)
      this.waiting = rows.concat(this.waiting).slice(-MAX_WAITING)
    } finally {
      this.flushing = false
    }
  }
}

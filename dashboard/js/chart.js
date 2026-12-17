// Charts and instruments, drawn as SVG at the real pixel size so text stays readable.
import { DAY, date, el, isoDay, millis, number } from './format.js'

const HOUR = 3600 * 1000
const MARGIN = { top: 14, right: 12, bottom: 26, left: 52 }

function niceTicks(top, count = 4) {
  const rough = (top || 1) / count
  const power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map((n) => n * power).find((n) => n >= rough)
  return Array.from({ length: Math.ceil((top || 1) / step) + 1 }, (_, i) => i * step)
}

function dateTicks(start, end, width) {
  const long = (end - start) / DAY > 75
  const ticks = []
  for (let time = start; time <= end; time += DAY) {
    const day = new Date(time).getUTCDate()
    if (long ? day === 1 : day % 7 === 1 && day < 29) ticks.push(time)
  }
  const skip = Math.ceil(ticks.length / Math.max(Math.floor(width / 62), 1))
  return ticks.filter((_, i) => i % skip === 0)
}

// A line with breaks where a value is missing.
export function linePath(points, x, y) {
  let path = ''
  let pen = 'M'
  for (const [time, value] of points) {
    if (value == null) {
      pen = 'M'
    } else {
      path += `${pen}${x(time).toFixed(1)} ${y(value).toFixed(1)}`
      pen = 'L'
    }
  }
  return path
}

// show() takes { start, end, top, label, legend, marks, rows }
//   legend  [[key, name]]
//   marks   function(plot) that returns the drawing
//   rows    Map of day -> [[key, name, value]], read out when pointing at a day
export class Chart {
  constructor(root, height) {
    this.height = height
    this.legend = el('ul', { class: 'legend' })
    this.window = el('div', { class: 'window', tabindex: 0, role: 'group' })
    this.tip = el('div', { class: 'tip', hidden: true })
    this.live = el('p', { class: 'hidden', 'aria-live': 'polite' })
    this.window.append(this.tip)
    root.append(this.legend, this.window, this.live)
    new ResizeObserver(() => this.#draw()).observe(this.window)

    this.window.addEventListener('pointermove', (event) => {
      if (!this.data) return
      const left = event.clientX - this.window.getBoundingClientRect().left
      this.#look(this.data.start + Math.round((left - MARGIN.left) / this.dayWidth) * DAY)
    })
    this.window.addEventListener('pointerleave', () => this.#look(null))
    this.window.addEventListener('blur', () => this.#look(null))
    this.window.addEventListener('keydown', (event) => this.#key(event))
  }

  show(data) {
    this.data = data
    this.window.setAttribute('aria-label', `${data.label}. Use the arrow keys to read single days.`)
    this.legend.replaceChildren(...data.legend.map(([key, name]) =>
      el('li', {}, el('span', { class: `key ${key}` }), name)))
    this.#draw()
  }

  #key(event) {
    if (event.key === 'Escape') this.#look(null)
    const step = { ArrowLeft: -1, ArrowRight: 1, PageUp: -7, PageDown: 7 }[event.key]
    if (!step || !this.data?.rows.size) return
    event.preventDefault()
    const days = [...this.data.rows.keys()].map(millis)
    const [first, last] = [days[0], days.at(-1)]
    // Forecasts leave gaps between the days, so look for the next day that has something.
    const next = this.at == null ? (step > 0 ? first : last) : this.at + step * DAY
    const found = step > 0 ? days.find((day) => day >= next) : days.findLast((day) => day <= next)
    this.#look(found ?? (step > 0 ? last : first), true)
  }

  #draw() {
    const width = this.window.clientWidth
    if (!this.data || width < 120) return
    const { start, end, top: highest, marks } = this.data
    const { top, left } = MARGIN
    const right = width - MARGIN.right
    const bottom = this.height - MARGIN.bottom
    const ticks = niceTicks(highest)
    this.dayWidth = (right - left) / ((end - start) / DAY)
    this.x = (time) => left + ((time - start) / DAY) * this.dayWidth
    const { x } = this
    const y = (value) => bottom - (value / ticks.at(-1)) * (bottom - top)
    this.hair = el('line', { class: 'hair', y1: top, y2: bottom, visibility: 'hidden' })
    const svg = el('svg', { width, height: this.height, 'aria-hidden': 'true' },
      ...ticks.map((value) => el('g', {},
        el('line', { class: value ? 'grid' : 'axis', x1: left, x2: right, y1: y(value), y2: y(value) }),
        el('text', { class: 'tick', x: left - 8, y: y(value) + 4, 'text-anchor': 'end' }, number(value)))),
      ...dateTicks(start, end, right - left).map((time) => el('text', {
        class: 'tick', x: x(time), y: this.height - 8, 'text-anchor': x(time) > right - 20 ? 'end' : 'middle',
      }, date(time))),
      ...marks({ x, y, dayWidth: this.dayWidth, top, bottom }),
      this.hair)
    this.window.querySelector('svg')?.remove()
    this.window.prepend(svg)
    this.#look(this.at)
  }

  #look(time, speak = false) {
    const day = time == null ? null : isoDay(time)
    const rows = this.data?.rows.get(day)
    this.at = rows ? time : null
    this.tip.hidden = !rows
    this.hair?.setAttribute('visibility', rows ? 'visible' : 'hidden')
    if (!rows) return
    const at = this.x(time)
    this.hair.setAttribute('x1', at)
    this.hair.setAttribute('x2', at)
    this.tip.replaceChildren(
      el('p', {}, date(day, 'full')),
      ...rows.map(([key, name, value]) =>
        el('p', {}, key && el('span', { class: `key ${key}` }), el('strong', {}, value), ` ${name}`)))
    const wide = this.tip.offsetWidth
    const left = at + 12 + wide > this.window.clientWidth ? at - 12 - wide : at + 12
    this.tip.style.transform = `translate(${Math.max(left, 0)}px, ${MARGIN.top}px)`
    if (speak) {
      this.live.textContent = `${date(day, 'full')}: ${rows.map(([, name, value]) => `${value} ${name}`).join(', ')}`
    }
  }
}

// One instrument: a fixed scale with the normal band, the last days as a trace, and a
// pointer at the newest value.
export class Instrument {
  constructor(root, { sensor, name, unit, digits, scale, hours }) {
    Object.assign(this, { sensor, unit, digits, scale, hours, points: [] })
    this.value = el('strong')
    this.state = el('p', { class: 'state' })
    this.window = el('div', { class: 'window' })
    this.box = el('div', { class: 'instrument' },
      el('h3', {}, name), el('p', { class: 'reading' }, this.value, ` ${unit}`), this.window, this.state)
    root.append(this.box)
    new ResizeObserver(() => this.#draw()).observe(this.window)
  }

  // limits: from the model service. now: plant time in ms. points: [[ms, value]]
  show({ limits, now, source, points }) {
    Object.assign(this, { limits, now, source })
    this.points = points.filter(([time]) => time > now - this.hours * HOUR)
    this.#draw()
  }

  #level(value, time) {
    const outside = ([low, high]) => (low != null && value < low) || (high != null && value > high)
    if (value == null || this.now - time >= this.limits.silent_after_hours * HOUR) return 'silent'
    if (outside(this.limits.stop)) return 'stop'
    if (outside(this.limits.reduce)) return 'reduce'
    if (this.stuck) return 'stuck'
    return outside(this.limits.normal) ? 'hold' : 'normal'
  }

  #draw() {
    const width = this.window.clientWidth
    if (!this.limits || width < 80) return
    const height = 168
    const [low, high] = this.scale
    const [left, right, top, bottom] = [40, width - 16, 10, height - 10]
    const y = (v) => bottom - ((Math.min(Math.max(v, low), high) - low) / (high - low)) * (bottom - top)
    const x = (time) => right - ((this.now - time) / (this.hours * HOUR)) * (right - left)
    const short = (v) => number(v, v % 1 ? 1 : 0)
    const { normal, reduce, stop } = this.limits
    const [from, to] = [normal[0] ?? low, normal[1] ?? high]
    const ticks = [...new Set([low, reduce[0], from, to, stop[1], high])].filter((v) => v != null)
    const crowded = (v) => [from, to].some((edge) => edge !== v && Math.abs(y(edge) - y(v)) < 13)
    const [time, value] = this.points.at(-1) ?? []
    const level = this.#level(value, time)

    this.window.replaceChildren(el('svg', { width, height, 'aria-hidden': 'true' },
      el('rect', { class: 'band', x: left, y: y(to), width: right - left, height: y(from) - y(to) }),
      ...ticks.map((v) => el('g', {},
        el('line', { class: 'grid', x1: left, x2: right, y1: y(v), y2: y(v) }),
        !crowded(v) && el('text', { class: 'tick', x: left - 6, y: y(v) + 4, 'text-anchor': 'end' }, short(v)))),
      el('path', { class: 'measured', d: linePath(this.points, x, y) }),
      value != null && el('path', { class: `pointer ${level}`, d: `M${right + 1} ${y(value)}l12 -7v14z` })))

    this.box.dataset.level = level
    this.value.textContent = number(value, this.digits)
    const word = {
      silent: time ? `Silent since ${date(time)}` : 'No value in the last 3 days',
      stuck: 'Probably stuck',
      normal: 'Normal',
    }[level] ?? (value > to ? 'Too high' : 'Too low')
    const wanted = normal[0] == null ? `up to ${short(to)}` : `${short(from)} to ${short(to)}`
    this.state.replaceChildren(el('b', {}, word), `. Normal is ${wanted}.`)
  }
}

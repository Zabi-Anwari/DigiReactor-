// Text helpers. Plant time has no time zone, so it is read and shown as UTC.
export const DAY = 24 * 3600 * 1000
export const millis = (time) => Date.parse(time.length === 10 ? `${time}T00:00:00Z` : `${time}Z`)
export const isoDay = (ms) => new Date(ms).toISOString().slice(0, 10)

const dates = (options) => new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', ...options })
const FORMATS = {
  short: dates({ day: 'numeric', month: 'short' }),
  full: dates({ day: 'numeric', month: 'long', year: 'numeric' }),
  clock: dates({
    weekday: 'short', day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit',
  }),
}
export const date = (time, format = 'short') =>
  FORMATS[format].format(typeof time === 'number' ? time : millis(time))

export const number = (value, digits = 0) => (value == null ? 'unknown'
  : value.toLocaleString('en-GB', { maximumFractionDigits: digits, minimumFractionDigits: digits }))
export const range = (low, high) => (low == null ? 'unknown' : `${number(low)} to ${number(high)}`)

// "5 % more", "15 % less", "no change"
export const change = (pct) => (pct === 0 ? 'no change' : `${number(Math.abs(pct))} % ${pct > 0 ? 'more' : 'less'}`)

// The model needs each material. The dashboard shows only their total.
export const FEEDS = ['pig_manure', 'cassava', 'bagasse', 'liquid_waste', 'other_organic']

const SVG = new Set(['svg', 'g', 'path', 'line', 'rect', 'circle', 'text'])

// Builds an element. Text is always set as text, never as HTML.
export function el(tag, attributes = {}, ...children) {
  const node = SVG.has(tag)
    ? document.createElementNS('http://www.w3.org/2000/svg', tag)
    : document.createElement(tag)
  for (const [name, value] of Object.entries(attributes)) {
    if (value != null && value !== false) node.setAttribute(name, value === true ? '' : value)
  }
  node.append(...children.filter((child) => child != null && child !== false))
  return node
}

// Changes text only when it differs, so screen readers are not told the same thing again.
export function say(node, text) {
  if (node.textContent !== text) node.textContent = text
}

export function fillTable(table, head, rows) {
  table.tHead?.remove()
  table.tBodies[0]?.remove()
  table.append(
    el('thead', {}, el('tr', {}, ...head.map((name) => el('th', { scope: 'col' }, name)))),
    el('tbody', {}, ...rows.map(([first, ...rest]) =>
      el('tr', {}, el('th', { scope: 'row' }, first), ...rest.map((cell) => el('td', {}, cell))))),
  )
}

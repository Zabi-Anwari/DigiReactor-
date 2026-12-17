// The process panel: a drawing of the digester with its live values, and one tile per control loop.
// Every loop has the same shape (level, action, why, values), whether rules or a trained model made it.
import { el, number, say } from './format.js'

const STATES = {
  none: ['–', 'No data'], ok: ['✓', 'OK'], tip: ['i', 'Tip'], check: ['▲', 'Check'], act: ['■', 'Act now'],
}
const ICONS = {
  feeding: 'M4 5h16l-5 7v6l-6 3v-9z',
  heating: 'M12 3a2.5 2.5 0 0 0-2.5 2.5v8.2a4.5 4.5 0 1 0 5 0V5.5A2.5 2.5 0 0 0 12 3zM12 10v7',
  buffer: 'M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3M8 15h8',
  gas: 'M12 3c3 4 6 6.5 6 10.5A6 6 0 0 1 6 13.5C6 10 9 9 9 6c1.5 1 2.5 2.5 3 4 1-2 0-5 0-7z',
  sensors: 'M5 12a7 7 0 0 1 14 0M8 12a4 4 0 0 1 8 0M12 12v9M9 21h6',
}
const LOOPS = ['feeding', 'heating', 'buffer', 'gas', 'sensors']
const DIGITS = { '%': 0, '°C': 1, h: 0, 'm³ a day': 0 }
const SOURCE = { assumed: 'assumed', simulated: 'simulated', replay: 'recorded' }

// SVG parts, also those whose names exist in HTML too (a, title).
function s(tag, attributes = {}, ...children) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag)
  for (const [name, value] of Object.entries(attributes)) if (value != null) node.setAttribute(name, value)
  node.append(...children.filter((child) => child != null))
  return node
}

const icon = (name) => el('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true', class: 'icon' }, el('path', { d: ICONS[name] }))
const tspan = (text, attributes = {}) => s('text', attributes, text ?? '')

// ------------------------------------------------------------------ drawing
// Where each loop sits in the drawing, for its status mark.
const MARKS = {
  feeding: [176, 40], heating: [706, 196], buffer: [706, 92], gas: [892, 36], sensors: [1160, 146],
}

function mark(loop, level) {
  const [glyph, label] = STATES[level] ?? STATES.none
  return s('a', { href: `#loop-${loop}`, class: `mark ${level}`, 'aria-label': `${loop}: ${label}` },
    s('circle', { cx: MARKS[loop][0], cy: MARKS[loop][1], r: 13 }),
    tspan(glyph, { x: MARKS[loop][0], y: MARKS[loop][1] + 5, 'text-anchor': 'middle' }))
}

export function drawPlant(holder, values, levels) {
  const t = values
  const svg = s('svg', { viewBox: '0 0 1200 236', role: 'img', 'aria-labelledby': 'plant-drawing-title' },
    s('title', { id: 'plant-drawing-title' }, 'Drawing of the digester with its latest values'),
    // pipes first, so the parts sit on top
    s('path', { class: 'pipe', d: 'M110 124V174H384' }),
    s('path', { class: 'pipe gas', d: 'M545 32V18H866V36' }),
    s('path', { class: 'pipe gas', d: 'M892 62H1010' }),
    s('path', { class: 'wire', d: 'M700 150H900Q940 150 960 172H1010' }),
    s('path', { class: 'wire', d: 'M866 88V128Q866 150 900 150' }),
    // feed hopper
    s('path', { class: 'part', d: 'M44 40H176L146 124H74Z' }),
    tspan('Feed', { class: 'name', x: 110, y: 26, 'text-anchor': 'middle' }),
    tspan(t.feed, { class: 'value', x: 110, y: 214, 'text-anchor': 'middle' }),
    tspan('last day', { class: 'small', x: 110, y: 232, 'text-anchor': 'middle' }),
    // digester with its dome and heater
    s('path', { class: 'part tank', d: 'M384 72A161 40 0 0 1 706 72V190Q706 206 690 206H400Q384 206 384 190Z' }),
    s('path', { class: 'liquid', d: 'M386 98H704V190Q704 204 690 204H400Q386 204 386 190Z' }),
    s('path', { class: 'heater', d: 'M420 192l12-10 12 10 12-10 12 10 12-10 12 10 12-10 12 10 12-10 12 10 12-10 12 10 12-10 12 10 12-10 12 10 12-10 12 10 12-10 12 10' }),
    tspan('Digester', { class: 'name', x: 545, y: 64, 'text-anchor': 'middle' }),
    tspan(t.temperature, { class: 'big', x: 545, y: 140, 'text-anchor': 'middle' }),
    tspan(t.chemistry, { class: 'value', x: 545, y: 166, 'text-anchor': 'middle' }),
    // gas meter and use
    s('circle', { class: 'part', cx: 866, cy: 62, r: 26 }),
    tspan('m³', { class: 'small', x: 866, y: 67, 'text-anchor': 'middle' }),
    tspan(t.gas, { class: 'value', x: 882, y: 112 }),
    tspan(t.methane, { class: 'small', x: 882, y: 130 }),
    s('rect', { class: 'part', x: 1010, y: 34, width: 150, height: 56, rx: 4 }),
    tspan('Gas use', { class: 'name', x: 1085, y: 67, 'text-anchor': 'middle' }),
    // gateway
    s('rect', { class: 'part', x: 1010, y: 146, width: 150, height: 52, rx: 4 }),
    tspan('Sensors and', { class: 'name', x: 1085, y: 168, 'text-anchor': 'middle' }),
    tspan('gateway', { class: 'name', x: 1085, y: 186, 'text-anchor': 'middle' }),
    ...LOOPS.map((loop) => mark(loop, levels[loop] ?? 'none')))
  holder.replaceChildren(svg)
}

// ------------------------------------------------------------------ tiles
function basis(values) {
  const rows = values.filter((v) => v.value != null)
  if (!rows.length) return null
  return el('dl', { class: 'basis' }, ...rows.map((v) => el('div', {},
    el('dt', {}, v.name),
    el('dd', {}, `${v.signed && v.value > 0 ? '+' : ''}${number(v.value, DIGITS[v.unit] ?? 2)}${v.unit ? ` ${v.unit}` : ''}`,
      SOURCE[v.source] && el('span', { class: 'source' }, SOURCE[v.source])))))
}

function tile(item, who) {
  const [glyph, label] = STATES[item.level] ?? STATES.none
  return el('article', { class: 'loop', id: `loop-${item.domain}`, 'data-level': item.level, 'aria-labelledby': `loop-${item.domain}-title` },
    el('header', {},
      icon(item.domain),
      el('h3', { id: `loop-${item.domain}-title` }, item.title),
      el('span', { class: 'state' }, el('span', { 'aria-hidden': 'true' }, glyph), label)),
    el('p', { class: 'action' }, item.action),
    item.why && el('p', { class: 'why' }, item.why),
    item.link && el('a', { class: 'why', href: item.link[0] }, item.link[1]),
    basis(item.based_on ?? []),
    el('p', { class: 'who' }, who, item.made_by === 'rules' ? '' : ` Made by ${item.made_by}.`))
}

// The feed loop comes from the feed advice. Its reasons stay in the advice at the top.
export function feedingItem(advice, title, control, reason) {
  const level = { stop: 'act', reduce: 'act', hold: 'check' }[advice?.safety_level]
    ?? (advice && advice.feed_change_pct !== 0 ? 'tip' : 'ok')
  return {
    domain: 'feeding', title: 'Feeding', level: advice ? level : 'none',
    action: advice ? title : 'No feed advice right now.',
    why: advice ? null : reason ?? 'It comes back when the model service answers.',
    link: advice ? ['#advice-title', 'Why: see the feed advice at the top'] : null,
    based_on: advice ? [
      { name: 'Feed change', value: advice.feed_change_pct, unit: '%', signed: true },
      { name: 'Expected gas', value: advice.gas_m3_day, unit: 'm³ a day' },
    ] : [],
    made_by: 'rules',
    who: control.automatic ? 'Automatic control sends the feed orders.'
      : control.possible ? 'You accept the advice, the system sends the order.'
        : 'A person changes the feed.',
  }
}

const PERSON = {
  heating: 'A person changes the heater setpoint.',
  buffer: 'A person adds buffer and takes samples.',
  gas: 'A person checks the gas line and meters.',
  sensors: 'A person cleans and calibrates the sensors.',
}

export function showLoops(holder, feeding, recommendations) {
  const items = [feeding, ...(recommendations?.items ?? [])]
  holder.replaceChildren(...items.map((item) => tile(item, item.who ?? PERSON[item.domain] ?? '')))
  return Object.fromEntries(items.map((item) => [item.domain, item.level]))
}

export function showUnwatched(holder, list) {
  if (!list?.length) return
  say(holder.querySelector('b'), 'Not watched, no sensor for it: ')
  holder.querySelector('span').replaceChildren(...list.flatMap((part, i) => [
    i ? ', ' : '', el('span', { class: 'part-name' }, part.name), ` (needs ${part.needs})`]), '.')
}

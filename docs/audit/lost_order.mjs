// The plant never answers a stop order. Does automatic control send it again? (plan, problem 4)
//
//     node docs/audit/lost_order.mjs
import { EventEmitter } from 'node:events'
import { Control } from '../../backend/src/control.js'

const sent = []
const saved = []
const live = Object.assign(new EventEmitter(), {
  runId: 1, health: {}, listening: true, plantTime: '2016-06-22T00:00:00',
  status: { last_closed_day: '2016-06-21', safety_level: 'stop' },
  send: (name) => sent.push(name),
})
const db = {
  setting: async () => 1,
  target: async () => 9000,
  decisions: async () => saved.slice(-1),
  addDecision: async (_run, advice) => { saved.push(advice); return advice },
}
const advice = { issue_day: '2016-06-21', safety_level: 'stop', feed_change_pct: -100, feed_plan: { '2016-06-22': { cassava: 0 } } }
const model = { get: async (path) => (path === '/advice' ? { ...advice } : live.status) }

const control = new Control({ db, model, live, possible: true })
for (let second = 0; second < 3600; second += 1) await control.step()
console.log(`One hour without an answer from the plant: ${sent.length} stop order sent`)

// Starts the backend on this computer only.
//
// Settings (environment or backend/.env):
//   DATABASE_URL  PostgreSQL address, made by scripts/project_database.py
//   MODEL_URL     default http://127.0.0.1:8000
//   MQTT_URL      default mqtt://127.0.0.1:1883
//   PORT          default 3000
//   CONTROL       on: accepted advice goes to the plant as a feed order. Default off,
//                 for a replay of real days, which cannot follow orders.
//   PLANT         MQTT name of the simulated digester, default hainan. Leave it: the replay and
//                 the demo send to hainan
//
// The main page shows the real digester. It stays empty until these are set:
//   REAL_MODEL_URL  model service of the real digester, for example http://127.0.0.1:8100
//   REAL_PLANT      its MQTT name, default farm. Its sensors send to biogas/<REAL_PLANT>/<sensor>
//   REAL_CONTROL    on: accepted advice is sent to the real digester as a feed order.
//                   Default off: the system only advises and a person changes the feed.
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { createApp } from './src/app.js'
import { Control } from './src/control.js'
import { Database } from './src/db.js'
import { Live } from './src/live.js'
import { ModelService } from './src/model.js'

const here = (path) => fileURLToPath(new URL(path, import.meta.url))
if (existsSync(here('.env'))) process.loadEnvFile(here('.env'))
const {
  DATABASE_URL,
  MODEL_URL = 'http://127.0.0.1:8000',
  MQTT_URL = 'mqtt://127.0.0.1:1883',
  PORT = '3000',
  CONTROL = 'off',
  PLANT = 'hainan',
  REAL_MODEL_URL,
  REAL_PLANT = 'farm',
  REAL_CONTROL = 'off',
} = process.env
if (!DATABASE_URL) {
  console.error('DATABASE_URL is missing. Run: python scripts/project_database.py start')
  process.exit(1)
}

const db = new Database(DATABASE_URL)
try {
  await db.prepare()
} catch (error) {
  console.error(`The database does not answer: ${error.message}`)
  process.exit(1)
}
if (REAL_MODEL_URL && REAL_PLANT === PLANT) {
  console.error('REAL_PLANT must differ from PLANT, or real and simulated readings would mix.')
  process.exit(1)
}

function digester(url, plant, possible, extra = {}) {
  const model = new ModelService(url)
  const live = new Live({ db, model, mqttUrl: MQTT_URL, plant })
  const control = new Control({ db, model, live, possible, ...extra })
  return { model, live, control }
}
const simulated = digester(MODEL_URL, PLANT, CONTROL === 'on')
const real = REAL_MODEL_URL ? digester(REAL_MODEL_URL, REAL_PLANT, REAL_CONTROL === 'on', {
  prefix: 'real.',
  whyNot: 'Feed orders to this digester are switched off (REAL_CONTROL). Change the feed by hand.',
}) : null
const digesters = [simulated, real].filter(Boolean)
await Promise.all(digesters.map(({ live }) => live.start()))

const app = createApp({ db, real, simulated, dashboard: here('../dashboard') })
const server = app.listen(Number(PORT), '127.0.0.1', (error) => {
  if (error) {
    console.error(`The backend cannot use port ${PORT}: ${error.message}`)
    process.exit(1)
  }
  console.log(`dashboard on http://127.0.0.1:${PORT} (real digester${real ? '' : ': none connected'}),`
    + ` simulated digester on http://127.0.0.1:${PORT}/simulated/`)
})

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, async () => {
    server.close()
    server.closeAllConnections()
    await Promise.all(digesters.map(({ live }) => live.stop()))
    await db.close()
    process.exit(0)
  })
}

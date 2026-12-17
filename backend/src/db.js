// PostgreSQL: long-term readings, operator decisions and settings.
import { readFile } from 'node:fs/promises'
import pg from 'pg'

// Plant time has no time zone. Keep it as text so nothing shifts it.
pg.types.setTypeParser(pg.types.builtins.TIMESTAMP, (text) => text.replace(' ', 'T'))
pg.types.setTypeParser(pg.types.builtins.DATE, (text) => text)

const DECISION = `id::int, decided_at, issue_day, action, feed_change_pct, safety_level, note, automatic, answer,
  coalesce((advice->>'restart')::boolean, false) AS restart`

export class Database {
  constructor(url) {
    this.pool = new pg.Pool({ connectionString: url, max: 5, connectionTimeoutMillis: 5000 })
    this.pool.on('error', (error) => console.error(`database: ${error.message}`))
  }

  async prepare() {
    await this.pool.query(await readFile(new URL('./schema.sql', import.meta.url), 'utf8'))
  }

  async isUp() {
    return this.pool.query('SELECT 1').then(() => true, () => false)
  }

  close() {
    return this.pool.end()
  }

  async addReadings(rows) {
    // A message can arrive twice, and one statement may not touch a row twice.
    const unique = [...new Map(rows.map((r) => [`${r.runId} ${r.sensor} ${r.time}`, r])).values()]
    if (!unique.length) return
    await this.pool.query(
      `INSERT INTO readings (run_id, sensor, time, value, source)
       SELECT * FROM unnest($1::bigint[], $2::text[], $3::timestamp[], $4::float8[], $5::text[])
       ON CONFLICT (run_id, sensor, time)
       DO UPDATE SET value = excluded.value, source = excluded.source`,
      ['runId', 'sensor', 'time', 'value', 'source'].map((key) => unique.map((r) => r[key])),
    )
  }

  async readings(runId, sensor, until, hours) {
    const { rows } = await this.pool.query(
      `SELECT time, value, source FROM readings
       WHERE run_id = $1 AND sensor = $2 AND time <= $3::timestamp
         AND time > $3::timestamp - make_interval(hours => $4)
       ORDER BY time`,
      [runId, sensor, until, hours],
    )
    return rows
  }

  async setting(name) {
    const { rows } = await this.pool.query('SELECT value FROM settings WHERE name = $1', [name])
    return rows[0]?.value ?? null
  }

  async setSetting(name, value) {
    await this.pool.query(
      'INSERT INTO settings VALUES ($1, $2) ON CONFLICT (name) DO UPDATE SET value = excluded.value',
      [name, JSON.stringify(value)],
    )
  }

  target() {
    return this.setting('target_m3_day')
  }

  // Returns the saved decision, or null if this advice was already decided.
  async addDecision(runId, advice, action, note, automatic = false) {
    const { rows } = await this.pool.query(
      `INSERT INTO decisions
         (run_id, advice_id, issue_day, action, feed_change_pct, safety_level, note, advice, automatic)
       VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
       ON CONFLICT (advice_id) DO NOTHING
       RETURNING ${DECISION}`,
      [runId, advice.id, advice.issue_day, action, advice.feed_change_pct,
        advice.safety_level, note, JSON.stringify(advice), automatic],
    )
    return rows[0] ?? null
  }

  // The newest accepted advice. Its answer is null until the plant has confirmed it.
  async newestOrder(runId) {
    const { rows } = await this.pool.query(
      `SELECT advice_id, issue_day, automatic, answer, advice->'feed_plan' AS feed_plan,
         extract(epoch FROM now() - decided_at)::float8 AS age_seconds
       FROM decisions WHERE run_id = $1 AND action = 'accepted' ORDER BY decisions.id DESC LIMIT 1`,
      [runId],
    )
    return rows[0] ?? null
  }

  async saveAnswer(runId, adviceId, answer) {
    const { rowCount } = await this.pool.query(
      'UPDATE decisions SET answer = $3 WHERE run_id = $1 AND advice_id::text = $2', [runId, adviceId, answer],
    )
    return rowCount > 0
  }

  async decisions(runId, limit = 50) {
    const { rows } = await this.pool.query(
      `SELECT ${DECISION}
       FROM decisions WHERE run_id = $1 ORDER BY decisions.id DESC LIMIT $2`,
      [runId, limit],
    )
    return rows
  }
}

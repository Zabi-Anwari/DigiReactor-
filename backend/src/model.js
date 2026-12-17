// Talks to the Python model service.
export class ModelError extends Error {
  constructor(message, status) {
    super(message)
    this.status = status
  }
}

export class ModelService {
  constructor(url, timeout = 15000) {
    this.url = url
    this.timeout = timeout
  }

  async #ask(path, options) {
    let response
    try {
      response = await fetch(this.url + path, { ...options, signal: AbortSignal.timeout(this.timeout) })
    } catch {
      throw new ModelError('The model service does not answer.', 503)
    }
    if (response.ok) return response.json()
    const { detail } = await response.json().catch(() => ({}))
    const text = Array.isArray(detail) ? detail.map((d) => d.msg).join('. ') : detail
    const ours = response.status === 422
    throw new ModelError(text ?? 'The model service failed.', ours ? 400 : 502)
  }

  get(path, query = {}) {
    const given = Object.entries(query).filter(([, value]) => value != null)
    const text = new URLSearchParams(given).toString()
    return this.#ask(text ? `${path}?${text}` : path)
  }

  post(path, body) {
    return this.#ask(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
  }
}

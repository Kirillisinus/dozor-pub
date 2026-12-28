// Обёртка над fetch: JSON, ApiError, обработка 401.

export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024
const MSG_TOO_BIG = 'Файл больше 10 МиБ'

export class ApiError extends Error {
  constructor(status, message, field = null) {
    super(message)
    this.status = status
    this.field = field
  }
}

let unauthorizedHandler = null

// Обработчик 401 задаётся в main.js (без импорта router — нет циклической зависимости)
export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = fn
}

// Общий разбор ответа: 204 → null, ошибка → ApiError (с полем field, если есть)
async function parseResponse(response, handle401) {
  if (response.status === 204) return null

  let data = null
  try {
    data = await response.json()
  } catch {
    data = null
  }

  if (!response.ok) {
    let detail = typeof data?.detail === 'string' ? data.detail : 'Ошибка сервера'
    // 413 от nginx приходит без JSON
    if (response.status === 413 && typeof data?.detail !== 'string') detail = MSG_TOO_BIG
    const field = typeof data?.field === 'string' ? data.field : null
    const error = new ApiError(response.status, detail, field)
    if (response.status === 401 && handle401 && unauthorizedHandler) unauthorizedHandler()
    throw error
  }
  return data
}

async function send(url, options, handle401) {
  let response
  try {
    response = await fetch(url, options)
  } catch (error) {
    // Отмена по таймеру (AbortController) — только у вызовов с signal
    if (options.signal && error?.name === 'AbortError') {
      throw new ApiError(0, 'Нет ответа от стенда')
    }
    throw new ApiError(0, 'Сервер недоступен')
  }
  return parseResponse(response, handle401)
}

export async function request(method, url, body, { handle401 = true, signal } = {}) {
  const options = { method, credentials: 'same-origin', headers: {} }
  if (signal) options.signal = signal
  if (body !== undefined && body !== null) {
    options.headers['Content-Type'] = 'application/json'
    options.body = JSON.stringify(body)
  }
  return send(url, options, handle401)
}

// Загрузка файла сырым телом (PUT), без multipart
export async function upload(url, file, maxBytes = MAX_UPLOAD_BYTES, tooBig = MSG_TOO_BIG) {
  if (file.size > maxBytes) throw new ApiError(413, tooBig)
  return send(url, { method: 'PUT', body: file, credentials: 'same-origin' }, true)
}

export const api = {
  get: (url, opts) => request('GET', url, undefined, opts),
  post: (url, body, opts) => request('POST', url, body, opts),
  patch: (url, body, opts) => request('PATCH', url, body, opts),
  put: (url, body, opts) => request('PUT', url, body, opts),
  delete: (url, body, opts) => request('DELETE', url, body, opts),
}

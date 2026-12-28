import assert from 'node:assert/strict'
import test from 'node:test'
import { api } from './api.js'

test('запрос доступных действий передаёт сигнал отмены без тела GET', async (t) => {
  const signal = new AbortController().signal
  const path = '/api/stand/controls?node_id=7'
  const controls = { general: ['bg_on'], target: ['node_up'] }
  const fetch = t.mock.method(globalThis, 'fetch', (url, options) => {
    const request = new Request(new URL(url, 'http://localhost'), options)
    assert.equal(request.method, 'GET')
    assert.equal(request.body, null)
    assert.equal(options.signal, signal)
    return Promise.resolve(Response.json(controls))
  })

  assert.deepEqual(await api.get(path, { signal }), controls)
  assert.equal(fetch.mock.callCount(), 1)
  assert.equal(fetch.mock.calls[0].arguments[0], path)
})

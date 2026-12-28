import assert from 'node:assert/strict'
import { beforeEach, test } from 'node:test'
import { createPinia, setActivePinia } from 'pinia'
import { api } from '../api.js'
import { useMapStore } from './map.js'

function snapshot(epoch, map_revision) {
  return { epoch, map_revision, edit: null, levels: [], rooms: [], nodes: [], links: [] }
}

beforeEach(() => setActivePinia(createPinia()))
test('сигналы объединяются, ответ прежней эпохи отбрасывается', async (context) => {
  let first
  let calls = 0
  context.mock.method(api, 'get', () => {
    calls += 1
    if (calls === 1) return new Promise((resolve) => { first = resolve })
    return Promise.resolve(snapshot('new', 3))
  })
  const store = useMapStore()
  const pending = store.load()
  store.refreshFor('new', 2)
  store.refreshFor('new', 3)
  first(snapshot('old', 100))
  await pending
  assert.equal(calls, 2)
  assert.equal(store.epoch, 'new')
  assert.equal(store.mapRevision, 3)
})

test('ответ 503 оставляет текущую карту и запускает повтор', async (context) => {
  const timer = context.mock.method(globalThis, 'setTimeout', () => 1)
  let calls = 0
  context.mock.method(api, 'get', async () => {
    calls += 1
    if (calls === 2) throw Object.assign(new Error('HTTP 503'), { status: 503 })
    return snapshot('e', calls === 1 ? 1 : 2)
  })
  const store = useMapStore()
  await store.load()
  await store.refreshFor('e', 2)
  assert.equal(store.mapRevision, 1)
  assert.equal(timer.mock.callCount(), 1)
  const [retry, delay] = timer.mock.calls[0].arguments
  assert.equal(delay, 3000)
  const fetch = context.mock.method(store, 'fetchSnapshot')
  retry()
  assert.equal(fetch.mock.callCount(), 1)
  await fetch.mock.calls[0].result
  assert.equal(calls, 3)
  assert.equal(store.mapRevision, 2)
})

test('ответ закрытой карты не заменяет новый снимок', async (context) => {
  let first
  let calls = 0
  context.mock.method(api, 'get', () => {
    calls += 1
    if (calls === 1) return new Promise((resolve) => { first = resolve })
    return Promise.resolve(snapshot('new', 2))
  })
  const store = useMapStore()
  const previous = store.load()
  store.stopRefresh()
  await store.load()
  first(snapshot('old', 99))
  await previous
  assert.equal(store.epoch, 'new')
  assert.equal(store.mapRevision, 2)
})

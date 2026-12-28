import assert from 'node:assert/strict'
import { beforeEach, test } from 'node:test'
import { createPinia, setActivePinia } from 'pinia'
import { useStreamStore } from './stream.js'

beforeEach(() => setActivePinia(createPinia()))

test('поздний тост использует свой курсор при переподключении', () => {
  const store = useStreamStore()
  store.beginReplay({ event_cursor: '60', notification_cursor: '10' })
  store.addNotification({ id: '10', event_id: '40' })
  assert.deepEqual(store.notifications, [])
  store.installSnapshot({
    epoch: 'e', revision: 1, map_revision: 2, nodes: [],
    event_cursor: '70', notification_cursor: '12',
    events: [{ id: '70' }],
    notifications: [{ id: '11', event_id: '45' }],
  })
  store.addNotification({ id: '11', event_id: '45' })
  store.addEvent({ id: '70' })
  assert.deepEqual(store.notifications, [{ id: '11', event_id: '45' }])
  assert.deepEqual(store.events, [{ id: '70' }])
  assert.equal(store.notificationCursor, '12')
})

test('история объединяет снимок со свежими SSE-точками и игнорирует закрытый паспорт', async (t) => {
  const store = useStreamStore()
  store.epoch = 'e'
  const requests = []
  t.mock.method(globalThis, 'fetch', (_url, { signal }) => new Promise((resolve) => {
    requests.push({ signal, resolve })
  }))
  const now = new Date()
  const first = { at: new Date(now - 1000).toISOString(), value: 0 }
  const gap = { at: now.toISOString(), value: null }
  const address = '10.10.0.2'
  const old = store.openHistory(1, '10.10.0.1')
  const active = store.openHistory(2, address)
  assert.ok(requests[0].signal.aborted)
  const snapshot = {
    epoch: 'e', node_id: 2, ip_address: address, revision: 3, as_of: now.toISOString(),
    utilization: [first], rtt: [],
  }
  const frame = {
    epoch: 'e', node: { node_id: 2, ip_address: address },
  }
  store.applyNode({ ...frame, revision: 3, history_points: { utilization: [{ ...first, value: 9 }] } })
  store.applyNode({ ...frame, revision: 4, history_points: { utilization: [gap] } })
  store.applyNode({
    ...frame, revision: 5, node: { ...frame.node, ip_address: '10.10.0.9' },
    history_points: { rtt: [gap] },
  })
  requests[1].resolve(Response.json(snapshot))
  await active
  requests[0].resolve(Response.json({ ...snapshot, node_id: 1, ip_address: '10.10.0.1' }))
  await old
  assert.deepEqual(store.history.utilization, [first, gap])
  assert.deepEqual(store.history.rtt, [])
  assert.equal(store.history.nodeId, 2)
})

import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createPinia, setActivePinia } from 'pinia'
import { api } from '../api.js'
import { useStandStore } from './stand.js'
import { useStreamStore } from './stream.js'

test('журнал сохраняет порядок и готовые замеры при запоздалых ответах', async (context) => {
  setActivePinia(createPinia())
  const stand = useStandStore()
  const stream = useStreamStore()
  const at = '2026-12-04T09:00:00.000Z'
  const down = { id: 1, at, node_id: 1, action: 'node_down', duration_s: null, ok: true }
  const up = { id: 2, at, node_id: 2, action: 'node_up', duration_s: null, ok: true }
  const history = { ...down, id: 3, duration_s: 4.2 }

  let sendHistory
  context.mock.method(api, 'get', () => new Promise((resolve) => { sendHistory = resolve }))
  const loading = stand.load()
  stand.addAction(up)
  stand.addAction({ ...down, duration_s: 7.5 })
  stand.addAction({ ...up, duration_s: 0 })
  stand.addAction(down)
  sendHistory({ enabled: true, background: false, actions: [history, up, down] })
  await loading
  stand.addAction(history)
  stand.addAction({ ...down, duration_s: 7.5 })

  assert.deepEqual(stand.actions.map(({ id, duration_s }) => [id, duration_s]), [
    [3, 4.2], [2, 0], [1, 7.5],
  ])
  assert.deepEqual(stream.notifications.map(({ message }) => message), [
    'Отказ обнаружен за 7,5 с',
    'Восстановление обнаружено за 0,0 с',
  ])
})

test('запоздалый POST после выхода не возвращает журнал и уведомление', async (context) => {
  setActivePinia(createPinia())
  const stand = useStandStore()
  let sendAction
  context.mock.method(api, 'post', () => new Promise((resolve) => { sendAction = resolve }))
  const running = stand.run('node_down', { node_id: 1 })
  stand.reset()
  sendAction({ id: 1, action: 'node_down', duration_s: 7.5, ok: true })
  await running

  assert.deepEqual(stand.actions, [])
  assert.deepEqual(useStreamStore().notifications, [])
})

test('замеры линий обновляют свои строки и уведомления', () => {
  setActivePinia(createPinia())
  const stand = useStandStore()
  const at = '2026-12-04T09:00:00.000Z'
  const down = { id: 1, at, link_id: 1, action: 'link_down', duration_s: null, ok: true }
  const up = { ...down, id: 2, action: 'link_up' }
  stand.addAction(down)
  stand.addAction(up)
  assert.deepEqual(stand.actions.map(({ duration_s }) => duration_s), [null, null])
  assert.deepEqual(useStreamStore().notifications, [])

  stand.addAction({ ...down, duration_s: 0 })
  stand.addAction({ ...up, duration_s: 1.5 })
  stand.addAction(up)
  assert.deepEqual(stand.actions.map(({ id, duration_s }) => [id, duration_s]), [[2, 1.5], [1, 0]])
  assert.deepEqual(useStreamStore().notifications.map(({ message }) => message), [
    'Обрыв линии обнаружен за 0,0 с',
    'Восстановление линии обнаружено за 1,5 с',
  ])
})

test('после загрузки журнала восстановление доступно для отключённого узла', async (context) => {
  setActivePinia(createPinia())
  const stand = useStandStore()
  const at = '2026-12-04T09:00:00.000Z'
  const down = { id: 2, at, node_id: 1, action: 'node_down', ok: true }
  const failedUp = { ...down, id: 3, action: 'node_up', ok: false }
  const otherUp = { ...failedUp, id: 4, node_id: 2, ok: true }
  context.mock.method(api, 'get', async () => ({
    enabled: true, background: false, actions: [otherUp, failedUp, down],
  }))

  await stand.load()
  assert.equal(stand.needsNodeRestore(1), true)
  assert.equal(stand.needsNodeRestore(2), false)
  assert.equal(stand.needsNodeRestore(3), false)

  stand.addAction({ ...failedUp, id: 5, at: '2026-12-04T08:59:59.000Z', ok: true })
  assert.equal(stand.needsNodeRestore(1), false)

  stand.addAction({ ...down, id: 6 })
  stand.addAction({ id: 7, at, action: 'restore_all', ok: true })
  assert.equal(stand.needsNodeRestore(1), false)
})

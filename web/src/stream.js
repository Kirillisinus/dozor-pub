// Один поток SSE на вкладку. Снимок согласуется с живыми кадрами по курсору и версии.
import { api } from './api.js'
import { useAuthStore } from './stores/auth.js'
import { useStandStore } from './stores/stand.js'
import { JOURNAL_EVENT_FRAMES, useStreamStore } from './stores/stream.js'

const RETRY_MS = 3000
const SILENCE_MS = 30000
let connection = null
let reconnectTimer = null
const profileListeners = new Set()

export function subscribeVkProfile(listener) {
  profileListeners.add(listener)
  return () => profileListeners.delete(listener)
}

function notifyVkProfile() {
  for (const listener of profileListeners) listener()
}

function armWatchdog(conn) {
  clearTimeout(conn.watchdog)
  conn.watchdog = setTimeout(() => reconnect(conn), SILENCE_MS)
}

function dispose(conn) {
  clearTimeout(conn.watchdog)
  clearTimeout(conn.snapshotTimer)
  conn.request?.abort()
  conn.source.close()
  connection = null
}

function reconnect(conn) {
  if (connection !== conn) return
  const checkSession = !conn.ready
  useStreamStore().connected = false
  dispose(conn)
  const timer = setTimeout(async () => {
    // У SSE нет HTTP-статуса на клиенте. Проверка сеанса перед повтором обрабатывает 401.
    if (checkSession) {
      try {
        await api.get('/api/auth/me')
      } catch {
        // После 401 общий обработчик выхода сбрасывает поток.
      }
    }
    if (reconnectTimer !== timer || connection) return
    reconnectTimer = null
    openStream()
  }, RETRY_MS)
  reconnectTimer = timer
}

function applyFrame(store, type, data) {
  if (JOURNAL_EVENT_FRAMES.includes(type)) store.addEvent(data)
  if (type === 'availability_notification') store.addNotification(data)
  if (type === 'map_changed') store.changeMap(data)
  if (type === 'link_traffic') store.applyTraffic(data)
  if (type === 'node_state') store.applyNode(data)
}

async function loadSnapshot(conn) {
  if (conn.request || connection !== conn) return
  const store = useStreamStore()
  const request = new AbortController()
  conn.request = request
  const query = new URLSearchParams({
    after_event_id: store.cursor,
    after_notification_id: store.notificationCursor,
  })
  try {
    const snapshot = await api.get(`/api/state?${query}`, { signal: request.signal })
    if (connection !== conn) return
    if (snapshot.epoch !== conn.ready.epoch) {
      reconnect(conn)
      return
    }
    store.installSnapshot(snapshot)
    for (const [type, data] of conn.buffer) applyFrame(store, type, data)
    conn.buffer = []
    conn.synchronized = true
    store.synchronization += 1
    store.connected = true
  } catch (error) {
    if (connection !== conn || error.status === 401) return
    store.connected = false
    conn.snapshotTimer = setTimeout(() => loadSnapshot(conn), RETRY_MS)
  } finally {
    conn.request = null
  }
}

function listen(conn, type, handle) {
  conn.source.addEventListener(type, (event) => {
    if (connection !== conn) return
    let data
    try {
      data = JSON.parse(event.data)
    } catch {
      return
    }
    armWatchdog(conn)
    handle(data)
  })
}

export function openStream() {
  if (connection) return
  clearTimeout(reconnectTimer)
  reconnectTimer = null
  const store = useStreamStore()
  const source = new EventSource('/api/stream')
  const conn = { source, ready: null, buffer: [], synchronized: false }
  connection = conn
  armWatchdog(conn)
  source.onerror = () => reconnect(conn)
  listen(conn, 'ready', (ready) => {
    if (conn.ready) return
    conn.ready = ready
    notifyVkProfile()
    if (store.cursor !== null && useAuthStore().isAdmin) useStandStore().load().catch(() => {})
    // Граница сохраняется даже при обрыве во время первой загрузки снимка.
    store.beginReplay(ready)
    loadSnapshot(conn)
  })
  for (const type of [
    'node_state', 'link_traffic', 'map_changed', ...JOURNAL_EVENT_FRAMES,
    'availability_notification',
  ]) {
    listen(conn, type, (data) => {
      if (data.epoch && conn.ready && data.epoch !== conn.ready.epoch) {
        reconnect(conn)
        return
      }
      if (conn.synchronized) applyFrame(store, type, data)
      else conn.buffer.push([type, data])
    })
  }
  listen(conn, 'heartbeat', () => {})
  listen(conn, 'vk_profile_changed', notifyVkProfile)
  listen(conn, 'vk_channel_changed', notifyVkProfile)
  listen(conn, 'stand_action', (row) => {
    if (useAuthStore().isAdmin) useStandStore().addAction(row)
  })
}

export function closeStream() {
  clearTimeout(reconnectTimer)
  reconnectTimer = null
  if (connection) dispose(connection)
  useStreamStore().$reset()
}

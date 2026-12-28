import { defineStore } from 'pinia'
import { api } from '../api.js'

export const JOURNAL_EVENT_FRAMES = ['availability_event', 'parameter_event', 'monitoring_event']

const HISTORY_SERIES = ['utilization', 'rtt']
const HOUR_MS = 60 * 60 * 1000
const RETRY_MS = 3000
const historyRequests = new WeakMap()

function mergePoints(previous, incoming, now) {
  const cutoff = now - HOUR_MS
  const points = new Map()
  for (const point of [...previous, ...incoming]) {
    if (Date.parse(point.at) >= cutoff) points.set(point.at, point)
  }
  return [...points.values()].sort((a, b) => a.at.localeCompare(b.at))
}

export function matchesLink(row, link) {
  return row.link_id === link.id &&
    row.node_a_id === link.node_a_id && row.node_b_id === link.node_b_id &&
    row.iface_a === link.iface_a && row.iface_b === link.iface_b
}

function addresses(nodes) {
  return new Map(nodes.map((node) => [node.id, node.ip_address]))
}

function newer(id, cursor) {
  return cursor === null || BigInt(id) > BigInt(cursor)
}

export const useStreamStore = defineStore('stream', {
  state: () => ({
    connected: true,
    epoch: null,
    revision: 0,
    cursor: null,
    notificationCursor: null,
    mapRevision: 0,
    synchronization: 0,
    nodes: {},
    history: null,
    linkTraffic: {},
    events: [],
    notifications: [],
  }),
  actions: {
    applyNode({ epoch, revision, node, history_points: points }) {
      if (epoch !== this.epoch || revision <= this.revision) return
      this.nodes[node.node_id] = node
      this.revision = revision
      const history = this.history
      if (!points || history?.epoch !== epoch || history.nodeId !== node.node_id ||
          history.address !== node.ip_address) return

      if (history.loading) {
        history.pending.push({ revision, points })
      } else if (revision > history.revision) {
        const now = Date.now()
        for (const series of HISTORY_SERIES) {
          history[series] = mergePoints(history[series], points[series] ?? [], now)
        }
      }
    },
    closeHistory() {
      historyRequests.get(this)?.abort()
      historyRequests.delete(this)
      this.history = null
    },
    async openHistory(nodeId, address) {
      this.closeHistory()
      const epoch = this.epoch
      if (!epoch) return
      const controller = new AbortController()
      historyRequests.set(this, controller)
      this.history = {
        nodeId, address, epoch, loading: true, error: null, pending: [],
        revision: 0, utilization: [], rtt: [],
      }
      const current = () => historyRequests.get(this) === controller && this.epoch === epoch
      while (current()) {
        try {
          const snap = await api.get(`/api/nodes/${nodeId}/monitoring/history`, {
            signal: controller.signal,
          })
          if (!current()) return
          if (snap.epoch !== epoch || snap.node_id !== nodeId || snap.ip_address !== address) {
            this.history.loading = false
            this.history.pending = []
            return
          }
          const history = this.history
          const now = Date.parse(snap.as_of)
          for (const series of HISTORY_SERIES) {
            const live = history.pending
              .filter((entry) => entry.revision > snap.revision)
              .flatMap((entry) => entry.points[series] ?? [])
            history[series] = mergePoints(snap[series], live, now)
          }
          history.revision = snap.revision
          history.pending = []
          history.loading = false
          return
        } catch (error) {
          if (!current()) return
          if (error.status !== 503) {
            this.history.loading = false
            this.history.pending = []
            this.history.error = error.message
            return
          }
          await new Promise((resolve) => setTimeout(resolve, RETRY_MS))
        }
      }
    },
    beginReplay(ready) {
      this.cursor ??= ready.event_cursor
      this.notificationCursor ??= ready.notification_cursor
    },
    addEvent(event) {
      if (!newer(event.id, this.cursor)) return
      this.events.push(event)
      this.cursor = event.id
    },
    addNotification(notification) {
      if (!newer(notification.id, this.notificationCursor)) return
      this.notifications.push(notification)
      this.notificationCursor = notification.id
    },
    changeMap({ epoch, map_revision: revision }) {
      if (epoch === this.epoch && revision > this.mapRevision) this.mapRevision = revision
    },
    applyTraffic({ epoch, revision, links }) {
      if (epoch !== this.epoch || revision <= this.revision) return
      for (const row of links) this.saveTraffic(row)
      this.revision = revision
    },
    saveTraffic(row) {
      this.linkTraffic[row.link_id] = { row, mapRevision: this.mapRevision }
    },
    reconcileTraffic(previous, next) {
      if (next.epoch !== this.epoch) return
      const currentLinks = new Map(next.links.map((link) => [link.id, link]))
      const oldAddresses = addresses(previous.nodes)
      const currentAddresses = addresses(next.nodes)
      for (const [id, { row, mapRevision }] of Object.entries(this.linkTraffic)) {
        if (mapRevision > next.map_revision) continue
        const link = currentLinks.get(row.link_id)
        const changedAddress = [row.node_a_id, row.node_b_id].some(
          (nodeId) => oldAddresses.has(nodeId) && oldAddresses.get(nodeId) !== currentAddresses.get(nodeId),
        )
        if (!link || !matchesLink(row, link) || (changedAddress && mapRevision < next.map_revision)) {
          delete this.linkTraffic[id]
        }
      }
    },
    installSnapshot(snapshot) {
      this.epoch = snapshot.epoch
      this.revision = snapshot.revision
      this.mapRevision = snapshot.map_revision
      this.nodes = Object.fromEntries(snapshot.nodes.map((node) => [node.node_id, node]))
      this.linkTraffic = {}
      for (const row of snapshot.link_traffic ?? []) this.saveTraffic(row)
      for (const event of snapshot.events) this.addEvent(event)
      for (const notification of snapshot.notifications) this.addNotification(notification)
      if (newer(snapshot.event_cursor, this.cursor)) this.cursor = snapshot.event_cursor
      if (newer(snapshot.notification_cursor, this.notificationCursor)) {
        this.notificationCursor = snapshot.notification_cursor
      }
    },
  },
})

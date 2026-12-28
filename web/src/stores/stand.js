import { defineStore } from 'pinia'
import { api, ApiError } from '../api.js'
import { useStreamStore } from './stream.js'

const MAX_ACTIONS = 50
const WAIT_MS = 60_000
const BACKGROUND_ACTIONS = ['bg_on', 'bg_off', 'restore_all']
const NODE_SWITCH_ACTIONS = ['node_down', 'node_up']
const MEASUREMENT_LABELS = {
  node_down: 'Отказ обнаружен',
  node_up: 'Восстановление обнаружено',
  link_down: 'Обрыв линии обнаружен',
  link_up: 'Восстановление линии обнаружено',
}

export function formatDuration(seconds) {
  return seconds == null ? '—' : seconds.toFixed(1).replace('.', ',')
}

export const useStandStore = defineStore('stand', {
  state: () => ({
    enabled: false,
    background: false,
    actions: [], // не больше 50, новые сверху
    seenMeasurements: new Set(),
    loadVersion: 0,
    runRequest: null,
    busy: null, // код выполняемого действия
    lastResult: null, // { ok, text }
  }),
  getters: {
    needsNodeRestore: (state) => (nodeId) => {
      let latest
      for (const row of state.actions) {
        const affectsNode = row.action === 'restore_all' ||
          (row.node_id === nodeId && NODE_SWITCH_ACTIONS.includes(row.action))
        if (row.ok && affectsNode && (!latest || row.id > latest.id)) latest = row
      }
      return latest?.action === 'node_down'
    },
  },
  actions: {
    async load() {
      const version = ++this.loadVersion
      const data = await api.get('/api/stand')
      if (version !== this.loadVersion) return
      this.enabled = data.enabled
      if (!data.enabled) {
        this.actions = []
        this.background = false
        return
      }
      this.mergeActions(data.actions, false, data.background)
    },
    mergeActions(rows, live, background = this.background) {
      const merged = new Map(this.actions.map((row) => [row.id, row]))
      for (const row of rows) {
        const previous = merged.get(row.id)
        if (row.duration_s != null && !this.seenMeasurements.has(row.id)) {
          this.seenMeasurements.add(row.id)
          if (live) {
            const label = MEASUREMENT_LABELS[row.action]
            useStreamStore().notifications.push({ message: `${label} за ${formatDuration(row.duration_s)} с` })
          }
        }
        if (row.duration_s != null || previous?.duration_s == null) merged.set(row.id, row)
      }
      this.actions = [...merged.values()]
        .sort((a, b) => b.at.localeCompare(a.at) || b.id - a.id)
        .slice(0, MAX_ACTIONS)
      const latest = this.actions.find((row) => row.ok && BACKGROUND_ACTIONS.includes(row.action))
      this.background = latest ? latest.action === 'bg_on' : background
    },
    addAction(row) {
      this.mergeActions([row], true)
    },
    // target: { node_id } или { link_id } или пусто для общих действий
    async run(action, target = {}) {
      this.busy = action
      this.lastResult = null
      const controller = new AbortController()
      this.runRequest = controller
      const timer = setTimeout(() => controller.abort(), WAIT_MS)
      try {
        const row = await api.post('/api/stand/actions', { action, ...target }, {
          signal: controller.signal,
        })
        if (this.runRequest !== controller) return
        this.lastResult = { ok: row.ok, text: row.result }
        this.addAction(row)
      } catch (error) {
        if (this.runRequest !== controller) return
        const text = error instanceof ApiError ? error.message : 'Ошибка запроса'
        this.lastResult = { ok: false, text }
      } finally {
        clearTimeout(timer)
        if (this.runRequest === controller) {
          this.runRequest = null
          this.busy = null
        }
      }
    },
    reset() {
      this.enabled = false
      this.background = false
      this.actions = []
      this.seenMeasurements.clear()
      this.loadVersion++
      this.runRequest?.abort()
      this.runRequest = null
      this.busy = null
      this.lastResult = null
    },
  },
})

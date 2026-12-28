import { defineStore } from 'pinia'
import { api, upload } from '../api.js'
import { placeText } from '../map/rooms.js'
import { useAuthStore } from './auth.js'
import { useStreamStore } from './stream.js'

// Файл карты (.zip) — до 50 МиБ, как на сервере
export const MAX_MAP_FILE_BYTES = 50 * 1024 * 1024
const RETRY_MS = 3000
const requests = new WeakMap()

function requestState(store) {
  if (!requests.has(store)) requests.set(store, { pending: null, target: null, force: 0 })
  return requests.get(store)
}

function reaches(data, target) {
  return !target || (data.epoch === target.epoch && data.map_revision >= target.map_revision)
}

function retry(store, state) {
  state.timer = setTimeout(() => {
    state.timer = null
    store.fetchSnapshot().catch(() => {})
  }, RETRY_MS)
}

export const useMapStore = defineStore('map', {
  state: () => ({
    levels: [],
    rooms: [],
    nodes: [],
    links: [],
    epoch: null,
    mapRevision: 0,
    loaded: false,
    // Сеанс редактирования на сервере (кто и когда начал) и были ли изменения в нём
    edit: null,
    dirty: false,
    savedMaps: [],
  }),
  getters: {
    // Карту правит текущий пользователь: изменения разрешены, видна его правка
    editing() {
      const auth = useAuthStore()
      return !!this.edit && this.edit.user_id === auth.user?.id
    },
    // Карту правит другой администратор — его имя
    editedBy() {
      return this.edit && !this.editing ? (this.edit.user_name ?? 'другой администратор') : null
    },
    levelById: (state) => (id) => state.levels.find((l) => l.id === id) ?? null,
    roomById: (state) => (id) => state.rooms.find((r) => r.id === id) ?? null,
    roomsOfLevel: (state) => (levelId) => state.rooms.filter((r) => r.level_id === levelId),
    // Место установки узла: по помещению на плане, иначе введённое вручную
    nodePlace() {
      return (node) =>
        placeText(
          this.levelById(node.level_id)?.name,
          this.roomById(node.room_id)?.name,
          node.location,
        )
    },
    // Подсказки для ручного ввода места: помещения всех уровней и уже введённые места
    placeSuggestions() {
      const set = new Set()
      for (const r of this.rooms) {
        const level = this.levelById(r.level_id)
        if (level) set.add(`${level.name}, ${r.name}`)
      }
      for (const n of this.nodes) if (n.location) set.add(n.location)
      return [...set].sort((a, b) => a.localeCompare(b, 'ru', { numeric: true }))
    },
    nodeById: (state) => (id) => state.nodes.find((n) => n.id === id) ?? null,
    nodesOfLevel: (state) => (levelId) => state.nodes.filter((n) => n.level_id === levelId),
    unplaced: (state) => state.nodes.filter((n) => n.level_id === null),
    // Линии, у которых оба конца размещены на уровне
    linksOfLevel() {
      return (levelId) =>
        this.links.filter(
          (k) =>
            this.nodeById(k.node_a_id)?.level_id === levelId &&
            this.nodeById(k.node_b_id)?.level_id === levelId,
        )
    },
    // Переходы: узел уровня → узел на другом уровне (уникальные пары)
    transitionsOfLevel() {
      return (levelId) => {
        const transitions = new Map()
        for (const k of this.links) {
          const a = this.nodeById(k.node_a_id)
          const b = this.nodeById(k.node_b_id)
          if (!a || !b) continue
          for (const [own, other] of [[a, b], [b, a]]) {
            if (own.level_id !== levelId || other.level_id === null || other.level_id === levelId)
              continue
            const key = `${own.id}:${other.level_id}`
            if (!transitions.has(key)) {
              transitions.set(key, { node: own, level: this.levelById(other.level_id), brokenLinks: [] })
            }
            if (k.physical_state === 'down') transitions.get(key).brokenLinks.push(k)
          }
        }
        return [...transitions.values()]
      }
    },
    linksOfNode() {
      return (nodeId) => {
        const result = []
        for (const k of this.links) {
          if (k.node_a_id !== nodeId && k.node_b_id !== nodeId) continue
          const own = k.node_a_id === nodeId
          const other = this.nodeById(own ? k.node_b_id : k.node_a_id)
          if (!other) continue
          result.push({
            link: k,
            other,
            ownIface: own ? k.iface_a : k.iface_b,
            otherIface: own ? k.iface_b : k.iface_a,
          })
        }
        return result
      }
    },
    // Интерфейсы узла, занятые линиями (кроме линии exceptLinkId)
    usedIfaces() {
      return (nodeId, exceptLinkId = null) => {
        const used = new Set()
        for (const k of this.links) {
          if (k.id === exceptLinkId) continue
          if (k.node_a_id === nodeId && k.iface_a) used.add(k.iface_a)
          if (k.node_b_id === nodeId && k.iface_b) used.add(k.iface_b)
        }
        return used
      }
    },
    linkTitle() {
      return (link) => {
        const end = (id, iface) => {
          const name = this.nodeById(id)?.name ?? '?'
          return iface ? `${name} ${iface}` : name
        }
        return `${end(link.node_a_id, link.iface_a)} — ${end(link.node_b_id, link.iface_b)}`
      }
    },
  },
  actions: {
    load() {
      requestState(this).force += 1
      return this.fetchSnapshot()
    },
    refreshFor(epoch, revision, force = false) {
      const state = requestState(this)
      if (state.target?.epoch !== epoch || revision > state.target.map_revision) {
        state.target = { epoch, map_revision: revision }
      }
      if (force) return this.load()
      if (reaches({ epoch: this.epoch, map_revision: this.mapRevision }, state.target)) return
      return this.fetchSnapshot()
    },
    fetchSnapshot() {
      const state = requestState(this)
      if (state.pending) return state.pending
      clearTimeout(state.timer)
      state.pending = this.readSnapshot(state).finally(() => { state.pending = null })
      return state.pending
    },
    async readSnapshot(state) {
      while (requestState(this) === state) {
        const { target, force } = state
        let data
        try {
          data = await api.get('/api/map')
        } catch (error) {
          if (requestState(this) !== state) return
          if (error.status !== 503) throw error
          retry(this, state)
          return
        }
        if (requestState(this) !== state) return
        if (force !== state.force) continue
        if (!reaches(data, state.target)) {
          if (target !== state.target) continue
          retry(this, state)
          return
        }
        if (data.epoch !== this.epoch || data.map_revision >= this.mapRevision) {
          this.installMap(data)
        }
        return
      }
    },
    stopRefresh() {
      clearTimeout(requestState(this).timer)
      requests.delete(this)
    },
    installMap(data) {
      useStreamStore().reconcileTraffic(this, data)
      // Сеанс продолжен после перезагрузки страницы: были ли изменения — неизвестно
      const resumed = !this.loaded && data.edit?.user_id === useAuthStore().user?.id
      this.$patch({
        edit: data.edit,
        levels: data.levels,
        rooms: data.rooms,
        nodes: data.nodes,
        links: data.links,
        epoch: data.epoch,
        mapRevision: data.map_revision,
        loaded: true,
        dirty: Boolean(data.edit) && (this.dirty || resumed),
      })
    },
    async changed() {
      this.dirty = true
      await this.load()
    },
    // Сеанс редактирования: снимок карты на сервере; «Отмена» возвращает к нему
    async beginEdit() {
      const resumed = this.editing
      await api.post('/api/map/edit')
      if (!resumed) this.dirty = false
      await this.load()
    },
    async saveEdit() {
      await api.post('/api/map/edit/save')
      this.dirty = false
      await this.load()
    },
    async cancelEdit() {
      await api.post('/api/map/edit/cancel')
      this.dirty = false
      await this.load()
    },
    // Сохранённые карты и файл карты
    async loadSavedMaps() {
      this.savedMaps = await api.get('/api/maps')
    },
    async saveMapAs(name) {
      await api.post('/api/maps', { name })
      await this.loadSavedMaps()
    },
    async deleteSavedMap(id) {
      await api.delete(`/api/maps/${id}`)
      await this.loadSavedMaps()
    },
    async openSavedMap(id) {
      const result = await api.post(`/api/maps/${id}/load`)
      await this.changed()
      return result
    },
    async importMap(file) {
      const result = await upload('/api/map/import', file, MAX_MAP_FILE_BYTES, 'Файл больше 50 МиБ')
      await this.changed()
      return result
    },
    async createLevel(name) {
      const level = await api.post('/api/levels', { name })
      await this.changed()
      return level
    },
    async renameLevel(id, name) {
      await api.patch(`/api/levels/${id}`, { name })
      await this.changed()
    },
    async moveLevel(id, direction) {
      await api.post(`/api/levels/${id}/move`, { direction })
      await this.changed()
    },
    async deleteLevel(id) {
      await api.delete(`/api/levels/${id}`)
      await this.changed()
    },
    // Возвращает { warning, rooms }: предупреждение о пропорциях и число помещений из плана
    async uploadPlan(id, file) {
      const result = await upload(`/api/levels/${id}/plan`, file)
      await this.changed()
      return { warning: result.warning, rooms: result.rooms }
    },
    async createRoom(levelId, data) {
      const room = await api.post(`/api/levels/${levelId}/rooms`, data)
      await this.changed()
      return room
    },
    async renameRoom(id, name) {
      await api.patch(`/api/rooms/${id}`, { name })
      await this.changed()
    },
    async deleteRoom(id) {
      await api.delete(`/api/rooms/${id}`)
      await this.changed()
    },
    async createNode(data) {
      const node = await api.post('/api/nodes', data)
      await this.changed()
      return node
    },
    async updateNode(id, data) {
      const node = await api.patch(`/api/nodes/${id}`, data)
      await this.changed()
      return node
    },
    async deleteNode(id) {
      await api.delete(`/api/nodes/${id}`)
      await this.changed()
    },
    async placeNode(id, levelId, x, y) {
      await api.patch(`/api/nodes/${id}/position`, { level_id: levelId, x, y })
      await this.changed()
    },
    async unplaceNode(id) {
      await api.delete(`/api/nodes/${id}/position`)
      await this.changed()
    },
    async createLink(data) {
      const link = await api.post('/api/links', data)
      await this.changed()
      return link
    },
    async updateLink(id, data) {
      const link = await api.patch(`/api/links/${id}`, data)
      await this.changed()
      return link
    },
    async deleteLink(id) {
      await api.delete(`/api/links/${id}`)
      await this.changed()
    },
  },
})

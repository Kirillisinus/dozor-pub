<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AvailabilityJournal from '../components/AvailabilityJournal.vue'
import LevelSwitcher from '../components/LevelSwitcher.vue'
import LinkCard from '../components/LinkCard.vue'
import MapLegend from '../components/MapLegend.vue'
import NodeForm from '../components/NodeForm.vue'
import NodePassport from '../components/NodePassport.vue'
import PlanMap from '../components/PlanMap.vue'
import RoomList from '../components/RoomList.vue'
import SavedMaps from '../components/SavedMaps.vue'
import StandPanel from '../components/StandPanel.vue'
import UiIcon from '../components/UiIcon.vue'
import UnplacedList from '../components/UnplacedList.vue'
import { useAuthStore } from '../stores/auth.js'
import { useMapStore } from '../stores/map.js'
import { useStandStore } from '../stores/stand.js'
import { matchesLink, useStreamStore } from '../stores/stream.js'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const store = useMapStore()
const standStore = useStandStore()
const journalOpen = defineModel('journalOpen', { type: Boolean, required: true })
const stream = useStreamStore()
const showTraffic = ref(true)

const message = ref('')
const selectedNodeId = ref(null)
const selectedLinkId = ref(null)
const selectedRoomId = ref(null)
// Режим редактирования — свой сеанс правки на сервере (переживает перезагрузку страницы)
const editMode = computed(() => store.editing)
const roomsMode = ref(false)
const mapsMode = ref(false)
// Панель управления стендом (функция 005): только администратор, если включена на сервере
const controlMode = ref(false)
const busy = ref(false)
const creatingNode = ref(false)

const SIDE_KEY = 'dozor.sideWidth'
const SIDE_MIN = 240
const SIDE_MAP_MIN = 200
const zoomTarget = ref(null)
const mapBody = ref(null)
const sidePanel = ref(null)
const stored = Number(localStorage.getItem(SIDE_KEY))
const sideWidth = ref(Number.isFinite(stored) && stored > 0 ? stored : null)
let drag = null

function resizeSide(width, separator) {
  const maxWidth = mapBody.value.clientWidth - separator.offsetWidth - SIDE_MAP_MIN
  const next = Math.max(SIDE_MIN, Math.min(Math.round(width), maxWidth))
  if (next === sidePanel.value.offsetWidth) return false
  sideWidth.value = next
  return true
}

function startResize(event) {
  if (event.button !== 0 || drag) return
  event.preventDefault()
  event.currentTarget.focus()
  event.currentTarget.setPointerCapture(event.pointerId)
  drag = {
    pointerId: event.pointerId,
    startX: event.clientX,
    startWidth: sidePanel.value.offsetWidth,
    preferredWidth: sideWidth.value,
  }
}

function moveResize(event) {
  if (drag?.pointerId !== event.pointerId || !event.currentTarget.offsetWidth) return
  resizeSide(drag.startWidth + drag.startX - event.clientX, event.currentTarget)
}

function finishResize(event) {
  if (drag?.pointerId !== event.pointerId) return
  if (event.type === 'pointerup' && event.currentTarget.offsetWidth) {
    if (sideWidth.value === drag.startWidth) sideWidth.value = drag.preferredWidth
    if (sideWidth.value !== drag.preferredWidth) {
      localStorage.setItem(SIDE_KEY, String(sideWidth.value))
    }
  } else {
    sideWidth.value = drag.preferredWidth
  }
  drag = null
}

function resizeByKey(event) {
  const step = event.shiftKey ? 50 : 10
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
  event.preventDefault()
  const width = sidePanel.value.offsetWidth + (event.key === 'ArrowLeft' ? step : -step)
  if (resizeSide(width, event.currentTarget)) localStorage.setItem(SIDE_KEY, String(sideWidth.value))
}
const fileInput = ref(null)

// При выходе из режима редактирования формы и разметка помещений закрываются
watch(editMode, (on) => {
  if (on) controlMode.value = false
  if (!on) {
    creatingNode.value = false
    roomsMode.value = false
    mapsMode.value = false
  }
})

async function editAction(action, done) {
  busy.value = true
  try {
    await action()
    message.value = done ?? ''
  } catch (e) {
    message.value = e.message
    // Сеанс мог закончиться (отменён из другой вкладки, перезагружены демо-данные)
    await store.load().catch(() => {})
  } finally {
    busy.value = false
  }
}

function beginEdit() {
  editAction(() => store.beginEdit())
}

function saveEdit() {
  editAction(() => store.saveEdit(), store.dirty ? 'Изменения карты сохранены' : '')
}

function cancelEdit() {
  if (store.dirty && !window.confirm('Отменить все изменения карты с начала редактирования?')) return
  editAction(() => store.cancelEdit(), store.dirty ? 'Изменения отменены' : '')
}

function toggleControl() {
  controlMode.value = !controlMode.value
}

function toggleMaps() {
  clearSelection()
  creatingNode.value = false
  roomsMode.value = false
  mapsMode.value = !mapsMode.value
}

// Текущий уровень — из адреса, иначе первый по порядку (R-16)
const currentLevel = computed(() => {
  const id = Number(route.query.level)
  return store.levelById(id) ?? store.levels[0] ?? null
})

const mapLoaded = ref(false)

function syncRoute() {
  const level = currentLevel.value
  if (mapLoaded.value && level && Number(route.query.level) !== level.id) {
    router.replace({ query: { ...route.query, level: level.id } })
  }
}

function openLinkedNode(value) {
  clearSelection()
  const id = typeof value === 'string' && /^[1-9]\d*$/.test(value) ? Number(value) : null
  const node = Number.isSafeInteger(id) ? store.nodeById(id) : null
  if (!node) {
    syncRoute()
    return
  }
  journalOpen.value = false
  controlMode.value = false
  mapsMode.value = false
  roomsMode.value = false
  selectNode(id)
  if (node.level_id === null || node.level_id === levelId.value) {
    syncRoute()
  }
}

onMounted(async () => {
  if (auth.isAdmin) standStore.load().catch(() => {})
  try {
    if (stream.epoch) await store.refreshFor(stream.epoch, stream.mapRevision, true)
    else await store.load()
    mapLoaded.value = true
    openLinkedNode(route.query.node_id)
  } catch (e) {
    message.value = e.message
  }
})

watch(() => route.query.node_id, (id) => {
  if (mapLoaded.value) openLinkedNode(id)
})

watch(
  () => [stream.epoch, stream.mapRevision, stream.synchronization],
  async ([epoch, revision, synchronized], previous) => {
    if (!epoch) return
    try {
      await store.refreshFor(epoch, revision, synchronized !== previous[2])
    } catch (error) {
      message.value = error.message
    }
  },
)
watch(currentLevel, syncRoute)
onUnmounted(() => store.stopRefresh())

const levelId = computed(() => currentLevel.value?.id ?? null)
const nodes = computed(() => (levelId.value === null ? [] : store.nodesOfLevel(levelId.value)))
const links = computed(() => (levelId.value === null ? [] : store.linksOfLevel(levelId.value)))
const linkTraffic = computed(() => {
  if (stream.epoch !== store.epoch) return {}
  const rows = {}
  for (const link of links.value) {
    const reading = stream.linkTraffic[link.id]
    if (reading && reading.mapRevision <= store.mapRevision && matchesLink(reading.row, link)) {
      rows[link.id] = reading.row
    }
  }
  return rows
})
const transitions = computed(() =>
  levelId.value === null ? [] : store.transitionsOfLevel(levelId.value),
)
const selectedNode = computed(() => store.nodeById(selectedNodeId.value))
const passportReading = computed(() => {
  const node = selectedNode.value
  const reading = node && stream.nodes[node.id]
  return reading?.ip_address === node?.ip_address ? reading : null
})
watch(
  [
    () => selectedNode.value?.id,
    () => selectedNode.value?.ip_address,
    editMode,
    () => stream.epoch,
    () => stream.synchronization,
  ],
  ([id, address, editing]) => {
    if (id == null || editing) stream.closeHistory()
    else void stream.openHistory(id, address)
  },
  { immediate: true },
)
onUnmounted(() => stream.closeHistory())
const selectedLink = computed(() => store.links.find((k) => k.id === selectedLinkId.value) ?? null)

// Выбран может быть один объект: узел или линия
function selectNode(id) {
  if (journalOpen.value) {
    journalOpen.value = false
    controlMode.value = false
    mapsMode.value = false
    roomsMode.value = false
  }
  selectedNodeId.value = id
  selectedLinkId.value = null
  creatingNode.value = false
  // Узел на другом уровне (например, из списка линий в детальной информации) — показать его уровень
  const node = store.nodeById(id)
  if (node?.level_id && node.level_id !== levelId.value) selectLevel(node.level_id)
}

function selectLink(id) {
  selectedLinkId.value = id
  selectedNodeId.value = null
  creatingNode.value = false
}

function clearSelection() {
  selectedNodeId.value = null
  selectedLinkId.value = null
  selectedRoomId.value = null
}

const levelRooms = computed(() =>
  levelId.value === null ? [] : store.roomsOfLevel(levelId.value),
)

function toggleRooms() {
  clearSelection()
  creatingNode.value = false
  mapsMode.value = false
  roomsMode.value = !roomsMode.value
}

// Новое помещение: рамка нарисована на карте — спросить название
function drawRoom(x1, y1, x2, y2) {
  const name = window.prompt('Название помещения, например «каб. 214»')
  if (name === null) return
  run(async () => {
    const room = await store.createRoom(levelId.value, { name, x1, y1, x2, y2 })
    selectedRoomId.value = room.id
  })
}

// Смена уровня: разметка продолжается на новом уровне, выделение снимается
// (кроме узла, ради которого уровень переключён)
watch(levelId, (id) => {
  const keep = store.nodeById(selectedNodeId.value)?.level_id === id ? selectedNodeId.value : null
  clearSelection()
  selectedNodeId.value = keep
  if (!currentLevel.value?.plan_url) roomsMode.value = false
})

function selectLevel(id) {
  router.replace({ query: { ...route.query, level: id } })
}

// Обёртка действий редактирования: ошибки — в строку сообщений
async function run(action) {
  try {
    await action()
  } catch (e) {
    message.value = e.message
  }
}

function addLevel() {
  const name = window.prompt('Название нового уровня')
  if (name === null) return
  run(async () => {
    const level = await store.createLevel(name)
    selectLevel(level.id)
  })
}

function renameLevel() {
  const name = window.prompt('Новое название уровня', currentLevel.value.name)
  if (name === null) return
  run(() => store.renameLevel(currentLevel.value.id, name))
}

function moveLevel(direction) {
  run(() => store.moveLevel(currentLevel.value.id, direction))
}

function deleteLevel() {
  const level = currentLevel.value
  const count = store.nodesOfLevel(level.id).length
  const tail = count > 0 ? ` Узлов на уровне: ${count} — они станут неразмещёнными.` : ''
  if (!window.confirm(`Удалить уровень «${level.name}»?${tail}`)) return
  run(async () => {
    await store.deleteLevel(level.id)
    const first = store.levels[0]
    if (first) selectLevel(first.id)
    else router.replace({ query: {} })
  })
}

const showSide = computed(
  () =>
    journalOpen.value ||
    controlMode.value ||
    editMode.value ||
    roomsMode.value ||
    mapsMode.value ||
    creatingNode.value ||
    selectedNode.value !== null ||
    selectedLink.value !== null,
)

watch(showSide, (show) => {
  if (!show && drag) {
    sideWidth.value = drag.preferredWidth
    drag = null
  }
})

function startCreateNode() {
  clearSelection()
  roomsMode.value = false
  mapsMode.value = false
  creatingNode.value = true
}

function onNodeCreated(node) {
  creatingNode.value = false
  selectedNodeId.value = node.id
}

function placeNode(id, x, y) {
  run(() => store.placeNode(id, currentLevel.value.id, x, y))
}

function pickPlan() {
  fileInput.value?.click()
}

function onPlanChosen(event) {
  const file = event.target.files[0]
  event.target.value = ''
  if (!file) return
  run(async () => {
    const { warning, rooms } = await store.uploadPlan(currentLevel.value.id, file)
    const parts = []
    if (warning) parts.push(warning)
    if (rooms > 0) parts.push(`Из плана загружено помещений: ${rooms}`)
    message.value = parts.join('. ')
  })
}
</script>

<template>
  <div class="map-view">
    <div class="map-view__bar ui-text">
      <div
        v-if="auth.isAdmin"
        class="map-view__actions"
      >
        <template v-if="editMode">
          <span class="map-view__status">Редактирование карты</span>
          <button
            type="button"
            class="ui-button ui-button--primary"
            :disabled="busy"
            @click="saveEdit"
          >
            Сохранить изменения
          </button>
          <button
            class="ui-button"
            type="button"
            :disabled="busy"
            @click="cancelEdit"
          >
            Отменить изменения
          </button>
        </template>
        <template v-else>
          <button
            class="ui-button"
            type="button"
            :disabled="busy"
            @click="beginEdit"
          >
            <UiIcon name="edit" />
            Редактирование
          </button>
          <button
            v-if="standStore.enabled"
            class="ui-button"
            type="button"
            :aria-pressed="controlMode"
            @click="toggleControl"
          >
            <UiIcon name="stand" />
            Панель управления
          </button>
          <span
            v-if="store.editedBy"
            class="map-view__status"
          >
            Карту сейчас редактирует {{ store.editedBy }}; изменения появятся после сохранения
          </span>
        </template>
      </div>
      <div class="map-view__navigation">
        <button
          type="button"
          class="ui-button"
          :aria-pressed="showTraffic"
          @click="showTraffic = !showTraffic"
        >
          Показывать трафик
        </button>
        <LevelSwitcher
          :levels="store.levels"
          :current-id="levelId"
          @select="selectLevel"
        />
        <div
          ref="zoomTarget"
          class="map-view__zoom"
        />
      </div>
    </div>
    <div
      v-if="auth.isAdmin && editMode"
      class="map-view__tools ui-text"
    >
      <div class="map-view__tool-group">
        <button
          class="ui-button ui-button--edit"
          type="button"
          @click="addLevel"
        >
          Добавить уровень
        </button>
        <template v-if="currentLevel">
          <button
            class="ui-button ui-button--edit"
            type="button"
            @click="renameLevel"
          >
            Переименовать
          </button>
          <button
            class="ui-button ui-button--edit"
            type="button"
            @click="moveLevel('up')"
          >
            Выше в списке
          </button>
          <button
            class="ui-button ui-button--edit"
            type="button"
            @click="moveLevel('down')"
          >
            Ниже в списке
          </button>
          <button
            class="ui-button ui-button--edit"
            type="button"
            @click="pickPlan"
          >
            {{ currentLevel.plan_url ? 'Заменить план' : 'Загрузить план' }}
          </button>
          <button
            class="ui-button ui-button--edit ui-button--danger"
            type="button"
            @click="deleteLevel"
          >
            Удалить уровень
          </button>
        </template>
      </div>
      <div class="map-view__tool-group">
        <button
          v-if="currentLevel?.plan_url"
          class="ui-button ui-button--edit"
          type="button"
          :aria-pressed="roomsMode"
          @click="toggleRooms"
        >
          Помещения
        </button>
        <button
          class="ui-button ui-button--edit"
          type="button"
          @click="startCreateNode"
        >
          Добавить узел
        </button>
        <button
          class="ui-button ui-button--edit"
          type="button"
          :aria-pressed="mapsMode"
          @click="toggleMaps"
        >
          Карты
        </button>
      </div>
      <input
        ref="fileInput"
        type="file"
        accept=".png,.jpg,.jpeg,.svg"
        hidden
        @change="onPlanChosen"
      >
    </div>
    <div
      v-if="message"
      class="map-view__message ui-text ui-value"
    >
      {{ message }}
      <button
        class="ui-button"
        type="button"
        aria-label="Закрыть сообщение"
        @click="message = ''"
      >
        ×
      </button>
    </div>
    <div
      ref="mapBody"
      class="map-view__body"
      :style="{ '--side-min': SIDE_MIN + 'px', '--map-min': SIDE_MAP_MIN + 'px' }"
    >
      <div class="map-view__map">
        <PlanMap
          class="map-view__plan"
          :zoom-target="zoomTarget"
          :level="currentLevel"
          :nodes="nodes"
          :links="links"
          :link-traffic="linkTraffic"
          :show-traffic="showTraffic"
          :transitions="transitions"
          :link-title="store.linkTitle"
          :has-levels="store.levels.length > 0"
          :is-admin="auth.isAdmin"
          :edit-mode="editMode"
          :selected-node-id="selectedNodeId"
          :selected-link-id="selectedLinkId"
          :rooms="levelRooms"
          :rooms-mode="roomsMode"
          :selected-room-id="selectedRoomId"
          @select-node="selectNode"
          @select-link="selectLink"
          @select-room="(id) => (selectedRoomId = id)"
          @draw-room="drawRoom"
          @clear-selection="clearSelection"
          @select-level="selectLevel"
          @move-node="placeNode"
          @place-node="placeNode"
        />
        <MapLegend />
      </div>
      <div
        class="map-view__resizer"
        :class="{ 'map-view__resizer--unused': !showSide }"
        role="separator"
        aria-orientation="vertical"
        aria-label="Ширина боковой панели"
        aria-controls="map-side-panel"
        tabindex="0"
        title="Потяните, чтобы изменить ширину панели"
        @pointerdown="startResize"
        @pointermove="moveResize"
        @pointerup="finishResize"
        @lostpointercapture="finishResize"
        @keydown="resizeByKey"
      />
      <aside
        id="map-side-panel"
        ref="sidePanel"
        class="map-view__side"
        :class="{ 'map-view__side--unused': !showSide, 'map-view__side--journal': journalOpen }"
        :style="{ '--side-width': sideWidth === null ? null : sideWidth + 'px' }"
      >
        <AvailabilityJournal
          v-if="journalOpen"
          @close="journalOpen = false"
        />
        <StandPanel
          v-if="controlMode"
          :node="selectedNode"
          :link="selectedLink"
          :links="selectedNode ? store.linksOfNode(selectedNode.id) : []"
          :node-by-id="store.nodeById"
          @close="toggleControl"
          @select-link="selectLink"
        />
        <SavedMaps
          v-else-if="mapsMode"
          @close="mapsMode = false"
          @message="(text) => (message = text)"
        />
        <RoomList
          v-else-if="roomsMode && levelId !== null"
          :level-id="levelId"
          :selected-id="selectedRoomId"
          @select="(id) => (selectedRoomId = id)"
          @close="toggleRooms"
          @error="(text) => (message = text)"
        />
        <NodeForm
          v-else-if="creatingNode"
          @saved="onNodeCreated"
          @cancel="creatingNode = false"
        />
        <NodePassport
          v-else-if="selectedNode"
          :key="selectedNode.id"
          :node="selectedNode"
          :reading="passportReading"
          :history="stream.history"
          :level-name="store.levelById(selectedNode.level_id)?.name ?? null"
          :links="store.linksOfNode(selectedNode.id)"
          :edit-mode="editMode"
          @close="selectedNodeId = null"
          @error="(text) => (message = text)"
          @select-node="selectNode"
        />
        <LinkCard
          v-else-if="selectedLink"
          :key="selectedLink.id"
          :link="selectedLink"
          :edit-mode="editMode"
          @close="selectedLinkId = null"
          @select-node="selectNode"
          @error="(text) => (message = text)"
        />
        <UnplacedList
          v-if="editMode && !roomsMode && !mapsMode"
          class="map-view__unplaced"
          :nodes="store.unplaced"
          :can-place="!!currentLevel?.plan_url"
        />
      </aside>
    </div>
  </div>
</template>

<style scoped>
.map-view {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-width: 0;
  background: var(--ui-canvas);
}

.map-view__bar,
.map-view__actions,
.map-view__navigation,
.map-view__tool-group,
.map-view__tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  min-width: 0;
  gap: var(--ui-space-2);
}

.map-view__bar,
.map-view__tools {
  padding: var(--ui-space-2) var(--ui-space-5);
  border-block-end: 1px solid var(--ui-line);
  background: var(--ui-bar);
}

.map-view__tool-group + .map-view__tool-group {
  border-inline-start: 1px solid var(--ui-line);
  padding-inline-start: var(--ui-space-3);
}

.map-view__navigation {
  justify-content: flex-end;
  margin-inline-start: auto;
}

.map-view__zoom {
  flex: none;
}

.level-switcher + .map-view__zoom {
  padding-inline-start: var(--ui-space-2);
  border-inline-start: 1px solid var(--ui-line);
}

.map-view__zoom :deep(.leaflet-control-zoom) {
  display: flex;
  float: none;
  margin: 0;
  border: 1px solid var(--ui-line-strong);
  border-radius: var(--ui-radius);
  box-shadow: none;
}

.map-view__zoom :deep(.leaflet-control-zoom a) {
  box-sizing: border-box;
  display: grid;
  place-items: center;
  width: var(--ui-control-height);
  height: var(--ui-control-height);
  border-block-end: 0;
  border-radius: 0;
}

.map-view__zoom :deep(.leaflet-control-zoom a:first-child) {
  border-inline-end: 1px solid var(--ui-line-strong);
  border-radius: calc(var(--ui-radius) - 1px) 0 0 calc(var(--ui-radius) - 1px);
}

.map-view__zoom :deep(.leaflet-control-zoom a:last-child) {
  border-radius: 0 calc(var(--ui-radius) - 1px) calc(var(--ui-radius) - 1px) 0;
}

.map-view__zoom :deep(.leaflet-control-zoom a:focus-visible) {
  outline: 2px solid var(--ui-focus);
  outline-offset: 3px;
  position: relative;
  z-index: 1;
}

.map-view__status {
  color: var(--ui-secondary);
  overflow-wrap: anywhere;
}

.map-view__message {
  padding: var(--ui-space-2) var(--ui-space-5);
  background: #fdecea;
  color: var(--ui-fault);
}

.map-view__body {
  --side-default: clamp(24rem, 24vw, 39rem);
  --separator-width: 6px;
  flex: 1;
  min-height: 240px;
  display: flex;
}

.map-view__map {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
}

.map-view__plan {
  flex: 1;
  height: auto;
  min-height: 0;
}

.map-view__unplaced {
  margin-block-start: var(--ui-space-4);
}

.map-view__side {
  box-sizing: border-box;
  flex: none;
  width: clamp(
    var(--side-min),
    var(--side-width, var(--side-default)),
    calc(100% - var(--map-min) - var(--separator-width))
  );
  min-width: 0;
  padding: var(--ui-space-3);
  overflow-y: auto;
  background: var(--ui-surface);
  overflow-wrap: anywhere;
}

.map-view__side:has(> :deep(.passport)),
.map-view__side:has(> :deep(.stand)),
.map-view__side--journal {
  padding: 0;
}

.map-view__side--unused,
.map-view__resizer--unused {
  display: none;
}

.map-view__side--journal {
  overflow: hidden;
}

.map-view__side--journal > :deep(:not(.availability-journal)) {
  display: none;
}

.map-view__side:has(> :deep(.passport)) .map-view__unplaced {
  margin-inline: var(--ui-space-5);
}

.map-view__resizer {
  flex: none;
  width: var(--separator-width);
  cursor: col-resize;
  background: var(--ui-line);
  touch-action: none;
}

.map-view__resizer:hover,
.map-view__resizer:focus-visible {
  background: var(--ui-focus);
}

.map-view__resizer:focus-visible {
  outline: 2px solid var(--ui-focus);
  outline-offset: -2px;
}

@media (max-width: 1100px) {
  .map-view__body {
    --side-default: clamp(20rem, 38vw, 26rem);
  }
}

@media (max-width: 850px) {
  .map-view__body {
    flex-direction: column;
  }

  .map-view__map {
    min-height: max(240px, 55svh);
  }

  .map-view__side {
    width: 100%;
    max-height: 60svh;
    border-block-start: 1px solid var(--ui-line);
  }

  .map-view__resizer {
    display: none;
  }

  .map-view__side--journal,
  .map-view__side:has(> :deep(.stand)) {
    max-height: none;
  }
}
</style>

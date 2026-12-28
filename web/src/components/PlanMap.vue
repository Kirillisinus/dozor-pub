<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { fromMap, toMap } from '../map/coords.js'
import { escapeHtml, linkStyle, nodeIconHtml } from '../map/icons.js'
import { roomAt } from '../map/rooms.js'

const props = defineProps({
  level: { type: Object, default: null },
  nodes: { type: Array, default: () => [] },
  links: { type: Array, default: () => [] },
  linkTraffic: { type: Object, default: () => ({}) },
  showTraffic: { type: Boolean, default: true },
  transitions: { type: Array, default: () => [] },
  linkTitle: { type: Function, required: true },
  zoomTarget: { type: HTMLElement, default: null },
  hasLevels: { type: Boolean, default: false },
  isAdmin: { type: Boolean, default: false },
  editMode: { type: Boolean, default: false },
  selectedNodeId: { type: Number, default: null },
  selectedLinkId: { type: Number, default: null },
  // Помещения текущего уровня и режим их разметки
  rooms: { type: Array, default: () => [] },
  roomsMode: { type: Boolean, default: false },
  selectedRoomId: { type: Number, default: null },
})
const emit = defineEmits([
  'select-node',
  'select-level',
  'select-link',
  'select-room',
  'clear-selection',
  'move-node',
  'place-node',
  'draw-room',
])

const el = ref(null)
let map = null
let overlay = null
let overlayKey = null
let fitZoom = 0
const content = L.layerGroup()
const linkLayer = L.layerGroup()
const TRAFFIC_PANE = 'traffic'
const trafficRenderer = L.svg({ pane: TRAFFIC_PANE })
const trafficLayer = L.layerGroup()
const speedFormat = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 3 })
// Помещения: над планом, но под линиями и значками узлов (своя панель)
const roomLayer = L.layerGroup()
const ROOM_PANE = 'rooms'
const ROOM_COLOR = '#1a73e8'
// Подсветка помещения под перетаскиваемым узлом и подпись «куда попадёт»
let hintRect = null
let hintLabel = null
// Рисуемый прямоугольник нового помещения
let draft = null

// Текущие слои карты: позиции узлов, маркеры, линии и переходы.
// Позиции меняются на лету при перетаскивании узла
let pos = new Map()
let nodeMarkers = new Map()
let linkViews = new Map()
let transitionMarkers = []

const HALO = '#ffffff'
const SELECT_COLOR = '#1a73e8'
// Подпись интерфейса — на этом расстоянии от узла (в пикселях экрана)
const LABEL_OFFSET_PX = 44

function dims() {
  return [props.level.plan_width, props.level.plan_height]
}

function hasPlan() {
  return !!(props.level && props.level.plan_url)
}

// Подложка пересоздаётся только при смене уровня или файла плана
function syncOverlay() {
  const key = hasPlan() ? `${props.level.id}|${props.level.plan_url}` : null
  if (key === overlayKey) return
  overlayKey = key
  if (overlay) {
    overlay.remove()
    overlay = null
  }
  if (!key) return
  const [w, h] = dims()
  const bounds = [
    [0, 0],
    [h, w],
  ]
  overlay = L.imageOverlay(props.level.plan_url, bounds).addTo(map)
  map.invalidateSize()
  // Каждый уровень открывается по размеру окна: масштаб прежнего уровня не наследуется.
  // Без анимации — иначе getZoom() вернёт ещё старое значение
  map.setMinZoom(-6)
  map.fitBounds(bounds, { animate: false })
  fitZoom = map.getZoom()
  map.setMinZoom(fitZoom - 1)
}

function intersects(a, b) {
  return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top
}

// Подписи узлов и линий видны, пока не накладываются на значки и друг на друга;
// порядок важности — подписи узлов, затем подписи линий
function updateLabels() {
  if (!map || !el.value) return
  const root = el.value
  const labels = [...root.querySelectorAll('.node-marker__label, .link-label')].filter(
    (l) => !l.classList.contains('label-hidden'),
  )
  for (const l of labels) l.classList.remove('label-off')
  const taken = [...root.querySelectorAll('.node-marker__icon, .transition-marker')].map((e) =>
    e.getBoundingClientRect(),
  )
  const ordered = [
    ...labels.filter((l) => l.classList.contains('node-marker__label')),
    ...labels.filter((l) => l.classList.contains('link-label')),
  ]
  for (const l of ordered) {
    const rect = l.getBoundingClientRect()
    if (taken.some((t) => intersects(rect, t))) l.classList.add('label-off')
    else taken.push(rect)
  }
}

function isRelated(link) {
  const id = props.selectedNodeId
  return id !== null && (link.node_a_id === id || link.node_b_id === id)
}

// Оформление линии: тонкая линия цвета состояния на белой подложке («обводке»),
// при наведении и у линий выбранного узла — чуть толще, выбранная линия — с синим ореолом
function styleLink(view) {
  const base = linkStyle(view.link.state)
  const selected = view.link.id === props.selectedLinkId
  const extra = selected ? 1.5 : view.hover || isRelated(view.link) ? 1 : 0
  const weight = base.weight + extra
  view.casing.setStyle({
    color: selected ? SELECT_COLOR : HALO,
    opacity: selected ? 0.35 : 0.9,
    weight: weight + (selected ? 8 : 3),
  })
  view.line.setStyle({ color: base.color, weight, dashArray: base.dashArray ?? null })
  if (selected) {
    view.casing.bringToFront()
    view.line.bringToFront()
    view.hit.bringToFront()
  }
  // Подписи интерфейсов: у выбранной линии и линий выбранного узла всегда,
  // у остальных — только при увеличении
  const show = selected || isRelated(view.link) || map.getZoom() >= fitZoom + 1
  for (const { marker } of view.labels) {
    marker.getElement()?.firstElementChild?.classList.toggle('label-hidden', !show)
  }
}

function placeLink(view) {
  const a = pos.get(view.link.node_a_id)
  const b = pos.get(view.link.node_b_id)
  for (const layer of [view.casing, view.line, view.hit]) layer.setLatLngs([a, b])
  view.traffic?.setLatLngs([a, b])
  const scale = map.getZoomScale(map.getZoom(), 0)
  const dy = b[0] - a[0]
  const dx = b[1] - a[1]
  const dist = Math.hypot(dy, dx)
  if (dist === 0) return
  const off = Math.min(LABEL_OFFSET_PX / scale, dist * 0.4) / dist
  for (const { marker, end } of view.labels) {
    const [from, sign] = end === 'a' ? [a, 1] : [b, -1]
    marker.setLatLng([from[0] + sign * dy * off, from[1] + sign * dx * off])
  }
}

function refreshLinks() {
  if (!map) return
  for (const view of linkViews.values()) {
    placeLink(view)
    styleLink(view)
  }
  updateLabels()
}

function applySelection() {
  for (const [id, marker] of nodeMarkers) {
    marker.getElement()?.classList.toggle('node-div-icon--selected', id === props.selectedNodeId)
  }
  refreshLinks()
}

function labelMarker(text) {
  return L.marker([0, 0], {
    interactive: false,
    icon: L.divIcon({
      html: `<div class="link-label">${escapeHtml(text)}</div>`,
      className: 'node-div-icon',
      iconSize: [0, 0],
    }),
  })
}

function updateTraffic(view) {
  const row = props.linkTraffic[view.link.id]
  const speed = row?.speed_mbps
  const broken = view.link.physical_state === 'down'
  const value = broken ? 'Обрыв линии' : speed == null ? 'Нет данных' : `${speedFormat.format(speed)} Мбит/с`
  view.hit.setTooltipContent(escapeHtml(`${props.linkTitle(view.link)}: ${value}`))
  if (broken || !props.showTraffic || !row?.direction || !(speed > 0)) {
    if (view.traffic) trafficLayer.removeLayer(view.traffic)
    view.traffic = null
    return
  }
  if (!view.traffic) {
    view.traffic = L.polyline(view.line.getLatLngs(), {
      renderer: trafficRenderer,
      className: 'link-traffic',
      interactive: false,
      color: HALO,
      weight: 1.5,
      dashArray: '4 6',
      lineCap: 'butt',
    }).addTo(trafficLayer)
  }
  const style = view.traffic.getElement()?.style
  if (style) {
    style.animationDuration = `${500 + 2000 / (1 + speed / 40)}ms`
    style.animationDirection = row.direction === 'b_to_a' ? 'reverse' : 'normal'
  }
}

function drawLink(k) {
  const view = {
    link: k,
    layers: L.layerGroup().addTo(linkLayer),
    hover: false,
    casing: L.polyline([], { interactive: false, lineCap: 'round' }),
    line: L.polyline([], { interactive: false, lineCap: 'round' }),
    // Невидимая широкая «зона попадания» для мыши
    hit: L.polyline([], { weight: 16, opacity: 0, bubblingMouseEvents: false }),
    labels: [],
  }
  view.hit
    .bindTooltip('', { sticky: true })
    .on('click', () => emit('select-link', k.id))
    .on('mouseover', () => {
      view.hover = true
      styleLink(view)
    })
    .on('mouseout', () => {
      view.hover = false
      styleLink(view)
    })
  view.casing.addTo(view.layers)
  view.line.addTo(view.layers)
  view.hit.addTo(view.layers)
  updateTraffic(view)
  for (const [end, iface] of [
    ['a', k.iface_a],
    ['b', k.iface_b],
  ]) {
    if (!iface) continue
    view.labels.push({ marker: labelMarker(iface).addTo(view.layers), end })
  }
  return view
}

function syncLinks() {
  const next = new Map()
  for (const link of props.links) {
    if (!pos.has(link.node_a_id) || !pos.has(link.node_b_id)) continue
    const view = linkViews.get(link.id)
    if (view && view.link.node_a_id === link.node_a_id && view.link.node_b_id === link.node_b_id &&
        view.link.iface_a === link.iface_a && view.link.iface_b === link.iface_b) {
      view.link = link
      updateTraffic(view)
      next.set(link.id, view)
    } else {
      next.set(link.id, drawLink(link))
    }
  }
  for (const [id, view] of linkViews) {
    if (next.get(id) !== view) {
      linkLayer.removeLayer(view.layers)
      if (view.traffic) trafficLayer.removeLayer(view.traffic)
    }
  }
  linkViews = next
}

function roomBounds(r) {
  const [w, h] = dims()
  return L.latLngBounds(toMap(r.x1, r.y1, w, h), toMap(r.x2, r.y2, w, h))
}

// Помещения видны только в режиме разметки: план и так показывает стены и номера
function drawRooms() {
  roomLayer.clearLayers()
  if (!props.roomsMode || !hasPlan()) return
  for (const r of props.rooms) {
    const selected = r.id === props.selectedRoomId
    L.rectangle(roomBounds(r), {
      pane: ROOM_PANE,
      interactive: false,
      color: ROOM_COLOR,
      weight: selected ? 3 : 1.5,
      dashArray: r.source === 'plan' ? '6 4' : null,
      fillColor: ROOM_COLOR,
      fillOpacity: selected ? 0.22 : 0.07,
    })
      .bindTooltip(escapeHtml(r.name), {
        permanent: true,
        direction: 'center',
        className: 'room-label',
        pane: ROOM_PANE,
      })
      .addTo(roomLayer)
  }
}

function clearHint() {
  hintRect?.remove()
  hintLabel?.remove()
  hintRect = hintLabel = null
}

// Подсказка при размещении узла: какое помещение получит узел в этой точке
function showHint(latlng) {
  if (!props.rooms.length) return
  const [w, h] = dims()
  const { x, y } = fromMap(latlng.lat, latlng.lng, w, h)
  const room = roomAt(props.rooms, x, y)
  clearHint()
  if (room) {
    hintRect = L.rectangle(roomBounds(room), {
      pane: ROOM_PANE,
      interactive: false,
      color: ROOM_COLOR,
      weight: 2,
      fillColor: ROOM_COLOR,
      fillOpacity: 0.12,
    }).addTo(map)
  }
  const text = room ? room.name : 'вне помещений'
  hintLabel = L.marker(latlng, {
    interactive: false,
    icon: L.divIcon({
      html: `<div class="room-hint${room ? '' : ' room-hint--none'}">${escapeHtml(text)}</div>`,
      className: 'node-div-icon',
      iconSize: [0, 0],
    }),
  }).addTo(map)
}

// Разметка помещения: нажать и протянуть рамку по плану. Короткий щелчок — выбор помещения
function onRoomMouseDown(e) {
  if (!props.roomsMode || !hasPlan() || e.originalEvent.button !== 0) return
  const start = e.latlng
  const startPoint = e.containerPoint
  draft = L.rectangle(L.latLngBounds(start, start), {
    pane: ROOM_PANE,
    interactive: false,
    color: ROOM_COLOR,
    weight: 2,
    dashArray: '4 3',
    fillOpacity: 0.1,
  }).addTo(map)
  const onMove = (ev) => draft?.setBounds(L.latLngBounds(start, ev.latlng))
  const onUp = (ev) => {
    map.off('mousemove', onMove)
    document.removeEventListener('mouseup', onUp)
    draft?.remove()
    draft = null
    const end = map.mouseEventToLatLng(ev)
    const endPoint = map.mouseEventToContainerPoint(ev)
    const [w, h] = dims()
    const a = fromMap(start.lat, start.lng, w, h)
    const b = fromMap(end.lat, end.lng, w, h)
    if (Math.abs(endPoint.x - startPoint.x) < 8 && Math.abs(endPoint.y - startPoint.y) < 8) {
      const room = roomAt(props.rooms, b.x, b.y)
      if (room) emit('select-room', room.id)
      else emit('clear-selection')
      return
    }
    emit('draw-room', a.x, a.y, b.x, b.y)
  }
  map.on('mousemove', onMove)
  document.addEventListener('mouseup', onUp)
}

function syncRoomsMode() {
  if (!map) return
  if (props.roomsMode) map.dragging.disable()
  else map.dragging.enable()
  el.value.classList.toggle('plan-map__canvas--rooms', props.roomsMode)
  drawRooms()
}

// Перетаскивание узла: линии и переходы следуют за ним сразу, на сервер — по отпусканию
function followDrag(nodeId, latlng) {
  showHint(latlng)
  pos.set(nodeId, [latlng.lat, latlng.lng])
  for (const view of linkViews.values()) {
    if (view.link.node_a_id === nodeId || view.link.node_b_id === nodeId) placeLink(view)
  }
  for (const t of transitionMarkers) {
    if (t.nodeId === nodeId) t.marker.setLatLng(latlng)
  }
}

function redrawContent() {
  content.clearLayers()
  pos = new Map()
  nodeMarkers = new Map()
  transitionMarkers = []
  if (!hasPlan()) {
    syncLinks()
    return
  }
  const [w, h] = dims()
  for (const n of props.nodes) {
    if (n.x === null || n.y === null) continue
    pos.set(n.id, toMap(n.x, n.y, w, h))
  }
  syncLinks()
  for (const n of props.nodes) {
    const p = pos.get(n.id)
    if (!p) continue
    const marker = L.marker(p, {
      icon: L.divIcon({
        html: nodeIconHtml(n),
        className: 'node-div-icon',
        iconSize: [0, 0],
      }),
      draggable: props.editMode && !props.roomsMode,
    })
    const tooltip = n.utilization_stale ? `${n.name} · Нет свежих данных о загрузке` : n.name
    marker.bindTooltip(escapeHtml(tooltip), { direction: 'top', offset: [0, -18] })
    marker.on('click', () => emit('select-node', n.id))
    marker.on('drag', () => followDrag(n.id, marker.getLatLng()))
    marker.on('dragend', () => {
      clearHint()
      const { lat, lng } = marker.getLatLng()
      const { x, y } = fromMap(lat, lng, w, h)
      emit('move-node', n.id, x, y)
      updateLabels()
    })
    marker.addTo(content)
    nodeMarkers.set(n.id, marker)
  }
  // Переходы на другие уровни — столбиком рядом с узлом
  const offsets = new Map()
  for (const t of props.transitions) {
    const p = pos.get(t.node.id)
    if (!p || !t.level) continue
    const i = offsets.get(t.node.id) ?? 0
    offsets.set(t.node.id, i + 1 + t.brokenLinks.length)
    const faults = t.brokenLinks.map((link) => `Обрыв линии · ${props.linkTitle(link)}`)
    const icon = L.divIcon({
      html: `<div class="transition-marker">→ ${escapeHtml(t.level.name)}
        ${faults.map((fault) => `<div class="transition-marker__fault">${escapeHtml(fault)}</div>`).join('')}
      </div>`,
      className: 'node-div-icon',
      iconSize: [0, 0],
      iconAnchor: [-22, -10 - i * 20],
    })
    const marker = L.marker(p, { icon })
      .on('click', () => emit('select-level', t.level.id))
      .addTo(content)
    transitionMarkers.push({ nodeId: t.node.id, marker })
  }
  applySelection()
}

function redraw() {
  if (!map) return
  syncOverlay()
  redrawContent()
  syncRoomsMode()
}

function placeZoomControl() {
  const control = map?.zoomControl.getContainer()
  if (control && props.zoomTarget && control.parentNode !== props.zoomTarget) {
    props.zoomTarget.appendChild(control)
  }
}

watch(() => props.zoomTarget, placeZoomControl, { flush: 'post' })

onMounted(() => {
  map = L.map(el.value, {
    crs: L.CRS.Simple,
    zoomSnap: 0.25,
    zoomDelta: 0.5,
    minZoom: -6,
    maxZoom: 3,
    attributionControl: false,
  })
  map.setView([0, 0], 0)
  placeZoomControl()
  map.createPane(ROOM_PANE).style.zIndex = 450
  const pane = map.createPane(TRAFFIC_PANE)
  pane.style.zIndex = 410
  pane.style.pointerEvents = 'none'
  roomLayer.addTo(map)
  linkLayer.addTo(map)
  trafficLayer.addTo(map)
  content.addTo(map)
  map.on('zoomend resize', refreshLinks)
  map.on('click', () => {
    if (!props.roomsMode) emit('clear-selection')
  })
  map.on('mousedown', onRoomMouseDown)
  el.value.addEventListener('dragover', onDragOver)
  el.value.addEventListener('dragleave', clearHint)
  el.value.addEventListener('drop', onDrop)
  // Боковая панель меняет ширину карты — Leaflet должен пересчитать размер
  resizeObserver = new ResizeObserver(() => map?.invalidateSize())
  resizeObserver.observe(el.value)
  redraw()
})

// Перенос узла из списка неразмещённых на план
function onDragOver(event) {
  if (!props.editMode || !hasPlan()) return
  event.preventDefault()
  showHint(map.mouseEventToLatLng(event))
}

function onDrop(event) {
  clearHint()
  if (!props.editMode || !hasPlan()) return
  event.preventDefault()
  const id = Number(event.dataTransfer.getData('text/plain'))
  if (!Number.isInteger(id)) return
  const { lat, lng } = map.mouseEventToLatLng(event)
  const [w, h] = dims()
  const { x, y } = fromMap(lat, lng, w, h)
  emit('place-node', id, x, y)
}

let resizeObserver = null

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  if (map) {
    map.remove()
    map = null
  }
})

watch(
  () => [
    props.level,
    props.nodes,
    props.links,
    props.transitions,
    props.editMode,
    props.roomsMode,
  ],
  redraw,
  { deep: true },
)
watch(() => [props.selectedNodeId, props.selectedLinkId], applySelection)
watch(() => [props.linkTraffic, props.showTraffic], () => {
  for (const view of linkViews.values()) updateTraffic(view)
})
watch(() => [props.rooms, props.selectedRoomId], drawRooms, { deep: true })
</script>

<template>
  <div class="plan-map">
    <div
      ref="el"
      class="plan-map__canvas"
    />
    <div
      v-if="!hasLevels"
      class="plan-map__empty"
    >
      Уровни не созданы
      <small v-if="isAdmin">Включите редактирование и добавьте уровень</small>
    </div>
    <div
      v-else-if="level && !level.plan_url"
      class="plan-map__empty"
    >
      План не загружен
    </div>
  </div>
</template>

<style scoped>
.plan-map {
  position: relative;
  width: 100%;
  height: 100%;
}

.plan-map__canvas {
  width: 100%;
  height: 100%;
  background: #fafafa;
}

.plan-map__empty {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  font-size: 1.4rem;
  color: #555;
  pointer-events: none;
  z-index: 1000;
}

.plan-map__empty small {
  font-size: 0.9rem;
  margin-top: 6px;
}
</style>

<style>
.node-div-icon {
  background: none;
  border: none;
}

.node-marker {
  position: absolute;
  left: -16px;
  top: -16px;
  width: 32px;
  text-align: center;
}

.node-marker__icon {
  position: relative;
  width: 32px;
  height: 32px;
  box-sizing: border-box;
  padding: 3px;
  background: #fff;
  border: 1px solid #888;
  border-radius: 4px;
}

.node-marker__state {
  position: absolute;
  right: -7px;
  top: -7px;
  line-height: 0;
}

.node-marker__label {
  position: absolute;
  left: 50%;
  top: 34px;
  transform: translateX(-50%);
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 600;
  color: #222;
  background: rgba(255, 255, 255, 0.9);
  padding: 0 3px;
}

.label-off {
  visibility: hidden;
}

.label-hidden {
  display: none;
}

.plan-map__canvas--rooms {
  cursor: crosshair;
}

.leaflet-tooltip.room-label {
  background: rgba(255, 255, 255, 0.85);
  border: none;
  box-shadow: none;
  color: #1a4f9c;
  font-size: 12px;
  font-weight: 600;
  padding: 0 4px;
}

.room-hint {
  position: absolute;
  left: 22px;
  top: 14px;
  white-space: nowrap;
  font-size: 12px;
  font-weight: 600;
  color: #fff;
  background: #1a73e8;
  border-radius: 3px;
  padding: 1px 6px;
}

.room-hint--none {
  background: #6b7280;
}

.node-div-icon--selected .node-marker__icon {
  outline: 3px solid #1a73e8;
  outline-offset: 1px;
}

.link-traffic {
  animation: stroke-flow 1s linear infinite;
}

@keyframes stroke-flow {
  to {
    stroke-dashoffset: -10;
  }
}

.link-label {
  position: absolute;
  transform: translate(-50%, -50%);
  white-space: nowrap;
  font-size: 11px;
  line-height: 14px;
  color: #444;
  background: rgba(255, 255, 255, 0.95);
  border: 1px solid #d0d4d9;
  border-radius: 7px;
  padding: 0 5px;
  pointer-events: none;
}

.transition-marker {
  position: absolute;
  white-space: nowrap;
  font-size: 11px;
  background: #fff;
  border: 1px solid #6d8bb8;
  border-radius: 3px;
  padding: 1px 5px;
  cursor: pointer;
}
</style>

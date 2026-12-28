<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { STATE_ICONS, STATE_LABELS, TYPE_LABELS } from '../map/icons.js'
import { useMapStore } from '../stores/map.js'
import IfaceSelect from './IfaceSelect.vue'
import NodeForm from './NodeForm.vue'

const props = defineProps({
  node: { type: Object, required: true },
  reading: { type: Object, default: null },
  history: { type: Object, default: null },
  levelName: { type: String, default: null },
  links: { type: Array, default: () => [] },
  editMode: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'error', 'select-node'])

const store = useMapStore()
const editing = ref(false)
const state = computed(() => props.reading?.state ?? props.node.state)
const blockedBy = computed(() => props.reading?.blocked_by?.join(', '))
const metrics = computed(() => (props.node.ip_address ? props.reading : null))
const rttFormat = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
const lossFormat = new Intl.NumberFormat('ru-RU', {
  style: 'percent',
  maximumFractionDigits: 1,
})
const timeFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'medium' })

const dash = (v) => (v ? v : '—')

const uptime = computed(() => {
  const uptimeSeconds = props.reading?.snmp?.uptime_s
  if (uptimeSeconds == null) return '—'
  const seconds = Math.floor(uptimeSeconds)
  const days = Math.floor(seconds / 86400)
  const clock = [Math.floor(seconds / 3600) % 24, Math.floor(seconds / 60) % 60, seconds % 60]
    .map((part) => String(part).padStart(2, '0')).join(':')
  return days ? `${days} д ${clock}` : clock
})

const minutes = ref(5)
const now = ref(Date.now())
const canvas = ref(null)
const tickFormat = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' })
const shortTickFormat = new Intl.DateTimeFormat('ru-RU', {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
})
const timeTickSteps = { 1: 15_000, 5: 60_000, 10: 120_000, 15: 180_000, 60: 900_000 }
let chart
let chartTimer

function updateChart() {
  if (!chart) return
  const end = now.value
  const start = end - minutes.value * 60_000
  chart.options.scales.x.min = start
  chart.options.scales.x.max = end
  for (const dataset of chart.data.datasets) {
    dataset.data = (props.history?.[dataset.yAxisID] ?? [])
      .map(({ at, value }) => ({ x: Date.parse(at), y: value }))
      .filter(({ x }) => x >= start && x <= end)
    const peak = dataset.data.reduce((highest, { y }) => Math.max(highest, y ?? 0), 0)
    chart.options.scales[dataset.yAxisID].max = peak > 0 ? peak / 0.8 : 1
  }
  chart.update('none')
}

onMounted(async () => {
  const { Chart, Legend, LinearScale, LineController, LineElement, PointElement, Tooltip } =
    await import('chart.js')
  if (!canvas.value) return
  Chart.register(Legend, LinearScale, LineController, LineElement, PointElement, Tooltip)
  chart = new Chart(canvas.value, {
    type: 'line',
    data: {
      datasets: [
        { label: 'Загрузка, %', yAxisID: 'utilization', borderColor: '#1466a5' },
        { label: 'RTT, мс', yAxisID: 'rtt', borderColor: '#a34d1d' },
      ],
    },
    options: {
      animation: false,
      locale: 'ru-RU',
      maintainAspectRatio: false,
      spanGaps: false,
      parsing: false,
      elements: { line: { borderWidth: 2 }, point: { radius: 2 } },
      plugins: { tooltip: { callbacks: { title: ([point]) => timeFormat.format(point.parsed.x) } } },
      scales: {
        x: {
          type: 'linear',
          afterBuildTicks(scale) {
            const step = timeTickSteps[minutes.value]
            scale.ticks = []
            for (let value = Math.ceil(scale.min / step) * step; value <= scale.max; value += step) {
              scale.ticks.push({ value })
            }
          },
          ticks: {
            callback: (value) => (minutes.value === 1 ? shortTickFormat : tickFormat).format(value),
          },
        },
        utilization: {
          axis: 'y', position: 'left', min: 0,
          ticks: { maxTicksLimit: 6, includeBounds: false },
          title: { display: true, text: '%' },
        },
        rtt: {
          min: 0, position: 'right', grid: { drawOnChartArea: false },
          ticks: { maxTicksLimit: 6, includeBounds: false },
          title: { display: true, text: 'мс' },
        },
      },
    },
  })
  updateChart()
  chartTimer = setInterval(() => { now.value = Date.now() }, 1000)
})
watch([() => props.history?.utilization, () => props.history?.rtt, minutes, now], updateChart)
onUnmounted(() => {
  clearInterval(chartTimer)
  chart?.destroy()
})

async function run(action) {
  try {
    await action()
  } catch (e) {
    emit('error', e.message)
  }
}

// Добавление линии (FR-022)
const addingLink = ref(false)
const linkForm = ref({ otherId: '', ownIface: '', otherIface: '' })
const linkError = ref('')

const otherNodes = computed(() =>
  store.nodes
    .filter((n) => n.id !== props.node.id)
    .sort((a, b) => a.name.localeCompare(b.name, 'ru')),
)

function startAddLink() {
  linkForm.value = { otherId: '', ownIface: '', otherIface: '' }
  linkError.value = ''
  editLinkId.value = null
  addingLink.value = true
}

async function saveLink() {
  if (linkForm.value.otherId === '') {
    linkError.value = 'Выберите узел'
    return
  }
  try {
    await store.createLink({
      node_a_id: props.node.id,
      node_b_id: Number(linkForm.value.otherId),
      iface_a: linkForm.value.ownIface,
      iface_b: linkForm.value.otherIface,
    })
    addingLink.value = false
  } catch (e) {
    linkError.value = e.message
  }
}

// Изменение интерфейсов существующей линии
const editLinkId = ref(null)
const editForm = ref({ ownIface: '', otherIface: '' })

function startEditLink(item) {
  addingLink.value = false
  linkError.value = ''
  editForm.value = { ownIface: item.ownIface ?? '', otherIface: item.otherIface ?? '' }
  editLinkId.value = item.link.id
}

async function saveEditLink(item) {
  const own = item.link.node_a_id === props.node.id
  const { ownIface, otherIface } = editForm.value
  try {
    await store.updateLink(item.link.id, {
      iface_a: own ? ownIface : otherIface,
      iface_b: own ? otherIface : ownIface,
    })
    editLinkId.value = null
  } catch (e) {
    linkError.value = e.message
  }
}

function removeLink(link) {
  if (!window.confirm(`Удалить линию «${store.linkTitle(link)}»?`)) return
  run(() => store.deleteLink(link.id))
}

function unplace() {
  run(() => store.unplaceNode(props.node.id))
}

function remove() {
  const count = props.links.length
  const tail = count > 0 ? ` Будут удалены линии: ${count}.` : ''
  if (!window.confirm(`Удалить узел «${props.node.name}»?${tail}`)) return
  run(async () => {
    await store.deleteNode(props.node.id)
    emit('close')
  })
}
</script>

<template>
  <NodeForm
    v-if="editMode && editing"
    :node="node"
    @saved="editing = false"
    @cancel="editing = false"
  />
  <div
    v-else
    class="passport ui-text"
  >
    <div class="passport__head">
      <h3 class="ui-value">
        {{ node.name }}
      </h3>
      <button
        class="ui-button"
        type="button"
        @click="$emit('close')"
      >
        Закрыть
      </button>
    </div>
    <dl class="passport__summary">
      <dt>Тип</dt>
      <dd>{{ TYPE_LABELS[node.type] ?? node.type }}</dd>
      <dt>Состояние</dt>
      <dd>
        <span class="passport__state">
          <!-- eslint-disable vue/no-v-html -->
          <span
            aria-hidden="true"
            v-html="STATE_ICONS[state] ?? STATE_ICONS.no_data"
          />
          <!-- eslint-enable vue/no-v-html -->
          {{ STATE_LABELS[state] ?? STATE_LABELS.no_data }}
        </span>
        <small
          v-if="blockedBy"
          class="passport__muted"
        >Недоступен путь через {{ blockedBy }}</small>
      </dd>
    </dl>
    <h4>Доступность</h4>
    <dl class="passport__metrics">
      <div>
        <dt>Средняя задержка</dt>
        <dd>
          <span
            v-if="metrics?.mean_rtt_ms != null"
            class="ui-measurement"
          >{{ rttFormat.format(metrics.mean_rtt_ms) }}&nbsp;мс</span>
          <span v-else>Нет данных</span>
        </dd>
      </div>
      <div>
        <dt>Потери</dt>
        <dd>
          <span
            v-if="metrics?.loss_ratio != null"
            class="ui-measurement"
          >{{ lossFormat.format(metrics.loss_ratio) }}</span>
          <span v-else>Нет данных</span>
        </dd>
      </div>
      <div class="passport__last-seen">
        <dt>Последний успешный ответ</dt>
        <dd class="ui-number">
          {{ metrics?.last_seen ? timeFormat.format(new Date(metrics.last_seen)) : 'Нет данных' }}
        </dd>
      </div>
    </dl>
    <h4>Сведения об узле</h4>
    <section class="passport__monitoring">
      <p>Время работы · {{ uptime }}</p>
    </section>
    <section class="passport__monitoring">
      <div class="passport__graph-heading">
        <h4>История измерений</h4>
        <select
          v-model.number="minutes"
          aria-label="Период истории"
        >
          <option value="1">
            1 минута
          </option>
          <option value="5">
            5 минут
          </option>
          <option value="10">
            10 минут
          </option>
          <option value="15">
            15 минут
          </option>
          <option value="60">
            1 час
          </option>
        </select>
      </div>
      <p
        v-if="history?.loading || history?.error"
        class="passport__muted"
        role="status"
      >
        {{ history.error ?? 'Загрузка истории…' }}
      </p>
      <div class="passport__graph">
        <canvas
          ref="canvas"
          role="img"
          aria-label="График загрузки узла и среднего RTT"
        />
      </div>
    </section>

    <dl class="passport__details">
      <dt>IP-адрес</dt>
      <dd>{{ node.ip_address }}</dd>
      <dt>Место установки</dt>
      <dd>
        {{ dash(store.nodePlace(node)) }}
        <small
          v-if="node.room_id"
          class="passport__muted"
        >(по плану)</small>
      </dd>
      <dt>Ответственный</dt>
      <dd>{{ dash(node.responsible) }}</dd>
      <dt>Имя узла стенда</dt>
      <dd>{{ dash(node.stand_name) }}</dd>
      <dt>Уровень</dt>
      <dd>{{ levelName ?? 'Не размещён' }}</dd>
    </dl>
    <h4>Линии связи</h4>
    <ul v-if="links.length">
      <li
        v-for="item in links"
        :key="item.link.id"
      >
        <template v-if="editMode && editLinkId === item.link.id">
          <strong>{{ item.other.name }}</strong>
          <form
            class="passport__link-form"
            @submit.prevent="saveEditLink(item)"
          >
            <label>
              Свой интерфейс
              <IfaceSelect
                v-model="editForm.ownIface"
                :node-id="node.id"
                :except-link-id="item.link.id"
              />
            </label>
            <label>
              Интерфейс другого конца
              <IfaceSelect
                v-model="editForm.otherIface"
                :node-id="item.other.id"
                :except-link-id="item.link.id"
              />
            </label>
            <p
              v-if="linkError"
              class="passport__error"
            >
              {{ linkError }}
            </p>
            <div class="passport__actions">
              <button
                class="ui-button ui-button--edit ui-button--primary"
                type="submit"
              >
                Сохранить
              </button>
              <button
                class="ui-button ui-button--edit"
                type="button"
                @click="editLinkId = null"
              >
                Отмена
              </button>
            </div>
          </form>
        </template>
        <template v-else>
          <a
            class="ui-link"
            href="#"
            title="Открыть детальную информацию узла"
            @click.prevent="emit('select-node', item.other.id)"
          >{{ item.other.name }}</a>
          <span class="passport__ports">{{ dash(item.ownIface) }} / {{ dash(item.otherIface) }}</span>
          <div
            v-if="editMode"
            class="passport__actions"
          >
            <button
              class="ui-button ui-button--edit"
              type="button"
              @click="startEditLink(item)"
            >
              Изменить
            </button>
            <button
              class="ui-button ui-button--edit ui-button--danger"
              type="button"
              @click="removeLink(item.link)"
            >
              Удалить
            </button>
          </div>
        </template>
      </li>
    </ul>
    <p v-else>
      —
    </p>
    <form
      v-if="editMode && addingLink"
      class="passport__link-form"
      @submit.prevent="saveLink"
    >
      <label>
        Узел
        <select v-model="linkForm.otherId">
          <option
            value=""
            disabled
          >
            — выберите —
          </option>
          <option
            v-for="n in otherNodes"
            :key="n.id"
            :value="n.id"
          >
            {{ n.name }} — {{ n.ip_address }}
          </option>
        </select>
      </label>
      <label>
        Свой интерфейс
        <IfaceSelect
          v-model="linkForm.ownIface"
          :node-id="node.id"
        />
      </label>
      <label>
        Интерфейс другого конца
        <IfaceSelect
          v-model="linkForm.otherIface"
          :node-id="linkForm.otherId === '' ? null : Number(linkForm.otherId)"
        />
      </label>
      <p
        v-if="linkError"
        class="passport__error"
      >
        {{ linkError }}
      </p>
      <div class="passport__actions">
        <button
          class="ui-button ui-button--edit ui-button--primary"
          type="submit"
        >
          Сохранить
        </button>
        <button
          class="ui-button ui-button--edit"
          type="button"
          @click="addingLink = false"
        >
          Отмена
        </button>
      </div>
    </form>
    <div
      v-if="editMode"
      class="passport__actions"
    >
      <button
        class="ui-button ui-button--edit"
        type="button"
        @click="editing = true"
      >
        Изменить
      </button>
      <button
        class="ui-button ui-button--edit"
        type="button"
        @click="startAddLink"
      >
        Добавить линию
      </button>
      <button
        v-if="node.level_id !== null"
        class="ui-button ui-button--edit"
        type="button"
        @click="unplace"
      >
        Убрать с карты
      </button>
      <button
        class="ui-button ui-button--edit ui-button--danger"
        type="button"
        @click="remove"
      >
        Удалить узел
      </button>
    </div>
  </div>
</template>

<style scoped>
.passport__monitoring {
  display: grid;
  gap: 8px;
  min-width: 0;
}

.passport__monitoring p {
  margin: 0;
}

.passport__graph-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.passport__graph {
  position: relative;
  height: 190px;
}

.passport {
  overflow-wrap: anywhere;
  padding-block-end: var(--ui-space-5);
}

.passport > :not(.passport__head) {
  margin-inline: var(--ui-space-5);
}

.passport__head {
  position: sticky;
  inset-block-start: 0;
  z-index: 1;
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--ui-space-3);
  padding: var(--ui-space-3) var(--ui-space-5);
  border-block-end: 1px solid var(--ui-line);
  background: var(--ui-bar);
}

.passport__head h3 {
  margin: 0;
  font-size: var(--ui-type-title);
  font-weight: 650;
}

.passport h4 {
  margin-block: var(--ui-space-6) var(--ui-space-2);
}

.passport__summary,
.passport__details {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 3fr);
  gap: var(--ui-space-2) var(--ui-space-4);
}

.passport__summary {
  margin-block: var(--ui-space-5) 0;
}

.passport__metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1px;
  margin-block: 0;
  border: 1px solid var(--ui-line);
  border-radius: var(--ui-radius);
  background: var(--ui-line);
}

.passport__metrics > div {
  padding: var(--ui-space-3) var(--ui-space-4);
  background: var(--ui-bar);
}

.passport__metrics dd {
  margin-block-start: var(--ui-space-1);
}

.passport__last-seen {
  grid-column: 1 / -1;
}

.passport__details {
  margin-block: 0;
}

dt,
.passport__muted,
.passport__ports {
  color: var(--ui-secondary);
}

dd {
  margin: 0;
  font-weight: 500;
}

.passport__ports {
  display: block;
}

.passport__state {
  display: flex;
  align-items: center;
  gap: var(--ui-space-2);
}

.passport__state > span {
  display: flex;
  flex: none;
}

ul {
  list-style: none;
  padding: 0;
  margin-block: 0;
}

li {
  padding-block: var(--ui-space-2);
  border-block-end: 1px solid var(--ui-line);
}

.passport__link-form {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
}

.passport__link-form label {
  display: flex;
  flex-direction: column;
  font-size: 0.9rem;
}

.passport__error {
  color: #8a1c13;
  margin: 0;
}

.passport__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}
</style>

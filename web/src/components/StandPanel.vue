<script>
// Результат и цель переживают закрытие панели, пока хранилище ведёт команду.
const commandByStore = new WeakMap()
</script>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import UiIcon from './UiIcon.vue'
import { api } from '../api.js'
import { STATE_LABELS } from '../map/icons.js'
import { formatDuration, useStandStore } from '../stores/stand.js'
import { useStreamStore } from '../stores/stream.js'

const props = defineProps({
  node: { type: Object, default: null },
  link: { type: Object, default: null },
  links: { type: Array, default: () => [] },
  nodeById: { type: Function, required: true },
})
const emit = defineEmits(['close', 'select-link'])

const stand = useStandStore()
const stream = useStreamStore()
const command = commandByStore.get(stand) ?? ref(null)
commandByStore.set(stand, command)

const ACTION_LABELS = {
  node_down: 'Отказ узла',
  node_up: 'Восстановить узел',
  link_down: 'Обрыв линии',
  link_up: 'Восстановить линию',
  node_load: 'Нагрузка 60 с',
  link_loss: 'Потери 30 %',
  link_delay: 'Задержка 200 мс',
  link_clear: 'Снять нарушения',
  bg_on: 'Фоновый трафик вкл',
  bg_off: 'Фоновый трафик выкл',
  connect_new: 'Подключить новый коммутатор',
  restore_all: 'Восстановить всё',
}
const CONTROL_REFRESH_MS = 5000
const LOAD_SINK = 'srv-1'
const ACTION_HINTS = {
  node_down: 'Отключает связь с узлом.',
  node_up: 'Восстанавливает связь с узлом.',
  node_load: 'Создаёт нагрузку на 60 секунд.',
  link_down: 'Отключает линию связи.',
  link_up: 'Восстанавливает линию связи.',
  link_loss: 'Имитирует потерю 30 % пакетов на линии.',
  link_delay: 'Добавляет задержку 200 мс на линии.',
  link_clear: 'Снимает заданные потери и задержку на линии.',
}
const STATUS_CLASSES = {
  ok: 'ui-status--ok',
  warning: 'ui-status--warn',
  alarm: 'ui-status--fault',
  no_data: 'ui-status--unknown',
}
const MSG_LOAD_SINK = `Источник совпадает с получателем: ${LOAD_SINK}`

// Нагрузка с получателя на самого себя бессмысленна
const disabledReason = (code) =>
  code === 'node_load' && props.node?.stand_name === LOAD_SINK ? MSG_LOAD_SINK : ''

const pad = (n, w = 2) => String(n).padStart(w, '0')
function formatDateTime(iso) {
  const d = new Date(iso)
  const date = `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()}`
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`
  return `${date} ${time}`
}

// Концы линии: наименование, имя узла стенда и интерфейс
const ends = computed(() => {
  if (!props.link) return []
  return [
    [props.link.node_a_id, props.link.iface_a],
    [props.link.node_b_id, props.link.iface_b],
  ].map(([id, iface]) => {
    const node = props.nodeById(id)
    return { name: node?.name ?? '—', stand: node?.stand_name ?? '', iface: iface ?? '' }
  })
})

const nodeProblem = computed(() =>
  props.node && !props.node.stand_name ? 'У узла не указано имя узла стенда' : '',
)

// Линию можно трогать, если хотя бы у одного конца есть и имя узла стенда, и интерфейс
const linkProblem = computed(() => {
  if (!props.link) return ''
  if (ends.value.some((e) => e.stand && e.iface)) return ''
  const bare = ends.value.find((e) => e.stand && !e.iface)
  return bare
    ? `У конца ${bare.name} не указан интерфейс`
    : 'У линии не указаны интерфейсы концов и имена узлов стенда'
})

const target = computed(() => {
  if (props.node) return { node_id: props.node.id }
  if (props.link) return { link_id: props.link.id }
  return {}
})
const controlsUrl = computed(() => {
  const query = new URLSearchParams(target.value).toString()
  return query ? `/api/stand/controls?${query}` : '/api/stand/controls'
})
const controls = ref({ general: null, target: null })
const refreshing = ref(false)
const background = computed(() => controls.value.general?.includes('bg_off') ?? stand.background)
const generalButtons = computed(() =>
  controls.value.general ?? [background.value ? 'bg_off' : 'bg_on', 'connect_new', 'restore_all'],
)
const loadRunning = computed(() => controls.value.target?.includes('load_running'))
const targetButtons = computed(() => {
  if (controls.value.target) {
    const buttons = controls.value.target.filter((code) => code !== 'load_running')
    if (props.node?.stand_name === LOAD_SINK && buttons.includes('node_down')) {
      buttons.push('node_load')
    }
    return buttons
  }
  if (props.node) return stand.needsNodeRestore(props.node.id) ? ['node_up'] : []
  return ['link_down']
})
const busy = computed(() => stand.busy !== null || refreshing.value)
const objectName = computed(() => props.node?.name ?? ends.value.map((end) => end.name).join(' — '))
const objectState = computed(() => {
  if (controls.value.target?.some((code) => code === 'node_up' || code === 'link_up')) return 'alarm'
  if (props.node) return stream.nodes[props.node.id]?.state ?? props.node.state
  return props.link?.state
})
const resultKind = computed(() => {
  if (stand.busy) return 'pending'
  if (stand.lastResult) return stand.lastResult.ok ? 'success' : 'error'
  return null
})
const resultTitle = computed(() => {
  if (stand.busy) return 'Выполняется'
  return stand.lastResult?.ok ? 'Команда выполнена' : 'Ошибка выполнения'
})
let request
let poll

async function refreshControls() {
  request?.abort()
  const controller = new AbortController()
  request = controller
  try {
    const data = await api.get(controlsUrl.value, { signal: controller.signal })
    if (!controller.signal.aborted) controls.value = data
  } catch {
    if (!controller.signal.aborted) controls.value = { general: null, target: null }
  } finally {
    if (!controller.signal.aborted) {
      request = null
      refreshing.value = false
    }
  }
}

watch(controlsUrl, () => {
  controls.value = { ...controls.value, target: null }
  refreshing.value = true
  refreshControls()
}, { immediate: true })
watch([() => stand.actions[0]?.id, () => stand.busy], ([, pending]) => {
  if (pending) return
  refreshing.value = true
  refreshControls()
})
onMounted(() => {
  poll = setInterval(() => {
    if (!request && !stand.busy) refreshControls()
  }, CONTROL_REFRESH_MS)
})
onUnmounted(() => {
  clearInterval(poll)
  request?.abort()
})

function run(code, object = target.value) {
  if (busy.value || disabledReason(code)) return
  command.value = {
    label: ACTION_LABELS[code] ?? code,
    object: Object.keys(object).length ? objectName.value : 'Стенд',
  }
  stand.run(code, object)
}
</script>

<template>
  <div class="stand ui-text">
    <div class="stand__head">
      <h3>Панель управления</h3>
      <button
        class="ui-button"
        type="button"
        @click="emit('close')"
      >
        Закрыть
      </button>
    </div>

    <div class="stand__body">
      <section>
        <h4>Объект</h4>
        <p
          v-if="!node && !link"
          class="stand__hint"
        >
          Выберите узел или линию на карте
        </p>
        <template v-else>
          <p class="stand__object">
            {{ objectName }}
          </p>
          <p
            v-if="node?.stand_name"
            class="stand__hint"
          >
            Код стенда <code>{{ node.stand_name }}</code>
          </p>
          <ul
            v-if="node && links.length"
            class="stand__ends"
          >
            <li
              v-for="item in links"
              :key="item.link.id"
            >
              <button
                class="ui-link"
                type="button"
                @click="emit('select-link', item.link.id)"
              >
                {{ item.other.name }} · {{ item.ownIface ?? '—' }} / {{ item.otherIface ?? '—' }}
              </button>
            </li>
          </ul>
          <ul
            v-if="!node"
            class="stand__ends"
          >
            <li
              v-for="(end, index) in ends"
              :key="index"
            >
              {{ end.name }}
              <code v-if="end.stand || end.iface">{{ [end.stand, end.iface].filter(Boolean).join(':') }}</code>
            </li>
          </ul>
          <p class="stand__state">
            <span class="stand__hint">Состояние</span>
            <strong
              class="stand__state-label"
              :class="STATUS_CLASSES[objectState] ?? STATUS_CLASSES.no_data"
            >
              {{ STATE_LABELS[objectState] ?? STATE_LABELS.no_data }}
            </strong>
          </p>
          <p
            v-if="nodeProblem || linkProblem"
            class="stand__hint"
          >
            {{ nodeProblem || linkProblem }}
          </p>
          <div
            v-else
            class="stand__object-commands"
          >
            <p
              v-if="!targetButtons.length && !loadRunning"
              class="stand__hint"
              role="status"
            >
              {{ refreshing ? 'Получаем доступные действия…' : 'Доступные действия пока неизвестны.' }}
            </p>
            <div
              v-for="code in targetButtons"
              :key="code"
              class="stand__command"
            >
              <button
                class="ui-button"
                :class="{ 'ui-button--danger': code === 'node_down' || code === 'link_down' }"
                type="button"
                :disabled="busy || !!disabledReason(code)"
                :aria-describedby="ACTION_HINTS[code] ? 'stand-hint-' + code : undefined"
                @click="run(code)"
              >
                {{ ACTION_LABELS[code] }}
              </button>
              <p
                v-if="ACTION_HINTS[code]"
                :id="'stand-hint-' + code"
                class="stand__hint"
              >
                {{ disabledReason(code) || ACTION_HINTS[code] }}
              </p>
            </div>
            <button
              v-if="loadRunning"
              class="ui-button"
              type="button"
              disabled
            >
              Нагрузка выполняется
            </button>
          </div>
        </template>
      </section>

      <section class="stand__shared">
        <div class="stand__row">
          <h4>Стенд</h4>
          <p class="stand__hint">
            Фоновый трафик: {{ background ? 'включён' : 'выключен' }}
          </p>
        </div>
        <div class="stand__buttons">
          <button
            v-for="code in generalButtons"
            :key="code"
            class="ui-button"
            type="button"
            :disabled="busy"
            @click="run(code, {})"
          >
            {{ ACTION_LABELS[code] }}
          </button>
        </div>
        <p
          v-if="controls.general && !generalButtons.includes('connect_new')"
          class="stand__hint"
        >
          Новое оборудование подключено
        </p>
      </section>

      <section>
        <h4>Результат</h4>
        <div role="status">
          <div
            v-if="resultKind"
            class="stand__result"
            :data-kind="resultKind"
          >
            <p>
              <UiIcon
                v-if="stand.busy"
                name="loading"
                class="stand__spinner"
              />
              <strong>{{ resultTitle }}</strong>
            </p>
            <p v-if="command">
              {{ command.label }} · {{ command.object }}
            </p>
            <p v-if="stand.lastResult">
              {{ stand.lastResult.text }}
            </p>
          </div>
          <p
            v-else
            class="stand__result"
          >
            Команды ещё не запускались
          </p>
        </div>
      </section>

      <section>
        <div class="stand__row">
          <h4>Журнал</h4>
          <a
            class="ui-link"
            href="/api/stand/measurements.csv"
            download
          >Скачать замеры (CSV)</a>
        </div>
        <p
          v-if="!stand.actions.length"
          class="stand__hint"
        >
          Действий не было
        </p>
        <ul
          v-else
          class="stand__log"
        >
          <li
            v-for="row in stand.actions"
            :key="row.id"
          >
            <div class="stand__row">
              <strong>{{ ACTION_LABELS[row.action] ?? row.action }}</strong>
              <time
                class="stand__hint ui-number"
                :datetime="row.at"
              >{{ formatDateTime(row.at) }}</time>
            </div>
            <p>{{ row.object_name }} · {{ row.user_name }}</p>
            <p :class="{ 'ui-error': !row.ok }">
              {{ row.ok ? '' : 'Ошибка: ' }}{{ row.result }}
            </p>
            <p
              v-if="row.duration_s != null"
              class="stand__hint"
            >
              Обнаружено за <span class="ui-measurement">{{ formatDuration(row.duration_s) }} с</span>
            </p>
          </li>
        </ul>
      </section>
    </div>
  </div>
</template>

<style scoped>
.stand {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  min-height: 0;
  height: 100%;
  overflow-wrap: anywhere;
}
.stand__head,
.stand__row,
.stand__buttons,
.stand__state,
.stand__command {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--ui-space-2);
}
.stand__head,
.stand__row {
  justify-content: space-between;
}
.stand__head {
  padding: var(--ui-space-3) var(--ui-space-5);
  border-block-end: 1px solid var(--ui-line);
  background: var(--ui-bar);
}
.stand h3,
.stand h4,
.stand p {
  margin: 0;
}
.stand h3,
.stand__object {
  font-size: var(--ui-type-title);
  font-weight: 650;
}
.stand__body {
  min-height: 0;
  overflow: auto;
  padding: var(--ui-space-5);
}
.stand section,
.stand__object-commands {
  display: grid;
  justify-items: start;
  gap: var(--ui-space-2);
}
.stand section > * {
  width: 100%;
  min-width: 0;
}
.stand section + section {
  margin-block-start: var(--ui-space-6);
}
.stand__hint,
.stand__ends {
  color: var(--ui-secondary);
  font-size: var(--ui-type-small);
}
.stand__state-label {
  padding-inline: var(--ui-space-2);
  border-radius: var(--ui-radius);
  background: var(--ui-rail);
  font-size: var(--ui-type-label);
}
.stand__state-label.ui-status--ok {
  background: #e4f2e9;
}
.stand__state-label.ui-status--fault {
  background: #fae9eb;
}
.stand__shared,
.stand__object-commands,
.stand__log > li {
  padding-block-start: var(--ui-space-2);
  border-block-start: 1px solid var(--ui-line);
}
.stand__shared {
  padding-block-end: var(--ui-space-2);
  border-block-end: 1px solid var(--ui-line);
}
.stand__ends,
.stand__log {
  list-style: none;
  padding: 0;
  margin: 0;
}
.stand__ends code {
  margin-inline-start: var(--ui-space-2);
}
.stand__log > li {
  padding-block-end: var(--ui-space-2);
}
.stand__result {
  display: grid;
  gap: var(--ui-space-1);
  padding: var(--ui-space-3);
  border: 1px solid var(--ui-line);
  border-radius: var(--ui-radius);
  background: var(--ui-bar);
}
.stand__result[data-kind="pending"] {
  background: var(--ui-accent-soft);
  border-color: var(--ui-accent-border);
  color: var(--ui-accent);
}
.stand__result[data-kind="error"] {
  background: #fff3f4;
  border-color: #e2a8ad;
  color: var(--ui-fault);
}
.stand__result[data-kind="success"] {
  background: #edf7f0;
  border-color: #a3ccb2;
  color: var(--ui-ok);
}
.stand__spinner {
  width: 1em;
  height: 1em;
  margin-inline-end: var(--ui-space-2);
  animation: stand-spin 850ms linear infinite;
}
@keyframes stand-spin {
  to { transform: rotate(1turn); }
}
@media (prefers-reduced-motion: reduce) {
  .stand__spinner { animation: none; }
}
@media (max-width: 850px) {
  .stand__body {
    max-height: 60svh;
    box-sizing: border-box;
  }
}
</style>

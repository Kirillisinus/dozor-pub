<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { api } from '../api.js'
import { useStreamStore } from '../stores/stream.js'

const emit = defineEmits(['close'])

const labels = {
  PARAM_WARNING: 'Предупреждение',
  PARAM_ALARM: 'Авария параметра',
  PARAM_NORMAL: 'Параметр в норме',
  NODE_DOWN: 'Авария',
  NODE_UP: 'Восстановление',
  NODE_UNREACHABLE: 'Недостижимость',
  LINK_DOWN: 'Авария линии',
  LINK_UP: 'Восстановление линии',
}
const eventStyles = {
  PARAM_ALARM: 'ui-status--fault',
  PARAM_NORMAL: 'ui-status--ok',
  NODE_DOWN: 'ui-status--fault',
  NODE_UP: 'ui-status--ok',
  LINK_DOWN: 'ui-status--fault',
  LINK_UP: 'ui-status--ok',
}
const date = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short' })
const time = new Intl.DateTimeFormat('ru-RU', { timeStyle: 'medium' })
const measurement = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
const stream = useStreamStore()
const heading = ref(null)
const history = ref({})
const before = ref(null)
const loading = ref(false)
const refreshing = ref(false)
const loaded = ref(false)
const loadedOlder = ref(false)
const error = ref('')
const retryOlder = ref(false)
const narrowScreen = window.matchMedia('(max-width: 850px)')
let firstPage = 0
let opener

const events = computed(() => {
  const unique = new Map(Object.values(history.value).map((event) => [event.id, event]))
  for (const event of stream.events) unique.set(event.id, event)
  return [...unique.values()].sort((a, b) => BigInt(a.id) < BigInt(b.id) ? 1 : -1)
})

function merge(page) {
  for (const event of page.events) history.value[event.id] = event
}

async function refresh() {
  const request = ++firstPage
  refreshing.value = true
  try {
    const page = await api.get('/api/events')
    if (request !== firstPage) return
    merge(page)
    if (!loadedOlder.value) before.value = page.next_before_event_id
    loaded.value = true
    if (!retryOlder.value) error.value = ''
  } catch (failure) {
    if (request === firstPage && !retryOlder.value) error.value = failure.message
  } finally {
    if (request === firstPage) refreshing.value = false
  }
}

async function loadOlder() {
  if (before.value === null || loading.value) return
  loading.value = true
  const cursor = before.value
  try {
    const page = await api.get(`/api/events?before_event_id=${cursor}`)
    merge(page)
    loadedOlder.value = true
    before.value = page.next_before_event_id
    error.value = ''
    retryOlder.value = false
  } catch (failure) {
    error.value = failure.message
    retryOlder.value = true
  } finally {
    loading.value = false
  }
}

function revealBelowMap() {
  if (narrowScreen.matches) {
    heading.value.scrollIntoView({ block: 'nearest' })
  }
}

function close() {
  emit('close')
  opener?.focus({ preventScroll: true })
}

function onKeydown(event) {
  if (event.key === 'Escape' && !event.defaultPrevented) close()
}

onMounted(() => {
  opener = document.activeElement
  heading.value.focus({ preventScroll: true })
  revealBelowMap()
  narrowScreen.addEventListener('change', revealBelowMap)
  window.addEventListener('keydown', onKeydown)
  refresh()
})
onUnmounted(() => {
  narrowScreen.removeEventListener('change', revealBelowMap)
  window.removeEventListener('keydown', onKeydown)
})
watch(() => stream.synchronization, refresh)
</script>

<template>
  <section
    class="availability-journal ui-text"
    aria-labelledby="availability-journal-title"
  >
    <div class="journal-heading">
      <h2
        id="availability-journal-title"
        ref="heading"
        tabindex="-1"
      >
        Журнал событий
      </h2>
      <button
        class="ui-button"
        type="button"
        @click="close"
      >
        Закрыть
      </button>
    </div>
    <div class="journal-body">
      <div
        v-if="error"
        class="journal-feedback"
      >
        <p
          class="ui-error"
          role="alert"
        >
          {{ error }}
        </p>
        <button
          class="ui-button"
          type="button"
          :disabled="refreshing || loading"
          @click="retryOlder ? loadOlder() : refresh()"
        >
          Повторить
        </button>
      </div>
      <table class="ui-table">
        <colgroup>
          <col class="journal-time-column">
          <col class="journal-type-column">
          <col>
        </colgroup>
        <thead>
          <tr>
            <th scope="col">
              Время
            </th>
            <th scope="col">
              Событие
            </th>
            <th scope="col">
              Сообщение
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="event in events"
            :key="event.id"
          >
            <td>
              <time
                class="journal-time ui-number"
                :datetime="event.occurred_at"
              >
                <span>{{ date.format(new Date(event.occurred_at)) }}</span>
                <span>{{ time.format(new Date(event.occurred_at)) }}</span>
              </time>
            </td>
            <td
              class="journal-type"
              :class="eventStyles[event.type]"
            >
              {{ labels[event.type] ?? event.type }}
            </td>
            <td>
              {{ event.message }}
              <span v-if="event.parameter && event.value != null">
                — {{ measurement.format(event.value) }} {{ event.parameter === 'rtt' ? 'мс' : '%' }}
              </span>
            </td>
          </tr>
          <tr v-if="!events.length && !error && (loaded || refreshing)">
            <td
              class="journal-empty"
              colspan="3"
            >
              {{ loaded ? 'В журнале пока нет событий' : 'Загрузка событий…' }}
            </td>
          </tr>
        </tbody>
      </table>
      <button
        v-if="before !== null"
        class="ui-button journal-older"
        type="button"
        :disabled="loading"
        @click="loadOlder"
      >
        Более ранние события
      </button>
    </div>
  </section>
</template>

<style scoped>
.availability-journal {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  height: 100%;
}
.journal-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--ui-space-3);
  padding: var(--ui-space-3) var(--ui-space-5);
  border-block-end: 1px solid var(--ui-line);
  background: var(--ui-bar);
}
.journal-heading h2 {
  margin: 0;
  font-size: var(--ui-type-title);
  font-weight: 650;
}
.journal-body {
  min-height: 0;
  padding: 0 var(--ui-space-5) var(--ui-space-5);
  overflow: auto;
}
.journal-feedback {
  padding-block: var(--ui-space-3);
}
table {
  margin-block-start: var(--ui-space-5);
  table-layout: fixed;
  border-collapse: separate;
  border-spacing: 0;
}
.journal-time-column {
  width: clamp(6.5rem, 23%, 8.5rem);
}
.journal-type-column {
  width: clamp(6.5rem, 27%, 10rem);
}
th,
td {
  padding: var(--ui-space-2);
  vertical-align: top;
  overflow-wrap: anywhere;
}
th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--ui-bar);
}
.journal-type {
  font-weight: 650;
}
.journal-time {
  color: var(--ui-secondary);
  font-size: var(--ui-type-small);
}
.journal-time span {
  display: block;
}
.journal-empty {
  padding-block: var(--ui-space-8);
  color: var(--ui-secondary);
}
.journal-older {
  margin-block-start: var(--ui-space-3);
}
@media (max-width: 850px) {
  .journal-body {
    max-height: 60svh;
    box-sizing: border-box;
  }
}
</style>

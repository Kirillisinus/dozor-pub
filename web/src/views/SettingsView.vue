<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api.js'

const endpoint = '/api/settings/monitoring'
const communityEndpoint = `${endpoint}/community`
const rootEndpoint = '/api/settings/monitoring-root'
const icmpFields = [
  { key: 'poll_interval_s', label: 'Период опроса, с' },
  { key: 'icmp_timeout_s', label: 'Время ожидания ответа, с' },
  { key: 'retry_count', label: 'Число повторных проб' },
  { key: 'recovery_count', label: 'Число ответов для восстановления' },
  { key: 'loss_window', label: 'Размер окна расчёта потерь, проб' },
]
const snmpFields = [
  { key: 'poll_interval_s', label: 'Период опроса, с' },
  { key: 'timeout_s', label: 'Время ожидания ответа, с' },
  { key: 'retry_count', label: 'Число повторных запросов' },
]
const thresholdFields = (unit, hysteresisUnit) => [
  { key: 'warning', label: `Порог предупреждения, ${unit}` },
  { key: 'alarm', label: `Порог аварии, ${unit}` },
  { key: 'hysteresis', label: `Гистерезис, ${hysteresisUnit}` },
]
const groups = [
  { title: 'Опрос доступности по ICMP', path: ['icmp'], fields: icmpFields },
  { title: 'Опрос по SNMP', path: ['snmp'], fields: snmpFields },
  { title: 'Загрузка', path: ['thresholds', 'utilization'], fields: thresholdFields('%', 'п. п.') },
  { title: 'Задержка RTT', path: ['thresholds', 'rtt'], fields: thresholdFields('мс', '%') },
  { title: 'Потери', path: ['thresholds', 'loss'], fields: thresholdFields('%', 'п. п.') },
]

const values = ref(null)
const loading = ref(true)
const saving = ref(false)
const saved = ref(false)
const error = ref(null)
const community = ref('')
const communitySet = ref(false)
const communityBusy = ref(false)
const communityError = ref(null)
const root = ref(null)
const rootSelection = ref(null)
const nodes = ref([])
const rootLoading = ref(true)
const rootSaving = ref(false)
const rootSaved = ref(false)
const rootError = ref(null)

onMounted(async () => {
  try {
    const [settings, map] = await Promise.all([api.get(rootEndpoint), api.get('/api/map')])
    nodes.value = map.nodes
    root.value = settings
    rootSelection.value = settings.root_node_id
  } catch (e) {
    rootError.value = e
  } finally {
    rootLoading.value = false
  }
})

onMounted(async () => {
  try {
    applySettings(await api.get(endpoint))
  } catch (e) {
    error.value = e
  } finally {
    loading.value = false
  }
})

function applySettings({ icmp, snmp, thresholds, default_community_set }) {
  values.value = { icmp, snmp, thresholds }
  communitySet.value = default_community_set
}

function groupValues(group) {
  return group.path.reduce((section, key) => section[key], values.value)
}

function fieldName(group, field) {
  return [...group.path, field.key].join('.')
}

async function save() {
  saving.value = true
  saved.value = false
  error.value = null
  try {
    applySettings(await api.put(endpoint, values.value))
    saved.value = true
  } catch (e) {
    error.value = e
  } finally {
    saving.value = false
  }
}

async function saveCommunity(remove = false) {
  communityBusy.value = true
  communityError.value = null
  try {
    const result = remove
      ? await api.delete(communityEndpoint)
      : await api.put(communityEndpoint, { community: community.value })
    communitySet.value = result.default_community_set
    community.value = ''
  } catch (e) {
    communityError.value = e
  } finally {
    communityBusy.value = false
  }
}

async function saveRoot() {
  rootSaving.value = true
  rootSaved.value = false
  rootError.value = null
  try {
    root.value = await api.put(rootEndpoint, { root_node_id: rootSelection.value })
    rootSelection.value = root.value.root_node_id
    rootSaved.value = true
  } catch (e) {
    rootError.value = e
  } finally {
    rootSaving.value = false
  }
}
</script>

<template>
  <section class="ui-page settings">
    <h1>Настройки</h1>
    <section class="ui-card settings__group">
      <h2>Точка входа мониторинга</h2>
      <p
        v-if="rootLoading"
        role="status"
      >
        Загрузка точки входа…
      </p>
      <form
        v-if="root"
        @change="rootSaved = false"
        @submit.prevent="saveRoot"
      >
        <fieldset
          class="ui-form"
          :disabled="rootSaving"
        >
          <label class="ui-field">
            Корневой узел
            <select
              v-model="rootSelection"
              class="ui-input"
            >
              <option :value="null">
                По умолчанию (core1)
              </option>
              <option
                v-if="root.root_node_id !== null && !nodes.some(node => node.id === root.root_node_id)"
                :value="root.root_node_id"
                disabled
              >
                Узел {{ root.root_node_id }} отсутствует
              </option>
              <option
                v-for="node in nodes"
                :key="node.id"
                :value="node.id"
              >
                {{ node.name }} ({{ node.ip_address }})
              </option>
            </select>
          </label>
          <div v-if="root.resolved_root_node_id === null">
            Действующий корневой узел отсутствует
          </div>
          <div v-else>
            Действующий корневой узел —
            {{ nodes.find(node => node.id === root.resolved_root_node_id)?.name ?? root.resolved_root_node_id }}
          </div>
          <button
            class="ui-button ui-button--primary"
            type="submit"
          >
            {{ rootSaving ? 'Сохранение…' : 'Сохранить корневой узел' }}
          </button>
        </fieldset>
      </form>
      <p
        v-if="rootError"
        class="ui-error"
        role="alert"
      >
        {{ rootError.message }}
      </p>
      <p
        v-if="rootSaved"
        class="ui-status--ok"
        role="status"
      >
        Корневой узел сохранён
      </p>
    </section>

    <section class="ui-card settings__group">
      <h2>Параметры опроса и пороги</h2>
      <p
        v-if="loading"
        role="status"
      >
        Загрузка настроек…
      </p>
      <form
        v-if="values"
        class="ui-form"
        novalidate
        @input="saved = false"
        @submit.prevent="save"
      >
        <fieldset
          v-for="group in groups"
          :key="group.title"
          class="ui-form"
          :disabled="saving || communityBusy"
        >
          <legend>{{ group.title }}</legend>
          <label
            v-for="field in group.fields"
            :key="field.key"
            class="ui-field"
          >
            {{ field.label }}
            <input
              v-model.number="groupValues(group)[field.key]"
              class="ui-input"
              :name="fieldName(group, field)"
              :aria-invalid="error?.field === fieldName(group, field) || undefined"
              :aria-describedby="error?.field === fieldName(group, field) ? 'monitoring-settings-error' : undefined"
              type="number"
              step="any"
              required
            >
          </label>
          <p
            v-if="groupValues(group).warning === 0"
            role="status"
          >
            При нулевом пороге каждый известный замер вызывает как минимум предупреждение.
          </p>
        </fieldset>
        <button
          class="ui-button ui-button--primary"
          type="submit"
          :disabled="saving || communityBusy"
        >
          {{ saving ? 'Сохранение…' : 'Сохранить' }}
        </button>
      </form>
      <p
        v-if="error"
        id="monitoring-settings-error"
        class="ui-error"
        role="alert"
      >
        {{ error.message }}
      </p>
      <p
        v-if="saved"
        class="ui-status--ok"
        role="status"
      >
        Настройки сохранены
      </p>
    </section>

    <section
      v-if="values"
      class="ui-card settings__group"
    >
      <h2>Community по умолчанию</h2>
      <p role="status">
        {{ communitySet ? 'Задана' : 'Не задана' }}
      </p>
      <form
        class="ui-form"
        @submit.prevent="saveCommunity()"
      >
        <label class="ui-field">
          Новая community
          <input
            v-model="community"
            class="ui-input"
            type="password"
            autocomplete="new-password"
            :disabled="saving || communityBusy"
          >
        </label>
        <button
          class="ui-button ui-button--primary"
          type="submit"
          :disabled="saving || communityBusy || !community"
        >
          Сохранить community
        </button>
        <button
          class="ui-button"
          type="button"
          :disabled="saving || communityBusy || !communitySet"
          @click="saveCommunity(true)"
        >
          Удалить community
        </button>
      </form>
      <p
        v-if="communityError"
        class="ui-error"
        role="alert"
      >
        {{ communityError.message }}
      </p>
    </section>
  </section>
</template>

<style scoped>
.settings {
  display: grid;
  gap: var(--ui-space-4);
  max-width: 44rem;
}

.settings__group fieldset {
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}

.settings__group legend {
  margin-block-end: var(--ui-space-2);
  font-weight: 600;
}

.settings__group h2 {
  margin-block-end: var(--ui-space-3);
}

.settings__group p {
  overflow-wrap: anywhere;
}

.settings__group .ui-button {
  justify-self: start;
}
</style>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ApiError } from '../api.js'
import { TYPE_LABELS } from '../map/icons.js'
import { useMapStore } from '../stores/map.js'

const props = defineProps({
  node: { type: Object, default: null },
})
const emit = defineEmits(['saved', 'cancel'])

const store = useMapStore()
const form = reactive({
  name: props.node?.name ?? '',
  type: props.node?.type ?? 'pc',
  ip_address: props.node?.ip_address ?? '',
  location: props.node?.location ?? '',
  responsible: props.node?.responsible ?? '',
  stand_name: props.node?.stand_name ?? '',
})
// Узел стоит в помещении — место определяется планом, вводить не нужно
const autoPlace = computed(() => (props.node?.room_id ? store.nodePlace(props.node) : null))
const fieldErrors = ref({})
const generalError = ref('')
const busy = ref(false)

async function save() {
  fieldErrors.value = {}
  generalError.value = ''
  busy.value = true
  try {
    const saved = props.node
      ? await store.updateNode(props.node.id, { ...form })
      : await store.createNode({ ...form })
    emit('saved', saved)
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    if (e.field) fieldErrors.value = { [e.field]: e.message }
    else generalError.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <form
    class="ui-form node-form"
    @submit.prevent="save"
  >
    <h3>{{ node ? 'Изменение узла' : 'Новый узел' }}</h3>
    <p
      v-if="generalError"
      class="ui-error"
      role="alert"
    >
      {{ generalError }}
    </p>

    <label class="ui-field">
      Наименование
      <input
        v-model="form.name"
        class="ui-input"
        :aria-invalid="Boolean(fieldErrors.name)"
        type="text"
      >
      <small>По-русски, например «ПК, каб. 214»</small>
      <span
        v-if="fieldErrors.name"
        class="ui-error"
      >{{ fieldErrors.name }}</span>
    </label>

    <label class="ui-field">
      Тип
      <select
        v-model="form.type"
        class="ui-input"
        :aria-invalid="Boolean(fieldErrors.type)"
      >
        <option
          v-for="(label, key) in TYPE_LABELS"
          :key="key"
          :value="key"
        >
          {{ label }}
        </option>
      </select>
      <span
        v-if="fieldErrors.type"
        class="ui-error"
      >{{ fieldErrors.type }}</span>
    </label>

    <label class="ui-field">
      IP-адрес
      <input
        v-model="form.ip_address"
        class="ui-input"
        :aria-invalid="Boolean(fieldErrors.ip_address)"
        type="text"
      >
      <span
        v-if="fieldErrors.ip_address"
        class="ui-error"
      >{{ fieldErrors.ip_address }}</span>
    </label>

    <div
      v-if="autoPlace"
      class="ui-field"
    >
      Место установки
      <strong>{{ autoPlace }}</strong>
      <small>Определено по положению на плане. Чтобы изменить — перетащите узел в другое
        помещение.</small>
    </div>
    <label
      v-else
      class="ui-field"
    >
      Место установки
      <input
        v-model="form.location"
        class="ui-input"
        :aria-invalid="Boolean(fieldErrors.location)"
        type="text"
        list="node-form-places"
        autocomplete="off"
      >
      <datalist id="node-form-places">
        <option
          v-for="p in store.placeSuggestions"
          :key="p"
          :value="p"
        />
      </datalist>
      <small>Заполнится само, когда узел поставят на план в размеченное помещение</small>
      <span
        v-if="fieldErrors.location"
        class="ui-error"
      >{{ fieldErrors.location }}</span>
    </label>

    <label class="ui-field">
      Ответственный
      <input
        v-model="form.responsible"
        class="ui-input"
        :aria-invalid="Boolean(fieldErrors.responsible)"
        type="text"
      >
      <span
        v-if="fieldErrors.responsible"
        class="ui-error"
      >{{ fieldErrors.responsible }}</span>
    </label>

    <label class="ui-field">
      Имя узла стенда
      <input
        v-model="form.stand_name"
        class="ui-input"
        :aria-invalid="Boolean(fieldErrors.stand_name)"
        type="text"
      >
      <span
        v-if="fieldErrors.stand_name"
        class="ui-error"
      >{{ fieldErrors.stand_name }}</span>
    </label>

    <div class="ui-actions">
      <button
        class="ui-button ui-button--edit ui-button--primary"
        type="submit"
        :disabled="busy"
      >
        Сохранить
      </button>
      <button
        class="ui-button ui-button--edit"
        type="button"
        @click="emit('cancel')"
      >
        Отмена
      </button>
    </div>
  </form>
</template>

<style scoped>
.node-form h3 {
  margin: 0;
}

.node-form strong {
  overflow-wrap: anywhere;
}

.node-form small {
  color: var(--ui-secondary);
  font-size: var(--ui-type-small);
}
</style>

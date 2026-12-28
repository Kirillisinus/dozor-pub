<script setup>
import { computed, ref } from 'vue'
import { STATE_ICONS, STATE_LABELS } from '../map/icons.js'
import { useMapStore } from '../stores/map.js'
import IfaceSelect from './IfaceSelect.vue'

// Карточка линии связи: открывается щелчком по линии на карте.
// Удаление — только отсюда и с подтверждением, щелчок по линии ничего не меняет
const props = defineProps({
  link: { type: Object, required: true },
  editMode: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'error', 'select-node'])

const store = useMapStore()
const dash = (v) => (v ? v : '—')

const ends = computed(() =>
  [
    [props.link.node_a_id, props.link.iface_a],
    [props.link.node_b_id, props.link.iface_b],
  ].map(([id, iface]) => {
    const node = store.nodeById(id)
    return { id, iface, node, level: node ? store.levelById(node.level_id) : null }
  }),
)

const editing = ref(false)
const form = ref({ iface_a: '', iface_b: '' })
const error = ref('')

function startEdit() {
  form.value = { iface_a: props.link.iface_a ?? '', iface_b: props.link.iface_b ?? '' }
  error.value = ''
  editing.value = true
}

async function save() {
  try {
    await store.updateLink(props.link.id, { ...form.value })
    editing.value = false
  } catch (e) {
    error.value = e.message
  }
}

async function remove() {
  if (!window.confirm(`Удалить линию «${store.linkTitle(props.link)}»?`)) return
  try {
    await store.deleteLink(props.link.id)
    emit('close')
  } catch (e) {
    emit('error', e.message)
  }
}
</script>

<template>
  <div class="link-card">
    <div class="link-card__head">
      <h3>Линия связи</h3>
      <button
        class="ui-button ui-button--edit"
        type="button"
        @click="$emit('close')"
      >
        Закрыть
      </button>
    </div>
    <dl>
      <template
        v-for="(end, i) in ends"
        :key="end.id"
      >
        <dt :class="{ 'link-card__separator': i > 0 }">
          Конец {{ i === 0 ? 'A' : 'Б' }}
        </dt>
        <dd :class="{ 'link-card__separator': i > 0 }">
          <a
            v-if="end.node"
            class="ui-link"
            href="#"
            @click.prevent="emit('select-node', end.id)"
          >{{ end.node.name }}</a>
          <span v-else>?</span>
          <span
            v-if="end.level"
            class="link-card__muted"
          >, {{ end.level.name }}</span>
        </dd>
        <dt>Интерфейс</dt>
        <dd>{{ dash(end.iface) }}</dd>
      </template>
      <dt>Состояние</dt>
      <dd
        class="link-card__state"
        aria-live="polite"
      >
        <!-- eslint-disable-next-line vue/no-v-html -->
        <span v-html="STATE_ICONS[link.state]" />
        {{ link.physical_state === 'down' ? 'Обрыв линии' : STATE_LABELS[link.state] }}
      </dd>
    </dl>

    <form
      v-if="editMode && editing"
      class="ui-form"
      @submit.prevent="save"
    >
      <label class="ui-field">
        Интерфейс «{{ ends[0].node?.name ?? '?' }}»
        <IfaceSelect
          v-model="form.iface_a"
          :node-id="link.node_a_id"
          :except-link-id="link.id"
        />
      </label>
      <label class="ui-field">
        Интерфейс «{{ ends[1].node?.name ?? '?' }}»
        <IfaceSelect
          v-model="form.iface_b"
          :node-id="link.node_b_id"
          :except-link-id="link.id"
        />
      </label>
      <p
        v-if="error"
        class="ui-error"
        role="alert"
      >
        {{ error }}
      </p>
      <div class="ui-actions">
        <button
          class="ui-button ui-button--edit ui-button--primary"
          type="submit"
        >
          Сохранить
        </button>
        <button
          class="ui-button ui-button--edit"
          type="button"
          @click="editing = false"
        >
          Отмена
        </button>
      </div>
    </form>
    <div
      v-else-if="editMode"
      class="ui-actions"
    >
      <button
        class="ui-button ui-button--edit"
        type="button"
        @click="startEdit"
      >
        Изменить интерфейсы
      </button>
      <button
        class="ui-button ui-button--edit"
        type="button"
        @click="remove"
      >
        Удалить линию
      </button>
    </div>
  </div>
</template>

<style scoped>
.link-card {
  display: grid;
  gap: var(--ui-space-3);
}

.link-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--ui-space-2);
}

h3 {
  margin: 0;
}

dl {
  display: grid;
  grid-template-columns: minmax(0, 7rem) minmax(0, 1fr);
  gap: var(--ui-space-2) var(--ui-space-3);
  margin: 0;
  padding: var(--ui-space-3);
  border: 1px solid var(--ui-line);
  border-radius: var(--ui-radius);
}

dt,
.link-card__muted {
  color: var(--ui-secondary);
}

dt,
dd {
  overflow-wrap: anywhere;
}

dd {
  margin: 0;
}

.link-card dd {
  min-width: 0;
}

.link-card__separator {
  padding-block-start: var(--ui-space-2);
  border-block-start: 1px solid var(--ui-line);
}

.link-card__state span {
  margin-inline-end: var(--ui-space-1);
  vertical-align: middle;
}
</style>

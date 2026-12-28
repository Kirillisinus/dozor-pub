<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useMapStore } from '../stores/map.js'

// Разметка помещений уровня: список, переименование, удаление.
// Новое помещение рисуется рамкой на карте (PlanMap), здесь — только подсказка
const props = defineProps({
  levelId: { type: Number, required: true },
  selectedId: { type: Number, default: null },
})
const emit = defineEmits(['select', 'close', 'error'])

const store = useMapStore()
const rooms = computed(() =>
  [...store.roomsOfLevel(props.levelId)].sort((a, b) =>
    a.name.localeCompare(b.name, 'ru', { numeric: true }),
  ),
)
const nodesIn = (roomId) => store.nodes.filter((n) => n.room_id === roomId).length

const list = ref(null)
watch(
  () => props.selectedId,
  async (id) => {
    await nextTick()
    list.value?.querySelector(`[data-id="${id}"]`)?.scrollIntoView({ block: 'nearest' })
  },
)

async function run(action) {
  try {
    await action()
  } catch (e) {
    emit('error', e.message)
  }
}

function rename(room) {
  const name = window.prompt('Новое название помещения', room.name)
  if (name === null) return
  run(() => store.renameRoom(room.id, name))
}

function remove(room) {
  const count = nodesIn(room.id)
  const tail = count > 0 ? ` Узлов в нём: ${count} — они останутся без помещения.` : ''
  if (!window.confirm(`Удалить помещение «${room.name}»?${tail}`)) return
  run(() => store.deleteRoom(room.id))
}
</script>

<template>
  <div class="rooms">
    <div class="ui-list-heading">
      <h3>Помещения</h3>
      <button
        class="ui-button ui-button--edit"
        type="button"
        @click="emit('close')"
      >
        Готово
      </button>
    </div>
    <p class="ui-hint">
      Обведите помещение на плане: нажмите кнопку мыши в одном углу и отпустите в противоположном.
      Щелчок по помещению выделяет его. Узлы, поставленные в помещение, получают место установки
      автоматически.
    </p>
    <p
      v-if="rooms.length === 0"
      class="ui-hint"
    >
      Помещений нет. Их можно также загрузить вместе с SVG-планом (прямоугольники
      <code>data-room</code>).
    </p>
    <ul
      v-else
      ref="list"
      class="ui-list"
    >
      <li
        v-for="room in rooms"
        :key="room.id"
        :data-id="room.id"
        :class="{ 'rooms__item--selected': room.id === selectedId }"
      >
        <a
          class="ui-link"
          :aria-current="room.id === selectedId ? 'true' : undefined"
          href="#"
          @click.prevent="emit('select', room.id)"
        >{{ room.name }}</a>
        <small>
          {{ room.source === 'plan' ? 'из плана' : 'вручную' }}, узлов: {{ nodesIn(room.id) }}
        </small>
        <span
          v-if="room.id === selectedId"
          class="ui-actions"
        >
          <button
            class="ui-button ui-button--edit"
            type="button"
            @click="rename(room)"
          >
            Переименовать
          </button>
          <button
            class="ui-button ui-button--edit ui-button--danger"
            type="button"
            @click="remove(room)"
          >
            Удалить
          </button>
        </span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.ui-list li {
  display: grid;
  gap: var(--ui-space-1);
}

.rooms__item--selected {
  border-color: var(--ui-accent-border);
  background: var(--ui-accent-soft);
}
</style>

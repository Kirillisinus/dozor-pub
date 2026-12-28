<script setup>
import { onMounted, ref } from 'vue'
import { useMapStore } from '../stores/map.js'

// Карты: сохранённые копии на сервере, скачивание и загрузка файла карты (.zip).
// Открытие и загрузка заменяют карту в текущем сеансе редактирования — их отменяет «Отменить изменения»
const emit = defineEmits(['close', 'message'])

const store = useMapStore()
const fileInput = ref(null)
const busy = ref(false)

const fmtDate = (iso) =>
  new Date(iso).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' })

async function run(action) {
  busy.value = true
  try {
    await action()
  } catch (e) {
    emit('message', e.message)
  } finally {
    busy.value = false
  }
}

onMounted(() => run(() => store.loadSavedMaps()))

function saveAs() {
  const name = window.prompt('Название копии карты, например «Корпус А, итог»')
  if (name === null) return
  run(async () => {
    await store.saveMapAs(name)
    emit('message', `Карта «${name.trim()}» сохранена`)
  })
}

const REPLACE_NOTE = 'Текущая карта будет заменена. Вернуть её можно кнопкой «Отменить изменения».'

function open(saved) {
  if (!window.confirm(`Открыть карту «${saved.name}»? ${REPLACE_NOTE}`)) return
  run(async () => {
    await store.openSavedMap(saved.id)
    emit('message', `Открыта карта «${saved.name}». Чтобы оставить её — «Сохранить изменения»`)
  })
}

function remove(saved) {
  if (!window.confirm(`Удалить сохранённую карту «${saved.name}»?`)) return
  run(() => store.deleteSavedMap(saved.id))
}

function onFileChosen(event) {
  const file = event.target.files[0]
  event.target.value = ''
  if (!file) return
  if (!window.confirm(`Загрузить карту из файла «${file.name}»? ${REPLACE_NOTE}`)) return
  run(async () => {
    const c = await store.importMap(file)
    emit(
      'message',
      `Загружено: уровней ${c.levels}, узлов ${c.nodes}, линий ${c.links}, помещений ${c.rooms}. ` +
        'Чтобы оставить карту — «Сохранить изменения»',
    )
  })
}
</script>

<template>
  <div class="maps">
    <div class="ui-list-heading">
      <h3>Карты</h3>
      <button
        class="ui-button ui-button--edit"
        type="button"
        @click="emit('close')"
      >
        Закрыть
      </button>
    </div>

    <div class="ui-actions">
      <button
        class="ui-button ui-button--edit"
        type="button"
        :disabled="busy"
        @click="saveAs"
      >
        Сохранить копию…
      </button>
      <a
        class="ui-button ui-button--edit"
        href="/api/map/export"
        download
      >Скачать файл</a>
      <button
        class="ui-button ui-button--edit"
        type="button"
        :disabled="busy"
        @click="fileInput.click()"
      >
        Загрузить из файла…
      </button>
      <input
        ref="fileInput"
        type="file"
        accept=".zip"
        hidden
        @change="onFileChosen"
      >
    </div>
    <p class="ui-hint">
      Копия хранится на сервере; файл .zip (планы, помещения, узлы, линии) можно перенести в другую
      систему. Открытие копии или файла заменяет карту — до «Сохранить изменения» это можно отменить.
    </p>

    <h4>Сохранённые копии</h4>
    <p v-if="store.savedMaps.length === 0">
      Копий нет
    </p>
    <ul
      v-else
      class="ui-list"
    >
      <li
        v-for="saved in store.savedMaps"
        :key="saved.id"
      >
        <strong>{{ saved.name }}</strong>
        <small>
          {{ fmtDate(saved.created_at) }}<template v-if="saved.user_name">, {{ saved.user_name }}</template>;
          уровней {{ saved.levels }}, узлов {{ saved.nodes }}, линий {{ saved.links }}
        </small>
        <span class="ui-actions">
          <button
            class="ui-button ui-button--edit"
            type="button"
            :disabled="busy"
            @click="open(saved)"
          >
            Открыть
          </button>
          <a
            class="ui-button ui-button--edit"
            :href="`/api/maps/${saved.id}/export`"
            download
          >Скачать</a>
          <button
            class="ui-button ui-button--edit ui-button--danger"
            type="button"
            :disabled="busy"
            @click="remove(saved)"
          >
            Удалить
          </button>
        </span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
h4 {
  margin: 0;
}

.maps {
  display: grid;
  gap: var(--ui-space-3);
}

p {
  margin: 0;
}

.ui-list li {
  display: grid;
  gap: var(--ui-space-1);
}
</style>

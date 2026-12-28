<script setup>
import { onMounted, reactive, ref } from 'vue'
import { api } from '../api.js'
import { ROLE_LABELS, useAuthStore } from '../stores/auth.js'

const auth = useAuthStore()
const users = ref([])
const error = ref('')
const info = ref('')

const form = reactive({ login: '', full_name: '', role: 'operator', password: '' })
const formError = ref('')

const editId = ref(null)
const edit = reactive({ full_name: '', role: 'operator' })

const pwId = ref(null)
const pwValue = ref('')

const LOGIN_RE = /^[a-z0-9._-]{3,50}$/

async function load() {
  try {
    users.value = await api.get('/api/users')
    error.value = ''
  } catch (e) {
    error.value = e.message
  }
}

async function create() {
  formError.value = ''
  const name = form.full_name.trim()
  if (!LOGIN_RE.test(form.login)) {
    formError.value = 'Логин: от 3 до 50 символов — строчные латинские буквы, цифры, «.», «_», «-»'
  } else if (name.length < 1 || name.length > 150) {
    formError.value = 'ФИО: от 1 до 150 символов'
  } else if (form.password.length < 8 || form.password.length > 128) {
    formError.value = 'Пароль: от 8 до 128 символов'
  }
  if (formError.value) return
  try {
    await api.post('/api/users', { ...form, full_name: name })
    Object.assign(form, { login: '', full_name: '', role: 'operator', password: '' })
    info.value = ''
    await load()
  } catch (e) {
    formError.value = e.message
  }
}

function startEdit(u) {
  editId.value = u.id
  edit.full_name = u.full_name
  edit.role = u.role
}

function startPassword(u) {
  pwId.value = u.id
  pwValue.value = ''
}

async function patch(u, body) {
  error.value = ''
  info.value = ''
  try {
    await api.patch(`/api/users/${u.id}`, body)
    editId.value = null
    await load()
  } catch (e) {
    error.value = e.message
  }
}

async function setPassword(u) {
  error.value = ''
  info.value = ''
  if (pwValue.value.length < 8 || pwValue.value.length > 128) {
    error.value = 'Пароль: от 8 до 128 символов'
    return
  }
  try {
    await api.post(`/api/users/${u.id}/password`, { password: pwValue.value })
    info.value = 'Пароль задан'
    pwId.value = null
    pwValue.value = ''
  } catch (e) {
    error.value = e.message
  }
}

onMounted(() => {
  if (auth.isAdmin) load()
})
</script>

<template>
  <div class="ui-page users">
    <p v-if="!auth.isAdmin">
      Недостаточно прав
    </p>
    <template v-else>
      <h1>Пользователи</h1>

      <form
        class="ui-card users__create"
        @submit.prevent="create"
      >
        <input
          v-model="form.login"
          class="ui-input"
          placeholder="Логин"
          aria-label="Логин"
        >
        <input
          v-model="form.full_name"
          class="ui-input"
          placeholder="ФИО"
          aria-label="ФИО"
        >
        <select
          v-model="form.role"
          class="ui-input"
          aria-label="Роль"
        >
          <option value="operator">
            Оператор
          </option>
          <option value="admin">
            Администратор
          </option>
        </select>
        <input
          v-model="form.password"
          class="ui-input"
          type="password"
          placeholder="Пароль"
          aria-label="Пароль"
          autocomplete="new-password"
        >
        <button
          class="ui-button ui-button--primary"
          type="submit"
        >
          Создать
        </button>
      </form>
      <p
        v-if="formError"
        class="ui-error"
        role="alert"
      >
        {{ formError }}
      </p>

      <p
        v-if="error"
        class="ui-error"
        role="alert"
      >
        {{ error }}
      </p>
      <p
        v-if="info"
        class="ui-status--ok"
        role="status"
      >
        {{ info }}
      </p>

      <div class="ui-card users__table">
        <table class="ui-table">
          <thead>
            <tr>
              <th>Логин</th>
              <th>ФИО</th>
              <th>Роль</th>
              <th>Состояние</th>
              <th />
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="u in users"
              :key="u.id"
            >
              <td>{{ u.login }}</td>
              <template v-if="editId === u.id">
                <td>
                  <input
                    v-model="edit.full_name"
                    class="ui-input"
                    aria-label="ФИО"
                  >
                </td>
                <td>
                  <select
                    v-model="edit.role"
                    class="ui-input"
                    aria-label="Роль"
                  >
                    <option value="operator">
                      Оператор
                    </option>
                    <option value="admin">
                      Администратор
                    </option>
                  </select>
                </td>
              </template>
              <template v-else>
                <td>{{ u.full_name }}</td>
                <td>{{ ROLE_LABELS[u.role] }}</td>
              </template>
              <td>{{ u.is_active ? 'Активна' : 'Заблокирована' }}</td>
              <td>
                <div class="ui-actions">
                  <template v-if="editId === u.id">
                    <button
                      class="ui-button ui-button--primary"
                      @click="patch(u, { full_name: edit.full_name, role: edit.role })"
                    >
                      Сохранить
                    </button>
                    <button
                      class="ui-button"
                      @click="editId = null"
                    >
                      Отмена
                    </button>
                  </template>
                  <button
                    v-else
                    class="ui-button"
                    @click="startEdit(u)"
                  >
                    Изменить
                  </button>
                  <button
                    class="ui-button"
                    :class="{ 'ui-button--danger': u.is_active }"
                    @click="patch(u, { is_active: !u.is_active })"
                  >
                    {{ u.is_active ? 'Заблокировать' : 'Разблокировать' }}
                  </button>
                  <template v-if="u.id !== auth.user.id">
                    <template v-if="pwId === u.id">
                      <input
                        v-model="pwValue"
                        class="ui-input"
                        aria-label="Новый пароль"
                        type="password"
                        placeholder="Новый пароль"
                        autocomplete="new-password"
                      >
                      <button
                        class="ui-button"
                        @click="setPassword(u)"
                      >
                        Задать
                      </button>
                      <button
                        class="ui-button"
                        @click="pwId = null"
                      >
                        Отмена
                      </button>
                    </template>
                    <button
                      v-else
                      class="ui-button"
                      @click="startPassword(u)"
                    >
                      Задать пароль
                    </button>
                  </template>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
</template>

<style scoped>
.users {
  max-width: 100%;
}

.users__create {
  display: flex;
  flex-wrap: wrap;
  gap: var(--ui-space-3);
  margin-block-end: var(--ui-space-4);
}

.users__create .ui-input {
  flex: 1 1 10rem;
}

.users__table {
  overflow-x: auto;
  padding: 0;
}

td {
  overflow-wrap: anywhere;
}

td .ui-input {
  min-width: 7rem;
}
</style>

<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { api } from '../api.js'
import { ROLE_LABELS, useAuthStore } from '../stores/auth.js'
import { subscribeVkProfile } from '../stream.js'

const auth = useAuthStore()
const current = ref('')
const next = ref('')
const repeat = ref('')
const error = ref('')
const done = ref('')
const VK_PROFILE = '/api/profile/vk'
const vk = ref(null)
const vkCode = ref(null)
const vkBusy = ref(false)
const vkError = ref('')
const vkLoadError = ref('')
const vkDone = ref('')
let vkRequest
let unsubscribeVk
let expiryTimer

async function loadVk() {
  vkRequest?.abort()
  const request = new AbortController()
  vkRequest = request
  try {
    const profile = await api.get(VK_PROFILE, { signal: request.signal })
    if (request.signal.aborted) return
    vk.value = profile
    vkLoadError.value = ''
    const expiry = profile.code_expires_at
    if (vkCode.value?.expires_at !== expiry) vkCode.value = null
    clearTimeout(expiryTimer)
    const remaining = Date.parse(expiry) - Date.now()
    if (remaining > 0) expiryTimer = setTimeout(loadVk, remaining)
  } catch (error) {
    if (!request.signal.aborted) vkLoadError.value = error.message
  }
}

async function invokeVk(action) {
  vkBusy.value = true
  vkError.value = ''
  vkDone.value = ''
  try {
    if (action === 'code') {
      const code = await api.post(`${VK_PROFILE}/code`)
      vkCode.value = code
      vk.value = { ...vk.value, binding_status: 'pending', code_expires_at: code.expires_at }
    } else if (action === 'test') {
      await api.post(`${VK_PROFILE}/test`)
      vkDone.value = 'Тестовое сообщение поставлено в очередь'
    } else {
      await api.delete(VK_PROFILE)
      vkCode.value = null
    }
  } catch (error) {
    vkError.value = error.message
  } finally {
    if (unsubscribeVk) await loadVk()
    vkBusy.value = false
  }
}

const formatExpiry = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' })

onMounted(() => {
  unsubscribeVk = subscribeVkProfile(loadVk)
  loadVk()
})

onUnmounted(() => {
  unsubscribeVk?.()
  unsubscribeVk = null
  vkRequest?.abort()
  clearTimeout(expiryTimer)
})

async function submit() {
  error.value = ''
  done.value = ''
  if (!current.value || !next.value || !repeat.value) {
    error.value = 'Заполните все поля'
    return
  }
  if (next.value.length < 8 || next.value.length > 128) {
    error.value = 'Пароль: от 8 до 128 символов'
    return
  }
  if (next.value !== repeat.value) {
    error.value = 'Пароли не совпадают'
    return
  }
  try {
    await api.post('/api/auth/password', {
      current_password: current.value,
      new_password: next.value,
    })
    done.value = 'Пароль изменён'
    current.value = ''
    next.value = ''
    repeat.value = ''
  } catch (e) {
    error.value = e.message
  }
}
</script>

<template>
  <div class="ui-page profile">
    <h1>Профиль</h1>
    <dl
      v-if="auth.user"
      class="ui-card profile__details"
    >
      <dt>Логин</dt>
      <dd>{{ auth.user.login }}</dd>
      <dt>ФИО</dt>
      <dd>{{ auth.user.full_name }}</dd>
      <dt>Роль</dt>
      <dd>{{ ROLE_LABELS[auth.user.role] }}</dd>
    </dl>
    <section class="ui-card ui-form profile__vk">
      <h2>ВКонтакте</h2>
      <p
        v-if="vkLoadError"
        class="ui-error"
        role="alert"
      >
        {{ vkLoadError }}
      </p>
      <template v-if="vk">
        <p v-if="vk.binding_status === 'bound'">
          Диалог подключён
        </p>
        <template v-else-if="vk.binding_status === 'pending'">
          <p v-if="vkCode">
            Отправьте код <strong>{{ vkCode.code }}</strong>
            <a
              :href="vkCode.dialog_url"
              target="_blank"
              rel="noopener noreferrer"
            >в диалог с сообществом</a>.
          </p>
          <p v-else>
            Код выдан. Чтобы увидеть код и ссылку, запросите новый.
          </p>
          <p>
            Код действует до
            <time :datetime="vk.code_expires_at">{{ formatExpiry.format(new Date(vk.code_expires_at)) }}</time>.
          </p>
        </template>
        <p v-else>
          Диалог не подключён
        </p>

        <p
          v-if="vk.channel_error"
          class="ui-error"
          role="status"
        >
          {{ vk.channel_error }}
        </p>
        <p
          v-if="vkError"
          class="ui-error"
          role="alert"
        >
          {{ vkError }}
        </p>
        <p
          v-if="vkDone"
          class="ui-status--ok"
          role="status"
        >
          {{ vkDone }}
        </p>

        <div class="profile__vk-actions">
          <button
            v-if="vk.binding_status === 'bound'"
            class="ui-button ui-button--primary"
            type="button"
            :disabled="vkBusy"
            @click="invokeVk('test')"
          >
            Отправить тестовое сообщение
          </button>
          <button
            v-else
            class="ui-button ui-button--primary"
            type="button"
            :disabled="vkBusy"
            @click="invokeVk('code')"
          >
            {{ vk.binding_status === 'pending' ? 'Получить новый код' : 'Получить код' }}
          </button>
          <button
            v-if="vk.binding_status !== 'unbound'"
            class="ui-button"
            type="button"
            :disabled="vkBusy"
            @click="invokeVk('delete')"
          >
            {{ vk.binding_status === 'bound' ? 'Отвязать' : 'Отменить код' }}
          </button>
        </div>
      </template>
      <p
        v-else-if="!vkLoadError"
        role="status"
      >
        Загрузка состояния…
      </p>
    </section>
    <form
      class="ui-card ui-form"
      @submit.prevent="submit"
    >
      <h2>Смена пароля</h2>
      <label class="ui-field">
        Текущий пароль
        <input
          v-model="current"
          class="ui-input"
          type="password"
          autocomplete="current-password"
        >
      </label>
      <label class="ui-field">
        Новый пароль
        <input
          v-model="next"
          class="ui-input"
          type="password"
          autocomplete="new-password"
        >
      </label>
      <label class="ui-field">
        Повтор нового пароля
        <input
          v-model="repeat"
          class="ui-input"
          type="password"
          autocomplete="new-password"
        >
      </label>
      <p
        v-if="error"
        class="ui-error"
        role="alert"
      >
        {{ error }}
      </p>
      <p
        v-if="done"
        class="ui-status--ok"
        role="status"
      >
        {{ done }}
      </p>
      <button
        class="ui-button ui-button--primary"
        type="submit"
      >
        Сменить пароль
      </button>
    </form>
  </div>
</template>

<style scoped>
.profile {
  max-width: 34rem;
}

.profile__details {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: var(--ui-space-2) var(--ui-space-4);
  margin: 0 0 var(--ui-space-4);
}

dt {
  color: var(--ui-secondary);
}

dd {
  margin: 0;
  overflow-wrap: anywhere;
}

form .ui-button {
  justify-self: start;
}

.profile__vk {
  margin-bottom: var(--ui-space-4);
}

.profile__vk p {
  margin: 0;
}

.profile__vk-actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--ui-space-2);
}
</style>

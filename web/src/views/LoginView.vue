<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth.js'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()
const login = ref('')
const password = ref('')
const error = ref(route.query.expired === '1' ? 'Сеанс завершён, войдите снова' : '')
const busy = ref(false)

const target = computed(() => {
  const r = route.query.redirect
  return typeof r === 'string' && r.startsWith('/') && !r.startsWith('//') ? r : '/map'
})

async function submit() {
  if (!login.value.trim() || !password.value) {
    error.value = 'Введите логин и пароль'
    return
  }
  busy.value = true
  error.value = ''
  try {
    await auth.login(login.value.trim(), password.value)
    router.replace(target.value)
  } catch (e) {
    error.value = e.message
    password.value = ''
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="login-page ui-page">
    <form
      class="login-form ui-card ui-form"
      @submit.prevent="submit"
    >
      <h1>dozor — вход</h1>
      <label class="ui-field">
        Логин
        <input
          v-model="login"
          class="ui-input"
          type="text"
          autocomplete="username"
        >
      </label>
      <label class="ui-field">
        Пароль
        <input
          v-model="password"
          class="ui-input"
          type="password"
          autocomplete="current-password"
        >
      </label>
      <p
        v-if="error"
        class="ui-error"
        role="alert"
      >
        {{ error }}
      </p>
      <button
        class="ui-button ui-button--primary"
        type="submit"
        :disabled="busy"
      >
        Войти
      </button>
    </form>
  </div>
</template>

<style scoped>
.login-page {
  display: grid;
  min-height: 100%;
  place-items: center;
  background: var(--ui-canvas);
}

.login-form {
  width: min(100%, 24rem);
}
</style>

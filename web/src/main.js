import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router.js'
import { setUnauthorizedHandler } from './api.js'
import { useAuthStore } from './stores/auth.js'
import './styles.css'

const app = createApp(App)
app.use(createPinia())
app.use(router)

setUnauthorizedHandler(() => {
  useAuthStore().clear()
  const current = router.currentRoute.value
  if (current.path === '/login') return
  router.replace({ path: '/login', query: { redirect: current.fullPath, expired: '1' } })
})

app.mount('#app')

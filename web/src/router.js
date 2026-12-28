import { createRouter, createWebHistory } from 'vue-router'
import LoginView from './views/LoginView.vue'
import MapView from './views/MapView.vue'
import UsersView from './views/UsersView.vue'
import ProfileView from './views/ProfileView.vue'
import SettingsView from './views/SettingsView.vue'
import { useAuthStore } from './stores/auth.js'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', component: LoginView, meta: { public: true } },
    { path: '/map', component: MapView },
    { path: '/users', component: UsersView },
    { path: '/profile', component: ProfileView },
    { path: '/settings', component: SettingsView, meta: { admin: true } },
    { path: '/', redirect: '/map' },
    { path: '/:pathMatch(.*)*', redirect: '/map' },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (!auth.loaded) await auth.fetchMe()
  if (!auth.user && !to.meta.public) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  if (auth.user && to.path === '/login') return '/map'
  if (to.meta.admin && !auth.isAdmin) return '/map'
})

export default router

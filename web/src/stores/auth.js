import { defineStore } from 'pinia'
import { api } from '../api.js'

export const ROLE_LABELS = { operator: 'Оператор', admin: 'Администратор' }

export const useAuthStore = defineStore('auth', {
  state: () => ({ user: null, loaded: false }),
  getters: {
    isAdmin: (state) => state.user?.role === 'admin',
  },
  actions: {
    async fetchMe() {
      try {
        this.user = await api.get('/api/auth/me', { handle401: false })
      } catch {
        this.user = null
      }
      this.loaded = true
    },
    async login(login, password) {
      this.user = await api.post('/api/auth/login', { login, password }, { handle401: false })
    },
    async logout() {
      try {
        await api.post('/api/auth/logout', null, { handle401: false })
      } catch {
        // истёкший сеанс — выходим в любом случае
      }
      this.clear()
    },
    clear() {
      this.user = null
    },
  },
})

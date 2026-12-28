<script setup>
import { watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ROLE_LABELS, useAuthStore } from '../stores/auth.js'
import { useStreamStore } from '../stores/stream.js'
import UiIcon from './UiIcon.vue'

const collapsed = defineModel('collapsed', { type: Boolean, required: true })
const journalOpen = defineModel('journalOpen', { type: Boolean, required: true })
const auth = useAuthStore()
const streamStore = useStreamStore()
const router = useRouter()
const route = useRoute()

watch(
  () => streamStore.notifications[0],
  (event, _, onCleanup) => {
    if (!event) return
    const timer = setTimeout(() => streamStore.notifications.shift(), 5000)
    onCleanup(() => clearTimeout(timer))
  },
)

async function logout() {
  await auth.logout()
  router.replace('/login')
}
</script>

<template>
  <header
    class="app-header ui-text"
    :class="{ 'app-header--collapsed': collapsed }"
  >
    <nav aria-label="Основное меню">
      <div class="app-header__top">
        <RouterLink
          to="/map"
          class="ui-button app-header__brand"
          aria-label="Дозор — Карта"
          title="Карта"
        >
          <UiIcon name="brand" />
          <span class="app-header__label">Дозор</span>
        </RouterLink>
        <button
          class="ui-button app-header__toggle"
          type="button"
          :aria-expanded="!collapsed"
          :aria-label="collapsed ? 'Развернуть меню' : 'Свернуть меню'"
          :title="collapsed ? 'Развернуть меню' : 'Свернуть меню'"
          @click="collapsed = !collapsed"
        >
          <UiIcon name="collapse" />
        </button>
      </div>
      <button
        v-if="route.path === '/map' && auth.user"
        class="ui-button"
        type="button"
        aria-label="Журнал событий"
        title="Журнал событий"
        :aria-expanded="journalOpen"
        aria-controls="map-side-panel"
        @click="journalOpen = !journalOpen"
      >
        <UiIcon name="journal" />
        <span class="app-header__label">Журнал событий</span>
      </button>
      <RouterLink
        v-if="auth.isAdmin"
        class="ui-button"
        to="/users"
        aria-label="Пользователи"
        title="Пользователи"
      >
        <UiIcon name="users" />
        <span class="app-header__label">Пользователи</span>
      </RouterLink>
      <RouterLink
        v-if="auth.isAdmin"
        class="ui-button"
        to="/settings"
        aria-label="Настройки"
        title="Настройки"
      >
        <UiIcon name="settings" />
        <span class="app-header__label">Настройки</span>
      </RouterLink>
    </nav>
    <div
      v-if="(auth.user && !streamStore.connected) || streamStore.notifications.length"
      class="app-header__notices"
    >
      <span
        v-if="auth.user && !streamStore.connected"
        class="offline"
      >
        Нет связи с сервером
      </span>
      <span
        v-if="streamStore.notifications.length"
        class="ui-value"
        role="status"
      >
        {{ streamStore.notifications[0].message }}
      </span>
    </div>
    <div
      v-if="auth.user"
      class="user"
    >
      <RouterLink
        class="ui-button"
        to="/profile"
        :aria-label="auth.user.full_name"
        :title="auth.user.full_name + ' — ' + ROLE_LABELS[auth.user.role]"
      >
        <UiIcon name="profile" />
        <span class="app-header__label">{{ auth.user.full_name }}</span>
      </RouterLink>
      <span class="app-header__label user__role">{{ ROLE_LABELS[auth.user.role] }}</span>
      <button
        class="ui-button"
        type="button"
        aria-label="Выйти"
        title="Выйти"
        @click="logout"
      >
        <UiIcon name="logout" />
        <span class="app-header__label">Выйти</span>
      </button>
    </div>
  </header>
</template>

<style scoped>
.app-header {
  display: flex;
  flex-direction: column;
  gap: var(--ui-space-3);
  min-width: 0;
  padding: var(--ui-space-4) var(--ui-space-3);
  border-inline-end: 1px solid var(--ui-line);
  background: var(--ui-rail);
  overflow: auto;
}

nav,
.user {
  display: flex;
  flex-direction: column;
  gap: var(--ui-space-2);
}

.app-header .ui-button {
  justify-content: flex-start;
  min-width: 0;
  text-align: start;
  overflow-wrap: anywhere;
}

.app-header .app-header__brand {
  font-size: var(--ui-type-brand);
}

.app-header__top {
  display: flex;
  gap: var(--ui-space-1);
}

.app-header__toggle {
  display: none;
}

.app-header__notices {
  display: grid;
  gap: var(--ui-space-3);
}

.user {
  margin-block-start: auto;
}

.user__role {
  padding-inline: var(--ui-space-2);
  color: var(--ui-secondary);
  font-size: var(--ui-type-small);
}

.offline {
  color: var(--ui-fault);
  font-weight: 600;
}

@media (min-width: 851px) {
  .app-header .app-header__brand {
    flex: 1;
    padding-inline: var(--ui-space-2);
    gap: var(--ui-space-1);
    font-size: var(--ui-type-title);
  }

  .app-header .app-header__toggle {
    display: inline-flex;
    justify-content: center;
    width: var(--ui-control-height);
    flex: none;
    padding: var(--ui-space-2);
  }

  .app-header--collapsed .app-header__top {
    flex-direction: column;
    gap: var(--ui-space-2);
  }

  .app-header--collapsed {
    padding-inline: var(--ui-space-2);
  }

  .app-header--collapsed .ui-button {
    justify-content: center;
    padding-inline: var(--ui-space-2);
  }

  .app-header--collapsed .app-header__toggle {
    width: 100%;
  }

  .app-header--collapsed .app-header__label {
    display: none;
  }

  .app-header--collapsed .app-header__toggle .ui-icon {
    transform: scaleX(-1);
  }

  .app-header--collapsed .app-header__notices {
    position: fixed;
    z-index: 1100;
    inset-inline-start: calc(var(--app-menu-width) + var(--ui-space-3));
    inset-block-end: var(--ui-space-3);
    max-width: min(24rem, 50vw);
    padding: var(--ui-space-2) var(--ui-space-3);
    border: 1px solid var(--ui-line);
    border-radius: var(--ui-radius);
    background: var(--ui-surface);
  }
}

@media (max-width: 850px) {
  .app-header {
    flex-direction: row;
    flex-wrap: wrap;
    align-items: center;
    padding: var(--ui-space-2) var(--ui-space-3);
    border-inline-end: 0;
    border-block-end: 1px solid var(--ui-line);
  }

  nav,
  .user {
    flex-direction: row;
    flex-wrap: wrap;
    align-items: center;
    min-width: 0;
    max-width: 100%;
  }

  .user {
    margin-block-start: 0;
    margin-inline-start: auto;
  }
}
</style>

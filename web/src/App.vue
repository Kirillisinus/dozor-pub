<script setup>
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppHeader from './components/AppHeader.vue'
import { closeStream, openStream } from './stream.js'
import { useAuthStore } from './stores/auth.js'
import { useMapStore } from './stores/map.js'
import { useStandStore } from './stores/stand.js'

const route = useRoute()
const auth = useAuthStore()
const map = useMapStore()
const stand = useStandStore()
const menuCollapsed = ref(false)
const journalOpen = ref(false)

watch(() => route.path, () => { journalOpen.value = false })

// Поток событий открыт, пока пользователь вошёл
watch(
  () => auth.user,
  (user) => {
    if (user) {
      openStream()
    } else {
      closeStream()
      map.stopRefresh()
      map.$reset()
      stand.reset()
    }
  },
  { immediate: true },
)

</script>

<template>
  <div
    class="app"
    :class="{ 'app--private': !route.meta.public, 'app--menu-collapsed': menuCollapsed }"
  >
    <AppHeader
      v-if="!route.meta.public"
      v-model:collapsed="menuCollapsed"
      v-model:journal-open="journalOpen"
    />
    <div class="content">
      <RouterView v-slot="{ Component }">
        <component
          :is="Component"
          v-if="route.path === '/map'"
          v-model:journal-open="journalOpen"
        />
        <component
          :is="Component"
          v-else
        />
      </RouterView>
    </div>
  </div>
</template>

<style scoped>
.app {
  height: 100%;
}

.app--private {
  --app-menu-width: 192px;
  display: grid;
  grid-template-columns: var(--app-menu-width) minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
}

.content {
  height: 100%;
  min-width: 0;
  min-height: 0;
  overflow: auto;
}

@media (max-width: 1100px) {
  .app--private {
    --app-menu-width: 172px;
  }
}

@media (min-width: 851px) {
  .app--menu-collapsed {
    --app-menu-width: 64px;
  }
}

@media (max-width: 850px) {
  .app--private {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr);
  }
}
</style>

<script setup>
import { STATE_ICONS, STATE_LABELS } from '../map/icons.js'

defineProps({
  levels: { type: Array, required: true },
  currentId: { type: Number, default: null },
})
defineEmits(['select'])
</script>

<template>
  <div
    v-if="levels.length"
    class="level-switcher"
  >
    <button
      v-for="level in levels"
      :key="level.id"
      type="button"
      class="ui-button level-switcher__tab"
      :aria-current="level.id === currentId ? 'true' : undefined"
      :aria-label="`${level.name} — ${STATE_LABELS[level.state] ?? STATE_LABELS.no_data}`"
      :title="STATE_LABELS[level.state] ?? STATE_LABELS.no_data"
      @click="$emit('select', level.id)"
    >
      <!-- eslint-disable vue/no-v-html -->
      <span
        class="level-switcher__icon"
        aria-hidden="true"
        v-html="STATE_ICONS[level.state] ?? STATE_ICONS.no_data"
      />
      <!-- eslint-enable vue/no-v-html -->
      {{ level.name }}
    </button>
  </div>
</template>

<style scoped>
.level-switcher {
  display: flex;
  flex-wrap: wrap;
  gap: var(--ui-space-2);
  min-width: 0;
}

.level-switcher__tab {
  min-width: 0;
  max-width: 100%;
  overflow-wrap: anywhere;
}

.level-switcher__icon {
  display: flex;
  flex: none;
}
</style>

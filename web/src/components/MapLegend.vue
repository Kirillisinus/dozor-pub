<script setup>
import { LINK_STYLES, STATE_ICONS, STATE_LABELS } from '../map/icons.js'

const states = Object.keys(STATE_LABELS)
</script>

<template>
  <div class="map-legend">
    <div
      v-for="s in states"
      :key="s"
      class="map-legend__item"
    >
      <!-- eslint-disable-next-line vue/no-v-html -->
      <span v-html="STATE_ICONS[s]" />
      <span class="map-legend__line">
        <svg
          v-if="LINK_STYLES[s]"
          width="26"
          height="8"
          aria-hidden="true"
        >
          <line
            x1="1"
            y1="4"
            x2="25"
            y2="4"
            :stroke="LINK_STYLES[s].color"
            :stroke-width="LINK_STYLES[s].weight"
            :stroke-dasharray="LINK_STYLES[s].dashArray"
          />
        </svg>
      </span>
      {{ STATE_LABELS[s] }}
    </div>
  </div>
</template>

<style scoped>
.map-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  box-sizing: border-box;
  gap: var(--ui-space-1) var(--ui-space-4);
  min-height: 48px;
  padding: var(--ui-space-2) var(--ui-space-4);
  border-block-start: 1px solid var(--ui-line);
  background: var(--ui-surface);
  font: var(--ui-type-small)/1.5 var(--ui-font);
  color: var(--ui-ink);
}

.map-legend__item {
  display: flex;
  align-items: center;
  gap: 6px;
  line-height: 1.5;
}

.map-legend__line {
  display: flex;
  width: 26px;
}
</style>

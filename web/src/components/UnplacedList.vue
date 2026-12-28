<script setup>
import { TYPE_LABELS } from '../map/icons.js'

defineProps({
  nodes: { type: Array, default: () => [] },
  canPlace: { type: Boolean, default: false },
})

function onDragStart(event, node) {
  event.dataTransfer.setData('text/plain', String(node.id))
  event.dataTransfer.effectAllowed = 'move'
}
</script>

<template>
  <div class="unplaced">
    <h4>Неразмещённые узлы</h4>
    <p
      v-if="!canPlace"
      class="ui-status--warn"
    >
      Сначала загрузите план уровня
    </p>
    <p v-if="nodes.length === 0">
      Все узлы размещены
    </p>
    <ul
      v-else
      class="ui-list"
    >
      <li
        v-for="node in nodes"
        :key="node.id"
        :draggable="canPlace"
        :class="{ 'unplaced__item--drag': canPlace }"
        @dragstart="canPlace && onDragStart($event, node)"
      >
        {{ node.name }}, {{ TYPE_LABELS[node.type] ?? node.type }}, {{ node.ip_address }}
      </li>
    </ul>
  </div>
</template>

<style scoped>
.unplaced h4 {
  margin: 0 0 var(--ui-space-2);
}

.unplaced__item--drag {
  cursor: grab;
}

.unplaced__item--drag:hover {
  background: var(--ui-hover);
}
</style>

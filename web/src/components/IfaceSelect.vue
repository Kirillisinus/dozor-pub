<script setup>
import { computed } from 'vue'
import { useMapStore } from '../stores/map.js'

// Выпадающий список интерфейсов узла: eth1…eth8, занятые другими линиями помечены
const IFACE_NAMES = Array.from({ length: 8 }, (_, i) => `eth${i + 1}`)

const props = defineProps({
  modelValue: { type: String, default: '' },
  nodeId: { type: Number, default: null },
  exceptLinkId: { type: Number, default: null },
})
const emit = defineEmits(['update:modelValue'])

const store = useMapStore()

const options = computed(() => {
  const used = props.nodeId === null ? new Set() : store.usedIfaces(props.nodeId, props.exceptLinkId)
  const names = [...IFACE_NAMES]
  // Значение вне списка (например, из демо-данных) остаётся доступным
  if (props.modelValue && !names.includes(props.modelValue)) names.push(props.modelValue)
  return names.map((name) => ({ name, busy: used.has(name) && name !== props.modelValue }))
})
</script>

<template>
  <select
    class="ui-input"
    :value="modelValue"
    @change="emit('update:modelValue', $event.target.value)"
  >
    <option value="">
      — не указан —
    </option>
    <option
      v-for="o in options"
      :key="o.name"
      :value="o.name"
      :disabled="o.busy"
    >
      {{ o.name }}{{ o.busy ? ' (занят)' : '' }}
    </option>
  </select>
</template>

<script setup>
import {
  Check, LoaderCircle, LogOut, Minus, MonitorCog, Network, NotebookText,
  PanelLeftClose, Pencil, Plus, SlidersHorizontal, User, Users,
} from 'lucide-static'

defineProps({
  name: { type: String, required: true },
})

const icons = {
  brand: Network,
  collapse: PanelLeftClose,
  journal: NotebookText,
  users: Users,
  settings: SlidersHorizontal,
  profile: User,
  logout: LogOut,
  edit: Pencil,
  stand: MonitorCog,
  check: Check,
  'zoom-out': Minus,
  'zoom-in': Plus,
  loading: LoaderCircle,
}
</script>

<template>
  <!-- eslint-disable vue/no-v-html -->
  <span
    class="ui-icon"
    aria-hidden="true"
    v-html="icons[name]"
  />
  <!-- eslint-enable vue/no-v-html -->
</template>

<style scoped>
.ui-icon {
  display: inline-flex;
  width: 18px;
  height: 18px;
  flex: none;
  vertical-align: middle;
}

.ui-icon :deep(svg) {
  width: 100%;
  height: 100%;
  stroke-width: 1.7;
}
</style>

<template>
  <el-sub-menu v-if="hasVisibleChildren" :index="menu.path || String(menu.id)">
    <template #title>
      <el-icon v-if="menu.meta?.icon"><component :is="menu.meta.icon" /></el-icon>
      <span>{{ menu.meta?.title }}</span>
    </template>
    <sidebar-item v-for="child in menu.children" :key="child.id" :menu="child" />
  </el-sub-menu>

  <el-menu-item v-else-if="!menu.children?.length && menu.component" :index="menu.path">
    <el-icon v-if="menu.meta?.icon"><component :is="menu.meta.icon" /></el-icon>
    <template #title>{{ menu.meta?.title }}</template>
  </el-menu-item>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({ menu: { type: Object, required: true } })

const hasVisibleChildren = computed(() =>
  Boolean(props.menu.children?.some((child) => child.children?.length || child.component))
)
</script>

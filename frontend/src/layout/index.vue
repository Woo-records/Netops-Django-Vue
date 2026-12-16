<template>
  <el-container class="layout">
    <el-aside :width="collapsed ? '64px' : '220px'" class="layout-aside">
      <div class="logo">
        <el-icon :size="22"><Connection /></el-icon>
        <span v-show="!collapsed">NetOps 平台</span>
      </div>
      <el-scrollbar>
        <el-menu
          :default-active="activeMenu"
          :collapse="collapsed"
          :collapse-transition="false"
          router
          class="layout-menu"
        >
          <el-menu-item index="/dashboard">
            <el-icon><HomeFilled /></el-icon>
            <template #title>工作台</template>
          </el-menu-item>
          <sidebar-item v-for="menu in menus" :key="menu.id" :menu="menu" />
        </el-menu>
      </el-scrollbar>
    </el-aside>

    <el-container>
      <el-header class="layout-header">
        <div class="header-left">
          <el-icon class="collapse-btn" @click="appStore.toggleSidebar()">
            <component :is="collapsed ? 'Expand' : 'Fold'" />
          </el-icon>
          <el-breadcrumb separator="/">
            <el-breadcrumb-item :to="{ path: '/dashboard' }">首页</el-breadcrumb-item>
            <el-breadcrumb-item v-if="route.meta?.title">{{ route.meta.title }}</el-breadcrumb-item>
          </el-breadcrumb>
        </div>
        <div class="header-right">
          <el-tag size="small" :type="dbStatus === 'up' ? 'success' : 'danger'" effect="plain">
            {{ dbStatus === 'up' ? '服务正常' : '服务异常' }}
          </el-tag>
          <el-dropdown @command="onCommand">
            <span class="user">
              <el-avatar :size="28">{{ userStore.displayName.slice(0, 1) }}</el-avatar>
              <span class="username">{{ userStore.displayName }}</span>
              <el-icon><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="profile">个人中心</el-dropdown-item>
                <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>

      <el-main class="layout-main">
        <router-view v-slot="{ Component }">
          <keep-alive :include="cachedViews">
            <component :is="Component" />
          </keep-alive>
        </router-view>
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import SidebarItem from './SidebarItem.vue'
import { useAppStore } from '@/store/app'
import { useUserStore } from '@/store/user'
import { systemApi } from '@/api'

const route = useRoute()
const router = useRouter()
const appStore = useAppStore()
const userStore = useUserStore()
const dbStatus = ref('up')

const collapsed = computed(() => appStore.sidebarCollapsed)
const menus = computed(() => userStore.menus)
const activeMenu = computed(() => route.path)
const cachedViews = computed(() =>
  router.getRoutes().filter((item) => item.meta?.keepAlive).map((item) => item.name)
)

async function onCommand(command) {
  if (command === 'logout') {
    await ElMessageBox.confirm('确定要退出登录吗？', '提示', { type: 'warning' })
    await userStore.logout()
    await router.replace('/login')
  } else if (command === 'profile') {
    router.push('/system/profile')
  }
}

onMounted(async () => {
  try {
    const data = await systemApi.serverInfo()
    dbStatus.value = data ? 'up' : 'up'
  } catch (error) {
    dbStatus.value = 'down'
  }
})
</script>

<style scoped>
.layout { height: 100vh; }
.layout-aside {
  background: #1f2937;
  transition: width 0.2s;
  overflow: hidden;
}
.logo {
  height: 56px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 18px;
  color: #fff;
  font-weight: 600;
  letter-spacing: 0.5px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  white-space: nowrap;
}
.layout-menu {
  border-right: none;
  background: transparent;
  --el-menu-bg-color: transparent;
  --el-menu-text-color: #cbd5e1;
  --el-menu-hover-bg-color: rgba(255, 255, 255, 0.06);
  --el-menu-active-color: #409eff;
  /* 菜单是导航不是文本：禁用选中，避免点击后出现文本光标/选中高亮，看起来像可编辑 */
  user-select: none;
}
/* 菜单展开后内容超高时 el-scrollbar 会在右边缘露出 6px 灰色竖条，
   看起来像一根莫名的光标，这里直接隐藏（滚轮/触控板仍可滚动） */
.layout-aside :deep(.el-scrollbar__bar) {
  display: none;
}
.layout-aside :deep(.el-menu-item:focus),
.layout-aside :deep(.el-sub-menu__title:focus) {
  outline: none;
}
.layout-header {
  height: 56px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: #fff;
  border-bottom: 1px solid #eef1f6;
  padding: 0 16px;
}
.header-left { display: flex; align-items: center; gap: 14px; }
.collapse-btn { cursor: pointer; font-size: 18px; color: #475569; }
.header-right { display: flex; align-items: center; gap: 16px; }
.user { display: flex; align-items: center; gap: 8px; cursor: pointer; }
.username { font-size: 14px; color: #334155; }
.layout-main { background: #f5f7fa; padding: 16px; overflow: auto; }
</style>

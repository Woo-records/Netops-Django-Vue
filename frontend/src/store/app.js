import { defineStore } from 'pinia'

export const useAppStore = defineStore('app', {
  state: () => ({
    sidebarCollapsed: localStorage.getItem('netops_sidebar') === '1',
    appTitle: 'NetOps 管理平台'
  }),
  actions: {
    toggleSidebar() {
      this.sidebarCollapsed = !this.sidebarCollapsed
      localStorage.setItem('netops_sidebar', this.sidebarCollapsed ? '1' : '0')
    }
  }
})

import { defineStore } from 'pinia'
import { authApi, systemApi } from '@/api'
import { setAuth, clearAuth, getToken } from '@/utils/auth'

/**
 * 用户态：登录、权限、路由菜单。
 * 菜单与按钮权限都来自后端 /system/menu/routes/，前端不再维护一份静态菜单表。
 */
export const useUserStore = defineStore('user', {
  state: () => ({
    token: getToken(),
    user: null,
    roles: [],
    perms: [],
    menus: [],
    loaded: false
  }),
  getters: {
    isLogin: (state) => Boolean(state.token),
    displayName: (state) => state.user?.name || state.user?.nickname || state.user?.username || ''
  },
  actions: {
    async login(payload) {
      const data = await authApi.login(payload)
      setAuth({ access: data.access, refresh: data.refresh })
      this.token = data.access
      this.user = data.user
      this.perms = data.perms || []
      await this.loadRoutes()
      return data
    },
    async loadProfile() {
      const data = await authApi.profile()
      this.user = data.user
      this.roles = data.roles || []
      this.perms = data.perms || []
      return data
    },
    async loadRoutes() {
      const data = await systemApi.routes()
      this.menus = data.menus || []
      this.perms = data.perms || []
      this.loaded = true
      return this.menus
    },
    async logout() {
      try {
        await authApi.logout()
      } catch (error) {
        // 忽略登出接口异常，本地状态必须清干净
      }
      clearAuth()
      this.$reset()
    }
  }
})

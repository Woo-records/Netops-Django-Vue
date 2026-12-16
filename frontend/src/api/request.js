/**
 * 统一请求层。
 *
 * 原项目 request.js 把同一段 axios 逻辑复制了 4 份（PUT/DELETE、GET2、else…），
 * token 前缀硬编码 "JWT "，没有拦截器、没有刷新、错误处理散落各处。
 * 这里只有一个实例 + 两个拦截器，业务代码拿到的直接是 data。
 *
 * 刷新策略（踩过坑）：一次请求最多刷新一次；刷新失败后 10s 内不再尝试。
 * 否则 token 被判失效时会出现「请求→4001→刷新→再请求→4001」的无限循环，
 * 线上曾因此在一分钟内打出上千次 /auth/refresh/。
 */
import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '@/router'
import { getToken, getRefreshToken, setToken, setRefreshToken, clearAuth } from '@/utils/auth'

const service = axios.create({
  baseURL: import.meta.env.VITE_API_BASE || '/api',
  timeout: 20000
})

const REFRESH_COOLDOWN = 10 * 1000
let refreshing = null
let refreshFailedAt = 0
let redirecting = false

function redirectLogin() {
  clearAuth()
  if (redirecting) return
  redirecting = true
  const current = router.currentRoute.value
  if (current.path !== '/login') {
    router.replace({ path: '/login', query: { redirect: current.fullPath } }).finally(() => {
      redirecting = false
    })
  } else {
    redirecting = false
  }
}

async function refreshToken() {
  if (Date.now() - refreshFailedAt < REFRESH_COOLDOWN) {
    throw new Error('refresh cooling down')
  }
  if (!refreshing) {
    const refresh = getRefreshToken()
    if (!refresh) throw new Error('no refresh token')
    refreshing = axios
      .post(`${service.defaults.baseURL}/auth/refresh/`, { refresh })
      .then((res) => {
        const data = res.data?.data
        if (!data?.access) throw new Error('refresh failed')
        setToken(data.access)
        if (data.refresh) setRefreshToken(data.refresh)   // 后端开了 token 轮换
        return data.access
      })
      .catch((error) => {
        refreshFailedAt = Date.now()
        throw error
      })
      .finally(() => {
        refreshing = null
      })
  }
  return refreshing
}

service.interceptors.request.use((config) => {
  const token = getToken()
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

service.interceptors.response.use(
  async (response) => {
    // 文件下载直接返回原始响应，交给业务层处理 blob
    if (response.config.responseType === 'blob') return response

    const body = response.data
    if (body?.code === 2000) return body.data
    if (body?.code === 4001) {
      // 同一请求只允许刷新一次：再失败就是真的登录失效，直接回登录页
      if (response.config._retried) {
        ElMessage.error('登录已失效，请重新登录')
        redirectLogin()
        return Promise.reject(new Error('登录已失效'))
      }
      response.config._retried = true
      try {
        const token = await refreshToken()
        response.config.headers = { ...response.config.headers, Authorization: `Bearer ${token}` }
        return service(response.config)
      } catch (error) {
        ElMessage.error('登录已失效，请重新登录')
        redirectLogin()
        return Promise.reject(error)
      }
    }
    if (!response.config?.silent) ElMessage.error(body?.msg || '请求失败')
    return Promise.reject(new Error(body?.msg || '请求失败'))
  },
  (error) => {
    const status = error.response?.status
    const config = error.config || {}
    const silent = config.silent
    // 后端未认证现在返回真实 HTTP 401（不再走 200 + code 4001）：
    // 这里同样先尝试用 refresh token 静默续期并重放一次，失败才跳登录页。
    if (status === 401 && !config._retried && getRefreshToken()
        && !String(config.url || '').includes('/auth/refresh')) {
      config._retried = true
      return refreshToken()
        .then((token) => {
          config.headers = { ...config.headers, Authorization: `Bearer ${token}` }
          return service(config)
        })
        .catch((refreshError) => {
          ElMessage.error('登录已失效，请重新登录')
          redirectLogin()
          return Promise.reject(refreshError)
        })
    }
    if (status === 401) {
      redirectLogin()
      ElMessage.error('登录已失效，请重新登录')
    } else if (silent) {
      // 首页次要面板等非关键请求：失败不打扰用户，由调用方降级处理
    } else if (status === 403) {
      ElMessage.error('没有权限执行此操作')
    } else if (status >= 500) {
      ElMessage.error('服务器异常，请稍后再试')
    } else {
      ElMessage.error(error.response?.data?.msg || error.message || '网络异常')
    }
    return Promise.reject(error)
  }
)

/** 下载：后端返回的是文件流，不是统一 JSON。 */
export function download(url, params, filename) {
  return service.get(url, { params, responseType: 'blob' }).then((response) => {
    const blob = new Blob([response.data])
    const link = document.createElement('a')
    link.href = window.URL.createObjectURL(blob)
    link.download = filename
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    window.URL.revokeObjectURL(link.href)
  })
}

export default service

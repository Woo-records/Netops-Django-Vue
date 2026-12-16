/**
 * 路由：静态只保留登录/首页/404，业务路由全部由后端菜单动态挂载。
 *
 * 原项目 index.js 里硬编码了 300+ 行静态路由，后端却有 web_router 接口只用来
 * 过滤"菜单名是否可见"。这里把动态路由真正用起来：加一个模块不用改前端路由。
 */
import { createRouter, createWebHistory } from 'vue-router'
import NProgress from 'nprogress'
import { useUserStore } from '@/store/user'
import { getToken } from '@/utils/auth'

NProgress.configure({ showSpinner: false, minimum: 0.15 })

const Layout = () => import('@/layout/index.vue')

// 所有页面组件，供菜单里的 component 字符串映射
const viewModules = import.meta.glob('../views/**/*.vue')

function resolveComponent(component) {
  if (!component) return null
  const key = `../views/${component.replace(/^\/+/, '')}`
  return viewModules[key] || null
}

export const constantRoutes = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/login/index.vue'),
    meta: { title: '登录', public: true }
  },
  {
    path: '/',
    name: 'Root',
    component: Layout,
    redirect: '/dashboard',
    children: [
      {
        path: 'dashboard',
        name: 'Dashboard',
        component: () => import('@/views/dashboard/index.vue'),
        meta: { title: '工作台', icon: 'HomeFilled' }
      },
      {
        path: 'system/profile',
        name: 'Profile',
        component: () => import('@/views/system/profile/index.vue'),
        meta: { title: '个人中心' }
      }
    ]
  },
  {
    path: '/404',
    name: 'NotFound',
    component: () => import('@/views/error/404.vue'),
    meta: { title: '页面不存在', public: true }
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes: constantRoutes,
  scrollBehavior: () => ({ top: 0 })
})

/** 把后端菜单树拍平成路由，挂到 Root 下；侧边栏仍用树形结构渲染分组。 */
export function flattenRoutes(menus, parentPath = '') {
  const result = []
  for (const menu of menus || []) {
    const path = menu.path || ''
    const absolute = path.startsWith('/') ? path : `${parentPath}/${path}`.replace(/\/+/g, '/')
    if (menu.children?.length) {
      result.push(...flattenRoutes(menu.children, absolute))
    } else if (menu.component) {
      result.push({
        path: absolute,
        name: menu.name,
        component: resolveComponent(menu.component),
        meta: {
          title: menu.meta?.title,
          icon: menu.meta?.icon,
          keepAlive: menu.meta?.keepAlive,
          resourceKey: path.startsWith('/plugins/') ? path.split('/').pop() : undefined
        }
      })
    }
  }
  return result
}

let dynamicAdded = false

export function resetDynamicRoutes() {
  dynamicAdded = false
}

async function addDynamicRoutes(menus) {
  const routes = flattenRoutes(menus)
  for (const route of routes) {
    if (!route.component) continue
    if (!router.hasRoute(route.name)) router.addRoute('Root', route)
  }
  if (!router.hasRoute('CatchAll')) {
    router.addRoute({ path: '/:pathMatch(.*)*', name: 'CatchAll', redirect: '/404' })
  }
  dynamicAdded = true
  prefetchChunks(routes)
}

/** 首屏渲染完成后再预取，且串行加载：避免和主包抢带宽把 FCP 拖慢 */
function prefetchChunks(routes) {
  const skip = new Set(['Netview'])  // echarts 体积大，按需加载
  const targets = routes.filter((route) => !skip.has(route.name)
    && typeof route.component === 'function')

  const start = () => {
    let index = 0
    const next = () => {
      if (index >= targets.length) return
      const component = targets[index]
      index += 1
      try { component() } catch (error) { /* 预取失败不影响导航 */ }
      setTimeout(next, 150)
    }
    next()
  }

  const idle = window.requestIdleCallback
    ? () => window.requestIdleCallback(start, { timeout: 4000 })
    : () => setTimeout(start, 3000)
  window.addEventListener('load', () => setTimeout(idle, 800), { once: true })
}

router.beforeEach(async (to, from, next) => {
  NProgress.start()
  const userStore = useUserStore()

  if (to.meta.public) {
    if (to.path === '/login' && getToken()) return next('/')
    return next()
  }

  if (!getToken()) {
    return next({ path: '/login', query: { redirect: to.fullPath } })
  }

  if (!dynamicAdded) {
    try {
      // 两个请求互不依赖：并行发出，少一个 RTT
      const [, menus] = await Promise.all([
        userStore.user ? Promise.resolve() : userStore.loadProfile(),
        userStore.loadRoutes()
      ])
      await addDynamicRoutes(menus)
      return next({ ...to, replace: true })
    } catch (error) {
      await userStore.logout()
      resetDynamicRoutes()
      return next({ path: '/login' })
    }
  }

  next()
})

router.afterEach((to) => {
  NProgress.done()
  document.title = to.meta?.title ? `${to.meta.title} · NetOps` : 'NetOps 管理平台'
})

export default router

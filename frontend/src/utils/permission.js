/**
 * 按钮级权限指令：v-hasPerm="'network_device:add'"
 *
 * 原项目用的是 v-hasPermission，且权限值散落在每个页面里硬编码。
 * 这里权限值统一由后端 /menu/routes/ 下发，指令只负责比对与移除节点。
 */
import { useUserStore } from '@/store/user'

function hasPerm(value) {
  const store = useUserStore()
  if (!value) return true
  const perms = store.perms || []
  if (perms.includes('*:*:*')) return true
  const required = Array.isArray(value) ? value : [value]
  return required.some((item) => perms.includes(item))
}

export function setupPermission(app) {
  app.directive('hasPerm', {
    mounted(el, binding) {
      if (!hasPerm(binding.value)) el.parentNode?.removeChild(el)
    }
  })

  app.directive('role', {
    mounted(el, binding) {
      const store = useUserStore()
      const roles = store.roles || []
      const required = Array.isArray(binding.value) ? binding.value : [binding.value]
      if (!required.some((role) => roles.includes(role))) el.parentNode?.removeChild(el)
    }
  })
}

export { hasPerm }

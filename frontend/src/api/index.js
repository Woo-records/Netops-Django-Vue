/**
 * API 层：一个工厂函数覆盖所有标准资源，业务模块不用再各写一份。
 *
 * 原项目每个模块一个 api 文件（user.js / role.js / menu.js…），
 * 内容都是同样的 get/post/put/delete 组合。现在按资源名生成即可。
 */
import request, { download } from './request'

export const authApi = {
  captcha: () => request.get('/auth/captcha/'),
  login: (data) => request.post('/auth/login/', data),
  logout: () => request.post('/auth/logout/'),
  profile: () => request.get('/auth/profile/'),
  updateProfile: (data) => request.put('/auth/profile/', data),
  changePassword: (data) => request.post('/auth/password/', data)
}

export const systemApi = {
  routes: () => request.get('/system/menu/routes/'),
  menuTree: () => request.get('/system/menu/tree/'),
  /** 批量写回菜单排序：items = [{ id, sort }] */
  menuResort: (items) => request.post('/system/menu/resort/', { items }),
  deptTree: () => request.get('/system/dept/tree/'),
  resetPassword: (id, password) => request.put(`/system/user/${id}/reset_password/`, { password }),
  setUserPermissions: (id, data) => request.put(`/system/user/${id}/set_permissions/`, data),
  toggleActive: (id) => request.put(`/system/user/${id}/toggle_active/`),
  serverInfo: () => request.get('/ops/server-info/'),
  containersInfo: () => request.get('/ops/containers/'),
  containerRestart: (name) => request.post('/ops/containers/restart/', { name })
}

/** 标准资源客户端：list / create / update / remove / batchDelete / export / import / action */
export function crud(resource) {
  const base = `/${resource}/`
  return {
    list: (params, config = {}) => request.get(base, { params, ...config }),
    detail: (id) => request.get(`${base}${id}/`),
    create: (data) => request.post(base, data),
    update: (id, data) => request.put(`${base}${id}/`, data),
    remove: (id) => request.delete(`${base}${id}/`),
    batchDelete: (keys) => request.delete(`${base}multiple_delete/`, { data: { keys } }),
    batchUpdate: (keys, values) => request.put(`${base}batch_update/`, { keys, values }),
    options: () => request.get(`${base}options/`),
    /** 表单元数据：必填 / 类型 / 选项，全部由后端序列化器给出 */
    formSchema: () => request.get(`${base}form_schema/`),
    /** 导入模板（含必填标色与填写说明） */
    downloadTemplate: (filename) =>
      download(`${base}export_template/`, {}, filename || '导入模板.xlsx'),
    exportExcel: (params, filename) => download(`${base}export_excel/`, params, filename || '导出.xlsx'),
    /** 下载导入模板（后端生成，含必填标色与填写说明） */
    downloadTemplate: (filename) => download(`${base}export_template/`, {}, filename || '导入模板.xlsx'),
    importExcel: (file) => {
      const form = new FormData()
      form.append('file', file)
      return request.post(`${base}import_excel/`, form, {
        headers: { 'Content-Type': 'multipart/form-data' }
      })
    },
    /** 自定义动作：action('batch_ping', { ids })，第 4 个参数可传 axios 配置（如超时） */
    action: (name, data, method = 'post', config = {}) =>
      request({ url: `${base}${name}/`, method, data, ...config }),
    /** 详情级动作：detailAction(1, 'detail_config') → /x/1/detail_config/ */
    detailAction: (id, name, data) => request.get(`${base}${id}/${name}/`, { params: data }),
    get: (path, params) => request.get(`${base}${path}/`, { params })
  }
}

export default request

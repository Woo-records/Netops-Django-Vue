import request from './request'

/** 网络设备统一视图（原 net-user-dashboard） */
export const netviewApi = {
  overview: () => request.get('/integration/netview/overview/'),
  trend: (hours = 24) => request.get('/integration/netview/trend/', { params: { hours } }),
  users: (params) => request.get('/integration/netview/users/', { params }),
  network: (kind, params) => request.get('/integration/netview/network/', { params: { kind, ...params } }),
  systems: () => request.get('/integration/netview/systems/'),
  // 立即采集：原服务同步执行（多系统并发），耗时可能 1~2 分钟，单独放宽超时
  collect: () => request.post('/integration/netview/collect/', null, { timeout: 300000 }),
  collectStatus: () => request.get('/integration/netview/collect/status/')
}

/** 无线审计（原 wireless_device_audit） */
export const wlanApi = {
  summary: () => request.get('/integration/wlan/summary/'),
  risky: () => request.get('/integration/wlan/risky/'),
  blacklist: () => request.get('/integration/wlan/blacklist/'),
  whitelist: () => request.get('/integration/wlan/whitelist/'),
  blueprints: () => request.get('/integration/wlan/blueprints/'),
  oplog: () => request.get('/integration/wlan/oplog/'),
  reports: (params = {}) => request.get('/integration/wlan/reports/', {
    params: typeof params === 'string' ? { date: params } : params
  }),
  userOptions: (params) => request.get('/integration/wlan/user_options/', { params }),

  // 处置动作：直接下发到 Aruba 控制器 / 维护白名单
  block: (payload) => request.post('/integration/wlan/block/', payload),
  unblock: (mac) => request.post('/integration/wlan/unblock/', { mac }),
  addWhitelist: (payload) => request.post('/integration/wlan/whitelist/add/', payload),
  removeWhitelist: (payload) => request.post('/integration/wlan/whitelist/delete/', payload),

  // 报告与审计触发（替代原来的 8899 独立站点）
  runAudit: () => request.post('/integration/wlan/run/'),
  runStatus: () => request.get('/integration/wlan/run/'),
  deleteReports: (files) => request.post('/integration/wlan/report/delete/', { files }),
  reportUrl: (file, download = false) =>
    `/api/integration/wlan/report/?file=${encodeURIComponent(file)}${download ? '&download=1' : ''}`
}

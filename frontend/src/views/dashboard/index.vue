<template>
  <div class="dash">
    <!-- 顶部指标：资产 / 在线 / 无线风险 / 在线用户 -->
    <div v-for="card in cards" :key="card.label" class="kpi" :class="{ clickable: card.to }"
      @click="card.to && $router.push(card.to)">
      <div class="kpi-icon" :style="{ background: card.bg, color: card.color }">
        <el-icon :size="20"><component :is="card.icon" /></el-icon>
      </div>
      <div class="kpi-body">
        <p class="kpi-label">{{ card.label }}</p>
        <p class="kpi-value" :style="card.danger ? { color: '#ef4444' } : null">
          {{ card.value ?? '-' }}
        </p>
        <p class="kpi-hint">{{ card.hint || ' ' }}</p>
      </div>
    </div>

    <!-- 快捷入口 -->
    <section class="panel span-8">
      <header class="panel-head">
        <div class="panel-title">
          <h3>快捷入口</h3>
          <span class="panel-sub">共 {{ shortcuts.length }} 个可访问页面</span>
        </div>
      </header>

      <div v-if="shortcuts.length" class="shortcuts">
        <div v-for="(item, index) in shortcuts" :key="item.path" class="shortcut" @click="$router.push(item.path)">
          <div class="s-icon" :style="palette[index % palette.length]">
            <el-icon :size="19"><component :is="item.icon" /></el-icon>
          </div>
          <div class="s-text">
            <p class="s-title">{{ item.title }}</p>
            <p class="s-sub">{{ item.group }}</p>
          </div>
        </div>
      </div>
      <el-empty v-else description="当前账号还没有可访问的模块" :image-size="72" />
    </section>

    <!-- 服务器资源 -->
    <section class="panel span-4">
      <header class="panel-head">
        <div class="panel-title">
          <h3>服务器资源</h3>
          <span class="panel-sub">{{ runtimeAt ? `更新于 ${runtimeAt} · 每小时` : '每小时刷新' }}</span>
        </div>
        <div class="panel-actions">
          <el-tag size="small" :type="server.psutil ? 'success' : 'info'" effect="plain">
            {{ server.psutil ? 'psutil' : '基础模式' }}
          </el-tag>
          <el-button link type="primary" :icon="Refresh" :loading="runtimeLoading" @click="refreshRuntime">
            刷新
          </el-button>
        </div>
      </header>

      <p class="host">{{ server.hostname || '-' }}</p>
      <p class="host-sub">{{ server.platform || '-' }}</p>

      <div class="metric">
        <div class="metric-head"><span>CPU</span><b>{{ pct(server.cpu_percent) }}%</b></div>
        <div class="bar"><span :style="{ width: pct(server.cpu_percent) + '%', background: '#409eff' }" /></div>
      </div>
      <div class="metric">
        <div class="metric-head"><span>内存</span><b>{{ pct(server.memory?.percent) }}%</b></div>
        <div class="bar"><span :style="{ width: pct(server.memory?.percent) + '%', background: '#10b981' }" /></div>
      </div>
      <div class="metric">
        <div class="metric-head"><span>磁盘</span><b>{{ pct(server.disk?.percent) }}%</b></div>
        <div class="bar"><span :style="{ width: pct(server.disk?.percent) + '%', background: '#f59e0b' }" /></div>
      </div>
      <p class="boot">启动于 {{ server.boot_time || '-' }}</p>
    </section>

    <!-- 资产分布 -->
    <section class="panel span-8">
      <header class="panel-head">
        <div class="panel-title">
          <h3>资产分布</h3>
          <span class="panel-sub">按类型统计在线情况</span>
        </div>
        <el-button link type="primary" @click="$router.push('/plugins/assets')">设备管理</el-button>
      </header>

      <div v-if="assets.total" class="asset-list">
        <div v-for="item in assets.by_type" :key="item.type" class="asset-row">
          <span class="asset-name">{{ item.label }}</span>
          <div class="bar grow"><span :style="{ width: ratio(item.online, item.total) + '%' }" /></div>
          <span class="asset-num">{{ item.online }}/{{ item.total }}</span>
        </div>
      </div>

      <!-- 没有资产时不留大白块，改成上手引导 -->
      <div v-else class="steps">
        <div v-for="(step, index) in steps" :key="step.title" class="step" @click="$router.push(step.to)">
          <span class="step-no">{{ index + 1 }}</span>
          <div>
            <p class="step-title">{{ step.title }}</p>
            <p class="step-desc">{{ step.desc }}</p>
          </div>
          <el-icon class="step-go"><ArrowRight /></el-icon>
        </div>
      </div>
    </section>

    <!-- 无线审计概览 -->
    <section class="panel span-4">
      <header class="panel-head">
        <div class="panel-title">
          <h3>无线审计</h3>
        </div>
        <el-button link type="primary" @click="$router.push('/wireless-audit')">进入</el-button>
      </header>

      <div class="mini-grid">
        <div class="mini">
          <p class="mini-value" :style="{ color: wlan.risk_total ? '#ef4444' : '#0f172a' }">
            {{ wlan.risk_total ?? '-' }}
          </p>
          <p class="mini-label">未授权风险</p>
        </div>
        <div class="mini">
          <p class="mini-value">{{ wlan.blacklist_count ?? '-' }}</p>
          <p class="mini-label">黑名单</p>
        </div>
        <div class="mini">
          <p class="mini-value">{{ wlan.whitelist_count ?? '-' }}</p>
          <p class="mini-label">白名单</p>
        </div>
      </div>

      <div class="tips">
        <p class="tip-line">
          <span>等级</span>
          <b>高危 {{ wlan.risk_levels?.critical || 0 }} · 中高 {{ wlan.risk_levels?.high || 0 }} · 中 {{ wlan.risk_levels?.medium || 0 }}</b>
        </p>
        <p class="tip-line">
          <span>最近报告</span>
          <b>{{ wlan.latest_report ? `${wlan.latest_report.date} ${wlan.latest_report.time}` : '暂无' }}</b>
        </p>
      </div>
    </section>

    <!-- 最新告警：未恢复的设备离线 / 指标告警横幅 -->
    <section v-if="alerts.count" class="panel span-12 alert-panel">
      <header class="panel-head">
        <div class="panel-title">
          <h3>最新告警</h3>
          <span class="panel-sub">设备离线 / 指标超阈值 / SNMP无数据</span>
        </div>
        <el-button link type="primary" @click="$router.push('/alerts')">告警通知</el-button>
      </header>

      <div class="alert-list">
        <div v-for="item in alerts.items" :key="item.id" class="alert-row">
          <el-tag size="small" :type="item.level === '严重' ? 'danger' : 'warning'" effect="dark">
            {{ item.level }}
          </el-tag>
          <span class="alert-time">{{ (item.time || '').replace('T', ' ').slice(5, 16) }}</span>
          <span class="alert-name">{{ item.asset_name || '-' }}（{{ item.source_ip || '-' }}）</span>
          <span class="alert-title">{{ item.title }}</span>
        </div>
      </div>
    </section>

    <!-- 服务容器：登录后可见的运行状况总览 -->
    <section class="panel span-12">
      <header class="panel-head">
        <div class="panel-title">
          <h3>服务容器</h3>
          <span class="panel-sub">平台各组件运行状况{{ runtimeAt ? ` · 更新于 ${runtimeAt}` : '' }}</span>
        </div>
        <el-tag v-if="containers.available" size="small" :type="containers.healthy ? 'success' : 'danger'" effect="plain">
          {{ containers.healthy ? '全部正常运行' : '存在异常容器' }}
        </el-tag>
      </header>

      <div v-if="containers.available" class="container-grid">
        <div
          v-for="item in containers.items"
          :key="item.name"
          class="container-chip"
          :class="{ restartable: canRestart && isAbnormal(item) }"
          :title="canRestart && isAbnormal(item) ? '点击重启该容器' : ''"
          @click="canRestart && isAbnormal(item) && confirmRestart(item)"
        >
          <span class="dot" :class="item.state" />
          <div class="c-body">
            <p class="c-name">
              {{ item.name }}
              <el-icon v-if="canRestart && isAbnormal(item)" class="c-restart"><RefreshRight /></el-icon>
            </p>
            <p class="c-status">{{ item.status }}</p>
          </div>
        </div>
      </div>
      <p v-else class="empty-line">容器状态不可用（未挂载 docker.sock）</p>
    </section>

    <!-- 最近操作：填满底部，也让首页有"最近发生了什么" -->
    <section v-if="logReady" class="panel span-12">
      <header class="panel-head">
        <div class="panel-title">
          <h3>最近操作</h3>
          <span class="panel-sub">平台写操作与审计留痕</span>
        </div>
        <el-button link type="primary" @click="$router.push('/system/operation-log')">全部日志</el-button>
      </header>

      <div v-if="logs.length" class="log-list">
        <div v-for="item in logs" :key="item.id" class="log-row">
          <span class="log-time">{{ shortTime(item.create_datetime) }}</span>
          <span class="log-user">{{ item.username || '-' }}</span>
          <el-tag size="small" effect="plain" :type="tagType(item.method)">{{ item.method }}</el-tag>
          <span class="log-path">{{ prettyPath(item.path) }}</span>
          <span class="log-status" :class="item.status_code < 400 ? 'ok' : 'bad'">
            {{ item.status_code }}
          </span>
        </div>
      </div>
      <p v-else class="empty-line">暂无操作记录</p>
    </section>

    <!-- 模块访问次数：只统计具体业务模块，自动刷新不计入 -->
    <section class="panel span-12">
      <header class="panel-head">
        <div class="panel-title">
          <h3>模块访问次数</h3>
          <span class="panel-sub">各业务模块累计打开次数（页面自动刷新不计）</span>
        </div>
      </header>
      <div v-if="visits.length" class="visit-list">
        <div v-for="item in visits" :key="item.path" class="visit-row">
          <span class="visit-name">{{ item.name }}</span>
          <div class="visit-track">
            <div class="visit-fill" :style="{ width: visitWidth(item.count) }" />
          </div>
          <span class="visit-count">{{ item.count }}</span>
          <span class="visit-time">{{ shortTime(item.last_visit) }}</span>
        </div>
      </div>
      <p v-else class="empty-line">暂无访问记录</p>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, RefreshRight } from '@element-plus/icons-vue'
import request, { crud, systemApi } from '@/api'
import { netviewApi, wlanApi } from '@/api/integration'
import { useUserStore } from '@/store/user'

const userStore = useUserStore()
const assets = reactive({ total: 0, online: 0, offline: 0, inactive: 0, unknown: 0, by_type: [] })
const alerts = reactive({ count: 0, items: [] })
const wlan = ref({})
const netview = ref({})
const server = ref({})
const logs = ref([])
const visits = ref([])
const logReady = ref(true)
const containers = ref({ available: false, healthy: false, items: [], can_restart: false })

const canRestart = computed(() => !!containers.value.can_restart)
// 仅异常容器提供重启入口（非 running 或健康检查不通过），正常运行的容器不可点
function isAbnormal(item) {
  return item.state !== 'running' || String(item.status || '').toLowerCase().includes('unhealthy')
}

async function confirmRestart(item) {
  try {
    await ElMessageBox.confirm(
      `即将重启容器「${item.name}」，重启期间该服务会短暂中断（约数秒）。\n请确认这是预期的运维操作。`,
      '重启容器确认',
      { confirmButtonText: '确认重启', cancelButtonText: '取消', type: 'warning' }
    )
  } catch {
    return
  }
  try {
    await systemApi.containerRestart(item.name)
    ElMessage.success(`容器「${item.name}」已发送重启指令`)
    // 重启后 2 秒拉取最新状态（给 Docker 一点启动时间）
    setTimeout(async () => {
      try {
        const fresh = await systemApi.containersInfo()
        if (fresh) containers.value = fresh
      } catch { /* 静默 */ }
    }, 2000)
  } catch { /* request 层已统一弹出错误提示 */ }
}

const palette = [
  { background: '#eff6ff', color: '#2563eb' },
  { background: '#ecfdf5', color: '#059669' },
  { background: '#fff7ed', color: '#ea580c' },
  { background: '#f5f3ff', color: '#7c3aed' },
  { background: '#fdf2f8', color: '#db2777' },
  { background: '#ecfeff', color: '#0891b2' },
  { background: '#fefce8', color: '#ca8a04' },
  { background: '#f8fafc', color: '#475569' }
]

const steps = [
  { title: '录入设备资产', desc: '交换机 / 防火墙 / AP / 物联网设备统一建账', to: '/plugins/assets' },
  { title: '配置巡检与监控', desc: '按资产设置巡检周期与性能采集', to: '/plugins/device_check' },
  { title: '开启配置备份', desc: '定期抓取设备配置，留痕可比对', to: '/plugins/config_backup' }
]

const pct = (value) => Math.round(Number(value || 0))
const ratio = (part, total) => (total ? Math.round((Number(part || 0) / Number(total)) * 100) : 0)

const cards = computed(() => [
  {
    label: '资产总数', value: assets.total, icon: 'Box',
    bg: '#eff6ff', color: '#2563eb', to: '/plugins/assets',
    hint: `在线 ${assets.online} · 离线 ${assets.offline}` +
      (assets.inactive ? ` · 非在用 ${assets.inactive}` : '')
  },
  {
    label: '在线设备', value: assets.online, icon: 'CircleCheck',
    bg: '#ecfdf5', color: '#059669',
    // 点卡片跳到设备管理并带上筛选条件，直接看到这批在线设备
    to: { path: '/plugins/assets', query: { asset_state: 'in_use', online: 'online' } },
    hint: assets.total ? `在线率 ${ratio(assets.online, assets.total)}% · 点击查看详情` : '暂无资产数据'
  },
  {
    label: '未授权风险', value: wlan.value.risk_total ?? 0, icon: 'Warning',
    bg: '#fef2f2', color: '#ef4444', danger: true, to: '/wireless-audit',
    hint: wlan.value.scan_time ? `扫描于 ${wlan.value.scan_time}` : '暂无审计数据'
  },
  {
    label: '在线用户', value: netview.value.unique_online_users ?? 0, icon: 'User',
    bg: '#f5f3ff', color: '#7c3aed', to: '/netview',
    hint: netview.value.total_online_sessions
      ? `${netview.value.total_online_sessions} 个在线会话`
      : '接入总览未就绪'
  }
])

const shortcuts = computed(() => {
  const result = []
  const walk = (menus, group) => {
    for (const menu of menus || []) {
      const title = menu.meta?.title || ''
      if (menu.children?.length) walk(menu.children, menu.component ? group : title)
      else if (menu.component) {
        result.push({
          path: menu.path, title, group: group || '直达页面',
          icon: menu.meta?.icon || 'Grid'
        })
      }
    }
  }
  walk(userStore.menus, '')
  return result.slice(0, 12)
})

const tagType = (method) => ({
  POST: 'success', PUT: 'warning', PATCH: 'warning', DELETE: 'danger'
}[method] || 'info')

/** /api/network_device/12/ → 设备删除类接口只保留资源名，避免长路径撑破一行 */
function prettyPath(path) {
  return String(path || '').replace(/^\/api\//, '').replace(/\/$/, '') || '/'
}

function shortTime(value) {
  return String(value || '').slice(5, 16)
}

/** 服务器资源 / 容器状态：进页面时加载一次，之后每小时静默刷新（避免频繁调用占用资源） */
let runtimeTimer = null
const RUNTIME_REFRESH_MS = 60 * 60 * 1000
const runtimeAt = ref('')
const runtimeLoading = ref(false)

function applyRuntime(serverInfo, containerData) {
  if (serverInfo?.status === 'fulfilled') server.value = serverInfo.value || {}
  if (containerData?.status === 'fulfilled' && containerData.value) {
    containers.value = containerData.value
  }
  runtimeAt.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
}

async function refreshRuntime() {
  if (runtimeLoading.value) return
  runtimeLoading.value = true
  try {
    const [serverInfo, containerData] = await Promise.allSettled([
      systemApi.serverInfo(), systemApi.containersInfo()
    ])
    applyRuntime(serverInfo, containerData)
  } finally {
    runtimeLoading.value = false
  }
}

function visitWidth(count) {
  const max = Math.max(1, ...visits.value.map((item) => item.count || 0))
  return `${Math.max(4, Math.round(((count || 0) / max) * 100))}%`
}

onMounted(async () => {
  // 各区块互不依赖，并行取；任一失败不影响其他区块
  const [stat, wlanData, netviewData, serverInfo, logData, containerData, alertData, visitData] = await Promise.allSettled([
    crud('assets').get('stats'),
    wlanApi.summary(),
    netviewApi.overview(),
    systemApi.serverInfo(),
    crud('system/operation-log').list({ page: 1, limit: 30 }),
    systemApi.containersInfo(),
    // baseURL 已是 /api，这里再写 /api 会变成 /api/api/... → 404
    request.get('/alerts/active/', { silent: true }),
    request.get('/system/visit-stats/', { silent: true })
  ])

  if (visitData.status === 'fulfilled' && Array.isArray(visitData.value)) {
    visits.value = visitData.value
  }

  if (alertData.status === 'fulfilled' && alertData.value) {
    alerts.count = alertData.value.count || 0
    alerts.items = (alertData.value.items || []).slice(0, 6)
  }

  if (stat.status === 'fulfilled' && stat.value) {
    Object.assign(assets, {
      total: stat.value.total || 0,
      online: stat.value.online || 0,
      offline: stat.value.offline || 0,
      inactive: stat.value.inactive || 0,
      unknown: stat.value.unknown || 0,
      by_type: (stat.value.by_type || []).filter((item) => item.total > 0)
    })
  }
  if (wlanData.status === 'fulfilled') wlan.value = wlanData.value || {}
  if (netviewData.status === 'fulfilled') netview.value = netviewData.value || {}
  applyRuntime(serverInfo, containerData)

  if (logData.status === 'fulfilled') {
    // 历史数据里混着登录记录（已在登录日志单独统计），这里只留真正的业务操作
    const rows = logData.value?.data || []
    const business = rows.filter((item) => !String(item.path || '').startsWith('/api/auth/'))
    logs.value = (business.length ? business : []).slice(0, 8)
  } else {
    logReady.value = false
  }
  runtimeTimer = window.setInterval(refreshRuntime, RUNTIME_REFRESH_MS)
})

onUnmounted(() => {
  if (runtimeTimer) window.clearInterval(runtimeTimer)
})
</script>

<style scoped>
.dash {
  display: grid;
  grid-template-columns: repeat(12, 1fr);
  gap: 14px;
  align-items: stretch;
}
.kpi,
.panel {
  background: #fff;
  border: 1px solid #eef2f7;
  border-radius: 10px;
}
.kpi {
  grid-column: span 3;
  display: flex;
  gap: 12px;
  align-items: flex-start;
  padding: 16px 18px;
  transition: all 0.16s;
}
.kpi.clickable { cursor: pointer; }
.kpi.clickable:hover { border-color: #cfe3ff; box-shadow: 0 6px 18px rgba(64, 158, 255, 0.12); transform: translateY(-1px); }
.kpi-icon {
  width: 40px;
  height: 40px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.kpi-body { min-width: 0; }
.kpi-label { margin: 0; font-size: 12px; color: #94a3b8; }
.kpi-value { margin: 2px 0 0; font-size: 24px; font-weight: 650; color: #0f172a; line-height: 1.2; }
.kpi-hint { margin: 4px 0 0; font-size: 11px; color: #b6c2d2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.panel {
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  min-height: 168px;
}
.span-8 { grid-column: span 8; }
.span-4 { grid-column: span 4; }
.span-12 { grid-column: span 12; }
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
}
.panel-title { display: flex; align-items: baseline; gap: 8px; }
.panel-title h3 { margin: 0; font-size: 14px; font-weight: 600; color: #1e293b; }
.panel-sub { font-size: 11px; color: #b6c2d2; }
.panel-actions { display: flex; align-items: center; gap: 8px; }

.shortcuts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  flex: 1;
  align-content: start;
}
.shortcut {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px;
  border: 1px solid #f1f5f9;
  border-radius: 9px;
  cursor: pointer;
  background: #fcfdff;
  transition: all 0.16s;
}
.shortcut:hover { border-color: #cfe3ff; background: #f7fbff; transform: translateY(-1px); }
.s-icon {
  width: 36px;
  height: 36px;
  border-radius: 9px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.s-text { min-width: 0; }
.s-title {
  margin: 0;
  font-size: 13px;
  color: #334155;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.s-sub { margin: 2px 0 0; font-size: 11px; color: #b6c2d2; }

.host { margin: 0; font-size: 13px; color: #334155; font-weight: 500; }
.host-sub { margin: 2px 0 14px; font-size: 11px; color: #94a3b8; }
.metric { margin-bottom: 12px; }
.metric-head { display: flex; justify-content: space-between; font-size: 12px; color: #64748b; margin-bottom: 5px; }
.metric-head b { color: #334155; font-weight: 600; }
.bar { height: 6px; background: #f1f5f9; border-radius: 4px; overflow: hidden; }
.bar > span { display: block; height: 100%; border-radius: 4px; background: #10b981; transition: width 0.3s; }
.bar.grow { flex: 1; }
.boot { margin: auto 0 0; padding-top: 10px; font-size: 11px; color: #b6c2d2; }

.asset-list { display: flex; flex-direction: column; gap: 13px; }

.container-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 10px;
}
.container-chip {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #f1f5f9;
  border-radius: 9px;
  background: #fcfdff;
}
.container-chip.restartable {
  cursor: pointer;
  border-color: #fecaca;
  background: #fef5f5;
  transition: box-shadow 0.2s, transform 0.2s;
}
.container-chip.restartable:hover {
  box-shadow: 0 2px 10px rgba(239, 68, 68, 0.18);
  transform: translateY(-1px);
}
.c-restart {
  margin-left: 4px;
  color: #ef4444;
  font-size: 13px;
  vertical-align: -2px;
}
.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex-shrink: 0;
}
.dot.running { background: #10b981; box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.15); }
.dot.exited { background: #ef4444; box-shadow: 0 0 0 3px rgba(239, 68, 68, 0.15); }
.dot.paused { background: #f59e0b; box-shadow: 0 0 0 3px rgba(245, 158, 11, 0.15); }
.dot.created,
.dot.restarting,
.dot.dead { background: #94a3b8; }
.c-body { min-width: 0; }
.c-name { margin: 0; font-size: 13px; color: #334155; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.c-status { margin: 2px 0 0; font-size: 11px; color: #b6c2d2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.asset-row { display: flex; align-items: center; gap: 12px; }
.asset-name { width: 96px; font-size: 12px; color: #475569; flex-shrink: 0; }
.asset-num { width: 62px; text-align: right; font-size: 12px; color: #64748b; font-variant-numeric: tabular-nums; }

.steps { display: flex; flex-direction: column; gap: 8px; justify-content: center; flex: 1; }
.step {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 9px;
  background: #fcfdff;
  border: 1px solid #f1f5f9;
  cursor: pointer;
  transition: all 0.16s;
}
.step:hover { border-color: #cfe3ff; background: #f7fbff; }
.step-no {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: #eff6ff;
  color: #2563eb;
  font-size: 12px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.step-title { margin: 0; font-size: 13px; color: #334155; font-weight: 500; }
.step-desc { margin: 2px 0 0; font-size: 11px; color: #94a3b8; }
.step-go { margin-left: auto; color: #cbd5e1; }

.mini-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; text-align: center; }
.mini { background: #f8fafc; border-radius: 8px; padding: 10px 4px; }
.mini-value { margin: 0; font-size: 20px; font-weight: 650; color: #0f172a; }
.mini-label { margin: 2px 0 0; font-size: 11px; color: #94a3b8; }
.tips { margin-top: auto; border-top: 1px solid #f1f5f9; padding-top: 10px; }
.tip-line { display: flex; justify-content: space-between; gap: 8px; margin: 0 0 6px; font-size: 11px; color: #94a3b8; }
.tip-line:last-child { margin-bottom: 0; }
.tip-line b { color: #475569; font-weight: 500; }

/* 模块访问次数 */
.visit-list { display: flex; flex-direction: column; gap: 7px; }
.visit-row { display: flex; align-items: center; gap: 12px; font-size: 12px; }
.visit-name { width: 130px; color: #334155; font-weight: 500; }
.visit-track { flex: 1; height: 8px; background: #f1f5f9; border-radius: 999px; overflow: hidden; }
.visit-fill { height: 100%; background: #3b82f6; border-radius: 999px; }
.visit-count { width: 60px; text-align: right; color: #0f172a; font-weight: 600; font-variant-numeric: tabular-nums; }
.visit-time { width: 110px; text-align: right; color: #94a3b8; font-variant-numeric: tabular-nums; }

.log-list { display: flex; flex-direction: column; }

/* 最新告警 */
.alert-panel { border-left: 3px solid #ef4444; }
.alert-list { display: flex; flex-direction: column; }
.alert-row {
  display: flex; align-items: center; gap: 12px;
  padding: 7px 4px; border-bottom: 1px dashed #f1f5f9; font-size: 13px;
}
.alert-row:last-child { border-bottom: none; }
.alert-time { width: 110px; color: #94a3b8; font-variant-numeric: tabular-nums; }
.alert-name { width: 300px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.alert-title { flex: 1; color: #475569; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.log-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 7px 2px;
  font-size: 12px;
  border-bottom: 1px dashed #f4f7fb;
}
.log-row:last-child { border-bottom: none; }
.log-time { width: 96px; color: #94a3b8; font-variant-numeric: tabular-nums; }
.log-user { width: 96px; color: #475569; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.log-path { flex: 1; color: #64748b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.log-status { width: 44px; text-align: right; font-variant-numeric: tabular-nums; }
.log-status.ok { color: #10b981; }
.log-status.bad { color: #ef4444; }
.empty-line { margin: 0; padding: 18px 0; text-align: center; font-size: 12px; color: #b6c2d2; }

@media (max-width: 1400px) {
  .kpi { grid-column: span 6; }
  .span-8, .span-4 { grid-column: span 12; }
}
@media (max-width: 900px) {
  .shortcuts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>

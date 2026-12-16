<template>
  <div class="netview">
    <div class="page-head">
      <div class="head-text">
        <h2>全网接入总览</h2>
        <p>
          <span v-if="latest">最近采集 {{ fmt(latest) }}</span>
          <span v-else>尚未采集</span>
          <span v-if="status.interval_seconds"> · 每 {{ Math.round(status.interval_seconds / 60) }} 分钟自动采集</span>
          <span v-if="remainText"> · 下次约 {{ remainText }}</span>
          <span v-if="collecting" class="collecting"> · 正在采集…</span>
          <span v-if="hasCollectError && !collecting" class="warn"> · 部分系统采集异常</span>
        </p>
      </div>
      <div class="head-actions">
        <el-button
          v-if="canCollect"
          type="primary"
          :icon="VideoPlay"
          :loading="collecting"
          @click="collectNow"
        >
          {{ collecting ? '采集中…' : '立即执行' }}
        </el-button>
        <el-button :icon="Refresh" @click="refreshAll">刷新</el-button>
      </div>
    </div>

    <el-row :gutter="14">
      <el-col v-for="card in cards" :key="card.label" :xs="12" :md="6">
        <div class="stat">
          <div class="stat-icon" :style="{ background: card.bg, color: card.color }">
            <el-icon :size="20"><component :is="card.icon" /></el-icon>
          </div>
          <div>
            <p class="label">{{ card.label }}</p>
            <p class="value">{{ card.value }}</p>
          </div>
        </div>
      </el-col>
    </el-row>

    <el-row :gutter="14" class="mt">
      <el-col :md="16" :xs="24">
        <div class="card">
          <div class="card-head">
            <h3>在线会话趋势</h3>
            <el-radio-group v-model="hours" size="small" @change="loadTrend">
              <el-radio-button :value="6">6h</el-radio-button>
              <el-radio-button :value="24">24h</el-radio-button>
              <el-radio-button :value="72">3d</el-radio-button>
            </el-radio-group>
          </div>
          <div ref="chartRef" class="chart"></div>
        </div>
      </el-col>
      <el-col :md="8" :xs="24">
        <div class="card">
          <div class="card-head">
            <h3>接入系统</h3>
            <el-tag size="small" effect="plain">{{ systems.length }} 个</el-tag>
          </div>
          <div class="sys-list">
            <div v-for="sys in systems" :key="sys.id" class="sys-item">
              <div class="sys-main">
                <span class="dot" :class="sys.enabled ? (sys.last_collect_success ? 'ok' : 'warn') : 'off'" />
                <strong>{{ sys.name }}</strong>
                <el-tag size="small" effect="plain">{{ sys.type }}</el-tag>
              </div>
              <div class="sys-meta">
                <span>在线 {{ sys.online_count }}</span>
                <span>{{ (sys.last_collect_at || '').replace('T', ' ').slice(0, 19) || '未采集' }}</span>
              </div>
              <el-tooltip v-if="sys.last_error" :content="sys.last_error" placement="top">
                <p class="sys-err">采集异常：{{ sys.last_error.slice(0, 40) }}</p>
              </el-tooltip>
            </div>
            <el-empty v-if="!systems.length" description="暂无系统配置" :image-size="60" />
          </div>
        </div>
      </el-col>
    </el-row>

    <div class="card mt">
      <el-tabs v-model="kind" @tab-change="onTabChange">
        <el-tab-pane label="所有用户" name="users" />
        <el-tab-pane label="无线终端" name="wireless" />
        <el-tab-pane label="AC 认证" name="ac" />
        <el-tab-pane label="VPN 接入" name="vpn" />
      </el-tabs>

      <div class="toolbar">
        <el-input
          v-model="keyword"
          :placeholder="kind === 'users' ? '用户名 / 中文名 / IP / MAC' : '用户名 / IP / MAC / 设备'"
          clearable
          style="width: 320px"
          @keyup.enter="reload"
          @clear="reload"
        >
          <template #append><el-button :icon="Search" @click="reload" /></template>
        </el-input>
        <div class="toolbar-right">
          <span class="total">共 {{ total }} 条</span>
          <span class="page-size">
            每页
            <el-select v-model="size" size="small" style="width: 132px" @change="reload">
              <el-option v-for="opt in sizeOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
            </el-select>
            条
          </span>
          <el-button :icon="Refresh" circle @click="reload" />
        </div>
      </div>

      <el-table :key="kind" v-loading="loading" :data="rows" border stripe height="420" @sort-change="onSortChange">
        <template v-if="kind === 'users'">
          <el-table-column prop="user_name" label="账号" min-width="150" sortable="custom" />
          <el-table-column prop="display_name" label="姓名" min-width="110" sortable="custom" />
          <el-table-column prop="ip" label="IP" min-width="130" sortable="custom" />
          <el-table-column prop="mac" label="MAC" min-width="150" sortable="custom" />
          <el-table-column prop="online_session_count" label="在线会话" width="100" align="center" sortable="custom" />
          <el-table-column prop="online_systems" label="在线系统" min-width="160" sortable="custom">
            <template #default="{ row }">
              <el-tag v-for="sid in row.online_systems || []" :key="sid" size="small" class="tag">
                {{ systemName(sid) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="last_seen_at" label="最近出现" min-width="160" sortable="custom">
            <template #default="{ row }">{{ fmt(row.last_seen_at) }}</template>
          </el-table-column>
        </template>
        <template v-else>
          <el-table-column prop="system_name" label="系统" min-width="110" sortable="custom" />
          <el-table-column prop="user_name" label="账号" min-width="150" sortable="custom" />
          <el-table-column prop="display_name" label="姓名" min-width="100" sortable="custom" />
          <el-table-column prop="ip" label="IP" min-width="130" sortable="custom" />
          <!-- VPN 接入不采集终端 MAC，列留空反而误导，直接不展示 -->
          <el-table-column v-if="kind !== 'vpn'" prop="mac" label="MAC" min-width="150" sortable="custom" />
          <el-table-column prop="device" label="设备" min-width="130" sortable="custom" />
          <el-table-column prop="network_type" label="接入方式" min-width="110" sortable="custom" />
          <el-table-column v-if="kind === 'wireless'" prop="ap_name" label="AP" min-width="120" sortable="custom" />
          <el-table-column prop="login_at" label="登录时间" min-width="160" sortable="custom">
            <template #default="{ row }">{{ fmt(row.login_at) }}</template>
          </el-table-column>
        </template>
      </el-table>

      <div class="pager">
        <el-pagination
          v-model:current-page="page"
          :page-size="effectiveSize"
          :total="total"
          layout="total, prev, pager, next, jumper"
          background
          @current-change="loadRows"
        />
      </div>
    </div>

    <p class="foot">
      数据来源：{{ systems.map((item) => item.name).join(' / ') || '接入总览服务' }}
      <span v-if="latest"> · 最近采集 {{ fmt(latest) }}</span>
    </p>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, Search, VideoPlay } from '@element-plus/icons-vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { netviewApi } from '@/api/integration'
import { hasPerm } from '@/utils/permission'

echarts.use([LineChart, GridComponent, TooltipComponent, CanvasRenderer])

const overview = ref({})
const systems = ref([])
const rows = ref([])
const total = ref(0)
const loading = ref(false)
const kind = ref('users')
const keyword = ref('')
const page = ref(1)
const size = ref(20)
const ordering = ref('')
const hours = ref(24)
const chartRef = ref()
const latest = computed(() => overview.value.latest_collect_at)

let chart = null

const cards = computed(() => [
  { label: '在线会话', value: overview.value.total_online_sessions ?? '-', icon: 'Connection', bg: '#eff6ff', color: '#2563eb' },
  { label: '在线用户（去重）', value: overview.value.unique_online_users ?? '-', icon: 'User', bg: '#ecfdf5', color: '#059669' },
  { label: '接入系统', value: systems.value.length, icon: 'Grid', bg: '#fff7ed', color: '#ea580c' },
  { label: '采集正常', value: `${systems.value.filter((s) => s.last_collect_success).length}/${systems.value.length}`, icon: 'CircleCheck', bg: '#f5f3ff', color: '#7c3aed' }
])

function systemName(id) {
  return systems.value.find((item) => item.id === id)?.name || `#${id}`
}

/** 每页条数：-1 = 全部（后端按 limit<=0 处理）；设备量不大时一屏看完更实用 */
const sizeOptions = computed(() => {
  const options = [20, 50, 100, 200, 500].map((value) => ({ value, label: `${value} 条` }))
  options.push({ value: -1, label: total.value ? `全部（${total.value} 条）` : '全部' })
  return options
})

const effectiveSize = computed(() => (size.value > 0 ? size.value : total.value || 1))

function onSortChange({ prop, order }) {
  ordering.value = order ? `${order === 'ascending' ? '' : '-'}${prop}` : ''
  page.value = 1
  loadRows()
}

function onTabChange() {
  ordering.value = ''
  page.value = 1
  loadRows()
}

function fmt(value) {
  if (!value) return '-'
  return String(value).replace('T', ' ').slice(0, 19)
}

async function loadOverview() {
  try {
    const data = await netviewApi.overview()
    overview.value = data || {}
    systems.value = data?.systems || []
  } catch (error) {
    ElMessage.warning('接入总览服务暂不可用，请检查后端容器')
  }
}

async function loadTrend() {
  const data = await netviewApi.trend(hours.value).catch(() => [])
  const points = (data || []).map((item) => [fmt(item.ts).slice(5, 16), item.total])
  if (!chart && chartRef.value) chart = echarts.init(chartRef.value)
  chart?.setOption({
    grid: { left: 44, right: 16, top: 20, bottom: 30 },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: points.map((p) => p[0]), axisLabel: { fontSize: 11 } },
    yAxis: { type: 'value', splitLine: { lineStyle: { color: '#eef1f6' } } },
    series: [{
      type: 'line', smooth: true, showSymbol: false,
      data: points.map((p) => p[1]),
      areaStyle: { color: 'rgba(64,158,255,0.12)' },
      lineStyle: { color: '#409eff', width: 2 }
    }]
  })
}

async function loadRows() {
  loading.value = true
  try {
    const params = {
      q: keyword.value,
      page: page.value,
      limit: size.value,
      ordering: ordering.value || undefined
    }
    if (kind.value === 'users') {
      const data = await netviewApi.users(params)
      rows.value = data?.items || []
      total.value = data?.total || 0
    } else {
      const data = await netviewApi.network(kind.value, params)
      rows.value = data?.items || []
      total.value = data?.total || 0
    }
  } finally {
    loading.value = false
  }
}

function reload() {
  page.value = 1
  loadRows()
}

function resize() {
  chart?.resize()
}

/* ---------------- 立即执行（后台采集 + 轮询进度） ---------------- */
const canCollect = computed(() => hasPerm('integration:netview:manage'))
const collecting = ref(false)
const status = ref({})
let statusTimer = null
let pollTimer = null

const hasCollectError = computed(() =>
  systems.value.some((item) => item.enabled && item.last_collect_success === false))

const remainText = computed(() => {
  const seconds = Number(status.value.remain_seconds || 0)
  if (!seconds) return ''
  if (seconds < 60) return `${seconds} 秒后`
  return `${Math.round(seconds / 60)} 分钟后`
})

async function loadStatus() {
  const data = await netviewApi.collectStatus().catch(() => null)
  if (data && typeof data === 'object') status.value = data
  return data && typeof data === 'object' ? data : null
}

async function refreshAll() {
  await Promise.all([loadOverview(), loadTrend(), loadRows()])
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

/** 采集在服务端后台跑，页面每 4 秒问一次进度，结束后自动刷新数据 */
function startPolling() {
  collecting.value = true
  stopPolling()
  const deadline = Date.now() + 12 * 60 * 1000
  pollTimer = setInterval(async () => {
    if (Date.now() > deadline) {
      stopPolling()
      collecting.value = false
      return
    }
    const data = await loadStatus()
    if (!data) return                       // 状态接口偶发失败，下一轮再问
    if (data.platform_running === false) {
      stopPolling()
      collecting.value = false
      ElMessage.success('采集完成，数据已刷新')
      await refreshAll()
    }
  }, 4000)
}

async function collectNow() {
  await ElMessageBox.confirm(
    '将对所有启用系统执行一次采集（后台执行，通常 1~3 分钟，期间可继续使用平台）。',
    '立即执行采集',
    { type: 'info', confirmButtonText: '开始采集' }
  )
  try {
    await netviewApi.collect()
    ElMessage.success('已开始采集，完成后数据会自动刷新')
    startPolling()
  } catch (error) {
    collecting.value = false
  }
}

onMounted(async () => {
  await loadOverview()
  await nextTick()
  loadTrend()
  loadRows()
  const data = await loadStatus()
  if (data?.platform_running) startPolling()   // 刷新页面时若采集仍在跑，继续显示进度
  statusTimer = setInterval(loadStatus, 30000)
  window.addEventListener('resize', resize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', resize)
  if (statusTimer) clearInterval(statusTimer)
  stopPolling()
  chart?.dispose()
})
</script>

<style scoped>
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}
.head-text h2 { margin: 0; font-size: 16px; font-weight: 600; color: #1e293b; }
.head-text p { margin: 4px 0 0; font-size: 12px; color: #94a3b8; }
.head-text .warn { color: #f59e0b; }
.head-text .collecting { color: #409eff; }
.head-actions { display: flex; gap: 8px; }
.stat { display: flex; gap: 12px; align-items: center; background: #fff; border-radius: 8px; padding: 16px; }
.stat-icon { width: 40px; height: 40px; border-radius: 10px; display: flex; align-items: center; justify-content: center; }
.label { margin: 0; font-size: 13px; color: #94a3b8; }
.value { margin: 4px 0 0; font-size: 22px; font-weight: 600; color: #0f172a; }
.card { background: #fff; border-radius: 8px; padding: 14px 16px; }
.card-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.card-head h3 { margin: 0; font-size: 14px; color: #334155; }
.chart { height: 250px; }
.mt { margin-top: 14px; }
.sys-list { max-height: 250px; overflow: auto; }
.sys-item { padding: 10px 0; border-bottom: 1px dashed #eef1f6; }
.sys-item:last-child { border-bottom: none; }
.sys-main { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.sys-meta { display: flex; justify-content: space-between; font-size: 12px; color: #94a3b8; margin-top: 4px; }
.sys-err { margin: 4px 0 0; font-size: 12px; color: #ef4444; }
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.dot.ok { background: #22c55e; }
.dot.warn { background: #f59e0b; }
.dot.off { background: #cbd5e1; }
.toolbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
.toolbar-right { display: flex; align-items: center; gap: 10px; }
.total { font-size: 13px; color: #94a3b8; }
.pager { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; }
.pager-left { display: flex; align-items: center; gap: 8px; font-size: 13px; color: #64748b; }
.tag { margin-right: 4px; }
.foot { font-size: 12px; color: #94a3b8; margin: 12px 0 0; }
</style>

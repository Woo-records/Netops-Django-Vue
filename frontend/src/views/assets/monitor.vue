<template>
  <div class="monitor">
    <el-row :gutter="14">
      <el-col v-for="card in cards" :key="card.label" :xs="12" :md="6">
        <div class="stat clickable" :class="{ active: card.filter && onlineFilter === card.filter }"
          :title="card.filter ? '点击筛选明细' : '点击清除筛选'" @click="toggleOnline(card)">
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

    <div class="card mt">
      <div class="card-head"><h3>按区域分布（AP / 监控 / 门禁）<span class="head-tip">区域字段缺失时按 IP 网段 / 主机名自动匹配，点击卡片可跳转到明细</span></h3></div>
      <div class="area-grid">
        <div v-for="item in stats.by_area || []" :key="item.area" class="area-chip clickable"
          @click="jumpArea(item)">
          <p class="area-name">{{ item.area }}</p>
          <p class="floor-count">
            <span class="c-ap">AP {{ item.ap }}</span>
            <span class="c-cam">监控 {{ item.camera }}</span>
            <span class="c-door">门禁 {{ item.door }}</span>
          </p>
        </div>
      </div>
      <el-empty v-if="!stats.by_area?.length" description="还没有 AP / 监控 / 门禁 资产" :image-size="60" />
    </div>

    <div ref="detailCard" class="card mt">
      <div class="card-head">
        <h3>资产明细</h3>
        <div class="tools">
          <el-tag type="info" effect="plain" size="small" title="临停/闲置/报废的设备在「设备管理」里查看，不参与在线统计">只看在用</el-tag>
          <el-radio-group v-model="assetType" size="default" @change="reload">
            <el-radio-button value="all">全部类型</el-radio-button>
            <el-radio-button value="ap">无线AP</el-radio-button>
            <el-radio-button value="camera">监控摄像头</el-radio-button>
            <el-radio-button value="door">门禁</el-radio-button>
          </el-radio-group>
          <el-tag v-if="areaFilter" closable type="warning" effect="light" @close="clearAreaFilter">
            区域：{{ areaFilter }}
          </el-tag>
          <el-tag v-if="onlineFilter" closable :type="statusTagType" effect="light" @close="clearOnlineFilter">
            状态：{{ statusLabel }}
          </el-tag>
          <el-input v-model="keyword" placeholder="按名称 / IP / 主机名搜索" clearable
            style="width: 220px" @keyup.enter="reload" @clear="reload" />
          <el-button :icon="Search" @click="reload">查询</el-button>
          <el-button v-if="canPing" size="default" :icon="Refresh" @click="pingAll" :loading="pinging">
            刷新状态
          </el-button>
        </div>
      </div>
      <el-table v-loading="loading" :data="rows" border stripe height="520" @sort-change="onSortChange">
        <el-table-column type="index" label="#" width="60" align="center" />
        <el-table-column prop="name" label="资产名称" min-width="170" sortable="custom" />
        <el-table-column v-if="assetType === 'all'" prop="asset_type_display" label="类型" width="120">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="typeTagType(row.asset_type)">{{ row.asset_type_display }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="area" label="区域" width="150" />
        <el-table-column prop="mgmt_ip" label="管理IP" min-width="140" />
        <el-table-column label="在线" width="110" sortable="custom" prop="online">
          <template #default="{ row }">
            <el-tag :type="row.online === 'online' ? 'success' : row.online === 'offline' ? 'danger' : 'info'"
              effect="dark" class="status-tag">
              {{ row.online_display }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="delay" label="时延" width="100" sortable="custom" />
        <el-table-column prop="last_seen" label="最近在线" min-width="160" />
        <template #empty><el-empty description="没有匹配的资产，请先在「设备管理」里登记" :image-size="60" /></template>
      </el-table>
      <div class="pager">
        <div class="pager-left">
          <span>共 {{ total }} 条</span>
          <span>每页</span>
          <el-select v-model="size" size="small" style="width: 132px" @change="loadRows">
            <el-option v-for="opt in sizeOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
          <span>条</span>
        </div>
        <el-pagination v-model:current-page="page" :page-size="effectiveSize" :total="total"
          layout="prev, pager, next, jumper" background @current-change="loadRows" />
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Search } from '@element-plus/icons-vue'
import { crud } from '@/api'
import { hasPerm } from '@/utils/permission'

const stats = reactive({ total: 0, online: 0, offline: 0, unknown: 0, by_area: [], by_floor: [] })
const rows = ref([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const loading = ref(false)
const pinging = ref(false)
const assetType = ref('ap')
const ordering = ref('')
const keyword = ref('')
const areaFilter = ref('')
const onlineFilter = ref('')
const detailCard = ref(null)

const assetsApi = crud('assets')

/** 每页条数：-1 = 全部（后端按 limit<=0 处理） */
const sizeOptions = computed(() => {
  const options = [20, 50, 100, 200, 500].map((value) => ({ value, label: `${value} 条` }))
  options.push({ value: -1, label: total.value ? `全部（${total.value} 条）` : '全部' })
  return options
})

const effectiveSize = computed(() => (size.value > 0 ? size.value : total.value || 1))
// 刷新状态＝对全网资产发 ICMP 探测，属于消耗型动作，需单独授权
const canPing = computed(() => hasPerm('assets:monitor:ping'))

const cards = computed(() => [
  { label: '资产总数', value: stats.total, icon: 'Box', bg: '#eff6ff', color: '#2563eb', filter: '' },
  { label: '在线', value: stats.online, icon: 'CircleCheck', bg: '#ecfdf5', color: '#059669', filter: 'online' },
  { label: '离线', value: stats.offline, icon: 'CircleClose', bg: '#fef2f2', color: '#ef4444', filter: 'offline' },
  { label: '未知', value: stats.unknown, icon: 'QuestionFilled', bg: '#f8fafc', color: '#94a3b8', filter: 'unknown' }
])

const statusLabel = computed(() =>
  ({ online: '在线', offline: '离线', unknown: '未知' })[onlineFilter.value] || onlineFilter.value)
const statusTagType = computed(() =>
  ({ online: 'success', offline: 'danger', unknown: 'info' })[onlineFilter.value] || 'info')

async function loadStats() {
  // 卡片口径与明细一致：只统计 AP/监控/门禁 的在用设备
  const data = await assetsApi.get('stats', {
    asset_types: 'ap,camera,door', asset_state: 'in_use'
  })
  Object.assign(stats, data || {})
}

async function loadRows() {
  loading.value = true
  try {
    const params = { page: page.value, limit: size.value }
    // 全部类型：把 AP / 监控 / 门禁 一次查出来（后端支持逗号分隔多值）
    params.asset_type = assetType.value === 'all' ? 'ap,camera,door' : assetType.value
    // 临停/闲置/报废的设备不参与在线统计，也不能出现在「离线」筛选结果里
    params.asset_state = 'in_use' 
    if (ordering.value) params.ordering = ordering.value
    if (keyword.value.trim()) params.search = keyword.value.trim()
    if (areaFilter.value) params.area = areaFilter.value
    if (onlineFilter.value) params.online = onlineFilter.value
    const data = await assetsApi.list(params)
    rows.value = data?.data || []
    total.value = data?.total || 0
  } finally {
    loading.value = false
  }
}

function reload() {
  page.value = 1
  loadRows()
}

function onSortChange({ prop, order }) {
  if (!order) {
    ordering.value = ''
  } else {
    const field = { online: 'online_num', delay: 'delay_num' }[prop] || prop
    ordering.value = `${order === 'ascending' ? '' : '-'}${field}`
  }
  page.value = 1
  loadRows()
}

/** 点击区域卡片：切到该区域有数据的类型，按区域精确过滤明细并滚动过去 */
function jumpArea(item) {
  const counts = { ap: item.ap, camera: item.camera, door: item.door }
  if (assetType.value !== 'all' && !counts[assetType.value]) {
    assetType.value = ['ap', 'camera', 'door'].find(t => counts[t] > 0) || assetType.value
  }
  // 「未识别区域」没有可用的过滤条件，退化为只切 Tab 显示全部
  areaFilter.value = item.area === '未识别区域' ? '' : item.area
  reload()
  detailCard.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function clearAreaFilter() {
  areaFilter.value = ''
  reload()
}

/** 点击统计卡片：筛选对应在线状态，再点一次取消；「资产总数」卡直接清除筛选。
 *  选「离线」时自动切到全部类型——运维要看的是"全网哪些设备掉了"，
 *  而不是逐个类型切着看，避免漏检。
 */
function toggleOnline(card) {
  onlineFilter.value = onlineFilter.value === card.filter ? '' : card.filter
  if (card.filter === 'offline' && onlineFilter.value === 'offline') {
    assetType.value = 'all'
  }
  reload()
}

function typeTagType(code) {
  return ({ ap: 'primary', camera: 'success', door: 'warning' })[code] || 'info'
}

function clearOnlineFilter() {
  onlineFilter.value = ''
  reload()
}

/** 对全部资产做一次连通性探测，回写在线状态 */
async function pingAll() {
  pinging.value = true
  try {
    const data = await assetsApi.action('batch_ping', {}, 'post', { timeout: 180000 })
    ElMessage.success(data?.msg || '探测完成')
    await loadStats()
    await loadRows()
  } finally {
    pinging.value = false
  }
}

onMounted(async () => {
  await Promise.all([loadStats(), loadRows()])
})
</script>

<style scoped>
.stat { display: flex; gap: 12px; align-items: center; background: #fff; border-radius: 8px; padding: 16px; }
.stat.clickable { cursor: pointer; transition: box-shadow .15s, transform .15s, border-color .15s; border: 1px solid transparent; }
.stat.clickable:hover { box-shadow: 0 2px 12px rgba(15, 23, 42, .1); transform: translateY(-1px); }
.stat.clickable.active { border-color: #2563eb; box-shadow: 0 0 0 2px rgba(37, 99, 235, .15); }
.stat-icon { width: 40px; height: 40px; border-radius: 10px; display: flex; align-items: center; justify-content: center; }
.label { margin: 0; font-size: 13px; color: #94a3b8; }
.value { margin: 4px 0 0; font-size: 22px; font-weight: 600; color: #0f172a; }
.card { background: #fff; border-radius: 8px; padding: 14px 16px; }
.card-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.card-head h3 { margin: 0; font-size: 14px; color: #334155; }
.tools { display: flex; gap: 10px; align-items: center; }
.mt { margin-top: 14px; }
/* 区域分布：宫格卡片，一眼看每个办公室的在线/离线 */
.area-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 10px; }
.area-chip {
  border: 1px solid #eef2f7;
  border-radius: 8px;
  padding: 10px 12px;
  background: #fafcfe;
}
.area-chip.clickable { cursor: pointer; transition: border-color .15s, box-shadow .15s, transform .15s; }
.area-chip.clickable:hover {
  border-color: #93c5fd;
  box-shadow: 0 2px 10px rgba(37, 99, 235, .12);
  transform: translateY(-1px);
}
.head-tip { margin-left: 10px; font-size: 12px; font-weight: 400; color: #94a3b8; }
.area-name { margin: 0; font-size: 13px; font-weight: 600; color: #334155;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.floor-count { margin: 6px 0 0; display: flex; gap: 8px; font-size: 12px; flex-wrap: wrap; }
.floor-count .c-ap { color: #2563eb; font-weight: 600; }
.floor-count .c-cam { color: #059669; font-weight: 600; }
.floor-count .c-door { color: #d97706; font-weight: 600; }
.pager { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; }
.pager-left { display: flex; align-items: center; gap: 8px; font-size: 13px; color: #64748b; }
.status-tag { font-weight: 600; font-size: 13px; padding: 0 12px; height: 26px; }
</style>

<template>
  <div class="rounds">
    <el-table v-loading="loading" :data="rows" border stripe height="calc(100% - 52px)">
      <el-table-column prop="time" label="巡检时间" min-width="150">
        <template #header>
          <span>巡检时间</span>
          <el-tooltip content="每轮巡检（手动批量巡检或定时自动探测）按时间汇总为一行" placement="top">
            <el-icon class="tip-icon"><QuestionFilled /></el-icon>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column prop="total" label="巡检总数" width="100" align="center" />
      <el-table-column prop="ok" label="正常" width="80" align="center">
        <template #default="{ row }">
          <span :class="row.ok === row.total ? 'num-ok' : ''">{{ row.ok }}</span>
        </template>
      </el-table-column>
      <el-table-column label="异常分布" min-width="240" align="center">
        <template #default="{ row }">
          <template v-if="row.offline || row.warn || row.bad || row.nodata">
            <el-tag v-if="row.offline" type="danger" size="small" class="tagc">不可达 {{ row.offline }}</el-tag>
            <el-tag v-if="row.warn" type="warning" size="small" class="tagc">告警 {{ row.warn }}</el-tag>
            <el-tag v-if="row.bad" type="danger" size="small" class="tagc">不正常 {{ row.bad }}</el-tag>
            <el-tag v-if="row.nodata" type="info" size="small" class="tagc">无数据 {{ row.nodata }}</el-tag>
          </template>
          <el-tag v-else type="success" size="small">全部正常</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="140" align="center" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" :disabled="row.offline + row.warn + row.bad + row.nodata === 0"
            @click="openDetail(row)">
            查看异常明细
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="pager">
      <span class="pager-left">共 {{ total }} 轮</span>
      <el-pagination
        v-model:current-page="page"
        :total="total"
        :page-size="limit"
        layout="prev, pager, next"
        background
        @current-change="load"
      />
    </div>

    <el-dialog v-model="detailVisible" :title="`巡检异常明细 · ${current.time}`" width="900px" top="6vh">
      <div class="detail-toolbar">
        <el-radio-group v-model="detailType" @change="loadDetail">
          <el-radio-button value="all">全部异常</el-radio-button>
          <el-radio-button value="offline">设备不可达</el-radio-button>
          <el-radio-button value="nodata">SNMP无数据</el-radio-button>
          <el-radio-button value="error">指标告警</el-radio-button>
        </el-radio-group>
        <span class="detail-count">共 {{ detail.length }} 台</span>
      </div>
      <el-table v-loading="detailLoading" :data="detail" border stripe max-height="480">
        <el-table-column prop="ip" label="管理IP" min-width="130" />
        <el-table-column prop="asset_name" label="资产" min-width="140" show-overflow-tooltip />
        <el-table-column prop="hostname" label="主机名" min-width="120" show-overflow-tooltip />
        <el-table-column prop="delay" label="时延" width="80" align="center" />
        <el-table-column prop="cpu" label="CPU" width="75" align="center" />
        <el-table-column prop="memory" label="内存" width="75" align="center" />
        <el-table-column prop="temp" label="温度" width="75" align="center" />
        <el-table-column prop="status" label="状态" width="90" align="center">
          <template #default="{ row }">
            <el-tag :type="statusTagType(row.status)" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="reason" label="具体原因" min-width="220" show-overflow-tooltip />
      </el-table>
    </el-dialog>
  </div>
</template>

<script setup>
/**
 * 巡检记录·按轮次视图：每轮巡检汇总一行，点开看当时的异常/无数据设备与原因。
 * 数据来自 /api/device_check_log/rounds/ 与 round_detail/。
 */
import { onMounted, ref } from 'vue'
import { QuestionFilled } from '@element-plus/icons-vue'
import { crud } from '@/api'

const api = crud('device_check_log')
const loading = ref(false)
const rows = ref([])
const total = ref(0)
const page = ref(1)
const limit = ref(20)

const detailVisible = ref(false)
const detailLoading = ref(false)
const detailType = ref('all')
const detail = ref([])
const current = ref({ time: '' })

function statusTagType(status) {
  const text = String(status || '')
  if (['不正常', '不可达', '严重'].some((k) => text.includes(k))) return 'danger'
  if (text.includes('正常')) return 'success'
  if (['告警', '警告'].some((k) => text.includes(k))) return 'warning'
  return 'info'
}

async function load() {
  loading.value = true
  try {
    const data = await api.get('rounds', { page: page.value, limit: limit.value })
    rows.value = data?.data || []
    total.value = data?.total || 0
  } finally {
    loading.value = false
  }
}

async function loadDetail() {
  detailLoading.value = true
  try {
    const data = await api.get('round_detail', { time: current.value.time, type: detailType.value })
    detail.value = data?.items || []
  } finally {
    detailLoading.value = false
  }
}

function openDetail(row) {
  current.value = row
  detailType.value = 'all'
  detailVisible.value = true
  loadDetail()
}

onMounted(load)
</script>

<style scoped>
.rounds { height: 100%; display: flex; flex-direction: column; }
.tip-icon { margin-left: 4px; vertical-align: -2px; color: #94a3b8; cursor: help; }
.num-ok { color: #16a34a; font-weight: 600; }
.tagc { margin: 0 3px 3px 0; }
.detail-toolbar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.detail-count { font-size: 13px; color: #64748b; }
.pager { display: flex; align-items: center; justify-content: space-between; padding-top: 10px; }
.pager-left { font-size: 13px; color: #64748b; }
</style>

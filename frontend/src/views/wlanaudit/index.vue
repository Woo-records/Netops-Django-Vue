<template>
  <div class="wlan">
    <el-row :gutter="14">
      <el-col v-for="card in cards" :key="card.label" :xs="12" :md="6">
        <div class="stat">
          <div class="stat-icon" :style="{ background: card.bg, color: card.color }">
            <el-icon :size="20"><component :is="card.icon" /></el-icon>
          </div>
          <div>
            <p class="label">{{ card.label }}</p>
            <p class="value" :style="{ color: card.danger ? '#ef4444' : '#0f172a' }">{{ card.value }}</p>
            <p v-if="card.hint" class="hint">{{ card.hint }}</p>
          </div>
        </div>
      </el-col>
    </el-row>

    <div class="card mt">
      <div class="head">
        <div class="head-left">
          <el-icon color="#409eff"><Bell /></el-icon>
          <span v-if="summary.latest_report">
            最近报告：{{ summary.latest_report.date }} {{ summary.latest_report.time }}
            <span v-if="summary.scan_time"> · 扫描时间 {{ summary.scan_time }}</span>
            <span v-if="summary.whitelisted_hidden"> · 已按白名单隐藏 {{ summary.whitelisted_hidden }} 条</span>
          </span>
          <span v-else>暂无审计报告</span>
        </div>
        <div class="head-right">
          <el-tag v-if="running" type="warning" effect="plain" class="running">
            审计执行中{{ runPhase ? '：' + runPhase : '' }}
          </el-tag>
          <el-button v-if="canRun" type="primary" :icon="VideoPlay" :loading="starting" @click="runAudit">
            立即审计
          </el-button>
          <el-button :icon="Refresh" @click="loadAll">刷新</el-button>
        </div>
      </div>

      <el-tabs v-model="tab" @tab-change="onTab">
        <el-tab-pane label="风险设备" name="risky" />
        <el-tab-pane label="黑名单" name="blacklist" />
        <el-tab-pane label="白名单" name="whitelist" />
        <el-tab-pane label="接入点蓝图" name="blueprints" />
        <el-tab-pane label="审计报告" name="reports" />
        <el-tab-pane label="操作日志" name="oplog" />
      </el-tabs>

      <div v-if="tab === 'whitelist'" class="toolbar">
        <el-button v-if="canWhitelist" type="primary" :icon="Plus" @click="openWhitelist()">
          新增白名单
        </el-button>
        <span class="tip">加白后，该用户名 / MAC 不再出现在风险报表中</span>
      </div>

      <div v-if="tab === 'reports'" class="toolbar report-toolbar">
        <span class="filter-item">日期
          <el-select v-model="reportQuery.date" size="small" style="width: 140px" @change="onReportFilter">
            <el-option label="全部日期" value="" />
            <el-option v-for="date in reportDates" :key="date" :label="date" :value="date" />
          </el-select>
        </span>
        <span class="filter-item">格式
          <el-select v-model="reportQuery.ext" size="small" style="width: 110px" @change="onReportFilter">
            <el-option label="全部格式" value="" />
            <el-option label="HTML" value="html" />
            <el-option label="PDF" value="pdf" />
            <el-option label="CSV" value="csv" />
          </el-select>
        </span>
        <el-button
          v-if="canReportDel"
          type="danger"
          plain
          size="small"
          :disabled="!selectedReports.length || reportDeleting"
          :loading="reportDeleting"
          @click="removeSelectedReports"
        >删除选中（{{ selectedReports.length }}）</el-button>
        <span class="tip">仅删除所选报告文件，不会触发重新审计</span>
      </div>

      <el-table
        v-loading="loading"
        :data="tableData"
        border
        stripe
        height="460"
        @selection-change="onTableSelection"
      >
        <template v-if="tab === 'risky'">
          <el-table-column prop="risk_level" label="等级" width="90">
            <template #default="{ row }">
              <el-tag :type="levelType(row.risk_level)" size="small" effect="dark">
                {{ levelText(row.risk_level) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="ip" label="IP" min-width="130" />
          <el-table-column prop="mac" label="MAC" min-width="150" />
          <el-table-column label="用户名" min-width="160">
            <template #default="{ row }">
              <span>{{ row.username || '-' }}</span>
              <el-tooltip v-if="row.name && row.name !== row.username" :content="`原始值：${row.name}`">
                <el-icon class="raw-tip"><QuestionFilled /></el-icon>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column label="设备类型" min-width="130">
            <template #default="{ row }">
              <div class="device-type">
                <el-tag size="small" effect="plain" class="terminal-tag">{{ row.terminal || '未知类型' }}</el-tag>
                <span class="system-name">{{ systemLabel(row) }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="risk_label" label="风险标签" min-width="130" />
          <el-table-column label="开放端口与判定证据" min-width="320">
            <template #default="{ row }">
              <div class="evidence-cell">
                <div class="port-line">
                  <template v-if="rowPorts(row).length">
                    <el-tag
                      v-for="item in rowPorts(row)"
                      :key="item.port"
                      size="small"
                      :type="portTagType(item.port)"
                      effect="light"
                      class="port-tag"
                    >{{ item.port }}<span v-if="item.service"> {{ item.service }}</span></el-tag>
                  </template>
                  <span v-else class="no-port">暂无开放端口证据</span>
                </div>
                <div class="point-line">
                  <span v-if="rowKeyPoints(row).length" class="point-text">{{ rowKeyPoints(row)[0] }}</span>
                  <el-popover
                    v-if="row.chain"
                    placement="left"
                    :width="440"
                    trigger="click"
                    popper-class="chain-popover"
                  >
                    <template #reference>
                      <el-button link type="primary" size="small" class="chain-btn">查看证据链</el-button>
                    </template>
                    <div class="chain-pop">
                      <div v-if="rowKeyPoints(row).length > 1" class="chain-points">
                        <div v-for="(point, index) in rowKeyPoints(row)" :key="index">· {{ point }}</div>
                      </div>
                      <div class="chain-raw">
                        <b>原始判定证据链</b>
                        <pre>{{ row.chain }}</pre>
                      </div>
                    </div>
                  </el-popover>
                </div>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="150" fixed="right">
            <template #default="{ row }">
              <el-button v-if="canBlock" link type="danger" :loading="busy === row.mac"
                @click="blockDevice(row)">拉黑</el-button>
              <el-button v-if="canWhitelist" link type="success" @click="openWhitelist(row)">加白</el-button>
            </template>
          </el-table-column>
        </template>

        <template v-else-if="tab === 'blacklist'">
          <el-table-column prop="mac" label="MAC" min-width="160" />
          <el-table-column prop="reason" label="原因" min-width="220" />
          <el-table-column prop="remaining" label="剩余封禁" min-width="140" />
          <el-table-column prop="note" label="备注" min-width="160" />
          <el-table-column label="操作" width="110" fixed="right">
            <template #default="{ row }">
              <el-button v-if="canBlock" link type="primary" :loading="busy === row.mac"
                @click="unblockDevice(row)">解除</el-button>
            </template>
          </el-table-column>
        </template>

        <template v-else-if="tab === 'whitelist'">
          <el-table-column prop="type" label="类型" width="90">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ row.type === 'mac' ? 'MAC' : '用户' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="白名单对象" min-width="220">
            <template #default="{ row }">
              <span>{{ row.value_display || row.value }}</span>
              <el-tooltip v-if="row.value_raw" :content="`原始值：${row.value_raw}`">
                <el-icon class="raw-tip"><QuestionFilled /></el-icon>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column prop="note" label="备注" min-width="180" />
          <el-table-column prop="time" label="加入时间" min-width="160" />
          <el-table-column label="操作" width="100" fixed="right">
            <template #default="{ row }">
              <el-button v-if="canWhitelist" link type="danger" @click="removeWhitelist(row)">删除</el-button>
            </template>
          </el-table-column>
        </template>

        <template v-else-if="tab === 'blueprints'">
          <el-table-column prop="name" label="蓝图名称" min-width="160" />
          <el-table-column prop="tag" label="标签" min-width="140" />
          <el-table-column prop="ext" label="格式" width="90" />
          <el-table-column label="大小" width="110">
            <template #default="{ row }">{{ (row.size / 1024).toFixed(0) }} KB</template>
          </el-table-column>
          <el-table-column prop="uploaded_at_display" label="上传时间" min-width="150" />
          <el-table-column prop="uploader_ip" label="上传来源" min-width="130" />
        </template>

        <template v-else-if="tab === 'reports'">
          <el-table-column v-if="canReportDel" type="selection" width="46" />
          <el-table-column prop="date" label="日期" width="120" />
          <el-table-column prop="time" label="生成时间" width="120" />
          <el-table-column prop="ext" label="格式" width="90">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ row.ext.toUpperCase() }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="大小" width="110">
            <template #default="{ row }">{{ (row.size / 1024).toFixed(0) }} KB</template>
          </el-table-column>
          <el-table-column prop="file" label="文件名" min-width="240" />
          <el-table-column label="操作" width="190" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openReport(row, false)">
                {{ row.ext === 'csv' ? '下载' : '预览' }}
              </el-button>
              <el-button v-if="row.ext !== 'csv'" link type="primary" @click="openReport(row, true)">
                下载
              </el-button>
              <el-button v-if="canReportDel" link type="danger" @click="removeReport(row)">删除</el-button>
            </template>
          </el-table-column>
        </template>

        <template v-else>
          <el-table-column prop="time" label="时间" width="180" />
          <el-table-column prop="kind" label="类型" width="140" />
          <el-table-column prop="ip" label="来源 IP" width="140" />
          <el-table-column prop="detail" label="详情" min-width="260" />
          <el-table-column label="结果" width="90">
            <template #default="{ row }">
              <el-tag :type="row.ok ? 'success' : 'danger'" size="small">{{ row.ok ? '成功' : '失败' }}</el-tag>
            </template>
          </el-table-column>
        </template>

        <template #empty>
          <el-empty :description="tab === 'risky' ? '当前没有未授权的风险设备' : '暂无数据'" :image-size="80" />
        </template>
      </el-table>

      <div v-if="tab === 'reports'" class="report-pager">
        <span class="tip">
          共 {{ reportTotal }} 份报告{{ reportQuery.date || reportQuery.ext ? `（全部 ${ reportTotalAll } 份）` : '' }}
          <template v-if="selectedReports.length"> · 已选 {{ selectedReports.length }} 份</template>
        </span>
        <div class="pager-actions">
          <el-button size="small" :disabled="reportQuery.page <= 1 || loading"
            @click="loadReportPage(reportQuery.page - 1)">上一页</el-button>
          <span class="page-num">第 {{ reportQuery.page }} / {{ reportPages }} 页</span>
          <el-button size="small" :disabled="reportQuery.page >= reportPages || loading"
            @click="loadReportPage(reportQuery.page + 1)">下一页</el-button>
        </div>
      </div>
    </div>

    <p class="foot">
      数据来源：无线设备非法接入审计系统（Aruba 控制器 + 白名单比对）
      <span v-if="summary.blacklist_synced_at"> · 黑名单同步于 {{ summary.blacklist_synced_at }}</span>
      <span v-if="canBlock || canWhitelist" class="foot-tip"> · 拉黑/加白会直接下发到控制器，请谨慎操作</span>
    </p>

    <el-dialog v-model="wlVisible" :title="wlContext.mac ? `加入白名单 · ${wlContext.mac}` : '加入白名单'"
      width="520px" destroy-on-close>
      <el-form ref="wlFormRef" :model="wlForm" :rules="wlRules" label-width="90px">
        <el-form-item label="类型" prop="type">
          <el-radio-group v-model="wlForm.type" @change="onWhitelistTypeChange">
            <!-- 两种类型始终可选：新增白名单时没有行的用户名上下文，
                 按 row 禁用会把「用户名」锁死导致无法手输用户名；
                 误把用户名填进 MAC 类型时后端会校验拦截 -->
            <el-radio value="mac">MAC 地址</el-radio>
            <el-radio value="user">用户名</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item :label="wlForm.type === 'mac' ? 'MAC' : '用户名'" prop="value">
          <el-select
            v-if="wlForm.type === 'user'"
            v-model="wlForm.value"
            filterable
            allow-create
            default-first-option
            remote
            reserve-keyword
            :remote-method="searchUserOptions"
            :loading="userLoading"
            placeholder="输入或选择用户名，如 irene.lu"
            style="width: 100%"
          >
            <el-option
              v-for="item in userOptions"
              :key="item.username"
              :label="labelOf(item)"
              :value="item.username"
            >
              <div class="opt">
                <span>{{ item.username }}</span>
                <span class="opt-sub">{{ item.display_name || item.ip || '' }}</span>
              </div>
            </el-option>
          </el-select>
          <el-input v-else v-model="wlForm.value" placeholder="aa:bb:cc:dd:ee:ff" />
        </el-form-item>
        <p v-if="wlForm.type === 'user'" class="wl-hint">
          写入值 <b>{{ normUser(wlForm.value) || '-' }}</b>
          <span class="wl-hint-sub">已自动去掉域前缀与 @域名 邮箱后缀</span>
        </p>
        <el-form-item label="备注">
          <el-input v-model="wlForm.note" placeholder="例如：总经理笔记本，已审批" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="wlVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitWhitelist">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Bell, Plus, QuestionFilled, Refresh, VideoPlay } from '@element-plus/icons-vue'
import { wlanApi } from '@/api/integration'
import { hasPerm } from '@/utils/permission'

const summary = ref({})
const tab = ref('risky')
const rows = ref([])
const loading = ref(false)
const busy = ref('')
const starting = ref(false)
const running = ref(false)
const runPhase = ref('')
let pollTimer = null

// ---- 审计报告：按日期/格式筛选 + 分页 + 勾选批量删除 ----
const reportQuery = reactive({ page: 1, page_size: 20, date: '', ext: '' })
const reportDates = ref([])
const reportTotal = ref(0)
const reportTotalAll = ref(0)
const reportPages = ref(1)
const selectedReports = ref([])
const reportDeleting = ref(false)
const REPORT_FILE_RE = /^report_[0-9]{8}_[0-9]{6}\.(?:html|pdf|csv)$/

// 高危动作按权限点拆开控制：能看不等于能处置
const canRun = computed(() => hasPerm('integration:wirelessaudit:run'))
const canBlock = computed(() => hasPerm('integration:wirelessaudit:block'))
const canWhitelist = computed(() => hasPerm('integration:wirelessaudit:whitelist'))
const canReportDel = computed(() => hasPerm('integration:wirelessaudit:report_del'))

const wlVisible = ref(false)
const wlFormRef = ref()
const saving = ref(false)
/** 当前操作行的上下文：MAC 与归一化用户名分别保存，切换类型时各自取用 */
const wlContext = reactive({ mac: '', username: '' })
const wlForm = reactive({ type: 'mac', mac: '', user: '', value: '', note: '' })
const wlRules = {
  value: [{ required: true, message: '请填写白名单对象', trigger: 'blur' }]
}

const userOptions = ref([])
const userLoading = ref(false)
let userTimer = null

/** 与后端 norm_user 完全一致：去域前缀 / 邮箱后缀 */
function normUser(value) {
  let text = String(value ?? '').trim()
  if (text.includes('\\')) text = text.split('\\').pop()
  if (text.includes('/')) text = text.split('/').pop()
  if (text.includes('@')) text = text.split('@')[0]
  return text.trim().toLowerCase()
}

const isMac = (value) => /^[0-9a-f]{2}([:-][0-9a-f]{2}){5}$/i.test(String(value || '').trim())

/** 下拉展示：有中文名时「账号 · 姓名」，否则只显示账号（避免 zhkf74 · zhkf74） */
function labelOf(item) {
  const name = item?.display_name
  return name && name !== item.username ? `${item.username} · ${name}` : item.username
}

const tableData = computed(() => rows.value)

const cards = computed(() => [
  {
    label: '风险设备（未授权）', value: summary.value.risk_total ?? '-', icon: 'Warning',
    bg: '#fef2f2', color: '#ef4444', danger: true,
    hint: summary.value.risk_levels
      ? `高危 ${summary.value.risk_levels.critical || 0} · 中高 ${summary.value.risk_levels.high || 0} · 中 ${summary.value.risk_levels.medium || 0}`
      : ''
  },
  { label: '黑名单', value: summary.value.blacklist_count ?? '-', icon: 'CircleClose', bg: '#fff7ed', color: '#ea580c' },
  { label: '白名单（已授权）', value: summary.value.whitelist_count ?? '-', icon: 'CircleCheck', bg: '#ecfdf5', color: '#059669' },
  { label: '审计报告', value: summary.value.report_count ?? '-', icon: 'Document', bg: '#eff6ff', color: '#2563eb' }
])

const levelType = (level) => ({ critical: 'danger', high: 'warning', medium: 'info' }[level] || 'info')
const levelText = (level) => ({ critical: '高危', high: '中高', medium: '中' }[level] || level)

// 判定证据：后端 evidence_summary 为权威结构化数据（设备系统 + 实际观测到的开放端口），
// 不从原始证据链文本臆测端口（all_closed / 未扫描 不代表 0 个端口证据）。
const HIGH_RISK_PORTS = new Set([
  21, 22, 23, 135, 137, 138, 139, 445, 1433, 1521, 3306, 3389, 5432,
  5900, 5985, 5986, 6379, 9200, 27017
])

function systemLabel(row) {
  const summary = row?.evidence_summary
  const value = String(
    (summary?.system && String(summary.system).trim()) || row?.os || ''
  ).trim()
  if (!value) return '未识别'
  if (/windows|\bwin(?:\d{1,2})?\b/i.test(value)) return 'Windows'
  if (/macos|mac\s*os|darwin|\bos\s*x\b/i.test(value)) return 'macOS'
  if (/android/i.test(value)) return 'Android'
  if (/\bios\b|iphone|ipad/i.test(value)) return 'iOS'
  if (/linux/i.test(value)) return 'Linux'
  if (/unknown|未知|未识别|^n\/?a$|^[-—]$/i.test(value)) return '未识别'
  return value.length <= 32 ? value : '未识别'
}

function rowPorts(row) {
  const summary = row?.evidence_summary
  const seen = new Set()
  const ports = []
  for (const entry of Array.isArray(summary?.ports) ? summary.ports : []) {
    const port = entry?.port
    if (!Number.isInteger(port) || port < 1 || port > 65535 || seen.has(port)) continue
    seen.add(port)
    const service = typeof entry.service === 'string' ? entry.service.trim().slice(0, 40) : ''
    ports.push({ port, service })
  }
  ports.sort((a, b) => a.port - b.port)
  return ports
}

function rowKeyPoints(row) {
  const summary = row?.evidence_summary
  const points = Array.isArray(summary?.key_points) ? summary.key_points : []
  return [...new Set(points
    .filter((point) => typeof point === 'string')
    .map((point) => point.trim())
    .filter(Boolean)
    .filter((point) => !/device_type|\bDB\b|\bOUI\b|端口|\bport\b|^(?:系统|OS|识别OS)\s*[:：]/i.test(point))
  )].slice(0, 12)
}

function portTagType(port) {
  return HIGH_RISK_PORTS.has(Number(port)) ? 'danger' : 'info'
}

async function loadSummary() {
  summary.value = await wlanApi.summary().catch(() => {
    ElMessage.warning('无线审计数据目录不可用，请检查挂载')
    return {}
  })
}

async function loadRows() {
  loading.value = true
  try {
    if (tab.value === 'risky') {
      rows.value = (await wlanApi.risky()).items || []
    } else if (tab.value === 'blacklist') {
      rows.value = (await wlanApi.blacklist()).items || []
    } else if (tab.value === 'whitelist') {
      rows.value = (await wlanApi.whitelist()).items || []
    } else if (tab.value === 'blueprints') {
      rows.value = (await wlanApi.blueprints()).items || []
    } else if (tab.value === 'reports') {
      reportQuery.page = Math.max(1, Number(reportQuery.page) || 1)
      const data = await wlanApi.reports({
        page: reportQuery.page,
        page_size: reportQuery.page_size,
        ...(reportQuery.date ? { date: reportQuery.date } : {}),
        ...(reportQuery.ext ? { ext: reportQuery.ext } : {})
      })
      rows.value = data?.reports || []
      reportDates.value = data?.dates || []
      reportTotal.value = data?.total || 0
      reportTotalAll.value = data?.total_all || 0
      reportPages.value = data?.pages || 1
      reportQuery.page = data?.page || 1
      selectedReports.value = []
    } else {
      rows.value = (await wlanApi.oplog()).items || []
    }
  } finally {
    loading.value = false
  }
}

function onTab() {
  if (tab.value !== 'reports') selectedReports.value = []
  loadRows()
}

function onReportFilter() {
  reportQuery.page = 1
  selectedReports.value = []
  loadRows()
}

function loadReportPage(page) {
  const target = Math.min(Math.max(1, Number(page) || 1), reportPages.value || 1)
  if (target === reportQuery.page) return
  reportQuery.page = target
  selectedReports.value = []
  loadRows()
}

function onTableSelection(selection) {
  if (tab.value !== 'reports') return
  selectedReports.value = (selection || [])
    .map((row) => row?.file)
    .filter((file) => typeof file === 'string' && REPORT_FILE_RE.test(file))
}

async function loadAll() {
  await loadSummary()
  await loadRows()
}

/** 拉黑：下发到控制器；黑名单缓存由审计服务异步刷新，稍后再拉一次 */
async function blockDevice(row) {
  await ElMessageBox.confirm(
    `确定将 ${row.name || row.mac}（${row.ip || '未知IP'} / ${row.mac}）加入黑名单？\n该设备将被控制器立即阻断网络。`,
    '拉黑确认',
    { type: 'warning', confirmButtonText: '确认拉黑', confirmButtonClass: 'el-button--danger' }
  )
  busy.value = row.mac
  try {
    const data = await wlanApi.block({ mac: row.mac, name: row.name, ip: row.ip })
    ElMessage.success(data?.mac ? `已下发拉黑：${data.mac}` : '拉黑指令已下发')
    await refreshAfterAction()
  } finally {
    busy.value = ''
  }
}

async function unblockDevice(row) {
  await ElMessageBox.confirm(`确定解除 ${row.mac} 的封禁？`, '解除确认', { type: 'warning' })
  busy.value = row.mac
  try {
    await wlanApi.unblock(row.mac)
    ElMessage.success('已解除封禁')
    await refreshAfterAction()
  } finally {
    busy.value = ''
  }
}

function openWhitelist(row) {
  // 记住当前行的两种身份：MAC 与归一化用户名，切换类型时分别填入，不再互相覆盖
  wlContext.mac = row?.mac || ''
  wlContext.username = row?.username || normUser(row?.name)
  wlForm.mac = wlContext.mac
  wlForm.user = wlContext.username

  // 有 MAC 默认按 MAC 加白（最精确）；只有用户名时才默认按用户
  const type = wlContext.mac ? 'mac' : (wlContext.username ? 'user' : 'mac')
  Object.assign(wlForm, {
    type,
    value: type === 'mac' ? wlContext.mac : wlContext.username,
    note: row?.name ? `${normUser(row.name)} 已审批` : ''
  })
  wlVisible.value = true
  if (type === 'user') loadUserOptions('')
}

/** 切换类型时同步取值：选「用户名」就带出该行的用户名，而不是还留着 MAC */
function onWhitelistTypeChange(type) {
  if (type === 'user') {
    wlForm.value = wlForm.user || (isMac(wlForm.value) ? '' : normUser(wlForm.value))
    loadUserOptions('')
  } else {
    wlForm.value = wlForm.mac || (isMac(wlForm.value) ? wlForm.value : '')
  }
}

async function loadUserOptions(keyword) {
  userLoading.value = true
  try {
    const data = await wlanApi.userOptions({ q: keyword || '' })
    const list = data?.items || []
    // 当前行的用户名可能不在候选里（离线/未在统一视图注册），补进选项，
    // 否则 el-select 找不到对应 label 会把输入框显示成空
    const current = normUser(wlForm.value)
    if (current && !list.some((item) => item.username === current)) {
      list.unshift({ username: current, display_name: '', ip: '', sources: [] })
    }
    userOptions.value = list
  } catch (error) {
    userOptions.value = []
  } finally {
    userLoading.value = false
  }
}

function searchUserOptions(keyword) {
  clearTimeout(userTimer)
  userTimer = setTimeout(() => loadUserOptions(keyword), 250)
}

async function submitWhitelist() {
  const valid = await wlFormRef.value.validate().catch(() => false)
  if (!valid) return

  const payload = { ...wlForm, note: wlForm.note?.trim() || '' }
  if (payload.type === 'user') {
    payload.value = normUser(payload.value)
    if (!payload.value) {
      ElMessage.warning('请填写用户名')
      return
    }
    if (isMac(payload.value)) {
      ElMessage.warning('这看起来是 MAC 地址，请把类型切换为「MAC 地址」')
      return
    }
  } else {
    payload.value = String(payload.value || '').trim().replace(/-/g, ':').toUpperCase()
  }

  saving.value = true
  try {
    await wlanApi.addWhitelist({ type: payload.type, value: payload.value, note: payload.note })
    ElMessage.success(`已加入白名单：${payload.value}`)
    wlVisible.value = false
    await refreshAfterAction()
    if (tab.value !== 'whitelist') tab.value = 'whitelist'
  } finally {
    saving.value = false
  }
}

async function removeWhitelist(row) {
  await ElMessageBox.confirm(`确定将 ${row.value} 移出白名单？`, '提示', { type: 'warning' })
  await wlanApi.removeWhitelist({ type: row.type, value: row.value })
  ElMessage.success('已移出白名单')
  await refreshAfterAction()
}

/** 拉黑后审计服务异步同步控制器黑名单，等一拍再拉数据 */
async function refreshAfterAction() {
  await loadSummary()
  await loadRows()
  setTimeout(loadAll, 2500)
}

/** 报告预览/下载：走平台自己的接口，不再依赖 8899 站点 */
function openReport(row, download) {
  window.open(wlanApi.reportUrl(row.file, download), '_blank')
}

/** 删除报告文件：只删明确勾选/指定的文件名，不提供隐式"全部删除" */
async function removeReports(requested) {
  if (!canReportDel.value || reportDeleting.value) return
  const files = [...new Set((Array.isArray(requested) ? requested : [])
    .filter((file) => typeof file === 'string' && REPORT_FILE_RE.test(file)))]
  if (!files.length) {
    ElMessage.warning('请先勾选要删除的报告')
    return
  }
  await ElMessageBox.confirm(
    files.length === 1
      ? `确认删除报告 ${files[0]}？删除后不可恢复。`
      : `确认删除选中的 ${files.length} 份报告？删除后不可恢复。`,
    '删除报告',
    {
      type: 'warning',
      confirmButtonText: files.length === 1 ? '删除' : `删除 ${files.length} 份`,
      confirmButtonClass: 'el-button--danger'
    }
  )
  reportDeleting.value = true
  try {
    const result = await wlanApi.deleteReports(files)
    const deleted = Array.isArray(result?.deleted) ? result.deleted : []
    const missing = Array.isArray(result?.missing) ? result.missing : []
    const gone = new Set([...deleted, ...missing])
    if (gone.size) selectedReports.value = selectedReports.value.filter((f) => !gone.has(f))
    if (!Array.isArray(result?.deleted) || !Array.isArray(result?.missing)) {
      ElMessage.warning('删除结果不完整，已刷新列表核对')
    } else if (deleted.length) {
      ElMessage.success(missing.length
        ? `已删除 ${deleted.length} 份报告，${missing.length} 份已不存在`
        : `已删除 ${deleted.length} 份报告`)
    } else if (missing.length) {
      ElMessage.info(`${missing.length} 份报告已不存在，已刷新列表`)
    } else {
      ElMessage.info('没有报告被删除，已刷新列表核对')
    }
    await loadSummary()
    await loadRows()
  } finally {
    reportDeleting.value = false
  }
}

function removeReport(row) {
  return removeReports([row?.file])
}

function removeSelectedReports() {
  return removeReports(selectedReports.value)
}

/** 立即审计：采集约 20s + 审计，轮询状态直到结束 */
async function runAudit() {
  await ElMessageBox.confirm(
    '将先采集无线控制器在线数据（约 20 秒），再执行一次完整审计。期间请勿重复触发。',
    '立即审计',
    { type: 'info' }
  )
  starting.value = true
  try {
    await wlanApi.runAudit()
    ElMessage.success('已启动，正在采集与审计')
    startPolling()
  } finally {
    starting.value = false
  }
}

function startPolling() {
  running.value = true
  stopPolling(false)
  pollTimer = setInterval(async () => {
    try {
      const status = await wlanApi.runStatus()
      runPhase.value = status?.phase === 'collect' ? '采集中' : status?.phase === 'audit' ? '审计中' : ''
      if (!status?.running) {
        stopPolling()
        ElMessage.success(status?.ok === false ? '审计结束（有异常，详见操作日志）' : '审计完成')
        await loadAll()
      }
    } catch (error) {
      stopPolling()
    }
  }, 5000)
}

function stopPolling(clear = true) {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
  if (clear) {
    running.value = false
    runPhase.value = ''
  }
}

onMounted(loadAll)
onBeforeUnmount(() => stopPolling())
</script>

<style scoped>
.stat { display: flex; gap: 12px; background: #fff; border-radius: 8px; padding: 16px; align-items: center; }
.stat-icon { width: 40px; height: 40px; border-radius: 10px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }
.label { margin: 0; font-size: 13px; color: #94a3b8; }
.value { margin: 4px 0 0; font-size: 22px; font-weight: 600; }
.hint { margin: 2px 0 0; font-size: 11px; color: #94a3b8; }
.card { background: #fff; border-radius: 8px; padding: 14px 16px; }
.mt { margin-top: 14px; }
.head { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding-bottom: 10px; border-bottom: 1px solid #f1f5f9; }
.head-left { display: flex; align-items: center; gap: 8px; font-size: 13px; color: #475569; }
.head-right { display: flex; gap: 8px; }
.toolbar { display: flex; align-items: center; gap: 12px; margin-bottom: 10px; flex-wrap: wrap; }
.filter-item { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: #475569; }
.report-pager { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-top: 10px; flex-wrap: wrap; }
.pager-actions { display: flex; align-items: center; gap: 8px; }
.page-num { font-size: 13px; color: #475569; }
.tip { font-size: 12px; color: #94a3b8; }
.foot { font-size: 12px; color: #94a3b8; margin: 12px 0 0; }
.foot-tip { color: #f59e0b; }
.raw-tip { margin-left: 4px; color: #cbd5e1; vertical-align: middle; cursor: help; }
.device-type { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.terminal-tag { font-weight: 600; }
.system-name { font-size: 12px; color: #475569; }
.evidence-cell { display: flex; flex-direction: column; gap: 6px; white-space: normal; line-height: 1.5; overflow-wrap: anywhere; }
.port-line { display: flex; flex-wrap: wrap; gap: 4px; }
.port-tag { font-weight: 600; }
.no-port { font-size: 12px; color: #94a3b8; }
.point-line { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; font-size: 12px; color: #64748b; }
.point-text { max-width: 190px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chain-btn { padding: 0; height: auto; font-size: 12px; }
.chain-pop { max-height: 320px; overflow: auto; }
.chain-points { margin-bottom: 8px; font-size: 12px; color: #475569; line-height: 1.7; }
.chain-raw b { display: block; margin-bottom: 4px; font-size: 12px; color: #334155; }
.chain-raw pre {
  margin: 0;
  padding: 8px 10px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  color: #334155;
  white-space: pre-wrap;
  word-break: break-word;
}
.wl-hint { margin: -4px 0 12px 90px; font-size: 12px; color: #94a3b8; line-height: 1.7; }
.wl-hint code { background: #f1f5f9; padding: 0 4px; border-radius: 3px; color: #64748b; }
.wl-hint b { color: #409eff; font-weight: 600; }
.wl-hint-sub { margin-left: 6px; font-size: 11px; color: #c2ccd9; }
.opt { display: flex; justify-content: space-between; gap: 12px; }
.opt-sub { color: #cbd5e1; font-size: 12px; }
</style>

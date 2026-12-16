<template>
  <div class="page">
    <el-alert
      v-if="unresolved > 0"
      type="error"
      :closable="false"
      class="banner"
    >
      <template #title>
        <span class="banner-text">
          当前有 <b>{{ unresolved }}</b> 条未恢复告警，
          <el-link type="danger" :underline="false" @click="jumpUnresolved">点击查看下方告警记录</el-link>
        </span>
      </template>
    </el-alert>

    <el-card shadow="never" class="settings-card">
      <template #header>
        <div class="card-head">
          <span>告警设置</span>
          <div>
            <el-button :loading="testing === 'feishu'" size="small" @click="testChannel('feishu')">测试飞书</el-button>
            <el-button :loading="testing === 'email'" size="small" @click="testChannel('email')">测试邮件</el-button>
            <el-button type="primary" size="small" :loading="saving" @click="save">保存配置</el-button>
          </div>
        </div>
      </template>
      <el-form v-loading="loadingCfg" label-width="150px" class="cfg-form">
        <el-divider content-position="left">告警触发</el-divider>
        <el-form-item label="设备离线告警">
          <el-switch v-model="cfg.offline_enabled" active-text="开启" />
          <span class="tip">ICMP 探测发现设备不可达时告警；恢复后自动发送恢复通知</span>
        </el-form-item>
        <el-form-item label="指标与SNMP告警">
          <el-switch v-model="cfg.threshold_enabled" active-text="开启" />
          <span class="tip">CPU/内存/温度超阈值、SNMP不可达、SNMP无数据时告警</span>
        </el-form-item>
        <el-form-item label="发送前复检">
          <el-switch v-model="cfg.verify_before_send" active-text="开启" />
          <span class="tip">离线告警推送前再探测两轮（每轮 4 个包），确认仍不可达才发飞书；瞬时抖动直接丢弃，不写记录</span>
        </el-form-item>
        <el-form-item label="告警后跟踪间隔">
          <el-input-number v-model="cfg.watch_interval_minutes" :min="1" :max="30" /> 分钟
          <span class="tip">设备告警后按此间隔单独探测它，一旦恢复立刻发「已恢复」，不用等下一轮定时巡检</span>
        </el-form-item>
        <el-form-item label="重复告警冷却">
          <el-input-number v-model="cfg.cooldown_minutes" :min="1" :max="1440" /> 分钟
          <span class="tip">告警未恢复前只推送一次，不会因为到点了再发；这里是最小推送间隔，用来压住「刚恢复又抖动」的重复告警</span>
        </el-form-item>
        <el-form-item label="忽略设备规则">
          <el-input v-model="cfg.ignore_rules" type="textarea" :rows="3" style="width: 420px"
            placeholder="每行一条：snmp:192.0.2.53（只忽略该类型）、完整IP、网段前缀或设备名关键字" />
          <span class="tip">推荐按类型写，如 snmp:192.0.2.53 —— ICMP 离线告警始终保留（最高优先级）；也可写完整IP / 192.0.2.* / 设备名关键字</span>
        </el-form-item>

        <el-divider content-position="left">通知渠道</el-divider>
        <el-form-item label="首页横幅">
          <el-switch v-model="cfg.homepage_enabled" active-text="开启" />
          <span class="tip">未恢复告警显示在系统首页</span>
        </el-form-item>
        <el-form-item label="飞书机器人">
          <el-switch v-model="cfg.feishu_enabled" active-text="开启" />
          <span class="tip">飞书群自定义机器人 Webhook（群设置 → 群机器人 → 添加）</span>
        </el-form-item>
        <el-form-item v-if="cfg.feishu_enabled" label="Webhook 地址">
          <el-input v-model="cfg.feishu_webhook" placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/xxx" />
        </el-form-item>
        <el-form-item label="邮件告警">
          <el-switch v-model="cfg.email_enabled" active-text="开启" />
          <span class="tip">通过 SMTP 发送告警邮件</span>
        </el-form-item>
        <template v-if="cfg.email_enabled">
          <el-form-item label="SMTP 服务器">
            <el-input v-model="cfg.email_host" placeholder="如 smtp.exmail.qq.com" style="width: 320px" />
            <el-input-number v-model="cfg.email_port" :min="1" :max="65535" class="port" />
            <el-checkbox v-model="cfg.email_use_ssl">SSL(465)</el-checkbox>
          </el-form-item>
          <el-form-item label="发件账号">
            <el-input v-model="cfg.email_user" placeholder="发件邮箱地址" style="width: 320px" />
          </el-form-item>
          <el-form-item label="发件密码/授权码">
            <el-input v-model="cfg.email_password" type="password" show-password
              :placeholder="cfg.has_password ? '已配置，留空或保持******表示不修改' : 'SMTP 授权码'" style="width: 320px" />
          </el-form-item>
          <el-form-item label="收件人">
            <el-input v-model="cfg.email_recipients" placeholder="多个收件人用英文逗号分隔" />
          </el-form-item>
        </template>
      </el-form>
    </el-card>

    <pro-table
      ref="recordTableRef"
      :key="recordFilterKey"
      resource="alert_record"
      title="告警记录"
      :columns="alertColumns"
      :search-fields="[{ prop: 'source_ip', label: '设备IP' }, { prop: 'asset_name', label: '设备' }]"
      readonly
      :importable="false"
      :default-query="recordQuery"
      :action-width-prop="200"
      :extra-actions="recordActions"
    >
      <template #row-actions="{ row, reload }">
        <el-button v-if="!row.resolved" link type="success" @click="resolveRow(row, reload)">标记恢复</el-button>
        <el-button v-if="!row.resolved" link type="warning" @click="ignoreRow(row, reload)">忽略此类</el-button>
      </template>
    </pro-table>
  </div>
</template>

<script setup>
/** 告警通知页：渠道配置（飞书/邮件/首页横幅）+ 告警记录列表。 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import ProTable from '@/components/ProTable/index.vue'
import { crud } from '@/api'

const cfgApi = crud('alert_config')
const recordApi = crud('alert_record')

const loadingCfg = ref(false)
const saving = ref(false)
const testing = ref('')
const unresolved = ref(0)
const recordTableRef = ref()

const cfg = reactive({
  offline_enabled: true,
  threshold_enabled: true,
  verify_before_send: true,
  watch_interval_minutes: 2,
  cooldown_minutes: 30,
  ignore_rules: '',
  homepage_enabled: true,
  feishu_enabled: false,
  feishu_webhook: '',
  email_enabled: false,
  email_host: '',
  email_port: 465,
  email_user: '',
  email_password: '',
  email_use_ssl: true,
  email_recipients: '',
  has_password: false
})

// 工具条动作：批量恢复 / 清空记录（ProTable 的 extraActions 由本页自己提供 handler）
const recordActions = [
  {
    label: '批量恢复', type: 'success', needSelection: true,
    handler: async (selection, reload) => {
      if (!selection.length) return
      await ElMessageBox.confirm(`确定将选中的 ${selection.length} 条告警标记为已恢复吗？`, '提示', { type: 'warning' })
      const data = await recordApi.action('resolve', { ids: selection.map((row) => row.id) }, 'put')
      ElMessage.success(`已恢复 ${data?.count ?? selection.length} 条`)
      reload()
      loadUnresolved()
    }
  },
  {
    label: '忽略选中告警类型', type: 'warning', needSelection: true,
    handler: async (selection, reload) => {
      await ElMessageBox.confirm(
        `确定忽略选中的 ${selection.length} 条告警类型吗？只忽略这些告警类型（如 SNMP），ICMP 离线告警照常保留。`,
        '提示', { type: 'warning' })
      const data = await recordApi.action('ignore', { ids: selection.map((row) => row.id) }, 'put')
      ElMessage.success(data?.msg || '已加入忽略列表')
      loadConfig()
      reload()
      loadUnresolved()
    }
  },
  {
    label: '恢复全部', type: 'success',
    handler: async (_selection, reload) => {
      await ElMessageBox.confirm('确定把全部「未恢复」告警一次性标记为已恢复吗？', '提示', { type: 'warning' })
      const data = await recordApi.action('resolve', { scope: 'all' }, 'put')
      ElMessage.success(`已恢复 ${data?.count ?? 0} 条`)
      reload()
      loadUnresolved()
    }
  },
  {
    label: '清空已恢复', type: 'info',
    handler: async (_selection, reload) => {
      await ElMessageBox.confirm('确定清空所有「已恢复」的告警记录吗？未恢复的不受影响。', '提示', { type: 'warning' })
      const data = await recordApi.action('clear', { scope: 'resolved' })
      ElMessage.success(`已清空 ${data?.count ?? 0} 条`)
      reload()
      loadUnresolved()
    }
  },
  {
    label: '清空未恢复', type: 'warning',
    handler: async (_selection, reload) => {
      await ElMessageBox.confirm('确定清空全部「未恢复」告警记录吗？此操作不可恢复。', '警告', { type: 'error' })
      const data = await recordApi.action('clear', { scope: 'unresolved' })
      ElMessage.success(`已清空 ${data?.count ?? 0} 条`)
      reload()
      loadUnresolved()
    }
  },
  {
    label: '清空全部', type: 'danger',
    handler: async (_selection, reload) => {
      await ElMessageBox.confirm('确定清空全部告警记录（含未恢复）吗？此操作不可恢复。', '警告', { type: 'error' })
      const data = await recordApi.action('clear', { scope: 'all' })
      ElMessage.success(`已清空 ${data?.count ?? 0} 条`)
      reload()
      loadUnresolved()
    }
  }
]

const alertColumns = [
  { prop: 'time', label: '告警时间', minWidth: 165 },
  { prop: 'kind_display', label: '类型', width: 110 },
  { prop: 'level', label: '级别', type: 'tag', width: 90 },
  { prop: 'source_ip', label: '设备IP', minWidth: 130 },
  { prop: 'asset_name', label: '设备', minWidth: 140 },
  { prop: 'title', label: '告警内容', minWidth: 240 },
  { prop: 'channels', label: '通知渠道', minWidth: 170 },
  { prop: 'resolved', label: '恢复状态', type: 'tag', width: 100, align: 'center',
    tagType: (row) => (row.resolved ? 'success' : 'danger'),
    formatter: (row) => (row.resolved ? '已恢复' : '未恢复') }
]

async function loadConfig() {
  loadingCfg.value = true
  try {
    // 统一请求层已经把 { code, msg, data } 拆掉了，这里拿到的是配置对象本身
    const row = await cfgApi.list()
    if (!row || typeof row !== 'object') return
    Object.keys(cfg).forEach((key) => {
      if (row[key] !== undefined && row[key] !== null) cfg[key] = row[key]
    })
    cfg.has_password = Boolean(row.email_password)
    if (cfg.has_password) cfg.email_password = '******'
  } finally {
    loadingCfg.value = false
  }
}

async function loadUnresolved() {
  const data = await recordApi.list({ resolved: 'false', limit: 1 }).catch(() => null)
  unresolved.value = data?.total || 0
}

const recordQuery = ref({})
const recordFilterKey = computed(() => JSON.stringify(recordQuery.value))

function jumpUnresolved() {
  // 仅展示未恢复：通过 defaultQuery + key 重建记录表
  recordQuery.value = { resolved: 'false' }
}

async function save() {
  saving.value = true
  try {
    await cfgApi.action('set_config', { ...cfg })
    ElMessage.success('告警配置已保存')
    loadConfig()
  } finally {
    saving.value = false
  }
}

async function testChannel(channel) {
  testing.value = channel
  try {
    // 先保存当前配置再测试，保证测试用的是页面上的最新值
    await cfgApi.action('set_config', { ...cfg })
    const data = await cfgApi.action('test', { channel })
    ElMessage.success(data?.msg || '测试消息已发送')
  } finally {
    testing.value = ''
  }
}

async function resolveRow(row, reload) {
  await ElMessageBox.confirm(`确定将「${row.asset_name || row.source_ip}」的告警标记为已恢复吗？`, '提示', { type: 'warning' })
  await recordApi.action('resolve', { ids: [row.id] }, 'put')
  ElMessage.success('已标记恢复')
  reload()
  loadUnresolved()
}

async function ignoreRow(row, reload) {
  await ElMessageBox.confirm(
    `确定忽略「${row.asset_name || row.source_ip}」的「${row.kind_display || row.kind}」告警吗？其它类型（尤其 ICMP 离线）照常保留。`,
    '提示', { type: 'warning' })
  await recordApi.action('ignore', { ids: [row.id] }, 'put')
  ElMessage.success('已加入忽略列表')
  loadConfig()
  reload()
  loadUnresolved()
}

onMounted(() => {
  loadConfig()
  loadUnresolved()
})
</script>

<style scoped>
.page { height: calc(100vh - 88px); display: flex; flex-direction: column; gap: 10px; overflow: auto; }
.banner { flex: 0 0 auto; }
.banner-text b { font-size: 15px; }
.settings-card { flex: 0 0 auto; }
.card-head { display: flex; align-items: center; justify-content: space-between; }
.cfg-form { max-width: 780px; }
.cfg-form .tip { margin-left: 12px; font-size: 12px; color: #94a3b8; }
.cfg-form :deep(.el-divider--horizontal) { margin: 18px 0 14px; }
.port { margin-left: 10px; }
.page :deep(.pro-table) { flex: 1 1 auto; min-height: 320px; }
</style>

<template>
  <el-dialog
    v-model="visible"
    title="批量创建域账号"
    width="880px"
    top="5vh"
    :close-on-click-modal="false"
    destroy-on-close
  >
    <template v-if="!result">
      <el-form label-position="top" class="batch-form">
        <div class="batch-grid">
          <el-form-item label="供应商OU" required>
            <el-select
              v-model="form.company"
              filterable
              placeholder="选择要建号的供应商 OU"
              style="width: 100%"
              @change="onCompanyChange"
            >
              <el-option
                v-for="item in supplierOptions"
                :key="item.name"
                :label="item.name"
                :value="item.name"
              />
            </el-select>
          </el-form-item>

          <el-form-item label="安全组">
            <el-select
              v-model="form.securityGroups"
              multiple
              filterable
              :reserve-keyword="false"
              clearable
              :disabled="!form.company"
              :placeholder="form.company ? '留空＝该供应商默认 VPN 组' : '先选供应商OU'"
              style="width: 100%"
            >
              <el-option v-for="name in groupOptions" :key="name" :label="name" :value="name" />
            </el-select>
          </el-form-item>

          <el-form-item label="有效期">
            <div class="expire-row">
              <el-select
                v-model="form.months"
                clearable
                placeholder="永久"
                style="width: 120px"
                @change="form.expire = ''"
              >
                <el-option label="3 个月" :value="3" />
                <el-option label="6 个月" :value="6" />
                <el-option label="1 年" :value="12" />
                <el-option label="2 年" :value="24" />
              </el-select>
              <el-date-picker
                v-model="form.expire"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="或指定到期日"
                style="flex: 1"
                @change="form.months = null"
              />
            </div>
          </el-form-item>

          <el-form-item label="对接人">
            <el-input v-model="form.partner" placeholder="选填，会记到每条记录上" />
          </el-form-item>
        </div>

        <el-form-item>
          <template #label>
            <span>名单</span>
            <span class="label-tip">每行一条：姓名 手机号（可加第三列指定账号；账号留空＝手机号；账号已存在时自动重置密码、解锁并按本次有效期续期）</span>
          </template>
          <el-input
            v-model="form.rowsText"
            type="textarea"
            :rows="9"
            placeholder="张三 138****8000&#10;李四 139****9000 vpn_lisi"
          />
        </el-form-item>

        <div class="parse-bar">
          <span>识别到 <b>{{ parsed.length }}</b> 条</span>
          <span v-if="duplicates.length" class="warn">
            名单内账号重复：{{ duplicates.join('、') }}
          </span>
          <span v-if="missing.length" class="warn">
            {{ missing.length }} 行没识别到手机号，已忽略（如「{{ missing[0] }}」）
          </span>
          <span v-if="invalid.length" class="warn">{{ invalid.length }} 行手机号格式存疑</span>
        </div>

        <el-table v-if="parsed.length" :data="parsed" size="small" max-height="220" border>
          <el-table-column type="index" label="#" width="48" align="center" />
          <el-table-column prop="name" label="姓名" width="150" />
          <el-table-column prop="mobile" label="手机号" width="170" />
          <el-table-column prop="account" label="账号" min-width="180" />
        </el-table>
      </el-form>
    </template>

    <template v-else>
      <div class="result-head">
        <span>成功 <b class="ok">{{ result.created }}</b> 个</span>
        <span v-if="result.reused" class="reuse">
          其中 <b>{{ result.reused }}</b> 个账号原本已存在，已重置密码、解锁并同步到期日
        </span>
        <span v-if="result.failed">失败 <b class="fail">{{ result.failed }}</b> 个</span>
        <span v-if="result.errors && result.errors.length" class="result-more">
          {{ result.errors.length }} 行被跳过或创建失败，明细见下表
        </span>
      </div>
      <el-table :data="result.items" size="small" border max-height="380">
        <el-table-column prop="name" label="姓名" width="110" />
        <el-table-column prop="account" label="账号" width="150" />
        <el-table-column prop="password" label="初始密码" width="170" />
        <el-table-column label="结果" min-width="240">
          <template #default="{ row }">
            <el-tag v-if="!row.success" type="danger" size="small">失败</el-tag>
            <el-tag v-else-if="row.reused" type="warning" size="small">已存在·已重置</el-tag>
            <el-tag v-else type="success" size="small">已创建</el-tag>
            <span v-if="!row.success" class="err-text">{{ row.message }}</span>
            <span v-else-if="row.reused" class="reuse-text">{{ row.message }}</span>
          </template>
        </el-table-column>
      </el-table>
      <p class="tip">
        密码已明文保存在「账号创建」记录里，可在列表查看、筛选和导出；
        「复制姓名/账号/密码」只复制创建成功的账号（表格形式，可直接粘到 Excel）。
        失败的记录也在列表里，修正后可用行内「提交建号」重试。
      </p>
    </template>

    <template #footer>
      <template v-if="!result">
        <el-button @click="visible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="saving"
          :disabled="!parsed.length || !form.company"
          @click="submit"
        >
          创建 {{ parsed.length }} 个账号
        </el-button>
      </template>
      <template v-else>
        <el-button type="primary" plain @click="copyResult">
          复制姓名/账号/密码{{ result.created ? `（${result.created}）` : '' }}
        </el-button>
        <el-button @click="downloadResult">下载 CSV</el-button>
        <el-button @click="visible = false">完成</el-button>
      </template>
    </template>
  </el-dialog>
</template>

<script setup>
/**
 * 批量建号：统一选 OU / 安全组 / 有效期，按「姓名 手机号」名单逐个到域控创建。
 *
 * 账号规则：第三列指定优先，否则直接用手机号（和单条表单「留空则用手机号」一致）。
 * 不依赖拼音库，避免为了建号在服务器上多装一个运行时依赖。
 */
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { crud } from '@/api'
import { copyText, toTableText } from '@/utils/clipboard'

const props = defineProps({ modelValue: { type: Boolean, default: false } })
const emit = defineEmits(['update:modelValue', 'done'])

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value)
})

const supplierApi = crud('supplier')
const accountApi = crud('aduser_create')

const suppliers = ref([])
const saving = ref(false)
const result = ref(null)
const form = reactive({
  company: '',
  securityGroups: [],
  months: null,
  expire: '',
  partner: '',
  rowsText: ''
})

const supplierOptions = computed(() => {
  const seen = new Set()
  const options = []
  suppliers.value.forEach((item) => {
    if (!item.name || !item.distinguishedName || seen.has(item.name)) return
    seen.add(item.name)
    options.push(item)
  })
  return options
})

// 安全组：本 OU 的组排前面（通常就是默认组），其余组跟在后面也能选
const groupOptions = computed(() => {
  const all = [...new Set(suppliers.value.map((item) => item.vpnGroup).filter(Boolean))]
  const mine = new Set(
    suppliers.value.filter((item) => item.name === form.company && item.vpnGroup)
      .map((item) => item.vpnGroup)
  )
  return [...all.filter((name) => mine.has(name)), ...all.filter((name) => !mine.has(name))]
})

watch(
  () => props.modelValue,
  async (open) => {
    if (!open) return
    result.value = null
    if (!suppliers.value.length) await loadSuppliers()
    if (!form.company && supplierOptions.value.length === 1) {
      form.company = supplierOptions.value[0].name
      onCompanyChange()
    }
  }
)

async function loadSuppliers() {
  const data = await supplierApi.list({ page: 1, limit: 3000 }).catch(() => null)
  suppliers.value = data?.data || []
}

function onCompanyChange() {
  form.securityGroups = []
}

/** 一行拆成列：优先 Tab（Excel 粘贴），其次中英文逗号/顿号，最后按空白。 */
function splitLine(line) {
  let parts = line.split(/\t+/).map((item) => item.trim()).filter(Boolean)
  if (parts.length < 2) {
    parts = line.split(/[,，;；、]+/).map((item) => item.trim()).filter(Boolean)
  }
  if (parts.length < 2) {
    parts = line.split(/\s+/).map((item) => item.trim()).filter(Boolean)
  }
  return parts
}

function parseLines() {
  const rows = []
  const missing = []
  const lines = (form.rowsText || '').split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
  lines.forEach((line) => {
    const parts = splitLine(line)
    if (!parts.length) return
    if (/^(姓名|名字|name|账号)$/i.test(parts[0])) return
    const name = parts[0]
    const mobile = parts[1] || ''
    const account = parts[2] || mobile
    if (!name && !account) return
    // 只有姓名、没有手机号也没有第三列账号：不能静默丢掉，明确提示出来
    if (!account) {
      missing.push(line)
      return
    }
    rows.push({ name: name || account, mobile, account })
  })
  return { rows, missing }
}

const parsedInfo = computed(parseLines)
const parsed = computed(() => parsedInfo.value.rows)
const missing = computed(() => parsedInfo.value.missing)

const duplicates = computed(() => {
  const seen = new Set()
  const repeated = new Set()
  parsed.value.forEach((row) => {
    if (seen.has(row.account)) repeated.add(row.account)
    seen.add(row.account)
  })
  return [...repeated]
})

const invalid = computed(() =>
  parsed.value.filter((row) => row.mobile && !/^[\d+\-\s]{5,20}$/.test(row.mobile))
)

async function submit() {
  if (!form.company) {
    ElMessage.warning('请先选择供应商OU')
    return
  }
  if (!parsed.value.length) {
    ElMessage.warning('请按「姓名 手机号」每行一条填写名单')
    return
  }
  saving.value = true
  try {
    const data = await accountApi.action(
      'batch_create',
      {
        company: form.company,
        security_group: form.securityGroups,
        expire_months: form.months || null,
        expire: form.expire || null,
        partner: form.partner || null,
        rows: parsed.value
      },
      'post',
      // 逐个到域控建号，几十个要跑一会儿，别用默认 20 秒超时
      { timeout: 300000 }
    )
    result.value = data
    // 把建成功的账号带回列表页：刷新后自动全选，方便接着「复制账号密码」
    emit('done', (data.items || []).filter((item) => item.success).map((item) => item.account))
  } finally {
    saving.value = false
  }
}

function resultRows() {
  return (result.value?.items || []).map((item) => [
    item.name || '',
    item.account || '',
    item.password || '',
    item.success ? (item.reused ? `已存在·已重置（${item.message}）` : '已创建') : `失败：${item.message || ''}`
  ])
}

/** 只复制创建成功的账号，三列（姓名/账号/密码），Tab 分隔＝粘贴到 Excel 就是表格 */
async function copyResult() {
  const rows = (result.value?.items || []).filter((item) => item.success)
  if (!rows.length) {
    ElMessage.warning('没有创建成功的账号可复制')
    return
  }
  const text = toTableText(
    ['姓名', '账号', '密码'],
    rows.map((item) => [item.name || '', item.account || '', item.password || ''])
  )
  const done = await copyText(text)
  ElMessage[done ? 'success' : 'warning'](
    done ? `已复制 ${rows.length} 条（姓名/账号/密码），可直接粘贴到 Excel` : '复制失败，请手动选择'
  )
}

function downloadResult() {
  const escape = (value) => `"${String(value ?? '').replace(/"/g, '""')}"`
  const csv = [['姓名', '账号', '初始密码', '结果'], ...resultRows()]
    .map((row) => row.map(escape).join(','))
    .join('\r\n')
  // 带 BOM，Excel 直接打开不乱码
  const blob = new Blob([`\ufeff${csv}`], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `账号创建_${new Date().toISOString().slice(0, 10)}.csv`
  link.click()
  URL.revokeObjectURL(url)
}
</script>

<style scoped>
.batch-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 18px;
}
.batch-form :deep(.el-form-item) { margin-bottom: 14px; }
.label-tip { margin-left: 8px; font-size: 12px; font-weight: 400; color: #94a3b8; }
.expire-row { display: flex; gap: 8px; width: 100%; }
.parse-bar {
  display: flex;
  align-items: center;
  gap: 18px;
  margin: 2px 0 10px;
  font-size: 13px;
  color: #475569;
}
.parse-bar b { color: #0f172a; font-size: 15px; }
.parse-bar .warn { color: #d97706; }
.result-head { display: flex; gap: 22px; margin-bottom: 12px; color: #475569; }
.result-head b { font-size: 18px; }
.result-head .ok { color: #16a34a; }
.result-head .fail { color: #dc2626; }
.result-head .reuse { color: #d97706; }
.result-head .reuse b { font-size: 16px; }
.result-more { font-size: 12px; color: #94a3b8; }
.err-text { margin-left: 8px; font-size: 12px; color: #dc2626; }
.reuse-text { margin-left: 8px; font-size: 12px; color: #d97706; }
.tip { margin: 10px 0 0; font-size: 12px; color: #94a3b8; line-height: 1.6; }
</style>

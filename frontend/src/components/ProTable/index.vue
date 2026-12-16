<template>
  <div class="pro-table" :class="{ 'compact-table': compact }">
    <!-- 搜索区 + 工具条合并为同一张白卡，左右边框天然对齐 -->
    <div class="card-top" :class="{ 'no-search': !searchFields.length }">
      <el-form v-if="searchFields.length" :inline="true" class="search-bar" @submit.prevent>
        <el-form-item v-for="field in searchFields" :key="field.prop" :label="field.label">
          <el-input
            v-if="!field.type || field.type === 'input'"
            v-model="query[field.prop]"
            :placeholder="field.placeholder || `请输入${field.label}`"
            clearable
            :style="{ width: (field.width || 180) + 'px' }"
            @keyup.enter="search"
            @clear="search"
          />
          <el-select
            v-else-if="field.type === 'select'"
            v-model="query[field.prop]"
            :placeholder="`请选择${field.label}`"
            clearable
            :style="{ width: (field.width || 180) + 'px' }"
            @change="search"
          >
            <el-option
              v-for="option in (field.options && field.options.length ? field.options : (optionCache[field.prop] || []))"
              :key="option.value"
              :label="option.label"
              :value="option.value"
            />
          </el-select>
          <el-date-picker
            v-else-if="field.type === 'daterange'"
            v-model="query[field.prop]"
            type="daterange"
            value-format="YYYY-MM-DD"
            range-separator="至"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            :shortcuts="field.shortcuts || []"
            :style="{ width: (field.width || 260) + 'px' }"
            @change="search"
          />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :icon="Search" @click="search">查询</el-button>
          <el-button :icon="Refresh" @click="reset">重置</el-button>
        </el-form-item>
      </el-form>

      <div class="toolbar">
      <div class="toolbar-left">
        <h2 v-if="showHeader" class="table-title">{{ title }}</h2>
        <el-button v-if="can('add')" type="primary" :icon="Plus" @click="openForm()">新增</el-button>
        <el-button
          v-if="can('del') && selectable"
          type="danger"
          plain
          :icon="Delete"
          :disabled="!selection.length"
          @click="removeSelected"
        >
          删除
        </el-button>
        <el-button
          v-for="action in extraActions"
          :key="action.label"
          :type="action.type || 'default'"
          :icon="action.icon"
          :disabled="action.needSelection && !selection.length"
          :loading="action.loading"
          @click="action.handler(selection, reload)"
        >
          {{ action.label }}
        </el-button>
        <slot name="toolbar" :selection="selection" :reload="reload" />
      </div>
      <div class="toolbar-right">
        <el-tooltip v-if="importable && can('import')" content="下载导入模板（含必填标记与填写说明）">
          <el-button :icon="Document" @click="downloadTemplate">模板</el-button>
        </el-tooltip>
        <el-button
          v-if="importable && can('import')"
          :icon="Upload"
          :loading="importing"
          @click="triggerImport"
        >
          导入
        </el-button>
        <el-button v-if="exportable && can('export')" :icon="Download" @click="exportData">导出</el-button>
        <el-tooltip content="刷新">
          <el-button :icon="RefreshRight" circle @click="reload" />
        </el-tooltip>
        <input ref="fileInput" type="file" accept=".xlsx" hidden @change="onFileChange" />
      </div>
    </div>
  </div>

    <!-- 表格 -->
    <el-table
      ref="elTableRef"
      v-loading="loading"
      :data="rows"
      border
      stripe
      row-key="id"
      height="100%"
      @selection-change="(val) => (selection = val)"
      @sort-change="onSortChange"
    >
      <el-table-column v-if="selectable" type="selection" :width="compact ? 40 : 46" />
      <el-table-column type="index" label="#" :width="compact ? 42 : 56" align="center" />
      <el-table-column
        v-for="column in columns"
        :key="column.prop"
        :prop="column.prop"
        :label="column.label"
        :width="column.width"
        :min-width="column.minWidth || 120"
        :sortable="column.sortable ? 'custom' : false"
        show-overflow-tooltip
      >
        <template #default="{ row }">
          <el-tag
            v-if="column.type === 'tag'"
            :type="typeof column.tagType === 'function' ? column.tagType(row) : (column.tagType || tagType(row[column.prop]))"
            :effect="column.tagEffect || 'light'"
            :size="column.tagSize || 'small'"
            class="status-tag"
          >
            {{ column.formatter
              ? column.formatter(row)
              : (row[`${column.prop}_display`] || row[column.prop] || '-') }}
          </el-tag>
          <el-link
            v-else-if="column.type === 'link' && row[column.prop]"
            :href="row[column.prop]"
            target="_blank"
            type="primary"
          >
            {{ row[column.prop] }}
          </el-link>
          <span
            v-else-if="column.formatter"
            :title="column.tooltip ? column.tooltip(row) : undefined"
          >{{ column.formatter(row) }}</span>
          <span v-else>{{ display(row, column) }}</span>
        </template>
      </el-table-column>
      <el-table-column v-if="showActionCol" label="操作" :width="actionWidth"
        class-name="action-col" fixed="right">
        <template #default="{ row }">
          <el-button v-if="can('edit') && rowPass(props.editWhen, row)" link type="primary"
            @click="openForm(row)">编辑</el-button>
          <slot name="row-actions" :row="row" :reload="reload" />
          <el-button v-if="can('del') && rowPass(props.delWhen, row)" link type="danger"
            @click="removeOne(row)">{{ props.delText }}</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="暂无数据" />
      </template>
    </el-table>

    <div class="pager">
      <div class="pager-left">
        <span>共 {{ total }} 条</span>
        <span>每页</span>
        <el-select v-model="query.limit" size="small" style="width: 132px" @change="reload">
          <el-option v-for="opt in sizeOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
        </el-select>
        <span>条</span>
      </div>
      <el-pagination
        v-model:current-page="query.page"
        :page-size="effectiveSize"
        :total="total"
        layout="prev, pager, next, jumper"
        background
        @current-change="fetch"
      />
    </div>

    <!-- 新增 / 编辑 -->
    <el-dialog
      v-model="dialogVisible"
      :title="form.id ? `编辑${title}` : `新增${title}`"
      width="800px"
      top="6vh"
      destroy-on-close
      class="form-dialog"
      @closed="resetForm"
    >
      <div class="form-note">
        <el-icon><InfoFilled /></el-icon>
        <span>带 <b>*</b> 为必填项；标注「选填」的为可选项。</span>
      </div>

      <el-form
        ref="formRef"
        :model="form"
        :rules="formRules"
        label-position="top"
        class="form-body"
      >
        <template v-for="group in formGroups" :key="group.key">
          <p v-if="group.title" class="section-title">{{ group.title }}</p>
          <div class="form-grid">
            <el-form-item
              v-for="field in group.fields"
              :key="field.prop"
              :prop="field.prop"
              :required="field.required && !(field.editOptional && form.id)"
              :class="['cell', { wide: field.wide }]"
            >
              <template #label>
                <span class="lb">{{ field.label }}</span>
                <span v-if="!field.required || (field.editOptional && form.id)" class="opt">选填</span>
              </template>

              <el-select
                v-if="field.type === 'select'"
                v-model="form[field.prop]"
                :placeholder="`请选择${field.label}`"
                :multiple="Boolean(field.multiple)"
                :allow-create="Boolean(field.allowCreate)"
                :filterable="Boolean(field.multiple || field.filterable)"
                :collapse-tags="Boolean(field.collapseTags)"
                collapse-tags-tooltip
                :reserve-keyword="false"
                clearable
                style="width: 100%"
                @change="onSelectChange(field)"
              >
                <!-- 本供应商的选项排前面并标记出来，其余选项仍然可选 -->
                <el-option
                  v-for="option in selectOptions(field)"
                  :key="option.value"
                  :label="option.label"
                  :value="option.value"
                >
                  <span>{{ option.label }}</span>
                  <span v-if="option.own" class="opt-own">本 OU</span>
                </el-option>
              </el-select>
              <el-input-number
                v-else-if="field.type === 'number'"
                v-model="form[field.prop]"
                :controls-position="'right'"
                style="width: 100%"
              />
              <el-date-picker
                v-else-if="field.type === 'date'"
                v-model="form[field.prop]"
                type="date"
                value-format="YYYY-MM-DD"
                style="width: 100%"
              />
              <!-- 有效期：快捷月数与具体到期日二选一，都留空＝永久 -->
              <div v-else-if="field.type === 'expire'" class="expire-input">
                <el-select
                  v-model="form[field.prop]"
                  clearable
                  :placeholder="form[field.dateProp] ? '不按月计算' : '永久'"
                  @change="onExpireMode(field)"
                >
                  <el-option
                    v-for="option in (field.options || [])"
                    :key="option.value"
                    :label="option.label"
                    :value="option.value"
                  />
                </el-select>
                <el-date-picker
                  v-model="form[field.dateProp]"
                  type="date"
                  value-format="YYYY-MM-DD"
                  placeholder="或指定到期日"
                  @change="onExpireDate(field)"
                />
              </div>
              <el-switch
                v-else-if="field.type === 'switch'"
                v-model="form[field.prop]"
                :active-value="field.activeValue ?? true"
                :inactive-value="field.inactiveValue ?? false"
              />
              <el-input
                v-else-if="field.type === 'password'"
                v-model="form[field.prop]"
                type="password"
                show-password
                autocomplete="new-password"
                :placeholder="field.placeholder || `请输入${field.label}`"
                clearable
              />
              <el-input
                v-else
                v-model="form[field.prop]"
                :type="field.type === 'textarea' ? 'textarea' : 'text'"
                :rows="field.rows || 3"
                :maxlength="field.maxLength || undefined"
                :show-word-limit="Boolean(field.maxLength) && field.type === 'textarea'"
                :placeholder="field.placeholder || `请输入${field.label}`"
                clearable
              />
              <p v-if="field.tip" class="field-tip">{{ field.tip }}</p>
            </el-form-item>
          </div>
        </template>
      </el-form>

      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">{{ submitText }}</el-button>
      </template>
    </el-dialog>

    <!-- 建号结果：初始密码除了记录里留一份，这里也给一次，便于直接交付 -->
    <el-dialog
      v-model="secretVisible"
      :title="secret.title"
      width="520px"
      :close-on-click-modal="false"
    >
      <div class="secret-account">账号 <b>{{ secret.account }}</b></div>
      <div v-if="secret.password" class="secret-box">
        <code>{{ secret.password }}</code>
        <el-button type="primary" link @click="copySecret">复制</el-button>
      </div>
      <el-alert
        v-if="secret.message && secret.title !== '创建成功'"
        type="error"
        :closable="false"
        show-icon
        :title="secret.message"
        class="secret-error"
      />
      <p class="secret-tip">
        密码已明文保存在本条记录的「初始密码」列，关闭后仍可在列表查看或导出。
      </p>
      <template #footer>
        <el-button type="primary" @click="secretVisible = false">知道了</el-button>
      </template>
    </el-dialog>

    <!-- 导入结果：逐行错误全量展示（可滚动），同时已写入操作日志备查 -->
    <el-dialog v-model="importResult.visible" title="导入结果" width="720px">
      <div class="import-summary">
        <span>成功 <b class="ok">{{ importResult.count }}</b> 条</span>
        <span>失败/跳过 <b class="fail">{{ importResult.errors.length }}</b> 条</span>
      </div>
      <el-scrollbar max-height="360px">
        <ol class="import-errors">
          <li v-for="(item, index) in importResult.errors" :key="index">{{ item }}</li>
        </ol>
      </el-scrollbar>
      <p class="import-tip">
        以上明细已完整写入「系统设置 → 操作日志」的「错误详情」列，可随时回溯。
      </p>
      <template #footer>
        <el-button type="primary" @click="importResult.visible = false">知道了</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, useSlots, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Delete, Document, Download, InfoFilled, Plus, Refresh, RefreshRight, Search, Upload
} from '@element-plus/icons-vue'
import { useRoute } from 'vue-router'
import { crud } from '@/api'
import { hasPerm } from '@/utils/permission'

const props = defineProps({
  resource: { type: String, required: true },
  title: { type: String, default: '数据' },
  showHeader: { type: Boolean, default: true },
  columns: { type: Array, default: () => [] },
  searchFields: { type: Array, default: () => [] },
  formFields: { type: Array, default: () => [] },
  rules: { type: Object, default: () => ({}) },
  selectable: { type: Boolean, default: true },
  exportable: { type: Boolean, default: true },
  importable: { type: Boolean, default: false },
  readonly: { type: Boolean, default: false },
  permPrefix: { type: String, default: '' },
  extraActions: { type: Array, default: () => [] },
  defaultQuery: { type: Object, default: () => ({}) },
  // 自动刷新间隔（秒）：0=不刷新。静默刷新不显示 loading，不打断勾选/编辑
  autoRefresh: { type: Number, default: 0 },
  // 操作列宽度：行内按钮多时由页面传大一点（默认 150）
  actionWidthProp: { type: Number, default: 0 },
  // 表单提交按钮文案：账号创建这类「提交即执行」的模块写清动作
  submitText: { type: String, default: '确定' },
  // 行内「编辑/删除」的显示条件：已落地的记录（如已建号）不再让改数据
  editWhen: { type: Function, default: null },
  delWhen: { type: Function, default: null },
  // 删除按钮文案与确认文案：区分「删记录」和「删业务数据」
  delText: { type: String, default: '删除' },
  delConfirm: { type: Function, default: null },
  // 紧凑模式：缩小单元格左右间距与字号，列多时一屏放得下
  compact: { type: Boolean, default: false }
})

const api = computed(() => crud(props.resource))
const prefix = computed(() => props.permPrefix || props.resource)
// 只读模块且没有自定义行按钮时，隐藏整列"操作"（空列没意义）
const slots = useSlots()
const showActionCol = computed(() => !props.readonly || !!slots['row-actions'])
const can = (action) => {
  if (props.readonly && ['add', 'edit', 'del', 'import'].includes(action)) return false
  return hasPerm(`${prefix.value}:${action}`)
}

/** 行内按钮的显示条件：没配 when 就一律显示 */
function rowPass(when, row) {
  if (typeof when !== 'function') return true
  try {
    return Boolean(when(row))
  } catch (error) {
    return true
  }
}

const loading = ref(false)
const saving = ref(false)
const importing = ref(false)
// 导入结果弹窗：错误明细一次性全给出来（以前只弹前 8 行，后面还有多少全靠猜）
const importResult = reactive({ visible: false, count: 0, errors: [] })
const rows = ref([])
const total = ref(0)
const selection = ref([])
const optionCache = reactive({})
const schema = ref([])
const fileInput = ref(null)
const elTableRef = ref(null)

const route = useRoute()
const query = reactive({ page: 1, limit: 20, ordering: '', ...props.defaultQuery })

/** 支持从首页卡片等入口带查询参数跳转，如 ?online=online&asset_state=in_use */
function applyRouteQuery() {
  for (const [key, value] of Object.entries(route.query || {})) {
    if (['page', 'limit', 'ordering'].includes(key) || value === undefined || value === null) continue
    query[key] = Array.isArray(value) ? value[0] : value
  }
}
const form = reactive({})
const dialogVisible = ref(false)
const formRef = ref()
// 建号结果：账号 + 明文密码（后端返回才弹，其他资源不受影响）
const secretVisible = ref(false)
const secret = reactive({ title: '创建成功', account: '', password: '', message: '' })

// 有效期两种填法互斥：选了月数就清掉具体日期，选了日期就清掉月数，
// 都留空＝永久。清空下拉也清日期，避免"永久"却还留着旧到期日。
function onExpireMode(field) {
  if (field.dateProp) form[field.dateProp] = null
}

function onExpireDate(field) {
  if (form[field.dateProp]) form[field.prop] = null
}

/**
 * 表单字段 = 配置（排布/标签/自定义下拉） + 后端 schema（必填/类型/长度/默认值）。
 * 配置只管"长什么样、放哪一栏"，必填与否一律以后端为准，避免前后端各写一份。
 */
const editableFields = computed(() => {
  if (props.readonly) return []
  const meta = Object.fromEntries(schema.value.map((item) => [item.name, item]))
  const base = props.formFields.length
    ? props.formFields
    : schema.value
        .filter((item) => item.type !== 'switch' || item.name !== 'is_superuser')
        .map((item) => ({ prop: item.name, label: item.label }))

  return base
    .filter((field) => !field.hidden)
    .map((field) => {
      const info = meta[field.prop] || {}
      const related = info.related && info.related.resource
        ? { resource: info.related.resource, labelKey: info.related.label_field, params: {} }
        : undefined
      return {
        ...info,
        ...field,
        required: field.required !== undefined ? field.required : Boolean(info.required),
        type: field.type || info.type || 'input',
        options: field.options || info.options || [],
        optionsFrom: field.optionsFrom || related,
        multiple: field.multiple || info.related?.multiple || false,
        maxLength: field.maxLength || info.max_length || undefined,
        default: field.default !== undefined ? field.default : info.default,
        tip: field.tip || info.help_text || '',
        wide: field.wide || (field.type || info.type) === 'textarea'
      }
    })
})

/** 按 section 分组；没有 section 的归到第一组 */
const formGroups = computed(() => {
  const groups = []
  for (const field of editableFields.value) {
    const title = field.section || ''
    let group = groups.find((item) => item.title === title)
    if (!group) {
      group = { key: title || 'default', title, fields: [] }
      groups.push(group)
    }
    group.fields.push(field)
  }
  return groups
})

/** 必填规则自动补齐，业务页不用每题都写一遍 */
const formRules = computed(() => {
  const rules = { ...props.rules }
  editableFields.value.forEach((field) => {
    // 编辑已有记录时，editOptional 字段（如用户密码）不必重新填写
    const required = field.required && !(field.editOptional && form.id)
    if (required && !rules[field.prop]) {
      rules[field.prop] = [{
        required: true,
        message: `${field.type === 'select' ? '请选择' : '请填写'}${field.label}`,
        trigger: ['select', 'switch'].includes(field.type) ? 'change' : 'blur'
      }]
    }
  })
  return rules
})

const actionWidth = computed(() => props.actionWidthProp || 150)

/** 每页条数：-1 = 全部（后端按 limit<=0 处理）；数据量不大时一屏看完更实用 */
const sizeOptions = computed(() => {
  const options = [20, 50, 100, 200, 500].map((value) => ({ value, label: `${value} 条` }))
  options.push({ value: -1, label: total.value ? `全部（${total.value} 条）` : '全部' })
  return options
})

const effectiveSize = computed(() => (query.limit > 0 ? query.limit : total.value || 1))

/**
 * 下拉选项：静态 options 优先，否则用关联表缓存
 * （如安全组的选项来自「供应商管理」同步出来的 VPN 组）。
 * filterBy 表示这个字段依赖另一个字段（如安全组依赖供应商 OU）：
 * 依赖项已选时，本 OU 的选项排到最前面并打上「本 OU」标记，
 * 其余选项照样列在后面——既不挡着搜别的组，也不至于一眼找不到自己的组。
 */
function selectOptions(field) {
  const list = field.options && field.options.length
    ? field.options
    : (optionCache[field.prop] || [])
  const rule = field.filterBy
  if (!rule || !form[rule.prop]) return list
  const current = form[rule.prop]
  const isOwn = (option) => {
    const metas = Array.isArray(option.meta) ? option.meta : [option.meta]
    return metas.some((meta) => meta && meta[rule.key] === current)
  }
  const marked = list.map((option) => ({ ...option, own: isOwn(option) }))
  return [...marked.filter((option) => option.own), ...marked.filter((option) => !option.own)]
}

/** 依赖字段变化时清掉已经选过的旧选项，避免把组加到别的 OU 上 */
function onSelectChange(field) {
  if (!field.clearOn) return
  field.clearOn.forEach((prop) => {
    form[prop] = Array.isArray(form[prop]) ? [] : null
  })
}

function display(row, column) {
  const value = row[column.prop]
  if (value === null || value === undefined || value === '') return '-'
  if (column.type === 'datetime' && typeof value === 'string') return value.replace('T', ' ').slice(0, 19)
  return value
}

function tagType(value) {
  const text = String(value ?? '')
  // 英文代码与中文文案都能命中：online/offline 常直接来自 choices 代码。
  // 危险词先判——「不正常」包含「正常」，先判成功词会误标绿色
  if (text === 'offline' || ['不正常', '异常', '离线', '禁用', '锁定', '失败', '不可达', '0'].some((key) => text.includes(key))) return 'danger'
  if (text === 'online' || ['正常', '在线', '启用', '已创建', '成功', '1'].some((key) => text.includes(key))) return 'success'
  if (['告警', '警告', '待处理'].some((key) => text.includes(key))) return 'warning'
  return 'info'
}

async function fetch(silent = false) {
  if (!silent) loading.value = true
  try {
    const params = { ...query }
    // 文本搜索框合并成后端 SearchFilter 的 search 参数（否则各字段单独传参后端不识别，搜索无效）；
    // 下拉筛选字段保留原样传给 filterset 精确过滤
    const searchValue = props.searchFields
      .filter((field) => !field.type || field.type === 'input')
      .map((field) => (query[field.prop] || '').trim())
      .filter(Boolean)
      .join(' ')
    if (searchValue) params.search = searchValue
    // 日期范围：拆成两个后端过滤参数（默认 xxx__gte / xxx__lte，可由字段覆盖）
    props.searchFields.forEach((field) => {
      if (field.type !== 'daterange') return
      const range = query[field.prop]
      if (Array.isArray(range) && range.length === 2 && range[0] && range[1]) {
        params[field.startParam || `${field.prop}__gte`] = range[0]
        params[field.endParam || `${field.prop}__lte`] = range[1]
      }
      delete params[field.prop]
    })
    Object.keys(params).forEach((key) => {
      if (params[key] === '' || params[key] === null) delete params[key]
    })
    // 静默刷新失败不弹提示、不打扰用户，等下一轮再试
    const data = await api.value.list(params, silent
      ? { silent: true, headers: { 'X-Silent-Refresh': '1' } }
      : {})
    const previousSelected = silent ? selection.value.map((item) => item.id) : []
    rows.value = data?.data || []
    total.value = data?.total || 0
    // 静默刷新保留用户勾选：之前只要勾着行就暂停刷新，批量备份后结果迟迟不更新
    if (previousSelected.length) {
      await nextTick()
      const table = elTableRef.value
      if (table) {
        const wanted = new Set(previousSelected.map(String))
        rows.value.forEach((row) => {
          if (wanted.has(String(row.id))) table.toggleRowSelection(row, true)
        })
      }
    }
  } catch (error) {
    if (!silent) throw error
  } finally {
    if (!silent) loading.value = false
  }
}

function reload() {
  query.page = 1
  return fetch()
}

function search() {
  query.page = 1
  fetch()
}

function reset() {
  // 重置回「默认视图」而不是清空一切：像设备管理默认只看在用设备这种
  // 业务默认值（defaultQuery）要保持住，否则点一下重置就把临停设备全放出来了
  Object.keys(query).forEach((key) => {
    if (['page', 'limit', 'ordering'].includes(key)) return
    const fallback = props.defaultQuery?.[key]
    const field = props.searchFields.find((item) => item.prop === key)
    if (field?.type === 'daterange') {
      query[key] = Array.isArray(fallback) ? [...fallback] : null
      return
    }
    query[key] = fallback === undefined || fallback === null ? '' : fallback
  })
  query.page = 1
  fetch()
}

/** 代码里切换筛选条件（如统计条点击「失败」），同步输入框并重新查询 */
function setQuery(patch = {}) {
  Object.assign(query, patch)
  query.page = 1
  return fetch()
}

function onSortChange({ prop, order }) {
  // column.orderField：列展示字段与排序字段不同名时映射
  // （如 delay 列按后端注解的数值列 delay_num 排，避免"9.9ms"按文本排错）
  const column = props.columns.find((item) => item.prop === prop)
  const field = column?.orderField || prop
  query.ordering = order ? `${order === 'ascending' ? '' : '-'}${field}` : ''
  query.page = 1
  fetch()
}

/** 一次拉schema与下拉选项，避免每个字段各发一次请求 */
async function loadMeta() {
  const [schemaData] = await Promise.all([
    api.value.formSchema().catch(() => []),
    loadOptions()
  ])
  schema.value = Array.isArray(schemaData) ? schemaData : []
  // schema 到位后再补一次：配置里没写 optionsFrom 的关联字段要靠它
  await loadOptions()
}

/** 一次性把所有 select 字段的可选项拉回来，避免每个下拉各发一次请求 */
async function loadOptions() {
  // 注意：editableFields 会把 options 规整成数组（可能为空），必须按长度判断，
  // 否则空数组是真值导致 optionsFrom 的关联下拉永远不加载
  const fields = [...props.searchFields, ...editableFields.value].filter(
    (field) => field.type === 'select' && !(field.options && field.options.length)
  )
  if (!fields.length) return

  const choiceFields = fields.filter((field) => !field.optionsFrom)
  if (choiceFields.length) {
    const data = await api.value.options().catch(() => ({}))
    choiceFields.forEach((field) => {
      optionCache[field.prop] = data?.[field.prop] || []
    })
  }

  // 关联表下拉：field.optionsFrom = { resource, labelKey, valueKey }
  const relatedFields = fields.filter((field) => field.optionsFrom?.resource)
  await Promise.all(
    relatedFields.map(async (field) => {
      const { resource, labelKey = 'name', valueKey = 'id', params = {} } = field.optionsFrom
      const data = await crud(resource).list({ page: 1, limit: 3000, ...params }).catch(() => null)
      // 关联表下拉去重 + 跳过空值：一个供应商一条记录时，按 vpnGroup 取选项会重复
      const seen = new Map()
      ;(data?.data || []).forEach((item) => {
        const value = item[valueKey]
        if (value === null || value === undefined || value === '') return
        if (seen.has(value)) {
          // 同名选项可能来自不同供应商：把原始行合并起来，供 filterBy 过滤
          const exist = seen.get(value)
          exist.meta = Array.isArray(exist.meta) ? [...exist.meta, item] : [exist.meta, item]
          return
        }
        seen.set(value, { label: item[labelKey] ?? value, value, meta: item })
      })
      optionCache[field.prop] = [...seen.values()]
    })
  )
}

function resetForm() {
  Object.keys(form).forEach((key) => delete form[key])
  formRef.value?.clearValidate()
}

function openForm(row) {
  resetForm()
  if (row) {
    Object.assign(form, row)
    // 表单字段与列表字段命名不一致时，用 field.from 做映射（如 role ← role_ids）
    editableFields.value.forEach((field) => {
      if (field.from) form[field.prop] = row[field.from]
      // 多选字段后端可能存的是逗号分隔字符串（如安全组），编辑时拆成数组回填
      if (field.multiple && typeof form[field.prop] === 'string') {
        form[field.prop] = form[field.prop]
          .split(/[,，]/)
          .map((item) => item.trim())
          .filter(Boolean)
      }
      // 有效期：已有具体到期日时只显示日期这一个口径，避免"月数和日期同时生效"的错觉
      if (field.type === 'expire' && field.dateProp && form[field.dateProp]) {
        form[field.prop] = null
      }
    })
  } else {
    // 新增：把后端声明的默认值预填（如资产类型默认「交换机」）
    editableFields.value.forEach((field) => {
      if (field.default === null || field.default === undefined) return
      if (!['select', 'switch'].includes(field.type)) return
      form[field.prop] = field.default
    })
  }
  dialogVisible.value = true
  if (editableFields.value.some((field) => field.type === 'select' && !(field.options && field.options.length))) {
    loadOptions()
  }
}

async function submit() {
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    let data
    if (form.id) {
      data = await api.value.update(form.id, { ...form })
      ElMessage.success('更新成功')
    } else {
      data = await api.value.create({ ...form })
      ElMessage.success('创建成功')
    }
    if (data?.password && data?.account) {
      secret.title = data.success === false ? '创建未完成' : '创建成功'
      secret.account = data.account
      secret.password = data.password
      secret.message = data.message || ''
      secretVisible.value = true
    }
    dialogVisible.value = false
    fetch()
  } finally {
    saving.value = false
  }
}

/** 复制密码：HTTPS/localhost 走 Clipboard API，HTTP 环境回退 execCommand。 */
async function copySecret() {
  const text = secret.password || ''
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text)
      ElMessage.success('密码已复制')
      return
    } catch (error) {
      // 权限被拒时继续走回退方案
    }
  }
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.top = '-1000px'
    document.body.appendChild(area)
    area.select()
    area.setSelectionRange(0, text.length)
    const done = document.execCommand('copy')
    document.body.removeChild(area)
    ElMessage[done ? 'success' : 'warning'](done ? '密码已复制' : '复制失败，请手动选中')
  } catch (error) {
    ElMessage.warning('复制失败，请手动选中')
  }
}

async function removeOne(row) {
  // 有自定义确认文案就按行的实际情况说清「删的是什么、不删什么」
  const custom = typeof props.delConfirm === 'function' ? props.delConfirm(row) : ''
  const message = custom || `确定删除「${row.name || row.device_ip || row.ip || row.id}」吗？`
  await ElMessageBox.confirm(message, '提示', {
    type: 'warning',
    dangerouslyUseHTMLString: Boolean(custom),
    confirmButtonText: '确定删除'
  })
  await api.value.remove(row.id)
  ElMessage.success('删除成功')
  fetch()
}

async function removeSelected() {
  await ElMessageBox.confirm(`确定删除选中的 ${selection.value.length} 条数据吗？`, '提示', {
    type: 'warning'
  })
  await api.value.batchDelete(selection.value.map((item) => item.id))
  ElMessage.success('删除成功')
  fetch()
}

function exportData() {
  const params = {}
  if (selection.value.length) params.ids = selection.value.map((item) => item.id).join(',')
  else Object.assign(params, query)
  api.value.exportExcel(params, `${props.title}.xlsx`)
}

function downloadTemplate() {
  api.value.downloadTemplate(`${props.title}导入模板.xlsx`)
}

function triggerImport() {
  fileInput.value?.click()
}

async function onFileChange(event) {
  const file = event.target.files?.[0]
  if (!file) return
  importing.value = true
  try {
    const data = await api.value.importExcel(file)
    if (data?.skipped) {
      // 有失败行：弹窗展示全部明细，不再截断
      importResult.count = data.count || 0
      importResult.errors = data.errors || []
      importResult.visible = true
    } else {
      ElMessage.success(`导入成功 ${data?.count ?? ''} 条`)
    }
    fetch()
  } finally {
    importing.value = false
    event.target.value = ''
  }
}

watch(() => props.resource, () => {
  reload()
  loadMeta()
})

// ---- 自动刷新：设备列表这类状态型页面定时静默取数 ----
let autoTimer = null

function stopAutoRefresh() {
  if (autoTimer) {
    window.clearInterval(autoTimer)
    autoTimer = null
  }
}

function startAutoRefresh() {
  stopAutoRefresh()
  if (!props.autoRefresh) return
  autoTimer = window.setInterval(() => {
    // 页面不可见、正在弹窗/导入/保存时不刷新；已勾选数据也照常刷新（保留勾选）
    if (document.hidden || dialogVisible.value || importing.value || saving.value) return
    fetch(true)
  }, props.autoRefresh * 1000)
}

watch(() => props.autoRefresh, startAutoRefresh)
watch(() => route.query, () => {
  applyRouteQuery()
  reload()
})
onUnmounted(stopAutoRefresh)

onMounted(async () => {
  applyRouteQuery()
  await Promise.all([fetch(), loadMeta()])
  startAutoRefresh()
})

/**
 * 按业务键（默认账号）批量勾选行：批量建号完成后自动选中刚建好的账号用。
 * 当前页上没有的记录会被忽略，返回实际勾选的数量。
 */
async function selectByKeys(keys, key = 'account') {
  const wanted = new Set(
    (keys || []).filter((item) => item !== null && item !== undefined).map(String)
  )
  if (!wanted.size) return 0
  await reload()
  await nextTick()
  const table = elTableRef.value
  if (!table) return 0
  table.clearSelection()
  let count = 0
  rows.value.forEach((row) => {
    if (wanted.has(String(row[key]))) {
      table.toggleRowSelection(row, true)
      count += 1
    }
  })
  return count
}

defineExpose({ reload, fetch, selection, selectByKeys, setQuery, query })
</script>

<style scoped>
.pro-table { display: flex; flex-direction: column; height: 100%; gap: 12px; }
/* 搜索区 + 工具条：同一张白卡，杜绝两张卡之间的灰色缝隙与边框错位 */
.card-top {
  background: #fff;
  border-radius: 6px;
  padding: 14px 20px 0;
}
.card-top.no-search { padding: 8px 20px; }
.search-bar { background: none; padding: 0; }
/* 搜索项：label 与控件垂直居中对齐（inline 表单默认 baseline 对齐会导致文字下沉） */
.search-bar :deep(.el-form-item) {
  margin-bottom: 14px;
  margin-right: 14px;
  display: inline-flex;
  align-items: center;
  vertical-align: middle;
}
.search-bar :deep(.el-form-item .el-form-item__label) {
  line-height: 32px;
  padding: 0 6px 0 0;
  margin-bottom: 0;
}
.import-summary { display: flex; gap: 24px; margin-bottom: 12px; color: #475569; }
.import-summary b { font-size: 18px; }
.import-summary .ok { color: #16a34a; }
.import-summary .fail { color: #dc2626; }
/* 建号结果：密码要能一眼看清、一键选中复制 */
.secret-account { font-size: 14px; color: #475569; margin-bottom: 10px; }
.secret-account b { color: #0f172a; margin-left: 4px; }
.secret-box {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
}
.secret-box code {
  flex: 1;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 16px;
  letter-spacing: 0.5px;
  color: #0f172a;
  word-break: break-all;
  user-select: all;
}
.secret-tip { margin: 10px 0 0; font-size: 12px; color: #94a3b8; line-height: 1.6; }
.secret-error { margin-top: 12px; }
.import-errors {
  margin: 0;
  padding: 12px 16px 12px 32px;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 6px;
  color: #991b1b;
  font-size: 13px;
  line-height: 1.9;
}
.import-tip { margin: 12px 0 0; color: #94a3b8; font-size: 12px; }
/* 状态标签加粗放大：在线/离线/类型一眼可辨 */
.status-tag { font-weight: 600; }
/* 操作列：多个行内按钮强制同一行左对齐，避免按钮多时被挤成两行、第二个缩进 */
:deep(.el-table .action-col .cell) {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  flex-wrap: nowrap;
  gap: 10px;
  white-space: nowrap;
}
:deep(.el-table .action-col .cell .el-button.is-link) {
  margin: 0;
  padding: 4px 0;
  white-space: nowrap;
}
:deep(.status-tag.el-tag--large) { font-size: 13px; padding: 0 14px; height: 28px; }
.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  background: none;
  border-radius: 0;
  padding: 10px 0 12px;
}
.card-top:not(.no-search) .toolbar { border-top: 1px solid #f1f5f9; }
.card-top.no-search .toolbar { padding: 4px 0; }
.toolbar-left, .toolbar-right { display: flex; gap: 8px; align-items: center; }
.toolbar-left .table-title { margin: 0 10px 0 0; font-size: 16px; font-weight: 600; color: #1e293b; }
.pager { display: flex; justify-content: space-between; align-items: center; padding-bottom: 4px; }
.pager-left { display: flex; align-items: center; gap: 8px; font-size: 13px; color: #64748b; }
:deep(.el-table) { border-radius: 6px; }
/* 紧凑表格：账号管理等列很多的页面用，略收间距但保持字号和留白舒适 */
.pro-table.compact-table :deep(.el-table .cell) { padding: 0 8px; font-size: 13px; }
.pro-table.compact-table :deep(.el-table th.el-table__cell .cell) { font-weight: 600; }
.pro-table.compact-table :deep(.el-table .el-tag) { padding: 0 6px; font-size: 12px; }
.pro-table.compact-table :deep(.el-table .action-col .cell) { gap: 6px; }

/* ---- 表单弹窗 ---- */
.form-note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: -4px 0 14px;
  padding: 8px 12px;
  background: #f5f9ff;
  border: 1px solid #e6f0ff;
  border-radius: 7px;
  font-size: 12px;
  color: #64748b;
}
.form-note b { color: #ef4444; }
.form-body { max-height: 62vh; overflow-y: auto; padding-right: 4px; }
.section-title {
  margin: 8px 0 10px;
  padding-left: 8px;
  border-left: 3px solid #409eff;
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
  line-height: 1.1;
}
.section-title:not(:first-child) { margin-top: 18px; }
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 18px;
}
.form-grid .cell { margin-bottom: 14px; }
.form-grid .cell.wide { grid-column: 1 / -1; }
.lb { font-size: 13px; color: #475569; font-weight: 500; }
:deep(.el-form-item.is-required .lb) { color: #334155; }
.opt { margin-left: 6px; font-size: 11px; color: #aab6c6; background: #f6f8fb;
  border-radius: 3px; padding: 0 4px; }
.field-tip { margin: 2px 0 0; font-size: 11px; color: #94a3b8; line-height: 1.5; }
/* 下拉里给「本 OU」的选项加个小标记，不占标签位置 */
.opt-own { float: right; margin-left: 10px; font-size: 11px; color: #94a3b8; }
/* 有效期：左侧快捷月数 + 右侧具体到期日，同一行显示 */
.expire-input { display: flex; gap: 8px; width: 100%; }
.expire-input .el-select { flex: 0 0 38%; }
.expire-input .el-date-editor { flex: 1 1 auto; }
.expire-input :deep(.el-input__wrapper) { width: 100%; }
:deep(.el-form-item__label) { padding-bottom: 4px; line-height: 20px; }
:deep(.el-form-item) { margin-bottom: 14px; }

@media (max-width: 720px) {
  .form-grid { grid-template-columns: 1fr; }
}
</style>

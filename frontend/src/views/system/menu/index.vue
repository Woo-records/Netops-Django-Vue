<template>
  <div class="page-card">
    <div class="page-header">
      <h2>菜单管理</h2>
      <div>
        <el-button :icon="FolderAdd" @click="openGroupForm()">新建分组</el-button>
        <el-button type="primary" :icon="Plus" @click="openForm()">新增菜单</el-button>
      </div>
    </div>

    <el-alert
      class="sort-tip"
      type="info"
      :closable="false"
      show-icon
      title="用「排序」列的上下箭头调整同级菜单顺序，保存后左侧菜单立即生效；换分组请用「编辑」改上级菜单。"
    />

    <el-table
      v-loading="loading"
      :data="tree"
      row-key="id"
      border
      default-expand-all
      :tree-props="{ children: 'children' }"
    >
      <el-table-column prop="name" label="菜单名称" min-width="180" />
      <el-table-column prop="icon" label="图标" width="110" />
      <el-table-column prop="path" label="路由地址" min-width="180" />
      <el-table-column prop="component" label="组件" min-width="180" />
      <el-table-column label="排序" width="130" align="center">
        <template #default="{ row }">
          <div class="sort-cell">
            <span class="sort-value">{{ row.sort }}</span>
            <el-button
              link
              :icon="Top"
              :disabled="sorting || isFirst(row)"
              title="上移"
              @click="move(row, -1)"
            />
            <el-button
              link
              :icon="Bottom"
              :disabled="sorting || isLast(row)"
              title="下移"
              @click="move(row, 1)"
            />
          </div>
        </template>
      </el-table-column>
      <el-table-column label="可见" width="80" align="center">
        <template #default="{ row }">
          <el-tag :type="row.visible ? 'success' : 'info'" size="small">
            {{ row.visible ? '是' : '否' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="按钮权限" width="100" align="center">
        <template #default="{ row }">{{ row.buttons?.length || 0 }}</template>
      </el-table-column>
      <el-table-column label="操作" width="170" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openForm(row)">编辑</el-button>
          <el-button link type="danger" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="visible" :title="form.id ? '编辑菜单' : (isGroup ? '新建分组' : '新增菜单')" width="760px" destroy-on-close>
      <el-form ref="formRef" :model="form" label-width="110px">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="菜单名称" prop="name" :rules="[{ required: true, message: '必填' }]">
              <el-input v-model="form.name" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="上级菜单">
              <el-tree-select
                v-model="form.parent"
                :data="parentOptions"
                :props="{ label: 'name', value: 'id', children: 'children' }"
                check-strictly
                clearable
                style="width: 100%"
              />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="路由地址">
              <el-input v-model="form.path" placeholder="/plugins/xxx" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="前端组件">
              <el-input v-model="form.component" placeholder="system/user/index.vue" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="图标">
              <el-input v-model="form.icon" placeholder="Element Plus 图标名，如 Monitor" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="排序">
              <el-input-number v-model="form.sort" :min="1" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="是否显示">
              <el-switch v-model="form.visible" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="页面缓存">
              <el-switch v-model="form.cache" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="状态">
              <el-switch v-model="form.status" active-value="1" inactive-value="0" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-divider content-position="left">接口权限（按钮）</el-divider>
        <el-table :data="form.buttons" size="small" border>
          <el-table-column label="名称" min-width="120">
            <template #default="{ row }"><el-input v-model="row.name" size="small" /></template>
          </el-table-column>
          <el-table-column label="权限标识" min-width="160">
            <template #default="{ row }"><el-input v-model="row.value" size="small" /></template>
          </el-table-column>
          <el-table-column label="接口地址(正则)" min-width="220">
            <template #default="{ row }"><el-input v-model="row.api" size="small" /></template>
          </el-table-column>
          <el-table-column label="方法" width="110">
            <template #default="{ row }">
              <el-select v-model="row.method" size="small">
                <el-option v-for="item in methods" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </template>
          </el-table-column>
          <el-table-column width="60" align="center">
            <template #default="{ $index }">
              <el-button link type="danger" @click="form.buttons.splice($index, 1)">删</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-button class="add-btn" size="small" :icon="Plus" @click="addButton">添加一行</el-button>
      </el-form>

      <template #footer>
        <el-button @click="visible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Bottom, FolderAdd, Plus, Top } from '@element-plus/icons-vue'
import { crud, systemApi } from '@/api'
import { useUserStore } from '@/store/user'

const tree = ref([])
const loading = ref(false)
const saving = ref(false)
const sorting = ref(false)
const visible = ref(false)
const formRef = ref()
const form = reactive({ buttons: [] })
const isGroup = ref(false)
const userStore = useUserStore()

/** 把树拍平成 [(节点, 所属父级)]，用于找同级兄弟 */
const flatRows = computed(() => {
  const rows = []
  const walk = (nodes, parentId) => {
    (nodes || []).forEach((node) => {
      rows.push({ node, parentId })
      walk(node.children, node.id)
    })
  }
  walk(tree.value, null)
  return rows
})

function siblingsOf(row) {
  const hit = flatRows.value.find((item) => item.node.id === row.id)
  const parentId = hit ? hit.parentId : null
  return flatRows.value.filter((item) => item.parentId === parentId).map((item) => item.node)
}

function isFirst(row) {
  return siblingsOf(row)[0]?.id === row.id
}

function isLast(row) {
  const list = siblingsOf(row)
  return list[list.length - 1]?.id === row.id
}

/** 同级内上下移动：把整层的新顺序一次性提交，避免 sort 出现重复值 */
async function move(row, step) {
  if (sorting.value) return
  const list = siblingsOf(row)
  const index = list.findIndex((item) => item.id === row.id)
  const target = index + step
  if (index < 0 || target < 0 || target >= list.length) return
  const [moved] = list.splice(index, 1)
  list.splice(target, 0, moved)
  sorting.value = true
  try {
    await systemApi.menuResort(list.map((item, i) => ({ id: item.id, sort: i + 1 })))
    await fetch()
    // 左侧菜单取自用户态，重新拉一次即可立即生效，不用退出重登
    await userStore.loadRoutes()
    ElMessage.success('顺序已更新，左侧菜单已同步')
  } finally {
    sorting.value = false
  }
}

const methods = [
  { label: 'GET', value: 0 },
  { label: 'POST', value: 1 },
  { label: 'PUT', value: 2 },
  { label: 'DELETE', value: 3 }
]

const parentOptions = computed(() => [
  { id: null, name: '顶级菜单', children: prune(tree.value, form.id) }
])

/** 编辑时不能把自己或自己的子树作为上级 */
function prune(nodes, excludeId) {
  return (nodes || [])
    .filter((node) => node.id !== excludeId)
    .map((node) => ({ ...node, children: prune(node.children, excludeId) }))
}

async function fetch() {
  loading.value = true
  try {
    tree.value = await systemApi.menuTree()
  } finally {
    loading.value = false
  }
}

function openForm(row) {
  isGroup.value = false
  Object.keys(form).forEach((key) => delete form[key])
  if (row) {
    Object.assign(form, {
      ...row,
      parent: row.parent ?? null,
      buttons: (row.buttons || []).map((item) => ({ ...item }))
    })
  } else {
    Object.assign(form, { sort: 1, visible: true, cache: false, status: '1', buttons: [] })
  }
  visible.value = true
}

function openGroupForm() {
  Object.keys(form).forEach((key) => delete form[key])
  Object.assign(form, { sort: 10, visible: true, cache: false, status: '1', buttons: [], parent: null })
  isGroup.value = true
  visible.value = true
}

function addButton() {
  form.buttons.push({ name: '', value: '', api: '', method: 0 })
}

async function submit() {
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    const payload = {
      name: form.name,
      parent: form.parent || null,
      path: form.path,
      component: form.component || null,
      component_name: form.component_name || null,
      icon: form.icon,
      sort: form.sort || 1,
      visible: form.visible,
      cache: form.cache,
      status: form.status,
      buttons: form.buttons.filter((item) => item.name && item.value && item.api)
    }
    if (form.id) await crud('system/menu').update(form.id, payload)
    else await crud('system/menu').create(payload)
    ElMessage.success('保存成功，左侧菜单已同步')
    visible.value = false
    await fetch()
    await userStore.loadRoutes()
  } finally {
    saving.value = false
  }
}

async function remove(row) {
  await ElMessageBox.confirm(`确定删除菜单「${row.name}」及其子菜单吗？`, '提示', { type: 'warning' })
  await crud('system/menu').remove(row.id)
  ElMessage.success('删除成功')
  await fetch()
  await userStore.loadRoutes()
}

onMounted(fetch)
</script>

<style scoped>
.add-btn { margin-top: 10px; }
.sort-tip { margin-bottom: 12px; }
.sort-cell { display: flex; align-items: center; justify-content: center; gap: 2px; }
.sort-value { min-width: 24px; color: #64748b; font-variant-numeric: tabular-nums; }
</style>

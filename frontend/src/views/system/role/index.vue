<template>
  <div class="page-card">
    <div class="page-header">
      <h2>角色权限</h2>
      <el-button type="primary" :icon="Plus" @click="openForm()">新增角色</el-button>
    </div>

    <el-alert type="info" :closable="false" show-icon class="tip"
      title="授权按「分组 → 菜单 → 接口按钮」勾选，不按部门划分；部门仅作为用户组织信息。" />

    <el-table v-loading="loading" :data="rows" border stripe>
      <el-table-column prop="name" label="角色名称" min-width="140" />
      <el-table-column prop="key" label="权限标识" min-width="120" />
      <el-table-column label="已授权菜单" width="120" align="center">
        <template #default="{ row }">{{ row.menu_ids?.length || 0 }}</template>
      </el-table-column>
      <el-table-column label="已授权接口" width="120" align="center">
        <template #default="{ row }">{{ row.permission_ids?.length || 0 }}</template>
      </el-table-column>
      <el-table-column prop="user_count" label="用户数" width="90" align="center" />
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="row.status === '1' ? 'success' : 'info'" size="small">
            {{ row.status === '1' ? '启用' : '禁用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="220" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openPermission(row)">授权菜单</el-button>
          <el-button link type="primary" @click="openForm(row)">编辑</el-button>
          <el-button link type="danger" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="formVisible" :title="form.id ? '编辑角色' : '新增角色'" width="520px">
      <el-form ref="formRef" :model="form" :rules="rules" label-width="100px">
        <el-form-item label="角色名称" prop="name">
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="权限标识" prop="key">
          <el-input v-model="form.key" placeholder="如 ops / viewer" />
        </el-form-item>
        <el-form-item label="状态">
          <el-radio-group v-model="form.status">
            <el-radio value="1">启用</el-radio>
            <el-radio value="0">禁用</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.description" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="formVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">保存</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="permVisible" :title="`授权：${currentRole?.name || ''}`" size="520px">
      <div v-loading="permLoading" class="perm-body">
        <div class="perm-tools">
          <el-checkbox v-model="checkAll" @change="toggleCheckAll">全选</el-checkbox>
          <span class="perm-hint">勾选菜单＝可访问该页面；勾选接口按钮＝可调用对应写操作</span>
        </div>
        <el-tree
          ref="permTreeRef"
          :data="permTree"
          show-checkbox
          node-key="nodeKey"
          :props="{ label: 'label', children: 'children' }"
          default-expand-all
          class="perm-tree"
        />
      </div>
      <template #footer>
        <el-button @click="permVisible = false">取消</el-button>
        <el-button type="primary" :loading="permSaving" @click="savePermission">保存授权</el-button>
      </template>
    </el-drawer>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import { crud, systemApi } from '@/api'

const rows = ref([])
const loading = ref(false)
const saving = ref(false)
const formVisible = ref(false)
const formRef = ref()
const form = reactive({})

const permVisible = ref(false)
const permLoading = ref(false)
const permSaving = ref(false)
const permTree = ref([])
const permTreeRef = ref()
const currentRole = ref(null)
const checkAll = ref(false)
let allKeys = []

const rules = {
  name: [{ required: true, message: '请输入角色名称', trigger: 'blur' }],
  key: [{ required: true, message: '请输入权限标识', trigger: 'blur' }]
}

async function fetch() {
  loading.value = true
  try {
    const data = await crud('system/role').list({ page: 1, limit: 200 })
    rows.value = data?.data || []
  } finally {
    loading.value = false
  }
}

function openForm(row) {
  Object.keys(form).forEach((key) => delete form[key])
  if (row) Object.assign(form, row)
  else Object.assign(form, { status: '1' })
  formVisible.value = true
}

async function submit() {
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    if (form.id) await crud('system/role').update(form.id, { ...form })
    else await crud('system/role').create({ ...form })
    ElMessage.success('保存成功')
    formVisible.value = false
    fetch()
  } finally {
    saving.value = false
  }
}

async function remove(row) {
  await ElMessageBox.confirm(`确定删除角色「${row.name}」吗？`, '提示', { type: 'warning' })
  await crud('system/role').remove(row.id)
  ElMessage.success('删除成功')
  fetch()
}

/** 权限树：分组 → 菜单 → 接口按钮 */
async function openPermission(row) {
  currentRole.value = row
  permVisible.value = true
  permLoading.value = true
  try {
    const [tree, detail] = await Promise.all([
      systemApi.menuTree(),
      crud('system/role').detailAction(row.id, 'detail_config')
    ])
    permTree.value = buildTree(tree)
    allKeys = collectKeys(permTree.value)
    const checked = [
      ...(detail.menu_ids || []).map((id) => `m-${id}`),
      ...(detail.permission_ids || []).map((id) => `b-${id}`)
    ]
    requestAnimationFrame(() => permTreeRef.value?.setCheckedKeys(checked, false))
  } finally {
    permLoading.value = false
  }
}

function buildTree(nodes) {
  return (nodes || []).map((node) => ({
    nodeKey: `m-${node.id}`,
    label: node.component ? node.name : `${node.name}（分组）`,
    menuId: node.id,
    children: [
      ...(node.buttons || []).map((button) => ({
        nodeKey: `b-${button.id}`,
        label: `接口：${button.name}`,
        buttonId: button.id
      })),
      ...buildTree(node.children)
    ]
  }))
}

function collectKeys(nodes) {
  const keys = []
  const walk = (list) => list.forEach((node) => {
    keys.push(node.nodeKey)
    if (node.children?.length) walk(node.children)
  })
  walk(nodes)
  return keys
}

function toggleCheckAll(value) {
  permTreeRef.value?.setCheckedKeys(value ? allKeys : [], false)
}

async function savePermission() {
  const checked = permTreeRef.value.getCheckedNodes()
  const menuIds = checked.filter((node) => node.menuId).map((node) => node.menuId)
  const buttonIds = checked.filter((node) => node.buttonId).map((node) => node.buttonId)
  permSaving.value = true
  try {
    await crud('system/role').update(currentRole.value.id, {
      ...currentRole.value,
      menu: menuIds,
      permission: buttonIds
    })
    ElMessage.success('授权已保存，相关账号重新登录后生效')
    permVisible.value = false
    fetch()
  } finally {
    permSaving.value = false
  }
}

onMounted(fetch)
</script>

<style scoped>
.tip { margin-bottom: 14px; }
.perm-body { height: 100%; }
.perm-tools { display: flex; align-items: center; gap: 16px; margin-bottom: 8px; }
.perm-hint { font-size: 12px; color: #94a3b8; }
.perm-tree { border: 1px solid #f1f5f9; border-radius: 6px; padding: 8px; }
</style>

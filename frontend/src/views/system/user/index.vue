<template>
  <div class="page">
    <pro-table
      ref="tableRef"
      resource="system/user"
      perm-prefix="system:user"
      title="用户管理"
      :columns="columns"
      :search-fields="searchFields"
      :form-fields="formFields"
      :rules="rules"
    >
      <template #row-actions="{ row, reload }">
        <el-button v-if="isSuper || hasPerm('system:user:perm')" link type="primary" @click="openPerm(row)">权限</el-button>
        <el-button link type="warning" @click="resetPassword(row)">重置密码</el-button>
        <el-button link :type="row.is_active ? 'info' : 'success'" @click="toggleActive(row, reload)">
          {{ row.is_active ? '禁用' : '启用' }}
        </el-button>
      </template>
    </pro-table>

    <!-- 账号授权：角色（决定能进哪些页面）+ 个人额外权限（只加不减，用于高危动作放行） -->
    <el-drawer v-model="permVisible" :title="`授权：${permUser?.name || permUser?.username || ''}`" size="560px">
      <div v-loading="permLoading" class="perm-body">
        <el-alert type="info" :closable="false" show-icon class="perm-tip"
          title="角色决定可访问的页面；个人权限在角色之上叠加，用于单独放行高危操作（如拉黑设备、执行无线审计）。取消个人勾选不会影响角色已带的权限。" />

        <el-form label-width="86px" class="perm-form">
          <el-form-item label="所属角色">
            <el-select v-model="selectedRoles" multiple collapse-tags collapse-tags-tooltip
              placeholder="选择角色" style="width: 100%" @change="onRolesChange">
              <el-option v-for="item in roleOptions" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
          </el-form-item>
        </el-form>

        <div class="perm-tools">
          <span class="legend"><i class="dot role" />角色已授予（不可改）</span>
          <span class="legend"><i class="dot self" />个人额外授予</span>
        </div>

        <el-tree
          ref="permTreeRef"
          :data="permTree"
          show-checkbox
          node-key="nodeKey"
          :props="{ label: 'label', children: 'children', disabled: 'disabled' }"
          default-expand-all
          class="perm-tree"
        />
      </div>
      <template #footer>
        <el-button @click="permVisible = false">取消</el-button>
        <el-button type="primary" :loading="permSaving" @click="savePerm">保存授权</el-button>
      </template>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import ProTable from '@/components/ProTable/index.vue'
import { crud, systemApi } from '@/api'
import { hasPerm } from '@/utils/permission'
import { useUserStore } from '@/store/user'

const tableRef = ref()
const userStore = useUserStore()
const isSuper = computed(() => Boolean(userStore.user?.is_superuser))

const columns = [
  { prop: 'username', label: '账号', minWidth: 130 },
  { prop: 'name', label: '姓名' },
  { prop: 'mobile', label: '手机号', minWidth: 130 },
  { prop: 'email', label: '邮箱', minWidth: 180 },
  { prop: 'dept_name', label: '部门' },
  { prop: 'is_active_display', label: '状态', type: 'tag' },
  { prop: 'last_login', label: '最近登录', minWidth: 160 }
]

const searchFields = [
  { prop: 'username', label: '账号' },
  { prop: 'name', label: '姓名' },
  { prop: 'mobile', label: '手机号' }
]

const formFields = computed(() => {
  const fields = [
    { prop: 'username', label: '账号', section: '基本信息' },
    { prop: 'name', label: '姓名', section: '基本信息' },
    { prop: 'nickname', label: '昵称', section: '基本信息' },
    { prop: 'mobile', label: '手机号', section: '基本信息' },
    { prop: 'email', label: '邮箱', section: '基本信息' },
    { prop: 'dept', label: '所属部门', type: 'select', required: true, section: '组织与权限',
      optionsFrom: { resource: 'system/dept' } },
    // 角色授权只开放给超级管理员：防止有「编辑用户」按钮的普通管理员账号
    // 把自己挂到超管角色造成越权（后端同样拦截）
    ...(isSuper.value ? [{
      prop: 'role', label: '角色', type: 'select', multiple: true, required: true,
      from: 'role_ids', section: '组织与权限', optionsFrom: { resource: 'system/role' }
    }] : []),
    { prop: 'password', label: '密码', section: '安全', editOptional: true,
      tip: '新增时必填；编辑时留空表示不修改' },
    { prop: 'is_active', label: '启用', type: 'switch', section: '安全' }
  ]
  return fields
})

const rules = {
  username: [{ required: true, message: '请输入账号', trigger: 'blur' }],
  name: [{ required: true, message: '请输入姓名', trigger: 'blur' }]
}

async function resetPassword(row) {
  const { value } = await ElMessageBox.prompt(`为「${row.username}」设置新密码`, '重置密码', {
    inputType: 'password',
    inputPattern: /^.{8,}$/,
    inputErrorMessage: '密码至少 8 位'
  })
  await systemApi.resetPassword(row.id, value)
  ElMessage.success('密码已重置')
}

async function toggleActive(row, reload) {
  await systemApi.toggleActive(row.id)
  ElMessage.success('状态已更新')
  reload()
}

/* ---------------- 账号授权 ---------------- */
const permVisible = ref(false)
const permLoading = ref(false)
const permSaving = ref(false)
const permUser = ref(null)
const permTree = ref([])
const permTreeRef = ref()
const roleOptions = ref([])
const selectedRoles = ref([])
// 角色已授予的按钮 id：这些节点置灰，避免误以为"取消勾选就能收回角色权限"
const roleButtonIds = ref(new Set())

async function openPerm(row) {
  permUser.value = row
  permVisible.value = true
  permLoading.value = true
  try {
    const [tree, detail, roles] = await Promise.all([
      systemApi.menuTree(),
      crud('system/user').detail(row.id),
      crud('system/role').list({ page: 1, limit: 200 })
    ])
    roleOptions.value = roles?.data || []
    selectedRoles.value = detail.role_ids || []
    permTree.value = buildTree(tree)
    refreshRoleGrants()
    const checked = [
      ...(detail.permission_ids || []).map((id) => `b-${id}`),
      ...[...roleButtonIds.value].map((id) => `b-${id}`)
    ]
    requestAnimationFrame(() => permTreeRef.value?.setCheckedKeys(checked, false))
  } finally {
    permLoading.value = false
  }
}

/** 角色变化后重算"角色已授予"的按钮集合，并同步置灰状态 */
function refreshRoleGrants() {
  const ids = new Set()
  roleOptions.value
    .filter((item) => selectedRoles.value.includes(item.id))
    .forEach((item) => (item.permission_ids || []).forEach((id) => ids.add(id)))
  roleButtonIds.value = ids
  markDisabled(permTree.value)
}

function markDisabled(nodes) {
  nodes.forEach((node) => {
    if (node.buttonId) node.disabled = roleButtonIds.value.has(node.buttonId)
    if (node.children?.length) markDisabled(node.children)
  })
}

function onRolesChange() {
  refreshRoleGrants()
  // 角色变更后，原本由角色带出的勾选需要补上（个人勾选保持不变）
  const checked = permTreeRef.value?.getCheckedKeys() || []
  const merged = new Set([...checked, ...[...roleButtonIds.value].map((id) => `b-${id}`)])
  permTreeRef.value?.setCheckedKeys([...merged], false)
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

async function savePerm() {
  const checked = permTreeRef.value?.getCheckedNodes() || []
  // 只保存"个人额外"的按钮权限：角色已带的、以及菜单节点都不进个人授权
  const permissionIds = checked
    .filter((node) => node.buttonId && !node.disabled)
    .map((node) => node.buttonId)
  permSaving.value = true
  try {
    await systemApi.setUserPermissions(permUser.value.id, {
      role: selectedRoles.value,
      permission: permissionIds
    })
    ElMessage.success('授权已保存，该账号重新登录后生效')
    permVisible.value = false
  } finally {
    permSaving.value = false
  }
}
</script>

<style scoped>
.page { height: calc(100vh - 88px); }
.perm-body { height: 100%; }
.perm-tip { margin-bottom: 12px; }
.perm-form { margin-bottom: 4px; }
.perm-tools { display: flex; gap: 16px; margin-bottom: 8px; font-size: 12px; color: #94a3b8; }
.legend { display: inline-flex; align-items: center; gap: 6px; }
.legend .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.legend .dot.role { background: #cbd5e1; }
.legend .dot.self { background: #2563eb; }
.perm-tree { border: 1px solid #f1f5f9; border-radius: 6px; padding: 8px; max-height: calc(100vh - 320px); overflow: auto; }
</style>

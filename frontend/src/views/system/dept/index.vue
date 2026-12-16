<template>
  <div class="page-card">
    <div class="page-header">
      <h2>部门管理</h2>
      <el-button type="primary" :icon="Plus" @click="openForm()">新增部门</el-button>
    </div>

    <el-table v-loading="loading" :data="tree" row-key="id" border default-expand-all
      :tree-props="{ children: 'children' }">
      <el-table-column prop="name" label="部门名称" min-width="200" />
      <el-table-column prop="owner" label="负责人" min-width="120" />
      <el-table-column prop="phone" label="联系电话" min-width="140" />
      <el-table-column prop="sort" label="排序" width="80" align="center" />
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="row.status === '1' ? 'success' : 'info'" size="small">
            {{ row.status === '1' ? '启用' : '禁用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="160" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openForm(row)">编辑</el-button>
          <el-button link type="danger" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="visible" :title="form.id ? '编辑部门' : '新增部门'" width="520px">
      <el-form ref="formRef" :model="form" label-width="100px">
        <el-form-item label="部门名称" prop="name" :rules="[{ required: true, message: '必填' }]">
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="上级部门">
          <el-tree-select v-model="form.parent" :data="options" check-strictly clearable
            :props="{ label: 'name', value: 'id', children: 'children' }" style="width: 100%" />
        </el-form-item>
        <el-form-item label="负责人">
          <el-input v-model="form.owner" />
        </el-form-item>
        <el-form-item label="联系电话">
          <el-input v-model="form.phone" />
        </el-form-item>
        <el-form-item label="排序">
          <el-input-number v-model="form.sort" :min="1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="状态">
          <el-switch v-model="form.status" active-value="1" inactive-value="0" />
        </el-form-item>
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
import { Plus } from '@element-plus/icons-vue'
import { crud, systemApi } from '@/api'

const tree = ref([])
const loading = ref(false)
const saving = ref(false)
const visible = ref(false)
const formRef = ref()
const form = reactive({})

const options = computed(() => [
  { id: null, name: '顶级部门', children: tree.value.filter((node) => node.id !== form.id) }
])

async function fetch() {
  loading.value = true
  try {
    tree.value = await systemApi.deptTree()
  } finally {
    loading.value = false
  }
}

function openForm(row) {
  Object.keys(form).forEach((key) => delete form[key])
  if (row) Object.assign(form, { ...row, parent: row.parent ?? null })
  else Object.assign(form, { sort: 1, status: '1' })
  visible.value = true
}

async function submit() {
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    const payload = {
      name: form.name,
      parent: form.parent || null,
      owner: form.owner,
      phone: form.phone,
      sort: form.sort || 1,
      status: form.status
    }
    if (form.id) await crud('system/dept').update(form.id, payload)
    else await crud('system/dept').create(payload)
    ElMessage.success('保存成功')
    visible.value = false
    fetch()
  } finally {
    saving.value = false
  }
}

async function remove(row) {
  await ElMessageBox.confirm(`确定删除部门「${row.name}」吗？`, '提示', { type: 'warning' })
  await crud('system/dept').remove(row.id)
  ElMessage.success('删除成功')
  fetch()
}

onMounted(fetch)
</script>

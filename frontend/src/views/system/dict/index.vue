<template>
  <div class="page-card">
    <div class="page-header">
      <h2>字典管理</h2>
      <el-button type="primary" :icon="Plus" @click="openForm()">新增字典</el-button>
    </div>

    <el-table v-loading="loading" :data="rows" border stripe row-key="id">
      <el-table-column type="expand">
        <template #default="{ row }">
          <div class="items">
            <el-table :data="row.items || []" size="small" border>
              <el-table-column prop="label" label="显示名称" min-width="160" />
              <el-table-column prop="value" label="实际值" min-width="140" />
              <el-table-column prop="sort" label="排序" width="80" align="center" />
              <el-table-column label="状态" width="90">
                <template #default="{ row: item }">
                  <el-tag :type="item.status === '1' ? 'success' : 'info'" size="small">
                    {{ item.status === '1' ? '启用' : '禁用' }}
                  </el-tag>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </template>
      </el-table-column>
      <el-table-column prop="name" label="字典名称" min-width="160" />
      <el-table-column prop="code" label="字典编码" min-width="140" />
      <el-table-column prop="description" label="备注" min-width="180" />
      <el-table-column label="字典项" width="90" align="center">
        <template #default="{ row }">{{ row.items?.length || 0 }}</template>
      </el-table-column>
      <el-table-column label="操作" width="150" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openForm(row)">编辑</el-button>
          <el-button link type="danger" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="visible" :title="form.id ? '编辑字典' : '新增字典'" width="700px" destroy-on-close>
      <el-form ref="formRef" :model="form" label-width="100px">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="字典名称" prop="name" :rules="[{ required: true, message: '必填' }]">
              <el-input v-model="form.name" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="字典编码" prop="code" :rules="[{ required: true, message: '必填' }]">
              <el-input v-model="form.code" placeholder="如 device_type" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="备注">
          <el-input v-model="form.description" />
        </el-form-item>
      </el-form>

      <el-divider content-position="left">字典项</el-divider>
      <el-table :data="form.items" size="small" border>
        <el-table-column label="显示名称" min-width="150">
          <template #default="{ row }"><el-input v-model="row.label" size="small" /></template>
        </el-table-column>
        <el-table-column label="实际值" min-width="130">
          <template #default="{ row }"><el-input v-model="row.value" size="small" /></template>
        </el-table-column>
        <el-table-column label="排序" width="100">
          <template #default="{ row }">
            <el-input-number v-model="row.sort" :min="1" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="启用" width="80" align="center">
          <template #default="{ row }">
            <el-switch v-model="row.status" active-value="1" inactive-value="0" size="small" />
          </template>
        </el-table-column>
        <el-table-column width="60" align="center">
          <template #default="{ $index }">
            <el-button link type="danger" @click="form.items.splice($index, 1)">删</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-button class="add-btn" size="small" :icon="Plus"
        @click="form.items.push({ label: '', value: '', sort: 1, status: '1' })">
        添加字典项
      </el-button>

      <template #footer>
        <el-button @click="visible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import { crud } from '@/api'

const rows = ref([])
const loading = ref(false)
const saving = ref(false)
const visible = ref(false)
const formRef = ref()
const form = reactive({ items: [] })

async function fetch() {
  loading.value = true
  try {
    const data = await crud('system/dict').list({ page: 1, limit: 200 })
    rows.value = data?.data || data || []
  } finally {
    loading.value = false
  }
}

function openForm(row) {
  Object.keys(form).forEach((key) => delete form[key])
  if (row) {
    Object.assign(form, { ...row, items: (row.items || []).map((item) => ({ ...item })) })
  } else {
    Object.assign(form, { items: [] })
  }
  visible.value = true
}

async function submit() {
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    const payload = {
      name: form.name,
      code: form.code,
      description: form.description,
      status: form.status || '1',
      items: form.items.filter((item) => item.label && item.value)
    }
    if (form.id) await crud('system/dict').update(form.id, payload)
    else await crud('system/dict').create(payload)
    ElMessage.success('保存成功')
    visible.value = false
    fetch()
  } finally {
    saving.value = false
  }
}

async function remove(row) {
  await ElMessageBox.confirm(`确定删除字典「${row.name}」吗？`, '提示', { type: 'warning' })
  await crud('system/dict').remove(row.id)
  ElMessage.success('删除成功')
  fetch()
}

onMounted(fetch)
</script>

<style scoped>
.items { padding: 6px 24px 12px; }
.add-btn { margin-top: 10px; }
</style>

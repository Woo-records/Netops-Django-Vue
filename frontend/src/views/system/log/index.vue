<template>
  <div class="page">
    <el-tabs v-model="active" class="tabs" @tab-change="onTabChange">
      <el-tab-pane label="操作日志" name="operation-log" />
      <el-tab-pane label="登录日志" name="login-log" />
    </el-tabs>

    <pro-table
      v-if="active === 'operation-log'"
      resource="system/operation-log"
      perm-prefix="system:log"
      title="操作日志"
      readonly
      :selectable="false"
      :columns="logColumns"
      :search-fields="logSearch"
    />
    <pro-table
      v-else
      resource="system/login-log"
      perm-prefix="system:log"
      title="登录日志"
      readonly
      :selectable="false"
      :columns="loginColumns"
      :search-fields="loginSearch"
    />
  </div>
</template>

<script setup>
import { ref } from 'vue'
import ProTable from '@/components/ProTable/index.vue'

const active = ref('operation-log')
const logColumns = [
  { prop: 'username', label: '操作人', minWidth: 110 },
  { prop: 'module', label: '模块', minWidth: 110 },
  { prop: 'method', label: '方法', width: 80 },
  { prop: 'path', label: '请求地址', minWidth: 220 },
  { prop: 'status_code', label: '状态码', width: 80 },
  { prop: 'detail', label: '操作详情', minWidth: 320 },
  { prop: 'ip', label: 'IP', minWidth: 120 },
  { prop: 'create_datetime', label: '时间', minWidth: 160 }
]
const logSearch = [
  { prop: 'username', label: '操作人' },
  { prop: 'path', label: '请求地址' },
  { prop: 'detail', label: '操作详情' }
]
const loginColumns = [
  { prop: 'username', label: '账号', minWidth: 140 },
  { prop: 'ip', label: 'IP', minWidth: 130 },
  { prop: 'success', label: '结果', type: 'tag' },
  { prop: 'message', label: '说明', minWidth: 160 },
  { prop: 'create_datetime', label: '时间', minWidth: 160 }
]
const loginSearch = [{ prop: 'username', label: '账号' }]

function onTabChange() {
  // 切换 tab 时 ProTable 会重新挂载并自动拉取
}
</script>

<style scoped>
.page { height: calc(100vh - 88px); display: flex; flex-direction: column; }
.tabs { padding: 0 12px; background: #fff; border-radius: 6px; margin-bottom: 10px; }
</style>

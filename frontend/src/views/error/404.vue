<template>
  <div class="not-found">
    <h1>404</h1>
    <p>页面不存在，或者你没有访问权限</p>
    <el-button type="primary" @click="$router.replace('/')">返回工作台</el-button>
  </div>
</template>

<style scoped>
.not-found {
  height: 100vh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: #475569;
}
.not-found h1 { font-size: 88px; margin: 0; color: #cbd5e1; letter-spacing: 4px; }
</style>

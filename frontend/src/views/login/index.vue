<template>
  <div class="login-page">
    <div class="login-card">
      <div class="brand">
        <el-icon :size="30" color="#409eff"><Connection /></el-icon>
        <div>
          <h1>NetOps 管理平台</h1>
          <p>网络设备 · 账号 · 自动化运维</p>
        </div>
      </div>

      <el-form ref="formRef" :model="form" :rules="rules" size="large" @keyup.enter="submit">
        <el-form-item prop="username">
          <el-input v-model="form.username" :prefix-icon="User" clearable />
        </el-form-item>
        <el-form-item prop="password">
          <el-input
            v-model="form.password"
            type="password"
            :prefix-icon="Lock"
            show-password
          />
        </el-form-item>
        <el-form-item v-if="captchaEnabled" prop="captcha">
          <div class="captcha-row">
            <el-input v-model="form.captcha" placeholder="验证码" :prefix-icon="Key" clearable />
            <img
              v-if="captchaImage"
              :src="captchaImage"
              class="captcha-img"
              title="点击刷新"
              alt="验证码"
              @click="loadCaptcha"
            />
          </div>
        </el-form-item>
        <el-button type="primary" class="submit" :loading="loading" @click="submit">
          登 录
        </el-button>
      </el-form>

      <p class="tip">© {{ year }} 网络运维平台 · 账号问题请联系系统管理员</p>
    </div>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Key, Lock, User } from '@element-plus/icons-vue'
import { authApi } from '@/api'
import { useUserStore } from '@/store/user'
import { resetDynamicRoutes } from '@/router'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()

const formRef = ref()
const loading = ref(false)
const captchaEnabled = ref(false)
const captchaImage = ref('')

const form = reactive({ username: '', password: '', captcha: '', captchaKey: '' })
const year = new Date().getFullYear()

const rules = {
  username: [{ required: true, message: '请输入账号', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
  captcha: [{ required: true, message: '请输入验证码', trigger: 'blur' }]
}

async function loadCaptcha() {
  const data = await authApi.captcha()
  captchaEnabled.value = Boolean(data?.enabled)
  captchaImage.value = data?.image || ''
  form.captchaKey = data?.key || ''
  form.captcha = ''
}

async function submit() {
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  loading.value = true
  try {
    resetDynamicRoutes()
    await userStore.login({ ...form })
    ElMessage.success('登录成功')
    const redirect = route.query.redirect || '/'
    await router.replace(redirect)
  } catch (error) {
    if (captchaEnabled.value) loadCaptcha()
  } finally {
    loading.value = false
  }
}

onMounted(loadCaptcha)
</script>

<style scoped>
.login-page {
  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: radial-gradient(circle at 20% 20%, #1e3a8a 0%, #0f172a 55%, #020617 100%);
}
.login-card {
  width: 380px;
  padding: 36px 34px 26px;
  background: #fff;
  border-radius: 14px;
  box-shadow: 0 20px 60px rgba(2, 6, 23, 0.45);
}
.brand { display: flex; gap: 12px; align-items: center; margin-bottom: 26px; }
.brand h1 { font-size: 20px; margin: 0; color: #0f172a; }
.brand p { margin: 4px 0 0; font-size: 12px; color: #94a3b8; }
.captcha-row { display: flex; gap: 10px; width: 100%; }
.captcha-img {
  width: 110px;
  height: 40px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  cursor: pointer;
  flex-shrink: 0;
}
.submit { width: 100%; margin-top: 4px; }
.tip { margin: 18px 0 0; font-size: 12px; color: #94a3b8; text-align: center; }
</style>

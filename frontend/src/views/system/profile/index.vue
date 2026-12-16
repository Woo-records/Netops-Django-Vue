<template>
  <div class="page-card profile">
    <el-row :gutter="24">
      <el-col :md="10" :xs="24">
        <div class="profile-head">
          <el-avatar :size="64">{{ userStore.displayName.slice(0, 1) }}</el-avatar>
          <div>
            <h2>{{ userStore.displayName }}</h2>
            <p>{{ userStore.user?.username }} · {{ userStore.roles.join(' / ') || '未分配角色' }}</p>
          </div>
        </div>

        <el-form :model="form" label-width="90px" class="mt">
          <el-form-item label="姓名">
            <el-input v-model="form.name" />
          </el-form-item>
          <el-form-item label="昵称">
            <el-input v-model="form.nickname" />
          </el-form-item>
          <el-form-item label="手机号">
            <el-input v-model="form.mobile" />
          </el-form-item>
          <el-form-item label="邮箱">
            <el-input v-model="form.email" />
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="saving" @click="saveProfile">保存资料</el-button>
          </el-form-item>
        </el-form>
      </el-col>

      <el-col :md="14" :xs="24">
        <h3 class="section">修改密码</h3>
        <el-form ref="pwdRef" :model="pwd" :rules="pwdRules" label-width="100px">
          <el-form-item label="原密码" prop="old_password">
            <el-input v-model="pwd.old_password" type="password" show-password />
          </el-form-item>
          <el-form-item label="新密码" prop="new_password">
            <el-input v-model="pwd.new_password" type="password" show-password />
          </el-form-item>
          <el-form-item label="确认新密码" prop="confirm">
            <el-input v-model="pwd.confirm" type="password" show-password />
          </el-form-item>
          <el-form-item>
            <el-button type="warning" :loading="changing" @click="changePassword">修改密码</el-button>
          </el-form-item>
        </el-form>

        <el-alert type="info" :closable="false" show-icon class="mt"
          title="修改密码后所有设备上的登录都会失效，需要用新密码重新登录。" />
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { authApi } from '@/api'
import { useUserStore } from '@/store/user'
import { resetDynamicRoutes } from '@/router'

const userStore = useUserStore()
const router = useRouter()
const saving = ref(false)
const changing = ref(false)
const pwdRef = ref()

const form = reactive({ name: '', nickname: '', mobile: '', email: '' })
const pwd = reactive({ old_password: '', new_password: '', confirm: '' })

const pwdRules = {
  old_password: [{ required: true, message: '请输入原密码', trigger: 'blur' }],
  new_password: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    { min: 6, message: '至少 6 位', trigger: 'blur' }
  ],
  confirm: [
    { required: true, message: '请再次输入新密码', trigger: 'blur' },
    {
      validator: (rule, value, callback) => {
        if (value !== pwd.new_password) callback(new Error('两次输入的密码不一致'))
        else callback()
      },
      trigger: 'blur'
    }
  ]
}

async function saveProfile() {
  saving.value = true
  try {
    await authApi.updateProfile({ ...form })
    await userStore.loadProfile()
    ElMessage.success('资料已更新')
  } finally {
    saving.value = false
  }
}

async function changePassword() {
  const valid = await pwdRef.value.validate().catch(() => false)
  if (!valid) return
  changing.value = true
  try {
    await authApi.changePassword({
      old_password: pwd.old_password,
      new_password: pwd.new_password
    })
    ElMessage.success('密码已修改，请重新登录')
    await userStore.logout()
    resetDynamicRoutes()
    await router.replace('/login')
  } finally {
    changing.value = false
  }
}

onMounted(async () => {
  if (!userStore.user) await userStore.loadProfile()
  const user = userStore.user || {}
  Object.assign(form, {
    name: user.name || '',
    nickname: user.nickname || '',
    mobile: user.mobile || '',
    email: user.email || ''
  })
})
</script>

<style scoped>
.profile-head { display: flex; gap: 16px; align-items: center; }
.profile-head h2 { margin: 0; font-size: 18px; }
.profile-head p { margin: 6px 0 0; color: #94a3b8; font-size: 13px; }
.mt { margin-top: 18px; }
.section { font-size: 15px; margin: 0 0 16px; }
</style>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { register } from '../../api/identity'
import { useAuthStore } from '../../stores/auth'
import { extractApiError } from '../../utils/error'
import './identity.css'

const router = useRouter()
const auth = useAuthStore()
const username = ref('')
const password = ref('')
const loading = ref(false)

// 永久账号无注册入口：直接跳 /me（RS-6 一致；后端 register 也会 400 "account already permanent"）。
// /register 已改为需登录路由，能进来的要么是临时账号（正常注册），要么是误入的永久账号（此处导走）。
onMounted(() => {
  if (auth.isAuthenticated && !auth.isTemporaryAccount) {
    ElMessage.info('当前账号已是永久账号')
    router.replace('/me')
  }
})

// 校验规则：与后端一致（用户名 3-32 位 [A-Za-z0-9_-]+，密码 8-128）
const USERNAME_REGEX = /^[A-Za-z0-9_-]{3,32}$/
const MIN_PASSWORD = 8
const MAX_PASSWORD = 128

async function onRegister(): Promise<void> {
  if (loading.value) return
  const trimmedUsername = username.value.trim()
  if (!USERNAME_REGEX.test(trimmedUsername)) {
    ElMessage.warning('用户名需 3-32 位，仅支持字母、数字、下划线、连字符')
    return
  }
  if (password.value.length < MIN_PASSWORD || password.value.length > MAX_PASSWORD) {
    ElMessage.warning(`密码长度需 ${MIN_PASSWORD}-${MAX_PASSWORD} 位`)
    return
  }
  loading.value = true
  try {
    // register 返回换发后的永久账号 JWT，同步到 store 避免 isTemporaryAccount 等 getter 滞后
    const resp = await register(trimmedUsername, password.value)
    if (!resp.player) {
      ElMessage.error('账号数据异常：无绑定玩家，请联系管理员')
      return
    }
    auth.set(
      { access_token: resp.access_token, refresh_token: resp.refresh_token },
      resp.player,
      resp.account,
    )
    ElMessage.success('注册成功')
    router.replace('/me')
  } catch (e: unknown) {
    ElMessage.error(extractApiError(e) ?? '注册失败')
  } finally {
    loading.value = false
  }
}

function goToClaim(): void {
  router.push('/bind/claim')
}
</script>

<template>
  <el-card class="pch-identity">
    <template #header>注册永久账号</template>
    <p class="pch-identity__lead">
      为游戏身份 <strong>{{ auth.player?.name || '当前玩家' }}</strong> 设置用户名和密码
    </p>
    <el-form label-position="top" @submit.prevent="onRegister">
      <el-form-item label="用户名">
        <el-input
          v-model="username"
          aria-describedby="username-rule"
          maxlength="32"
          show-word-limit
          autocomplete="username"
        />
        <span id="username-rule" class="pch-note">3–32 位，可用字母、数字、下划线和连字符</span>
      </el-form-item>
      <el-form-item label="密码">
        <el-input
          v-model="password"
          type="password"
          aria-describedby="password-rule"
          maxlength="128"
          show-password
          autocomplete="new-password"
        />
        <span id="password-rule" class="pch-note">8–128 位</span>
      </el-form-item>
      <div class="pch-identity__actions">
        <el-button type="primary" :loading="loading" native-type="submit">注册</el-button>
        <el-button @click="goToClaim">已有账号？绑定</el-button>
        <el-button text @click="router.push('/login')">返回登录</el-button>
      </div>
    </el-form>
  </el-card>
</template>

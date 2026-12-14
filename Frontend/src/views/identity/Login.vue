<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { passwordLogin } from '../../api/identity'
import { resolveDisplayName } from '../../utils/identity'
import { useAuthStore } from '../../stores/auth'
import { extractApiError } from '../../utils/error'
import './identity.css'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const username = ref('')
const password = ref('')
const loading = ref(false)

// 校验规则：与后端一致
const USERNAME_REGEX = /^[A-Za-z0-9_-]{3,32}$/
const MIN_PASSWORD = 8
const MAX_PASSWORD = 128

async function onLogin(): Promise<void> {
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
    const resp = await passwordLogin(trimmedUsername, password.value)
    // player 可空：托管管理账号（ADMIN_* 环境同步）无绑定玩家，照常建立会话
    auth.set(
      { access_token: resp.access_token, refresh_token: resp.refresh_token },
      resp.player,
      resp.account,
    )
    ElMessage.success(`欢迎，${resolveDisplayName(resp.account, resp.player)}`)
    // 优先跳 redirect（如 bind 链接带来的 /bind/confirm?code=XXX）；
    // 无玩家 = 托管管理账号 → 落管理页（/me 现已可访问，#74，但管理页更贴合用途）
    const redirect = route.query.redirect as string | undefined
    router.replace(redirect || (resp.player ? '/me' : '/admin/scoring'))
  } catch (e: unknown) {
    ElMessage.error(extractApiError(e) ?? '登录失败')
  } finally {
    loading.value = false
  }
}

const showHelp = ref(false)
</script>

<template>
  <el-card class="pch-identity">
    <template #header>登录</template>
    <el-form label-position="top" @submit.prevent="onLogin">
      <el-form-item label="用户名">
        <el-input
          v-model="username"
          maxlength="32"
          autocomplete="username"
        />
      </el-form-item>
      <el-form-item label="密码">
        <el-input
          v-model="password"
          type="password"
          maxlength="128"
          show-password
          autocomplete="current-password"
        />
      </el-form-item>
      <div class="pch-identity__actions">
        <el-button type="primary" :loading="loading" native-type="submit">登录</el-button>
        <el-button
          text
          aria-controls="registration-help"
          :aria-expanded="showHelp"
          @click="showHelp = !showHelp"
        >如何注册</el-button>
      </div>
    </el-form>
    <ol v-show="showHelp" id="registration-help" class="pch-identity__help">
      <li>在服务器聊天框输入 <code>!!PCH login</code></li>
      <li>打开游戏返回的最新链接，之前的链接会失效</li>
      <li>在注册页设置用户名和密码</li>
    </ol>
  </el-card>
</template>

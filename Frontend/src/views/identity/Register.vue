<script setup lang="ts">
import { onMounted, ref, useTemplateRef } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { register } from '../../api/identity'
import { useAuthStore } from '../../stores/auth'
import CredentialsFields from './CredentialsFields.vue'
import { identity_error } from './identity-feedback'
import './identity.css'

const router = useRouter()
const auth = useAuthStore()
const username = ref('')
const password = ref('')
const loading = ref(false)
const error = ref('')
const fields = useTemplateRef<InstanceType<typeof CredentialsFields>>('fields')

onMounted(() => {
  if (auth.isAuthenticated && !auth.isTemporaryAccount) {
    ElMessage.info('当前账号已注册')
    void router.replace('/me?panel=account')
  }
})

async function onRegister(): Promise<void> {
  if (loading.value) return
  error.value = ''
  if (!fields.value?.validate()) return

  loading.value = true
  try {
    const resp = await register(username.value.trim(), password.value)
    if (!resp.player) {
      error.value = '账号未关联游戏身份，请联系管理员。'
      return
    }
    auth.set(
      { access_token: resp.access_token, refresh_token: resp.refresh_token },
      resp.player,
      resp.account,
    )
    ElMessage.success('注册成功')
    void router.replace('/me')
  } catch (e: unknown) {
    error.value = identity_error(e, '注册失败，请重试。')
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <section class="pch-identity" aria-labelledby="register-title">
    <header class="pch-identity__head">
      <h1 id="register-title">注册永久账号</h1>
      <p class="pch-identity__lead">为游戏身份 <strong>{{ auth.player?.name || '当前玩家' }}</strong> 设置登录凭据。</p>
    </header>
    <form class="pch-identity__form" novalidate :aria-busy="loading" @submit.prevent="onRegister">
      <CredentialsFields ref="fields" v-model:username="username" v-model:password="password" registration :busy="loading" />
      <p v-if="error" class="pch-identity__error" role="alert">{{ error }}</p>
      <el-button class="pch-identity__primary" type="primary" :loading="loading" native-type="submit">
        {{ loading ? '注册中…' : '注册' }}
      </el-button>
    </form>
    <div class="pch-identity__footer pch-identity__actions">
      <RouterLink class="pch-identity__link" to="/bind/claim">绑定已有账号</RouterLink>
      <RouterLink class="pch-identity__link" to="/login">返回登录</RouterLink>
    </div>
  </section>
</template>

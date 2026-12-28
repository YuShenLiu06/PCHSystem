<script setup lang="ts">
import { ref, useTemplateRef } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { claimBind } from '../../api/identity'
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

async function onClaim(): Promise<void> {
  if (loading.value) return
  error.value = ''
  if (!fields.value?.validate()) return

  loading.value = true
  try {
    const resp = await claimBind(username.value.trim(), password.value)
    if (!resp.player) {
      error.value = '账号未关联游戏身份，请联系管理员。'
      return
    }
    auth.set(
      { access_token: resp.access_token, refresh_token: resp.refresh_token },
      resp.player,
      resp.account,
    )
    ElMessage.success(`已绑定 ${resp.player.name}`)
    void router.replace('/me?panel=account')
  } catch (e: unknown) {
    error.value = identity_error(e, '绑定失败，请核对账号后重试。')
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <section class="pch-identity" aria-labelledby="claim-title">
    <header class="pch-identity__head">
      <h1 id="claim-title">绑定已有账号</h1>
      <p class="pch-identity__lead">将游戏身份 <strong>{{ auth.player?.name || '当前玩家' }}</strong> 绑定到下方账号，绑定后将登录该账号。</p>
    </header>
    <form class="pch-identity__form" novalidate :aria-busy="loading" @submit.prevent="onClaim">
      <CredentialsFields ref="fields" v-model:username="username" v-model:password="password" :busy="loading" />
      <p v-if="error" class="pch-identity__error" role="alert">{{ error }}</p>
      <el-button class="pch-identity__primary" type="primary" :loading="loading" native-type="submit">
        {{ loading ? '正在绑定…' : '绑定并登录' }}
      </el-button>
    </form>
    <div class="pch-identity__footer">
      <RouterLink class="pch-identity__link" to="/register">改为注册新账号</RouterLink>
    </div>
  </section>
</template>

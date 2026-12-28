<script setup lang="ts">
import { ref, useTemplateRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { passwordLogin } from '../../api/identity'
import { useAuthStore } from '../../stores/auth'
import CredentialsFields from './CredentialsFields.vue'
import { identity_error, identity_redirect } from './identity-feedback'
import './identity.css'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const username = ref('')
const password = ref('')
const loading = ref(false)
const error = ref('')
const fields = useTemplateRef<InstanceType<typeof CredentialsFields>>('fields')
const showHelp = ref(false)

async function onLogin(): Promise<void> {
  if (loading.value) return
  error.value = ''
  if (!fields.value?.validate()) return

  loading.value = true
  try {
    const resp = await passwordLogin(username.value.trim(), password.value)
    auth.set(
      { access_token: resp.access_token, refresh_token: resp.refresh_token },
      resp.player,
      resp.account,
    )
    void router.replace(identity_redirect(route.query.redirect) ?? '/me')
  } catch (e: unknown) {
    error.value = identity_error(e, '登录失败，请重试。')
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <section class="pch-identity" aria-labelledby="login-title">
    <header class="pch-identity__head">
      <h1 id="login-title">登录</h1>
    </header>
    <form class="pch-identity__form" novalidate :aria-busy="loading" @submit.prevent="onLogin">
      <CredentialsFields ref="fields" v-model:username="username" v-model:password="password" :busy="loading" />
      <p v-if="error" class="pch-identity__error" role="alert">{{ error }}</p>
      <el-button class="pch-identity__primary" type="primary" :loading="loading" native-type="submit">
        {{ loading ? '登录中…' : '登录' }}
      </el-button>
    </form>
    <div class="pch-identity__footer">
      <button
        class="pch-identity__link"
        type="button"
        aria-controls="registration-help"
        :aria-expanded="showHelp"
        @click="showHelp = !showHelp"
      >如何注册</button>
      <ol v-show="showHelp" id="registration-help" class="pch-identity__help">
        <li>在游戏聊天框输入 <code>!!PCH login</code>。</li>
        <li>打开游戏发来的最新链接，设置用户名和密码。</li>
      </ol>
    </div>
  </section>
</template>

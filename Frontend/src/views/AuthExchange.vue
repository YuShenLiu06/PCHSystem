<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  buildModLoopbackUrl,
  exchangeToken,
  issueModAuthCode,
  parseModLoopbackPort,
} from '../api/identity'
import { isNoBackendError } from '../utils/http-error'
import { useAuthStore } from '../stores/auth'
import { identity_redirect } from './identity/identity-feedback'
import './identity/identity.css'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const statusText = ref('正在验证登录凭证…')
const errorMsg = ref('')
const redirect = identity_redirect(route.query.redirect)
const loginPath = redirect ? `/login?redirect=${encodeURIComponent(redirect)}` : '/login'

onMounted(async () => {
  const token = route.query.token
  if (typeof token !== 'string' || !token) {
    void router.replace(loginPath)
    return
  }
  try {
    const resp = await exchangeToken(token)
    if (!resp.player) {
      errorMsg.value = '账号未关联游戏身份，请联系管理员。'
      return
    }
    auth.set(
      { access_token: resp.access_token, refresh_token: resp.refresh_token },
      resp.player,
      resp.account,
    )

    // 决定正常落脚页：优先 redirect，其次临时账号进 /register，否则 /me
    const nextPath = redirect || (resp.account.is_temporary ? '/register' : '/me')

    // !!PCH login 顺带自动授权客户端模组：模组拦截聊天链接点击后会附加 mod_port + mod_state。
    // 此处直接签发 120s 一次性 mod_code 并经本机 127.0.0.1 回调，模组换完 JWT 后 302 跳回 nextPath?mod_linked=1。
    const modPort = parseModLoopbackPort(route.query.mod_port)
    const modState = typeof route.query.mod_state === 'string' ? route.query.mod_state.trim() : ''
    const rawModId = typeof route.query.mod_id === 'string' ? route.query.mod_id.trim() : ''
    const modId = /^[a-zA-Z0-9._-]{1,64}$/.test(rawModId) ? rawModId : 'voxelmap'
    if (modPort !== null && modState.length >= 4) {
      statusText.value = '网页已登录。正在授权本机模组…'
      try {
        const modCode = await issueModAuthCode(modId, 120)
        const returnUrl = new URL(nextPath, window.location.origin)
        returnUrl.searchParams.set('mod_linked', '1')
        window.location.href = buildModLoopbackUrl(
          modPort,
          modCode.code,
          modState,
          returnUrl.toString(),
        )
        return
      } catch {
        // 模组自动联签失败不阻塞网页正常登录
        ElMessage.warning('网页已登录。模组自动授权失败，可在“账号与游戏身份”中获取授权码。')
      }
    }

    void router.replace(nextPath)
  } catch (e: unknown) {
    // 401 已被 http.ts 拦截器 auth.clear()。此处只负责导航 + 提示。
    // 网络错误（后端宕机 / 反代 5xx）：http.ts 已弹「后端超时或未部署」，此处借
    // isNoBackendError（与拦截器同源）识别，跳过误导性「登录失败」，仍引导 /login（后端恢复可重试）。
    // RS-5 仍守：不散判 e.response.status，仅复用拦截器同源 helper 做网络层 vs 后端响应二分。
    if (!isNoBackendError(e)) {
      ElMessage.warning('登录失败，请重新登录或重新获取链接')
    }
    void router.replace(loginPath)
  }
})
</script>

<template>
  <section class="pch-identity" aria-labelledby="exchange-title">
    <header class="pch-identity__head">
      <h1 id="exchange-title">{{ errorMsg ? '登录失败' : '正在登录' }}</h1>
      <p v-if="errorMsg" class="pch-identity__error" role="alert">{{ errorMsg }}</p>
      <p v-else class="pch-identity__lead" role="status">{{ statusText }}</p>
    </header>
    <RouterLink v-if="errorMsg" class="pch-identity__link" :to="loginPath" replace>返回登录</RouterLink>
  </section>
</template>

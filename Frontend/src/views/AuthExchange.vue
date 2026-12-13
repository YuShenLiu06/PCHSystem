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
import { resolveDisplayName } from '../utils/identity'
import { isNoBackendError } from '../utils/http-error'
import { useAuthStore } from '../stores/auth'
import BrandLogo from '../components/BrandLogo.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const status = ref<'loading' | 'ok' | 'error'>('loading')
const statusText = ref('正在验证登录凭证…')
const errorMsg = ref('')

onMounted(async () => {
  const token = route.query.token as string | undefined
  if (!token) {
    // 无 token（非 !!PCH login 回链：直接访问/书签/手输）→ 转账号密码登录
    // 保留 redirect 参数（如 bind/confirm?code=XXX 或 /mod-auth?port=... 经路由守卫带来的 redirect）
    const redirect = route.query.redirect as string | undefined
    router.replace(redirect ? `/login?redirect=${encodeURIComponent(redirect)}` : '/login')
    return
  }
  try {
    const resp = await exchangeToken(token)
    if (!resp.player) {
      status.value = 'error'
      errorMsg.value = '账号数据异常：无绑定玩家，请联系管理员'
      return
    }
    auth.set(
      { access_token: resp.access_token, refresh_token: resp.refresh_token },
      resp.player,
      resp.account,
    )

    // 决定正常落脚页：优先 redirect，其次临时账号进 /register，否则 /me
    const redirect = route.query.redirect as string | undefined
    const nextPath = redirect || (resp.account.is_temporary ? '/register' : '/me')

    // !!PCH login 顺带自动授权客户端模组：模组拦截聊天链接点击后会附加 mod_port + mod_state。
    // 此处直接签发 120s 一次性 mod_code 并经本机 127.0.0.1 回调，模组换完 JWT 后 302 跳回 nextPath?mod_linked=1。
    const modPort = parseModLoopbackPort(route.query.mod_port)
    const modState = typeof route.query.mod_state === 'string' ? route.query.mod_state.trim() : ''
    const rawModId = typeof route.query.mod_id === 'string' ? route.query.mod_id.trim() : ''
    const modId = /^[a-zA-Z0-9._-]{1,64}$/.test(rawModId) ? rawModId : 'voxelmap'
    if (modPort !== null && modState.length >= 4) {
      statusText.value = '网页已登录，正在自动授权本机客户端模组…'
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
        ElMessage.warning('网页已登录，但客户端模组自动授权失败，可在「我的身份 → 地图模组授权」获取授权码')
      }
    }

    ElMessage.success(`欢迎，${resolveDisplayName(resp.account, resp.player)}`)
    router.replace(nextPath)
  } catch (e: unknown) {
    // 401 已被 http.ts 拦截器 auth.clear()。此处只负责导航 + 提示。
    // 网络错误（后端宕机 / 反代 5xx）：http.ts 已弹「后端超时或未部署」，此处借
    // isNoBackendError（与拦截器同源）识别，跳过误导性「登录失败」，仍引导 /login（后端恢复可重试）。
    // RS-5 仍守：不散判 e.response.status，仅复用拦截器同源 helper 做网络层 vs 后端响应二分。
    if (!isNoBackendError(e)) {
      ElMessage.warning('登录失败，请重新登录或重新获取链接')
    }
    router.replace('/login')
  }
})
</script>

<template>
  <div class="pch-exchange">
    <BrandLogo :height="40" />
    <el-result
      v-if="status === 'error'"
      icon="error"
      title="登录失败"
      :sub-title="errorMsg"
    />
    <!-- 兑换中：不用 spinner 图标，一行状态文字足够（页面停留通常 <1s） -->
    <p v-else class="pch-exchange__status">{{ statusText }}</p>
  </div>
</template>

<style scoped>
.pch-exchange {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--pch-space-4);
  padding-top: var(--pch-space-7);
}

.pch-exchange__status {
  color: var(--pch-text-muted);
  font-size: var(--pch-text-sm);
}
</style>

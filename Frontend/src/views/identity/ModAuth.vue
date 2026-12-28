<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useTemplateRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  buildModLoopbackUrl,
  issueModAuthCode,
  parseModLoopbackPort,
  type ModAuthCodeResponse,
} from '../../api/identity'
import { useAuthStore } from '../../stores/auth'
import { resolveDisplayName } from '../../utils/identity'
import { identity_error } from './identity-feedback'
import './identity.css'

const route = useRoute()
const auth = useAuthStore()

const isDone = computed(() => route.query.done === '1')
const loopbackError = computed(() =>
  typeof route.query.mod_err === 'string' ? route.query.mod_err : '',
)
const modPort = computed(() => parseModLoopbackPort(route.query.port))
const modState = computed(() =>
  typeof route.query.state === 'string' ? route.query.state.trim() : '',
)
const modId = computed(() => {
  const raw = typeof route.query.mod_id === 'string' ? route.query.mod_id.trim() : ''
  return /^[a-zA-Z0-9._-]{1,64}$/.test(raw) ? raw : 'voxelmap'
})
const hasLoopback = computed(() => modPort.value !== null && modState.value.length >= 4)

const accountDisplayName = computed(() =>
  auth.account?.username || (auth.account && resolveDisplayName(auth.account, auth.player)) || '当前账号',
)

const authorizing = ref(false)
const showManualFallback = ref(false)
const generatingCode = ref(false)
const manualCode = ref<ModAuthCodeResponse | null>(null)
const remainingSec = ref(0)
const error = ref('')
const copyStatus = ref('')
const manualHeading = useTemplateRef<HTMLElement>('manualHeading')
const hasActiveCode = computed(() => !!manualCode.value && remainingSec.value > 0)

async function show_manual(): Promise<void> {
  showManualFallback.value = true
  await nextTick()
  manualHeading.value?.focus()
}
let timerId: number | null = null
let targetVersion = 0

function clearCountdown(): void {
  if (timerId !== null) {
    window.clearInterval(timerId)
    timerId = null
  }
}

function startCountdown(expiresAtIso: string, fallbackSec: number): void {
  clearCountdown()
  const expiresAt = Date.parse(expiresAtIso)
  const targetMs = Number.isNaN(expiresAt) ? Date.now() + fallbackSec * 1000 : expiresAt
  const tick = () => {
    const left = Math.max(0, Math.ceil((targetMs - Date.now()) / 1000))
    remainingSec.value = left
    if (left <= 0) {
      clearCountdown()
    }
  }
  tick()
  if (remainingSec.value > 0) timerId = window.setInterval(tick, 1000)
}

const countdownLabel = computed(() => {
  const m = Math.floor(remainingSec.value / 60)
  const s = remainingSec.value % 60
  return `${m}:${String(s).padStart(2, '0')}`
})

async function onAuthorizeLoopback(): Promise<void> {
  if (!modPort.value || !modState.value || generatingCode.value || authorizing.value) return
  const version = targetVersion
  authorizing.value = true
  error.value = ''
  copyStatus.value = ''
  try {
    const issued = await issueModAuthCode(modId.value, 120)
    if (version !== targetVersion || issued.mod_id !== modId.value) return
    const returnTo = `${window.location.origin}/mod-auth?done=1`
    window.location.href = buildModLoopbackUrl(modPort.value, issued.code, modState.value, returnTo)
  } catch (e: unknown) {
    if (version !== targetVersion) return
    error.value = identity_error(e, '自动授权失败，可改用一次性授权码。')
    showManualFallback.value = true
  } finally {
    if (version === targetVersion) authorizing.value = false
  }
}

async function onGenerateManualCode(): Promise<void> {
  if (generatingCode.value || authorizing.value) return
  const version = targetVersion
  generatingCode.value = true
  error.value = ''
  copyStatus.value = ''
  try {
    const issued = await issueModAuthCode(modId.value, 300)
    if (version !== targetVersion || issued.mod_id !== modId.value) return
    manualCode.value = issued
    startCountdown(issued.expires_at, issued.expires_in)
  } catch (e: unknown) {
    if (version === targetVersion) error.value = identity_error(e, '生成授权码失败，请重试。')
  } finally {
    if (version === targetVersion) generatingCode.value = false
  }
}

async function onCopyCode(): Promise<void> {
  const issued = manualCode.value
  if (!issued || !hasActiveCode.value || generatingCode.value || authorizing.value) return
  try {
    await navigator.clipboard.writeText(issued.code)
    if (manualCode.value === issued) copyStatus.value = '已复制授权码。'
  } catch {
    if (manualCode.value === issued) copyStatus.value = '请选中上方授权码手动复制。'
  }
}

function invalidateTarget(): void {
  targetVersion++
  clearCountdown()
  manualCode.value = null
  error.value = ''
  copyStatus.value = ''
  generatingCode.value = false
  authorizing.value = false
}

watch(
  [modId, modPort, modState, loopbackError, isDone, () => auth.account?.id],
  () => {
    invalidateTarget()
    showManualFallback.value = !hasLoopback.value || !!loopbackError.value
  },
  { immediate: true, flush: 'sync' },
)

onBeforeUnmount(invalidateTarget)
</script>

<template>
  <section class="pch-identity" aria-labelledby="mod-auth-title">
    <template v-if="isDone">
      <header class="pch-identity__head">
        <h1 id="mod-auth-title">模组授权成功</h1>
        <p class="pch-identity__lead">可以关闭此页面，回到 Minecraft。</p>
      </header>
      <div class="pch-identity__actions">
        <RouterLink class="pch-identity__link" to="/map">打开全服地图</RouterLink>
        <RouterLink class="pch-identity__link" to="/me?panel=account">返回账号与游戏身份</RouterLink>
      </div>
    </template>

    <template v-else>
      <header class="pch-identity__head">
        <h1 id="mod-auth-title">客户端模组授权</h1>
        <dl class="pch-mod-auth__facts">
          <div>
            <dt>账号</dt>
            <dd>{{ accountDisplayName }}</dd>
          </div>
          <div>
            <dt>模组</dt>
            <dd><code>{{ modId }}</code></dd>
          </div>
        </dl>
      </header>

      <p class="pch-identity__lead">
        授权后，模组可同步你探索过的区块和主动发布的标点，并读取全服地图。实体雷达和私密标点仅保存在本地。请在游戏内自行开启同步。
      </p>
      <p v-if="loopbackError" class="pch-identity__error" role="status">
        自动回跳未完成（{{ loopbackError }}），请使用一次性授权码。
      </p>
      <p v-if="error" class="pch-identity__error" role="alert">{{ error }}</p>
      <p id="mod-code-warning" class="pch-identity__hint">
        新授权码生成后，此账号在该模组中未使用的旧码将失效。请勿分享授权码。
      </p>

      <div v-if="hasLoopback" class="pch-identity__stack">
        <el-button
          :type="showManualFallback ? 'default' : 'primary'"
          :loading="authorizing"
          :disabled="generatingCode"
          class="pch-identity__primary pch-mod-auth__primary-btn"
          aria-describedby="mod-code-warning"
          @click="onAuthorizeLoopback"
        >{{ authorizing ? '授权中…' : '确认授权并回到 Minecraft' }}</el-button>
        <button
          v-if="!showManualFallback"
          class="pch-identity__link"
          type="button"
          aria-controls="mod-manual"
          :aria-expanded="showManualFallback"
          @click="show_manual"
        >改用一次性授权码</button>
      </div>

      <section
        v-show="showManualFallback"
        id="mod-manual"
        class="pch-identity__stack"
        :class="{ 'pch-identity__footer': hasLoopback }"
        aria-labelledby="mod-manual-title"
      >
        <h2 id="mod-manual-title" ref="manualHeading" tabindex="-1">一次性授权码</h2>
        <div v-if="hasActiveCode && manualCode" class="pch-mod-auth__code-box">
          <code class="pch-mod-auth__code">{{ manualCode.code }}</code>
          <p class="pch-identity__hint">单次有效 · 剩余 <span class="pch-mod-auth__timer">{{ countdownLabel }}</span></p>
        </div>
        <p v-if="hasActiveCode" class="pch-identity__hint">
          复制后回到 Minecraft，在模组的 PCHSystem 同步界面点击“粘贴授权码登录”。
        </p>
        <p v-else-if="manualCode" class="pch-identity__hint" role="status">授权码已过期，请重新生成。</p>
        <div class="pch-identity__actions">
          <el-button
            v-if="hasActiveCode"
            type="primary"
            :disabled="generatingCode || authorizing"
            @click="onCopyCode"
          >复制授权码</el-button>
          <el-button
            :type="hasActiveCode ? 'default' : 'primary'"
            :loading="generatingCode"
            :disabled="authorizing"
            aria-describedby="mod-code-warning"
            @click="onGenerateManualCode"
          >{{ generatingCode ? '生成中…' : hasActiveCode ? '重新生成' : '生成授权码' }}</el-button>
        </div>
        <p v-if="copyStatus && hasActiveCode" class="pch-identity__hint" role="status">{{ copyStatus }}</p>
      </section>
    </template>
  </section>
</template>

<style scoped>
.pch-mod-auth__facts {
  display: grid;
  gap: 4px;
  margin: 0;
}

.pch-mod-auth__facts > div {
  display: flex;
  gap: 12px;
}

.pch-mod-auth__facts dt {
  flex: none;
  color: var(--pch-text-muted);
}

.pch-mod-auth__facts dd {
  margin: 0;
}

.pch-mod-auth__code-box {
  display: grid;
  gap: 4px;
  padding: 12px;
  border-radius: var(--pch-radius-md);
  background: var(--pch-bg-raised);
}

.pch-mod-auth__code {
  padding: 0;
  font-size: var(--pch-text-lg);
  font-weight: 600;
  color: var(--pch-accent);
  user-select: all;
}

.pch-mod-auth__timer {
  font-family: var(--pch-font-mono);
  font-variant-numeric: tabular-nums;
}
</style>

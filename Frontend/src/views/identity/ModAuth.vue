<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  buildModLoopbackUrl,
  issueModAuthCode,
  parseModLoopbackPort,
  type ModAuthCodeResponse,
} from '../../api/identity'
import { useAuthStore } from '../../stores/auth'
import { extractApiError } from '../../utils/error'
import { resolveDisplayName } from '../../utils/identity'
import './identity.css'

const route = useRoute()
const router = useRouter()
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
  const targetMs = Date.parse(expiresAtIso)
  const tick = () => {
    const left = Number.isNaN(targetMs)
      ? Math.max(0, remainingSec.value - 1)
      : Math.max(0, Math.ceil((targetMs - Date.now()) / 1000))
    remainingSec.value = left
    if (left <= 0) {
      clearCountdown()
    }
  }
  remainingSec.value = fallbackSec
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
  try {
    const issued = await issueModAuthCode(modId.value, 120)
    if (version !== targetVersion || issued.mod_id !== modId.value) return
    const returnTo = `${window.location.origin}/mod-auth?done=1`
    window.location.href = buildModLoopbackUrl(modPort.value, issued.code, modState.value, returnTo)
  } catch (e: unknown) {
    if (version !== targetVersion) return
    ElMessage.error(extractApiError(e) ?? '签发授权码失败，请改用下方手动授权码')
    showManualFallback.value = true
  } finally {
    if (version === targetVersion) authorizing.value = false
  }
}

async function onGenerateManualCode(): Promise<void> {
  if (generatingCode.value || authorizing.value) return
  const version = targetVersion
  generatingCode.value = true
  try {
    const issued = await issueModAuthCode(modId.value, 300)
    if (version !== targetVersion || issued.mod_id !== modId.value) return
    manualCode.value = issued
    startCountdown(issued.expires_at, issued.expires_in)
  } catch (e: unknown) {
    if (version === targetVersion) ElMessage.error(extractApiError(e) ?? '生成授权码失败')
  } finally {
    if (version === targetVersion) generatingCode.value = false
  }
}

async function onCopyCode(): Promise<void> {
  if (!manualCode.value) return
  try {
    await navigator.clipboard.writeText(manualCode.value.code)
    ElMessage.success('授权码已复制，回到游戏点击「粘贴授权码登录」即可')
  } catch {
    ElMessage.info('请手动选中上方授权码复制')
  }
}

function invalidateTarget(): void {
  targetVersion++
  clearCountdown()
  manualCode.value = null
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
  <div class="pch-mod-auth pch-identity">
    <!-- 完成页（本机模组 302 回跳） -->
    <el-card v-if="isDone">
      <el-result
        icon="success"
        title="客户端模组授权成功"
        sub-title="你现在可以关闭此页面，回到 Minecraft 继续游玩。"
      >
        <template #extra>
          <el-space wrap>
            <el-button type="primary" @click="router.push('/map')">打开全服地图</el-button>
            <el-button @click="router.push('/me')">返回我的身份</el-button>
          </el-space>
        </template>
      </el-result>
    </el-card>

    <!-- 授权页（回环一键回跳 + 一次性授权码兜底） -->
    <el-card v-else>
      <template #header>
        <div class="pch-mod-auth__header">
          <span>客户端模组授权</span>
          <span class="pch-muted">{{ modId }}</span>
        </div>
      </template>

      <el-alert
        v-if="loopbackError"
        type="warning"
        show-icon
        :closable="false"
        class="pch-mod-auth__block"
        :title="`自动回跳未完成：${loopbackError}`"
        description="可在下方生成一次性授权码，复制到游戏内完成登录。"
      />

      <p class="pch-mod-auth__account">
        当前账号：<strong>{{ accountDisplayName }}</strong>
      </p>

      <el-alert
        type="info"
        show-icon
        :closable="false"
        class="pch-mod-auth__block"
        title="授权范围说明"
      >
        仅用于同步你探索过的区块坐标、拉取全服共享地图与同步主动发布的标点；绝不上传生物/实体雷达或本地私密标点。全服同步开关仍需你在游戏内主动开启。
      </el-alert>

      <!-- 主路径：本机回环一键授权 -->
      <div v-if="hasLoopback" class="pch-mod-auth__loopback">
        <el-button
          type="primary"
          size="large"
          :loading="authorizing"
          :disabled="generatingCode"
          class="pch-mod-auth__primary-btn"
          @click="onAuthorizeLoopback"
        >
          确认授权并回到 Minecraft
        </el-button>
        <div class="pch-mod-auth__fallback-toggle">
          <el-button
            v-if="!showManualFallback"
            link
            size="small"
            @click="showManualFallback = true"
          >
            改用一次性授权码
          </el-button>
        </div>
      </div>

      <!-- 兜底路径：一次性授权码（可复制粘贴回游戏） -->
      <div v-if="showManualFallback" class="pch-mod-auth__manual">
        <el-divider v-if="hasLoopback">手动授权</el-divider>
        <p id="mod-code-warning">生成新码后，此账号在该模组中未使用的旧码将失效</p>
        <div v-if="manualCode && remainingSec > 0" class="pch-mod-auth__code-box">
          <div class="pch-mod-auth__code">{{ manualCode.code }}</div>
          <div class="pch-mod-auth__meta">
            单次有效 · 剩余 {{ countdownLabel }}
          </div>
          <el-space wrap>
            <el-button type="primary" @click="onCopyCode">复制授权码</el-button>
            <el-button
              aria-describedby="mod-code-warning"
              :loading="generatingCode"
              :disabled="authorizing"
              @click="onGenerateManualCode"
            >重新生成</el-button>
          </el-space>
        </div>
        <div v-else class="pch-mod-auth__code-empty">
          <p v-if="manualCode && remainingSec <= 0" class="pch-mod-auth__expired">
            授权码已过期，请重新生成。
          </p>
          <el-button
            type="primary"
            aria-describedby="mod-code-warning"
            :loading="generatingCode"
            :disabled="authorizing"
            @click="onGenerateManualCode"
          >
            生成授权码
          </el-button>
        </div>
        <p v-if="manualCode && remainingSec > 0" class="pch-mod-auth__hint">
          复制后回到 Minecraft，打开 VoxelMap 的「PCHSystem 同步」界面，点击「粘贴授权码登录」即可，无需输入账号密码。
        </p>
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.pch-mod-auth {
  display: flex;
  flex-direction: column;
  gap: var(--pch-space-4);
}

.pch-mod-auth__header {
  flex-wrap: wrap;
  gap: 8px;
  overflow-wrap: anywhere;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.pch-mod-auth__account {
  overflow-wrap: anywhere;
  margin: 0 0 12px;
}

.pch-mod-auth__block {
  margin-bottom: var(--pch-space-4);
}

.pch-mod-auth__loopback {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--pch-space-2);
}

.pch-mod-auth__primary-btn {
  width: 100%;
}

.pch-mod-auth__manual {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.pch-mod-auth__code-box,
.pch-mod-auth__code-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--pch-space-2);
  padding: 16px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
}

.pch-mod-auth__code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: clamp(16px, 5.6vw, 24px);
  font-weight: 600;
  letter-spacing: 0.08em;
  color: var(--el-color-primary);
  user-select: all;
}

.pch-mod-auth__meta {
  font-size: var(--pch-text-sm);
  color: var(--pch-text-muted);
}

.pch-mod-auth__expired {
  margin: 0;
  color: var(--el-color-warning);
  font-size: var(--pch-text-sm);
}

.pch-mod-auth__hint {
  margin: 0;
  font-size: var(--pch-text-sm);
  color: var(--pch-text-muted);
  line-height: 1.6;
}
</style>

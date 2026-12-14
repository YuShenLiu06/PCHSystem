<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { fetchMe, confirmBind, updateMyDisplayName, type MeResponse } from '../api/identity'
import {
  getMyConstructionSource,
  getMyReportEvents,
  switchSelfSource,
  getMyConstruction,
  leaveConstruction,
  type DormantSource,
  type MyConstructionResult,
  type ReportEventItem,
  type SourceMeResult,
} from '../api/construction'
import { extractApiError } from '../utils/error'
import ErrorState from '../components/feedback/ErrorState.vue'

const router = useRouter()
const me = ref<MeResponse | null>(null)
const loading = ref(false)
const accountFailed = ref(false)
const roleNames: Record<string, string> = { user: '玩家', player: '玩家', admin: '管理员', owner: '服主' }

// 无绑定玩家的托管管理账号（admin 面板，issue #74）：玩家专属卡片不加载不渲染
const hasPlayers = computed(() => (me.value?.players.length ?? 0) > 0)

// 绑定新身份对话框（game_init 方向：游戏内 !!PCH bind 出码 → Web 输码确认）
const showBindDialog = ref(false)
const bindCode = ref('')
const binding = ref(false)

async function load(): Promise<void> {
  if (loading.value) return
  loading.value = true
  accountFailed.value = false
  const hadPlayers = hasPlayers.value
  try {
    me.value = await fetchMe()
    if (!hadPlayers && hasPlayers.value) {
      void loadConstructionSource()
      void loadReportEvents()
      void loadMyConstruction()
    }
  } catch {
    accountFailed.value = true
  } finally {
    loading.value = false
  }
}

async function copyUuid(uuid: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(uuid)
    ElMessage.success('已复制 UUID')
  } catch {
    ElMessage.info('请选中 UUID 手动复制')
  }
}

function openBindDialog(): void {
  bindCode.value = ''
  showBindDialog.value = true
}

async function onConfirmBind(): Promise<void> {
  if (binding.value) return
  const code = bindCode.value.trim()
  if (!code) {
    ElMessage.warning('请输入绑定码')
    return
  }
  binding.value = true
  try {
    const resp = await confirmBind(code)
    ElMessage.success(`绑定成功：${resp.player.name}`)
    showBindDialog.value = false
    await load()
  } catch (e: unknown) {
    ElMessage.error(extractApiError(e) ?? '绑定失败')
  } finally {
    binding.value = false
  }
}

function goToRegister(): void {
  router.push('/register')
}

function goToClaim(): void {
  router.push('/bind/claim')
}

// 昵称编辑（display_name = sheets 三端显示名主源；空则回退游戏名）
const editingName = ref(false)
const displayNameInput = ref('')
const savingName = ref(false)

function startEditName(): void {
  displayNameInput.value = me.value?.account.display_name ?? ''
  editingName.value = true
}

function cancelEditName(): void {
  editingName.value = false
}

async function saveDisplayName(): Promise<void> {
  const name = displayNameInput.value.trim()
  if (!name) {
    ElMessage.warning('昵称不能为空')
    return
  }
  savingName.value = true
  try {
    const resp = await updateMyDisplayName(name)
    if (me.value) {
      me.value = { ...me.value, account: resp.account }
    }
    editingName.value = false
    ElMessage.success('昵称已更新')
  } catch (e: unknown) {
    ElMessage.error(extractApiError(e) ?? '保存失败')
  } finally {
    savingName.value = false
  }
}

// 施工上报源（玩家自助切：server=官方代报 / local=客户端 mod）
const constructionSource = ref<SourceMeResult | null>(null)
const sourceMode = ref<'server' | 'local'>('server')
const sourceIdInput = ref('')
const switchingSource = ref(false)

// 个人上报事件流水（report_events：accepted + 所有 skip 原因逐条落库；迭代 5）
const reportEvents = ref<ReportEventItem[] | null>(null)
const eventsFailed = ref(false)
const reportEventsLoading = ref(false)

async function loadReportEvents(): Promise<void> {
  if (reportEventsLoading.value) return
  eventsFailed.value = false
  reportEventsLoading.value = true
  try {
    reportEvents.value = await getMyReportEvents(50)
  } catch {
    eventsFailed.value = true
  } finally {
    reportEventsLoading.value = false
  }
}

// local 模式选项：存选中的 source_id，或哨兵 '__new__' 表示手填新 mod_id
const LOCAL_CHOICE_NEW = '__new__'
const localChoice = ref<string>(LOCAL_CHOICE_NEW)

// 休眠源列表（曾活跃、当前未活跃的 client_mod 源，可一键切回）
const dormantSources = computed<DormantSource[]>(
  () => constructionSource.value?.dormant_sources ?? [],
)

function formatTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN')
}

function describeSource(s: { source_type: string | null; source_id: string | null }): string {
  if (!s.source_type) return '无（当前无活跃上报源）'
  if (s.source_type === 'mcdr') return '官方方块追踪器'
  if (s.source_type === 'client_mod') return `客户端模组（${s.source_id ?? '-'}）`
  if (s.source_type === 'server_mod') return `服务端 mod（${s.source_id ?? '-'}）`
  return `${s.source_type}/${s.source_id ?? '-'}`
}

const sourceFailed = ref(false)
const sourceLoading = ref(false)

async function loadConstructionSource(): Promise<void> {
  if (sourceLoading.value) return
  sourceLoading.value = true
  sourceFailed.value = false
  try {
    constructionSource.value = await getMyConstructionSource()
    const a = constructionSource.value.active
    sourceMode.value = a.source_type === 'client_mod' ? 'local' : 'server'
    // 进入 local 模式时：active 是 client_mod → 选中其 source_id（即便不在 dormant 列表）；
    // 否则默认 '__new__' 让玩家手填
    localChoice.value = a.source_type === 'client_mod' ? (a.source_id ?? LOCAL_CHOICE_NEW) : LOCAL_CHOICE_NEW
    if (a.source_type === 'client_mod') sourceIdInput.value = a.source_id ?? ''
  } catch {
    sourceFailed.value = true
  } finally {
    sourceLoading.value = false
  }
}

async function onSwitchSource(): Promise<void> {
  // local 模式：localChoice === '__new__' 用 sourceIdInput（空则 warning）；
  // 否则用 localChoice（休眠源 source_id）
  let targetSourceId: string | null = null
  if (sourceMode.value === 'local') {
    if (localChoice.value === LOCAL_CHOICE_NEW) {
      const trimmed = sourceIdInput.value.trim()
      if (!trimmed) {
        ElMessage.warning('请输入 mod_id')
        return
      }
      targetSourceId = trimmed
    } else {
      targetSourceId = localChoice.value
    }
  }
  switchingSource.value = true
  try {
    await switchSelfSource({
      mode: sourceMode.value,
      source_id: targetSourceId,
    })
    ElMessage.success('已切换上报源')
    await loadConstructionSource()
  } catch (e: unknown) {
    ElMessage.error(extractApiError(e) ?? '切换失败')
  } finally {
    switchingSource.value = false
  }
}

// 当前施工项目（participants 表当前活跃行；空 ParticipantState = 未加入）
const myConstruction = ref<MyConstructionResult | null>(null)
const myConstructionLoading = ref(false)
const constructionFailed = ref(false)
const leavingConstruction = ref(false)

/** active.sheet_id 为 truthy → 已加入某项目；否则后端返回空 ParticipantState（未加入/未绑账号）。 */
const activeConstruction = computed(
  () => (myConstruction.value?.active?.sheet_id ?? null) as number | null,
)

async function loadMyConstruction(): Promise<void> {
  if (myConstructionLoading.value) return
  constructionFailed.value = false
  myConstructionLoading.value = true
  try {
    myConstruction.value = await getMyConstruction()
  } catch {
    constructionFailed.value = true
  } finally {
    myConstructionLoading.value = false
  }
}

async function onLeaveConstruction(): Promise<void> {
  try {
    await ElMessageBox.confirm('确认退出当前施工项目？退出后官方追踪器不会把你的方块记入此项目。', '退出施工', {
      type: 'warning',
      confirmButtonText: '退出',
      cancelButtonText: '取消',
    })
  } catch {
    return // 用户取消
  }
  leavingConstruction.value = true
  try {
    myConstruction.value = await leaveConstruction()
    ElMessage.success('已退出施工项目')
  } catch (e: unknown) {
    ElMessage.error(extractApiError(e) ?? '退出失败')
  } finally {
    leavingConstruction.value = false
  }
}

onMounted(load)
</script>

<template>
  <div v-loading="loading" class="pch-me">
    <ErrorState
      v-if="accountFailed"
      :message="me ? '账号信息未更新，以下为上次读取的内容' : '账号信息加载失败'"
      @retry="load"
    />
    <!-- 临时账号引导横幅 -->
    <el-alert
      v-if="me?.account.is_temporary"
      title="当前是临时账号"
      type="warning"
      :closable="false"
    >
      <template #default>
        <p>请注册永久账号或绑定已有账号，避免数据丢失。</p>
        <div class="pch-me__actions">
          <el-button type="primary" size="small" @click="goToRegister">注册永久账号</el-button>
          <el-button size="small" @click="goToClaim">绑定已有账号</el-button>
        </div>
      </template>
    </el-alert>

    <!-- 账号信息 + 绑定入口 -->
    <el-card v-if="me">
      <template #header>
        <div class="pch-me__head">
          <span>账号信息</span>
          <div class="pch-me__actions">
            <el-button size="small" @click="router.push('/mod-auth')">地图模组授权码</el-button>
          </div>
        </div>
      </template>
      <div class="pch-me__account">
        <p><strong>账号 ID：</strong>{{ me.account.id }}</p>
        <p><strong>用户名：</strong>{{ me.account.username ?? '(未设置)' }}</p>
        <p>
          <label v-if="editingName" for="me-nickname">昵称</label>
          <strong v-else>昵称：</strong>
          <span v-if="!editingName">{{ me.account.display_name ?? '(未设置，显示游戏名)' }}</span>
          <el-input
            v-else
            id="me-nickname"
            v-model="displayNameInput"
            size="small"
            class="pch-me__nickname"
            maxlength="64"
            placeholder="用于项目贡献/拥有者显示"
            @keyup.enter="saveDisplayName"
          />
          <el-button v-if="!editingName" link type="primary" size="small" style="margin-left: 8px;" @click="startEditName">修改</el-button>
          <template v-else>
            <el-button type="primary" size="small" :loading="savingName" @click="saveDisplayName">保存</el-button>
            <el-button size="small" @click="cancelEditName">取消</el-button>
          </template>
        </p>
        <p><strong>角色：</strong>{{ roleNames[me.account.role] ?? me.account.role }}</p>
        <p><strong>类型：</strong>{{ me.account.is_temporary ? '临时账号' : '永久账号' }}</p>
      </div>
    </el-card>

    <el-card v-if="me">
      <template #header>
        <div class="pch-me__head">
          <span>绑定的游戏身份</span>
          <el-button type="primary" size="small" @click="openBindDialog">绑定新身份</el-button>
        </div>
      </template>
      <ul v-if="hasPlayers" class="pch-me__players">
        <li v-for="player in me.players" :key="player.uuid">
          <div class="pch-me__player">
            <strong>{{ player.name }}</strong>
            <span v-if="player.uuid === me.active_uuid" class="pch-text-accent">当前身份</span>
            <span class="pch-muted">{{ roleNames[player.role] ?? player.role }}</span>
          </div>
          <details>
            <summary>查看 UUID</summary>
            <div class="pch-me__actions">
              <code class="pch-me__uuid">{{ player.uuid }}</code>
              <el-button size="small" :aria-label="`复制 ${player.name} 的 UUID`" @click="copyUuid(player.uuid)">复制 UUID</el-button>
            </div>
          </details>
        </li>
      </ul>
      <p v-else class="pch-muted">暂无绑定的游戏身份</p>
    </el-card>

    <!-- 当前施工项目（活跃加入；同一账号同时最多 1 个，后端约束；玩家专属） -->
    <el-card
      v-if="hasPlayers"
      header="当前施工项目"
      v-loading="myConstructionLoading"
    >
      <ErrorState
        v-if="constructionFailed"
        :message="myConstruction ? '施工项目未更新，以下为上次读取的内容' : '当前施工项目加载失败'"
        @retry="loadMyConstruction"
      />
      <div v-if="myConstruction && activeConstruction">
        <p>
          <strong>项目：</strong>{{ myConstruction.active.sheet_title ?? ('#' + activeConstruction) }}
        </p>
        <p v-if="myConstruction.active.joined_at">
          <strong>加入时间：</strong>{{ formatTime(myConstruction.active.joined_at) }}
        </p>
        <p>
          <strong>加入来源：</strong>
          <el-tag size="small" :type="myConstruction.active.join_source === 'auto' ? 'info' : 'success'">
            {{ myConstruction.active.join_source === 'auto' ? '自动（认领/上交触发）' : '手动加入' }}
          </el-tag>
        </p>
        <el-button type="danger" plain size="small" :loading="leavingConstruction" @click="onLeaveConstruction">退出施工</el-button>
      </div>
      <div v-else-if="myConstruction" class="pch-muted">
        当前未加入任何施工项目。在项目详情中点击「加入本项目施工」，或游戏内执行
        <code>!!PCH construction join</code> 加入。
      </div>
      <div v-else-if="myConstructionLoading" class="pch-muted">正在读取施工项目…</div>
    </el-card>

    <!-- 施工上报源（玩家自助切：影响「由谁替你统计施工方块净放置」；玩家专属） -->
    <el-card v-if="hasPlayers" header="施工上报源">
      <ErrorState
        v-if="sourceFailed"
        :message="constructionSource ? '上报源未更新，以下为上次读取的内容' : '施工上报源加载失败'"
        @retry="loadConstructionSource"
      />
      <p v-else-if="sourceLoading" class="pch-muted">正在读取上报源…</p>
      <div v-if="constructionSource">
        <p>
          <strong>当前：</strong>{{ describeSource(constructionSource.active) }}
          <el-tag
            v-if="constructionSource.active.source_type === 'client_mod'"
            size="small"
            type="success"
            style="margin-left: 8px;"
          >当前活跃</el-tag>
          <el-tag v-if="constructionSource.active.is_default" size="small" type="info" style="margin-left: 8px;">默认</el-tag>
        </p>
        <el-divider style="margin: 12px 0;" />
        <p style="margin-bottom: 8px;"><strong>切换</strong>（切到客户端 mod 后，官方追踪器将不再替你统计）：</p>
        <div style="display: flex; flex-direction: column; gap: 8px;">
          <el-radio-group v-model="sourceMode" aria-label="施工上报方式">
            <el-radio value="server">服务器上报（官方追踪器）</el-radio>
            <el-radio value="local">本地上报（客户端模组）</el-radio>
          </el-radio-group>
          <template v-if="sourceMode === 'local'">
            <!-- 有休眠源：列表 + 哨兵「新 mod_id」 -->
            <el-radio-group
              v-if="dormantSources.length > 0 || constructionSource.active.source_type === 'client_mod'"
              aria-label="客户端模组"
              v-model="localChoice"
              style="display: flex; flex-direction: column; gap: 4px; align-items: flex-start;"
            >
              <el-radio
                v-if="constructionSource.active.source_type === 'client_mod' && constructionSource.active.source_id"
                :value="constructionSource.active.source_id"
              >{{ constructionSource.active.source_id }}（当前）</el-radio>
              <el-radio
                v-for="src in dormantSources"
                :key="src.source_id"
                :value="src.source_id"
              >{{ src.source_id }}（最近活跃：{{ formatTime(src.last_active_at) }}）</el-radio>
              <el-radio :value="LOCAL_CHOICE_NEW">使用新模组</el-radio>
            </el-radio-group>
            <!-- 选中「使用新 mod_id」或休眠源为空 → 展开手填 -->
            <label v-if="localChoice === LOCAL_CHOICE_NEW" for="source-id">模组标识（mod_id）</label>
            <el-input
              v-if="localChoice === LOCAL_CHOICE_NEW"
              id="source-id"
              v-model="sourceIdInput"
              placeholder="由客户端模组提供"
              style="max-width: 360px;"
            />
          </template>
          <el-button type="primary" :loading="switchingSource" :disabled="sourceFailed || sourceLoading" style="width: fit-content;" @click="onSwitchSource">切换上报源</el-button>
        </div>
        <el-collapse v-if="constructionSource.history.length > 0" style="margin-top: 12px;">
          <el-collapse-item title="切换历史" name="history">
            <el-timeline>
              <el-timeline-item
                v-for="(h, idx) in constructionSource.history"
                :key="idx"
                :timestamp="h.switched_at"
                placement="top"
              >
                {{ (h.from_type ?? '无') }} → <strong>{{ h.to_type }}{{ h.to_id ? '/' + h.to_id : '' }}</strong>
                <span v-if="h.reason" class="pch-muted">（{{ h.reason }}）</span>
              </el-timeline-item>
            </el-timeline>
          </el-collapse-item>
        </el-collapse>
      </div>
    </el-card>

    <!-- 个人上报事件流水（accepted + 所有 skip 原因逐条落库；最近 50 条；迭代 5；玩家专属） -->
    <el-card v-if="me && hasPlayers">
      <template #header>
        <div class="pch-me__head">
          <span>我的上报历史</span>
          <el-button v-if="!eventsFailed" size="small" link :loading="reportEventsLoading" @click="loadReportEvents">刷新</el-button>
        </div>
      </template>
      <ErrorState
        v-if="eventsFailed"
        :message="reportEvents ? '上报历史未更新，以下为上次读取的内容' : '上报历史加载失败'"
        @retry="loadReportEvents"
      />
      <p v-if="reportEventsLoading && !reportEvents" class="pch-muted">正在读取上报历史…</p>
      <div v-if="reportEvents?.length === 0" class="pch-muted">
        暂无上报事件（含成功与被拒记录）。
      </div>
      <el-timeline v-else-if="reportEvents">
        <el-timeline-item
          v-for="(r, idx) in reportEvents"
          :key="idx"
          :timestamp="formatTime(r.recorded_at)"
          placement="top"
          :color="r.action === 'accepted' ? 'var(--pch-accent)' : 'var(--pch-redstone)'"
        >
          <strong>{{ r.sheet_title || (r.sheet_id ? '项目 #' + r.sheet_id : '未归因') }}</strong>
          <template v-if="r.action === 'accepted'">
            <span class="pch-inline-gap pch-text-accent">+{{ r.net_delta ?? 0 }}</span>
          </template>
          <template v-else>
            <span class="pch-inline-gap pch-text-danger">被拒：{{ r.reason }}</span>
            <span v-if="r.net_delta !== null && r.net_delta !== 0" class="pch-note pch-inline-gap">（尝试 {{ r.net_delta }}）</span>
          </template>
          <span v-if="r.registry_id" class="pch-registry pch-inline-gap">{{ r.registry_id }}</span>
        </el-timeline-item>
      </el-timeline>
    </el-card>

    <!-- 绑定新身份对话框（game_init：游戏 !!PCH bind 出码 → Web 输码） -->
    <el-dialog v-model="showBindDialog" title="绑定新游戏身份" width="min(460px, calc(100vw - 32px))">
      <p class="pch-muted pch-lead">
        将游戏身份绑定到 <strong>{{ me?.account.username || ('账号 #' + me?.account.id) }}</strong>。
        在游戏内执行 <code>!!PCH bind</code> 获取绑定码
      </p>
      <el-form label-position="top" @submit.prevent="onConfirmBind">
        <el-form-item label="6 位绑定码">
          <el-input
            v-model="bindCode"
            autocomplete="one-time-code"
            maxlength="6"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showBindDialog = false">取消</el-button>
        <el-button type="primary" :loading="binding" @click="onConfirmBind">确认绑定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.pch-me {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  overflow-wrap: anywhere;
}

.pch-me__head,
.pch-me__actions,
.pch-me__player {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.pch-me__head {
  justify-content: space-between;
}

.pch-me__account,
.pch-me__players {
  display: grid;
  gap: 8px;
}

.pch-me__actions .el-button + .el-button {
  margin-left: 0;
}

.pch-me__nickname {
  max-width: 200px;
  margin: 0 8px;
}

.pch-me__players {
  margin: 0;
  padding: 0;
  list-style: none;
}

.pch-me__players li + li {
  padding-top: 12px;
  border-top: 1px solid var(--pch-hairline);
}

.pch-me__players summary {
  cursor: pointer;
  width: fit-content;
  padding: 4px 0;
  color: var(--pch-text-muted);
}

.pch-me__uuid {
  user-select: all;
}

.pch-me :deep(.pch-error) {
  padding: 12px;
  margin-bottom: 8px;
}

@media (max-width: 600px) {
  .pch-me :deep(.el-button),
  .pch-me :deep(.el-input__wrapper) {
    min-height: 40px;
  }

  .pch-me__players summary {
    padding: 10px 0;
  }

  .pch-me :deep(.el-radio) {
    white-space: normal;
    min-height: 40px;
    height: auto;
    margin-right: 0;
    max-width: 100%;
  }
}
</style>

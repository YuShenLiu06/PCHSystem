<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  fetchLedger,
  adminAdjust,
  searchScoringPlayers,
  LIMIT_OPTIONS,
  type ScoreLedgerEntry,
  type ScoreReason,
  type PlayerOption,
} from '../../api/scoring'
import { notifyOk, notifyWarn, notifyErr } from '../../composables/useNotify'
import { useCompactLayout } from '../../composables/useCompactLayout'
import { confirmAction } from '../../composables/useConfirm'
import { extractApiError } from '../../utils/error'
import PageHeader from '../../components/layout/PageHeader.vue'
import EmptyState from '../../components/feedback/EmptyState.vue'
import ErrorState from '../../components/feedback/ErrorState.vue'
import ScoringBalances from './ScoringBalances.vue'
// reason 中文标签迁至 ScoreLedgerTable（流水 tab 与下钻抽屉共用，DRY）
import ScoreLedgerTable, { REASON_LABEL } from './ScoreLedgerTable.vue'

const compact = useCompactLayout(960)
const DEBIT_REASONS: ReadonlySet<string> = new Set(['manual_adj', 'season_reset'])
const REASON_OPTIONS: ReadonlyArray<{ value: ScoreReason; label: string; sign: '+' | '−' }> = (
  Object.entries(REASON_LABEL) as Array<[ScoreReason, string]>
).map(([value, label]) => ({ value, label, sign: DEBIT_REASONS.has(value) ? '−' : '+' }))

// skip_reason → 中文（§4 全集；面板单条提交只需逐条提示）
const SKIP_REASON_LABEL: Record<string, string> = {
  'player not found': '玩家不存在',
  'player not bound to a web account': '玩家未绑定 Web 账号',
  'sheet not found': '关联项目不存在',
  'insufficient balance': '余额不足（未开透支）',
  'idempotency key conflict': '幂等键冲突',
}

function playerLabel(p: PlayerOption): string {
  return p.display_name && p.display_name !== p.player_name
    ? `${p.display_name}（${p.player_name}）`
    : p.player_name
}

// --- 筛选 + 流水查询（服务端分页） ---

const filterPlayerUuid = ref<string | undefined>()
const playerOptions = ref<PlayerOption[]>([])
const playerSearchLoading = ref(false)
const since = ref<Date>()
const until = ref<Date>()
const limit = ref<number>(50)
const appliedFilters = ref<{ player_uuid?: string; since?: string; until?: string }>({})
const hasFilters = computed(() => Object.values(appliedFilters.value).some(Boolean))

const page = ref(1)
const entries = ref<ScoreLedgerEntry[]>([])
const total = ref(0)
const loading = ref(false)
const loadError = ref('')
const isFirstLoad = ref(true)
let ledgerRequest = 0

async function load(): Promise<void> {
  const request = ++ledgerRequest
  loading.value = true
  try {
    const data = await fetchLedger({
      ...appliedFilters.value,
      page: page.value,
      limit: limit.value,
    })
    if (request !== ledgerRequest) return
    entries.value = data.items
    total.value = data.total
    loadError.value = ''
  } catch (e: unknown) {
    if (request !== ledgerRequest) return
    loadError.value = extractApiError(e) ?? '加载积分流水失败'
  } finally {
    if (request === ledgerRequest) {
      loading.value = false
      isFirstLoad.value = false
    }
  }
}

function onQuery(): void {
  if (since.value && until.value && since.value >= until.value) {
    notifyWarn('截止时间须晚于起始时间')
    return
  }
  appliedFilters.value = {
    player_uuid: filterPlayerUuid.value || undefined,
    since: since.value?.toISOString(),
    until: until.value?.toISOString(),
  }
  onPageSizeChange()
}

function onPageSizeChange(): void {
  page.value = 1
  void load()
}

function onReset(): void {
  filterPlayerUuid.value = undefined
  playerOptions.value = []
  since.value = undefined
  until.value = undefined
  limit.value = 50
  onQuery()
}

// --- 双 tab（积分流水 / 玩家积分）：刷新与调分联动只作用于当前 tab ---

const activeTab = ref<'ledger' | 'balances'>('ledger')
const balancesRef = ref<InstanceType<typeof ScoringBalances>>()

function onRefresh(): void {
  if (activeTab.value === 'ledger') void load()
  else void balancesRef.value?.load()
}

/** 调分成功后刷当前 tab（流水最新一条在第 1 页，id DESC） */
function refreshActiveTab(): void {
  if (activeTab.value === 'ledger') {
    page.value = 1
    void load()
  } else {
    void balancesRef.value?.load()
  }
}

async function onSearchPlayers(q: string): Promise<void> {
  if (!q.trim()) {
    playerOptions.value = []
    return
  }
  playerSearchLoading.value = true
  try {
    playerOptions.value = await searchScoringPlayers(q.trim())
  } catch (e: unknown) {
    playerOptions.value = [] // 联想失败清空候选，不阻塞筛选
    notifyErr(e, '玩家联想失败')
  } finally {
    playerSearchLoading.value = false
  }
}

// --- 调分弹窗（单条；方向由 reason 定，对齐后端 admin/adjust 契约） ---

const adjustVisible = ref(false)
const submitting = ref(false)
const adjustForm = reactive({
  player_uuid: '',
  reason: 'manual_adj' as ScoreReason,
  amount: 1,
  sheet_id: undefined as number | undefined,
  note: '',
  notify: true,
  allow_overdraft: false,
})
// 弹窗内独立联想候选（与筛选候选互不串选）
const adjustOptions = ref<PlayerOption[]>([])
const adjustSearchLoading = ref(false)

const isDebitReason = computed(() => DEBIT_REASONS.has(adjustForm.reason))
const amountPreview = computed(() => {
  const n = Number(adjustForm.amount)
  if (!Number.isFinite(n) || n <= 0) return ''
  return isDebitReason.value ? `将 −${n.toFixed(2)} 积分` : `将 +${n.toFixed(2)} 积分`
})

function openAdjust(): void {
  Object.assign(adjustForm, {
    player_uuid: '',
    reason: 'manual_adj',
    amount: 1,
    sheet_id: undefined,
    note: '',
    notify: true,
    allow_overdraft: false,
  })
  adjustOptions.value = []
  adjustVisible.value = true
}

async function onAdjustSearchPlayers(q: string): Promise<void> {
  if (!q.trim()) {
    adjustOptions.value = []
    return
  }
  adjustSearchLoading.value = true
  try {
    adjustOptions.value = await searchScoringPlayers(q.trim())
  } catch (e: unknown) {
    adjustOptions.value = []
    notifyErr(e, '玩家联想失败')
  } finally {
    adjustSearchLoading.value = false
  }
}

async function onAdjustSubmit(): Promise<void> {
  if (submitting.value) return
  if (!adjustForm.player_uuid) {
    notifyWarn('请选择玩家')
    return
  }
  if (!(adjustForm.amount > 0)) {
    notifyWarn('积分数量须为正数')
    return
  }
  const amount = adjustForm.amount.toFixed(2) // 恒正字符串（≤2 位小数），方向由 reason 定
  const target = adjustOptions.value.find((o) => o.player_uuid === adjustForm.player_uuid)
  const name = target ? playerLabel(target) : adjustForm.player_uuid
  const { player_uuid, reason, sheet_id, notify } = adjustForm
  const note = adjustForm.note.trim()
  const debit = isDebitReason.value
  const allow_overdraft = debit && adjustForm.allow_overdraft
  const action = `${debit ? '扣除' : '增加'} ${amount} 积分`
  submitting.value = true
  try {
    const confirmed = await confirmAction({
      title: '核对积分变动',
      message: [
        `玩家　${name}`,
        `变动　${action}（${REASON_LABEL[reason]}）`,
        `项目　${sheet_id ? '#' + sheet_id : '未关联'}`,
        `站内通知　${notify ? '发送' : '不发送'}`,
        debit && (allow_overdraft ? '允许透支，余额可能变成负数' : '余额不足时不扣除'),
        note && `备注　${note}`,
        '入账后将永久保留这条流水',
      ].filter(Boolean).join('\n'),
      confirmText: action,
      danger: debit,
    })
    if (!confirmed) return
    const result = await adminAdjust({
      items: [{
        player_uuid, amount, reason, sheet_id: sheet_id ?? null,
        note: note || null, idempotency_key: crypto.randomUUID(),
      }],
      notify,
      allow_overdraft,
    })
    const r = result.results[0]
    if (r.accepted) {
      adjustVisible.value = false
      notifyOk(
        r.idempotent_replay
          ? '该调整此前已生效（幂等回放），未重复记账'
          : `已调整，调整后余额 ${r.entry?.balance_after ?? '—'}`,
      )
      refreshActiveTab()
    } else {
      // 恒 200 逐条结算：skip 非异常，warn 提示原因
      notifyWarn(`未生效：${SKIP_REASON_LABEL[r.skip_reason ?? ''] ?? r.skip_reason ?? '未知原因'}`)
    }
  } catch (e: unknown) {
    notifyErr(e, '调整失败')
  } finally {
    submitting.value = false
  }
}

onMounted(load)
</script>

<template>
  <PageHeader title="积分管理">
    <template #actions>
      <el-button @click="onRefresh">刷新</el-button>
      <el-button type="primary" @click="openAdjust">调整积分</el-button>
    </template>
  </PageHeader>

  <el-tabs v-model="activeTab">
    <el-tab-pane label="积分流水" name="ledger">
      <el-form label-position="top" class="ledger-filters" @submit.prevent="onQuery">
        <el-form-item label="玩家" class="player-filter">
          <el-select
            v-model="filterPlayerUuid"
            filterable remote clearable placeholder="搜索玩家名或昵称"
            :remote-method="onSearchPlayers" :loading="playerSearchLoading"
          >
            <el-option
              v-for="p in playerOptions"
              :key="p.player_uuid" :value="p.player_uuid" :label="playerLabel(p)"
            />
          </el-select>
        </el-form-item>
        <details class="date-filter">
          <summary>时间筛选<span v-if="since || until" class="pch-note">（已选）</span></summary>
          <div class="date-fields">
            <el-form-item label="起始（含）">
              <el-date-picker v-model="since" type="datetime" placeholder="选择起始时间" />
            </el-form-item>
            <el-form-item label="截止（不含）">
              <el-date-picker v-model="until" type="datetime" placeholder="选择截止时间" />
            </el-form-item>
          </div>
        </details>
        <div class="filter-actions">
          <el-button text v-if="hasFilters || filterPlayerUuid || since || until || limit !== 50" @click="onReset">重置</el-button>
          <el-button native-type="submit" :loading="loading">查询</el-button>
        </div>
      </el-form>

      <el-skeleton v-if="isFirstLoad" :rows="6" animated />

      <ErrorState v-else-if="loadError" :message="loadError" @retry="load" />

      <EmptyState
        v-else-if="entries.length === 0"
        class="ledger-empty"
        :title="hasFilters ? '没有符合条件的流水' : '暂无积分流水'"
      />

      <template v-else>
        <div v-loading="loading" class="ledger-table">
          <ScoreLedgerTable :entries="entries" />
        </div>
        <div class="ledger-footer">
          <span v-if="compact" class="pch-note footer-count">共 {{ total }} 笔</span>
          <el-select aria-label="每页流水数" v-model="limit" class="ledger-limit" @change="onPageSizeChange">
            <el-option v-for="n in LIMIT_OPTIONS" :key="n" :value="n" :label="n + ' 笔/页'" />
          </el-select>
          <el-pagination
            v-model:current-page="page"
            :layout="compact ? 'prev, pager, next' : 'total, prev, pager, next, jumper'"
            :pager-count="5" :size="compact ? 'small' : 'default'"
            :total="total" :page-size="limit" @current-change="load"
          />
        </div>
      </template>
    </el-tab-pane>

    <el-tab-pane label="玩家积分" name="balances" lazy>
      <ScoringBalances ref="balancesRef" />
    </el-tab-pane>
  </el-tabs>

  <el-dialog
    v-model="adjustVisible" title="调整积分" width="min(480px, calc(100vw - 32px))"
    :show-close="!submitting" :close-on-press-escape="!submitting" :close-on-click-modal="!submitting"
  >
    <el-form :label-position="compact ? 'top' : 'right'" label-width="88px" class="adjust-form" :disabled="submitting" @submit.prevent="onAdjustSubmit">
      <el-form-item label="玩家" required>
        <el-select
          v-model="adjustForm.player_uuid"
          filterable
          remote
          clearable
          placeholder="搜索玩家名或昵称"
          :remote-method="onAdjustSearchPlayers"
          :loading="adjustSearchLoading"
          class="pch-scoring__full"
        >
          <el-option
            v-for="p in adjustOptions"
            :key="p.player_uuid"
            :value="p.player_uuid"
            :label="playerLabel(p)"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="原因" required>
        <el-select v-model="adjustForm.reason" class="pch-scoring__full">
          <el-option
            v-for="opt in REASON_OPTIONS"
            :key="opt.value"
            :value="opt.value"
            :label="`${opt.label}（${opt.sign}）`"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="数量" required>
        <el-input-number
          v-model="adjustForm.amount"
          :min="0.01"
          :precision="2"
          :step="1"
          class="pch-scoring__full"
        />
        <span v-if="amountPreview" class="pch-scoring__preview" role="status">{{ amountPreview }}</span>
      </el-form-item>
      <el-form-item label="关联项目（可选）">
        <el-input-number
          v-model="adjustForm.sheet_id"
          :min="1"
          :step="1"
          placeholder="项目编号"
          class="pch-scoring__full"
        />
      </el-form-item>
      <el-form-item label="备注（可选）">
        <el-input
          v-model="adjustForm.note"
          maxlength="200"
          show-word-limit
          placeholder="例如，回收误发积分"
        />
      </el-form-item>
      <el-form-item label="站内通知">
        <el-switch v-model="adjustForm.notify" aria-label="发送站内通知" />
      </el-form-item>
      <el-form-item v-if="isDebitReason" label="允许透支">
        <div class="pch-scoring__overdraft">
          <el-switch v-model="adjustForm.allow_overdraft" aria-label="允许透支" />
          <span>开启后余额不足仍可扣成负数</span>
        </div>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button :disabled="submitting" @click="adjustVisible = false">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="onAdjustSubmit">
        核对调整
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.ledger-filters {
  padding: 12px 0;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--pch-hairline);
}
.ledger-filters, .date-fields, .filter-actions, .ledger-footer {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  align-items: end;
}
.ledger-filters .el-form-item { margin: 0; }
.player-filter { width: min(100%, 280px); }
.filter-actions { gap: 4px; }
.filter-actions .el-button { margin: 0; }
.date-filter summary { cursor: pointer; min-height: 36px; padding: 8px 0; width: fit-content; }
.date-fields :deep(.el-input) { width: 100%; }
.date-fields .el-form-item { max-width: 100%; width: 224px; }
.ledger-filters ~ .ledger-empty { padding-block: 24px; }
.ledger-table { min-width: 0; overflow-x: auto; }
.ledger-footer { justify-content: end; align-items: center; margin-top: 16px; }
.ledger-limit { width: 108px; }
.footer-count { margin-right: auto; }
.pch-scoring__full { width: 100%; }
.pch-scoring__preview {
  line-height: 1.5;
  color: var(--pch-text-muted);
  font-variant-numeric: tabular-nums;
  font-size: var(--pch-text-sm);
}
.pch-scoring__overdraft {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
  line-height: 1.5;
}
@media (max-width: 640px) {
  .player-filter, .date-filter[open] { width: 100%; }
  .filter-actions { margin-inline-start: auto; }
  .ledger-footer .el-pagination { flex-basis: 100%; justify-content: center; }
  .adjust-form :deep(.el-form-item) { margin-bottom: 12px; }
  .adjust-form :deep(.el-form-item__label) { margin-bottom: 4px; }
}
</style>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import {
  fetchBalances,
  fetchLedger,
  LIMIT_OPTIONS,
  type ScoreBalanceRow,
  type ScoreLedgerEntry,
} from '../../api/scoring'
import { useCompactLayout } from '../../composables/useCompactLayout'
import { notifyErr } from '../../composables/useNotify'
import { extractApiError } from '../../utils/error'
import EmptyState from '../../components/feedback/EmptyState.vue'
import ErrorState from '../../components/feedback/ErrorState.vue'
import ScoreLedgerTable from './ScoreLedgerTable.vue'

// 「玩家积分」tab：全账号余额排名（后端 GET /v1/scoring/admin/balances，
// 排序 balance DESC + account_id 稳定序；行 = 有绑定玩家的 WebAccount，R-5）。
// 自含加载与分页，经 defineExpose(load) 供父页「刷新 / 调分后联动」调用；
// 行点击下钻该账号积分流水抽屉（ledger 特权 account_id 过滤，与 player_uuid 互斥）。

const page = ref(1)
const limit = ref(50)
const compact = useCompactLayout(960)
const rows = ref<ScoreBalanceRow[]>([])
const total = ref(0)
const loading = ref(false)
const loadError = ref('')
const isFirstLoad = ref(true)
let balancesRequest = 0

async function load(): Promise<void> {
  const request = ++balancesRequest
  loading.value = true
  try {
    const data = await fetchBalances({ page: page.value, limit: limit.value })
    if (request !== balancesRequest) return
    rows.value = data.items
    total.value = data.total
    loadError.value = ''
  } catch (e: unknown) {
    if (request !== balancesRequest) return
    loadError.value = extractApiError(e) ?? '加载玩家积分失败'
  } finally {
    if (request === balancesRequest) {
      loading.value = false
      isFirstLoad.value = false
    }
  }
}

function onLimitChange(): void {
  page.value = 1
  void load()
}

/** 全局排名 = 跨页连续序（后端只回当页行，名次由 (page-1)*limit + 行序推得） */
function rankOf(index: number): number {
  return (page.value - 1) * limit.value + index + 1
}

// --- 下钻抽屉：行点击看该账号积分流水（自含一套页码 / 状态，与主表互不干扰） ---

const drawerVisible = ref(false)
const drawerRow = ref<ScoreBalanceRow | null>(null)
const dPage = ref(1)
const dLimit = ref(50)
const dEntries = ref<ScoreLedgerEntry[]>([])
const dTotal = ref(0)
const dLoading = ref(false)
const dError = ref('')
const dFirstLoad = ref(true)
let drawerRequest = 0

async function loadDrawer(): Promise<void> {
  if (!drawerRow.value) return
  const request = ++drawerRequest
  dLoading.value = true
  try {
    const data = await fetchLedger({
      account_id: drawerRow.value.account_id,
      page: dPage.value,
      limit: dLimit.value,
    })
    if (request !== drawerRequest || !drawerVisible.value) return
    dEntries.value = data.items
    dTotal.value = data.total
    dError.value = ''
  } catch (e: unknown) {
    if (request !== drawerRequest || !drawerVisible.value) return
    dError.value = extractApiError(e) ?? '加载玩家流水失败'
    notifyErr(e, '加载玩家流水失败')
  } finally {
    if (request === drawerRequest) {
      dLoading.value = false
      dFirstLoad.value = false
    }
  }
}

/** 行点击：记录账号、页码归 1、清旧数据后重查（重开即重载） */
function openDrilldown(row: ScoreBalanceRow): void {
  drawerRow.value = row
  dPage.value = 1
  dEntries.value = []
  dTotal.value = 0
  dError.value = ''
  dFirstLoad.value = true
  drawerVisible.value = true
  void loadDrawer()
}

function onDrawerLimitChange(): void {
  dPage.value = 1
  void loadDrawer()
}

/** 主表行 hover 手型（经 row-class-name 落到 el-table 内部 tr 上） */
function rowClassName(): string {
  return 'pch-balances__row'
}

defineExpose({ load })

onMounted(load)
</script>

<template>
  <el-skeleton v-if="isFirstLoad" :rows="6" animated />

  <ErrorState
    v-else-if="loadError"
    :message="loadError"
    @retry="load"
  />

  <EmptyState
    v-else-if="rows.length === 0"
    title="暂无玩家积分"
    hint="玩家绑定 Web 账号后会出现在这里。"
  />

  <template v-else>
    <div v-if="compact" v-loading="loading">
      <button v-for="(row, i) in rows" :key="row.account_id" type="button" class="balance"
        @click="openDrilldown(row)">
        <span><span class="pch-note">{{ rankOf(i) }}</span>　{{ row.display_name }} <small class="pch-note">#{{ row.account_id }}</small></span>
        <strong :class="{ 'pch-text-danger': row.balance.startsWith('-') }">{{ row.balance }}</strong>
        <span class="pch-note">{{ row.player_names.join('、') }}</span>
        <span class="link">查看 {{ row.entries_count }} 笔流水</span>
        <small v-if="row.last_entry_at" class="balance-date pch-note">最近变动 {{ new Date(row.last_entry_at).toLocaleString() }}</small>
      </button>
    </div>
    <el-table
      v-else v-loading="loading"
      :data="rows"
      :row-class-name="rowClassName"
      @row-click="openDrilldown"
    >
      <el-table-column label="排名" width="80" align="center" class-name="pch-mono-col">
        <template #default="{ $index }">{{ rankOf($index) }}</template>
      </el-table-column>
      <el-table-column prop="account_id" label="账号" width="90" class-name="pch-mono-col" />
      <el-table-column prop="display_name" label="显示名" min-width="120" show-overflow-tooltip />
      <el-table-column label="玩家名" min-width="180" show-overflow-tooltip>
        <template #default="{ row }">{{ row.player_names.join('、') }}</template>
      </el-table-column>
      <el-table-column label="余额" width="120" align="right" class-name="pch-mono-col">
        <template #default="{ row }">
          <span :class="{ 'pch-text-danger': row.balance.startsWith('-') }">{{ row.balance }}</span>
        </template>
      </el-table-column>
      <el-table-column label="流水" width="112" align="right">
        <template #default="{ row }">
          <button type="button" class="link" :aria-label="row.display_name + '，查看 ' + row.entries_count + ' 笔流水'"
            @click.stop="openDrilldown(row)">查看 {{ row.entries_count }} 笔</button>
        </template>
      </el-table-column>
      <el-table-column label="最近变动" width="180" class-name="pch-mono-col">
        <template #default="{ row }">
          {{ row.last_entry_at ? new Date(row.last_entry_at).toLocaleString() : '—' }}
        </template>
      </el-table-column>
    </el-table>

    <div class="pch-balances__footer">
      <span v-if="compact" class="pch-note footer-count">共 {{ total }} 个账号</span>
      <el-select aria-label="每页玩家数" v-model="limit" class="pch-balances__limit-select" @change="onLimitChange">
        <el-option v-for="n in LIMIT_OPTIONS" :key="n" :value="n" :label="`${n} 条/页`" />
      </el-select>
      <el-pagination
        v-if="total > 0"
        v-model:current-page="page"
        :layout="compact ? 'prev, pager, next' : 'total, prev, pager, next, jumper'" :pager-count="5" :size="compact ? 'small' : 'default'"
        :total="total"
        :page-size="limit"
        @current-change="load"
      />
    </div>
  </template>

  <!-- 行点击下钻：标题 = 显示名 + 余额（负数 danger，同主表）；正文 = 该账号流水 -->
  <el-drawer v-model="drawerVisible" title="玩家积分流水" size="min(940px, 100vw)" class="pch-balances__drawer">
    <template #header>
      <div v-if="drawerRow" class="pch-balances__drawer-head">
        <span class="pch-balances__drawer-name">{{ drawerRow.display_name }}</span>
        <el-tag
          :type="drawerRow.balance.startsWith('-') ? 'danger' : 'info'"
          size="small"
          effect="plain"
        >
          余额 {{ drawerRow.balance }}
        </el-tag>
      </div>
    </template>

    <el-skeleton v-if="dFirstLoad" :rows="6" animated />

    <ErrorState
      v-else-if="dError"
      :message="dError"
      @retry="loadDrawer"
    />

    <EmptyState
      v-else-if="dEntries.length === 0"
      title="该账号暂无积分流水"
    />

    <template v-else>
      <div v-loading="dLoading" class="drawer-table">
        <ScoreLedgerTable :entries="dEntries" />
      </div>

      <div class="pch-balances__footer">
        <span v-if="compact" class="pch-note footer-count">共 {{ dTotal }} 笔</span>
        <el-select
          aria-label="每页流水数" v-model="dLimit"
          class="pch-balances__limit-select"
          @change="onDrawerLimitChange"
        >
          <el-option v-for="n in LIMIT_OPTIONS" :key="n" :value="n" :label="`${n} 条/页`" />
        </el-select>
        <el-pagination
          v-if="dTotal > 0"
          v-model:current-page="dPage"
          :layout="compact ? 'prev, pager, next' : 'total, prev, pager, next, jumper'" :pager-count="5" :size="compact ? 'small' : 'default'"
          :total="dTotal"
          :page-size="dLimit"
          @current-change="loadDrawer"
        />
      </div>
    </template>
  </el-drawer>
</template>

<style scoped>
/* 行可点（el-table 内部 tr，需 :deep 穿透 scoped） */
:deep(.pch-balances__row) {
  cursor: pointer;
}

.pch-balances__footer {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 12px;
  margin-top: 16px;
}

.pch-balances__limit-select {
  width: 108px;
}

.pch-balances__drawer-head {
  display: flex;
  align-items: center;
  gap: 12px;
}

.pch-balances__drawer-name {
  color: var(--pch-text-strong);
  font-size: var(--pch-text-md);
}

.link, .balance {
  border: 0;
  background: transparent;
  font: inherit;
  color: var(--pch-accent);
  cursor: pointer;
}
.balance {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  width: 100%;
  padding: 12px 4px;
  text-align: left;
  color: var(--pch-text);
  gap: 4px 12px;
  border-bottom: 1px solid var(--pch-hairline);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.balance strong, .balance .link { text-align: right; }
.balance-date { grid-column: 1 / -1; }
.pch-balances__drawer-name { overflow-wrap: anywhere; }
.link { min-height: 32px; }
.link:hover { text-decoration: underline; }
.balance:hover { background: var(--pch-bg-raised); }
.drawer-table { min-width: 0; overflow: auto; }
.footer-count { margin-right: auto; }
@media (max-width: 640px) {
  .pch-balances__footer .el-pagination { flex-basis: 100%; justify-content: center; }
}
</style>

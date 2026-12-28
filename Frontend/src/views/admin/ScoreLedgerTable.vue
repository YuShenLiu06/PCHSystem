<script lang="ts">
import type { ScoreReason } from '../../api/scoring'

// reason → 中文（方向对齐后端 LEDGER_REASON_SIGN：前四入账 +、后二出账 −）。
// 放普通 <script> 以支持具名导出（<script setup> 不允许模块级导出），
// ScoringAdmin 的 REASON_OPTIONS 等下游均从这里取。
export const REASON_LABEL: Record<ScoreReason, string> = {
  collect: '收集',
  build_a: '建造 A',
  leader_bonus: '队长奖励',
  settle: '结算',
  manual_adj: '手动修正',
  season_reset: '赛季重置',
}
</script>

<script setup lang="ts">
import { useCompactLayout } from '../../composables/useCompactLayout'
import type { ScoreLedgerEntry } from '../../api/scoring'

// 积分流水纯展示表（DRY）：ScoringAdmin 流水 tab 与 ScoringBalances 下钻抽屉共用。
// 加载 / 空态 / 错误态 / 分页由父级管理，本组件只负责把 entries 画出来。
const compact = useCompactLayout(960)
defineProps<{ entries: ScoreLedgerEntry[] }>()
</script>

<template>
  <div v-if="compact">
    <details v-for="row in entries" :key="row.id" class="entry">
      <summary>
        <span class="entry-meta">
          <span>{{ REASON_LABEL[row.reason] ?? row.reason }}</span>
          <span class="pch-note">{{ new Date(row.created_at).toLocaleString() }} · #{{ row.account_id }}</span>
        </span>
        <span class="entry-amounts">
          <strong :class="row.delta.startsWith('-') ? 'pch-text-danger' : 'pch-text-accent'">
            {{ row.delta.startsWith('-') ? row.delta : '+' + row.delta }}
          </strong>
          <span>余额 {{ row.balance_after }}</span>
        </span>
      </summary>
      <p class="entry-detail">{{ row.sheet_id ? '项目 #' + row.sheet_id : '未关联项目' }}</p>
      <p v-if="row.note" class="entry-detail">{{ row.note }}</p>
    </details>
  </div>
  <el-table v-else :data="entries">
    <el-table-column label="时间" width="180" class-name="pch-mono-col">
      <template #default="{ row }">
        {{ new Date(row.created_at).toLocaleString() }}
      </template>
    </el-table-column>
    <el-table-column prop="account_id" label="账号" width="90" class-name="pch-mono-col" />
    <el-table-column label="变动" width="120" align="right" class-name="pch-mono-col">
      <template #default="{ row }">
        <span class="delta" :class="row.delta.startsWith('-') ? 'pch-text-danger' : 'pch-text-accent'">
          {{ row.delta.startsWith('-') ? row.delta : `+${row.delta}` }}
        </span>
      </template>
    </el-table-column>
    <el-table-column
      prop="balance_after"
      label="余额"
      width="110"
      align="right"
      class-name="pch-mono-col"
    />
    <el-table-column label="原因" width="110">
      <template #default="{ row }">
        {{ REASON_LABEL[row.reason as ScoreReason] ?? row.reason }}
      </template>
    </el-table-column>
    <el-table-column label="项目" width="90" align="center">
      <template #default="{ row }">{{ row.sheet_id ?? '—' }}</template>
    </el-table-column>
    <el-table-column prop="note" label="备注" min-width="160" show-overflow-tooltip>
      <template #default="{ row }">{{ row.note ?? '—' }}</template>
    </el-table-column>
  </el-table>
</template>

<style scoped>
.entry { border-bottom: 1px solid var(--pch-hairline); overflow-wrap: anywhere; }
.entry summary {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 8px;
  align-items: center;
  padding: 12px 4px;
  cursor: pointer;
  list-style: none;
}
.entry summary::-webkit-details-marker { display: none; }
.entry summary::before {
  content: '';
  width: 6px;
  height: 6px;
  border-bottom: 1px solid var(--pch-text-muted);
  border-right: 1px solid var(--pch-text-muted);
  transform: rotate(-45deg);
}
.entry[open] summary::before { transform: rotate(45deg); }
.entry-meta, .entry-amounts { display: grid; gap: 4px; }
.entry-amounts, .delta { font-variant-numeric: tabular-nums; }
.entry-amounts { text-align: right; }
.entry-detail { margin: 0 0 8px 20px; }
</style>

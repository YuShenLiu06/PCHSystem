<script setup lang="ts">
import { ref, computed, onBeforeUnmount, watch } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { usePolling } from '../../composables/usePolling'
import { extractApiError } from '../../utils/error'
import {
  getConstructionProgress,
  type ConstructionProgress,
} from '../../api/construction'
import TrendLineChart from '../../components/charts/TrendLineChart.vue'
import MaterialCompletionChart from '../../components/charts/MaterialCompletionChart.vue'
import ContributionPieChart from '../../components/charts/ContributionPieChart.vue'

const props = defineProps<{ sheetId: number }>()

const progress = ref<ConstructionProgress | null>(null)
const loading = ref(false)
const error_message = ref('')
let request_sequence = 0

async function load(background = false): Promise<void> {
  if (loading.value) return
  const id = props.sheetId
  const request = ++request_sequence
  const is_current = () => request === request_sequence && id === props.sheetId
  loading.value = true
  try {
    const result = await getConstructionProgress(id)
    if (!is_current()) return
    progress.value = result
    error_message.value = ''
  } catch (error: unknown) {
    if (!is_current()) return
    error_message.value = extractApiError(error) ?? '施工进度加载失败'
    if (background) throw error
  } finally {
    if (is_current()) loading.value = false
  }
}

watch(() => props.sheetId, () => {
  progress.value = null
  error_message.value = ''
  loading.value = false
  void load()
}, { immediate: true })

onBeforeUnmount(() => { request_sequence += 1 })
usePolling(() => load(true), { intervalMs: 5000, enabled: () => !loading.value })

const hasData = computed(
  () => !!progress.value && (progress.value.account_totals?.length ?? 0) > 0,
)

const accountNames = computed<Record<number, string>>(() => {
  const map: Record<number, string> = {}
  const p = progress.value
  if (!p) return map
  for (const t of p.account_totals ?? []) {
    map[t.account_id] = t.display_name
  }
  for (const b of p.breakdown ?? []) {
    if (!(b.account_id in map)) {
      map[b.account_id] = b.display_name
    }
  }
  return map
})

const auth = useAuthStore()
const myNetByRegistry = computed<Record<string, number>>(() => {
  const aid = auth.account?.id
  if (aid === undefined) return {}
  const map: Record<string, number> = {}
  for (const b of progress.value?.breakdown ?? []) {
    if (b.account_id === aid) {
      map[b.registry_id] = (map[b.registry_id] ?? 0) + b.net_qty
    }
  }
  return map
})

// slot 暴露的跨版本稳定子集（CLAUDE.md 约定）：timeline / completion / totals
const slotTimeline = computed(() => progress.value?.timeline ?? [])
const slotCompletion = computed(() => progress.value?.material_completion ?? [])
const slotTotals = computed(() => progress.value?.account_totals ?? [])

const chartStartTime = computed<string | null | undefined>(
  () => progress.value?.construction_started_at ?? null,
)
// 归档后的时间轴停在归档时间，施工中随每次刷新向前推进。
const chartEndTime = computed<string | null | undefined>(() => {
  const p = progress.value
  if (!p) return null
  return p.archived_at ?? new Date().toISOString()
})
</script>

<template>
  <div class="construction">
    <div v-if="error_message" class="progress-tools" role="status">
      <p>{{ hasData ? '刷新失败，正在显示上次加载的施工数据' : error_message }}</p>
      <el-button link type="primary" :disabled="loading" @click="load()">重试</el-button>
    </div>
    <p v-else-if="!progress" class="progress-note" role="status">正在读取施工进度</p>
    <div v-else class="progress-tools">
      <p v-if="!hasData">暂无施工记录</p>
      <el-button link :disabled="loading" @click="load()">刷新</el-button>
    </div>

    <slot
      v-if="hasData && progress"
      name="charts"
      :progress="progress"
      :timeline="slotTimeline"
      :completion="slotCompletion"
      :totals="slotTotals"
      :account-names="accountNames"
    >
      <section class="progress-chart">
        <h2>各玩家累计净放置量</h2>
        <TrendLineChart
          v-if="slotTimeline.length"
          :points="slotTimeline"
          :account-names="accountNames"
          :start-time="chartStartTime"
          :end-time="chartEndTime"
        />
        <p v-else class="progress-note">暂无时序数据</p>
      </section>

      <section class="progress-chart">
        <h2>材料完成度</h2>
        <MaterialCompletionChart
          v-if="slotCompletion.length"
          :items="slotCompletion"
          :my-net-by-registry="myNetByRegistry"
        />
        <p v-else class="progress-note">暂无材料完成度数据</p>
      </section>

      <section class="progress-chart">
        <h2>施工贡献与剩余量</h2>
        <ContributionPieChart :totals="slotTotals" :materials="slotCompletion" />
      </section>
    </slot>
  </div>
</template>

<style scoped>
.construction {
  min-width: 0;
}

.progress-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 12px;
}

.progress-tools .el-button {
  min-height: 32px;
  margin-inline-start: auto;
}

.progress-tools p,
.progress-note {
  margin: 0;
  color: var(--pch-text-muted);
  font-size: var(--pch-text-sm);
  overflow-wrap: anywhere;
}

.progress-note {
  padding: 8px 0;
}

.progress-chart {
  padding: 12px 0;
  border-top: 1px solid var(--pch-hairline);
}

.progress-chart h2 {
  margin: 0 0 8px;
  color: var(--pch-text-strong);
  font-size: 16px;
  font-weight: 600;
}

@media (max-width: 640px) {
  .progress-tools .el-button {
    min-height: 40px;
  }
}
</style>

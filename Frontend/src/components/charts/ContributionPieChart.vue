<script setup lang="ts">
import { computed } from 'vue'
import { use, type ComposeOption } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { PieChart, type PieSeriesOption } from 'echarts/charts'
import { TooltipComponent, type TooltipComponentOption } from 'echarts/components'
import VChart from 'vue-echarts'
import type { ProgressAccountTotal, ProgressMaterialItem } from '../../api/construction'
import QtyValue from '../QtyValue.vue'
import { useChartTheme } from '../../composables/useChartTheme'

use([CanvasRenderer, PieChart, TooltipComponent])

const props = defineProps<{
  totals: ProgressAccountTotal[]
  materials: ProgressMaterialItem[]
}>()

const theme = useChartTheme()
const completion = computed(() => {
  let need = 0
  let done = 0
  for (const item of props.materials) {
    need += item.need_qty
    done += Math.min(item.need_qty, Math.max(0, item.net_qty))
  }
  return { need, done, remaining: need - done }
})

const segments = computed(() => {
  const palette = theme.value.palette
  return props.totals.filter(t => t.net_qty > 0).map((t, index) => ({
    id: String(t.account_id),
    name: t.display_name,
    value: t.net_qty,
    itemStyle: { color: palette[index % palette.length] },
  }))
})
const total = computed(() => segments.value.reduce((sum, part) => sum + part.value, 0))
const nonPositive = computed(() => props.totals.filter(t => t.net_qty <= 0))

function percentage(value: number, denominator: number): string {
  if (value === 0) return '0%'
  if (value === denominator) return '100%'
  const percent = value / denominator * 100
  if (percent < 0.1) return '<0.1%'
  if (percent > 99.9) return '>99.9%'
  return percent.toFixed(1) + '%'
}

const option = computed<ComposeOption<PieSeriesOption | TooltipComponentOption>>(() => ({
  tooltip: { ...theme.value.tooltip, renderMode: 'richText', trigger: 'item' },
  series: [{
    type: 'pie',
    radius: ['48%', '80%'],
    label: { show: false },
    itemStyle: { borderColor: theme.value.panel, borderWidth: 2 },
    data: segments.value,
  }],
}))
</script>

<template>
  <p v-if="completion.need" class="completion">
    已完成 {{ completion.done }} / {{ completion.need }} 个（{{ percentage(completion.done, completion.need) }}） · 未完成 {{ completion.remaining }} 个
  </p>
  <p v-else class="pch-note">暂无材料需求，无法计算剩余量</p>
  <div class="contributions" :class="{ 'no-ring': !total }">
    <v-chart v-if="total" :option="option" autoresize class="ring" aria-hidden="true" />
    <div>
      <p v-if="total" class="pch-note">玩家占比仅按正净放置量计算，共 {{ total }} 个，不含未完成量</p>
      <p v-else class="pch-note">暂无正净放置量，无法计算玩家占比</p>
      <ul aria-label="玩家净放置量与占比">
        <li v-for="part in segments" :key="part.id">
          <span><i :style="{ backgroundColor: part.itemStyle.color }" />{{ part.name }}</span>
          <QtyValue :value="part.value" />
          <span>{{ percentage(part.value, total) }}</span>
        </li>
        <li v-for="player in nonPositive" :key="player.account_id">
          <span>{{ player.display_name }}</span>
          <span>{{ player.net_qty }} 个</span>
          <span class="pch-note">不计入</span>
        </li>
      </ul>
    </div>
  </div>
</template>

<style scoped>
.completion { font-variant-numeric: tabular-nums; margin-bottom: 8px; }
.contributions { display: grid; grid-template-columns: 240px minmax(0, 1fr); align-items: center; gap: 16px; }
.no-ring { grid-template-columns: minmax(0, 1fr); }
.ring { height: 216px; }
ul { list-style: none; margin: 0; padding: 0; }
li { display: grid; grid-template-columns: minmax(0, 1fr) auto 64px; gap: 8px; padding: 8px 0; border-bottom: 1px solid var(--pch-hairline); overflow-wrap: anywhere; }
li > :last-child { text-align: right; font-variant-numeric: tabular-nums; }
i { display: inline-block; width: 8px; height: 8px; margin-right: 8px; }
@media (max-width: 640px) {
  .contributions { grid-template-columns: minmax(0, 1fr); gap: 8px; font-size: var(--pch-text-sm); }
  .ring { height: 160px; }
}
</style>

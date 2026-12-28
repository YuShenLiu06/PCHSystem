<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { MyContributions } from '../../api/identity'
import { getMyReportEvents } from '../../api/construction'
import QtyValue from '../../components/QtyValue.vue'
import ErrorState from '../../components/feedback/ErrorState.vue'
import { display_date, use_panel } from './home'

const props = defineProps<{
  has_player: boolean
  summary?: MyContributions
  summary_loading: boolean
  summary_failed: boolean
}>()
const emit = defineEmits<{ reload: [] }>()
const route = useRoute()
const router = useRouter()
const {
  data: reports, failed: reports_failed, loading: reports_loading, load: load_reports,
} = use_panel(() => getMyReportEvents(50), props.has_player)
const mode = computed(() => {
  if (!props.has_player || route.query.tab === 'materials') return 'materials'
  return route.query.tab === 'all' ? 'all' : 'accepted'
})
function select_tab(tab: 'accepted' | 'materials' | 'all') {
  void router.replace({ query: { panel: 'contributions', tab } })
}
const events = computed(() => mode.value === 'all' ? reports.value
  : reports.value?.filter(r => r.action === 'accepted').slice(0, 10))
const refreshing = computed(() => props.summary_loading || reports_loading.value)
function refresh() {
  emit('reload')
  if (props.has_player) void load_reports()
}
const signed = new Intl.NumberFormat('zh-CN', { signDisplay: 'exceptZero' })
</script>

<template>
  <section class="home-panel" aria-label="贡献记录">
    <div class="switch" role="group" aria-label="贡献明细">
      <button v-if="has_player" type="button" :aria-pressed="mode === 'accepted'" @click="select_tab('accepted')">最近施工</button>
      <button type="button" :aria-pressed="mode === 'materials'" @click="select_tab('materials')">材料交付</button>
      <button v-if="has_player" type="button" :aria-pressed="mode === 'all'" @click="select_tab('all')">上报历史</button>
      <el-button link :loading="refreshing" @click="refresh">刷新</el-button>
    </div>
    <template v-if="mode === 'materials'">
      <ErrorState v-if="summary_failed"
        :message="summary ? '材料交付未更新，以下为上次读取的内容' : '材料交付加载失败'"
        @retry="emit('reload')" />
      <p v-if="!summary && summary_loading" role="status" class="panel-empty">正在读取材料交付…</p>
      <template v-if="summary?.materials.length">
        <p class="panel-note">按清单行更新时间排列，数量为你在该行的累计交付。</p>
        <ul>
          <li v-for="(item, i) in summary.materials" :key="i">
            <div>
              <RouterLink :to="'/sheets/' + item.sheet_id + '?tab=materials'">{{ item.sheet_title }}</RouterLink>
              <p class="panel-note">{{ item.item_name }}</p>
            </div>
            <div class="amount">
              <strong>{{ item.quantity.toLocaleString('zh-CN') }} 个</strong>
              <p v-if="item.quantity >= 64"><QtyValue :value="item.quantity" muted /></p>
            </div>
          </li>
        </ul>
      </template>
      <p v-else-if="summary" class="panel-empty">暂无材料交付记录</p>
    </template>
    <template v-else>
      <ErrorState v-if="reports_failed"
        :message="reports ? '上报历史未更新，以下为上次读取的内容' : '上报历史加载失败'"
        @retry="load_reports" />
      <p v-if="!events && reports_loading" class="panel-empty" role="status">正在读取上报记录…</p>
      <p v-else-if="events?.length === 0" class="panel-empty">
        {{ reports?.length ? '最近的上报中没有计入施工的记录' : '暂无施工上报记录' }}
      </p>
      <template v-else-if="events">
        <p v-if="mode === 'accepted'" class="panel-note">仅显示已计入的施工上报，时间为北京时间。</p>
        <p v-else class="panel-note">最近 {{ events.length }} 条上报，含未计入的记录</p>
        <ul>
          <li v-for="(event, i) in events" :key="i">
            <div>
              <RouterLink v-if="event.sheet_id" :to="'/sheets/' + event.sheet_id">
                {{ event.sheet_title || '项目 #' + event.sheet_id }}
              </RouterLink>
              <span v-else>未归因</span>
              <p v-if="mode === 'accepted' && event.item_name && event.item_name !== event.registry_id" class="panel-note">
                {{ event.item_name }}
              </p>
              <p v-else-if="event.registry_id" class="pch-registry">{{ event.registry_id }}</p>
              <p v-if="event.action === 'skipped'" class="reason">{{ event.reason }}</p>
            </div>
            <div class="amount">
              <strong v-if="event.action === 'accepted'" :class="{ 'pch-text-accent': (event.net_delta ?? 0) > 0 }">
                {{ event.net_delta === null ? '已计入' : signed.format(event.net_delta) + ' 方块' }}
              </strong>
              <strong v-else class="pch-text-danger">未计入{{ event.net_delta ? '（尝试 ' + event.net_delta + '）' : '' }}</strong>
              <time class="panel-note" :datetime="event.recorded_at">{{ display_date(event.recorded_at, true) }}</time>
            </div>
          </li>
        </ul>
      </template>
    </template>
  </section>
</template>

<style scoped>
.switch {
  display: flex;
  align-items: center;
  gap: 24px;
  flex-wrap: wrap;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--pch-hairline);
}
.switch .el-button { margin-left: auto; }
.switch button:not(.el-button) {
  margin-bottom: -1px;
  border: 0;
  border-bottom: 2px solid transparent;
  padding: 12px 0;
  background: transparent;
  font-size: var(--pch-text-base);
  cursor: pointer;
  color: var(--pch-text-muted);
}
.switch button:hover { color: var(--pch-text-strong); }
.switch button[aria-pressed='true'] {
  border-color: var(--pch-accent);
  color: var(--pch-accent);
  font-weight: 600;
}
ul { padding: 0; margin: 0; list-style: none; }
li {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 16px;
  padding: 12px 0;
}
li:last-child { padding-bottom: 0; }
li + li { border-top: 1px solid var(--pch-hairline-light); }
li a { color: var(--pch-text-strong); font-weight: 500; }
li a:hover { color: var(--pch-accent); }
.amount { display: grid; text-align: right; }
.amount strong { font-weight: 600; }
.reason { font-size: var(--pch-text-sm); }
@media (max-width: 640px) {
  .switch { gap: 0 12px; }
  li { gap: 8px; padding-block: 8px; }
  time { font-size: var(--pch-text-xs); }
  .amount { max-width: 124px; }
}
</style>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ActivityIcon from './ActivityIcon.vue'
import { useCompactLayout } from '../../composables/useCompactLayout'
import { get_my_contributions, type MyContributions } from '../../api/identity'
import ErrorState from '../../components/feedback/ErrorState.vue'

const props = defineProps<{ summary: MyContributions }>()
const day = defineModel<string>('day', { required: true })
const filtered = ref<MyContributions['activity']>([])
const loading = ref(false)
const failed = ref(false)
const expanded = ref(false)
const entries = computed(() => day.value ? filtered.value : props.summary.activity)
const total = computed(() => props.summary.daily.find(entry => entry.day === day.value)?.activity_count ?? 0)
const compact = useCompactLayout(720)
const limit = computed(() => compact.value ? 3 : 4)
const actions = { joined: '加入项目', materials: '交付材料', construction: '参与施工' }
type Activity = MyContributions['activity'][number]
const groups = computed(() => {
  const grouped = new Map<string, Activity & { kinds: Activity['kind'][] }>()
  for (const item of entries.value) {
    const key = item.day + '/' + item.sheet_id
    const existing = grouped.get(key)
    if (existing) existing.kinds.push(item.kind)
    else grouped.set(key, { ...item, kinds: [item.kind] })
  }
  return [...grouped.values()]
})
const visible = computed(() => expanded.value ? groups.value : groups.value.slice(0, limit.value))
const date_format = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', timeZone: 'Asia/Shanghai' })

let request = 0
async function load() {
  const sequence = ++request
  failed.value = false
  expanded.value = false
  filtered.value = []
  loading.value = !!day.value
  if (!day.value) return
  try {
    const result = await get_my_contributions(day.value)
    if (sequence === request) filtered.value = result.activity
  } catch {
    if (sequence === request) failed.value = true
  } finally {
    if (sequence === request) loading.value = false
  }
}
watch(day, load, { immediate: true })
</script>

<template>
  <section class="activity" aria-labelledby="activity-title">
    <div class="panel-head">
      <h2 id="activity-title">{{ day ? date_format.format(new Date(day)) + '的活动' : '最近活动' }}</h2>
      <el-button v-if="day" link type="primary" @click="day = ''">返回最近活动</el-button>
    </div>
    <ErrorState v-if="failed" message="当天活动加载失败" @retry="load" />
    <p v-else-if="loading" role="status" class="panel-empty">正在读取当天活动…</p>
    <ol v-else-if="entries.length">
      <li v-for="(entry, index) in visible" :key="entry.day + entry.sheet_id">
        <ActivityIcon :kind="entry.kind" />
        <span class="event">
          <RouterLink :to="'/sheets/' + entry.sheet_id + (entry.kind === 'materials' ? '?tab=materials' : '')">{{ entry.sheet_title }}</RouterLink>
          <span>{{ entry.kinds.map(kind => actions[kind]).join('、') }}</span>
        </span>
        <time v-if="!day && entry.day !== visible[index - 1]?.day" :datetime="entry.day">{{ date_format.format(new Date(entry.day)) }}</time>
      </li>
    </ol>
    <p v-else-if="!day && summary.materials.length" class="material-note">
      为 <RouterLink :to="'/sheets/' + summary.materials[0]!.sheet_id + '?tab=materials'">{{ summary.materials[0]!.sheet_title }}</RouterLink>
      交付过材料
    </p>
    <p v-else class="panel-empty">{{ day ? '这天暂无活动记录' : '暂无项目活动' }}</p>
    <el-button v-if="groups.length > limit" link :aria-expanded="expanded" @click="expanded = !expanded">
      {{ expanded ? '收起' : '查看更多活动' }}
    </el-button>
    <span v-if="(expanded || groups.length <= limit) && entries.length && total > entries.length" class="panel-note">共 {{ total }} 项，仅显示最近 {{ entries.length }} 项</span>
  </section>
</template>

<style scoped>
.activity .panel-head { min-height: 36px; }
ol { padding: 0; margin: 0 0 8px; list-style: none; }
li {
  display: grid;
  align-items: center;
  grid-template-columns: 24px minmax(0, 1fr) auto;
  gap: 12px;
  position: relative;
  min-height: 44px;
  padding-block: 8px;
}
li + li::before {
  content: '';
  position: absolute;
  left: 11px;
  bottom: calc(50% + 14px);
  height: calc(100% - 28px);
  border-left: 1px solid var(--pch-hairline);
}
svg { justify-self: center; color: var(--pch-gray-2); width: 18px; height: 18px; }
.event { display: flex; flex-wrap: wrap; column-gap: 12px; align-items: baseline; }
.event span { color: var(--pch-gray-2); font-size: var(--pch-text-sm); }
time { white-space: nowrap; color: var(--pch-text-muted); font-size: var(--pch-text-sm); }
a { font-weight: 500; color: var(--pch-text-strong); }
a:hover { color: var(--pch-accent); }
.material-note { padding-block: 8px; }
@media (max-width: 480px) {
  .event { column-gap: 8px; }
  li { gap: 8px; grid-template-columns: 20px minmax(0, 1fr) auto; }
  li + li::before { left: 9px; }
}
</style>

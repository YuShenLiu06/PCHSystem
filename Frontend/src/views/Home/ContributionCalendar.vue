<script setup lang="ts">
import { computed, ref, useTemplateRef } from 'vue'
import type { MyContributions } from '../../api/identity'

type Day = MyContributions['daily'][number]
const props = defineProps<{ days: Day[] }>()
const day = defineModel<string>('day', { required: true })
const calendar = useTemplateRef<HTMLDivElement>('calendar')
const hovered = ref<Day>()
const focused = ref<Day>()
const active_days = computed(() => props.days.filter(d => d.activity_count > 0).length)
const current = computed(() => hovered.value || focused.value || props.days.find(d => d.day === day.value))
const tab_stop = computed(() => day.value || props.days.at(-1)?.day)

const weeks = computed(() => {
  const first = props.days[0]
  if (!first) return []
  const offset = (new Date(first.day).getUTCDay() + 6) % 7
  const count = Math.ceil((props.days.length + offset) / 7)
  return Array.from({ length: count }, (_, index) => {
    const days = Array.from({ length: 7 }, (_, row) => props.days[index * 7 + row - offset])
    const start = days.find(d => d?.day.endsWith('-01'))
    const month = start && index < count - 1 ? Number(start.day.slice(5, 7)) : ''
    return { month, days }
  })
})

function describe(entry: Day) {
  const [year, month, date] = entry.day.split('-')
  const count = entry.activity_count
  return year + '年' + Number(month) + '月' + Number(date) + '日，' + (count ? count + ' 项活动' : '暂无活动')
}

function navigate(event: KeyboardEvent, entry: Day) {
  const step: Record<string, number> = { ArrowLeft: -7, ArrowRight: 7, ArrowUp: -1, ArrowDown: 1 }
  const distance = step[event.key]
  if (distance === undefined) return
  event.preventDefault()
  const target = props.days.indexOf(entry) + distance
  if (target < 0 || target >= props.days.length) return
  hovered.value = undefined
  calendar.value?.querySelectorAll('button')[target]?.focus()
}
</script>

<template>
  <div class="calendar" @keydown.esc="day = ''">
    <div class="viewport">
      <div class="labels" aria-hidden="true">
        <span class="unit">月</span><span>一</span><span></span><span>三</span><span></span><span>五</span><span></span><span>日</span>
      </div>
      <div class="scroll">
        <div ref="calendar" class="weeks" role="group" aria-label="过去一年的贡献日历，方向键切换日期，回车查看活动"
          @mouseleave="hovered = undefined" @focusout="focused = undefined">
          <div v-for="(week, index) in weeks" :key="index" class="week">
            <span class="month" aria-hidden="true">{{ week.month }}<span v-if="week.month">月</span></span>
            <template v-for="(entry, row) in week.days" :key="row">
              <button v-if="entry" type="button" class="cell"
                :data-level="Math.min(entry.activity_count, 4)" :aria-label="describe(entry)"
                :aria-pressed="day === entry.day" :tabindex="tab_stop === entry.day ? 0 : -1"
                @mouseenter="hovered = entry" @focus="focused = entry"
                @keydown="navigate($event, entry)" @click="day = day === entry.day ? '' : entry.day" />
              <span v-else aria-hidden="true"></span>
            </template>
          </div>
        </div>
      </div>
    </div>
    <div class="caption">
      <span v-if="current">{{ describe(current) }}</span>
      <span v-else>过去一年活跃 {{ active_days }} 天</span>
      <span class="scale" aria-hidden="true">少<i v-for="n in 5" :key="n" class="cell" :data-level="n - 1"></i>多</span>
    </div>
  </div>
</template>

<style scoped>
.calendar {
  background: var(--pch-bg-panel);
  border: 1px solid var(--profile-border);
  border-radius: var(--pch-radius-md);
  padding: 16px 20px;
  font-size: var(--pch-text-xs);
  color: var(--pch-gray-2);
  --gap: 3px;
}
.viewport { display: flex; gap: 8px; }
.scroll { flex: 1; min-width: 0; overflow-x: auto; direction: rtl; container-type: inline-size; scrollbar-width: thin; }
.weeks { display: flex; gap: var(--gap); direction: ltr; padding: 2px; }
.labels, .week {
  display: grid;
  gap: var(--gap);
  grid-template-rows: 20px repeat(7, 1fr);
}
.labels { align-items: center; padding-block: 2px; line-height: 1; }
.week { flex: 1; min-width: 0; }
.unit { visibility: hidden; }
.month { width: 0; white-space: nowrap; }
.cell {
  display: block;
  width: 100%;
  aspect-ratio: 1;
  background: color-mix(in srgb, var(--pch-gray-5) 72%, var(--pch-bg-panel));
  border-radius: 2px;
  padding: 0;
  border: 0;
}
.cell[data-level="1"] { background: color-mix(in srgb, var(--pch-accent) 24%, var(--pch-accent-low)); }
.cell[data-level="2"] { background: color-mix(in srgb, var(--pch-accent) 62%, var(--pch-accent-low)); }
.cell[data-level="3"] { background: var(--pch-accent); }
.cell[data-level="4"] { background: var(--pch-accent-high); }
button { cursor: pointer; }
button:hover, button:focus-visible, button[aria-pressed="true"] {
  outline: 2px solid var(--pch-text-strong);
  outline-offset: 0;
}
.caption, .scale { display: flex; align-items: center; }
.caption { margin-top: 12px; justify-content: space-between; gap: 8px; min-height: 20px; }
.scale { gap: var(--gap); flex-shrink: 0; }
.scale i { width: 12px; }
@media (min-width: 881px) and (max-width: 1120px) {
  .calendar { --gap: 2px; padding-inline: 12px; }
}
@media (max-width: 880px) {
  .calendar { padding: 12px; }
  .scroll { scroll-snap-type: x proximity; scrollbar-width: none; }
  .weeks { width: max-content; --columns: 26; }
  .week {
    flex: none;
    width: calc((100cqw - 4px + var(--gap)) / var(--columns) - var(--gap));
    scroll-snap-align: end;
  }
  .unit { visibility: visible; }
  .month { width: 100%; text-align: center; }
  .month span { display: none; }
}
@media (max-width: 640px) { .weeks { --columns: 20; } }
@media (max-width: 480px) { .weeks { --columns: 16; } }
@media (max-width: 360px) { .weeks { --columns: 13; } }
@media (max-width: 420px) {
  .caption { flex-wrap: wrap; }
  .scale i { width: 8px; }
}
</style>

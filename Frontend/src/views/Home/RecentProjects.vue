<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowUp, MoreFilled } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { get_home_pins, save_home_pins, get_project_progress, type ProjectProgress } from '../../api/identity'
import { useCompactLayout } from '../../composables/useCompactLayout'
import { listSheets } from '../../api/sheets'
import ErrorState from '../../components/feedback/ErrorState.vue'
import { phaseLabel } from '../sheets/sheetHelpers'
import ActivityIcon from './ActivityIcon.vue'
import { use_panel } from './home'

const limit = 4
const compact = useCompactLayout(720)
const { data, load, failed } = use_panel(() => listSheets({ status: 'active' }))
const { data: pins, failed: pins_failed, load: load_pins } = use_panel(get_home_pins)
const recent = computed(() => data.value?.slice().sort(
  (a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || b.id - a.id,
) ?? [])
const by_id = computed(() => new Map(recent.value.map(project => [project.id, project])))
const selected = computed(() => pins.value?.filter(id => by_id.value.has(id)) ?? [])
const show_recent = ref(false)
const pinned = computed(() => !!selected.value.length && !show_recent.value)
const projects = computed(() => pinned.value
  ? selected.value.map(id => by_id.value.get(id)!)
  : recent.value.slice(0, compact.value ? 2 : limit))

const progress = ref(new Map<number, ProjectProgress>())
const progress_failed = ref(false)
const progress_loading = ref(false)
let request = 0

async function load_progress() {
  const sequence = ++request
  const ids = projects.value.map(p => p.id)
  progress_failed.value = false
  progress_loading.value = !!ids.length
  if (!ids.length) return
  try {
    const result = await get_project_progress(ids)
    if (sequence === request) progress.value = new Map(result.map(item => [item.sheet_id, item]))
  } catch {
    if (sequence === request) progress_failed.value = true
  } finally {
    if (sequence === request) progress_loading.value = false
  }
}
watch([projects, pins_failed], () => {
  if (pins.value || pins_failed.value) void load_progress()
})

const cards = computed(() => projects.value.map(project => {
  const item = progress.value.get(project.id)
  const status = item?.status ?? project.status
  const ratio = item && item.required > 0 ? Math.min(1, Math.max(0, item.completed / item.required)) : null
  const percent = item && item.required > 0 ? Math.floor(item.completed * 100 / item.required) : 0
  return { ...project, status, ratio, percent, has_data: !!item }
}))

const editing = ref(false)
const saving = ref(false)
const error = ref('')
const filter = ref('')
const draft = ref<number[]>([])
const choices = computed(() => {
  const query = filter.value.trim().toLowerCase()
  return recent.value.filter(project => !draft.value.includes(project.id) && project.title.toLowerCase().includes(query))
})

function edit() {
  draft.value = selected.value.slice()
  filter.value = ''
  error.value = ''
  editing.value = true
}

function move_up(index: number) {
  const id = draft.value[index]
  if (!id || index < 1) return
  draft.value.splice(index, 1)
  draft.value.splice(index - 1, 0, id)
}

async function save() {
  if (saving.value) return
  saving.value = true
  error.value = ''
  try {
    const result = await save_home_pins(draft.value.slice())
    pins.value = result
    show_recent.value = false
    editing.value = false
    ElMessage.success(result.length ? '已保存置顶项目' : '已恢复显示服务器新项目')
  } catch (e) {
    if ((e as { response?: { status?: number } }).response?.status === 409) {
      await load()
      draft.value = draft.value.filter(id => by_id.value.has(id))
      error.value = '项目列表有变化，请核对选择后重新保存。'
    } else {
      error.value = '无法确认置顶设置是否已保存，请重试。'
    }
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section aria-labelledby="recent-title">
    <div class="panel-head">
      <h2 id="recent-title">{{ pinned ? '置顶项目' : '服务器新项目' }}</h2>
      <div class="project-links">
        <template v-if="!compact">
          <button v-if="selected.length" type="button" @click="show_recent = !show_recent">
            {{ pinned ? '服务器新项目' : '置顶项目' }}
          </button>
          <button v-if="pins && recent.length" type="button" @click="edit">自定义置顶</button>
        </template>
        <RouterLink to="/sheets">全部项目</RouterLink>
        <el-dropdown v-if="compact && pins && recent.length" trigger="click" placement="bottom-end">
          <button type="button" aria-label="项目显示设置" class="more">
            <el-icon><MoreFilled /></el-icon>
          </button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item v-if="selected.length" @click="show_recent = !show_recent">
                {{ pinned ? '服务器新项目' : '置顶项目' }}
              </el-dropdown-item>
              <el-dropdown-item @click="edit">自定义置顶</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>
    <p v-if="pins_failed" role="alert" class="panel-note">
      置顶项目读取失败。
      <el-button link type="primary" @click="load_pins">重试</el-button>
    </p>
    <ErrorState v-if="failed" message="服务器项目加载失败" @retry="load" />
    <p v-else-if="!data || (!pins && !pins_failed)" class="panel-empty" role="status">正在读取项目…</p>
    <p v-else-if="!projects.length" class="panel-empty">暂无收集或施工中的项目</p>
    <ul v-else class="projects">
      <li v-for="project in cards" :key="project.id">
        <RouterLink :to="'/sheets/' + project.id" class="project">
          <ActivityIcon :kind="project.status === 'constructing' ? 'construction' : 'materials'" />
          <strong>{{ project.title }}</strong>
          <span class="phase">{{ phaseLabel(project.status) }}</span>
          <template v-if="project.ratio !== null">
            <progress class="meter" :value="project.ratio" max="1"
              :aria-label="project.status === 'constructing' ? '方块施工进度' : '材料收集进度'" />
            <span class="percent">{{ project.ratio > 0 && !project.percent ? '<1%' : project.percent + '%' }}</span>
          </template>
          <span v-else class="unavailable">
            {{ project.has_data ? '未设目标' : progress_loading ? '读取进度…' : '暂无进度' }}
          </span>
        </RouterLink>
      </li>
    </ul>

    <p v-if="progress_failed" role="alert" class="panel-note">
      项目进度未更新
      <el-button link type="primary" @click="load_progress">重试</el-button>
    </p>

    <el-dialog v-model="editing" title="自定义置顶" width="min(480px, calc(100vw - 32px))"
      :close-on-click-modal="false" :show-close="!saving" :close-on-press-escape="!saving" destroy-on-close>
      <div class="pin-editor">
        <div class="pin-count">
          <span aria-live="polite">已置顶 {{ draft.length }} / {{ limit }}</span>
          <el-button v-if="draft.length" link :disabled="saving" @click="draft = []">全部取消置顶</el-button>
        </div>
        <ol v-if="draft.length">
          <li v-for="(id, i) in draft" :key="id">
            <span>{{ by_id.get(id)?.title }}</span>
            <el-button v-if="i" link :disabled="saving" :aria-label="'上移' + by_id.get(id)?.title"
              @click="move_up(i)"><el-icon><ArrowUp /></el-icon>上移</el-button>
            <el-button link :disabled="saving" :aria-label="'取消置顶' + by_id.get(id)?.title"
              @click="draft.splice(i, 1)">移除</el-button>
          </li>
        </ol>
        <p v-else>没有置顶时，首页显示服务器新项目。</p>
        <el-input v-model="filter" clearable aria-label="搜索可置顶项目" placeholder="搜索项目名称" :disabled="saving" />
        <ul v-if="choices.length" class="choices" aria-label="可置顶项目">
          <li v-for="project in choices" :key="project.id">
            <span>{{ project.title }}</span>
            <el-button link type="primary" :disabled="saving || draft.length >= limit"
              :aria-label="'置顶' + project.title" @click="draft.push(project.id)">置顶</el-button>
          </li>
        </ul>
        <p v-else class="panel-note">{{ filter ? '没有匹配的可选项目' : '所有项目均已选择' }}</p>
        <p v-if="error" role="alert" class="pch-text-danger">{{ error }}</p>
      </div>
      <template #footer>
        <el-button :disabled="saving" @click="editing = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存置顶</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
ul, ol { padding: 0; margin: 0; list-style: none; }
.project-links, .pin-count, .pin-editor li { display: flex; align-items: center; gap: 12px; }
.project-links button {
  background: none;
  color: var(--pch-gray-2);
  cursor: pointer;
  border: 0;
  padding: 0;
  font: inherit;
  min-height: 36px;
}
.project-links button:hover { color: var(--pch-accent); text-decoration: underline; }
.project-links { gap: 20px; font-size: var(--pch-text-sm); }
.projects {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.project {
  display: grid;
  height: 100%;
  min-height: 104px;
  padding: 16px 20px;
  grid-template-columns: 20px minmax(0, 1fr) auto;
  grid-template-areas: "icon name phase" "meter meter percent";
  align-items: center;
  gap: 16px 12px;
  border: 1px solid var(--profile-border);
  border-radius: var(--pch-radius-md);
  background: var(--pch-bg-panel);
  color: var(--pch-gray-2);
  font-size: var(--pch-text-sm);
  transition: border-color var(--pch-dur-fast) var(--pch-ease);
}
.project svg { grid-area: icon; }
strong { grid-area: name; color: var(--pch-text-strong); font-size: 16px; font-weight: 600; line-height: 24px; }
.phase { grid-area: phase; justify-self: end; }
.percent { grid-area: percent; justify-self: end; color: var(--pch-text); }
.unavailable { grid-row: 2; grid-column: 1 / -1; color: var(--pch-text-muted); }
.meter {
  grid-area: meter;
  appearance: none;
  width: 100%;
  min-width: 0;
  height: 6px;
  border-radius: 2px;
  overflow: hidden;
  border: 0;
  background: var(--pch-gray-5);
  color: var(--pch-accent);
}
.meter::-webkit-progress-bar { background: var(--pch-gray-5); }
.meter::-webkit-progress-value { background: var(--pch-accent); }
.meter::-moz-progress-bar { background: var(--pch-accent); }
.project:hover, .project:focus-visible { border-color: var(--pch-gray-4); text-decoration: none; }
.project:hover strong, .project:focus-visible strong { color: var(--pch-accent); text-decoration: underline; }
.pin-editor { display: grid; gap: 12px; grid-template-columns: minmax(0, 1fr); }
.pin-count { justify-content: space-between; }
.pin-editor li { min-height: 40px; overflow-wrap: anywhere; }
.pin-editor li + li { border-top: 1px solid var(--pch-hairline-light); }
.pin-editor li > span { flex: 1; }
.pin-editor .el-button { margin-left: 0; }
.choices { max-height: min(28dvh, 240px); overflow: auto; }
@media (max-width: 720px) {
  .projects { gap: 12px; }
  .project {
    min-height: 96px;
    padding: 12px;
    gap: 8px;
    grid-template-columns: minmax(0, 1fr) auto;
    grid-template-areas: "name name" "phase percent" "meter meter";
  }
  .project svg { display: none; }
  .phase { justify-self: start; }
  .meter { height: 4px; }
  .unavailable { grid-area: percent; font-size: var(--pch-text-xs); }
  .project strong { font-size: 15px; line-height: 22px; }
  .project-links { gap: 8px; }
  .project-links button.more { display: grid; place-items: center; width: 40px; height: 40px; margin-right: -12px; font-size: 16px; }
}
</style>

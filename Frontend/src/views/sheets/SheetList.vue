<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { listSheets, createSheet, type SheetSummary } from '../../api/sheets'
import { phaseLabel } from './sheetHelpers'
import { usePolling } from '../../composables/usePolling'
import { notifyOk, notifyWarn, notifyErr } from '../../composables/useNotify'
import { extractApiError } from '../../utils/error'
import EmptyState from '../../components/feedback/EmptyState.vue'
import ErrorState from '../../components/feedback/ErrorState.vue'

const LIST_INTERVAL_MS = 10_000
type ListTab = 'active' | 'archived'

const router = useRouter()
const snapshots = reactive<Partial<Record<ListTab, SheetSummary[]>>>({})
const loading = ref(false)
const loadError = ref('')
const activeTab = ref<ListTab>('active')
const sheets = computed(() => snapshots[activeTab.value] ?? [])
const has_snapshot = computed(() => snapshots[activeTab.value] !== undefined)
const project_query = ref('')
const createVisible = ref(false)
const create_pending = ref(false)
const newTitle = ref('')
let latest_request = 0

const date_format = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: 'numeric',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})
const visible_projects = computed(() => {
  const term = project_query.value.trim().toLowerCase()
  if (!term) return sheets.value
  return sheets.value.filter(project => project.title.toLowerCase().includes(term))
})

async function load(background = false): Promise<void> {
  const tab = activeTab.value
  const request = ++latest_request
  loading.value = true
  try {
    const next_sheets = await listSheets({ status: tab })
    if (request !== latest_request || tab !== activeTab.value) return
    snapshots[tab] = next_sheets
    loadError.value = ''
  } catch (error: unknown) {
    if (request !== latest_request || tab !== activeTab.value) return
    loadError.value = extractApiError(error) ?? '加载项目列表失败'
    if (background) throw error
  } finally {
    if (request === latest_request) loading.value = false
  }
}

function on_tab_change(): void {
  loadError.value = ''
  void load()
}

async function onCreateConfirm(): Promise<void> {
  if (create_pending.value) return
  const title = newTitle.value.trim()
  if (!title) {
    notifyWarn('请输入项目标题')
    return
  }
  create_pending.value = true
  try {
    const created = await createSheet(title)
    createVisible.value = false
    newTitle.value = ''
    notifyOk('已创建')
    await router.push(`/sheets/${created.id}`)
  } catch (error: unknown) {
    notifyErr(error, '创建失败')
  } finally {
    create_pending.value = false
  }
}

function openCreate(): void {
  newTitle.value = ''
  createVisible.value = true
}

onMounted(() => load())
usePolling(() => load(true), { intervalMs: LIST_INTERVAL_MS, enabled: () => !loading.value })
</script>

<template>
  <section class="projects">
    <header class="projects-head">
      <h1>项目</h1>
      <div class="projects-actions">
        <el-button :tag="RouterLink" to="/parsing/batch">从投影或蓝图创建</el-button>
        <el-button type="primary" @click="openCreate">新建空白项目</el-button>
      </div>
    </header>

    <div class="project-tools">
      <el-tabs v-model="activeTab" class="project-tabs" @tab-change="on_tab_change">
        <el-tab-pane label="进行中" name="active" />
        <el-tab-pane label="已归档" name="archived" />
      </el-tabs>
      <div class="projects-actions">
        <el-input v-model="project_query" aria-label="搜索项目名称" placeholder="搜索项目名称" clearable />
        <el-button link :disabled="loading" @click="load()">刷新</el-button>
      </div>
    </div>

    <div v-if="loadError && has_snapshot" class="project-refresh-error" role="status">
      <span>刷新失败，正在显示上次加载的项目</span>
      <el-button link :disabled="loading" @click="load()">重试</el-button>
    </div>
    <el-skeleton v-if="!has_snapshot && loading" :rows="4" animated />
    <ErrorState
      v-else-if="loadError && !has_snapshot"
      :message="loadError"
      @retry="load()"
    />
    <EmptyState
      v-else-if="sheets.length === 0"
      :title="activeTab === 'active' ? '还没有进行中的项目' : '还没有归档的项目'"
    />
    <div v-else-if="visible_projects.length === 0" class="project-empty">
      <span>没有符合条件的项目</span>
      <el-button link @click="project_query = ''">清除搜索</el-button>
    </div>
    <ul v-else class="project-list">
      <li v-for="project in visible_projects" :key="project.id">
        <RouterLink :to="`/sheets/${project.id}`" class="project-link">
          <span class="project-name">{{ project.title }}</span>
          <span class="project-stage" :class="{ 'project-stage-active': project.status === 'constructing' }">
            {{ phaseLabel(project.status) }}
          </span>
          <span class="project-owner">所有者 {{ project.owner_name }}</span>
          <time class="project-updated" :datetime="project.updated_at">
            更新于 {{ date_format.format(new Date(project.updated_at)) }}
          </time>
          <span class="project-chevron" aria-hidden="true" />
        </RouterLink>
      </li>
    </ul>
  </section>

  <el-dialog v-model="createVisible" title="新建空白项目" width="min(420px, calc(100vw - 32px))">
    <el-form label-position="top" @submit.prevent="onCreateConfirm">
      <el-form-item for="project-title" label="项目标题">
        <el-input id="project-title" v-model="newTitle" maxlength="128" show-word-limit />
      </el-form-item>
      <div class="projects-actions dialog-actions">
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" native-type="submit" :loading="create_pending">创建</el-button>
      </div>
    </el-form>
  </el-dialog>
</template>

<style scoped>
.projects-head,
.project-tools,
.projects-actions,
.project-empty,
.project-refresh-error {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
}

.projects-head,
.project-tools {
  justify-content: space-between;
}

.projects-head {
  margin-bottom: 16px;
}

.projects-head h1 {
  margin: 0;
  color: var(--pch-text-strong);
  font-size: 24px;
  font-weight: 600;
  line-height: 32px;
}

.projects-actions .el-button + .el-button {
  margin-left: 0;
}

.dialog-actions {
  justify-content: flex-end;
}

.project-tools {
  padding-bottom: 8px;
  border-bottom: 1px solid var(--pch-hairline);
}

.project-tabs :deep(.el-tabs__header) {
  margin: 0;
}

.project-tabs :deep(.el-tabs__nav-wrap::after) {
  display: none;
}

.project-tools .el-input {
  width: 224px;
  max-width: 100%;
}

.project-empty {
  padding: 12px 0;
  color: var(--pch-text-muted);
}

.project-refresh-error {
  padding: 8px 0;
  border-bottom: 1px solid var(--pch-hairline);
  color: var(--pch-text-muted);
}

.project-refresh-error .el-button {
  min-height: 32px;
}

.project-list {
  padding: 0;
  margin: 0;
  list-style: none;
}

.project-list li {
  border-bottom: 1px solid var(--pch-hairline);
}

.project-link {
  display: grid;
  grid-template-columns: minmax(0, 2fr) max-content minmax(0, 1fr) max-content 12px;
  grid-template-areas: 'name stage owner updated arrow';
  align-items: center;
  gap: 4px 16px;
  min-height: 56px;
  padding: 12px;
  color: var(--pch-text);
  text-decoration: none;
}

.project-link:hover,
.project-link:focus-visible {
  color: var(--pch-text-strong);
  text-decoration: none;
  background: var(--pch-bg-raised);
}

.project-link:focus-visible {
  outline: 2px solid var(--pch-accent);
  outline-offset: -2px;
}

.project-name {
  grid-area: name;
  color: var(--pch-text-strong);
  font-weight: 600;
  overflow-wrap: anywhere;
}

.project-stage {
  grid-area: stage;
}

.project-stage-active {
  color: var(--pch-accent);
}

.project-owner {
  grid-area: owner;
  overflow-wrap: anywhere;
}

.project-updated {
  grid-area: updated;
  font-variant-numeric: tabular-nums;
}

.project-updated,
.project-owner {
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
}

.project-chevron {
  grid-area: arrow;
  width: 8px;
  height: 8px;
  margin-inline-end: 4px;
  border-block-start: 1px solid currentColor;
  border-inline-end: 1px solid currentColor;
  transform: rotate(45deg);
}

@media (max-width: 680px) {
  .project-link {
    grid-template-columns: minmax(0, 1fr) max-content 12px;
    grid-template-areas:
      'name stage arrow'
      'owner owner arrow'
      'updated updated arrow';
    padding-inline: 4px;
  }

  .project-tools .projects-actions {
    flex: 1 1 240px;
    flex-wrap: nowrap;
  }

  .project-tools .el-input {
    flex: 1;
    min-width: 0;
  }

  .projects-actions :deep(.el-button) {
    min-height: 40px;
  }
}
</style>

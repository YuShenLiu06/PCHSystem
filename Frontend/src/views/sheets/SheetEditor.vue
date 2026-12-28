<script setup lang="ts">
import { computed, defineAsyncComponent, h, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { deleteSheet, exportSheetCSV, type RowDetail } from '../../api/sheets'
import {
  getMyConstruction,
  joinConstruction,
  switchConstruction,
  type MyConstructionResult,
} from '../../api/construction'
import { extractApiError } from '../../utils/error'
import { useAuthStore } from '../../stores/auth'
import { useSheetStore } from '../../stores/sheet'
import { useSheetDetail } from '../../composables/useSheetDetail'
import { useCompactLayout } from '../../composables/useCompactLayout'
import ErrorState from '../../components/feedback/ErrorState.vue'
import QtyValue from '../../components/QtyValue.vue'
import StackProgress from '../../components/StackProgress.vue'
import {
  MODE_LOCK,
  MODE_PROGRESS,
  filterMaterialRows,
  isSubRow,
  materialShortfall,
  phaseLabel,
  statusLabel,
} from './sheetHelpers'
import SheetArchiveDialog from './SheetArchiveDialog.vue'
import MaterialActions from './MaterialActions.vue'

const ConstructionProgress = defineAsyncComponent({
  loader: () => import('./ConstructionProgress.vue'),
  loadingComponent: () => h('p', { role: 'status' }, '正在加载施工图表…'),
  errorComponent: () => h(ErrorState, {
    message: '施工图表加载失败',
    retryText: '重新加载页面',
    onRetry: () => window.location.reload(),
  }),
})

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const sheetStore = useSheetStore()

const sheetId = computed(() => Number(route.params.id))
const expanded_materials = ref(new Set<number>())
const sheetTableRef = ref({
  toggleRowExpansion(row: RowDetail, expanded: boolean) {
    if (expanded) expanded_materials.value.add(row.id)
    else expanded_materials.value.delete(row.id)
  },
})

const {
  sheet,
  loading,
  errorMsg,
  retry,
  newRow,
  newSubRow,
  rowDrafts,
  editingRowId,
  titleEditing,
  titleDraft,
  subRowParentId,
  canEdit,
  canManage,
  isSelfManager,
  isReadOnly,
  treeRows,
  isClaimant,
  canClaimRow,
  canReleaseRow,
  isRowFrozen,
  sheetErrorMessage,
  captureAction,
  onAdvance,
  onSaveTitle,
  onAddRow,
  onStartEdit,
  onCancelEdit,
  onSaveRow,
  onDeleteRow,
  onAddSubRow,
  onSaveSubRow,
  onDeleteSubRow,
  onClaim,
  onSetDelivery,
  onContribute,
  onAdjustProgress,
  onRelease,
  onReject,
  onStartSubRow,
  managerInputName,
  managerPickedUuid,
  searchPlayers,
  onGrantManager,
  onRevokeManager,
} = useSheetDetail({ sheetId, auth, sheetTableRef })

const archiveVisible = ref(false)
const management_visible = ref(false)
const add_visible = ref(false)
const add_pending = ref(false)
const activeTab = ref<'materials' | 'progress'>('materials')
const showTabs = computed(
  () => sheet.value?.status === 'constructing' || sheet.value?.status === 'archived',
)
const requests_materials = computed(() => route.query.tab === 'materials')
const player_id = computed(() => auth.player?.uuid ?? null)

watch(
  [() => sheet.value?.id, () => sheet.value?.status, requests_materials],
  ([id, status, materials], [previous_id, previous_status, previously_requested]) => {
    if (materials || status === 'collecting' || !id || (status === 'archived' && id !== previous_id)) {
      activeTab.value = 'materials'
    } else if (status === 'constructing' && (id !== previous_id || status !== previous_status || previously_requested)) {
      activeTab.value = 'progress'
    }
  },
  { immediate: true },
)

const compact = useCompactLayout(920)
const material_query = ref('')
const only_unfinished = ref(false)
const has_filters = computed(() => !!material_query.value.trim() || only_unfinished.value)
const filtered_materials = computed(() =>
  filterMaterialRows(treeRows.value, material_query.value, only_unfinished.value),
)
const visible_materials = computed(() => filtered_materials.value.flatMap(row => {
  const expanded = row.children.length > 0 &&
    (has_filters.value || expanded_materials.value.has(row.id))
  const parent = { row, expanded, expandable: row.children.length > 0 }
  return expanded
    ? [parent, ...row.children.map(child => ({ row: child, expanded: false, expandable: false }))]
    : [parent]
}))
const ready_materials = computed(() => treeRows.value.filter(row => row.status === 'done').length)
const more_id = ref<number | null>(null)
const more_row = computed(() => sheet.value?.rows.find(row => row.id === more_id.value))
const sub_parent = computed(() => sheet.value?.rows.find(row => row.id === subRowParentId.value))
const can_add_material = computed(() => canEdit.value && !isReadOnly.value)
const can_open_management = computed(() => can_add_material.value || !!sheet.value?.managers.length)

watch(isReadOnly, (read_only) => {
  if (!read_only) return
  management_visible.value = false
  add_visible.value = false
})

function close_more(): void {
  const row = more_row.value
  if (row && editingRowId.value === row.id) onCancelEdit(row)
  more_id.value = null
}

async function save_material(row: RowDetail): Promise<void> {
  await (isSubRow(row) ? onSaveSubRow(row) : onSaveRow(row))
  if (editingRowId.value === null && more_id.value === row.id) more_id.value = null
}

async function add_material(): Promise<void> {
  if (add_pending.value) return
  const draft = newRow.value
  const id = sheetId.value
  add_pending.value = true
  try {
    await onAddRow()
    if (sheetId.value === id && newRow.value !== draft) add_visible.value = false
  } finally {
    add_pending.value = false
  }
}

function toggle_material(row: RowDetail): void {
  sheetTableRef.value.toggleRowExpansion(row, !expanded_materials.value.has(row.id))
}

function row_key(entry: { row: RowDetail }): number {
  return entry.row.id
}

function contributor_names(row: RowDetail): string {
  if (row.mode === MODE_LOCK) return row.claimant_name || '—'
  const contributors = row.contributors ?? []
  const shown = contributors.slice(0, 2).map(person => person.display_name).join('、')
  return contributors.length > 2 ? `${shown} 等 ${contributors.length} 人` : shown || '—'
}

function primary_material_action(row: RowDetail): '认领' | '上交材料' | '标记备齐' | undefined {
  if (!player_id.value || isReadOnly.value || isRowFrozen(row)) return
  if (canClaimRow(row)) return '认领'
  if (row.mode === MODE_PROGRESS && row.status !== 'done') return '上交材料'
  if (row.mode === MODE_LOCK && isClaimant(row) && row.status === 'claimed') return '标记备齐'
}

function act_on_material(row: RowDetail): void {
  const action = primary_material_action(row)
  if (action === '认领') void onClaim(row)
  if (action === '上交材料') void onContribute(row)
  if (action === '标记备齐') void onSetDelivery(row)
}

function has_material_actions(row: RowDetail): boolean {
  return !isReadOnly.value && !isRowFrozen(row) && (canEdit.value || isClaimant(row))
}

const COLUMN_WIDTHS_KEY = 'pch_material_col_widths'

function loadSavedColumnWidths(): Record<string, number> {
  try {
    const raw = localStorage.getItem(COLUMN_WIDTHS_KEY)
    return raw ? (JSON.parse(raw) as Record<string, number>) : {}
  } catch {
    return {}
  }
}

const columnWidths = ref<Record<string, number>>(loadSavedColumnWidths())

function onHeaderDragEnd(newWidth: number, _oldWidth: number, column: { label?: string }): void {
  if (!column?.label || compact.value) return
  columnWidths.value = { ...columnWidths.value, [column.label]: Math.round(newWidth) }
  try {
    localStorage.setItem(COLUMN_WIDTHS_KEY, JSON.stringify(columnWidths.value))
  } catch {
    // 存储不可用时保留当前会话的列宽。
  }
}

async function onDeleteSheet(): Promise<void> {
  const stillCurrent = captureAction(() => sheet.value?.rows.map(row => row.id).sort((a, b) => a - b))
  const id = sheetId.value
  try {
    await ElMessageBox.confirm(`确认删除项目「${sheet.value?.title ?? ''}」？此操作不可恢复。`, '删除确认', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return // 用户取消
  }
  if (!stillCurrent()) return
  try {
    await deleteSheet(id)
    sheetStore.removeDetail(id) // 清 SWR 缓存，避免回到列表再进残留已删项目
    ElMessage.success('项目已删除')
    if (id === sheetId.value) router.push('/sheets')
  } catch (e: unknown) {
    ElMessage.error(sheetErrorMessage(e))
  }
}

async function onExportCSV(): Promise<void> {
  try {
    const csv = await exportSheetCSV(sheetId.value)
    const blob = new Blob(['\uFEFF' + csv], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    const rawTitle = sheet.value?.title ?? `sheet_${sheetId.value}`
    a.download = `${rawTitle.replace(/[\\/:*?"<>|]/g, '_')}.csv`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  } catch (e: unknown) {
    ElMessage.error(sheetErrorMessage(e))
  }
}

const myConstruction = ref<MyConstructionResult | null>(null)
const construction_status = ref<'idle' | 'loading' | 'error' | 'ready'>('idle')
const join_pending = ref(false)
let construction_request = 0

const activeSheetId = computed(() => myConstruction.value?.active?.sheet_id ?? null)
const joinButtonVisible = computed(
  () => !!player_id.value &&
    (sheet.value?.status === 'collecting' || sheet.value?.status === 'constructing'),
)
const joinButtonState = computed(() => {
  if (activeSheetId.value === null) return 'not-joined'
  return activeSheetId.value === sheetId.value ? 'joined-here' : 'joined-elsewhere'
})

async function load_construction(): Promise<void> {
  if (!joinButtonVisible.value || construction_status.value === 'loading' || join_pending.value) return
  const request = ++construction_request
  const id = sheetId.value
  const player = player_id.value
  const is_current = () => request === construction_request && id === sheetId.value &&
    player === player_id.value && joinButtonVisible.value
  construction_status.value = 'loading'
  try {
    const result = await getMyConstruction()
    if (!is_current()) return
    myConstruction.value = result
    construction_status.value = 'ready'
  } catch {
    if (is_current()) construction_status.value = 'error'
  }
}

async function join_or_switch_construction(): Promise<void> {
  if (!joinButtonVisible.value || construction_status.value !== 'ready' || join_pending.value ||
      joinButtonState.value === 'joined-here') return
  const request = construction_request
  const id = sheetId.value
  const player = player_id.value
  const other_id = activeSheetId.value
  const still_current = captureAction(() => [player_id.value, activeSheetId.value])
  const switching = other_id !== null
  join_pending.value = true
  try {
    if (switching) {
      const other_label = myConstruction.value?.active?.sheet_title ?? `#${other_id}`
      try {
        await ElMessageBox.confirm(
          `切换到本项目会退出当前施工项目「${other_label}」，确认切换？`,
          '切换施工项目',
          { type: 'warning', confirmButtonText: '切换', cancelButtonText: '取消' },
        )
      } catch {
        return
      }
    }
    if (!still_current() || !joinButtonVisible.value) return
    const result = await (switching ? switchConstruction(id) : joinConstruction(id))
    if (request !== construction_request || id !== sheetId.value ||
        player !== player_id.value || !joinButtonVisible.value) return
    myConstruction.value = result
    ElMessage.success(switching ? '已切换到本项目' : '已加入施工')
  } catch (error: unknown) {
    if (request === construction_request && id === sheetId.value && player === player_id.value) {
      ElMessage.error(extractApiError(error) ?? (switching ? '切换失败' : '加入失败'))
    }
  } finally {
    join_pending.value = false
    if (request !== construction_request) void load_construction()
  }
}

watch([sheetId, player_id, joinButtonVisible], () => {
  construction_request += 1
  myConstruction.value = null
  construction_status.value = 'idle'
  void load_construction()
}, { immediate: true })

watch(sheetId, () => {
  close_more()
  archiveVisible.value = false
  management_visible.value = false
  add_visible.value = false
  material_query.value = ''
  only_unfinished.value = false
  expanded_materials.value.clear()
})
</script>

<template>
  <div v-loading="loading" class="sheet-page">
    <RouterLink class="back-link" to="/sheets">返回项目列表</RouterLink>
    <ErrorState v-if="errorMsg && !sheet" :message="errorMsg" @retry="retry" />

    <template v-else-if="sheet">
      <div v-if="errorMsg" role="status" class="sheet-meta">
        {{ errorMsg }}
        <el-button link type="primary" @click="retry">重试</el-button>
      </div>
      <header class="sheet-head">
        <div class="sheet-heading">
          <h1>{{ sheet.title }}</h1>
          <div class="sheet-meta">
            <span>{{ phaseLabel(sheet.status) }}</span>
            <span>所有者 {{ sheet.owner_name }}</span>
          </div>
        </div>
        <div class="sheet-actions">
          <template v-if="joinButtonVisible">
            <div v-if="construction_status === 'error'" class="sheet-actions construction-error" role="status">
              <span>暂时无法读取施工状态</span>
              <el-button link @click="load_construction">重试施工状态</el-button>
            </div>
            <span v-else-if="construction_status === 'loading'" class="construction-error" role="status">正在读取施工状态</span>
            <template v-else-if="construction_status === 'ready'">
              <span v-if="joinButtonState === 'joined-here'" class="joined-status">已加入施工</span>
              <el-button v-else type="primary" :loading="join_pending" @click="join_or_switch_construction">
                {{ joinButtonState === 'joined-elsewhere' ? '切换到此项目' : '加入施工' }}
              </el-button>
            </template>
          </template>
          <el-button v-if="isReadOnly" @click="archiveVisible = true">查看归档文档</el-button>
          <el-button v-if="can_open_management" @click="management_visible = true">
            {{ can_add_material ? '项目管理' : '协管员' }}
          </el-button>
          <el-button v-if="!can_add_material" link @click="onExportCSV">下载 CSV</el-button>
        </div>
        <div v-if="treeRows.length" class="material-overview">
          <label for="material-ready">主材料备齐 <strong>{{ ready_materials }} / {{ treeRows.length }} 项</strong></label>
          <progress id="material-ready" :value="ready_materials" :max="treeRows.length" />
        </div>
      </header>

      <el-tabs v-model="activeTab" :class="{ 'materials-only': !showTabs }">
        <el-tab-pane label="材料清单" name="materials">
          <div class="material-toolbar">
            <h2 v-if="!showTabs">材料清单</h2>
            <div class="material-filters">
              <el-input
                v-model="material_query"
                aria-label="搜索物品名或注册名"
                placeholder="搜索物品名或注册名"
                clearable
              />
              <el-checkbox v-model="only_unfinished">仅未完成</el-checkbox>
            </div>
            <el-button v-if="can_add_material" class="add-material" @click="add_visible = true">新增材料</el-button>
          </div>

          <el-table
            v-if="visible_materials.length"
            :key="compact ? 'compact' : 'table'"
            aria-label="材料清单"
            :data="visible_materials"
            :row-key="row_key"
            :show-header="!compact"
            :class="{ 'compact-materials': compact }"
            @header-dragend="onHeaderDragEnd"
          >
            <el-table-column label="物品" min-width="168" :width="compact ? undefined : columnWidths['物品']">
              <template #default="{ row: entry }">
                <div class="material-name" :class="{ 'sub-material': isSubRow(entry.row) }">
                  <button
                    v-if="entry.expandable && !has_filters"
                    type="button"
                    class="material-expand"
                    :aria-expanded="entry.expanded"
                    :aria-label="`${entry.expanded ? '收起' : '展开'}${entry.row.item_name}的子物品`"
                    @click="toggle_material(entry.row)"
                  >
                    <span class="material-chevron" :class="{ 'is-expanded': entry.expanded }" aria-hidden="true" />
                    <span class="child-count">{{ entry.row.children.length }}</span>
                  </button>
                  <span v-if="isSubRow(entry.row)" class="sub-marker">子物品</span>
                  <strong>{{ entry.row.item_name }}</strong>
                </div>
                <template v-if="compact">
                  <div class="mobile-numbers">
                    <span>需求 <QtyValue :value="entry.row.need_qty" /></span>
                    <strong
                      v-if="entry.row.need_qty > 0 && entry.row.status !== 'done' && !isRowFrozen(entry.row)"
                    >缺 <QtyValue :value="materialShortfall(entry.row)" /></strong>
                    <span>已交 <QtyValue :value="entry.row.delivered_qty" muted /></span>
                  </div>
                  <StackProgress :delivered="entry.row.delivered_qty" :need="entry.row.need_qty" />
                  <div class="material-state">
                    <span>{{ isRowFrozen(entry.row) ? '父项已备齐，子项已锁定' : statusLabel(entry.row.status, entry.row.mode) }}</span>
                    <span v-if="contributor_names(entry.row) !== '—'">{{ contributor_names(entry.row) }}</span>
                  </div>
                  <MaterialActions
                    :name="entry.row.item_name"
                    :primary="primary_material_action(entry.row)"
                    :has_actions="has_material_actions(entry.row)"
                    @act="act_on_material(entry.row)"
                    @details="more_id = entry.row.id"
                  />
                </template>
              </template>
            </el-table-column>

            <template v-if="!compact">
              <el-table-column label="需求与缺口" min-width="140" :width="columnWidths['需求与缺口']">
                <template #default="{ row: { row } }">
                  <div class="material-quantity">
                    <strong v-if="row.need_qty > 0 && row.status !== 'done' && !isRowFrozen(row)">
                      缺 <QtyValue :value="materialShortfall(row)" />
                    </strong>
                    <span>需求 {{ row.need_qty.toLocaleString('zh-CN') }} 个</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="交付" min-width="160" :width="columnWidths['交付']">
                <template #default="{ row: { row } }">
                  <div class="material-quantity">
                    <div class="delivery-summary">
                      <span>已交 <QtyValue :value="row.delivered_qty" muted /></span>
                      <span>{{ isRowFrozen(row) ? '父项已备齐，子项已锁定' : statusLabel(row.status, row.mode) }}</span>
                    </div>
                    <StackProgress :delivered="row.delivered_qty" :need="row.need_qty" />
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="认领者 / 贡献者" min-width="144" :width="columnWidths['认领者 / 贡献者']">
                <template #default="{ row: { row } }">{{ contributor_names(row) }}</template>
              </el-table-column>
              <el-table-column label="操作" :width="columnWidths['操作'] ?? 156">
                <template #default="{ row: { row } }">
                  <MaterialActions
                    :name="row.item_name"
                    :primary="primary_material_action(row)"
                    :has_actions="has_material_actions(row)"
                    @act="act_on_material(row)"
                    @details="more_id = row.id"
                  />
                </template>
              </el-table-column>
            </template>
          </el-table>
          <div v-else class="material-empty">
            <span>{{ has_filters ? '没有符合条件的材料' : '还没有材料' }}</span>
            <el-button v-if="has_filters" link @click="material_query = ''; only_unfinished = false">清除筛选</el-button>
          </div>
        </el-tab-pane>
        <el-tab-pane v-if="showTabs" label="施工进度" name="progress" lazy>
          <ConstructionProgress :sheet-id="sheetId" />
        </el-tab-pane>
      </el-tabs>

      <el-dialog
        v-model="management_visible"
        :title="can_add_material ? '项目管理' : '协管员'"
        width="min(520px, calc(100vw - 32px))"
      >
        <div class="management-panel">
          <section v-if="canManage && !isReadOnly">
            <h3>项目标题</h3>
            <el-form v-if="titleEditing" label-position="top" @submit.prevent="onSaveTitle">
              <el-form-item for="edit-project-title" label="新标题">
                <el-input id="edit-project-title" v-model="titleDraft" maxlength="128" />
              </el-form-item>
              <div class="sheet-actions">
                <el-button type="primary" native-type="submit">保存标题</el-button>
                <el-button @click="titleEditing = false; titleDraft = sheet.title">取消</el-button>
              </div>
            </el-form>
            <div v-else class="sheet-actions">
              <span>{{ sheet.title }}</span>
              <el-button link @click="titleEditing = true">改标题</el-button>
            </div>
          </section>

          <section>
            <h3 v-if="can_add_material">协管员</h3>
            <div v-if="!sheet.managers.length" class="sheet-meta">暂无协管员</div>
            <ul v-else class="manager-list">
              <li v-for="manager in sheet.managers" :key="manager.web_account_id" class="sheet-actions">
                <span>{{ manager.display_name }}</span>
                <template v-if="!isReadOnly">
                  <el-button v-if="isSelfManager(manager)" link @click="onRevokeManager(manager.web_account_id)">退出协管</el-button>
                  <el-button v-else-if="canManage" link :aria-label="`撤销${manager.display_name}的协管权限`" @click="onRevokeManager(manager.web_account_id)">撤销权限</el-button>
                </template>
              </li>
            </ul>
            <div v-if="canManage && !isReadOnly" class="manager-form">
              <label for="manager-name">选择协管员</label>
              <div class="sheet-actions">
                <el-autocomplete
                  id="manager-name"
                  v-model="managerInputName"
                  :fetch-suggestions="(q: string, cb: (r: { player_uuid: string; player_name: string; display_name: string }[]) => void) => searchPlayers(q).then(cb).catch(() => cb([]))"
                  placeholder="玩家名或昵称"
                  value-key="display_name"
                  @select="(item: { player_uuid: string }) => { managerPickedUuid = item.player_uuid }"
                  @input="managerPickedUuid = ''"
                >
                  <template #default="{ item }">
                    <div class="manager-suggestion">
                      <span>{{ item.display_name }}</span>
                      <span v-if="item.display_name !== item.player_name" class="sheet-meta">{{ item.player_name }}</span>
                    </div>
                  </template>
                </el-autocomplete>
                <el-button @click="onGrantManager">添加协管员</el-button>
              </div>
            </div>
          </section>

          <section v-if="can_add_material">
            <h3>项目阶段与文件</h3>
            <div class="sheet-actions">
              <el-button v-if="sheet.status === 'collecting'" @click="onAdvance('constructing')">转为施工中</el-button>
              <el-button v-if="canManage" @click="onAdvance('archived')">
                {{ sheet.status === 'collecting' ? '直接归档' : '完工并归档' }}
              </el-button>
              <el-button @click="onExportCSV">下载 CSV</el-button>
            </div>
          </section>
          <div v-if="canManage && !isReadOnly" class="delete-project">
            <el-button type="danger" plain @click="onDeleteSheet">删除项目</el-button>
          </div>
        </div>
      </el-dialog>

      <el-dialog
        v-if="can_add_material"
        v-model="add_visible"
        title="新增材料"
        width="min(440px, calc(100vw - 32px))"
      >
        <el-form label-position="top" @submit.prevent="add_material">
          <el-form-item for="new-material-name" label="物品名">
            <el-input id="new-material-name" v-model="newRow.item_name" maxlength="128" />
          </el-form-item>
          <el-form-item for="new-material-id" label="注册名（选填）">
            <el-input id="new-material-id" v-model="newRow.registry_id" placeholder="minecraft:stone" maxlength="128" />
          </el-form-item>
          <div class="material-fields">
            <el-form-item for="new-material-need" label="需求数量">
              <el-input-number id="new-material-need" v-model="newRow.need_qty" :min="0" :controls="false" />
            </el-form-item>
            <el-form-item for="new-material-mode" label="模式">
              <el-select id="new-material-mode" v-model="newRow.mode">
                <el-option :value="MODE_LOCK" label="锁定" />
                <el-option :value="MODE_PROGRESS" label="进度" />
              </el-select>
            </el-form-item>
            <el-form-item for="new-material-sort" label="排序">
              <el-input-number id="new-material-sort" v-model="newRow.sort_order" :min="0" :controls="false" />
            </el-form-item>
          </div>
          <div class="sheet-actions dialog-actions">
            <el-button @click="add_visible = false">取消</el-button>
            <el-button native-type="submit" type="primary" :loading="add_pending">添加材料</el-button>
          </div>
        </el-form>
      </el-dialog>
    </template>
  </div>
  <el-dialog
    v-if="more_row"
    :model-value="true"
    :title="more_row.item_name"
    width="min(440px, calc(100vw - 32px))"
    @close="close_more"
  >
    <el-form v-if="canEdit && !isReadOnly && !isRowFrozen(more_row) && editingRowId === more_row.id && rowDrafts[more_row.id]" label-position="top" @submit.prevent="save_material(more_row)">
      <el-form-item for="edit-material-name" label="物品名"><el-input id="edit-material-name" v-model="rowDrafts[more_row.id].item_name" maxlength="128" /></el-form-item>
      <el-form-item for="edit-material-id" label="注册名"><el-input id="edit-material-id" v-model="rowDrafts[more_row.id].registry_id" maxlength="128" /></el-form-item>
      <el-form-item v-if="isSubRow(more_row)" for="edit-material-factor" label="每件父项用量"><el-input-number id="edit-material-factor" v-model="rowDrafts[more_row.id].qty_per_unit" :min="0.01" :step="0.5" :precision="2" /></el-form-item>
      <el-form-item v-else for="edit-material-need" label="需求数量"><el-input-number id="edit-material-need" v-model="rowDrafts[more_row.id].need_qty" :min="0" /></el-form-item>
      <el-form-item for="edit-material-mode" label="模式">
        <el-select id="edit-material-mode" v-model="rowDrafts[more_row.id].mode">
          <el-option :value="0" label="锁定" />
          <el-option :value="1" label="进度" />
        </el-select>
      </el-form-item>
      <el-form-item for="edit-material-sort" label="排序"><el-input-number id="edit-material-sort" v-model="rowDrafts[more_row.id].sort_order" :min="0" /></el-form-item>
      <el-button type="primary" native-type="submit">保存</el-button>
      <el-button @click="close_more">取消</el-button>
    </el-form>
    <template v-else>
      <dl class="material-meta">
        <dt>注册名</dt><dd>{{ more_row.registry_id || '—' }}</dd>
        <dt>需求数量</dt><dd>{{ more_row.need_qty }} 个（<QtyValue :value="more_row.need_qty" />）</dd>
        <dt>已交数量</dt><dd>{{ more_row.delivered_qty }} 个（<QtyValue :value="more_row.delivered_qty" />）</dd>
        <template v-if="isSubRow(more_row)">
          <dt>每件父项用量</dt><dd>{{ more_row.qty_per_unit }}</dd>
        </template>
        <dt>排序</dt><dd>{{ more_row.sort_order }}</dd>
        <dt>模式</dt><dd>{{ more_row.mode === MODE_PROGRESS ? '进度' : '锁定' }}</dd>
        <template v-if="more_row.mode === MODE_PROGRESS">
          <dt>贡献者</dt>
          <dd v-if="!more_row.contributors?.length">—</dd>
          <dd v-else>
            <ul class="contributor-list">
              <li v-for="person in more_row.contributors" :key="person.account_id ?? person.member_uuids[0]">
                {{ person.display_name }} · {{ person.contributed_qty }} 个
              </li>
            </ul>
          </dd>
        </template>
        <template v-else><dt>认领者</dt><dd>{{ more_row.claimant_name || '—' }}</dd></template>
      </dl>
      <div v-if="!isReadOnly && !isRowFrozen(more_row)" class="sheet-actions">
        <el-button v-if="canEdit" @click="onStartEdit(more_row)">编辑</el-button>
        <el-button v-if="canEdit && !isSubRow(more_row) && more_row.status !== 'done'" @click="onStartSubRow(more_row); close_more()">添加子物品</el-button>
        <el-button v-if="canEdit && more_row.mode === MODE_PROGRESS" @click="onAdjustProgress(more_row); close_more()">调整进度</el-button>
        <el-button v-if="canReleaseRow(more_row) && ((canEdit && more_row.status !== 'open') || (isClaimant(more_row) && more_row.status === 'claimed'))" @click="onRelease(more_row); close_more()">{{ canEdit ? '解除锁定' : '放弃' }}</el-button>
        <el-button v-if="more_row.mode === MODE_LOCK && (isClaimant(more_row) || canEdit) && more_row.status === 'done'" @click="onReject(more_row); close_more()">打回</el-button>
        <el-button v-if="canEdit" type="danger" plain @click="isSubRow(more_row) ? onDeleteSubRow(more_row) : onDeleteRow(more_row); close_more()">删除材料</el-button>
      </div>
    </template>
  </el-dialog>

  <el-dialog
    v-if="sub_parent && newSubRow[sub_parent.id] && canEdit && !isReadOnly && sub_parent.status !== 'done'"
    :model-value="true"
    :title="`为「${sub_parent.item_name}」添加子物品`"
    width="min(440px, calc(100vw - 32px))"
    @close="subRowParentId = null"
  >
    <el-form label-position="top">
      <el-form-item for="sub-material-name" label="物品名（可选）"><el-input id="sub-material-name" v-model="newSubRow[sub_parent.id].item_name" placeholder="留空按注册名翻译，名称自动添加父项前缀" maxlength="128" /></el-form-item>
      <el-form-item for="sub-material-id" label="注册名"><el-input id="sub-material-id" v-model="newSubRow[sub_parent.id].registry_id" placeholder="minecraft:stick" maxlength="128" /></el-form-item>
      <el-form-item for="sub-material-factor" label="每件父项用量">
        <el-input-number id="sub-material-factor" v-model="newSubRow[sub_parent.id].qty_per_unit" :min="0.01" :step="0.5" :precision="2" controls-position="right" />
        <span class="pch-note">× {{ sub_parent.need_qty }} = {{ Math.ceil(sub_parent.need_qty * newSubRow[sub_parent.id].qty_per_unit) }}</span>
      </el-form-item>
      <el-form-item for="sub-material-mode" label="模式">
        <el-select id="sub-material-mode" v-model="newSubRow[sub_parent.id].mode">
          <el-option :value="0" label="锁定" />
          <el-option :value="1" label="进度" />
        </el-select>
      </el-form-item>
      <el-form-item for="sub-material-sort" label="排序"><el-input-number id="sub-material-sort" v-model="newSubRow[sub_parent.id].sort_order" :min="0" controls-position="right" /></el-form-item>
      <el-button type="primary" @click="onAddSubRow(sub_parent)">确认添加</el-button>
      <el-button @click="subRowParentId = null">取消</el-button>
    </el-form>
  </el-dialog>

  <SheetArchiveDialog v-model:visible="archiveVisible" :sheet-id="sheetId" />
</template>

<style scoped>
.sheet-page {
  min-width: 0;
}

.back-link {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  margin-bottom: 8px;
  color: var(--pch-text-muted);
  font-size: var(--pch-text-sm);
}

.sheet-head {
  display: flex;
  flex-wrap: wrap;
  align-items: start;
  justify-content: space-between;
  gap: 12px 24px;
  padding-bottom: 16px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--pch-hairline);
}

.sheet-heading {
  min-width: 0;
}

.sheet-head h1 {
  margin: 0;
  color: var(--pch-text-strong);
  overflow-wrap: anywhere;
  font-size: 24px;
  font-weight: 600;
  line-height: 32px;
}

.sheet-meta,
.material-state,
.material-quantity > span,
.mobile-numbers > span,
.child-count {
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
}

.sheet-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-top: 4px;
}

.sheet-actions,
.material-toolbar,
.material-filters,
.mobile-numbers,
.material-state {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
}

.sheet-actions .el-button + .el-button {
  margin-left: 0;
}

.construction-error {
  color: var(--pch-text-muted);
  font-size: var(--pch-text-sm);
}

.joined-status {
  color: var(--pch-accent);
  font-size: var(--pch-text-sm);
}

.material-overview {
  flex-basis: 100%;
  display: grid;
  justify-items: start;
  gap: 8px;
  color: var(--pch-text-muted);
  font-size: var(--pch-text-sm);
  font-variant-numeric: tabular-nums;
}

.material-overview strong {
  margin-inline-start: 4px;
  color: var(--pch-text-strong);
  font-weight: 600;
}

.material-overview progress {
  appearance: none;
  width: min(100%, 320px);
  height: 4px;
  overflow: hidden;
  border: 0;
  border-radius: var(--pch-radius-sm);
  background: var(--pch-hairline);
}

.material-overview progress::-webkit-progress-bar { background: var(--pch-hairline); }
.material-overview progress::-webkit-progress-value { background: var(--pch-accent); }
.material-overview progress::-moz-progress-bar { background: var(--pch-accent); }

.material-toolbar {
  margin-bottom: 12px;
}

.material-toolbar h2 {
  margin: 0;
  color: var(--pch-text-strong);
  font-size: 16px;
  font-weight: 600;
}

.material-filters .el-input {
  width: 224px;
  max-width: 100%;
}

.add-material {
  margin-inline-start: auto;
}

.material-name {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;
  overflow-wrap: anywhere;
  color: var(--pch-text-strong);
}

.material-name strong,
.material-quantity strong,
.mobile-numbers strong {
  font-weight: 600;
}

.sub-material {
  margin-inline-start: 12px;
  padding-inline-start: 8px;
  border-inline-start: 2px solid var(--pch-hairline);
}

.sub-marker {
  flex: 0 0 auto;
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
}

.material-expand {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-width: 32px;
  min-height: 32px;
  padding: 4px;
  border: 1px solid var(--pch-hairline);
  border-radius: var(--pch-radius-sm);
  background: var(--pch-bg-raised);
  color: var(--pch-text);
  cursor: pointer;
}

.material-expand:focus-visible {
  outline: 2px solid var(--pch-accent);
  outline-offset: 2px;
}

.material-chevron {
  width: 6px;
  height: 6px;
  margin-inline-end: 2px;
  border-block-start: 1px solid currentColor;
  border-inline-end: 1px solid currentColor;
  transform: rotate(45deg);
}

.material-chevron.is-expanded {
  transform: rotate(135deg);
}

.material-quantity {
  display: grid;
  gap: 4px;
  line-height: 20px;
}
.delivery-summary {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  column-gap: 8px;
  font-size: var(--pch-text-sm);
  color: var(--pch-text-muted);
}

.material-quantity strong,
.mobile-numbers strong {
  color: var(--pch-text-strong);
}

.material-empty {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 16px 0;
  border-block-start: 1px solid var(--pch-hairline);
  color: var(--pch-text-muted);
}

.material-fields {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.material-fields :deep(.el-input-number) {
  width: 100%;
}

.dialog-actions {
  justify-content: flex-end;
}

.management-panel {
  display: grid;
  gap: 16px;
}

.management-panel section:not(:first-child),
.delete-project {
  padding-top: 12px;
  border-top: 1px solid var(--pch-hairline);
}

.management-panel h3 {
  margin: 0 0 8px;
  color: var(--pch-text-strong);
  font-size: 14px;
  font-weight: 600;
}

.manager-list,
.contributor-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.manager-form {
  display: grid;
  gap: 4px;
  margin-top: 8px;
}

.manager-form .el-autocomplete {
  width: 224px;
  max-width: 100%;
}

.manager-suggestion {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 8px;
}

.material-meta {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 8px 16px;
  margin: 0 0 16px;
}

.material-meta dt {
  color: var(--pch-text-muted);
}

.material-meta dd {
  margin: 0;
  overflow-wrap: anywhere;
}

:deep(.materials-only > .el-tabs__header) {
  display: none;
}

:deep(.el-table) {
  font-variant-numeric: tabular-nums;
  --el-table-row-hover-bg-color: var(--pch-bg-raised);
}

@media (max-width: 920px) {
  .compact-materials :deep(.cell) {
    display: grid;
    gap: 8px;
    padding: 4px 8px;
  }

  .sheet-actions .el-button,
  .material-expand {
    min-height: 40px;
  }
}

@media (max-width: 520px) {
  .material-toolbar h2,
  .material-toolbar .material-filters {
    flex-basis: 100%;
  }

  .material-filters {
    min-width: 0;
    flex-wrap: nowrap;
  }

  .material-filters .el-checkbox {
    flex-shrink: 0;
    margin: 0;
  }

  .material-filters .el-input {
    flex: 1;
    min-width: 0;
  }
}
</style>

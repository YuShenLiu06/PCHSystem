<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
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
import ConstructionProgress from './ConstructionProgress.vue'
import QtyValue from '../../components/QtyValue.vue'
import StackProgress from '../../components/StackProgress.vue'
import {
  MODE_LOCK,
  MODE_PROGRESS,
  isSubRow,
  phaseLabel,
  phaseTagType,
  statusLabel,
  statusTagType,
} from './sheetHelpers'
import SheetArchiveDialog from './SheetArchiveDialog.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const sheetStore = useSheetStore()

const sheetId = computed(() => Number(route.params.id))
// 表格 ref：模板拥有，作依赖传入 composable（控制展开）
const sheetTableRef = ref<any>()

const {
  sheet,
  loading,
  errorMsg,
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

// 归档文档预览（子组件拥有加载/blob 生命周期）
const archiveVisible = ref(false)

const activeTab = ref<'materials' | 'progress'>('materials')
const showTabs = computed(
  () => sheet.value?.status === 'constructing' || sheet.value?.status === 'archived',
)
// 从项目列表点进 constructing 态 → 默认展示「施工进度」tab（玩家先看施工概况，
// 再手动切「材料清单」编辑）。archived → 保持「材料清单」（只读看清单更合理）。
// 仅 sheet 首次加载（null→status）时按状态设默认；用户手动切换后不被覆盖
//（status 不变则 watch 不再触发）。
watch(
  () => sheet.value?.status,
  (status) => {
    if (status === 'constructing') activeTab.value = 'progress'
    if (status === 'collecting') activeTab.value = 'materials'
  },
)

const compact = useCompactLayout(820)
const moreId = ref<number | null>(null)
const moreRow = computed(() => sheet.value?.rows.find(r => r.id === moreId.value))
const subParent = computed(() => sheet.value?.rows.find(r => r.id === subRowParentId.value))
function closeMore() {
  moreId.value = null
}

function editMaterial(row: RowDetail) {
  onStartEdit(row)
  if (!compact.value) closeMore()
}

watch(editingRowId, (id) => {
  if (id === null) closeMore()
})

// 用户拖拽过的列宽（key=列 label）——外置为 Vue 权威态。
// 根因：el-table 在 :data 变化（treeRows 每轮新引用）时重算 min-width 列，覆盖内部拖拽态，
// 导致用户拖拽的列宽刷新/轮询后丢失。把列宽外置 + localStorage 持久化后，刷新/轮询均回填。
const COLUMN_WIDTHS_KEY = 'pch_sheet_col_widths'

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
  if (!column?.label) return
  if (compact.value) return
  columnWidths.value = { ...columnWidths.value, [column.label]: Math.round(newWidth) }
  try {
    localStorage.setItem(COLUMN_WIDTHS_KEY, JSON.stringify(columnWidths.value))
  } catch {
    // localStorage 不可用（隐私模式等）→ 仅内存态，忽略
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

function back(): void {
  router.push('/sheets')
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

// 加入施工按钮（RS-2：仅控可见性，后端 RBAC 兜底）。
// 按钮出现条件：sheet 可写（非 archived）+ sheet 处于 collecting 或 constructing。
// 按钮三态依赖 getMyConstruction 读后端活跃 participant（同一账号同时最多 1 个，后端约束）。
const myConstruction = ref<MyConstructionResult | null>(null)
const joinLoading = ref(false)

const activeSheetId = computed(() => myConstruction.value?.active?.sheet_id ?? null)
const joinButtonVisible = computed(
  () =>
    !!sheet.value &&
    !isReadOnly.value &&
    (sheet.value.status === 'collecting' || sheet.value.status === 'constructing'),
)
const joinButtonState = computed<'joined-here' | 'joined-elsewhere' | 'not-joined'>(() => {
  const active = activeSheetId.value
  if (active === null) return 'not-joined'
  return active === sheetId.value ? 'joined-here' : 'joined-elsewhere'
})

async function loadMyConstruction(): Promise<void> {
  try {
    myConstruction.value = await getMyConstruction()
  } catch {
    // 仅影响按钮文案，失败静默（401 由拦截器统一处理）
  }
}

async function onJoinConstruction(): Promise<void> {
  joinLoading.value = true
  try {
    myConstruction.value = await joinConstruction(sheetId.value)
    ElMessage.success('已加入施工')
  } catch (e: unknown) {
    ElMessage.error(extractApiError(e) ?? '加入失败')
  } finally {
    joinLoading.value = false
  }
}

async function onSwitchConstruction(): Promise<void> {
  const stillCurrent = captureAction(() => activeSheetId.value)
  const otherTitle = myConstruction.value?.active?.sheet_title
  const otherId = activeSheetId.value
  const otherLabel = otherTitle ?? (otherId !== null ? `#${otherId}` : '其他项目')
  try {
    await ElMessageBox.confirm(
      `切换到本项目会退出当前施工项目「${otherLabel}」，确认切换？`,
      '切换施工项目',
      { type: 'warning', confirmButtonText: '切换', cancelButtonText: '取消' },
    )
  } catch {
    return // 用户取消
  }
  if (!stillCurrent()) return
  joinLoading.value = true
  try {
    myConstruction.value = await switchConstruction(sheetId.value)
    ElMessage.success('已切换到本项目')
  } catch (e: unknown) {
    ElMessage.error(extractApiError(e) ?? '切换失败')
  } finally {
    joinLoading.value = false
  }
}

onMounted(() => {
  loadMyConstruction()
})

// 切换项目时重新加载（同一组件实例路由 param 变化）
watch(sheetId, () => {
  closeMore()
  archiveVisible.value = false
  loadMyConstruction()
})
</script>

<template>
  <el-card v-loading="loading">
    <template #header>
      <div v-if="sheet" class="sheet-head">
        <div class="sheet-actions">
          <el-button link @click="back">返回项目列表</el-button>
          <el-tag :type="phaseTagType(sheet.status)" effect="plain">{{ phaseLabel(sheet.status) }}</el-tag>
          <span class="pch-note">所有者 {{ sheet.owner_name }}</span>
        </div>
        <div class="sheet-actions">
          <h1 v-if="!titleEditing">{{ sheet.title }}</h1>
          <template v-else>
            <el-input v-model="titleDraft" aria-label="项目标题" maxlength="128" @keyup.enter="onSaveTitle" />
            <el-button type="primary" @click="onSaveTitle">保存</el-button>
            <el-button @click="() => { titleEditing = false; titleDraft = sheet!.title }">取消</el-button>
          </template>
          <el-button v-if="canManage && !isReadOnly && !titleEditing" link type="primary" @click="titleEditing = true">改标题</el-button>
        </div>
        <div class="sheet-actions">
          <!-- 加入施工按钮（RS-2：仅控可见性，后端 RBAC 兜底）。
               三态依赖 getMyConstruction 读后端活跃 participant：
               - not-joined → 「加入施工」（joinConstruction，后端对本 sheet 幂等）
               - joined-here → 「已在施工中」（禁用）
               - joined-elsewhere → 「切换到此项目」（switchConstruction + 二次确认） -->
          <template v-if="joinButtonVisible">
            <el-button
              v-if="joinButtonState === 'not-joined'"
              size="small"
              type="primary"
              plain
              :loading="joinLoading"
              @click="onJoinConstruction"
            >加入本项目施工</el-button>
            <el-button
              v-else-if="joinButtonState === 'joined-elsewhere'"
              size="small"
              type="warning"
              plain
              :loading="joinLoading"
              @click="onSwitchConstruction"
            >切换到此项目</el-button>
            <el-button v-else size="small" type="info" plain disabled>已加入本项目施工</el-button>
          </template>
          <!-- 已归档：查看归档文档 -->
          <el-button v-if="isReadOnly" size="small" @click="archiveVisible = true">查看归档文档</el-button>
          <el-button size="small" plain @click="onExportCSV">下载 CSV</el-button>
        </div>
        <details v-if="!isReadOnly && canEdit" class="project-settings">
          <summary>项目管理</summary>
          <div class="sheet-actions">
            <el-button v-if="sheet.status === 'collecting'" @click="onAdvance('constructing')">将项目转为施工中</el-button>
            <el-button v-if="canManage" @click="onAdvance('archived')">
              {{ sheet.status === 'collecting' ? '直接归档' : '标记施工完成并归档' }}
            </el-button>
            <el-button v-if="canManage" type="danger" plain @click="onDeleteSheet">删除项目</el-button>
          </div>
        </details>
      </div>
      <div v-else>项目详情</div>
    </template>

    <el-result v-if="errorMsg && !sheet" icon="error" title="加载失败" :sub-title="errorMsg" />

    <template v-else-if="sheet">
      <el-tabs v-model="activeTab" :class="{ 'materials-only': !showTabs }">
        <el-tab-pane label="材料清单" name="materials">
          <div v-if="!isReadOnly" class="pch-toolbar">
            <span>协管员</span>
            <span v-if="sheet.managers.length === 0" class="pch-dash">无</span>
            <span v-for="m in sheet.managers" :key="m.web_account_id" class="manager-entry">
              {{ m.display_name }}
              <el-button v-if="isSelfManager(m)" link @click="onRevokeManager(m.web_account_id)">退出协管</el-button>
              <el-button v-else-if="canManage" link :aria-label="`撤销${m.display_name}的协管权限`" @click="onRevokeManager(m.web_account_id)">撤销协管权限</el-button>
            </span>
            <template v-if="canManage">
              <el-autocomplete
                v-model="managerInputName"
                :fetch-suggestions="(q: string, cb: (r: { player_uuid: string; player_name: string; display_name: string }[]) => void) => searchPlayers(q).then(cb).catch(() => cb([]))"
                aria-label="选择协管员" placeholder="玩家名或昵称"
                value-key="display_name"
                size="small"
                style="width: 240px;"
                @select="(item: { player_uuid: string }) => { managerPickedUuid = item.player_uuid }"
                @input="managerPickedUuid = ''"
              >
                <!-- #41：主显昵称（display_name），与游戏名不同时副显游戏名提示 -->
                <template #default="{ item }">
                  <div style="display: flex; justify-content: space-between; align-items: baseline; gap: 8px;">
                    <span>{{ item.display_name }}</span>
                    <span v-if="item.display_name !== item.player_name" class="pch-note">{{ item.player_name }}</span>
                  </div>
                </template>
              </el-autocomplete>
              <el-button size="small" type="primary" plain @click="onGrantManager">添加协管员</el-button>
            </template>
          </div>
          <details v-if="canEdit && !isReadOnly" class="add-material" :open="!compact || !treeRows.length">
            <summary>新增材料</summary>
            <el-form label-position="top" class="material-fields" @submit.prevent="onAddRow">
              <el-form-item label="物品名"><el-input v-model="newRow.item_name" maxlength="128" /></el-form-item>
              <el-form-item label="注册名（可选）"><el-input v-model="newRow.registry_id" placeholder="minecraft:stone" maxlength="128" /></el-form-item>
              <el-form-item label="需求数量"><el-input-number v-model="newRow.need_qty" :min="0" controls-position="right" /></el-form-item>
              <el-form-item label="模式">
                <el-select v-model="newRow.mode">
                  <el-option :value="0" label="锁定" />
                  <el-option :value="1" label="进度" />
                </el-select>
              </el-form-item>
              <el-form-item label="排序"><el-input-number v-model="newRow.sort_order" :min="0" controls-position="right" /></el-form-item>
              <el-button native-type="submit" type="primary">添加材料</el-button>
            </el-form>
          </details>

          <!-- 树状表格：顶层行 + 嵌套子行（el-table tree mode）。indent 加大让父子层级更直观 -->
          <el-table
            ref="sheetTableRef"
            :data="treeRows"
            border
            row-key="id"
            :indent="compact ? 12 : 24"
            :show-header="!compact"
            :class="{ 'compact-materials': compact }"
            :tree-props="{ children: 'children' }"
            @header-dragend="onHeaderDragEnd"
          >
            <template v-if="!compact">
              <el-table-column label="物品名" min-width="144" class-name="tree-name-col" :width="columnWidths['物品名']">
                <template #default="{ row }">
                  <el-input
                    v-if="canEdit && !isReadOnly && editingRowId === row.id"
                    v-model="rowDrafts[row.id].item_name"
                    maxlength="128"
                  />
                  <span v-else>{{ row.item_name }}</span>
                </template>
              </el-table-column>

              <el-table-column label="注册名" min-width="144" :width="columnWidths['注册名']">
                <template #default="{ row }">
                  <el-input
                    v-if="canEdit && !isReadOnly && editingRowId === row.id"
                    v-model="rowDrafts[row.id].registry_id"
                    placeholder="minecraft:stone"
                    maxlength="128"
                    size="small"
                  />
                  <span v-else-if="row.registry_id" class="pch-note">{{ row.registry_id }}</span>
                  <span v-else class="pch-dash">—</span>
                </template>
              </el-table-column>

              <el-table-column label="需要数量" align="right" :width="columnWidths['需要数量'] ?? 100">
                <template #default="{ row }">
                  <el-input-number
                    v-if="canEdit && !isReadOnly && editingRowId === row.id && !isSubRow(row)"
                    v-model="rowDrafts[row.id].need_qty"
                    :min="0"
                    placeholder="数量"
                    controls-position="right"
                    size="small"
                  />
                  <span v-else>{{ row.need_qty }}</span>
                </template>
              </el-table-column>

              <el-table-column label="倍数" align="right" :width="columnWidths['倍数'] ?? 88">
                <template #default="{ row }">
                  <template v-if="isSubRow(row)">
                    <el-input-number
                      v-if="canEdit && !isReadOnly && editingRowId === row.id"
                      v-model="rowDrafts[row.id].qty_per_unit"
                      :min="0.01"
                      :step="0.5"
                      :precision="2"
                      controls-position="right"
                      size="small"
                    />
                    <span v-else>{{ row.qty_per_unit }}</span>
                  </template>
                  <span v-else class="pch-dash">—</span>
                </template>
              </el-table-column>

              <!-- 换算列：库存记数排版（盒/组/个精确分段，等宽对齐），非 formatQty 的单一近似量级 -->
              <el-table-column label="换算" align="right" :width="columnWidths['换算'] ?? 104" class-name="pch-num-col">
                <template #default="{ row }">
                  <QtyValue :value="row.need_qty" />
                </template>
              </el-table-column>

              <!-- 模式列：可编辑行均可切换（issue #80：子行独立选模式，父行切换不再级联子行） -->
              <el-table-column label="模式" :width="columnWidths['模式'] ?? 80">
                <template #default="{ row }">
                  <el-select
                    v-if="canEdit && !isReadOnly && editingRowId === row.id"
                    v-model="rowDrafts[row.id].mode"
                    size="small"
                  >
                    <el-option :value="0" label="锁定" />
                    <el-option :value="1" label="进度" />
                  </el-select>
                  <span v-else>{{ row.mode === 1 ? '进度' : '锁定' }}</span>
                </template>
              </el-table-column>

              <!-- 认领者/贡献者列：lock 显单人 claimant_name；progress 显 contributors 多人 tag -->
              <el-table-column label="认领者 / 贡献者" :width="columnWidths['认领者 / 贡献者'] ?? columnWidths['认领者'] ?? 132">
                <template #default="{ row }">
                  <template v-if="row.mode === MODE_PROGRESS">
                    <template v-if="row.contributors && row.contributors.length">
                      <el-tag
                        v-for="c in row.contributors"
                        :key="c.account_id ?? c.member_uuids[0]"
                        size="small"
                        style="margin: 2px;"
                      >
                        {{ c.display_name }}
                      </el-tag>
                    </template>
                    <span v-else class="pch-dash">—</span>
                  </template>
                  <template v-else>
                    <span v-if="row.claimant_name">{{ row.claimant_name }}</span>
                    <span v-else class="pch-dash">—</span>
                  </template>
                </template>
              </el-table-column>

              <!-- 状态列：el-tag，open 灰/claimed 蓝/done 绿 -->
              <el-table-column label="状态" :width="columnWidths['状态'] ?? 80" align="center">
                <template #default="{ row }">
                  <el-tag
                    v-if="!isRowFrozen(row)"
                    :type="statusTagType(row.status as 'open' | 'claimed' | 'done')"
                    size="small"
                  >
                    {{ statusLabel(row.status, row.mode) }}
                  </el-tag>
                  <el-tag v-else type="info" size="small" effect="plain">已锁定</el-tag>
                </template>
              </el-table-column>

              <!-- 交付进度列：lock/progress 均显 delivered/need（issue #80：lock 子行可见「完毕」进度） -->
              <el-table-column label="交付进度" :width="columnWidths['交付进度'] ?? 196">
                <template #default="{ row }">
                  <!-- 刻度锚在「组」边界（玩家按组搬箱），≤32 组可见刻度 -->
                  <div class="pch-delivery">
                    <span v-if="row.need_qty > 0" class="pch-delivery__nums">
                      <QtyValue :value="row.delivered_qty" />
                      <span class="pch-delivery__sep">/</span>
                      <QtyValue :value="row.need_qty" muted />
                    </span>
                    <StackProgress :delivered="row.delivered_qty" :need="row.need_qty" />
                  </div>
                </template>
              </el-table-column>

              <!-- 排序列：拥有者可编辑 -->
              <el-table-column label="排序" align="right" :width="columnWidths['排序'] ?? 84">
                <template #default="{ row }">
                  <el-input-number
                    v-if="canEdit && !isReadOnly && editingRowId === row.id"
                    v-model="rowDrafts[row.id].sort_order"
                    :min="0"
                    placeholder="排序"
                    controls-position="right"
                    size="small"
                  />
                  <span v-else>{{ row.sort_order }}</span>
                </template>
              </el-table-column>

            </template>
            <el-table-column
              v-if="compact || !isReadOnly"
              :key="compact ? 'mobile' : 'actions'"
              label="操作"
              :width="compact ? undefined : columnWidths['操作'] ?? 184"
              :fixed="compact ? false : 'right'"
            >
              <template #default="{ row }">
                <div class="material-body">
                  <div v-if="compact" class="material-name">
                    <strong>{{ row.item_name }}</strong>
                    <span>{{ isRowFrozen(row) ? '已锁定' : statusLabel(row.status, row.mode) }}</span>
                  </div>
                  <div v-if="compact" class="pch-delivery">
                    <span v-if="row.need_qty > 0">已交 {{ row.delivered_qty }} / {{ row.need_qty }} 个</span>
                    <StackProgress :delivered="row.delivered_qty" :need="row.need_qty" />
                  </div>
                  <div class="sheet-actions">
                    <template v-if="!isReadOnly && !isRowFrozen(row)">
                      <template v-if="editingRowId === row.id && !compact && canEdit">
                        <el-button type="primary" @click="isSubRow(row) ? onSaveSubRow(row) : onSaveRow(row)">保存</el-button>
                        <el-button @click="onCancelEdit(row)">取消</el-button>
                      </template>
                      <template v-else>
                        <el-button v-if="canClaimRow(row)" type="primary" @click="onClaim(row)">认领</el-button>
                        <el-button v-if="row.mode === MODE_PROGRESS && row.status !== 'done' && auth.player" type="primary" @click="onContribute(row)">上交材料</el-button>
                        <el-button v-if="row.mode === MODE_LOCK && isClaimant(row) && row.status === 'claimed'" type="primary" @click="onSetDelivery(row)">备齐</el-button>
                      </template>
                    </template>
                    <span v-if="isRowFrozen(row)" class="pch-note">父行已备齐，子行已锁定</span>
                    <el-button
                      v-if="compact || (!isRowFrozen(row) && editingRowId !== row.id && (canEdit || isClaimant(row)))"
                      :aria-label="`${row.item_name}的更多操作`"
                      @click="moreId = row.id"
                    >更多</el-button>
                  </div>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
        <el-tab-pane v-if="showTabs" label="施工进度" name="progress">
          <ConstructionProgress :sheet-id="sheetId" />
        </el-tab-pane>
      </el-tabs>
    </template>
  </el-card>

  <el-dialog
    v-if="moreRow"
    :model-value="true"
    :title="moreRow.item_name"
    width="min(440px, calc(100vw - 32px))"
    @close="editingRowId === moreRow.id ? onCancelEdit(moreRow) : closeMore()"
  >
    <el-form v-if="compact && canEdit && !isReadOnly && !isRowFrozen(moreRow) && editingRowId === moreRow.id" label-position="top">
      <el-form-item label="物品名"><el-input v-model="rowDrafts[moreRow.id].item_name" maxlength="128" /></el-form-item>
      <el-form-item label="注册名"><el-input v-model="rowDrafts[moreRow.id].registry_id" maxlength="128" /></el-form-item>
      <el-form-item v-if="isSubRow(moreRow)" label="倍数"><el-input-number v-model="rowDrafts[moreRow.id].qty_per_unit" :min="0.01" :step="0.5" :precision="2" /></el-form-item>
      <el-form-item v-else label="需求数量"><el-input-number v-model="rowDrafts[moreRow.id].need_qty" :min="0" /></el-form-item>
      <el-form-item label="模式">
        <el-select v-model="rowDrafts[moreRow.id].mode">
          <el-option :value="0" label="锁定" />
          <el-option :value="1" label="进度" />
        </el-select>
      </el-form-item>
      <el-form-item label="排序"><el-input-number v-model="rowDrafts[moreRow.id].sort_order" :min="0" /></el-form-item>
      <el-button type="primary" @click="isSubRow(moreRow) ? onSaveSubRow(moreRow) : onSaveRow(moreRow)">保存</el-button>
      <el-button @click="onCancelEdit(moreRow)">取消</el-button>
    </el-form>
    <template v-else>
      <dl class="material-meta">
        <dt>注册名</dt><dd>{{ moreRow.registry_id || '—' }}</dd>
        <dt>需求数量</dt><dd>{{ moreRow.need_qty }} 个（<QtyValue :value="moreRow.need_qty" />）</dd>
        <dt>已交数量</dt><dd>{{ moreRow.delivered_qty }} 个（<QtyValue :value="moreRow.delivered_qty" />）</dd>
        <template v-if="isSubRow(moreRow)">
          <dt>倍数</dt><dd>{{ moreRow.qty_per_unit }}</dd>
        </template>
        <dt>排序</dt><dd>{{ moreRow.sort_order }}</dd>
        <dt>模式</dt><dd>{{ moreRow.mode === MODE_PROGRESS ? '进度' : '锁定' }}</dd>
        <template v-if="moreRow.mode === MODE_PROGRESS">
          <dt>贡献者</dt><dd>{{ moreRow.contributors.map(c => c.display_name).join('、') || '—' }}</dd>
        </template>
        <template v-else><dt>认领者</dt><dd>{{ moreRow.claimant_name || '—' }}</dd></template>
      </dl>
      <div v-if="!isReadOnly && !isRowFrozen(moreRow)" class="sheet-actions">
        <el-button v-if="canEdit" @click="editMaterial(moreRow)">编辑</el-button>
        <el-button v-if="canEdit && !isSubRow(moreRow) && moreRow.status !== 'done'" @click="onStartSubRow(moreRow); closeMore()">添加子物品</el-button>
        <el-button v-if="canEdit && moreRow.mode === MODE_PROGRESS" @click="onAdjustProgress(moreRow); closeMore()">调整进度</el-button>
        <el-button v-if="canReleaseRow(moreRow) && ((canEdit && moreRow.status !== 'open') || (isClaimant(moreRow) && moreRow.status === 'claimed'))" @click="onRelease(moreRow); closeMore()">{{ canEdit ? '解除锁定' : '放弃' }}</el-button>
        <el-button v-if="moreRow.mode === MODE_LOCK && (isClaimant(moreRow) || canEdit) && moreRow.status === 'done'" @click="onReject(moreRow); closeMore()">打回</el-button>
        <el-button v-if="canEdit" type="danger" plain @click="isSubRow(moreRow) ? onDeleteSubRow(moreRow) : onDeleteRow(moreRow); closeMore()">删除材料</el-button>
      </div>
    </template>
  </el-dialog>

  <el-dialog
    v-if="subParent && newSubRow[subParent.id] && canEdit && !isReadOnly && subParent.status !== 'done'"
    :model-value="true"
    :title="`为「${subParent.item_name}」添加子物品`"
    width="min(440px, calc(100vw - 32px))"
    @close="subRowParentId = null"
  >
    <el-form label-position="top">
      <el-form-item label="物品名（可选）"><el-input v-model="newSubRow[subParent.id].item_name" placeholder="留空按注册名翻译，名称自动添加父项前缀" maxlength="128" /></el-form-item>
      <el-form-item label="注册名"><el-input v-model="newSubRow[subParent.id].registry_id" placeholder="minecraft:stick" maxlength="128" /></el-form-item>
      <el-form-item label="倍数">
        <el-input-number v-model="newSubRow[subParent.id].qty_per_unit" :min="0.01" :step="0.5" :precision="2" controls-position="right" />
        <span class="pch-note">× {{ subParent.need_qty }} = {{ Math.ceil(subParent.need_qty * newSubRow[subParent.id].qty_per_unit) }}</span>
      </el-form-item>
      <el-form-item label="模式">
        <el-select v-model="newSubRow[subParent.id].mode">
          <el-option :value="0" label="锁定" />
          <el-option :value="1" label="进度" />
        </el-select>
      </el-form-item>
      <el-form-item label="排序"><el-input-number v-model="newSubRow[subParent.id].sort_order" :min="0" controls-position="right" /></el-form-item>
      <el-button type="primary" @click="onAddSubRow(subParent)">确认添加</el-button>
      <el-button @click="subRowParentId = null">取消</el-button>
    </el-form>
  </el-dialog>

  <!-- 归档文档预览（text/markdown + 贡献占比图）—— 子组件拥有加载/blob 生命周期
       （ConstructionProgress 已移入 constructing/archived 态的「施工进度」tab-pane） -->
  <SheetArchiveDialog v-model:visible="archiveVisible" :sheet-id="sheetId" />
</template>

<style scoped>
/*
 * 树状列（物品名）缩进修复：
 * el-table 把 el-table__indent（缩进）/ 展开图标 / el-table__placeholder（占位）注入该列的 .cell，
 * 紧贴 slot 内容之前。owner 编辑态的 el-input 默认 width:100%，与前面的缩进挤不下同一行 →
 * 输入框换行到 .cell 最左，视觉上"吃掉"了缩进（父子输入框都贴左边，看不出层级）。
 * 非 owner 态是 <span> 文本，内联顺排有缩进 —— 故仅 owner 视角无缩进。
 * 修法：该列 .cell 改 flex 横排，输入框 flex:1 + min-width:0 吃剩余宽度，
 * 缩进/图标/占位各守其位不再被挤掉。仅作用 tree-name-col 列，其它列不受影响。
 */
:deep(.tree-name-col .cell) {
  display: flex;
  align-items: center;
}

:deep(.tree-name-col .cell .el-input) {
  flex: 1;
  min-width: 0;
}

/* 交付进度单元：记数行 + 刻度条两行 */
.pch-delivery {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-variant-numeric: tabular-nums;
}

.pch-delivery__nums {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  flex-wrap: wrap;
  font-size: var(--pch-text-xs);
}

.pch-delivery__sep {
  color: var(--pch-text-muted);
}

.sheet-head,
.material-body {
  display: grid;
  gap: 8px;
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
  overflow-wrap: anywhere;
}

.sheet-head h1 {
  font-size: 24px;
  font-weight: 600;
  margin: 0;
}

.sheet-actions,
.manager-entry,
.material-name {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.sheet-actions .el-button + .el-button {
  margin-left: 0;
}

.project-settings summary,
.add-material summary {
  width: fit-content;
  cursor: pointer;
  padding: 8px 0;
  font-size: 14px;
  font-weight: 500;
}

.add-material {
  margin-bottom: 12px;
}

.material-fields {
  display: grid;
  align-items: end;
  grid-template-columns: 2fr 2fr 1fr 1fr 1fr auto;
  gap: 12px;
}

.material-fields :deep(.el-form-item) {
  min-width: 0;
  margin-bottom: 0;
}

.material-fields :deep(.el-input-number),
:deep(.el-table .el-input-number) {
  width: 100%;
}

.material-meta {
  display: grid;
  grid-template-columns: auto 1fr;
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

.material-name {
  justify-content: space-between;
}

.material-name strong {
  font-weight: 600;
}

:deep(.materials-only > .el-tabs__header) {
  display: none;
}

:deep(.el-table) {
  font-variant-numeric: tabular-nums;
}

@media (max-width: 1024px) {
  .material-fields {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 820px) {
  .material-fields {
    grid-template-columns: minmax(0, 1fr);
  }

  .compact-materials :deep(.cell) {
    display: flex;
    align-items: flex-start;
    padding: 4px 8px;
  }

  .material-body {
    flex: 1;
  }

  .sheet-actions .el-button,
  .manager-entry .el-button,
  .material-fields .el-button,
  summary {
    min-height: 40px;
  }

  .material-body .sheet-actions:empty {
    display: none;
  }
}
</style>

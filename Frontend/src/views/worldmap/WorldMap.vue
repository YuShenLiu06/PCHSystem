<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { isAxiosError } from 'axios'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  createWaypoint,
  deleteWaypoint,
  getChunksMeta,
  getMapSettings,
  getRenderProgress,
  getWorldsOverview,
  listTileVersions,
  listWaypoints,
  listWorldTiles,
  rollbackTileVersion,
  triggerGcNow,
  triggerRenderNow,
  updateMapSettings,
  updateWaypoint,
  updateWaypointSubscription,
  type ChunkAttribution,
  type DimensionSummary,
  type RenderProgress,
  type RenderRunBrief,
  type TileEntry,
  type TileVersionEntry,
  type WaypointItem,
  type WaypointVisibility,
  type WorldMapStorageStats,
  type WorldMapSettings,
  type WorldsOverview,
} from '../../api/worldmap'
import MapCanvas from '../../components/worldmap/MapCanvas.vue'
import { confirmAction } from '../../composables/useConfirm'
import { useAuthStore } from '../../stores/auth'
import { extractApiError } from '../../utils/error'
import {
  chunkKey,
  formatMapTime,
  selectPyramidZoom,
  triggerReasonLabel,
  visibilityLabel,
  type MapCamera,
  type MapDetailLevel,
  type PyramidZoom,
} from '../../utils/worldmapCoords'
import { clampScale } from '../../utils/worldmapGestures'

const auth = useAuthStore()
const isAdmin = computed(
  () => auth.account?.role === 'admin' || auth.account?.role === 'owner',
)

const loading = ref(false)
const overview = ref<WorldsOverview | null>(null)
const currentDim = ref('minecraft:overworld')
const tilesByZoom = ref<Record<number, TileEntry[]>>({})
const chunkMetaMap = ref<Map<string, ChunkAttribution>>(new Map())
const waypoints = ref<WaypointItem[]>([])
const versions = ref<TileVersionEntry[]>([])
const recentRuns = ref<RenderRunBrief[]>([])

const MOBILE_MEDIA_QUERY = '(max-width: 820px)'
const isMobile = ref(
  typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(MOBILE_MEDIA_QUERY).matches
    : false,
)
let mobileMediaQueryList: MediaQueryList | null = null

const sidebarTab = ref<'waypoints' | 'versions'>('waypoints')
const showSidebar = ref(!isMobile.value)
const mobileToolsOpen = ref(false)
const showChunkGrid = ref(true)
const pickCoordMode = ref(false)
const visibilityFilter = ref<'all' | 'subscribed' | WaypointVisibility>('all')
const searchQuery = ref('')
const previewVersion = ref<TileVersionEntry | null>(null)
const updatingSubscriptions = reactive(new Set<string>())

const camera = ref<MapCamera>({ centerX: 0, centerZ: 0, pxPerBlock: 2 })
const lastViewport = ref<{
  min_cx: number
  max_cx: number
  min_cz: number
  max_cz: number
  z: PyramidZoom
  detailLevel: MapDetailLevel
} | null>(null)
// 同维度刷新只让旧索引失效，继续展现已有图像直到新索引到达。
const loadedZoomLevels = new Set<PyramidZoom>()
let indexGeneration = 0
let overviewRequest = 0

// 标点弹窗表单
const wpDialogOpen = ref(false)
const editingWaypoint = ref<WaypointItem | null>(null)
const refreshWaypointHeight = ref(false)
const wpSaving = ref(false)
const waypointConflict = ref(false)
const wpForm = reactive<{
  name: string
  visibility: WaypointVisibility
  x: number
  z: number
  color: string
  icon: string
  description: string
}>({
  name: '',
  visibility: 'personal',
  x: 0,
  z: 0,
  color: '#4ade80',
  icon: 'pin',
  description: '',
})

const latestEditableWaypoint = computed(() => waypoints.value.find(
  (point) => point.id === editingWaypoint.value?.id && point.can_edit &&
    point.content_hash !== editingWaypoint.value.content_hash,
))

const waypointUsesSurface = computed(() =>
  !editingWaypoint.value || refreshWaypointHeight.value ||
  wpForm.x !== editingWaypoint.value.x || wpForm.z !== editingWaypoint.value.z,
)

const COLOR_PRESETS = {
  '#4ade80': '绿色', '#38bdf8': '蓝色', '#facc15': '黄色',
  '#dc5b4a': '红色', '#c084fc': '紫色', '#f97316': '橙色',
}
const WAYPOINT_ICONS = {
  pin: '默认', point: '圆点', apple: '苹果', axe: '斧头', boat: '船', camera: '相机',
  carrot: '胡萝卜', chicken: '鸡', cloud: '云', diamond: '钻石', fire: '火', fish: '鱼',
  flower: '花', gear: '齿轮', heart: '爱心', hoe: '锄头', house: '房子', key: '钥匙',
  like: '喜欢', minecart: '矿车', mushroom: '蘑菇', person: '人物', pickaxe: '镐子',
  record: '唱片', science: '科学', shovel: '铲子', skull: '骷髅', star: '星星',
  steak: '牛排', temple: '神庙', tree: '树', wheat: '小麦',
}

// 管理员定时覆盖与渲染设置弹窗
const settingsDialogOpen = ref(false)
let settingsSession = 0

function endSettingsSession(): void {
  settingsSession += 1
}

function isCurrentSettingsSession(session: number): boolean {
  return settingsDialogOpen.value && settingsSession === session
}

const renderingNow = ref(false)
const renderProgress = ref<RenderProgress | null>(null)
let renderPollTimer: number | null = null
let pollGeneration = 0

const renderProgressPercent = computed(() => {
  const p = renderProgress.value
  if (!p) return 0
  if (p.phase === 'completed') return 100
  if (p.phase === 'pyramid') return 95
  if (p.total_tiles <= 0) return p.running ? 5 : 0
  return Math.min(94, Math.round((p.done_tiles / p.total_tiles) * 90) + 4)
})

const renderPhaseLabel = computed(() => {
  const p = renderProgress.value
  if (!p) return ''
  switch (p.phase) {
    case 'scanning':
      return '正在扫描服务器 .mca 存档…'
    case 'rendering':
      return `正在分批渲染瓦片（${p.done_tiles} / ${p.total_tiles}）`
    case 'pyramid':
      return '正在汇总高层缩略金字塔…'
    case 'completed':
      return `渲染完成（${p.chunks_processed} 区块 · ${p.tiles_updated} 瓦片）`
    case 'failed':
      return `渲染失败：${p.error_message || '未知错误'}`
    default:
      return ''
  }
})
const runningGc = ref(false)
const savingSettings = ref(false)
const storageStats = ref<WorldMapStorageStats | null>(null)
const renderOpts = reactive({
  force: false,
  discoverFromWorld: false,
})
const settingsForm = reactive({
  sync_enabled: true,
  auto_render_enabled: true,
  refresh_interval_seconds: 300,
  max_chunks_per_sync: 2048,
  enable_pixel_delta: true,
  version_retention_count: 20,
  version_retention_days: 30,
  gc_interval_hours: 24,
  render_engine: undefined as WorldMapSettings['render_engine'],
})
const savedSettings = ref<WorldMapSettings | null>(null)
const settingsLoading = ref(false)
const settingsDirty = computed(() => {
  const saved = savedSettings.value
  return saved && (Object.keys(settingsForm) as (keyof typeof settingsForm)[])
    .some(key => settingsForm[key] !== saved[key])
})

function applySettings(settings: WorldMapSettings): void {
  savedSettings.value = { ...settings }
  for (const key of Object.keys(settingsForm) as (keyof typeof settingsForm)[]) {
    Object.assign(settingsForm, { [key]: savedSettings.value[key] })
  }
}

function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || bytes < 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

const currentDimSummary = computed<DimensionSummary | null>(() => {
  return (
    overview.value?.dimensions.find((d) => d.dimension_key === currentDim.value) ??
    overview.value?.dimensions[0] ??
    null
  )
})

function dimensionName(key: string): string {
  return overview.value?.dimensions.find(d => d.dimension_key === key)?.display_name || key
}

const scheduleText = computed(() => {
  const info = overview.value
  if (!info?.settings.auto_render_enabled) return '定时覆盖已暂停'
  if (info.scheduler_state === 'paused_no_players') return '服内无玩家 · 渲染计时器已休眠'
  const next = info.next_scheduled_at ? ` · 下次 ${formatMapTime(info.next_scheduled_at)}` : ''
  return `每 ${info.settings.refresh_interval_seconds} 秒更新${next}`
})

const visibleWaypoints = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return waypoints.value.filter((w) => {
    const filter = visibilityFilter.value
    if (filter === 'subscribed' ? !w.is_subscribed : filter !== 'all' && w.visibility !== filter) {
      return false
    }
    if (q) {
      const hay = `${w.name} ${w.owner_name} ${w.description ?? ''}`.toLowerCase()
      if (!hay.includes(q)) return false
    }
    return true
  })
})

const waypointCounts = computed(() => {
  let pub = 0
  let priv = 0
  let shared = 0
  let subscribed = 0
  for (const w of waypoints.value) {
    if (w.visibility === 'public') pub++
    else if (w.visibility === 'personal') priv++
    else shared++
    if (w.is_subscribed) subscribed++
  }
  return { all: waypoints.value.length, public: pub, personal: priv, shared, subscribed }
})

function zoomBy(factor: number): void {
  camera.value = {
    ...camera.value,
    pxPerBlock: clampScale(camera.value.pxPerBlock * factor),
  }
}

function centerCameraOnDimension(dim: DimensionSummary | null): void {
  if (
    dim &&
    dim.min_cx !== null &&
    dim.max_cx !== null &&
    dim.min_cz !== null &&
    dim.max_cz !== null
  ) {
    const cxMid = (dim.min_cx + dim.max_cx + 1) / 2
    const czMid = (dim.min_cz + dim.max_cz + 1) / 2
    camera.value = { centerX: cxMid * 16, centerZ: czMid * 16, pxPerBlock: 2 }
  } else {
    camera.value = { centerX: 0, centerZ: 0, pxPerBlock: 2 }
  }
}

/** 按需懒加载指定缩放层的瓦片索引（避免首屏全量拉 5 层） */
async function ensureZoomLevelIndexed(dimKey: string, z: PyramidZoom): Promise<void> {
  if (loadedZoomLevels.has(z)) return
  loadedZoomLevels.add(z)
  const generation = indexGeneration
  try {
    const res = await listWorldTiles(dimKey, z)
    if (generation !== indexGeneration || dimKey !== currentDim.value) return
    tilesByZoom.value = { ...tilesByZoom.value, [z]: res.tiles }
  } catch {
    if (generation === indexGeneration) loadedZoomLevels.delete(z)
  }
}

async function loadTilesForDimension(dimKey: string, manual = false): Promise<void> {
  indexGeneration++
  loadedZoomLevels.clear()
  const activeZ = selectPyramidZoom(camera.value.pxPerBlock)
  const requests = [ensureZoomLevelIndexed(dimKey, activeZ)]
  // z-2 到 z-4 在收尾时统一生成。用户在远景点刷新时，可用每批已提交的 z-1 补图。
  if (manual && activeZ <= -2) requests.push(ensureZoomLevelIndexed(dimKey, -1))
  await Promise.all(requests)
}

async function loadWaypointsForDimension(dimKey: string): Promise<void> {
  const points = await listWaypoints({ dimension_key: dimKey, visibility: 'all' })
  if (currentDim.value === dimKey) waypoints.value = points
}

async function loadVersionsForDimension(dimKey: string): Promise<void> {
  const generation = indexGeneration
  const items = await listTileVersions(dimKey, { z: 0, limit: 50 })
  if (generation === indexGeneration && dimKey === currentDim.value) versions.value = items
}

async function loadViewportChunks(): Promise<void> {
  const bounds = lastViewport.value
  if (!bounds) return
  // 远景（tile / overview LOD）不发逐区块查询，直接复用当前层瓦片索引，省流量与 DB 压力
  if (bounds.detailLevel !== 'chunk') return
  try {
    const generation = indexGeneration
    const list = await getChunksMeta(currentDim.value, {
      min_cx: bounds.min_cx,
      max_cx: bounds.max_cx,
      min_cz: bounds.min_cz,
      max_cz: bounds.max_cz,
    })
    if (generation !== indexGeneration || bounds !== lastViewport.value) return
    const next = new Map<string, ChunkAttribution>()
    for (const c of list) {
      next.set(chunkKey(c.cx, c.cz), c)
    }
    chunkMetaMap.value = next
  } catch {
    // 静默忽略瞬时视口拉取失败
  }
}

let pendingMapLoad: Promise<void> | undefined
function loadAll(manual = false): Promise<void> {
  pendingMapLoad = loadMap(manual)
  return pendingMapLoad
}

async function loadMap(manual: boolean): Promise<void> {
  const request = ++overviewRequest
  loading.value = true
  try {
    const ov = await getWorldsOverview()
    if (request !== overviewRequest) return
    overview.value = ov
    if (
      ov.dimensions.length > 0 &&
      !ov.dimensions.some((d) => d.dimension_key === currentDim.value)
    ) {
      currentDim.value = ov.dimensions[0].dimension_key
      return // 维度监听器负责加载
    }

    await Promise.all([
      loadTilesForDimension(currentDim.value, manual),
      loadWaypointsForDimension(currentDim.value),
      loadVersionsForDimension(currentDim.value),
    ])
    if (request === overviewRequest) await loadViewportChunks()
  } catch {
    if (request === overviewRequest) ElMessage.error('加载全服地图数据失败')
  } finally {
    if (request === overviewRequest) loading.value = false
  }
}

function onViewportChange(bounds: {
  min_cx: number
  max_cx: number
  min_cz: number
  max_cz: number
  z: PyramidZoom
  detailLevel: MapDetailLevel
}): void {
  void ensureZoomLevelIndexed(currentDim.value, bounds.z)
  // 工具栏换行也会触发 ResizeObserver。查询范围没变时复用当前请求和数据。
  const prev = lastViewport.value
  if (prev && prev.z === bounds.z && prev.detailLevel === bounds.detailLevel &&
      prev.min_cx === bounds.min_cx && prev.max_cx === bounds.max_cx &&
      prev.min_cz === bounds.min_cz && prev.max_cz === bounds.max_cz) return
  lastViewport.value = bounds
  if (bounds.detailLevel === 'chunk') {
    void loadViewportChunks()
  }
}

function openCreateWaypoint(coord?: { x: number; z: number }): void {
  editingWaypoint.value = null
  waypointConflict.value = false
  refreshWaypointHeight.value = false
  wpForm.name = ''
  const filter = visibilityFilter.value
  wpForm.visibility = filter === 'public' || filter === 'shared' ? filter : 'personal'
  wpForm.x = coord ? coord.x : Math.round(camera.value.centerX)
  wpForm.z = coord ? coord.z : Math.round(camera.value.centerZ)
  wpForm.color = wpForm.visibility === 'personal' ? '#dc5b4a' : '#4ade80'
  wpForm.icon = 'pin'
  wpForm.description = ''
  pickCoordMode.value = false
  wpDialogOpen.value = true
}

function openEditWaypoint(wp: WaypointItem): void {
  editingWaypoint.value = wp
  waypointConflict.value = false
  refreshWaypointHeight.value = false
  wpForm.name = wp.name
  wpForm.visibility = wp.visibility
  wpForm.x = wp.x
  wpForm.z = wp.z
  wpForm.color = wp.color
  wpForm.icon = wp.icon
  wpForm.description = wp.description ?? ''
  wpDialogOpen.value = true
}

function saveConflictAsPersonal(): void {
  editingWaypoint.value = null
  waypointConflict.value = false
  wpForm.visibility = 'personal'
}

async function refreshWaypointsAfterConflict(): Promise<void> {
  await loadWaypointsForDimension(currentDim.value).catch(() => {
    ElMessage.warning('暂时无法加载云端最新版')
  })
}

function waypointLocation(dim: string, x: number, y: number | null, z: number): string {
  return `${dimensionName(dim)} · X ${x}，Y ${y ?? '按地表定位'}，Z ${z}`
}

function confirmPublication(
  visibility: WaypointVisibility, name: string, location: string,
): Promise<boolean> {
  const shared = visibility === 'shared'
  return confirmAction({
    title: shared ? '发布共享标点' : '发布公共标点',
    message: `「${name}」位于${location}。发布后全服玩家都能看到标点名称、坐标和备注${shared ? '，并可订阅此标点' : ''}。`,
    confirmText: shared ? '发布供订阅' : '发布到全服',
  })
}

async function submitWaypoint(): Promise<void> {
  if (waypointConflict.value || wpSaving.value) return
  if (!wpForm.name.trim()) {
    ElMessage.warning('请填写标点名称')
    return
  }
  if (!Number.isInteger(wpForm.x) || !Number.isInteger(wpForm.z)) {
    ElMessage.warning('请填写整数坐标 X 和 Z')
    return
  }
  wpSaving.value = true
  try {
    const fields = {
      name: wpForm.name.trim(),
      visibility: wpForm.visibility,
      color: wpForm.color,
      icon: wpForm.icon.trim() || 'pin',
      description: wpForm.description.trim() || null,
    }
    const editing = editingWaypoint.value
    const dim = editing?.dimension_key ?? currentDim.value
    const { x, z } = wpForm
    const useSurface = waypointUsesSurface.value
    if (fields.visibility !== 'personal' && fields.visibility !== editing?.visibility) {
      const location = waypointLocation(dim, x, useSurface ? null : editing?.y ?? null, z)
      if (!(await confirmPublication(fields.visibility, fields.name, location))) return
    }
    if (editing) {
      await updateWaypoint(editing.id, {
        ...fields,
        ...(useSurface ? { x, z, y: null } : {}),
      }, editing.content_hash)
      ElMessage.success('标点已更新')
    } else {
      await createWaypoint({
        ...fields,
        dimension_key: dim,
        x,
        z,
      })
      ElMessage.success('标点已创建')
    }
    wpDialogOpen.value = false
    await loadWaypointsForDimension(currentDim.value)
  } catch (error) {
    const status = isAxiosError(error) ? error.response?.status : undefined
    if (editingWaypoint.value && (status === 412 || status === 404)) {
      waypointConflict.value = true
      await refreshWaypointsAfterConflict()
    } else {
      const detail = status === 409 ? extractApiError(error) : undefined
      ElMessage.error(typeof detail === 'string' ? detail : '保存标点失败')
    }
  } finally {
    wpSaving.value = false
  }
}

async function toggleWaypointSubscription(wp: WaypointItem): Promise<void> {
  updatingSubscriptions.add(wp.id)
  try {
    const updated = await updateWaypointSubscription(wp.id, !wp.is_subscribed)
    waypoints.value = waypoints.value.map((item) => item.id === updated.id ? updated : item)
  } catch {
    ElMessage.error('无法更新订阅，请刷新标点后重试')
  } finally {
    updatingSubscriptions.delete(wp.id)
  }
}

async function toggleWaypointPublicPersonal(wp: WaypointItem): Promise<void> {
  const nextVis: WaypointVisibility = wp.visibility === 'public' ? 'personal' : 'public'
  if (nextVis === 'public') {
    const location = waypointLocation(wp.dimension_key, wp.x, wp.y, wp.z)
    if (!(await confirmPublication(nextVis, wp.name, location))) return
  }
  try {
    await updateWaypoint(wp.id, { visibility: nextVis }, wp.content_hash)
    ElMessage.success(`已切换为「${visibilityLabel(nextVis)}」标点`)
    await loadWaypointsForDimension(currentDim.value)
  } catch (error) {
    if (isAxiosError(error) && [404, 412].includes(error.response?.status ?? 0)) {
      ElMessage.warning('标点已变化，请查看云端最新版')
      await refreshWaypointsAfterConflict()
    } else {
      ElMessage.error('切换标点可见范围失败')
    }
  }
}

async function confirmDeleteWaypoint(wp: WaypointItem): Promise<void> {
  try {
    const location = waypointLocation(wp.dimension_key, wp.x, wp.y, wp.z)
    const effect = wp.visibility === 'personal' ? '此标点将从你的地图移除。' : '其他玩家也将无法再查看此标点。'
    await ElMessageBox.confirm(`删除${visibilityLabel(wp.visibility)}标点「${wp.name}」（${location}）？${effect}`, '删除标点', {
      type: 'warning',
      confirmButtonText: '删除标点',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    await deleteWaypoint(wp.id, wp.content_hash)
    ElMessage.success('标点已删除')
    await loadWaypointsForDimension(currentDim.value)
  } catch (error) {
    if (isAxiosError(error) && [404, 412].includes(error.response?.status ?? 0)) {
      ElMessage.warning('标点已变化，请查看云端最新版')
      await refreshWaypointsAfterConflict()
    } else {
      ElMessage.error('删除标点失败')
    }
  }
}

function flyToWaypoint(wp: WaypointItem): void {
  camera.value = {
    centerX: wp.x + 0.5,
    centerZ: wp.z + 0.5,
    pxPerBlock: Math.max(camera.value.pxPerBlock, 2.5),
  }
  if (isMobile.value) {
    showSidebar.value = false
  }
}

function previewTileVersion(ver: TileVersionEntry): void {
  previewVersion.value = ver
  void ensureZoomLevelIndexed(currentDim.value, ver.z as PyramidZoom)
  const span = 256 * Math.pow(2, -ver.z)
  const tileMinX = ver.tx * span
  const tileMaxX = tileMinX + span
  const tileMinZ = ver.ty * span
  const tileMaxZ = tileMinZ + span

  // 优先聚焦到该瓦片内已点亮区域的中心，避免孤立角落的已探索区块偏出视野中心
  const dim = currentDimSummary.value
  let centerX = tileMinX + span / 2
  let centerZ = tileMinZ + span / 2
  if (
    dim &&
    dim.min_cx !== null &&
    dim.max_cx !== null &&
    dim.min_cz !== null &&
    dim.max_cz !== null
  ) {
    const loX = Math.max(tileMinX, dim.min_cx * 16)
    const hiX = Math.min(tileMaxX, (dim.max_cx + 1) * 16)
    const loZ = Math.max(tileMinZ, dim.min_cz * 16)
    const hiZ = Math.min(tileMaxZ, (dim.max_cz + 1) * 16)
    if (hiX > loX && hiZ > loZ) {
      centerX = (loX + hiX) / 2
      centerZ = (loZ + hiZ) / 2
    }
  }
  camera.value = {
    centerX,
    centerZ,
    pxPerBlock: Math.max(camera.value.pxPerBlock, 2.2),
  }
  if (isMobile.value) {
    showSidebar.value = false
  }
}

async function handleRollback(ver: TileVersionEntry): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `将${dimensionName(ver.dimension_key)}的瓦片 (${ver.tx}, ${ver.ty}) 回滚到 v${ver.version_no}？这会更新全服可见的地图并生成新版本，保留回滚记录。`,
      '回滚瓦片版本',
      { type: 'warning', confirmButtonText: '确认回滚', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    const res = await rollbackTileVersion(
      ver.dimension_key,
      ver.z,
      ver.tx,
      ver.ty,
      ver.version_no,
    )
    previewVersion.value = null
    ElMessage.success(`已回滚至 v${res.rolled_back_to_version_no}（新版本 v${res.new_version_no}）`)
    await loadAll()
  } catch {
    ElMessage.error('回滚失败')
  }
}

async function openSettingsDialog(): Promise<void> {
  const session = ++settingsSession
  settingsDialogOpen.value = true
  settingsLoading.value = true
  savedSettings.value = null
  try {
    const resp = await getMapSettings()
    if (!isCurrentSettingsSession(session)) return
    applySettings(resp.settings)
    recentRuns.value = resp.recent_runs
    storageStats.value = resp.storage_stats
  } catch {
    if (isCurrentSettingsSession(session)) ElMessage.error('获取渲染设置失败')
  } finally {
    if (isCurrentSettingsSession(session)) settingsLoading.value = false
  }
}

async function saveMapSettings(): Promise<void> {
  if (!savedSettings.value || runningGc.value || savingSettings.value) return
  const session = settingsSession
  savingSettings.value = true
  try {
    const saved = await updateMapSettings({ ...settingsForm })
    if (isCurrentSettingsSession(session)) applySettings(saved)
    ElMessage.success('定时覆盖与版本清理设置已更新')
    await loadAll()
  } catch {
    ElMessage.error('更新设置失败')
  } finally {
    savingSettings.value = false
  }
}

async function runManualGc(): Promise<void> {
  const saved = savedSettings.value
  if (!saved || settingsDirty.value || runningGc.value || savingSettings.value) return
  const session = settingsSession
  runningGc.value = true
  try {
    const { version_retention_count: count, version_retention_days: days } = saved
    if (!(await confirmAction({
      title: '清理全服地图历史版本',
      message: `按已保存的规则，每张瓦片最多保留 ${count} 个版本。超出数量或早于 ${days} 天的历史版本将被清理。当前版本始终保留，清理后无法再预览或回滚到已删除的版本。`,
      confirmText: '清理过期版本',
      danger: true,
    }))) return

    if (!isCurrentSettingsSession(session)) return
    const latest = await getMapSettings()
    if (!isCurrentSettingsSession(session) || settingsDirty.value) return
    if (latest.settings.version_retention_count !== count || latest.settings.version_retention_days !== days) {
      applySettings(latest.settings)
      ElMessage.warning('保留规则已变化，未执行清理。请核对最新设置后重试')
      return
    }
    const res = await triggerGcNow()
    ElMessage.success(
      `清理完成：裁剪 ${res.versions_pruned} 个过期版本，删除 ${res.files_deleted} 个文件，释放 ${formatBytes(res.bytes_freed)}`,
    )
    await loadAll()
    if (isCurrentSettingsSession(session)) {
      const resp = await getMapSettings().catch(() => null)
      if (!isCurrentSettingsSession(session)) return
      if (resp) storageStats.value = resp.storage_stats
      else ElMessage.warning('清理已完成，存储统计暂未更新')
    }
  } catch {
    ElMessage.error('未能核实或执行清理，请刷新设置')
  } finally {
    runningGc.value = false
  }
}

function stopRenderPoll(): void {
  pollGeneration++
  if (renderPollTimer !== null) {
    window.clearTimeout(renderPollTimer)
    renderPollTimer = null
  }
}

async function syncAfterRender(generation: number): Promise<void> {
  // 任务结束可能撞上首次加载或用户手动刷新，先让它完成，避免覆盖较新的结果。
  const request = overviewRequest
  await pendingMapLoad
  if (request !== overviewRequest || generation !== pollGeneration) return
  // 一次任务可能跨维度。只同步当前维度发生变化的地图数据，不动标点、视角和设置草稿。
  const ov = await getWorldsOverview()
  if (request !== overviewRequest || generation !== pollGeneration) return
  const previousRevision = currentDimSummary.value?.head_revision
  overview.value = ov
  if (currentDimSummary.value?.head_revision === previousRevision) return
  const dimKey = currentDim.value
  await Promise.all([
    loadTilesForDimension(dimKey),
    loadVersionsForDimension(dimKey),
    loadViewportChunks(),
  ])
}

async function pollRenderProgressOnce(generation: number): Promise<void> {
  if (!isAdmin.value || generation !== pollGeneration) return
  try {
    const prog = await getRenderProgress()
    if (generation !== pollGeneration) return
    const wasRunning = renderingNow.value
    renderProgress.value = prog
    renderingNow.value = prog.running
    // 轮询只更新进度。初次进页面时也不重放上一轮任务的完成提示。
    if (prog.running || !wasRunning) return
    if (prog.phase === 'completed') {
      ElMessage.success(
        `渲染完成：处理 ${prog.chunks_processed} 区块，更新 ${prog.tiles_updated} 瓦片，新版本 +${prog.new_versions_created}`,
      )
      await syncAfterRender(generation)
      if (generation === pollGeneration && settingsDialogOpen.value) {
        const session = settingsSession
        const resp = await getMapSettings()
        if (generation !== pollGeneration || !isCurrentSettingsSession(session)) return
        recentRuns.value = resp.recent_runs
        storageStats.value = resp.storage_stats
      }
    } else if (prog.phase === 'failed') {
      ElMessage.error(prog.error_message || '服务器渲染失败')
    }
  } catch {
    // 瞬态失败保留已显示的地图和进度。
  } finally {
    // 上一次响应返回后再计时，避免慢请求重叠、完成后又显示过期进度。
    if (generation === pollGeneration && renderingNow.value) {
      renderPollTimer = window.setTimeout(() => void pollRenderProgressOnce(generation), 1500)
    }
  }
}

async function runManualRender(): Promise<void> {
  if (renderingNow.value) return
  const dimension = currentDim.value
  const name = dimensionName(dimension)
  const { force, discoverFromWorld } = renderOpts
  if (!(await confirmAction({
    title: `渲染${name}`,
    message: `将更新${name}的全服地图。强制重绘已点亮区块${force ? '已开启' : '已关闭'}，扫描未点亮区块${discoverFromWorld ? '已开启' : '已关闭'}。`,
    confirmText: `渲染${name}`,
  }))) return
  if (dimension !== currentDim.value || renderingNow.value) return
  stopRenderPoll()
  const generation = pollGeneration
  renderingNow.value = true
  try {
    await triggerRenderNow({
      dimension_key: dimension,
      force,
      discover_from_world: discoverFromWorld,
      background: true,
    })
    if (generation !== pollGeneration) return
    renderProgress.value = {
      running: true,
      phase: 'scanning',
      current_dimension: dimension,
      total_tiles: 0,
      done_tiles: 0,
      chunks_processed: 0,
      tiles_updated: 0,
      new_versions_created: 0,
      started_at: new Date().toISOString(),
      finished_at: null,
      error_message: null,
    }
    void pollRenderProgressOnce(generation)
  } catch (e: unknown) {
    renderingNow.value = false
    ElMessage.error(extractApiError(e) ?? '触发服务器渲染失败')
  }
}

watch(currentDim, async () => {
  camera.value = { centerX: 0, centerZ: 0, pxPerBlock: 2 }
  previewVersion.value = null
  tilesByZoom.value = {}
  chunkMetaMap.value = new Map()
  lastViewport.value = null
  await Promise.all([
    loadTilesForDimension(currentDim.value),
    loadWaypointsForDimension(currentDim.value),
    loadVersionsForDimension(currentDim.value),
  ])
})

function onViewportMediaChange(e: MediaQueryListEvent): void {
  isMobile.value = e.matches
  mobileToolsOpen.value = false
  if (e.matches) {
    showSidebar.value = false
  }
}

onMounted(() => {
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    mobileMediaQueryList = window.matchMedia(MOBILE_MEDIA_QUERY)
    isMobile.value = mobileMediaQueryList.matches
    mobileMediaQueryList.addEventListener('change', onViewportMediaChange)
  }
  void loadAll()
  void pollRenderProgressOnce(pollGeneration)
})

onBeforeUnmount(() => {
  endSettingsSession()
  overviewRequest++
  indexGeneration++
  mobileMediaQueryList?.removeEventListener('change', onViewportMediaChange)
  stopRenderPoll()
})
</script>

<template>
  <div class="wm-page" data-testid="worldmap-page">
    <!-- 顶部紧凑工具条 -->
    <header class="wm-topbar">
      <div class="wm-topbar__group">
        <div class="wm-dim-tabs" role="group" aria-label="维度切换">
          <button
            v-for="dim in overview?.dimensions ?? []"
            :key="dim.dimension_key"
            type="button"
            class="wm-dim-btn"
            :class="{ 'is-active': dim.dimension_key === currentDim }"
            :aria-pressed="dim.dimension_key === currentDim"
            @click="currentDim = dim.dimension_key"
          >
            {{ dim.display_name }}
          </button>
        </div>

        <details v-if="currentDimSummary" class="wm-details">
          <summary>已点亮 {{ currentDimSummary.lit_chunk_count }} 区块 · 地图信息</summary>
          <div>
            {{ currentDimSummary.tile_count_z0 }} 瓦片 · 版本 {{ currentDimSummary.head_revision }}
            · {{ scheduleText }}
          </div>
        </details>
      </div>

      <div class="wm-topbar__actions">
        <div
          v-if="renderProgress && renderProgress.running"
          class="wm-render-progress-pill"
          :title="renderPhaseLabel"
        >
          <span class="wm-render-progress-pill__label">{{ renderPhaseLabel }}</span>
          <el-progress
            :percentage="renderProgressPercent"
            :stroke-width="6"
            :show-text="false"
            style="width: 96px"
          />
        </div>
        <el-button
          size="small"
          :type="pickCoordMode ? 'primary' : 'default'"
          @click="pickCoordMode = !pickCoordMode"
        >
          {{ pickCoordMode ? '取消选点' : '地图选点建标' }}
        </el-button>
        <el-button size="small" @click="showChunkGrid = !showChunkGrid">
          {{ showChunkGrid ? '隐藏网格' : '显示网格' }}
        </el-button>
        <el-button size="small" @click="centerCameraOnDimension(currentDimSummary)">
          居中
        </el-button>
        <el-button size="small" :loading="loading" data-testid="btn-refresh" @click="loadAll(true)">刷新</el-button>
        <el-button
          v-if="isAdmin"
          size="small"
          :loading="renderingNow"
          data-testid="btn-render-now"
          @click="runManualRender"
        >
          渲染{{ dimensionName(currentDim) }}
        </el-button>
        <el-button v-if="isAdmin" size="small" @click="openSettingsDialog">
          定时与设置
        </el-button>
        <el-button size="small" @click="showSidebar = !showSidebar">
          {{ showSidebar ? '收起侧栏' : '标点/版本' }}
        </el-button>
      </div>
    </header>

    <!-- 历史版本预览提醒条 -->
    <div v-if="previewVersion" class="wm-preview-bar" data-testid="version-preview-banner">
      <span>
        正在预览历史版本：瓦片 ({{ previewVersion.tx }}, {{ previewVersion.ty }})
        <strong>v{{ previewVersion.version_no }}</strong>
        （{{ triggerReasonLabel(previewVersion.trigger_reason) }} ·
        {{ formatMapTime(previewVersion.source_timestamp) }}）
      </span>
      <el-button size="small" type="primary" @click="previewVersion = null">
        退出预览（看最新版）
      </el-button>
    </div>

    <!-- 主工作区：画布 + 悬浮控图控件 + 侧栏（移动端为底部抽屉） -->
    <div class="wm-body">
      <div class="wm-stage">
        <MapCanvas
          v-model:camera="camera"
          :dimension-key="currentDim"
          :tiles-by-zoom="tilesByZoom"
          :chunk-meta-map="chunkMetaMap"
          :waypoints="visibleWaypoints"
          :show-chunk-grid="showChunkGrid"
          :pick-coord-mode="pickCoordMode"
          :preview-version="previewVersion"
          @viewport-change="onViewportChange"
          @pick-coord="openCreateWaypoint"
          @select-waypoint="flyToWaypoint"
        />

        <!-- 移动端顶部悬浮：维度切换与渲染进度（不占独立工具条高度） -->
        <div class="wm-mobile-top" data-testid="worldmap-mobile-top">
          <div
            v-if="(overview?.dimensions.length ?? 0) > 0"
            class="wm-dim-tabs wm-dim-tabs--floating"
            role="group"
            aria-label="维度切换"
          >
            <button
              v-for="dim in overview?.dimensions ?? []"
              :key="dim.dimension_key"
              type="button"
              class="wm-dim-btn"
              :class="{ 'is-active': dim.dimension_key === currentDim }"
              :aria-pressed="dim.dimension_key === currentDim"
              @click="currentDim = dim.dimension_key"
            >
              {{ dim.display_name }}
            </button>
          </div>

          <div
            v-if="renderProgress && renderProgress.running"
            class="wm-render-progress-pill wm-render-progress-pill--floating"
            :title="renderPhaseLabel"
          >
            <span class="wm-render-progress-pill__label">{{ renderProgressPercent }}%</span>
          </div>
        </div>

        <!-- 画布右侧悬浮控制条：放大/缩小（全端可用）+ 移动端快捷操作与更多工具 -->
        <div class="wm-map-controls" data-testid="worldmap-zoom-controls">
          <div class="wm-fab-group">
            <button
              type="button"
              class="wm-fab"
              aria-label="放大地图"
              title="放大"
              data-testid="btn-zoom-in"
              @click="zoomBy(1.4)"
            >
              +
            </button>
            <button
              type="button"
              class="wm-fab"
              aria-label="缩小地图"
              title="缩小"
              data-testid="btn-zoom-out"
              @click="zoomBy(1 / 1.4)"
            >
              −
            </button>
          </div>

          <div class="wm-fab-group wm-fab-group--mobile-only">
            <button
              type="button"
              class="wm-fab"
              aria-label="居中到地图中心"
              title="居中"
              data-testid="btn-mobile-center"
              @click="centerCameraOnDimension(currentDimSummary)"
            >
              ◎
            </button>
            <button
              type="button"
              class="wm-fab"
              :class="{ 'is-active': pickCoordMode }"
              aria-label="地图选点建标"
              :aria-pressed="pickCoordMode"
              title="地图选点建标"
              data-testid="btn-mobile-pick"
              @click="pickCoordMode = !pickCoordMode"
            >
              ⊕
            </button>
            <button
              type="button"
              class="wm-fab"
              :class="{ 'is-active': mobileToolsOpen }"
              aria-label="更多地图工具"
              :aria-expanded="mobileToolsOpen"
              title="更多工具"
              data-testid="btn-mobile-more"
              @click="mobileToolsOpen = !mobileToolsOpen"
            >
              ⋯
            </button>
          </div>
        </div>

        <!-- 移动端「更多工具」悬浮菜单（保留网格、刷新、状态与管理员功能） -->
        <div
          v-if="mobileToolsOpen"
          class="wm-mobile-tools-backdrop"
          @click="mobileToolsOpen = false"
        />
        <div
          v-if="mobileToolsOpen"
          class="wm-mobile-tools-menu"
          data-testid="worldmap-mobile-tools"
        >
          <div v-if="currentDimSummary" class="wm-mobile-tools__meta">
            <span>
              已点亮 <strong>{{ currentDimSummary.lit_chunk_count }}</strong> 区块 ·
              <strong>{{ currentDimSummary.tile_count_z0 }}</strong> 瓦片
            </span>
            <span class="wm-mono">版本 {{ currentDimSummary.head_revision }}</span>
          </div>
          <div v-if="overview" class="wm-mobile-tools__sub">{{ scheduleText }}</div>

          <div class="wm-mobile-tools__list">
            <button
              type="button"
              class="wm-mobile-tool-item"
              data-testid="btn-mobile-grid"
              @click="showChunkGrid = !showChunkGrid; mobileToolsOpen = false"
            >
              <span>{{ showChunkGrid ? '隐藏区块网格' : '显示区块网格' }}</span>
              <span class="wm-mobile-tool-item__state">{{ showChunkGrid ? '开' : '关' }}</span>
            </button>
            <button
              type="button"
              class="wm-mobile-tool-item"
              :disabled="loading"
              data-testid="btn-mobile-refresh"
              @click="mobileToolsOpen = false; loadAll(true)"
            >
              <span>{{ loading ? '正在刷新…' : '刷新地图数据' }}</span>
            </button>
            <button
              v-if="isAdmin"
              type="button"
              class="wm-mobile-tool-item"
              :disabled="renderingNow"
              data-testid="btn-mobile-render-now"
              @click="mobileToolsOpen = false; runManualRender()"
            >
              <span>{{ renderingNow ? '后台渲染中…' : `渲染${dimensionName(currentDim)}` }}</span>
            </button>
            <button
              v-if="isAdmin"
              type="button"
              class="wm-mobile-tool-item"
              data-testid="btn-mobile-settings"
              @click="mobileToolsOpen = false; openSettingsDialog()"
            >
              <span>定时与渲染设置</span>
            </button>
          </div>
        </div>

        <!-- 移动端右下角悬浮按钮：展开标点/版本底部抽屉 -->
        <button
          v-if="!showSidebar"
          type="button"
          class="wm-mobile-sheet-trigger"
          data-testid="btn-mobile-sidebar"
          @click="showSidebar = true; mobileToolsOpen = false"
        >
          <span>标点 {{ waypointCounts.all }}</span>
          <span class="wm-mobile-sheet-trigger__sep">·</span>
          <span>版本 {{ versions.length }}</span>
        </button>
      </div>

      <div
        v-if="showSidebar && isMobile"
        class="wm-sheet-backdrop"
        data-testid="worldmap-sheet-backdrop"
        @click="showSidebar = false"
      />

      <aside v-if="showSidebar" class="wm-sidebar" data-testid="worldmap-sidebar">
        <div class="wm-sidebar__sheet-bar">
          <span class="wm-sidebar__grabber" aria-hidden="true" />
          <button
            type="button"
            class="wm-sidebar__close"
            aria-label="收起面板"
            data-testid="btn-close-sidebar"
            @click="showSidebar = false"
          >
            收起
          </button>
        </div>
        <div class="wm-sidebar__tabs">
          <button
            type="button"
            class="wm-stab"
            :class="{ 'is-active': sidebarTab === 'waypoints' }"
            data-testid="tab-waypoints"
            :aria-pressed="sidebarTab === 'waypoints'"
            @click="sidebarTab = 'waypoints'"
          >
            标点 ({{ waypointCounts.all }})
          </button>
          <button
            type="button"
            class="wm-stab"
            :class="{ 'is-active': sidebarTab === 'versions' }"
            data-testid="tab-versions"
            :aria-pressed="sidebarTab === 'versions'"
            @click="sidebarTab = 'versions'"
          >
            版本管理 ({{ versions.length }})
          </button>
        </div>

        <!-- 标点管理面板 -->
        <div v-if="sidebarTab === 'waypoints'" class="wm-sidebar__content">
          <div class="wm-wp-controls">
            <div class="wm-filter-row">
              <button
                type="button"
                class="wm-chip"
                :class="{ 'is-active': visibilityFilter === 'all' }"
                :aria-pressed="visibilityFilter === 'all'"
                @click="visibilityFilter = 'all'"
              >
                全部 {{ waypointCounts.all }}
              </button>
              <button
                type="button"
                class="wm-chip wm-chip--public"
                :class="{ 'is-active': visibilityFilter === 'public' }"
                data-testid="filter-public"
                :aria-pressed="visibilityFilter === 'public'"
                @click="visibilityFilter = 'public'"
              >
                公共 {{ waypointCounts.public }}
              </button>
              <button
                type="button"
                class="wm-chip wm-chip--personal"
                :class="{ 'is-active': visibilityFilter === 'personal' }"
                data-testid="filter-personal"
                :aria-pressed="visibilityFilter === 'personal'"
                @click="visibilityFilter = 'personal'"
              >
                个人 {{ waypointCounts.personal }}
              </button>
              <button
                type="button"
                class="wm-chip"
                :class="{ 'is-active': visibilityFilter === 'shared' }"
                :aria-pressed="visibilityFilter === 'shared'"
                @click="visibilityFilter = 'shared'"
              >
                共享 {{ waypointCounts.shared }}
              </button>
              <button
                type="button"
                class="wm-chip"
                :class="{ 'is-active': visibilityFilter === 'subscribed' }"
                data-testid="filter-subscribed"
                :aria-pressed="visibilityFilter === 'subscribed'"
                @click="visibilityFilter = 'subscribed'"
              >
                已订阅 {{ waypointCounts.subscribed }}
              </button>
            </div>
            <div class="wm-search-row">
              <el-input
                v-model="searchQuery"
                size="small"
                aria-label="按标点名称、作者或备注搜索"
                placeholder="搜索标点或作者"
                clearable
              />
              <el-button
                size="small"
                type="primary"
                data-testid="btn-new-waypoint"
                @click="openCreateWaypoint()"
              >
                + 新建
              </el-button>
            </div>
          </div>

          <div class="wm-list">
            <div v-if="visibleWaypoints.length === 0" class="wm-empty">
              当前筛选下暂无标点，可点「+ 新建」或开启「地图选点建标」。
            </div>
            <article
              v-for="wp in visibleWaypoints"
              :key="wp.id"
              class="wm-card"
              :data-testid="`wp-item-${wp.visibility}`"
              @click="flyToWaypoint(wp)"
            >
              <div class="wm-card__head">
                <span class="wm-dot" :style="{ backgroundColor: wp.color }" />
                <button
                  type="button"
                  class="wm-card__title"
                  :aria-label="`定位到标点「${wp.name}」`"
                  @click.stop="flyToWaypoint(wp)"
                >{{ wp.name }}</button>
                <span class="wm-badge" :class="`wm-badge--${wp.visibility}`">
                  {{ visibilityLabel(wp.visibility) }}
                </span>
              </div>
              <div class="wm-card__meta">
                <span class="wm-mono">{{ wp.x }}, {{ wp.y }}, {{ wp.z }}</span>
                <span>发布者 {{ wp.owner_name }}</span>
              </div>
              <p v-if="wp.description" class="wm-card__desc">{{ wp.description }}</p>
              <div v-if="wp.can_edit || (wp.visibility === 'shared' && !wp.is_mine)" class="wm-card__ops" @click.stop>
                <button
                  v-if="wp.visibility === 'shared' && !wp.is_mine"
                  type="button"
                  class="wm-link-btn"
                  :disabled="updatingSubscriptions.has(wp.id)"
                  @click="toggleWaypointSubscription(wp)"
                >
                  {{ wp.is_subscribed ? '取消订阅' : '订阅' }}
                </button>
                <template v-if="wp.can_edit">
                  <button type="button" class="wm-link-btn" @click="openEditWaypoint(wp)">编辑</button>
                  <button
                    v-if="wp.is_mine"
                    type="button"
                    class="wm-link-btn"
                    @click="toggleWaypointPublicPersonal(wp)"
                  >
                    {{ wp.visibility === 'public' ? '转为个人' : '发布为公共' }}
                  </button>
                  <button type="button" class="wm-link-btn wm-link-btn--danger" @click="confirmDeleteWaypoint(wp)">
                    删除
                  </button>
                </template>
              </div>
            </article>
          </div>
        </div>

        <!-- 版本管理面板 -->
        <div v-else class="wm-sidebar__content">
          <div class="wm-ver-hint">
            {{ isAdmin ? '预览仅对你可见，回滚会更新全服地图' : '预览仅对你可见' }}
          </div>
          <div class="wm-list">
            <div v-if="versions.length === 0" class="wm-empty">
              暂无已渲染瓦片版本，上报点亮区块后等待定时刷新或由管理员手动渲染
            </div>
            <article
              v-for="ver in versions"
              :key="ver.id"
              class="wm-card"
              :class="{ 'is-previewing': previewVersion?.id === ver.id }"
              data-testid="version-card"
            >
              <div class="wm-card__head">
                <strong class="wm-mono">v{{ ver.version_no }}</strong>
                <span class="wm-mono wm-muted">瓦片 ({{ ver.tx }}, {{ ver.ty }})</span>
                <span class="wm-badge wm-badge--public" v-if="ver.is_current">当前</span>
                <span class="wm-badge wm-badge--shared">{{ triggerReasonLabel(ver.trigger_reason) }}</span>
              </div>
              <div class="wm-card__meta">
                <span>贡献者：{{ ver.contributor_name || '服务器' }}</span>
                <span>{{ ver.lit_chunk_count }} 区块 · {{ formatBytes(ver.file_size_bytes) }}</span>
              </div>
              <div class="wm-card__meta">
                <span>覆盖时间：{{ formatMapTime(ver.source_timestamp) }}</span>
              </div>
              <details class="wm-details">
                <summary data-testid="version-storage-badge">
                  {{ ver.storage_kind === 'reverse_delta' ? `差异快照（${ver.changed_pixels ?? 0} 像素）` : '完整快照' }}
                </summary>
                <code>{{ ver.file_path }}</code>
              </details>
              <p v-if="ver.note" class="wm-card__desc">{{ ver.note }}</p>
              <div class="wm-card__ops">
                <button
                  type="button"
                  class="wm-link-btn"
                  data-testid="btn-preview-version"
                  @click="previewTileVersion(ver)"
                >
                  预览此版本
                </button>
                <button
                  v-if="isAdmin && !ver.is_current"
                  type="button"
                  class="wm-link-btn wm-link-btn--danger"
                  data-testid="btn-rollback-version"
                  @click="handleRollback(ver)"
                >
                  回滚到此版本
                </button>
              </div>
            </article>
          </div>
        </div>
      </aside>
    </div>

    <!-- 新建 / 编辑标点弹窗 -->
    <el-dialog
      v-model="wpDialogOpen"
      :title="editingWaypoint ? '编辑地图标点' : '新建地图标点'"
      width="min(440px, calc(100vw - 32px))"
      class="wm-waypoint-dialog"
    >
      <el-alert
        v-if="waypointConflict"
        title="云端标点已有变化，当前表单保留为草稿"
        type="warning"
        :closable="false"
        show-icon
      />
      <el-form label-position="top" :size="isMobile ? 'default' : 'small'">
        <el-form-item label="标点名称">
          <el-input v-model="wpForm.name" maxlength="80" placeholder="例如：主城刷石机 / 秘密矿洞" />
        </el-form-item>

        <el-form-item label="可见范围">
          <el-radio-group v-model="wpForm.visibility" class="wm-visibility">
            <el-radio value="personal" :disabled="editingWaypoint?.is_mine === false">个人 · 仅自己</el-radio>
            <el-radio value="shared">共享 · 全服可发现并订阅</el-radio>
            <el-radio value="public">公共 · 全服可见</el-radio>
          </el-radio-group>
        </el-form-item>

        <div class="wm-coord-inputs">
          <el-form-item label="X">
            <el-input-number v-model="wpForm.x" :controls="false" style="width: 100%" />
          </el-form-item>
          <el-form-item label="Z">
            <el-input-number v-model="wpForm.z" :controls="false" style="width: 100%" />
          </el-form-item>
        </div>

        <el-form-item label="Y 高度">
          <span v-if="waypointUsesSurface">保存时取该位置地表上方的高度</span>
          <template v-else>
            <span>当前 {{ editingWaypoint?.y }}</span>
            <el-button link type="primary" @click="refreshWaypointHeight = true">
              按地表重新定位
            </el-button>
          </template>
        </el-form-item>

        <el-form-item label="标点颜色">
          <div class="wm-color-row">
            <button
              v-for="(name, c) in COLOR_PRESETS"
              :aria-label="`标点颜色 · ${name}`"
              :aria-pressed="wpForm.color === c"
              :key="c"
              type="button"
              class="wm-swatch"
              :class="{ 'is-selected': wpForm.color === c }"
              :style="{ backgroundColor: c }"
              @click="wpForm.color = c"
            />
            <el-input v-model="wpForm.color" aria-label="颜色代码" class="wm-color-code" />
          </div>
        </el-form-item>

        <el-form-item label="标点图标">
          <el-select v-model="wpForm.icon" filterable allow-create>
            <el-option v-for="(label, id) in WAYPOINT_ICONS" :key="id" :label="label" :value="id" />
          </el-select>
        </el-form-item>

        <el-form-item label="备注（可选）">
          <el-input
            v-model="wpForm.description"
            type="textarea"
            :rows="2"
            maxlength="300"
            placeholder="补充用途、传送方式或注意事项"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button size="small" @click="wpDialogOpen = false">取消</el-button>
        <template v-if="waypointConflict">
          <el-button size="small" @click="saveConflictAsPersonal">另存为个人点</el-button>
          <el-button
            v-if="latestEditableWaypoint"
            size="small"
            type="primary"
            @click="openEditWaypoint(latestEditableWaypoint)"
          >载入云端最新版</el-button>
        </template>
        <el-button v-else size="small" type="primary" data-testid="submit-waypoint" :loading="wpSaving" @click="submitWaypoint">
          {{ wpForm.visibility === 'personal' || wpForm.visibility === editingWaypoint?.visibility ? '保存' : '核对发布范围' }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 管理员：固定时间覆盖与服务器地图渲染设置弹窗 -->
    <el-dialog
      v-model="settingsDialogOpen"
      title="地图更新与历史版本"
      width="min(560px, calc(100vw - 32px))"
      @close="endSettingsSession"
    >
      <div v-if="settingsLoading" role="status">正在读取地图设置…</div>
      <div v-else-if="!savedSettings" role="alert">
        无法读取地图设置
        <el-button @click="openSettingsDialog">重新加载</el-button>
      </div>
      <el-form
        v-else
        :disabled="savingSettings || runningGc"
        :label-position="isMobile ? 'top' : 'left'"
        :label-width="isMobile ? undefined : '150px'"
        size="small"
      >
        <el-form-item label="允许客户端同步">
          <el-switch v-model="settingsForm.sync_enabled" />
        </el-form-item>
        <el-form-item label="启用固定周期覆盖">
          <el-switch v-model="settingsForm.auto_render_enabled" />
        </el-form-item>
        <el-form-item v-if="savedSettings.render_engine" label="渲染引擎">
          <div class="wm-engine">
            <el-select v-model="settingsForm.render_engine" class="wm-engine-select">
              <el-option label="自动（优先 Rust）" value="auto" />
              <el-option label="Rust 原生引擎" value="rust" />
              <el-option label="Python 多进程" value="python" />
            </el-select>
            <span class="wm-muted">
              {{ savedSettings.rust_renderer_available ? 'Rust 引擎就绪' : '未检测到 Rust，将使用 Python' }}
            </span>
          </div>
        </el-form-item>
        <el-form-item label="固定刷新周期（秒）">
          <el-input-number
            v-model="settingsForm.refresh_interval_seconds"
            :min="10"
            :max="86400"
            :step="30"
          />
        </el-form-item>
        <el-form-item label="历史像素差异压缩">
          <el-switch v-model="settingsForm.enable_pixel_delta" />
        </el-form-item>
        <el-form-item label="每瓦片保留版本数">
          <el-input-number
            v-model="settingsForm.version_retention_count"
            :min="1"
            :max="500"
            :step="5"
          />
        </el-form-item>
        <el-form-item label="历史版本保留天数">
          <el-input-number
            v-model="settingsForm.version_retention_days"
            :min="1"
            :max="3650"
            :step="7"
          />
        </el-form-item>
        <el-form-item label="自动清理周期（小时）">
          <el-input-number
            v-model="settingsForm.gc_interval_hours"
            :min="1"
            :max="720"
            :step="6"
          />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="savingSettings" @click="saveMapSettings">
            保存定时与清理设置
          </el-button>
        </el-form-item>
      </el-form>

      <section v-if="savedSettings" class="wm-cleanup">
        <div class="wm-manual-box__title">清理全服历史版本</div>
        <p>已生效 · 每张瓦片最多保留 {{ savedSettings.version_retention_count }} 个版本，最长 {{ savedSettings.version_retention_days }} 天</p>
        <p v-if="settingsDirty" role="status">设置尚未保存。请先保存，或关闭后重新打开设置再清理</p>
        <el-button
          :loading="runningGc"
          :disabled="!!settingsDirty || savingSettings"
          data-testid="btn-gc-now"
          @click="runManualGc"
        >
          清理过期版本
        </el-button>
      </section>

      <div v-if="savedSettings && storageStats" class="wm-storage-bar">
        <span>快照总计 <strong>{{ storageStats.total_versions }}</strong></span>
        <span>·</span>
        <span>全图 <strong>{{ storageStats.full_versions }}</strong> / 差异快照 <strong>{{ storageStats.delta_versions }}</strong></span>
        <span>·</span>
        <span>占用 <strong>{{ formatBytes(storageStats.total_bytes) }}</strong></span>
      </div>

      <div class="wm-divider" />

      <div class="wm-manual-box">
        <div class="wm-manual-box__title">手动渲染 · {{ dimensionName(currentDim) }}</div>
        <div class="wm-manual-box__opts">
          <el-checkbox v-model="renderOpts.force">强制重绘所有已点亮区块</el-checkbox>
          <el-checkbox v-model="renderOpts.discoverFromWorld">
            自动扫描服务器 .mca 发现未点亮区块
          </el-checkbox>
        </div>
        <el-button
          size="small"
          type="primary"
          :loading="renderingNow"
          @click="runManualRender"
        >
          {{ renderingNow ? '后台渲染中…' : `渲染${dimensionName(currentDim)}` }}
        </el-button>
        <div
          v-if="renderProgress && renderProgress.phase !== 'idle'"
          class="wm-manual-progress"
        >
          <div class="wm-manual-progress__text">
            <span>{{ renderPhaseLabel }}</span>
            <span class="wm-mono">{{ renderProgressPercent }}%</span>
          </div>
          <el-progress
            :percentage="renderProgressPercent"
            :status="
              renderProgress.phase === 'completed'
                ? 'success'
                : renderProgress.phase === 'failed'
                  ? 'exception'
                  : undefined
            "
            :stroke-width="8"
            :show-text="false"
          />
        </div>
      </div>

      <div v-if="recentRuns.length > 0" class="wm-runs">
        <div class="wm-manual-box__title">最近渲染记录</div>
        <div v-for="run in recentRuns" :key="run.id" class="wm-run-row">
          <span class="wm-mono">#{{ run.id }}</span>
          <span>{{ run.trigger_reason === 'scheduled' ? '定时覆盖' : '手动触发' }}</span>
          <span>{{ { running: '进行中', completed: '已完成', failed: '失败' }[run.status] }}</span>
          <span>{{ run.chunks_processed }} 块 / {{ run.tiles_updated }} 瓦片 / +{{ run.new_versions_created }} 版</span>
          <span class="wm-muted">{{ formatMapTime(run.started_at) }}</span>
        </div>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
.wm-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background-color: var(--pch-bg);
  color: var(--pch-text);
}

.wm-render-progress-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 2px 10px;
  border-radius: 999px;
  background: var(--pch-bg-raised);
  border: 1px solid var(--pch-hairline-light);
  font-size: 12px;
  color: var(--pch-text);
}

.wm-render-progress-pill__label {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.wm-manual-progress {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wm-manual-progress__text {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--pch-text-muted);
}

.wm-topbar {
  flex: 0 0 auto;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--pch-space-2);
  padding: var(--pch-space-2) var(--pch-space-3);
  border-bottom: 1px solid var(--pch-hairline);
  background-color: var(--pch-bg-panel);
}

.wm-topbar__group,
.wm-topbar__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--pch-space-2);
}

.wm-dim-tabs {
  display: inline-flex;
  border: 1px solid var(--pch-hairline-light);
  border-radius: var(--pch-radius-sm);
  overflow: hidden;
}

.wm-dim-btn {
  padding: 4px 10px;
  border: none;
  background-color: var(--pch-bg-raised);
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
  cursor: pointer;
}

.wm-dim-btn.is-active {
  background-color: var(--pch-accent-low);
  color: var(--pch-accent);
  font-weight: 600;
}

.wm-details {
  font-size: var(--pch-text-sm);
  color: var(--pch-text-muted);
  overflow-wrap: anywhere;
}
.wm-details summary {
  cursor: pointer;
  padding: 4px 0;
  color: var(--pch-text);
}
.wm-topbar__actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.wm-cleanup {
  border-top: 1px solid var(--pch-hairline);
  padding: 16px 0;
  display: grid;
  gap: 8px;
  justify-items: start;
}
.wm-cleanup p {
  margin: 0;
  font-size: var(--pch-text-sm);
}
.wm-engine {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.wm-engine-select {
  width: 192px;
}

.wm-preview-bar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--pch-space-2);
  padding: var(--pch-space-2) var(--pch-space-3);
  background-color: var(--pch-dirt-soft);
  border-bottom: 1px solid var(--pch-dirt);
  color: var(--pch-text-strong);
  font-size: var(--pch-text-xs);
}

.wm-body {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  overflow: hidden;
}

.wm-stage {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: flex;
  overflow: hidden;
}

.wm-mobile-top {
  display: none;
}

.wm-map-controls {
  position: absolute;
  right: var(--pch-space-3);
  bottom: var(--pch-space-3);
  z-index: 20;
  display: flex;
  flex-direction: column;
  gap: var(--pch-space-2);
}

.wm-fab-group {
  display: flex;
  flex-direction: column;
  border-radius: var(--pch-radius-md);
  border: 1px solid var(--pch-hairline-light);
  background-color: color-mix(in srgb, var(--pch-bg-panel) 90%, transparent);
  backdrop-filter: blur(8px);
  box-shadow: var(--pch-shadow-panel);
  overflow: hidden;
}

.wm-fab-group--mobile-only {
  display: none;
}

.wm-fab {
  width: 36px;
  height: 36px;
  padding: 0;
  border: none;
  border-bottom: 1px solid var(--pch-hairline);
  background-color: transparent;
  color: var(--pch-text-strong);
  font-size: 18px;
  line-height: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  touch-action: manipulation;
  transition: background-color var(--pch-dur-fast) var(--pch-ease),
    color var(--pch-dur-fast) var(--pch-ease);
}

.wm-fab:last-child {
  border-bottom: none;
}

.wm-fab:hover {
  background-color: var(--pch-bg-raised);
}

.wm-fab:active {
  background-color: var(--pch-accent-low);
}

.wm-fab.is-active {
  background-color: var(--pch-accent-low);
  color: var(--pch-accent);
}

.wm-mobile-tools-backdrop,
.wm-mobile-tools-menu,
.wm-mobile-sheet-trigger,
.wm-sheet-backdrop,
.wm-sidebar__sheet-bar {
  display: none;
}

.wm-sidebar {
  flex: 0 0 330px;
  max-width: 90vw;
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-left: 1px solid var(--pch-hairline);
  background-color: var(--pch-bg-panel);
}

.wm-sidebar__tabs {
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: 1fr 1fr;
  border-bottom: 1px solid var(--pch-hairline);
}

.wm-stab {
  padding: var(--pch-space-2) var(--pch-space-3);
  border: none;
  border-bottom: 2px solid transparent;
  background-color: transparent;
  color: var(--pch-text-muted);
  font-size: var(--pch-text-sm);
  font-weight: 500;
  cursor: pointer;
}

.wm-stab.is-active {
  color: var(--pch-accent);
  border-bottom-color: var(--pch-accent);
  background-color: var(--pch-bg-raised);
}

.wm-sidebar__content {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.wm-wp-controls {
  flex: 0 0 auto;
  padding: var(--pch-space-2) var(--pch-space-3);
  border-bottom: 1px solid var(--pch-hairline);
  display: flex;
  flex-direction: column;
  gap: var(--pch-space-2);
}

.wm-filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.wm-chip {
  padding: 4px 8px;
  border-radius: var(--pch-radius-sm);
  border: 1px solid var(--pch-hairline-light);
  background-color: var(--pch-bg-raised);
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
  cursor: pointer;
}

.wm-chip.is-active {
  border-color: var(--pch-accent);
  background-color: var(--pch-accent-low);
  color: var(--pch-accent);
  font-weight: 600;
}

.wm-chip--personal.is-active {
  border-color: var(--pch-redstone);
  background-color: var(--pch-redstone-soft);
  color: var(--pch-redstone);
}

.wm-search-row {
  display: flex;
  gap: var(--pch-space-2);
}

.wm-ver-hint {
  flex: 0 0 auto;
  padding: var(--pch-space-2) var(--pch-space-3);
  border-bottom: 1px solid var(--pch-hairline);
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
  line-height: 1.45;
}

.wm-list {
  flex: 1 1 auto;
  overflow-y: auto;
  padding: var(--pch-space-2) var(--pch-space-3);
  display: flex;
  flex-direction: column;
  gap: var(--pch-space-2);
}

.wm-empty {
  padding: var(--pch-space-4) var(--pch-space-2);
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
  text-align: center;
}

.wm-card {
  padding: var(--pch-space-2) var(--pch-space-3);
  border-radius: var(--pch-radius-md);
  border: 1px solid var(--pch-hairline);
  background-color: var(--pch-bg-raised);
  display: flex;
  flex-direction: column;
  gap: 4px;
  cursor: pointer;
  transition: border-color var(--pch-dur-fast) var(--pch-ease);
}

.wm-card__title:hover {
  text-decoration: underline;
}
.wm-card__title:focus-visible,
.wm-swatch:focus-visible,
.wm-link-btn:focus-visible {
  outline: 2px solid var(--pch-accent);
  outline-offset: 2px;
}
.wm-card:hover {
  border-color: var(--pch-hairline-light);
}

.wm-card.is-previewing {
  border-color: var(--pch-dirt);
}

.wm-card__head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--pch-text-sm);
  color: var(--pch-text-strong);
}

.wm-card__title {
  text-align: left;
  font: inherit;
  font-weight: 600;
  border: none;
  background: none;
  color: inherit;
  cursor: pointer;
  padding: 0;
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.wm-dot {
  width: 9px;
  height: 9px;
  border-radius: 2px;
  flex: 0 0 auto;
}

.wm-badge {
  font-size: var(--pch-text-2xs);
  padding: 1px 6px;
  border-radius: var(--pch-radius-sm);
  font-weight: 600;
  flex: 0 0 auto;
}

.wm-badge--public {
  background-color: var(--pch-accent-low);
  color: var(--pch-accent);
}

.wm-badge--personal {
  background-color: var(--pch-redstone-soft);
  color: var(--pch-redstone);
}

.wm-badge--shared {
  background-color: var(--pch-dirt-soft);
  color: var(--pch-text-strong);
}

.wm-storage-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  margin-bottom: var(--pch-space-2);
  border-radius: var(--pch-radius-sm);
  border: 1px solid var(--pch-hairline);
  background-color: var(--pch-bg-raised);
  font-size: var(--pch-text-xs);
  color: var(--pch-text-muted);
}

.wm-storage-bar strong {
  color: var(--pch-text-strong);
}

.wm-card__meta {
  display: flex;
  justify-content: space-between;
  gap: var(--pch-space-2);
  font-size: var(--pch-text-xs);
  color: var(--pch-text-muted);
}

.wm-card__desc {
  font-size: var(--pch-text-xs);
  color: var(--pch-text);
  line-height: 1.4;
}

.wm-card__ops {
  display: flex;
  gap: var(--pch-space-3);
  margin-top: 2px;
}

.wm-link-btn {
  border: none;
  background: none;
  padding: 0;
  font-size: var(--pch-text-xs);
  color: var(--pch-accent);
  cursor: pointer;
}

.wm-link-btn:hover {
  text-decoration: underline;
}

.wm-link-btn--danger {
  color: var(--pch-redstone);
}

.wm-coord-inputs {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: var(--pch-space-2);
}

.wm-visibility {
  display: grid;
  grid-template-columns: 1fr;
}
.wm-color-code {
  width: 104px;
}
.wm-color-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--pch-space-2);
}

.wm-swatch {
  width: 24px;
  height: 24px;
  border-radius: var(--pch-radius-sm);
  border: 2px solid transparent;
  cursor: pointer;
}

.wm-swatch.is-selected {
  border-color: var(--pch-text-strong);
}

.wm-divider {
  height: 1px;
  background-color: var(--pch-hairline);
  margin: var(--pch-space-3) 0;
}

.wm-manual-box {
  display: flex;
  flex-direction: column;
  gap: var(--pch-space-2);
}

.wm-manual-box__title {
  font-size: var(--pch-text-sm);
  font-weight: 600;
  color: var(--pch-text-strong);
}

.wm-manual-box__opts {
  display: flex;
  flex-wrap: wrap;
  gap: var(--pch-space-3);
}

.wm-runs {
  margin-top: var(--pch-space-3);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wm-run-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--pch-text-xs);
  padding: 4px 8px;
  border-radius: var(--pch-radius-sm);
  background-color: var(--pch-bg-raised);
}

.wm-mono {
  font-family: var(--pch-font-mono);
  font-variant-numeric: tabular-nums;
}

.wm-muted {
  color: var(--pch-text-muted);
}

@media (max-width: 820px) {
  .wm-link-btn, .wm-card__title, .wm-chip, .wm-dim-btn,
  .wm-mobile-tool-item, .wm-mobile-sheet-trigger, .wm-stab,
  .wm-visibility :deep(.el-radio), .wm-sidebar__sheet-bar {
    min-height: 40px;
  }
  .wm-link-btn, .wm-card__title {
    font-size: var(--pch-text-base);
    min-width: 40px;
  }
  .wm-card__ops {
    gap: 16px;
    flex-wrap: wrap;
  }
  .wm-card__ops .wm-link-btn--danger {
    margin-left: auto;
  }
  .wm-filter-row {
    flex-wrap: nowrap;
    overflow-x: auto;
    white-space: nowrap;
  }
  .wm-swatch {
    width: 40px;
    height: 40px;
  }
  .wm-topbar {
    display: none;
  }

  .wm-preview-bar {
    flex-wrap: wrap;
    padding: 6px var(--pch-space-2);
    font-size: var(--pch-text-2xs);
  }

  .wm-mobile-top {
    position: absolute;
    top: var(--pch-space-2);
    left: var(--pch-space-2);
    right: 58px;
    z-index: 20;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    pointer-events: none;
  }

  .wm-dim-tabs--floating {
    pointer-events: auto;
    background-color: color-mix(in srgb, var(--pch-bg-panel) 88%, transparent);
    backdrop-filter: blur(8px);
    box-shadow: var(--pch-shadow-panel);
    max-width: 100%;
    overflow-x: auto;
  }

  .wm-dim-tabs--floating .wm-dim-btn {
    padding: 5px 10px;
    white-space: nowrap;
    background-color: transparent;
  }

  .wm-dim-tabs--floating .wm-dim-btn.is-active {
    background-color: var(--pch-accent-low);
  }

  .wm-render-progress-pill--floating {
    pointer-events: auto;
    padding: 3px 8px;
    backdrop-filter: blur(6px);
  }

  .wm-map-controls {
    right: var(--pch-space-2);
    bottom: calc(52px + env(safe-area-inset-bottom, 0px));
    z-index: 25;
  }

  .wm-fab-group--mobile-only {
    display: flex;
  }

  .wm-fab {
    width: 40px;
    height: 40px;
  }

  .wm-mobile-tools-backdrop {
    display: block;
    position: absolute;
    inset: 0;
    z-index: 24;
  }

  .wm-mobile-tools-menu {
    display: flex;
    flex-direction: column;
    gap: var(--pch-space-2);
    position: absolute;
    right: 56px;
    bottom: calc(52px + env(safe-area-inset-bottom, 0px));
    z-index: 25;
    width: min(244px, calc(100vw - 72px));
    padding: var(--pch-space-2) var(--pch-space-3);
    border-radius: var(--pch-radius-md);
    border: 1px solid var(--pch-hairline-light);
    background-color: color-mix(in srgb, var(--pch-bg-panel) 95%, transparent);
    backdrop-filter: blur(10px);
    box-shadow: var(--pch-shadow-panel);
  }

  .wm-mobile-tools__meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-size: var(--pch-text-2xs);
    color: var(--pch-text-muted);
  }

  .wm-mobile-tools__meta strong {
    color: var(--pch-text-strong);
  }

  .wm-mobile-tools__sub {
    font-size: var(--pch-text-2xs);
    color: var(--pch-text-muted);
    padding-bottom: var(--pch-space-1);
    border-bottom: 1px solid var(--pch-hairline);
  }

  .wm-mobile-tools__list {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .wm-mobile-tool-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    width: 100%;
    padding: 8px 10px;
    border: 1px solid var(--pch-hairline);
    border-radius: var(--pch-radius-sm);
    background-color: var(--pch-bg-raised);
    color: var(--pch-text-strong);
    font-size: var(--pch-text-xs);
    text-align: left;
    cursor: pointer;
    touch-action: manipulation;
  }

  .wm-mobile-tool-item:disabled {
    opacity: 0.6;
  }

  .wm-mobile-tool-item__state {
    font-size: var(--pch-text-2xs);
    color: var(--pch-text-muted);
  }

  .wm-mobile-sheet-trigger {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    position: absolute;
    right: var(--pch-space-2);
    bottom: calc(var(--pch-space-2) + env(safe-area-inset-bottom, 0px));
    z-index: 25;
    padding: 6px 12px;
    border-radius: 999px;
    border: 1px solid var(--pch-hairline-light);
    background-color: color-mix(in srgb, var(--pch-bg-panel) 92%, transparent);
    backdrop-filter: blur(8px);
    color: var(--pch-text-strong);
    font-size: var(--pch-text-xs);
    font-weight: 600;
    box-shadow: var(--pch-shadow-panel);
    cursor: pointer;
    touch-action: manipulation;
  }

  .wm-mobile-sheet-trigger__sep {
    color: var(--pch-text-muted);
  }

  .wm-sheet-backdrop {
    display: block;
    position: absolute;
    inset: 0;
    z-index: 35;
    background-color: color-mix(in srgb, var(--pch-bg) 45%, transparent);
    backdrop-filter: blur(2px);
  }

  .wm-sidebar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 40;
    flex: none;
    width: 100%;
    max-width: none;
    height: min(64%, 480px);
    border-left: none;
    border-top: 1px solid var(--pch-hairline-light);
    border-radius: var(--pch-radius-lg) var(--pch-radius-lg) 0 0;
    box-shadow: var(--pch-shadow-panel);
    padding-bottom: env(safe-area-inset-bottom, 0px);
  }

  .wm-sidebar__sheet-bar {
    display: flex;
    align-items: center;
    justify-content: center;
    position: relative;
    min-height: 40px;
    padding: 8px var(--pch-space-3) 6px;
    flex: 0 0 auto;
  }

  .wm-sidebar__grabber {
    width: 36px;
    height: 4px;
    border-radius: 999px;
    background-color: var(--pch-hairline-light);
  }

  .wm-sidebar__close {
    min-height: 40px;
    position: absolute;
    right: var(--pch-space-3);
    top: 50%;
    transform: translateY(-50%);
    border: none;
    background: none;
    color: var(--pch-text-muted);
    font-size: var(--pch-text-xs);
    padding: 2px 6px;
    cursor: pointer;
  }
}
</style>

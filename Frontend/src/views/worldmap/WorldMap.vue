<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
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
const loadingDimension = ref(false)
const mapLoadFailed = ref(false)
const overview = ref<WorldsOverview | null>(null)
const currentDim = ref('minecraft:overworld')
const tilesByZoom = ref<Record<number, TileEntry[]>>({})
const chunkMetaMap = ref<Map<string, ChunkAttribution>>(new Map())
const {
  items: waypoints,
  status: waypointStatus,
  load: loadWaypointsForDimension,
  reset: resetWaypoints,
} = useDimensionList((dimension) => listWaypoints({ dimension_key: dimension, visibility: 'all' }))
const {
  items: versions,
  status: versionStatus,
  load: loadVersionsForDimension,
  reset: resetVersions,
} = useDimensionList((dimension) => listTileVersions(dimension, { z: 0, limit: 50 }))
const recentRuns = ref<RenderRunBrief[]>([])

const MOBILE_MEDIA_QUERY = '(max-width: 820px)'
const isMobile = ref(
  typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(MOBILE_MEDIA_QUERY).matches
    : false,
)
let mobileMediaQueryList: MediaQueryList | null = null

const sidebarTab = ref<'waypoints' | 'versions'>('waypoints')
const showSidebar = ref(false)
const toolsOpen = ref(false)
const toolsTrigger = ref<HTMLButtonElement | null>(null)
const sidebarTrigger = ref<HTMLButtonElement | null>(null)
const sidebarClose = ref<HTMLButtonElement | null>(null)
const mapCanvas = ref<InstanceType<typeof MapCanvas> | null>(null)
const waypointAppearanceOpen = ref(false)
const waypointFilters = [
  { key: 'all', label: '全部' },
  { key: 'public', label: '公共' },
  { key: 'personal', label: '个人' },
  { key: 'shared', label: '共享' },
  { key: 'subscribed', label: '已订阅' },
] as const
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
const failedZoomLevels = reactive(new Set<PyramidZoom>())
let dimensionRequest = 0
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

const hasWaypointFilter = computed(() => !!searchQuery.value.trim() || visibilityFilter.value !== 'all')
const mapDataUnavailable = computed(() =>
  mapLoadFailed.value || failedZoomLevels.has(selectPyramidZoom(camera.value.pxPerBlock)),
)

function clearWaypointFilters(): void {
  searchQuery.value = ''
  visibilityFilter.value = 'all'
}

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

async function toggleSidebar(): Promise<void> {
  if (showSidebar.value) {
    closeSidebar()
    return
  }
  toolsOpen.value = false
  showSidebar.value = true
  await nextTick()
  sidebarClose.value?.focus()
}

function closeSidebar(): void {
  showSidebar.value = false
  void nextTick(() => sidebarTrigger.value?.focus())
}

function closeTools(restoreFocus = false): void {
  toolsOpen.value = false
  if (restoreFocus) toolsTrigger.value?.focus()
}

function togglePickMode(): void {
  closeTools()
  pickCoordMode.value = !pickCoordMode.value
  if (pickCoordMode.value) mapCanvas.value?.focusMap()
}

function handleEscape(event: KeyboardEvent): void {
  if (event.defaultPrevented || wpDialogOpen.value || settingsDialogOpen.value) return
  if (toolsOpen.value) closeTools(true)
  else if (pickCoordMode.value) pickCoordMode.value = false
  else if (showSidebar.value) closeSidebar()
}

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
    failedZoomLevels.delete(z)
  } catch {
    if (generation === indexGeneration) {
      loadedZoomLevels.delete(z)
      failedZoomLevels.add(z)
    }
  }
}

async function loadTilesForDimension(dimKey: string, manual = false): Promise<void> {
  indexGeneration++
  loadedZoomLevels.clear()
  failedZoomLevels.clear()
  const activeZ = selectPyramidZoom(camera.value.pxPerBlock)
  const requests = [ensureZoomLevelIndexed(dimKey, activeZ)]
  // z-2 到 z-4 在收尾时统一生成。用户在远景点刷新时，可用每批已提交的 z-1 补图。
  if (manual && activeZ <= -2) requests.push(ensureZoomLevelIndexed(dimKey, -1))
  await Promise.all(requests)
}

function useDimensionList<T>(fetchList: (dimension: string) => Promise<T[]>) {
  const items = shallowRef<T[]>([])
  const status = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
  let latestRequest = 0

  async function load(dimension: string): Promise<boolean> {
    const request = ++latestRequest
    status.value = 'loading'
    try {
      const result = await fetchList(dimension)
      if (request !== latestRequest || dimension !== currentDim.value) return false
      items.value = result
      status.value = 'ready'
      return true
    } catch {
      if (request === latestRequest && dimension === currentDim.value) status.value = 'error'
      return false
    }
  }

  function reset(): void {
    latestRequest++
    items.value = []
    status.value = 'idle'
  }

  return { items, status, load, reset }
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
  mapLoadFailed.value = false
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
    if (request === overviewRequest) {
      mapLoadFailed.value = true
      if (overview.value) ElMessage.error('部分地图数据加载失败')
    }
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
  waypointAppearanceOpen.value = false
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
  waypointAppearanceOpen.value = false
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
  if (!(await loadWaypointsForDimension(currentDim.value))) {
    ElMessage.warning('暂时无法加载云端最新版')
  }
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
  if (isMobile.value && showSidebar.value) closeSidebar()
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
  if (isMobile.value && showSidebar.value) closeSidebar()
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

watch(currentDim, async (dimension) => {
  const request = ++dimensionRequest
  loadingDimension.value = true
  camera.value = { centerX: 0, centerZ: 0, pxPerBlock: 2 }
  previewVersion.value = null
  tilesByZoom.value = {}
  chunkMetaMap.value = new Map()
  lastViewport.value = null
  resetWaypoints()
  resetVersions()
  mapLoadFailed.value = false
  try {
    await Promise.all([
      loadTilesForDimension(dimension),
      loadWaypointsForDimension(dimension),
      loadVersionsForDimension(dimension),
    ])
  } catch {
    if (request === dimensionRequest) mapLoadFailed.value = true
  } finally {
    if (request === dimensionRequest) loadingDimension.value = false
  }
})

function onViewportMediaChange(e: MediaQueryListEvent): void {
  isMobile.value = e.matches
  if (e.matches && showSidebar.value) closeSidebar()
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
  dimensionRequest++
  indexGeneration++
  resetWaypoints()
  resetVersions()
  mobileMediaQueryList?.removeEventListener('change', onViewportMediaChange)
  stopRenderPoll()
})
</script>

<template>
  <div class="wm-page" data-testid="worldmap-page" @keydown.esc="handleEscape">
    <header class="wm-topbar" :inert="isMobile && showSidebar">
      <select
        v-model="currentDim"
        class="wm-dimension"
        aria-label="地图维度"
        data-testid="worldmap-dimension"
        :disabled="!overview?.dimensions.length"
        @change="closeTools()"
      >
        <option v-if="!overview?.dimensions.length" :value="currentDim">全服地图</option>
        <option v-for="dim in overview?.dimensions" :key="dim.dimension_key" :value="dim.dimension_key">
          {{ dim.display_name }}
        </option>
      </select>

      <div class="wm-topbar__actions">
        <button
          type="button"
          class="wm-control"
          :class="{ 'is-active': pickCoordMode }"
          :aria-pressed="pickCoordMode"
          data-testid="btn-pick-coord"
          @click="togglePickMode"
        >
          {{ pickCoordMode ? '取消选点' : '选点' }}
        </button>
        <button
          ref="sidebarTrigger"
          type="button"
          class="wm-control"
          :class="{ 'is-active': showSidebar }"
          :aria-expanded="showSidebar"
          aria-controls="worldmap-sidebar"
          data-testid="btn-sidebar"
          @click="toggleSidebar"
        >
          标点与版本
        </button>
        <div class="wm-tools">
          <button
            ref="toolsTrigger"
            type="button"
            class="wm-control"
            :class="{ 'is-active': toolsOpen }"
            aria-label="地图工具"
            :aria-expanded="toolsOpen"
            aria-controls="worldmap-tools"
            data-testid="btn-map-tools"
            @click="toolsOpen = !toolsOpen"
          >
            工具
          </button>
          <div
            v-if="toolsOpen"
            id="worldmap-tools"
            class="wm-tools__panel"
            data-testid="worldmap-tools"
          >
            <div v-if="currentDimSummary" class="wm-tools__meta">
              <strong>{{ currentDimSummary.lit_chunk_count }} 个已点亮区块</strong>
              <span>{{ currentDimSummary.tile_count_z0 }} 张瓦片 · 版本 {{ currentDimSummary.head_revision }}</span>
              <span>{{ scheduleText }}</span>
            </div>
            <button
              type="button"
              class="wm-tool-item"
              :aria-pressed="showChunkGrid"
              data-testid="btn-grid"
              @click="showChunkGrid = !showChunkGrid"
            >
              <span>区块网格</span><span class="wm-muted">{{ showChunkGrid ? '已显示' : '已隐藏' }}</span>
            </button>
            <button
              type="button"
              class="wm-tool-item"
              :disabled="loading"
              data-testid="btn-refresh"
              @click="closeTools(true); loadAll(true)"
            >
              刷新地图
            </button>
            <template v-if="isAdmin">
              <button
                type="button"
                class="wm-tool-item"
                :disabled="renderingNow"
                data-testid="btn-render-now"
                @click="closeTools(true); runManualRender()"
              >
                {{ renderingNow ? '正在渲染…' : `渲染${dimensionName(currentDim)}` }}
              </button>
              <button
                type="button"
                class="wm-tool-item"
                data-testid="btn-map-settings"
                @click="closeTools(true); openSettingsDialog()"
              >
                地图设置
              </button>
            </template>
          </div>
        </div>
      </div>
    </header>

    <div v-if="previewVersion" class="wm-preview-bar" :inert="isMobile && showSidebar" data-testid="version-preview-banner">
      <span>
        历史预览 · 瓦片（{{ previewVersion.tx }}，{{ previewVersion.ty }}）
        <strong>v{{ previewVersion.version_no }}</strong>
        · {{ triggerReasonLabel(previewVersion.trigger_reason) }}
        · {{ formatMapTime(previewVersion.source_timestamp) }}
      </span>
      <el-button size="small" @click="previewVersion = null">退出预览</el-button>
    </div>

    <div class="wm-body">
      <div class="wm-stage" :inert="isMobile && showSidebar">
        <MapCanvas
          ref="mapCanvas"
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

        <div v-if="mapDataUnavailable" class="wm-map-status" role="status">
          {{ overview ? '部分地图数据加载失败' : '地图加载失败' }}
          <button type="button" class="wm-control" @click="loadAll(true)">重试</button>
        </div>
        <div v-else-if="loading || loadingDimension || renderProgress?.running" class="wm-map-status" role="status">
          {{ loading || loadingDimension ? (overview ? '正在更新地图…' : '正在加载地图…') : `${renderPhaseLabel} · ${renderProgressPercent}%` }}
        </div>
        <div v-else-if="overview && !currentDimSummary" class="wm-map-status" role="status">
          暂无可用维度
        </div>
        <div v-else-if="currentDimSummary?.lit_chunk_count === 0" class="wm-map-status" role="status">
          这个维度还没有点亮区块
        </div>
        <div v-else-if="!showSidebar && hasWaypointFilter" class="wm-map-status">
          标点已筛选
          <button type="button" class="wm-control" @click="clearWaypointFilters">清除</button>
        </div>

        <div class="wm-map-controls" data-testid="worldmap-zoom-controls" role="group" aria-label="调整地图视角">
          <div class="wm-fab-group">
            <button
              type="button"
              class="wm-fab"
              aria-label="放大地图"
              title="放大"
              data-testid="btn-zoom-in"
              @click="zoomBy(1.4)"
            >+</button>
            <button
              type="button"
              class="wm-fab"
              aria-label="缩小地图"
              title="缩小"
              data-testid="btn-zoom-out"
              @click="zoomBy(1 / 1.4)"
            >−</button>
          </div>
          <button
            type="button"
            class="wm-control wm-center"
            aria-label="居中到已探索区域"
            data-testid="btn-center-map"
            @click="centerCameraOnDimension(currentDimSummary)"
          >居中</button>
        </div>
      </div>

      <div v-if="toolsOpen" class="wm-tools-backdrop" aria-hidden="true" @click="closeTools(true)" />
      <div
        v-if="showSidebar && isMobile"
        class="wm-sheet-backdrop"
        data-testid="worldmap-sheet-backdrop"
        aria-hidden="true"
        @click="closeSidebar"
      />

      <aside
        v-if="showSidebar"
        id="worldmap-sidebar"
        class="wm-sidebar"
        aria-label="标点与版本"
        data-testid="worldmap-sidebar"
      >
        <div class="wm-sidebar__tabs" role="group" aria-label="面板内容">
          <button
            type="button"
            class="wm-stab"
            :class="{ 'is-active': sidebarTab === 'waypoints' }"
            data-testid="tab-waypoints"
            :aria-pressed="sidebarTab === 'waypoints'"
            @click="sidebarTab = 'waypoints'"
          >
            标点 <span v-if="waypointStatus === 'ready' || waypoints.length">{{ waypoints.length }}</span>
          </button>
          <button
            type="button"
            class="wm-stab"
            :class="{ 'is-active': sidebarTab === 'versions' }"
            data-testid="tab-versions"
            :aria-pressed="sidebarTab === 'versions'"
            @click="sidebarTab = 'versions'"
          >
            版本 <span v-if="versionStatus === 'ready' || versions.length">{{ versions.length }}</span>
          </button>
          <button
            ref="sidebarClose"
            type="button"
            class="wm-control wm-sidebar__close"
            aria-label="收起标点与版本"
            data-testid="btn-close-sidebar"
            @click="closeSidebar"
          >收起</button>
        </div>

        <div v-if="isMobile && mapDataUnavailable" class="wm-sidebar__map-status" role="status">
          <span>{{ overview ? '地图更新失败' : '地图加载失败' }}</span>
          <button type="button" class="wm-link-btn" @click="loadAll(true)">重试地图</button>
        </div>

        <!-- 标点管理面板 -->
        <div v-if="sidebarTab === 'waypoints'" class="wm-sidebar__content">
          <div class="wm-wp-controls">
            <div class="wm-filter-row" role="group" aria-label="按可见范围筛选标点">
              <button
                v-for="filter in waypointFilters"
                :key="filter.key"
                type="button"
                class="wm-chip"
                :class="{ 'is-active': visibilityFilter === filter.key }"
                :aria-pressed="visibilityFilter === filter.key"
                :data-testid="`filter-${filter.key}`"
                @click="visibilityFilter = filter.key"
              >
                {{ filter.label }}
              </button>
            </div>
            <div class="wm-search-row">
              <el-input
                v-model="searchQuery"
                size="small"
                aria-label="按标点名称、作者或备注搜索"
                placeholder="搜索名称、作者或备注"
                clearable
              />
              <el-button
                size="small"
                type="primary"
                data-testid="btn-new-waypoint"
                @click="openCreateWaypoint()"
              >
                新建标点
              </el-button>
            </div>
          </div>

          <div class="wm-list">
            <div v-if="waypointStatus === 'error'" class="wm-empty" role="status">
              {{ waypoints.length ? '标点更新失败，显示上次读取结果' : '标点加载失败' }}
              <button
                type="button"
                class="wm-link-btn"
                @click="loadWaypointsForDimension(currentDim)"
              >重试标点</button>
            </div>
            <div v-else-if="waypointStatus === 'loading' || (waypointStatus === 'idle' && loading)" class="wm-empty" role="status">
              {{ waypoints.length ? '正在更新标点…' : '正在加载标点…' }}
            </div>
            <div v-else-if="waypointStatus === 'ready' && visibleWaypoints.length === 0" class="wm-empty" role="status">
              {{ hasWaypointFilter ? '没有符合筛选条件的标点' : '这个维度还没有标点' }}
              <button
                v-if="hasWaypointFilter"
                type="button"
                class="wm-link-btn"
                @click="clearWaypointFilters"
              >清除筛选</button>
            </div>
            <article
              v-for="wp in visibleWaypoints"
              :key="wp.id"
              class="wm-card"
              :data-testid="`wp-item-${wp.visibility}`"
            >
              <div class="wm-card__head">
                <span class="wm-dot" :style="{ backgroundColor: wp.color }" />
                <button
                  type="button"
                  class="wm-card__title"
                  :aria-label="`定位到标点「${wp.name}」`"
                  @click="flyToWaypoint(wp)"
                >{{ wp.name }}</button>
                <span class="wm-badge" :class="`wm-badge--${wp.visibility}`">
                  {{ visibilityLabel(wp.visibility) }}
                </span>
              </div>
              <div class="wm-card__meta">
                <span class="wm-mono">{{ wp.x }}, {{ wp.y }}, {{ wp.z }}</span>
                <span>{{ wp.owner_name }}</span>
              </div>
              <p v-if="wp.description" class="wm-card__desc">{{ wp.description }}</p>
              <div v-if="wp.can_edit || (wp.visibility === 'shared' && !wp.is_mine)" class="wm-card__ops">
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
            {{ isAdmin ? '回滚会更新全服地图' : '预览仅对你可见' }}
          </div>
          <div class="wm-list">
            <div v-if="versionStatus === 'error'" class="wm-empty" role="status">
              {{ versions.length ? '版本更新失败，显示上次读取结果' : '版本加载失败' }}
              <button
                type="button"
                class="wm-link-btn"
                @click="loadVersionsForDimension(currentDim)"
              >重试版本</button>
            </div>
            <div v-else-if="versionStatus === 'loading' || (versionStatus === 'idle' && loading)" class="wm-empty" role="status">
              {{ versions.length ? '正在更新版本…' : '正在加载版本…' }}
            </div>
            <div v-else-if="versionStatus === 'ready' && versions.length === 0" class="wm-empty" role="status">
              这个维度还没有可预览的版本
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
                <span class="wm-mono wm-muted">瓦片（{{ ver.tx }}，{{ ver.ty }}）</span>
                <span class="wm-badge wm-badge--public" v-if="ver.is_current">当前</span>
                <span class="wm-badge wm-badge--shared">{{ triggerReasonLabel(ver.trigger_reason) }}</span>
              </div>
              <div class="wm-card__meta">
                <span>{{ ver.contributor_name || '服务器' }}</span>
                <span>{{ ver.lit_chunk_count }} 区块 · {{ formatBytes(ver.file_size_bytes) }}</span>
              </div>
              <div class="wm-card__meta">
                <span>{{ formatMapTime(ver.source_timestamp) }}</span>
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
                  预览
                </button>
                <button
                  v-if="isAdmin && !ver.is_current"
                  type="button"
                  class="wm-link-btn wm-link-btn--danger"
                  data-testid="btn-rollback-version"
                  @click="handleRollback(ver)"
                >
                  回滚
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
          <el-input v-model="wpForm.name" maxlength="80" />
        </el-form-item>

        <el-form-item label="可见范围">
          <el-radio-group v-model="wpForm.visibility" class="wm-visibility" aria-label="可见范围">
            <el-radio value="personal" :disabled="editingWaypoint?.is_mine === false">个人 · 仅自己</el-radio>
            <el-radio value="shared">共享 · 全服可发现并订阅</el-radio>
            <el-radio value="public">公共 · 全服可见</el-radio>
          </el-radio-group>
        </el-form-item>

        <div class="wm-coord-inputs">
          <el-form-item label="X">
            <el-input-number v-model="wpForm.x" :controls="false" class="wm-coordinate" />
          </el-form-item>
          <el-form-item label="Z">
            <el-input-number v-model="wpForm.z" :controls="false" class="wm-coordinate" />
          </el-form-item>
        </div>

        <el-form-item label="Y 高度">
          <span v-if="waypointUsesSurface">保存时按地表计算</span>
          <template v-else>
            <span>当前 {{ editingWaypoint?.y }}</span>
            <el-button link type="primary" @click="refreshWaypointHeight = true">
              按地表重新定位
            </el-button>
          </template>
        </el-form-item>

        <el-form-item label="备注（可选）">
          <el-input
            v-model="wpForm.description"
            type="textarea"
            :rows="2"
            maxlength="300"
          />
        </el-form-item>

        <details :open="waypointAppearanceOpen" class="wm-appearance" @toggle="waypointAppearanceOpen = ($event.target as HTMLDetailsElement).open">
          <summary>标点外观</summary>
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
        </details>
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
      title="地图设置"
      class="wm-settings-dialog"
      width="min(560px, calc(100vw - 32px))"
      @close="endSettingsSession"
    >
      <div v-if="settingsLoading" role="status">正在读取地图设置…</div>
      <div v-else-if="!savedSettings" class="wm-settings-error" role="alert">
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
        <fieldset class="wm-settings-group">
          <legend>同步与渲染</legend>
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
        </fieldset>
        <fieldset class="wm-settings-group">
          <legend>历史版本保留规则</legend>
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
        </fieldset>
        <el-form-item>
          <el-button type="primary" :loading="savingSettings" @click="saveMapSettings">
            保存设置
          </el-button>
        </el-form-item>
      </el-form>

      <details v-if="savedSettings" class="wm-settings-detail">
        <summary>快照存储与清理</summary>
        <div class="wm-cleanup">
          <p>当前规则 · 每张瓦片最多保留 {{ savedSettings.version_retention_count }} 个版本，最长 {{ savedSettings.version_retention_days }} 天</p>
          <div v-if="storageStats" class="wm-storage-bar">
            <span>完整快照 {{ storageStats.full_versions }} 份</span>
            <span>差异快照 {{ storageStats.delta_versions }} 份</span>
            <strong>共 {{ storageStats.total_versions }} 份 · {{ formatBytes(storageStats.total_bytes) }}</strong>
          </div>
          <p v-if="settingsDirty" role="status">设置尚未保存。保存后可按新规则清理。</p>
          <el-button
            :loading="runningGc"
            :disabled="!!settingsDirty || savingSettings"
            data-testid="btn-gc-now"
            @click="runManualGc"
          >
            清理全服过期快照
          </el-button>
        </div>
      </details>

      <details class="wm-settings-detail">
        <summary>手动渲染 · {{ dimensionName(currentDim) }}</summary>
        <div class="wm-manual-box">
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
      </details>

      <details v-if="recentRuns.length > 0" class="wm-settings-detail">
        <summary>最近渲染记录</summary>
        <div class="wm-runs">
          <div v-for="run in recentRuns" :key="run.id" class="wm-run-row">
            <span class="wm-mono">#{{ run.id }}</span>
            <span>{{ run.trigger_reason === 'scheduled' ? '定时覆盖' : '手动触发' }}</span>
            <span>{{ { running: '进行中', completed: '已完成', failed: '失败' }[run.status] }}</span>
            <span>{{ run.chunks_processed }} 块 / {{ run.tiles_updated }} 瓦片 / +{{ run.new_versions_created }} 版</span>
            <span class="wm-muted">{{ formatMapTime(run.started_at) }}</span>
          </div>
        </div>
      </details>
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
  line-break: strict;
}

.wm-manual-progress {
  margin-top: 8px;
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
  z-index: 50;
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--pch-hairline);
  background: var(--pch-bg-panel);
}

.wm-topbar__actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: 0 0 auto;
}

.wm-dimension, .wm-control {
  min-height: 36px;
  padding: 0 12px;
  border: 1px solid transparent;
  border-radius: var(--pch-radius-sm);
  color: var(--pch-text-strong);
  font: inherit;
  font-size: var(--pch-text-sm);
}

.wm-dimension {
  width: auto;
  min-width: 0;
  max-width: 50%;
  border-color: var(--pch-hairline-light);
  background: var(--pch-bg-panel);
  cursor: pointer;
}

.wm-control {
  background: transparent;
  white-space: nowrap;
  cursor: pointer;
}

.wm-control:hover, .wm-tool-item:hover {
  background: var(--pch-bg-raised);
}

.wm-control.is-active {
  background: var(--pch-accent-low);
  color: var(--pch-accent);
}

.wm-details {
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
  overflow-wrap: anywhere;
}

.wm-details summary {
  min-height: 28px;
  align-content: center;
  color: var(--pch-text);
  cursor: pointer;
}
.wm-cleanup {
  padding: 4px 0 12px;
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
  padding: var(--pch-space-2) 12px;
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

.wm-map-controls {
  position: absolute;
  right: 12px;
  bottom: max(12px, env(safe-area-inset-bottom));
  z-index: 20;
  display: grid;
  gap: 8px;
}

.wm-fab-group {
  display: grid;
  border: 1px solid var(--pch-hairline-light);
  border-radius: var(--pch-radius-md);
  background: var(--pch-bg-panel);
}

.wm-fab {
  width: 44px;
  height: 44px;
  padding: 0;
  border: 0;
  border-bottom: 1px solid var(--pch-hairline);
  background: transparent;
  color: var(--pch-text-strong);
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
  touch-action: manipulation;
}

.wm-fab:last-child {
  border-bottom: 0;
}

.wm-fab:hover, .wm-center:hover {
  background: var(--pch-bg-raised);
}

.wm-center {
  min-height: 44px;
  padding: 0 4px;
  border-color: var(--pch-hairline-light);
  border-radius: var(--pch-radius-md);
  background: var(--pch-bg-panel);
}

.wm-map-status {
  position: absolute;
  top: 12px;
  left: 12px;
  z-index: 20;
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: calc(100% - 24px);
  padding: 4px 8px;
  border: 1px solid var(--pch-hairline-light);
  border-radius: var(--pch-radius-sm);
  background: var(--pch-bg-panel);
  color: var(--pch-text);
  font-size: var(--pch-text-xs);
}

.wm-tools {
  position: relative;
}

.wm-tools__panel {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  display: grid;
  width: min(248px, calc(100vw - 24px));
  max-height: 60dvh;
  overflow-y: auto;
  padding: 4px;
  border: 1px solid var(--pch-hairline-light);
  border-radius: var(--pch-radius-md);
  background: var(--pch-bg-panel);
  box-shadow: var(--pch-shadow-panel);
}

.wm-tools__meta {
  display: grid;
  gap: 4px;
  padding: 8px;
  border-bottom: 1px solid var(--pch-hairline);
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
}

.wm-tools__meta strong {
  color: var(--pch-text-strong);
}

.wm-tool-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 44px;
  gap: 8px;
  padding: 4px 8px;
  border: 0;
  border-radius: var(--pch-radius-sm);
  background: transparent;
  color: var(--pch-text);
  font: inherit;
  font-size: var(--pch-text-sm);
  text-align: left;
  cursor: pointer;
}

.wm-tool-item:disabled {
  color: var(--pch-text-muted);
  cursor: default;
}

.wm-tools-backdrop {
  position: absolute;
  inset: 0;
  z-index: 45;
}

.wm-sidebar {
  flex: 0 0 328px;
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
  grid-template-columns: 1fr 1fr auto;
  align-items: stretch;
  border-bottom: 1px solid var(--pch-hairline);
}

.wm-stab {
  padding: var(--pch-space-2) 12px;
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

.wm-sidebar__map-status {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-inline: 12px;
  border-bottom: 1px solid var(--pch-hairline);
  color: var(--pch-text);
  font-size: var(--pch-text-sm);
}

.wm-sidebar__content {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.wm-wp-controls {
  flex: 0 0 auto;
  padding: var(--pch-space-2) 12px;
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

.wm-search-row {
  display: flex;
  gap: var(--pch-space-2);
}

.wm-ver-hint {
  flex: 0 0 auto;
  padding: var(--pch-space-2) 12px;
  border-bottom: 1px solid var(--pch-hairline);
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
  line-height: 1.45;
}

.wm-list {
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 0 12px;
}

.wm-empty {
  display: grid;
  justify-items: center;
  gap: 8px;
  padding: 24px 8px;
  color: var(--pch-text-muted);
  font-size: var(--pch-text-sm);
  text-align: center;
}

.wm-card {
  padding: 12px 0;
  border-bottom: 1px solid var(--pch-hairline);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.wm-sidebar__close {
  margin: 4px 8px;
  color: var(--pch-text-muted);
}

.wm-stab span {
  margin-left: 4px;
  font-size: var(--pch-text-xs);
  font-variant-numeric: tabular-nums;
}

.wm-card__title:hover {
  text-decoration: underline;
}

.wm-page :is(button, select, summary):focus-visible {
  outline: 2px solid var(--pch-accent);
  outline-offset: -2px;
}

.wm-card.is-previewing {
  border-bottom-color: var(--pch-accent);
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
  width: 8px;
  height: 8px;
  border-radius: 2px;
  flex: 0 0 auto;
}

.wm-badge {
  font-size: var(--pch-text-2xs);
  padding: 0 4px;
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
  gap: 4px 12px;
  font-size: var(--pch-text-xs);
  color: var(--pch-text-muted);
}

.wm-storage-bar strong {
  color: var(--pch-text);
}

.wm-card__meta {
  display: flex;
  justify-content: space-between;
  gap: var(--pch-space-2);
  font-size: var(--pch-text-xs);
  color: var(--pch-text-muted);
}

.wm-card__desc {
  margin: 0;
  overflow-wrap: anywhere;
  font-size: var(--pch-text-xs);
  color: var(--pch-text);
  line-height: 1.4;
}

.wm-card__ops {
  display: flex;
  gap: 12px;
  margin-top: 4px;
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

.wm-settings-group {
  min-width: 0;
  margin: 0 0 12px;
  padding: 4px 0 0;
  border: 0;
}

.wm-settings-group legend, .wm-settings-detail summary {
  color: var(--pch-text-strong);
  font-size: var(--pch-text-sm);
  font-weight: 600;
}

.wm-settings-detail {
  border-top: 1px solid var(--pch-hairline);
  line-height: 1.5;
}

.wm-settings-detail summary {
  padding: 12px 0;
  cursor: pointer;
}

.wm-settings-error {
  display: flex;
  align-items: center;
  gap: 8px;
}

.wm-manual-box {
  display: grid;
  gap: 8px;
  justify-items: start;
  padding-bottom: 12px;
}

:global(.wm-waypoint-dialog .el-dialog__body),
:global(.wm-settings-dialog .el-dialog__body) {
  max-height: min(62dvh, 560px);
  overflow-y: auto;
}

.wm-manual-box__opts {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.wm-runs {
  margin-top: 12px;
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

.wm-coordinate {
  width: 100%;
}

.wm-appearance {
  width: 100%;
  border-top: 1px solid var(--pch-hairline);
}

.wm-appearance summary {
  padding: 8px 0;
  cursor: pointer;
  color: var(--pch-text);
}

@media (max-width: 820px) {
  .wm-topbar {
    gap: 4px;
    padding: 4px 8px;
  }

  .wm-dimension,
  .wm-control {
    min-height: 44px;
    padding-inline: 8px;
  }

  .wm-preview-bar {
    flex-wrap: wrap;
    padding: 4px 8px;
  }

  .wm-map-controls {
    right: 8px;
    bottom: max(8px, env(safe-area-inset-bottom));
  }

  .wm-link-btn, .wm-card__title, .wm-chip,
  .wm-stab, .wm-visibility :deep(.el-radio) {
    min-height: 44px;
  }

  .wm-link-btn, .wm-card__title {
    font-size: var(--pch-text-sm);
    min-width: 44px;
  }

  .wm-card__ops {
    gap: 16px;
    flex-wrap: wrap;
  }

  .wm-card__ops .wm-link-btn--danger {
    margin-inline-start: auto;
  }

  .wm-filter-row {
    flex-wrap: nowrap;
    overflow-x: auto;
    white-space: nowrap;
  }

  .wm-swatch {
    width: 44px;
    height: 44px;
  }

  .wm-sheet-backdrop {
    position: absolute;
    inset: 0;
    z-index: 35;
    background: color-mix(in srgb, var(--pch-bg) 40%, transparent);
  }

  .wm-sidebar {
    position: absolute;
    inset: auto 0 0;
    z-index: 40;
    width: 100%;
    max-width: none;
    height: min(76%, 520px);
    border-left: 0;
    border-top: 1px solid var(--pch-hairline-light);
    border-radius: var(--pch-radius-md) var(--pch-radius-md) 0 0;
    padding-bottom: env(safe-area-inset-bottom);
  }
}
</style>

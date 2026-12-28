<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  evictTileCache,
  fetchTileBlob,
  type ChunkAttribution,
  type TileEntry,
  type TileVersionEntry,
  type WaypointItem,
} from '../../api/worldmap'
import {
  MIN_TILE_DRAW_PX,
  blockToChunk,
  chunkKey,
  detailLevelLabel,
  formatMapTime,
  resolveDetailLevel,
  screenToWorld,
  selectPyramidZoom,
  tileKey,
  tileWorldSpan,
  visibilityLabel,
  worldToScreen,
  type MapCamera,
  type MapDetailLevel,
  type PyramidZoom,
} from '../../utils/worldmapCoords'
import {
  clusterVisibleWaypoints,
  computeExpandCamera,
  type ClusterMarker,
  type MapMarkerItem,
} from '../../utils/worldmapCluster'
import {
  applyPinchTransform,
  clampScale,
  createPinchAnchor,
  zoomAroundScreenPoint,
  type PinchAnchor,
  type ScreenPoint,
} from '../../utils/worldmapGestures'

const props = defineProps<{
  dimensionKey: string
  tilesByZoom: Record<number, TileEntry[]>
  chunkMetaMap: Map<string, ChunkAttribution>
  waypoints: WaypointItem[]
  showChunkGrid: boolean
  pickCoordMode: boolean
  previewVersion: TileVersionEntry | null
  camera: MapCamera
}>()

const emit = defineEmits<{
  'update:camera': [cam: MapCamera]
  'viewport-change': [
    bounds: {
      min_cx: number
      max_cx: number
      min_cz: number
      max_cz: number
      z: PyramidZoom
      detailLevel: MapDetailLevel
    },
  ]
  'pick-coord': [coord: { x: number; z: number }]
  'select-waypoint': [wp: WaypointItem]
}>()

const containerRef = ref<HTMLDivElement | null>(null)
const canvasRef = ref<HTMLCanvasElement | null>(null)
const viewWidth = ref(800)
const viewHeight = ref(600)

// 瓦片位图缓存（按 dim:z:tx:ty:hash:ver 缓存；组件卸载或驱逐时主动 close 防泄漏）
interface CachedBitmap {
  bitmap: ImageBitmap
  revision: number
  dim: string
  z: number
  tx: number
  ty: number
}
const bitmapCache = new Map<string, CachedBitmap>()
// 按坐标索引最近一次已渲染的瓦片 cacheKey（Stale-While-Revalidate：版本变更时先画旧版垫底）
const latestByCoord = new Map<string, string>()
// 切走再切回同一维度时，即使缓存键相同，也只接纳本轮请求的结果。
const inflightTiles = new Map<string, TileFetchTask>()
const failedTilesUntil = new Map<string, number>()
const MAX_CACHED_TILES = 600
const HARD_MAX_CACHED_TILES = 1200
const FAILED_TILE_COOLDOWN_MS = 5000
const MAX_CONCURRENT_TILE_FETCHES = 6
// 切换维度后，上一维度未结束的请求也计入并发上限。
let activeFetchCount = 0
// 主层和远景补图共用一份可见坐标集合，加载和驱逐使用相同的预算。
const visibleCoords = new Set<string>()

interface TileFetchTask {
  key: string
  dim: string
  z: number
  tx: number
  ty: number
  versionNo?: number
  contentHash?: string
}

const pendingTileQueue = new Map<string, TileFetchTask>()
let isUnmounted = false

// 多指手势状态：支持单指平移、双指捏合缩放 + 同步平移、2→1 指无缝交接与双击放大
const activePointers = new Map<number, ScreenPoint>()
let gestureMode: 'idle' | 'pan' | 'pinch' = 'idle'
let panPointerId: number | null = null
let gestureMoved = false
let hadMultiTouch = false
let dragStartX = 0
let dragStartY = 0
let dragOrigCenterX = 0
let dragOrigCenterZ = 0
let pinchAnchor: PinchAnchor | null = null
let lastTouchTap: { time: number; x: number; y: number } | null = null

const DOUBLE_TAP_MS = 280
const DOUBLE_TAP_DIST_PX = 28

// 鼠标悬停 / 触屏轻点查询状态（近景精确到区块贡献者；远景自动降级为瓦片级概览，0 额外请求）
const hoverState = ref<{
  sx: number
  sy: number
  bx: number
  bz: number
  cx: number
  cz: number
  chunk: ChunkAttribution | null
  tileFallback: TileEntry | null
  fromTouch?: boolean
} | null>(null)

const activeZoom = computed<PyramidZoom>(() => selectPyramidZoom(props.camera.pxPerBlock))
const detailLevel = computed<MapDetailLevel>(() => resolveDetailLevel(props.camera.pxPerBlock))

// 按缩放层缓存瓦片索引 Map（避免 60fps 重绘每帧重复 new Map）
const tileMapsByZoom = computed<Record<number, Map<string, TileEntry>>>(() => {
  const out: Record<number, Map<string, TileEntry>> = {}
  for (const [zKey, list] of Object.entries(props.tilesByZoom)) {
    const zNum = Number(zKey)
    const map = new Map<string, TileEntry>()
    for (const t of list ?? []) {
      map.set(tileKey(t.z, t.tx, t.ty), t)
    }
    out[zNum] = map
  }
  return out
})

// 只有索引、视角或预览状态变化时才计算候选，单张图片解码完成不触发重新排序。
const overlayTiles = computed(() => {
  const z = activeZoom.value
  const children = props.tilesByZoom[-1]
  if (z > -2 || props.previewVersion || !children?.length) return []
  // 尚未加载远景索引不代表父图缺失，等索引返回后再决定需要哪些补图。
  const parents = tileMapsByZoom.value[z]
  if (!parents) return []
  const w = viewWidth.value
  const h = viewHeight.value
  const tl = screenToWorld(0, 0, props.camera, w, h)
  const br = screenToWorld(w, h, props.camera, w, h)
  const span = tileWorldSpan(-1)
  const ratio = tileWorldSpan(z) / span
  return children
    .filter(({ tx, ty }) => tx * span < br.bx && (tx + 1) * span > tl.bx &&
      ty * span < br.bz && (ty + 1) * span > tl.bz)
    .sort((a, b) => b.revision - a.revision)
    .map((child) => ({
      child,
      parent: parents.get(tileKey(z, Math.floor(child.tx / ratio), Math.floor(child.ty / ratio))),
    }))
})

// 当前缩放层的瓦片索引 Map
const activeTileIndex = computed(
  () => tileMapsByZoom.value[activeZoom.value] ?? tileMapsByZoom.value[0] ?? new Map<string, TileEntry>(),
)

// 屏幕内可见标点动态聚类（靠近自动合并、缩放自动聚合/拆开）
const mapMarkers = computed<MapMarkerItem[]>(() =>
  clusterVisibleWaypoints(props.waypoints, props.camera, viewWidth.value, viewHeight.value),
)

// 当前展开的聚合气泡 ID（点击簇弹出标点列表 + 「放大拆开」按钮）
const openClusterId = ref<string | null>(null)
const clusterFirstAction = ref<HTMLButtonElement | null>(null)
let clusterTrigger: HTMLButtonElement | null = null
const openCluster = computed<ClusterMarker | null>(() => {
  if (!openClusterId.value) return null
  for (const item of mapMarkers.value) {
    if (item.kind === 'cluster' && item.id === openClusterId.value) return item
  }
  return null
})

const clusterPopoverStyle = computed(() => {
  const c = openCluster.value
  if (!c) return {}
  const popW = 268
  const popH = 260
  const left = Math.min(Math.max(10, c.sx - popW / 2), Math.max(10, viewWidth.value - popW - 10))
  const preferTop = c.sy + 24
  const top =
    preferTop + popH <= viewHeight.value - 10
      ? preferTop
      : Math.max(10, c.sy - popH - 18)
  return { left: `${left}px`, top: `${top}px` }
})

function toggleCluster(cluster: ClusterMarker, event: MouseEvent): void {
  if (openClusterId.value === cluster.id) {
    closeCluster()
    return
  }
  clusterTrigger = event.currentTarget as HTMLButtonElement
  openClusterId.value = cluster.id
  if (event.detail === 0) void nextTick(() => clusterFirstAction.value?.focus())
}

function closeCluster(): void {
  openClusterId.value = null
  if (clusterTrigger?.isConnected) clusterTrigger.focus()
  else focusMap()
}

function expandClusterZoom(cluster: ClusterMarker): void {
  const nextCam = computeExpandCamera(cluster, props.camera, viewWidth.value, viewHeight.value)
  openClusterId.value = null
  emit('update:camera', nextCam)
}

function selectWaypointFromPopover(wp: WaypointItem): void {
  openClusterId.value = null
  emit('select-waypoint', wp)
}

const tooltipStyle = computed(() => {
  if (!hoverState.value) return {}
  const offset = 16
  const maxLeft = Math.max(8, viewWidth.value - 260)
  const maxTop = Math.max(8, viewHeight.value - 150)
  const left = Math.min(maxLeft, Math.max(8, hoverState.value.sx + offset))
  const top = Math.min(maxTop, Math.max(8, hoverState.value.sy + offset))
  return { left: `${left}px`, top: `${top}px` }
})

function cacheKey(dim: string, z: number, tx: number, ty: number, tag: string): string {
  return `${dim}|${z}|${tx}|${ty}|${tag}`
}

function coordKey(dim: string, z: number, tx: number, ty: number): string {
  return `${dim}|${z}|${tx}|${ty}`
}

function touchBitmap(key: string, item: CachedBitmap): CachedBitmap {
  bitmapCache.delete(key)
  bitmapCache.set(key, item)
  return item
}

function evictEntry(key: string): void {
  const item = bitmapCache.get(key)
  if (!item) return
  item.bitmap.close()
  bitmapCache.delete(key)
  const cKey = coordKey(item.dim, item.z, item.tx, item.ty)
  if (latestByCoord.get(cKey) === key) {
    latestByCoord.delete(cKey)
  }
}

function evictIfNeeded(): void {
  const effectiveCap = Math.min(
    HARD_MAX_CACHED_TILES,
    Math.max(MAX_CACHED_TILES, visibleCoords.size),
  )
  if (bitmapCache.size <= effectiveCap) return
  // 第一轮优先驱逐视口外的旧瓦片，避免当前视口内发生缓存抖动
  for (const [k, item] of bitmapCache.entries()) {
    if (bitmapCache.size <= effectiveCap) return
    if (!visibleCoords.has(coordKey(item.dim, item.z, item.tx, item.ty))) {
      evictEntry(k)
    }
  }
  while (bitmapCache.size > effectiveCap) {
    const oldestKey = bitmapCache.keys().next().value
    if (!oldestKey) break
    evictEntry(oldestKey)
  }
}

function isTaskStillCurrent(task: TileFetchTask): boolean {
  if (task.dim !== props.dimensionKey) return false
  const currentEntry = tileMapsByZoom.value[task.z]?.get(tileKey(task.z, task.tx, task.ty))
  if (!currentEntry) return false
  if (task.versionNo === undefined) return currentEntry.content_hash === task.contentHash
  const preview = props.previewVersion
  return preview?.dimension_key === task.dim && preview.z === task.z &&
    preview.tx === task.tx && preview.ty === task.ty && preview.version_no === task.versionNo
}

function isActiveRequest(task: TileFetchTask): boolean {
  return !isUnmounted && inflightTiles.get(task.key) === task && isTaskStillCurrent(task)
}

function drainTileQueue(): void {
  if (isUnmounted) return
  while (activeFetchCount < MAX_CONCURRENT_TILE_FETCHES && pendingTileQueue.size > 0) {
    const firstEntry = pendingTileQueue.entries().next().value as
      | [string, TileFetchTask]
      | undefined
    if (!firstEntry) break
    const [key, task] = firstEntry
    pendingTileQueue.delete(key)

    if (bitmapCache.has(key) || inflightTiles.has(key)) continue
    if (!visibleCoords.has(coordKey(task.dim, task.z, task.tx, task.ty))) continue
    if (!isTaskStillCurrent(task)) continue
    const cooldownUntil = failedTilesUntil.get(key)
    if (cooldownUntil !== undefined && Date.now() < cooldownUntil) continue

    activeFetchCount++
    inflightTiles.set(key, task)
    void (async () => {
      try {
        const blob = await fetchTileBlob(
          task.dim,
          task.z,
          task.tx,
          task.ty,
          task.versionNo,
          task.contentHash,
        )
        if (!isActiveRequest(task)) return
        let bitmap: ImageBitmap
        try {
          bitmap = await createImageBitmap(blob)
        } catch (decodeErr) {
          if (!isActiveRequest(task)) return
          // 缓存中若落盘了损坏图片，主动清除对应 Cache Storage 条目实现自愈
          void evictTileCache(task.dim, task.z, task.tx, task.ty, task.versionNo, task.contentHash)
          throw decodeErr
        }
        if (!isActiveRequest(task)) {
          bitmap.close()
          return
        }
        failedTilesUntil.delete(key)
        const revision = tileMapsByZoom.value[task.z].get(tileKey(task.z, task.tx, task.ty))!.revision
        bitmapCache.set(key, { bitmap, revision, dim: task.dim, z: task.z, tx: task.tx, ty: task.ty })
        // 非历史版本预览时更新坐标最新位图指针，并释放被替代的旧版位图
        if (task.versionNo === undefined) {
          const cKey = coordKey(task.dim, task.z, task.tx, task.ty)
          const prevKey = latestByCoord.get(cKey)
          latestByCoord.set(cKey, key)
          if (prevKey && prevKey !== key) {
            const prevItem = bitmapCache.get(prevKey)
            prevItem?.bitmap.close()
            bitmapCache.delete(prevKey)
          }
        }
        evictIfNeeded()
        scheduleDraw()
      } catch {
        // 失败后短暂退避，防止 401/404/断网时随鼠标移动疯狂重发请求
        if (isActiveRequest(task)) {
          failedTilesUntil.set(key, Date.now() + FAILED_TILE_COOLDOWN_MS)
        }
      } finally {
        activeFetchCount--
        if (inflightTiles.get(key) === task) inflightTiles.delete(key)
        if (!isUnmounted) drainTileQueue()
      }
    })()
  }
}

function ensureTileLoaded(
  dim: string,
  z: number,
  tx: number,
  ty: number,
  tag: string,
  versionNo?: number,
  contentHash?: string,
): void {
  const key = cacheKey(dim, z, tx, ty, tag)
  if (bitmapCache.has(key) || inflightTiles.has(key) || pendingTileQueue.has(key)) return
  const cooldownUntil = failedTilesUntil.get(key)
  if (cooldownUntil !== undefined && Date.now() < cooldownUntil) return
  pendingTileQueue.set(key, { key, dim, z, tx, ty, versionNo, contentHash })
}

let rafId = 0
function scheduleDraw(): void {
  if (rafId) return
  rafId = requestAnimationFrame(() => {
    rafId = 0
    drawCanvas()
  })
}

// 缓存主题色令牌，仅在挂载和主题切换时读取，避免 60fps 热循环重复触发 getComputedStyle
const themeColors = {
  bgFog: '#0b1220',
  grid: '#273449',
  accent: '#4ade80',
  dirt: '#7c5a3c',
}

function refreshThemeColors(): void {
  const el = containerRef.value ?? document.documentElement
  const style = getComputedStyle(el)
  themeColors.bgFog = style.getPropertyValue('--pch-bg').trim() || '#0b1220'
  themeColors.grid = style.getPropertyValue('--pch-hairline-light').trim() || '#273449'
  themeColors.accent = style.getPropertyValue('--pch-accent').trim() || '#4ade80'
  themeColors.dirt = style.getPropertyValue('--pch-dirt').trim() || '#7c5a3c'
}

// 临时叠加已随渲染批次提交的 z−1，直至远景父瓦片完成汇总并解码。
function drawRecentTiles(ctx: CanvasRenderingContext2D, width: number, height: number): void {
  const dim = props.dimensionKey
  const span = tileWorldSpan(-1)
  const size = span * props.camera.pxPerBlock
  for (const { child, parent } of overlayTiles.value) {
    if (visibleCoords.size >= HARD_MAX_CACHED_TILES) break
    const { tx, ty, content_hash: hash } = child
    const coord = coordKey(dim, -1, tx, ty)
    const previousKey = latestByCoord.get(coord)
    const newer = !parent || child.revision > parent.revision
    // 新父索引已经覆盖此处时不再请求子图，已有补图等父位图就绪后再撤。
    if (!newer && !previousKey) continue
    const parentReady = parent && bitmapCache.has(cacheKey(dim, parent.z, parent.tx, parent.ty, parent.content_hash))
    if (!newer && parentReady) continue
    visibleCoords.add(coord)
    if (newer) ensureTileLoaded(dim, -1, tx, ty, hash, undefined, hash)
    const cached = previousKey && bitmapCache.get(previousKey)
    if (!cached) continue
    // 子图本身也在换版时，不能让其旧版盖住已更新的父图。
    const revision = previousKey === cacheKey(dim, -1, tx, ty, hash) ? child.revision : cached.revision
    if (parentReady && revision <= parent.revision) continue
    const { sx, sy } = worldToScreen(tx * span, ty * span, props.camera, width, height)
    const x = Math.floor(sx)
    const y = Math.floor(sy)
    const w = Math.floor(sx + size) - x
    const h = Math.floor(sy + size) - y
    ctx.fillRect(x, y, w, h)
    ctx.drawImage(cached.bitmap, x, y, w, h)
  }
}

function drawCanvas(): void {
  const canvas = canvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return

  const w = viewWidth.value
  const h = viewHeight.value
  const dpr = window.devicePixelRatio || 1
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr)
    canvas.height = Math.round(h * dpr)
  }

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.imageSmoothingEnabled = false

  const bgFog = themeColors.bgFog
  const gridColor = themeColors.grid
  const accentColor = themeColors.accent
  const dirtColor = themeColors.dirt

  ctx.fillStyle = bgFog
  ctx.fillRect(0, 0, w, h)

  // 计算当前可视世界坐标范围
  const tl = screenToWorld(0, 0, props.camera, w, h)
  const br = screenToWorld(w, h, props.camera, w, h)

  // 决定绘制层级：若存在该层瓦片则用该层，否则回退 z0
  const preferredZ = activeZoom.value
  const drawZ: PyramidZoom =
    tileMapsByZoom.value[preferredZ]?.size || overlayTiles.value.length ? preferredZ : 0
  const span = tileWorldSpan(drawZ)

  const minTx = Math.floor(tl.bx / span)
  const maxTx = Math.floor(br.bx / span)
  const minTy = Math.floor(tl.bz / span)
  const maxTy = Math.floor(br.bz / span)
  const pxSpan = span * props.camera.pxPerBlock
  // 重建未发出的队列，取消离开视口及被父图覆盖的补图，保留在途请求。
  visibleCoords.clear()
  pendingTileQueue.clear()

  const tileMap = tileMapsByZoom.value[drawZ] ?? new Map<string, TileEntry>()

  // 瓦片在屏幕上小到不足 MIN_TILE_DRAW_PX 像素时直接剔除，不发无效瓦片请求
  if (pxSpan >= MIN_TILE_DRAW_PX) {
    // 准备回退层（若目标层新瓦片尚未下载完成，临时用已缓存的相邻层垫底防闪黑）
    const parentZ = (drawZ - 1) as PyramidZoom
    const parentIndex = tileMapsByZoom.value[parentZ] ?? new Map<string, TileEntry>()

    for (let ty = minTy; ty <= maxTy; ty++) {
      for (let tx = minTx; tx <= maxTx; tx++) {
        const entry = tileMap.get(tileKey(drawZ, tx, ty))
        if (!entry || visibleCoords.size >= HARD_MAX_CACHED_TILES) continue
        visibleCoords.add(coordKey(props.dimensionKey, drawZ, tx, ty))

        const isPreviewTarget =
          props.previewVersion !== null &&
          props.previewVersion.dimension_key === props.dimensionKey &&
          props.previewVersion.z === drawZ &&
          props.previewVersion.tx === tx &&
          props.previewVersion.ty === ty

        const tag = isPreviewTarget
          ? `v${props.previewVersion!.version_no}`
          : entry.content_hash
        const key = cacheKey(props.dimensionKey, drawZ, tx, ty, tag)
        const cached = bitmapCache.get(key)

        const { sx, sy } = worldToScreen(tx * span, ty * span, props.camera, w, h)

        if (cached) {
          touchBitmap(key, cached)
          ctx.drawImage(
            cached.bitmap,
            Math.floor(sx),
            Math.floor(sy),
            Math.ceil(pxSpan),
            Math.ceil(pxSpan),
          )
        } else {
          // 优先用同坐标已缓存的旧版瓦片垫底（Stale-While-Revalidate），防止版本更新或历史预览闪白；
          // 其次用父层象限临时垫底防跨层闪黑。
          const staleKey = isPreviewTarget
            ? cacheKey(props.dimensionKey, drawZ, tx, ty, entry.content_hash)
            : latestByCoord.get(coordKey(props.dimensionKey, drawZ, tx, ty))
          const currentFallback = staleKey ? bitmapCache.get(staleKey) : undefined
          if (currentFallback) {
            ctx.drawImage(
              currentFallback.bitmap,
              Math.floor(sx),
              Math.floor(sy),
              Math.ceil(pxSpan),
              Math.ceil(pxSpan),
            )
          } else {
            const ptx = Math.floor(tx / 2)
            const pty = Math.floor(ty / 2)
            const parentEntry = parentIndex.get(tileKey(parentZ, ptx, pty))
            if (parentEntry) {
              const pCached = bitmapCache.get(
                cacheKey(props.dimensionKey, parentZ, ptx, pty, parentEntry.content_hash),
              )
              if (pCached) {
                const qx = ((tx % 2) + 2) % 2
                const qy = ((ty % 2) + 2) % 2
                ctx.drawImage(
                  pCached.bitmap,
                  qx * 128,
                  qy * 128,
                  128,
                  128,
                  Math.floor(sx),
                  Math.floor(sy),
                  Math.ceil(pxSpan),
                  Math.ceil(pxSpan),
                )
              }
            }
          }
          ensureTileLoaded(
            props.dimensionKey,
            drawZ,
            tx,
            ty,
            tag,
            isPreviewTarget ? props.previewVersion!.version_no : undefined,
            isPreviewTarget ? undefined : entry.content_hash,
          )
        }

        if (isPreviewTarget) {
          ctx.save()
          ctx.strokeStyle = dirtColor
          ctx.lineWidth = 2.5
          ctx.setLineDash([6, 4])
          ctx.strokeRect(
            Math.floor(sx) + 1,
            Math.floor(sy) + 1,
            Math.ceil(pxSpan) - 2,
            Math.ceil(pxSpan) - 2,
          )
          ctx.restore()
        }
      }
    }
    drawRecentTiles(ctx, w, h)
    drainTileQueue()
  }

  // 可选 16×16 区块网格叠加（仅在精细区块级 LOD 显示，缩小时自动隐藏免糊成一片）
  if (props.showChunkGrid && detailLevel.value === 'chunk') {
    const minCx = Math.floor(tl.bx / 16)
    const maxCx = Math.floor(br.bx / 16)
    const minCz = Math.floor(tl.bz / 16)
    const maxCz = Math.floor(br.bz / 16)

    ctx.save()
    ctx.strokeStyle = gridColor
    ctx.globalAlpha = 0.45
    ctx.lineWidth = 1
    ctx.beginPath()
    for (let cx = minCx; cx <= maxCx + 1; cx++) {
      const { sx } = worldToScreen(cx * 16, 0, props.camera, w, h)
      const x = Math.round(sx) + 0.5
      ctx.moveTo(x, 0)
      ctx.lineTo(x, h)
    }
    for (let cz = minCz; cz <= maxCz + 1; cz++) {
      const { sy } = worldToScreen(0, cz * 16, props.camera, w, h)
      const y = Math.round(sy) + 0.5
      ctx.moveTo(0, y)
      ctx.lineTo(w, y)
    }
    ctx.stroke()
    ctx.restore()
  }

  // 原点 (0, 0) 十字参考线
  const origin = worldToScreen(0, 0, props.camera, w, h)
  if (origin.sx >= -20 && origin.sx <= w + 20 && origin.sy >= -20 && origin.sy <= h + 20) {
    ctx.save()
    ctx.strokeStyle = accentColor
    ctx.globalAlpha = 0.65
    ctx.lineWidth = 1.5
    ctx.beginPath()
    ctx.moveTo(origin.sx - 8, origin.sy)
    ctx.lineTo(origin.sx + 8, origin.sy)
    ctx.moveTo(origin.sx, origin.sy - 8)
    ctx.lineTo(origin.sx, origin.sy + 8)
    ctx.stroke()
    ctx.restore()
  }

  // 鼠标悬停高亮框：近景高亮 16×16 区块，中远景高亮当前瓦片区域
  if (hoverState.value) {
    if (detailLevel.value === 'chunk') {
      const { cx, cz, chunk } = hoverState.value
      const topLeft = worldToScreen(cx * 16, cz * 16, props.camera, w, h)
      const size = 16 * props.camera.pxPerBlock
      ctx.save()
      ctx.strokeStyle = chunk ? accentColor : gridColor
      ctx.lineWidth = chunk ? 2 : 1.2
      ctx.strokeRect(
        Math.floor(topLeft.sx) + 0.5,
        Math.floor(topLeft.sy) + 0.5,
        Math.max(4, Math.ceil(size)),
        Math.max(4, Math.ceil(size)),
      )
      if (chunk) {
        ctx.fillStyle = accentColor
        ctx.globalAlpha = 0.14
        ctx.fillRect(
          Math.floor(topLeft.sx),
          Math.floor(topLeft.sy),
          Math.max(4, Math.ceil(size)),
          Math.max(4, Math.ceil(size)),
        )
      }
      ctx.restore()
    } else if (hoverState.value.tileFallback) {
      const tf = hoverState.value.tileFallback
      const tSpan = tileWorldSpan(tf.z as PyramidZoom)
      const topLeft = worldToScreen(tf.tx * tSpan, tf.ty * tSpan, props.camera, w, h)
      const size = tSpan * props.camera.pxPerBlock
      ctx.save()
      ctx.strokeStyle = accentColor
      ctx.lineWidth = 1.5
      ctx.strokeRect(
        Math.floor(topLeft.sx) + 0.5,
        Math.floor(topLeft.sy) + 0.5,
        Math.max(4, Math.ceil(size)),
        Math.max(4, Math.ceil(size)),
      )
      ctx.restore()
    }
  }
}

let viewportTimer: number | null = null
function emitViewportDebounced(): void {
  if (viewportTimer !== null) window.clearTimeout(viewportTimer)
  viewportTimer = window.setTimeout(() => {
    viewportTimer = null
    const tl = screenToWorld(0, 0, props.camera, viewWidth.value, viewHeight.value)
    const br = screenToWorld(viewWidth.value, viewHeight.value, props.camera, viewWidth.value, viewHeight.value)
    const minCx = Math.floor(tl.bx / 16) - 2
    const maxCx = Math.floor(br.bx / 16) + 2
    const minCz = Math.floor(tl.bz / 16) - 2
    const maxCz = Math.floor(br.bz / 16) + 2
    // 限制请求窗口在合理范围（最大 120×120 区块）
    const clampSpan = (lo: number, hi: number): [number, number] => {
      if (hi - lo <= 120) return [lo, hi]
      const mid = Math.floor((lo + hi) / 2)
      return [mid - 60, mid + 60]
    }
    const [cx0, cx1] = clampSpan(minCx, maxCx)
    const [cz0, cz1] = clampSpan(minCz, maxCz)
    emit('viewport-change', {
      min_cx: cx0,
      max_cx: cx1,
      min_cz: cz0,
      max_cz: cz1,
      z: activeZoom.value,
      detailLevel: detailLevel.value,
    })
  }, 160)
}

function findTileAtBlock(bx: number, bz: number): TileEntry | null {
  const z = (props.tilesByZoom[activeZoom.value]?.length ?? 0) > 0 ? activeZoom.value : 0
  const span = tileWorldSpan(z)
  const tx = Math.floor(bx / span)
  const ty = Math.floor(bz / span)
  return activeTileIndex.value.get(tileKey(z, tx, ty)) ?? null
}

function getLocalPoint(e: PointerEvent): ScreenPoint | null {
  const rect = canvasRef.value?.getBoundingClientRect()
  if (!rect) return null
  return {
    x: e.clientX - rect.left,
    y: e.clientY - rect.top,
  }
}

function updateHoverAtPoint(sx: number, sy: number, fromTouch = false): void {
  const { bx, bz } = screenToWorld(sx, sy, props.camera, viewWidth.value, viewHeight.value)
  const { cx, cz } = blockToChunk(bx, bz)
  const chunk =
    detailLevel.value === 'chunk' ? (props.chunkMetaMap.get(chunkKey(cx, cz)) ?? null) : null
  const tileFallback = detailLevel.value !== 'chunk' ? findTileAtBlock(bx, bz) : null
  hoverState.value = { sx, sy, bx, bz, cx, cz, chunk, tileFallback, fromTouch }
  scheduleDraw()
}

function updateHoverFromEvent(e: PointerEvent): void {
  const pt = getLocalPoint(e)
  if (!pt) return
  updateHoverAtPoint(pt.x, pt.y, false)
}

function startPanWithPointer(pointerId: number, pt: ScreenPoint): void {
  gestureMode = 'pan'
  panPointerId = pointerId
  dragStartX = pt.x
  dragStartY = pt.y
  dragOrigCenterX = props.camera.centerX
  dragOrigCenterZ = props.camera.centerZ
}

function startPinchFromActivePointers(): void {
  const pts = Array.from(activePointers.values())
  if (pts.length < 2) return
  gestureMode = 'pinch'
  panPointerId = null
  gestureMoved = true
  hadMultiTouch = true
  lastTouchTap = null
  if (hoverState.value) {
    hoverState.value = null
    scheduleDraw()
  }
  pinchAnchor = createPinchAnchor(
    pts[0],
    pts[1],
    props.camera,
    viewWidth.value,
    viewHeight.value,
  )
}

function onPointerDown(e: PointerEvent): void {
  if (e.pointerType === 'mouse' && e.button !== 0) return
  const pt = getLocalPoint(e)
  if (!pt) return

  openClusterId.value = null
  activePointers.set(e.pointerId, pt)
  try {
    canvasRef.value?.setPointerCapture(e.pointerId)
  } catch {
    // 忽略合成事件或不支持 capture 的环境
  }

  if (activePointers.size === 1) {
    gestureMoved = false
    hadMultiTouch = false
    pinchAnchor = null
    startPanWithPointer(e.pointerId, pt)
  } else if (activePointers.size === 2) {
    startPinchFromActivePointers()
  }
}

function onPointerMove(e: PointerEvent): void {
  const pt = getLocalPoint(e)
  if (!pt) return

  if (activePointers.has(e.pointerId)) {
    activePointers.set(e.pointerId, pt)
  }

  if (gestureMode === 'pinch' && activePointers.size >= 2 && pinchAnchor) {
    const pts = Array.from(activePointers.values())
    const nextCam = applyPinchTransform(
      pinchAnchor,
      pts[0],
      pts[1],
      viewWidth.value,
      viewHeight.value,
    )
    emit('update:camera', nextCam)
    return
  }

  if (gestureMode === 'pan' && panPointerId === e.pointerId) {
    const dx = pt.x - dragStartX
    const dy = pt.y - dragStartY
    const threshold = e.pointerType === 'touch' ? 5 : 3
    if (Math.abs(dx) > threshold || Math.abs(dy) > threshold) {
      gestureMoved = true
      if (e.pointerType === 'touch' && hoverState.value) {
        hoverState.value = null
      }
    }
    emit('update:camera', {
      ...props.camera,
      centerX: dragOrigCenterX - dx / props.camera.pxPerBlock,
      centerZ: dragOrigCenterZ - dy / props.camera.pxPerBlock,
    })
  }

  // 触屏拖动/捏合期间不弹鼠标悬浮卡，避免手指遮挡与卡死在屏幕上
  if (e.pointerType !== 'touch') {
    updateHoverFromEvent(e)
  }
}

function finishPointer(e: PointerEvent, cancelled: boolean): void {
  if (!activePointers.has(e.pointerId)) return
  const pt = getLocalPoint(e) ?? activePointers.get(e.pointerId) ?? null
  activePointers.delete(e.pointerId)
  try {
    canvasRef.value?.releasePointerCapture(e.pointerId)
  } catch {
    // 忽略未捕获情况
  }

  // 2 指松开 1 指时无缝交接给剩余手指继续平移，相机绝不跳变
  if (activePointers.size === 1) {
    const firstRemaining = activePointers.entries().next().value as
      | [number, ScreenPoint]
      | undefined
    pinchAnchor = null
    if (firstRemaining) {
      startPanWithPointer(firstRemaining[0], firstRemaining[1])
      gestureMoved = true
      hadMultiTouch = true
    }
    return
  }

  if (activePointers.size >= 2) {
    startPinchFromActivePointers()
    return
  }

  gestureMode = 'idle'
  panPointerId = null
  pinchAnchor = null

  if (cancelled || gestureMoved || hadMultiTouch || !pt) return

  if (props.pickCoordMode) {
    const { bx, bz } = screenToWorld(pt.x, pt.y, props.camera, viewWidth.value, viewHeight.value)
    emit('pick-coord', { x: bx, z: bz })
    return
  }

  if (e.pointerType === 'touch') {
    const now = Date.now()
    if (
      lastTouchTap &&
      now - lastTouchTap.time <= DOUBLE_TAP_MS &&
      Math.hypot(pt.x - lastTouchTap.x, pt.y - lastTouchTap.y) <= DOUBLE_TAP_DIST_PX
    ) {
      lastTouchTap = null
      hoverState.value = null
      emit(
        'update:camera',
        zoomAroundScreenPoint(props.camera, pt.x, pt.y, viewWidth.value, viewHeight.value, 1.65),
      )
      return
    }
    lastTouchTap = { time: now, x: pt.x, y: pt.y }
    if (hoverState.value?.fromTouch) {
      hoverState.value = null
      scheduleDraw()
    } else {
      updateHoverAtPoint(pt.x, pt.y, true)
    }
  }
}

function onPointerUp(e: PointerEvent): void {
  finishPointer(e, false)
}

function onPointerCancel(e: PointerEvent): void {
  finishPointer(e, true)
}

function onPointerLeave(e: PointerEvent): void {
  if (e.pointerType === 'touch') return
  hoverState.value = null
  scheduleDraw()
}

function onWheel(e: WheelEvent): void {
  e.preventDefault()
  openClusterId.value = null
  const rect = canvasRef.value?.getBoundingClientRect()
  if (!rect) return
  const sx = e.clientX - rect.left
  const sy = e.clientY - rect.top
  const factor = e.deltaY < 0 ? 1.25 : 0.8
  emit(
    'update:camera',
    zoomAroundScreenPoint(props.camera, sx, sy, viewWidth.value, viewHeight.value, factor),
  )
}

function preventSafariGesture(e: Event): void {
  e.preventDefault()
}

let resizeObserver: ResizeObserver | null = null
let themeObserver: MutationObserver | null = null

function focusMap(): void {
  canvasRef.value?.focus()
}

defineExpose({ focusMap })

function onKeyDown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && (openClusterId.value || hoverState.value?.fromTouch)) {
    event.preventDefault()
    if (openClusterId.value) closeCluster()
    else focusMap()
    hoverState.value = null
    scheduleDraw()
    return
  }
  if (event.target !== canvasRef.value || event.ctrlKey || event.metaKey || event.altKey) return

  const { camera } = props
  const adjustment = 48 / camera.pxPerBlock
  switch (event.key) {
    case 'ArrowLeft':
      emit('update:camera', { ...camera, centerX: camera.centerX - adjustment })
      break
    case 'ArrowRight':
      emit('update:camera', { ...camera, centerX: camera.centerX + adjustment })
      break
    case 'ArrowUp':
      emit('update:camera', { ...camera, centerZ: camera.centerZ - adjustment })
      break
    case 'ArrowDown':
      emit('update:camera', { ...camera, centerZ: camera.centerZ + adjustment })
      break
    case '+':
    case '=':
      emit('update:camera', { ...camera, pxPerBlock: clampScale(camera.pxPerBlock * 1.4) })
      break
    case '-':
      emit('update:camera', { ...camera, pxPerBlock: clampScale(camera.pxPerBlock / 1.4) })
      break
    case 'Enter':
      if (props.pickCoordMode) {
        emit('pick-coord', { x: Math.floor(camera.centerX), z: Math.floor(camera.centerZ) })
      } else {
        updateHoverAtPoint(viewWidth.value / 2, viewHeight.value / 2, true)
      }
      event.preventDefault()
      return
    default:
      return
  }
  event.preventDefault()
  hoverState.value = null
  scheduleDraw()
}

onMounted(() => {
  refreshThemeColors()
  if (containerRef.value) {
    const updateSize = () => {
      if (!containerRef.value) return
      viewWidth.value = Math.max(200, containerRef.value.clientWidth)
      viewHeight.value = Math.max(200, containerRef.value.clientHeight)
      scheduleDraw()
      emitViewportDebounced()
    }
    updateSize()
    resizeObserver = new ResizeObserver(updateSize)
    resizeObserver.observe(containerRef.value)
    // 阻止 iOS Safari 原生双指页面缩放抢占画布手势
    containerRef.value.addEventListener('gesturestart', preventSafariGesture, { passive: false })
    containerRef.value.addEventListener('gesturechange', preventSafariGesture, { passive: false })
  }
  // 监听暗/亮主题切换刷新色值缓存并重绘画布
  themeObserver = new MutationObserver(() => {
    refreshThemeColors()
    scheduleDraw()
  })
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-theme'],
  })
})

onBeforeUnmount(() => {
  isUnmounted = true
  pendingTileQueue.clear()
  inflightTiles.clear()
  visibleCoords.clear()
  if (rafId) cancelAnimationFrame(rafId)
  if (viewportTimer !== null) window.clearTimeout(viewportTimer)
  containerRef.value?.removeEventListener('gesturestart', preventSafariGesture)
  containerRef.value?.removeEventListener('gesturechange', preventSafariGesture)
  activePointers.clear()
  resizeObserver?.disconnect()
  themeObserver?.disconnect()
  for (const item of bitmapCache.values()) {
    item.bitmap.close()
  }
  bitmapCache.clear()
  latestByCoord.clear()
})

// 仅回收新索引明确移除的坐标。哈希变化时保留旧位图直到新版解码成功。
watch(tileMapsByZoom, (indices) => {
  for (const [key, item] of bitmapCache) {
    const index = indices[item.z]
    if (index && !index.has(tileKey(item.z, item.tx, item.ty))) evictEntry(key)
  }
  if (hoverState.value?.tileFallback) {
    const { bx, bz } = hoverState.value
    hoverState.value.tileFallback = findTileAtBlock(bx, bz)
  }
  scheduleDraw()
})

watch(
  () => [props.showChunkGrid, props.previewVersion],
  () => scheduleDraw(),
  { deep: false },
)

// 统一响应任意相机变动（含拖拽、滚轮及父组件程序化跳转如标点飞行/居中/预览），防止悬停与跨层索引滞后
watch(
  () => [props.camera.centerX, props.camera.centerZ, props.camera.pxPerBlock],
  () => {
    scheduleDraw()
    emitViewportDebounced()
  },
)

watch(
  () => props.dimensionKey,
  () => {
    openClusterId.value = null
    hoverState.value = null
    pendingTileQueue.clear()
    inflightTiles.clear()
    failedTilesUntil.clear()
    visibleCoords.clear()
    for (const item of bitmapCache.values()) item.bitmap.close()
    bitmapCache.clear()
    latestByCoord.clear()
    emitViewportDebounced()
    scheduleDraw()
  },
)

// 视口内区块元数据更新时刷新悬停提示
watch(
  () => props.chunkMetaMap,
  () => {
    if (hoverState.value) {
      const { cx, cz } = hoverState.value
      hoverState.value = {
        ...hoverState.value,
        chunk: props.chunkMetaMap.get(chunkKey(cx, cz)) ?? null,
      }
    }
    scheduleDraw()
  },
)
</script>

<template>
  <div
    ref="containerRef"
    class="wm-canvas-wrap"
    :class="{ 'is-picking': pickCoordMode }"
    data-testid="worldmap-canvas-wrap"
    @keydown="onKeyDown"
  >
    <canvas
      ref="canvasRef"
      class="wm-canvas"
      data-testid="worldmap-canvas"
      tabindex="0"
      aria-label="全服地图画布"
      :aria-description="pickCoordMode ? '方向键移动，回车在中心选点' : '方向键移动，加减键缩放，回车查看中心区块'"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="onPointerCancel"
      @pointerleave="onPointerLeave"
      @wheel="onWheel"
    />

    <!-- 标点覆盖层（靠近自动合并、缩放自动聚合、点击聚合可拆开看） -->
    <div class="wm-waypoints-layer" aria-label="地图标点层">
      <template v-for="item in mapMarkers" :key="item.id">
        <button
          v-if="item.kind === 'single'"
          type="button"
          class="wm-pin"
          :class="`wm-pin--${item.waypoint.visibility}`"
          :style="{ left: `${item.sx}px`, top: `${item.sy}px` }"
          :data-testid="`map-pin-${item.waypoint.visibility}`"
          @click.stop="selectWaypointFromPopover(item.waypoint)"
        >
          <span class="wm-pin__marker" :style="{ backgroundColor: item.waypoint.color }" />
          <span class="wm-pin__label">
            <span class="wm-pin__tag">{{ visibilityLabel(item.waypoint.visibility) }}</span>
            <span class="wm-pin__name">{{ item.waypoint.name }}</span>
          </span>
        </button>

        <button
          v-else
          type="button"
          class="wm-cluster"
          :class="{ 'is-open': openClusterId === item.id }"
          :style="{ left: `${item.sx}px`, top: `${item.sy}px` }"
          data-testid="map-cluster-pin"
          :aria-expanded="openClusterId === item.id"
          @click.stop="toggleCluster(item, $event)"
        >
          <span class="wm-cluster__dots">
            <span
              v-for="(c, i) in item.colors"
              :key="i"
              class="wm-cluster__dot"
              :style="{ backgroundColor: c }"
            />
          </span>
          <strong class="wm-cluster__count">{{ item.waypoints.length }} 个标点</strong>
        </button>
      </template>
    </div>

    <!-- 点击聚合气泡后弹出的拆开清单（支持逐条选择或一键放大拆开） -->
    <div
      v-if="openCluster"
      class="wm-cluster-popover"
      :style="clusterPopoverStyle"
      data-testid="cluster-popover"
      @pointerenter="hoverState = null"
      @click.stop
    >
      <div class="wm-cluster-popover__head">
        <span>{{ openCluster.waypoints.length }} 个标点</span>
        <div class="wm-cluster-popover__actions">
          <button
            type="button"
            ref="clusterFirstAction"
            class="wm-cluster-popover__zoom"
            data-testid="btn-cluster-expand-zoom"
            @click="expandClusterZoom(openCluster)"
          >
            {{ openCluster.isColocated ? '居中放大' : '放大拆开' }}
          </button>
          <button
            type="button"
            class="wm-cluster-popover__close"
            aria-label="关闭"
            @click="closeCluster"
          >
            ×
          </button>
        </div>
      </div>
      <div class="wm-cluster-popover__counts">
        <span v-if="openCluster.counts.public">公共 {{ openCluster.counts.public }}</span>
        <span v-if="openCluster.counts.personal">个人 {{ openCluster.counts.personal }}</span>
        <span v-if="openCluster.counts.shared">共享 {{ openCluster.counts.shared }}</span>
      </div>
      <div class="wm-cluster-popover__list">
        <button
          v-for="wp in openCluster.waypoints"
          :key="wp.id"
          type="button"
          class="wm-cluster-popover__item"
          :data-testid="`cluster-item-${wp.visibility}`"
          @click="selectWaypointFromPopover(wp)"
        >
          <span class="wm-pin__marker" :style="{ backgroundColor: wp.color }" />
          <span class="wm-cluster-popover__info">
            <span class="wm-cluster-popover__row">
              <strong class="wm-cluster-popover__name">{{ wp.name }}</strong>
              <span class="wm-pin__tag" :class="`wm-tag--${wp.visibility}`">
                {{ visibilityLabel(wp.visibility) }}
              </span>
            </span>
            <span class="wm-cluster-popover__sub wm-mono">
              {{ wp.x }}, {{ wp.y }}, {{ wp.z }} · {{ wp.owner_name }}
            </span>
          </span>
        </button>
      </div>
    </div>

    <!-- 鼠标滑过 / 触屏轻点贡献者与区块归属悬浮卡片 -->
    <div
      v-if="hoverState && !openCluster"
      class="wm-hover-card"
      :class="{ 'is-touch-card': hoverState.fromTouch }"
      :style="hoverState.fromTouch ? undefined : tooltipStyle"
      data-testid="chunk-hover-tooltip"
    >
      <div class="wm-hover-card__coords">
        <span>方块 {{ hoverState.bx }}, {{ hoverState.bz }}</span>
        <span class="wm-hover-card__chunk">区块 ({{ hoverState.cx }}, {{ hoverState.cz }})</span>
        <button
          v-if="hoverState.fromTouch"
          type="button"
          class="wm-hover-card__close"
          aria-label="关闭区块信息"
          @click.stop="hoverState = null"
        >
          ×
        </button>
      </div>
      <template v-if="hoverState.chunk">
        <div class="wm-hover-card__contrib">
          <span class="wm-hover-card__k">贡献者</span>
          <strong class="wm-hover-card__v">{{ hoverState.chunk.contributor_name || '服务器存档' }}</strong>
        </div>
        <div
          v-if="
            hoverState.chunk.first_contributor_name &&
            hoverState.chunk.first_contributor_name !== hoverState.chunk.contributor_name
          "
          class="wm-hover-card__row"
        >
          <span>首次点亮</span>
          <span>{{ hoverState.chunk.first_contributor_name }}</span>
        </div>
        <div class="wm-hover-card__row">
          <span>更新时间</span>
          <span>{{ formatMapTime(hoverState.chunk.last_contributed_at) }}</span>
        </div>
        <div v-if="hoverState.chunk.tile_version" class="wm-hover-card__row">
          <span>瓦片版本</span>
          <span class="wm-mono">v{{ hoverState.chunk.tile_version }}</span>
        </div>
        <div v-if="hoverState.chunk.tile_file_path" class="wm-hover-card__path">
          {{ hoverState.chunk.tile_file_path }}
        </div>
      </template>
      <template v-else-if="hoverState.tileFallback">
        <div class="wm-hover-card__contrib">
          <span class="wm-hover-card__k">区域最近贡献</span>
          <strong class="wm-hover-card__v">{{ hoverState.tileFallback.last_contributor_name || '服务器存档' }}</strong>
        </div>
        <div class="wm-hover-card__row">
          <span>已点亮区块</span>
          <span class="wm-mono">{{ hoverState.tileFallback.lit_chunk_count }} 块</span>
        </div>
        <div class="wm-hover-card__row">
          <span>概览瓦片</span>
          <span class="wm-mono">z{{ hoverState.tileFallback.z }} · v{{ hoverState.tileFallback.version_no }}</span>
        </div>
        <div class="wm-hover-card__fog">放大可查看逐区块精确贡献者</div>
      </template>
      <div v-else class="wm-hover-card__fog">未探索区块</div>
    </div>

    <!-- 左下角坐标与缩放 LOD 状态条 -->
    <div class="wm-hud-bottom" data-testid="map-lod-hud">
      <span class="wm-mono wm-hud-bottom__coords">
        {{
          hoverState
            ? `X: ${hoverState.bx}  Z: ${hoverState.bz}  ·  区块（${hoverState.cx}，${hoverState.cz}）`
            : `中心 X: ${Math.round(camera.centerX)}  Z: ${Math.round(camera.centerZ)}`
        }}
      </span>
      <span class="wm-mono wm-hud-bottom__lod">
        {{ detailLevelLabel(detailLevel) }} (z{{ activeZoom }}) · {{ camera.pxPerBlock.toFixed(2) }} px/格
      </span>
      <span class="wm-mono wm-hud-bottom__zoom-short">z{{ activeZoom }}</span>
      <span v-if="activeTileIndex.size > 0" class="wm-mono wm-hud-bottom__tiles">
        本层 {{ activeTileIndex.size }} 瓦片
      </span>
    </div>

    <!-- 选点模式提示条 -->
    <div v-if="pickCoordMode" class="wm-pick-banner" role="status">
      点击地图放置标点
    </div>
  </div>
</template>

<style scoped>
.wm-canvas-wrap {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background-color: var(--pch-bg);
  user-select: none;
  -webkit-user-select: none;
  touch-action: none;
  overscroll-behavior: none;
}

.wm-canvas-wrap.is-picking .wm-canvas {
  cursor: crosshair;
}

.wm-canvas {
  display: block;
  width: 100%;
  height: 100%;
  cursor: grab;
  touch-action: none;
}

.wm-canvas:focus-visible, .wm-canvas-wrap button:focus-visible {
  outline: 2px solid var(--pch-accent);
  outline-offset: -2px;
}

.wm-canvas-wrap:has(.wm-canvas:focus-visible)::after {
  content: '+';
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  color: var(--pch-text-strong);
  background: var(--pch-bg-panel);
  border-radius: var(--pch-radius-sm);
  padding: 0 4px;
  pointer-events: none;
}

.wm-canvas:active {
  cursor: grabbing;
}

.wm-waypoints-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
  overflow: hidden;
}

.wm-pin {
  position: absolute;
  transform: translate(-50%, -50%);
  pointer-events: auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
  border-radius: var(--pch-radius-sm);
  border: 1px solid var(--pch-hairline-light);
  background-color: var(--pch-bg-panel);
  color: var(--pch-text-strong);
  font-size: var(--pch-text-xs);
  line-height: 1.2;
  cursor: pointer;
  box-shadow: var(--pch-shadow-panel);
}

.wm-pin:hover {
  z-index: 20;
}

.wm-pin--public {
  border-color: var(--pch-accent);
}

.wm-pin--personal {
  border-color: var(--pch-redstone);
  border-style: dashed;
}

.wm-pin--shared {
  border-color: var(--pch-dirt);
}

.wm-pin__marker {
  width: 9px;
  height: 9px;
  flex: 0 0 auto;
  border: 1px solid var(--pch-bg);
}

.wm-pin--public .wm-pin__marker {
  transform: rotate(45deg);
}

.wm-pin--personal .wm-pin__marker {
  border-radius: 50%;
}

.wm-pin__label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}

.wm-pin__tag {
  font-size: var(--pch-text-2xs);
  padding: 0 4px;
  border-radius: 2px;
  font-weight: 600;
}

.wm-pin--public .wm-pin__tag {
  background-color: var(--pch-accent-low);
  color: var(--pch-accent);
}

.wm-pin--personal .wm-pin__tag {
  background-color: var(--pch-redstone-soft);
  color: var(--pch-redstone);
}

.wm-pin--shared .wm-pin__tag {
  background-color: var(--pch-dirt-soft);
  color: var(--pch-text-strong);
}

.wm-pin__name {
  font-weight: 500;
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.wm-cluster {
  position: absolute;
  transform: translate(-50%, -50%);
  pointer-events: auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
  border-radius: var(--pch-radius-md);
  border: 1.5px solid var(--pch-accent);
  background-color: var(--pch-bg-panel);
  color: var(--pch-text-strong);
  font-size: var(--pch-text-xs);
  line-height: 1.2;
  cursor: pointer;
  white-space: nowrap;
  z-index: 10;
}

.wm-cluster:hover,
.wm-cluster.is-open {
  z-index: 25;
}

.wm-cluster__dots {
  display: inline-flex;
  align-items: center;
}

.wm-cluster__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  border: 1px solid var(--pch-bg-panel);
  margin-left: -3px;
}

.wm-cluster__dot:first-child {
  margin-left: 0;
}

.wm-cluster__count {
  font-weight: 600;
}

.wm-cluster-popover__counts {
  display: flex;
  gap: 8px;
  padding: 4px 12px;
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
}

.wm-tag--public { color: var(--pch-accent); }
.wm-tag--personal { color: var(--pch-redstone); }
.wm-tag--shared { color: var(--pch-text-strong); }

.wm-cluster-popover {
  position: absolute;
  z-index: 35;
  width: 268px;
  border-radius: var(--pch-radius-md);
  border: 1px solid var(--pch-hairline-light);
  background-color: var(--pch-bg-panel);
  color: var(--pch-text);
  box-shadow: var(--pch-shadow-panel);
  overflow: hidden;
}

.wm-cluster-popover__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--pch-space-2);
  padding: 8px 12px;
  border-bottom: 1px solid var(--pch-hairline);
  background-color: var(--pch-bg-raised);
  font-size: var(--pch-text-xs);
  font-weight: 600;
  color: var(--pch-text-strong);
}

.wm-cluster-popover__actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.wm-cluster-popover__zoom {
  border: 1px solid var(--pch-accent);
  background-color: var(--pch-accent-low);
  color: var(--pch-accent);
  border-radius: var(--pch-radius-sm);
  padding: 4px 8px;
  font-size: var(--pch-text-2xs);
  font-weight: 600;
  cursor: pointer;
}

.wm-cluster-popover__close {
  border: none;
  background: none;
  color: var(--pch-text-muted);
  font-size: 16px;
  line-height: 1;
  padding: 0 2px;
  cursor: pointer;
}

.wm-cluster-popover__list {
  max-height: 210px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
}

.wm-cluster-popover__item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 8px 12px;
  border: none;
  border-bottom: 1px solid var(--pch-hairline);
  background-color: transparent;
  color: var(--pch-text);
  text-align: left;
  cursor: pointer;
}

.wm-cluster-popover__item:last-child {
  border-bottom: none;
}

.wm-cluster-popover__item:hover {
  background-color: var(--pch-bg-raised);
}

.wm-cluster-popover__info {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.wm-cluster-popover__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.wm-cluster-popover__name {
  font-size: var(--pch-text-xs);
  color: var(--pch-text-strong);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.wm-cluster-popover__sub {
  font-size: var(--pch-text-2xs);
  color: var(--pch-text-muted);
}

.wm-hover-card {
  position: absolute;
  z-index: 30;
  pointer-events: none;
  width: 248px;
  padding: var(--pch-space-2) 12px;
  border-radius: var(--pch-radius-md);
  border: 1px solid var(--pch-hairline-light);
  background-color: var(--pch-bg-panel);
  color: var(--pch-text);
  box-shadow: var(--pch-shadow-panel);
  font-size: var(--pch-text-xs);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.wm-hover-card__coords {
  display: flex;
  justify-content: space-between;
  gap: var(--pch-space-2);
  font-family: var(--pch-font-mono);
  color: var(--pch-text-strong);
  padding-bottom: 4px;
  border-bottom: 1px solid var(--pch-hairline);
}

.wm-hover-card__chunk {
  color: var(--pch-text-muted);
}

.wm-hover-card__contrib {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--pch-space-2);
}

.wm-hover-card__k {
  color: var(--pch-text-muted);
}

.wm-hover-card__v {
  color: var(--pch-accent);
  font-size: var(--pch-text-sm);
}

.wm-hover-card__row {
  display: flex;
  justify-content: space-between;
  gap: var(--pch-space-2);
  color: var(--pch-text-muted);
}

.wm-hover-card__path {
  margin-top: 2px;
  padding: 4px 8px;
  border-radius: var(--pch-radius-sm);
  background-color: var(--pch-bg-raised);
  color: var(--pch-text-muted);
  font-family: var(--pch-font-mono);
  font-size: var(--pch-text-2xs);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.wm-hover-card__fog {
  color: var(--pch-text-muted);
}

.wm-hover-card.is-touch-card {
  pointer-events: auto;
  left: 50%;
  bottom: max(48px, calc(48px + env(safe-area-inset-bottom)));
  transform: translateX(-50%);
  width: min(296px, calc(100% - 72px));
}

.wm-hover-card__close {
  border: none;
  background: none;
  color: var(--pch-text-muted);
  font-size: 16px;
  line-height: 1;
  padding: 0 2px;
  cursor: pointer;
}

.wm-hud-bottom {
  position: absolute;
  left: 12px;
  bottom: 12px;
  z-index: 15;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 4px 8px;
  border-radius: var(--pch-radius-sm);
  border: 1px solid var(--pch-hairline);
  background-color: var(--pch-bg-panel);
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
  pointer-events: none;
}

.wm-hud-bottom__zoom-short {
  display: none;
}

.wm-pick-banner {
  position: absolute;
  top: 52px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 25;
  padding: 4px 8px;
  border-radius: var(--pch-radius-md);
  border: 1px solid var(--pch-accent);
  background-color: var(--pch-bg-panel);
  color: var(--pch-accent);
  font-size: var(--pch-text-xs);
  font-weight: 500;
  white-space: nowrap;
  max-width: calc(100% - 24px);
  overflow: hidden;
  text-overflow: ellipsis;
}

.wm-mono {
  font-family: var(--pch-font-mono);
  font-variant-numeric: tabular-nums;
}

@media (max-width: 820px) {
  .wm-hud-bottom {
    left: var(--pch-space-2);
    bottom: calc(var(--pch-space-2) + env(safe-area-inset-bottom, 0px));
    gap: 8px;
    padding: 4px 8px;
    font-size: var(--pch-text-2xs);
    max-width: calc(100% - 72px);
    flex-wrap: nowrap;
  }

  .wm-hud-bottom__coords {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .wm-hud-bottom__lod,
  .wm-hud-bottom__tiles {
    display: none;
  }

  .wm-hud-bottom__zoom-short {
    display: inline;
    color: var(--pch-text-strong);
    font-weight: 600;
    flex: 0 0 auto;
  }

  .wm-pin, .wm-cluster {
    min-height: 32px;
  }

  .wm-hover-card__close, .wm-cluster-popover__close {
    min-width: 44px;
    min-height: 44px;
  }
}
</style>

import type { WaypointItem } from '../api/worldmap'
import { worldToScreen, type MapCamera } from './worldmapCoords'

export interface SingleMarker {
  readonly kind: 'single'
  readonly id: string
  readonly sx: number
  readonly sy: number
  readonly waypoint: WaypointItem
}

export interface ClusterCounts {
  readonly public: number
  readonly personal: number
  readonly shared: number
}

export interface ClusterBounds {
  readonly minX: number
  readonly maxX: number
  readonly minZ: number
  readonly maxZ: number
}

export interface ClusterMarker {
  readonly kind: 'cluster'
  readonly id: string
  readonly sx: number
  readonly sy: number
  readonly waypoints: readonly WaypointItem[]
  readonly counts: ClusterCounts
  readonly bounds: ClusterBounds
  readonly colors: readonly string[]
  readonly isColocated: boolean
}

export type MapMarkerItem = SingleMarker | ClusterMarker

export interface ClusterRadii {
  readonly radiusX: number
  readonly radiusY: number
}

/**
 * 随缩放倍率自适应屏幕像素聚合半径：
 * - 标点标签宽于高（横向约 90–130px，纵向约 24px），采用椭圆半径避免相邻标签互相压盖；
 * - 地图缩小时略微增大聚合半径，使密集区域自然收拢成清晰气泡。
 */
export function resolveClusterRadii(pxPerBlock: number): ClusterRadii {
  if (pxPerBlock < 0.6) return { radiusX: 88, radiusY: 48 }
  if (pxPerBlock < 1.4) return { radiusX: 76, radiusY: 40 }
  return { radiusX: 66, radiusY: 32 }
}

interface MutableBucket {
  sumX: number
  sumY: number
  members: WaypointItem[]
}

/**
 * 在当前屏幕像素空间对可见标点执行确定性聚合（O(N) 级别，支持缩放自动合并与拆开）。
 */
export function clusterVisibleWaypoints(
  waypoints: readonly WaypointItem[],
  camera: MapCamera,
  viewWidth: number,
  viewHeight: number,
  radii?: ClusterRadii,
): MapMarkerItem[] {
  const pad = 72
  const { radiusX, radiusY } = radii ?? resolveClusterRadii(camera.pxPerBlock)

  const projected: Array<{ wp: WaypointItem; sx: number; sy: number }> = []
  for (const wp of waypoints) {
    const { sx, sy } = worldToScreen(wp.x + 0.5, wp.z + 0.5, camera, viewWidth, viewHeight)
    if (sx >= -pad && sx <= viewWidth + pad && sy >= -pad && sy <= viewHeight + pad) {
      projected.push({ wp, sx, sy })
    }
  }

  // 稳定排序：保证拖拽/重绘时聚合分组与 ID 确定不抖动
  projected.sort((a, b) => a.wp.x - b.wp.x || a.wp.z - b.wp.z || a.wp.id.localeCompare(b.wp.id))

  const buckets: MutableBucket[] = []
  for (const pt of projected) {
    let target: MutableBucket | null = null
    let bestNormDist = Number.POSITIVE_INFINITY

    for (const bucket of buckets) {
      const cx = bucket.sumX / bucket.members.length
      const cy = bucket.sumY / bucket.members.length
      const nx = (pt.sx - cx) / radiusX
      const ny = (pt.sy - cy) / radiusY
      const normDist = nx * nx + ny * ny
      if (normDist <= 1 && normDist < bestNormDist) {
        bestNormDist = normDist
        target = bucket
      }
    }

    if (target) {
      target.members.push(pt.wp)
      target.sumX += pt.sx
      target.sumY += pt.sy
    } else {
      buckets.push({ sumX: pt.sx, sumY: pt.sy, members: [pt.wp] })
    }
  }

  const out: MapMarkerItem[] = []
  for (const b of buckets) {
    const sx = b.sumX / b.members.length
    const sy = b.sumY / b.members.length
    if (b.members.length === 1) {
      const wp = b.members[0]
      out.push({ kind: 'single', id: wp.id, sx, sy, waypoint: wp })
      continue
    }

    let pub = 0
    let priv = 0
    let shared = 0
    let minX = b.members[0].x
    let maxX = b.members[0].x
    let minZ = b.members[0].z
    let maxZ = b.members[0].z
    const colorSet: string[] = []

    for (const wp of b.members) {
      if (wp.visibility === 'public') pub++
      else if (wp.visibility === 'personal') priv++
      else shared++
      if (wp.x < minX) minX = wp.x
      if (wp.x > maxX) maxX = wp.x
      if (wp.z < minZ) minZ = wp.z
      if (wp.z > maxZ) maxZ = wp.z
      if (colorSet.length < 3 && !colorSet.includes(wp.color)) {
        colorSet.push(wp.color)
      }
    }

    const memberIds = b.members.map((m) => m.id).sort()
    out.push({
      kind: 'cluster',
      id: `cluster:${memberIds.join(',')}`,
      sx,
      sy,
      waypoints: b.members,
      counts: { public: pub, personal: priv, shared },
      bounds: { minX, maxX, minZ, maxZ },
      colors: colorSet,
      isColocated: maxX - minX <= 1 && maxZ - minZ <= 1,
    })
  }

  return out
}

/**
 * 计算点击「放大拆开」后的目标相机：将聚合簇内标点铺开到舒适可视范围。
 */
export function computeExpandCamera(
  cluster: ClusterMarker,
  current: MapCamera,
  viewWidth: number,
  viewHeight: number,
): MapCamera {
  const { minX, maxX, minZ, maxZ } = cluster.bounds
  const centerX = (minX + maxX) / 2 + 0.5
  const centerZ = (minZ + maxZ) / 2 + 0.5
  const spanX = Math.max(1, maxX - minX)
  const spanZ = Math.max(1, maxZ - minZ)

  if (cluster.isColocated) {
    return {
      centerX,
      centerZ,
      pxPerBlock: Math.min(16, Math.max(current.pxPerBlock * 1.8, 6)),
    }
  }

  // 目标：让簇内最远跨度至少占画布 42%，同时比当前倍率明显放大以真正拆开标签
  const fitX = (Math.max(240, viewWidth) * 0.42) / spanX
  const fitZ = (Math.max(200, viewHeight) * 0.42) / spanZ
  const fitScale = Math.min(fitX, fitZ)
  const targetScale = Math.min(16, Math.max(fitScale, current.pxPerBlock * 1.85))
  return {
    centerX,
    centerZ,
    pxPerBlock: targetScale,
  }
}

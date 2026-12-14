import type { MapCamera } from './worldmapCoords'

export const MIN_PX_PER_BLOCK = 0.04
export const MAX_PX_PER_BLOCK = 16
export const MIN_PINCH_DISTANCE_PX = 8

export interface ScreenPoint {
  x: number
  y: number
}

export interface PinchAnchor {
  startDistance: number
  worldMidX: number
  worldMidZ: number
  startScale: number
}

export function clampScale(pxPerBlock: number): number {
  if (!Number.isFinite(pxPerBlock)) return MIN_PX_PER_BLOCK
  return Math.min(MAX_PX_PER_BLOCK, Math.max(MIN_PX_PER_BLOCK, pxPerBlock))
}

export function zoomAroundScreenPoint(
  camera: MapCamera,
  sx: number,
  sy: number,
  width: number,
  height: number,
  factor: number,
): MapCamera {
  const worldX = camera.centerX + (sx - width / 2) / camera.pxPerBlock
  const worldZ = camera.centerZ + (sy - height / 2) / camera.pxPerBlock
  const nextScale = clampScale(camera.pxPerBlock * factor)
  return {
    centerX: worldX - (sx - width / 2) / nextScale,
    centerZ: worldZ - (sy - height / 2) / nextScale,
    pxPerBlock: nextScale,
  }
}

export function computePointerDistance(p1: ScreenPoint, p2: ScreenPoint): number {
  return Math.hypot(p2.x - p1.x, p2.y - p1.y)
}

export function computePointerMidpoint(p1: ScreenPoint, p2: ScreenPoint): ScreenPoint {
  return {
    x: (p1.x + p2.x) / 2,
    y: (p1.y + p2.y) / 2,
  }
}

/**
 * 双指按下时记录锚点：把两指中点对应的世界坐标锁住，后续缩放和平移都围绕手指中点自然跟随。
 */
export function createPinchAnchor(
  p1: ScreenPoint,
  p2: ScreenPoint,
  camera: MapCamera,
  width: number,
  height: number,
): PinchAnchor {
  const rawDist = computePointerDistance(p1, p2)
  const mid = computePointerMidpoint(p1, p2)
  return {
    startDistance: Math.max(rawDist, MIN_PINCH_DISTANCE_PX),
    worldMidX: camera.centerX + (mid.x - width / 2) / camera.pxPerBlock,
    worldMidZ: camera.centerZ + (mid.y - height / 2) / camera.pxPerBlock,
    startScale: camera.pxPerBlock,
  }
}

/**
 * 根据双指当前位置计算新相机：同时完成二指捏合缩放与二指同步平移。
 */
export function applyPinchTransform(
  anchor: PinchAnchor,
  p1: ScreenPoint,
  p2: ScreenPoint,
  width: number,
  height: number,
): MapCamera {
  const dist = Math.max(computePointerDistance(p1, p2), MIN_PINCH_DISTANCE_PX)
  const mid = computePointerMidpoint(p1, p2)
  const nextScale = clampScale(anchor.startScale * (dist / anchor.startDistance))
  return {
    centerX: anchor.worldMidX - (mid.x - width / 2) / nextScale,
    centerZ: anchor.worldMidZ - (mid.y - height / 2) / nextScale,
    pxPerBlock: nextScale,
  }
}

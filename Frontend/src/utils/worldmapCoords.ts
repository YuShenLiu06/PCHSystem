import type { TileTriggerReason, WaypointVisibility } from '../api/worldmap'

export interface MapCamera {
  /** 画布中心指向的世界方块 X */
  centerX: number
  /** 画布中心指向的世界方块 Z */
  centerZ: number
  /** 每个方块占多少 CSS 像素（0.125 .. 16） */
  pxPerBlock: number
}

export type PyramidZoom = 0 | -1 | -2 | -3 | -4
export type MapDetailLevel = 'chunk' | 'tile' | 'overview'

export const TILE_BLOCKS_Z0 = 256
export const MIN_TILE_DRAW_PX = 2

export function tileWorldSpan(z: PyramidZoom): number {
  return TILE_BLOCKS_Z0 * Math.pow(2, -z)
}

export function selectPyramidZoom(pxPerBlock: number): PyramidZoom {
  if (pxPerBlock >= 0.65) return 0
  if (pxPerBlock >= 0.32) return -1
  if (pxPerBlock >= 0.16) return -2
  if (pxPerBlock >= 0.08) return -3
  return -4
}

/**
 * 按当前缩放倍率决定渲染与元数据精细度（LOD）：
 * - chunk（近景 >= 0.55 px/格）：逐区块贡献者元数据 + 区块网格 + 精确区块悬停
 * - tile（中远景 0.18..0.55）：停拉逐区块元数据，改为瓦片级归属悬停 + 概览瓦片
 * - overview（超远景 < 0.18）：最粗金字塔瓦片 + 极小瓦片(<2px)剔除 + 强标点聚合
 */
export function resolveDetailLevel(pxPerBlock: number): MapDetailLevel {
  if (pxPerBlock >= 0.55) return 'chunk'
  if (pxPerBlock >= 0.18) return 'tile'
  return 'overview'
}

export function detailLevelLabel(level: MapDetailLevel): string {
  switch (level) {
    case 'chunk':
      return '精细·区块级'
    case 'tile':
      return '中景·瓦片级'
    case 'overview':
      return '远景·概览'
    default: {
      const _exhaustive: never = level
      return _exhaustive
    }
  }
}

export function screenToWorld(
  sx: number,
  sy: number,
  camera: MapCamera,
  width: number,
  height: number,
): { bx: number; bz: number } {
  const bx = camera.centerX + (sx - width / 2) / camera.pxPerBlock
  const bz = camera.centerZ + (sy - height / 2) / camera.pxPerBlock
  return { bx: Math.floor(bx), bz: Math.floor(bz) }
}

export function worldToScreen(
  bx: number,
  bz: number,
  camera: MapCamera,
  width: number,
  height: number,
): { sx: number; sy: number } {
  return {
    sx: width / 2 + (bx - camera.centerX) * camera.pxPerBlock,
    sy: height / 2 + (bz - camera.centerZ) * camera.pxPerBlock,
  }
}

export function blockToChunk(bx: number, bz: number): { cx: number; cz: number } {
  return {
    cx: Math.floor(bx / 16),
    cz: Math.floor(bz / 16),
  }
}

export function chunkKey(cx: number, cz: number): string {
  return `${cx},${cz}`
}

export function tileKey(z: number, tx: number, ty: number): string {
  return `${z}:${tx}:${ty}`
}

export function visibilityLabel(vis: WaypointVisibility): string {
  switch (vis) {
    case 'public':
      return '公共'
    case 'personal':
      return '个人'
    case 'shared':
      return '共享'
    default: {
      const _exhaustive: never = vis
      return _exhaustive
    }
  }
}

export function triggerReasonLabel(reason: TileTriggerReason): string {
  switch (reason) {
    case 'scheduled':
      return '定时覆盖'
    case 'manual':
      return '手动渲染'
    case 'client_sync':
      return '客户端同步'
    case 'rollback':
      return '版本回滚'
    default: {
      const _exhaustive: never = reason
      return _exhaustive
    }
  }
}

export function formatMapTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const ts = Date.parse(iso)
  if (Number.isNaN(ts)) return iso
  return new Date(ts).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
}

import { describe, expect, it } from 'vitest'
import {
  blockToChunk,
  detailLevelLabel,
  resolveDetailLevel,
  screenToWorld,
  selectPyramidZoom,
  tileWorldSpan,
  triggerReasonLabel,
  visibilityLabel,
  worldToScreen,
} from './worldmapCoords'

describe('worldmapCoords', () => {
  it('converts world and screen coordinates symmetrically including negative coords', () => {
    const cam = { centerX: -120, centerZ: 48, pxPerBlock: 2 }
    const pt = worldToScreen(-104, 32, cam, 800, 600)
    expect(pt).toEqual({ sx: 432, sy: 268 })
    expect(screenToWorld(pt.sx, pt.sy, cam, 800, 600)).toEqual({ bx: -104, bz: 32 })
  })

  it('floors negative block coordinates into MC native chunks', () => {
    expect(blockToChunk(0, 0)).toEqual({ cx: 0, cz: 0 })
    expect(blockToChunk(-1, -16)).toEqual({ cx: -1, cz: -1 })
    expect(blockToChunk(-17, 16)).toEqual({ cx: -2, cz: 1 })
  })

  it('picks appropriate quadtree zoom level, span, and LOD tier', () => {
    expect(selectPyramidZoom(2)).toBe(0)
    expect(selectPyramidZoom(0.5)).toBe(-1)
    expect(selectPyramidZoom(0.2)).toBe(-2)
    expect(selectPyramidZoom(0.1)).toBe(-3)
    expect(selectPyramidZoom(0.05)).toBe(-4)
    expect(tileWorldSpan(0)).toBe(256)
    expect(tileWorldSpan(-2)).toBe(1024)
    expect(resolveDetailLevel(1.2)).toBe('chunk')
    expect(resolveDetailLevel(0.35)).toBe('tile')
    expect(resolveDetailLevel(0.1)).toBe('overview')
    expect(detailLevelLabel('overview')).toBe('远景·概览')
  })

  it('formats exhaustive domain labels', () => {
    expect(visibilityLabel('public')).toBe('公共')
    expect(visibilityLabel('personal')).toBe('个人')
    expect(visibilityLabel('shared')).toBe('共享')
    expect(triggerReasonLabel('scheduled')).toBe('定时覆盖')
    expect(triggerReasonLabel('rollback')).toBe('版本回滚')
  })
})

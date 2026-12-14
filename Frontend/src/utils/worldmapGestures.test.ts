import { describe, expect, it } from 'vitest'
import {
  MAX_PX_PER_BLOCK,
  MIN_PX_PER_BLOCK,
  applyPinchTransform,
  clampScale,
  createPinchAnchor,
  zoomAroundScreenPoint,
} from './worldmapGestures'
import type { MapCamera } from './worldmapCoords'

describe('worldmapGestures', () => {
  it('clamps zoom scale to valid bounds', () => {
    expect(clampScale(0.001)).toBe(MIN_PX_PER_BLOCK)
    expect(clampScale(99)).toBe(MAX_PX_PER_BLOCK)
    expect(clampScale(Number.NaN)).toBe(MIN_PX_PER_BLOCK)
    expect(clampScale(2.5)).toBe(2.5)
  })

  it('zooms around an off-center screen point without drifting that world point', () => {
    const cam: MapCamera = { centerX: 100, centerZ: -50, pxPerBlock: 2 }
    const w = 400
    const h = 600
    const sx = 300
    const sy = 150

    const worldBeforeX = cam.centerX + (sx - w / 2) / cam.pxPerBlock
    const worldBeforeZ = cam.centerZ + (sy - h / 2) / cam.pxPerBlock

    const next = zoomAroundScreenPoint(cam, sx, sy, w, h, 2)
    expect(next.pxPerBlock).toBe(4)

    const worldAfterX = next.centerX + (sx - w / 2) / next.pxPerBlock
    const worldAfterZ = next.centerZ + (sy - h / 2) / next.pxPerBlock
    expect(worldAfterX).toBeCloseTo(worldBeforeX, 6)
    expect(worldAfterZ).toBeCloseTo(worldBeforeZ, 6)
  })

  it('pinch-zooms around finger midpoint and supports simultaneous two-finger pan', () => {
    const cam: MapCamera = { centerX: 0, centerZ: 0, pxPerBlock: 2 }
    const w = 400
    const h = 800
    const p1Start = { x: 150, y: 400 }
    const p2Start = { x: 250, y: 400 }

    const anchor = createPinchAnchor(p1Start, p2Start, cam, w, h)
    // Spread fingers 2x wider AND shift midpoint right by 40px, down by 20px
    const next = applyPinchTransform(
      anchor,
      { x: 140, y: 420 },
      { x: 340, y: 420 },
      w,
      h,
    )

    expect(next.pxPerBlock).toBeCloseTo(4, 6)
    // Original world midpoint was (0, 0); at new midpoint (240, 420), world point (0, 0) stays under (240, 420)
    const worldAtNewMidX = next.centerX + (240 - w / 2) / next.pxPerBlock
    const worldAtNewMidZ = next.centerZ + (420 - h / 2) / next.pxPerBlock
    expect(worldAtNewMidX).toBeCloseTo(0, 6)
    expect(worldAtNewMidZ).toBeCloseTo(0, 6)
  })

  it('guards against overlapping fingers without producing NaN or Infinity', () => {
    const cam: MapCamera = { centerX: 12, centerZ: -8, pxPerBlock: 1 }
    const anchor = createPinchAnchor({ x: 100, y: 100 }, { x: 100, y: 100 }, cam, 300, 500)
    const next = applyPinchTransform(anchor, { x: 100, y: 100 }, { x: 180, y: 100 }, 300, 500)

    expect(Number.isFinite(next.centerX)).toBe(true)
    expect(Number.isFinite(next.centerZ)).toBe(true)
    expect(next.pxPerBlock).toBeGreaterThan(1)
    expect(next.pxPerBlock).toBeLessThanOrEqual(MAX_PX_PER_BLOCK)
  })
})

import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MapCanvas from '../MapCanvas.vue'
import type { MapCamera } from '../../../utils/worldmapCoords'

function makePointerEvent(
  type: string,
  init: {
    pointerId: number
    clientX: number
    clientY: number
    pointerType?: string
    button?: number
  },
): Event {
  const ev = new Event(type, { bubbles: true, cancelable: true })
  Object.defineProperties(ev, {
    pointerId: { value: init.pointerId },
    clientX: { value: init.clientX },
    clientY: { value: init.clientY },
    pointerType: { value: init.pointerType ?? 'touch' },
    button: { value: init.button ?? 0 },
  })
  return ev
}

describe('MapCanvas multi-touch & mobile gestures', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        disconnect() {}
      },
    )
    vi.stubGlobal('requestAnimationFrame', () => 1)
    vi.stubGlobal('cancelAnimationFrame', () => {})
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  function mountCanvas(camera: MapCamera = { centerX: 0, centerZ: 0, pxPerBlock: 2 }) {
    const wrapper = mount(MapCanvas, {
      props: {
        dimensionKey: 'minecraft:overworld',
        tilesByZoom: {},
        chunkMetaMap: new Map(),
        waypoints: [],
        showChunkGrid: true,
        pickCoordMode: false,
        previewVersion: null,
        camera,
      },
    })
    const canvas = wrapper.get('[data-testid="worldmap-canvas"]').element as HTMLCanvasElement
    vi.spyOn(canvas, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      width: 400,
      height: 600,
      right: 400,
      bottom: 600,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    })
    return { wrapper, canvas }
  }

  it('supports two-finger pinch zoom and seamless 2-to-1 finger handoff', async () => {
    const { wrapper, canvas } = mountCanvas({ centerX: 0, centerZ: 0, pxPerBlock: 2 })

    canvas.dispatchEvent(makePointerEvent('pointerdown', { pointerId: 1, clientX: 150, clientY: 300 }))
    canvas.dispatchEvent(makePointerEvent('pointerdown', { pointerId: 2, clientX: 250, clientY: 300 }))

    // Spread two fingers from 100px apart to 200px apart -> scale doubles (2 -> 4)
    canvas.dispatchEvent(makePointerEvent('pointermove', { pointerId: 1, clientX: 100, clientY: 300 }))
    canvas.dispatchEvent(makePointerEvent('pointermove', { pointerId: 2, clientX: 300, clientY: 300 }))

    const updates = wrapper.emitted('update:camera') as [MapCamera][] | undefined
    expect(updates && updates.length).toBeGreaterThan(0)
    const afterPinch = updates![updates!.length - 1][0]
    expect(afterPinch.pxPerBlock).toBeCloseTo(4, 3)

    // Sync prop as parent v-model does, then lift finger 2 and continue panning with finger 1
    await wrapper.setProps({ camera: afterPinch })
    canvas.dispatchEvent(makePointerEvent('pointerup', { pointerId: 2, clientX: 300, clientY: 300 }))
    canvas.dispatchEvent(makePointerEvent('pointermove', { pointerId: 1, clientX: 140, clientY: 300 }))

    const afterHandoff = (wrapper.emitted('update:camera') as [MapCamera][]).at(-1)![0]
    // Dragged right +40px at 4 px/block => centerX moves -10 blocks smoothly without jumping
    expect(afterHandoff.centerX).toBeCloseTo(afterPinch.centerX - 10, 3)
    expect(afterHandoff.pxPerBlock).toBeCloseTo(4, 3)
  })

  it('does not show hover tooltip while dragging with touch', async () => {
    const { wrapper, canvas } = mountCanvas()

    canvas.dispatchEvent(makePointerEvent('pointerdown', { pointerId: 1, clientX: 100, clientY: 100 }))
    canvas.dispatchEvent(makePointerEvent('pointermove', { pointerId: 1, clientX: 160, clientY: 120 }))
    await wrapper.vm.$nextTick()

    expect(wrapper.find('[data-testid="chunk-hover-tooltip"]').exists()).toBe(false)
  })

  it('cleans up gesture state on pointercancel without firing pick-coord', async () => {
    const { wrapper, canvas } = mountCanvas()
    await wrapper.setProps({ pickCoordMode: true })

    canvas.dispatchEvent(makePointerEvent('pointerdown', { pointerId: 1, clientX: 120, clientY: 120 }))
    canvas.dispatchEvent(makePointerEvent('pointercancel', { pointerId: 1, clientX: 120, clientY: 120 }))

    expect(wrapper.emitted('pick-coord')).toBeUndefined()
  })
})

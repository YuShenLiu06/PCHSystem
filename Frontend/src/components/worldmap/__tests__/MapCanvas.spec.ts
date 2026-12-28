import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MapCanvas from '../MapCanvas.vue'
import { fetchTileBlob, evictTileCache, type TileEntry, type TileVersionEntry } from '../../../api/worldmap'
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

  it('用键盘平移、缩放，并在地图中心选点', async () => {
    const { wrapper } = mountCanvas({ centerX: -0.5, centerZ: 3.5, pxPerBlock: 2 })
    const canvas = wrapper.get('[data-testid="worldmap-canvas"]')
    await canvas.trigger('keydown', { key: 'ArrowRight' })
    expect(wrapper.emitted('update:camera')?.at(-1)).toEqual([
      { centerX: 23.5, centerZ: 3.5, pxPerBlock: 2 },
    ])
    await canvas.trigger('keydown', { key: '+' })
    expect(wrapper.emitted('update:camera')?.at(-1)).toEqual([
      { centerX: -0.5, centerZ: 3.5, pxPerBlock: 2.8 },
    ])
    await wrapper.setProps({ pickCoordMode: true })
    await canvas.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('pick-coord')).toEqual([[{ x: -1, z: 3 }]])
    wrapper.unmount()
  })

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

vi.mock('../../../api/worldmap', () => ({
  fetchTileBlob: vi.fn(),
  evictTileCache: vi.fn(),
}))

function tile(hash: string, tx = 0): TileEntry {
  return {
    z: 0, tx, ty: 0, content_hash: hash, file_path: hash, version_no: 1, revision: 1,
    lit_chunk_count: 1, last_contributor_account_id: null,
    last_contributor_name: null, updated_at: '2026-12-14T00:00:00Z',
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => { resolve = done })
  return { promise, resolve }
}

describe('地图瓦片刷新', () => {
  const decode = vi.fn()
  const fetch = vi.mocked(fetchTileBlob)

  beforeEach(() => {
    fetch.mockResolvedValue(new Blob(['tile']))
    vi.stubGlobal('createImageBitmap', decode)
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
    vi.stubGlobal('cancelAnimationFrame', () => {})
  })

  afterEach(() => {
    vi.resetAllMocks()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  function scene(tiles: TileEntry[]) {
    let frame: FrameRequestCallback | undefined
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
      frame = callback
      return 1
    })
    const drawImage = vi.fn()
    const ctx = {
      setTransform: vi.fn(), fillRect: vi.fn(), drawImage, save: vi.fn(), restore: vi.fn(),
      beginPath: vi.fn(), moveTo: vi.fn(), lineTo: vi.fn(), stroke: vi.fn(),
      setLineDash: vi.fn(), strokeRect: vi.fn(),
    }
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext')
      .mockReturnValue(ctx as unknown as CanvasRenderingContext2D)
    const wrapper = mount(MapCanvas, {
      props: {
        dimensionKey: 'minecraft:overworld', tilesByZoom: { 0: tiles },
        camera: { centerX: 256, centerZ: 128, pxPerBlock: 2 },
        chunkMetaMap: new Map(), waypoints: [], showChunkGrid: false,
        pickCoordMode: false, previewVersion: null,
      },
    })
    function draw() {
      const current = frame
      frame = undefined
      expect(current).toBeDefined()
      drawImage.mockClear()
      current!(0)
      return drawImage.mock.calls.map(([bitmap]) => bitmap)
    }
    return { wrapper, draw }
  }

  it('新图下载和解码期间保留旧图，未变的瓦片复用位图', async () => {
    const old = { close: vi.fn() }
    const same = { close: vi.fn() }
    const fresh = { close: vi.fn() }
    const download = deferred<Blob>()
    const decoding = deferred<typeof fresh>()
    decode.mockResolvedValueOnce(old).mockResolvedValueOnce(same).mockReturnValueOnce(decoding.promise)
    const { wrapper, draw } = scene([tile('old'), tile('same', 1)])
    draw()
    await flushPromises()
    expect(draw()).toEqual([old, same])

    fetch.mockReturnValueOnce(download.promise)
    const next = [tile('new'), { ...tile('same', 1), revision: 2 }]
    await wrapper.setProps({ tilesByZoom: { 0: next } })
    expect(draw()).toEqual([old, same])
    download.resolve(new Blob(['new']))
    await flushPromises()
    await wrapper.setProps({ tilesByZoom: { 0: [...next] } })
    expect(draw()).toEqual([old, same])
    expect(old.close).not.toHaveBeenCalled()
    expect(fetch).toHaveBeenCalledTimes(3)

    decoding.resolve(fresh)
    await flushPromises()
    expect(draw()).toEqual([fresh, same])
    expect(old.close).toHaveBeenCalledTimes(1)
    expect(same.close).not.toHaveBeenCalled()
    expect(fetch).toHaveBeenCalledTimes(3)
    wrapper.unmount()
  })

  it('新索引删除坐标就移除旧图，迟到的解码结果不能使其重新出现', async () => {
    const old = { close: vi.fn() }
    const late = { close: vi.fn() }
    const decoding = deferred<typeof late>()
    decode.mockResolvedValueOnce(old).mockReturnValueOnce(decoding.promise)
    const { wrapper, draw } = scene([tile('old')])
    draw()
    await flushPromises()
    await wrapper.setProps({ tilesByZoom: { 0: [tile('new')] } })
    expect(draw()).toEqual([old])
    await flushPromises()
    await wrapper.setProps({ tilesByZoom: { 0: [] } })
    expect(draw()).toEqual([])
    expect(old.close).toHaveBeenCalledTimes(1)
    decoding.resolve(late)
    await flushPromises()
    expect(late.close).toHaveBeenCalledTimes(1)
    await wrapper.setProps({ tilesByZoom: { 0: [tile('third')] } })
    expect(draw()).toEqual([])
    wrapper.unmount()
  })

  it('切换维度再返回时，同哈希旧请求的迟到结果不能替换新图', async () => {
    const late = { close: vi.fn() }
    const other = { close: vi.fn() }
    const fresh = { close: vi.fn() }
    const decoding = deferred<typeof late>()
    decode.mockReturnValueOnce(decoding.promise).mockResolvedValueOnce(other).mockResolvedValueOnce(fresh)
    const { wrapper, draw } = scene([tile('same')])
    draw()
    await flushPromises()
    await wrapper.setProps({ dimensionKey: 'minecraft:the_end' })
    expect(draw()).toEqual([])
    await flushPromises()
    expect(draw()).toEqual([other])
    await wrapper.setProps({ dimensionKey: 'minecraft:overworld' })
    expect(draw()).toEqual([])
    expect(other.close).toHaveBeenCalledTimes(1)
    await flushPromises()
    expect(fetch).toHaveBeenCalledTimes(3)
    decoding.resolve(late)
    await flushPromises()
    expect(draw()).toEqual([fresh])
    expect(late.close).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('新版解码失败时仅清除损坏文件，继续绘制旧图', async () => {
    const old = { close: vi.fn() }
    decode.mockResolvedValueOnce(old).mockRejectedValueOnce(new Error('解码失败'))
    const { wrapper, draw } = scene([tile('old')])
    draw()
    await flushPromises()
    await wrapper.setProps({ tilesByZoom: { 0: [tile('bad')] } })
    expect(draw()).toEqual([old])
    await flushPromises()
    expect(evictTileCache).toHaveBeenCalledWith('minecraft:overworld', 0, 0, 0, undefined, 'bad')
    await wrapper.setProps({ camera: { centerX: 255, centerZ: 128, pxPerBlock: 2 } })
    expect(draw()).toEqual([old])
    expect(old.close).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('远景按负坐标所属父图比较版本，只补视口内更新或缺父图的区域，直至父图解码', async () => {
    const parent = { ...tile('parent', -1), z: -2, revision: 5 }
    const children = [
      { ...tile('new', -1), z: -1, revision: 6 },
      { ...tile('covered', -2), z: -1, revision: 5 },
      { ...tile('outside', -3), z: -1, revision: 9 },
      { ...tile('missing', -1), z: -1, ty: -1, revision: 7 },
    ]
    const old = { close: vi.fn() }
    const fresh = { close: vi.fn() }
    const missing = { close: vi.fn() }
    const newer = { close: vi.fn() }
    const decoding = deferred<typeof fresh>()
    decode.mockResolvedValueOnce(old).mockResolvedValueOnce(missing)
      .mockResolvedValueOnce(newer).mockReturnValueOnce(decoding.promise)
    const { wrapper, draw } = scene([])
    await wrapper.setProps({
      camera: { centerX: -512, centerZ: 256, pxPerBlock: 0.2 },
      tilesByZoom: { [-2]: [parent] },
    })
    draw()
    await flushPromises()
    expect(draw()).toEqual([old])
    await wrapper.setProps({ tilesByZoom: { [-2]: [parent], [-1]: children } })
    expect(draw()).toEqual([old])
    await flushPromises()
    expect(draw()).toEqual([old, missing, newer])
    expect(fetch.mock.calls.map((args) => args[5])).toEqual(['parent', 'missing', 'new'])

    const next = { ...parent, content_hash: 'fresh', revision: 8 }
    await wrapper.setProps({ tilesByZoom: { [-2]: [next], [-1]: children } })
    expect(draw()).toEqual([old, missing, newer])
    await flushPromises()
    await wrapper.setProps({ camera: { centerX: -511, centerZ: 256, pxPerBlock: 0.2 } })
    expect(draw()).toEqual([old, missing, newer])
    decoding.resolve(fresh)
    await flushPromises()
    expect(draw()).toEqual([fresh, missing])
    expect(fetch).toHaveBeenCalledTimes(4)
    wrapper.unmount()
  })

  it('历史预览不会叠加当前 z−1 补图', async () => {
    const version: TileVersionEntry = {
      ...tile('old'), id: 7, z: -3, dimension_key: 'minecraft:overworld',
      storage_kind: 'full', changed_pixels: null, file_size_bytes: 100,
      contributor_account_id: null, contributor_name: null, trigger_reason: 'manual',
      source_timestamp: '2026-12-14T00:00:00Z', created_at: '2026-12-14T00:00:00Z',
      note: null, is_current: false,
    }
    const preview = { close: vi.fn() }
    decode.mockResolvedValueOnce(preview)
    const { wrapper, draw } = scene([])
    await wrapper.setProps({
      camera: { centerX: 256, centerZ: 256, pxPerBlock: 0.1 },
      tilesByZoom: {
        [-3]: [{ ...tile('parent'), z: -3 }],
        [-1]: [{ ...tile('new'), z: -1, revision: 9 }],
      },
      previewVersion: version,
    })
    draw()
    await flushPromises()
    expect(draw()).toEqual([preview])
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith('minecraft:overworld', -3, 0, 0, 1, undefined)
    wrapper.unmount()
  })

  it('最远层没有父图时优先补最新区域，最多六路并发，满缓存重绘无重复下载', async () => {
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(840)
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(760)
    const children = Array.from({ length: 1280 }, (_, index) => ({
      ...tile(String(index), index % 40 - 20), ty: Math.floor(index / 40) - 16, z: -1, revision: index,
    }))
    const gate = deferred<Blob>()
    fetch.mockReturnValue(gate.promise)
    decode.mockImplementation(async () => ({ close() {} }))
    const { wrapper, draw } = scene([])
    await wrapper.setProps({
      camera: { centerX: 0, centerZ: 0, pxPerBlock: 0.04 },
      tilesByZoom: { [-1]: children },
    })
    expect(draw()).toEqual([])
    expect(fetch).not.toHaveBeenCalled()
    await wrapper.setProps({ tilesByZoom: { [-4]: [], [-1]: children } })
    expect(draw()).toEqual([])
    expect(fetch).toHaveBeenCalledTimes(6)
    expect(fetch.mock.calls[0][5]).toBe('1279')
    gate.resolve(new Blob(['data']))
    await flushPromises()
    expect(draw()).toHaveLength(1200)
    await wrapper.setProps({ tilesByZoom: { [-4]: [], [-1]: [...children] } })
    expect(draw()).toHaveLength(1200)
    expect(fetch).toHaveBeenCalledTimes(1200)
    wrapper.unmount()
  })
})

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import WorldMap from '../WorldMap.vue'
import MapCanvas from '../../../components/worldmap/MapCanvas.vue'
import {
  getRenderProgress, getWorldsOverview, listWorldTiles, listTileVersions, listWaypoints,
  triggerRenderNow, type RenderProgress, type TileListResponse,
} from '../../../api/worldmap'
import { useAuthStore } from '../../../stores/auth'

vi.mock('element-plus', () => ({
  ElMessage: { error: vi.fn(), success: vi.fn() },
  ElMessageBox: {},
}))

vi.mock('../../../api/worldmap', () => ({
  getWorldsOverview: vi.fn().mockResolvedValue({
    dimensions: [
      {
        dimension_key: 'minecraft:overworld',
        display_name: '主世界',
        lit_chunk_count: 128,
        tile_count_z0: 12,
        head_revision: 5,
        min_cx: -4,
        max_cx: 4,
        min_cz: -4,
        max_cz: 4,
      },
      {
        dimension_key: 'minecraft:the_nether',
        display_name: '下界',
        lit_chunk_count: 16,
        tile_count_z0: 2,
        head_revision: 1,
        min_cx: 0,
        max_cx: 1,
        min_cz: 0,
        max_cz: 1,
      },
    ],
    settings: {
      sync_enabled: true,
      auto_render_enabled: true,
      refresh_interval_seconds: 300,
      max_chunks_per_sync: 2048,
      enable_pixel_delta: true,
      version_retention_count: 20,
      version_retention_days: 30,
      gc_interval_hours: 24,
    },
    next_scheduled_at: null,
  }),
  listWorldTiles: vi.fn().mockResolvedValue({ tiles: [] }),
  listWaypoints: vi.fn().mockResolvedValue([
    {
      id: 'wp-1',
      dimension_key: 'minecraft:overworld',
      name: '主城传送门',
      visibility: 'public',
      x: 100,
      y: 64,
      z: -200,
      color: '#4ade80',
      icon: 'pin',
      description: '公共集合点',
      owner_name: 'YuShen',
      is_mine: true,
      can_edit: true,
      is_subscribed: false,
      content_hash: 'h1',
    },
  ]),
  listTileVersions: vi.fn().mockResolvedValue([]),
  getChunksMeta: vi.fn().mockResolvedValue([]),
  triggerRenderNow: vi.fn().mockResolvedValue({}),
  getRenderProgress: vi.fn().mockResolvedValue({ running: false, phase: 'idle' }),
}))

function stubMatchMedia(matches: boolean): void {
  vi.stubGlobal(
    'matchMedia',
    vi.fn().mockImplementation((query: string) => ({
      matches,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  )
}

describe('WorldMap mobile & desktop layout behavior', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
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
    vi.useRealTimers()
    vi.clearAllMocks()
    vi.unstubAllGlobals()
  })

  const globalStubs = {
    'el-button': { template: '<button><slot /></button>' },
    'el-input': { template: '<input />' },
    'el-dialog': { template: '<div><slot /><slot name="footer" /></div>' },
    'el-form': { template: '<form><slot /></form>' },
    'el-form-item': { template: '<div><slot /></div>' },
    'el-radio-group': { template: '<div><slot /></div>' },
    'el-radio': { template: '<label><slot /></label>' },
    'el-input-number': { template: '<input type="number" />' },
    'el-select': { template: '<select><slot /></select>' },
    'el-option': { template: '<option />' },
    'el-switch': { template: '<input type="checkbox" />' },
    'el-checkbox': { template: '<input type="checkbox" />' },
    'el-progress': { template: '<div />' },
    'el-alert': { template: '<div />' },
  }

  it('starts with sidebar collapsed on mobile, opens bottom sheet on demand, and closes after flying to a waypoint', async () => {
    stubMatchMedia(true)
    const auth = useAuthStore()
    auth.account = {
      id: 1,
      username: 'yushen',
      display_name: 'YuShen',
      role: 'admin',
      is_temporary: false,
      active_uuid: null,
      identities: [],
    } as never

    const wrapper = mount(WorldMap, { global: { stubs: globalStubs } })
    await flushPromises()

    // Mobile default: sidebar collapsed so map occupies the viewport
    expect(wrapper.find('[data-testid="worldmap-sidebar"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="btn-mobile-sidebar"]').exists()).toBe(true)

    // Floating tools menu exposes grid, refresh, and admin actions
    await wrapper.get('[data-testid="btn-mobile-more"]').trigger('click')
    expect(wrapper.find('[data-testid="worldmap-mobile-tools"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="btn-mobile-grid"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="btn-mobile-refresh"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="btn-mobile-render-now"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="btn-mobile-settings"]').exists()).toBe(true)

    // Open mobile bottom sheet and tap a waypoint -> auto-closes sheet to show map
    await wrapper.get('[data-testid="btn-mobile-sidebar"]').trigger('click')
    expect(wrapper.find('[data-testid="worldmap-sidebar"]').exists()).toBe(true)
    await wrapper.get('[data-testid="wp-item-public"]').trigger('click')
    expect(wrapper.find('[data-testid="worldmap-sidebar"]').exists()).toBe(false)
  })

  it('keeps sidebar open by default on desktop and supports zoom controls', async () => {
    stubMatchMedia(false)
    const wrapper = mount(WorldMap, { global: { stubs: globalStubs } })
    await flushPromises()

    expect(wrapper.find('[data-testid="worldmap-sidebar"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="btn-zoom-in"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="btn-zoom-out"]').exists()).toBe(true)

    await wrapper.get('[data-testid="btn-zoom-in"]').trigger('click')
    const hudTextAfterZoomIn = wrapper.get('[data-testid="map-lod-hud"]').text()
    expect(hudTextAfterZoomIn).toContain('2.80 px/格')

    await wrapper.get('[data-testid="btn-zoom-out"]').trigger('click')
    const hudTextAfterZoomOut = wrapper.get('[data-testid="map-lod-hud"]').text()
    expect(hudTextAfterZoomOut).toContain('2.00 px/格')
  })

  function progress(done: number, dim = 'minecraft:overworld'): RenderProgress {
    const running = done < 128
    return {
      running, phase: running ? 'rendering' : 'completed', current_dimension: dim,
      done_tiles: done, total_tiles: 128, chunks_processed: done, tiles_updated: done,
      new_versions_created: done, started_at: null, finished_at: null, error_message: null,
    }
  }

  function mountAdmin(mobile = false) {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
    stubMatchMedia(mobile)
    useAuthStore().account = { role: 'admin' } as never
    return mount(WorldMap, { global: { stubs: globalStubs } })
  }

  it('首次进入与切换维度默认从原点看图，只有点击居中才移到探索范围中心', async () => {
    stubMatchMedia(false)
    const wrapper = mount(WorldMap, { global: { stubs: globalStubs } })
    await flushPromises()
    const camera = () => wrapper.getComponent(MapCanvas).props('camera')
    expect(camera()).toMatchObject({ centerX: 0, centerZ: 0 })
    await wrapper.findAll('button').find(b => b.text() === '居中')!.trigger('click')
    expect(camera()).toMatchObject({ centerX: 8, centerZ: 8 })
    await wrapper.get('[data-testid="btn-refresh"]').trigger('click')
    await flushPromises()
    expect(camera()).toMatchObject({ centerX: 8, centerZ: 8 })
    await wrapper.findAll('.wm-dim-btn')[1].trigger('click')
    await flushPromises()
    expect(camera()).toMatchObject({ centerX: 0, centerZ: 0 })
    wrapper.unmount()
  })

  it('渲染跨批次仅轮询进度，手动刷新保留旧图和视角，完成后只同步变化的维度', async () => {
    const poll = vi.mocked(getRenderProgress)
    poll.mockResolvedValueOnce(progress(0)).mockResolvedValueOnce(progress(32))
      .mockResolvedValueOnce(progress(96)).mockResolvedValueOnce(progress(128))
    const tiles = vi.mocked(listWorldTiles)
    const index = (hash: string) => ({
      dimension_key: 'minecraft:overworld', z: 0, head_revision: 5,
      tiles: [{ z: 0, tx: 0, ty: 0, content_hash: hash }],
    } as TileListResponse)
    tiles.mockResolvedValueOnce(index('old'))
    const wrapper = mountAdmin()
    await flushPromises()
    const canvas = wrapper.getComponent(MapCanvas)
    const camera = { centerX: -123, centerZ: 456, pxPerBlock: 2 }
    canvas.vm.$emit('update:camera', camera)
    await vi.advanceTimersByTimeAsync(1500)
    expect(wrapper.text()).toContain('32 / 128')
    expect(tiles).toHaveBeenCalledTimes(1)
    expect(getWorldsOverview).toHaveBeenCalledTimes(1)

    let resolveIndex!: (value: TileListResponse) => void
    tiles.mockReturnValueOnce(new Promise(resolve => { resolveIndex = resolve }))
    await wrapper.get('[data-testid="btn-refresh"]').trigger('click')
    await flushPromises()
    expect(tiles).toHaveBeenCalledTimes(2)
    expect(canvas.props('tilesByZoom')[0][0].content_hash).toBe('old')
    resolveIndex(index('new'))
    await flushPromises()
    expect(canvas.props('tilesByZoom')[0][0].content_hash).toBe('new')
    await vi.advanceTimersByTimeAsync(1500)
    expect(wrapper.text()).toContain('96 / 128')
    expect(tiles).toHaveBeenCalledTimes(2)
    const ov = await vi.mocked(getWorldsOverview).mock.results[0].value
    vi.mocked(getWorldsOverview).mockResolvedValueOnce({
      ...ov, dimensions: [{ ...ov.dimensions[0], head_revision: 6 }],
    })
    await vi.advanceTimersByTimeAsync(4500)
    expect(tiles).toHaveBeenCalledTimes(3)
    expect(listTileVersions).toHaveBeenCalledTimes(3)
    expect(listWaypoints).toHaveBeenCalledTimes(2)
    expect(poll).toHaveBeenCalledTimes(4)
    expect(canvas.props('camera')).toEqual(camera)
    wrapper.unmount()
  })

  it('切到其他维度后原维度任务完成时不重载当前画布或侧栏', async () => {
    const wrapper = mountAdmin()
    await flushPromises()
    vi.mocked(getRenderProgress).mockResolvedValueOnce(progress(16)).mockResolvedValueOnce(progress(128))
    await wrapper.get('[data-testid="btn-render-now"]').trigger('click')
    await flushPromises()
    expect(triggerRenderNow).toHaveBeenCalledWith(expect.objectContaining({ dimension_key: 'minecraft:overworld' }))
    await wrapper.findAll('.wm-dim-btn')[1].trigger('click')
    await flushPromises()
    await vi.advanceTimersByTimeAsync(3000)
    expect(listWorldTiles).toHaveBeenCalledTimes(2)
    expect(listWaypoints).toHaveBeenCalledTimes(2)
    expect(listTileVersions).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('移动端远景手动刷新时才额外查询已提交的 z-1 补图', async () => {
    vi.mocked(getRenderProgress).mockResolvedValueOnce(progress(64))
    const wrapper = mountAdmin(true)
    await flushPromises()
    const canvas = wrapper.getComponent(MapCanvas)
    canvas.vm.$emit('update:camera', { centerX: -1, centerZ: 10, pxPerBlock: 0.05 })
    await wrapper.get('[data-testid="btn-mobile-more"]').trigger('click')
    await wrapper.get('[data-testid="btn-mobile-refresh"]').trigger('click')
    await flushPromises()
    expect(vi.mocked(listWorldTiles).mock.calls.map(call => call[1])).toEqual([0, -4, -1])
    expect(canvas.props('camera').pxPerBlock).toBe(0.05)
    wrapper.unmount()
  })

  it('进度查询未返回时不叠加请求，离开页面后不重启轮询', async () => {
    let resolvePoll!: (result: RenderProgress) => void
    const poll = vi.mocked(getRenderProgress)
    poll.mockResolvedValueOnce(progress(0)).mockReturnValueOnce(new Promise(resolve => { resolvePoll = resolve }))
    const wrapper = mountAdmin()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(6000)
    expect(poll).toHaveBeenCalledTimes(2)
    wrapper.unmount()
    resolvePoll(progress(32))
    await vi.advanceTimersByTimeAsync(3000)
    expect(poll).toHaveBeenCalledTimes(2)
    expect(listWorldTiles).toHaveBeenCalledTimes(1)
  })
})

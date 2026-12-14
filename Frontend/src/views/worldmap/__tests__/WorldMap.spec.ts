import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import WorldMap from '../WorldMap.vue'
import { useAuthStore } from '../../../stores/auth'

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
})

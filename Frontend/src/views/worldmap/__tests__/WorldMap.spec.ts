import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import WorldMap from '../WorldMap.vue'
import * as api from '../../../api/worldmap'
import { confirmAction } from '../../../composables/useConfirm'
import { useAuthStore } from '../../../stores/auth'

vi.mock('../../../composables/useConfirm', () => ({ confirmAction: vi.fn() }))

vi.mock('../../../api/worldmap', () => ({
  getMapSettings: vi.fn(),
  updateMapSettings: vi.fn(),
  triggerGcNow: vi.fn().mockResolvedValue({ versions_pruned: 2, files_deleted: 1, bytes_freed: 10 }),
  updateWaypoint: vi.fn(),
  createWaypoint: vi.fn(),
  triggerRenderNow: vi.fn(),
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
      render_engine: 'auto',
      rust_renderer_available: true,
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
  beforeEach(async () => {
    vi.clearAllMocks()
    vi.mocked(confirmAction).mockResolvedValue(false)
    const overview = await api.getWorldsOverview()
    vi.mocked(api.getMapSettings).mockResolvedValue({
      settings: overview.settings,
      next_scheduled_at: null,
      recent_runs: [],
      storage_stats: { total_versions: 4, full_versions: 2, delta_versions: 2, total_bytes: 400 },
      map_data_configured: true,
      world_source_configured: true,
    })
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
    'el-input': { props: ['size'], template: '<input />' },
    'el-dialog': {
      props: ['modelValue'],
      template: `<div>
        <button v-if="modelValue" class="close-dialog" @click="$emit('close'); $emit('update:modelValue', false)">关闭</button>
        <slot /><slot name="footer" />
      </div>`,
    },
    'el-form': { template: '<form><slot /></form>' },
    'el-form-item': { template: '<div><slot /></div>' },
    'el-radio-group': {
      props: ['modelValue'],
      template: `<select :value="modelValue" @change="$emit('update:modelValue', $event.target.value)"><slot /></select>`,
    },
    'el-radio': { template: '<option><slot /></option>' },
    'el-input-number': {
      props: ['modelValue'],
      template: `<input type="number" :value="modelValue" @input="$emit('update:modelValue', +$event.target.value)" />`,
    },
    'el-select': { template: '<select><slot /></select>' },
    'el-option': { template: '<option />' },
    'el-switch': { template: '<input type="checkbox" />' },
    'el-checkbox': {
      props: ['modelValue'],
      template: `<input type="checkbox" :checked="modelValue" @change="$emit('update:modelValue', $event.target.checked)" />`,
    },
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

  async function mountAdmin() {
    stubMatchMedia(false)
    useAuthStore().account = { role: 'admin' } as never
    const wrapper = mount(WorldMap, { global: { stubs: globalStubs } })
    await flushPromises()
    return wrapper
  }

  it('可聚焦的标点名定位到地图，色块提供名称和当前状态', async () => {
    const wrapper = await mountAdmin()
    await wrapper.get('button[aria-label="定位到标点「主城传送门」"]').trigger('click')
    expect(wrapper.get('[data-testid="map-lod-hud"]').text()).toContain('X: 101')
    await wrapper.get('[data-testid="btn-new-waypoint"]').trigger('click')
    const green = wrapper.get('button[aria-label="标点颜色 · 绿色"]')
    expect(green.attributes('aria-pressed')).toBe('false')
    await green.trigger('click')
    expect(green.attributes('aria-pressed')).toBe('true')
    expect(wrapper.get('button[aria-label="标点颜色 · 红色"]').attributes('aria-pressed')).toBe('false')
    wrapper.unmount()
  })

  it('快捷公开和编辑共享均在发布前确认受众，取消保留原标点', async () => {
    const [point] = await api.listWaypoints({})
    vi.mocked(api.listWaypoints).mockResolvedValueOnce([{ ...point, visibility: 'personal' }])
    const wrapper = await mountAdmin()
    const actions = wrapper.findAll('.wm-card__ops button')
    await actions[1].trigger('click')
    await flushPromises()
    expect(confirmAction).toHaveBeenCalledWith(expect.objectContaining({
      confirmText: '发布到全服',
      message: expect.stringMatching(/主城传送门.*主世界.*100.*64.*-200.*全服/),
    }))
    expect(api.updateWaypoint).not.toHaveBeenCalled()
    await actions[0].trigger('click')
    await wrapper.get('.wm-visibility').setValue('shared')
    const submit = wrapper.get('[data-testid="submit-waypoint"]')
    await submit.trigger('click')
    await flushPromises()
    expect(confirmAction).toHaveBeenCalledWith(expect.objectContaining({
      confirmText: '发布供订阅',
      message: expect.stringContaining('订阅'),
    }))
    expect(api.updateWaypoint).not.toHaveBeenCalled()
    vi.mocked(confirmAction).mockResolvedValueOnce(true)
    await submit.trigger('click')
    await flushPromises()
    expect(api.updateWaypoint).toHaveBeenCalledWith('wp-1', expect.objectContaining({ visibility: 'shared' }), 'h1')
    wrapper.unmount()
  })

  it('旧版后端未提供渲染引擎时不显示选择器，也不提交引擎设置', async () => {
    const snapshot = await api.getMapSettings()
    const settings = { ...snapshot.settings, render_engine: undefined, rust_renderer_available: undefined }
    vi.mocked(api.getMapSettings).mockResolvedValueOnce({ ...snapshot, settings })
    vi.mocked(api.updateMapSettings).mockResolvedValueOnce(settings)
    const wrapper = await mountAdmin()
    await wrapper.get('[data-testid="btn-mobile-more"]').trigger('click')
    await wrapper.get('[data-testid="btn-mobile-settings"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('select.wm-engine-select').exists()).toBe(false)
    await wrapper.get('input[max="3650"]').setValue(7)
    const save = wrapper.findAll('button').find(b => b.text() === '保存定时与清理设置')
    await save!.trigger('click')
    await flushPromises()
    const [payload] = vi.mocked(api.updateMapSettings).mock.calls[0]
    expect(payload.version_retention_days).toBe(7)
    expect(payload.render_engine).toBeUndefined()
    wrapper.unmount()
  })

  it('未保存设置、取消确认或服务端规则改变都不执行清理', async () => {
    const wrapper = await mountAdmin()
    await wrapper.get('[data-testid="btn-mobile-more"]').trigger('click')
    await wrapper.get('[data-testid="btn-mobile-settings"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('select.wm-engine-select').exists()).toBe(true)
    const days = wrapper.get('input[max="3650"]')
    const cleanup = wrapper.get('[data-testid="btn-gc-now"]')
    await days.setValue(7)
    expect(cleanup.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('设置尚未保存')
    expect(wrapper.text()).toContain('最长 30 天')
    await days.setValue(30)
    await cleanup.trigger('click')
    await flushPromises()
    expect(confirmAction).toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringMatching(/20 个版本.*30 天.*当前版本始终保留.*无法再预览或回滚/),
    }))
    expect(api.triggerGcNow).not.toHaveBeenCalled()
    const snapshot = await api.getMapSettings()
    vi.mocked(api.getMapSettings).mockResolvedValue({
      ...snapshot, settings: { ...snapshot.settings, version_retention_days: 5 },
    })
    vi.mocked(confirmAction).mockResolvedValue(true)
    await cleanup.trigger('click')
    await flushPromises()
    expect(api.triggerGcNow).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('最长 5 天')
    await cleanup.trigger('click')
    await flushPromises()
    expect(api.triggerGcNow).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  function delayNextSettings() {
    let finish!: (settings: api.RenderSettingsResponse) => void
    vi.mocked(api.getMapSettings).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    return finish
  }

  async function openSettings(wrapper: Awaited<ReturnType<typeof mountAdmin>>) {
    await wrapper.findAll('.wm-topbar button').find(button => button.text() === '定时与设置')!.trigger('click')
    await flushPromises()
  }

  it('关闭重开设置时，旧响应不能覆盖新草稿或解除清理限制', async () => {
    const wrapper = await mountAdmin()
    const snapshot = await api.getMapSettings()
    const finish = delayNextSettings()
    await openSettings(wrapper)
    await wrapper.get('.close-dialog').trigger('click')
    vi.mocked(api.getMapSettings).mockResolvedValueOnce({
      ...snapshot, settings: { ...snapshot.settings, version_retention_days: 5 },
    })
    await openSettings(wrapper)
    const days = wrapper.get<HTMLInputElement>('input[max="3650"]')
    expect(days.element.value).toBe('5')
    await days.setValue(7)
    finish(snapshot)
    await flushPromises()
    expect(days.element.value).toBe('7')
    expect(wrapper.text()).toContain('最长 5 天')
    expect(wrapper.text()).toContain('设置尚未保存')
    expect(wrapper.get('[data-testid="btn-gc-now"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it.each(['关闭后重开设置', '离开地图'])('清理复核期间%s，旧确认不再触发清理', async action => {
    const wrapper = await mountAdmin()
    await openSettings(wrapper)
    const snapshot = await api.getMapSettings()
    const finish = delayNextSettings()
    vi.mocked(confirmAction).mockResolvedValueOnce(true)
    await wrapper.get('[data-testid="btn-gc-now"]').trigger('click')
    await flushPromises()
    expect(confirmAction).toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('30 天'),
    }))
    expect(api.triggerGcNow).not.toHaveBeenCalled()
    if (action === '离开地图') {
      wrapper.unmount()
    } else {
      await wrapper.get('.close-dialog').trigger('click')
      vi.mocked(api.getMapSettings).mockResolvedValueOnce({
        ...snapshot, settings: { ...snapshot.settings, version_retention_days: 5 },
      })
      await openSettings(wrapper)
      expect(wrapper.text()).toContain('最长 5 天')
    }
    finish(snapshot)
    await flushPromises()
    expect(api.triggerGcNow).not.toHaveBeenCalled()
    if (action !== '离开地图') wrapper.unmount()
  })

  it('渲染前展示实际维度和额外选项，取消时不发起任务', async () => {
    const wrapper = await mountAdmin()
    const render = wrapper.get('[data-testid="btn-render-now"]')
    expect(render.text()).toBe('渲染主世界')
    await render.trigger('click')
    await flushPromises()
    expect(api.triggerRenderNow).not.toHaveBeenCalled()
    await wrapper.findAll('.wm-topbar .wm-dim-btn')[1].trigger('click')
    await wrapper.get('.wm-manual-box__opts input').setValue(true)
    expect(render.text()).toBe('渲染下界')
    vi.mocked(confirmAction).mockResolvedValueOnce(true)
    await render.trigger('click')
    await flushPromises()
    expect(confirmAction).toHaveBeenLastCalledWith(expect.objectContaining({
      confirmText: '渲染下界',
      message: expect.stringMatching(/下界.*强制重绘.*已开启.*扫描.*已关闭/),
    }))
    expect(api.triggerRenderNow).toHaveBeenCalledWith({
      dimension_key: 'minecraft:the_nether', force: true, discover_from_world: false, background: true,
    })
    wrapper.unmount()
  })
})

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import type { VueWrapper } from '@vue/test-utils'

// mock api（不真发请求）
vi.mock('../../../api/construction', () => ({
  getConstructionProgress: vi.fn(),
}))

const polling = vi.hoisted(() => ({ run: async () => {} }))
vi.mock('../../../composables/usePolling', () => ({
  usePolling: (load: () => Promise<void>) => {
    polling.run = load
    return { refresh: load }
  },
}))

// mock auth store：ConstructionProgress 取 viewer account id 算「我的贡献」；测试无账号即可
vi.mock('../../../stores/auth', () => ({
  useAuthStore: () => ({ account: null }),
}))

import { getConstructionProgress } from '../../../api/construction'
import ConstructionProgress from '../ConstructionProgress.vue'

const mocked = getConstructionProgress as unknown as ReturnType<typeof vi.fn>

// stub 图表组件 + element-plus（避免 echarts 在 jsdom 的 canvas 依赖）
// TrendLineChart stub 接收 props 并透传到 data-* 属性，供断言透传是否正确
const globalStubs = {
  TrendLineChart: {
    props: ['points', 'accountNames', 'startTime', 'endTime'],
    template:
      '<div data-test="trend" :data-start="startTime ?? \'unset\'" :data-end="endTime ?? \'unset\'" />',
  },
  MaterialCompletionChart: { template: '<div data-test="material" />' },
  ContributionPieChart: { template: '<div data-test="pie" />' },
  ElButton: { template: '<button><slot /></button>' },
}

beforeEach(() => {
  mocked.mockReset()
})

afterEach(() => {
  vi.restoreAllMocks()
})

const PROGRESS_WITH_DATA = {
  sheet_id: 1,
  account_totals: [
    { account_id: 1, display_name: 'Alice', placed_qty: 10, broken_qty: 2, net_qty: 8 },
  ],
  breakdown: [],
  material_completion: [
    { registry_id: 'minecraft:stone', item_name: '石头', need_qty: 10, net_qty: 5, completion_pct: 50.0 },
  ],
  timeline: [
    { account_id: 1, total_net: 5, recorded_at: '2026-07-27T00:00:00Z' },
  ],
  construction_started_at: '2026-07-20T00:00:00Z',
  archived_at: null,
}

const PROGRESS_EMPTY = {
  sheet_id: 1,
  account_totals: [],
  breakdown: [],
  material_completion: [],
  timeline: [],
  construction_started_at: null,
  archived_at: null,
}

describe('ConstructionProgress', () => {
  it('mount 时调 getConstructionProgress(sheetId)', async () => {
    mocked.mockResolvedValueOnce(PROGRESS_WITH_DATA)
    mount(ConstructionProgress, { props: { sheetId: 42 }, global: { stubs: globalStubs } })
    await flushPromises()
    expect(mocked).toHaveBeenCalledWith(42)
  })

  it('有数据时不显空态文案', async () => {
    mocked.mockResolvedValueOnce(PROGRESS_WITH_DATA)
    const wrapper = mount(ConstructionProgress, { props: { sheetId: 1 }, global: { stubs: globalStubs } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('暂无施工记录')
    // 默认内容渲染了三图（stub）
    expect(wrapper.find('[data-test="trend"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="material"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="pie"]').exists()).toBe(true)
  })

  it('无数据时显空态文案', async () => {
    mocked.mockResolvedValueOnce(PROGRESS_EMPTY)
    const wrapper = mount(ConstructionProgress, { props: { sheetId: 1 }, global: { stubs: globalStubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('暂无施工记录')
    expect(wrapper.text()).not.toContain('进入施工阶段后')
  })

  it('首载失败应显示错误和重试，只有成功读取空结果才显示暂无记录', async () => {
    mocked.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(PROGRESS_EMPTY)
    const wrapper = mount(ConstructionProgress, { props: { sheetId: 1 }, global: { stubs: globalStubs } })
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain('施工进度加载失败')
    expect(wrapper.text()).not.toContain('暂无施工记录')
    expect(wrapper.get('button').text()).toBe('重试')

    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('暂无施工记录')
    expect(wrapper.text()).not.toContain('施工进度加载失败')
    expect(mocked).toHaveBeenCalledTimes(2)
  })

  it('轮询期间保留图表，失败时提示正在显示上次数据并可重试', async () => {
    mocked.mockResolvedValueOnce(PROGRESS_WITH_DATA)
    const wrapper = mount(ConstructionProgress, { props: { sheetId: 1 }, global: { stubs: globalStubs } })
    await flushPromises()
    let fail_refresh!: (error: Error) => void
    mocked.mockReturnValueOnce(new Promise((_resolve, reject) => { fail_refresh = reject }))
    const refresh = polling.run()
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-test="trend"]').exists()).toBe(true)
    expect(wrapper.get('button').attributes('disabled')).toBeDefined()
    fail_refresh(new Error('offline'))
    await expect(refresh).rejects.toThrow('offline')
    await flushPromises()
    expect(wrapper.find('[data-test="trend"]').exists()).toBe(true)
    expect(wrapper.get('[role="status"]').text()).toContain('正在显示上次加载的施工数据')

    mocked.mockResolvedValueOnce(PROGRESS_WITH_DATA)
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    expect(wrapper.get('button').text()).toBe('刷新')
  })

  it('切换项目时立即发起新读取，忽略晚到的旧项目结果', async () => {
    mocked.mockResolvedValueOnce(PROGRESS_WITH_DATA)
    const wrapper = mount(ConstructionProgress, { props: { sheetId: 1 }, global: { stubs: globalStubs } })
    await flushPromises()
    let finish_old!: (result: typeof PROGRESS_WITH_DATA) => void
    mocked.mockReturnValueOnce(new Promise(resolve => { finish_old = resolve }))
    const old_refresh = polling.run()
    mocked.mockResolvedValueOnce({ ...PROGRESS_EMPTY, sheet_id: 2 })

    await wrapper.setProps({ sheetId: 2 })
    expect(wrapper.find('[data-test="trend"]').exists()).toBe(false)
    await flushPromises()
    expect(mocked.mock.calls).toEqual([[1], [1], [2]])
    expect(wrapper.text()).toContain('暂无施工记录')
    finish_old(PROGRESS_WITH_DATA)
    await old_refresh
    await flushPromises()
    expect(wrapper.text()).toContain('暂无施工记录')
    expect(wrapper.find('[data-test="trend"]').exists()).toBe(false)
  })

  it('具名 slot charts 可覆盖默认三图', async () => {
    mocked.mockResolvedValueOnce(PROGRESS_WITH_DATA)
    const Custom = defineComponent({
      name: 'CustomChart',
      setup() {
        return () => h('div', { class: 'custom-chart' }, '自定义图表')
      },
    })
    const wrapper = mount(ConstructionProgress, {
      props: { sheetId: 1 },
      slots: { charts: Custom },
      global: { stubs: globalStubs },
    })
    await flushPromises()
    expect(wrapper.find('.custom-chart').exists()).toBe(true)
    // 默认三图被覆盖（不存在）
    expect(wrapper.find('[data-test="trend"]').exists()).toBe(false)
  })

  it('透传 start-time / end-time 给 TrendLineChart（constructing: endTime=当前时间）', async () => {
    // 固定系统时间，断言 endTime 取当前时间 ISO
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-07-28T12:00:00.000Z'))
    try {
      mocked.mockResolvedValueOnce(PROGRESS_WITH_DATA)
      const wrapper: VueWrapper = mount(ConstructionProgress, {
        props: { sheetId: 1 },
        global: { stubs: globalStubs },
      })
      await flushPromises()
      const trend = wrapper.find('[data-test="trend"]')
      expect(trend.exists()).toBe(true)
      // startTime 透传 = construction_started_at
      expect(trend.attributes('data-start')).toBe('2026-07-20T00:00:00Z')
      // archived_at 为 null → endTime 回退到当前时间
      expect(trend.attributes('data-end')).toBe('2026-07-28T12:00:00.000Z')
    } finally {
      vi.useRealTimers()
    }
  })

  it('archived 时透传 endTime = archived_at（停在归档时间）', async () => {
    mocked.mockResolvedValueOnce({
      ...PROGRESS_WITH_DATA,
      archived_at: '2026-07-25T00:00:00Z',
    })
    const wrapper: VueWrapper = mount(ConstructionProgress, {
      props: { sheetId: 1 },
      global: { stubs: globalStubs },
    })
    await flushPromises()
    const trend = wrapper.find('[data-test="trend"]')
    expect(trend.attributes('data-start')).toBe('2026-07-20T00:00:00Z')
    expect(trend.attributes('data-end')).toBe('2026-07-25T00:00:00Z')
  })

  it('construction_started_at 为 null 时透传 startTime = unset', async () => {
    mocked.mockResolvedValueOnce({
      ...PROGRESS_WITH_DATA,
      construction_started_at: null,
    })
    const wrapper: VueWrapper = mount(ConstructionProgress, {
      props: { sheetId: 1 },
      global: { stubs: globalStubs },
    })
    await flushPromises()
    const trend = wrapper.find('[data-test="trend"]')
    expect(trend.attributes('data-start')).toBe('unset')
  })
})

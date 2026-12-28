import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import ElementPlus from 'element-plus'
import { listSheets, type SheetSummary } from '../../../api/sheets'
import SheetList from '../SheetList.vue'

vi.mock('../../../api/sheets', () => ({
  listSheets: vi.fn(),
  createSheet: vi.fn(),
}))

const refresh = vi.hoisted(() => ({ run: async () => {} }))
vi.mock('../../../composables/usePolling', () => ({
  usePolling: (callback: () => Promise<void>) => {
    refresh.run = callback
    return { refresh: callback }
  },
}))

const project: SheetSummary = {
  id: 2,
  title: '北部铁路',
  status: 'collecting',
  owner_uuid: 'player',
  owner_name: 'Steve',
  archived_at: null,
  archived_path: null,
  created_at: '2026-12-28T00:00:00Z',
  updated_at: '2026-12-28T00:00:00Z',
}

async function open_projects() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/sheets/:id?', component: SheetList }],
  })
  await router.push('/sheets')
  const view = mount(SheetList, { global: { plugins: [router, ElementPlus] } })
  await flushPromises()
  return view
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(listSheets).mockResolvedValueOnce([project])
})

describe('SheetList', () => {
  it('轮询失败保留本页项目，重试成功后移除提示', async () => {
    const view = await open_projects()
    vi.mocked(listSheets).mockRejectedValueOnce(new Error('offline'))
    await expect(refresh.run()).rejects.toThrow('offline')
    await flushPromises()
    expect(view.get('.project-link').text()).toContain('北部铁路')
    const error = view.get('.project-refresh-error')
    expect(error.text()).toContain('正在显示上次加载的项目')

    vi.mocked(listSheets).mockResolvedValueOnce([{ ...project, title: '北部铁路二期' }])
    await error.get('button').trigger('click')
    await flushPromises()
    expect(view.get('.project-link').text()).toContain('北部铁路二期')
    expect(view.find('.project-refresh-error').exists()).toBe(false)
  })

  it('切到归档后忽略晚到的进行中刷新，切回时可显示进行中旧数据', async () => {
    const view = await open_projects()
    let finish_refresh!: (projects: SheetSummary[]) => void
    vi.mocked(listSheets).mockReturnValueOnce(new Promise(resolve => { finish_refresh = resolve }))
    const refreshing = refresh.run()
    vi.mocked(listSheets).mockResolvedValueOnce([{ ...project, id: 3, title: '已归档试验线', status: 'archived' }])
    await view.get('#tab-archived').trigger('click')
    await flushPromises()
    finish_refresh([{ ...project, title: '晚到结果' }])
    await refreshing
    await flushPromises()
    expect(view.get('.project-link').text()).toContain('已归档试验线')
    expect(view.text()).not.toContain('晚到结果')

    vi.mocked(listSheets).mockRejectedValueOnce(new Error('offline'))
    await view.get('#tab-active').trigger('click')
    await flushPromises()
    expect(view.get('.project-link').text()).toContain('北部铁路')
    expect(view.text()).not.toContain('已归档试验线')
    expect(view.find('.project-refresh-error').exists()).toBe(true)
  })
})

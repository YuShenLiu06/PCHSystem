import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import ElementPlus from 'element-plus'
import { getMyConstruction, joinConstruction, switchConstruction } from '../../../api/construction'
import { getSheet, type RowDetail, type SheetDetail } from '../../../api/sheets'
import { useAuthStore } from '../../../stores/auth'
import SheetEditor from '../SheetEditor.vue'

vi.mock('../../../api/construction', async import_original => ({
  ...await import_original<typeof import('../../../api/construction')>(),
  getMyConstruction: vi.fn(),
  joinConstruction: vi.fn(),
  switchConstruction: vi.fn(),
}))

vi.mock('../../../api/sheets', async import_original => ({
  ...await import_original<typeof import('../../../api/sheets')>(),
  getSheet: vi.fn(),
}))

const polls = vi.hoisted(() => [] as Array<() => Promise<void>>)
vi.mock('../../../composables/usePolling', () => ({
  usePolling: (callback: () => Promise<void>) => {
    polls.push(callback)
    return { refresh: callback }
  },
}))

const stone: RowDetail = {
  id: 1,
  item_name: '深板岩',
  registry_id: 'minecraft:deepslate',
  need_qty: 64,
  mode: 0,
  status: 'open',
  claimant_uuid: null,
  claimant_name: null,
  delivered_qty: 0,
  contributors: [],
  sort_order: 0,
  parent_row_id: null,
  qty_per_unit: null,
  updated_at: '2026-12-28T00:00:00Z',
}
const project: SheetDetail = {
  id: 7,
  title: '北部铁路',
  owner_uuid: 'owner',
  owner_name: 'Alex',
  status: 'constructing',
  archived_path: null,
  archived_at: null,
  created_at: stone.updated_at,
  updated_at: stone.updated_at,
  managers: [],
  viewer_uuids: [],
  rows: [stone],
}
const player = { uuid: 'player', name: 'Steve', role: 'user' }

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  polls.length = 0
  vi.mocked(getSheet).mockResolvedValue(project)
})

async function open_project(path: string, bound = false, narrow = false) {
  vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({
    matches: narrow,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }))
  const pinia = createPinia()
  if (bound) useAuthStore(pinia).player = player
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/sheets/:id?', component: SheetEditor }],
  })
  await router.push(path)
  const view = mount(SheetEditor, {
    global: {
      plugins: [pinia, router, ElementPlus],
      stubs: { ConstructionProgress: { template: '<div data-test="construction-progress" />' } },
    },
  })
  await flushPromises()
  return { view, router }
}

afterEach(() => vi.unstubAllGlobals())

describe('SheetEditor', () => {
  it('首载失败可以重试，刷新失败保留清单且成功后清除提示', async () => {
    vi.mocked(getSheet).mockRejectedValueOnce(new Error('offline'))
    const { view } = await open_project('/sheets/7?tab=materials')
    await view.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(view.text()).toContain('深板岩')
    vi.mocked(getSheet).mockRejectedValueOnce(new Error('offline'))
    await expect(polls[0]!()).rejects.toThrow('offline')
    expect(view.text()).toContain('当前显示上次读取的项目')
    expect(view.text()).toContain('深板岩')
    await polls[0]!()
    expect(view.text()).not.toContain('当前显示上次读取的项目')
  })

  it('施工中默认打开施工进度，材料深链接选中清单', async () => {
    const { view, router } = await open_project('/sheets/7')
    expect(view.get('[aria-selected="true"]').text()).toBe('施工进度')
    await router.push('/sheets/7?tab=materials')
    await flushPromises()
    expect(view.get('[aria-selected="true"]').text()).toBe('材料清单')
  })

  it('阶段刷新进入施工后切换到施工进度', async () => {
    vi.mocked(getSheet).mockResolvedValueOnce({ ...project, status: 'collecting' })
    const { view } = await open_project('/sheets/7')
    expect(view.get('[aria-selected="true"]').text()).toBe('材料清单')
    await polls[0]()
    await flushPromises()
    expect(view.get('[aria-selected="true"]').text()).toBe('施工进度')
  })

  it('材料深链接在阶段刷新进入施工后仍保留清单', async () => {
    vi.mocked(getSheet).mockResolvedValueOnce({ ...project, status: 'collecting' })
    const { view } = await open_project('/sheets/7?tab=materials')
    await polls[0]()
    await flushPromises()
    expect(view.get('[aria-selected="true"]').text()).toBe('材料清单')
    expect(view.get('.material-name').text()).toContain('深板岩')
  })

  it('窄屏无绑定身份仍可查看材料，不读取当前施工，也不显示认领或加入', async () => {
    const { view } = await open_project('/sheets/7?tab=materials', false, true)
    expect(view.get('.compact-materials').text()).toContain('深板岩')
    const button_labels = view.findAll('button').map(button => button.text())
    expect(button_labels).not.toContain('认领')
    expect(button_labels).not.toContain('加入施工')
    expect(getMyConstruction).not.toHaveBeenCalled()
  })

  it('施工状态读失败时隐藏加入和切换，重试成功后再显示对应操作', async () => {
    vi.mocked(getMyConstruction).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({
      active: { sheet_id: 8, sheet_title: '南部铁路', joined_at: null, join_source: 'manual' },
    })
    const { view } = await open_project('/sheets/7?tab=materials', true, true)
    const buttons = () => view.findAll('button')
    expect(buttons().map(button => button.text())).not.toContain('加入施工')
    expect(buttons().map(button => button.text())).not.toContain('切换到此项目')
    const retry = buttons().find(button => button.text() === '重试施工状态')
    expect(retry).toBeDefined()
    await retry!.trigger('click')
    await flushPromises()
    expect(buttons().map(button => button.text())).toContain('切换到此项目')
    expect(getMyConstruction).toHaveBeenCalledTimes(2)
    expect(joinConstruction).not.toHaveBeenCalled()
    expect(switchConstruction).not.toHaveBeenCalled()
  })
})

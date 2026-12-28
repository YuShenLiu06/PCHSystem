import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia } from 'pinia'
import ElementPlus, { ElMessage, ElMessageBox } from 'element-plus'
import type { MyContributions } from '../../api/identity'
import { useAuthStore } from '../../stores/auth'
import Me from '../Me.vue'

const api = vi.hoisted(() => ({
  fetchMe: vi.fn(),
  get_my_contributions: vi.fn(),
  get_project_progress: vi.fn(),
  get_home_pins: vi.fn(),
  save_home_pins: vi.fn(),
  updateMyDisplayName: vi.fn(),
  getMyConstructionSource: vi.fn(),
  getMyReportEvents: vi.fn(),
  getMyConstruction: vi.fn(),
  switchSelfSource: vi.fn(),
  leaveConstruction: vi.fn(),
  listSheets: vi.fn(),
}))
vi.mock('../../api/identity', () => api)
vi.mock('../../api/construction', () => api)
vi.mock('../../api/sheets', () => api)

const confirmed = 'confirm' as Awaited<ReturnType<typeof ElMessageBox.confirm>>
const account = { id: 1, username: 'cloud', display_name: '云', role: 'user', is_temporary: false }
const player = { name: 'Cloud', uuid: 'cloud-id', role: 'user' }
const me = { account, players: [player], active_uuid: player.uuid }
const joined = { active: { sheet_id: 42, sheet_title: '中央塔楼', joined_at: '2026-07-28T10:00:00Z', join_source: 'manual' } }
const empty = { active: { sheet_id: null, sheet_title: null, joined_at: null, join_source: null } }
const source = { active: { source_type: 'mcdr', source_id: 'official', is_default: true }, history: [], dormant_sources: [] }
const accepted = { recorded_at: '2026-07-28T10:00:00Z', sheet_id: 5, sheet_title: '北城门', registry_id: 'minecraft:stone', item_name: '石头', action: 'accepted', reason: '', net_delta: 7 }
const skipped = { ...accepted, sheet_title: null, sheet_id: null, action: 'skipped', reason: '已达材料上限', net_delta: 3 }
const daily = Array.from({ length: 14 }, (_, n) => ({
  day: '2026-07-' + (15 + n),
  net_blocks: n === 13 ? 7 : n === 12 ? -3 : 0,
  activity_count: n === 13 ? 2 : n === 12 ? 1 : 0,
}))
const summary: MyContributions = {
  daily,
  materials: [],
  activity: [{ day: '2026-07-28', kind: 'construction', sheet_id: 5, sheet_title: '北城门' }],
}
const stations = Array.from({ length: 7 }, (_, index) => ({
  id: index + 1,
  title: '车站' + index,
  status: 'collecting',
  owner_name: '云',
  created_at: '2026-12-0' + (index + 1),
}))

function day_cell(page: VueWrapper, day: number) {
  return page.get<HTMLButtonElement>(`button.cell[aria-label^="2026年7月${day}日，"]`)
}

function project_titles(page: VueWrapper): string[] {
  return page.findAll('.projects a.project strong').map(project => project.text())
}

async function open(settings = false) {
  const pinia = createPinia()
  useAuthStore(pinia).set({ access_token: 'access', refresh_token: 'refresh' }, player, account)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/:pathMatch(.*)*', component: Me }],
  })
  await router.push(settings ? '/me?panel=account' : '/me')
  const wrapper = mount(Me, { attachTo: document.body, global: { plugins: [pinia, router, ElementPlus] } })
  await flushPromises()
  return wrapper
}

async function click(wrapper: VueWrapper, label: string) {
  const btn = wrapper.findAll('button').find(b => b.text() === label)
  expect(btn, label).toBeDefined()
  await btn!.trigger('click')
  await flushPromises()
}

async function view_details(page: VueWrapper) {
  await page.get('a[href="/me?panel=contributions"]').trigger('click')
  await flushPromises()
  expect(page.get('h1').text()).toBe('贡献明细')
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  api.fetchMe.mockResolvedValue(me)
  api.getMyConstruction.mockResolvedValue(joined)
  api.getMyConstructionSource.mockResolvedValue(source)
  api.getMyReportEvents.mockResolvedValue([])
  api.get_my_contributions.mockResolvedValue(summary)
  api.get_project_progress.mockResolvedValue([])
  api.get_home_pins.mockResolvedValue([])
  api.listSheets.mockResolvedValue([])
  vi.spyOn(ElMessage, 'success').mockImplementation(vi.fn())
  vi.spyOn(ElMessage, 'error').mockImplementation(vi.fn())
})
afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('玩家首页', () => {
  it('托管账号能看项目和绑定入口，不请求玩家接口', async () => {
    api.fetchMe.mockResolvedValueOnce({ account, players: [], active_uuid: null })
    const page = await open()
    expect(page.get('a[href="/bind/confirm"]').text()).toBe('绑定游戏身份')
    expect(page.text()).toContain('服务器新项目')
    expect(page.text()).not.toContain('当前施工项目')
    expect(api.getMyConstructionSource).not.toHaveBeenCalled()
    expect(api.getMyReportEvents).not.toHaveBeenCalled()
    expect(api.getMyConstruction).not.toHaveBeenCalled()
    expect(api.get_my_contributions).not.toHaveBeenCalled()
  })

  it('账号已有玩家但尚未激活时，仍可读账号贡献，不调用依赖活跃 UUID 的端点', async () => {
    api.fetchMe.mockResolvedValueOnce({ ...me, active_uuid: null })
    const page = await open()
    expect(page.text()).toContain('重新登录')
    expect(page.text()).toContain('我的贡献')
    expect(api.getMyReportEvents).not.toHaveBeenCalled()
    expect(api.getMyConstruction).not.toHaveBeenCalled()
  })

  it('临时账号有注册和挂接路径', async () => {
    api.fetchMe.mockResolvedValueOnce({ ...me, account: { ...account, is_temporary: true } })
    const page = await open()
    expect(page.get('a[href="/register"]').text()).toBe('注册永久账号')
    expect(page.get('a[href="/bind/claim"]').text()).toBe('绑定已有账号')
  })

  it('按创建时间展示最新四个活跃项目，直接链接项目详情', async () => {
    api.listSheets.mockResolvedValueOnce(stations)
    const page = await open()
    expect(api.listSheets).toHaveBeenCalledWith({ status: 'active' })
    const links = page.get('[aria-labelledby="recent-title"]').findAll('.projects a.project')
    expect(links).toHaveLength(4)
    expect(links[0]?.attributes('href')).toBe('/sheets/7')
    expect(links[3]?.text()).toContain('车站3')
  })

  it('依 active_uuid 选皮肤，服务不可用时保留游戏名，非标准名称不向外传', async () => {
    api.fetchMe.mockResolvedValueOnce({ ...me, players: [{ uuid: 'other', name: 'Other' }, player] })
    const page = await open()
    const portrait = page.get('header img')
    expect(portrait.attributes('src')).toContain('/head/Cloud/')
    expect(portrait.attributes('referrerpolicy')).toBe('no-referrer')
    await portrait.trigger('error')
    expect(page.get('header').text()).toContain('Cloud')
    api.fetchMe.mockResolvedValueOnce({ ...me, players: [{ ...player, name: '匿名/玩家' }] })
    expect((await open()).find('header img').exists()).toBe(false)
  })

  it('账号读取失败允许重试，玩家数据等身份确认后才加载', async () => {
    api.fetchMe.mockRejectedValueOnce(new Error())
    const page = await open()
    expect(page.text()).toContain('账号信息加载失败')
    expect(api.getMyReportEvents).not.toHaveBeenCalled()
    await click(page, '重新加载')
    expect(page.text()).toContain('中央塔楼')
  })
})

describe('贡献日历与最近活动', () => {
  const materials_on_27: MyContributions = {
    ...summary,
    activity: [{ day: '2026-07-27', kind: 'materials', sheet_id: 12, sheet_title: '高架桥' }],
  }

  it('选择日期只读取当天活动，返回后恢复最近活动', async () => {
    const page = await open()
    expect(page.get('#activity-title').text()).toBe('最近活动')
    expect(page.get('.activity a').text()).toBe('北城门')
    api.get_my_contributions.mockResolvedValueOnce(materials_on_27)

    await day_cell(page, 27).trigger('click')
    await flushPromises()
    expect(day_cell(page, 27).attributes('aria-pressed')).toBe('true')
    expect(api.get_my_contributions.mock.calls).toEqual([[], ['2026-07-27']])
    expect(page.get('#activity-title').text()).toBe('7月27日的活动')
    expect(page.get('.activity a').text()).toBe('高架桥')
    expect(page.get('.activity a').attributes('href')).toBe('/sheets/12?tab=materials')

    await click(page, '返回最近活动')
    expect(day_cell(page, 27).attributes('aria-pressed')).toBe('false')
    expect(page.get('#activity-title').text()).toBe('最近活动')
    expect(page.get('.activity a').text()).toBe('北城门')
    expect(api.get_my_contributions).toHaveBeenCalledTimes(2)
  })

  it('通过方向键查看相邻日期，按 Escape 清除日期筛选', async () => {
    const page = await open()
    const last = day_cell(page, 28)
    expect(last.attributes('tabindex')).toBe('0')
    last.element.focus()
    await last.trigger('keydown', { key: 'ArrowUp' })
    const previous = day_cell(page, 27)
    expect(document.activeElement).toBe(previous.element)
    await previous.trigger('keydown', { key: 'ArrowLeft' })
    const previous_week = day_cell(page, 20)
    expect(document.activeElement).toBe(previous_week.element)
    expect(page.get('.caption').text()).toContain('2026年7月20日')
    expect(api.get_my_contributions).toHaveBeenCalledTimes(1)

    api.get_my_contributions.mockResolvedValueOnce({ ...summary, activity: [] })
    await previous_week.trigger('click')
    await flushPromises()
    expect(previous_week.attributes('aria-pressed')).toBe('true')
    await previous_week.trigger('keydown', { key: 'Escape' })
    expect(previous_week.attributes('aria-pressed')).toBe('false')
    expect(page.get('#activity-title').text()).toBe('最近活动')
  })

  it('同一天同一项目合并显示多种活动，不重复报项目名', async () => {
    api.get_my_contributions.mockResolvedValueOnce({ ...summary, activity: [
      ...summary.activity,
      { day: '2026-07-28', kind: 'materials', sheet_id: 5, sheet_title: '北城门' },
      { day: '2026-07-27', kind: 'construction', sheet_id: 5, sheet_title: '北城门' },
    ] })
    const page = await open()
    expect(page.findAll('.activity li')).toHaveLength(2)
    expect(page.get('.activity li').text()).toContain('参与施工、交付材料')
  })

  it('更换日期后忽略晚到的上一次读取', async () => {
    const page = await open()
    let finish_previous!: (result: MyContributions) => void
    api.get_my_contributions
      .mockReturnValueOnce(new Promise<MyContributions>(resolve => { finish_previous = resolve }))
      .mockResolvedValueOnce({ ...summary, activity: [
        { day: '2026-07-26', kind: 'joined', sheet_id: 7, sheet_title: '南站' },
      ] })
    await day_cell(page, 27).trigger('click')
    expect(page.get('.activity [role="status"]').text()).toContain('正在读取')
    await day_cell(page, 26).trigger('click')
    await flushPromises()
    expect(page.get('.activity a').text()).toBe('南站')

    finish_previous(materials_on_27)
    await flushPromises()
    expect(page.get('#activity-title').text()).toBe('7月26日的活动')
    expect(page.get('.activity a').text()).toBe('南站')
  })

  it('当天活动读取失败只重试所选日期，成功后恢复活动列表', async () => {
    const page = await open()
    api.get_my_contributions.mockRejectedValueOnce(new Error()).mockResolvedValueOnce(materials_on_27)
    await day_cell(page, 27).trigger('click')
    await flushPromises()
    expect(page.get('.activity [role="alert"]').text()).toContain('当天活动加载失败')
    expect(page.get('.activity').text()).not.toContain('这天暂无活动记录')
    await click(page, '重新加载')
    expect(api.get_my_contributions.mock.calls).toEqual([[], ['2026-07-27'], ['2026-07-27']])
    expect(page.get('.activity a').text()).toBe('高架桥')
  })
})

describe('首页项目置顶', () => {
  it('按保存顺序展示可用置顶，切换新项目后可回到置顶', async () => {
    api.listSheets.mockResolvedValueOnce(stations)
    api.get_home_pins.mockResolvedValueOnce([2, 101, 1])
    const page = await open()
    expect(page.get('#recent-title').text()).toBe('置顶项目')
    expect(project_titles(page)).toEqual(['车站1', '车站0'])
    await click(page, '服务器新项目')
    expect(project_titles(page)).toEqual(['车站6', '车站5', '车站4', '车站3'])
    await click(page, '置顶项目')
    expect(project_titles(page)).toEqual(['车站1', '车站0'])
  })

  it('只批量读取可见项目的阶段进度，区分缺少目标、未开工和不足百分之一', async () => {
    api.listSheets.mockResolvedValueOnce(stations)
    api.get_project_progress.mockResolvedValueOnce([
      { sheet_id: 7, status: 'constructing', completed: 29, required: 100 },
      { sheet_id: 6, status: 'collecting', completed: 0, required: 0 },
      { sheet_id: 5, status: 'collecting', completed: 0, required: 100 },
      { sheet_id: 4, status: 'constructing', completed: 1, required: 4096 },
    ])
    const page = await open()
    expect(api.get_project_progress.mock.calls).toEqual([[[7, 6, 5, 4]]])
    const cards = page.findAll('a.project')
    expect(cards[0]!.text()).toContain('29%')
    expect(cards[0]!.get('progress').attributes('aria-label')).toBe('方块施工进度')
    expect(cards[1]!.text()).toContain('未设目标')
    expect(cards[1]!.find('progress').exists()).toBe(false)
    expect(cards[2]!.text()).toContain('0%')
    expect(cards[3]!.text()).toContain('<1%')
  })

  it('进度加载失败仍保留项目入口，可重试恢复真实数值', async () => {
    api.listSheets.mockResolvedValueOnce(stations)
    api.get_project_progress.mockRejectedValueOnce(new Error()).mockResolvedValueOnce([
      { sheet_id: 7, status: 'collecting', completed: 60, required: 90 },
    ])
    const page = await open()
    expect(page.get('a.project').attributes('href')).toBe('/sheets/7')
    expect(page.text()).toContain('项目进度未更新')
    await click(page, '重试')
    expect(page.get('a.project').text()).toContain('66%')
    expect(page.text()).not.toContain('项目进度未更新')
  })

  it('置顶编辑可选择与排序，保存失败保留草稿供重试', async () => {
    api.listSheets.mockResolvedValueOnce(stations)
    api.get_home_pins.mockResolvedValueOnce([2])
    api.save_home_pins.mockRejectedValueOnce(new Error()).mockResolvedValueOnce([1, 2])
    const page = await open()
    await click(page, '自定义置顶')
    await page.get('button[aria-label="置顶车站0"]').trigger('click')
    await page.get('button[aria-label="上移车站0"]').trigger('click')
    await click(page, '保存置顶')
    expect(page.get('.pin-editor [role="alert"]').text()).toContain('请重试')
    expect(project_titles(page)).toEqual(['车站1'])
    await click(page, '保存置顶')
    expect(api.save_home_pins.mock.calls).toEqual([[[1, 2]], [[1, 2]]])
    expect(project_titles(page)).toEqual(['车站0', '车站1'])
  })

  it('清空并保存置顶后恢复显示服务器新项目', async () => {
    api.listSheets.mockResolvedValueOnce(stations)
    api.get_home_pins.mockResolvedValueOnce([2])
    api.save_home_pins.mockResolvedValueOnce([])
    const page = await open()
    await click(page, '自定义置顶')
    await click(page, '全部取消置顶')
    await click(page, '保存置顶')
    expect(api.save_home_pins).toHaveBeenCalledWith([])
    expect(page.get('#recent-title').text()).toBe('服务器新项目')
    expect(project_titles(page)).toEqual(['车站6', '车站5', '车站4', '车站3'])
  })

  it('置顶读取失败时仍展示新项目，重试成功后恢复置顶', async () => {
    api.listSheets.mockResolvedValueOnce(stations)
    api.get_home_pins.mockRejectedValueOnce(new Error()).mockResolvedValueOnce([2])
    const page = await open()
    expect(page.get('[aria-labelledby="recent-title"] [role="alert"]').text()).toContain('置顶项目读取失败')
    expect(project_titles(page)).toEqual(['车站6', '车站5', '车站4', '车站3'])
    await click(page, '重试')
    expect(page.get('#recent-title').text()).toBe('置顶项目')
    expect(project_titles(page)).toEqual(['车站1'])
  })
})

describe('项目与贡献', () => {
  it('未加入时引导浏览项目', async () => {
    api.getMyConstruction.mockResolvedValueOnce(empty)
    const page = await open()
    expect(page.get('a.open').attributes('href')).toBe('/sheets')
    expect(page.text()).not.toContain('退出施工')
  })

  it('当前项目显示入口、加入日期与手动或自动来源', async () => {
    const page = await open()
    expect(page.get('a.open').attributes('href')).toBe('/sheets/42')
    expect(page.text()).toMatch(/7\/28\s*手动加入/)
    api.getMyConstruction.mockResolvedValueOnce({ active: { ...joined.active, join_source: 'auto' } })
    expect((await open()).text()).toContain('自动加入')
  })

  it('确认后退出并更新状态', async () => {
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue(confirmed)
    api.leaveConstruction.mockResolvedValueOnce(empty)
    const page = await open()
    await click(page, '退出施工')
    expect(ElMessageBox.confirm).toHaveBeenCalledWith(
      expect.stringContaining('已有贡献会保留'),
      '退出“中央塔楼”的施工？',
      expect.objectContaining({ autofocus: false, confirmButtonType: 'danger', confirmButtonText: '退出施工' }),
    )
    expect(api.leaveConstruction).toHaveBeenCalledTimes(1)
    expect(page.text()).toContain('尚未加入施工')
    expect(ElMessage.success).toHaveBeenCalledWith('已退出施工项目')
  })

  it('确认前已切换项目时终止退出，改为显示最新状态', async () => {
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue(confirmed)
    vi.spyOn(ElMessage, 'info').mockImplementation(vi.fn())
    const page = await open()
    api.getMyConstruction.mockResolvedValueOnce({ active: { ...joined.active, sheet_id: 52, sheet_title: '港口' } })
    await click(page, '退出施工')
    expect(api.leaveConstruction).not.toHaveBeenCalled()
    expect(page.text()).toContain('港口')
  })

  it('取消不提交，退出失败保留当前项目', async () => {
    vi.spyOn(ElMessageBox, 'confirm').mockRejectedValueOnce('cancel').mockResolvedValueOnce(confirmed)
    const page = await open()
    await click(page, '退出施工')
    expect(api.leaveConstruction).not.toHaveBeenCalled()
    api.leaveConstruction.mockRejectedValueOnce({ response: { data: { detail: '服务器错误' } } })
    await click(page, '退出施工')
    expect(ElMessage.error).toHaveBeenCalledWith('服务器错误')
    expect(page.text()).toContain('中央塔楼')
  })

  it('保留负数，中文名用于最近施工，历史可核对注册名与未计入原因', async () => {
    api.getMyReportEvents.mockResolvedValueOnce([skipped, accepted, { ...accepted, net_delta: -3 }])
    const page = await open()
    expect(page.text()).not.toContain('+7 方块')
    expect(api.getMyReportEvents).not.toHaveBeenCalled()
    expect(page.get('.caption').text()).toContain('过去一年活跃 2 天')
    await view_details(page)
    expect(page.text()).toContain('石头')
    expect(page.text()).toContain('+7 方块')
    expect(page.text()).toContain('-3 方块')
    expect(page.text()).not.toContain('已达材料上限')
    await click(page, '上报历史')
    expect(page.text()).toContain('minecraft:stone')
    expect(page.text()).toContain('未归因')
    expect(page.text()).toContain('已达材料上限')
    expect(page.text()).toContain('尝试 3')
  })

  it('未计入且增量为 0 时不展示尝试量', async () => {
    api.getMyReportEvents.mockResolvedValueOnce([{ ...skipped, net_delta: 0 }])
    const page = await open()
    await view_details(page)
    await click(page, '上报历史')
    expect(page.text()).not.toContain('尝试')
    expect(page.text()).toContain('已达材料上限')
  })

  it('显示累计材料交付、盒组换算与项目入口', async () => {
    api.get_my_contributions.mockResolvedValueOnce({ ...summary, materials: [
      { sheet_id: 12, sheet_title: '高架桥', item_name: '石砖', quantity: 1793, row_updated_at: '2026-12-14' },
    ] })
    const page = await open()
    await view_details(page)
    await click(page, '材料交付')
    expect(page.text()).toContain('1,793 个')
    expect(page.text()).toContain('1盒1组1')
    expect(page.get('a[href="/sheets/12?tab=materials"]').text()).toBe('高架桥')
    expect(page.text()).toContain('清单行更新时间')
  })

  it('只有未标时间的材料贡献时展示交付概括，明细直达交付记录', async () => {
    api.get_my_contributions.mockResolvedValueOnce({
      daily: daily.map(day => ({ ...day, net_blocks: 0, activity_count: 0 })),
      activity: [],
      materials: [{ sheet_id: 12, sheet_title: '石桥', item_name: '石砖', quantity: 86 }],
    })
    const page = await open()
    expect(page.get('.activity a').text()).toBe('石桥')
    expect(page.get('.activity').text()).toContain('交付过材料')
    expect(page.get('.activity').find('time').exists()).toBe(false)
    expect(page.text()).not.toContain('86 个')
    await page.get('a[href*="panel=contributions"]').trigger('click')
    await flushPromises()
    expect(page.get('button[aria-pressed="true"]').text()).toBe('材料交付')
    expect(page.text()).toContain('86 个')
  })

  it('施工、上报、项目列表和汇总各自失败重试，不伪造空数据', async () => {
    for (const fn of [api.getMyConstruction, api.getMyReportEvents, api.get_my_contributions, api.listSheets]) {
      fn.mockRejectedValueOnce(new Error())
    }
    const page = await open()
    expect(page.text()).not.toContain('暂无施工上报记录')
    expect(page.text()).not.toContain('尚未加入')
    const errors = page.findAll('[role="alert"]')
    expect(errors).toHaveLength(3)
    await errors[0]!.get('button').trigger('click')
    await flushPromises()
    expect(page.text()).toContain('中央塔楼')
    expect(api.getMyReportEvents).not.toHaveBeenCalled()
    for (const error of errors.slice(1)) await error.get('button').trigger('click')
    await flushPromises()
    expect(page.findAll('[role="alert"]')).toHaveLength(0)
    await view_details(page)
    expect(page.text()).toContain('上报历史加载失败')
    await click(page, '重新加载')
    expect(page.text()).toContain('暂无施工上报记录')
    expect(api.fetchMe).toHaveBeenCalledTimes(1)
  })

  it('刷新失败保留上次的记录', async () => {
    api.getMyReportEvents.mockResolvedValueOnce([accepted]).mockRejectedValueOnce(new Error())
    const page = await open()
    await view_details(page)
    await click(page, '刷新')
    expect(page.text()).toContain('上报历史未更新')
    expect(page.text()).toContain('北城门')
  })
})

describe('账号与身份', () => {
  it('游戏身份有明确的 UUID 展开与复制入口，修改昵称同步到导航', async () => {
    api.fetchMe.mockResolvedValueOnce({ ...me, players: [{ uuid: 'other', name: 'Other' }, player] })
    const page = await open(true)
    const items = page.findAll('li')
    expect(items[0]?.text()).not.toContain('当前身份')
    expect(items[1]?.text()).toContain('当前身份')
    expect(items[1]?.get('details code').text()).toBe(player.uuid)
    expect(items[1]?.get('button').attributes('aria-label')).toContain(player.name)
    expect(page.get('a[href="/bind/confirm"]').text()).toBe('绑定新身份')
    api.updateMyDisplayName.mockResolvedValueOnce({ account: { ...account, display_name: '新昵称' } })
    await click(page, '修改昵称')
    await page.get('#nickname').setValue('新昵称')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(page.text()).toContain('新昵称')
    expect(useAuthStore().account?.display_name).toBe('新昵称')
  })

  it('上报源失败独立重试，选择有记录的客户端时只提交该模组标识', async () => {
    api.getMyConstructionSource.mockRejectedValueOnce(new Error()).mockResolvedValueOnce({
      ...source, dormant_sources: [{ source_id: 'client-7', last_active_at: '2026-12-28T12:00:00Z' }],
    })
    const page = await open(true)
    expect(page.text()).toContain('施工上报源加载失败')
    await click(page, '重新加载')
    expect(page.text()).toContain('官方方块追踪器')
    await page.get('input[value="local"]').setValue()
    await page.get('input[value="client-7"]').setValue()
    expect(page.get<HTMLInputElement>('input[value="client-7"]').element.checked).toBe(true)
    await click(page, '切换上报源')
    expect(api.switchSelfSource).toHaveBeenCalledWith({ mode: 'local', source_id: 'client-7' })
  })
})

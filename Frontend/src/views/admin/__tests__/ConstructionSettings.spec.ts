import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  getConstructionSettings, listServerModSources, switchServerSource, updateConstructionSettings,
} from '../../../api/construction'
import { confirmAction } from '../../../composables/useConfirm'
import ConstructionSettings from '../ConstructionSettings.vue'

vi.mock('../../../api/construction', () => ({
  getConstructionSettings: vi.fn(), listServerModSources: vi.fn(), switchServerSource: vi.fn(),
  updateConstructionSettings: vi.fn(),
}))
vi.mock('../../../composables/useConfirm', () => ({ confirmAction: vi.fn() }))

const initialSettings = {
  allow_client_mods: true, official_tracker_enabled: true, allow_server_mods: true,
  report_interval_seconds: 30, anti_cheat_threshold: null,
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(getConstructionSettings).mockResolvedValue(initialSettings)
  vi.mocked(listServerModSources).mockResolvedValue([])
})

describe('施工管理', () => {
  it('修改间隔后切换客户端上报，仍保留待保存的间隔', async () => {
    const wrapper = mount(ConstructionSettings, { global: { plugins: [ElementPlus] } })
    await flushPromises()
    const interval = wrapper.get('.interval input')
    await interval.setValue('55')
    await interval.trigger('change')
    vi.mocked(updateConstructionSettings).mockResolvedValueOnce({ ...initialSettings, allow_client_mods: false })
    await wrapper.get('#client-mods').trigger('click')
    await flushPromises()
    expect(updateConstructionSettings).toHaveBeenCalledWith({ allow_client_mods: false })
    expect((interval.element as HTMLInputElement).value).toBe('55')

    vi.mocked(updateConstructionSettings).mockResolvedValueOnce({
      ...initialSettings, allow_client_mods: false, report_interval_seconds: 55,
    })
    await wrapper.get('.interval').trigger('submit')
    await flushPromises()
    expect(updateConstructionSettings).toHaveBeenLastCalledWith({ report_interval_seconds: 55 })
    expect(wrapper.get('.interval button[type="submit"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('核对时取消，保留切换表单且不提交，确认后提交原接口字段', async () => {
    const wrapper = mount(ConstructionSettings, { global: { plugins: [ElementPlus] } })
    await flushPromises()
    const sources = wrapper.get('[aria-labelledby="server-sources"]')
    await sources.findAll('button').find(button => button.text() === '切换玩家上报源')!.trigger('click')
    await flushPromises()
    const dialog = wrapper.get('[role="dialog"][aria-label="切换玩家上报源"]')
    const form = dialog.get('form')
    const uuid = 'cff7678b-30a4-419f-9125-842256632971'
    await form.get('input[type="text"]').setValue(uuid)
    vi.mocked(confirmAction).mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    await form.trigger('submit')
    await flushPromises()
    expect(confirmAction).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringContaining(uuid) }))
    expect(switchServerSource).not.toHaveBeenCalled()
    expect((form.get('input[type="text"]').element as HTMLInputElement).value).toBe(uuid)

    await form.trigger('submit')
    await flushPromises()
    expect(switchServerSource).toHaveBeenCalledOnce()
    expect(switchServerSource).toHaveBeenCalledWith({ player_uuid: uuid, source_type: 'mcdr', source_id: null })
    wrapper.unmount()
  })
})

import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElUpload } from 'element-plus'
import { describe, expect, it, vi } from 'vitest'
import { previewBatch, type BatchParsedPreview } from '../../../api/parsing'
import { createSheetFromItems } from '../../../api/sheets'
import BatchImport from '../BatchImport.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('../../../api/parsing', () => ({ previewBatch: vi.fn() }))
vi.mock('../../../api/sheets', () => ({ createSheetFromItems: vi.fn() }))

const preview: BatchParsedPreview = { files: [{
  filename: '站台.nbt', kind: 'nbt', status: 'ok', error: null,
  preview: {
    meta: { filename: '站台.nbt', region_count: 1, total_blocks: 8, total_volume: 8 },
    blocks: [{ item_id: 'minecraft:stone', item_name: '石头', count: 8 }],
    container_items: [], untranslated: [],
  },
}] }

function setup() {
  const wrapper = mount(BatchImport, { global: { plugins: [ElementPlus] } })
  const file = (name: string, uid: number) => ({ name, uid, raw: Object.assign(new File([''], name), { uid }) })
  const a = file('站台.nbt', 1)
  const b = file('仓库.litematic', 2)
  async function select(files: typeof a[]) {
    wrapper.getComponent(ElUpload).vm.$emit('update:fileList', files)
    await flushPromises()
  }
  return { wrapper, a, b, select }
}

describe('投影文件与清单同步', () => {
  it('移除的文件不上传，重新选择后禁止用旧结果创建项目', async () => {
    vi.mocked(previewBatch).mockResolvedValueOnce(preview)
    const { wrapper, a, b, select } = setup()
    expect(wrapper.find('.parse-actions').exists()).toBe(false)
    await select([a, b])
    await wrapper.get('button[aria-label="移除文件 仓库.litematic"]').trigger('click')
    await flushPromises()
    await wrapper.get('.parse-actions button').trigger('click')
    await flushPromises()
    expect(previewBatch).toHaveBeenCalledWith([a.raw])
    await wrapper.get('.create-project input').setValue('北站')
    expect(wrapper.get('.create-project button').attributes('disabled')).toBeUndefined()
    await select([a, b])
    expect(wrapper.text()).toContain('文件已变化')
    expect(wrapper.find('.create-project').exists()).toBe(false)
    wrapper.unmount()
  })

  it('请求尚未返回就换文件时丢弃旧预览', async () => {
    let finish!: (result: BatchParsedPreview) => void
    const pending = new Promise<BatchParsedPreview>(resolve => { finish = resolve })
    vi.mocked(previewBatch).mockReturnValueOnce(pending)
    const { wrapper, a, b, select } = setup()
    await select([a])
    await wrapper.get('.parse-actions button').trigger('click')
    await select([b])
    finish(preview)
    await flushPromises()
    expect(wrapper.text()).toContain('文件已变化')
    expect(wrapper.text()).not.toContain('合并材料清单')
    wrapper.unmount()
  })

  it('一处修改份数和单份数量，按合并结果创建项目', async () => {
    vi.mocked(previewBatch).mockResolvedValueOnce(preview)
    vi.mocked(createSheetFromItems).mockRejectedValueOnce(new Error('offline'))
    const { wrapper, a, select } = setup()
    await select([a])
    await wrapper.get('.parse-actions button').trigger('click')
    await flushPromises()
    await wrapper.get('input[aria-label="站台.nbt 建造份数"]').setValue('3')
    await wrapper.get('input[aria-label="站台.nbt 建造份数"]').trigger('change')
    const details = wrapper.get('details')
    expect(details.attributes('open')).toBeUndefined()
    const quantity = details.get('input[aria-label="站台.nbt 方块 石头 数量"]')
    await quantity.setValue('5')
    await quantity.trigger('change')
    await wrapper.get('.create-project input').setValue(' 北站 ')
    await wrapper.get('.create-project').trigger('submit')
    await flushPromises()
    expect(createSheetFromItems).toHaveBeenCalledWith({
      title: '北站', items: [{ item_name: '石头', registry_id: 'minecraft:stone', need_qty: 15, mode: 0, sort_order: 0 }],
    })
    expect(wrapper.get('[role="alert"]').text()).toBe('创建失败，请重试。')
    wrapper.unmount()
  })
})

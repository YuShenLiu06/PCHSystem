import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElUpload } from 'element-plus'
import { describe, expect, it, vi } from 'vitest'
import { previewBatch, type BatchParsedPreview } from '../../../api/parsing'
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
    await wrapper.get('input').setValue('北站')
    await select([a, b])
    await wrapper.get('button[aria-label="移除文件 仓库.litematic"]').trigger('click')
    await flushPromises()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(previewBatch).toHaveBeenCalledWith([a.raw])
    expect(wrapper.get('.el-card__footer button').attributes('disabled')).toBeUndefined()
    await select([a, b])
    expect(wrapper.text()).toContain('文件已变化')
    expect(wrapper.text()).not.toContain('用这份清单创建项目')
    wrapper.unmount()
  })

  it('请求尚未返回就换文件时丢弃旧预览', async () => {
    let finish!: (result: BatchParsedPreview) => void
    const pending = new Promise<BatchParsedPreview>(resolve => { finish = resolve })
    vi.mocked(previewBatch).mockReturnValueOnce(pending)
    const { wrapper, a, b, select } = setup()
    await select([a])
    await wrapper.get('button').trigger('click')
    await select([b])
    finish(preview)
    await flushPromises()
    expect(wrapper.text()).toContain('文件已变化')
    expect(wrapper.text()).not.toContain('合并材料清单')
    wrapper.unmount()
  })
})

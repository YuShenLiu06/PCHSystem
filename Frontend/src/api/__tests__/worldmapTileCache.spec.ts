import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  httpGet: vi.fn(),
}))

vi.mock('../../utils/http', () => ({
  http: { get: mocks.httpGet },
}))

import { fetchTileBlob } from '../worldmap'

describe('worldmap fetchTileBlob · Cache Storage 持久化缓存', () => {
  const store = new Map<string, Blob>()

  beforeEach(() => {
    mocks.httpGet.mockReset()
    store.clear()
    // jsdom 的 Blob 与 Node undici Response 跨 realm，用轻量 Response 桩保留原始 Blob
    vi.stubGlobal(
      'Response',
      class FakeResponse {
        private readonly body: Blob
        constructor(body: Blob) {
          this.body = body
        }
        async blob(): Promise<Blob> {
          return this.body
        }
      },
    )
    vi.stubGlobal('caches', {
      open: vi.fn(async () => ({
        match: vi.fn(async (url: string) => {
          const hit = store.get(url)
          if (!hit) return undefined
          return { blob: async () => hit }
        }),
        put: vi.fn(async (url: string, resp: { blob: () => Promise<Blob> }) => {
          store.set(url, await resp.blob())
        }),
      })),
    })
  })

  it('带 contentHash 首次拉网络并写入缓存，二次直接命中缓存零网络请求', async () => {
    const fakeBlob = new Blob(['png-v1'], { type: 'image/png' })
    mocks.httpGet.mockResolvedValueOnce({ data: fakeBlob })

    const b1 = await fetchTileBlob('minecraft:the_end', 0, 1, -2, undefined, 'hash111122223333')
    expect(b1).toBe(fakeBlob)
    expect(mocks.httpGet).toHaveBeenCalledTimes(1)

    const b2 = await fetchTileBlob('minecraft:the_end', 0, 1, -2, undefined, 'hash111122223333')
    expect(await b2.text()).toBe('png-v1')
    expect(mocks.httpGet).toHaveBeenCalledTimes(1)
  })

  it('contentHash 变更时重新走网络拉取新版并写入缓存', async () => {
    mocks.httpGet
      .mockResolvedValueOnce({ data: new Blob(['v1'], { type: 'image/png' }) })
      .mockResolvedValueOnce({ data: new Blob(['v2'], { type: 'image/png' }) })

    await fetchTileBlob('minecraft:overworld', 0, 0, 0, undefined, 'aaaa1111bbbb2222')
    const updated = await fetchTileBlob('minecraft:overworld', 0, 0, 0, undefined, 'cccc3333dddd4444')
    expect(await updated.text()).toBe('v2')
    expect(mocks.httpGet).toHaveBeenCalledTimes(2)
  })

  it('无 Cache Storage API 时安全降级直连网络', async () => {
    vi.stubGlobal('caches', undefined)
    mocks.httpGet.mockResolvedValueOnce({ data: new Blob(['fallback'], { type: 'image/png' }) })
    const res = await fetchTileBlob('minecraft:overworld', 0, 0, 0, undefined, 'hash-fallback')
    expect(await res.text()).toBe('fallback')
    expect(mocks.httpGet).toHaveBeenCalledTimes(1)
  })
})

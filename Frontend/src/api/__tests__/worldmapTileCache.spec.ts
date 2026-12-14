import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  httpGet: vi.fn(),
}))

vi.mock('../../utils/http', () => ({
  http: { get: mocks.httpGet },
}))

import { evictTileCache, fetchTileBlob } from '../worldmap'

describe('worldmap fetchTileBlob · Cache Storage 持久化缓存', () => {
  const store = new Map<string, Blob>()

  beforeEach(() => {
    mocks.httpGet.mockReset()
    store.clear()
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
        delete: vi.fn(async (req: string | { url: string }) => {
          const key = typeof req === 'string' ? req : req.url
          return store.delete(key)
        }),
        keys: vi.fn(async () => Array.from(store.keys()).map((url) => ({ url }))),
      })),
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('带 contentHash 首次拉网络并写入缓存，二次直接命中缓存零网络请求', async () => {
    const fakeBlob = new Blob(['png-v1'], { type: 'image/png' })
    mocks.httpGet.mockResolvedValueOnce({
      data: fakeBlob,
      headers: { etag: '"hash111122223333"', 'cache-control': 'private, max-age=31536000, immutable' },
    })

    const b1 = await fetchTileBlob('minecraft:the_end', 0, 1, -2, undefined, 'hash111122223333')
    expect(b1).toBe(fakeBlob)
    expect(mocks.httpGet).toHaveBeenCalledTimes(1)

    const b2 = await fetchTileBlob('minecraft:the_end', 0, 1, -2, undefined, 'hash111122223333')
    expect(await b2.text()).toBe('png-v1')
    expect(mocks.httpGet).toHaveBeenCalledTimes(1)
  })

  it('contentHash 变更时重新走网络拉取新版并清理旧哈希缓存', async () => {
    mocks.httpGet
      .mockResolvedValueOnce({ data: new Blob(['v1'], { type: 'image/png' }) })
      .mockResolvedValueOnce({ data: new Blob(['v2'], { type: 'image/png' }) })

    await fetchTileBlob('minecraft:overworld', 0, 0, 0, undefined, 'aaaa1111bbbb2222')
    const updated = await fetchTileBlob('minecraft:overworld', 0, 0, 0, undefined, 'cccc3333dddd4444')
    expect(await updated.text()).toBe('v2')
    expect(mocks.httpGet).toHaveBeenCalledTimes(2)
  })

  it('空 Blob、非图片响应或 ETag 不匹配时不写入 Cache Storage（防投毒）', async () => {
    mocks.httpGet
      .mockResolvedValueOnce({ data: new Blob(['<html>err</html>'], { type: 'text/html' }) })
      .mockResolvedValueOnce({
        data: new Blob(['wrong-ver'], { type: 'image/png' }),
        headers: { etag: '"other-hash"', 'cache-control': 'private, max-age=60' },
      })

    await fetchTileBlob('minecraft:overworld', 0, 2, 2, undefined, 'expected-hash-1')
    await fetchTileBlob('minecraft:overworld', 0, 3, 3, undefined, 'expected-hash-2')
    expect(store.size).toBe(0)
  })

  it('evictTileCache 可主动清除损坏缓存条目实现自愈', async () => {
    mocks.httpGet
      .mockResolvedValueOnce({ data: new Blob(['corrupt'], { type: 'image/png' }) })
      .mockResolvedValueOnce({ data: new Blob(['repaired'], { type: 'image/png' }) })

    await fetchTileBlob('minecraft:overworld', 0, 4, 4, undefined, 'hash-repair')
    expect(store.size).toBe(1)
    await evictTileCache('minecraft:overworld', 0, 4, 4, undefined, 'hash-repair')
    expect(store.size).toBe(0)
    const repaired = await fetchTileBlob('minecraft:overworld', 0, 4, 4, undefined, 'hash-repair')
    expect(await repaired.text()).toBe('repaired')
  })

  it('无 Cache Storage API 时安全降级直连网络', async () => {
    vi.stubGlobal('caches', undefined)
    mocks.httpGet.mockResolvedValueOnce({ data: new Blob(['fallback'], { type: 'image/png' }) })
    const res = await fetchTileBlob('minecraft:overworld', 0, 0, 0, undefined, 'hash-fallback')
    expect(await res.text()).toBe('fallback')
    expect(mocks.httpGet).toHaveBeenCalledTimes(1)
  })
})

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'

const mocks = vi.hoisted(() => ({
  replace: vi.fn(),
  success: vi.fn(),
  warning: vi.fn(),
  query: {} as Record<string, string>,
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: mocks.query }),
  useRouter: () => ({ replace: mocks.replace, push: vi.fn() }),
}))

// mock 到 http 层：identity.ts 真实逻辑（端口校验 / 回环 URL 构造）参与被测
vi.mock('../../utils/http', () => ({ http: { post: vi.fn(), get: vi.fn() } }))

vi.mock('element-plus', () => ({
  ElMessage: { warning: mocks.warning, success: mocks.success, error: vi.fn() },
}))

import AuthExchange from '../AuthExchange.vue'
import { http } from '../../utils/http'

const post = vi.mocked(http.post)
const codeResp = { code: 'PCH-ABCD-EFGH', mod_id: 'voxelmap', expires_in: 120, expires_at: 'x' }

function routePosts(opts: { issueFails?: boolean } = {}): void {
  post.mockImplementation(async (url: string) => {
    if (url === '/auth/exchange') return { data: authResp }
    if (url === '/auth/mod-code') {
      if (opts.issueFails) throw new Error('boom')
      return { data: codeResp }
    }
    throw new Error('unexpected ' + url)
  })
}
const issueCalls = () => post.mock.calls.filter(([u]) => u === '/auth/mod-code')

const authResp = {
  access_token: 'a',
  refresh_token: 'r',
  token_type: 'Bearer' as const,
  player: { uuid: 'u', name: 'Steve', role: 'user' },
  account: { id: 1, is_temporary: false, username: 'steve', display_name: null, role: 'user' },
}

describe('AuthExchange.vue · !!PCH login 顺带授权本机模组', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.query = {}
    // jsdom 的 location 不可直接赋值；替换为可观测对象
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { origin: 'http://192.168.0.2:5173', href: 'http://192.168.0.2:5173/auth' },
    })
  })

  async function run(): Promise<void> {
    const wrapper = mount(AuthExchange, { global: { plugins: [createPinia()], stubs: { 'el-result': true } } })
    await flushPromises()
    wrapper.unmount()
  }

  it('带 mod_port + mod_state：签 120s 授权码并跳回本机 127.0.0.1 回调，return_to 指向落脚页', async () => {
    mocks.query = { token: 't', mod_port: '55754', mod_state: 'abcd1234', mod_id: 'voxelmap' }
    routePosts()
    await run()
    expect(post).toHaveBeenCalledWith('/auth/mod-code', { mod_id: 'voxelmap', ttl_seconds: 120 })
    const href = window.location.href
    expect(href.startsWith('http://127.0.0.1:55754/callback?')).toBe(true)
    const q = new URL(href).searchParams
    expect(q.get('code')).toBe('PCH-ABCD-EFGH')
    expect(q.get('state')).toBe('abcd1234')
    expect(q.get('return_to')).toBe('http://192.168.0.2:5173/me?mod_linked=1')
    expect(mocks.replace).not.toHaveBeenCalled()
  })

  it('不带 mod 参数：行为不变，正常进 /me，不签码', async () => {
    mocks.query = { token: 't' }
    routePosts()
    await run()
    expect(issueCalls()).toHaveLength(0)
    expect(mocks.replace).toHaveBeenCalledWith('/me')
  })

  it('非法端口（如 80 / 带注入）视为无效，不跳转到任何回环地址', async () => {
    mocks.query = { token: 't', mod_port: '80', mod_state: 'abcd1234' }
    routePosts()
    await run()
    expect(issueCalls()).toHaveLength(0)
    expect(mocks.replace).toHaveBeenCalledWith('/me')
  })

  it('签码失败不阻塞网页登录：提示 + 仍进入落脚页', async () => {
    mocks.query = { token: 't', mod_port: '55754', mod_state: 'abcd1234' }
    routePosts({ issueFails: true })
    await run()
    expect(mocks.warning).toHaveBeenCalled()
    expect(mocks.replace).toHaveBeenCalledWith('/me')
  })
})

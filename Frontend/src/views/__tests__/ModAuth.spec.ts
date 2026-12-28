import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { nextTick, reactive } from 'vue'
import ElementPlus from 'element-plus'
import ModAuth from '../identity/ModAuth.vue'
import { useAuthStore } from '../../stores/auth'
import { http } from '../../utils/http'

const mocks = vi.hoisted(() => ({ query: {} as Record<string, string> }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: mocks.query }),
  useRouter: () => ({ push: vi.fn() }),
}))
vi.mock('../../utils/http', () => ({ http: { post: vi.fn() } }))

const post = vi.mocked(http.post)

function mountAuth(query: Record<string, string> = {}) {
  mocks.query = reactive(query)
  const pinia = createPinia()
  useAuthStore(pinia).account = {
    id: 2, username: 'cloud', display_name: '云', is_temporary: false, role: 'player',
  }
  post.mockResolvedValue({ data: {
    code: 'PCH-ABCD-EFGH', mod_id: 'voxelmap', expires_in: 300,
    expires_at: new Date(Date.now() + 300_000).toISOString(),
  } })
  return mount(ModAuth, {
    attachTo: document.body,
    global: { plugins: [pinia, ElementPlus], stubs: { RouterLink: true } },
  })
}

function delayResponse() {
  let finish!: () => void
  const pending = new Promise<void>(resolve => { finish = resolve })
  post.mockImplementationOnce(async () => {
    await pending
    return { data: {
      code: 'PCH-OLD-CODE', mod_id: 'voxelmap', expires_in: 300,
      expires_at: new Date(Date.now() + 300_000).toISOString(),
    } }
  })
  return finish
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

describe('模组授权码', () => {
  it('直接访问不签发，首次生成和重新生成都展示旧码失效提示', async () => {
    const page = mountAuth()
    await flushPromises()
    expect(post).not.toHaveBeenCalled()
    expect(page.text()).toContain('cloud')
    expect(page.text()).toContain('voxelmap')
    expect(page.get('#mod-code-warning').text()).toContain('旧码将失效')
    const action = 'button[aria-describedby="mod-code-warning"]'
    expect(page.get(action).text()).toBe('生成授权码')
    await page.get(action).trigger('click')
    await flushPromises()
    expect(post).toHaveBeenCalledTimes(1)
    expect(post).toHaveBeenCalledWith('/auth/mod-code', { mod_id: 'voxelmap', ttl_seconds: 300 })
    expect(page.text()).toContain('PCH-ABCD-EFGH')
    expect(page.text()).toContain('复制授权码')
    expect(page.text()).toContain('剩余')
    expect(page.get('#mod-code-warning').text()).toContain('旧码将失效')
    expect(page.get(action).text()).toBe('重新生成')
    await page.get(action).trigger('click')
    await flushPromises()
    expect(post).toHaveBeenCalledTimes(2)
    page.unmount()
  })

  it('从自动授权展开手动模式时不签发', async () => {
    const page = mountAuth({ port: '51860', state: 'test1234' })
    expect(page.text()).toContain('确认授权并回到 Minecraft')
    expect(page.get('#mod-manual').isVisible()).toBe(false)
    const disclosure = page.get('button[aria-controls="mod-manual"]')
    expect(disclosure.attributes('aria-expanded')).toBe('false')
    await disclosure.trigger('click')
    await flushPromises()
    expect(page.text()).toContain('旧码将失效')
    expect(page.get('#mod-manual').isVisible()).toBe(true)
    expect(page.get('#mod-manual-title').element).toBe(document.activeElement)
    expect(post).not.toHaveBeenCalled()
    page.unmount()
  })

  it('手动签发后立即离开，迟到响应不再创建倒计时', async () => {
    const page = mountAuth()
    const finish = delayResponse()
    await page.get('button[aria-describedby="mod-code-warning"]').trigger('click')
    expect(post).toHaveBeenCalledTimes(1)
    page.unmount()
    const interval = vi.spyOn(window, 'setInterval')
    finish()
    await flushPromises()
    expect(interval).not.toHaveBeenCalled()
  })

  it('切换模组后再切回，旧响应不能覆盖新授权码或重启倒计时', async () => {
    const page = mountAuth()
    const finish = delayResponse()
    const action = 'button[aria-describedby="mod-code-warning"]'
    await page.get(action).trigger('click')
    mocks.query.mod_id = 'another'
    await nextTick()
    mocks.query.mod_id = 'voxelmap'
    await nextTick()
    await page.get(action).trigger('click')
    await flushPromises()
    expect(post).toHaveBeenCalledTimes(2)
    expect(page.text()).toContain('PCH-ABCD-EFGH')
    const interval = vi.spyOn(window, 'setInterval')
    finish()
    await flushPromises()
    expect(page.text()).toContain('PCH-ABCD-EFGH')
    expect(page.text()).not.toContain('PCH-OLD-CODE')
    expect(interval).not.toHaveBeenCalled()
    page.unmount()
  })

  it('自动授权等待期间改变回调目标，不能将旧码发送到新目标', async () => {
    const page = mountAuth({ port: '51860', state: 'test1234' })
    const finish = delayResponse()
    const location = { origin: 'http://localhost', href: 'http://localhost/mod-auth' }
    vi.stubGlobal('location', location)
    try {
      await page.get('.pch-mod-auth__primary-btn').trigger('click')
      expect(post).toHaveBeenCalledTimes(1)
      mocks.query.port = '51861'
      mocks.query.state = 'new-state'
      finish()
      await flushPromises()
      expect(location.href).toBe('http://localhost/mod-auth')
      expect(page.get('.pch-mod-auth__primary-btn').attributes('disabled')).toBeUndefined()
    } finally {
      page.unmount()
      vi.unstubAllGlobals()
    }
  })
})

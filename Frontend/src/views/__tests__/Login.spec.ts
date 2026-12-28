import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import Login from '../identity/Login.vue'
import Register from '../identity/Register.vue'
import BindConfirm from '../identity/BindConfirm.vue'
import ClaimBind from '../identity/ClaimBind.vue'
import { useAuthStore } from '../../stores/auth'

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  passwordLogin: vi.fn(),
  confirmBind: vi.fn(),
  query: {} as { redirect?: string; code?: string },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: mocks.query }),
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
}))
vi.mock('../../api/identity', () => ({
  passwordLogin: mocks.passwordLogin,
  claimBind: vi.fn(),
  confirmBind: mocks.confirmBind,
  register: vi.fn(),
}))

afterEach(() => {
  mocks.query = {}
  localStorage.clear()
  vi.clearAllMocks()
})

describe('Login.vue · 注册入口引导', () => {
  it('登录旁仅一处如何注册，展开与收起不跳转，保留凭据和登录后的返回地址', async () => {
    mocks.query.redirect = '/map?x=22'
    const wrapper = mount(Login, { attachTo: document.body, global: { plugins: [createPinia(), ElementPlus] } })
    const user = wrapper.get('input[autocomplete="username"]')
    const password = wrapper.get('input[autocomplete="current-password"]')
    await user.setValue('cloud')
    await password.setValue('example-password')
    const help = wrapper.get('#registration-help')
    const button = wrapper.get('button[aria-controls="registration-help"]')
    expect(button.text()).toBe('如何注册')
    expect(wrapper.findAll('button').filter(b => b.text().includes('注册'))).toHaveLength(1)
    expect(help.isVisible()).toBe(false)
    await button.trigger('click')
    expect(help.isVisible()).toBe(true)
    expect(button.attributes('aria-expanded')).toBe('true')
    expect(help.text()).toContain('!!PCH login')
    expect(help.text()).toContain('最新链接')
    expect(help.text()).toContain('设置用户名和密码')
    await button.trigger('click')
    expect(help.isVisible()).toBe(false)
    expect(mocks.push).not.toHaveBeenCalled()
    expect(mocks.replace).not.toHaveBeenCalled()
    expect(mocks.passwordLogin).not.toHaveBeenCalled()

    mocks.passwordLogin.mockResolvedValue({
      access_token: 'test', refresh_token: 'refresh',
      account: { username: 'cloud' }, player: { name: 'Cloud' },
    })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(mocks.passwordLogin).toHaveBeenCalledWith('cloud', 'example-password')
    expect(mocks.replace).toHaveBeenCalledWith('/map?x=22')
    wrapper.unmount()
  })

  it('校验失败聚焦首个错误字段，提交失败保留密码，显示密码开关不提交表单', async () => {
    const wrapper = mount(Login, { attachTo: document.body, global: { plugins: [createPinia(), ElementPlus] } })
    const user = wrapper.get('input[autocomplete="username"]')
    const password = wrapper.get('input[autocomplete="current-password"]')
    const form = wrapper.get('form')
    await form.trigger('submit')
    expect(document.activeElement).toBe(user.element)
    expect(user.attributes('aria-invalid')).toBe('true')
    expect(wrapper.get('#identity-username-error').text()).toBe('请输入用户名。')
    expect(mocks.passwordLogin).not.toHaveBeenCalled()

    await user.setValue('cloud')
    await password.setValue('example-password')
    const toggle = wrapper.get('button[aria-controls="identity-password"]')
    expect(toggle.attributes('type')).toBe('button')
    await toggle.trigger('click')
    expect(password.attributes('type')).toBe('text')
    await toggle.trigger('click')
    expect(password.attributes('type')).toBe('password')

    mocks.passwordLogin.mockRejectedValueOnce({ response: { data: { detail: 'invalid credentials' } } })
    await form.trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe('用户名或密码有误，请重试。')
    expect((password.element as HTMLInputElement).value).toBe('example-password')
    expect(mocks.replace).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('无玩家的托管账号也进入首页，忽略站外跳转', async () => {
    mocks.query.redirect = '//example.org/'
    const wrapper = mount(Login, { global: { plugins: [createPinia(), ElementPlus] } })
    await wrapper.get('input[autocomplete="username"]').setValue('cloud')
    await wrapper.get('input[autocomplete="current-password"]').setValue('example-password')
    mocks.passwordLogin.mockResolvedValueOnce({
      access_token: 'test', refresh_token: 'refresh',
      account: { username: 'cloud', role: 'admin' }, player: null,
    })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(mocks.replace).toHaveBeenCalledWith('/me')
    wrapper.unmount()
  })
})

describe('注册与绑定身份核对', () => {
  it('注册或绑定已有账号时能核对自己的游戏身份', () => {
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    auth.account = { id: 8, username: null, display_name: null, is_temporary: true, role: 'player' }
    auth.player = { uuid: 'cloud8', name: 'Cloud8', role: 'player' }
    auth.accessToken = 'test'
    for (const component of [Register, ClaimBind]) {
      const wrapper = mount(component, { global: { plugins: [pinia, ElementPlus], stubs: { RouterLink: true } } })
      expect(wrapper.text()).toContain('Cloud8')
      expect(wrapper.text()).not.toContain('!!PCH login')
      expect(wrapper.findAll('button[type="submit"]')).toHaveLength(1)
      expect(mocks.replace).not.toHaveBeenCalled()
      wrapper.unmount()
    }
  })

  it('使用短码前能看到目标账号、命令和关联字段标签', async () => {
    const pinia = createPinia()
    useAuthStore(pinia).account = {
      id: 2, username: 'cloud', display_name: '云', is_temporary: false, role: 'player',
    }
    const wrapper = mount(BindConfirm, { global: { plugins: [pinia, ElementPlus], stubs: { RouterLink: true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('cloud')
    expect(wrapper.text()).toContain('!!PCH bind')
    const input = wrapper.get('input[autocomplete="one-time-code"]')
    expect(input.attributes('maxlength')).toBe('6')
    expect(wrapper.get('label').text()).toContain('6 位绑定码')
    expect(wrapper.get('label').attributes('for')).toBe(input.attributes('id'))
    wrapper.unmount()
  })

  it('短码深链预填，小写补输后规范化并返回账号设置', async () => {
    mocks.query.code = 'JY69CX'
    const wrapper = mount(BindConfirm, {
      global: { plugins: [createPinia(), ElementPlus], stubs: { RouterLink: true } },
    })
    const input = wrapper.get<HTMLInputElement>('input[autocomplete="one-time-code"]')
    expect(input.element.value).toBe('JY69CX')
    await input.setValue('JY69')
    await wrapper.get('form').trigger('submit')
    expect(mocks.confirmBind).not.toHaveBeenCalled()
    expect(input.attributes('aria-invalid')).toBe('true')

    mocks.confirmBind.mockResolvedValueOnce({ player: { name: 'Cloud' } })
    await input.setValue('jy69cx')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(mocks.confirmBind).toHaveBeenCalledWith('JY69CX')
    expect(mocks.replace).toHaveBeenCalledWith('/me?panel=account')
    wrapper.unmount()
  })
})

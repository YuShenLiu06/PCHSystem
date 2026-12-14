import { describe, test, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import StackProgress from '../StackProgress.vue'

describe('StackProgress', () => {
  test('填充比例由已交付量和需求量决定', () => {
    // Arrange + Act
    const wrapper = mount(StackProgress, { props: { delivered: 32, need: 128 } })

    // Assert
    expect(wrapper.find('.pch-progress__fill').attributes('style')).toContain('transform: scaleX(0.25)')
    expect(wrapper.find('.pch-progress__label').text()).toBe('25%')
  })

  test('need ≤32 组时渲染组刻度并注入刻度间距变量', () => {
    const wrapper = mount(StackProgress, { props: { delivered: 0, need: 64 * 16 } })
    const ticks = wrapper.find('.pch-progress__ticks')

    expect(ticks.exists()).toBe(true)
    expect(ticks.attributes('style')).toContain('--pch-tick-pct: 6.25%')
  })

  test('need >32 组时退化为平滑条（刻度过密不渲染）', () => {
    const wrapper = mount(StackProgress, { props: { delivered: 0, need: 64 * 40 } })
    expect(wrapper.find('.pch-progress__ticks').exists()).toBe(false)
  })

  test('超交付截顶 100% 并标 over 修饰（避免溢出条）', () => {
    const wrapper = mount(StackProgress, { props: { delivered: 200, need: 100 } })
    const fill = wrapper.find('.pch-progress__fill')

    expect(fill.attributes('style')).toContain('transform: scaleX(1)')
    expect(fill.classes()).toContain('pch-progress__fill--over')
    expect(wrapper.text()).toContain('超出 100 个')
    expect(wrapper.attributes('aria-valuetext')).toBe('超出 100 个')
  })

  test('未设目标时只显示已交数量', () => {
    const wrapper = mount(StackProgress, { props: { delivered: 5, need: 0 } })
    expect(wrapper.find('.pch-progress__label').text()).toBe('已交 5 个，未设目标')
    expect(wrapper.attributes('role')).toBeUndefined()
  })

  test('还差 1 个不能显示已满，达到目标后才显示 100%', async () => {
    const wrapper = mount(StackProgress, { props: { delivered: 1727, need: 1728 } })
    expect(wrapper.text()).toContain('还差 1 个')
    expect(wrapper.attributes('aria-valuenow')).toBe('99')
    expect(wrapper.attributes('aria-valuetext')).toBe('还差 1 个')
    await wrapper.setProps({ delivered: 1728 })
    expect(wrapper.text()).toContain('100%')
    expect(wrapper.attributes('aria-valuenow')).toBe('100')
  })

  test('暴露 progressbar 语义与当前值（屏幕阅读器可读）', () => {
    const wrapper = mount(StackProgress, { props: { delivered: 50, need: 100 } })

    expect(wrapper.attributes('role')).toBe('progressbar')
    expect(wrapper.attributes('aria-valuenow')).toBe('50')
    expect(wrapper.attributes('aria-label')).toBe('交付进度 50%')
  })
})

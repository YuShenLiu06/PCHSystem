import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import ContributionPieChart from '../ContributionPieChart.vue'

vi.mock('vue-echarts', () => ({ default: { template: '<div />' } }))

function render(nets: number[], quantities: [number, number][]) {
  const totals = nets.map((net, index) => ({
    account_id: index + 1,
    display_name: '玩家' + (index + 1),
    placed_qty: Math.max(net, 0),
    broken_qty: Math.max(-net, 0),
    net_qty: net,
  }))
  const materials = quantities.map(([need, net], index) => ({
    registry_id: 'project:material_' + index,
    item_name: '材料' + index,
    need_qty: need,
    net_qty: net,
    completion_pct: need ? Math.round(Math.min(1, Math.max(0, net / need)) * 1000) / 10 : null,
  }))
  return mount(ContributionPieChart, { props: { totals, materials } })
}

describe('施工贡献与剩余量', () => {
  it('其他玩家拆除后仍有缺口，贡献占比只统计正值，负值在明细中保留', () => {
    const chart = render([10, -2], [[10, 8]])
    expect(chart.get('.completion').text()).toContain('已完成 8 / 10 个（80.0%） · 未完成 2 个')
    expect(chart.text()).toContain('共 10 个，不含未完成量')
    const rows = chart.findAll('li')
    expect(rows[0].text()).toContain('100%')
    expect(rows[1].text()).toContain('玩家2-2 个不计入')
  })

  it('未满与极小的贡献占比都能和完整值、零值区分', () => {
    const chart = render([2999, 1], [[3001, 3000]])
    expect(chart.get('.completion').text()).toContain('>99.9%） · 未完成 1 个')
    const rows = chart.findAll('li')
    expect(rows[0].text()).toContain('>99.9%')
    expect(rows[1].text()).toContain('<0.1%')
  })

  it('逐项封顶，超额材料不能抵消另一个材料的缺口', () => {
    const chart = render([16], [[10, 14], [6, 2]])
    expect(chart.get('.completion').text()).toContain('已完成 12 / 16 个（75.0%） · 未完成 4 个')
  })

  it('没有正贡献时仍展示玩家和未完成量，净放置为负的材料完成度最低为零', () => {
    const chart = render([-4, 0], [[10, -4]])
    expect(chart.get('.completion').text()).toContain('已完成 0 / 10 个（0%） · 未完成 10 个')
    expect(chart.find('.ring').exists()).toBe(false)
    expect(chart.findAll('li')).toHaveLength(2)
    expect(chart.text()).not.toContain('NaN')
  })

  it('需求未提供时不把剩余量标为零', () => {
    const chart = render([2, 3], [])
    expect(chart.text()).toContain('无法计算剩余量')
    expect(chart.text()).toContain('40.0%')
    expect(chart.text()).toContain('60.0%')
  })
})

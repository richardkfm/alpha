// @vitest-environment happy-dom
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '../i18n/index.js'
import SidePanel from './SidePanel.vue'
import fixture from '../test/valuation.fixture.json'

const panel = () =>
  mount(SidePanel, {
    global: { plugins: [i18n] },
    props: {
      region: { id: 'x', name: 'X', region: 'Y', biome_key: 'tropical_rainforest', geojson: fixture.geometry },
      valuation: fixture.valuation,
      backendOnline: true,
    },
  })

describe('SidePanel numbers', () => {
  it('leads with the yearly value the other figures are built on', () => {
    const order = panel()
      .findAll('section')
      .map((s) => s.classes()[0])
      .filter((c) => ['tev', 'yields', 'asset', 'conversion'].includes(c))
    expect(order).toEqual(['tev', 'yields', 'asset', 'conversion'])
  })

  it('draws each service bar at the share printed beside it, largest first', () => {
    const rows = panel().findAll('.yields li')
    const shares = rows.map((r) => parseInt(r.find('.yield-share').text(), 10))
    expect(shares).toEqual([...shares].sort((a, b) => b - a))
    rows.forEach((r, i) => {
      expect(r.find('.yield-bar').attributes('style')).toContain(`width: ${shares[i]}%`)
    })
  })
})

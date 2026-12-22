// @vitest-environment happy-dom
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '../i18n/index.js'
import LayerControl from './LayerControl.vue'

const control = (props) =>
  mount(LayerControl, {
    global: { plugins: [i18n] },
    props: { layers: [], visibleLayers: {}, displayStyle: 'polygons', ...props },
  })

describe('Colourful earth switch', () => {
  it('is off by default and asks to be turned on', async () => {
    const sw = control({ showEarthSwitch: true }).find('.earth-switch')
    expect(sw.attributes('aria-checked')).toBe('false')
  })

  it('emits the opposite of its current state', async () => {
    const w = control({ showEarthSwitch: true, colorfulEarth: true })
    await w.find('.earth-switch').trigger('click')
    expect(w.emitted('set-colorful-earth')).toEqual([[false]])
  })

  it('is hidden on the flat map, which has no painted continents', () => {
    expect(control({ showEarthSwitch: false }).find('.earth-switch').exists()).toBe(false)
  })
})

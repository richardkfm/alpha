import { describe, it, expect } from 'vitest'
import { areaAnchors, perPerson } from './everyday.js'
import { pickAnchor } from './useComparison.js'

describe('everyday yardsticks', () => {
  it('shares a yearly value among everyone alive', () => {
    expect(perPerson(440.7e9)).toBeCloseTo(53.7, 1)
  })

  it('stays silent when the share is below one currency unit', () => {
    expect(perPerson(1e9)).toBeNull()
    expect(perPerson(undefined)).toBeNull()
  })

  it('compares an area with a country the reader knows', () => {
    const amazon = areaAnchors(6_522_000)
    expect(pickAnchor(amazon, 'en')).toMatchObject({ anchor: 'IN' })
    expect(pickAnchor(areaAnchors(281_000), 'de').locales).toContain('de')
  })

  it('has no comparison for an area far smaller than any country', () => {
    expect(pickAnchor(areaAnchors(100), 'en')).toBeNull()
  })
})

// alpha: everyday yardsticks for the side panel's largest figures.
//
// "$441 billion a year" and "652 million hectares" are correct and still mean
// nothing to most readers. These constants bring them down to one person, one
// football pitch, or a country people know. Presentation only: no valuation
// reads them.

// UN World Population Prospects 2024: about 8.2 billion people in mid-2024.
export const WORLD_POPULATION = 8.2e9

// 105 m x 68 m, the size FIFA recommends for international matches.
export const PITCH_SQM = 105 * 68

// Rounded total areas in km2 (metropolitan area for France). `locales` marks
// the countries a language's readers know best, as in backend/scale_anchors.py.
export const COUNTRY_AREAS = [
  { anchor: 'LU', km2: 2_590 },
  { anchor: 'CH', km2: 41_300, locales: ['de'] },
  { anchor: 'AT', km2: 83_900, locales: ['de'] },
  { anchor: 'PT', km2: 92_200 },
  { anchor: 'GB', km2: 244_000, locales: ['en'] },
  { anchor: 'DE', km2: 358_000, locales: ['de'] },
  { anchor: 'ES', km2: 506_000, locales: ['es'] },
  { anchor: 'FR', km2: 552_000 },
  { anchor: 'MX', km2: 1_964_000, locales: ['es'] },
  { anchor: 'IN', km2: 3_287_000 },
  { anchor: 'BR', km2: 8_516_000 },
]

/** Yearly value per person alive, or null once it falls below one currency unit. */
export function perPerson(annual) {
  const v = annual / WORLD_POPULATION
  return Number.isFinite(v) && v >= 1 ? v : null
}

/** Shortlist for useComparison's pickAnchor, in its `{ anchor, multiple, locales }` shape. */
export function areaAnchors(km2) {
  return COUNTRY_AREAS.map(({ km2: size, ...a }) => ({ ...a, multiple: km2 / size }))
}

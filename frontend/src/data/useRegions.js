// alpha — region catalogue composable.
//
// Fetches the backend region catalogue (GET /api/v1/regions) — dozens of named
// ecosystems across all five biomes, each pre-valued in the chosen currency —
// and derives the map layer definitions from it. This is the single source of
// truth consumed by both maps (WorldMap / GlobeMap), the LayerControl, and the
// Compare dashboard, replacing the old hardcoded 4-region file.
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { biomeColor } from './biomeMeta.js'
import { useBiomeMeta } from './useBiomeMeta.js'
import { centroid, softenGeometry } from './geo.js'

// Real borders to draw each region with (scripts/build-region-shapes.py), keyed
// by region id. Fetched once; without the file the catalogue outline is drawn.
let shapesRequest = null
function loadShapes() {
  shapesRequest ||= fetch('/region-shapes.json')
    .then((res) => (res.ok ? res.json() : {}))
    .catch(() => {
      shapesRequest = null // offline for a moment: try again with the next load
      return {}
    })
  return shapesRequest
}

export function useRegions() {
  const { t, locale } = useI18n()
  const { BIOME_ORDER, biomeLabel, biomeShort, biomeSublabel } = useBiomeMeta()
  const regions = ref([])
  const loading = ref(false)
  const error = ref('')
  const loaded = ref(false)

  // Detailed ecoregion boundaries — only fetched when Outline mode is activated.
  const ecoByBiome = ref(null) // { biome_key: FeatureCollection } | null
  const ecoLoading = ref(false)
  const ecoLoaded = ref(false)

  // `outline` is display only: what the maps draw. Valuations use `geojson`. The
  // borders load beside the catalogue and never hold it up; until they arrive (or
  // if they don't), the softened catalogue outline stands in.
  let shapes = null
  const withOutline = (r) => ({ ...r, outline: shapes?.[r.id] ?? softenGeometry(r.geometry) })

  // Only the newest load may land: switching USD -> EUR -> BRL quickly let a
  // slow EUR response arrive last and leave the catalogue (Compare, bubbles,
  // bar ceilings) priced in EUR under an active BRL button.
  let latestLoad = 0

  // Fetch (or re-price) the catalogue. Called on mount and when the currency
  // changes so the map, picker and Compare numbers all reflect one currency.
  async function load(currency = 'USD') {
    const req = ++latestLoad
    loading.value = true
    error.value = ''
    try {
      loadShapes().then((loadedShapes) => {
        if (shapes === loadedShapes) return
        shapes = loadedShapes
        regions.value = regions.value.map(withOutline)
      })
      const res = await fetch(`/api/v1/regions?currency=${encodeURIComponent(currency)}`)
      if (!res.ok) throw new Error(`regions HTTP ${res.status}`)
      const body = await res.json()
      if (req !== latestLoad) return
      regions.value = (body.regions || []).map((r) => withOutline({
        ...r,
        // Alias geometry -> geojson and gdp_callout -> gdpCallout so the existing
        // valuation POST (App.fetchValuation) and SidePanel keep working unchanged.
        geojson: r.geometry,
        gdpCallout: r.gdp_callout,
      }))
      loaded.value = true
    } catch (e) {
      if (req === latestLoad) error.value = t('errors.regionsUnreachable')
    } finally {
      if (req === latestLoad) loading.value = false
    }
  }

  async function loadEcoregions() {
    if (ecoLoaded.value || ecoLoading.value) return
    ecoLoading.value = true
    try {
      const res = await fetch('/api/v1/ecoregions')
      if (!res.ok) throw new Error(`ecoregions HTTP ${res.status}`)
      ecoByBiome.value = await res.json()
      ecoLoaded.value = true
    } catch {
      // silently fall back to coarse geometry
    } finally {
      ecoLoading.value = false
    }
  }

  // One toggleable map layer per biome (in legend order), built from whichever
  // regions are present. Geometry is currency-independent, so the maps build
  // from this once and ignore later currency re-prices.
  const biomeLayers = computed(() => {
    locale.value // re-derive labels when the language changes
    const byBiome = {}
    for (const r of regions.value) {
      ;(byBiome[r.biome_key] ||= []).push(r)
    }
    return BIOME_ORDER.filter((key) => byBiome[key]?.length).map((key) => ({
      id: key,
      label: biomeLabel(key),
      short: biomeShort(key),
      sublabel: biomeSublabel(key),
      kind: 'real',
      color: biomeColor(key),
      count: byBiome[key].length,
      geojson: {
        type: 'FeatureCollection',
        features: byBiome[key].map((r) => ({
          type: 'Feature',
          properties: { regionId: r.id, name: r.name },
          geometry: r.outline,
        })),
      },
    }))
  })

  // Mirror of biomeLayers using the full RESOLVE ecoregion geometry.
  // Only populated after loadEcoregions() completes.
  const ecoLayers = computed(() => {
    if (!ecoByBiome.value) return biomeLayers.value
    return biomeLayers.value.map((layer) => {
      const fc = ecoByBiome.value[layer.id]
      if (!fc) return layer
      return { ...layer, geojson: fc }
    })
  })

  // Value "bubble" / heat points: one Point per region at its centroid, carrying
  // a sqrt-scaled pixel radius and a normalised heat weight derived from the
  // annual Total Ecosystem Value. Relative sizes are FX-invariant (every value
  // scales by the same rate), so these stay stable across currency re-prices.
  const pointFeatures = computed(() => {
    const values = regions.value.map((r) => r.total_ecosystem_value_per_year || 0)
    const maxValue = Math.max(...values, 1)
    const maxRoot = Math.sqrt(maxValue) || 1
    const R_MIN = 6
    const R_MAX = 40
    const features = []
    for (const r of regions.value) {
      const c = centroid(r.geometry)
      if (!c) continue
      const value = r.total_ecosystem_value_per_year || 0
      const wt = value / maxValue
      const radius = R_MIN + (Math.sqrt(value) / maxRoot) * (R_MAX - R_MIN)
      features.push({
        type: 'Feature',
        properties: {
          regionId: r.id,
          name: r.name,
          biome_key: r.biome_key,
          color: biomeColor(r.biome_key),
          value,
          r: Math.round(radius * 10) / 10,
          wt: Math.round(wt * 1000) / 1000,
        },
        geometry: { type: 'Point', coordinates: c },
      })
    }
    return { type: 'FeatureCollection', features }
  })

  return {
    regions, biomeLayers, ecoLayers, pointFeatures,
    loading, error, loaded, load,
    ecoLoading, ecoLoaded, loadEcoregions,
  }
}

<script setup>
import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import { centroid, frameOf } from '../data/geo.js'
import { BIOME_META, biomeColor } from '../data/biomeMeta.js'

const props = defineProps({
  // Biome layer definitions and the region catalogue, both fetched from the
  // backend by the parent (see data/useRegions.js).
  layers: { type: Array, default: () => [] },
  regions: { type: Array, default: () => [] },
  // Value-bubble points (FeatureCollection of Point) for the bubbles display style.
  points: { type: Object, default: () => ({ type: 'FeatureCollection', features: [] }) },
  // 'polygons' | 'bubbles' | 'outline'
  displayStyle: { type: String, default: 'polygons' },
  // Paint the earth in full biome colours instead of a hint of them.
  colorfulEarth: { type: Boolean, default: false },
  visibleLayers: { type: Object, required: true },
  isDark: { type: Boolean, default: true },
  // The region currently open in the side panel (or null). Drives the 3D
  // "value column" that rises off the globe when an ecosystem is selected.
  selected: { type: Object, default: null },
})
const emit = defineEmits(['select'])
const { t } = useI18n()

const mapEl = ref(null)
const spinning = ref(true)
// Mirrors whether a value column is currently raised — gates the caption + spin.
const selectionActive = ref(false)
let map = null
let rafId = null
let lastTs = 0
let interacting = false
let resumeTimer = null
let hasSelection = false

// ----- 3D value column + living textures -----------------------------------
const EMPTY_FC = { type: 'FeatureCollection', features: [] }
// Height range (metres) the selected region rises to, scaled by its annual TEV.
// Tuned to read clearly against the globe at the focus zoom without skewering it.
const COLUMN_MIN_H = 70000
const COLUMN_MAX_H = 540000
// The living sheet floats this far above the body: too little to see, but enough
// that depth rounding never lets the body flicker through it.
const SURFACE_M = 5000
// Camera zoom when a region is selected; a region FRAME_SPAN / 2^z degrees wide
// fills a comfortable part of the view.
const REST_ZOOM = 2.7
const CLOSE_ZOOM = 5
const FRAME_SPAN = 240
// Zoom the last selection flew to, so the next one can move back out again.
let flownTo = null
// The zoom to go to: `wanted` if the camera is still where a selection left it,
// otherwise never further out than the user has zoomed in themselves.
function zoomFor(wanted) {
  const now = map.getZoom()
  return flownTo !== null && now <= flownTo + 0.05 ? wanted : Math.max(now, wanted)
}
// The walls are plain biome colour, stacked from bands that darken towards the
// ground (MapLibre's own wall gradient is too faint to see at this scale). The
// top band has about the average tone of the living surface.
const WALL_BANDS = Array.from({ length: 8 }, (_, i) => `selected-wall-${i}`)
const WALL_SHADE = { ground: 0.3, top: 0.74 }
// Eased height tween: `h` chases `target` every frame so the column rises and
// settles smoothly rather than popping in.
const column = { h: 0, target: 0, color: '#35b36b' }

// How much each biome's overlay "breathes" — lush, wet biomes pulse a little
// more; arid and frozen ones are nearly still. Deliberately subtle throughout.
const BIOME_VITALITY = {
  tropical_rainforest: 1.0,
  mangrove: 0.85,
  wetland: 0.8,
  freshwater: 0.9,
  temperate_forest: 0.7,
  boreal_forest: 0.55,
  temperate_grassland: 0.6,
  cropland: 0.5,
  peri_urban: 0.35,
  tundra: 0.3,
  desert: 0.25,
}
const WATER_BIOMES = new Set(['mangrove', 'wetland', 'freshwater'])
let lastLifeTs = 0

// Named regions sit above the painted biome cover, so they are filled more
// strongly than it and edged in a paler tint of their own colour.
const REGION_FILL = 0.46
const REGION_LINE = 1.5
// How much biome colour is mixed into the bare land. By default only a hint, so
// the named regions keep the attention; the "Colourful earth" switch turns it up,
// less so where bubbles or detailed borders carry the message.
const LAND_HINT = 0.14
const LAND_TINT = { polygons: 0.58, bubbles: 0.34, outline: 0.24 }

function mixHex(from, to, amount) {
  const a = hexToRgb(from)
  return `rgb(${hexToRgb(to)
    .map((c, i) => Math.round(a[i] + (c - a[i]) * amount))
    .join(',')})`
}

// Region edges: a paler tint on the dark globe, a deeper shade on the light one.
function edgeColor(hex) {
  return props.isDark ? mixHex(hex, '#ffffff', 0.45) : mixHex(hex, '#0c1f17', 0.45)
}

function clamp(v, lo, hi) {
  return v < lo ? lo : v > hi ? hi : v
}

// ----- living surface for the raised column --------------------------------
// The single highlighted column gets a procedurally-animated surface keyed to
// its biome: water ripples with foam, sand drifts in the wind, forest canopy
// dapples, grass gusts, tundra twinkles, peri-urban scans. Generated as one
// shared StyleImage that MapLibre re-uploads each frame — no image assets, and
// only ever one object animates at a time (only the selected column uses it).
const TEXTURE_FAMILY = {
  tropical_rainforest: 'forest',
  temperate_forest: 'forest',
  boreal_forest: 'forest',
  mangrove: 'water',
  wetland: 'water',
  freshwater: 'water',
  temperate_grassland: 'grass',
  cropland: 'grass',
  desert: 'sand',
  tundra: 'ice',
  peri_urban: 'urban',
}
const TEX_ID = 'living-column-tex'
// Must be a power of two: other sizes blur in the sprite atlas and make the
// pattern reset at every map-tile boundary, drawing seam lines on the column.
// Registered at pixelRatio 2 on sharp screens, so it displays at 256 CSS px but
// carries 512 px of real detail — crisp on the big top face instead of smeared.
// Ordinary screens can't resolve that: the surplus detail turned into rings of
// moire across the top, so there it is shown pixel for pixel.
const TEX_SIZE = 512
const TEX_PIXEL_RATIO = window.devicePixelRatio >= 1.5 ? 2 : 1
const TAU = Math.PI * 2
let texActive = false
let texSupported = false
let texLastTs = 0

function hexToRgb(hex) {
  const h = (hex || '#2dd4bf').replace('#', '')
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)]
}

// Deterministic integer hash → [0,1), so the noise lattice below wraps cleanly.
function hash2(x, y, seed) {
  let h = (Math.imul(x, 374761393) + Math.imul(y, 668265263) + Math.imul(seed, 1440662683)) | 0
  h = Math.imul(h ^ (h >>> 13), 1274126177)
  h ^= h >>> 16
  return (h >>> 0) / 4294967296
}

// Interpolated sine LUT: paintTexture evaluates several hundred thousand sines
// per frame, where Math.sin alone would blow the frame budget.
const SIN_N = 4096
const SIN_LUT = new Float32Array(SIN_N)
for (let i = 0; i < SIN_N; i++) SIN_LUT[i] = Math.sin((i / SIN_N) * TAU)
function fsin(x) {
  let p = x * (SIN_N / TAU)
  p -= Math.floor(p / SIN_N) * SIN_N
  const i0 = p | 0
  const fr = p - i0
  const a = SIN_LUT[i0 & (SIN_N - 1)]
  return a + (SIN_LUT[(i0 + 1) & (SIN_N - 1)] - a) * fr
}

// Multi-octave value noise whose every octave lattice wraps at the texture
// border, so the field tiles seamlessly. Built once (lazily, on first use);
// the per-frame animation *scrolls* this static field, which preserves the
// tiling for free instead of recomputing noise per pixel.
let noiseField = null
// Static per-pixel speckle (sand grain, grass flecks, ice sparkle phases) —
// hashed once here instead of per pixel per frame.
let grainField = null
// Ridged turbulence whose octave weights *grow* with frequency — bright lacy
// creases at leaf-cluster scale that survive heavy zoom (the smooth field
// above turns to fog up close). The forest canopy reads from this one.
let leafField = null
function ensureTexFields() {
  if (noiseField) return
  noiseField = buildField(TEX_SIZE, [
    [4, 1, 0],
    [8, 0.55, 1],
    [16, 0.3025, 2],
    [32, 0.166, 3],
  ])
  leafField = buildField(
    TEX_SIZE,
    [
      [8, 0.45, 6],
      [16, 0.7, 7],
      [32, 1, 8],
      [64, 0.45, 9],
    ],
    true,
  )
  grainField = new Float32Array(TEX_SIZE * TEX_SIZE)
  let i = 0
  for (let y = 0; y < TEX_SIZE; y++) {
    for (let x = 0; x < TEX_SIZE; x++, i++) grainField[i] = hash2(x, y, 5) - 0.5
  }
}
// Sum smoothstep-bilinear value-noise octaves; every lattice wraps at the
// tile border so the field tiles seamlessly. `ridged` folds each octave into
// a crease (|2n-1|) before summing — turbulence instead of smooth blobs.
function buildField(size, octaves, ridged) {
  const field = new Float32Array(size * size)
  let total = 0
  for (const [period, amp, seed] of octaves) {
    for (let y = 0; y < size; y++) {
      const fy = (y * period) / size
      const y0 = fy | 0
      const y1 = (y0 + 1) % period
      const ty = fy - y0
      const sy = ty * ty * (3 - 2 * ty)
      for (let x = 0; x < size; x++) {
        const fx = (x * period) / size
        const x0 = fx | 0
        const x1 = (x0 + 1) % period
        const tx = fx - x0
        const sx = tx * tx * (3 - 2 * tx)
        const top = hash2(x0, y0, seed) * (1 - sx) + hash2(x1, y0, seed) * sx
        const bot = hash2(x0, y1, seed) * (1 - sx) + hash2(x1, y1, seed) * sx
        const val = top + (bot - top) * sy
        field[y * size + x] += (ridged ? Math.abs(2 * val - 1) : val) * amp
      }
    }
    total += amp
  }
  for (let i = 0; i < field.length; i++) field[i] /= total
  return field
}

// Bilinear sample of the noise field at (u, v) in tile units, wrapping both
// axes — so callers may scroll/scale freely (integer scales stay seamless).
function sampleField(f, u, v) {
  const size = TEX_SIZE
  const x = (u - Math.floor(u)) * size
  const y = (v - Math.floor(v)) * size
  const x0 = x | 0
  const y0 = y | 0
  const x1 = (x0 + 1) % size
  const y1 = (y0 + 1) % size
  const tx = x - x0
  const ty = y - y0
  const top = f[y0 * size + x0] * (1 - tx) + f[y0 * size + x1] * tx
  const bot = f[y1 * size + x0] * (1 - tx) + f[y1 * size + x1] * tx
  return top + (bot - top) * ty
}
function noise(u, v) {
  return sampleField(noiseField, u, v)
}
function leafNoise(u, v) {
  return sampleField(leafField, u, v)
}

// Paint one frame of the biome surface into an RGBA buffer. `m` modulates the
// biome colour's brightness (the moving relief); `hi` blends toward white for
// crests / glints / sparkles; `tint` shifts the hue (denser foliage leans
// greener in the forest). Every spatial wave runs an integer number of
// cycles per tile (TAU * k * u) and every noise lookup wraps, so the image
// repeats with no visible border. `phase`/`step` allow painting only every
// step-th row, so the caller can interlace updates across ticks.
function paintTexture(data, size, t, family, rgb, phase = 0, step = 1) {
  const [r, g, b] = rgb
  for (let y = phase; y < size; y += step) {
    const v = y / size
    for (let x = 0; x < size; x++) {
      const i = (y * size + x) * 4
      const u = x / size
      let m = 1
      let hi = 0
      let tint = 0
      switch (family) {
        case 'water': {
          // Two crossing wave trains, bent by a slowly drifting swell, with
          // foam on the crests and fine glints riding the swell.
          const swell = noise(u * 2 + t * 0.02, v * 2 - t * 0.012)
          const w1 = fsin(TAU * (3 * u + v) + t * 1.1 + swell * 4)
          const w2 = fsin(TAU * (u - 2 * v) - t * 0.8 + swell * 3)
          const wave = (w1 + 0.7 * w2) / 1.7
          m = 0.6 + 0.26 * wave + 0.3 * (swell - 0.5)
          hi = Math.max(0, wave - 0.72) * 1.6 + Math.max(0, swell - 0.78) * 1.5
          hi += Math.max(0, fsin(TAU * (8 * u + 6 * v) + t * 2.1 + swell * 6) - 0.93) * 0.9
          break
        }
        case 'sand': {
          // Sharp ripple crests (1-|sin|) at two scales over broad dune light,
          // drifting slowly, plus a static grain speckle.
          const warp = noise(u + t * 0.015, v)
          const dune = noise(u * 2 - t * 0.05, v * 2)
          const ridge = 1 - Math.abs(fsin(TAU * (5 * u + 2 * v) + warp * 5 + t * 0.4))
          const fine = 1 - Math.abs(fsin(TAU * (13 * u + 4 * v) + warp * 7 - t * 0.25))
          m =
            0.7 +
            0.32 * (dune - 0.5) +
            0.2 * (ridge - 0.45) +
            0.1 * (fine - 0.5) +
            grainField[i >> 2] * 0.05
          break
        }
        case 'forest': {
          // Windswept canopy: ridged leafy clumps (creases, not round blobs)
          // with two gust fronts sweeping across them — the same moving-wave
          // feel as water and sand, but green, grainy and a touch slower.
          const clump = noise(u * 3, v * 3 + t * 0.012)
          // Clump-warped sample bends the leaf lattice so no grid axis shows.
          const leaf = 1 - leafNoise(u * 2 + clump * 0.09, v * 2 - clump * 0.06 + t * 0.004)
          const gust = fsin(TAU * (2 * u + 3 * v) - t * 1.5 + clump * 5)
          const sway = fsin(TAU * (u - 2 * v) - t + leaf * 3)
          const wind = (gust + 0.6 * sway) / 1.6
          m =
            0.55 +
            0.28 * (clump - 0.5) +
            0.55 * (leaf - 0.55) +
            (0.08 + 0.12 * leaf) * wind +
            grainField[i >> 2] * 0.08
          tint = (clump - 0.5) * 0.7
          hi = Math.max(0, wind * leaf - 0.55) * 0.7 // leaves flash on the crests
          break
        }
        case 'grass': {
          // Fine streaky tufts plus blade-scale flecks; a noise-bent gust
          // front sweeps across them.
          const tuft = noise(u * 6, v * 2 + t * 0.01)
          const bend = noise(u, v)
          const gust = fsin(TAU * (2 * u + v) - t * 1.4 + bend * 2.5)
          m =
            0.66 +
            0.2 * (tuft - 0.5) * (1.3 + gust) +
            0.14 * gust +
            grainField[(y >> 3) * size + (x >> 1)] * 0.08
          break
        }
        case 'ice': {
          const sheet = noise(u * 2 + t * 0.008, v * 2)
          const vein = noise(u * 4, v * 4 - t * 0.006)
          m = 0.8 + 0.22 * (sheet - 0.5) + 0.12 * (vein - 0.5)
          const sp = grainField[(y >> 1) * size + (x >> 1)] + 0.5
          if (sp > 0.985) hi = Math.max(0, fsin(t * 2.5 + sp * 700) - 0.55) * 1.4 // twinkles
          break
        }
        case 'urban': {
          const cell = size >> 4 // 16 blocks per tile edge — divides evenly, no seam
          const pad = cell >> 2
          const gx = x % cell
          const gy = y % cell
          const lit = hash2((x / cell) | 0, (y / cell) | 0, 11 + ((t * 0.5) | 0))
          m = 0.6
          if (gx < 2 || gy < 2) m += 0.22 // street grid
          else if (gx >= pad && gx < cell - pad && gy >= pad && gy < cell - pad && lit > 0.72)
            m += 0.16 // lit blocks
          m += 0.08 * fsin(TAU * 2 * v - t * 1.3) // scan line
          break
        }
      }
      m = clamp(m, 0.22, 1.4)
      const f = hi > 0 ? Math.min(1, hi) : 0
      // tint trades red against green, so foliage patches lean deeper-green
      // or olive instead of the whole canopy sharing one flat hue.
      const mr = m * (1 - tint * 0.35)
      const mg = m * (1 + tint * 0.3)
      data[i] = Math.min(255, r * mr + (255 - r * mr) * f)
      data[i + 1] = Math.min(255, g * mg + (255 - g * mg) * f)
      data[i + 2] = Math.min(255, b * m + (255 - b * m) * f)
      data[i + 3] = 255
    }
  }
}

// One shared animated image. MapLibre calls render() each map frame; returning
// true re-uploads the texture. We throttle to ~22fps (plenty for these slow
// drifts at 512px) and idle (false) whenever no column is raised, so an
// unselected globe does no texture work.
const livingTex = {
  width: TEX_SIZE,
  height: TEX_SIZE,
  data: new Uint8Array(TEX_SIZE * TEX_SIZE * 4),
  family: 'forest',
  rgb: [45, 212, 191],
  clock: 0,
  dirty: true,
  frame: 0,
  render() {
    if (!texActive) return false
    const now = performance.now()
    if (now - texLastTs < 45) return false
    // Own clock, advancing at most ~one tick per paint: on a slow device the
    // interlaced halves below would otherwise be painted far apart in time and
    // show up as scan lines. The drift slows down there instead.
    this.clock += Math.min(now - texLastTs, 60) / 1000
    texLastTs = now
    ensureTexFields()
    const t = this.clock
    if (this.dirty) {
      // Full repaint when the selection's family/colour changes.
      paintTexture(this.data, TEX_SIZE, t, this.family, this.rgb)
      this.dirty = false
    } else {
      // Interlace: repaint alternating rows. The drifts are slow enough that
      // half-tick row staleness is invisible, and it halves the paint cost.
      this.frame ^= 1
      paintTexture(this.data, TEX_SIZE, t, this.family, this.rgb, this.frame, 2)
    }
    return true
  },
}

// Basemap: OpenFreeMap — free OpenMapTiles vector tiles, no API key, no
// sign-up, no usage limits. Its Dark and Positron styles are the open designs
// CARTO's dark/light basemaps are built on, so the globe keeps its look. Both
// themes share one tile source; they are merged into the map side by side and
// the theme toggle only flips which set is visible.
const BASEMAP_STYLES = {
  dark: 'https://tiles.openfreemap.org/styles/dark',
  light: 'https://tiles.openfreemap.org/styles/positron',
}
let basemapLayers = [] // [{ id, theme }]

async function loadBasemap() {
  const styles = await Promise.all(
    Object.entries(BASEMAP_STYLES).map(async ([theme, url]) => {
      const res = await fetch(url)
      if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`)
      return [theme, await res.json()]
    }),
  )
  const sources = {}
  const layers = []
  for (const [theme, style] of styles) {
    Object.assign(sources, style.sources)
    for (const layer of style.layers) {
      // No labels or sprite patterns (like the old *_nolabels raster tiles) —
      // the overlays and the info panel carry the names.
      if (layer.type === 'symbol' || layer.paint?.['fill-pattern']) continue
      layers.push({ ...layer, id: `basemap-${theme}-${layer.id}`, theme })
    }
  }
  return { sources, layers }
}

function addBasemap(basemap) {
  if (!map || !basemap) return
  for (const [id, source] of Object.entries(basemap.sources)) {
    if (!map.getSource(id)) map.addSource(id, source)
  }
  // Slot the basemap right above the 'space' background, under every overlay.
  const beforeId = map.getStyle().layers.find((l) => l.id !== 'space')?.id
  for (const { theme, ...layer } of basemap.layers) {
    map.addLayer(layer, beforeId)
    basemapLayers.push({ id: layer.id, theme })
  }
  tintBasemap()
  applyBasemapTheme()
}

// Water and bare land get their own colours, so the globe reads as an ocean
// planet instead of the basemap's flat grey.
const EARTH = {
  dark: { water: '#0b2a40', land: '#16221f' },
  light: { water: '#bcdcea', land: '#eef1e8' },
}
function tintBasemap() {
  for (const { id, theme } of basemapLayers) {
    const layer = map.getLayer(id)
    if (layer?.type === 'background') {
      map.setPaintProperty(id, 'background-color', EARTH[theme].land)
    } else if (layer?.type === 'fill' && layer.sourceLayer === 'water') {
      map.setPaintProperty(id, 'fill-color', EARTH[theme].water)
    }
  }
}

// The real shape of every biome, painted softly across the continents. Purely
// a backdrop: only the named regions above it are clickable and valued. Built
// by scripts/build-biome-land.py from the RESOLVE ecoregions.
async function loadBiomeLand() {
  const res = await fetch('/biome-land.json')
  if (!res.ok) throw new Error(`biome-land.json: HTTP ${res.status}`)
  return res.json()
}
const LAND_LAYERS = ['biome-land-fill', 'biome-land-edge']

function addBiomeLand(data) {
  if (!map || !data || map.getSource('biome-land')) return
  map.addSource('biome-land', { type: 'geojson', data, tolerance: 0.2 })
  // One fill and one line layer for all biomes, coloured per feature: a layer
  // per biome would cost eleven times the draw calls on every frame.
  map.addLayer({
    id: 'biome-land-fill',
    type: 'fill',
    source: 'biome-land',
    paint: { 'fill-antialias': false },
  })
  // Neighbouring ecoregions don't quite meet in the source data. An edge of
  // constant ground width (~0.6 degrees) in the same opaque colour closes the
  // cracks; where it spills over a coast, the basemap's water covers it.
  map.addLayer({
    id: 'biome-land-edge',
    type: 'line',
    source: 'biome-land',
    paint: { 'line-width': ['interpolate', ['exponential', 2], ['zoom'], 0, 0.85, 7, 109] },
  })
  placeBiomeLand()
  applyVisibility()
}

// Slot the cover between the active basemap's bare land and its water, so
// coasts, lakes and borders stay crisp on top of it. Both themes' basemaps are
// stacked in one style, so the slot moves when the theme changes.
function placeBiomeLand() {
  if (!map.getSource('biome-land')) return
  const theme = props.isDark ? 'dark' : 'light'
  const water = basemapLayers.find(
    (l) => l.theme === theme && map.getLayer(l.id)?.sourceLayer === 'water',
  )
  const beforeId = water?.id ?? props.layers.map((l) => `${l.id}-glow`).find((id) => map.getLayer(id))
  for (const id of LAND_LAYERS) map.moveLayer(id, beforeId)
}

function paintBiomeLand() {
  if (!map.getSource('biome-land')) return
  const bare = EARTH[props.isDark ? 'dark' : 'light'].land
  const tint = props.colorfulEarth
    ? (LAND_TINT[props.displayStyle] ?? LAND_TINT.polygons)
    : LAND_HINT
  const keys = Object.keys(BIOME_META)
  const color = [
    'match',
    ['get', 'biome_key'],
    ...keys.flatMap((key) => [key, mixHex(bare, biomeColor(key), tint)]),
    bare,
  ]
  map.setPaintProperty('biome-land-fill', 'fill-color', color)
  map.setPaintProperty('biome-land-edge', 'line-color', color)
  const shown = keys.filter((key) => props.visibleLayers[key])
  for (const id of LAND_LAYERS) {
    map.setFilter(id, ['in', ['get', 'biome_key'], ['literal', shown]])
  }
}

function applyBasemapTheme() {
  const theme = props.isDark ? 'dark' : 'light'
  for (const { id, theme: t } of basemapLayers) {
    if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', t === theme ? 'visible' : 'none')
  }
  placeBiomeLand()
  paintBiomeLand()
}

function skyFor(dark) {
  // A thin blue rim of air around the planet, fading as the camera moves in.
  const air = ['interpolate', ['linear'], ['zoom'], 0, 0.7, 3, 0.45, 6, 0]
  return dark
    ? {
        'atmosphere-blend': air,
        'sky-color': '#0a1422',
        'sky-horizon-blend': 0.5,
        'horizon-color': '#163a5e',
        'horizon-fog-blend': 0.6,
        'fog-color': '#091523',
        'fog-ground-blend': 0.4,
      }
    : {
        'atmosphere-blend': air,
        'sky-color': '#cfe6f5',
        'sky-horizon-blend': 0.5,
        'horizon-color': '#9fc4dd',
        'horizon-fog-blend': 0.6,
        'fog-color': '#dbeaf2',
        'fog-ground-blend': 0.4,
      }
}

function buildStyle(dark) {
  return {
    version: 8,
    projection: { type: 'globe' },
    // Gentler than the default directional light, so adjacent wall facets of
    // the extruded value column don't step in brightness at every vertex.
    light: { anchor: 'viewport', color: '#ffffff', intensity: 0.3 },
    // The OpenFreeMap basemap is added once its styles arrive (see addBasemap),
    // so the globe and overlays render without waiting on it.
    sources: {},
    layers: [
      { id: 'space', type: 'background', paint: { 'background-color': dark ? '#05070d' : '#dfeaf0' } },
    ],
  }
}

function addThematicLayers() {
  for (const l of props.layers) {
    const srcId = `layer-${l.id}`
    if (!map.getSource(srcId)) {
      map.addSource(srcId, { type: 'geojson', data: l.geojson, promoteId: 'regionId' })
      layerData[l.id] = l.geojson
    }
    // soft outer glow (under), translucent fill, contrasting outline (over)
    map.addLayer({
      id: `${l.id}-glow`,
      type: 'line',
      source: srcId,
      paint: { 'line-color': l.color, 'line-width': 9, 'line-blur': 9, 'line-opacity': 0.45 },
    })
    map.addLayer({
      id: `${l.id}-fill`,
      type: 'fill',
      source: srcId,
      paint: { 'fill-color': l.color, 'fill-opacity': REGION_FILL },
    })
    map.addLayer({
      id: `${l.id}-line`,
      type: 'line',
      source: srcId,
      paint: { 'line-color': edgeColor(l.color), 'line-width': REGION_LINE, 'line-opacity': 0.9 },
    })

    // Every biome layer is real -> clicking any region drives its valuation.
    if (l.kind === 'real') {
      const fillId = `${l.id}-fill`
      map.on('click', fillId, (e) => {
        const f = e.features && e.features[0]
        if (!f) return
        const region = props.regions.find((r) => r.id === f.properties.regionId)
        if (region) emit('select', region)
      })
      map.on('mouseenter', fillId, () => {
        map.getCanvas().style.cursor = 'pointer'
      })
      map.on('mouseleave', fillId, () => {
        map.getCanvas().style.cursor = ''
      })
    }
  }
  // Value bubbles use a single points source (one Point per region).
  if (!map.getSource('region-points')) {
    map.addSource('region-points', { type: 'geojson', data: visiblePointData(), promoteId: 'regionId' })
  }
  map.addLayer({
    id: 'region-bubbles',
    type: 'circle',
    source: 'region-points',
    paint: {
      'circle-radius': ['get', 'r'],
      'circle-color': ['get', 'color'],
      'circle-opacity': 0.45,
      'circle-stroke-color': ['get', 'color'],
      'circle-stroke-width': 1.4,
      'circle-stroke-opacity': 0.95,
    },
  })
  map.on('click', 'region-bubbles', (e) => {
    const f = e.features && e.features[0]
    if (!f) return
    const region = props.regions.find((r) => r.id === f.properties.regionId)
    if (region) emit('select', region)
  })
  map.on('mouseenter', 'region-bubbles', () => {
    map.getCanvas().style.cursor = 'pointer'
  })
  map.on('mouseleave', 'region-bubbles', () => {
    map.getCanvas().style.cursor = ''
  })

  addSelectionLayers()
  applyVisibility()
  // If a region was already selected before the style finished loading, raise it.
  if (props.selected) updateSelection(props.selected)
}

// The selected region becomes a luminous 3D column — its height encodes the
// Total Ecosystem Value, making the balance-sheet metaphor literal. A bright
// footprint ring keeps the selection legible even where extrusions aren't drawn.
function addSelectionLayers() {
  if (!map.getSource('selected-src')) {
    // maxzoom 0 keeps this one feature in a single (overzoomed) tile. Tiled
    // geometry restarts the wall texture coordinate at every tile split and
    // draws ghost interior walls through the translucent volume — both read
    // as vertical border lines on the column.
    map.addSource('selected-src', { type: 'geojson', data: EMPTY_FC, maxzoom: 0 })
  }
  // Register the shared animated surface once. If unsupported, the column simply
  // falls back to its flat biome colour.
  try {
    if (!(map.hasImage && map.hasImage(TEX_ID))) {
      map.addImage(TEX_ID, livingTex, { pixelRatio: TEX_PIXEL_RATIO })
    }
    texSupported = true
  } catch (_) {
    texSupported = false
  }
  try {
    // Fully opaque: any translucency lets the far walls and their top edges
    // ghost through the near ones, which reads as stray diagonal streaks and
    // extra borders on the column.
    for (const id of WALL_BANDS) {
      map.addLayer({
        id,
        type: 'fill-extrusion',
        source: 'selected-src',
        paint: {
          'fill-extrusion-height': 0,
          'fill-extrusion-base': 0,
          'fill-extrusion-opacity': 1,
          'fill-extrusion-vertical-gradient': false,
        },
      })
    }
    // The living surface lies on top as a sheet of its own. A pattern on the
    // body itself would also wrap around the walls, repeating at every corner.
    map.addLayer({
      id: 'selected-surface',
      type: 'fill-extrusion',
      source: 'selected-src',
      layout: { visibility: 'none' },
      paint: {
        'fill-extrusion-color': column.color,
        'fill-extrusion-height': 0,
        'fill-extrusion-base': 0,
        'fill-extrusion-opacity': 1,
        'fill-extrusion-vertical-gradient': false,
      },
    })
  } catch (_) {
    /* fill-extrusion unsupported on this build — the ring still marks it */
  }
  map.addLayer({
    id: 'selected-ring',
    type: 'line',
    source: 'selected-src',
    paint: {
      'line-color': column.color,
      'line-width': 2.4,
      'line-opacity': 0.95,
      'line-blur': 0.4,
    },
  })
}

// 0..1 prominence for a region's column, from its annual TEV vs the catalogue
// max (sqrt-compressed so mid-value regions still read). Custom search areas
// carry no pre-computed value, so they rise to a neutral mid height.
function valueWeight(region) {
  const v = region?.total_ecosystem_value_per_year
  if (v == null) return 0.5
  const max = Math.max(...props.regions.map((r) => r.total_ecosystem_value_per_year || 0), 1)
  return clamp(Math.sqrt(v) / Math.sqrt(max), 0, 1)
}

// Raise (or lower) the value column to match the selected region, and tilt the
// camera so the column reads as 3D. Passing null lowers and clears it.
function updateSelection(region) {
  if (!map || !map.getSource('selected-src')) return
  const geom = region && (region.geojson || region.geometry)
  if (!geom) {
    hasSelection = false
    selectionActive.value = false
    column.target = 0 // tween down; the source clears once it bottoms out
    try {
      const zoom = flownTo === null ? map.getZoom() : zoomFor(Math.min(flownTo, REST_ZOOM))
      flownTo = null
      map.easeTo({ pitch: 0, zoom, duration: 900, essential: true })
    } catch (_) {
      /* ignore */
    }
    return
  }

  column.color = biomeColor(region.biome_key)
  if (map.getLayer('selected-surface')) {
    WALL_BANDS.forEach((id, i) => {
      const up = i / (WALL_BANDS.length - 1)
      const shade = WALL_SHADE.ground + (WALL_SHADE.top - WALL_SHADE.ground) * up
      map.setPaintProperty(id, 'fill-extrusion-color', mixHex('#04100c', column.color, shade))
    })
    map.setPaintProperty('selected-surface', 'fill-extrusion-color', column.color)
    // The ground ring shows through the translucent top face as a stray inner
    // border while the column is up — keep it only for the no-extrusion fallback.
    map.setPaintProperty('selected-ring', 'line-opacity', 0)
    // Wrap the raised column in its biome's living surface (only this one object
    // animates). Colour is baked into the texture, so it tints to the biome.
    if (texSupported) {
      livingTex.family = TEXTURE_FAMILY[region.biome_key] ?? 'forest'
      livingTex.rgb = hexToRgb(column.color)
      livingTex.dirty = true
      texActive = true
      map.setPaintProperty('selected-surface', 'fill-extrusion-pattern', TEX_ID)
      map.setLayoutProperty('selected-surface', 'visibility', 'visible')
    }
  }
  map.setPaintProperty('selected-ring', 'line-color', column.color)
  map.getSource('selected-src').setData({
    type: 'FeatureCollection',
    features: [{ type: 'Feature', properties: {}, geometry: geom }],
  })
  column.target = COLUMN_MIN_H + valueWeight(region) * (COLUMN_MAX_H - COLUMN_MIN_H)

  hasSelection = true
  selectionActive.value = true
  const view = frameOf(geom)
  const c = view?.center ?? centroid(geom)
  // Fly closer to small regions, or mangrove strips and lakes stay specks.
  const closeUp = view ? clamp(Math.log2(FRAME_SPAN / view.span), REST_ZOOM, CLOSE_ZOOM) : REST_ZOOM
  if (c) {
    try {
      const zoom = zoomFor(closeUp)
      flownTo = zoom
      map.easeTo({
        center: c,
        zoom,
        pitch: 52,
        duration: 1300,
        essential: true,
      })
    } catch (_) {
      /* ignore */
    }
  }
}

function setColumnHeight(h) {
  WALL_BANDS.forEach((id, i) => {
    map.setPaintProperty(id, 'fill-extrusion-base', (h * i) / WALL_BANDS.length)
    map.setPaintProperty(id, 'fill-extrusion-height', (h * (i + 1)) / WALL_BANDS.length)
  })
  // Base = height: a sheet without sides, so its pattern never shows on an edge.
  map.setPaintProperty('selected-surface', 'fill-extrusion-base', h + SURFACE_M)
  map.setPaintProperty('selected-surface', 'fill-extrusion-height', h + SURFACE_M)
}

// Frame-rate-independent easing of the column height toward its target.
function tweenColumn(dt) {
  if (!map.getLayer('selected-surface')) return
  const k = Math.min(1, dt * 5.5)
  const next = column.h + (column.target - column.h) * k
  // Snap-and-clear once a lowering column has effectively bottomed out — the
  // living surface keeps moving during the descent, then idles here.
  if (column.target === 0 && next < 200) {
    if (column.h !== 0) {
      column.h = 0
      setColumnHeight(0)
      if (texActive) {
        texActive = false
        map.setLayoutProperty('selected-surface', 'visibility', 'none')
      }
      if (map.getLayer('selected-ring')) {
        map.setPaintProperty('selected-ring', 'line-opacity', 0.95)
      }
      const src = map.getSource('selected-src')
      if (src) src.setData(EMPTY_FC)
    }
    return
  }
  if (Math.abs(next - column.h) >= 1) {
    column.h = next
    setColumnHeight(Math.max(0, next))
  }
}

// Subtle "life": breathe each visible biome overlay on a slow sine, offset per
// biome so they shimmer out of phase (alive, not a synchronised global flash).
// Wet biomes get a faint faster harmonic suggesting moving water. Throttled to
// ~18fps so the paint-property churn stays cheap.
function updateBiomeLife(ts) {
  if (props.displayStyle === 'bubbles') return
  if (ts - lastLifeTs < 55) return
  lastLifeTs = ts
  const t = ts / 1000
  const fill = props.displayStyle === 'polygons'
  let i = 0
  for (const l of props.layers) {
    if (!props.visibleLayers[l.id]) {
      i++
      continue
    }
    const vit = BIOME_VITALITY[l.id] ?? 0.5
    const phase = i * 0.7
    const breath = Math.sin(t * 0.5 + phase)
    const shimmer = WATER_BIOMES.has(l.id) ? Math.sin(t * 1.7 + phase) : 0
    if (map.getLayer(`${l.id}-glow`)) {
      const o = 0.45 + vit * 0.1 * breath + 0.04 * shimmer
      map.setPaintProperty(`${l.id}-glow`, 'line-opacity', clamp(o, 0.2, 0.7))
    }
    if (fill && map.getLayer(`${l.id}-fill`)) {
      const o = REGION_FILL * (1 + vit * 0.22 * breath + 0.1 * shimmer)
      map.setPaintProperty(`${l.id}-fill`, 'fill-opacity', clamp(o, 0.3, 0.62))
    }
    i++
  }
}

// Points filtered to the currently-visible biomes (drives bubbles).
function visiblePointData() {
  return {
    type: 'FeatureCollection',
    features: (props.points.features || []).filter(
      (f) => props.visibleLayers[f.properties.biome_key],
    ),
  }
}

function updatePoints() {
  const src = map && map.getSource('region-points')
  if (src) src.setData(visiblePointData())
}

// The parent swaps each layer's geometry — Outline mode switches to the
// detailed RESOLVE ecoregions once they've lazy-loaded, and back again. The
// sources were only ever filled at load, so Outline kept drawing the coarse
// catalogue shapes. Push changed geometry into the existing sources.
const layerData = {} // id -> geojson currently in the source
function syncLayerData() {
  if (!map) return
  for (const l of props.layers) {
    const src = map.getSource(`layer-${l.id}`)
    if (!src || layerData[l.id] === l.geojson) continue
    src.setData(l.geojson)
    layerData[l.id] = l.geojson
  }
}

// Visibility is the product of the active display style and the per-biome toggles.
function applyVisibility() {
  if (!map) return
  const style = props.displayStyle
  for (const l of props.layers) {
    const show = (style === 'polygons' || style === 'outline') && props.visibleLayers[l.id]
    const v = show ? 'visible' : 'none'
    if (map.getLayer(`${l.id}-glow`)) map.setLayoutProperty(`${l.id}-glow`, 'visibility', v)
    if (map.getLayer(`${l.id}-line`)) {
      map.setLayoutProperty(`${l.id}-line`, 'visibility', v)
      map.setPaintProperty(`${l.id}-line`, 'line-width', style === 'outline' ? 2.5 : REGION_LINE)
      map.setPaintProperty(`${l.id}-line`, 'line-opacity', style === 'outline' ? 1.0 : 0.9)
    }
    if (map.getLayer(`${l.id}-fill`)) {
      map.setLayoutProperty(`${l.id}-fill`, 'visibility', v)
      map.setPaintProperty(`${l.id}-fill`, 'fill-opacity', style === 'outline' ? 0 : REGION_FILL)
    }
  }
  paintBiomeLand()
  if (map.getLayer('region-bubbles')) {
    map.setLayoutProperty('region-bubbles', 'visibility', style === 'bubbles' ? 'visible' : 'none')
  }
  updatePoints()
}

// ----- auto-spin -----------------------------------------------------------
function frame(ts) {
  if (map) {
    const dt = lastTs ? (ts - lastTs) / 1000 : 0
    lastTs = ts
    // Auto-spin idles while the user interacts or a region is focused in 3D.
    if (spinning.value && !interacting && !hasSelection && map.getZoom() < 3.6) {
      const c = map.getCenter()
      c.lng -= dt * 3.2 // ~deg/sec -> a full revolution in ~110s
      map.jumpTo({ center: c })
    }
    tweenColumn(dt)
    updateBiomeLife(ts)
  }
  rafId = requestAnimationFrame(frame)
}

function pauseSpinTemporarily() {
  interacting = true
  if (resumeTimer) clearTimeout(resumeTimer)
  resumeTimer = setTimeout(() => {
    interacting = false
  }, 2800)
}

function toggleSpin() {
  spinning.value = !spinning.value
}

function updateTheme() {
  if (!map) return
  applyBasemapTheme()
  for (const l of props.layers) {
    if (map.getLayer(`${l.id}-line`)) {
      map.setPaintProperty(`${l.id}-line`, 'line-color', edgeColor(l.color))
    }
  }
  if (map.getLayer('space')) {
    map.setPaintProperty('space', 'background-color', props.isDark ? '#05070d' : '#dfeaf0')
  }
  try {
    map.setSky(skyFor(props.isDark))
  } catch (_) {
    /* setSky unsupported on this build — ignore */
  }
}

// Resting zoom at which the globe fills about three quarters of the shorter side
// of the stage. The globe is ~430px across at zoom 1.6 and doubles per level.
function restingZoom() {
  const side = Math.min(mapEl.value?.clientWidth || 0, mapEl.value?.clientHeight || 0)
  if (!side) return 1.6
  return clamp(1.6 + Math.log2((side * 0.74) / 430), 1, 2.6)
}

onMounted(() => {
  basemapLayers = []
  const land = loadBiomeLand().catch((err) => {
    console.warn('Biome cover unavailable, showing the regions without it:', err)
    return null
  })
  const basemap = loadBasemap().catch((err) => {
    console.warn('Basemap unavailable, showing the globe without it:', err)
    return null
  })

  map = new maplibregl.Map({
    container: mapEl.value,
    style: buildStyle(props.isDark),
    center: [-30, 12],
    zoom: restingZoom(),
    minZoom: 0.5,
    maxZoom: 7,
    attributionControl: { compact: true },
    dragRotate: false,
  })

  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')

  // Pause auto-spin while the user is interacting, resume after a short idle.
  for (const ev of ['mousedown', 'touchstart', 'wheel', 'dragstart', 'zoomstart']) {
    map.on(ev, pauseSpinTemporarily)
  }

  map.on('load', () => {
    try {
      map.setProjection({ type: 'globe' })
    } catch (_) {
      /* older builds read projection from the style */
    }
    try {
      map.setSky(skyFor(props.isDark))
    } catch (_) {
      /* ignore */
    }
    addThematicLayers()
    basemap.then(addBasemap)
    land.then(addBiomeLand)
  })

  rafId = requestAnimationFrame(frame)
})

onBeforeUnmount(() => {
  if (rafId) cancelAnimationFrame(rafId)
  if (resumeTimer) clearTimeout(resumeTimer)
  if (map) map.remove()
  map = null
})

watch(() => props.visibleLayers, applyVisibility, { deep: true })
watch(() => props.displayStyle, applyVisibility)
watch(() => props.colorfulEarth, () => map && paintBiomeLand())
watch(() => props.points, updatePoints)
watch(() => props.layers, syncLayerData)
watch(() => props.isDark, updateTheme)
watch(() => props.selected, (region) => updateSelection(region))
</script>

<template>
  <div class="globe-wrap">
    <div ref="mapEl" class="globe"></div>
    <button
      class="spin-toggle"
      :class="{ active: spinning }"
      :aria-pressed="spinning"
      @click="toggleSpin"
      :title="spinning ? t('globe.pause') : t('globe.resume')"
    >
      <span class="spin-dot" aria-hidden="true"></span>
      {{ spinning ? t('globe.spinning') : t('globe.paused') }}
    </button>
    <transition name="cap">
      <div v-if="selectionActive" class="column-cap" aria-hidden="true">
        <span class="column-cap-bar"></span>
        {{ t('globe.columnCaption') }}
      </div>
    </transition>
  </div>
</template>

<style scoped>
.globe-wrap {
  position: absolute;
  inset: 0;
}
.globe {
  position: absolute;
  inset: 0;
  height: 100%;
  width: 100%;
  background: radial-gradient(circle at 50% 40%, var(--globe-core), var(--space) 70%);
}

.spin-toggle {
  position: absolute;
  left: 18px;
  top: var(--map-ctrl-top);
  z-index: 900;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 7px 13px;
  border-radius: 999px;
  background: var(--bg-glass);
  border: 1px solid var(--border);
  color: var(--text-muted);
  font-size: 0.76rem;
  font-weight: 600;
  letter-spacing: 0.3px;
  cursor: pointer;
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  box-shadow: var(--shadow-soft);
  transition: color 0.18s var(--ease), border-color 0.18s var(--ease);
}
.spin-toggle:hover {
  color: var(--text);
  border-color: var(--accent);
}
.spin-toggle.active {
  color: var(--accent);
}
.spin-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 8px currentColor;
}
.spin-toggle.active .spin-dot {
  animation: spin-pulse 1.6s infinite var(--ease);
}
@keyframes spin-pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.35;
  }
}

/* Explains the 3D column metaphor while a region is raised. Centred in the
   strip between the Biomes panel (282px incl. margin) and the side panel, so
   neither covers it. */
.column-cap {
  position: absolute;
  left: calc(141px + (100% - min(420px, 94vw)) / 2);
  bottom: 30px;
  transform: translateX(-50%);
  z-index: 900;
  display: inline-flex;
  align-items: center;
  gap: 9px;
  padding: 8px 14px;
  border-radius: 999px;
  background: var(--bg-glass);
  border: 1px solid var(--border);
  color: var(--text-muted);
  font-size: 0.76rem;
  font-weight: 600;
  letter-spacing: 0.2px;
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  box-shadow: var(--shadow-soft);
  pointer-events: none;
}
.column-cap-bar {
  width: 8px;
  height: 16px;
  border-radius: 2px;
  background: linear-gradient(180deg, var(--accent), transparent);
  box-shadow: 0 0 8px var(--accent);
}
.cap-enter-active,
.cap-leave-active {
  transition: opacity 0.4s var(--ease), transform 0.4s var(--ease);
}
.cap-enter-from,
.cap-leave-to {
  opacity: 0;
  transform: translateX(-50%) translateY(8px);
}
@media (max-width: 860px) {
  .column-cap {
    display: none; /* the panel covers the map on phones */
  }
}
</style>

<!-- MapLibre renders controls/popups outside the scoped tree -> global theming. -->
<style>
/* Keep the zoom buttons clear of the floating topbar. */
.maplibregl-ctrl-top-right {
  top: calc(var(--map-ctrl-top) - 4px) !important;
}
.maplibregl-ctrl-group {
  background: var(--bg-glass) !important;
  border: 1px solid var(--border) !important;
  border-radius: var(--radius-sm) !important;
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  box-shadow: var(--shadow-soft) !important;
  overflow: hidden;
}
.maplibregl-ctrl-group button {
  background: transparent !important;
}
.maplibregl-ctrl-group button + button {
  border-top: 1px solid var(--border-soft) !important;
}
.maplibregl-ctrl-group button .maplibregl-ctrl-icon {
  filter: invert(0.85) hue-rotate(120deg);
}
.maplibregl-ctrl-attrib {
  background: var(--bg-glass) !important;
  color: var(--text-faint) !important;
  border-radius: 8px 0 0 0;
}
.maplibregl-ctrl-attrib a {
  color: var(--text-muted) !important;
}
.maplibregl-ctrl-attrib-button {
  filter: invert(0.8);
}
</style>

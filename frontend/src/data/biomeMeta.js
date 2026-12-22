// alpha — per-biome display metadata.
//
// Single source of truth for the map-overlay palette and the layer-toggle
// labels, keyed by the backend `biome_key` (see backend/reference_data.BIOMES).
// The palette borrows from the landscapes themselves (canopy, sand, ice) while
// keeping neighbouring biomes apart on both the dark and the light basemap.

// `short` is the compact chip label used where space is tight (LayerControl);
// the full label + sublabel still travel along for tooltips and panels.
export const BIOME_META = {
  tropical_rainforest: {
    label: 'Tropical Rainforest',
    short: 'Rainforest',
    sublabel: 'tropical moist broadleaf',
    color: '#35b36b', // canopy green
  },
  mangrove: {
    label: 'Mangrove',
    short: 'Mangrove',
    sublabel: 'blue-carbon coastal',
    color: '#3cc4b4', // lagoon teal
  },
  wetland: {
    label: 'Inland Wetland',
    short: 'Wetland',
    sublabel: 'freshwater & flooded',
    color: '#7d93e0', // marsh blue
  },
  temperate_forest: {
    label: 'Temperate Forest',
    short: 'Temperate',
    sublabel: 'broadleaf & conifer',
    color: '#9cc455', // leaf green
  },
  temperate_grassland: {
    label: 'Temperate Grassland',
    short: 'Grassland',
    sublabel: 'steppe & prairie',
    color: '#e3bd62', // ripe grass
  },
  boreal_forest: {
    label: 'Boreal Forest',
    short: 'Boreal',
    sublabel: 'northern taiga',
    color: '#3f8f86', // spruce
  },
  cropland: {
    label: 'Cropland & Agriculture',
    short: 'Cropland',
    sublabel: 'farmland & managed crops',
    color: '#e0924f', // harvest orange
  },
  freshwater: {
    label: 'Freshwater',
    short: 'Freshwater',
    sublabel: 'lakes, rivers & reservoirs',
    color: '#4fb8e6', // lake blue
  },
  peri_urban: {
    label: 'Peri-urban Land',
    short: 'Peri-urban',
    sublabel: 'urban fringe & managed open',
    color: '#d98ab5', // heather
  },
  tundra: {
    label: 'Tundra',
    short: 'Tundra',
    sublabel: 'arctic & alpine',
    color: '#b4c9d4', // lichen and ice
  },
  desert: {
    label: 'Desert & Xeric',
    short: 'Desert',
    sublabel: 'deserts & dry shrubland',
    color: '#dcc08f', // sand
  },
}

// Render + legend order for the layers and the Compare picker.
export const BIOME_ORDER = [
  'tropical_rainforest',
  'boreal_forest',
  'temperate_forest',
  'mangrove',
  'wetland',
  'freshwater',
  'temperate_grassland',
  'cropland',
  'peri_urban',
  'tundra',
  'desert',
]

export function biomeColor(key) {
  return BIOME_META[key]?.color ?? '#2dd4bf'
}

export function biomeLabel(key) {
  return BIOME_META[key]?.label ?? key
}

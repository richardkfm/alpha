#!/usr/bin/env python3
"""Build backend/data/regions.geojson, the region catalogue the app values.

backend/data/region-footprints.geojson describes each region by a handful of
hand-set corners, which take in sea and other biomes. This fits them to real
borders: ecoregions of the same biome, lake shores for freshwater, or the
coastline where the source has no matching biome (cropland, cities). The result
is both what the maps draw and what is valued, so picture, area and money agree.
Edit names and texts in the footprints file, then rebuild.

Sources, downloaded by hand into one folder:
  https://storage.googleapis.com/teow2016/Ecoregions2017.zip
      RESOLVE Ecoregions 2017 (Dinerstein et al.), CC BY 4.0, full detail
  https://naciscdn.org/naturalearth/10m/physical/ne_10m_lakes.zip
      Natural Earth 1:10m lakes, public domain

    pip install shapely pyogrio geopandas
    python3 scripts/build-regions.py <folder>
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import pyogrio
from shapely import clip_by_rect, make_valid, set_precision
from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "backend" / "data"
SRC = DATA / "region-footprints.geojson"
OUT = DATA / "regions.geojson"

DETAIL = 180  # outline steps across a region
MOSTLY_INSIDE = 0.5  # an ecoregion this far inside the region is taken whole
ENOUGH = 0.25  # share of the region's land its own biome must cover
MAX_GROWTH = 1.2  # never grow a region far beyond its footprint
MIN_PIECE = 0.003  # islands and holes below this share of the region are dropped
MAX_DRIFT = 0.04  # thinning the outline may change the area by this much at most


def polygons(geometry):
    """Only the polygons of whatever an overlay returned."""
    if geometry.geom_type == "Polygon":
        return [geometry]
    return [p for g in getattr(geometry, "geoms", []) for p in polygons(g)]


def merge(parts):
    return unary_union([p for part in parts for p in polygons(part)])


def rounded(polygon):
    """Chaikin corner cutting, so cuts through open country look soft."""
    ring = list(polygon.exterior.coords)[:-1]
    for _ in range(4):
        ring = [
            (a[0] * k + b[0] * (1 - k), a[1] * k + b[1] * (1 - k))
            for a, b in zip(ring, ring[1:] + ring[:1])
            for k in (0.8, 0.2)
        ]
    return Polygon(ring)


def tidy(exact):
    """Thin the outline to what the maps can show, keeping the area honest."""
    step = exact.area**0.5 / DETAIL
    while True:
        # Closing fills hairline gaps between neighbouring ecoregions.
        geometry = exact.buffer(step / 2, quad_segs=2).buffer(-step / 2, quad_segs=2)
        geometry = make_valid(geometry.simplify(step))
        smallest = MIN_PIECE * exact.area
        kept = [
            Polygon(p.exterior, [h for h in p.interiors if Polygon(h).area > smallest])
            for p in polygons(geometry)
            if p.area > smallest
        ]
        fitted = set_precision(MultiPolygon(kept), 0.001)
        if abs(fitted.area / exact.area - 1) <= MAX_DRIFT:
            return fitted
        # Thin strips (mangroves) and scattered islands need a finer outline.
        step /= 2
        exact = merge(p for p in polygons(exact) if p.area > smallest / 100)


def fit(region, biome, folder, biome_keys):
    # Mangrove strips are cut across, not through open country: nothing to round.
    outline = region if biome == "mangrove" else merge(rounded(p) for p in polygons(region))
    west, south, east, north = region.bounds
    pad = max(east - west, north - south) / 2 + 0.5
    box = (west - pad, south - pad, east + pad, north + pad)

    if biome == "freshwater":
        lakes = pyogrio.read_dataframe(folder / "ne_10m_lakes.zip", bbox=region.bounds)
        water = [make_valid(g) for g in lakes.geometry]
        # Whole lakes, so a shore never ends at the catalogue's straight edge.
        water = merge(g for g in water if g.intersection(outline).area >= MOSTLY_INSIDE * g.area)
        return tidy(water), "lake shores"

    own, land = [], []
    frame = pyogrio.read_dataframe(
        folder / "Ecoregions2017.zip", bbox=region.bounds, columns=["BIOME_NAME"]
    )
    fine = region.area**0.5 / DETAIL / 4
    for name, geometry in zip(frame["BIOME_NAME"], frame.geometry):
        full_area = geometry.area
        # Continent-sized outlines are slow to overlay; work on the surroundings.
        geometry = make_valid(clip_by_rect(geometry, *box).simplify(fine))
        inside = make_valid(geometry.intersection(outline))
        if inside.is_empty:
            continue
        land.append(inside)
        if biome_keys.get(name) == biome:
            own.append((inside, geometry if inside.area >= MOSTLY_INSIDE * full_area else inside))
    ground = merge(land)
    # Mangroves are narrow coastal strips: a small share of the land is the real
    # picture there, not a sign that the source lacks the biome.
    if own and (
        biome == "mangrove" or merge(i for i, _ in own).area >= ENOUGH * ground.area
    ):
        natural = merge(g for _, g in own)
        if natural.area <= MAX_GROWTH * region.area:
            return tidy(natural), "ecoregions"
        return tidy(merge(i for i, _ in own)), "ecoregions, cut"
    return tidy(ground), "coastline"


def build(feature, folder, biome_keys):
    props = feature["properties"]
    # Merged piece by piece: overlapping pieces would cancel out in make_valid.
    region = merge(make_valid(p) for p in polygons(shape(feature["geometry"])))
    fitted, source = fit(region, props["biome_key"], folder, biome_keys)
    share = fitted.area / region.area
    return {**feature, "geometry": mapping(fitted)}, source, share


def main():
    folder = Path(sys.argv[1])
    # The app's own mapping from source biome to valuation biome.
    simplified = json.loads((DATA / "ecoregions.geojson").read_text())["features"]
    biome_keys = {f["properties"]["wwf_biome"]: f["properties"]["biome_key"] for f in simplified}
    catalogue = json.loads(SRC.read_text())
    features = []
    with ProcessPoolExecutor() as pool:
        job = partial(build, folder=folder, biome_keys=biome_keys)
        for feature, source, share in pool.map(job, catalogue["features"]):
            print(f"{feature['properties']['id']:26} {source:16} {share:.2f} of footprint", flush=True)
            features.append(feature)
    catalogue["features"] = features
    OUT.write_text(json.dumps(catalogue, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"{OUT.relative_to(ROOT)}: {OUT.stat().st_size / 1024:.0f} KB, {len(features)} regions")


if __name__ == "__main__":
    main()

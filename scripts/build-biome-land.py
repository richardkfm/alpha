#!/usr/bin/env python3
"""Build frontend/public/biome-land.json, the globe's painted biome cover.

Simplifies backend/data/ecoregions.geojson (RESOLVE Ecoregions 2017, 6 MB) into
one light MultiPolygon per biome, so the globe can show the real shape of every
biome on load. Display only: valuations never read this file.

    python3 scripts/build-biome-land.py
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "backend" / "data" / "ecoregions.geojson"
OUT = ROOT / "frontend" / "public" / "biome-land.json"

TOLERANCE = 0.12  # degrees; about one pixel at the globe's resting zoom
MIN_AREA = 0.15  # square degrees; smaller islands and holes are dropped


def ring_area(ring):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))) / 2


def simplify(points):
    """Douglas-Peucker, iterative."""
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = points[a], points[b]
        dx, dy = bx - ax, by - ay
        length = (dx * dx + dy * dy) ** 0.5
        far, index = 0.0, None
        for i in range(a + 1, b):
            x, y = points[i]
            if length:
                d = abs(dx * (ay - y) - dy * (ax - x)) / length
            else:
                d = ((x - ax) ** 2 + (y - ay) ** 2) ** 0.5
            if d > far:
                far, index = d, i
        if far > TOLERANCE:
            keep.add(index)
            stack += [(a, index), (index, b)]
    return [points[i] for i in sorted(keep)]


def light_ring(ring):
    ring = [p[:2] for p in ring]
    if ring_area(ring) < MIN_AREA:
        return None
    # A closed ring has no baseline, so simplify it as two halves.
    mid = len(ring) // 2
    points = simplify(ring[: mid + 1]) + simplify(ring[mid:])[1:]
    points = [[round(x, 2), round(y, 2)] for x, y in points]
    return points if len(points) >= 4 else None


def main():
    biomes = {}
    for feature in json.loads(SRC.read_text())["features"]:
        geometry = feature["geometry"]
        polygons = geometry["coordinates"]
        if geometry["type"] == "Polygon":
            polygons = [polygons]
        for outer, *holes in polygons:
            shell = light_ring(outer)
            if shell:
                rings = [shell] + [h for h in map(light_ring, holes) if h]
                biomes.setdefault(feature["properties"]["biome_key"], []).append(rings)
    features = [
        {
            "type": "Feature",
            "properties": {"biome_key": key},
            "geometry": {"type": "MultiPolygon", "coordinates": biomes[key]},
        }
        for key in sorted(biomes)
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":"))
    )
    print(f"{OUT.relative_to(ROOT)}: {OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()

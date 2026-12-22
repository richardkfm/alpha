"""API-level tests for the Phase 3 endpoints (FastAPI TestClient)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from main import app  # noqa: E402

client = TestClient(app)

AMAZON = {
    "type": "Polygon",
    "coordinates": [[[-65, -5], [-60, -5], [-60, -2], [-65, -2], [-65, -5]]],
}


def test_valuation_auto_classifies_biome():
    res = client.post("/api/v1/valuation", json=AMAZON)
    assert res.status_code == 200
    body = res.json()
    assert body["classification"]["confidence"] == "matched"
    assert body["biome_key"] == "tropical_rainforest"
    assert body["classification"]["matched_region"] == "Amazon Basin"


def test_valuation_explicit_biome_wins():
    res = client.post("/api/v1/valuation?biome=mangrove", json=AMAZON)
    assert res.status_code == 200
    body = res.json()
    assert body["biome_key"] == "mangrove"
    assert body["classification"]["confidence"] == "explicit"


def test_classify_endpoint():
    res = client.post("/api/v1/classify", json=AMAZON)
    assert res.status_code == 200
    body = res.json()
    assert body["classification"]["biome_key"] == "tropical_rainforest"
    assert "primary" in body["boundary_dataset"]


def test_extract_esv_endpoint_deterministic():
    text = "Water purification was valued at US$3,000 per ha per year."
    res = client.post("/api/v1/extract-esv", json={"text": text, "backend": "deterministic"})
    assert res.status_code == 200
    body = res.json()
    assert body["backend"] == "deterministic"
    assert body["count"] == 1
    assert body["records"][0]["service"] == "water_filtration"
    assert body["records"][0]["value"] == 3000.0


def test_extract_esv_rejects_empty():
    res = client.post("/api/v1/extract-esv", json={"text": "   "})
    assert res.status_code == 422


def test_reference_still_works():
    res = client.get("/api/v1/reference")
    assert res.status_code == 200
    assert "tropical_rainforest" in res.json()["biomes"]


def test_regions_returns_valued_catalogue():
    res = client.get("/api/v1/regions")
    assert res.status_code == 200
    body = res.json()
    assert body["currency"] == "USD"
    regions = body["regions"]
    # Many more than the original 4 hardcoded overlays, spanning every biome —
    # including the "ordinary land" types (cropland, freshwater, boreal, peri-urban).
    assert len(regions) >= 20
    assert {
        "tropical_rainforest",
        "temperate_forest",
        "mangrove",
        "wetland",
        "temperate_grassland",
        "boreal_forest",
        "cropland",
        "freshwater",
        "peri_urban",
    } <= {r["biome_key"] for r in regions}
    amazon = next(r for r in regions if r["id"] == "amazon")
    assert amazon["total_ecosystem_value_per_year"] > 0
    assert amazon["geometry"]["type"] in ("Polygon", "MultiPolygon")
    assert body["dataset"]["count"] == len(regions)


def test_region_detail_matches_catalogue():
    catalogue = client.get("/api/v1/regions").json()["regions"]
    amazon_in_list = next(r for r in catalogue if r["id"] == "amazon")
    res = client.get("/api/v1/regions/amazon")
    assert res.status_code == 200
    body = res.json()
    assert body["currency"] == "USD"
    # The single-region lookup reuses list_regions, so figures match exactly.
    assert (
        body["region"]["total_ecosystem_value_per_year"]
        == amazon_in_list["total_ecosystem_value_per_year"]
    )


def test_region_detail_respects_currency():
    res = client.get("/api/v1/regions/amazon?currency=EUR")
    assert res.status_code == 200
    assert res.json()["region"]["currency"] == "EUR"


def test_region_detail_unknown_id_404s():
    res = client.get("/api/v1/regions/not-a-real-region")
    assert res.status_code == 404


def test_market_endpoint_static_by_default():
    res = client.get("/api/v1/market")
    assert res.status_code == 200
    body = res.json()
    assert body["carbon"]["live"] is False
    assert body["fx"]["live"] is False
    assert body["fx"]["rates_per_usd"]["USD"] == 1.0


def test_valuation_echoes_market_provenance():
    res = client.post("/api/v1/valuation", json=AMAZON)
    assert res.status_code == 200
    market = res.json()["market"]
    assert "carbon" in market and "fx" in market
    assert "live" in market["carbon"]


def test_valuation_includes_capitalized_asset_and_intactness():
    res = client.post("/api/v1/valuation", json=AMAZON)
    assert res.status_code == 200
    body = res.json()
    assert "capitalized_value" in body and body["capitalized_value"]["asset_value_total"] > 0
    assert "intactness" in body and "potential" in body


def test_valuation_intactness_query_scales_value():
    full = client.post("/api/v1/valuation", json=AMAZON).json()
    half = client.post("/api/v1/valuation?intactness=0.5", json=AMAZON).json()
    assert half["intactness"] == 0.5
    assert half["total_ecosystem_value_per_year"] < full["total_ecosystem_value_per_year"]


def test_regions_carry_intactness_and_asset_value():
    regions = client.get("/api/v1/regions").json()["regions"]
    crop = next(r for r in regions if r["biome_key"] == "cropland")
    # Cropland ESV is already measured on managed land; a further intactness
    # haircut would count that degradation twice.
    assert crop["intactness"] == 1.0
    assert crop["capitalized_value"]["asset_value_total"] > 0


def test_datasets_catalogue():
    res = client.get("/api/v1/datasets")
    assert res.status_code == 200
    body = res.json()
    assert body["domains"] and body["needs"]
    ids = {d["id"] for d in body["domains"]}
    assert {"biome_boundaries", "esv_reference", "carbon_price", "fx_rates"} <= ids
    for d in body["domains"]:
        assert d["status"] in ("authoritative", "reference", "placeholder")
        assert d["sources"] and "label" in d
    # roadmap entries describe a current -> planned upgrade
    assert all({"current", "planned", "why"} <= n.keys() for n in body["needs"])


def test_regions_respects_currency():
    usd = client.get("/api/v1/regions").json()["regions"]
    brl = client.get("/api/v1/regions?currency=BRL").json()["regions"]
    usd_amazon = next(r for r in usd if r["id"] == "amazon")
    brl_amazon = next(r for r in brl if r["id"] == "amazon")
    assert brl_amazon["currency"] == "BRL"
    # BRL reference rate is > 1 per USD, so the BRL total must be larger.
    assert brl_amazon["total_ecosystem_value_per_year"] > usd_amazon[
        "total_ecosystem_value_per_year"
    ]


def test_unknown_explicit_biome_is_rejected_not_valued_as_the_default():
    for params, body in (
        ({"biome": "mangroves"}, AMAZON),
        ({}, {**AMAZON, "biome": "rainforest"}),
    ):
        res = client.post("/api/v1/valuation", params=params, json=body)
        assert res.status_code == 422
        assert "Unknown biome" in res.json()["detail"]
    export = client.post(
        "/api/v1/valuation/export", params={"format": "csv", "biome": "nope"}, json=AMAZON
    )
    assert export.status_code == 422


def test_catalogue_values_land_not_sea():
    """Regions used to be hand-set boxes: two thirds of Southeast Asia was sea,
    and nearly all of inland Borneo was valued as mangrove."""
    area_km2 = {
        r["id"]: r["area"]["sqm"] / 1e6 for r in client.get("/api/v1/regions").json()["regions"]
    }
    assert 1_300_000 < area_km2["southeast-asia"] < 1_600_000
    assert area_km2["mangroves-borneo"] < 15_000
    assert area_km2["mesoamerican-mangroves"] < 5_000
    # Published lake surfaces in km2: all five Great Lakes, Baikal, Victoria.
    assert abs(area_km2["great-lakes"] / 244_100 - 1) < 0.05
    assert abs(area_km2["lake-baikal"] / 31_700 - 1) < 0.05
    assert abs(area_km2["lake-victoria"] / 68_900 - 1) < 0.05


def test_every_region_revalues_to_its_catalogue_figure():
    """The panel posts the drawn geometry back; it must price exactly the same."""
    for region in client.get("/api/v1/regions").json()["regions"]:
        res = client.post(f"/api/v1/valuation?biome={region['biome_key']}", json=region["geometry"])
        assert res.status_code == 200, region["id"]
        assert res.json()["area"] == region["area"]

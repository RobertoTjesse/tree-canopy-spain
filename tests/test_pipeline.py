"""End-to-end on the synthetic city (no network), plus config-boundary and unit tests."""

import json

import geopandas as gpd
import numpy as np
import pytest
import yaml

from tree_canopy.config import CityConfig, load_city_config
from tree_canopy.indicators.rule3 import visible_pairs


def test_config_missing_key_fails_loudly(city_root):
    d = yaml.safe_load((city_root / "configs/cities/fixtown.yaml").read_text())
    del d["tuning"]["rule3_min_trees"]
    with pytest.raises(Exception, match="rule3_min_trees"):
        CityConfig.model_validate(d)
    d = yaml.safe_load((city_root / "configs/cities/fixtown.yaml").read_text())
    d["palma_only"] = 1
    with pytest.raises(Exception):
        CityConfig.model_validate(d)


def test_line_of_sight_blocked_by_wall():
    wall = lambda x, y: np.where((x > 4) & (x < 6), 14.0, 0.0)
    ox = np.zeros(2); oy = np.zeros(2)
    vis = visible_pairs(ox, oy, np.array([20.0, 3.0]), np.zeros(2), np.array([10.0, 10.0]), np.array([3.0, 1.0]),
                        wall, 1.5, 0.75)
    assert vis.tolist() == [False, True]


def test_stage_chain(city_root):
    from tree_canopy import chm, itd, publish, rule, stage
    cfg = load_city_config("fixtown")
    rep = stage.stage(cfg, log=lambda *_: None)
    assert rep["dwellings_rows"] == 6
    assert rep["admin"]["tier"] == "neighbourhood" and rep["admin"]["tier_coverage"] == 1.0
    assert rep["pnoa"]["missing"] == [] and rep["pnoa"]["download"][0]["status"] == "ok"
    # idempotent: second run is a cache hit
    rep2 = stage.stage(cfg, log=lambda *_: None)
    assert rep2["pnoa"]["download"][0]["status"] == "cached"

    r = chm.run_chm(cfg, log=lambda *_: None)
    assert r["done"] == ["500-4400"] and not r["failed"], r
    veg = cfg.paths.chm / "500-4400_veg.tif"
    import rasterio
    with rasterio.open(veg) as ds:
        a = ds.read(1)
        assert ds.res == (0.5, 0.5)
        assert a.max() == pytest.approx(10.0, abs=1.5)
        assert (a[a != -9999] >= 2.0).all()
    r2 = chm.run_chm(cfg, log=lambda *_: None)
    assert r2["skipped"] == ["500-4400"] and not r2["done"]

    ri = itd.run_itd(cfg, log=lambda *_: None)
    assert not ri["failed"]
    trees = itd.load_trees(cfg)
    assert 5 <= len(trees) <= 9, len(trees)  # 7 planted

    out = rule.run_rule(cfg, log=lambda *_: None)
    assert out["status"]["rule3"] == "computed" and out["status"]["rule30"] == "computed"
    d = gpd.read_parquet(cfg.paths.outputs / "dwellings.geoparquet").set_index("dwelling_id")
    assert len(d) == 6
    assert d.loc["900000AA0000A_part1", "trees_visible"] >= 3 and bool(d.loc["900000AA0000A_part1", "has_3"])
    assert not bool(d.loc["900001AA0000A_part1", "has_3"])
    assert d["canopy_pct_500m"].notna().all()
    assert d["has_300"].notna().all() and d["dist_green_m"].notna().all()
    assert (cfg.paths.outputs / "coverage.md").exists() and (cfg.paths.outputs / "barris.csv").exists()
    html = publish.publish(cfg, "assumption text")
    text = open(html, encoding="utf-8").read()
    assert "http://" not in text.replace("http://www.w3.org", "") and 'data-k="300"' in text


def test_city_namespacing(city_root):
    assert "palma" not in str(load_city_config("fixtown").paths.outputs)


def test_forcing_one_tile_does_not_invalidate_others(tmp_path):
    from tree_canopy.receipts import Receipts
    r = Receipts(tmp_path / "r.jsonl")
    r.record("a"); r.record("b")
    r.forget("a")
    r2 = Receipts(tmp_path / "r.jsonl")
    assert not r2.done("a") and r2.done("b")


def test_no_city_names_in_code():
    """Nothing city-specific in executable code: comments and docstrings aside, 'palma' must not appear."""
    import ast, pathlib
    src = pathlib.Path(__file__).parents[1] / "src"
    for f in src.rglob("*.py"):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and ast.get_docstring(node) is not None:
                node.body = node.body[1:] or [ast.Pass()]
        assert "palma" not in ast.unparse(tree).lower(), f


FEED = "<entry><title> 07007-BANYALBUFAR buildings</title></entry><entry><title> 07040-PALMA DE MALLORCA buildings</title></entry>"


def test_new_city_builds_valid_config(tmp_path, monkeypatch):
    from tree_canopy import newcity
    geo = {"name": "Banyalbufar", "boundingbox": ["39.65", "39.70", "2.48", "2.56"],
           "address": {"state": "Illes Balears", "postcode": "07191"}}
    out = newcity.new_city("Banyalbufar", config_dir=tmp_path, geocoder=lambda n: geo, feed_fetcher=lambda c: FEED)
    cfg = load_city_config("banyalbufar", config_dir=tmp_path)
    assert cfg.catastro_municipality_codes == ["07007"] and cfg.epsg == 25831
    assert cfg.osm_extract_url.endswith("islas-baleares-latest.osm.pbf")
    with pytest.raises(FileExistsError):
        newcity.new_city("Banyalbufar", config_dir=tmp_path, geocoder=lambda n: geo, feed_fetcher=lambda c: FEED)


def test_admin_failure_names_what_is_missing(city_root):
    from tree_canopy.sources import admin, catastro
    cfg = load_city_config("fixtown")
    cfg.admin_levels.neighbourhood_providers[0] = cfg.admin_levels.neighbourhood_providers[0]
    cfg.admin_levels.neighbourhood_osm_places = ["quarter"]  # fixture only has suburb polygons -> 0 % coverage
    dw, _ = catastro.load_dwellings(cfg)
    with pytest.raises(admin.AdminSourceError, match="fallback_to_municipality"):
        admin.resolve_admin(cfg, dw, force=True)
    cfg.admin_levels.fallback_to_municipality = True
    rep = admin.resolve_admin(cfg, dw, force=True)
    assert rep["tier"] == "municipality_only"


def test_pnoa_manifest_parsing_and_tile_keys(tmp_path):
    from tree_canopy.sources import pnoa
    m = tmp_path / "m.csv"
    m.write_text("Nombre;Enlace\nPNOA_2022_BAL_470-4380_NPC03.laz;https://x.invalid/a?id=1\nbad name.txt;x\n")
    es = pnoa.parse_manifest(m)
    assert [(e.key, e.url) for e in es] == [("470-4380", "https://x.invalid/a?id=1")]
    assert pnoa.tile_key(470123, 4380999, 2000) == "470-4380"
    assert pnoa.tile_key(471999, 4381000, 2000) == "470-4380"

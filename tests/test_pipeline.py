"""End-to-end on the synthetic city (no network), plus config-boundary and unit tests."""

import json

import geopandas as gpd
import numpy as np
import pytest
import yaml

from tree_canopy.config import CityConfig, load_city_config


def test_config_missing_key_fails_loudly(city_root):
    d = yaml.safe_load((city_root / "configs/cities/fixtown.yaml").read_text())
    del d["tuning"]["rule3_min_trees"]
    with pytest.raises(Exception, match="rule3_min_trees"):
        CityConfig.model_validate(d)
    d = yaml.safe_load((city_root / "configs/cities/fixtown.yaml").read_text())
    d["palma_only"] = 1
    with pytest.raises(Exception):
        CityConfig.model_validate(d)


def _grid(n=101):
    return np.zeros((n, n), dtype="float32"), np.ones((n, n), dtype=bool)


def test_tree_viewshed_is_truncated_disc_with_shadow():
    from tree_canopy.indicators.rule3 import accumulate_tile
    a, v = _grid()
    a[:, 55:57] = 14.0                              # a 14 m wall east of the tree
    rows, cols = np.array([50]), np.array([50])
    acc = accumulate_tile(a, v, rows, cols, np.array([10.0], dtype="float32"), 30, 1.8)
    assert acc[50, 50] == 1 and acc[50, 45] == 1    # own pixel + west side
    assert acc[50, 70] == 0 and acc[50, 56] == 0 or acc[50, 56] == 1   # shadow behind the wall (wall top itself may be seen)
    assert acc[50, 70] == 0
    assert acc[50, 20] == 1 and acc[50, 19] == 0    # 30 px cap (2D): 30 m seen, 31 m not
    assert acc[80, 50] == 1 and acc[81, 50] == 0
    assert 0 < acc.sum() < np.pi * 30 ** 2          # truncated by the wall


def test_viewshed_accumulates_per_tree_and_zero_is_no_tree():
    from tree_canopy.indicators.rule3 import accumulate_tile
    a, v = _grid()
    rows, cols = np.array([40, 45, 60]), np.array([40, 50, 55])
    acc = accumulate_tile(a, v, rows, cols, np.full(3, 8.0, dtype="float32"), 30, 1.8)
    assert acc[50, 50] == 3 and acc.max() == 3
    assert acc[0, 100] == 0                          # nothing within 30 m


def test_rooftop_target_sits_on_surface_and_halo_trees_count():
    from tree_canopy.indicators.rule3 import accumulate_tile
    a, v = _grid()
    a[48:53, 60:65] = 9.0                           # 9 m roof; target = roof + 1.8
    acc = accumulate_tile(a, v, np.array([50]), np.array([40]), np.array([10.0], dtype="float32"), 30, 1.8)
    assert acc[50, 62] == 1
    v[:, :10] = False                               # no-LiDAR pixels are never counted
    assert accumulate_tile(a, v, np.array([50]), np.array([20]), np.array([10.0], dtype="float32"), 30, 1.8)[50, 5] == 0


def test_observer_fallback_for_implausible_canopy():
    from tree_canopy.indicators.rule3 import observer_heights
    z, bad = observer_heights(np.array([8.0, 40.0, 0.0, np.nan]), np.array([8.0, 3.0, 2.0, 1.0]), 35.0, 1.7)
    assert bad.tolist() == [False, True, True, True]
    assert z.tolist() == pytest.approx([8.0, 4.7, 3.7, 2.7])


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

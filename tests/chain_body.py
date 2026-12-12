"""Body of the synthetic-city end-to-end test, run in a child process by test_pipeline.test_stage_chain.

Why a child: the first VRT read in ``itd`` (``chm.read_clipped``) segfaults intermittently on this macOS/GDAL build (the same native
crash family as the Palma SIGBUS; reproduced 4/6 runs, faulthandler points at ``read_clipped`` <- ``itd.process_tile``). A native
crash cannot be xfailed in-process (it kills pytest), so the test treats a signal death as xfail and a real assertion as failure.
Run directly: python tests/chain_body.py <empty_dir>
"""
import sys
from pathlib import Path

import geopandas as gpd
import pytest

sys.path.insert(0, str(Path(__file__).parent))

from tree_canopy.config import load_city_config


def chain(root):
    import os
    os.environ["TREE_CANOPY_ROOT"] = str(root)
    import synthetic_city
    synthetic_city.build(root)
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


if __name__ == "__main__":
    chain(Path(sys.argv[1]))

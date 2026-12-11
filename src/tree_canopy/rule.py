"""rule: run the three indicators for every dwelling, then aggregate. Missing LiDAR products are reported, not faked."""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd

from .aggregate import aggregate
from .config import CityConfig
from .indicators.rule300 import rule300
from .sources import admin, catastro


def _blocked(dw: pd.DataFrame, cols: dict, reason: str, status_col: str) -> pd.DataFrame:
    out = pd.DataFrame({"dwelling_id": dw["dwelling_id"].to_numpy()})
    for c, dt in cols.items():
        out[c] = pd.array([pd.NA] * len(dw), dtype=dt)
    out[status_col] = reason
    return out


def run_rule(cfg: CityConfig, log=print) -> dict:
    dw, _ = catastro.load_dwellings(cfg)
    layers = admin.load_layers(cfg)
    if "barri" not in layers:
        raise FileNotFoundError(f"No admin layers for {cfg.slug}; run `tree-canopy stage --city {cfg.slug}` first")
    xy = dw[["x", "y"]].to_numpy()
    base = dw[["dwelling_id", "building_id", "dwellings_in_building", "is_residential", "x", "y"]].copy()
    # Catastro's dwelling count is per BUILDING; split it over the building's parts so sums/weights don't double count.
    base["dwelling_weight"] = base["dwellings_in_building"].fillna(0).astype(float) / base.groupby("building_id")["dwelling_id"].transform("size")
    base["barri_id"] = admin.assign(xy, layers["barri"], cfg.epsg, "barri_id").to_numpy()
    base["district_id"] = (admin.assign(xy, layers["district"], cfg.epsg, "district_id").to_numpy()
                           if "district" in layers else None)
    status: dict = {}

    # --- rule 300 (OSM only) -----------------------------------------------------------------
    paths_p, green_p = cfg.paths.interim / "osm_paths.parquet", cfg.paths.interim / "osm_green.parquet"
    r300 = rule300(cfg, dw, gpd.read_parquet(paths_p), gpd.read_parquet(green_p))
    status["rule300"] = "computed"
    # --- LiDAR-derived rules -------------------------------------------------------------------
    have_chm = (cfg.paths.chm / "veg.vrt").exists() and (cfg.paths.chm / "obs.vrt").exists()
    if have_chm:
        from .indicators.rule30 import rule30
        r30 = rule30(cfg, dw)
        status["rule30"] = "computed"
        from .itd import load_trees
        trees = load_trees(cfg)
        if len(trees):
            from .indicators.rule3 import rule3
            r3 = rule3(cfg, dw, trees, str(cfg.paths.chm / "obs.vrt"))
            status["rule3"] = "computed"
        else:
            r3 = _blocked(dw, {"trees_visible": "Int64", "has_3": "boolean"}, "blocked_no_itd", "rule3_status")
            status["rule3"] = "blocked: no ITD output (run `tree-canopy itd`)"
    else:
        msg = "blocked: no CHM tiles (PNOA LiDAR not staged — see STATUS.md)"
        r30 = _blocked(dw, {"canopy_pct_500m": "Float64", "has_30": "boolean"}, "blocked_no_lidar", "rule30_status")
        r3 = _blocked(dw, {"trees_visible": "Int64", "has_3": "boolean"}, "blocked_no_lidar", "rule3_status")
        status["rule30"] = status["rule3"] = msg
    res = (base.merge(r3, on="dwelling_id").merge(r30, on="dwelling_id").merge(r300, on="dwelling_id"))
    res["trees_visible"] = res["trees_visible"].replace(-1, pd.NA)
    g = gpd.GeoDataFrame(res, geometry=gpd.points_from_xy(res["x"], res["y"]), crs=cfg.epsg)
    keep = ["dwelling_id", "building_id", "barri_id", "district_id", "trees_visible", "has_3", "canopy_pct_500m", "has_30",
            "dist_green_m", "has_300", "dwellings_in_building", "dwelling_weight", "is_residential", "rule3_status", "rule30_status",
            "rule300_status", "geometry"]
    g[keep].to_parquet(cfg.paths.outputs / "dwellings.geoparquet")
    agg = aggregate(cfg, g[keep], layers, status)
    (cfg.paths.results / "rule_status.json").write_text(json.dumps(status, indent=1))
    log(json.dumps(status))
    return {"status": status, "rows": len(g), **agg}

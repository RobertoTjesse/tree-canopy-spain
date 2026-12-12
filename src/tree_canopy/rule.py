"""rule: run the three indicators for every dwelling, then aggregate. Missing LiDAR products are reported, not faked."""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd

from .aggregate import aggregate
from .config import CityConfig
from .indicators.rule300 import rule300
from .receipts import Receipts
from .sources import admin, catastro


def _blocked(dw: pd.DataFrame, cols: dict, reason: str, status_col: str) -> pd.DataFrame:
    out = pd.DataFrame({"dwelling_id": dw["dwelling_id"].to_numpy()})
    for c, dt in cols.items():
        out[c] = pd.array([pd.NA] * len(dw), dtype=dt)
    out[status_col] = reason
    return out


def run_rule(cfg: CityConfig, log=print) -> dict:
    dw, bld = catastro.load_dwellings(cfg)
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

    # --- LiDAR-derived rules FIRST -------------------------------------------------------------
    # GDAL state left behind by rule 300's routing pass poisons the 2.2 Gpx obs.vrt reads: the
    # process then dies natively (SIGBUS) on the first window read. Keep raster work ahead of it.
    have_chm = (cfg.paths.chm / "veg.vrt").exists() and (cfg.paths.chm / "obs.vrt").exists()
    if have_chm:
        from .indicators.rule30 import rule30
        r30 = rule30(cfg, dw)
        status["rule30"] = "computed"
        from .itd import load_trees
        trees = load_trees(cfg)
        if len(trees):
            from .indicators.rule3 import rule3
            r3 = rule3(cfg, dw, trees, str(cfg.paths.chm / "obs.vrt"), log=log)
            status["rule3"] = "computed"
        else:
            r3 = _blocked(dw, {"trees_visible": "Int64", "has_3": "boolean"}, "blocked_no_itd", "rule3_status")
            status["rule3"] = "blocked: no ITD output (run `tree-canopy itd`)"
    else:
        msg = "blocked: no CHM tiles (PNOA LiDAR not staged — see STATUS.md)"
        r30 = _blocked(dw, {"canopy_pct_500m": "Float64", "has_30": "boolean"}, "blocked_no_lidar", "rule30_status")
        r3 = _blocked(dw, {"trees_visible": "Int64", "has_3": "boolean"}, "blocked_no_lidar", "rule3_status")
        status["rule30"] = status["rule3"] = msg

    # --- rule 300 (OSM only) — deliberately AFTER the raster work -------------------------------
    paths_p, green_p = cfg.paths.interim / "osm_paths.parquet", cfg.paths.interim / "osm_green.parquet"
    r300 = rule300(cfg, dw, gpd.read_parquet(paths_p), gpd.read_parquet(green_p))
    status["rule300"] = "computed"
    if not have_chm:
        _canopy_variant(cfg, dw, base, r300, layers, log)
    res = (base.merge(r3, on="dwelling_id").merge(r30, on="dwelling_id").merge(r300, on="dwelling_id"))
    res["trees_visible"] = res["trees_visible"].replace(-1, pd.NA)
    g = gpd.GeoDataFrame(res, geometry=gpd.points_from_xy(res["x"], res["y"]), crs=cfg.epsg)
    keep = KEEP
    g[keep].to_parquet(cfg.paths.outputs / "dwellings.geoparquet")
    agg = aggregate(cfg, g[keep], layers, status)
    (cfg.paths.results / "rule_status.json").write_text(json.dumps(status, indent=1))
    log(json.dumps(status))
    return {"status": status, "rows": len(g), **agg}


KEEP = ["dwelling_id", "building_id", "barri_id", "district_id", "trees_visible", "has_3", "canopy_pct_500m", "has_30",
        "dist_green_m", "has_300", "dwellings_in_building", "dwelling_weight", "is_residential", "rule3_status",
        "rule30_status", "rule300_status", "geometry"]


def _canopy_variant(cfg: CityConfig, dw, base, r300, layers, log) -> None:
    """Rule 30 from the LiDAR-free canopy source -> outputs/<slug>/canopy_<source>/ (the OSM-based outputs stay untouched)."""
    from .indicators.rule30 import osm_green_pct, rule30_canopy
    from .sources.canopy import grids_path
    src = cfg.canopy_source
    if src == "chm" or not grids_path(cfg).exists():
        return
    out = cfg.paths.outputs / f"canopy_{src}"
    r30 = rule30_canopy(cfg, dw)
    bl = osm_green_pct(cfg, dw, gpd.read_parquet(cfg.paths.interim / "osm_green.parquet"))
    r3 = _blocked(dw, {"trees_visible": "Int64", "has_3": "boolean"}, "blocked_no_lidar", "rule3_status")
    res = base.merge(r3, on="dwelling_id").merge(r30, on="dwelling_id").merge(r300, on="dwelling_id")
    res["trees_visible"] = res["trees_visible"].replace(-1, pd.NA)
    g = gpd.GeoDataFrame(res, geometry=gpd.points_from_xy(res["x"], res["y"]), crs=cfg.epsg)
    out.mkdir(parents=True, exist_ok=True)
    g[KEEP].to_parquet(out / "dwellings.geoparquet")
    status = {"rule300": "computed", "rule30": f"computed from canopy_source={src}",
              "rule3": f"blocked: canopy_source={src} gives aggregate cover, not individual crowns (needs LiDAR CHM)"}
    agg = aggregate(cfg, g[KEEP], layers, status, out=out)
    bl.to_parquet(out / "osm_green_baseline.parquet")
    _write_comparison(cfg, src, res, bl, out)
    log(f"canopy variant [{src}] written to {out}: city {agg['city'].get('share_has_30')}")


def _write_comparison(cfg, src, res, bl, out) -> None:
    info = Receipts(cfg.paths.interim / "canopy" / "receipts.jsonl").get(f"grids_{src}") or {}
    d = res[["dwelling_id", "dwelling_weight", "canopy_pct_500m", "has_30", "rule30_status"]].merge(bl, on="dwelling_id")
    thr = cfg.tuning.rule30_threshold_pct
    ok = d["rule30_status"].eq("ok")
    both = ok & d["osm_green_status"].eq("ok")
    w = d["dwelling_weight"].astype(float)

    def share(mask, flag):  # parts-weighted and dwelling-weighted share crossing the line
        v = d.loc[mask, flag].astype(float)
        return 100 * v.mean(), 100 * np.average(v, weights=w[mask])

    cp, cw = share(ok, "has_30")
    bp, bw = share(d["osm_green_status"].eq("ok"), "osm_green_has_30")
    c = d.loc[both, "canopy_pct_500m"].astype(float)
    b = d.loc[both, "osm_green_pct_500m"].astype(float)
    cross_c, cross_b = d.loc[both, "has_30"].astype(bool), d.loc[both, "osm_green_has_30"].astype(bool)
    L = [f"## Rule 30 from canopy source `{src}` vs OSM-park proxy (side by side)", "",
         f"No OSM-derived canopy figure existed before this run (rule 30 was `blocked_no_lidar`), so the OSM column is a NEW "
         f"proxy computed here: % of land within 500 m that is OSM public park >= {cfg.tuning.green_min_area_m2:.0f} m2 "
         f"(same grid, land denominator, truncation rule). It is a lower-bound proxy for canopy: street trees, private "
         f"gardens, woodland and scrub are not in it.", "",
         f"Canopy raster: {info.get('files')} native {info.get('native_res_m')} m, canopy = height >= "
         f"{cfg.tuning.min_tree_height_m} m; city-grid canopy share {info.get('canopy_share_pct', float('nan')):.1f} % of land in the "
         f"padded bbox.", "",
         "| metric | canopy raster (" + src + ") | OSM-park proxy |", "|---|---|---|",
         f"| dwellings valued (status ok) | {int(ok.sum()):,} | {int(d['osm_green_status'].eq('ok').sum()):,} |",
         f"| excluded | {int((~ok).sum()):,} {d.loc[~ok, 'rule30_status'].value_counts().to_dict()} | "
         f"{int((~d['osm_green_status'].eq('ok')).sum()):,} |",
         f"| mean canopy_30_pct (common set) | {c.mean():.1f} % | {b.mean():.1f} % |",
         f"| median | {c.median():.1f} % | {b.median():.1f} % |",
         f"| p10 / p90 | {c.quantile(.1):.1f} / {c.quantile(.9):.1f} % | {b.quantile(.1):.1f} / {b.quantile(.9):.1f} % |",
         f"| parts with >= {thr:.0f} % | {int(d.loc[ok, 'has_30'].astype(bool).sum()):,} ({cp:.1f} %) | "
         f"{int(d.loc[d['osm_green_status'].eq('ok'), 'osm_green_has_30'].astype(bool).sum()):,} ({bp:.1f} %) |",
         f"| dwelling-weighted share >= {thr:.0f} % | {cw:.1f} % | {bw:.1f} % |",
         "", f"Agreement on the {int(both.sum()):,} parts valued under both: both >= {thr:.0f} %: {int((cross_c & cross_b).sum()):,}; "
         f"canopy only: {int((cross_c & ~cross_b).sum()):,}; OSM-park only: {int((~cross_c & cross_b).sum()):,}; "
         f"neither: {int((~cross_c & ~cross_b).sum()):,}.", ""]
    (out / "comparison.md").write_text("\n".join(L), encoding="utf-8")

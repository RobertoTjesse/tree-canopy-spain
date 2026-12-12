"""Rule 3 with and without dropping tall crowns as OBSERVERS: python scripts/diagnostics/rule3_tall_filters.py palma
Variants (obstruction raster untouched; per-variant tiles in data/interim/<city>/viewshed_<tag>/, production outputs untouched):
  all      every ITD crown (production)
  A        drop crowns > 35 m whose treetop is <= 2 m from a Catastro footprint   (rooftop/edge-return signature)
  B        drop every crown > 35 m                                                   (pipeline's own plausible-height cap)
"""
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from tree_canopy.config import load_city_config
from tree_canopy.indicators.rule3 import rule3
from tree_canopy.itd import load_trees
from tree_canopy.sources.catastro import load_dwellings

if __name__ == "__main__":
    cfg = load_city_config(sys.argv[1])
    dw, bld = load_dwellings(cfg)
    trees = load_trees(cfg)
    for c in ("x", "y", "height_m"):   # empty (sea) tiles leave object dtype / null rows after the concat
        trees[c] = pd.to_numeric(trees[c], errors="coerce")
    trees = trees[trees[["x", "y", "height_m"]].notna().all(axis=1)].reset_index(drop=True)
    tall = (trees.height_m > 35).to_numpy()
    st = shapely.STRtree(bld.geometry.to_numpy())
    ti = np.nonzero(tall)[0]
    (pi, _), dist = st.query_nearest(shapely.points(trees.x.to_numpy()[ti], trees.y.to_numpy()[ti]), return_distance=True,
                                     all_matches=False)
    near = np.zeros(len(trees), dtype=bool)
    near[ti[pi]] = dist <= 2.0
    variants = {"all": np.zeros(len(trees), bool), "A": tall & near, "B": tall}
    names = gpd.read_parquet(cfg.paths.outputs / "districts.geoparquet")[["district_id", "name"]]
    dist_of = pd.DataFrame(gpd.read_parquet(cfg.paths.outputs / "dwellings.geoparquet"))[["dwelling_id", "district_id"]]
    d = pd.DataFrame(dw.drop(columns="geometry"))[["dwelling_id", "dwellings_in_building", "building_id"]].merge(dist_of, on="dwelling_id")
    d["w"] = d.dwellings_in_building.fillna(0).astype(float) / d.groupby("building_id").dwelling_id.transform("size")
    d = d.merge(names, on="district_id", how="left").fillna({"name": "(outside)"})
    res = {}
    for tag, drop in variants.items():
        print(f"\n### variant {tag}: dropping {int(drop.sum())} crowns")
        out = rule3(cfg, dw, trees[~drop], str(cfg.paths.chm / "obs.vrt"), tag=f"tall_{tag}", force=True)
        res[tag] = d.merge(out[["dwelling_id", "trees_visible", "has_3", "rule3_status"]], on="dwelling_id")
    rows = []
    for unit in ["CITY"] + sorted(d.name.unique()):
        r = {"unit": unit}
        for tag, x in res.items():
            x = x[x.rule3_status == "ok"]
            if unit != "CITY":
                x = x[x.name == unit]
            wt = x.w
            r[f"{tag}_mean"] = x.trees_visible.astype(float).mean()
            r[f"{tag}_dw>=3%"] = 100 * np.average(x.has_3.astype(float), weights=wt) if wt.sum() > 0 else np.nan
            r[f"{tag}_parts>=3%"] = 100 * x.has_3.astype(float).mean()
        rows.append(r)
    pd.set_option("display.width", 300)
    print("\n", pd.DataFrame(rows).round(2).to_string(index=False))
    base = res["all"].set_index("dwelling_id")
    for tag in ("A", "B"):
        o = res[tag].set_index("dwelling_id")
        ok = (base.rule3_status == "ok") & (o.rule3_status == "ok")
        print(f"{tag}: parts whose count drops: {int((o.trees_visible[ok] < base.trees_visible[ok]).sum()):,}; "
              f"cross 3 -> below: {int((base.has_3[ok].astype(bool) & ~o.has_3[ok].astype(bool)).sum()):,}")

"""Old (centroid sample) vs new (polygon max) rule 3 per district: python scripts/diagnostics/compare_rule3_sampling.py palma"""
import sys

import geopandas as gpd
import numpy as np
import pandas as pd

from tree_canopy.config import load_city_config

cfg = load_city_config(sys.argv[1])
old = pd.DataFrame(gpd.read_parquet(cfg.paths.interim / "_prev" / "dwellings_centroid.geoparquet"))
new = pd.DataFrame(gpd.read_parquet(cfg.paths.outputs / "dwellings.geoparquet"))
names = gpd.read_parquet(cfg.paths.outputs / "districts.geoparquet")[["district_id", "name"]]
d = old[["dwelling_id", "district_id", "dwelling_weight", "trees_visible", "has_3", "rule3_status"]].merge(
    new[["dwelling_id", "trees_visible", "has_3", "rule3_status"]], on="dwelling_id", suffixes=("_old", "_new")).merge(names, on="district_id", how="left")
d["name"] = d["name"].fillna("(outside)")


def row(g, label):
    o, n = g[g.rule3_status_old == "ok"], g[g.rule3_status_new == "ok"]
    both = g[(g.rule3_status_old == "ok") & (g.rule3_status_new == "ok")]
    def w(x, col):
        wt = x.dwelling_weight.astype(float)
        return 100 * np.average(x[col].astype(float), weights=wt) if wt.sum() > 0 else float("nan")

    return {"unit": label, "valued_old": len(o), "valued_new": len(n),
            "mean_old": o.trees_visible_old.astype(float).mean(), "mean_new": n.trees_visible_new.astype(float).mean(),
            "parts>=3_old%": 100 * o.has_3_old.astype(float).mean(), "parts>=3_new%": 100 * n.has_3_new.astype(float).mean(),
            "dwell>=3_old%": w(o, "has_3_old"), "dwell>=3_new%": w(n, "has_3_new"),
            "zero_old%": 100 * (o.trees_visible_old.astype(float) == 0).mean(), "zero_new%": 100 * (n.trees_visible_new.astype(float) == 0).mean(),
            "flipped_to_3+": int(((both.has_3_old == False) & (both.has_3_new == True)).sum()),
            "flipped_from_3+": int(((both.has_3_old == True) & (both.has_3_new == False)).sum())}


rows = [row(d, "CITY")] + [row(g, k) for k, g in d.groupby("name")]
pd.set_option("display.width", 300)
print(pd.DataFrame(rows).round(2).to_string(index=False))

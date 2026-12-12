"""Audit of ITD crowns > 20 m / > 35 m against Catastro building footprints: python scripts/diagnostics/audit_tall_crowns.py palma"""
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer

from tree_canopy.config import load_city_config
from tree_canopy.sources.catastro import load_dwellings

cfg = load_city_config(sys.argv[1])
BUF = cfg.tuning.mask_buffer_m
_, bld = load_dwellings(cfg)
bgeo = bld.geometry.to_numpy()
tr = gpd.read_parquet(cfg.paths.outputs / "trees.geoparquet")
n = len(tr)
h = tr["height_m"].to_numpy()
print(f"crowns {n:,}; >20 m: {(h > 20).sum():,} ({100 * (h > 20).mean():.2f} %); >30 m: {(h > 30).sum():,}; "
      f">35 m: {(h > 35).sum():,}; >40 m: {(h > 40).sum():,}; max {h.max():.1f}")
print("height quantiles 50/90/99/99.9:", np.round(np.quantile(h, [.5, .9, .99, .999]), 1))

tree = shapely.STRtree(bgeo)
pts = shapely.points(tr["x"].to_numpy(), tr["y"].to_numpy())


def classify(mask: np.ndarray) -> pd.DataFrame:
    idx = np.nonzero(mask)[0]
    p = pts[idx]
    near = tree.query_nearest(p, return_distance=True, all_matches=False)
    pi, bj = near[0]
    d = near[1]
    out = pd.DataFrame({"i": idx[pi], "dist_building_m": d})
    out["in_building_buf"] = out["dist_building_m"] <= BUF
    # share of the crown polygon lying inside any building buffered BUF
    cg = tr.geometry.to_numpy()[out["i"].to_numpy()]
    tj, bk = tree.query(cg, predicate="dwithin", distance=BUF)
    cover = np.zeros(len(out))
    if len(tj):
        inter = shapely.area(shapely.intersection(cg[tj], shapely.buffer(bgeo[bk], BUF)))
        cover = np.bincount(tj, weights=inter, minlength=len(out))
    out["crown_in_bldg_share"] = np.clip(cover / np.maximum(tr["crown_area_m2"].to_numpy()[out["i"]], 1e-6), 0, 1)
    return out


for lo in (20, 35):
    c = classify(h > lo)
    print(f"\n== crowns > {lo} m: {len(c):,} ==")
    print(f"treetop within {BUF} m of a building footprint: {c.in_building_buf.sum():,} ({100 * c.in_building_buf.mean():.1f} %)")
    print(f"crown polygon overlapping a building buffer by >= 50 %: {(c.crown_in_bldg_share >= .5).sum():,}; >0 %: {(c.crown_in_bldg_share > 0).sum():,}")
    print("distance to nearest building footprint (m) quantiles 10/25/50/75/90:", np.round(c.dist_building_m.quantile([.1, .25, .5, .75, .9]).to_numpy(), 1))
    print("same for ALL crowns <= 20 m (reference), treetop within buffer: "
          f"{100 * classify((h <= 20) & (np.arange(n) % 40 == 0)).in_building_buf.mean():.1f} %")

c = classify(h > 35)
rng = np.random.default_rng(330300)
s = c.iloc[np.sort(rng.choice(len(c), size=min(30, len(c)), replace=False))].copy()
ll = Transformer.from_crs(cfg.epsg, 4326, always_xy=True)
t = tr.iloc[s["i"].to_numpy()]
s["lon"], s["lat"] = ll.transform(t["x"].to_numpy(), t["y"].to_numpy())
s["x"], s["y"] = t["x"].to_numpy(), t["y"].to_numpy()
s["height_m"], s["crown_m2"] = t["height_m"].to_numpy(), t["crown_area_m2"].to_numpy()
# crowns within 30 m that are also tall -> a tall *cluster* (forest/pine stand) vs a lone spike
tall = shapely.STRtree(pts[h > 35])
tq = tall.query(pts[s["i"].to_numpy()], predicate="dwithin", distance=30)
s["tall_nbrs_30m"] = np.bincount(tq[0], minlength=len(s)) - 1
alln = shapely.STRtree(pts)
aq = alln.query(pts[s["i"].to_numpy()], predicate="dwithin", distance=30)
s["all_nbrs_30m"] = np.bincount(aq[0], minlength=len(s)) - 1
pd.set_option("display.width", 250)
print("\n== 30 random crowns > 35 m (seed 330300) ==")
print(s.drop(columns="i").round({"dist_building_m": 1, "crown_in_bldg_share": 2, "lon": 5, "lat": 5, "x": 1, "y": 1, "height_m": 1, "crown_m2": 1}).to_string(index=False))

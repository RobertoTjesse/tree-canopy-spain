"""Validate the tree-viewshed rule 3 for a city: python scripts/validate_rule3.py palma

1. distribution per district + city   2. ten hand-checkable dwellings (coordinates, counted trees; recomputed
independently tree-by-tree and compared with the accumulated raster)   3. one tree's viewshed shape.
"""
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from pyproj import Transformer

from tree_canopy.config import load_city_config
from tree_canopy.indicators import rule3 as r3
from tree_canopy.itd import load_trees

cfg = load_city_config(sys.argv[1])
R = int(cfg.tuning.rule3_radius_m)
g = gpd.read_parquet(cfg.paths.outputs / "dwellings.geoparquet")
dist_names = gpd.read_parquet(cfg.paths.outputs / "districts.geoparquet")[["district_id", "name"]]
g = g.merge(dist_names, on="district_id", how="left")
g["name"] = g["name"].fillna("(outside districts)")
ok = g[g.rule3_status == "ok"].copy()
ok["trees_visible"] = ok["trees_visible"].astype(int)
ll = Transformer.from_crs(cfg.epsg, 4326, always_xy=True)

print("== 1. distribution of trees_visible per dwelling part (status ok) ==")
rows = []
for name, d in [("CITY", ok)] + list(ok.groupby("name")):
    v = d.trees_visible
    rows.append({"unit": name, "n": len(v), "mean": v.mean(), "median": v.median(), "p10": v.quantile(.1),
                 "p90": v.quantile(.9), "share>=3 %": 100 * (v >= 3).mean(), "share==0 %": 100 * (v == 0).mean()})
print(pd.DataFrame(rows).round(2).to_string(index=False))
print(f"excluded (no_lidar_coverage): {(g.rule3_status != 'ok').sum()} of {len(g)}")
w = ok["dwelling_weight"].astype(float)
print(f"dwelling-weighted share>=3: {100 * np.average((ok.trees_visible >= 3).astype(float), weights=w):.1f} %")

print("\n== 2. ten hand-checkable dwellings ==")
trees = load_trees(cfg)
tx, ty, th = r3.clean_trees(trees)
from scipy.spatial import cKDTree
kd = cKDTree(np.c_[tx, ty])
dens = cKDTree(np.c_[ok.geometry.x, ok.geometry.y])
ok["nb100"] = [len(x) for x in dens.query_ball_point(np.c_[ok.geometry.x, ok.geometry.y], 100)]
rng = np.random.default_rng(7)
centre = ok[(ok.name.str.contains("Centre")) & (ok.nb100 >= ok.nb100.quantile(.9))]
leafy = ok[(ok.name.str.contains("Ponent|Llevant")) & (ok.canopy_pct_500m >= ok.canopy_pct_500m.quantile(.9))
           & (ok.nb100 > 5)]
periph = ok[(ok.name.str.contains("Nord|Platja")) & (ok.nb100 <= 20) & (ok.nb100 >= 3)]
picks = [("dense centre", centre, 4), ("leafy", leafy, 3), ("peripheral", periph, 3)]
a_cache = {}


def window(x, y):
    kx, ky = int(x // r3.TILE_M), int(y // r3.TILE_M)
    if (kx, ky) not in a_cache:
        a, v = r3.read_window(str(cfg.paths.chm / "obs.vrt"), kx * r3.TILE_M, ky * r3.TILE_M)
        ap, vp = r3.pad_window(a, v, R)
        a_cache.clear()
        a_cache[(kx, ky)] = (a, ap)
    return a_cache[(kx, ky)], kx * r3.TILE_M, ky * r3.TILE_M


tbl = r3.disc_table(R)
vis_ds = rasterio.open(cfg.paths.outputs / "tree_visibility.tif")   # dwelling value = MAX over the polygon; the per-tree check is at the point pixel
mismatch = 0
for label, pool, k in picks:
    sel = pool.sample(min(k, len(pool)), random_state=int(rng.integers(1e6)))
    for _, d in sel.iterrows():
        x, y = d.geometry.x, d.geometry.y
        (a, ap), x0, y0 = window(x, y)
        n = a.shape[0]
        W = ap.shape[1]
        af = ap.ravel()
        halo = r3.HALO_M
        pr, pc = int((y0 + r3.TILE_M + halo) - y), int(x - (x0 - halo))     # dwelling pixel in the window
        cand = kd.query_ball_point([x, y], R + 2)   # pixel discs reach up to ~1.4 px further than point distance
        lines, seen = [], 0
        for i in cand:
            r, c = int((y0 + r3.TILE_M + halo) - ty[i]), int(tx[i] - (x0 - halo))
            if not (0 <= r < n and 0 <= c < n):
                continue
            z, bad = r3.observer_heights(np.array([th[i]]), np.array([a[r, c]]), 35.0, 1.7)
            tidx, vis = r3.visible_from_trees(af, W, np.array([(r + R) * W + c + R]), z, tbl, cfg.tuning.rule3_target_height_m)
            hit = np.nonzero(tidx[0] == (pr + R) * W + pc + R)[0]
            v = bool(vis[0][hit[0]]) if len(hit) else False
            seen += v
            lon, lat = ll.transform(tx[i], ty[i])
            lines.append((np.hypot(tx[i] - x, ty[i] - y), lat, lon, th[i], v))
        cv = int(next(vis_ds.sample([(x, y)]))[0])
        flag = "" if seen == cv else "   <-- MISMATCH with raster"
        mismatch += seen != cv
        lon, lat = ll.transform(x, y)
        print(f"\n[{label}] {d['name']}  {d.dwelling_id}\n  point  UTM {x:.1f}, {y:.1f}   lat/lon {lat:.6f}, {lon:.6f}   "
              f"roof/surface {a[pr, pc]:.1f} m   raster@point={cv}  polygon-max={d.trees_visible}  recomputed@point={seen}  "
              f"trees within 32 m (point dist)={len(lines)}{flag}")
        for dd, la, lo, h, v in sorted(lines)[:12]:
            print(f"    tree {dd:5.1f} m away  h={h:4.1f} m  lat/lon {la:.6f}, {lo:.6f}  {'VISIBLE' if v else 'blocked'}")
print(f"\nraster vs independent per-tree recomputation: {mismatch} mismatching dwellings of 10")

print("\n== 3. one tree's viewshed ==")
d = centre.iloc[len(centre) // 2]
(a, ap), x0, y0 = window(d.geometry.x, d.geometry.y)
cand = np.array(kd.query_ball_point([d.geometry.x, d.geometry.y], R))
halo, n = r3.HALO_M, a.shape[0]
best = None
for i in cand:
    r, c = int((y0 + r3.TILE_M + halo) - ty[i]), int(tx[i] - (x0 - halo))
    if 0 <= r < n and 0 <= c < n and th[i] > 6:
        best = (i, r, c)
        break
i, r, c = best
z, _ = r3.observer_heights(np.array([th[i]]), np.array([a[r, c]]), 35.0, 1.7)
W = ap.shape[1]
tidx, vis = r3.visible_from_trees(ap.ravel(), W, np.array([(r + R) * W + c + R]), z, tbl, 1.8)
grid = np.zeros((2 * R + 1, 2 * R + 1), dtype=int) - 1
grid[tbl["dr"] + R, tbl["dc"] + R] = vis[0].astype(int)
inside = grid >= 0
lon, lat = ll.transform(tx[i], ty[i])
print(f"tree at lat/lon {lat:.6f}, {lon:.6f}  height {th[i]:.1f} m  observer z {z[0]:.2f} m")
print(f"disc pixels {inside.sum()}, visible {int((grid == 1).sum())} = {100 * (grid == 1).sum() / inside.sum():.0f} % of the full disc")
rr, cc = np.nonzero(grid == 1)
print(f"visible extent: rows {rr.min() - R:+d}..{rr.max() - R:+d} m, cols {cc.min() - R:+d}..{cc.max() - R:+d} m, "
      f"max reach {np.hypot(rr - R, cc - R).max():.1f} m")
print("viewshed (# visible, . blocked, blank outside 30 m disc), every 2nd pixel, north up:")
for row in grid[::2]:
    print("  " + "".join("#" if v == 1 else ("." if v == 0 else " ") for v in row[::1]))

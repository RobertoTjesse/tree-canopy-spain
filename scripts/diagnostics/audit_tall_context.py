"""For crowns > 35 m: compare the crown height with the roof height of the nearest Catastro building (obstruction
raster p95 inside the footprint) and with the surrounding obstruction surface: python scripts/diagnostics/audit_tall_context.py palma"""
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import shapely
from rasterio.features import geometry_mask
from rasterio.windows import Window

from tree_canopy.chm import NODATA, read_clipped
from tree_canopy.config import load_city_config
from tree_canopy.sources.catastro import load_dwellings

cfg = load_city_config(sys.argv[1])
_, bld = load_dwellings(cfg)
bgeo = bld.geometry.to_numpy()
tr = gpd.read_parquet(cfg.paths.outputs / "trees.geoparquet")
tr = tr[tr.height_m > 35].reset_index(drop=True)
pts = shapely.points(tr.x.to_numpy(), tr.y.to_numpy())
st = shapely.STRtree(bgeo)
(pi, bj), dist = st.query_nearest(pts, return_distance=True, all_matches=False)
ds = rasterio.open(cfg.paths.chm / "obs.vrt")
rows = []
for k in range(len(tr)):
    x, y, h = tr.x[k], tr.y[k], tr.height_m[k]
    b = bgeo[bj[k]]
    R = 40
    c0, r0 = int(round(x - ds.transform.c)) - R, int(round(ds.transform.f - y)) - R
    a = read_clipped(ds, Window(c0, r0, 2 * R + 1, 2 * R + 1))
    tf = rasterio.transform.from_origin(ds.transform.c + c0, ds.transform.f - r0, 1, 1)
    inb = geometry_mask([b], a.shape, tf, invert=True, all_touched=True)
    roof = np.nanpercentile(np.where(a[inb] != NODATA, a[inb], np.nan), 95) if (inb & (a != NODATA)).any() else np.nan
    # surroundings 5-15 m ring, excluding building pixels: is the spike an isolated pixel cluster?
    yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
    ring = (np.hypot(yy, xx) >= 4) & (np.hypot(yy, xx) <= 12) & (a != NODATA) & ~inb
    rows.append({"x": x, "y": y, "h": h, "crown_m2": tr.crown_area_m2[k], "d_bld": dist[k], "bld_roof_p95": roof,
                 "ring_median": np.median(a[ring]) if ring.any() else np.nan, "ring_p90": np.percentile(a[ring], 90) if ring.any() else np.nan})
d = pd.DataFrame(rows)
d["h_minus_roof"] = d.h - d.bld_roof_p95
d["near_bld_2m"] = d.d_bld <= 2.0
d["roofish"] = d.near_bld_2m & (d.h_minus_roof.abs() <= 4)
pd.set_option("display.width", 250)
print(d.describe().round(1).to_string())
print("\nnear building (<=2 m):", int(d.near_bld_2m.sum()), "| of those with |h - roof p95| <= 4 m:", int(d.roofish.sum()))
print("crown_m2 < 10:", int((d.crown_m2 < 10).sum()), "| < 10 and near bld:", int(((d.crown_m2 < 10) & d.near_bld_2m).sum()))
print("far (> 25 m from any building):", int((d.d_bld > 25).sum()))
print("\nbuckets:")
print(pd.cut(d.d_bld, [0, 1.5, 2, 5, 25, 1e5]).value_counts().sort_index().to_string())
d.to_csv(cfg.paths.interim / "tall_crowns_context.csv", index=False)

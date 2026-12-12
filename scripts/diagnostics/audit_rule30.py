"""Rule-30 audit: canopy_pct_500m distribution per district + independent disc recomputation from the raw veg/obs VRTs.
python scripts/diagnostics/audit_rule30.py palma"""
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.windows import Window

from tree_canopy.chm import NODATA, read_clipped
from tree_canopy.config import load_city_config

cfg = load_city_config(sys.argv[1])
thr = cfg.tuning.rule30_threshold_pct
g = gpd.read_parquet(cfg.paths.outputs / "dwellings.geoparquet")
g = g.merge(gpd.read_parquet(cfg.paths.outputs / "districts.geoparquet")[["district_id", "name"]], on="district_id", how="left")
g["name"] = g["name"].fillna("(outside)")
print(f"threshold {thr} (percent scale, canopy_pct_500m is 0-100: max over city {g.canopy_pct_500m.max():.1f})")
rows = []
for nm, d in g.groupby("name"):
    ok = d[d.rule30_status == "ok"]
    c = ok.canopy_pct_500m
    rows.append({"district": nm, "parts": len(d), "ok": len(ok), "truncated_disc": int((d.rule30_status == "truncated_disc").sum()),
                 "no_lidar": int((d.rule30_status == "no_lidar_coverage").sum()), "mean": c.mean(), "p50": c.median(),
                 "p95": c.quantile(.95), "p99": c.quantile(.99), "max": c.max(), "n>=thr": int((c >= thr).sum()),
                 "max_gap_to_thr": thr - c.max()})
pd.set_option("display.width", 250)
print(pd.DataFrame(rows).round(2).to_string(index=False))

print("\nindependent check (direct disc on veg.vrt/obs.vrt, 0.5 m / 1 m pixels) at each district's p99 dwelling:")
for nm, d in g[g.rule30_status == "ok"].groupby("name"):
    r = d.sort_values("canopy_pct_500m").iloc[int(len(d) * .99)]
    x, y = r.geometry.x, r.geometry.y
    out = []
    for k, res in (("veg", .5), ("obs", 1.)):
        ds = rasterio.open(cfg.paths.chm / f"{k}.vrt")
        n = int(500 / res)
        c0, r0 = int(round((x - ds.transform.c) / res)) - n, int(round((ds.transform.f - y) / res)) - n
        a = read_clipped(ds, Window(c0, r0, 2 * n + 1, 2 * n + 1))
        yy, xx = np.mgrid[-n:n + 1, -n:n + 1]
        out.append(((a != NODATA) & (xx ** 2 + yy ** 2 <= n * n)).sum() * res * res)
    print(f"  {nm:50s} pipeline {r.canopy_pct_500m:6.2f} %  direct {100 * out[0] / out[1]:6.2f} %  "
          f"canopy {out[0]:,.0f} m2 / land {out[1]:,.0f} m2 (full disc {np.pi * 500 ** 2:,.0f})")

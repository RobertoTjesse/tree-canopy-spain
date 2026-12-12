"""Probe: does loading the real trees + dwellings make the known-good VRT window read die (SIGBUS)? Memory-pressure check."""
import resource

import numpy as np
import rasterio
import shapely
from rasterio.windows import from_bounds

from tree_canopy.config import load_city_config
from tree_canopy.itd import load_trees
from tree_canopy.sources.catastro import load_dwellings

NODATA = -9999.0


def rss_gb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1073741824


cfg = load_city_config("palma")
print(f"after config: peak RSS {rss_gb():.2f} GB", flush=True)

trees = load_trees(cfg)
print(f"trees: {len(trees):,}  peak RSS {rss_gb():.2f} GB", flush=True)

dw, _ = load_dwellings(cfg)
print(f"dwellings: {len(dw):,}  peak RSS {rss_gb():.2f} GB", flush=True)

print(f"dtypes: ", flush=True)
print(trees[["x", "y", "height_m", "crown_area_m2"]].dtypes, flush=True)
print(trees[["x", "y", "height_m", "crown_area_m2"]].head(3).to_string(), flush=True)

import pandas as pd  # noqa: E402

tx = pd.to_numeric(trees["x"], errors="coerce").to_numpy(dtype="float64")
ty = pd.to_numeric(trees["y"], errors="coerce").to_numpy(dtype="float64")
good = np.isfinite(tx) & np.isfinite(ty)
print(f"non-finite tree coords dropped: {(~good).sum():,}", flush=True)
tx, ty = tx[good], ty[good]
tp = shapely.points(tx, ty)
print(f"tree points built  peak RSS {rss_gb():.2f} GB", flush=True)

tree_idx = shapely.STRtree(tp)
print(f"STRtree built  peak RSS {rss_gb():.2f} GB", flush=True)

fp = dw.geometry.values
di, ti = tree_idx.query(fp, predicate="dwithin", distance=30.0)
print(f"pairs: {len(di):,}  peak RSS {rss_gb():.2f} GB", flush=True)

line = shapely.shortest_line(fp[di], tp[ti])
ob = shapely.get_coordinates(shapely.get_point(line, 0)).reshape(-1, 2)
print(f"observer points: {len(ob):,}  peak RSS {rss_gb():.2f} GB", flush=True)

with rasterio.open(str(cfg.paths.chm / "obs.vrt")) as ds:
    print("vrt opened", flush=True)
    for cx, cy in ob[:200]:
        key = (int(cx // 500), int(cy // 500))
        x0, y0 = key[0] * 500, key[1] * 500
        r = 35.0
        w = from_bounds(x0 - r, y0 - r, x0 + 500 + r, y0 + 500 + r, ds.transform).round_offsets().round_lengths()
        print(f"  read cell {key} off=({w.col_off},{w.row_off}) len=({w.width},{w.height})", flush=True)
        a = ds.read(1, window=w, boundless=True, fill_value=NODATA).astype("float32")
print(f"survived 200 reads  peak RSS {rss_gb():.2f} GB", flush=True)

from tree_canopy.indicators.rule3 import rule3  # noqa: E402

print("calling rule3 directly...", flush=True)
r3 = rule3(cfg, dw, trees, str(cfg.paths.chm / "obs.vrt"))
print(f"rule3 done: {len(r3):,} rows  peak RSS {rss_gb():.2f} GB", flush=True)
print(r3[["trees_visible", "has_3"]].describe(include="all").to_string(), flush=True)

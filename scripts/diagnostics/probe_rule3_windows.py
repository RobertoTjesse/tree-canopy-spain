"""Probe: replay rule 3's VRT window reads, printing each window first, to find the one that SIGBUSes."""
import sys

import numpy as np
import rasterio
from rasterio.windows import from_bounds

from tree_canopy.config import load_city_config

NODATA = -9999.0
cfg = load_city_config("palma")
vrt = str(cfg.paths.chm / "obs.vrt")
print("vrt:", vrt, flush=True)

with rasterio.open(vrt) as ds:
    b = ds.bounds
    print("bounds:", b, "size:", ds.width, ds.height, flush=True)
    n = 0
    bad = 0
    for x in np.arange(b.left, b.right, 500.0):
        for y in np.arange(b.bottom, b.top, 500.0):
            r = 35.0
            w = from_bounds(x - r, y - r, x + 500 + r, y + 500 + r, ds.transform).round_offsets().round_lengths()
            print(f"cell {x:.0f},{y:.0f} window off=({w.col_off},{w.row_off}) len=({w.width},{w.height})", flush=True)
            try:
                a = ds.read(1, window=w, boundless=True, fill_value=NODATA).astype("float32")
            except Exception as e:  # noqa: BLE001
                bad += 1
                print(f"  EXC {type(e).__name__}: {e}", flush=True)
                continue
            n += 1
            if a.shape != (int(w.height), int(w.width)):
                print(f"  SHAPE {a.shape} != {(w.height, w.width)}", flush=True)
    print(f"read ok: {n} windows, exceptions: {bad}", flush=True)

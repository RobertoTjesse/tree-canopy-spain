"""Derive a per-building height from the PNOA 'obs' surface (height above ground of all returns).

3D in QGIS needs an extrusion attribute. Catastro carries no height, but the obs raster already
contains the roof height of every building, so the max HAG inside each footprint is the building
height. Computed per 2 km block to keep memory bounded (the full 1 m grid would be 1.4 GB of index).
"""

from __future__ import annotations

import numpy as np
import geopandas as gpd
import rasterio
from rasterio.features import rasterize
from rasterio.windows import from_bounds
from shapely.geometry import box

REPO = __file__.rsplit("/scripts/", 1)[0]
OBS = f"{REPO}/data/interim/palma/chm/obs.vrt"
BLOCK = 2000.0


def main() -> None:
    b = gpd.read_parquet(f"{REPO}/data/interim/palma/buildings.parquet")
    b = b[b.geometry.notna() & ~b.geometry.is_empty]
    b["height_m"] = np.nan

    with rasterio.open(OBS) as src:
        minx, miny, maxx, maxy = src.bounds
        total = int((maxx - minx) // BLOCK + 1) * int((maxy - miny) // BLOCK + 1)
        done = 0
        x = minx
        while x < maxx:
            y = miny
            while y < maxy:
                cell = box(x, y, min(x + BLOCK, maxx), min(y + BLOCK, maxy))
                idx = b.index[b.geometry.intersects(cell)]
                done += 1
                if len(idx):
                    win = from_bounds(*cell.bounds, transform=src.transform)
                    obs = src.read(1, window=win, boundless=True, fill_value=np.nan)
                    if obs.size:
                        tr = src.window_transform(win)
                        shapes = ((g, i + 1) for i, (g, k) in
                                  enumerate(zip(b.geometry[idx], idx)))
                        zi = rasterize(shapes=shapes, out_shape=obs.shape, transform=tr,
                                       fill=0, dtype="int32", all_touched=False)
                        valid = np.isfinite(obs) & (zi > 0)
                        if valid.any():
                            acc = np.zeros(len(idx) + 1, dtype="float32")
                            np.maximum.at(acc, zi[valid], obs[valid].astype("float32"))
                            b.loc[idx, "height_m"] = acc[1:]
                y += BLOCK
            x += BLOCK
            print(f"  x={x:.0f} ({done}/{total} blocks)", flush=True)

    b["height_m"] = b["height_m"].fillna(0.0).clip(0, 200).round(2)
    nz = (b["height_m"] > 0).sum()
    print(f"buildings with height: {nz:,} / {len(b):,} "
          f"(median {b.loc[b.height_m > 0, 'height_m'].median():.1f} m, "
          f"p99 {b.height_m.quantile(0.99):.1f} m)")
    out = f"{REPO}/data/interim/palma/buildings_3d.parquet"
    b[["building_id", "currentUse", "is_residential", "height_m", "geometry"]].to_parquet(out)
    print(f"written: {out}")


if __name__ == "__main__":
    main()

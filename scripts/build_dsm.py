"""Absolute DSM = DTM (ground) + obs (height above ground), for 3D terrain in QGIS.

The obs surface already contains real roof shapes (slanted roofs, terraces, crowns) as height above
ground; adding the ground elevation gives an absolute surface usable as 3D terrain. Geometry only:
no orthophoto, no imagery, nothing draped over the analysis layers.

Streams block by block through a WarpedVRT so the full grid (555 Mpx) is never held in memory.

Usage: python scripts/build_dsm.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window

REPO = Path(__file__).resolve().parents[1]
DTM = REPO / "data/interim/palma/dtm/dtm.vrt"
OBS = REPO / "data/interim/palma/chm/obs.vrt"
OUT = REPO / "data/interim/palma/dsm_abs.tif"
NODATA = -9999.0


def main() -> None:
    for p in (DTM, OBS):
        if not p.exists():
            sys.exit(f"missing {p}")

    with rasterio.open(OBS) as obs:
        prof = obs.profile.copy()
        prof.update(driver="GTiff", dtype="float32", nodata=NODATA, compress="deflate",
                    tiled=True, blockxsize=512, blockysize=512, BIGTIFF="IF_SAFER")
        print(f"grid {obs.width}x{obs.height} @ {obs.res[0]} m")

        with WarpedVRT(rasterio.open(DTM), crs=obs.crs, transform=obs.transform,
                       width=obs.width, height=obs.height,
                       resampling=Resampling.bilinear) as ground_src, \
                rasterio.open(OUT, "w", **prof) as dst:
            # big chunks: the source COGs are tiled at 128 px, and per-block VRT reads would mean
            # 136k reprojections. 4096 px chunks hold ~64 MB per array and cut that to ~150 reads.
            CH = 4096
            n_valid = n_total = 0
            lo, hi = np.inf, -np.inf
            n_chunks = ((obs.height + CH - 1) // CH) * ((obs.width + CH - 1) // CH)
            done = 0
            for row in range(0, obs.height, CH):
                for col in range(0, obs.width, CH):
                    win = Window(col, row, min(CH, obs.width - col), min(CH, obs.height - row))
                    hg = obs.read(1, window=win).astype("float32")
                    g = ground_src.read(1, window=win).astype("float32")
                    out = np.full(hg.shape, NODATA, dtype="float32")
                    if g.shape == hg.shape:
                        valid = (np.isfinite(hg) & np.isfinite(g)
                                 & (hg != obs.nodata) & (g != NODATA))
                        out[valid] = g[valid] + hg[valid]
                        v = out[valid]
                        if v.size:
                            lo, hi = min(lo, float(v.min())), max(hi, float(v.max()))
                            n_valid += int(v.size)
                    dst.write(out, 1, window=win)
                    n_total += int(hg.size)
                    done += 1
                    if done % 20 == 0:
                        print(f"  {done}/{n_chunks} chunks", flush=True)

    print(f"written {OUT} ({OUT.stat().st_size / 1e6:.1f} MB)")
    print(f"elevation: min {lo:.1f} m, max {hi:.1f} m, valid {n_valid / max(n_total, 1) * 100:.1f} %")


if __name__ == "__main__":
    main()

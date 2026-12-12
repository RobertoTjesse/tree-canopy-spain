"""Build an absolute DTM (ground elevation, no vegetation/buildings) from the PNOA LAZ tiles.

The CHM pipeline kept only height-above-ground, so it cannot place anything at a real elevation.
This keeps ground returns (class 2) and writes Z at 2 m, tile by tile, then builds a VRT.

Usage: python scripts/build_dtm.py [--workers 3] [--res 2.0]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LAZ = REPO / "data/raw/pnoa/palma"
OUT = REPO / "data/interim/palma/dtm"
EXCLUDE = (1, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18)  # keep class 2 only


def tile_key(p: Path) -> str:
    # PNOA_2024_BAL_462-4382_H31_NPC03 -> 462-4382 (index 3; index 4 is the sheet)
    return p.stem.split("_")[3]


def make_pipeline(laz: Path, tif: Path, res: float) -> dict:
    return {"pipeline": [
        str(laz),
        {"type": "filters.range", "limits": "Classification[2:2]"},
        {"type": "writers.gdal", "filename": str(tif), "resolution": res, "output_type": "idw",
         "dimension": "Z", "window_size": 4, "gdaldriver": "GTiff", "data_type": "float32",
         "nodata": -9999.0},
    ]}


def run_one(laz: Path, res: float) -> tuple[str, bool, str]:
    tif = OUT / f"{tile_key(laz)}_dtm.tif"
    if tif.exists() and tif.stat().st_size > 1000:
        return tile_key(laz), True, "exists"
    jf = OUT / f".{tile_key(laz)}.json"
    jf.write_text(json.dumps(make_pipeline(laz, tif, res)))
    try:
        r = subprocess.run(["pdal", "pipeline", str(jf)], capture_output=True, text=True, timeout=900)
    finally:
        jf.unlink(missing_ok=True)
    if r.returncode != 0:
        return tile_key(laz), False, (r.stderr or r.stdout).strip().splitlines()[-1][:150]
    if not tif.exists() or tif.stat().st_size < 1000:
        return tile_key(laz), False, "no output written (no ground returns in tile?)"
    return tile_key(laz), True, "ok"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--res", type=float, default=2.0)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    tiles = sorted(LAZ.glob("*.laz"))
    if not tiles:
        sys.exit(f"no tiles in {LAZ}")
    print(f"{len(tiles)} tiles -> {OUT} at {args.res} m, {args.workers} workers", flush=True)

    ok = fail = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(run_one, t, args.res): t for t in tiles}
        for i, fut in enumerate(as_completed(futs), 1):
            key, good, msg = fut.result()
            ok += good
            fail += not good
            if not good:
                print(f"  FAIL {key}: {msg}", flush=True)
            if i % 25 == 0 or i == len(tiles):
                print(f"  {i}/{len(tiles)} done ({ok} ok, {fail} failed)", flush=True)

    vrt = OUT / "dtm.vrt"
    tifs = sorted(OUT.glob("*_dtm.tif"))
    subprocess.run(["gdalbuildvrt", "-overwrite", "-resolution", "average", str(vrt),
                    *map(str, tifs)], check=False)
    print(f"vrt: {vrt} ({len(tifs)} tiles)")
    print(f"done: {ok} ok, {fail} failed")


if __name__ == "__main__":
    main()

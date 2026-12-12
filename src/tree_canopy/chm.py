"""chm: tiled canopy-height + obstruction rasters from PNOA LAZ via PDAL (HAG), halo, COG per tile, VRT.

Per tile (2 km by default, from config) we write two Cloud-Optimised GeoTIFFs in the city CRS:
  <key>_veg.tif  max height-above-ground of vegetation classes, chm_resolution_m, nodata -9999;
                 pixels inside buffered Catastro footprints are set to nodata (rooftop false positives).
  <key>_obs.tif  max height-above-ground of every non-excluded return (buildings+trees+ground=0),
                 obstruction_resolution_m. Valid (!=nodata) = LiDAR-covered land; used for rule 30
                 denominators and rule 3 line-of-sight.
The HAG computation sees the tile PLUS a halo of the neighbouring tiles, so tile seams are clean.
Per-tile receipts: --force on one tile never invalidates the others.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
import rasterio.windows
from rasterio import features

from .config import CityConfig
from .receipts import Receipts
from .sources import pnoa

NODATA = -9999.0


def read_clipped(ds, win, fill: float = NODATA) -> np.ndarray:
    """Read ``win`` (integer offsets/lengths, may hang over the raster edge) WITHOUT boundless=True: boundless reads on
    the big VRTs die natively (SIGBUS, no traceback). Read the overlap only and paste it into a ``fill`` array."""
    out = np.full((int(win.height), int(win.width)), fill, dtype=ds.dtypes[0])
    r0, c0 = max(int(win.row_off), 0), max(int(win.col_off), 0)
    r1 = min(int(win.row_off + win.height), ds.height)
    c1 = min(int(win.col_off + win.width), ds.width)
    if r1 > r0 and c1 > c0:
        sub = ds.read(1, window=rasterio.windows.Window(c0, r0, c1 - c0, r1 - r0))
        out[r0 - int(win.row_off):r1 - int(win.row_off), c0 - int(win.col_off):c1 - int(win.col_off)] = sub
    return out


def tile_bounds(cfg: CityConfig, key: str) -> tuple[float, float, float, float]:
    kx, ky = (int(v) for v in key.split("-"))
    s = cfg.pnoa_tile_size_m
    return kx * 1000, ky * 1000, kx * 1000 + s, ky * 1000 + s


def _laz_index(cfg: CityConfig) -> dict[str, Path]:
    return {m.group(0): f for f in sorted(cfg.paths.raw_pnoa.glob("*.la[sz]")) if (m := pnoa.KEY_RE.search(f.name))}


def _neighbour_files(cfg: CityConfig, key: str, idx: dict[str, Path]) -> list[Path]:
    x0, y0, x1, y1 = tile_bounds(cfg, key)
    h = cfg.tuning.halo_m
    out = []
    for k, f in idx.items():
        bx0, by0, bx1, by1 = tile_bounds(cfg, k)
        if bx1 > x0 - h and bx0 < x1 + h and by1 > y0 - h and by0 < y1 + h:
            out.append(f)
    return out


def _class_ranges(classes: list[int]) -> str:
    return ",".join(f"Classification[{c}:{c}]" for c in classes)


def build_pipeline(cfg: CityConfig, key: str, files: list[Path], out: Path, kind: str) -> list:
    """One PDAL pipeline per product (PDAL runs a single leaf per pipeline), kind = 'veg' | 'obs'."""
    t = cfg.tuning
    x0, y0, x1, y1 = tile_bounds(cfg, key)
    h = t.halo_m
    p: list = [{"type": "readers.las", "filename": str(f), "override_srs": f"EPSG:{cfg.epsg}"} for f in files]
    if len(files) > 1:
        p.append({"type": "filters.merge"})
    p.append({"type": "filters.crop", "bounds": f"([{x0 - h},{x1 + h}],[{y0 - h},{y1 + h}])"})
    for c in t.exclude_classes:
        p.append({"type": "filters.range", "limits": f"Classification![{c}:{c}]"})
    p.append({"type": "filters.hag_nn", "count": 8, "max_distance": 100})
    p.append({"type": "filters.range", "limits": "HeightAboveGround[0:" + str(t.max_tree_height_m + 60) + "]"})
    if kind == "veg":
        p.append({"type": "filters.range", "limits": _class_ranges(t.veg_classes)})
    res = t.chm_resolution_m if kind == "veg" else t.obstruction_resolution_m
    p.append({"type": "writers.gdal", "filename": str(out), "resolution": res, "output_type": "max",
              "dimension": "HeightAboveGround", "bounds": f"([{x0},{x1}],[{y0},{y1}])", "nodata": NODATA,
              "data_type": "float32", "gdaldriver": "GTiff"})
    return p


def _cog(src: Path, dst: Path) -> None:
    subprocess.run(["gdal_translate", "-q", "-of", "COG", "-co", "COMPRESS=DEFLATE", "-co", "PREDICTOR=3",
                    str(src), str(dst)], check=True)


def mask_buildings(veg_path: Path, buildings: gpd.GeoDataFrame, buffer_m: float, min_h: float, max_h: float) -> dict:
    """Null veg pixels inside buffered footprints; null <min_h / >max_h; return counts (never crash)."""
    with rasterio.open(veg_path) as ds:
        a = ds.read(1)
        prof = ds.profile
        tf, shape = ds.transform, a.shape
    valid0 = a != NODATA
    sel = buildings.cx[tf.c:tf.c + tf.a * shape[1], tf.f + tf.e * shape[0]:tf.f]
    n_masked = 0
    if len(sel):
        m = features.rasterize(((g, 1) for g in sel.geometry.buffer(buffer_m)), out_shape=shape, transform=tf,
                               fill=0, dtype="uint8").astype(bool)
        n_masked = int((valid0 & m).sum())
        a[m] = NODATA
    low = (a != NODATA) & (a < min_h)
    high = (a != NODATA) & (a > max_h)
    a[low | high] = NODATA
    with rasterio.open(veg_path, "w", **prof) as ds:
        ds.write(a, 1)
    return {"veg_px_valid": int(valid0.sum()), "masked_building_px": n_masked,
            "dropped_below_min": int(low.sum()), "dropped_above_max": int(high.sum())}


def process_tile(cfg: CityConfig, key: str, buildings: gpd.GeoDataFrame | None) -> dict:
    idx = _laz_index(cfg)
    if key not in idx:
        raise FileNotFoundError(f"tile {key}: no LAZ in {cfg.paths.raw_pnoa}")
    files = [idx[key]] + [f for f in _neighbour_files(cfg, key, idx) if f != idx[key]]
    out_dir = cfg.paths.chm
    with tempfile.TemporaryDirectory(dir=out_dir) as td:
        td = Path(td)
        veg_t, obs_t = td / "veg.tif", td / "obs.tif"
        for kind, dst in (("veg", veg_t), ("obs", obs_t)):
            (td / f"{kind}.json").write_text(json.dumps(build_pipeline(cfg, key, files, dst, kind)))
            r = subprocess.run(["pdal", "pipeline", str(td / f"{kind}.json")], capture_output=True, text=True)
            if r.returncode != 0 or not dst.exists():
                raise RuntimeError(f"pdal ({kind}) failed for tile {key}: {(r.stderr or r.stdout).strip()[-600:]}")
        stats = mask_buildings(veg_t, buildings, cfg.tuning.mask_buffer_m, cfg.tuning.min_tree_height_m,
                               cfg.tuning.max_tree_height_m) if buildings is not None else {}
        _cog(veg_t, out_dir / f"{key}_veg.tif")
        _cog(obs_t, out_dir / f"{key}_obs.tif")
    return {"neighbours": len(files) - 1, **stats}


def build_vrt(cfg: CityConfig) -> None:
    for kind in ("veg", "obs"):
        tifs = sorted(str(p) for p in cfg.paths.chm.glob(f"*_{kind}.tif"))
        if tifs:
            subprocess.run(["gdalbuildvrt", "-q", "-srcnodata", str(NODATA), "-vrtnodata", str(NODATA),
                            str(cfg.paths.chm / f"{kind}.vrt"), *tifs], check=True)


def run_chm(cfg: CityConfig, workers: int = 1, force: bool = False, only: list[str] | None = None, log=print) -> dict:
    from .sources import catastro
    led = Receipts(cfg.paths.chm / "receipts.jsonl")
    idx = _laz_index(cfg)
    keys = only or sorted(idx)
    if not keys:
        raise FileNotFoundError(
            f"No PNOA LAZ in {cfg.paths.raw_pnoa}. Run `tree-canopy stage --city {cfg.slug}`; if it reports a manual "
            "CNIG export, follow that instruction first.")
    _, blds = catastro.load_dwellings(cfg)
    todo = [k for k in keys if force or not (led.done(k) and (cfg.paths.chm / f"{k}_veg.tif").exists())]
    if force and only:
        for k in only:
            led.forget(k)
    results: dict = {"done": [], "failed": {}, "skipped": [k for k in keys if k not in todo]}

    def one(k: str):
        try:
            info = process_tile(cfg, k, blds)
            led.record(k, **info)
            log(f"chm tile {k} ok {info}")
            results["done"].append(k)
        except Exception as exc:  # per-tile isolation: a crash resumes, others unaffected
            led.record(k, status="failed", error=str(exc)[:500])
            log(f"chm tile {k} FAILED: {exc}")
            results["failed"][k] = str(exc)[:500]

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, todo))
    build_vrt(cfg)
    return results

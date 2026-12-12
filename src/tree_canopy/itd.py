"""itd: individual tree detection on the vegetation CHM (gaussian smooth → local maxima → watershed).

Per tile, with a halo read from the VRT so crowns on tile seams are segmented whole; a tree belongs to the
tile that contains its treetop (so nothing is double counted). Per-tile receipts + parquet.
scikit-image/scipy replace WhiteboxTools (spec §4 allows it).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio import features
from rasterio.windows import from_bounds
from scipy import ndimage as ndi
from shapely.geometry import shape
from skimage.feature import peak_local_max
from skimage.segmentation import watershed

from .chm import NODATA, read_clipped, tile_bounds
from .config import CityConfig
from .receipts import Receipts


def detect(chm: np.ndarray, res: float, sigma_m: float, min_dist_m: float, min_h: float):
    """Return (labels, peaks[(row,col)], smoothed). Pure function, unit-testable."""
    valid = chm != NODATA
    h = np.where(valid, chm, 0.0).astype("float32")
    sm = ndi.gaussian_filter(h, sigma=sigma_m / res) if sigma_m > 0 else h
    mask = valid & (sm >= min_h * 0.75)
    pk = peak_local_max(sm, min_distance=max(1, int(round(min_dist_m / res))), threshold_abs=min_h, labels=mask.astype("uint8"),
                        exclude_border=False)
    markers = np.zeros(h.shape, dtype="int32")
    markers[pk[:, 0], pk[:, 1]] = np.arange(1, len(pk) + 1)
    lab = watershed(-sm, markers, mask=mask)
    return lab, pk, h


def process_tile(cfg: CityConfig, key: str) -> gpd.GeoDataFrame:
    t = cfg.tuning
    x0, y0, x1, y1 = tile_bounds(cfg, key)
    hb = t.halo_m
    with rasterio.open(cfg.paths.chm / "veg.vrt") as ds:
        win = from_bounds(x0 - hb, y0 - hb, x1 + hb, y1 + hb, ds.transform).round_offsets().round_lengths()
        a = read_clipped(ds, win)
        tf = ds.window_transform(win)
    res = abs(tf.a)
    lab, pk, h = detect(a, res, t.itd_sigma_m, t.itd_min_distance_m, t.min_tree_height_m)
    rows = []
    shapes = features.shapes(lab.astype("int32"), mask=lab > 0, transform=tf)
    geoms = {int(v): shape(g) for g, v in shapes}
    for i, (r, c) in enumerate(pk, start=1):
        x, y = tf * (c + 0.5, r + 0.5)
        if not (x0 <= x < x1 and y0 <= y < y1) or i not in geoms:
            continue
        m = lab == i
        rows.append({"tree_id": f"{key}-{i}", "tile": key, "x": x, "y": y, "height_m": float(h[r, c]),
                     "crown_area_m2": float(m.sum() * res * res), "geometry": geoms[i]})
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=cfg.epsg,
                            columns=["tree_id", "tile", "x", "y", "height_m", "crown_area_m2", "geometry"])


def run_itd(cfg: CityConfig, workers: int = 1, force: bool = False, only: list[str] | None = None, log=print) -> dict:
    led = Receipts(cfg.paths.itd / "receipts.jsonl")
    chm_led = Receipts(cfg.paths.chm / "receipts.jsonl")
    keys = only or sorted(chm_led.keys())
    if not keys:
        raise FileNotFoundError(f"No CHM tiles for {cfg.slug}; run `tree-canopy chm --city {cfg.slug}` first")
    res = {"done": [], "skipped": [], "failed": {}}

    def one(k):
        p = cfg.paths.itd / f"{k}.parquet"
        if led.done(k) and p.exists() and not force:
            res["skipped"].append(k)
            return
        try:
            g = process_tile(cfg, k)
            g.to_parquet(p)
            led.record(k, trees=len(g))
            res["done"].append(k)
            log(f"itd tile {k}: {len(g)} trees")
        except Exception as exc:
            led.record(k, status="failed", error=str(exc)[:500])
            res["failed"][k] = str(exc)[:500]
    if workers <= 1:
        for k in keys:   # main thread: GDAL VRT reads in a worker thread (small macOS thread stack) segfault intermittently
            one(k)
    else:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(one, keys))
    trees = load_trees(cfg)
    if len(trees):
        trees.to_parquet(cfg.paths.outputs / "trees.geoparquet")
        q = trees["crown_area_m2"].quantile([.05, .25, .5, .75, .95]).round(2).to_dict()
        (cfg.paths.itd / "calibration.json").write_text(pd.Series({
            "n_trees": len(trees), "crown_area_m2_quantiles": {str(k): v for k, v in q.items()},
            "height_m_quantiles": {str(k): v for k, v in trees["height_m"].quantile([.05, .5, .95]).round(2).to_dict().items()},
        }).to_json(indent=1))
    return res


def load_trees(cfg: CityConfig) -> gpd.GeoDataFrame:
    fs = sorted(cfg.paths.itd.glob("*.parquet"))
    if not fs:
        return gpd.GeoDataFrame({"tree_id": [], "x": [], "y": [], "height_m": [], "crown_area_m2": []},
                                geometry=[], crs=cfg.epsg)
    return gpd.GeoDataFrame(pd.concat([gpd.read_parquet(f) for f in fs], ignore_index=True), crs=cfg.epsg)

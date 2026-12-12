"""Rule 30 — canopy cover ≥ 30 % of land area within 500 m of each dwelling.

Per tile, the veg CHM (valid pixel = canopy ≥ min height, rooftops masked) and the obstruction raster (valid
pixel = LiDAR-covered land) are reduced to a coarse grid (canopy_grid_m) of canopy-area and land-area per cell.
A disc convolution (FFT) over the city grid then yields canopy and land area inside the disc for EVERY cell at
once; dwellings just index their cell. Discs truncated by the municipal/LiDAR edge (land < min_disc_land_ratio of
the full disc) are excluded and reported, never extrapolated.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import rasterio
from scipy.signal import fftconvolve

from ..chm import NODATA, tile_bounds
from ..config import CityConfig
from ..receipts import Receipts


def _reduce(arr: np.ndarray, f: int, px_area: float) -> np.ndarray:
    h, w = (arr.shape[0] // f) * f, (arr.shape[1] // f) * f
    v = (arr[:h, :w] != NODATA).reshape(h // f, f, w // f, f).sum(axis=(1, 3))
    return v.astype("float32") * px_area


def build_grids(cfg: CityConfig, extent: tuple[float, float, float, float]):
    """Return (canopy_m2, land_m2, origin_x, origin_y_top, cell) on the city grid covering ``extent``."""
    t = cfg.tuning
    cell = t.canopy_grid_m
    x0, y0, x1, y1 = (np.floor(extent[0] / cell) * cell, np.floor(extent[1] / cell) * cell,
                      np.ceil(extent[2] / cell) * cell, np.ceil(extent[3] / cell) * cell)
    W, H = int((x1 - x0) / cell), int((y1 - y0) / cell)
    canopy = np.zeros((H, W), dtype="float32")
    land = np.zeros((H, W), dtype="float32")
    led = Receipts(cfg.paths.chm / "receipts.jsonl")
    for key in led.keys():
        bx0, by0, bx1, by1 = tile_bounds(cfg, key)
        for kind, grid, res in (("veg", canopy, t.chm_resolution_m), ("obs", land, t.obstruction_resolution_m)):
            p = cfg.paths.chm / f"{key}_{kind}.tif"
            if not p.exists():
                continue
            with rasterio.open(p) as ds:
                a = ds.read(1)
            f = int(round(cell / res))
            red = _reduce(a, f, res * res)
            c0 = int(round((bx0 - x0) / cell))
            r0 = int(round((y1 - by1) / cell))
            r1, c1 = r0 + red.shape[0], c0 + red.shape[1]
            rs, cs = max(r0, 0), max(c0, 0)
            re_, ce = min(r1, H), min(c1, W)
            if re_ > rs and ce > cs:
                grid[rs:re_, cs:ce] += red[rs - r0:re_ - r0, cs - c0:ce - c0]
    return canopy, land, x0, y1, cell


def disc_kernel(radius_m: float, cell: float) -> np.ndarray:
    n = int(np.ceil(radius_m / cell))
    yy, xx = np.mgrid[-n:n + 1, -n:n + 1]
    return ((xx * cell) ** 2 + (yy * cell) ** 2 <= radius_m ** 2).astype("float32")


def rule30_from_grids(canopy, land, xs, ys, x0, ytop, cell, radius_m, min_ratio, thr_pct) -> pd.DataFrame:
    k = disc_kernel(radius_m, cell)
    C = fftconvolve(canopy, k, mode="same")
    L = fftconvolve(land, k, mode="same")
    col = np.floor((xs - x0) / cell).astype(int)
    row = np.floor((ytop - ys) / cell).astype(int)
    ok = (row >= 0) & (row < C.shape[0]) & (col >= 0) & (col < C.shape[1])
    c = np.full(len(xs), np.nan)
    l = np.full(len(xs), np.nan)
    c[ok], l[ok] = C[row[ok], col[ok]], L[row[ok], col[ok]]
    full = k.sum() * cell * cell
    status = np.where(~ok | (l <= 0), "no_lidar_coverage",
                      np.where(l < min_ratio * full, "truncated_disc", "ok"))
    pct = np.where(status == "ok", 100.0 * np.clip(c, 0, None) / np.where(l > 0, l, np.nan), np.nan)
    out = pd.DataFrame({"canopy_pct_500m": pct, "rule30_status": status})
    out["has_30"] = pd.array(pct >= thr_pct, dtype="boolean")
    out.loc[status != "ok", "has_30"] = pd.NA
    return out


def rule30(cfg: CityConfig, dwellings) -> pd.DataFrame:
    t = cfg.tuning
    # extent: all dwellings plus the radius so discs at the edge see their surroundings
    xs, ys = dwellings["x"].to_numpy(), dwellings["y"].to_numpy()
    r = t.canopy_radius_m
    canopy, land, x0, ytop, cell = build_grids(cfg, (xs.min() - r, ys.min() - r, xs.max() + r, ys.max() + r))
    res = rule30_from_grids(canopy, land, xs, ys, x0, ytop, cell, r, t.min_disc_land_ratio, t.rule30_threshold_pct)
    res.insert(0, "dwelling_id", dwellings["dwelling_id"].to_numpy())
    return res


def load_canopy_grids(cfg: CityConfig):
    """Grids written by ``tree-canopy canopy`` (sources/canopy.py): canopy m2 + land m2 per canopy_grid_m cell."""
    from ..sources.canopy import grids_path
    z = np.load(grids_path(cfg))
    return z["canopy"], z["land"], float(z["x0"]), float(z["ytop"]), float(z["cell"])


def rule30_canopy(cfg: CityConfig, dwellings) -> pd.DataFrame:
    """Rule 30 from a LiDAR-free canopy source: same disc/land/truncation logic as the CHM path."""
    t = cfg.tuning
    canopy, land, x0, ytop, cell = load_canopy_grids(cfg)
    res = rule30_from_grids(canopy, land, dwellings["x"].to_numpy(), dwellings["y"].to_numpy(), x0, ytop, cell,
                            t.canopy_radius_m, t.min_disc_land_ratio, t.rule30_threshold_pct)
    res.insert(0, "dwelling_id", dwellings["dwelling_id"].to_numpy())
    return res


def osm_green_pct(cfg: CityConfig, dwellings, green) -> pd.DataFrame:
    """BASELINE PROXY (not a canopy measure): % of land within 500 m that is an OSM public park (>= green_min_area_m2).

    Rasterised at cell/2 on the canopy grid, with the same land denominator and truncation rule as the canopy path,
    so the two columns differ only in the numerator.
    """
    from rasterio.features import rasterize
    from rasterio.transform import from_origin
    t = cfg.tuning
    _, land, x0, ytop, cell = load_canopy_grids(cfg)
    g = green[green.geometry.area >= t.green_min_area_m2]
    sub = 2
    H, W = land.shape
    m = rasterize([(geom, 1) for geom in g.geometry], out_shape=(H * sub, W * sub),
                  transform=from_origin(x0, ytop, cell / sub, cell / sub), fill=0, dtype="uint8")
    park = m.reshape(H, sub, W, sub).mean(axis=(1, 3)).astype("float32") * cell * cell
    park = np.minimum(park, land)
    res = rule30_from_grids(park, land, dwellings["x"].to_numpy(), dwellings["y"].to_numpy(), x0, ytop, cell,
                            t.canopy_radius_m, t.min_disc_land_ratio, t.rule30_threshold_pct)
    return res.rename(columns={"canopy_pct_500m": "osm_green_pct_500m", "has_30": "osm_green_has_30",
                               "rule30_status": "osm_green_status"}).assign(dwelling_id=dwellings["dwelling_id"].to_numpy())

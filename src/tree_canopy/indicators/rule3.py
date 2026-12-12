"""Rule 3 — at least N trees visible from where a person stands, by viewshed FROM EACH TREE.

Method (same as the 3-30-300-regel Zuid-Holland pipeline, see METHOD.md / .hermes-task/SPEC-rule3-treeviewshed.md):

  for every tree within 30 m of a dwelling:
      observer  = the tree's canopy top (``height_m`` above ground, from the CHM), at the tree's own pixel
      target    = every pixel within 30 m (2D), at (obstruction surface + 1.8 m)  -- an eye / window at the RECEIVING pixel
      visible   = no obstruction pixel on the line between them rises above the sight line
      accumulator[visible pixels] += 1
  then, per dwelling (Catastro buildingpart polygon), ``trees_visible`` = the MAX of the accumulator over the pixels the
  polygon touches (a home sees the trees if any part of it -- any window -- does; owner decision; pixels whose centre is inside the
  polygon, plus the representative-point pixel). The value at the
  representative point is kept as ``trees_visible_centroid`` for comparison.

A pixel value is therefore "number of trees that can see this pixel". 0 means "no tree within 30 m can see it", not
nodata. Work is done per 500 m tile with a 35 m halo (>= max distance) on every side: trees and obstructions in the
halo are used, the accumulator is cropped to the inner tile before it is written. Skipping the halo undercounts a
grid of seams.

The obstruction raster (``obs.vrt``) is height-above-ground, so ground is treated as flat (terrain slope ignored).
Vectorised over trees with numpy; the Python loop is over 500 m tiles and tree batches, never over single trees.
"""

from __future__ import annotations

import multiprocessing as mp
import os
import subprocess
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import shapely
from rasterio import features
from rasterio.transform import from_origin
from rasterio.windows import Window

from ..chm import NODATA, read_clipped
from ..config import CityConfig

TILE_M = 500
HALO_M = 35          # >= rule3_radius_m, asserted at runtime
OWN_CROWN_SKIP_PX = 1.5   # sight-line samples closer than this to the observer are ignored
BATCH = 24           # trees per numpy batch: (BATCH x ~2800 targets x <=30 steps) float32 gather


# ---------------------------------------------------------------------------------------------- geometry kernel

@lru_cache(maxsize=4)
def disc_table(radius_px: int) -> dict:
    """Static ray table for one observer pixel: target offsets inside the disc and the intermediate samples.

    For a target (dr, dc) at pixel distance d, K = ceil(d) samples at fractions k/K (k = 1..K-1), i.e. <= 1 px apart;
    samples that round onto the observer or the target pixel are masked.
    """
    r = np.arange(-radius_px, radius_px + 1)
    dr, dc = np.meshgrid(r, r, indexing="ij")
    dr, dc = dr.ravel(), dc.ravel()
    dist = np.hypot(dr, dc)
    m = dist <= radius_px
    dr, dc, dist = dr[m], dc[m], dist[m]
    K = np.maximum(np.ceil(dist).astype(int), 1)
    S = max(int(K.max()) - 1, 1)
    k = np.arange(1, S + 1)[None, :]
    frac = k / K[:, None]
    ok = k < K[:, None]
    sr = np.rint(dr[:, None] * frac).astype(np.int32)
    sc = np.rint(dc[:, None] * frac).astype(np.int32)
    ok &= ~((sr == 0) & (sc == 0)) & ~((sr == dr[:, None]) & (sc == dc[:, None]))
    # the observer sits at the very top of its own crown: neighbouring cells of that same crown (<= 1 px away, equal
    # height on a 1 m max-grid) are beside/below the eye, not in front of it, so they never block
    ok &= (dist[:, None] * frac) >= OWN_CROWN_SKIP_PX
    return {"dr": dr.astype(np.int32), "dc": dc.astype(np.int32), "dist": dist, "sr": sr, "sc": sc,
            "frac": frac.astype(np.float32), "ok": ok, "radius": radius_px}


def visible_from_trees(af: np.ndarray, width: int, base: np.ndarray, z_obs: np.ndarray, tbl: dict,
                       target_h: float) -> tuple[np.ndarray, np.ndarray]:
    """Viewshed for a batch of trees on a flat float32 obstruction array (row length ``width``, padded by >= radius
    pixels so every index is valid). ``base`` = flat pixel index per tree, ``z_obs`` = observer height above ground.
    Returns (target flat index (B,P), visible (B,P)); a target sits ``target_h`` above the obstruction surface."""
    toff = tbl["dr"] * width + tbl["dc"]
    soff = tbl["sr"] * width + tbl["sc"]
    tidx = base[:, None] + toff[None, :]
    zt = af[tidx] + np.float32(target_h)
    g = af[base[:, None, None] + soff[None, :, :]]
    zo = z_obs.astype(np.float32)[:, None, None]
    line = zo + (zt[:, :, None] - zo) * tbl["frac"][None, :, :]
    blocked = ((g > line) & tbl["ok"][None, :, :]).any(axis=2)
    return tidx, ~blocked


def pad_window(a: np.ndarray, valid: np.ndarray, p: int):
    h, w = a.shape
    ap = np.zeros((h + 2 * p, w + 2 * p), dtype=np.float32)
    ap[p:p + h, p:p + w] = a
    vp = np.zeros(ap.shape, dtype=bool)
    vp[p:p + h, p:p + w] = valid
    return ap, vp


def accumulate_tile(a: np.ndarray, valid: np.ndarray, rows: np.ndarray, cols: np.ndarray, z_obs: np.ndarray,
                    radius_px: int, target_h: float, batch: int = BATCH) -> np.ndarray:
    """Sum of the viewsheds of all trees, window-shaped int32. ``a``/``valid`` = obstruction heights / LiDAR coverage
    of the (halo-extended) window; trees (rows, cols) lie inside it. Targets without LiDAR are not counted."""
    p = radius_px
    h, w = a.shape
    ap, vp = pad_window(a, valid, p)
    W = ap.shape[1]
    af, vf = ap.ravel(), vp.ravel()
    tbl = disc_table(radius_px)
    acc = np.zeros(af.size, dtype=np.int32)
    base_all = ((rows + p) * W + (cols + p)).astype(np.int64)
    for s in range(0, len(base_all), batch):
        sl = slice(s, s + batch)
        tidx, vis = visible_from_trees(af, W, base_all[sl], z_obs[sl], tbl, target_h)
        vis &= vf[tidx]
        acc += np.bincount(tidx[vis], minlength=af.size).astype(np.int32)
    return acc.reshape(ap.shape)[p:p + h, p:p + w]


def observer_heights(height_m: np.ndarray, obs_at_tree: np.ndarray, max_plausible: float, fallback_m: float):
    """Observer height above ground per tree + the fallback mask.

    canopy top = ``height_m`` (HAG from the 0.5 m CHM) = surface at the tree pixel + observerHeight, so the additive
    observer height on the tree's own pixel reproduces it. Plausibility: canopy_top - local ground (0 in a HAG frame)
    must be in (0, max_plausible]; otherwise the observer is ``fallback_m`` above that pixel's surface (``obs_at_tree``).
    """
    bad = ~np.isfinite(height_m) | (height_m <= 0) | (height_m > max_plausible)
    z = np.where(bad, obs_at_tree + fallback_m, height_m)
    return z.astype(np.float32), bad


# ---------------------------------------------------------------------------------------------- per-tile worker

def read_window(obs_vrt: str, x0: float, y0: float, halo: int = HALO_M):
    """Obstruction window of the 500 m tile at (x0, y0) plus ``halo`` on every side -> (a, valid)."""
    n = TILE_M + 2 * halo
    with rasterio.open(obs_vrt) as ds:
        assert abs(ds.transform.a) == 1.0, "rule3 accumulator assumes the 1 m obstruction raster"
        col0 = int(round(x0 - halo - ds.transform.c))
        row0 = int(round(ds.transform.f - (y0 + TILE_M + halo)))
        raw = read_clipped(ds, Window(col0, row0, n, n)).astype("float32")
    valid = raw != NODATA
    return np.where(valid, raw, 0.0).astype("float32"), valid


def _tile_job(job: dict) -> dict:
    """One 500 m tile: read obstruction window (tile + halo), accumulate, crop, write, sample dwellings."""
    kx, ky = job["key"]
    x0, y0 = kx * TILE_M, ky * TILE_M
    halo, n = HALO_M, TILE_M + 2 * HALO_M
    out_tif = Path(job["out_dir"]) / f"{kx}-{ky}_vis.tif"
    a, valid = read_window(job["obs_vrt"], x0, y0)
    # window pixel (row, col): x = x0 - halo + col, y = y0 + TILE_M + halo - row
    cols = np.floor(job["tx"] - (x0 - halo)).astype(int)
    rows = np.floor((y0 + TILE_M + halo) - job["ty"]).astype(int)
    inside = (cols >= 0) & (cols < n) & (rows >= 0) & (rows < n)
    cols, rows, th = cols[inside], rows[inside], job["th"][inside]
    z, bad = observer_heights(th, a[rows, cols], job["max_plausible_m"], job["fallback_obs_m"])
    if out_tif.exists() and not job["force"]:
        with rasterio.open(out_tif) as ts:
            inner = ts.read(1).astype("int32")
    else:
        acc = accumulate_tile(a, valid, rows, cols, z, job["radius_px"], job["target_h"]) if len(rows) \
            else np.zeros((n, n), "int32")
        inner = acc[halo:halo + TILE_M, halo:halo + TILE_M]          # crop the halo off before writing
        prof = dict(driver="GTiff", height=TILE_M, width=TILE_M, count=1, dtype="uint16", crs=job["crs"],
                    transform=from_origin(x0, y0 + TILE_M, 1.0, 1.0), compress="deflate", tiled=True,
                    blockxsize=256, blockysize=256)       # deliberately NO nodata: 0 = no tree sees this pixel
        with rasterio.open(out_tif, "w", **prof) as ds_out:
            ds_out.write(np.clip(inner, 0, 65535).astype("uint16"), 1)
    dc = np.floor(job["dx"] - x0).astype(int)
    dr = np.floor((y0 + TILE_M) - job["dy"]).astype(int)
    ok = (dc >= 0) & (dc < TILE_M) & (dr >= 0) & (dr < TILE_M)
    dcc, drc = np.clip(dc, 0, TILE_M - 1), np.clip(dr, 0, TILE_M - 1)
    pmax, pcov = polygon_zonal_max(job["pwkb"], job["player"], inner, valid[halo:halo + TILE_M, halo:halo + TILE_M],
                                   x0, y0)
    return {"key": job["key"], "idx": job["didx"], "counts": np.where(ok, inner[drc, dcc], -1),
            "covered": ok & valid[drc + halo, dcc + halo], "n_trees": int(len(rows)), "n_fallback": int(bad.sum()),
            "pidx": job["pidx"], "pmax": pmax, "pcov": pcov}


def polygon_zonal_max(wkb: np.ndarray, layer: np.ndarray, inner: np.ndarray, valid_inner: np.ndarray,
                      x0: float, y0: float) -> tuple[np.ndarray, np.ndarray]:
    """Max of ``inner`` (500 x 500 accumulator) over the pixels of each polygon, plus whether any of them has LiDAR.

    Vectorised: all polygons of the tile are rasterised into ONE label raster (pixel centre inside the polygon, the
    usual zonal-statistics rule; ``all_touched`` would let neighbouring parts steal each other's edge pixels), then
    reduced with a single ``np.maximum.at``. Catastro parts that overlap each other would overwrite labels, so
    overlapping ones are given ``layer`` 1 and rasterised in a second pass. Parts too small/thin to contain any pixel
    centre fall back to every pixel they touch (a short loop over those parts only).
    Returns (max per polygon, -1 when no pixel of this tile; covered per polygon).
    """
    m = len(wkb)
    best = np.full(m, -1, dtype="int64")
    cov = np.zeros(m, dtype=bool)
    if m == 0:
        return best, cov
    geoms = shapely.from_wkb(wkb)
    tf = from_origin(x0, y0 + TILE_M, 1.0, 1.0)
    seen = np.zeros(m, dtype=bool)
    for lay in np.unique(layer):
        sel = np.nonzero(layer == lay)[0]
        lab = features.rasterize(((geoms[i], int(i) + 1) for i in sel), out_shape=(TILE_M, TILE_M), transform=tf,
                                 fill=0, dtype="int32")
        nz = lab > 0
        li = lab[nz] - 1
        np.maximum.at(best, li, inner[nz].astype("int64"))
        cov |= np.bincount(li, weights=valid_inner[nz], minlength=m) > 0
        seen[li] = True
    inside = shapely.intersects(geoms, shapely.box(x0, y0, x0 + TILE_M, y0 + TILE_M))
    for i in np.nonzero(~seen & inside)[0]:
        bx0, by0, bx1, by1 = shapely.bounds(geoms[i])
        c0, c1 = max(int(np.floor(bx0 - x0)), 0), min(int(np.floor(bx1 - x0)) + 1, TILE_M)
        r0, r1 = max(int(np.floor(y0 + TILE_M - by1)), 0), min(int(np.floor(y0 + TILE_M - by0)) + 1, TILE_M)
        if c1 <= c0 or r1 <= r0:
            continue
        sub = features.rasterize([(geoms[i], 1)], out_shape=(r1 - r0, c1 - c0), all_touched=True, dtype="uint8",
                                 transform=from_origin(x0 + c0, y0 + TILE_M - r0, 1.0, 1.0)).astype(bool)
        if sub.any():
            best[i] = int(inner[r0:r1, c0:c1][sub].max())
            cov[i] = bool(valid_inner[r0:r1, c0:c1][sub].any())
    return best, cov


# ---------------------------------------------------------------------------------------------- orchestration

def prefilter_trees(tx: np.ndarray, ty: np.ndarray, polys: np.ndarray, radius: float) -> np.ndarray:
    """Mask of trees within ``radius`` of any dwelling polygon; every other tree can never contribute."""
    tree = shapely.STRtree(polys)
    ti, _ = tree.query(shapely.points(tx, ty), predicate="dwithin", distance=radius)
    m = np.zeros(len(tx), dtype=bool)
    m[ti] = True
    return m


def overlap_layers(polys: np.ndarray, min_area: float = 0.01) -> np.ndarray:
    """0/1 layer per polygon: of two overlapping parts (intersection > ``min_area`` m2) the later one goes to layer 1,
    so a single label raster per layer never overwrites a part."""
    tree = shapely.STRtree(polys)
    i, j = tree.query(polys, predicate="intersects")
    m = i < j
    i, j = i[m], j[m]
    a = shapely.area(shapely.intersection(polys[i], polys[j]))
    layer = np.zeros(len(polys), dtype="int8")
    layer[j[a > min_area]] = 1
    return layer


def clean_trees(trees: gpd.GeoDataFrame):
    """ITD parquet from empty (sea) tiles can leave object dtype / null rows after the concat -> coerce, drop."""
    x = pd.to_numeric(trees["x"], errors="coerce").to_numpy("float64")
    y = pd.to_numeric(trees["y"], errors="coerce").to_numpy("float64")
    h = pd.to_numeric(trees["height_m"], errors="coerce").to_numpy("float64")
    g = np.isfinite(x) & np.isfinite(y)
    return x[g], y[g], h[g]


def vis_dir(cfg: CityConfig, tag: str | None = None) -> Path:
    d = cfg.paths.interim / ("viewshed" if tag is None else f"viewshed_{tag}")
    d.mkdir(parents=True, exist_ok=True)
    return d


def build_visibility_cog(cfg: CityConfig, log=print) -> Path | None:
    """Mosaic the per-tile accumulators into one COG (deliverable). Area outside processed tiles = 0."""
    tifs = sorted(str(p) for p in vis_dir(cfg).glob("*_vis.tif"))
    if not tifs:
        return None
    vrt = vis_dir(cfg) / "visibility.vrt"
    subprocess.run(["gdalbuildvrt", "-q", str(vrt), *tifs], check=True)
    dst = cfg.paths.outputs / "tree_visibility.tif"
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["gdal_translate", "-q", "-of", "COG", "-co", "COMPRESS=DEFLATE", "-co", "BIGTIFF=IF_SAFER",
                    str(vrt), str(dst)], check=True)
    log(f"rule3: visibility COG {dst}")
    return dst


def rule3(cfg: CityConfig, dwellings: gpd.GeoDataFrame, trees: gpd.GeoDataFrame, obs_vrt: str, buildings=None,
          workers: int | None = None, force: bool = False, log=print, return_stats: bool = False,
          tag: str | None = None):
    """trees_visible / has_3 per dwelling = MAX of the accumulated tree viewsheds over the dwelling's polygon.

    ``dwellings`` carries the Catastro buildingpart polygon as geometry and ``x``/``y`` (representative point; also
    sampled, as ``trees_visible_centroid``). ``buildings`` is accepted for the old call signature and unused.
    ``tag`` writes the per-tile accumulators to ``viewshed_<tag>/`` and skips the deliverable COG (what-if runs).
    """
    t = cfg.tuning
    assert HALO_M >= t.rule3_radius_m, "halo must cover the maximum viewshed distance"
    n = len(dwellings)
    dx = dwellings["x"].to_numpy("float64")
    dy = dwellings["y"].to_numpy("float64")
    polys = dwellings.geometry.to_numpy()
    counts = np.full(n, -1, dtype="int64")       # centroid sample (previous method, kept for comparison)
    covered = np.zeros(n, dtype=bool)
    pmax = np.full(n, -1, dtype="int64")         # polygon max
    pcov = np.zeros(n, dtype=bool)
    stats = {"trees_total": 0, "trees_prefiltered": 0, "trees_fallback": 0, "tiles": 0}
    if len(trees):
        tx, ty, th = clean_trees(trees)
        stats["trees_total"] = int(len(tx))
        keep = prefilter_trees(tx, ty, polys, t.rule3_radius_m)
        tx, ty, th = tx[keep], ty[keep], th[keep]
    else:
        tx = ty = th = np.array([])
    stats["trees_prefiltered"] = int(len(tx))
    stats["trees_fallback"] = int(observer_heights(th, np.zeros(len(th)), t.rule3_max_plausible_height_m,
                                                   t.rule3_fallback_observer_m)[1].sum())
    log(f"rule3: {stats['trees_total']:,} trees -> {len(tx):,} within {t.rule3_radius_m:.0f} m of a dwelling polygon "
        f"({stats['trees_fallback']:,} on the 1.7 m fallback observer)")

    # tiles touched by at least one polygon bbox (a part spanning a tile edge is handled in each tile, max-merged);
    # a tree goes to every tile whose halo-extended extent contains it
    layer = overlap_layers(polys)
    wkb = shapely.to_wkb(polys)
    b = shapely.bounds(polys)
    kx0, kx1 = np.floor(b[:, 0] / TILE_M).astype(int), np.floor(b[:, 2] / TILE_M).astype(int)
    ky0, ky1 = np.floor(b[:, 1] / TILE_M).astype(int), np.floor(b[:, 3] / TILE_M).astype(int)
    tile_of: dict[tuple[int, int], list[np.ndarray]] = {}
    for ox in range(int((kx1 - kx0).max()) + 1):
        for oy in range(int((ky1 - ky0).max()) + 1):
            m = (kx0 + ox <= kx1) & (ky0 + oy <= ky1)
            idx = np.nonzero(m)[0]
            keys = np.stack([kx0[idx] + ox, ky0[idx] + oy], axis=1)
            for key in np.unique(keys, axis=0):
                tile_of.setdefault((int(key[0]), int(key[1])), []).append(idx[(keys == key).all(axis=1)])
    dkx, dky = np.floor(dx / TILE_M).astype(int), np.floor(dy / TILE_M).astype(int)
    vdir = vis_dir(cfg, tag)
    jobs = []
    for (kx, ky), parts in sorted(tile_of.items()):
        pidx = np.concatenate(parts)
        dm = (dkx == kx) & (dky == ky)
        x0, y0 = kx * TILE_M, ky * TILE_M
        tm = (tx >= x0 - HALO_M) & (tx < x0 + TILE_M + HALO_M) & (ty >= y0 - HALO_M) & (ty < y0 + TILE_M + HALO_M)
        jobs.append(dict(key=(kx, ky), obs_vrt=obs_vrt, out_dir=str(vdir),
                         radius_px=int(t.rule3_radius_m), target_h=t.rule3_target_height_m,
                         fallback_obs_m=t.rule3_fallback_observer_m, max_plausible_m=t.rule3_max_plausible_height_m,
                         force=force, crs=f"EPSG:{cfg.epsg}", tx=tx[tm], ty=ty[tm], th=th[tm],
                         dx=dx[dm], dy=dy[dm], didx=np.nonzero(dm)[0],
                         pidx=pidx, pwkb=wkb[pidx], player=layer[pidx]))
    stats["tiles"] = len(jobs)
    workers = workers or int(os.environ.get("TC_RULE3_WORKERS", max(1, min(6, (os.cpu_count() or 2) - 2))))
    log(f"rule3: {len(jobs)} tiles of {TILE_M} m (halo {HALO_M} m), {workers} workers")
    done = 0

    def take(r):
        nonlocal done
        counts[r["idx"]] = r["counts"]
        covered[r["idx"]] = r["covered"]
        np.maximum.at(pmax, r["pidx"], r["pmax"])
        np.logical_or.at(pcov, r["pidx"], r["pcov"])
        # the representative point lies inside its polygon, so its pixel always belongs to the polygon: include it
        # (it is the pixel the old centroid method read; guarantees polygon max >= centroid value)
        np.maximum.at(pmax, r["idx"], r["counts"])
        np.logical_or.at(pcov, r["idx"], r["covered"])
        done += 1
        if done % 20 == 0 or done == len(jobs):
            log(f"rule3: tile {done}/{len(jobs)}")

    if workers <= 1:
        for j in jobs:
            take(_tile_job(j))
    else:
        # spawn: a fresh interpreter per worker, no inherited GDAL state (see METHOD.md on the SIGBUS ordering)
        with ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context("spawn")) as ex:
            for f in as_completed([ex.submit(_tile_job, j) for j in jobs]):
                take(f.result())
    if tag is None:
        build_visibility_cog(cfg, log)

    out = dwellings[["dwelling_id"]].copy()
    cov = pcov & (pmax >= 0)
    out["trees_visible"] = np.where(cov, pmax, -1)
    out["has_3"] = pd.array(np.where(cov, pmax >= t.rule3_min_trees, False), dtype="boolean")
    out.loc[~cov, "has_3"] = pd.NA
    out["rule3_status"] = np.where(cov, "ok", "no_lidar_coverage")
    ccov = covered & (counts >= 0)
    out["trees_visible_centroid"] = np.where(ccov, counts, -1)
    return (out, stats) if return_stats else out

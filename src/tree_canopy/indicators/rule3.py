"""Rule 3 — at least N trees visible from the façade within R metres.

Vectorised: shapely STRtree radius query gives (dwelling, tree) pairs; the observer is the footprint point
nearest the tree at eye height; a ray is sampled against the obstruction raster (HAG of buildings+trees) in
1 m steps. Rays are batched per raster tile window — nothing loops over geometries in Python.
Flat-ground assumption (HAG heights): see METHOD.md.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import shapely
from rasterio.windows import from_bounds

from ..chm import NODATA
from ..config import CityConfig


def _pairs(fp: np.ndarray, tree_pts: np.ndarray, radius: float):
    tree = shapely.STRtree(tree_pts)
    di, ti = tree.query(fp, predicate="dwithin", distance=radius)
    return di, ti


def visible_pairs(obs_x, obs_y, tx, ty, th, tr, sampler, eye_h, frac, step=1.0, skip_wall=2.0):
    """Boolean visibility per (observer, tree) pair. ``sampler(x, y)`` -> obstruction heights (nan = no data)."""
    dx, dy = tx - obs_x, ty - obs_y
    dist = np.hypot(dx, dy)
    ok = np.zeros(len(dist), dtype=bool)
    target = th * frac
    # The CHM is a solid max-height surface (no trunk space), so a ray would always hit its own target's crown
    # edge. Stop short of the crown (radius*1.2 + 1 m margin): the target tree itself is never a blocker.
    end = np.maximum(dist - (tr * 1.2 + 1.0), skip_wall + step)
    nmax = int(np.ceil((end.max() - skip_wall) / step)) + 1 if len(dist) else 0
    blocked = np.zeros(len(dist), dtype=bool)
    for s in range(nmax):
        d = skip_wall + s * step
        live = (d <= end) & ~blocked
        if not live.any():
            break
        i = np.nonzero(live)[0]
        t = d / dist[i]
        z = eye_h + (target[i] - eye_h) * t
        h = sampler(obs_x[i] + dx[i] * t, obs_y[i] + dy[i] * t)
        blocked[i[(h > z + 0.1)]] = True
    ok = ~blocked & (dist > 0)
    return ok


def rule3(cfg: CityConfig, dwellings: gpd.GeoDataFrame, trees: gpd.GeoDataFrame, obs_vrt: str) -> gpd.GeoDataFrame:
    t = cfg.tuning
    n = len(dwellings)
    counts = np.zeros(n, dtype="int32")
    covered = np.zeros(n, dtype=bool)
    fp = dwellings.geometry.values
    with rasterio.open(obs_vrt) as ds:
        res = abs(ds.transform.a)
        xs = dwellings["x"].to_numpy()
        ys = dwellings["y"].to_numpy()
        # coverage at the dwelling itself (any LiDAR return nearby, within 1 px)
        win_cache: dict = {}

        def window(cx, cy):
            r = t.rule3_radius_m + 5
            key = (int(cx // 500), int(cy // 500))
            if key not in win_cache:
                win_cache.clear()
                x0, y0 = key[0] * 500, key[1] * 500
                w = from_bounds(x0 - r, y0 - r, x0 + 500 + r, y0 + 500 + r, ds.transform).round_offsets().round_lengths()
                a = ds.read(1, window=w, boundless=True, fill_value=NODATA).astype("float32")
                a[a == NODATA] = np.nan
                win_cache[key] = (a, ds.window_transform(w))
            return win_cache[key]

        if len(trees):
            tp = shapely.points(trees["x"].to_numpy(), trees["y"].to_numpy())
            di, ti = _pairs(fp, tp, t.rule3_radius_m)
        else:
            di = ti = np.array([], dtype=int)
        # nearest facade point to each tree
        if len(di):
            line = shapely.shortest_line(fp[di], tp[ti])
            ob = shapely.get_coordinates(shapely.get_point(line, 0)).reshape(-1, 2)
            order = np.lexsort((ob[:, 1] // 500, ob[:, 0] // 500))
            di, ti, ob = di[order], ti[order], ob[order]
            tx, ty = trees["x"].to_numpy()[ti], trees["y"].to_numpy()[ti]
            th = trees["height_m"].to_numpy()[ti]
            tr = np.sqrt(trees["crown_area_m2"].to_numpy()[ti] / np.pi)
            cell = (ob[:, 0] // 500).astype(int) * 100000 + (ob[:, 1] // 500).astype(int)
            vis = np.zeros(len(di), dtype=bool)
            for c in np.unique(cell):
                m = np.nonzero(cell == c)[0]
                a, tf = window(ob[m[0], 0], ob[m[0], 1])
                inv = ~tf

                def sampler(x, y, a=a, inv=inv):
                    col, row = inv * (x, y)
                    r, cc = np.floor(row).astype(int), np.floor(col).astype(int)
                    inside = (r >= 0) & (r < a.shape[0]) & (cc >= 0) & (cc < a.shape[1])
                    out = np.zeros(len(x), dtype="float32")
                    out[inside] = np.nan_to_num(a[r[inside], cc[inside]], nan=0.0)
                    return out
                vis[m] = visible_pairs(ob[m, 0], ob[m, 1], tx[m], ty[m], th[m], tr[m], sampler,
                                       t.rule3_eye_height_m, t.rule3_target_frac,
                                       step=max(res, 1.0), skip_wall=2 * max(res, 1.0))
            counts = np.bincount(di[vis], minlength=n).astype("int32")
        # LiDAR coverage at the dwelling's own position (exclusion reason when no returns at all)
        vals = np.fromiter((v[0] for v in ds.sample(zip(xs, ys), indexes=1, masked=False)), dtype="float32", count=n)
        covered = vals != NODATA
    out = dwellings[["dwelling_id"]].copy()
    out["trees_visible"] = np.where(covered, counts, -1)
    out["has_3"] = pd.array(np.where(covered, counts >= t.rule3_min_trees, False), dtype="boolean")
    out.loc[~covered, "has_3"] = pd.NA
    out["rule3_status"] = np.where(covered, "ok", "no_lidar_coverage")
    return out

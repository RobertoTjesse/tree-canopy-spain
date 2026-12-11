"""Rule 300 — a public green space ≥ 300 m² within 300 m walking distance.

Network: OSM walkable highways, topology from shared vertices. Sources: network nodes within SOURCE_TOL_M of a
qualifying green polygon (entrance proxy) with their offset as initial cost; one multi-source Dijkstra from a
super-source (scipy csgraph, limit-capped). Dwellings snap to the nearest node (offset ≤ snap_max_m) or are
excluded as 'no_network'. A dwelling inside a green polygon is at distance 0.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from ..config import CityConfig

SOURCE_TOL_M = 5.0
_NOFOOT = ('"foot"=>"no"', '"access"=>"private"', '"access"=>"no"')


def walk_network(paths: gpd.GeoDataFrame):
    """-> (node_xy[N,2], edges_u, edges_v, w). Vertices are merged at 1 cm."""
    ot = paths.get("other_tags", pd.Series("", index=paths.index)).fillna("")
    keep = ~ot.apply(lambda s: any(k in s for k in _NOFOOT))
    g = paths[keep].explode(index_parts=False)
    g = g[g.geometry.geom_type == "LineString"]
    coords = shapely.get_coordinates(g.geometry.values)
    counts = shapely.get_num_coordinates(g.geometry.values)
    line_id = np.repeat(np.arange(len(g)), counts)
    key = np.round(coords * 100).astype("int64")
    uniq, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.ravel()
    same = line_id[:-1] == line_id[1:]
    u, v = inv[:-1][same], inv[1:][same]
    w = np.hypot(*(coords[1:][same] - coords[:-1][same]).T)
    nz = u != v
    return uniq / 100.0, u[nz], v[nz], w[nz]


def qualifying_green(green: gpd.GeoDataFrame, min_area: float) -> gpd.GeoDataFrame:
    ot = green.get("other_tags", pd.Series("", index=green.index)).fillna("")
    pub = ~ot.str.contains('"access"=>"private"|"access"=>"no"')
    g = green[pub & (green.geometry.area >= min_area)]
    return g[g.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]


def rule300(cfg: CityConfig, dwellings: gpd.GeoDataFrame, paths: gpd.GeoDataFrame, green: gpd.GeoDataFrame) -> pd.DataFrame:
    t = cfg.tuning
    n = len(dwellings)
    xs, ys = dwellings["x"].to_numpy(), dwellings["y"].to_numpy()
    out = pd.DataFrame({"dwelling_id": dwellings["dwelling_id"].to_numpy(), "dist_green_m": np.nan,
                        "rule300_status": "ok"})
    g = qualifying_green(green, t.green_min_area_m2)
    if len(g) == 0 or len(paths) == 0:
        out["rule300_status"] = "no_green_or_network_data"
        out["has_300"] = pd.array([pd.NA] * n, dtype="boolean")
        return out
    nodes, u, v, w = walk_network(paths)
    N = len(nodes)
    # sources: nodes close to a green polygon
    npts = shapely.points(nodes)
    tree = shapely.STRtree(g.geometry.values)
    ni, gi = tree.query(npts, predicate="dwithin", distance=SOURCE_TOL_M)
    off = shapely.distance(npts[ni], g.geometry.values[gi])
    src = pd.DataFrame({"n": ni, "o": off}).groupby("n")["o"].min()
    S = N
    su = np.full(len(src), S)
    A = coo_matrix((np.concatenate([w, src.values + 1e-6]), (np.concatenate([u, su]), np.concatenate([v, src.index.values]))),
                   shape=(N + 1, N + 1)).tocsr()
    d = dijkstra(A, directed=False, indices=S, limit=t.green_walk_max_m)
    # dwellings: snap to nearest node
    kd = cKDTree(nodes)
    off_d, nn = kd.query(np.c_[xs, ys], distance_upper_bound=t.snap_max_m)
    snapped = np.isfinite(off_d)
    dist = np.full(n, np.nan)
    dist[snapped] = off_d[snapped] + d[nn[snapped]]
    # inside a green polygon → 0
    pts = shapely.points(xs, ys)
    pi, _ = tree.query(pts, predicate="within")
    inside = np.zeros(n, dtype=bool)
    inside[pi] = True
    dist[inside] = 0.0
    status = np.where(inside, "ok", np.where(~snapped, "no_network", "ok"))
    out["dist_green_m"] = np.where(np.isfinite(dist), dist, np.nan)
    out["rule300_status"] = status
    reach = np.isfinite(out["dist_green_m"].to_numpy())
    has = np.where(reach, out["dist_green_m"].fillna(1e9) <= 300.0, False)
    out["has_300"] = pd.array(has, dtype="boolean")
    out.loc[status == "no_network", "has_300"] = pd.NA
    return out

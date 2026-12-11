"""Admin boundaries: municipality / district / neighbourhood (barri) polygons.

Primary route is OSM (boundary=administrative + place=suburb|neighbourhood from the staged
Geofabrik extract). Coverage — the share of dwellings falling inside a neighbourhood polygon — is
MEASURED for every configured provider; the first provider reaching ``min_coverage`` wins. If none
does, the district tier is used as the aggregation tier and the shortfall is reported, never hidden.
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import httpx
import numpy as np
import pandas as pd

from ..config import AdminProvider, CityConfig, repo_root
from . import osm


class AdminSourceError(RuntimeError):
    pass


def _norm(g: gpd.GeoDataFrame, id_col: str, name_col: str, prefix: str) -> gpd.GeoDataFrame:
    g = g.copy()
    g["unit_id"] = [f"{prefix}{v}" for v in g[id_col].astype(str)]
    g["name"] = g[name_col].astype(str) if name_col in g else g["unit_id"]
    g["geometry"] = g.geometry.make_valid()
    return g[["unit_id", "name", "geometry"]].reset_index(drop=True)


def osm_layers(cfg: CityConfig) -> dict[str, gpd.GeoDataFrame]:
    a = cfg.admin_levels
    raw = osm.read_admin_raw(cfg)
    lvl = pd.to_numeric(raw["admin_level"], errors="coerce")
    muni = raw[(raw["boundary"] == "administrative") & (lvl == a.municipality_osm_level)
               & (raw["name"] == a.municipality_osm_name)]
    if muni.empty:
        raise AdminSourceError(
            f"OSM has no boundary=administrative admin_level={a.municipality_osm_level} named "
            f"{a.municipality_osm_name!r} inside bbox_wgs84 — fix admin_levels.municipality_osm_name")
    footprint = muni.geometry.union_all()
    out = {"municipality": _norm(muni.assign(i=muni["osm_id"].fillna(muni["osm_way_id"])), "i", "name", "m")}
    inside = raw.geometry.representative_point().within(footprint)
    if a.district_osm_level is not None:
        d = raw[(raw["boundary"] == "administrative") & (lvl == a.district_osm_level) & inside]
        out["district"] = _norm(d.assign(i=d["osm_id"]), "i", "name", "d") if len(d) else d
    nb = raw[((raw["boundary"] == "administrative") & lvl.isin(a.neighbourhood_osm_levels))
             | raw["place"].isin(a.neighbourhood_osm_places)]
    nb = nb[inside.reindex(nb.index)]
    nb = nb.assign(i=nb["osm_id"].fillna(nb["osm_way_id"]))
    out["neighbourhood"] = _norm(nb, "i", "name", "b") if len(nb) else nb.iloc[:0][["geometry"]]
    return out


def _wfs(cfg: CityConfig, p: AdminProvider) -> gpd.GeoDataFrame:
    w, s, e, n = cfg.bbox_wgs84
    params = dict(service="WFS", version="2.0.0", request="GetFeature", typeNames=p.layer,
                  outputFormat="application/json", srsName=f"EPSG:{cfg.epsg}",
                  bbox=f"{w},{s},{e},{n},EPSG:4326")
    try:
        r = httpx.get(p.url, params=params, timeout=45, follow_redirects=True,
                      headers={"User-Agent": "tree-canopy-spain/0.1"})
        r.raise_for_status()
    except httpx.HTTPError as exc:
        raise AdminSourceError(f"WFS {p.url} layer {p.layer}: {exc}") from exc
    g = gpd.GeoDataFrame.from_features(r.json()["features"], crs=cfg.epsg)
    if g.empty:
        raise AdminSourceError(f"WFS {p.url} layer {p.layer} returned no features in bbox")
    return _norm(g, p.id_field or g.columns[0], p.name_field or "name", "b")


def _file(cfg: CityConfig, p: AdminProvider) -> gpd.GeoDataFrame:
    path = Path(p.path)
    path = path if path.is_absolute() else repo_root() / path
    if not path.exists():
        raise AdminSourceError(
            f"file provider: {path} does not exist. Place a polygon layer of the city's "
            "neighbourhoods there (SHP/GPKG/GeoJSON) and set id_field/name_field")
    g = gpd.read_file(path, layer=p.layer).to_crs(cfg.epsg)
    return _norm(g, p.id_field or g.columns[0], p.name_field or "name", "b")


def coverage(points_xy: np.ndarray, polys: gpd.GeoDataFrame, epsg: int) -> float:
    if polys is None or len(polys) == 0:
        return 0.0
    pts = gpd.GeoDataFrame(geometry=gpd.points_from_xy(points_xy[:, 0], points_xy[:, 1]), crs=epsg)
    j = gpd.sjoin(pts, polys[["geometry"]], how="inner", predicate="within")
    return float(j.index.nunique() / len(pts))


def assign(points_xy: np.ndarray, polys: gpd.GeoDataFrame, epsg: int, col: str) -> pd.Series:
    pts = gpd.GeoDataFrame(geometry=gpd.points_from_xy(points_xy[:, 0], points_xy[:, 1]), crs=epsg)
    j = gpd.sjoin(pts, polys[["unit_id", "geometry"]], how="left", predicate="within")
    j = j[~j.index.duplicated(keep="first")]
    return j["unit_id"].rename(col)


def resolve_admin(cfg: CityConfig, dwellings: gpd.GeoDataFrame, force: bool = False) -> dict:
    ip = cfg.paths.interim
    rep_path = ip / "admin_coverage.json"
    if rep_path.exists() and not force:
        return json.loads(rep_path.read_text())
    xy = dwellings[["x", "y"]].to_numpy()
    layers = osm_layers(cfg)
    report: dict = {"n_dwellings": int(len(dwellings)), "providers": []}
    if "district" in layers:
        report["district_coverage"] = coverage(xy, layers["district"], cfg.epsg)
    a = cfg.admin_levels
    best, best_cov, best_name = None, -1.0, None
    for p in a.neighbourhood_providers:
        entry = {"kind": p.kind}
        try:
            g = layers["neighbourhood"] if p.kind == "osm" else (_wfs(cfg, p) if p.kind == "wfs" else _file(cfg, p))
            c = coverage(xy, g, cfg.epsg)
            entry.update(status="ok", polygons=int(len(g)), coverage=round(c, 4))
            if c > best_cov:
                best, best_cov, best_name = g, c, p.kind
            if c >= a.min_coverage:
                report["providers"].append(entry)
                break
        except AdminSourceError as exc:
            entry.update(status="failed", error=str(exc))
        report["providers"].append(entry)
    if best is not None and best_cov >= a.min_coverage:
        nb, tier = best, "neighbourhood"
    elif "district" in layers and len(layers["district"]):
        nb, tier = layers["district"], "district_fallback"
    elif a.fallback_to_municipality and len(layers["municipality"]):
        nb, tier = layers["municipality"], "municipality_only"
    else:
        missing = [f"{x['kind']}: {x.get('error', 'coverage %.1f%%' % (100 * x.get('coverage', 0)))}"
                   for x in report["providers"]]
        raise AdminSourceError(
            f"No neighbourhood layer reaches {a.min_coverage:.0%} dwelling coverage for "
            f"{cfg.slug} and no district tier exists. Provider results: {missing}. "
            "Add a provider (wfs/file) to admin_levels.neighbourhood_providers, or set "
            "admin_levels.fallback_to_municipality: true to aggregate the whole municipality as one unit.")
    report.update(tier=tier, best_provider=best_name, best_coverage=round(best_cov, 4),
                  tier_coverage=round(coverage(xy, nb, cfg.epsg), 4))
    layers["barri"] = nb
    for k, g in layers.items():
        if len(g):
            g.to_parquet(ip / f"admin_{k}.parquet")
    if best is not None and tier != "neighbourhood":
        best.to_parquet(ip / "admin_partial_neighbourhood.parquet")
    rep_path.write_text(json.dumps(report, indent=2))
    return report


def load_layers(cfg: CityConfig) -> dict[str, gpd.GeoDataFrame]:
    out = {}
    for k in ("municipality", "district", "barri", "partial_neighbourhood"):
        p = cfg.paths.interim / f"admin_{k}.parquet"
        if p.exists():
            out[k] = gpd.read_parquet(p)
    return out

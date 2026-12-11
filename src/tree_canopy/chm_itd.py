"""CHM generation (0.5 m) and Individual Tree Detection (ITD) for PNOA LIDA3 NPC03."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio import features
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from scipy.interpolate import NearestNDInterpolator
from scipy.ndimage import gaussian_filter
from shapely.geometry import Point, shape
from skimage.feature import peak_local_max
from skimage.segmentation import watershed

from .cnig import validate_las14_header
from .config import CityConfig
from .masks import load_scrubbed_buildings, rasterize_building_mask


def _read_laz_points_python(
    laz_path: Path,
    cfg: CityConfig,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
    """Read X, Y, Z, classification, and optional NDVI from LAS 1.4 Format 8 using laspy."""
    try:
        import laspy
    except ImportError as exc:
        raise RuntimeError(
            "Pure-Python LAZ reader requires 'laspy[lazrs]'. "
            "Install it in .venv or install the pixi PDAL stack."
        ) from exc

    with laspy.open(laz_path) as reader:
        las = reader.read()

    x = np.asarray(las.x, dtype=np.float64)
    y = np.asarray(las.y, dtype=np.float64)
    z = np.asarray(las.z, dtype=np.float64)
    cls = np.asarray(las.classification, dtype=np.uint8)

    ndvi: np.ndarray | None = None
    dim_names = set(las.point_format.dimension_names)
    if {"red", "nir"}.issubset(dim_names):
        red = np.asarray(las.red, dtype=np.float32)
        nir = np.asarray(las.nir, dtype=np.float32)
        denom = nir + red
        ndvi = np.where(denom > 0, (nir - red) / denom, 0.0)

    # Drop explicitly excluded NPC03 classes immediately (6, 7, 12, 71-74 incl. vegetated roofs 73)
    keep = ~np.isin(cls, np.asarray(cfg.las_exclude_classes, dtype=np.uint8))
    return (
        x[keep],
        y[keep],
        z[keep],
        cls[keep],
        ndvi[keep] if ndvi is not None else None,
    )


def build_tile_chm_python(
    laz_path: Path,
    cfg: CityConfig,
    buildings_gdf: gpd.GeoDataFrame | None = None,
    *,
    min_ndvi: float | None = None,
) -> tuple[np.ndarray, rasterio.Affine]:
    """Generate a 0.5 m Canopy Height Model (CHM) array and affine transform for one LAZ tile."""
    header = validate_las14_header(laz_path)
    x, y, z, cls, ndvi = _read_laz_points_python(laz_path, cfg)

    res = cfg.chm_resolution_m
    min_x = math.floor(header.min_x / res) * res
    max_x = math.ceil(header.max_x / res) * res
    min_y = math.floor(header.min_y / res) * res
    max_y = math.ceil(header.max_y / res) * res

    width = int(round((max_x - min_x) / res))
    height = int(round((max_y - min_y) / res))
    transform = from_origin(min_x, max_y, res, res)

    ground_mask = np.isin(cls, np.asarray(cfg.las_ground_classes, dtype=np.uint8))
    veg_mask = np.isin(cls, np.asarray(cfg.las_veg_classes, dtype=np.uint8))
    if min_ndvi is not None and ndvi is not None:
        veg_mask = veg_mask & (ndvi >= min_ndvi)

    if not np.any(ground_mask):
        raise ValueError(f"{laz_path.name}: no ground points (class {cfg.las_ground_classes})")
    if not np.any(veg_mask):
        return np.zeros((height, width), dtype=np.float32), transform

    # Build fast DTM at grid centers via NearestNDInterpolator over ground points (class 2)
    gx_pts = x[ground_mask]
    gy_pts = y[ground_mask]
    gz_pts = z[ground_mask]

    dtm_interp = NearestNDInterpolator(np.column_stack((gx_pts, gy_pts)), gz_pts)

    vx = x[veg_mask]
    vy = y[veg_mask]
    vz = z[veg_mask]
    hag = vz - dtm_interp(vx, vy)
    valid = (hag >= cfg.min_tree_height_m) & (hag <= cfg.max_tree_height_m)
    vx, vy, hag = vx[valid], vy[valid], hag[valid]

    chm = np.zeros((height, width), dtype=np.float32)
    if vx.size > 0:
        cols = np.floor((vx - min_x) / res).astype(np.int32)
        rows = np.floor((max_y - vy) / res).astype(np.int32)
        in_bounds = (rows >= 0) & (rows < height) & (cols >= 0) & (cols < width)
        np.maximum.at(chm, (rows[in_bounds], cols[in_bounds]), hag[in_bounds].astype(np.float32))

    if buildings_gdf is not None and not buildings_gdf.empty:
        tile_buildings = buildings_gdf.cx[min_x:max_x, min_y:max_y]
        bmask = rasterize_building_mask(tile_buildings, out_shape=(height, width), transform=transform)
        chm[bmask] = 0.0

    return chm, transform


def write_chm_cog(
    chm: np.ndarray,
    transform: rasterio.Affine,
    output_path: Path,
    *,
    epsg: int,
    attribution: str,
) -> Path:
    """Write tiled deflate GeoTIFF with pyramids and CC-BY 4.0 attribution metadata."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    profile = {
        "driver": "GTiff",
        "height": chm.shape[0],
        "width": chm.shape[1],
        "count": 1,
        "dtype": "float32",
        "crs": f"EPSG:{epsg}",
        "transform": transform,
        "nodata": 0.0,
        "tiled": True,
        "blockxsize": 256,
        "blockysize": 256,
        "compress": "deflate",
        "predictor": 3,
    }
    with rasterio.open(output_path, "w", **profile) as dst:
        dst.write(chm.astype(np.float32), 1)
        dst.update_tags(ATTRIBUTION=attribution, PRODUCT="PNOA-LIDA3-NPC03-CHM")
        dst.build_overviews([2, 4, 8, 16], Resampling.average)
        dst.update_tags(ns="rio_overview", resampling="average")
    return output_path


def detect_individual_trees(
    chm: np.ndarray,
    transform: rasterio.Affine,
    cfg: CityConfig,
    *,
    tile_key: str,
    sigma_px: float = 1.0,
    min_distance_px: int = 3,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Run smoothed Local Maxima + Watershed ITD, returning (points_gdf, crowns_gdf)."""
    smoothed = gaussian_filter(chm, sigma=sigma_px)
    canopy_mask = chm >= cfg.min_tree_height_m

    coords = peak_local_max(
        smoothed,
        min_distance=min_distance_px,
        threshold_abs=cfg.min_tree_height_m,
        labels=canopy_mask.astype(np.int32),
    )

    if coords.size == 0:
        empty_pts = gpd.GeoDataFrame(
            columns=["tree_id", "tile_key", "height_m", "crown_area_m2", "attribution", "geometry"],
            crs=f"EPSG:{cfg.epsg}",
        )
        return empty_pts, empty_pts.copy()

    markers = np.zeros(chm.shape, dtype=np.int32)
    for idx, (r, c) in enumerate(coords, start=1):
        markers[r, c] = idx

    labels = watershed(-smoothed, markers=markers, mask=canopy_mask)

    crown_geoms: dict[int, list] = {}
    for geom_dict, val in features.shapes(labels.astype(np.int32), mask=labels > 0, transform=transform):
        tid = int(val)
        crown_geoms.setdefault(tid, []).append(shape(geom_dict))

    pixel_area = abs(transform.a * transform.e)
    pt_rows: list[dict] = []
    crown_rows: list[dict] = []

    for idx, (r, c) in enumerate(coords, start=1):
        geoms = crown_geoms.get(idx)
        if not geoms:
            continue
        crown_poly = geoms[0] if len(geoms) == 1 else gpd.GeoSeries(geoms).unary_union
        area_m2 = float(crown_poly.area)
        if area_m2 < pixel_area:
            continue
        px_x, px_y = rasterio.transform.xy(transform, int(r), int(c), offset="center")
        h_m = float(chm[int(r), int(c)])
        tree_uid = f"{cfg.city}_{tile_key}_{idx:06d}"
        pt_rows.append(
            {
                "tree_id": tree_uid,
                "tile_key": tile_key,
                "height_m": round(h_m, 2),
                "crown_area_m2": round(area_m2, 2),
                "attribution": cfg.attribution,
                "geometry": Point(px_x, px_y),
            }
        )
        crown_rows.append(
            {
                "tree_id": tree_uid,
                "tile_key": tile_key,
                "height_m": round(h_m, 2),
                "crown_area_m2": round(area_m2, 2),
                "attribution": cfg.attribution,
                "geometry": crown_poly,
            }
        )

    pts_gdf = gpd.GeoDataFrame(pt_rows, crs=f"EPSG:{cfg.epsg}")
    crowns_gdf = gpd.GeoDataFrame(crown_rows, crs=f"EPSG:{cfg.epsg}")
    return pts_gdf, crowns_gdf


def run_pilot_tile(
    laz_path: Path,
    cfg: CityConfig,
    *,
    buildings_parquet: Path | None = None,
    min_ndvi: float | None = None,
) -> dict:
    """Run end-to-end CHM + ITD on a single verified PNOA LIDA3 LAZ tile."""
    tile_key = laz_path.stem
    buildings = (
        load_scrubbed_buildings(
            buildings_parquet,
            epsg=cfg.epsg,
            buffer_m=cfg.building_mask_buffer_m,
        )
        if buildings_parquet and buildings_parquet.exists()
        else None
    )

    chm, transform = build_tile_chm_python(
        laz_path, cfg, buildings_gdf=buildings, min_ndvi=min_ndvi
    )
    chm_path = cfg.output_dir / f"{cfg.city}_{tile_key}_chm_05m.cog.tif"
    write_chm_cog(chm, transform, chm_path, epsg=cfg.epsg, attribution=cfg.attribution)

    pts_gdf, crowns_gdf = detect_individual_trees(chm, transform, cfg, tile_key=tile_key)
    pts_path = cfg.output_dir / f"{cfg.city}_{tile_key}_trees_points.parquet"
    crowns_path = cfg.output_dir / f"{cfg.city}_{tile_key}_trees_crowns.parquet"
    pts_gdf.to_parquet(pts_path, index=False)
    crowns_gdf.to_parquet(crowns_path, index=False)

    summary = {
        "tile": laz_path.name,
        "engine": "pdal" if (cfg.engine == "pdal" and shutil.which("pdal")) else "python",
        "chm_path": str(chm_path),
        "points_path": str(pts_path),
        "crowns_path": str(crowns_path),
        "tree_count": len(pts_gdf),
        "mean_height_m": round(float(pts_gdf["height_m"].mean()), 2) if len(pts_gdf) else 0.0,
        "max_height_m": round(float(pts_gdf["height_m"].max()), 2) if len(pts_gdf) else 0.0,
        "canopy_area_m2": round(float(crowns_gdf["crown_area_m2"].sum()), 2)
        if len(crowns_gdf)
        else 0.0,
        "attribution": cfg.attribution,
    }
    (cfg.output_dir / f"{cfg.city}_{tile_key}_summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    return summary

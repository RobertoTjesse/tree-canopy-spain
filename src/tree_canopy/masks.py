"""Catastro building mask preparation with privacy attribute scrubbing."""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio import features
from rasterio.transform import Affine

# Strict public-safe whitelist: drop all cadastral/parcel identifiers or owner-adjacent fields.
PUBLIC_BUILDING_COLUMNS = frozenset({"geometry"})


def load_scrubbed_buildings(
    parquet_path: Path,
    *,
    epsg: int = 25831,
    buffer_m: float = 0.75,
) -> gpd.GeoDataFrame:
    """Load Catastro building footprints, scrub non-geometry attributes, and apply buffer."""
    gdf = gpd.read_parquet(parquet_path)
    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=epsg)
    elif gdf.crs.to_epsg() != epsg:
        gdf = gdf.to_crs(epsg=epsg)

    keep_cols = [c for c in gdf.columns if c in PUBLIC_BUILDING_COLUMNS]
    scrubbed = gdf[keep_cols].copy()
    scrubbed = scrubbed[scrubbed.geometry.notna() & ~scrubbed.geometry.is_empty].copy()
    if buffer_m > 0:
        scrubbed["geometry"] = scrubbed.geometry.buffer(buffer_m)
    return scrubbed.reset_index(drop=True)


def rasterize_building_mask(
    buildings: gpd.GeoDataFrame,
    *,
    out_shape: tuple[int, int],
    transform: Affine,
) -> np.ndarray:
    """Return boolean mask (True = building/rooftop exclusion zone)."""
    if buildings.empty:
        return np.zeros(out_shape, dtype=bool)
    burned = features.rasterize(
        ((geom, 1) for geom in buildings.geometry if geom is not None and not geom.is_empty),
        out_shape=out_shape,
        transform=transform,
        fill=0,
        dtype="uint8",
        all_touched=True,
    )
    return burned.astype(bool)

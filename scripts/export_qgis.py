"""Export the Palma 3-30-300 results into a portable QGIS folder (GeoPackage + raster copies).

GeoPackage is used rather than GeoParquet so any QGIS from 3.x reads it; parquet needs 3.34+.
Relative paths only, so the folder can be zipped and opened anywhere.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "data" / "qgis" / "palma"
VEC = OUT / "vector"
RAS = OUT / "raster"
for d in (VEC, RAS):
    d.mkdir(parents=True, exist_ok=True)

EPSG = 25831


def write(gdf: gpd.GeoDataFrame, name: str, columns=None) -> None:
    if columns is not None:
        cols = [c for c in columns if c in gdf.columns]
        gdf = gdf[[*cols, gdf.geometry.name]]
    gdf = gdf.set_crs(EPSG, allow_override=True)
    path = VEC / f"{name}.gpkg"
    if path.exists():
        path.unlink()
    gdf.to_file(path, layer=name, driver="GPKG")
    print(f"{name:24s} {len(gdf):>9,} features -> {path.name} ({path.stat().st_size/1e6:.1f} MB)")


def add_classes(gdf: gpd.GeoDataFrame, col: str, out: str) -> gpd.GeoDataFrame:
    """Integer class for styling: 2 = pass, 1 = fail, 0 = no data. QGIS bools are ambiguous."""
    if col not in gdf.columns:
        return gdf
    s = gdf[col]
    vals = pd.to_numeric(s, errors="coerce") if s.dtype == object else s
    gdf[out] = 0
    gdf.loc[vals == 1, out] = 2          # pandas bool True -> 1
    gdf.loc[vals == 0, out] = 1
    return gdf


def main() -> None:
    # --- dwellings: the main result -----------------------------------------------------------
    # The dwellings table is POINTS (one per dwelling); a fill symbol on points draws nothing, and
    # 3D needs polygons. So join the rule values onto the buildingpart footprints: one polygon per
    # building, carrying the max over its dwellings (a building passes if any home in it does).
    dw = gpd.read_parquet(REPO / "data/outputs/palma/dwellings.geoparquet")
    bld = gpd.read_parquet(REPO / "data/interim/palma/buildings_3d.parquet")

    def num(frame, col):
        return pd.to_numeric(frame[col], errors="coerce") if col in frame else np.nan

    dw["_has3"] = num(dw, "has_3")
    dw["_has30"] = num(dw, "has_30")
    dw["_has300"] = num(dw, "has_300")
    dw["_walk"] = num(dw, "walk_m")
    dw["_canopy"] = num(dw, "canopy_pct_500m")
    dw["_trees"] = num(dw, "trees_visible")
    dw["_dwell"] = num(dw, "n_dwellings_declared")

    agg = dw.groupby("building_id").agg(
        r3=("_has3", "max"), r30=("_has30", "max"), r300=("_has300", "max"),
        trees_visible=("_trees", "max"), canopy_pct_500m=("_canopy", "max"),
        walk_m=("_walk", "min"), n_dwellings=("_dwell", "sum"),
        n_dwelling_rows=("_trees", "size"),
    ).reset_index()

    out = bld.merge(agg, on="building_id", how="inner")
    for src, dst in (("r3", "r3_class"), ("r30", "r30_class"), ("r300", "r300_class")):
        v = pd.to_numeric(out[src], errors="coerce")
        out[dst] = 1                                        # fail by default
        out.loc[(v == 1).fillna(False), dst] = 2            # pass
        out.loc[v.isna(), dst] = 0                          # no data
        out[dst] = out[dst].astype("int64")  # int64 matches the 'long' category values QGIS writes
    keep = ["building_id", "currentUse", "height_m", "r3_class", "trees_visible",
            "r30_class", "canopy_pct_500m", "r300_class", "walk_m", "n_dwellings"]
    print(f"dwellings joined onto footprints: {len(out):,} buildings "
          f"(rule3 pass {int((out.r3_class == 2).sum()):,})")
    write(out, "dwellings", columns=keep)

    # where the homes actually are: the p10-p90 box of building centroids (the municipality also
    # includes Cabrera, 60 km south, which would otherwise wreck the default zoom)
    cent = out.geometry.centroid
    xs, ys = cent.x.to_numpy(), cent.y.to_numpy()
    focus = {"xmin": float(np.percentile(xs, 10)), "xmax": float(np.percentile(xs, 90)),
             "ymin": float(np.percentile(ys, 10)), "ymax": float(np.percentile(ys, 90))}
    (OUT / "focus_bbox.json").write_text(__import__("json").dumps(focus, indent=1))
    print(f"focus bbox: {focus}")

    # --- layers the analysis consumed ---------------------------------------------------------
    trees = gpd.read_parquet(REPO / "data/outputs/palma/trees.geoparquet")
    for col in ("height_m", "crown_area_m2"):
        trees[col] = pd.to_numeric(trees[col], errors="coerce")
    # The parquet holds crown POLYGONS (1.33 M -> 1.1 GB in GeoPackage). For map display the crown
    # centroids are what matter; the polygons stay available as GeoParquet (QGIS >= 3.34).
    pts = trees.copy()
    pts["geometry"] = trees.geometry.representative_point()
    write(pts, "trees", columns=["height_m", "crown_area_m2"])

    # municipality first: it defines the clip and the map extent
    muni = gpd.read_parquet(REPO / "data/interim/palma/admin_municipality.parquet")
    write(muni, "municipality")
    muni_geom = getattr(muni.geometry, "union_all", muni.geometry.unary_union)()

    for name, plain in (
        ("admin_district", "districts"),
        ("osm_green", "green_areas"),
        ("osm_wood", "woodland"),
        ("osm_water", "water"),
        ("osm_paths", "paths"),
        ("buildings", "buildings"),
    ):
        src = REPO / f"data/interim/palma/{name}.parquet"
        if name == "buildings":
            src = REPO / "data/interim/palma/buildings_3d.parquet"  # carries height_m for 3D extrusion
        if not src.exists():
            print(f"skip {name}: missing")
            continue
        gdf = gpd.read_parquet(src)
        # OSM was extracted on a wider bbox than the municipality: clip so the map shows Palma,
        # not the whole bay and Cabrera.
        if name.startswith("osm_") and muni_geom is not None:
            before = len(gdf)
            gdf = gdf[gdf.geometry.intersects(muni_geom)].copy()
            gdf["geometry"] = gdf.geometry.intersection(muni_geom)
            dropped = before - len(gdf)
            if dropped:
                print(f"  {plain}: clipped {before:,} -> {len(gdf):,} (-{dropped:,})")
        write(gdf, plain, columns=list(gdf.columns.difference(["geometry"]))[:0] or None)

    # --- computed surfaces --------------------------------------------------------------------
    for src, dst in (
        ("data/outputs/palma/tree_visibility.tif", "tree_visibility.tif"),
        ("data/interim/palma/chm/veg.vrt", "canopy_height.vrt"),
    ):
        p = REPO / src
        if p.exists():
            shutil.copy2(p, RAS / dst)
            print(f"{dst:24s} copied ({(RAS / dst).stat().st_size/1e6:.1f} MB)")

    print(f"\nQGIS folder: {OUT}")


if __name__ == "__main__":
    main()

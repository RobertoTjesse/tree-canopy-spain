"""Export the Palma 3-30-300 results for the PMTiles web viewer.

GitHub Pages *does* serve HTTP range requests (verified: 206 + content-range on an 85 MB .pmtiles in
the province project), so the city ships as PMTiles rather than a multi-MB GeoJSON download.

Output (into the viewer repo):
  data/buildings.geojsonl   line-delimited WGS84 footprints for tippecanoe
  data/trees.geojsonl       decimated crown points for tippecanoe
  data/centroids.json       compact [lon,lat,r3,r30,r300,h] arrays for the deck.gl hexagons
  data/districts.json       district polygons + aggregate table
  data/meta.json            city totals for the header
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
OUT = Path.home() / "repos/palma-330300-viewer/data"
WGS = 4326


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    # --- districts ---------------------------------------------------------------------------
    dist = gpd.read_file(REPO / "data/qgis/palma/vector/districts.gpkg")
    if "unit_id" in dist.columns:
        dist = dist.rename(columns={"unit_id": "district_id"})
    agg = pd.read_csv(REPO / "data/outputs/palma/districts.csv")
    # the csv duplicates the gdf's keys and label; keep only the metrics and join on unit_id
    agg = agg.drop(columns=[c for c in ("district_id", "name") if c in agg.columns])
    agg = agg.rename(columns={"unit_id": "district_id"}).dropna(subset=["district_id"])
    dist = dist.merge(agg, on="district_id", how="left").to_crs(WGS)
    dist["geometry"] = dist.geometry.simplify(0.00005)
    districts = json.loads(dist[["district_id", "name", "share_has_3", "share_has_3_weighted",
                                 "share_has_30", "share_has_300", "mean_canopy_pct_500m",
                                 "n_parts", "geometry"]].to_json())
    (OUT / "districts.json").write_text(json.dumps(districts, separators=(",", ":")))
    print(f"districts: {len(districts['features'])}")

    # --- buildings ---------------------------------------------------------------------------
    b = gpd.read_file(REPO / "data/qgis/palma/vector/dwellings.gpkg").to_crs(WGS)
    b["geometry"] = b.geometry.simplify(0.000012)
    b = b[~b.geometry.is_empty & b.geometry.notna()]

    def num(v, default=-1.0):
        """NaN is truthy in Python, so `v or default` silently emits NaN and invalidates the whole
        GeoJSON line for tippecanoe — coerce explicitly."""
        try:
            f = float(v)
        except (TypeError, ValueError):
            return default
        return default if f != f else f  # NaN check

    cent, n_feat = [], 0
    with open(OUT / "buildings.geojsonl", "w") as f:
        for row in b.itertuples():
            try:
                gj = row.geometry.__geo_interface__
            except Exception:  # noqa: BLE001
                continue
            r3 = int(num(row.r3_class, 0)); r30 = int(num(row.r30_class, 0))
            r300 = int(num(row.r300_class, 0))
            h = round(num(row.height_m, 6.0), 1)
            props = {
                "r3": r3, "r30": r30, "r300": r300, "h": h,
                "c": round(num(row.canopy_pct_500m, 0.0), 1),
                "w": int(num(row.walk_m, -1)),
                "t": int(num(row.trees_visible, -1)),
                "n": int(num(row.n_dwellings, 0)),
            }
            f.write(json.dumps({"type": "Feature", "properties": props, "geometry": gj},
                               separators=(",", ":")) + "\n")
            n_feat += 1
            # centroid for hex aggregation, as a compact array
            ring = (gj["coordinates"][0] if gj["type"] == "Polygon" else gj["coordinates"][0][0])
            xs = [p[0] for p in ring]; ys = [p[1] for p in ring]
            cent.append([round(sum(xs) / len(xs), 5), round(sum(ys) / len(ys), 5), r3, r30, r300, h])

    (OUT / "centroids.json").write_text(json.dumps(cent, separators=(",", ":")))
    print(f"buildings: {n_feat:,} features, {(OUT / 'buildings.geojsonl').stat().st_size / 1e6:.1f} MB geojsonl, "
          f"{(OUT / 'centroids.json').stat().st_size / 1e6:.1f} MB centroids")

    # --- trees: decimated crown points --------------------------------------------------------
    t = gpd.read_parquet(REPO / "data/outputs/palma/trees.geoparquet")
    t["height_m"] = pd.to_numeric(t["height_m"], errors="coerce")
    pts = t.geometry.representative_point().to_crs(WGS)
    step = max(1, len(pts) // 160_000)
    sel = np.arange(0, len(pts), step)
    with open(OUT / "trees.geojsonl", "w") as f:
        for i in sel:
            p = pts.iloc[i]
            h = float(t["height_m"].iloc[i]) if pd.notna(t["height_m"].iloc[i]) else 8.0
            f.write(json.dumps({"type": "Feature",
                                "properties": {"h": round(h, 1)},
                                "geometry": {"type": "Point",
                                             "coordinates": [round(p.x, 5), round(p.y, 5)]}},
                               separators=(",", ":")) + "\n")
    print(f"trees: {len(sel):,} of {len(t):,} (every {step})")

    # --- city totals ---------------------------------------------------------------------------
    city = pd.read_csv(REPO / "data/outputs/palma/city.csv").iloc[0].to_dict()
    meta = {k: (float(v) if isinstance(v, (int, float, np.floating)) else v) for k, v in city.items()}
    meta.update({"n_buildings": n_feat, "n_trees": int(len(t))})
    (OUT / "meta.json").write_text(json.dumps(meta, indent=1))
    print(f"meta: {meta['n_buildings']:,} footprints, {meta['n_trees']:,} crowns")


if __name__ == "__main__":
    main()

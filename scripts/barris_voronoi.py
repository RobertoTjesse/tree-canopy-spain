"""Build a complete barri layer for Palma from OSM place nodes, and aggregate the results onto it.

Why Voronoi: OSM has ~90 barri *names* for Palma but only 31 of them are polygons; the rest are
points, which is why the polygon join covered just 17.6 % of the dwellings. Voronoi cells over the
nodes tile the whole municipality and keep the real names. The boundaries are therefore approximate
(nearest-barri-centre), while the indicator values inside each cell are the exact per-dwelling results.

Output: data/barris.json for the web viewer.
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely import voronoi_polygons
from shapely.geometry import MultiPoint, Point

REPO = Path(__file__).resolve().parents[1]
OUT = Path.home() / "repos/palma-330300-viewer/data"


def main() -> None:
    muni = gpd.read_parquet(REPO / "data/interim/palma/admin_municipality.parquet").to_crs(25831)
    muni_geom = muni.union_all()

    nodes = gpd.read_file(REPO / "data/interim/palma/osm_barris/barris_nodes.gpkg").to_crs(25831)
    nodes = nodes[nodes.geometry.within(muni_geom.buffer(3000))].copy()   # cells reach inward
    nodes = nodes.drop_duplicates(subset=["name", "geometry"])
    print(f"nodos de barrio dentro de Palma (+3 km): {len(nodes)}")

    pts = [Point(x, y) for x, y in zip(nodes.geometry.x, nodes.geometry.y)]
    cells = voronoi_polygons(MultiPoint(pts), extend_to=muni_geom, ordered=True)
    cells = list(cells.geoms)
    print(f"celdas Voronoi: {len(cells)} (nodos: {len(pts)})")
    if len(cells) != len(pts):
        raise SystemExit("Voronoi devolvió un número de celdas distinto al de puntos")

    barris = gpd.GeoDataFrame({
        "name": nodes["name"].to_numpy(),
        "place": nodes["place"].to_numpy(),
        "geometry": cells,
    }, crs=25831)
    barris["geometry"] = barris.geometry.intersection(muni_geom)
    barris = barris[~barris.geometry.is_empty].copy()
    barris["osm_barri"] = np.arange(len(barris))
    print(f"barrios resultantes: {len(barris)}")

    dw = gpd.read_parquet(REPO / "data/outputs/palma/dwellings.geoparquet").to_crs(25831)
    dw["w"] = pd.to_numeric(dw["dwelling_weight"], errors="coerce").fillna(0.0)
    for c in ("has_3", "has_30", "has_300"):
        dw[c] = pd.to_numeric(dw[c], errors="coerce")
    dw["canopy"] = pd.to_numeric(dw["canopy_pct_500m"], errors="coerce")

    joined = gpd.sjoin(dw, barris[["osm_barri", "geometry"]], how="left", predicate="within")
    matched = joined["osm_barri"].notna().sum()
    print(f"partes dentro de un barrio: {matched:,} de {len(dw):,} ({matched / len(dw) * 100:.1f} %)")

    def rate(frame, col):
        v = frame[col]
        return float((v == 1).sum() / v.notna().sum()) if v.notna().sum() else np.nan

    def wrate(frame, col):
        v = frame[col]
        w = frame.loc[v.notna(), "w"]
        return float((w * (v[v.notna()] == 1)).sum() / w.sum()) if w.sum() else np.nan

    rows = []
    for bid, g in joined[joined.osm_barri.notna()].groupby("osm_barri"):
        rows.append({
            "osm_barri": int(bid), "n_parts": int(len(g)), "n_dwellings": float(g["w"].sum()),
            "s3": rate(g, "has_3"), "s3w": wrate(g, "has_3"),
            "s30": rate(g, "has_30"), "s30w": wrate(g, "has_30"),
            "s300": rate(g, "has_300"), "s300w": wrate(g, "has_300"),
            "canopy": float(g["canopy"].mean()),
        })
    out = barris.merge(pd.DataFrame(rows), on="osm_barri", how="left")
    out["name"] = out["name"].fillna("(sense nom)")

    out_wgs = out.to_crs(4326)
    out_wgs["geometry"] = out_wgs.geometry.simplify(0.00002)
    keep = ["osm_barri", "name", "place", "n_parts", "n_dwellings",
            "s3", "s3w", "s30", "s30w", "s300", "s300w", "canopy", "geometry"]
    payload = json.loads(out_wgs[keep].to_json())
    # NaN no es JSON válido
    for f in payload["features"]:
        for k, v in list(f["properties"].items()):
            if isinstance(v, float) and v != v:
                f["properties"][k] = None
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "barris.json").write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
    print(f"escrito {OUT / 'barris.json'}: {len(payload['features'])} barrios, "
          f"{(OUT / 'barris.json').stat().st_size / 1e3:.0f} KB")

    top = out.sort_values("n_dwellings", ascending=False).head(6)
    print("\nbarrios con más viviendas:")
    for r in top.itertuples():
        print(f"  {r.name[:26]:28s} {r.n_dwellings:7.0f} viv  "
              f"3: {r.s3w * 100:5.1f}%  30: {r.s30w * 100:4.1f}%  300: {r.s300w * 100:5.1f}%")


if __name__ == "__main__":
    main()
